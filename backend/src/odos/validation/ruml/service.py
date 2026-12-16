"""Asynchronous RUML validation runs for the ODOS application (Issue #145, phase 5). OPTIONAL, EXPERIMENTAL.

One run validates a Rule JSON 3.0 rule set (a document's approved rules, its unreviewed draft rules when explicitly asked for,
or an uploaded rule set; see `RuleSet`) against a
TerminusDB twin (documents as a JSON array) through an explicit external mapping (`odos-twin-mapping`, see mapping.py),
rule by rule with `run_ruml_validation` and the real engine. Nothing here is specific to a web framework: `router.py` turns
requests into `prepare(...)` calls and `RumlRunner` runs them in its own single worker, like the API's other background jobs.

Inputs are checked completely before a run is queued (`RumlInputError`, a 4xx answer): JSON syntax and size, the Rule JSON 3.0
schema, the twin's shape and limits, the mapping (`compile_mapping`; with a twin schema also `check_mapping`), the requested
rule ids and the engine (`engine_state`). During a run:
* an engine that is missing, too slow or answers something untrustworthy fails the whole run -- no partial result is shown
  as a validation result;
* a rule the converter cannot express is reported as not evaluated (its records say NEEDS_REVIEW); a rule whose generated
  document the engine rejects, or whose inputs do not fit, is reported as an execution error of that rule. Neither ever
  becomes a pass.
Unconfirmed mapping entries are withheld by the binding (their values stay unknown) and listed with the result.
A run in which no rule was evaluated (`RuleCounts.evaluated == 0`) is `inconclusive`: it says nothing about compliance, and its
`conclusionReason` says why (unsupported rules, a subject the mapping does not cover or whose mapping is unconfirmed, no twin
object of the subject, errors).
Runs and results are kept in memory (the newest `MAX_RUNS`), like jobs without database persistence."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from odos.rule_json import export_plan
from odos.rule_json.schemas import describe_schema_error, file_version, rule_set_validator
from odos.validation.ruml.binding import MAX_TWIN_BYTES, TwinBinding, TwinTooLarge, check_twin
from odos.validation.ruml.convert import CONVERTER_VERSION, _elements, canonical_sha256
from odos.validation.ruml.engine import ENV_BINARY, RumlCliEngine, RumlEngine
from odos.validation.ruml.gaps import GapCollector, GapReport
from odos.validation.ruml.errors import EngineProtocolError, EngineTimeout, EngineUnavailable, RumlError
from odos.validation.ruml.mapping import check_mapping, compile_mapping, parse_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.report import EngineProvenance, RumlEvaluationRecord
from odos.validation.shared.anchors import summarize_mapping
from odos.validation.shared.models import ValidationFinding, ValidationReport
from odos.validation.shared.report import build_validation_report

log = logging.getLogger("odos.validation.ruml.service")

MAX_RUNS = 20  # runs kept in memory; the oldest finished ones beyond this are forgotten
MAX_QUEUED = 3  # runs waiting for the worker at most
MAX_JSON_BYTES = 20_000_000  # a rules, mapping or schema file larger than this is refused
RunStatus = Literal["queued", "running", "completed", "failed"]
EngineStateName = Literal["available", "disabled", "unavailable"]
ENGINE_FAILURES = (EngineUnavailable, EngineTimeout, EngineProtocolError)


class RumlInputError(Exception):
    """An input the run cannot start with; `status` is the HTTP status the router answers with, `extra` further fields of
    the answer (e.g. the `exportPlan` a partial approved export needs confirmed)."""

    def __init__(self, code: str, message: str, *, status: int = 422, issues: list[dict] | None = None, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.issues, self.extra = code, message, status, issues or [], extra or {}


# ── engine state ──────────────────────────────────────────────────────────────────────────────────────────────────────

class EngineState(BaseModel):
    """`disabled`: no engine is configured (the standard ODOS setup); `unavailable`: one is configured but cannot be used
    (missing, not executable, or not the binary its build provenance describes); `available`: verified or unverified build."""

    state: EngineStateName
    reason: str | None = None
    provenance: EngineProvenance | None = None


def engine_state(engine: RumlEngine) -> EngineState:
    try:
        prov = engine.provenance() if hasattr(engine, "provenance") else None
    except EngineUnavailable as exc:
        configured = getattr(engine, "binary", None) is not None
        return EngineState(state="unavailable" if configured else "disabled", reason=str(exc))
    return EngineState(state="available", provenance=EngineProvenance(**prov) if prov else None)


# ── inputs ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _json(data: bytes, what: str, *, decimals: bool = False, limit: int = MAX_JSON_BYTES) -> object:
    if len(data) > limit:
        raise RumlInputError(f"invalid_{what}", f"The {what} file has {len(data)} bytes, more than the limit of {limit}.", status=413)
    try:
        return json.loads(data.decode("utf-8"), parse_float=Decimal if decimals else float)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RumlInputError(f"invalid_{what}", f"The {what} file is not valid UTF-8 JSON: {exc}.") from exc


@dataclass
class Source:
    """What the user chose, for display and the record: name, kind and a content hash."""

    kind: str
    name: str
    sha256: str
    jobId: str | None = None


RuleSet = Literal["approved", "draft", "upload"]
"""Which rules a run reads. `approved`: a document's accepted rules, from the rule review's approved export (including
accepted edits; rejected and pending rules are left out). `draft`: the document's `rules.json` as extracted, unreviewed
(experimental: an explicit choice, never a fallback). `upload`: a Rule JSON 3.0 file the user chose."""


@dataclass
class PreparedRun:
    rules: dict
    rule_set: RuleSet
    rule_ids: list[str]
    twin: list[dict]
    binding: TwinBinding
    mapping: dict
    rule_source: Source
    twin_source: Source
    mapping_source: Source
    schema_source: Source | None
    mapping_warnings: list[dict] = field(default_factory=list)
    # draft rules of a document: each rule's decision in Rule Review (accepted / rejected / pending), read only; None when
    # the decisions could not be read (then the page says so instead of counting)
    review_decisions: dict[str, str] | None = None


def review_counts(ruleset: dict, ids: list[str]) -> dict[str, int]:
    """How many of the run's rules are approved, reviewed, draft, or carry no review state at all."""
    counts = {"approved": 0, "reviewed": 0, "draft": 0, "unrecorded": 0}
    wanted = set(ids)
    for rule in ruleset.get("rules") or []:
        if rule.get("id") in wanted:
            status = (rule.get("review") or {}).get("status")
            counts[status if status in counts else "unrecorded"] += 1
    return counts


