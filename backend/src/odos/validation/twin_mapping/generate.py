"""Automatic twin-mapping proposals for users without an ontology (Issue #145; engine-independent).

Input: a Rule JSON 3.0 rule set, a digital twin (TerminusDB documents) and, optionally, the twin's TerminusDB schema.
Output: an ordinary `odos-twin-mapping` 0.1 document in which EVERY entry has `status: proposed`, and a proposal record
(`odos-mapping-proposal` 0.1) with the candidates, their evidence and the deterministic check results. Nothing is ever
confirmed here: `compile_mapping` withholds proposed entries, so a generated mapping alone decides no rule.

Steps (see Documentation/ruml-validation.md §5.3):
1. demand (`demand.analyse`): the entities and facts the rules read, with types, units, values and context;
2. twin profile (`profile.TwinProfile`): classes, properties, units and what the instances record (schema given or
   inferred from the instances);
3. entity candidates: twin classes ranked by name evidence and by how many of the entity's facts they can carry;
   a twin class is proposed for one entity at most (the mapping contract refuses two);
4. fact candidates of three kinds, all within a bounded search (`Settings.max_hops`):
   direct (a property of the class), relational (a property reached through references, forward or inverse) and
   derived (only reading templates of the mapping contract whose meaning is fixed: a list that is not empty, an enum
   read through a value table);
5. deterministic gates (path exists, type and unit dimension compatible, single-valued where one value is needed,
   enum values mapped), which every proposed candidate passes;
6. ranking by evidence (lexical; semantic when a model is configured; unit and value plausibility; fill rate), and
7. classification of each needed fact:
   * `proposed`: one candidate leads clearly;
   * `ambiguous`: several candidates are about equally supported (a person must choose);
   * `unresolved`: candidates pass the gates but none has enough evidence (the data may be missing, or named so that
     the matcher cannot see it; a person decides);
   * `not_in_twin` (missing data): no property of a compatible type and unit exists on the entity's classes or within
     `max_hops` references of them -- decided by the gates alone, never by a low score;
   * `not_recorded` (missing data): the proposed property exists, but no object records a value;
   * `entity_unresolved`: the fact's entity has no proposed twin class.
Scores rank candidates and choose the suggestion shown first; they never decide compliance and never declare data
missing."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from difflib import SequenceMatcher

from odos.rule_json import units
from odos.validation.ruml.mapping import check_mapping, parse_mapping
from odos.validation.twin_mapping.demand import Demand, FactNeed, analyse
from odos.validation.twin_mapping.profile import MAX_DISTINCT, PropInfo, TwinProfile, _plain, today
from odos.validation.twin_mapping.semantic import Similarity
from odos.validation.shared.anchors import AnchorSet, resolve as resolve_anchors
from odos.validation.twin_mapping.text import (
    cues, dice, dimension, fold, lexical, measured_against, negation, stems, trigrams, words,
)

GENERATOR = "odos-twin-mapping-generator/0.2"
PROPOSAL_FORMAT = "odos-mapping-proposal"
PROPOSAL_VERSION = "0.2"
FACT_STATUSES = ("proposed", "ambiguous", "unresolved", "unsupported", "not_in_twin", "not_recorded", "entity_unresolved")
MAX_TRUE_VALUES = 8  # a boolean fact is read from an enum without a matching value only when it has this few values
OWNED_SHARE = 0.6  # of the similarity of a typical translation: a word this close to a property's name is carried by it
OWNED_MARGIN = 0.15  # ... and not by a candidate that is this much further from the word
ANCHOR_EVIDENCE = 0.9  # evidence of a property a reviewed ontology mapping names for the fact (it still passes every gate)


@dataclass(frozen=True)
class Settings:
    max_hops: int = 2  # references followed before the read property (forward or inverse)
    shown: int = 5  # candidates shown first per fact
    more: int = 60  # further candidates that pass the gates, kept for the reviewer's search
    evidence_floor: float = 0.5  # evidence a candidate needs to be the suggestion (lexical or rescaled semantic)
    ambiguity_margin: float = 0.06  # a runner-up this close to the leader makes the fact ambiguous
    entity_floor: float = 0.45
    entity_margin: float = 0.06
    generic_share: float = 0.5  # a class that is an ancestor of more than this share of the classes is too generic
    hop_penalty: float = 0.1  # extra evidence a candidate needs per reference step to be proposed
    elimination_floor: float = 0.25  # name evidence a sole type-and-unit compatible candidate needs to be proposed
    entity_rounds: int = 4  # entity proposals are refined this often with the relations of the entities proposed so far

    def as_json(self) -> dict:
        return {"maxHops": self.max_hops, "shown": self.shown, "more": self.more, "evidenceFloor": self.evidence_floor,
                "ambiguityMargin": self.ambiguity_margin, "entityFloor": self.entity_floor, "entityMargin": self.entity_margin,
                "genericShare": self.generic_share, "entityRounds": self.entity_rounds,
                "eliminationFloor": self.elimination_floor, "hopPenalty": self.hop_penalty}


# ── paths through the twin ──────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class PathInfo:
    path: list[str]
    end_range: str | None
    end_list: bool
    kind: str  # kind of the value at the end (PropInfo.kind)
    prop: PropInfo | None  # the property read last (for its documentation and unit)
    hops: int
    object_ids: list[str]  # schema terms of the steps (Class.property)
    via: list[str]  # names and labels of the classes passed on the way
    fanout: bool = False  # passes through a list (`name[]`): yields several values per object


def _humane(name: str) -> str:
    return " ".join(words(name.lstrip("^")))


class Paths:
    """All paths of at most `max_hops` references from a class, each ending at a property (or at a referenced
    object, for relation facts)."""

    def __init__(self, profile: TwinProfile, max_hops: int):
        self.p, self.max_hops = profile, max_hops
        self._cache: dict[str, list[PathInfo]] = {}
        self._owners: dict[str, list[tuple[str, str]]] = {}

    def declaring(self, cls: str, prop: str) -> str:
        return next((a for a in self.p.schema.ancestors(cls) if prop in self.p.schema.classes[a]), cls)

    def inverse(self, cls: str) -> list[tuple[str, str]]:
        """(owner class, property) pairs through which exactly one class refers to `cls` (the `^name` steps the
        mapping contract can follow)."""
        if cls in self._owners:
            return self._owners[cls]
        here = set(self.p.schema.ancestors(cls))
        by_name: dict[str, set[str]] = {}
        for c in self.p.schema.classes:
            for name, info in self.p.props(c).items():
                if info.kind == "ref" and info.range in here:
                    by_name.setdefault(name, set()).add(self.declaring(c, name))
        out = sorted((owners.pop(), name) for name, owners in by_name.items() if len(owners) == 1)
        self._owners[cls] = out
        return out

    def label(self, cls: str) -> str:
        label, _ = self.p.doc(cls)
        return label or _humane(cls)

    def from_class(self, cls: str) -> list[PathInfo]:
        if cls in self._cache:
            return self._cache[cls]
        out: list[PathInfo] = []

        def walk(current: str, prefix: list[str], ids: list[str], via: list[str], hops: int, fanout: bool = False) -> None:
            for name, info in sorted(self.p.props(current).items()):
                if prefix and prefix[-1] == f"^{name}":  # straight back where the inverse step came from
                    continue
                step_ids = ids + [f"{self.declaring(current, name)}.{name}"]
                out.append(PathInfo(prefix + [name], info.range, info.is_list, info.kind, info, hops, step_ids, via, fanout))
                if info.kind == "ref" and info.range is not None and hops < self.max_hops and info.range not in via:
                    step = f"{name}[]" if info.is_list else name
                    walk(info.range, prefix + [step], step_ids, via + [info.range, self.label(info.range)], hops + 1,
                         fanout or info.is_list)
            if hops < self.max_hops and not fanout:
                for owner, name in self.inverse(current):
                    if f"^{name}" in prefix or owner in via or (prefix and prefix[-1] == name):
                        continue
                    step_ids = ids + [f"{owner}.{name}"]
                    out.append(PathInfo(prefix + [f"^{name}"], owner, False, "ref", None, hops + 1, step_ids, via))
                    walk(owner, prefix + [f"^{name}"], step_ids, via + [owner, self.label(owner)], hops + 1)

        walk(cls, [], [], [], 0)
        self._cache[cls] = out
        return out


# ── candidates ──────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Candidate:
    id: str
    kind: str  # direct | relational | derived
    value: dict
    object_ids: list[str]
    score: float = 0.0
    features: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    instances: dict = field(default_factory=dict)
    unit: dict | None = None
    note: str | None = None
    hops: int = 0
    evidence: float = 0.0
    filled: int = 0
    by_class: dict = field(default_factory=dict)  # subtype classes read through a reference (`byClass` `from`)
    partial: bool = False  # not readable on some subtype class, and no single reference leads there

    def as_json(self) -> dict:
        out = {"id": self.id, "kind": self.kind, "value": self.value, "objectIds": self.object_ids,
               "score": round(self.score, 4), "evidence": round(self.evidence, 4),
               "features": {k: round(v, 4) for k, v in self.features.items()}, "gates": self.gates, "instances": self.instances}
        if self.unit:
            out["unit"] = self.unit
        if self.by_class:
            out["byClass"] = self.by_class
        if self.partial:
            out["partial"] = True
        if self.note:
            out["note"] = self.note
        return out


def candidate_id(value: dict) -> str:
    return "c-" + hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]


def _ratio(twin_unit: str, rule_unit: str) -> Fraction | None:
    try:
        a, b = units.parse(twin_unit), units.parse(rule_unit)
    except Exception:  # noqa: BLE001
        return None
    if a.dim != b.dim or a.offset or b.offset:
        return None
    return Fraction(a.factor) / Fraction(b.factor)


HOP = 0.8  # ranking discount per reference step
HINT_EVIDENCE = 1.0  # name evidence of a class that a reviewed, non-equivalent ontology mapping names for the entity
DOC_WEIGHT = 0.8  # a match found only in documentation counts a little less than one in a name or label


def strip_note(label: str) -> str:
    """A label without parenthesised or bracketed remarks ("robot cell (synthetic)" -> "robot cell")."""
    out = re.sub(r"\s*[(\[][^()\[\]]*[)\]]", "", label).strip()
    return out or label


def _unique(texts: list[str]) -> list[str]:
    out: list[str] = []
    for t in texts:
        if t and t not in out:
            out.append(t)
    return out


class Scorer:
    """Evidence that a rule term and a twin term mean the same: lexical, and semantic when a model is configured.
    Names and labels count fully, documentation with DOC_WEIGHT."""

    def __init__(self, similarity: Similarity | None):
        self.sim = similarity

    @staticmethod
    def fact_texts(need: FactNeed) -> list[str]:
        """The fact's name, label and symbol. A text that only repeats a part of another one ("to be lit" beside "has
        a window to be lit") is left out: alone it names something more general than the fact, and a property that
        matches only that part (the lamps of a room) is not the fact."""
        texts = _unique([_humane(need.name.split(".", 1)[1]), strip_note(need.label), need.symbol or ""])
        words = [stems(t) for t in texts]
        return [t for t, w in zip(texts, words) if not w or not any(w < other for other in words)]

    @staticmethod
    def path_names(pi: PathInfo, paths: Paths) -> list[str]:
        out = [_humane(pi.path[-1])]
        if pi.prop is None and pi.end_range:  # a relation ending at a referenced object: its class names it too
            out += [_humane(pi.end_range), paths.label(pi.end_range)]
        return _unique(out)

    @staticmethod
    def path_doc(pi: PathInfo) -> str:
        return pi.prop.doc if pi.prop and pi.prop.doc else ""

    @staticmethod
    def lexical(left: list[str], names: list[str], doc: str, weight: dict[str, float] | None = None) -> float:
        return max(lexical(left, names, weight), DOC_WEIGHT * lexical(left, [doc], weight) if doc else 0.0)

    def semantic(self, left: list[str], names: list[str], doc: str, pool: list[str], words_in_doc: bool = True) -> float | None:
        """`words_in_doc`: whether the words of the term are also looked for one by one in the documentation. That
        finds what a property records ("usable cabin width in metres"); for a class it would find every class whose
        description mentions the term ("a test run of a self-closing leaf"), so classes are compared as wholes there."""
        if self.sim is None:
            return None
        sim = self.sim
        pid = sim.pool_id(pool)

        def both(a: str, b: str) -> float:  # the phrases as wholes, or their words paired (compound terms across languages)
            return max(sim.evidence(a, b, pool, pid), sim.aligned_evidence(a, b, pool, pid))

        best = max((both(a, b) for a in left for b in names), default=0.0)
        if doc:
            in_doc = both if words_in_doc else lambda a, b: self.sim.evidence(a, b, pool, pid)  # type: ignore[union-attr]
            best = max(best, DOC_WEIGHT * max(in_doc(a, doc) for a in left))
        return best


def _plausible(need: FactNeed, info: PropInfo | None, numbers: tuple[float, float] | None) -> float:
    """1 when the twin's values (in the rule's unit) are within a factor of 30 of a constant the rule compares the fact
    with, 0 when they are not, 0.5 without values or constants."""
    if not need.constants or not numbers or info is None:
        return 0.5
    factor = _ratio(info.unit, need.unit) if (info.unit and need.unit) else Fraction(1)
    if factor is None:
        return 0.5
    lo, hi = (float(x) * float(factor) for x in numbers)
    mid = math.sqrt(lo * hi) if lo > 0 and hi > 0 else (lo + hi) / 2
    consts = []
    for value, unit in need.constants:
        try:
            v = float(Decimal(value))
        except Exception:  # noqa: BLE001
            continue
        if unit and need.unit and unit != need.unit:
            r = _ratio(unit, need.unit)
            if r is None:
                continue
            v *= float(r)
        consts.append(v)
    consts = [c for c in consts if c > 0]
    if not consts or mid <= 0:
        return 0.5
    return 1.0 if any(1 / 30 <= mid / c <= 30 for c in consts) else 0.0


class ClassConflict(ValueError):
    """A person chose the same twin class for several entities without declaring the share."""

    def __init__(self, conflicts: list[dict]):
        super().__init__("; ".join(f"{c['class']} is chosen for {', '.join(c['entities'])}" for c in conflicts))
        self.conflicts = conflicts


class Generator:
    def __init__(self, ruleset: dict, objects: list[dict], schema_documents: list[dict] | None, *,
                 rule_ids: list[str] | None = None, similarity: Similarity | None = None,
                 entity_classes: dict[str, list[str]] | None = None, settings: Settings = Settings(),
                 shared_classes: bool = False, alignment: dict | None = None,
                 schema_sha256: str | None = None):
        self.rs, self.settings = ruleset, settings
        self.demand: Demand = analyse(ruleset, rule_ids)
        self.profile = TwinProfile(objects, schema_documents)
        self.paths = Paths(self.profile, settings.max_hops)
        self.scorer = Scorer(similarity)
        self.overrides = entity_classes or {}
        self.shared_classes = shared_classes  # a person declared that the overlapping classes they chose are shared
        # reviewed ontology anchors (shared.anchors): checked against the twin schema the generator reads; a schema
        # inferred from the instances has no file to compare with the reviewed ontology, so nothing is confirmed
        self.anchors: AnchorSet | None = None if alignment is None else resolve_anchors(
            alignment, ruleset, self.profile.schema_documents, entity_classes=self.overrides,
            schema_sha256=schema_sha256, inferred=self.profile.inferred)
        self._evidence: dict[tuple, tuple[float, dict]] = {}
        self._fact_class: dict[str, str] = {}  # fact -> the class its candidates were read from
        self._pools: dict[str, list[str]] = {}
        self._fit: dict[tuple, float] = {}
        self._agg_ev: dict[tuple[str, str], tuple[float, dict]] = {}  # (fact, candidate id) -> evidence of a derivation
        concrete = self.profile.concrete_classes()
        self.generic = {c for c in self.profile.schema.classes
                        if sum(1 for k in concrete if c in self.profile.schema.ancestors(k)) > settings.generic_share * max(1, len(concrete))
                        and len(concrete) > 2}

    # ── gates ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def classes_of_entity(self, entity: str, assigned: dict[str, list[str]]) -> tuple[list[str], list[str]]:
        """(the entity's own proposed classes, further classes of its subtype entities)."""
        need = self.demand.entities.get(entity)
        own = list(assigned.get(entity, []))
        sub = sorted({c for s in (need.subtypes if need else []) for c in assigned.get(s, []) if c not in own})
        return own, sub

    def readable(self, classes: list[str], path: list[str]) -> list[str]:
        return [c for c in classes if not self.profile.schema.walk(c, path)[2]]

    def route(self, cls: str, path: list[str]) -> list[str] | None:
        """The one shortest single-valued reference path from `cls` to an object on which `path` is readable (how a
        subtype's objects reach the data of the entity, e.g. an edge its platform's classification); None if there is
        none or several equally short ones."""
        found: list[list[str]] = []
        for pi in self.paths.from_class(cls):
            if pi.kind != "ref" or pi.end_list or pi.fanout:
                continue
            if self.profile.schema.walk(cls, pi.path + path)[2] or self.profile.stats(cls, pi.path).multi:
                continue
            found.append(pi.path)
        def key(route: list[str]) -> tuple[int, int]:  # shorter first; on a tie, declared references before inverse ones
            return len(route), sum(step.startswith("^") for step in route)

        best = [f for f in found if key(f) == min(map(key, found))] if found else []
        return best[0] if len(best) == 1 else None

    def readings(self, need: FactNeed, pi: PathInfo, classes: list[str], assigned: dict[str, list[str]],
                 lenient: Sequence[str] = ()) -> tuple[list[tuple[dict, str, float, dict]], dict]:
        """The value specs under which `pi` can provide `need` (spec, kind, type prior, gate results), or the failed
        gates. Deterministic: types, units, cardinality and value tables only. The path must be readable on every class
        of `classes`; classes of `lenient` (those of subtype entities) on which it is not are reported."""
        gates: dict[str, str] = {}
        kind = "direct" if pi.hops == 0 else "relational"
        for cls in classes[1:]:
            _, _, problem = self.profile.schema.walk(cls, pi.path)
            if problem:
                return [], {"path": f"fail: not readable on {cls}: {problem}"}
        gates["path"] = f"ok: {' → '.join(pi.path)}" + (f" on {len(classes)} classes" if len(classes) > 1 else "")
        classes = classes + self.readable(list(lenient), pi.path)
        multi = sum(self.profile.stats(c, pi.path).multi for c in classes)
        t = need.type
        out: list[tuple[dict, str, float, dict]] = []
        if t in ("relation", "collection"):
            if pi.kind != "ref":
                return [], {**gates, "type": f"fail: {pi.kind} is not a reference to an object"}
            many = pi.end_list or pi.fanout
            if t == "collection" and not many:
                # the rules count or quantify the objects; a twin that records at most one is read as a set of one
                gates["cardinality"] = "ok: a single reference in the twin, read as a set of at most one object"
            if t == "relation" and multi:
                # the twin has the objects; what stands in the way is the fact's declared type (Rule JSON 3.0: a
                # relation is at most one object), so this is no missing data (see `run`: `unsupported`)
                return [], {**gates, "cardinality": f"fail: {multi} objects record several here; the rules declare a relation "
                                                    "(one object), and a relation with several objects is refused"}
            if t == "relation" and many:
                # a list in the twin's schema that never holds more than one object here is that object (the binding
                # reads a list of one); a later twin with several is refused there (`not_unique`), never guessed
                gates["cardinality"] = ("warning: a list in the twin, with at most one object per object here; the rules "
                                        "declare a relation (one object), and several would be refused")
            targets = assigned.get(need.items or "", [])
            if targets and pi.end_range is None:
                return [], {**gates, "target": f"fail: the reference's target class is unknown, so it cannot be a class of {need.items}"}
            if targets and pi.end_range is not None:
                reach = set(self.profile.schema.subclasses(pi.end_range)) | {pi.end_range}
                if not reach & set(targets):
                    return [], {**gates, "target": f"fail: refers to {pi.end_range}, not to a class of {need.items} ({', '.join(targets)})"}
                if {c for c in reach if c in self.profile.by_type} <= set(targets):
                    gates["target"] = f"ok: {pi.end_range} is a class of {need.items}"
                else:
                    gates["target"] = f"ok (broad): {pi.end_range} also covers classes that are not {need.items}'s"
            else:
                gates["target"] = f"unchecked: {need.items} has no proposed class"
            gates["type"] = f"ok: {'list of references' if pi.end_list else 'single reference'}"
            out.append(({"path": pi.path}, kind, 1.0, dict(gates)))
            return out, gates
        agg = (self.aggregate_readings(need, pi, classes, gates)
               if pi.kind == "ref" and (pi.end_list or pi.fanout) and pi.end_range else [])
        scalar, sgates = self.scalar_readings(need, pi, classes, gates, kind, multi)
        if scalar or agg:
            return self.polarity(need, pi, scalar + agg), (sgates if scalar else agg[0][3])
        return [], sgates

    def polarity(self, need: FactNeed, pi: PathInfo, readings: list[tuple[dict, str, float, dict]]) -> list:
        """A yes/no fact worded as a negation ("ohne Fenster", "nicht begehbar") read from a property that is not: the
        reading that is true when the thing is there states the opposite. Its opposite (the contract's value table
        over the reading) is offered beside it, and which of the two the twin property means is a person's choice;
        nothing is preselected for such a fact (see `run`). A reading the contract cannot turn round is marked."""
        word = negation(Scorer.fact_texts(need)) if need.type == "boolean" else None
        if not word or not pi.path or negation([_humane(pi.path[-1].lstrip("^").removesuffix("[]"))]):
            return readings
        said = f"the fact is worded as a negation ({word!r})"
        out = []
        for spec, kind, prior, gates in readings:
            table, derive, opposite = spec.get("values"), spec.get("derive"), None
            if table is None and derive in (None, "positive", "any", "every") and (derive or pi.kind == "boolean"):
                opposite = {**spec, "values": {"true": False, "false": True}}
            elif table is not None and derive is None and "values" not in gates and all(isinstance(v, bool) for v in table.values()):
                opposite = {**spec, "values": {k: not v for k, v in table.items()}}  # a value matched by name: the others
            if opposite is None:
                if table is None:
                    gates = {**gates, "polarity": f"warning: {said}; this reading is true when the twin records one, and the "
                                                  "mapping contract has no opposite of it"}
                out.append((spec, kind, prior, gates))
                continue
            key = (need.name, candidate_id(spec))
            if key in self._agg_ev:
                self._agg_ev[(need.name, candidate_id(opposite))] = self._agg_ev[key]
            out.append((opposite, "derived", prior, {**gates, "polarity": f"choose: {said}; this reading is the opposite of the "
                                                                            "twin value (true when the twin says no)"}))
            out.append((spec, kind, prior, {**gates, "polarity": f"choose: {said}; this reading is true when the twin value is: "
                                                                  "right only if the twin property is itself the negation"}))
        return out

    def reference_only(self, need: FactNeed, cand: Candidate) -> str | None:
        """The reference phrase of a quantity fact worded "<measure> above/below/between <reference>" whose candidate
        property (name and documentation) shares words with the reference and none with the measure; else None."""
        ref = measured_against(strip_note(need.label)) if need.type == "quantity" else None
        last = cand.object_ids[-1] if cand.object_ids else ""
        if ref is None or "." not in last or cand.value.get("derive") == "difference":
            return None
        cls, name = last.split(".", 1)
        info = self.profile.props(cls).get(name)
        said = stems(" ".join([_humane(name), info.doc if info and info.doc else ""]))
        head, tail, phrase = ref
        return phrase if said & tail and not said & (head | stems(_humane(need.name.split(".", 1)[1]))) else None

    def scalar_readings(self, need: FactNeed, pi: PathInfo, classes: list[str], gates: dict, kind: str,
                        multi: int) -> tuple[list[tuple[dict, str, float, dict]], dict]:
        """Readings of one value at the end of the path (no aggregate)."""
        t = need.type
        out: list[tuple[dict, str, float, dict]] = []
        if pi.fanout:
            return [], {**gates, "cardinality": "fail: passes through a list; the fact needs one value"}
        if pi.kind == "ref" and not pi.end_list and t != "boolean":
            return [], {**gates, "type": f"fail: a reference to {pi.end_range}, the fact is a {t}"}
        if pi.end_list and t != "boolean":
            return [], {**gates, "cardinality": "fail: a list; the fact needs one value"}
        if multi and not pi.end_list:
            return [], {**gates, "cardinality": f"fail: {multi} objects have several values on this path"}
        info = pi.prop
        if t == "quantity":
            if pi.kind not in ("number", "integer"):
                return [], {**gates, "type": f"fail: {pi.kind}, the fact is a quantity"}
            if info is None or not info.unit:
                note = info.unit_note if info and info.unit_note else "no unit in the schema, the name or the documentation"
                return [], {**gates, "type": "ok: number", "unit": f"fail: unit unknown ({note})"}
            if dimension(info.unit) != dimension(need.unit):
                return [], {**gates, "type": "ok: number", "unit": f"fail: {info.unit} is not a unit of the same kind as {need.unit}"}
            gates["type"] = "ok: number"
            gates["unit"] = f"ok: {info.unit} (from the {info.unit_source})" + (f"; {info.unit_note}" if info.unit_note else "")
            out.append(({"path": pi.path, "unit": info.unit}, kind, 1.0, dict(gates)))
        elif t in ("number", "integer"):
            if pi.kind not in ("number", "integer"):
                return [], {**gates, "type": f"fail: {pi.kind}, the fact is a {t}"}
            if info and info.unit and dimension(info.unit) not in (None, ()):
                return [], {**gates, "type": f"fail: the twin value is in {info.unit}; the fact is a plain {t}"}
            if t == "integer" and pi.kind != "integer":
                distinct = [d for c in classes for d in (self.profile.stats(c, pi.path).distinct or [])]
                if not distinct or any(isinstance(v, (float, Decimal)) and v != int(v) for v in distinct):
                    return [], {**gates, "type": "fail: not whole numbers"}
            gates["type"] = f"ok: {pi.kind}"
            out.append(({"path": pi.path}, kind, 1.0, dict(gates)))
        elif t == "boolean":
            if pi.kind == "boolean" and not pi.end_list:
                gates["type"] = "ok: boolean"
                out.append(({"path": pi.path}, kind, 1.0, dict(gates)))
            elif pi.end_list:
                # as for a single reference (below): items that record yes/no properties of their own usually state
                # the fact themselves ("a fixed handrail": `fixed` of a handrail); that one exists is the weaker reading
                own = pi.kind == "ref" and bool(pi.end_range) and pi.end_range in self.profile.schema.classes and any(
                    i.kind == "boolean" for i in self.profile.props(pi.end_range or "").values())
                g = {**gates, "type": "ok: a list, read as 'has at least one' (nonEmpty)"
                                      + ("; its items record yes/no properties of their own, check them first" if own else "")}
                out.append(({"path": pi.path, "derive": "nonEmpty"}, "derived", 0.5 if own else 0.8, g))
            elif pi.kind in ("enum", "text"):
                values = self.values_of(pi, classes)
                if not values:
                    return [], {**gates, "type": f"fail: {pi.kind} without a known set of values"}
                best = self.true_value(need, values)
                if best is None and (pi.kind != "enum" or len(values) > MAX_TRUE_VALUES):
                    return [], {**gates, "type": f"fail: no value of {', '.join(map(str, values[:6]))} matches {need.label!r}"}
                if best is None:
                    # a declared enum with a few values can state the fact although no value is worded like it (another
                    # language, another vocabulary): each value is offered as the one that means true, ranked by how
                    # close its name is, never proposed on that alone. Which value it is, a person decides.
                    for v in values:
                        spec = {"path": pi.path, "values": {str(x): x == v for x in values}}
                        vev, vfeats = self.value_evidence(need, pi, classes[0], v)
                        self._agg_ev[(need.name, candidate_id(spec))] = (vev, vfeats)
                        g = {**gates, "type": f"ok: {pi.kind} read through a value table: {v!r} means true, the other values false",
                             "values": "choose: no value is worded like the fact; which value (or values) means it is a person's decision"}
                        out.append((spec, "derived", 0.5, g))
                    return out, gates
                g = {**gates, "type": f"ok: {pi.kind} read through a value table: {best!r} means true, the other values false"}
                out.append(({"path": pi.path, "values": {str(v): v == best for v in values}}, "derived", 0.8, g))
            elif pi.kind == "ref" and not pi.end_list:
                # an object that records booleans of its own usually states the fact itself ("instructions: enclosed");
                # that it exists is then the weaker reading
                own = bool(pi.end_range) and pi.end_range in self.profile.schema.classes and any(
                    i.kind == "boolean" for i in self.profile.props(pi.end_range or "").values())
                g = {**gates, "type": f"ok: a reference to {pi.end_range} read as 'exists' (a recorded reference is true; "
                                      "an omitted one stays unknown, never false)"
                                      + ("; the referenced class records booleans of its own, check them first" if own else "")}
                out.append(({"path": pi.path, "derive": "exists"}, "derived", 0.4 if own else 0.7, g))
            elif pi.kind in ("integer", "number") and not (info and info.unit and dimension(info.unit)):
                g = {**gates, "type": f"ok: a {pi.kind} read as 'more than zero' (positive): a recorded count read as "
                                      "'has at least one'; an omitted number stays unknown"}
                out.append(({"path": pi.path, "derive": "positive"}, "derived", 0.7, g))
            else:
                return [], {**gates, "type": f"fail: {pi.kind} is not a boolean"}
        elif t == "enum":
            if pi.kind not in ("enum", "text"):
                return [], {**gates, "type": f"fail: {pi.kind}, the fact is an enum"}
            values = self.values_of(pi, classes)
            if not values:
                return [], {**gates, "type": f"fail: {pi.kind} without a known set of values"}
            table, unmatched = self.value_table(need, values)
            if not table and pi.kind == "enum":
                pattern_table = self._prefixed_numeric_table(
                    need, values
                )

                if pattern_table:
                    g = {
                        **gates,
                        "type": (
                            "ok: enum read through a tentative "
                            "numeric code value table"
                        ),
                        "values": (
                            "choose: consistent numeric suffixes "
                            "suggest a translation; verify the meaning "
                            "of every value before confirming"
                        ),
                    }

                    spec = {
                        "path": pi.path,
                        "values": pattern_table,
                    }

                    out.append((spec, "derived", 0.5, g))
                    return out, gates
            if not table:
                # a declared enum, or a text whose few values repeat across objects (categorical), has the fact's type:
                # unmatched values leave its meaning open, they do not show that the data is missing
                categorical = pi.kind == "enum" or all(
                    0 < self.profile.stats(c, pi.path).filled and len(self.profile.stats(c, pi.path).distinct or []) <
                    self.profile.stats(c, pi.path).filled for c in classes)
                return [], {**gates, "type": f"fail: no value of {', '.join(map(str, values[:6]))} matches a value of the fact",
                            **({"values": "fail: unknown which twin value means which value of the fact"} if categorical else {})}
            g = {**gates, "type": f"ok: {pi.kind} read through a value table ({len(table)} of {len(values)} values matched)"}
            if unmatched:
                g["values"] = f"warning: {', '.join(map(str, unmatched))} not matched; such objects are reported, not read"
            spec = {"path": pi.path, "values": table}
            out.append((spec, "direct" if pi.hops == 0 else "relational", 0.95 if not unmatched else 0.85, g))
        elif t == "text":
            if pi.kind not in ("text", "enum"):
                return [], {**gates, "type": f"fail: {pi.kind}, the fact is a text"}
            gates["type"] = f"ok: {pi.kind}"
            out.append(({"path": pi.path}, kind, 1.0, dict(gates)))
        elif t in ("date", "duration"):
            if pi.kind != t:
                return [], {**gates, "type": f"fail: {pi.kind}, the fact is a {t}"}
            gates["type"] = f"ok: {t}"
            out.append(({"path": pi.path}, kind, 1.0, dict(gates)))
        else:
            return [], {**gates, "type": f"fail: facts of type {t} are not proposed automatically"}
        return out, gates

    # ── derivations over the items of a list (aggregates) ──────────────────────────────────────────────────────────
    def item_values(self, item_cls: str, name: str, info: PropInfo) -> list:
        """The values a categorical property of the items has: an enum's values, or the few texts the objects record."""
        if info.kind == "enum" and info.enum_values:
            return list(info.enum_values)
        seen: list = []
        filled = 0
        for c in self.class_set(item_cls) or [item_cls]:
            st = self.profile.stats(c, [name])
            if st.distinct is None:
                return []
            filled += st.filled
            seen += [v for v in st.distinct if v not in seen]
        # a category repeats: a text that is different on every object names the object (an identifier), it is no kind
        if not seen or len(seen) > MAX_DISTINCT or not all(isinstance(v, str) for v in seen) or len(seen) >= filled:
            return []
        return seen

    def agg_evidence(self, need: FactNeed, item_cls: str, names: list[str], doc: str = "") -> tuple[float, dict]:
        cache = (need.name, item_cls, tuple(names), doc)
        if cache in self._evidence:
            return self._evidence[cache]
        self._evidence[cache] = self._agg_evidence(need, item_cls, names, doc)
        return self._evidence[cache]

    def _agg_evidence(self, need: FactNeed, item_cls: str, names: list[str], doc: str = "") -> tuple[float, dict]:
        left = Scorer.fact_texts(need)
        lex = Scorer.lexical(left, names, doc)
        feats: dict = {"lexical": lex}
        sem = None
        if self.scorer.sim is not None:
            key = f"items:{item_cls}"
            if key not in self._pools:
                props = self.profile.props(item_cls)
                self._pools[key] = _unique([_humane(n) for n in props] + [p.doc for p in props.values() if p.doc]
                                           + [_humane(item_cls), self.paths.label(item_cls)])
            sem = self.scorer.semantic(left, names, doc, self._pools[key] + names)
            if sem is not None:
                feats["semantic"] = sem
        return max(lex, sem or 0.0), feats

    def aggregate_readings(self, need: FactNeed, pi: PathInfo, classes: list[str],
                           gates: dict) -> list[tuple[dict, str, float, dict]]:
        """Values computed from the items of the list at the end of `pi`: how many (count), a total / largest /
        smallest number (sum / max / min), whether some / every item holds a boolean (any / every), whether an item of
        a named kind exists (any with `where`). Each passes type and unit gates; which one the rule means is ranked by
        names and by grammatical cues (`text.cues`: "total", "highest", "all", "a", ...), never decided by them: without
        a cue the readings stay equally likely and the fact is ambiguous. Open world throughout (binding `_aggregate`)."""
        t, item_cls = need.type, pi.end_range
        if t not in ("boolean", "integer", "number", "quantity") or not item_cls or item_cls not in self.profile.schema.classes:
            return []
        props = self.profile.props(item_cls)
        cue = cues([need.label, _humane(need.name.split(".", 1)[1])])
        list_name = _humane(pi.path[-1])
        base = {**gates, "cardinality": f"ok: the items of the list {' → '.join(pi.path)} ({self.paths.label(item_cls)})"}
        out: list[tuple[dict, str, float, dict]] = []

        list_doc = pi.prop.doc if pi.prop and pi.prop.doc else ""  # what the list itself is documented to hold

        def add(spec: dict, prior: float, note: str, names: list[str], doc: str = "") -> None:
            ev, feats = self.agg_evidence(need, item_cls, names, doc)
            if list_doc and list_doc != doc:  # "segments ...; their sum is the escape distance" names the derived value
                lev, lfeats = self.agg_evidence(need, item_cls, names, list_doc)
                if lev > ev:
                    ev, feats = lev, {**lfeats, "listDoc": 1.0}
            self._agg_ev[(need.name, candidate_id(spec))] = (ev, {**feats, **({"cue": 1.0} if prior >= 0.85 else {})})
            out.append((spec, "derived", prior, {**base, "type": f"ok: {note}; open world: an omitted list, or an item "
                                                                  "without the value, leaves it unknown"}))

        if t == "integer" or (t == "number" and not need.unit):
            add({"path": pi.path, "derive": "count"}, 0.85 if "count" in cue else 0.6, "the number of items (count)",
                [list_name, f"number of {list_name}"])
        if t == "quantity" and need.unit:
            want = cue & {"sum", "min", "max"}
            split = self.nested_split(pi)
            for name, info in sorted(props.items()):
                if (info.kind not in ("number", "integer") or info.is_list or not info.unit
                        or dimension(info.unit) != dimension(need.unit)):
                    continue
                for d in ("sum", "max", "min"):
                    prior = (0.9 if d in want else 0.25) if want else 0.55
                    if d == "sum" and pi.fanout:
                        prior *= 0.7  # a total over the items of several lists
                    across = " of all lists together" if pi.fanout else ""
                    add({"path": pi.path, "derive": d, "item": [name], "unit": info.unit}, prior,
                        {"sum": "the total", "max": "the largest single", "min": "the smallest single"}[d]
                        + f" {name} of the items{across}", [_humane(name), f"{list_name} {_humane(name)}"], info.doc)
                if split:
                    # the items sit in one list per outer item (the segments of each route): the smallest / largest
                    # per-list total ("the shortest route") is another value than the total over all lists or one
                    # item's extreme. Offered beside them and told apart in words; which one a rule means is the
                    # reviewer's decision, never substituted here.
                    outer, inner = split
                    each, parts = _humane(outer[-1]), _humane(inner[-1])
                    for d in ("min", "max"):
                        prior = (0.9 if d in want else 0.25) if want else 0.55
                        add({"path": outer, "derive": d, "item": {"path": inner, "derive": "sum", "item": [name]}, "unit": info.unit},
                            prior, f"per item of {each}: the total {name} of its {parts}; then the "
                                   f"{'smallest' if d == 'min' else 'largest'} of these totals (not one total across {each})",
                            [_humane(name), f"{list_name} {_humane(name)}"], info.doc)
        if t == "boolean":
            quant = cue & {"all", "some"}
            for name, info in sorted(props.items()):
                if info.kind != "boolean" or info.is_list:
                    continue
                for d in ("any", "every"):
                    prior = (0.85 if d == ("every" if "all" in quant else "any") else 0.3) if len(quant) == 1 else 0.55
                    add({"path": pi.path, "derive": d, "item": [name]}, prior,
                        ("some item" if d == "any" else "every item (true for an empty list)") + f" has {name} true",
                        [_humane(name), f"{list_name} {_humane(name)}"], info.doc)
            for name, info in sorted(props.items()):
                if info.kind not in ("enum", "text") or info.is_list:
                    continue
                values = self.item_values(item_cls, name, info)
                best = self.where_value(need, values) if values else None
                if best is None:
                    continue
                where = [{"path": [name], "equals": best}]
                add({"path": pi.path, "derive": "any", "where": where}, 0.8, f"some item has {name} = {best!r}",
                    [_humane(str(best)), f"{list_name} {_humane(str(best))}"])
                for bname, binfo in sorted(props.items()):
                    if binfo.kind == "boolean" and not binfo.is_list:
                        # about as likely as the filter alone: whether the item's state matters is the reviewer's call
                        add({"path": pi.path, "derive": "any", "where": where, "item": [bname]}, 0.77,
                            f"some item with {name} = {best!r} has {bname} true",
                            [f"{_humane(str(best))} {_humane(bname)}", _humane(str(best))])
        return out

    @staticmethod
    def nested_split(pi: PathInfo) -> tuple[list[str], list[str]] | None:
        """(path to the outer list, path from each of its items to the item's own list) when `pi` passes through
        exactly one list before it ends at a list; None otherwise (aggregates are nested one level only)."""
        through = [i for i, step in enumerate(pi.path) if step.endswith("[]")]
        if len(through) != 1 or not pi.end_list or through[0] == len(pi.path) - 1:
            return None
        k = through[0]
        return pi.path[:k] + [pi.path[k][:-2]], pi.path[k + 1:]

    def where_value(self, need: FactNeed, values: list) -> object | None:
        """The one value of a categorical item property that the fact's label names ("safety" in "has safety lighting"):
        lexical or semantic evidence of at least 0.4 and clearly ahead of every other value. Only a candidate filter:
        ranking and a person decide."""
        exact = self.true_value(need, values)
        if exact is not None:
            return exact
        texts = [need.label, _humane(need.name.split(".", 1)[1])]
        scored = sorted(((max(lexical(texts, [_humane(str(v))]),
                              max((self.scorer.sim.cosine(t, _humane(str(v))) for t in texts), default=0.0)
                              if self.scorer.sim is not None else 0.0), str(v), v) for v in values), reverse=True)
        if not scored or scored[0][0] < 0.4 or (len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.08):
            return None
        return scored[0][2]

    def product_of(self, need: FactNeed, classes: list[str]) -> str | None:
        """For a quantity no candidate provides: two numbers of the entity's classes (or of the items of one of its
        lists) whose units multiply to the fact's unit, i.e. the value would be their product, which the mapping
        contract does not compute. A description of the pair, or None."""
        want = dimension(need.unit)
        if not want:
            return None

        def mul(a: tuple, b: tuple) -> tuple:
            out: dict = {}
            for base, exp in (*a, *b):
                out[base] = out.get(base, 0) + exp
            return tuple(sorted((k, v) for k, v in out.items() if v))

        left = Scorer.fact_texts(need)

        def named(texts: list[str]) -> float:
            sem = max((self.scorer.sim.cosine(a, b) for a in left for b in texts if a and b), default=0.0) \
                if self.scorer.sim is not None else 0.0
            return max(Scorer.lexical(left, texts, ""), sem)

        for cls in classes:
            # the object's own measures first (a hall's area is its width times its length); the items of one of its
            # lists only when the list is named like the fact: any two lengths multiply to an area, and a building's
            # "total area of its units" is not the product of its lift cabins' width and depth
            spots = [("", self.profile.props(cls))]
            spots += [(f"{n}[] → ", self.profile.props(i.range)) for n, i in sorted(self.profile.props(cls).items())
                      if i.kind == "ref" and i.is_list and i.range and i.range in self.profile.schema.classes
                      and named(_unique([_humane(n), _humane(i.range), self.paths.label(i.range)])) >= self.settings.evidence_floor]
            for where, props in spots:
                nums: list[tuple[str, tuple]] = []
                for n, i in sorted(props.items()):
                    dim = dimension(i.unit) if i.kind in ("number", "integer") and not i.is_list and i.unit else None
                    if dim:
                        nums.append((n, dim))
                for k, (a, da) in enumerate(nums):
                    for b, db in nums[k + 1:]:
                        if mul(da, db) == want:
                            return f"{where}{a} × {where}{b}" + (" summed over the items" if where else "")
        return None

    def values_of(self, pi: PathInfo, classes: list[str]) -> list:
        if pi.kind == "enum" and pi.prop and pi.prop.enum_values:
            return list(pi.prop.enum_values)
        seen: list = []
        for c in classes:
            d = self.profile.stats(c, pi.path).distinct
            if d is None:
                return []
            seen += [v for v in d if v not in seen]
        return seen if 0 < len(seen) <= MAX_DISTINCT and all(isinstance(v, str) for v in seen) else []

    @staticmethod
    def _prefixed_numeric_table(
        need: FactNeed, values: list
    ) -> dict:
        """A consistent numeric code pattern for human review only.

        Matching numeric suffixes do not prove semantic equivalence.
        Require a complete, unambiguous one-to-one correspondence.
        """
        rule_values = list(need.values)

        if len(values) < 2 or len(values) != len(rule_values):
            return {}

        if not all(
            isinstance(v, str)
            and re.fullmatch(r"(?:0|[1-9][0-9]*)", v)
            for v in rule_values
        ):
            return {}

        if len(set(rule_values)) != len(rule_values):
            return {}

        table: dict[str, str] = {}
        prefixes = set()

        for value in values:
            if not isinstance(value, str):
                return {}

            match = re.fullmatch(
                r"([A-Za-z]+)(0|[1-9][0-9]*)",
                value,
            )

            if match is None:
                return {}

            prefix, number = match.groups()
            prefixes.add(prefix)

            if number not in rule_values:
                return {}

            if value in table or number in table.values():
                return {}

            table[value] = number

        if len(prefixes) != 1:
            return {}

        if set(table.values()) != set(rule_values):
            return {}

        return table

    def _value_match(self, a: str, b: str) -> float:
        if fold(a).strip() == fold(b).strip():
            return 1.0
        lex = max(dice(trigrams(a), trigrams(b)), 1.0 if stems(a) and stems(a) == stems(b) else 0.0)
        sem = 0.0
        if self.scorer.sim is not None:
            sem = self.scorer.sim.cosine(_humane(a), _humane(b))
        return max(lex, sem)

    def value_table(self, need: FactNeed, values: list) -> tuple[dict, list]:
        """twin value -> rule value where one rule value clearly matches (mutual best, similarity >= 0.6)."""
        rule_values = [str(v) for v in need.values]
        if self.scorer.sim is not None:
            self.scorer.sim.prepare([_humane(str(v)) for v in values] + [_humane(v) for v in rule_values])
        table, unmatched = {}, []
        for tv in values:
            scores = sorted(((self._value_match(str(tv), rv), rv) for rv in rule_values), reverse=True)
            if not scores or scores[0][0] < 0.6 or (len(scores) > 1 and scores[1][0] >= scores[0][0] - 0.05):
                unmatched.append(tv)
                continue
            rv = scores[0][1]
            back = max(values, key=lambda v: self._value_match(str(v), rv))
            if back != tv:
                unmatched.append(tv)
                continue
            original = next(v for v in need.values if str(v) == rv)
            table[str(tv)] = original
        return table, unmatched

    def value_evidence(self, need: FactNeed, pi: PathInfo, cls: str, value: object) -> tuple[float, dict]:
        """Evidence that `value` of the categorical property at `pi` is the one that states the boolean fact: the
        property's own evidence, raised by how close the value's name is to the fact's wording."""
        ev, feats = self.evidence(need, pi, cls)
        texts = [need.name.split(".", 1)[1], need.label]
        close = max(lexical(texts, [str(value)]),
                    self.scorer.sim.cosine(need.label, _humane(str(value))) if self.scorer.sim is not None else 0.0)
        return max(ev, close), {**feats, "value": max(0.0, close)}

    def true_value(self, need: FactNeed, values: list) -> object | None:
        texts = [need.name.split(".", 1)[1], need.label]
        scored = []
        for v in values:
            lex = lexical(texts, [str(v)])
            sem = self.scorer.sim.cosine(need.label, _humane(str(v))) if self.scorer.sim is not None else 0.0
            scored.append((max(lex, sem), v))
        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored or scored[0][0] < 0.6 or (len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.1):
            return None
        return scored[0][1]

    # ── entities ──────────────────────────────────────────────────────────────────────────────────────────────────
    def class_set(self, cls: str) -> list[str]:
        """The classes a proposal for `cls` covers: `cls` and its subclasses, those that objects have as their type
        (objects of a subclass are objects of the class)."""
        tree = [cls, *sorted(c for c in self.profile.schema.subclasses(cls) if c != cls)]
        if not any(c in self.profile.by_type for c in tree):
            return []
        concrete = set(self.profile.concrete_classes())
        return [c for c in tree if c in concrete or c in self.profile.by_type]

    def class_texts(self, cls: str) -> tuple[list[str], str]:
        label, comment = self.profile.doc(cls)
        return _unique([_humane(cls), label or ""]), comment or ""

    def entity_candidates(self, assigned: dict[str, list[str]] | None = None) -> dict[str, list[dict]]:
        assigned = assigned or {}
        classes = [c for c in self.profile.schema.classes if c not in self.generic and self.class_set(c)]
        texts = {c: self.class_texts(c) for c in classes}
        pool = _unique([t for names, doc in texts.values() for t in [*names, doc]])
        # a word that the texts of several classes use tells them apart less than a word of one class: the qualifier
        # of "necessary corridor" is in the description of every "necessary …" class, "corridor" in one
        used: dict[str, int] = {}
        for names, doc in texts.values():
            for stem in frozenset().union(*(stems(t) for t in [*names, doc])):
                used[stem] = used.get(stem, 0) + 1
        weight = {stem: 1 / n for stem, n in used.items()}
        out: dict[str, list[dict]] = {}
        for name, need in self.demand.entities.items():
            left = _unique([_humane(name), strip_note(need.label)])
            own = [self.demand.facts[f] for f in sorted(need.facts) if f in self.demand.facts]
            incoming = [f for f in self.demand.facts.values()
                        if f.items == name and f.type in ("relation", "collection") and assigned.get(f.entity)]
            scored = []
            # a reviewed ontology mapping that is no equivalence (closeMatch, broadMatch, …) preselects nothing, but a
            # person did say that the term and the class belong together: evidence for the class, as strong as its name
            hinted = {h.get("class"): h for h in (self.anchors.hints.get(name, []) if self.anchors else []) if h.get("class")}
            for c in classes:
                candidate_classes = self.class_set(c)
                names, doc = texts[c]
                support = (
                    self.support(name, own, incoming, candidate_classes, assigned)
                    if own or incoming else None
                )

                lex = Scorer.lexical(left, names, doc, weight)
                if support is None or support < 0.20:
                    query_stems = frozenset().union(
                        *(stems(t) for t in left)
                    )
                    class_stems = frozenset().union(
                        *(stems(t) for t in [*names, doc])
                    )

                    exact_identifier = any(
                        fold(left[0]).replace(" ", "")
                        == fold(n).replace(" ", "")
                        for n in names
                    )

                    if query_stems and not exact_identifier:
                        shared_stems = query_stems & class_stems

                        total = sum(
                            weight.get(s, 1.0)
                            for s in query_stems
                        )
                        matched = sum(
                            weight.get(s, 1.0)
                            for s in shared_stems
                        )
                        lex *= matched / total

                        # A single shared five-character prefix is
                        # not enough evidence of equal meaning.
                        if len(shared_stems) == 1:
                            shared = next(iter(shared_stems))

                            source_words = {
                                w
                                for text in left
                                for w in words(text)
                                if shared in stems(w)
                            }
                            target_words = {
                                w
                                for text in [*names, doc]
                                for w in words(text)
                                if shared in stems(w)
                            }

                            word_similarity = max(
                                (
                                    SequenceMatcher(
                                        None, source, target
                                    ).ratio()
                                    for source in source_words
                                    for target in target_words
                                ),
                                default=0.0,
                            )
                            lex *= word_similarity

                sem = self.scorer.semantic(
                    left, names, doc, pool, words_in_doc=False
                )
                name_ev = (
                    lex if sem is None
                    else 0.85 * max(lex, sem) + 0.15 * min(lex, sem)
                )
                if c in hinted:
                    name_ev = max(name_ev, HINT_EVIDENCE)

                # Diagnostic evidence only: preserve the existing support score
                # and candidate ranking. Use the same class as support().
                support_class = candidate_classes[0]
                direct_fact_support = (
                    sum(self._fits(need, support_class, assigned, max_hops=0) for need in own)
                    / len(own)
                    if own else None
                )
                reachable_fact_support = (
                    support
                    if own and not incoming
                    else (
                        sum(
                            self._fits(need, support_class, assigned, max_hops=1)
                            for need in own
                        ) / len(own)
                        if own else None
                    )
                )

                score = name_ev if support is None else 0.5 * name_ev + 0.5 * support

                feats = {
                    "lexical": lex,
                    **({"semantic": sem} if sem is not None else {}),
                    **({"support": support} if support is not None else {}),
                    **(
                        {"directFactSupport": direct_fact_support}
                        if direct_fact_support is not None else {}
                    ),
                    **(
                        {"reachableFactSupport": reachable_fact_support}
                        if reachable_fact_support is not None else {}
                    ),
                    **({"ontologyHint": 1.0} if c in hinted else {}),
                }

                scored.append({"classes": candidate_classes, "via": c, "score": score, "features": feats,
                               **({"hint": hinted[c]} if c in hinted else {})})
            scored.sort(key=lambda s: (-round(s["score"], 6), -len(s["classes"]), s["via"]))  # ties: the wider class set
            out[name] = scored
        return out

    @staticmethod
    def specificity(need: FactNeed, kind: str, gates: dict) -> float:
        """How telling it is that a property passes the gates for this fact, before any name evidence: a reference to
        the class proposed for the item entity, or a quantity whose unit has the same dimension, is telling; a
        boolean or plain number is not (every boolean passes)."""
        if kind == "derived":
            return 0.3
        if need.type in ("relation", "collection"):
            return {"exact": 1.0, "broad": 0.5}.get(_target(gates) or "", 0.6)
        return {"quantity": 1.0, "enum": 0.9, "date": 0.6, "duration": 0.6}.get(need.type, 0.35)

    def _fits(self, need: FactNeed, cls: str, assigned: dict[str, list[str]], max_hops: int = 1) -> float:
        key = (need.name, cls, tuple(assigned.get(need.items or "", ())), max_hops)
        if key not in self._fit:
            best = 0.0
            for pi in self.paths.from_class(cls):
                if pi.hops > max_hops:
                    continue
                specs = self.readings(need, pi, [cls], assigned)[0]
                if not specs:
                    continue
                ev = self.evidence(need, pi, cls)[0]
                spec = max(self.specificity(need, kind, g) for _, kind, _, g in specs)
                best = max(best, spec * (0.5 + 0.5 * ev) * 0.9 ** pi.hops)
            self._fit[key] = best
        return self._fit[key]

    def support(self, entity: str, own: list[FactNeed], incoming: list[FactNeed], classes: list[str],
                assigned: dict[str, list[str]]) -> float:
        """How well `classes` fit the entity's data, by types and units first (the language-independent part of the
        evidence), then by names. Per own fact: the best property passing the gates (directly, or one reference
        away at 0.9), weighted by `specificity` and by (0.5 + 0.5 * evidence). Per relation of an already proposed
        entity whose items are this entity: whether that entity's class refers to `classes`. The mean of both."""
        if not classes:
            return 0.0
        fits = [self._fits(need, classes[0], assigned) for need in own]
        trial = {**assigned, entity: classes}
        for need in incoming:
            owner = assigned[need.entity][0]
            best = 0.0
            for pi in self.paths.from_class(owner):
                if pi.hops <= 1:
                    specs = self.readings(need, pi, [owner], trial)[0]
                    if specs:
                        best = max(best, {"exact": 1.0, "broad": 0.4}.get(_target(specs[0][3]) or "", 0.0) * 0.9 ** pi.hops)
            fits.append(best)
        return sum(fits) / len(fits) if fits else 0.0

    def related(self, a: str, b: str) -> bool:
        """Entities in a subtype relation (one `is` the other, transitively)."""
        ea, eb = self.demand.entities.get(a), self.demand.entities.get(b)
        return bool(ea and eb and (b in ea.parents or a in eb.parents))

    def _plan_global_entities(
        self,
        assigned: dict[str, list[str]],
        info: dict[str, dict],
        taken: dict[str, set[str]],
    ) -> set[str]:
        """Resolve small competing entity-class groups jointly.

        This is a conservative bounded planner, not an unrestricted
        global optimizer. Reviewed choices remain fixed; larger groups,
        unsupported alternatives, and subtype-sharing groups retain
        the existing assignment behavior.
        """
        from itertools import product

        held_for_review: set[str] = set()

        if self.shared_classes:
            return held_for_review

        remaining = [
            name for name in self.demand.entities
            if name not in assigned
        ]
        if len(remaining) < 2:
            return held_for_review

        candidates = self.entity_candidates(assigned)
        available: dict[str, list[dict]] = {}

        for name in remaining:
            original = candidates.get(name, [])[:8]

            # Ontology hints may require a separate human judgement.
            # Do not resolve such evidence through score addition.
            if any(option.get("hint") for option in original):
                continue

            options = []
            for option in original:
                classes = option["classes"]
                if not classes or option["score"] < self.settings.entity_floor:
                    continue

                blocked = any(
                    owner != name and not self.related(owner, name)
                    for cls in classes
                    for owner in taken.get(cls, ())
                )
                if not blocked:
                    options.append(option)

            if options:
                available[name] = options

        # Build contention components: only entities competing for
        # at least one concrete twin class need joint optimization.
        graph: dict[str, set[str]] = {name: set() for name in available}
        names = sorted(available)

        for index, left in enumerate(names):
            left_classes = {
                cls for option in available[left]
                for cls in option["classes"]
            }
            for right in names[index + 1:]:
                right_classes = {
                    cls for option in available[right]
                    for cls in option["classes"]
                }
                if left_classes & right_classes:
                    graph[left].add(right)
                    graph[right].add(left)

        visited: set[str] = set()

        for start in names:
            if start in visited:
                continue

            component = []
            pending = [start]

            while pending:
                current = pending.pop()
                if current in visited:
                    continue
                visited.add(current)
                component.append(current)
                pending.extend(sorted(graph[current] - visited))

            component.sort()

            # Larger groups fall back to the existing greedy path.
            if not 2 <= len(component) <= 4:
                continue

            # Subtype/parent class sharing requires the existing
            # carve-out semantics rather than exclusive matching.
            if any(
                self.related(left, right)
                for index, left in enumerate(component)
                for right in component[index + 1:]
            ):
                continue

            # Relationship-dependent or multi-class entities need
            # iterative support and subtype-aware class handling.
            # Only optimize independent, single-class assignments.
            if any(
                len(option["classes"]) != 1
                for name in component
                for option in available[name]
            ):
                continue

            # A relationship can change candidate support once
            # its other entity has been assigned. Do not freeze
            # these scores before the iterative rounds.
            facts = getattr(self.demand, "facts", {})

            if any(
                fact.type in ("relation", "collection")
                and fact.items
                and (
                    fact.entity in component
                    or fact.items in component
                )
                for fact in facts.values()
            ):
                continue

            solutions = []

            for combination in product(
                *(available[name] for name in component)
            ):
                claimed: set[str] = set()
                compatible = True

                for option in combination:
                    classes = set(option["classes"])
                    if claimed & classes:
                        compatible = False
                        break
                    claimed.update(classes)

                if compatible:
                    total = sum(
                        option["score"] for option in combination
                    )
                    solutions.append((total, combination))

            # Never force an incomplete global assignment.
            # Leave partially satisfiable groups to the existing
            # conservative greedy/conflict handling.
            if not solutions:
                continue

            solutions.sort(
                key=lambda solution: (
                    -round(solution[0], 10),
                    tuple(
                        (option["via"], tuple(option["classes"]))
                        for option in solution[1]
                    ),
                )
            )

            best_score, best_options = solutions[0]

            near_best = [
                combination
                for score, combination in solutions
                if best_score - score <= self.settings.entity_margin
            ]

            for index, name in enumerate(component):
                selected = best_options[index]

                ambiguous = any(
                    alternative[index]["classes"]
                    != selected["classes"]
                    for alternative in near_best
                )

                if ambiguous:
                    # Do not let tentative global choices occupy classes
                    # or provide support to later assignment rounds.
                    held_for_review.add(name)
                    info[name] = {
                        "status": "ambiguous",
                        "classes": [],
                        "via": None,
                        "score": selected["score"],
                        "features": selected["features"],
                        "note": (
                            "competing globally compatible assignments "
                            "are similarly supported; human review required"
                        ),
                    }
                    continue

                assigned[name] = list(selected["classes"])

                for cls in selected["classes"]:
                    taken.setdefault(cls, set()).add(name)

                info[name] = {
                    "status": "proposed",
                    "classes": list(selected["classes"]),
                    "via": selected["via"],
                    "score": selected["score"],
                    "features": selected["features"],
                    "note": (
                        "selected from a bounded globally compatible "
                        "assignment; reviewer confirmation required"
                    ),
                }

        return held_for_review

    def assign(self) -> tuple[dict[str, list[str]], dict[str, dict]]:
        """One proposal per entity, best supported first. A twin class realises one entity (the mapping contract
        refuses two), except along the rule set's own hierarchy: where a subtype entity's classes lie inside its
        supertype's class set, they are carved out of the supertype's."""
        assigned: dict[str, list[str]] = {}
        info: dict[str, dict] = {}
        taken: dict[str, set[str]] = {}
        unknown = sorted({c for classes in self.overrides.values() for c in classes} - set(self.profile.schema.classes))
        if unknown:
            raise ValueError(f"entityClasses names classes the twin does not have: {', '.join(unknown[:8])}")
        for name, classes in self.overrides.items():
            if name in self.demand.entities:
                assigned[name] = list(classes)
                for c in classes:
                    taken.setdefault(c, set()).add(name)
                info[name] = {"status": "proposed", "classes": list(classes), "via": None, "score": None, "features": {},
                              "note": "classes chosen by the reviewer", "reviewed": True}
        concrete = set(self.profile.concrete_classes())
        for name, anchor in (self.anchors.accepted() if self.anchors else {}).items():
            if name in assigned or name not in self.demand.entities or anchor.root_class is None:
                continue
            classes = [c for c in anchor.classes if c in concrete or c in self.profile.by_type] or [anchor.root_class]
            assigned[name] = classes
            for c in classes:
                taken.setdefault(c, set()).add(name)
            review = anchor.definitions[0]["review"]
            note = (f"preselected from a reviewed ontology mapping ({anchor.relation} {anchor.term_id}; reviewed by "
                    f"{review['reviewer']} on {review['decidedAt'][:10]}); confirm it here to use it")
            if anchor.state != "confirmed":
                note += "; not confirmed here: " + "; ".join(anchor.unverified)
            if anchor.partial:
                note += "; " + str(anchor.coverage_note())
            info[name] = {"status": "proposed", "classes": classes, "via": anchor.root_class, "score": None, "features": {},
                          "note": note, "reviewed": anchor.state == "confirmed", "anchor": anchor.as_json(),
                          **({"partial": True} if anchor.partial else {})}
        overlap = [{"class": c, "entities": sorted(n)} for c, n in sorted(taken.items())
                   if len(n) > 1 and not any(self.related(a, b) for a in n for b in n if a < b)]
        if overlap and not self.shared_classes:
            raise ClassConflict(overlap)
        for o in overlap:
            for name in o["entities"]:
                shared = info[name].setdefault("sharedWith", [])
                shared += [x for x in o["entities"] if x != name and x not in shared]
        global_review = self._plan_global_entities(assigned, info, taken)
        conflicts: dict[str, list[str]] = {}
        cands: dict[str, list[dict]] = {}
        for round_ in range(1, self.settings.entity_rounds + 1):
            # Only independently proposed or reviewed assignments
            # can provide relational evidence in later rounds.
            # Ambiguous assignments remain tentative.
            evidence_assignments = {
                name: classes
                for name, classes in assigned.items()
                if info.get(name, {}).get("status") == "proposed"
            }
            cands = self.entity_candidates(evidence_assignments)
            order = sorted(((s["score"], n, i) for n, ss in cands.items() if n not in assigned and n not in global_review for i, s in enumerate(ss[:8])),
                           key=lambda x: (-x[0], x[1], x[2]))
            added = False
            for score, name, i in order:
                if name in assigned or score < self.settings.entity_floor:
                    continue
                option = cands[name][i]
                clash = sorted({o for c in option["classes"] for o in taken.get(c, ()) if not self.related(o, name)})
                if clash:
                    msg = f"{option['via']} is proposed for {', '.join(clash)}"
                    if msg not in conflicts.get(name, []):
                        conflicts.setdefault(name, []).append(msg)
                    continue
                assigned[name] = list(option["classes"])
                added = True
                for c in option["classes"]:
                    taken.setdefault(c, set()).add(name)
                # the next best class that could still be chosen: one that realises another entity already cannot
                runner = next((s for s in cands[name] if s is not option and not set(s["classes"]) & set(option["classes"])
                               and not any(o != name and not self.related(o, name) for c in s["classes"] for o in taken.get(c, ()))),
                              None)
                ambiguous = runner is not None and runner["score"] >= option["score"] - self.settings.entity_margin
                hint = option.get("hint")
                notes = [f"{runner['via']} is about as well supported"] if runner is not None and ambiguous else []
                if hint:
                    notes.append(f"a reviewed ontology mapping ({hint.get('relation')} {hint.get('curie') or hint.get('termId')}) "
                                 "points to this class; it is no equivalence, so check that the class holds what the rules mean")
                info[name] = {"status": "ambiguous" if ambiguous else "proposed", "classes": list(option["classes"]),
                              "via": option["via"], "score": option["score"], "features": option["features"], "round": round_,
                              "note": "; ".join(notes) or None}
            if not added:
                break
        # Refine initially ambiguous assignments using only entities
        # independently proposed in the assignment rounds. Ambiguous
        # assignments must not provide evidence for one another.
        stable = {
            name: assigned[name]
            for name, result in info.items()
            if name in assigned and result["status"] == "proposed"
        }
        if stable:
            refined = self.entity_candidates(stable)
            stable_taken: dict[str, set[str]] = {}
            for owner, classes in stable.items():
                for cls in classes:
                    stable_taken.setdefault(cls, set()).add(owner)

            for name, result in info.items():
                if result["status"] != "ambiguous" or name not in assigned:
                    continue
                # Never change an explicit review or ontology choice.
                if result.get("reviewed") or result.get("round") is None:
                    continue

                options = refined.get(name, [])
                selected = next(
                    (
                        option for option in options
                        if option["via"] == result["via"]
                        and option["classes"] == assigned[name]
                    ),
                    None,
                )
                if (
                    selected is None
                    or not options
                    or options[0] is not selected
                    or selected["score"] < self.settings.entity_floor
                    or selected.get("hint")
                ):
                    continue

                # A rival occupied by a confirmed/proposed entity
                # cannot be selected. An ambiguous entity does NOT
                # eliminate a rival.
                runner = next(
                    (
                        option for option in options
                        if option is not selected
                        and not (
                            set(option["classes"])
                            & set(selected["classes"])
                        )
                        and not any(
                            owner != name
                            and not self.related(owner, name)
                            for cls in option["classes"]
                            for owner in stable_taken.get(cls, ())
                        )
                    ),
                    None,
                )

                if (
                    runner is not None
                    and runner["score"]
                    >= selected["score"] - self.settings.entity_margin
                ):
                    continue

                result.update(
                    status="proposed",
                    score=selected["score"],
                    features=selected["features"],
                    note=(
                        "initial ambiguity resolved using independently "
                        "proposed entity support; reviewer confirmation "
                        "still required"
                    ),
                )
                # Keep displayed alternatives consistent with the
                # evidence used for this refinement decision.
                cands[name] = options
        for name in list(assigned):  # carve the classes of subtype entities out of their supertypes'
            need = self.demand.entities.get(name)
            # a class set gives the classes its subtype entities realise to them, also one a person chose (objects of a
            # subtype are still of the entity through `is`, so nothing of the choice is lost; one class, one entity)
            if not need:
                continue
            below = {c for s in need.subtypes for c in assigned.get(s, [])}
            if below & set(assigned[name]):
                rest = [c for c in assigned[name] if c not in below]
                info[name]["note"] = ((info[name]["note"] + "; ") if info[name]["note"] else "") + \
                    f"{', '.join(sorted(below & set(assigned[name])))} left to its subtypes"
                if rest:
                    assigned[name] = info[name]["classes"] = rest
                else:
                    del assigned[name]
                    info[name].update(status="covered_by_subtypes", classes=[])
        for name, need in self.demand.entities.items():
            if name in info:
                if conflicts.get(name):
                    info[name]["conflicts"] = conflicts[name]
                continue
            best = cands[name][0] if cands.get(name) else None
            covered = [s for s in need.subtypes if s in assigned]
            if covered:
                status, note = "covered_by_subtypes", f"its facts are read on the classes of {', '.join(covered)}"
            elif conflicts.get(name):
                status, note = "ambiguous", "; ".join(conflicts[name]) + " (a twin class realises one entity)"
            else:
                status, note = "unresolved", "no twin class has enough evidence"
            info[name] = {"status": status, "classes": [], "via": None, "score": best["score"] if best else None,
                          "features": best["features"] if best else {}, "note": note}
        for name, ss in cands.items():
            listed = [{"classes": s["classes"], "via": s["via"], "score": round(s["score"], 4),
                       "features": {k: round(v, 4) for k, v in s["features"].items()}} for s in ss]
            info[name]["alternatives"] = listed[:5]
            info[name]["moreAlternatives"] = listed[5:40]
        return assigned, info


    # ── facts ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def evidence(self, need: FactNeed, pi: PathInfo, cls: str) -> tuple[float, dict]:
        key = (need.name, cls, tuple(pi.path))
        if key in self._evidence:
            return self._evidence[key]
        left, names, doc = Scorer.fact_texts(need), Scorer.path_names(pi, self.paths), Scorer.path_doc(pi)
        lex = Scorer.lexical(left, names, doc)
        feats = {"lexical": lex}
        sem = None
        if self.scorer.sim is not None:
            pool_key = f"paths:{cls}"
            if pool_key not in self._pools:
                self._pools[pool_key] = _unique([t for p in self.paths.from_class(cls)
                                                 for t in [*Scorer.path_names(p, self.paths), Scorer.path_doc(p)]])
            sem = self.scorer.semantic(left, names, doc, self._pools[pool_key])
            if sem is not None:
                feats["semantic"] = sem
        ev = max(lex, sem or 0.0)
        if pi.hops and pi.prop is not None:
            # a property of another object is named by its whole path ("additional guardrail height"), not by its last
            # name alone ("height"): the path's own evidence caps the last name's
            phrase = [" ".join(_humane(step) for step in pi.path)]
            p_lex = Scorer.lexical(left, phrase, "")
            p_sem = (self.scorer.semantic(left, phrase, "", self._pools.get(f"paths:{cls}", phrase))
                     if self.scorer.sim is not None else None)
            p_ev = max(p_lex, p_sem or 0.0)
            feats["pathPhrase"] = p_ev
            ev = min(ev, max(p_ev, 0.6 * ev))
        if not pi.hops and any(h["path"] == pi.path for h in (self.anchors.fact_hints.get(need.name, []) if self.anchors else [])):
            # a reviewed ontology mapping names this property for the fact: strong evidence of meaning, nothing more
            # (the candidate exists only because it passed the type, unit, cardinality and value gates)
            feats["anchor"] = 1.0
            ev = max(ev, ANCHOR_EVIDENCE)
        self._evidence[key] = (ev, feats)
        return self._evidence[key]

    def fact_candidates(self, need: FactNeed, own: list[str], sub: list[str], assigned: dict[str, list[str]]) -> tuple[list[Candidate], list[dict]]:
        passed: list[Candidate] = []
        failed: list[dict] = []
        strict = own or sub[:1]
        lenient = [c for c in own + sub if c not in strict]
        cls = strict[0]
        self._fact_class[need.name] = cls
        # what only the classes of a subtype entity record (rules about the subtype read it through the entity): the
        # subtype class's own properties, never proposed by themselves (not readable on the entity's other classes)
        further = [(pi, [c], [k for k in own + sub if k != c]) for c in own + sub if c != cls
                   for pi in self.paths.from_class(c) if not pi.hops and self.profile.schema.walk(cls, pi.path)[2]]
        done: set[tuple[str, ...]] = set()
        for pi, strict, lenient in [*((pi, strict, lenient) for pi in self.paths.from_class(cls)), *further]:
            if strict[0] != cls:
                if tuple(pi.path) in done:
                    continue
                done.add(tuple(pi.path))
            specs, gates = self.readings(need, pi, strict, assigned, lenient)
            ev, feats = self.evidence(need, pi, strict[0])
            if not specs:
                if strict[0] != cls:
                    continue
                # a number whose unit is not known is not ruled out: it keeps the fact from being called missing
                undetermined = (str(gates.get("unit", "")).startswith("fail: unit unknown")
                                or str(gates.get("values", "")).startswith("fail: unknown which twin value"))
                # a relation the twin records several objects for: its type, not the data, stands in the way
                several = need.type == "relation" and " record several here" in str(gates.get("cardinality", ""))
                if (ev >= self.settings.evidence_floor or undetermined) and len(failed) < 40:
                    failed.append({"path": pi.path, "evidence": round(ev, 4), "gates": gates,
                                   **({"undetermined": True} if undetermined else {}), **({"several": True} if several else {})})
                continue
            classes = strict + self.readable(lenient, pi.path)
            stats = [self.profile.stats(c, pi.path) for c in classes]
            filled = sum(st.filled for st in stats)
            objects = sum(st.objects for st in stats)
            numbers = [st.numbers for st in stats if st.numbers]
            span = (min(n[0] for n in numbers), max(n[1] for n in numbers)) if numbers else None
            plaus = _plausible(need, pi.prop, span) if need.type == "quantity" else 0.5
            fill = filled / objects if objects else 0.0
            examples: list = []
            for st in stats:
                for ex in st.examples:
                    if len(examples) < 3 and ex not in examples:
                        examples.append(ex)
            missed = [c for c in lenient if c not in classes]
            routes = {c: self.route(c, pi.path) for c in missed}
            by_class = {c: {"from": r} for c, r in routes.items() if r}
            stuck = sorted(c for c, r in routes.items() if not r)
            for spec, kind, prior, g in specs:
                g = dict(g)
                cev, cfeats = self._agg_ev.get((need.name, candidate_id(spec)), (ev, feats))
                if by_class:
                    g["subtypes"] = "ok: " + "; ".join(f"{c} through {' → '.join(v['from'])}" for c, v in sorted(by_class.items()))
                if strict[0] != cls:
                    g["onlyOn"] = f"note: a property of {strict[0]} only (a class of a subtype entity or a further class)"
                if stuck:
                    g["coverage"] = (f"fail: not readable on {', '.join(stuck)} (classes of a subtype entity), and no single "
                                     "reference leads from them to the data")
                score = cev * prior * HOP ** pi.hops * (0.8 + 0.2 * plaus) * (0.85 + 0.15 * fill)
                passed.append(Candidate(candidate_id(spec), kind, spec, pi.object_ids, score,
                                        {**cfeats, "typePrior": prior, "hops": float(pi.hops), "plausibility": plaus, "fill": fill},
                                        g, {"filled": filled, "of": objects, "examples": [_plain(x) for x in examples]},
                                        {"twin": pi.prop.unit, "source": pi.prop.unit_source} if pi.prop and pi.prop.unit else None,
                                        None, pi.hops, cev, filled, by_class, bool(stuck)))
        if need.type in ("relation", "collection"):
            passed = self.drop_equivalent_inverses(passed, own + sub)  # before structure: equivalents are no rivals
        self.structure(need, passed)
        passed.sort(key=lambda c: (-c.score, c.hops, json.dumps(c.value, sort_keys=True)))
        failed.sort(key=lambda f: -f["evidence"])
        return passed, failed[:3]

    @staticmethod
    def structure(need: FactNeed, cands: list[Candidate]) -> None:
        """Language-independent evidence: a relation whose target class is the item entity's proposed class, a
        quantity whose unit has the fact's dimension, an enum whose values matched. It counts fully only for the one
        such candidate with the fewest reference steps (elimination); several such candidates share it at half."""
        def base(c: Candidate) -> float:
            if c.kind == "derived":
                return 0.0
            if need.type in ("relation", "collection"):
                return {"exact": 0.8, "broad": 0.3}.get(_target(c.gates) or "", 0.0)
            if need.type == "quantity":
                return 0.6
            if need.type == "enum" and "values" in c.value:
                return 0.6 * (1.0 if "values" not in c.gates else 0.5)
            return 0.0

        bases = {id(c): base(c) for c in cands}
        for c in cands:
            b = bases[id(c)]
            if not b:
                continue
            rivals = [o for o in cands if o is not c and bases[id(o)] and o.hops <= c.hops and o.value.get("path") != c.value.get("path")]
            c.features["structure"] = b if not rivals else b / 2
            strength = max(c.evidence, 0.6 * c.features["structure"])
            if strength > c.evidence:
                c.score *= strength / c.evidence if c.evidence > 0 else 0.0
                if c.evidence <= 0:
                    c.score = strength * c.features["typePrior"] * HOP ** c.hops * (0.8 + 0.2 * c.features["plausibility"]) * (0.85 + 0.15 * c.features["fill"])


    def drop_equivalent_inverses(self, cands: list[Candidate], classes: list[str]) -> list[Candidate]:
        """A reference read backwards (`^x`, the other side's list) that reaches exactly the objects a forward
        reference of the object itself reaches, on every object, is the same reading: the forward one is kept (it is
        the object's own declared property; the inverse's name describes the other side). Checked on the data."""
        def targets(c: Candidate) -> list:
            out = []
            for cls in classes:
                for obj in self.profile.by_type.get(cls, []):
                    vals = self.profile.read(obj, c.value["path"])
                    out.append(sorted(str(v.get("@id") if isinstance(v, dict) else v) for v in vals))
            return out
        def route(c: Candidate) -> tuple:  # the most direct reading first: fewer steps, fewer inverse steps
            path = c.value.get("path") or []
            return len(path), sum(s.startswith("^") for s in path), path

        kept: list[Candidate] = []
        seen: dict[str, Candidate] = {}
        for c in sorted(cands, key=route):
            if c.value.get("derive"):
                kept.append(c)
                continue
            found = targets(c)
            key = json.dumps(found)
            if any(found) and key in seen:
                seen[key].gates.setdefault("equivalent", "ok: other paths read the same objects on every object; dropped: "
                                                         + " → ".join(c.value.get("path") or []))
                continue
            seen[key] = c
            kept.append(c)
        order = {id(c): i for i, c in enumerate(cands)}
        return sorted(kept, key=lambda c: order[id(c)])

    def other_property(self, need: FactNeed, best: Candidate) -> tuple[str, str] | None:
        """A word of the fact that the candidate does not carry and another property of the class does ("window" in
        "has a window for lighting", for a candidate that reads the lamps): the fact is then about that other
        property too, and the candidate alone is not it. Words that name the subject itself do not count. Needs the
        semantic model (words of two languages are compared); without it nothing is found."""
        sim, cls = self.scorer.sim, self._fact_class.get(need.name)
        if sim is None or cls is None:
            return None
        texts = Scorer.fact_texts(need)
        text = max(texts, key=lambda t: len(stems(t)), default="")

        def strings(x: object) -> list[str]:
            if isinstance(x, dict):
                return [t for v in x.values() for t in strings(v)]
            if isinstance(x, list):
                return [t for v in x for t in strings(v)]
            return [_humane(x.lstrip("^").removesuffix("[]"))] if isinstance(x, str) else []

        steps = {name.lstrip("^").removesuffix("[]") for name in self._steps(best.value)}
        own = " ".join(_unique([*strings(best.value), *(self._step_docs(cls, best.value))]))
        subject = " ".join(_unique([_humane(need.entity), strip_note(self.demand.entities[need.entity].label)
                                    if need.entity in self.demand.entities else "", *self.class_texts(cls)[0]]))
        others = _unique([_humane(pi.path[-1]) for pi in self.paths.from_class(cls)
                          if pi.path[-1].lstrip("^").removesuffix("[]") not in steps])
        owned = OWNED_SHARE * sim.aligned_calibration.related
        mine, theirs = dict(sim.word_cover(text, own)), dict(sim.word_cover(text, subject))
        own_stems = stems(own)
        for word, covered in mine.items():
            # Generic obligation modifiers do not identify a distinct
            # property. For example, "erforderlichen" (required) must
            # not redirect "technical documentation created" to
            # "required documents accompany equipment".
            # Keep these words in ordinary matching; ignore them only
            # when checking whether another property carries a missing
            # qualifier.
            if any(
                token.startswith("erforderlich")
                or token in {"required", "necessary", "notwendig"}
                for token in words(word)
            ):
                continue
            if theirs.get(word, 0.0) >= owned or stems(word) & own_stems:
                continue
            other, score = max(((o, dict(sim.word_cover(word, o)).get(word, 0.0)) for o in others),
                               key=lambda pair: pair[1], default=("", 0.0))
            if score >= owned and covered <= score - OWNED_MARGIN:
                return word, other
        return None

    @staticmethod
    def _steps(value: object) -> list[str]:
        """Every property name a candidate's reading uses (path, item and filter steps)."""
        if isinstance(value, dict):
            return [s for k, v in value.items() if k in ("path", "item", "where") for s in Generator._steps(v)]
        if isinstance(value, list):
            return [s for v in value for s in (Generator._steps(v) if not isinstance(v, str) else [v])]
        return []

    def _step_docs(self, cls: str, value: dict) -> list[str]:
        path = [s for s in value.get("path", []) if isinstance(s, str)]
        return [pi.prop.doc for pi in self.paths.from_class(cls) if pi.path == path and pi.prop and pi.prop.doc]

    @staticmethod
    def _measurement_reference_conflict(need: FactNeed, best: Candidate) -> bool:
        """Prevent absolute readings from automatically satisfying relative facts.

        One absolute level, elevation, or coordinate is not itself a
        distance, clearance, depth, or height between reference points.
        Keep the candidate available for human review.
        """
        if need.type != "quantity" or best.kind != "direct" or best.hops or best.value.get("derive"):
            return False

        unit = best.value.get("unit")
        if not isinstance(unit, str) or not unit:
            return False

        requested = set(words(_humane(need.name.split(".", 1)[-1])))
        requested.update(words(strip_note(need.label)))

        relative_measure_terms = {
            "height", "hohe", "hoehe", "hauteur", "altura",
            "clearance", "depth", "distance", "gap", "separation",
            "thickness", "width", "length", "rise", "drop", "offset",
            "abstand", "tiefe", "profondeur",
        }

        explicit_absolute_terms = {
            "elevation", "altitude", "datum", "absolute",
            "bezugsniveau", "bezugshoehe", "bezugshohe",
        }

        if not requested.intersection(relative_measure_terms):
            return False

        # A fact explicitly requesting an absolute reading must not be
        # converted into a relative measurement merely because another
        # absolute reading exists in the same unit.
        if requested.intersection(explicit_absolute_terms):
            return False

        absolute_reference_terms = {
            "elevation", "altitude", "level", "datum",
            "coordinate", "position",
        }

        def absolute_reference(candidate: Candidate) -> bool:
            path = candidate.value.get("path")
            return (
                candidate.kind == "direct"
                and candidate.hops == 0
                and not candidate.value.get("derive")
                and isinstance(path, list)
                and bool(path)
                and isinstance(path[-1], str)
                and bool(
                    absolute_reference_terms.intersection(
                        words(_humane(path[-1]))
                    )
                )
            )

        if not absolute_reference(best):
            return False

        # A second elevation is not required to establish the risk.
        # One absolute reading cannot define a relative measurement.
        return True

    def classify(self, need: FactNeed, cands: list[Candidate]) -> tuple[str, str, Candidate | None]:
        status, reason, best = self._classify(need, cands)
        if (
            status in ("proposed", "ambiguous")
            and best is not None
            and self._measurement_reference_conflict(need, best)
        ):
            # Preserve the specific reviewer warning when the property
            # describes what the measurement is taken from.
            # Minimal synthetic test generators may have no profile.
            if (
                getattr(self, "profile", None) is not None
                and getattr(best, "object_ids", None)
                and (ref := self.reference_only(need, best))
            ):
                best.gates["reference"] = (
                    f"warning: worded like what the fact is measured from ({ref!r}), not like the "
                    "measure itself; it may record that reference, and the measure a difference"
                )
                return (
                    "ambiguous",
                    f"the leading property is worded like what the fact is measured from ({ref!r}), not like the "
                    "measure itself: check that it records the measure (a difference of two values may be meant)",
                    None,
                )

            # Even one absolute elevation or coordinate cannot, by
            # itself, establish a requested relative measurement.
            return (
                "ambiguous" if status == "ambiguous" else "unresolved",
                "a direct absolute reference reading does not establish the requested relative "
                "measurement; a reference-frame difference may be required; review the calculation",
                None,
            )
        if status == "proposed" and best is not None and (found := self.other_property(need, best)):
            return "unresolved", (f"the fact names '{found[0]}', which the leading candidate does not carry and "
                                  f"'{found[1]}' does: it may be about that property; choose the reading"), None
        return status, reason, best

    def _classify(self, need: FactNeed, cands: list[Candidate]) -> tuple[str, str, Candidate | None]:
        if not cands:
            return "not_in_twin", (f"no property of a compatible type{' and unit' if need.unit else ''} on the entity's classes "
                                   f"or within {self.settings.max_hops} references of them"), None
        # a property only a further class records never leads by itself: a person decides whether that is the reading
        first = [c for c in cands if "onlyOn" not in c.gates]
        if not first:
            return "unresolved", ("only the classes of a subtype entity record something that fits; choose it if the "
                                  "rules read the fact on those objects"), None
        cands = first
        best = cands[0]
        if best.partial:
            return "unresolved", ("the best candidate fits the entity's own classes but not those of its subtype "
                                  "entities; decide how their objects are read"), None
        if best.kind == "derived" and best.hops:
            return "unresolved", ("the best candidate derives the value from another object's data; that changes its "
                                  "meaning too easily to propose it, check it"), None
        # A partial enum value table is reviewable evidence,
        # not a complete automatic reading. Unknown categorical
        # values must not silently pass as a proposed mapping.
        if (
            need.type == "enum"
            and isinstance(best.value.get("values"), dict)
            and str(best.gates.get("values", "")).startswith("warning:")
        ):
            return (
                "unresolved",
                "known categorical values remain untranslated; "
                "review the incomplete value table before choosing "
                "this mapping",
                None,
            )
        if str(best.gates.get("values", "")).startswith("choose"):
            return "unresolved", ("a categorical property may state this, but none of its values is worded like the fact: "
                                  "choose the value that means it, or mark the data as missing"), None
        # A boolean existence/list check must not ignore most of the
        # fact's qualifying terms merely because one prefix matches.
        if (
            need.type == "boolean"
            and best.kind == "derived"
            and best.value.get("derive") in ("exists", "nonEmpty")
            and best.features.get("lexical", 0.0) >= 0.95
        ):
            fact_stems = stems(
                need.name.split(".", 1)[-1]
            )
            path_stems = frozenset().union(
                *(
                    stems(part)
                    for part in best.value.get("path", [])
                )
            )

            if (
                len(fact_stems) >= 2
                and 2 * len(fact_stems & path_stems)
                < len(fact_stems)
            ):
                return (
                    "unresolved",
                    "the existence or non-empty reading matches too "
                    "few of the fact's qualifying terms; review the "
                    "missing conditions",
                    None,
                )
        # a property of another object needs stronger evidence: its name alone says nothing about the way there
        if best.evidence < self.settings.evidence_floor + self.settings.hop_penalty * best.hops:
            # elimination: the one reference to the item entity's class; or the one property of a compatible unit
            # or value set when the names also point that way (alone it misleads where the data is missing)
            relation = (
                need.type in ("relation", "collection")
                and best.features.get("structure", 0.0) >= 0.8
                and best.evidence >= (
                    self.settings.elimination_floor
                    + self.settings.hop_penalty * best.hops
                )
            )
            # ... and only while no other reading that passes the gates (a derived or related one included) has at
            # least its evidence: a room's only length is not its distance to an exit when a route's segments fit better
            leads = not any(c.evidence >= best.evidence and c.value != best.value for c in cands[1:])

            unique_typed_direct_relation = (
                need.type == "relation"
                and len(cands) == 1
                and best.kind == "direct"
                and best.hops == 0
                and best.features.get("structure", 0.0) >= 0.8
                and str(best.gates.get("target", "")).startswith("ok:")
                and str(best.gates.get("type", "")).startswith(
                    "ok: single reference"
                )
            )
            if best.filled and (
                relation
                or unique_typed_direct_relation
                or (
                    # Weak scalar evidence cannot establish that a
                    # property reached through another entity's
                    # relationships carries the same obligation.
                    # Strongly evidenced indirect mappings still use
                    # the normal classification path.
                    need.type not in ("relation", "collection")
                    and best.kind == "direct"
                    and best.hops == 0
                    and best.features.get("structure", 0.0) >= 0.6
                    and leads
                    and best.evidence >= self.settings.elimination_floor
                )
            ):
                return "proposed", ("the only reference to the item's class" if relation or unique_typed_direct_relation else
                                    "the only property of a compatible type and unit, with weak name evidence") + \
                    "; check it", best
            # A direct numeric read with a verified unit can lead when its
            # evidence and score clearly exceed every competing reading.
            # Do not apply this exception to derived or relational paths.
            direct_unit_leads = (
                len(cands) > 1
                and need.type == "quantity"
                and best.kind == "direct"
                and best.hops == 0
                and best.filled > 0
                and best.features.get("typePrior") == 1.0
                and best.features.get("plausibility") == 1.0
                and str(best.gates.get("type", "")).startswith("ok:")
                and str(best.gates.get("unit", "")).startswith("ok:")
                and best.evidence >= (
                    self.settings.elimination_floor
                    + 2 * self.settings.ambiguity_margin
                )
                and all(
                    best.score - rival.score
                    >= 2 * self.settings.ambiguity_margin
                    and best.evidence > rival.evidence
                    for rival in cands[1:]
                )
            )
            if direct_unit_leads:
                return (
                    "proposed",
                    "a direct numeric property has a verified unit and "
                    "clearly leads the alternatives; review required",
                    best,
                )

            return "unresolved", "candidates have a compatible type, but none has enough evidence of meaning the same", None
        rivals = [c for c in cands[1:] if c.evidence >= self.settings.evidence_floor
                  and c.score >= best.score - self.settings.ambiguity_margin and c.value != best.value]
        if rivals:
            if any(abs(r.score - best.score) < 1e-9 for r in rivals):  # nothing prefers one: no suggestion is shown first
                return "ambiguous", f"{len(rivals) + 1} candidates are equally supported; choose one", None
            return "ambiguous", f"{len(rivals) + 1} candidates are about equally supported", best
        if best.filled == 0:
            return "not_recorded", "the property exists, but no object records a value", best
        return "proposed", "one candidate leads", best

    # ── assembly ──────────────────────────────────────────────────────────────────────────────────────────────────
    def run(self) -> tuple[dict, dict]:
        t0 = time.perf_counter()
        assigned, entity_info = self.assign()
        t1 = time.perf_counter()
        facts: dict[str, dict] = {}
        for name, need in sorted(self.demand.facts.items()):
            own, sub = self.classes_of_entity(need.entity, assigned)
            classes = own + sub
            if not classes:
                facts[name] = {"status": "entity_unresolved", "reason": f"{need.entity} has no proposed twin class",
                               "classes": [], "candidates": [], "chosen": None, "nearMisses": []}
                continue
            passed, failed = self.fact_candidates(need, own, sub, assigned)
            status, reason, chosen = self.classify(need, passed)
            # A relation cannot be confidently suggested when its target
            # entity has competing class mappings. Keep candidates for review.
            if (
                status == "proposed"
                and need.type in ("relation", "collection")
                and need.items
                and entity_info.get(need.items, {}).get("status") == "ambiguous"
            ):
                status = "ambiguous"
                chosen = None
                reason = (
                    f"the target entity '{need.items}' has an ambiguous twin "
                    "class mapping; resolve that entity before choosing "
                    "this relation"
                )
            if chosen is not None and not chosen.value.get("derive") and status in ("proposed", "ambiguous"):
                # the wording asks for a value over several items ("highest", "total", "number of") and such a reading
                # was found as well: the two signals disagree, so nothing is preselected and a person chooses
                cued = cues([need.label, _humane(need.name.split(".", 1)[1])]) & {"sum", "max", "min", "count"}
                rival = next((c for c in passed if c.value.get("derive") in cued), None)
                path = chosen.value.get("path") or []
                docs = [i.doc for c in classes for n, i in self.profile.props(c).items() if path and n == path[-1] and i.doc]
                if cued & cues([" ".join(_humane(x) for x in path), *docs]):
                    rival = None  # the property itself is the maximum / total / number ("max_depth"): no conflict
                if rival is not None:
                    status, chosen = "ambiguous", None
                    reason = (f"the rule's wording suggests a {rival.value['derive']} over several items, and a single "
                              "property was found as well; choose the reading that is meant")
            if status in ("proposed", "ambiguous") and any("polarity" in c.gates for c in passed):
                # which of a reading and its opposite the twin property means is not decided by a score
                status, chosen = "ambiguous", None
                reason = (f"the fact is worded as a negation ({negation(Scorer.fact_texts(need))!r}): choose the reading that "
                          "states it and not its opposite (each candidate says which it is)")
            if status == "proposed" and chosen is not None and (ref := self.reference_only(need, chosen)):
                # the property shares words only with what the measure is taken from: it may record that reference
                # (an elevation of the surface, not the height above it), so it is shown and not preselected
                chosen.gates["reference"] = (f"warning: worded like what the fact is measured from ({ref!r}), not like the "
                                             "measure itself; it may record that reference, and the measure a difference")
                status, chosen = "ambiguous", None
                reason = (f"the leading property is worded like what the fact is measured from ({ref!r}), not like the "
                          "measure itself: check that it records the measure (a difference of two values may be meant)")
            if status == "not_in_twin" and any(f.get("undetermined") for f in failed):
                status, reason = "unresolved", ("no candidate passes the checks, but a property of a compatible type could "
                                                "hold the value (its unit or its values are not known); check it")
            if status in ("not_in_twin", "unresolved") and need.type == "quantity" and not any(
                    c.evidence >= self.settings.evidence_floor for c in passed):
                product = self.product_of(need, classes)
                if product:
                    status, reason = "unsupported", (f"the value would be computed as {product}, a product the mapping "
                                                     "contract does not offer; it is not proposed (the twin may record "
                                                     "it under another name, or a person confirms it is missing)")
            several = [f for f in failed if f.get("several")]
            if status == "not_in_twin" and several:
                status, reason = "unsupported", (
                    f"the twin records several objects here ({' → '.join(several[0]['path'])}), and the rules declare "
                    f"{name} as a relation: one object. A relation with several objects is not read (which one is meant is "
                    "never guessed). Rules that mean all of them declare the fact as a collection.")
            if status == "not_in_twin":
                reason += f" ({', '.join(classes)})"
                if entity_info.get(need.entity, {}).get("status") == "ambiguous":
                    status, reason = "unresolved", f"{reason}; but the entity's class is ambiguous, so this is not a finding"
            shown = passed[: self.settings.shown]
            if chosen is not None and chosen not in shown:
                shown = [chosen, *shown[:-1]]
            more = [c for c in passed if c not in shown][: self.settings.more]
            facts[name] = {"status": status, "reason": reason, "classes": classes,
                           "candidates": [c.as_json() for c in shown], "chosen": chosen.id if chosen else None,
                           "moreCandidates": [c.as_json() for c in more], "candidateCount": len(passed),
                           "nearMisses": failed}
            if self.anchors and need.name in self.anchors.fact_hints:
                facts[name]["anchorHints"] = self.anchors.fact_hints[need.name]
        for name, info in entity_info.items():
            exact = self.exact_classes(name, assigned) if info.get("classes") else []
            if exact:
                info["exact"] = exact
        t2 = time.perf_counter()
        timing = {"entitiesSeconds": round(t1 - t0, 3), "factsSeconds": round(t2 - t1, 3)}
        return assigned, {"entities": entity_info, "facts": facts, "timing": timing}

    def exact_classes(self, entity: str, assigned: dict[str, list[str]]) -> list[str]:
        """The entity's own classes whose objects the twin schema shows to be of none of its subtype entities (the
        mapping contract's `exact`: a platform is not a stair). Only when every subtype entity the rules use has
        classes of its own, and the class is none of them and no superclass of one: an object of a class the subtypes'
        classes inherit from may still be one of them, and so may any object while a subtype has no class."""
        need = self.demand.entities.get(entity)
        own, subs = assigned.get(entity, []), (need.subtypes if need else [])
        if not own or not subs or any(not assigned.get(s) for s in subs):
            return []
        theirs = {c for s in subs for c in assigned[s]}
        return [c for c in own if c not in theirs and not self.profile.schema.subclasses(c) & theirs]


def _target(gates: dict) -> str | None:
    """'exact' when a reference points only to classes of the item entity, 'broad' when its range also covers others."""
    g = gates.get("target", "")
    return "broad" if g.startswith("ok (broad)") else "exact" if g.startswith("ok") else None


def _justification(features: dict, floor: float) -> str:
    lex, sem = features.get("lexical", 0.0), features.get("semantic")
    if sem is not None and lex >= floor and sem >= floor:
        return "semapv:CompositeMatching"
    if sem is not None and sem > lex:
        return "semapv:SemanticSimilarityThresholdMatching"
    return "semapv:LexicalMatching"


def build_mapping(ruleset: dict, profile: TwinProfile, assigned: dict[str, list[str]], result: dict, *,
                  mapping_id: str, created: str, settings: Settings, anchors: AnchorSet | None = None) -> dict:
    """The proposals as an `odos-twin-mapping` 0.1 document: every entry `proposed`; facts without a proposal are listed
    under `unmapped` with the reason (`missing data`, `unresolved`, ...). An entity whose classes a reviewed ontology anchor
    preselected is proposed too: the anchor says what the term means, not that the twin binds it, so a person confirms
    the entry like any other. A verified anchor's review is kept in `reviews` and named in `provenance.anchors` (entity
    -> review), as the reason for the preselection; it never confirms an entry (the mapping contract refuses that)."""
    entities: dict = {}
    reviews: dict = {}
    anchored: dict[str, str] = {}
    for name, info in result["entities"].items():
        anchor = anchors.anchors.get(name) if anchors and info.get("anchor") else None
        if anchor is not None and info["classes"]:
            if anchor.state == "confirmed" and anchor.review_id:
                reviews[anchor.review_id] = anchor.review_entry()
                anchored[name] = anchor.review_id
            entities[name] = {"classes": info["classes"], **({"sharedWith": info["sharedWith"]} if info.get("sharedWith") else {}),
                              **({"exact": info["exact"]} if info.get("exact") else {}),
                              **({"note": anchor.coverage_note()} if anchor.partial else {}),
                              "mapping": {
                "predicate_id": anchor.relation, "object_id": list(info["classes"]),
                "mapping_justification": "semapv:MappingReview", "status": "proposed",
                **({"subject_concept": anchor.term_id} if anchor.reuse == "equivalent" else {}),
                "comment": info["note"]}}
            continue
        if info["status"] in ("proposed", "ambiguous") and info["classes"]:
            entities[name] = {"classes": info["classes"], **({"sharedWith": info["sharedWith"]} if info.get("sharedWith") else {}),
                              **({"exact": info["exact"]} if info.get("exact") else {}),
                              "mapping": {
                "predicate_id": "skos:closeMatch", "object_id": list(info["classes"]),
                "mapping_justification": _justification(info.get("features") or {}, settings.entity_floor), "status": "proposed",
                **({"confidence": round(min(1.0, info["score"]), 4)} if info.get("score") is not None else {}),
                **({"comment": info["note"]} if info.get("note") else {})}}
    facts: dict = {}
    unmapped: dict = {}
    for name, info in result["facts"].items():
        chosen = next((c for c in info["candidates"] if c["id"] == info.get("chosen")), None)
        if chosen is None:
            label = {"not_in_twin": "missing data (not in twin)", "entity_unresolved": "unresolved (entity)",
                     "unresolved": "unresolved"}.get(info["status"], info["status"])
            unmapped[name] = f"{label}: {info['reason']}"
            continue
        predicate = "skos:exactMatch" if chosen["kind"] == "direct" and chosen["evidence"] >= 0.9 else "skos:closeMatch"
        comment = f"{info['status']}: {info['reason']}"
        facts[name] = {"mapping": {"predicate_id": predicate, "object_id": chosen["objectIds"],
                                   "mapping_justification": _justification(chosen["features"], settings.evidence_floor),
                                   "status": "proposed", "confidence": round(min(1.0, chosen["score"]), 4), "comment": comment},
                       "value": chosen["value"], **({"byClass": chosen["byClass"]} if chosen.get("byClass") else {})}
    doc = ruleset.get("document") or {}
    return {"mappingFormat": "odos-twin-mapping", "mappingVersion": "0.1", "id": mapping_id,
            "note": "Generated proposals. Every entry is proposed: it is withheld until a person confirms it.",
            "ruleSet": {"document": str(doc.get("id") if isinstance(doc, dict) else doc or "unknown")},
            "ontology": {"schema": profile.namespace, "format": "inferred-from-instances" if profile.inferred else "terminusdb-schema"},
            "twin": {"format": "terminusdb-documents", "references": "string-id"},
            "provenance": {"method": "generated", "generator": GENERATOR, "created": created, **({"anchors": anchored} if anchored else {})},
            "reviews": reviews, "entities": entities, "facts": facts, "unmapped": unmapped}


def _sha(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def coverage(result: dict, demand: Demand) -> dict:
    facts = result["facts"]
    counts = {s: sum(1 for f in facts.values() if f["status"] == s) for s in FACT_STATUSES}
    ents = result["entities"]
    return {"facts": len(facts), **counts, "derived": len(demand.derived), "evidence": len(demand.evidence),
            "actions": len(demand.actions), "entities": len(ents),
            "entitiesProposed": sum(1 for e in ents.values() if e["status"] in ("proposed", "ambiguous") and e["classes"]),
            "entitiesUnresolved": sum(1 for e in ents.values() if e["status"] == "unresolved"),
            # entities preselected by reviewed ontology anchors, the anchors verified against this rule set and ontology
            # file, and partial ones (a narrower class; the entity is never counted as covered in full). All stay proposed.
            "entitiesAnchored": sum(1 for e in ents.values() if e.get("anchor")),
            "entitiesAnchorVerified": sum(1 for e in ents.values() if (e.get("anchor") or {}).get("state") == "confirmed"),
            "entitiesPartial": sum(1 for e in ents.values() if e.get("partial"))}


def generate(ruleset: dict, objects: list[dict], schema_documents: list[dict] | None = None, *,
             rule_ids: list[str] | None = None, similarity: Similarity | None = None, semantic_model: dict | None = None,
             entity_classes: dict[str, list[str]] | None = None, settings: Settings = Settings(),
             created: str | None = None, shared_classes: bool = False,
             assistant=None, alignment: dict | None = None, schema_sha256: str | None = None) -> tuple[dict, dict]:
    """(mapping, proposal). The mapping is valid `odos-twin-mapping` 0.1 with every entry proposed; the proposal holds
    the candidates, their evidence and gate results, the demand and the twin profile. `assistant` (optional, see
    `assist.Assistant`) adds suggestions for the facts left open; it never changes a status or a preselection, so the
    mapping is the same with or without it.

    `alignment` (optional): an `odos-rule-alignment` document with reviewed ontology anchors (`shared.anchors`), and
    `schema_sha256` the SHA-256 of the twin schema file's bytes. An anchor preselects an entity's classes and keeps its
    provenance; the entry stays `proposed` until a person confirms it. Every fact stays `proposed` and passes every gate.
    Raises `shared.anchors.AnchorContractError` for a document of another format or major version."""
    started = time.perf_counter()
    gen = Generator(ruleset, objects, schema_documents, rule_ids=rule_ids, similarity=similarity,
                    entity_classes=entity_classes, settings=settings, shared_classes=shared_classes,
                    alignment=alignment, schema_sha256=schema_sha256)
    assigned, result = gen.run()
    assisted = assistant.run(gen, assigned, result, ruleset) if assistant is not None else None
    created = created or today()
    rules_sha, twin_sha = _sha(ruleset), _sha(objects)
    inputs = {"ruleSetSha256": rules_sha, "twinSha256": twin_sha,
              "schemaSha256": _sha(schema_documents) if schema_documents is not None else None,
              "schemaInferred": schema_documents is None, "rules": gen.demand.rules,
              **({"alignmentSha256": gen.anchors.alignment_sha256, "schemaFileSha256": schema_sha256} if gen.anchors else {})}
    # with anchors the mapping can differ (confirmed entries), so its id names the alignment too
    mapping_id = f"generated-{rules_sha[:8]}-{twin_sha[:8]}" + (f"-{gen.anchors.alignment_sha256[:8]}" if gen.anchors else "")
    mapping = build_mapping(ruleset, gen.profile, assigned, result, mapping_id=mapping_id, created=created, settings=settings,
                            anchors=gen.anchors)
    if gen.anchors and mapping["reviews"]:
        mapping["note"] = ("Generated proposals. Every entry is proposed and withheld until a person confirms it; entity classes "
                           "preselected by a reviewed ontology mapping name its review in provenance.anchors.")
    parse_mapping(mapping)  # the generator's own output must be a valid mapping; a failure here is a bug
    issues = [{"severity": i.severity, "where": i.where, "message": i.message}
              for i in check_mapping(mapping, gen.profile.schema_documents, ruleset)]
    proposal = {"format": PROPOSAL_FORMAT, "version": PROPOSAL_VERSION, "generator": GENERATOR, "created": created,
                "mappingId": mapping_id, "inputs": inputs,
                "configuration": {"settings": settings.as_json(), "semanticModel": semantic_model,
                                  "entityClasses": entity_classes or {}, "sharedClasses": shared_classes,
                                  "assistant": assistant.describe() if assistant is not None else None,
                                  "anchors": gen.anchors.configuration() if gen.anchors else None},
                "coverage": coverage(result, gen.demand), "entities": result["entities"], "facts": result["facts"],
                "demand": gen.demand.as_json(), "twinProfile": gen.profile.as_json(),
                "schemaDocuments": gen.profile.schema_documents,
                # the rule set's declarations, so a stateless review can check the reviewed mapping as a run would
                "ruleSetDeclarations": {"entities": ruleset.get("entities") or {}, "facts": ruleset.get("facts") or {}},
                "checks": [*(gen.anchors.checks if gen.anchors else []), *issues],
                **({"anchors": gen.anchors.as_json()} if gen.anchors else {}),
                "timing": {**result["timing"], "totalSeconds": round(time.perf_counter() - started, 3)}}
    if assisted is not None:
        proposal["assistant"] = assisted
    return mapping, proposal
