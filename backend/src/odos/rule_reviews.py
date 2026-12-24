"""Human review of extracted rules: requests, validation, the state of a job's rules and the approved export.

The extracted `rules.json` is the model's artifact and is never written here: review decisions are events in the
database (`odos.rule_review_repository`), bound to one extraction (`extractionId`) and to the hash of the original record.
A decision applies to the exact record that was decided on; an edit returns the rule to `pending`, so an acceptance never
survives a change of content. Automated checks (`verification`) are advisory and never set a decision.

A rule shares facts, scopes, definitions and other rules with its Rule JSON 3.0 rule set, so its decision is bound to a
dependency hash (`odos.rule_json.review`) stored in the event's `rule_sha256`: an acceptance or rejection whose hash no
longer matches the effective rule set is shown as `pending` with `stale: true`, and the event history stays as it was.
`ruleSha256` in the entry is the hash of the original record, the client's concurrency token. Scopes are reviewed the
same way (`scope:<id>`). A job whose rules are still Rule JSON 2.0 is not reviewed: it needs a new extraction
(`LEGACY_RULES`); its decisions stay in the database.

Nothing here puts rule text, reviewer names or reasons into a log or an error message beyond what the caller sent."""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import re
import threading
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from odos import rule_review_repository as repo
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.rule_json import classification
from odos.rule_json import export_plan
from odos.rule_json import model as rule_model
from odos.rule_json import review as review3
from odos.rule_json import schemas as rule_json_schemas
from odos.rule_json.schemas import describe_schema_error

CRITERIA_VERSION = 1  # of `verification`: only "flagged" and "unverified" exist until the criteria are calibrated
MAX_EDIT_BYTES = 200_000
NOT_INITIALISED = ("Review storage is not initialised: apply backend/db/002_rule_reviews.sql to the database "
                   "(see Documentation/database-poc.md).")
NEEDS_DATABASE = "Review decisions need the database: start the backend with ODOS_DATABASE_ENABLED=1."
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
LEGACY_RULES = ("The rules of this job were extracted as Rule JSON 2.0, which ODOS no longer reads. Extract the rules "
                "again to review them: the new extraction replaces them and keeps a copy of the old rules with the run. "
                "Earlier review decisions stay in the review history; none is carried to the new rules.")

Action = Literal["accept", "reject", "edit", "reset"]
# What a rejection says (backend/db/005_rule_review_rejection.sql). `extraction_error`: the record is wrong; for a
# derogation the exception still applies in the law, so the requirements it changes are not exported without it.
# `not_applicable` (derogations only, with a reason): the exception does not apply; they are exported without it.
Rejection = Literal["extraction_error", "not_applicable"]
DECISION_OF: dict[str, str] = {"accept": "accepted", "reject": "rejected", "edit": "pending", "reset": "pending"}


class ReviewRequest(BaseModel):
    """Body of `POST /api/jobs/{id}/rule-reviews`: one event on one rule of the job's current rules.json."""

    model_config = {"extra": "forbid"}
    ruleId: str = Field(min_length=1, max_length=300)
    extractionId: str = Field(min_length=1, max_length=120)
    expectedRuleSha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expectedLastEventId: int = Field(ge=0)  # the rule's latest event the client saw; 0 = none
    action: Action
    reviewer: str  # self-declared name, not authenticated
    reason: str | None = Field(default=None, max_length=2000)
    editedRule: dict | None = None
    rejection: Rejection | None = None  # only with reject; default extraction_error

    @field_validator("reviewer")
    @classmethod
    def _reviewer(cls, v: str) -> str:
        v = v.strip()
        if not 1 <= len(v) <= 100 or CONTROL_CHARS.search(v):
            raise ValueError("The reviewer name must be 1 to 100 characters without control characters.")
        return v

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str | None) -> str | None:
        return (v.strip() or None) if v is not None else None

    @model_validator(mode="after")
    def _combination(self) -> ReviewRequest:
        if self.action == "reject" and not self.reason:
            raise ValueError("A reason is required to reject a rule.")
        if self.action == "edit" and self.editedRule is None:
            raise ValueError("editedRule is required for the action 'edit'.")
        if self.editedRule is not None and self.action not in ("edit", "accept"):
            raise ValueError("editedRule is allowed only for edit or explicit save-and-accept.")
        if self.rejection is not None and self.action != "reject":
            raise ValueError("rejection is allowed only with the action 'reject'.")
        if self.action == "reject" and self.rejection is None:
            self.rejection = "extraction_error"
        return self


def canonical_sha256(rule: dict) -> str:
    """Hash of a record independent of key order and formatting."""
    return hashlib.sha256(json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def require_storage(persistent: bool) -> None:
    """503 unless the database is on and has the review table."""
    if not persistent:
        raise HTTPException(503, NEEDS_DATABASE)
    try:
        ok = repo.table_exists()
    except Exception:  # noqa: BLE001 - psycopg.Error and a missing configuration alike: the caller maps the message
        raise HTTPException(503, "The ODOS database is not available. Check that PostgreSQL is running and try again.") from None
    if not ok:
        raise HTTPException(503, NOT_INITIALISED)


def load_rules(directory: Path) -> tuple[str, dict[str, dict]]:
    """The extraction ID and the original records (by ID, in file order) of the job's rules.json."""
    extraction_id, _, by_id = load_ruleset(directory)
    return extraction_id, by_id


def load_ruleset(directory: Path) -> tuple[str, dict | list, dict[str, dict]]:
    """`load_rules` plus the whole file (a rule's meaning depends on the rest of its rule set). 409 for a Rule JSON 2.0
    file (`LEGACY_RULES`)."""
    path = directory / RULE_JSON
    if not path.is_file():
        raise HTTPException(404, "No rules were extracted for this job.")
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "The rules of this job cannot be read.") from None
    rules = data.get("rules") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(rules, list):
        raise HTTPException(422, "The rules of this job cannot be read.")
    if rule_json_schemas.file_version(data) != rule_json_schemas.VERSION:
        raise HTTPException(409, LEGACY_RULES if rule_json_schemas.file_version(data) == "2.0"
                            else "The rules of this job are not a Rule JSON 3.0 rule set.",
                            headers={"X-ODOS-Error": "legacy_rule_json"})
    generated = data.get("_generation", {}).get("generatedAt") if isinstance(data, dict) and isinstance(data.get("_generation"), dict) else None
    extraction_id = generated if isinstance(generated, str) and generated else "sha256:" + hashlib.sha256(raw).hexdigest()
    by_id: dict[str, dict] = {}
    for rule in rules:
        if isinstance(rule, dict) and isinstance(rule.get("id"), str) and rule["id"] not in by_id:
            by_id[rule["id"]] = rule
    return extraction_id, data, by_id