def decision_counts(decisions: dict[str, str], ids: list[str]) -> dict[str, int]:
    """How many of the run's draft rules Rule Review accepted, rejected or has not decided (`review.status` inside
    rules.json is the extraction's own field and says nothing about these decisions)."""
    counts = {"accepted": 0, "rejected": 0, "pending": 0}
    for rid in ids:
        state = decisions.get(rid, "pending")
        counts[state if state in counts else "pending"] += 1
    return counts


def prepare(*, rules: bytes, rules_name: str, rule_set: RuleSet, job_id: str | None, twin: bytes, twin_name: str,
            mapping: bytes, mapping_name: str, schema: bytes | None = None, schema_name: str | None = None,
            rule_ids: list[str] | None = None, review_decisions: dict[str, str] | None = None) -> PreparedRun:
    """Check every input completely; raise `RumlInputError` on the first unusable one."""
    ruleset = _json(rules, "rules")
    if not isinstance(ruleset, dict) or file_version(ruleset) != "3.0":
        raise RumlInputError("invalid_rules", "The rule source is not a Rule JSON 3.0 rule set (schemaVersion \"3.0\").")
    if rule_set == "approved" and not ruleset.get("rules"):
        raise RumlInputError("no_approved_rules", "No rule of this document is approved yet, so there is nothing to validate. "
                             "Accept rules in Rule Review, or choose the draft rules (experimental, unreviewed).")
    errors = sorted(rule_set_validator().iter_errors(ruleset), key=lambda e: list(e.absolute_path))
    if errors:
        raise RumlInputError("invalid_rules", f"The rule set does not match the Rule JSON 3.0 schema ({len(errors)} problems).",
                             issues=[{"severity": "error", "where": "/" + "/".join(map(str, e.absolute_path)),
                                      "message": describe_schema_error(e)} for e in errors[:10]])
    ids = [r["id"] for r in ruleset.get("rules") or []]
    if rule_ids:
        unknown = [r for r in rule_ids if r not in ids]
        if unknown:
            raise RumlInputError("invalid_request", f"The rule set has no rule {', '.join(unknown[:5])}.")
        ids = [r for r in ids if r in set(rule_ids)]
    if not ids:
        raise RumlInputError("invalid_rules", "The rule set has no rules to validate.")

    try:
        twin_data = check_twin(_json(twin, "twin", decimals=True, limit=MAX_TWIN_BYTES))
    except TwinTooLarge as exc:
        raise RumlInputError("invalid_twin", f"The {exc}.", status=413) from exc
    except ValueError as exc:
        raise RumlInputError("invalid_twin", f"The digital twin cannot be used: {exc}.") from exc

    mapping_data = _json(mapping, "mapping")
    if not isinstance(mapping_data, dict) or mapping_data.get("mappingFormat") != "odos-twin-mapping":
        raise RumlInputError("invalid_mapping", "The mapping is not an external twin mapping (mappingFormat \"odos-twin-mapping\").")
    try:
        parse_mapping(mapping_data)
        binding = compile_mapping(mapping_data)
    except (ValueError, KeyError, TypeError, RumlError) as exc:
        raise RumlInputError("invalid_mapping", f"The mapping cannot be used: {exc}") from exc
    warnings: list[dict] = []
    schema_source = None
    if schema is not None:
        schema_data = _json(schema, "schema")
        if not isinstance(schema_data, list):
            raise RumlInputError("invalid_schema", "A TerminusDB schema must be a JSON array of schema documents.")
        try:
            issues = check_mapping(mapping_data, schema_data, ruleset)
        except (ValueError, KeyError, TypeError) as exc:
            raise RumlInputError("invalid_schema", f"The twin schema cannot be read: {exc}") from exc
        found = [{"severity": i.severity, "where": i.where, "message": i.message} for i in issues]
        if any(i["severity"] == "error" for i in found):
            raise RumlInputError("invalid_mapping", "The mapping does not fit the twin schema or the rule set.", issues=found)
        warnings = found
        schema_source = Source("upload", schema_name or "schema.json", hashlib.sha256(schema).hexdigest())
    else:
        warnings.append({"severity": "warning", "where": "/", "message": "No twin schema was given: the mapping's classes, "
                         "properties and paths were not checked against it."})
    return PreparedRun(
        rules=ruleset, rule_set=rule_set, rule_ids=ids, twin=twin_data, binding=binding, mapping=mapping_data,
        rule_source=Source("upload" if rule_set == "upload" else "job", rules_name, canonical_sha256(ruleset), job_id),
        twin_source=Source("upload", twin_name, hashlib.sha256(twin).hexdigest()),
        mapping_source=Source("upload", mapping_name, binding.source_sha256 or canonical_sha256(mapping_data)),
        schema_source=schema_source, mapping_warnings=warnings,
        review_decisions=review_decisions if rule_set == "draft" else None)


