"""Explicit twin bindings: Digital Twin object -> RUML datapoint inputs (Issue #145, phases 1 to 3).

Since phase 3 the external, engine-independent mapping (`mapping.py`, format `odos-twin-mapping`) is the source; it is
compiled into the `TwinBinding` below. Binding files 1.0 / 1.1 are still read (the phase 2 format).

A binding is data, not code. It says which twin object types are which Rule JSON entities and where each Rule JSON fact,
evidence record and action is found on an object:

    {"bindingVersion": "1.1",
     "entities": {"stair": ["ModelStair"], "step": ["StairStep"], "guard": ["Guardrail"], "edge": ["PlatformEdge"]},
     "facts": {
       "stair.steps":              {"path": ["steps"]},
       "step.riser_height":        {"path": ["rise_mm"], "unit": "mm"},
       "access_component.powered": {"path": ["classification", "drive"], "values": {"non_powered": false, "powered": true},
                                    "byType": {"PlatformEdge": {"path": ["platform", "classification", "drive"],
                                                                "values": {"non_powered": false, "powered": true}}}},
       "guard.edge":               {"path": ["edge"]},
       "passage.gate":             {"path": ["self_closing_leaf"], "missing": "none"},
       "edge.guard_assigned":      {"path": ["guardrails"], "derive": "nonEmpty"},
       "guard.height":             {"derive": "difference", "paths": [["top_mm"], ["base_mm"]], "unit": "mm"}},
     "evidence": {
       "proof_id": {"present": {"path": ["proof", "kind"], "values": {"test": true, "statement": false}},
                    "states": {"Datum": {"path": ["proof", "date"], "derive": "present"}}, "partial": true}},
     "actions": {"action_id": {"path": ["done"]}}}

Version 1.0 bindings (path, unit, values) are still accepted. Version 1.1 adds, per source:
* `byType`: another source for objects of a given twin type (the same fact is stored differently on different objects);
* relation facts: `path` leads to a reference; `missing: "none"` says an omitted reference means "there is none" (known
  absent), the default `"unknown"` leaves it unknown;
* `derive` (reading the twin, never evaluating a rule): `present` (the path has a value: true, else false: a closed-world
  reading, use it only where the twin model says an omission means "none"), `exists` (the path has a value: true, else
  missing: the open-world reading), `nonEmpty` (a list has items; missing stays missing), `difference` (two numbers,
  exact), `max` / `min` (of `itemPath` over the objects of a list; an empty list or an item without the value leaves it
  missing; sound only for a one-sided bound on that fact), `uniform` (of `itemPath`: the value when every object of the
  list has the same one; differing values are reported and leave it missing: sound for every comparison);
* `sameAs`: two paths that must refer to the same object (or hold the same value). If they differ, the boolean source
  is false (the record is about something else); if either is missing, the value is missing;
* `evidence`: `present` (boolean source), `states` (one boolean source per stated item), `partial` (true: an item that is
  not stated is unknown rather than missing from the evidence);
* `actions`: one boolean source per action;
* `requires`: paths that must have a value; if one is missing, the source's value is missing (an incomplete record);
* `requiresFor`: the same, but only for the listed twin values (a claim that needs its proof: `{"closed_wall_full":
  [["wall_evidence_id"]]}` leaves an unproven closed wall unknown, while an open edge needs no proof);
* `exactTypes` (top level): twin types that are of their bound entity and of none of its subtypes.

Compiled from a mapping only (phase 3):
* realised facts (`realise`: series, difference, nonEmpty, allOf): the binding reads the parts (each measurement, each
  operand, the list) and the RUML document computes the fact (`convert.Realisation`); no arithmetic happens here;
* `derive: referencedBy`: true when an object of the given twin types refers to this object through the given property;
  `missing: none` makes "not referenced" false (closed world), otherwise it is unknown;
* a path step `^name` goes back to the one object that refers to the current one through `name` (two or more: refused);
* a path step `name[]` follows every item of a list and concatenates what the rest of the path finds (a list of lists
  is read as one list); with `missing: none` an omitted list along the way is empty (TerminusDB omits an empty `Set`);
* `date` facts: an `xsd:date` text `YYYY-MM-DD` becomes days since 1970-01-01 (exact);
* enum facts: the declared `values` are the values the document names, read as a closed list. A twin value that means
  none of them is refused (`unmapped_value`) unless the reviewer maps it explicitly with the marker `NOT_NAMED`
  (`{"notNamed": true}` in the `values` table): it is then a known value unequal to every named value (`==` a named
  value is false, `!=` true, `in` a list of named values false). No rule can compare with it (the document has no word
  for it); the input carries `not_named_input(twin value)`, which is never a named value;
* unconfirmed mapping entries: their facts, evidence, actions and entity classes are withheld and reported
  (`unconfirmed_mapping`); a value they would provide stays unknown, so a suggestion never decides compliance.

The twin is a list of JSON objects with `@id` and `@type`; a string value on an intermediate path step is a reference to
another object's `@id`. Read the twin with `load_twin` (decimals stay exact).

Every input value is checked against the datapoint it feeds (nested set fields included, which the engine does not
check). A value that is missing stays missing; a value that is present but wrong (wrong type, not in the value map, not
a whole number of resolution steps, outside the safe bounds, an unresolved reference, an object of the wrong type) is
withheld and reported, so the leaf becomes `undefined` (needs data) and the report says why. Nothing is rounded or
coerced."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import calendar
import datetime
import re

from odos.rule_json.model import is_a
from odos.validation.ruml.convert import WHOLE, Conversion, DatapointSpec, Realisation
from odos.validation.ruml.errors import InvalidBinding, InvalidInputs
from odos.validation.ruml.numeric import SAFE_INTEGER, RefusedValue, to_steps
from odos.validation.shared.twin_schema import inverse_step

BINDING_VERSIONS = ("1.0", "1.1")
DERIVATIONS = ("present", "exists", "nonEmpty", "difference", "max", "min", "uniform")
REALISED = ("series", "difference", "nonEmpty", "allOf", "calendarSpan")  # computed in the RUML document, never here
ITEM_DERIVATIONS = ("max", "min", "uniform")


NOT_NAMED = {"notNamed": True}  # mapping marker: this twin value means none of the values the document names
NOT_NAMED_PREFIX = "\u2205 "  # an input value that stands for such a twin value (never a named value, see below)


def is_not_named(value: object) -> bool:
    """Whether a `values` entry of a mapping is the explicit marker for "none of the values the document names"."""
    return isinstance(value, dict) and value == NOT_NAMED


def not_named_input(raw: object, named: tuple | None) -> str:
    """The RUML input for a twin value the reviewer marked as none of the named values: a text that no named value
    equals (`∅ <twin value>`, readable in the explanation)."""
    value = NOT_NAMED_PREFIX + (raw if isinstance(raw, str) else json.dumps(_jsonable(raw)))
    if named is not None and value in named:  # pragma: no cover - a document value starting with "∅ " and equal to it
        raise _Refused("unmapped_value", f"{value!r} is a named value; it cannot stand for a value the document does not name")
    return value


@dataclass(frozen=True)
class FactBinding:
    """Where one value is found on a twin object (a fact, an evidence item or an action)."""

    fact: str
    path: tuple[str, ...] = ()
    unit: str | None = None
    values: dict | None = None  # twin value (as text) -> Rule JSON value
    derive: str | None = None
    paths: tuple[tuple[str, ...], ...] = ()
    item_path: tuple[str, ...] = ()
    missing: str = "unknown"  # relations: "none" = an omitted reference means there is no related object
    requires: tuple[tuple[str, ...], ...] = ()  # paths that must have a value, otherwise this value is missing
    same_as: tuple[tuple[str, ...], ...] = ()  # two paths that must refer to the same object, otherwise false
    requires_for: dict[str, tuple[tuple[str, ...], ...]] = field(default_factory=dict)  # twin value -> required paths
    by_type: dict[str, "FactBinding"] = field(default_factory=dict)
    realise: str | None = None  # compiled mapping: series | difference | nonEmpty | allOf (computed by RUML)
    operands: tuple["FactBinding", ...] = ()  # difference (2), allOf (n)
    referenced_by: tuple[tuple[str, ...], str] | None = None  # derive referencedBy: (twin types, property)
    where: tuple[tuple[tuple[str, ...], object], ...] = ()  # aggregates: (path from each item, value it must equal)
    item_binding: "FactBinding | None" = None  # sum / min / max: each item's number is itself an aggregate over a list of the item

    def for_type(self, twin_type: str | None) -> "FactBinding":
        return self.by_type.get(twin_type or "", self)


@dataclass(frozen=True)
class EvidenceBinding:
    key: str
    present: FactBinding
    states: dict[str, FactBinding] = field(default_factory=dict)
    partial: bool = False


@dataclass(frozen=True)
class TwinBinding:
    entities: dict[str, tuple[str, ...]]
    facts: dict[str, FactBinding]
    note: str | None = None
    evidence: dict[str, EvidenceBinding] = field(default_factory=dict)
    actions: dict[str, FactBinding] = field(default_factory=dict)
    exact_types: frozenset[str] = frozenset()  # twin types that are of their entity and of no subtype of it
    unconfirmed: dict[str, str] = field(default_factory=dict)  # fact / "evidence k" / "action k" -> why it is withheld
    unconfirmed_types: dict[str, str] = field(default_factory=dict)  # twin type -> entity whose mapping is unconfirmed
    source_id: str | None = None  # mapping id
    source_sha256: str | None = None  # canonical hash of the mapping it was compiled from
    # how unconfirmed facts would be realised: shapes the document so the rule converts, while their values stay withheld
    unconfirmed_realisations: dict[str, Realisation] = field(default_factory=dict)

    def entities_of(self, twin_type: str | None) -> list[str]:
        """The confirmed entities a twin class realises: one, or several where a person declared a shared class
        (`sharedWith` in the mapping)."""
        return sorted(e for e, types in self.entities.items() if twin_type in types)

    def entity_of(self, twin_type: str | None, want: str | None = None, entities: dict | None = None) -> str | None:
        """The one confirmed entity of a twin class; for a shared class, the one that is (a subtype of) `want`, if
        exactly one is. None when it is mapped to none, or the choice is not determined."""
        matches = self.entities_of(twin_type)
        if len(matches) <= 1:
            return matches[0] if matches else None
        if want is None or entities is None:
            return None
        fits = [m for m in matches if is_a(entities, m, want)]
        return fits[0] if len(fits) == 1 else None

    def is_of(self, entities: dict, twin_type: str | None, want: str | None) -> bool:
        """Whether objects of a twin class are (a subtype of) the entity `want`, by the confirmed mapping."""
        return any(is_a(entities, e, want) for e in self.entities_of(twin_type)) if want else False

    def maps_subject(self, entities: dict, subject: str | None) -> bool:
        """Does any twin class map to the subject, or to an entity it is a subtype or supertype of (confirmed or not)?
        False: the mapping says nothing about this subject, so no twin object can be examined for it."""
        if subject is None:
            return False
        mapped = {e for e, types in self.entities.items() if types} | set(self.unconfirmed_types.values())
        return any(is_a(entities, e, subject) or is_a(entities, subject, e) for e in mapped)

    def realisations(self) -> dict[str, Realisation]:
        """How the twin provides facts the RUML document must compute (from a compiled mapping)."""
        confirmed = {name: Realisation(fb.realise, len(fb.operands) if fb.realise == "allOf" else 0)
                     for name, fb in self.facts.items() if fb.realise}
        return {**self.unconfirmed_realisations, **confirmed}


@dataclass(frozen=True)
class BindingIssue:
    datapoint: str
    fact: str | None
    code: str  # unbound | unmapped | unconfirmed_mapping | missing_reference | wrong_type | unmapped_value | refused_number |
    # too_many_items | wrong_item_type | not_unique
    message: str
    item: int | None = None


@dataclass
class BoundObject:
    object_id: str
    twin_type: str | None
    entity: str | None
    inputs: dict = field(default_factory=dict)
    issues: list[BindingIssue] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)  # datapoint -> {"fact", "path", "value", "sources"} (twin values used)

    def issue(self, issue: BindingIssue) -> None:
        if issue not in self.issues:
            self.issues.append(issue)


MAX_TWIN_BYTES = 50_000_000  # a twin file larger than this is refused (read whole into memory)
MAX_TWIN_OBJECTS = 200_000


class TwinTooLarge(ValueError):
    """The twin has more objects than the limit (the API answers 413 for it, 422 for any other unusable twin)."""


def check_twin(data: object, *, max_objects: int = MAX_TWIN_OBJECTS) -> list[dict]:
    """The one check of a parsed twin, for files and uploads alike: a JSON array of TerminusDB documents, each with a
    string `@id` and `@type`, within the object limit. Raises ValueError (`TwinTooLarge` beyond the limit)."""
    if not isinstance(data, list) or not all(isinstance(o, dict) for o in data):
        raise ValueError("a twin must be a JSON array of TerminusDB documents (objects)")
    if len(data) > max_objects:
        raise TwinTooLarge(f"the twin has {len(data)} objects, more than the limit {max_objects}")
    missing = sum(1 for o in data if not isinstance(o.get("@id"), str) or not isinstance(o.get("@type"), str))
    if missing:
        raise ValueError(f"{missing} twin objects have no string @id and @type (TerminusDB documents need both)")
    return data


def load_twin(path: str | Path, *, max_bytes: int = MAX_TWIN_BYTES, max_objects: int = MAX_TWIN_OBJECTS) -> list[dict]:
    """A twin file as a list of objects, decimals as `Decimal` (exact). A twin beyond the limits is refused, never
    read in part."""
    size = Path(path).stat().st_size
    if size > max_bytes:
        raise ValueError(f"the twin file has {size} bytes, more than the limit {max_bytes}")
    return check_twin(json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal), max_objects=max_objects)


def _path(name: str, value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(p, str) and p for p in value):
        raise InvalidBinding(f"{name}: {what} must be a non-empty list of property names")
    return tuple(value)


def _source(name: str, spec: object, version: str, nested: bool = False) -> FactBinding:
    keys = {"path", "unit", "values", "note"}
    if version != "1.0":
        keys |= {"derive", "paths", "itemPath", "missing", "requires", "requiresFor", "sameAs"} | (set() if nested else {"byType"})
    if not isinstance(spec, dict) or set(spec) - keys:
        raise InvalidBinding(f"{name}: allowed keys are {', '.join(sorted(keys))}")
    derive = spec.get("derive")
    if derive is not None and derive not in DERIVATIONS:
        raise InvalidBinding(f"{name}: derive must be one of {', '.join(DERIVATIONS)}")
    path = _path(name, spec.get("path"), "path") if derive != "difference" else ()
    paths: tuple = ()
    if derive == "difference":
        raw = spec.get("paths")
        if not isinstance(raw, list) or len(raw) != 2 or "path" in spec:
            raise InvalidBinding(f"{name}: difference needs `paths` with exactly two paths (and no `path`)")
        paths = tuple(_path(name, p, "paths[i]") for p in raw)
    elif "paths" in spec:
        raise InvalidBinding(f"{name}: `paths` is only used by derive: difference")
    item_path = _path(name, spec.get("itemPath"), "itemPath") if derive in ITEM_DERIVATIONS else ()
    if derive not in ITEM_DERIVATIONS and "itemPath" in spec:
        raise InvalidBinding(f"{name}: `itemPath` is only used by derive: {' / '.join(ITEM_DERIVATIONS)}")
    requires_for = spec.get("requiresFor") or {}
    if not isinstance(requires_for, dict) or not all(isinstance(v, list) and v for v in requires_for.values()):
        raise InvalidBinding(f"{name}: requiresFor must map twin values to non-empty lists of paths")
    same_as = spec.get("sameAs") or []
    if not isinstance(same_as, list) or (same_as and len(same_as) != 2):
        raise InvalidBinding(f"{name}: sameAs needs exactly two paths")
    values = spec.get("values")
    if values is not None and (not isinstance(values, dict) or not values):
        raise InvalidBinding(f"{name}: values must be a non-empty object")
    unit = spec.get("unit")
    if unit is not None and not isinstance(unit, str):
        raise InvalidBinding(f"{name}: unit must be a string")
    missing = spec.get("missing", "unknown")
    if missing not in ("unknown", "none"):
        raise InvalidBinding(f"{name}: missing must be 'unknown' or 'none'")
    requires = spec.get("requires") or []
    if not isinstance(requires, list):
        raise InvalidBinding(f"{name}: requires must be a list of paths")
    by_type = {}
    for twin_type, sub in (spec.get("byType") or {}).items():
        by_type[twin_type] = _source(f"{name} (byType {twin_type})", sub, version, nested=True)
    return FactBinding(name, path, unit, values, derive, paths, item_path, missing,
                       tuple(_path(name, r, "requires[i]") for r in requires),
                       tuple(_path(name, p, "sameAs[i]") for p in same_as),
                       {str(k): tuple(_path(name, p, "requiresFor[i]") for p in v) for k, v in requires_for.items()}, by_type)


def parse_binding(data: dict) -> TwinBinding:
    """Validate and read a binding specification (strict: unknown keys are errors)."""
    if not isinstance(data, dict) or data.get("bindingVersion") not in BINDING_VERSIONS:
        raise InvalidBinding(f"bindingVersion must be one of {', '.join(map(repr, BINDING_VERSIONS))}")
    version = data["bindingVersion"]
    allowed = {"bindingVersion", "entities", "facts", "note"} | ({"evidence", "actions", "exactTypes"} if version != "1.0" else set())
    unknown = set(data) - allowed
    if unknown:
        raise InvalidBinding(f"unknown keys {sorted(unknown)}")
    entities = data.get("entities")
    if not isinstance(entities, dict) or not all(isinstance(v, list) and all(isinstance(t, str) for t in v) for v in entities.values()):
        raise InvalidBinding("entities must map entity names to lists of twin types")
    facts = {name: _source(f"fact {name}", spec, version) for name, spec in (data.get("facts") or {}).items()}
    evidence: dict[str, EvidenceBinding] = {}
    for key, spec in (data.get("evidence") or {}).items():
        if not isinstance(spec, dict) or set(spec) - {"present", "states", "partial", "note"} or "present" not in spec:
            raise InvalidBinding(f"evidence {key}: needs `present`; allowed keys are present, states, partial, note")
        states = spec.get("states") or {}
        if not isinstance(states, dict):
            raise InvalidBinding(f"evidence {key}: states must map stated items to sources")
        if not isinstance(spec.get("partial", False), bool):
            raise InvalidBinding(f"evidence {key}: partial must be a boolean")
        evidence[key] = EvidenceBinding(key, _source(f"evidence {key}", spec["present"], version),
                                        {st: _source(f"evidence {key} state {st}", v, version) for st, v in states.items()},
                                        spec.get("partial", False))
    actions = {key: _source(f"action {key}", spec, version) for key, spec in (data.get("actions") or {}).items()}
    exact = data.get("exactTypes") or []
    bound_types = {t for types in entities.values() for t in types}
    if not isinstance(exact, list) or not all(isinstance(t, str) and t in bound_types for t in exact):
        raise InvalidBinding("exactTypes must list twin types that the entities section binds")
    return TwinBinding({k: tuple(v) for k, v in entities.items()}, facts, data.get("note"), evidence, actions, frozenset(exact))


class TwinIndex:
    def __init__(self, objects: list[dict]):
        self.objects: dict[str, dict] = {}
        for o in objects:
            oid = o.get("@id")
            if isinstance(oid, str):
                self.objects[oid] = o

    def resolve(self, value: object) -> dict | None:
        if isinstance(value, dict):
            return value
        return self.objects.get(value) if isinstance(value, str) else None

    def wholes(self, binding: "TwinBinding", entities: dict, link: str) -> dict[str, list[dict]]:
        """Part id -> the objects whose collection `link` holds it (read once per twin and fact). An object whose
        collection is not recorded, or cannot be read, holds nothing here: a part found nowhere has no known whole."""
        cache = self.__dict__.setdefault("_wholes", {})
        if link not in cache:
            found: dict[str, list[dict]] = {}
            fb, owner = binding.facts.get(link), link.split(".", 1)[0]
            for obj in self.objects.values():
                if fb is None or not binding.is_of(entities, obj.get("@type"), owner):
                    continue
                try:
                    raw, _ = _walk(self, obj, fb.for_type(obj.get("@type")).path)
                except _Refused:
                    continue
                for ref in raw if isinstance(raw, list) else [] if raw is _ABSENT else [raw]:
                    part = self.resolve(ref)
                    if part is not None and isinstance(part.get("@id"), str) and obj not in found.setdefault(part["@id"], []):
                        found[part["@id"]].append(obj)
            cache[link] = found
        return cache[link]


_ABSENT = object()


class _Refused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _walk(index: TwinIndex, obj: dict, path: tuple[str, ...], empty: bool = False) -> tuple[object, list[str]]:
    """The value at `path` (following references on intermediate steps) and the ids of the objects visited. A step
    `name[]` follows every item of the list `name`; the values the rest of the path finds are concatenated (lists are
    flattened). One item without the rest of the path makes the whole value missing (it is not known what it holds),
    unless `empty` (mapping `missing: none`, e.g. a TerminusDB `Set`, whose omission means it is empty): then an
    omitted list along the way holds nothing."""
    flat = next((i for i, step in enumerate(path) if step.endswith("[]")), None)
    if flat is not None:
        head, step, rest = path[:flat], path[flat][:-2], path[flat + 1:]
        value, sources = _walk(index, obj, head + (step,), empty)
        if value is _ABSENT:
            return ([], sources) if empty else (_ABSENT, sources)
        if not isinstance(value, list):
            raise _Refused("wrong_type", f"{step!r} must be a list to follow every item, the twin has {type(value).__name__}")
        out: list = []
        for ref in value:
            item = index.resolve(ref)
            if item is None:
                raise _Refused("missing_reference", f"{step!r} refers to {ref!r}, which is not in the twin")
            v, s = _walk(index, item, rest, empty) if rest else (ref, [])
            if v is _ABSENT:
                if empty:
                    continue
                return _ABSENT, sources + s
            sources += [x for x in s if x not in sources]
            out.extend(v if isinstance(v, list) else [v])
        return out, sources
    sources = [obj.get("@id", "?")]
    current: object = obj
    for i, step in enumerate(path):
        if step.startswith("^") and isinstance(current, dict):  # inverse: the one object that refers here through `step`
            (prop, classes), oid = inverse_step(step), current.get("@id")
            referring = [o for o in index.objects.values() if (classes is None or o.get("@type") in classes)
                         and (o.get(prop) == oid or (isinstance(o.get(prop), list) and oid in o[prop]))]
            if len(referring) > 1:
                raise _Refused("not_unique", f"{len(referring)} objects refer to {oid!r} through {prop!r}: "
                                             f"{', '.join(sorted(o.get('@id', '?') for o in referring))}")
            if not referring:
                return _ABSENT, sources
            current = referring[0]
            sources.append(current.get("@id", "?"))
            if i == len(path) - 1:
                return current.get("@id"), sources
            continue
        if not isinstance(current, dict) or step not in current or current[step] is None:
            return _ABSENT, sources
        value = current[step]
        if i == len(path) - 1:
            return value, sources
        target = index.resolve(value)
        if target is None:
            raise _Refused("missing_reference", f"{step!r} refers to {value!r}, which is not in the twin")
        sources.append(target.get("@id", "?"))
        current = target
    return _ABSENT, sources  # pragma: no cover


def _convert(dp: DatapointSpec, raw: object, fb: FactBinding) -> object:
    if raw is _MISMATCH:
        if dp.kind != "boolean":
            raise _Refused("wrong_type", f"{fb.fact}: sameAs is only defined for boolean sources")
        return False
    value = raw
    if fb.values is not None:
        key = raw if isinstance(raw, str) else json.dumps(_jsonable(raw))
        if key not in fb.values:
            raise _Refused("unmapped_value", f"twin value {raw!r} has no mapping for {fb.fact}")
        value = fb.values[key]
        if is_not_named(value):  # the reviewer: this twin value is none of the values the document names
            if dp.kind != "text" or dp.values is None:
                raise _Refused("wrong_type", f"{fb.fact}: the marker {json.dumps(NOT_NAMED)} applies to enum facts only "
                                             "(a fact with declared values)")
            return not_named_input(raw, dp.values)
    if dp.kind in ("quantity", "number"):
        unit = fb.unit or ("1" if dp.kind == "number" else None)
        if unit is None:
            raise _Refused("unbound", f"the binding of {fb.fact} declares no unit")
        assert dp.resolution is not None
        try:
            return to_steps(value, unit, dp.resolution)
        except RefusedValue as exc:
            raise _Refused("refused_number", str(exc)) from exc
    if dp.kind == "boolean":
        if not isinstance(value, bool):
            raise _Refused("wrong_type", f"{fb.fact} must be a boolean, the twin has {value!r}")
        return value
    if dp.kind == "date":
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise _Refused("wrong_type", f"{fb.fact} must be a date YYYY-MM-DD, the twin has {value!r}")
        try:
            return (datetime.date.fromisoformat(value) - datetime.date(1970, 1, 1)).days
        except ValueError as exc:
            raise _Refused("wrong_type", f"{fb.fact}: {value!r} is not a valid date") from exc
    if dp.kind == "text":
        if not isinstance(value, str):
            raise _Refused("wrong_type", f"{fb.fact} must be a text, the twin has {value!r}")
        if dp.values is not None and value not in dp.values:
            raise _Refused("unmapped_value", f"{value!r} is not an admissible value of {fb.fact} {list(dp.values)}")
        return value
    raise _Refused("wrong_type", f"datapoint kind {dp.kind}")  # pragma: no cover


_NONE = object()  # a relation that is known to have no related object
_MISMATCH = object()  # sameAs: the record refers to another object than the one it must be about


def _identity(index: TwinIndex, value: object) -> object:
    target = index.resolve(value)
    return target.get("@id") if isinstance(target, dict) else value


def _number(v: object) -> bool:
    return isinstance(v, (int, Decimal)) and not isinstance(v, bool)


def _read(index: TwinIndex, obj: dict, binding: FactBinding) -> tuple[object, list[str], FactBinding]:
    """The raw twin value of a source on `obj` (byType applied, derivation done), the objects read, the source used."""
    fb = binding.for_type(obj.get("@type"))
    for required in fb.requires:  # the record is incomplete: the value is unknown, whatever the other fields say
        if _walk(index, obj, required)[0] is _ABSENT:
            return _ABSENT, [obj.get("@id", "?")], fb
    if fb.same_as:
        (a, sa), (b, sb) = (_walk(index, obj, p) for p in fb.same_as)
        if a is _ABSENT or b is _ABSENT:
            return _ABSENT, sorted(set(sa + sb)), fb
        if _identity(index, a) != _identity(index, b):
            return _MISMATCH, sorted(set(sa + sb)), fb
    if fb.derive == "difference":
        (a, sa), (b, sb) = (_walk(index, obj, p) for p in fb.paths)
        if a is _ABSENT or b is _ABSENT:
            return _ABSENT, sa, fb
        if not (_number(a) and _number(b)):
            raise _Refused("wrong_type", f"{fb.fact}: a difference of {a!r} and {b!r}")
        return Decimal(str(a)) - Decimal(str(b)), sorted(set(sa + sb)), fb
    if fb.referenced_by is not None:
        types, prop = fb.referenced_by
        oid = obj.get("@id")
        by = sorted(o.get("@id", "?") for o in index.objects.values() if o.get("@type") in types
                    and (o.get(prop) == oid or (isinstance(o.get(prop), list) and oid in o[prop])))
        if by:
            return True, [oid or "?"] + by, fb
        return (False if fb.missing == "none" else _ABSENT), [oid or "?"], fb
    if fb.derive == "self":
        return obj.get("@id"), [obj.get("@id", "?")], fb
    raw, sources = _walk(index, obj, fb.path, fb.missing == "none" and any(p.endswith("[]") for p in fb.path))
    if raw is not _ABSENT and fb.requires_for:
        key = raw if isinstance(raw, str) else json.dumps(_jsonable(raw))
        if any(_walk(index, obj, p)[0] is _ABSENT for p in fb.requires_for.get(key, ())):
            return _ABSENT, sources, fb  # the twin claims a value whose proof is missing
    if fb.derive == "present":
        return raw is not _ABSENT, sources, fb
    if fb.derive == "exists":
        return (True if raw is not _ABSENT else _ABSENT), sources, fb
    if raw is _ABSENT or fb.derive is None:
        return raw, sources, fb
    if fb.derive == "positive":
        if not _number(raw):
            raise _Refused("wrong_type", f"{fb.fact}: positive needs a number, the twin has {raw!r}")
        return Decimal(str(raw)) > 0, sources, fb
    if not isinstance(raw, list):
        raise _Refused("wrong_type", f"{fb.fact}: {fb.derive} needs a list, the twin has {type(raw).__name__}")
    if fb.derive == "nonEmpty":
        return len(raw) > 0, sources, fb
    if fb.derive in AGGREGATES:
        return _aggregate(index, raw, fb, sources)
    values = []
    for ref in raw:  # max / min / uniform
        item = index.resolve(ref)
        if item is None:
            raise _Refused("missing_reference", f"{fb.fact}: item {ref!r} is not in the twin")
        match: bool | None = True
        for path, wanted in fb.where:
            w, _ = _walk(index, item, path)
            if w is _ABSENT:
                match = None
            elif _identity(index, w) != wanted:
                match = False
                break
        if match is False:
            continue
        if match is None:
            return _ABSENT, sources, fb  # whether the item counts is not recorded: the extreme is unknown
        v, read = _item_value(index, item, fb)
        if v is _ABSENT:
            return _ABSENT, sources, fb  # one item without the value: the extreme is unknown
        if not _number(v):
            raise _Refused("wrong_type", f"{fb.fact}: item value {v!r} is not a number")
        values.append(Decimal(str(v)))
        sources += [x for x in [item.get("@id", "?"), *read] if x not in sources]
    if not values:
        return _ABSENT, sources, fb  # the extreme of no values is unknown
    if fb.derive == "uniform":
        if len(set(values)) > 1:
            raise _Refused("not_uniform", f"{fb.fact} is one value, but the twin records {len(values)} differing values "
                                          f"({', '.join(str(v) for v in values)}): it stays unknown")
        return values[0], sources, fb
    return (max(values) if fb.derive == "max" else min(values)), sources, fb


AGGREGATES = ("count", "sum", "any", "every")  # compiled mapping; min / max share the legacy code with `where` added


def _item_value(index: TwinIndex, item: dict, fb: FactBinding) -> tuple[object, list[str]]:
    """What one item of an aggregate contributes, and the further objects read for it: the value at `item_path`; or,
    with `item_binding`, a number computed from a list of the item itself (the total length of one route's segments,
    before the shortest route is taken); or True where the aggregate reads no value (count, `where` alone). The inner
    aggregate keeps the open world: a list the item does not record, or an inner item without its value, leaves this
    item's value unknown, and with it the outer result."""
    if fb.item_binding is not None:
        value, read, _ = _read(index, item, fb.item_binding)
        if value is not _ABSENT and isinstance(value, int) and not isinstance(value, bool):
            value = Decimal(value)
        return value, [x for x in read if x != item.get("@id")]
    if fb.item_path:
        return _walk(index, item, fb.item_path)[0], []
    return True, []