MAX_ISSUES = 6


class ExportBlocked(Exception):
    """Accepted rules (or scopes) that cannot be exported as a self-contained rule set: nothing is exported, and nothing
    is silently left out. `plan` is the export plan; `needs_acknowledgement`: a partial export is possible, but only
    when the reviewer confirms exactly this plan."""

    def __init__(self, invalid: list[dict], plan: export_plan.ExportPlan | None = None, needs_acknowledgement: bool = False):
        self.invalid = invalid
        self.plan = plan
        self.needs_acknowledgement = needs_acknowledgement
        super().__init__(f"{len(invalid)} accepted rule(s) cannot be exported as a self-contained Rule JSON 3.0 set")


class PlanChanged(Exception):
    """The acknowledged export plan is no longer the current one (a decision or the rules changed meanwhile)."""

    def __init__(self, plan: export_plan.ExportPlan):
        self.plan = plan
        super().__init__("the export plan changed since it was acknowledged")


def _entry(rule: dict, event: dict | None, issues: list[str]) -> dict:
    """The fields every review entry has; `_RuleSet.entry` and `scope_entry` add what depends on the rule set."""
    edited = event["edited_rule"] if event else None
    return {
        "ruleSha256": canonical_sha256(rule),
        "state": event["decision"] if event else "pending",
        "edited": edited is not None,
        "lastEventId": event["id"] if event else 0,
        "reviewer": event["reviewer"] if event else None,
        "reason": event["reason"] if event else None,
        "at": event["created_at"].isoformat() if event else None,
        # what the rejection says (None unless rejected; a rejection recorded before the distinction is an error)
        "rejection": (event.get("rejection") or "extraction_error") if event and event["decision"] == "rejected" else None,
        "effectiveRule": edited,
        "validity": {"valid": not issues, "issues": issues},
    }


def effective_events(document_id: str, directory: Path, extraction_id: str, rules: dict) -> dict:
    """Carry exact prior decisions on rules and scopes into a later extraction; new events override them.

    Synthetic baseline IDs are zero, so append_event's optimistic concurrency
    check starts at zero for the new extraction. No new approval is invented.
    """
    raw = json.loads((directory / RULE_JSON).read_text(encoding="utf-8"))
    carried = raw.get("_generation", {}).get("carriedReviews", {}) if isinstance(raw, dict) else {}
    records = {**rules, **{review3.scope_key(i): s for i, s in review3.scopes_by_id(raw).items()}} if carried else rules
    events = {}
    for rule_id, entry in carried.items():
        if rule_id not in records or entry.get("ruleSha256") != canonical_sha256(records[rule_id]):
            continue
        if entry.get("state") not in ("accepted", "pending", "rejected"):
            continue
        if not entry.get("at"):
            continue
        events[rule_id] = {"id": 0, "decision": entry["state"], "edited_rule": entry.get("effectiveRule"),
            "reviewer": entry.get("reviewer"), "reason": entry.get("reason"),
            "rejection": entry.get("rejection") if entry.get("rejection") in ("extraction_error", "not_applicable") else None,
            "created_at": datetime.fromisoformat(entry["at"]),
            # the decision stays bound to the dependency hash it was made on (none recorded: it is stale)
            "rule_sha256": entry.get("dependencySha256")}
    events.update(repo.latest_events(document_id, extraction_id))
    return events


def review_state(document_id: str, directory: Path) -> dict:
    """The review state of every rule and scope of the job's current rules.json."""
    extraction_id, data, rules = load_ruleset(directory)
    events = effective_events(document_id, directory, extraction_id, rules)
    ruleset = _RuleSet(data, events, *_read_legal(directory))
    entries = {rule_id: ruleset.entry(rule, events.get(rule_id)) for rule_id, rule in rules.items()}
    counts = {state: sum(e["state"] == state for e in entries.values()) for state in ("pending", "accepted", "rejected")}
    counts["edited"] = sum(e["edited"] for e in entries.values())
    counts["stale"] = sum(e["stale"] for e in entries.values())
    blocking = [rid for rid, e in entries.items() if e["state"] == "accepted" and not e["validity"]["valid"]]
    invalid = sum(not e["validity"]["valid"] for e in entries.values())
    set_issues = ruleset.set_issues()
    scopes = ruleset.scope_entries(data, events)
    scope_counts = {state: sum(e["state"] == state for e in scopes.values()) for state in ("pending", "accepted", "rejected")}
    scope_counts["stale"] = sum(e["stale"] for e in scopes.values())
    scope_counts["unresolvedExclusions"] = sum(len(e["unresolvedExclusions"]) for e in scopes.values())
    scope_blocking = [b["id"] for b in ruleset.scope_blockers(entries, scopes)]
    plan = _plan(ruleset, entries, scopes, events, extraction_id)
    ruleset.annotate_dependents(entries, plan)
    summary = plan.summary()
    # the identity the approved export will have (null when nothing can be exported): a consumer can align exactly it
    summary["exportSha256"] = export_sha256(_approved_document(plan, data, entries, scopes, extraction_id)) if plan.built else None
    return {"extractionId": extraction_id, "schemaVersion": rule_json_schemas.VERSION, "criteriaVersion": CRITERIA_VERSION,
            "counts": counts, "rules": entries, "setIssues": set_issues, "scopes": scopes, "scopeCounts": scope_counts,
            # the analytics of the effective rule set: after correction, merge and human edits, never of the drafts
            "classCounts": classification.counts(list(entries.values())),
            # the export plan: the same computation the approved export makes (readiness is never computed elsewhere)
            "export": {"accepted": counts["accepted"], "invalid": invalid, "blockedBy": blocking, "blockedByScopes": scope_blocking,
                       **summary},
            "earlierExtractionEvents": repo.earlier_event_count(document_id, extraction_id)}


