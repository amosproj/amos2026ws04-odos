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

from odos.rule_json import units
from odos.validation.ruml.mapping import check_mapping, parse_mapping
from odos.validation.twin_mapping.demand import Demand, FactNeed, analyse
from odos.validation.twin_mapping.profile import MAX_DISTINCT, PropInfo, TwinProfile, _plain, today
from odos.validation.twin_mapping.semantic import Similarity
from odos.validation.shared.anchors import AnchorSet, resolve as resolve_anchors
from odos.validation.twin_mapping.text import cues, dice, dimension, fold, lexical, stems, trigrams, words

GENERATOR = "odos-twin-mapping-generator/0.2"
PROPOSAL_FORMAT = "odos-mapping-proposal"
PROPOSAL_VERSION = "0.2"
FACT_STATUSES = ("proposed", "ambiguous", "unresolved", "unsupported", "not_in_twin", "not_recorded", "entity_unresolved")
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
        return _unique([_humane(need.name.split(".", 1)[1]), strip_note(need.label), need.symbol or ""])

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
    def lexical(left: list[str], names: list[str], doc: str) -> float:
        return max(lexical(left, names), DOC_WEIGHT * lexical(left, [doc]) if doc else 0.0)

    def semantic(self, left: list[str], names: list[str], doc: str, pool: list[str]) -> float | None:
        if self.sim is None:
            return None
        pid = self.sim.pool_id(pool)
        best = max((self.sim.evidence(a, b, pool, pid) for a in left for b in names), default=0.0)
        if doc:
            best = max(best, DOC_WEIGHT * max(self.sim.evidence(a, doc, pool, pid) for a in left))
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
            if (t == "relation") == many:
                return [], {**gates, "cardinality": f"fail: {'several references' if many else 'a single reference'}, the fact is a {t}"}
            if t == "relation" and multi:
                return [], {**gates, "cardinality": f"fail: {multi} objects have several values; a relation needs one"}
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
            return scalar + agg, (sgates if scalar else agg[0][3])
        return [], sgates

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
                g = {**gates, "type": "ok: a list, read as 'has at least one' (nonEmpty)"}
                out.append(({"path": pi.path, "derive": "nonEmpty"}, "derived", 0.8, g))
            elif pi.kind in ("enum", "text"):
                values = self.values_of(pi, classes)
                if not values:
                    return [], {**gates, "type": f"fail: {pi.kind} without a known set of values"}
                best = self.true_value(need, values)
                if best is None:
                    return [], {**gates, "type": f"fail: no value of {', '.join(map(str, values[:6]))} matches {need.label!r}"}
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

        def add(spec: dict, prior: float, note: str, names: list[str], doc: str = "") -> None:
            ev, feats = self.agg_evidence(need, item_cls, names, doc)
            self._agg_ev[(need.name, candidate_id(spec))] = (ev, {**feats, **({"cue": 1.0} if prior >= 0.85 else {})})
            out.append((spec, "derived", prior, {**base, "type": f"ok: {note}; open world: an omitted list, or an item "
                                                                  "without the value, leaves it unknown"}))

        if t == "integer" or (t == "number" and not need.unit):
            add({"path": pi.path, "derive": "count"}, 0.85 if "count" in cue else 0.6, "the number of items (count)",
                [list_name, f"number of {list_name}"])
        if t == "quantity" and need.unit:
            want = cue & {"sum", "min", "max"}
            for name, info in sorted(props.items()):
                if (info.kind not in ("number", "integer") or info.is_list or not info.unit
                        or dimension(info.unit) != dimension(need.unit)):
                    continue
                for d in ("sum", "max", "min"):
                    prior = (0.9 if d in want else 0.25) if want else 0.55
                    if d == "sum" and pi.fanout:
                        prior *= 0.7  # a total over the items of several lists
                    add({"path": pi.path, "derive": d, "item": [name], "unit": info.unit}, prior,
                        {"sum": "the total", "max": "the largest", "min": "the smallest"}[d] + f" {name} of the items",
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

        for cls in classes:
            spots = [("", self.profile.props(cls))]
            spots += [(f"{n}[] → ", self.profile.props(i.range)) for n, i in sorted(self.profile.props(cls).items())
                      if i.kind == "ref" and i.is_list and i.range and i.range in self.profile.schema.classes]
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
        out: dict[str, list[dict]] = {}
        for name, need in self.demand.entities.items():
            left = _unique([_humane(name), strip_note(need.label)])
            own = [self.demand.facts[f] for f in sorted(need.facts) if f in self.demand.facts]
            incoming = [f for f in self.demand.facts.values()
                        if f.items == name and f.type in ("relation", "collection") and assigned.get(f.entity)]
            scored = []
            for c in classes:
                names, doc = texts[c]
                lex = Scorer.lexical(left, names, doc)
                sem = self.scorer.semantic(left, names, doc, pool)
                # the stronger signal counts, agreement of both breaks ties (a model saturates on near-synonyms)
                name_ev = lex if sem is None else 0.85 * max(lex, sem) + 0.15 * min(lex, sem)
                support = self.support(name, own, incoming, self.class_set(c), assigned) if own or incoming else None
                score = name_ev if support is None else 0.5 * name_ev + 0.5 * support
                feats = {"lexical": lex, **({"semantic": sem} if sem is not None else {}),
                         **({"support": support} if support is not None else {})}
                scored.append({"classes": self.class_set(c), "via": c, "score": score, "features": feats})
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
            note = (f"classes from a reviewed ontology mapping ({anchor.relation} {anchor.term_id}; reviewed by "
                    f"{review['reviewer']} on {review['decidedAt'][:10]})")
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
        conflicts: dict[str, list[str]] = {}
        cands: dict[str, list[dict]] = {}
        for round_ in range(1, self.settings.entity_rounds + 1):
            # each round sees the entities proposed so far: a relation to a proposed class is evidence
            cands = self.entity_candidates(assigned)
            order = sorted(((s["score"], n, i) for n, ss in cands.items() if n not in assigned for i, s in enumerate(ss[:8])),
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
                runner = next((s for s in cands[name] if s is not option and not set(s["classes"]) & set(option["classes"])), None)
                ambiguous = runner is not None and runner["score"] >= option["score"] - self.settings.entity_margin
                info[name] = {"status": "ambiguous" if ambiguous else "proposed", "classes": list(option["classes"]),
                              "via": option["via"], "score": option["score"], "features": option["features"], "round": round_,
                              "note": f"{runner['via']} is about as well supported" if runner is not None and ambiguous else None}
            if not added:
                break
        for name in list(assigned):  # carve the classes of subtype entities out of their supertypes'
            need = self.demand.entities.get(name)
            # a person's own classes stay as chosen; an anchored class set gives the classes its subtype entities realise
            # to them, like any proposal (objects of a subtype are still of the entity through `is`)
            if not need or (info[name].get("reviewed") and not info[name].get("anchor")):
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
            info[name]["moreAlternatives"] = [{k: a[k] for k in ("classes", "via", "score")} for a in listed[5:40]]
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
        for pi in self.paths.from_class(cls):
            specs, gates = self.readings(need, pi, strict, assigned, lenient)
            ev, feats = self.evidence(need, pi, cls)
            if not specs:
                # a number whose unit is not known is not ruled out: it keeps the fact from being called missing
                undetermined = (str(gates.get("unit", "")).startswith("fail: unit unknown")
                                or str(gates.get("values", "")).startswith("fail: unknown which twin value"))
                if (ev >= self.settings.evidence_floor or undetermined) and len(failed) < 40:
                    failed.append({"path": pi.path, "evidence": round(ev, 4), "gates": gates,
                                   **({"undetermined": True} if undetermined else {})})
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

    def classify(self, need: FactNeed, cands: list[Candidate]) -> tuple[str, str, Candidate | None]:
        if not cands:
            return "not_in_twin", (f"no property of a compatible type{' and unit' if need.unit else ''} on the entity's classes "
                                   f"or within {self.settings.max_hops} references of them"), None
        best = cands[0]
        if best.partial:
            return "unresolved", ("the best candidate fits the entity's own classes but not those of its subtype "
                                  "entities; decide how their objects are read"), None
        if best.kind == "derived" and best.hops:
            return "unresolved", ("the best candidate derives the value from another object's data; that changes its "
                                  "meaning too easily to propose it, check it"), None
        # a property of another object needs stronger evidence: its name alone says nothing about the way there
        if best.evidence < self.settings.evidence_floor + self.settings.hop_penalty * best.hops:
            # elimination: the one reference to the item entity's class; or the one property of a compatible unit
            # or value set when the names also point that way (alone it misleads where the data is missing)
            relation = need.type in ("relation", "collection") and best.features.get("structure", 0.0) >= 0.8
            if best.filled and (relation or (best.features.get("structure", 0.0) >= 0.6
                                             and best.evidence >= self.settings.elimination_floor)):
                return "proposed", ("the only reference to the item's class" if relation else
                                    "the only property of a compatible type and unit, with weak name evidence") + \
                    "; check it", best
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
        t2 = time.perf_counter()
        timing = {"entitiesSeconds": round(t1 - t0, 3), "factsSeconds": round(t2 - t1, 3)}
        return assigned, {"entities": entity_info, "facts": facts, "timing": timing}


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
    """The proposals as an `odos-twin-mapping` 0.1 document: every entry `proposed`, except an entity's class mapping
    that a confirmed reviewed ontology anchor carries (it names that review); facts without a proposal are listed under
    `unmapped` with the reason (`missing data`, `unresolved`, ...)."""
    entities: dict = {}
    reviews: dict = {}
    for name, info in result["entities"].items():
        anchor = anchors.anchors.get(name) if anchors and info.get("anchor") else None
        if anchor is not None and info["classes"]:
            confirmed = anchor.state == "confirmed"
            if confirmed:
                reviews[anchor.review_id] = anchor.review_entry()
            entities[name] = {"classes": info["classes"], **({"sharedWith": info["sharedWith"]} if info.get("sharedWith") else {}),
                              **({"note": anchor.coverage_note()} if anchor.partial else {}),
                              "mapping": {
                "predicate_id": anchor.relation, "object_id": list(info["classes"]),
                "mapping_justification": "semapv:MappingReview", "status": "confirmed" if confirmed else "proposed",
                **({"review": anchor.review_id} if confirmed else {}),
                **({"subject_concept": anchor.term_id} if anchor.reuse == "equivalent" else {}),
                "comment": info["note"]}}
            continue
        if info["status"] in ("proposed", "ambiguous") and info["classes"]:
            entities[name] = {"classes": info["classes"], **({"sharedWith": info["sharedWith"]} if info.get("sharedWith") else {}),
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
            "provenance": {"method": "generated", "generator": GENERATOR, "created": created},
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
            # reviewed ontology anchors: confirmed (the person's review is reused) and partial (a narrower class; the
            # entity is never counted as covered in full)
            "entitiesAnchored": sum(1 for e in ents.values() if e.get("anchor")),
            "entitiesAnchorConfirmed": sum(1 for e in ents.values() if (e.get("anchor") or {}).get("state") == "confirmed"),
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
    `schema_sha256` the SHA-256 of the twin schema file's bytes. A confirmed anchor's entity class mapping is
    `confirmed` with the person's review (it is not reviewed twice); every fact stays `proposed` and passes every gate.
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
        mapping["note"] = ("Generated proposals. Facts are proposed and withheld until a person confirms them; entity classes "
                           "marked confirmed carry the review of a reviewed ontology mapping (see reviews).")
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