def _aggregate(index: TwinIndex, raw: list, fb: FactBinding, sources: list[str]) -> tuple[object, list[str], FactBinding]:
    """count / sum / any / every over the items of a list (open world). An item matches when every `where` value equals
    the stated one; a `where` value that is not recorded leaves the item's membership unknown. Unknown membership or an
    item without its value leaves the result unknown, except where the result is decided anyway (`any`: a matching
    item whose value is true; `every`: a matching item whose value is false). Nothing is filled in."""
    decided: object = None
    unknown = False
    count, total = 0, Decimal(0)
    for ref in raw:
        item = index.resolve(ref)
        if item is None:
            raise _Refused("missing_reference", f"{fb.fact}: item {ref!r} is not in the twin")
        sources.append(item.get("@id", "?"))
        member: bool | None = True
        for path, wanted in fb.where:
            v, _ = _walk(index, item, path)
            if v is _ABSENT:
                member = None
            elif _identity(index, v) != wanted:
                member = False
                break
        if member is False:
            continue
        value, read = _item_value(index, item, fb)
        sources += [x for x in read if x not in sources]
        if fb.derive in ("any", "every") and value is not _ABSENT and not isinstance(value, bool):
            raise _Refused("wrong_type", f"{fb.fact}: item value {value!r} is not a boolean")
        if fb.derive == "sum" and value is not _ABSENT and not _number(value):
            raise _Refused("wrong_type", f"{fb.fact}: item value {value!r} is not a number")
        if member is None or value is _ABSENT:
            unknown = True  # whether this item counts, or what it holds, is not recorded
            continue
        if fb.derive == "any" and value is True:
            decided = True
        elif fb.derive == "every" and value is False:
            decided = False
        count += 1
        if fb.derive == "sum":
            total += Decimal(str(value))
    if decided is not None:
        return decided, sources, fb
    if unknown:
        return _ABSENT, sources, fb
    if fb.derive == "count":
        return count, sources, fb
    if fb.derive == "sum":
        return total, sources, fb
    return (fb.derive == "every"), sources, fb