def record_review(document_id: str, directory: Path, request: ReviewRequest) -> dict:
    """Validate the request against the job's current rules.json and append the event; returns the rule's new entry."""
    extraction_id, data, rules = load_ruleset(directory)
    if request.ruleId.startswith(review3.SCOPE_PREFIX):
        return _record_scope_review(document_id, directory, extraction_id, data, rules, request)
    original = rules.get(request.ruleId)
    if original is None:
        raise HTTPException(404, "Unknown rule.")
    if request.extractionId != extraction_id or request.expectedRuleSha256 != canonical_sha256(original):
        raise HTTPException(409, "The rules of this job changed since they were loaded. Reload the page.")
    events = effective_events(document_id, directory, extraction_id, rules)
    return _record_rule_review(document_id, directory, extraction_id, data, rules, events, request)


def rule_history(document_id: str, directory: Path, rule_id: str) -> list[dict]:
    """The audit trail of one rule ID, oldest first, across all extractions of the document."""
    _, data, rules = load_ruleset(directory)
    events = repo.history(document_id, rule_id)
    known = rule_id in rules or (rule_id.startswith(review3.SCOPE_PREFIX)
                                 and rule_id[len(review3.SCOPE_PREFIX):] in review3.scopes_by_id(data))
    if not known and not events:
        raise HTTPException(404, "Unknown rule.")
    return [{"id": e["id"], "extractionId": e["extraction_id"], "action": e["action"], "decision": e["decision"],
             "reviewer": e["reviewer"], "reason": e["reason"], "at": e["created_at"].isoformat(),
             "edited": e["edited_rule"] is not None, "ruleSha256": e["rule_sha256"],
             "rejection": (e.get("rejection") or "extraction_error") if e["decision"] == "rejected" else None} for e in events]


def approved_export(document_id: str, directory: Path, acknowledge: str | None = None) -> dict:
    """The accepted rules as a self-contained Rule JSON 3.0 rule set: with every fact, entity, scope, definition and
    referenced rule they need, and no reference to a rule the export does not contain. Each exported rule has
    `review.status: "approved"`; rejected and pending rules are left out, and a decision that went stale is not an
    acceptance. Built on request from the export plan (`odos.rule_json.export_plan`); rules.json is not modified.

    When every accepted rule can be exported, the export is made as before. When only some can, nothing is exported
    unless `acknowledge` is the `planSha256` of the current plan (the reviewer confirmed exactly which rules are left
    out); the export then says so in `_generation.review.coverage`. Otherwise `ExportBlocked`, or `PlanChanged` when
    the acknowledged plan is not the current one."""
    extraction_id, data, rules = load_ruleset(directory)
    events = effective_events(document_id, directory, extraction_id, rules)
    ruleset = _RuleSet(data, events, *_read_legal(directory))
    entries = {rule_id: ruleset.entry(rule, events.get(rule_id)) for rule_id, rule in rules.items()}
    scopes = ruleset.scope_entries(data, events)
    plan = _plan(ruleset, entries, scopes, events, extraction_id)
    if plan.status == "blocked":
        raise ExportBlocked(plan.problems(), plan)
    if plan.status == "partial":
        if acknowledge is None:
            raise ExportBlocked(plan.problems(), plan, needs_acknowledgement=True)
        if acknowledge != plan.sha256:
            raise PlanChanged(plan)
    # never an approval that was not given: every exported rule is a current acceptance of a valid rule
    current = {rid for rid, e in entries.items() if e["state"] == "accepted" and e["validity"]["valid"]}
    out = _approved_document(plan, data, entries, scopes, extraction_id)
    exported = [r.get("id") for r in out["rules"]]
    if not set(exported) <= current or exported != plan.exportable or any((r.get("review") or {}).get("status") != "approved" for r in out["rules"]):
        raise RuntimeError("the approved export does not match its export plan")  # a defect of ODOS, never exported
    return out


def _approved_document(plan: export_plan.ExportPlan, data: dict | list, entries: dict, scopes: dict, extraction_id: str) -> dict:
    """The approved export of a plan that is not blocked, exactly as it is served. Deterministic: the same rules and the
    same review state give the same document, byte for byte as canonical JSON (`export_sha256`), however often and
    whenever it is exported. So nothing in it is the time of the download: `reviewedAt` is the time of the latest review
    decision of the extraction, and a new decision, another plan, other rules or other provenance give another document.
    The source's ontology-mapping provenance (`_generation.ontologyMapping`, with its `mappingSetId`) is carried over."""
    built = plan.built
    if built is None:  # a plan that is not blocked always carries its export
        raise RuntimeError("the export plan has no export")
    out = {k: v for k, v in built["ruleset"].items() if k != "_generation"}
    raw = data.get("_generation") if isinstance(data, dict) else None
    source: dict = raw if isinstance(raw, dict) else {}
    decided = [e["at"] for e in (*entries.values(), *scopes.values()) if e.get("at")]
    origins = sorted({(r.get("review") or {}).get("origin") or "unknown" for r in out["rules"]})
    out["_generation"] = {"origin": "human-accepted", "ruleOrigins": origins, **(
        {"ontologyMapping": copy.deepcopy(source["ontologyMapping"])} if isinstance(source.get("ontologyMapping"), dict) else {}), "review": {
        "extractionId": extraction_id, "reviewedAt": max(decided, key=_instant) if decided else None,
        "source": "human-accepted", "count": len(out["rules"]), "dependencySha256": built["dependencySha256"],
        "droppedReferences": built["droppedReferences"],
        "coverage": plan.coverage(acknowledged=plan.status == "partial"),
        # requirements exported without an exception, each with the reviewer's decision that it does not apply
        **({"omittedDerogations": plan.omitted_derogations} if plan.omitted_derogations else {}),
        **({"projectedDerogations": built["projectedDerogations"]} if built.get("projectedDerogations") else {}),
        **({"applicabilityNotSelected": built["applicabilityNotSelected"]} if built.get("applicabilityNotSelected") else {}),
        **({"scopeUnreached": built["scopeUnreached"]} if built.get("scopeUnreached") else {}),
        "scopes": {key[len(review3.SCOPE_PREFIX):]: {"state": e["state"], "reviewer": e["reviewer"], "at": e["at"], "reason": e["reason"],
                                                     "edited": e["edited"], "unresolvedExclusions": e["unresolvedExclusions"],
                                                     "unresolvedCondition": e["unresolvedCondition"],
                                                     "openFindings": sorted({f["code"] for f in e["findings"] if f["category"] in REVIEW_FINDINGS}),
                                                     "dependencySha256": e["dependencySha256"]}
                   for key, e in scopes.items() if key[len(review3.SCOPE_PREFIX):] in {s.get("id") for s in out.get("scopes", [])}},
        "sourceGeneration": {k: v for k, v in source.items() if k in ("runId", "generatedAt", "modelId", "promptVersion", "origin")}}}
    return out


