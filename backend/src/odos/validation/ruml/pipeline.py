"""Offline RUML validation of one Rule JSON 3.0 requirement against a Digital Twin (Issue #145, phase 1 vertical slice).

rule set + rule id -> `convert_rule` -> RUML document (or unsupported -> NEEDS_REVIEW for every subject object)
twin + binding     -> `bind_object` per object of the rule's subject -> datapoint inputs (validated)
engine             -> one JSON-lines batch, complete mode, fixed clock and evaluation ids
results            -> statuses from the engine's node results -> RumlEvaluationRecord + shared ValidationReport
                      (recommendation / permission results have no shared status: `advisory`, never in the report)

No LLM, no network, no database. The same inputs give byte-identical engine requests."""

from __future__ import annotations

from dataclasses import dataclass, field

from odos.validation.ruml.binding import BoundObject, TwinBinding, TwinIndex, bind_object, subject_objects, validate_inputs
from odos.validation.ruml.convert import CONVERTER_VERSION, Conversion, canonical_sha256, convert_rule, uuid4_from
from odos.validation.ruml.engine import EngineRequest, EngineResponse, RumlEngine
from odos.validation.ruml.errors import DocumentRejected, EngineProtocolError
from odos.validation.ruml.report import (
    TO_VALIDATION_STATUS,
    EngineProvenance,
    InputIssue,
    RumlEvaluationRecord,
    derive_status,
    node_traces,
    to_finding,
)
from odos.validation.shared.models import ValidationReport
from odos.validation.shared.report import build_validation_report


@dataclass
class RumlValidationResult:
    conversion: Conversion
    report: ValidationReport
    records: list[RumlEvaluationRecord]
    requests: list[EngineRequest] = field(default_factory=list)
    responses: list[EngineResponse] = field(default_factory=list)

    @property
    def advisory(self) -> list[RumlEvaluationRecord]:
        """Recommendation (`should`) and permission (`may`) results: decided, but with no faithful status in the shared
        four-value contract. They are kept here with their RUML status and are not part of `report`."""
        return [r for r in self.records if r.validationStatus is None]


def evaluation_id(conv: Conversion, object_id: str, inputs: dict) -> str:
    return uuid4_from(f"{conv.document_sha256}:{object_id}:{canonical_sha256(inputs)}")


def _base_record(conv: Conversion, obj: dict, entity: str | None, binding: TwinBinding) -> dict:
    return {"ruleId": conv.rule_id, "objectId": obj.get("@id", "?"), "twinType": obj.get("@type"), "entity": entity,
            "src": conv.src, "ruleSha256": conv.rule_sha256, "converterVersion": CONVERTER_VERSION,
            "rumlDocumentId": conv.document["metadata"]["id"] if conv.document else None,
            "rumlDocumentSha256": conv.document_sha256, "mappingId": binding.source_id, "mappingSha256": binding.source_sha256}