# ── results ───────────────────────────────────────────────────────────────────────────────────────────────────────────

RuleOutcomeName = Literal["evaluated", "not_evaluated", "unmapped_subject", "unconfirmed_mapping", "no_twin_objects", "error"]
"""`evaluated`: the engine ran for at least one twin object. The others say why nothing was evaluated: the converter does
not support the rule (`not_evaluated`), the mapping says nothing about the rule's subject (`unmapped_subject`), the
subject's mapping is unconfirmed or too coarse, so its objects are only reported as needing data (`unconfirmed_mapping`),
the twin has no object of the subject (`no_twin_objects`), or the rule failed (`error`)."""


class RuleOutcome(BaseModel):
    """What happened to one rule of the run."""

    ruleId: str
    text: str | None = None
    src: list[str] = Field(default_factory=list)
    outcome: RuleOutcomeName
    reviewStatus: str | None = None  # the rule's own review.status (approved / reviewed / draft); None: not recorded
    reviewDecision: str | None = None  # draft rules only: Rule Review's decision (accepted / rejected / pending)
    notes: list[str] = Field(default_factory=list)  # the rule's ambiguities, as the converter read them
    records: int = 0
    unsupported: list[dict] = Field(default_factory=list)
    error: dict | None = None  # {code, message}
    rumlDocumentSha256: str | None = None