def _instant(at: str) -> datetime:
    return datetime.fromisoformat(at)


def export_sha256(document: dict) -> str:
    """The identity of an approved export: SHA-256 of the whole document as canonical JSON (sorted keys, separators `,`
    and `:` without spaces, UTF-8 without ASCII escaping), `_generation` included; the convention the rule alignment
    (`ruleSet.sha256`) and its consumer use."""
    return canonical_sha256(document)


def _plan(ruleset: _RuleSet, entries: dict, scopes: dict, events: dict, extraction_id: str) -> export_plan.ExportPlan:
    """The export plan of the job's rules: the one computation behind the review state's readiness and the export."""
    by_id = rule_model.rules_by_id(ruleset.ruleset)
    records = {}
    for rule_id, entry in entries.items():
        if entry["state"] != "accepted" or not entry["validity"]["valid"]:
            continue
        event = events[rule_id]
        record = copy.deepcopy(by_id[rule_id])
        review = record.setdefault("review", {})
        review["status"] = "approved"
        review["notes"] = [*review.get("notes", []), f"Approved by {event['reviewer']} on {event['created_at'].date().isoformat()} (ODOS review)."]
        records[rule_id] = record
    blockers = ruleset.scope_blockers(entries, scopes)
    blocks: dict[str, list[tuple[str, str]]] = {}
    for b in blockers:
        for rid in ruleset.governed.get(b["id"][len(review3.SCOPE_PREFIX):], []):
            if (entries.get(rid) or {}).get("state") == "accepted":
                blocks.setdefault(rid, []).append((b["id"], b["issues"][0]))
    return export_plan.plan(ruleset.ruleset, entries, records, extraction_id=extraction_id, scope_blocks=blocks,
                            scope_blockers=blockers, set_issues=ruleset.set_issues(), parent_of=ruleset.parent_of,
                            legal=ruleset.legal, waived=ruleset.waived(), graph=ruleset.graph, hashes=ruleset.hashes)


# ── the effective rule set ────────────────────────────────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=8192)
def _record_schema_issues(record_json: str) -> tuple[str, ...]:
    """The schema errors of one record (as approved), by its canonical JSON: a pure function of the record's content, so
    it is cached across requests (it was the largest part of every review state); another record is another key."""
    errors = sorted(rule_json_schemas.rule_validator().iter_errors(json.loads(record_json)), key=lambda e: [str(p) for p in e.absolute_path])
    return tuple(describe_schema_error(e) for e in errors)


REVIEW_FINDINGS = ("human_review", "potential_issue", "source_mismatch")
MAX_FINDINGS = 12


def _legal(directory: Path) -> dict | None:
    """The job's Legal JSON (for source checks and the element hierarchy of derogation targets), if it is readable."""
    return _read_legal(directory)[0]


def _read_legal(directory: Path) -> tuple[dict | None, str]:
    """`_legal` and a key of its content (SHA-256 of the file's bytes; "none" without a readable Legal JSON)."""
    path = directory / LEGAL_JSON
    if not path.is_file():
        return None, "none"
    raw = path.read_bytes()
    try:
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    except ValueError:
        return None, "none"


class _Derived:
    """What is derived from the content of an effective rule set alone, never from a review decision: the validator's
    findings, the dependency hashes and the export needs. Kept for a few rule sets across requests (a decision without an
    edit does not change the rule set in force, yet it made the server validate it three times). The key is the content
    (canonical JSON SHA-256 of the effective rule set, of the rejected candidates, and the Legal JSON's bytes), so another
    edit, another extraction or another Legal JSON is another entry; every caller gets its own copy."""

    SIZE = 8
    _entries: OrderedDict[str, tuple] = OrderedDict()
    _lock = threading.Lock()

    @classmethod
    def get(cls, ruleset: dict, rejected: list, legal: dict | None, legal_key: str | None, parent_of) -> tuple[list, dict, dict]:
        from odos.rule_json.validate import validate

        def compute() -> tuple[list, dict, dict]:
            return (validate(ruleset, legal, parent_of, rejected).findings, review3.dependency_hashes(ruleset, parent_of),
                    review3.needs_graph(ruleset, parent_of))
        if legal_key is None:  # a Legal JSON of unknown content: never cached
            return compute()
        key = canonical_sha256({"ruleset": ruleset, "rejected": rejected, "legal": legal_key})
        with cls._lock:
            found = cls._entries.get(key)
            if found is not None:
                cls._entries.move_to_end(key)
        if found is None:
            found = compute()
            with cls._lock:
                cls._entries[key] = found
                while len(cls._entries) > cls.SIZE:
                    cls._entries.popitem(last=False)
        return copy.deepcopy(found)

    @classmethod
    def clear(cls) -> None:
        with cls._lock:
            cls._entries.clear()