def _follow(conv: Conversion, binding: TwinBinding, index: TwinIndex, obj: dict, via: tuple[str, ...], entities: dict,
            bound: "BoundObject", dp_id: str) -> object:
    """The object reached through the relation facts `via`: an object, _NONE (known: there is none) or _ABSENT."""
    current = obj
    for rel in via:
        if rel.startswith(WHOLE):  # from a part to the one object whose collection holds it
            link = rel[len(WHOLE):]
            if binding.facts.get(link) is None:
                bound.issue(_missing(binding, dp_id, link, link))
                return _ABSENT
            holders = index.wholes(binding, entities, link).get(current.get("@id") or "", [])
            if len(holders) > 1:
                bound.issue(BindingIssue(dp_id, link, "not_unique", f"{len(holders)} objects list {current.get('@id')} in {link}; "
                                                                    "the rule reads a fact of the one it belongs to"))
                return _ABSENT
            if not holders:
                return _ABSENT  # no recorded object lists it: which whole it belongs to is not known
            current = holders[0]
            continue
        fb = binding.facts.get(rel)
        if fb is None:
            bound.issue(_missing(binding, dp_id, rel, rel))
            return _ABSENT
        fbt = fb.for_type(current.get("@type"))
        if fbt.derive == "self":  # the object realises the related entity too (sharedWith): it relates to itself
            target = current
        else:
            try:
                raw, _ = _walk(index, current, fbt.path)
            except _Refused as exc:
                bound.issue(BindingIssue(dp_id, rel, exc.code, exc.message))
                return _ABSENT
            if raw is _ABSENT:
                return _NONE if fbt.missing == "none" else _ABSENT
            if isinstance(raw, list):
                if not raw:
                    return _NONE
                if len(raw) > 1:
                    bound.issue(BindingIssue(dp_id, rel, "not_unique", f"{rel} has {len(raw)} objects; a relation needs one"))
                    return _ABSENT
                raw = raw[0]
            found = index.resolve(raw)
            if found is None:
                bound.issue(BindingIssue(dp_id, rel, "missing_reference", f"{rel} refers to {raw!r}, which is not in the twin"))
                return _ABSENT
            target = found
        expected = conv.relation_targets.get(rel)
        if expected and not binding.is_of(entities, target.get("@type"), expected):
            bound.issue(BindingIssue(dp_id, rel, "wrong_item_type",
                                     f"{rel} refers to {target.get('@id')} of type {target.get('@type')}, not a {expected}"))
            return _ABSENT
        current = target
    return current


