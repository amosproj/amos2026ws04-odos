"""Stage 5 (S4): Deterministic pySHACL executor & dual PDF/RDF provenance report builder.

Executes SHACL / SHACL-SPARQL shapes against 100% of the unmodified Digital Twin
`rdflib.Graph` (never cached entity values) and emits `ValidationReport` JSON
aligned with `frontend/src/demo/RuleValidationResults.tsx`.

Only a verified shape (`CachedShape.verified`) gives a verdict: `fail` for a violation, and
`pass` when pySHACL completed without one and every target had the data the shape reads
(`completeness`). Everything else is `needs_data` with the reasons in the provenance. The
violations an unverified shape reports are kept as such (`unverifiedViolation`).

For a shape that was verified automatically, the result of the rule logic for every object is
passed as well (`expected`, see `shape_verification.expected_results`). A verdict about an object
then needs both: the shape and the logic of the rule. `not_applicable` exists only here, because
a shape alone cannot tell "fulfilled" from "does not apply".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pyshacl
from pyshacl.helper.sparql_query_helper import SPARQLQueryHelper
from rdflib import Graph, Literal, Namespace, RDF, URIRef, Variable

from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.completeness import NO_TARGET, NOT_APPLICABLE as NOTHING_APPLIED, Completeness, check_completeness
from odos.validation.shacl.missing_values import FORBIDDEN_CLASS, Recheck, recheck_violations
from odos.validation.shacl.rule_reading import FULFILLED, NOT_APPLICABLE, NOT_VIOLATED, POSSIBLY_VIOLATED, UNKNOWN, VIOLATED
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shared.models import (
    CacheStatus,
    FindingProvenance,
    ShapeVerification,
    UndecidedReason,
    ValidationFinding,
    ValidationStatus,
)
from odos.validation.shared.report import extract_rule_provenance

SH = Namespace("http://www.w3.org/ns/shacl#")
MAX_LISTED_ENTITIES = 500
SHAPE_FAILURES: frozenset[UndecidedReason] = frozenset({"refused_shape", "execution_failed", "target_query_failed"})
"""Reasons that lie in the shape itself: running it again gives nothing, so it must not be reused."""


UNRECORDED_CONDITION = URIRef("urn:odos:shacl:unrecordedCondition")
"""Stated in the shapes graph for every condition of the rule that the twin does not record, so that it stays with the shape."""


def _with_note(shacl_turtle: str, note: Graph) -> str:
    """In a fixed order: the same answers of the model give the same text."""
    lines = "\n".join(sorted(note.serialize(format="nt").split("\n"))).strip()
    return f"{shacl_turtle.rstrip()}\n\n{lines}\n" if lines else shacl_turtle


def with_unrecorded_conditions(shacl_turtle: str, conditions: list[str]) -> str:
    """The shape with a note of the conditions its query cannot check."""
    note = Graph()
    for condition in conditions:
        note.add((URIRef("urn:odos:shacl:rule"), UNRECORDED_CONDITION, Literal(condition)))
    return _with_note(shacl_turtle, note)


def with_forbidden_classes(shacl_turtle: str, classes: list[str]) -> str:
    """The shape with a note of the classes whose objects the rule does not allow at all (`missing_values`)."""
    note = Graph()
    for iri in classes:
        note.add((URIRef("urn:odos:shacl:rule"), FORBIDDEN_CLASS, URIRef(iri)))
    return _with_note(shacl_turtle, note)


def unrecorded_conditions(shape_graph: Graph) -> list[str]:
    return sorted(str(o) for o in shape_graph.objects(None, UNRECORDED_CONDITION))


def _short(iri: str) -> str:
    return iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _objects(count: int) -> str:
    return "one object" if count == 1 else f"{count} objects"


class TargetQueryError(Exception):
    """The target query of a shape failed, so it is unknown which objects the shape is about."""


def _format_v3_arg(arg: Any) -> str:
    if isinstance(arg, dict):
        if "fact" in arg:
            return str(arg["fact"])
        if "value" in arg:
            unit = arg.get("unit") or ""
            return f"{arg['value']} {unit}".strip()
        if "op" in arg:
            return _format_v3_expr(arg) or str(arg["op"])
    return str(arg)


def _format_v3_expr(expr: Any) -> str | None:
    if not isinstance(expr, dict):
        return None
    op = expr.get("op")
    args = expr.get("args")
    if isinstance(op, str) and isinstance(args, list):
        if op in ("==", "!=", "<", "<=", ">", ">=") and len(args) == 2:
            return f"{_format_v3_arg(args[0])} {op} {_format_v3_arg(args[1])}"
        if op == "between" and len(args) == 3:
            return f"{_format_v3_arg(args[0])} <= {_format_v3_arg(args[1])} <= {_format_v3_arg(args[2])}"
        if op in ("all", "any", "none") and "over" in expr and args:
            inner = _format_v3_expr(args[0])
            return f"{op}({expr['over']}): {inner}" if inner else f"{op}({expr['over']})"
    if "fact" in expr:
        return str(expr["fact"])
    return None


def _expected_summary(rule: dict[str, Any]) -> str | None:
    reqs = rule.get("requirements")
    if isinstance(reqs, list) and reqs:
        r0 = reqs[0]
        if isinstance(r0, dict):
            op = r0.get("operator")
            val = r0.get("value")
            unit = r0.get("unit") or ""
            fact = r0.get("fact") or ""
            if op is not None and val is not None:
                return f"{fact} {op} {val} {unit}".strip()
            if val is not None:
                return f"{fact} = {val} {unit}".strip()
    require = rule.get("require")
    if isinstance(require, dict):
        formatted = _format_v3_expr(require)
        if formatted:
            modality = rule.get("modality")
            return f"NOT ({formatted})" if modality == "must_not" else formatted
    return None


def find_shape_targets(data_graph: Graph, shape_graph: Graph) -> list[str]:
    """Return sorted distinct focus-node IRIs matched by a SHACL shape graph. Raises `TargetQueryError`."""
    matched: set[str] = set()

    for _, _, target_cls in shape_graph.triples((None, SH.targetClass, None)):
        for node in data_graph.subjects(RDF.type, target_cls):
            matched.add(str(node))

    for _, _, target_node in shape_graph.triples((None, SH.targetNode, None)):
        if (target_node, None, None) in data_graph or (None, None, target_node) in data_graph:
            matched.add(str(target_node))

    for _, _, pred in shape_graph.triples((None, SH.targetSubjectsOf, None)):
        for subj in data_graph.subjects(pred, None):
            matched.add(str(subj))

    for _, _, pred in shape_graph.triples((None, SH.targetObjectsOf, None)):
        for obj in data_graph.objects(None, pred):
            matched.add(str(obj))

    # Support SHACL-AF SPARQLTarget (`sh:target [ a sh:SPARQLTarget ; sh:select "..." ]`).
    for _, _, target_bnode in shape_graph.triples((None, SH.target, None)):
        for _, _, select_q in shape_graph.triples((target_bnode, SH.select, None)):
            matched |= _query_targets(data_graph, shape_graph, target_bnode, str(select_q))

    return sorted(matched)


def _query_targets(data_graph: Graph, shape_graph: Graph, target: Any, select: str) -> set[str]:
    """The objects of one `sh:SPARQLTarget`, with the prefixes it declares, as pySHACL runs it."""
    try:
        helper = SPARQLQueryHelper(SimpleNamespace(sg=SimpleNamespace(graph=shape_graph)), target, select)
        helper.collect_prefixes()
        result = data_graph.query(helper.apply_prefixes(select))
        this = Variable("this")
        if this not in (result.vars or []):
            raise ValueError("the query does not return ?this")
        found = [row.get(this) for row in result.bindings]
    except Exception as exc:
        raise TargetQueryError(f"{type(exc).__name__}: {exc}") from exc
    if None in found:
        raise TargetQueryError("the query returns rows without ?this")
    return {str(node) for node in found}


def count_shape_targets(data_graph: Graph, shape_graph: Graph) -> int:
    """Count distinct focus nodes matched by a SHACL shape graph (anti-vacuous-pass guard)."""
    return len(find_shape_targets(data_graph, shape_graph))


def _open_points(completeness: Completeness, target_count: int) -> tuple[list[UndecidedReason], str]:
    """The reasons and one sentence per point that a run without violations leaves open."""
    reasons: list[UndecidedReason] = []
    sentences: list[str] = []
    for reason, what in (("missing_value", "lack a value the shape reads"), ("unusable_value", "have a value that cannot be compared")):
        found = {iri: detail for iri, (r, detail) in completeness.undecided.items() if r == reason}
        if found:
            reasons.append(reason)  # type: ignore[arg-type]
            details = f" ({', '.join(sorted(set(found.values()))[:3])})" if reason == "missing_value" else ""
            sentences.append(f"{len(found)} of {target_count} objects {what}{details}.")
    if completeness.not_evaluated:
        reasons.append("not_evaluated")
        sentences.append("Not everything was evaluated: " + "; ".join(completeness.not_evaluated) + ".")
    return reasons, " ".join(sentences)


@dataclass
class _ByRule:
    """The results of a run, object by object, where shape and rule logic agree (see the module text)."""

    failed: set[str] = field(default_factory=set)
    passed: set[str] = field(default_factory=set)
    not_applicable: set[str] = field(default_factory=set)
    either_way: set[str] = field(default_factory=set)
    """Passed, although it is unknown whether the rule applies: the requirement is met."""
    open: set[str] = field(default_factory=set)
    contradictions: list[str] = field(default_factory=list)
    reasons: list[UndecidedReason] = field(default_factory=list)
    sentences: list[str] = field(default_factory=list)


def _compare_with_rule(expected: dict[str, str], targets: list[str], reported: set[str], recheck: Recheck, completeness: Completeness,
                       conditions: list[str], unchecked: list[str], binding: bool) -> _ByRule:
    """`expected`: result of the rule logic per object. `conditions`: circumstances that neither shape nor logic can check, so no violation is certain.
    `unchecked`: demands of the rule that neither can check, so no object is known to comply. `binding`: a requirement, not a recommendation."""
    found = _ByRule()
    interrupted = bool(set(completeness.not_evaluated) - {NOTHING_APPLIED, NO_TARGET})
    for iri in sorted({*targets, *expected}):
        rule, silent = expected.get(iri, UNKNOWN), iri not in completeness.undecided and not interrupted
        if iri in reported:
            if rule in (FULFILLED, NOT_APPLICABLE, NOT_VIOLATED) and recheck.certain(iri):
                found.contradictions.append(iri)
            elif rule == VIOLATED and binding and not conditions and recheck.certain(iri):
                found.failed.add(iri)
        elif rule == VIOLATED and silent:
            found.contradictions.append(iri)
        elif rule == NOT_APPLICABLE:
            found.not_applicable.add(iri)
        elif rule in (FULFILLED, NOT_VIOLATED) and silent and iri in targets and not unchecked:
            found.passed.add(iri)
            if rule == NOT_VIOLATED:
                found.either_way.add(iri)
        else:
            found.open.add(iri)
    unsettled = {iri for iri in found.open if expected.get(iri, UNKNOWN) in (UNKNOWN, POSSIBLY_VIOLATED)}
    if unsettled:
        found.reasons.append("rule_open")
        found.sentences.append(f"For {len(unsettled)} of {len({*targets, *expected})} objects the twin does not settle whether the rule applies or is fulfilled.")
    if unchecked and any(expected.get(iri) in (FULFILLED, NOT_VIOLATED) for iri in found.open):
        found.reasons.append("rule_open")
        found.sentences.append(f"The twin does not record a part of what the rule requires: {'; '.join(unchecked)}.")
    if reported - found.failed and not binding:
        found.reasons.append("recommendation")
        found.sentences.append("The rule is a recommendation, so not following it is no breach.")
    return found


def undecided_run(rule: dict[str, Any], why: str, shacl_turtle: str, *, shape_id: str | None, cache_status: CacheStatus | None) -> ValidationFinding:
    """The result of a rule whose shape was stopped before it had one. It is no reason to discard the shape (`SHAPE_FAILURES`)."""
    citation, pdf_pages, element_ids = extract_rule_provenance(rule)
    return ValidationFinding(
        id=f"finding-{rule.get('id') or 'unknown-rule'}-stopped", ruleId=str(rule.get("id") or "unknown-rule"), title=_title(rule), citation=citation,
        status="needs_data", explanation=why, expected=_expected_summary(rule),
        provenance=FindingProvenance(pdfPages=pdf_pages, elementIds=element_ids, shapeId=shape_id, cacheStatus=cache_status, shaclTurtle=shacl_turtle,
                                     undecidedReasons=["not_evaluated"]))


def _title(rule: dict[str, Any]) -> str:
    return str((rule.get("classification") or {}).get("summary") or rule.get("text") or rule.get("title") or rule.get("id") or "unknown-rule")


def execute_shacl_for_rule(
    data_graph: Graph,
    shacl_turtle: str,
    rule: dict[str, Any],
    *,
    shape_id: str | None = None,
    cache_status: CacheStatus | None = None,
    shape_verified: bool = False,
    links: frozenset[Any] | None = None,
    expected: dict[str, str] | None = None,
    verification: ShapeVerification | None = None,
    settled_conditions: dict[str, str] | None = None,
) -> list[ValidationFinding]:
    """Run `pyshacl.validate` on the full Twin graph for one rule and return dual-provenance findings.

    Never raises for a bad shape: one rule must not end the run of the others. `shape_verified`: see
    `CachedShape.verified`; without it every result is `needs_data`. `links`: see `check_completeness`.

    A violation that rests on a value nobody recorded is no violation (`missing_values`). One of a shape with conditions the
    twin does not record is a possible violation, however well verified the shape is: nobody knows whether the rule applies.

    `expected`: the result of the rule logic per object, for a shape that was verified automatically. If the shape contradicts it for one
    object, the shape counts as unverified for the whole run (`shape_contradicts_rule`).

    `settled_conditions`: conditions the shape names as not recorded, but which do not leave a violation open (`shape_verification.read_conditions`). They
    count only together with `expected`, because the logic of the rule has to ask for them itself."""
    rule_id = str(rule.get("id") or "unknown-rule")
    title = _title(rule)
    citation, pdf_pages, element_ids = extract_rule_provenance(rule)
    wanted = _expected_summary(rule)

    def finding(suffix: str, status: ValidationStatus, explanation: str, *, observed: str | None = None,
                **provenance: Any) -> ValidationFinding:
        return ValidationFinding(
            id=f"finding-{rule_id}-{suffix}",
            ruleId=rule_id,
            title=title,
            citation=citation,
            status=status,
            explanation=explanation,
            observed=observed,
            expected=wanted,
            provenance=FindingProvenance(
                pdfPages=pdf_pages,
                elementIds=element_ids,
                shapeId=shape_id,
                cacheStatus=cache_status,
                verification=verification,
                **provenance,
            ),
        )

    shape_graph = Graph()
    try:
        shape_graph.parse(data=shacl_turtle, format="turtle")
    except Exception as exc:
        return [finding("parse-error", "needs_data", f"SHACL shape could not be parsed: {exc}",
                        shaclTurtle=shacl_turtle, undecidedReasons=["refused_shape"])]

    refused = refused_constructs(shape_graph)
    if refused:
        return [
            finding(
                "refused",
                "needs_data",
                f"The SHACL shape was not run: {'; '.join(refused)}.",
                shaclTurtle=shacl_turtle,
                undecidedReasons=["refused_shape"],
            )
        ]

    data_graph, shape_graph = with_exact_numbers(data_graph), with_exact_numbers(shape_graph)
    try:
        target_iris = find_shape_targets(data_graph, shape_graph)
    except TargetQueryError as exc:
        return [
            finding(
                "target-query-failed",
                "needs_data",
                f"The target query of the SHACL shape failed, so the rule was not checked: {exc}",
                shaclTurtle=shacl_turtle,
                shapeVerified=shape_verified,
                undecidedReasons=["target_query_failed"],
            )
        ]
    target_count = len(target_iris)
    if target_count == 0 and not expected:
        return [
            finding(
                "no-targets",
                "needs_data",
                "Anti-vacuous-pass guard: SHACL shape matched 0 target entities in this Digital Twin.",
                targetCount=0,
            )
        ]

    failure: str | None = None
    conforms, results = False, []
    try:
        conforms, results_graph, results_text = pyshacl.validate(
            data_graph=data_graph,
            shacl_graph=shape_graph,
            inference="none",
            abort_on_first=False,
            meta_shacl=False,
            advanced=True,
        )
        if isinstance(results_graph, Graph):
            results = list(results_graph.subjects(RDF.type, SH.ValidationResult))
            if not conforms and not results:
                failure = "pySHACL reported non-conformance without naming a violation"
        else:  # pySHACL returns some failures instead of raising them
            failure = str(results_text)
    except Exception as exc:
        failure = f"{type(exc).__name__}: {exc}"
    if failure is not None:
        return [
            finding(
                "execution-failed",
                "needs_data",
                f"The SHACL shape could not be executed, so the rule was not checked: {failure}",
                shaclTurtle=shacl_turtle,
                shapeVerified=shape_verified,
                undecidedReasons=["execution_failed"],
            )
        ]

    recheck = Recheck()
    if results:
        reported = {results_graph.value(res, SH.focusNode) for res in results}
        recheck = recheck_violations(data_graph, shape_graph, reported, links=links)
        results = [res for res in results if str(results_graph.value(res, SH.focusNode)) not in recheck.undecided]
        conforms = not results

    # Also next to a violation: a target without a value was not checked, and nothing else would say so.
    completeness = check_completeness(data_graph, shape_graph, links=links)
    conditions, unchecked = unrecorded_conditions(shape_graph), []
    if expected is not None and shape_verified and settled_conditions:
        unchecked = [c for c in conditions if settled_conditions.get(c) == "requirement"]
        conditions = [c for c in conditions if c not in settled_conditions]
    completeness.undecided |= {iri: ("missing_value", detail) for iri, detail in recheck.undecided.items()}
    for iri in {str(results_graph.value(res, SH.focusNode)) for res in results}:
        if recheck.certain(iri):  # what it lacks does not matter: it has a finding of its own
            completeness.undecided.pop(iri, None)
    by_rule: _ByRule | None = None
    if expected is not None and shape_verified:
        by_rule = _compare_with_rule(
            expected, target_iris, {str(results_graph.value(res, SH.focusNode)) for res in results}, recheck, completeness,
            conditions, unchecked, rule.get("modality") not in ("should", "should_not"))
        if by_rule.contradictions:
            why = f"The shape contradicts the rule for {_short(by_rule.contradictions[0])}, so it was not used for verdicts."
            unverified = execute_shacl_for_rule(
                data_graph, shacl_turtle, rule, shape_id=shape_id, cache_status=cache_status, links=links,
                verification=(verification or ShapeVerification(verified=False)).model_copy(update={"verified": False, "reasons": [why]}))
            for f in unverified:
                if f.provenance:
                    f.provenance.undecidedReasons.insert(0, "shape_contradicts_rule")
            return unverified
        completeness.undecided = {iri: known for iri, known in completeness.undecided.items() if iri in by_rule.open}
        completeness.not_evaluated = [w for w in completeness.not_evaluated if w not in (NOTHING_APPLIED, NO_TARGET)]
        target_iris = sorted({*target_iris, *expected})
        target_count = len(target_iris)
    reasons, open_points = _open_points(completeness, target_count)
    if by_rule is not None:
        reasons += by_rule.reasons
        open_points = " ".join([*filter(None, [open_points]), *by_rule.sentences])
    if results and (not recheck.done or recheck.inconclusive):
        reasons.append("not_evaluated")
    if results and conditions:
        reasons.append("condition_not_recorded")
    if not shape_verified:
        reasons.insert(0, "unverified_shape")
    run_provenance: dict[str, Any] = {
        "targetCount": target_count,
        "matchedEntityIris": target_iris[:MAX_LISTED_ENTITIES],
        "shaclTurtle": shacl_turtle,
        "shapeVerified": shape_verified,
        "undecidedReasons": reasons,
        # in the order of the targets, so that every listed target that stayed undecided is listed here too
        "undecidedEntityIris": [iri for iri in target_iris if iri in (by_rule.open if by_rule else completeness.undecided)][:MAX_LISTED_ENTITIES],
        "notApplicableEntityIris": [iri for iri in target_iris if by_rule and iri in by_rule.not_applicable][:MAX_LISTED_ENTITIES],
    }

    if by_rule is not None and conforms and not by_rule.open and not reasons:
        outside = f"The rule does not apply to {_objects(len(by_rule.not_applicable))}." if by_rule.not_applicable else ""
        if by_rule.passed:
            either = (f"For {_objects(len(by_rule.either_way))} the twin leaves open whether the rule applies, but the requirement is met anyway."
                      if by_rule.either_way else "")
            text = " ".join(filter(None, [f"{_objects(len(by_rule.passed)).capitalize()} checked: all fulfil the rule.", either, outside]))
            return [finding("pass", "pass", text, **run_provenance)]
        return [finding("not-applicable", "not_applicable", outside, **run_provenance)]
    if by_rule is not None and conforms:
        text = f"No violation found, but the rule is not decided for every object. {open_points}"
        if by_rule.passed:
            text += f" {_objects(len(by_rule.passed)).capitalize()} fulfil{'s' if len(by_rule.passed) == 1 else ''} the rule."
        return [finding("undecided", "needs_data", text, **run_provenance)]

    if conforms and not reasons:
        entities = "entity" if target_count == 1 else "entities"
        return [
            finding(
                "pass",
                "pass",
                f"All {target_count} matched Digital Twin {entities} satisfied the SHACL constraint.",
                **run_provenance,
            )
        ]
    if conforms:
        explanation = "No violation found, but compliance is not confirmed."
        if not shape_verified:
            explanation = "No violation found, but compliance is not confirmed: the generated SHACL shape has not been verified."
        return [finding("undecided", "needs_data", f"{explanation} {open_points}".strip(), **run_provenance)]

    only_if = f" Only a violation if the rule applies. The twin does not record: {'; '.join(conditions)}." if conditions else ""
    findings: list[ValidationFinding] = []
    for idx, res in enumerate(results, start=1):
        focus = results_graph.value(res, SH.focusNode)
        path = results_graph.value(res, SH.resultPath)
        val = results_graph.value(res, SH.value)
        msg = results_graph.value(res, SH.resultMessage)
        focus_str = str(focus) if focus is not None else None
        short_focus = (
            focus_str.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
            if isinstance(focus, URIRef) and focus_str
            else f"entity-{idx}"
        )
        certain = focus_str in by_rule.failed if by_rule is not None else shape_verified and not conditions and recheck.certain(focus_str or "")
        findings.append(
            finding(
                f"{short_focus}-{idx}",
                "fail" if certain else "needs_data",
                (str(msg) if msg is not None else "Digital Twin entity violated SHACL constraint.") + only_if
                + (f" {open_points}" if idx == 1 and open_points else ""),
                observed=str(val) if val is not None else None,
                focusNodeIri=focus_str,
                resultPath=str(path) if path is not None else None,
                unverifiedViolation=not certain,
                **(run_provenance if idx == 1 else {
                    k: run_provenance[k] for k in ("targetCount", "shapeVerified", "undecidedReasons")}),
            )
        )
    return findings