class MappingSummary(BaseModel):
    id: str | None = None
    name: str
    sha256: str
    confirmedFacts: int
    unconfirmed: dict[str, str] = Field(default_factory=dict)  # fact / evidence / action -> why it is withheld
    unconfirmedTypes: dict[str, str] = Field(default_factory=dict)  # twin class -> entity whose mapping is unconfirmed
    assumptions: dict[str, dict] = Field(default_factory=dict)  # key -> {status, risk, text}; open ones withhold their entries
    issues: list[dict] = Field(default_factory=list)  # check_mapping warnings, or the note that no schema was given
    # entities whose confirmed class mapping carries a reviewed ontology anchor (its review), and the partial ones: a
    # narrower class (skos:narrowMatch), so other kinds of the entity were not evaluated (`shared.anchors`)
    anchoredEntities: dict[str, dict] = Field(default_factory=dict)
    partialEntities: dict[str, str] = Field(default_factory=dict)


class RunInputs(BaseModel):
    ruleSource: dict
    twin: dict
    mapping: MappingSummary
    schema_: dict | None = Field(default=None, alias="schema")

    model_config = {"populate_by_name": True}


class RuleCounts(BaseModel):
    """The rules of a finished run by what happened to them; `evaluated` is what a conclusion may rest on."""

    total: int = 0
    evaluated: int = 0
    notEvaluated: int = 0
    unmappedSubject: int = 0
    unconfirmedMapping: int = 0
    noTwinObjects: int = 0
    error: int = 0


def count_rules(outcomes: list[RuleOutcome]) -> RuleCounts:
    n = lambda name: sum(1 for o in outcomes if o.outcome == name)  # noqa: E731
    return RuleCounts(total=len(outcomes), evaluated=n("evaluated"), notEvaluated=n("not_evaluated"), unmappedSubject=n("unmapped_subject"),
                      unconfirmedMapping=n("unconfirmed_mapping"), noTwinObjects=n("no_twin_objects"), error=n("error"))


def inconclusive_reason(rules: RuleCounts) -> str:
    """Why a run that evaluated no rule says nothing about compliance."""
    parts = [(rules.notEvaluated, "use constructs the converter does not support"),
             (rules.unmappedSubject, "have a subject the mapping does not cover"),
             (rules.unconfirmedMapping, "have a subject whose mapping is unconfirmed"),
             (rules.noTwinObjects, "have no object of their subject in the twin"),
             (rules.error, "failed")]
    why = "; ".join(f"{n} {text}" for n, text in parts if n)
    return f"No rule was evaluated by the engine ({why or 'no rule was selected'}). This is not a compliance result."


class RumlRun(BaseModel):
    """A run as the API reports it while it is queued, running or done."""

    id: str
    status: RunStatus
    experimental: bool = True
    createdAt: str
    startedAt: str | None = None
    finishedAt: str | None = None
    progress: dict = Field(default_factory=lambda: {"done": 0, "total": 0, "currentRule": None})
    inputs: RunInputs
    clock: str | None = None
    engine: EngineProvenance | None = None
    converterVersion: str = CONVERTER_VERSION
    error: dict | None = None  # {code, message} of a failed run
    counts: dict | None = None  # per RUML status, when completed
    rules: RuleCounts | None = None  # per outcome, when completed
    conclusion: Literal["conclusive", "inconclusive"] | None = None  # when completed; inconclusive: no rule was evaluated
    conclusionReason: str | None = None
    coverageNote: str | None = None  # a partial approved export: the accepted rules it left out were not validated
    # a run of a document's rules is saved with the document when it completes (see `odos.validation.workspace`):
    # True once saved, False with `saveError` when saving failed (the result is still shown, but not kept)
    saved: bool | None = None
    saveError: str | None = None


class RumlRunResult(BaseModel):
    """A completed run: the shared validation report (what the results page lists), and every RUML record with its
    evidence, the per-rule outcomes and the withheld mapping entries."""

    run: RumlRun
    report: ValidationReport
    records: list[RumlEvaluationRecord]
    rules: list[RuleOutcome]
    gaps: GapReport | None = None  # why rules could or could not be evaluated (see `gaps`)