def bind_object(conv: Conversion, binding: TwinBinding, index: TwinIndex, obj: dict, entities: dict) -> BoundObject:
    """Read every datapoint of a converted rule from one twin object (and the objects it refers to)."""
    twin_type = obj.get("@type")
    bound = BoundObject(obj.get("@id", "?"), twin_type, binding.entity_of(twin_type, conv.subject, entities))
    for dp in conv.datapoints.values():
        if dp.kind == "recorded":
            continue
        target = _follow(conv, binding, index, obj, dp.via, entities, bound, dp.id)
        if dp.source == "relation":
            if target is not _ABSENT:
                bound.inputs[dp.id] = target is not _NONE
                bound.evidence[dp.id] = {"relation": list(dp.via), "value": target is not _NONE,
                                         "sources": [obj.get("@id", "?")] + ([target.get("@id", "?")] if isinstance(target, dict) else [])}
            continue
        if not isinstance(target, dict):
            continue  # not recorded (unknown) or there is no related object: the value stays missing
        if dp.source == "entity":
            _bind_entity(dp, binding, target, bound, entities)
            continue
        if dp.source == "fact":
            fb = binding.facts.get(dp.fact or "")
            name = dp.fact
            if fb is not None and dp.part:
                _bind_part(dp, fb.for_type(target.get("@type")), index, target, bound)
                continue
        elif dp.source in ("evidence", "evidence_state"):
            eb = binding.evidence.get(dp.ref or "")
            name = f"evidence {dp.ref}"
            if eb is None:
                bound.issue(_missing(binding, dp.id, name, f"evidence {dp.ref}"))
                continue
            if dp.source == "evidence_state":
                _bind_state(dp, eb, index, target, bound)
                continue
            fb = eb.present
        else:
            fb = binding.actions.get(dp.ref or "")
            name = f"action {dp.ref}"
        if fb is None:
            bound.issue(_missing(binding, dp.id, name, name if dp.source == "fact" else f"{dp.source} {dp.ref}"))
            continue
        try:
            raw, sources, fbt = _read(index, target, fb)
        except _Refused as exc:
            bound.issue(BindingIssue(dp.id, name, exc.code, exc.message))
            continue
        if dp.kind == "collection" and dp.to_one:
            raw = _relation_items(dp, raw, fbt, bound, index, binding, entities)
        if raw is _ABSENT and dp.kind == "collection" and fbt.missing == "none":
            raw = []  # the reviewer's reading of this property: omitted means there is no such object
        if raw is _ABSENT:
            continue
        if dp.kind == "collection":
            _bind_collection(conv, dp, binding, index, raw, fbt, sources, bound, entities)
            continue
        try:
            bound.inputs[dp.id] = _convert(dp, raw, fbt)
        except _Refused as exc:
            bound.issue(BindingIssue(dp.id, name, exc.code, exc.message))
            continue
        bound.evidence[dp.id] = {"fact": name, "path": list(fbt.path) or [list(p) for p in fbt.paths], "derive": fbt.derive,
                                 "value": _jsonable(raw), "sources": sources}
    return bound