class _RuleSet:
    """The effective rule set of a job (human edits in place of the originals) and what is derived from it."""

    def __init__(self, data: dict, events: dict, legal: dict | None, legal_key: str | None = None):
        """`legal_key`: the content key of `legal` (`_read_legal`); without it nothing derived is cached."""
        self.legal = legal
        self.events = events
        self._issues: dict[str, list[str]] = {}
        self._graph: dict | None = None
        self._blocked: dict[str, list[str]] | None = None
        self._set_errors: list | None = None
        self.parent_of = rule_model.parent_map(legal) if legal else rule_model.default_parent
        self.edits = {rid: e["edited_rule"] for rid, e in events.items() if e.get("edited_rule") is not None}
        self.ruleset = review3.effective_ruleset(data, self.edits)
        rejected = (data.get("_generation") or {}).get("rulesRejected") if isinstance(data.get("_generation"), dict) else None
        self.findings, self.hashes, self._graph = _Derived.get(self.ruleset, rejected or [], legal, legal_key, self.parent_of)
        generation = data.get("_generation") if isinstance(data.get("_generation"), dict) else {}
        selection = (generation.get("selection") or {}).get("articleIds") if isinstance(generation.get("selection"), dict) else None
        self.context = classification.Context(legal, selection, self.parent_of, self.ruleset)
        self.scopes = review3.scopes_by_id(self.ruleset)
        self.scope_hashes = {sid: review3.scope_dependency_sha256(self.ruleset, sid) for sid in self.scopes}
        self.governed = {sid: review3.governed_rules(self.ruleset, sid, self.parent_of) for sid in self.scopes}
        index = {i: s.get("id") for i, s in enumerate(self.ruleset.get("scopes", []) or []) if isinstance(s, dict)}
        # semantic corrections the extraction kept for the reviewer: shown with their record, never in force
        self.suggestions = {(x.get("kind"), x.get("target")): x for x in review3.suggestions(data)}
        # what other extractions of the same passage read there: likewise
        self.readings: dict[tuple, list[dict]] = {}
        for x in review3.other_readings(data):
            self.readings.setdefault((x.get("kind"), x.get("target")), []).append({k: x.get(k) for k in ("changes", "record", "declarations")})
        self.scope_findings: dict[str, list[dict]] = {}
        for f in self.findings:
            parts = str(f.get("path") or "").strip("/").split("/")
            if f["rule"] is None and len(parts) >= 2 and parts[0] == "scopes" and parts[1].isdigit() and int(parts[1]) in index:
                self.scope_findings.setdefault(index[int(parts[1])], []).append(f)

    def scope_issues(self, scope_id: str) -> list[str]:
        """Why the scope in force cannot be accepted: rule-set schema errors in it and invalid-logic findings on it."""
        position = next((i for i, s in enumerate(self.ruleset.get("scopes", []) or []) if isinstance(s, dict) and s.get("id") == scope_id), None)
        errors = [e for e in self.set_schema_errors() if list(e.absolute_path)[:2] == ["scopes", position]]
        out = [f"{'/'.join(map(str, list(e.absolute_path)[2:])) or '(scope)'}: {e.message[:200]}" for e in errors]
        out += [f"{f['path']}: {f['message']}" for f in self.scope_findings.get(scope_id, []) if f["category"] == "invalid_logic"]
        return out[:MAX_ISSUES]

    def set_schema_errors(self) -> list:
        """The schema errors of the rule set in force, computed once (they were computed once per scope). None at all when
        the full validation of the same rule set found none: it runs the same schema first (`validate.Validator.run`)."""
        if self._set_errors is None:
            clean = not any(f["code"] == "schema" and f["category"] == "invalid_logic" for f in self.findings)
            self._set_errors = [] if clean else list(rule_json_schemas.rule_set_validator().iter_errors(self.ruleset))
        return self._set_errors

    def scope_entry(self, scope_id: str, original: dict, event: dict | None) -> dict:
        dependency = self.scope_hashes.get(scope_id)
        current = event is not None and (event["decision"] == "pending" or event.get("rule_sha256") == dependency)
        out = _entry(original, event, self.scope_issues(scope_id))
        scope = self.scopes.get(scope_id) or original
        out.update({
            "schemaVersion": rule_json_schemas.VERSION, "kind": "scope", "dependencySha256": dependency,
            "state": event["decision"] if current else "pending",
            "stale": event is not None and not current,
            "staleDecision": event["decision"] if event is not None and not current else None,
            "verification": "flagged" if self.scope_findings.get(scope_id) else "unverified",
            "findings": [{k: f.get(k) for k in ("category", "code", "message", "path", "element")}
                         for f in self.scope_findings.get(scope_id, []) if f["category"] in (*REVIEW_FINDINGS, "invalid_logic")][:MAX_FINDINGS],
            **self._classified([f for f in self.scope_findings.get(scope_id, []) if f["category"] in REVIEW_FINDINGS],
                               out["validity"]["valid"]),
            "unresolvedExclusions": review3.unresolved_exclusions(scope),
            "unresolvedCondition": any("unresolved" in n for n, _ in rule_model.walk({"w": scope.get("when")})),
            "affectedRules": self.governed.get(scope_id, []),
            "suggestion": self.suggestion("scope", scope_id),
            "otherReadings": self.readings.get(("scope", scope_id), []),
        })
        return out

    def suggestion(self, kind: str, target: str) -> dict | None:
        found = self.suggestions.get((kind, target))
        return None if found is None else {k: found.get(k) for k in ("changes", "problems", "resolves", "reason", "record", "declarations")}

    def scope_uncertainty(self, scope_id: str) -> list[str]:
        """What a check cannot decide about the scope in force: unresolved exclusions or conditions, and the open
        findings of the checks (a restriction of the wording the logic may not hold, a missing time limit, …). Accepting
        such a scope needs a reason, so uncertainty is never approved as if it were compliance."""
        scope = self.scopes.get(scope_id) or {}
        out = []
        if unresolved := review3.unresolved_exclusions(scope):
            out.append(f"{len(unresolved)} unresolved exclusion(s) (entries {', '.join(map(str, unresolved[:8]))})")
        if any("unresolved" in n for n, _ in rule_model.walk({"w": scope.get("when")})):
            out.append("an unresolved condition")
        codes = sorted({f["code"] for f in self.scope_findings.get(scope_id, []) if f["category"] in REVIEW_FINDINGS})
        if codes:
            out.append(f"open finding(s) {', '.join(codes)}")
        return out

    def scope_entries(self, data: dict, events: dict) -> dict[str, dict]:
        originals = review3.scopes_by_id(data)
        return {review3.scope_key(sid): self.scope_entry(sid, scope, events.get(review3.scope_key(sid))) for sid, scope in originals.items()}

    def scope_blockers(self, rule_entries: dict, scope_entries: dict) -> list[dict]:
        """Scopes that govern an accepted rule and are not accepted themselves (pending, rejected, or decided on content
        that changed since): the applicability of those rules has not been reviewed, so they are not exported."""
        out = []
        for sid, governed in self.governed.items():
            accepted = [r for r in governed if (rule_entries.get(r) or {}).get("state") == "accepted"]
            entry = scope_entries.get(review3.scope_key(sid)) or {}
            if accepted and entry.get("state") == "accepted" and not (entry.get("validity") or {}).get("valid", True):
                out.append({"id": review3.scope_key(sid), "issues": [
                    f"scope {sid} is accepted but not valid in its rule set ({'; '.join(entry['validity']['issues'][:3])}): it decides "
                    f"where {len(accepted)} accepted rule(s) apply; edit it so that it is valid before the export"]})
            elif accepted and entry.get("state") != "accepted":
                what = "was rejected" if entry.get("state") == "rejected" else "changed since it was decided" if entry.get("stale") else "is not reviewed"
                out.append({"id": review3.scope_key(sid), "issues": [
                    f"scope {sid} {what}, but it decides where {len(accepted)} accepted rule(s) apply ({', '.join(accepted[:5])}"
                    + (" …" if len(accepted) > 5 else "") + "): review the scope (accept it, or edit and accept it) before the export"]})
        return out

    @property
    def graph(self) -> dict:
        """What each rule needs in an export (`review.Needs`)."""
        if self._graph is None:
            self._graph = review3.needs_graph(self.ruleset, self.parent_of)
        return self._graph

    def decided(self, rule_id: str) -> str:
        """The decision in force on a rule (a stale decision is none)."""
        event = self.events.get(rule_id)
        if event is None or event.get("decision") == "pending" or event.get("rule_sha256") != self.hashes.get(rule_id):
            return "pending"
        return event["decision"]

    def waived(self) -> set[str]:
        """The derogations a reviewer decided do not apply (`not_applicable`, a decision in force): the only ones a
        requirement may be exported without."""
        by_id = rule_model.rules_by_id(self.ruleset)
        return {rid for rid, e in self.events.items() if e.get("rejection") == "not_applicable"
                and self.decided(rid) == "rejected" and (by_id.get(rid) or {}).get("type") == "derogation"}

    def blocked_by_dependency(self, rule_id: str) -> list[str]:
        """The rules that are not valid in the rule set and that this valid rule's meaning depends on (F-6a): a
        definition of a derived fact it reads, a rule it refers to, a derogation that changes it (unless a reviewer
        decided that the exception does not apply)."""
        if self._blocked is None:
            ids = list(rule_model.rules_by_id(self.ruleset))
            invalid = {rid for rid in ids if self.issues(rid)}
            self._blocked = export_plan.blocked_by_dependency(self.ruleset, invalid, self.waived(), self.parent_of, self.graph)
        return self._blocked.get(rule_id, [])

    def annotate_dependents(self, entries: dict, plan: export_plan.ExportPlan) -> None:
        """For each exported rule that other exported rules need, what a reviewer is told before deciding, not after:
        `requiredBy`, the exported rules the export would lose if it were rejected as incorrectly extracted (for a
        derogation: the requirements it changes, since the exception still applies); for a derogation,
        `exportedWithoutIt`, the exported requirements that would be exported without it if a reviewer decided that the
        exception does not apply."""
        kept = set(plan.exportable)
        waived = self.waived()
        by_id = rule_model.rules_by_id(self.ruleset)
        reverse = review3.dependents(self.graph)
        for rid in plan.exportable:
            if not (reverse.get(rid) or set()) & kept:
                continue
            entries[rid]["requiredBy"] = sorted(review3.dropped_without(kept, rid, self.graph, waived, reverse))
            if (by_id.get(rid) or {}).get("type") != "derogation":
                continue
            lost = review3.dropped_without(kept, rid, self.graph, waived | {rid}, reverse)
            changed = sorted(r for r in (reverse.get(rid) or set()) & kept if rid in self.graph[r].derogations and r not in lost)
            if changed:
                entries[rid]["exportedWithoutIt"] = changed

    def issues(self, rule_id: str) -> list[str]:
        """Why the rule in force cannot be accepted: schema errors and invalid-logic findings."""
        if rule_id in self._issues:
            return self._issues[rule_id]
        self._issues[rule_id] = self._compute_issues(rule_id)
        return self._issues[rule_id]

    def _compute_issues(self, rule_id: str) -> list[str]:
        record = copy.deepcopy(rule_model.rules_by_id(self.ruleset).get(rule_id) or {})
        record.setdefault("review", {})["status"] = "approved"
        out = list(_record_schema_issues(json.dumps(record, sort_keys=True, ensure_ascii=False)))
        out += [f"{f['path'] or '(rule)'}: {f['message']}" for f in self.findings
                if f["rule"] == rule_id and f["category"] == "invalid_logic" and f["code"] != "schema"]
        return out[:MAX_ISSUES]

    def set_issues(self) -> list[str]:
        return [f"{f['path'] or '(rule set)'}: {f['message']}" for f in self.findings
                if f["rule"] is None and f["category"] == "invalid_logic"][:MAX_ISSUES]

    def entry(self, rule: dict, event: dict | None) -> dict:
        rule_id = rule["id"]
        dependency = self.hashes.get(rule_id)
        current = event is not None and (event["decision"] == "pending" or event.get("rule_sha256") == dependency)
        out = _entry(rule, event, self.issues(rule_id))
        findings = [{k: f.get(k) for k in ("category", "code", "message", "path", "element")}
                    for f in self.findings if f["rule"] == rule_id and f["category"] in REVIEW_FINDINGS]
        review = (event and event["edited_rule"] or rule).get("review") or {}
        out.update({
            "schemaVersion": rule_json_schemas.VERSION,
            "dependencySha256": dependency,
            "state": event["decision"] if current else "pending",
            # a decision made on content that has changed since (its own, or something it depends on): kept in the
            # history, but not in force
            "stale": event is not None and not current,
            "staleDecision": event["decision"] if event is not None and not current else None,
            "origin": review.get("origin"),
            "verification": "flagged" if findings else "unverified",
            "findings": findings[:MAX_FINDINGS],
            **self._classified(findings, out["validity"]["valid"], rule_id),
            "suggestion": self.suggestion("rule", rule_id),
            "otherReadings": self.readings.get(("rule", rule_id), []),
            # valid itself, but its meaning depends on a rule that is not valid: it cannot be exported until that is fixed
            "blockedByDependency": self.blocked_by_dependency(rule_id) if out["validity"]["valid"] else [],
        })
        return out

    def _classified(self, findings: list[dict], valid: bool, rule_id: str | None = None) -> dict:
        """`classification` (no_issues, potential_issues, requires_judgement, invalid) and one reason per finding, from
        the checks of the effective rule set only: neither the review decision nor the model's confidence counts."""
        result = classification.classify(findings, valid, self.context, rule_id)
        return {"classification": result["classification"], "reasons": result["reasons"][:MAX_FINDINGS]}