PLAN_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def acknowledgement(value: str | None, rules_job_id: str | None, rule_set: str | None) -> str | None:
    """`acknowledgeExclusions` of a request: a person's confirmation of a partial approved export (the planSha256 they
    saw). Never made up here: passed on only as given, and only for a document's approved rules."""
    if not value:
        return None
    if not PLAN_SHA256.match(value):
        raise RumlInputError("invalid_request", "acknowledgeExclusions must be the planSha256 (64 hex digits) of the export plan.")
    if not rules_job_id or rule_set == "draft":
        raise RumlInputError("invalid_request", "acknowledgeExclusions applies to a document's approved rules only.")
    return value


def export_identity(ruleset: dict, rule_set: RuleSet) -> dict:
    """An approved export's identity (`exportSha256`, the `X-ODOS-Rules-SHA256` of the export) and the rule coverage it
    declares: `complete`, or `partial` with the accepted rules the export left out (they are not validated). Draft rules
    have neither; an uploaded file has them when it is an approved export."""
    if rule_set == "draft":
        return {}
    coverage = export_plan.coverage(ruleset)
    if rule_set == "upload" and coverage["status"] == "unknown":
        return {}
    return {"exportSha256": canonical_sha256(ruleset), "coverage": coverage}


def coverage_note(ruleset: dict) -> str | None:
    """What a partial approved export leaves out, said with every result: those accepted rules were not validated."""
    coverage = export_plan.coverage(ruleset)
    if coverage["status"] != "partial":
        return None
    left_out = [e["id"] for e in coverage.get("excludedRules") or []]
    shown = ", ".join(left_out[:10]) + (f" and {len(left_out) - 10} more" if len(left_out) > 10 else "")
    return (f"Partial approved export: {len(left_out)} accepted rule(s) were left out and not validated ({shown}). "
            "Nothing here says whether the twin complies with them.")


def summarize(prepared: PreparedRun) -> RunInputs:
    """What a run reads, as shown before and with its result: sources, sizes, hashes and the withheld mapping entries."""
    m = prepared.binding
    return RunInputs(
        ruleSource={**prepared.rule_source.__dict__, "ruleSet": prepared.rule_set, "rules": len(prepared.rule_ids),
                    "review": review_counts(prepared.rules, prepared.rule_ids),
                    **({"decisions": decision_counts(prepared.review_decisions, prepared.rule_ids)}
                       if prepared.review_decisions is not None else {}),
                    "document": (prepared.rules.get("document") or {}).get("id"),
                    **export_identity(prepared.rules, prepared.rule_set)},
        twin={**prepared.twin_source.__dict__, "objects": len(prepared.twin)},
        mapping=MappingSummary(id=m.source_id, name=prepared.mapping_source.name, sha256=prepared.mapping_source.sha256,
                               confirmedFacts=len(m.facts), unconfirmed=dict(m.unconfirmed), unconfirmedTypes=dict(m.unconfirmed_types),
                               assumptions={k: {"status": a.get("status"), "risk": a.get("risk"), "text": a.get("text")}
                                            for k, a in (prepared.mapping.get("assumptions") or {}).items()},
                               issues=prepared.mapping_warnings, **summarize_mapping(prepared.mapping)),
        schema=prepared.schema_source.__dict__ if prepared.schema_source else None)


CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def parse_clock(value: str | None) -> str | None:
    """An explicit reference time for the engine (`YYYY-MM-DDTHH:MM:SSZ`), for a reproducible run; None: the run's start."""
    if not value:
        return None
    try:
        if not CLOCK.match(value):
            raise ValueError
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise RumlInputError("invalid_request", "The reference time must be given as YYYY-MM-DDTHH:MM:SSZ (UTC).") from exc
    return value


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _citation(src: list[str]) -> str | None:
    return ", ".join(src) if src else None