def _bind_entity(dp: DatapointSpec, binding: TwinBinding, target: dict, bound: BoundObject, entities: dict) -> None:
    """Whether the object is of the entity `dp.ref` (a change scoped to a subtype), from the confirmed class -> entity
    mapping: true when its entity is that entity or a subtype; false when its entity is unrelated, or a supertype and
    its class is declared exact; unknown when it is only classified as a supertype or its class mapping is unconfirmed."""
    twin_type = target.get("@type") or ""
    if twin_type in binding.unconfirmed_types:
        bound.issue(BindingIssue(dp.id, None, "unconfirmed_mapping",
                                 f"the mapping of twin class {twin_type!r} is not confirmed: whether it is a {dp.ref} is not used"))
        return
    mapped = binding.entities_of(twin_type)
    if not mapped:
        bound.issue(BindingIssue(dp.id, None, "unbound", f"twin class {twin_type!r} is mapped to no entity"))
        return
    entity = binding.entity_of(twin_type, dp.ref, entities) or mapped[0]
    if binding.is_of(entities, twin_type, dp.ref):
        value = True
    elif any(is_a(entities, dp.ref, m) for m in mapped):
        if twin_type not in binding.exact_types:
            return  # only known to be a(n) {entity}: whether it is the subtype is not recorded
        value = False
    else:
        value = False
    bound.inputs[dp.id] = value
    bound.evidence[dp.id] = {"entity": dp.ref, "twinType": twin_type, "mappedEntity": entity, "value": value,
                             "sources": [target.get("@id", "?")]}