def validate_edit(original: dict, edited: dict, ruleset: dict, legal: dict | None = None,
                     parent_of: rule_model.ParentOf = rule_model.default_parent) -> dict:
    """The edited rule as it is stored, or a 422 that says what is wrong.

    It must be valid against the rule schema, keep what the system owns (`id`, `type`, `src`, `review.status`,
    `review.origin`) and, within the effective rule set, have no invalid-logic finding and cause none in another rule."""
    from odos.rule_json.validate import validate
    if len(json.dumps(edited, ensure_ascii=False).encode("utf-8")) > MAX_EDIT_BYTES:
        raise HTTPException(422, f"The edited rule is larger than {MAX_EDIT_BYTES // 1000} KB.")
    if not isinstance(edited, dict):
        raise HTTPException(422, "The edited rule must be a JSON object.")
    errors = sorted(rule_json_schemas.rule_validator().iter_errors(edited), key=lambda e: [str(p) for p in e.absolute_path])
    if errors:
        shown = "; ".join(f"{'/'.join(map(str, e.absolute_path)) or '(rule)'}: {e.message[:200]}" for e in errors[:5])
        raise HTTPException(422, f"The edited rule is not valid Rule JSON 3.0: {shown}")
    for key in ("id", "type", "src"):
        if edited.get(key) != original.get(key):
            raise HTTPException(422, f"'{key}' cannot be changed: it is set by the system from the document.")
    for key in ("status", "origin"):
        if (edited.get("review") or {}).get(key) != (original.get("review") or {}).get(key):
            raise HTTPException(422, f"review.{key} cannot be changed by an edit; accept or reject the rule instead.")
    key = lambda f: (f["code"], f["rule"], f["path"], f["message"])  # noqa: E731
    before = {key(f) for f in validate(ruleset, legal, parent_of).findings if f["category"] == "invalid_logic"}
    probe = review3.effective_ruleset(ruleset, {original["id"]: edited})
    after = [f for f in validate(probe, legal, parent_of).findings if f["category"] == "invalid_logic"]
    wrong = [f for f in after if f["rule"] == original["id"] or key(f) not in before]
    if wrong:
        shown = "; ".join(f"{f['rule'] or '(rule set)'} {f['path'] or ''}: {f['message']}".strip() for f in wrong[:5])
        raise HTTPException(422, f"The edited rule is not consistent with its rule set: {shown}")
    return copy.deepcopy(edited)


