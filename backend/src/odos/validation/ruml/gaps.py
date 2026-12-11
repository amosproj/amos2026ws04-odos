"""Data Gap Report: why the rules of a run could or could not be evaluated, from diagnostics the run already produces.

Nothing is computed twice and nothing is guessed. The report reads
* the mapping's own reasons for the entries it withholds (`TwinBinding.unconfirmed`, `unconfirmed_types`),
* the binder's issue codes and the inputs it supplied for each object (`RumlEvaluationRecord`),
* the converter's list of unsupported constructs,
* the rule dependencies (`odos.rule_json.model.dependencies`) and Rule Review's decisions (draft runs only).

Every fact or entity lands in exactly one category per rule evaluation, by the cause that is actually recorded:

    readable             a confirmed mapping whose value was read from the twin
    unresolved_entity    the rule's entity has no confirmed twin class (the mapping is open, the twin may be complete)
    unresolved_fact      the fact has no confirmed reading (the mapping is open, the twin may be complete)
    unconfirmed          a reading or class exists but a person has not confirmed it, so it is not used
    missing_data         the data is not recorded: a person confirmed it as missing, the generator proposes it as
                         missing, a confirmed reading finds no value on an object, or a reference points nowhere
    unsupported_derivation  the mapping says the fact needs a computation the contract does not offer
    unsupported_construct   the rule uses a Rule JSON construct the converter does not support
    judgement            a person must decide (a judgement fact, or a review result)
    invalid_dependency   the rule depends on a rule that Rule Review has not accepted
    unreadable_values    the twin records a value the binder cannot read (wrong type, unmapped value, ...)

"Missing" is only said where the data is recorded as missing or a confirmed reading finds nothing: an unresolved
mapping is never reported as missing data. The report decides nothing about compliance and is engine-independent
in what it reports; it only needs a run's rules, mapping and records."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from odos.rule_json.model import dependencies

if TYPE_CHECKING:
    from odos.validation.ruml.convert import Conversion, DatapointSpec
    from odos.validation.ruml.pipeline import RumlValidationResult
    from odos.validation.ruml.service import PreparedRun

MAX_ITEMS = 200  # per category; the rest is counted, not listed
MAX_EXAMPLES = 5

CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("readable", "Confirmed and readable", "A confirmed mapping whose value was read from the twin."),
    ("unresolved_entity", "Unresolved entity mappings",
     "The rule's entity has no confirmed twin class. The mapping is open; this does not mean the twin lacks the data."),
    ("unresolved_fact", "Unresolved fact mappings",
     "No reading of the fact has been chosen. The mapping is open; this does not mean the twin lacks the data."),
    ("unconfirmed", "Ambiguous or unconfirmed mappings",
     "A proposal exists but a person has not confirmed it (or rejected it), so its value is not used."),
    ("missing_data", "Missing or unrecorded twin data",
     "The data is recorded as missing, or a confirmed mapping finds no value on the object."),
    ("unsupported_derivation", "Unsupported derivations",
     "The fact needs a computation the mapping contract does not offer."),
    ("unsupported_construct", "Unsupported Rule JSON constructs",
     "The rule uses a construct the RUML converter does not support, so it was not evaluated."),
    ("judgement", "Facts requiring human judgement", "A person must decide; no twin value can."),
    ("invalid_dependency", "Invalid rule dependencies",
     "The rule depends on a rule (definition, referenced rule, scope or derogation) that Rule Review has not accepted."),
    ("unreadable_values", "Unreadable twin values", "The twin records a value that cannot be read as the fact requires."),
)


class GapItem(BaseModel):
    key: str  # fact, entity, rule or construct
    kind: str  # fact | entity | rule | construct
    reason: str | None = None
    status: str | None = None  # missing data only: who says so
    rules: list[str] = Field(default_factory=list)
    objects: int = 0
    examples: list[str] = Field(default_factory=list)


class GapCategory(BaseModel):
    id: str
    title: str
    description: str
    items: list[GapItem] = Field(default_factory=list)
    count: int = 0  # items, including those not listed
    rules: int = 0
    objects: int = 0


class GapReport(BaseModel):
    note: str = ("Why rules could or could not be evaluated, from the run's own diagnostics. It decides nothing about "
                 "compliance; open mappings are not reported as missing data.")
    categories: list[GapCategory]


def classify_unmapped(reason: str) -> str:
    """The category of a fact the mapping lists as unmapped, from the reason the mapping gives."""
    r = (reason or "").lower().lstrip()
    if r.startswith(("missing data", "not_recorded", "not_in_twin")):  # the generator's and the review's own words
        return "missing_data"
    if r.startswith("unsupported"):
        return "unsupported_derivation"
    if r.startswith(("unresolved (entity)", "entity_unresolved")):
        return "unresolved_entity"
    return "unresolved_fact"  # anything else, including a hand-written reason: an open mapping, never "missing"


def _who(reason: str) -> str:
    return "confirmed as missing by a person" if "confirmed by" in reason else "proposed as missing by the generator; not confirmed"


class _Acc:
    def __init__(self, key: str, kind: str):
        self.key, self.kind = key, kind
        self.reason: str | None = None
        self.status: str | None = None
        self.rules: set[str] = set()
        self.objects: set[str] = set()


class GapCollector:
    """Collects the gaps of a run rule by rule (`add_rule`) and reports them (`report`)."""

    def __init__(self, prepared: PreparedRun):
        self.binding = prepared.binding
        self.ruleset = prepared.rules
        self.decisions = prepared.review_decisions  # None: not a draft run, nothing to say about dependencies
        self.by_id = {r["id"]: r for r in prepared.rules.get("rules") or [] if isinstance(r, dict) and "id" in r}
        self.acc: dict[str, dict[tuple[str, str], _Acc]] = {cid: {} for cid, _, _ in CATEGORIES}
        self.needed: dict[str, int] = {}
        self.reads: dict[str, int] = {}

    def _item(self, category: str, key: str, kind: str, rule: str, reason: str | None = None, status: str | None = None,
              objects: list[str] = ()) -> None:  # type: ignore[assignment]
        slot = self.acc[category].setdefault((key, kind), _Acc(key, kind))
        slot.rules.add(rule)
        slot.objects.update(objects)
        slot.reason = slot.reason or reason
        slot.status = slot.status or status

    # ── per rule ──────────────────────────────────────────────────────────────────────────────────────────────────
    def add_rule(self, rule_id: str, conv: Conversion, result: RumlValidationResult, outcome: str) -> None:
        self._dependencies(rule_id)
        if not conv.supported:
            for u in conv.unsupported:
                self._item("unsupported_construct", u.construct, "construct", rule_id, f"{u.pointer}: {u.reason}",
                           objects=[r.objectId for r in result.records])
            return
        if outcome == "unmapped_subject":
            self._item("unresolved_entity", conv.subject or "?", "entity", rule_id,
                       "no confirmed twin class is mapped to the rule's subject; the rule was not evaluated for any object")
            return
        if outcome == "no_twin_objects":
            self._item("missing_data", conv.subject or "?", "entity", rule_id,
                       "the subject is mapped, but the twin has no object of its classes", "no object recorded in the twin")
            return
        if outcome == "unconfirmed_mapping":
            classes = sorted(t for t, e in self.binding.unconfirmed_types.items() if e == conv.subject)
            self._item("unconfirmed", conv.subject or "?", "entity", rule_id,
                       f"the mapping of twin class {', '.join(map(repr, classes)) or '?'} to the subject is not confirmed, so "
                       "its objects are only reported as needing data", objects=[r.objectId for r in result.records])
            return
        evaluated = [r for r in result.records if r.evaluationId is not None]
        for rec in evaluated:
            self._record(rule_id, conv, rec)
        for rec in result.records:
            if rec.status == "REVIEW":
                self._item("judgement", rule_id, "rule", rule_id, rec.explanation, objects=[rec.objectId])

    def _dependencies(self, rule_id: str) -> None:
        if self.decisions is None or rule_id not in self.by_id:
            return
        try:
            deps = dependencies(self.ruleset, self.by_id[rule_id])
        except Exception:  # noqa: BLE001 - a rule set the model cannot analyse has no dependency report, nothing more
            return
        for dep in sorted(deps.definitions | deps.rules | deps.scopes | deps.derogations):
            decision = self.decisions.get(dep, "pending")
            if dep != rule_id and dep in self.by_id and decision != "accepted":
                self._item("invalid_dependency", dep, "rule", rule_id,
                           f"Rule Review has {'rejected' if decision == 'rejected' else 'not yet accepted'} {dep}, which "
                           f"{rule_id} depends on")

    def _record(self, rule_id: str, conv: Conversion, rec) -> None:
        issues = [i for i in rec.inputIssues if i.source == "binding"]
        by_dp: dict[str, list] = {}
        for i in issues:
            by_dp.setdefault(i.datapoint or "", []).append(i)
        with_issue = {_key(dp) for dp_id, dp in conv.datapoints.items() if dp_id in by_dp}
        for dp_id, dp in conv.datapoints.items():
            key = _key(dp)
            self.needed[key] = self.needed.get(key, 0) + 1
            mine = by_dp.pop(dp_id, [])
            if dp_id in rec.inputs:
                self.reads[key] = self.reads.get(key, 0) + 1
                self._item("readable", key, "entity" if dp.source == "entity" else "fact", rule_id, objects=[rec.objectId])
            for issue in mine:
                self._issue(rule_id, rec.objectId, key, dp, issue)
            if dp_id not in rec.inputs and not mine and key not in with_issue:  # a fact with an issue is already explained
                if dp.source == "entity":
                    self._item("unresolved_entity", key, "entity", rule_id, "the class mapping does not say whether an object "
                               f"is a {dp.ref}", objects=[rec.objectId])
                else:
                    self._item("missing_data", key, "fact", rule_id, "a confirmed mapping finds no value on this object",
                               "confirmed mapping, value not recorded on the object", objects=[rec.objectId])
        for rest in by_dp.values():  # issues of fields of a collection: they name their fact
            for issue in rest:
                self._issue(rule_id, rec.objectId, issue.fact or issue.datapoint or "?", None, issue)

    def _issue(self, rule_id: str, obj: str, key: str, dp: DatapointSpec | None, issue) -> None:
        code = issue.code or ""
        kind = "entity" if dp is not None and dp.source == "entity" else "fact"
        if code == "unmapped":
            reason = self.binding.unconfirmed.get(key, "").removeprefix("unmapped: ") or issue.message
            category = classify_unmapped(reason)
            self._item(category, key, "entity" if category == "unresolved_entity" else kind, rule_id, reason,
                       _who(reason) if category == "missing_data" else None, [obj])
        elif code == "unconfirmed_mapping":
            self._item("unconfirmed", key, kind, rule_id, issue.message, objects=[obj])
        elif code == "unbound":
            entity = key.split(".", 1)[0]
            if kind == "entity" or not self.binding.entities.get(entity):
                self._item("unresolved_entity", key, kind, rule_id, issue.message, objects=[obj])
            else:
                self._item("unresolved_fact", key, kind, rule_id, issue.message, objects=[obj])
        elif code == "missing_reference":
            self._item("missing_data", key, kind, rule_id, issue.message, "a recorded reference points to no object", [obj])
        else:
            self._item("unreadable_values", key, kind, rule_id, issue.message, objects=[obj])

    # ── the report ────────────────────────────────────────────────────────────────────────────────────────────────
    def report(self) -> GapReport:
        categories = []
        for cid, title, description in CATEGORIES:
            slots = sorted(self.acc[cid].values(), key=lambda a: (-len(a.objects), -len(a.rules), a.key))
            items = [GapItem(key=a.key, kind=a.kind, reason=self._reason(cid, a), status=a.status, rules=sorted(a.rules),
                             objects=len(a.objects), examples=sorted(a.objects)[:MAX_EXAMPLES]) for a in slots[:MAX_ITEMS]]
            categories.append(GapCategory(id=cid, title=title, description=description, items=items, count=len(slots),
                                          rules=len({r for a in slots for r in a.rules}),
                                          objects=len({o for a in slots for o in a.objects})))
        return GapReport(categories=categories)

    def _reason(self, category: str, a: _Acc) -> str | None:
        if category == "readable":
            return f"read in {self.reads.get(a.key, 0)} of {self.needed.get(a.key, 0)} rule evaluations"
        return a.reason


def _key(dp: DatapointSpec) -> str:
    if dp.fact:
        return dp.fact
    if dp.source in ("evidence", "evidence_state"):
        return f"evidence {dp.ref}"  # the key the mapping uses for both the item and its stated-ness
    return f"{dp.source} {dp.ref}" if dp.ref else dp.id