def execute(prepared: PreparedRun, engine: RumlEngine, on_rule: Callable[[int, str], None] = lambda i, r: None
            ) -> tuple[ValidationReport, list[RumlEvaluationRecord], list[RuleOutcome], GapReport]:
    """Validate every requested rule. Engine failures propagate (the run fails); a rule's own failure is its outcome."""
    by_id = {r["id"]: r for r in prepared.rules["rules"]}
    findings: list[ValidationFinding] = []
    records: list[RumlEvaluationRecord] = []
    outcomes: list[RuleOutcome] = []
    gaps = GapCollector(prepared)
    for i, rule_id in enumerate(prepared.rule_ids):
        on_rule(i, rule_id)
        rule = by_id[rule_id]
        # `src`: strings or {"element", "role"} objects in Rule JSON 3.0; the element ids, as the converter reads them
        base = {"ruleId": rule_id, "text": rule.get("text"), "src": _elements(rule.get("src")),
                "reviewStatus": (rule.get("review") or {}).get("status"),
                "reviewDecision": (prepared.review_decisions or {}).get(rule_id, "pending")
                if prepared.review_decisions is not None else None}
        try:
            result = run_ruml_validation(prepared.rules, rule_id, prepared.twin, prepared.binding, engine,
                                         twin_name=prepared.twin_source.name, rule_source_name=prepared.rule_source.name)
        except ENGINE_FAILURES:
            raise
        except (RumlError, ValueError) as exc:
            log.warning("RUML rule %s could not be evaluated: %s", rule_id, type(exc).__name__)
            outcomes.append(RuleOutcome(**base, outcome="error", error={"code": type(exc).__name__, "message": str(exc)}))
            continue
        conv = result.conversion
        for f in result.report.findings:
            findings.append(f.model_copy(update={"citation": f.citation or _citation(base["src"])}))
        records += result.records
        if not conv.supported:
            outcome: RuleOutcomeName = "not_evaluated"
        elif result.requests:
            outcome = "evaluated"
        elif result.records:  # every object of the subject was only reported as needing data
            outcome = "unconfirmed_mapping"
        else:
            outcome = "no_twin_objects" if prepared.binding.maps_subject(prepared.rules.get("entities") or {}, conv.subject) else "unmapped_subject"
        gaps.add_rule(rule_id, conv, result, outcome)
        outcomes.append(RuleOutcome(**base, outcome=outcome, records=len(result.records), rumlDocumentSha256=conv.document_sha256,
                                    notes=conv.notes,
                                    unsupported=[{"pointer": u.pointer, "construct": u.construct, "reason": u.reason} for u in conv.unsupported]))
    rules_with_findings = len({f.ruleId for f in findings})
    report = build_validation_report(prepared.twin_source.name, prepared.rule_source.name, findings, total_rules=rules_with_findings)
    return report, records, outcomes, gaps.report()


# ── runner ────────────────────────────────────────────────────────────────────────────────────────────────────────────