def _record_rule_review(document_id: str, directory: Path, extraction_id: str, data: dict, rules: dict, events: dict,
                      request: ReviewRequest) -> dict:
    original = rules[request.ruleId]
    legal, legal_key = _read_legal(directory)
    ruleset = _RuleSet(data, events, legal, legal_key)
    current = events.get(request.ruleId)
    current_edit = current["edited_rule"] if current else None
    if request.action == "edit" or (request.action == "accept" and request.editedRule is not None):
        edited: dict | None = validate_edit(original, request.editedRule, ruleset.ruleset, legal, ruleset.parent_of)
    elif request.action == "reset":
        if current_edit is None:
            raise HTTPException(422, "This rule has no edit to reset.")
        edited = None
    else:
        edited = current_edit
    if request.rejection == "not_applicable" and (edited or original).get("type") != "derogation":
        raise HTTPException(422, "Only a derogation can be rejected as not applicable: it records that the exception does "
                                 "not apply. Reject a requirement or definition as incorrectly extracted.")
    after = _RuleSet(data, {**events, request.ruleId: {"edited_rule": edited, "decision": DECISION_OF[request.action],
                                                       "rejection": request.rejection}}, legal, legal_key)
    if request.action == "accept":
        issues = after.issues(request.ruleId)
        if issues:
            raise HTTPException(422, f"The rule is not valid Rule JSON 3.0 in its rule set and cannot be accepted: {'; '.join(issues)}. "
                                     "Edit it so that it is valid, or reject it.")
    # The event is bound to the dependency hash of the content in force after it.
    try:
        event = repo.append_event(document_id, extraction_id, request.ruleId, after.hashes[request.ruleId],
                                  request.expectedLastEventId, request.action, DECISION_OF[request.action],
                                  request.reviewer, request.reason, edited, request.rejection)
    except repo.StaleReview:
        raise HTTPException(409, "Someone else changed this rule's review in the meantime. Reload the page.") from None
    except repo.RejectionNotStored:
        raise HTTPException(503, "The review storage cannot record that an exception does not apply yet: apply "
                                 "backend/db/005_rule_review_rejection.sql to the database (see Documentation/database-poc.md).") from None
    return after.entry(original, event)