def run_ruml_validation(ruleset: dict, rule_id: str, twin: list[dict], binding: TwinBinding, engine: RumlEngine, *,
                        twin_name: str, rule_source_name: str) -> RumlValidationResult:
    conv = convert_rule(ruleset, rule_id, realisations=binding.realisations())
    rule_text = conv.text
    entities = ruleset.get("entities") or {}
    candidates = subject_objects(binding, twin, entities, conv.subject)
    records: list[RumlEvaluationRecord] = []

    if not conv.supported:
        unsupported = [{"pointer": u.pointer, "construct": u.construct, "reason": u.reason} for u in conv.unsupported]
        explanation = "Needs review: the rule uses constructs the RUML converter does not support yet (" + \
            "; ".join(f"{u['construct']} at {u['pointer']}" for u in unsupported) + "). It was not evaluated."
        for obj, entity, _ in candidates:
            records.append(RumlEvaluationRecord(**_base_record(conv, obj, entity, binding), status="NEEDS_REVIEW",
                                                validationStatus="needs_data", explanation=explanation, unsupported=unsupported))
        return _result(conv, records, rule_text, twin_name, rule_source_name, [], [])

    assert conv.document is not None
    index = TwinIndex(twin)
    requests: list[EngineRequest] = []
    bound_by_case: dict[str, BoundObject] = {}
    for obj, entity, classified in candidates:
        if not classified:
            why = (f"the mapping of twin class {obj.get('@type')!r} to {entity!r} is not confirmed, so it is not used"
                   if obj.get("@type") in binding.unconfirmed_types else
                   f"the object is only classified as {entity!r}; whether it is a {conv.subject!r} is unknown")
            records.append(RumlEvaluationRecord(
                **_base_record(conv, obj, entity, binding), status="UNKNOWN_APPLICABILITY", validationStatus="needs_data",
                explanation=f"Needs data: {why}."))
            continue
        bound = bind_object(conv, binding, index, obj, entities)
        validate_inputs(conv, bound.inputs)
        case_id = f"{conv.rule_id}@{bound.object_id}"
        if case_id in bound_by_case:
            raise ValueError(f"duplicate twin object id {bound.object_id!r}")
        bound_by_case[case_id] = bound
        requests.append(EngineRequest(case_id, evaluation_id(conv, bound.object_id, bound.inputs), conv.document, bound.inputs))

    responses = engine.evaluate(requests)
    provenance = getattr(engine, "provenance", None)  # engines without build provenance (test doubles) leave it unset
    engine_build = EngineProvenance(**provenance()) if callable(provenance) and requests else None
    if len(responses) != len(requests):
        raise EngineProtocolError(f"engine returned {len(responses)} results for {len(requests)} requests")
    for req, resp in zip(requests, responses):
        if resp.case_id != req.case_id:
            raise EngineProtocolError(f"engine result {resp.case_id!r} does not match request {req.case_id!r}")
        if not resp.valid:
            raise DocumentRejected(f"the engine rejected the generated RUML document for {conv.rule_id}", resp.issues)
        bound = bound_by_case[req.case_id]
        status, deciding, explanation = derive_status(conv, resp)
        path: str | None = deciding
        refused = [i for i in resp.input_issues if i.get("severity") == "error"]
        if refused:
            # the engine drops an input it refuses and evaluates without it (a collection whose recorded flag it kept
            # would count as empty). The inputs were checked against the same declarations before, so this is a
            # converter fault; whatever the engine decided without the input is not used
            status, path = "UNKNOWN", None
            explanation = ("Needs data: the engine refused the input(s) " +
                           ", ".join(sorted({str(i.get("path") or "?").lstrip("/") for i in refused})) +
                           "; a result computed without them is not used.")
        issues = [InputIssue(source="binding", datapoint=i.datapoint, fact=i.fact, code=i.code, message=i.message, item=i.item)
                  for i in bound.issues]
        issues += [InputIssue(source="engine", datapoint=(i.get("path") or "").lstrip("/") or None, code=i.get("rule"),
                              message=str(i.get("message"))) for i in resp.input_issues]
        if issues and status in ("UNKNOWN", "UNKNOWN_APPLICABILITY"):
            explanation += " Input issues: " + "; ".join(i.message for i in issues[:5])
        records.append(RumlEvaluationRecord(
            **_base_record(conv, {"@id": bound.object_id, "@type": bound.twin_type}, bound.entity, binding),
            status=status, validationStatus=TO_VALIDATION_STATUS[status], decidingNodePath=path, explanation=explanation,
            evaluationId=req.evaluation_id, rootStatus=resp.node_statuses.get("1"), nodes=node_traces(conv, resp),
            inputs=req.inputs, inputEvidence=bound.evidence, inputIssues=issues, engineResponseSha256=resp.raw_sha256,
            engine=engine_build))
    return _result(conv, records, rule_text, twin_name, rule_source_name, requests, responses)


def _result(conv, records, rule_text, twin_name, rule_source_name, requests, responses) -> RumlValidationResult:
    findings = [to_finding(r, rule_text) for r in records if r.validationStatus is not None]
    # a rule whose every result is advisory has no place in the four-value summary
    report = build_validation_report(twin_name, rule_source_name, findings, total_rules=1 if findings or not records else 0)
    return RumlValidationResult(conv, report, records, requests, responses)