def _missing(binding: TwinBinding, dp_id: str, name: str | None, key: str | None) -> BindingIssue:
    """The issue for a datapoint without a binding: an unconfirmed mapping entry, or none at all."""
    reason = binding.unconfirmed.get(key or "")
    if reason is not None and reason.startswith("unmapped: "):
        return BindingIssue(dp_id, name, "unmapped", f"{key} is not mapped to the twin: {reason.removeprefix('unmapped: ')}")
    if reason is not None:
        return BindingIssue(dp_id, name, "unconfirmed_mapping", f"the mapping of {key} is not confirmed ({reason}): its value is "
                                                                 "not used")
    return BindingIssue(dp_id, name, "unbound", f"no twin binding for {key}")


def _bind_part(dp: DatapointSpec, fb: FactBinding, index: TwinIndex, target: dict, bound: BoundObject) -> None:
    """One part of a realised fact: an operand, every measurement of a series, or the items of a list. The fact itself
    is computed by the RUML document."""
    name = dp.fact
    if fb.realise is None:
        bound.issue(BindingIssue(dp.id, name, "unbound", f"{name} is realised in the document, but its binding has no `realise`"))
        return
    if (dp.part or "").startswith(("start:", "end:")):
        _bind_calendar(dp, fb, index, target, bound)
        return
    try:
        if dp.part in ("minuend", "subtrahend") or (dp.part or "").startswith("operand:"):
            i = {"minuend": 0, "subtrahend": 1}.get(dp.part or "", None)
            i = int((dp.part or "").split(":")[1]) if i is None else i
            if fb.realise not in ("difference", "allOf") or i >= len(fb.operands):
                raise _Refused("unbound", f"{name}: the binding has no operand {i + 1} (realised as {fb.realise})")
            raw, sources, fbt = _read(index, target, fb.operands[i])
            if raw is _ABSENT:
                return
            bound.inputs[dp.id] = _convert(dp, raw, fbt)
            bound.evidence[dp.id] = {"fact": name, "part": dp.part, "path": list(fbt.path), "value": _jsonable(raw), "sources": sources}
            return
        if dp.part not in ("series", "items") or fb.realise != {"series": "series", "items": "nonEmpty"}[dp.part]:
            raise _Refused("unbound", f"{name}: the document reads it as {dp.part}, the binding realises it as {fb.realise}")
        raw, sources = _walk(index, target, fb.path, fb.missing == "none" and any(p.endswith("[]") for p in fb.path))
    except _Refused as exc:
        bound.issue(BindingIssue(dp.id, name, exc.code, exc.message))
        return
    if raw is _ABSENT:
        return
    if not isinstance(raw, list):
        bound.issue(BindingIssue(dp.id, name, "wrong_type", f"{name} must be a list, the twin has {type(raw).__name__}"))
        return
    if dp.max_items is not None and len(raw) > dp.max_items:
        bound.issue(BindingIssue(dp.id, name, "too_many_items", f"{len(raw)} items exceed the declared maximum {dp.max_items}"))
        return
    items, used = [], []
    for n, ref in enumerate(raw):
        item: dict = {}
        if dp.part == "series":
            obj = index.resolve(ref)
            if obj is None:
                bound.issue(BindingIssue(dp.id, name, "missing_reference", f"measurement {ref!r} is not in the twin", n))
            else:
                fid, fdp = next(iter(dp.fields.items()))
                v: object = _ABSENT
                try:
                    v, _ = _walk(index, obj, fb.item_path)
                    if v is not _ABSENT:
                        item[fid] = _convert(fdp, v, fb)
                except _Refused as exc:
                    bound.issue(BindingIssue(dp.id, name, exc.code, exc.message, n))
                used.append({"ref": obj.get("@id"), "value": None if v is _ABSENT else _jsonable(v)})
        else:
            used.append({"ref": _jsonable(ref)})
        items.append(item)
    bound.inputs[dp.id] = items
    bound.inputs[dp.recorded_flag] = True
    bound.evidence[dp.id] = {"fact": name, "part": dp.part, "path": list(fb.path), "items": used, "sources": sources}