def validate_scope_edit(original: dict, edited: dict, ruleset: dict, legal: dict | None = None,
                           parent_of: rule_model.ParentOf = rule_model.default_parent) -> dict:
    """The edited scope as it is stored, or a 422. Its `id` is fixed. What it governs and excepts may be corrected, to
    "document" or to elements of the document only (a scope that reaches the wrong provisions must be correctable, never
    pointed at something that does not exist); its subject, class, condition, exclusions and sources may be edited. Within
    the effective rule set it must be valid Rule JSON 3.0, have no invalid-logic finding and cause none elsewhere. The
    rules that the edit newly reaches or releases become stale through their dependency hashes."""
    from odos.rule_json.completeness import Index
    from odos.rule_json.validate import validate
    if not isinstance(edited, dict):
        raise HTTPException(422, "The edited scope must be a JSON object.")
    if len(json.dumps(edited, ensure_ascii=False).encode("utf-8")) > MAX_EDIT_BYTES:
        raise HTTPException(422, f"The edited scope is larger than {MAX_EDIT_BYTES // 1000} KB.")
    if edited.get("id") != original.get("id"):
        raise HTTPException(422, "'id' of a scope cannot be changed: it is set by the system from the document.")
    known = set(Index(legal).nodes) if legal else None
    for key, parts in (("governs", rule_model.scope_parts(edited)), ("except", rule_model.scope_exceptions(edited))):
        if edited.get(key) == original.get(key):
            continue
        unknown = [p for p in parts if p != "document" and (known is None or p not in known)]
        if unknown:
            raise HTTPException(422, f"'{key}' of a scope cannot be changed to {', '.join(unknown[:3])}: "
                                     + ("that is no element of the document." if known is not None else
                                        "the document is not available to check it against."))
    probe = review3.effective_ruleset(ruleset, {review3.scope_key(original["id"]): edited})
    position = next(i for i, s in enumerate(probe.get("scopes", [])) if isinstance(s, dict) and s.get("id") == original["id"])
    errors = [e for e in rule_json_schemas.rule_set_validator().iter_errors(probe) if list(e.absolute_path)[:2] == ["scopes", position]]
    if errors:
        shown = "; ".join(f"{'/'.join(map(str, list(e.absolute_path)[2:])) or '(scope)'}: {e.message[:200]}" for e in errors[:5])
        raise HTTPException(422, f"The edited scope is not valid Rule JSON 3.0: {shown}")
    key = lambda f: (f["code"], f["rule"], f["path"], f["message"])  # noqa: E731
    before = {key(f) for f in validate(ruleset, legal, parent_of).findings if f["category"] == "invalid_logic"}
    after = [f for f in validate(probe, legal, parent_of).findings if f["category"] == "invalid_logic"]
    own = f"/scopes/{position}"
    wrong = [f for f in after if str(f.get("path") or "").startswith(own) or key(f) not in before]
    if wrong:
        shown = "; ".join(f"{f['rule'] or '(rule set)'} {f['path'] or ''}: {f['message']}".strip() for f in wrong[:5])
        raise HTTPException(422, f"The edited scope is not consistent with its rule set: {shown}")
    return copy.deepcopy(edited)


def _record_scope_review(document_id: str, directory: Path, extraction_id: str, data: dict, rules: dict,
                            request: ReviewRequest) -> dict:
    """A decision on a scope. Its event is bound to the scope's dependency hash; accepting a scope that is not valid is
    refused, and accepting one a check cannot decide (unresolved exclusions or conditions, open findings) needs a reason
    (the reviewer states how they are handled), so no uncertainty is approved silently."""
    scope_id = request.ruleId[len(review3.SCOPE_PREFIX):]
    original = review3.scopes_by_id(data).get(scope_id)
    if original is None:
        raise HTTPException(404, "Unknown scope.")
    if request.extractionId != extraction_id or request.expectedRuleSha256 != canonical_sha256(original):
        raise HTTPException(409, "The rules of this job changed since they were loaded. Reload the page.")
    events = effective_events(document_id, directory, extraction_id, rules)
    legal, legal_key = _read_legal(directory)
    ruleset = _RuleSet(data, events, legal, legal_key)
    current = events.get(request.ruleId)
    current_edit = current["edited_rule"] if current else None
    if request.action == "edit" or (request.action == "accept" and request.editedRule is not None):
        edited: dict | None = validate_scope_edit(original, request.editedRule, ruleset.ruleset, legal, ruleset.parent_of)
    elif request.action == "reset":
        if current_edit is None:
            raise HTTPException(422, "This scope has no edit to reset.")
        edited = None
    else:
        edited = current_edit
    if request.rejection == "not_applicable":
        raise HTTPException(422, "A scope cannot be rejected as not applicable; that is a decision about a derogation.")
    after = _RuleSet(data, {**events, request.ruleId: {"edited_rule": edited, "decision": DECISION_OF[request.action]}}, legal, legal_key)
    if request.action == "accept":
        issues = after.scope_issues(scope_id)
        if issues:
            raise HTTPException(422, f"The scope is not valid Rule JSON 3.0 in its rule set and cannot be accepted: {'; '.join(issues)}. "
                                     "Edit it so that it is valid, or reject it.")
        uncertain = after.scope_uncertainty(scope_id)
        if uncertain and not request.reason:
            raise HTTPException(422, f"The scope has {'; '.join(uncertain)}. Resolve them (edit the scope), or give a reason for "
                                     "accepting it as it is: a check cannot decide them, so the rules this scope governs stay "
                                     "undecided where the scope may not apply.")
    try:
        event = repo.append_event(document_id, extraction_id, request.ruleId, after.scope_hashes[scope_id],
                                  request.expectedLastEventId, request.action, DECISION_OF[request.action],
                                  request.reviewer, request.reason, edited)
    except repo.StaleReview:
        raise HTTPException(409, "Someone else changed this scope's review in the meantime. Reload the page.") from None
    return after.scope_entry(scope_id, original, event)