class RumlRunner:
    """The run registry and its single worker. `engine_factory` builds the engine for a run (tests pass a fake)."""

    def __init__(self, engine_factory: Callable[[], RumlEngine] = RumlCliEngine):
        self.engine_factory = engine_factory
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="odos-ruml")
        self._lock = threading.Lock()
        self._runs: dict[str, RumlRun] = {}
        self._results: dict[str, RumlRunResult] = {}

    def state(self) -> EngineState:
        try:
            engine = self.engine_factory()
        except EngineUnavailable as exc:
            return EngineState(state="unavailable", reason=str(exc))
        return engine_state(engine)

    def require_engine(self) -> EngineState:
        state = self.state()
        if state.state != "available":
            message = ("The RUML engine is not enabled in this ODOS installation (set " + ENV_BINARY + ", e.g. with "
                       "compose.ruml.yml)." if state.state == "disabled" else f"The RUML engine is unavailable: {state.reason}")
            raise RumlInputError(f"engine_{state.state}", message, status=503)
        return state

    def submit(self, prepared: PreparedRun, clock: str | None = None,
               on_finish: Callable[[RumlRunResult], None] | None = None) -> RumlRun:
        """Queue a run. `on_finish(result)` is called with the completed result before the run reports `completed`
        (the caller saves it); its failure is recorded on the run (`saveError`), never turned into a run failure."""
        self.require_engine()
        run = RumlRun(id=uuid.uuid4().hex, status="queued", createdAt=_now(), inputs=summarize(prepared), clock=clock,
                      coverageNote=coverage_note(prepared.rules) if prepared.rule_set != "draft" else None,
                      progress={"done": 0, "total": len(prepared.rule_ids), "currentRule": None})
        with self._lock:
            if sum(1 for r in self._runs.values() if r.status in ("queued", "running")) > MAX_QUEUED:
                raise RumlInputError("busy", "Too many RUML validations are waiting; try again when one has finished.", status=429)
            self._runs[run.id] = run
            self._forget_old()
        self._executor.submit(self._run, run.id, prepared, on_finish)
        return run.model_copy(deep=True)

    def get(self, run_id: str) -> RumlRun | None:
        with self._lock:
            run = self._runs.get(run_id)
            return run.model_copy(deep=True) if run else None

    def result(self, run_id: str) -> RumlRunResult | None:
        with self._lock:
            return self._results.get(run_id)

    def list(self) -> list[RumlRun]:
        with self._lock:
            return [r.model_copy(deep=True) for r in sorted(self._runs.values(), key=lambda r: r.createdAt, reverse=True)]

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _forget_old(self) -> None:
        done = [r for r in sorted(self._runs.values(), key=lambda r: r.createdAt) if r.status in ("completed", "failed")]
        for r in done[: max(0, len(self._runs) - MAX_RUNS)]:
            self._runs.pop(r.id, None)
            self._results.pop(r.id, None)

    def _update(self, run_id: str, **changes) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                for k, v in changes.items():
                    setattr(run, k, v)

    def _run(self, run_id: str, prepared: PreparedRun, on_finish: Callable[[RumlRunResult], None] | None = None) -> None:
        started = _now()
        with self._lock:
            requested = self._runs[run_id].clock if run_id in self._runs else None
        clock = requested or started
        self._update(run_id, status="running", startedAt=started, clock=clock)
        try:
            engine = self.engine_factory()
            if hasattr(engine, "clock"):
                engine.clock = clock
            built = engine.provenance() if hasattr(engine, "provenance") else None
            self._update(run_id, engine=EngineProvenance(**built) if built else None)
            total = len(prepared.rule_ids)
            report, records, outcomes, gap_report = execute(prepared, engine, lambda i, r: self._update(
                run_id, progress={"done": i, "total": total, "currentRule": r}))
        except ENGINE_FAILURES as exc:
            log.warning("RUML run %s failed: %s", run_id, type(exc).__name__)
            self._update(run_id, status="failed", finishedAt=_now(), error={"code": "engine_" + type(exc).__name__, "message": str(exc)})
            return
        except Exception as exc:  # a defect: reported as a failure, never as a result
            log.exception("RUML run %s failed", run_id)
            self._update(run_id, status="failed", finishedAt=_now(), error={"code": "internal_error", "message": type(exc).__name__})
            return
        counts: dict[str, int] = {}
        for r in records:
            counts[r.status] = counts.get(r.status, 0) + 1
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:  # forgotten meanwhile
                return
            run.progress = {"done": len(prepared.rule_ids), "total": len(prepared.rule_ids), "currentRule": None}
            run.counts = counts
            run.rules = count_rules(outcomes)
            run.conclusion = "conclusive" if run.rules.evaluated else "inconclusive"
            run.conclusionReason = None if run.rules.evaluated else inconclusive_reason(run.rules)
            run.finishedAt = _now()
            done = run.model_copy(deep=True, update={"status": "completed"})
        result = RumlRunResult(run=done, report=report, records=records, rules=outcomes, gaps=gap_report)
        if on_finish is not None:  # saved before the run reports completed, so a client that sees it can reopen it
            result.run.saved = True  # what is kept says it is kept
            try:
                on_finish(result)
            except Exception as exc:  # noqa: BLE001 - the result stays valid; only keeping it failed
                log.exception("RUML run %s could not be saved", run_id)
                result.run.saved, result.run.saveError = False, f"{type(exc).__name__}: {exc}"
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return
            if on_finish is not None:
                run.saved, run.saveError = result.run.saved, result.run.saveError
            run.status = "completed"  # last: clients poll for it
            self._results[run_id] = result