def _bind_calendar(dp: DatapointSpec, fb: FactBinding, index: TwinIndex, target: dict, bound: BoundObject) -> None:
    """One component of a start or end date of a calendar span: month index (12 * year + month - 1), day, or whether
    the day is the last of its month. Reading only: the span is compared in the RUML document (`convert.Realisation`)."""
    which, component = (dp.part or ":").split(":")
    if fb.realise != "calendarSpan" or len(fb.operands) != 2:
        bound.issue(BindingIssue(dp.id, dp.fact, "unbound", f"{dp.fact}: the document reads a calendar span, the binding "
                                                            f"realises it as {fb.realise}"))
        return
    op = fb.operands[0 if which == "start" else 1]
    try:
        raw, sources, _ = _read(index, target, op)
        if raw is _ABSENT:
            return
        if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            raise _Refused("wrong_type", f"{dp.fact} ({which}) must be a date YYYY-MM-DD, the twin has {raw!r}")
        try:
            day = datetime.date.fromisoformat(raw)
        except ValueError as exc:
            raise _Refused("wrong_type", f"{dp.fact} ({which}): {raw!r} is not a valid date") from exc
    except _Refused as exc:
        bound.issue(BindingIssue(dp.id, dp.fact, exc.code, exc.message))
        return
    last = calendar.monthrange(day.year, day.month)[1]
    bound.inputs[dp.id] = {"month": 12 * day.year + day.month - 1, "day": day.day, "last": day.day == last}[component]
    bound.evidence[dp.id] = {"fact": dp.fact, "part": dp.part, "path": list(op.path), "value": raw, "sources": sources}


def _bind_state(dp: DatapointSpec, eb: EvidenceBinding, index: TwinIndex, target: dict, bound: BoundObject) -> None:
    """One stated item of an evidence record: read only when the evidence is present. The item's source says true
    (stated) or false (not stated); false is unknown for a `partial` record; a missing source value is unknown."""
    name = f"evidence {dp.ref} state {dp.state}"
    try:
        present, _, pfb = _read(index, target, eb.present)
        if present is _ABSENT or _convert(dp, present, pfb) is not True:
            return
        source = eb.states.get(dp.state or "")
        if source is None:
            if not eb.partial:
                bound.issue(BindingIssue(dp.id, name, "unbound", f"no twin binding for {name}"))
            return
        raw, sources, fbt = _read(index, target, source)
        if raw is _ABSENT:
            return  # the record does not say (use derive: present for "an omitted field is not stated")
        stated = _convert(dp, raw, fbt)
    except _Refused as exc:
        bound.issue(BindingIssue(dp.id, name, exc.code, exc.message))
        return
    if stated is False and eb.partial:
        return
    bound.inputs[dp.id] = stated
    bound.evidence[dp.id] = {"fact": name, "value": stated, "partial": eb.partial, "sources": sources}


def _relation_items(dp: DatapointSpec, raw: object, fb: FactBinding, bound: BoundObject, index: TwinIndex,
                    binding: TwinBinding, entities: dict) -> object:
    """The items of a relation an aggregate ranges over (Rule JSON 3.0: a collection of at most one object), read as
    `_follow` reads one relation step: an omitted reference is unknown, or no object with `missing: none`; an empty
    list is no object; one reference (or a list of one) is that object. More than one object (`not_unique`), a
    reference to no object of the twin (`missing_reference`) or to an object of another entity (`wrong_item_type`)
    leaves the relation unknown: it is never narrowed to one object, nor counted as an object with unknown facts."""
    if raw is _ABSENT:
        return [] if fb.missing == "none" else _ABSENT
    if isinstance(raw, list):
        if len(raw) > 1:
            bound.issue(BindingIssue(dp.id, dp.fact, "not_unique", f"{dp.fact} has {len(raw)} objects; a relation needs one"))
            return _ABSENT
        if not raw:
            return []
        raw = raw[0]
    target = index.resolve(raw)
    if target is None:
        bound.issue(BindingIssue(dp.id, dp.fact, "missing_reference", f"{dp.fact} refers to {raw!r}, which is not in the twin"))
        return _ABSENT
    if not binding.is_of(entities, target.get("@type"), dp.item_entity):
        bound.issue(BindingIssue(dp.id, dp.fact, "wrong_item_type",
                                 f"{dp.fact} refers to {target.get('@id')} of type {target.get('@type')}, not a {dp.item_entity}"))
        return _ABSENT
    return [raw]


def _bind_collection(conv, dp: DatapointSpec, binding: TwinBinding, index: TwinIndex, raw, fb: FactBinding, sources,
                     bound: BoundObject, entities: dict) -> None:
    if isinstance(raw, (str, dict)) and index.resolve(raw) is not None:
        raw = [raw]  # a single reference of the twin is a set of one object
    if not isinstance(raw, list):
        bound.issue(BindingIssue(dp.id, dp.fact, "wrong_type", f"{dp.fact} must be a list, the twin has {type(raw).__name__}"))
        return
    if dp.max_items is not None and len(raw) > dp.max_items:
        bound.issue(BindingIssue(dp.id, dp.fact, "too_many_items", f"{len(raw)} items exceed the declared maximum {dp.max_items}"))
        return
    items, item_evidence = [], []
    for n, ref in enumerate(raw):
        item_obj = index.resolve(ref)
        item: dict = {}
        if item_obj is None:
            bound.issue(BindingIssue(dp.id, dp.fact, "missing_reference", f"item {ref!r} is not in the twin", n))
            items.append(item)
            item_evidence.append({"ref": _jsonable(ref)})
            continue
        if not binding.is_of(entities, item_obj.get("@type"), dp.item_entity):
            bound.issue(BindingIssue(dp.id, dp.fact, "wrong_item_type",
                                     f"item {item_obj.get('@id')} of type {item_obj.get('@type')} is not a {dp.item_entity}", n))
            items.append(item)
            item_evidence.append({"ref": item_obj.get("@id")})
            continue
        used: dict = {}
        for fid, fdp in dp.fields.items():
            ffb = binding.facts.get(fdp.fact or "")
            if ffb is None:
                bound.issue(BindingIssue(dp.id, fdp.fact, "unbound", f"no twin binding for item fact {fdp.fact}", n))
                continue
            try:
                fraw, _, ffbt = _read(index, item_obj, ffb)
                if fraw is _ABSENT:
                    continue
                item[fid] = _convert(fdp, fraw, ffbt)
                used[fid] = _jsonable(fraw)
            except _Refused as exc:
                bound.issue(BindingIssue(dp.id, fdp.fact, exc.code, exc.message, n))
        items.append(item)
        item_evidence.append({"ref": item_obj.get("@id"), "values": used})
    for fid in sorted(dp.exact_totals):
        if _magnitude(items, fid) > SAFE_INTEGER:
            bound.issue(BindingIssue(dp.id, dp.fields[fid].fact, "out_of_bounds",
                                     f"the total of {dp.fields[fid].fact} over {len(items)} items exceeds the exact range"))
            return
    if not dp.single_object:
        bound.inputs[dp.id] = items
    elif items:  # one object (cardinality 0..1): the object itself; none: only the recorded flag
        bound.inputs[dp.id] = items[0]
    bound.inputs[dp.recorded_flag] = True
    bound.evidence[dp.id] = {"fact": dp.fact, "path": list(fb.path), "items": item_evidence, "sources": sources}


def _magnitude(items: list, fid: str) -> int:
    """The sum of the magnitudes of one whole-number field over the items: at most 2^53 - 1 means every partial sum of
    the values is exact in an IEEE double."""
    return sum(abs(i[fid]) for i in items if isinstance(i, dict) and isinstance(i.get(fid), int) and not isinstance(i.get(fid), bool))


def _jsonable(v: object) -> object:
    if isinstance(v, Decimal):
        return str(v)
    return v


def validate_inputs(conv: Conversion, inputs: dict) -> None:
    """Defence in depth before anything is sent to the engine: every input must match its datapoint declaration exactly
    (types, whole numbers within the safe bound, recorded flag and collection consistent, nested fields declared and
    typed). Raises InvalidInputs; the binding never produces such inputs."""
    if not isinstance(inputs, dict):
        raise InvalidInputs("inputs must be an object")
    unknown = set(inputs) - set(conv.datapoints)
    if unknown:
        raise InvalidInputs(f"inputs for undeclared datapoints: {sorted(unknown)}")
    for dp_id, value in inputs.items():
        dp = conv.datapoints[dp_id]
        if dp.kind == "collection":
            if inputs.get(dp.recorded_flag) is not True:
                raise InvalidInputs(f"{dp_id} is given without its recorded flag {dp.recorded_flag} = true")
            if dp.single_object:
                if not isinstance(value, dict):
                    raise InvalidInputs(f"{dp_id} must be one object (a collection of at most one item)")
                value = [value]
            elif not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
                raise InvalidInputs(f"{dp_id} must be a list of objects")
            if dp.max_items is not None and len(value) > dp.max_items:
                raise InvalidInputs(f"{dp_id} has more than {dp.max_items} items")
            for n, item in enumerate(value):
                extra = set(item) - set(dp.fields)
                if extra:
                    raise InvalidInputs(f"{dp_id}[{n}] has undeclared fields {sorted(extra)}")
                for fid, fv in item.items():
                    _check_scalar(dp.fields[fid], fv, f"{dp_id}[{n}].{fid}")
            for fid in sorted(dp.exact_totals):
                if _magnitude(value, fid) > SAFE_INTEGER:
                    raise InvalidInputs(f"the total of {dp_id}.{fid} exceeds the safe bound")
        elif dp.kind == "recorded":
            if value is not True:
                raise InvalidInputs(f"{dp_id} may only be true (absent means: not recorded)")
            coll = conv.datapoints.get(dp.collection or "")
            if dp.collection not in inputs and not (coll is not None and coll.single_object):
                raise InvalidInputs(f"{dp_id} is true but {dp.collection} is missing")
        else:
            _check_scalar(dp, value, dp_id)


def _check_scalar(dp: DatapointSpec, value: object, where: str) -> None:
    if dp.kind in ("quantity", "number", "date"):
        assert dp.resolution is not None
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidInputs(f"{where} must be a whole number of {dp.resolution.label} steps, got {value!r}")
        if abs(value) > min(dp.resolution.max_abs_steps, SAFE_INTEGER):
            raise InvalidInputs(f"{where} exceeds the safe bound")
    elif dp.kind == "boolean":
        if not isinstance(value, bool):
            raise InvalidInputs(f"{where} must be a boolean, got {value!r}")
    elif dp.kind == "text":
        if not isinstance(value, str):
            raise InvalidInputs(f"{where} must be a text, got {value!r}")
        if dp.values is not None and value not in dp.values and not value.startswith(NOT_NAMED_PREFIX):
            raise InvalidInputs(f"{where} is not an admissible value")
    else:
        raise InvalidInputs(f"{where}: unexpected datapoint kind {dp.kind}")


def subject_objects(binding: TwinBinding, twin: list[dict], entities: dict, subject: str | None) -> list[tuple[dict, str, bool]]:
    """Twin objects that are (or may be) of the rule's subject: (object, bound entity, classification sufficient).

    An object bound to a supertype of the subject may or may not be one (classification too coarse): it is returned with
    False and is reported as unknown applicability, as the Rule JSON oracle does, unless the binding lists its twin type
    in `exactTypes` (the twin model says such objects are of no subtype: a platform is not a stair)."""
    out = []
    for obj in twin:
        twin_type = obj.get("@type")
        unconfirmed = binding.unconfirmed_types.get(twin_type or "")
        mapped = binding.entities_of(twin_type)
        if subject is None or (not mapped and unconfirmed is None):
            continue
        if unconfirmed is not None:  # the class -> entity mapping is a suggestion: it never decides applicability
            related = [e for e in [*mapped, unconfirmed] if is_a(entities, e, subject) or is_a(entities, subject, e)]
            if related:
                out.append((obj, related[0], False))
            continue
        exact = [e for e in mapped if is_a(entities, e, subject)]
        if exact:
            out.append((obj, exact[0], True))
            continue
        broader = [e for e in mapped if is_a(entities, subject, e)]
        if broader and twin_type not in binding.exact_types:
            out.append((obj, broader[0], False))
    return out
