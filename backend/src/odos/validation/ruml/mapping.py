"""External, engine-independent twin mappings (`odos-twin-mapping` 0.1; Issue #145, phase 3).

A mapping says, for one Rule JSON 3.0 rule set and one digital-twin schema, which twin classes are which Rule JSON
entities and how each fact, evidence record and action is read from a twin object. It is data, kept outside every
engine, and it records for each entry how it was made and whether a person confirmed it. The RUML converter and the
binding never see how a mapping was produced (by hand, from a definition mapping, from a suggestion tool); they read
the compiled `TwinBinding` and its `Realisation`s. A future SHACL compiler could read the same file.

    {"mappingFormat": "odos-twin-mapping", "mappingVersion": "0.1", "id": "fts1-twin03",
     "ruleSet": {"document": "fictional-standard"},
     "ontology": {"schema": "https://example.invalid/.../schema#", "format": "terminusdb-schema"},
     "twin": {"format": "terminusdb-documents", "references": "string-id"},
     "provenance": {"method": "manual", "authors": ["..."], "created": "2026-12-10"},
     "reviews": {"audit-2026-12-10": {"reviewer": "...", "date": "2026-12-10", "scope": "..."}},
     "assumptions": {"A-1": {"text": "...", "risk": "wrong_fail", "status": "accepted", "review": "audit-2026-12-10"}},
     "entities": {"guard": {"classes": ["Guardrail"], "mapping": {...}}},
     "facts": {"guard.height": {"mapping": {...}, "value": {"derive": "difference", "operands": [{"path": ["top_mm"]},
                                                                                        {"path": ["base_mm"]}],
                                                       "unit": "mm"}}},
     "evidence": {"proof": {"mapping": {...}, "present": {...}, "states": {"Datum": {...}}, "partial": true}},
     "actions": {"check": {"mapping": {...}, "value": {...}}},
     "unmapped": {"guard.obstacle_distance": "obstacles belong to platforms in this twin"}}

`mapping` (per entry) uses SSSOM slot names, so a later SSSOM export needs no renaming (none is implemented: SSSOM is
out of scope): `predicate_id` (skos:exactMatch | closeMatch | broadMatch | narrowMatch | relatedMatch), `object_id`
(twin schema terms: `Class` or `Class.property`, relative to `ontology.schema`), `mapping_justification` (a SEMAPV
term), `status` (confirmed | proposed | rejected), `review` (a key of `reviews`; required for `confirmed`), optional
`author_id`, `confidence`, `comment`, `subject_concept` (the Rule JSON `concept` IRI, once Rule JSON carries one).

A value (`value`, `present`, a state, an operand, a `byClass` entry) is read with:
* `path` (property names; references followed on intermediate steps; a step `name[]` follows every item of a list),
  `unit` (of the twin value), `values` (twin value -> Rule JSON value; for an enum fact a declared value or the marker
  `{"notNamed": true}`, the reviewer's statement that this twin value is none of the values the document names, see
  `binding`), `missing` (`unknown`: an omitted value is not known, the default; `none`: an omitted reference means there
  is none), `requires` / `requiresFor` / `sameAs` (an incomplete or mismatching record), and
* `derive`, one of
  - `present` (closed world: omitted means false), `exists` (open world: omitted stays unknown),
    `referencedBy` (`{"classes": [...], "property": "..."}`: some object of those classes refers to this one),
    `positive` (the number at `path` is greater than zero: a recorded count read as "has one"), and the aggregates
    over the items of the list at `path`, optionally only those matching `where` (`[{"path": [...], "equals": v}]`,
    all conditions): `count` (how many), `sum` / `min` / `max` (of `item`, the path of each item's number), `any` /
    `every` (of `item`, each item's boolean; without `item`: whether some / every item matches `where`) -- read by
    the binding, open world: an omitted list, an item without its value or an item whose `where` value is not
    recorded leaves the result unknown, unless the result is decided anyway (`any` with a true item, `every` with a
    false one); an empty recorded list is a count of 0, a sum of 0, `any` false and `every` true.
    For `sum` / `min` / `max`, `item` may instead be one nested aggregate `{"path": [...], "derive": "sum" | "min" |
    "max" | "count", "item": [...], "where": [...]}` read on each item: the item's number is computed from a list of
    its own first (the shortest route is `min` over the routes of the `sum` of each route's segment lengths, which is
    not the `sum` over `routes[]` → segments, the total of all routes). One level only;
  - `series` (`item`: path from each measurement to its value; `reading: "every"`), `difference` (two `operands`),
    `nonEmpty` (the list at `path` has an item), `allOf` (all boolean `operands` hold), `calendarSpan` (two date
    `operands`, start and end: a duration in calendar years / months, compared with month-end clamping, see
    `convert.Realisation`) -- computed by the RUML document.
* A path step `^name` goes back to the one object that refers to the current object through its property `name`;
  `^Class.name` (`^Building|SchoolBuilding.storeys`) counts only objects of the listed classes (exact types; with a
  schema, `check_mapping` refuses the step if a concrete subclass is not listed): a room listed by its storey and by its
  usage unit reaches its storey with `^Storey.rooms`.
* `{"derive": "self"}` (no path) realises a `relation` fact by the object itself: the related entity is realised by
  the same object (a wall that records its own distance area and roof). Only for relations between entities that
  share their classes (`sharedWith`, declared by a person); `check_mapping` refuses it anywhere else.
* An entity's `sharedWith` (a list of entities) lets the same twin classes realise several entities (a lift object that
  also records its car). It must be declared on every entity of the share (mutually) and is a person's statement: a
  class mapped to two entities without it is refused, because an object of it would silently drop out of every rule.
* A `byClass` entry `{"from": [...]}` reads the default value through a relation path (an edge takes its platform's
  classification); any other `byClass` entry replaces the default for objects of that class.

Only `confirmed` entries are compiled into readings. A `proposed` or `rejected` entry is withheld and reported where it
would have been used (`unconfirmed_mapping`); its value stays unknown. A suggestion therefore never decides compliance.
`check_mapping` verifies a mapping deterministically against the twin schema (classes, properties, relation paths,
list steps, unit suffixes) and the rule set (declared entities and facts)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from odos.validation.ruml.binding import NOT_NAMED, EvidenceBinding, FactBinding, TwinBinding, is_not_named
from odos.validation.ruml.convert import Realisation, canonical_sha256
from odos.validation.ruml.errors import InvalidBinding
from odos.validation.shared.anchors import FORMAT as ANCHOR_FORMAT
from odos.validation.shared.twin_schema import Schema

MAPPING_FORMAT = "odos-twin-mapping"
MAPPING_VERSIONS = ("0.1",)
STATUSES = ("confirmed", "proposed", "rejected")
_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
STEP = rf"(?:\^(?:{_NAME}(?:\|{_NAME})*\.)?)?{_NAME}(?:\[\])?"  # name, name[], ^name, ^Class.name, ^A|B.name
PREDICATES = ("skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "skos:relatedMatch")
JUSTIFICATIONS = ("semapv:ManualMappingCuration", "semapv:LexicalMatching", "semapv:SemanticSimilarityThresholdMatching",
                  "semapv:LogicalReasoning", "semapv:MappingReview", "semapv:UnspecifiedMatching", "semapv:CompositeMatching")
READ_DERIVATIONS = ("present", "exists", "referencedBy", "positive", "count", "sum", "min", "max", "any", "every", "self")
AGGREGATES = ("count", "sum", "min", "max", "any", "every")  # over the items of the list at `path` (read by the binding)
REALISED = ("series", "difference", "nonEmpty", "allOf", "calendarSpan")
RISKS = ("wrong_pass", "wrong_fail", "wrong_not_applicable", "either", "none")
ASSUMPTION_STATUSES = ("open", "accepted", "resolved")
VALUE_KEYS = {"path", "unit", "values", "missing", "requires", "requiresFor", "sameAs", "derive", "operands", "item",
              "reading", "referencedBy", "where", "note"}
SCALAR_TYPES = ("quantity", "number", "integer", "boolean", "text", "enum", "date", "duration")  # Rule JSON 3.0: one value
UNIT_SUFFIXES = {"mm": "mm", "m": "m", "cm": "cm", "s": "s", "deg": "deg", "kg": "kg", "pct": "%"}


@dataclass(frozen=True)
class MappingIssue:
    severity: str  # error | warning
    where: str
    message: str


# ── validation of the document itself ───────────────────────────────────────────────────────────────────────────────

def _mapping_block(where: str, block: object, reviews: dict) -> str:
    """Check an entry's SSSOM-style `mapping` block; returns its status."""
    allowed = {"predicate_id", "object_id", "mapping_justification", "status", "review", "author_id", "confidence",
               "comment", "subject_concept"}
    if not isinstance(block, dict) or set(block) - allowed:
        raise InvalidBinding(f"{where}: `mapping` must be an object with keys {', '.join(sorted(allowed))}")
    if block.get("predicate_id") not in PREDICATES:
        raise InvalidBinding(f"{where}: predicate_id must be one of {', '.join(PREDICATES)}")
    objects = block.get("object_id")
    if not isinstance(objects, list) or not all(isinstance(o, str) and o for o in objects):
        raise InvalidBinding(f"{where}: object_id must be a list of twin schema terms (may be empty for a derived value)")
    if block.get("mapping_justification") not in JUSTIFICATIONS:
        raise InvalidBinding(f"{where}: mapping_justification must be one of {', '.join(JUSTIFICATIONS)}")
    status = block.get("status")
    if status not in STATUSES:
        raise InvalidBinding(f"{where}: status must be one of {', '.join(STATUSES)}")
    if status == "confirmed" and block.get("review") not in reviews:
        raise InvalidBinding(f"{where}: a confirmed entry must name its review (one of `reviews`)")
    if status == "confirmed" and (reviews[block["review"]] or {}).get("source") == ANCHOR_FORMAT:
        # a reviewed ontology anchor settles what a term means, not how the twin records it: only a person's review of
        # the twin mapping itself confirms an entry
        raise InvalidBinding(f"{where}: a confirmed entry needs a person's twin-mapping review; the review of an ontology "
                             "anchor only preselects")
    if "review" in block and block["review"] not in reviews:
        raise InvalidBinding(f"{where}: unknown review {block['review']!r}")
    conf = block.get("confidence")
    if conf is not None and (isinstance(conf, bool) or not isinstance(conf, (int, float)) or not 0 <= conf <= 1):
        raise InvalidBinding(f"{where}: confidence must be a number in [0, 1]")
    return status


def _paths(where: str, value: object, what: str) -> list[list[str]]:
    if not isinstance(value, list) or not all(_is_path(p) for p in value):
        raise InvalidBinding(f"{where}: {what} must be a list of paths")
    return value


def _is_path(p: object) -> bool:
    return isinstance(p, list) and bool(p) and all(isinstance(s, str) and re.fullmatch(STEP, s) for s in p)


def _value(where: str, spec: object, *, operand: bool = False) -> dict:
    """Validate one value specification (structure only); returns it."""
    if not isinstance(spec, dict) or set(spec) - VALUE_KEYS:
        raise InvalidBinding(f"{where}: a value may use {', '.join(sorted(VALUE_KEYS))}")
    derive = spec.get("derive")
    if derive is not None and derive not in READ_DERIVATIONS + REALISED:
        raise InvalidBinding(f"{where}: derive must be one of {', '.join(READ_DERIVATIONS + REALISED)}")
    if operand and derive in REALISED:
        raise InvalidBinding(f"{where}: an operand is read directly (no {derive} inside {derive})")
    if derive in ("difference", "allOf", "calendarSpan"):
        ops = spec.get("operands")
        two = derive != "allOf"
        if not isinstance(ops, list) or len(ops) < 2 or (two and len(ops) != 2) or "path" in spec:
            raise InvalidBinding(f"{where}: {derive} needs `operands` ({'exactly two' if two else 'two or more'}) "
                                 "and no `path`")
        for i, op in enumerate(ops):
            _value(f"{where} operand {i + 1}", op, operand=True)
    elif "operands" in spec:
        raise InvalidBinding(f"{where}: `operands` belong to derive difference / allOf")
    elif derive == "referencedBy":
        ref = spec.get("referencedBy")
        if (not isinstance(ref, dict) or set(ref) != {"classes", "property"} or not isinstance(ref["classes"], list)
                or not ref["classes"] or not isinstance(ref["property"], str) or "path" in spec):
            raise InvalidBinding(f"{where}: referencedBy needs {{classes: [...], property: ...}} and no `path`")
    elif derive == "self":
        if set(spec) != {"derive"} or operand:
            raise InvalidBinding(f"{where}: derive self stands alone (no path, unit, values or other keys)")
        return spec
    elif not _is_path(spec.get("path")):
        raise InvalidBinding(f"{where}: `path` must be a non-empty list of property names")
    nested = derive in ("sum", "min", "max") and isinstance(spec.get("item"), dict)
    if nested:
        _nested_item(f"{where} item", spec["item"])
    if derive in ("series", "sum", "min", "max") and not nested and not _is_path(spec.get("item")):
        raise InvalidBinding(f"{where}: derive {derive} needs `item` (the path of each item's value)")
    if "item" in spec and not nested and (derive not in ("series", "sum", "min", "max", "any", "every") or not _is_path(spec["item"])):
        raise InvalidBinding(f"{where}: `item` (path of each item's value) is used with derive series, sum, min, max, any "
                             "and every, and only there")
    if "where" in spec:
        conds = spec["where"]
        if derive not in AGGREGATES or not isinstance(conds, list) or not conds or not all(
                isinstance(c, dict) and set(c) == {"path", "equals"} and _is_path(c["path"])
                and (c["equals"] is None or isinstance(c["equals"], (str, bool, int, float))) for c in conds):
            raise InvalidBinding(f"{where}: `where` (a list of {{path, equals}}) filters the items of derive "
                                 f"{', '.join(AGGREGATES)}, and only there")
    if derive in ("any", "every") and "item" not in spec and "where" not in spec:
        raise InvalidBinding(f"{where}: derive {derive} needs `item` (each item's boolean) or `where` (a filter)")
    if derive == "series" and spec.get("reading", "every") != "every":
        raise InvalidBinding(f"{where}: the only series reading is `every` (the requirement holds for every measurement)")
    if "reading" in spec and derive != "series":
        raise InvalidBinding(f"{where}: `reading` belongs to derive series")
    if "referencedBy" in spec and derive != "referencedBy":
        raise InvalidBinding(f"{where}: `referencedBy` belongs to derive referencedBy")
    if spec.get("missing", "unknown") not in ("unknown", "none"):
        raise InvalidBinding(f"{where}: missing must be `unknown` or `none`")
    if "unit" in spec and not isinstance(spec["unit"], str):
        raise InvalidBinding(f"{where}: unit must be a string")
    if "values" in spec and (not isinstance(spec["values"], dict) or not spec["values"]):
        raise InvalidBinding(f"{where}: values must be a non-empty object")
    _paths(where, spec.get("requires", []), "requires")
    rf = spec.get("requiresFor", {})
    if not isinstance(rf, dict) or not all(isinstance(v, list) and v and all(_is_path(p) for p in v) for v in rf.values()):
        raise InvalidBinding(f"{where}: requiresFor must map twin values to lists of paths")
    same = spec.get("sameAs", [])
    if same and (len(_paths(where, same, "sameAs")) != 2):
        raise InvalidBinding(f"{where}: sameAs needs exactly two paths")
    return spec


NESTED_KEYS = {"path", "derive", "item", "where"}
NESTED_DERIVATIONS = ("sum", "min", "max", "count")


def _nested_item(where: str, spec: dict) -> None:
    """An item value computed from a list of the item: one aggregate, never a further nested one."""
    if set(spec) - NESTED_KEYS or spec.get("derive") not in NESTED_DERIVATIONS:
        raise InvalidBinding(f"{where}: a nested item is {{path, derive ({', '.join(NESTED_DERIVATIONS)}), item, where}}")
    if not _is_path(spec.get("path")):
        raise InvalidBinding(f"{where}: `path` (the item's own list) must be a non-empty list of property names")
    if spec["derive"] == "count":
        if "item" in spec:
            raise InvalidBinding(f"{where}: count reads no `item`")
    elif not _is_path(spec.get("item")):
        raise InvalidBinding(f"{where}: derive {spec['derive']} needs `item`, the path of each inner item's number "
                             "(an aggregate is nested one level only)")
    conds = spec.get("where")
    if conds is not None and (not isinstance(conds, list) or not conds or not all(
            isinstance(c, dict) and set(c) == {"path", "equals"} and _is_path(c["path"]) for c in conds)):
        raise InvalidBinding(f"{where}: `where` is a list of {{path, equals}}")


def _by_class(where: str, entry: dict, default: dict) -> dict[str, dict]:
    out = {}
    for cls, spec in (entry.get("byClass") or {}).items():
        if isinstance(spec, dict) and set(spec) == {"from"}:
            if not _is_path(spec["from"]):
                raise InvalidBinding(f"{where} byClass {cls}: `from` must be a relation path")
            spec = _prefixed(default, spec["from"])
        out[cls] = _value(f"{where} byClass {cls}", spec)
        if out[cls].get("derive") in REALISED or default.get("derive") in REALISED:
            if out[cls].get("derive") != default.get("derive") or len(out[cls].get("operands", [])) != len(default.get("operands", [])):
                raise InvalidBinding(f"{where} byClass {cls}: a fact computed in the document ({default.get('derive')}) must be "
                                     "computed the same way for every class")
    return out


def _prefixed(spec: dict, prefix: list[str]) -> dict:
    """The value `spec` read through the relation path `prefix` (every path of it, operands included)."""
    out = dict(spec)
    for key in ("path",):
        if key in out:
            out[key] = prefix + out[key]
    for key in ("requires", "sameAs"):
        if key in out:
            out[key] = [prefix + p for p in out[key]]
    if "requiresFor" in out:
        out["requiresFor"] = {k: [prefix + p for p in v] for k, v in out["requiresFor"].items()}
    if "operands" in out:
        out["operands"] = [_prefixed(o, prefix) for o in out["operands"]]
    return out


def parse_mapping(data: dict) -> dict:
    """Validate a mapping document (strict: unknown keys are errors). Returns it unchanged."""
    if not isinstance(data, dict) or data.get("mappingFormat") != MAPPING_FORMAT or data.get("mappingVersion") not in MAPPING_VERSIONS:
        raise InvalidBinding(f"mappingFormat must be {MAPPING_FORMAT!r} and mappingVersion one of {MAPPING_VERSIONS}")
    allowed = {"mappingFormat", "mappingVersion", "id", "note", "ruleSet", "ontology", "twin", "provenance", "reviews",
               "assumptions", "entities", "facts", "evidence", "actions", "unmapped"}
    if set(data) - allowed:
        raise InvalidBinding(f"unknown keys {sorted(set(data) - allowed)}")
    if not isinstance(data.get("id"), str) or not data["id"]:
        raise InvalidBinding("a mapping needs an `id`")
    if not isinstance(data.get("ontology"), dict) or not isinstance(data["ontology"].get("schema"), str):
        raise InvalidBinding("ontology.schema (the twin schema namespace) is required")
    reviews = data.get("reviews") or {}
    if not isinstance(reviews, dict) or not all(isinstance(r, dict) and r.get("reviewer") and r.get("date") for r in reviews.values()):
        raise InvalidBinding("every review needs a reviewer and a date")
    assumptions = data.get("assumptions") or {}
    for key, a in assumptions.items():
        if (not isinstance(a, dict) or not a.get("text") or a.get("risk") not in RISKS
                or a.get("status") not in ASSUMPTION_STATUSES or (a.get("status") != "open" and a.get("review") not in reviews)):
            raise InvalidBinding(f"assumption {key}: needs text, risk ({', '.join(RISKS)}), status "
                                 f"({', '.join(ASSUMPTION_STATUSES)}) and, unless open, its review")
    for name, e in (data.get("entities") or {}).items():
        where = f"entity {name}"
        if not isinstance(e, dict) or set(e) - {"classes", "exact", "mapping", "note", "sharedWith"}:
            raise InvalidBinding(f"{where}: allowed keys are classes, exact, mapping, note, sharedWith")
        shared = e.get("sharedWith", [])
        if not isinstance(shared, list) or not all(isinstance(x, str) and x and x != name for x in shared):
            raise InvalidBinding(f"{where}: sharedWith must list other entities")
        if not isinstance(e.get("classes"), list) or not e["classes"] or not all(isinstance(c, str) for c in e["classes"]):
            raise InvalidBinding(f"{where}: classes must list twin classes")
        if not set(e.get("exact") or []) <= set(e["classes"]):
            raise InvalidBinding(f"{where}: exact must be a subset of classes")
        _mapping_block(where, e.get("mapping"), reviews)
    owners: dict[str, list[str]] = {}
    all_entities = data.get("entities") or {}
    for name, e in all_entities.items():
        for c in e["classes"]:
            for other in owners.get(c, []):
                # an object is classified by one entity; with two it would silently drop out of every rule -- unless a
                # person declared on both that the class realises both (sharedWith)
                if not (other in (e.get("sharedWith") or []) and name in (all_entities[other].get("sharedWith") or [])):
                    raise InvalidBinding(f"entity {name}: twin class {c!r} is already mapped to entity {other!r}; a twin "
                                         "class is mapped to one entity (its facts of other entities are reached by "
                                         f"paths), unless both entities declare the other in sharedWith")
            owners.setdefault(c, []).append(name)
    for section, keys in (("facts", {"mapping", "value", "byClass", "assumptions", "note"}),
                          ("actions", {"mapping", "value", "byClass", "assumptions", "note"})):
        for name, f in (data.get(section) or {}).items():
            where = f"{section[:-1]} {name}"
            if not isinstance(f, dict) or set(f) - keys or "value" not in f:
                raise InvalidBinding(f"{where}: needs `value`; allowed keys are {', '.join(sorted(keys))}")
            _mapping_block(where, f.get("mapping"), reviews)
            _by_class(where, f, _value(where, f["value"]))
            unknown = set(f.get("assumptions") or []) - set(assumptions)
            if unknown:
                raise InvalidBinding(f"{where}: unknown assumptions {sorted(unknown)}")
    for name, ev in (data.get("evidence") or {}).items():
        where = f"evidence {name}"
        if not isinstance(ev, dict) or set(ev) - {"mapping", "present", "states", "partial", "byClass", "assumptions", "note"} \
                or "present" not in ev:
            raise InvalidBinding(f"{where}: needs `present`; allowed keys are mapping, present, states, partial, byClass, "
                                 "assumptions, note")
        _mapping_block(where, ev.get("mapping"), reviews)
        present = _value(f"{where} present", ev["present"])
        for st, spec in (ev.get("states") or {}).items():
            _value(f"{where} state {st}", spec)
        for cls, spec in (ev.get("byClass") or {}).items():
            if not isinstance(spec, dict) or set(spec) != {"from"} or not _is_path(spec["from"]):
                raise InvalidBinding(f"{where} byClass {cls}: evidence is read through a relation path only ({{from: [...]}})")
        if any(v.get("derive") in REALISED for v in [present, *(ev.get("states") or {}).values()]):
            raise InvalidBinding(f"{where}: evidence is read, not computed")
        if not isinstance(ev.get("partial", False), bool):
            raise InvalidBinding(f"{where}: partial must be a boolean")
    if not isinstance(data.get("unmapped") or {}, dict):
        raise InvalidBinding("unmapped must map names to reasons")
    return data


# ── compilation ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _fact_binding(name: str, spec: dict, by_class: dict[str, dict] | None = None) -> FactBinding:
    derive = spec.get("derive")
    operands = tuple(_fact_binding(f"{name} operand {i + 1}", {**({"unit": spec["unit"]} if "unit" in spec else {}), **op})
                     for i, op in enumerate(spec.get("operands") or []))
    ref = spec.get("referencedBy")
    item = spec.get("item")
    inner = None
    if isinstance(item, dict):  # each item's number is an aggregate over a list of the item (checked by `_nested_item`)
        inner = FactBinding(f"{name} (each item)", tuple(item["path"]), None, None, item["derive"], (), tuple(item.get("item") or ()),
                            where=tuple((tuple(c["path"]), c["equals"]) for c in item.get("where") or ()))
        item = None
    return FactBinding(
        name, tuple(spec.get("path") or ()), spec.get("unit"), spec.get("values"),
        derive if derive in READ_DERIVATIONS else None, (), tuple(item or ()), spec.get("missing", "unknown"),
        tuple(tuple(p) for p in spec.get("requires") or ()), tuple(tuple(p) for p in spec.get("sameAs") or ()),
        {str(k): tuple(tuple(p) for p in v) for k, v in (spec.get("requiresFor") or {}).items()},
        {cls: _fact_binding(f"{name} ({cls})", s) for cls, s in (by_class or {}).items()},
        derive if derive in REALISED else None, operands,
        (tuple(ref["classes"]), ref["property"]) if ref else None,
        tuple((tuple(c["path"]), c["equals"]) for c in spec.get("where") or ()), inner)


def compile_mapping(data: dict) -> TwinBinding:
    """The binding the RUML pipeline reads: confirmed entries only; every other entry, and every entry that rests on an
    open assumption, is listed as unconfirmed (its value is withheld and reported, never used)."""
    parse_mapping(data)
    entities: dict[str, tuple[str, ...]] = {}
    unconfirmed_types: dict[str, str] = {}
    exact: set[str] = set()
    for name, e in (data.get("entities") or {}).items():
        if e["mapping"]["status"] == "confirmed":
            entities[name] = tuple(e["classes"])
            exact |= set(e.get("exact") or [])
        elif e["mapping"]["status"] != "rejected":
            # proposed: the classes may realise the entity; withheld and reported. Rejected: a person stated that these
            # classes do not realise it, so their objects are not the entity's (like a class no mapping names)
            unconfirmed_types.update({c: name for c in e["classes"]})
    unconfirmed: dict[str, str] = {}
    unconfirmed_realised: dict[str, Realisation] = {}
    open_assumptions = {k for k, a in (data.get("assumptions") or {}).items() if a["status"] == "open"}

    def withheld(entry: dict) -> str | None:
        """Why a mapping entry may not decide: its mapping is not confirmed, or it rests on an open assumption (a
        proposed reading that nobody confirmed yet, even if the mapping of the classes and properties is)."""
        if entry["mapping"]["status"] != "confirmed":
            return str(entry["mapping"]["status"])
        pending = sorted(set(entry.get("assumptions") or []) & open_assumptions)
        return f"open assumption {', '.join(pending)}" if pending else None

    facts: dict[str, FactBinding] = {}
    actions: dict[str, FactBinding] = {}
    for section, target, prefix in (("facts", facts, ""), ("actions", actions, "action ")):
        for name, f in (data.get(section) or {}).items():
            status = withheld(f)
            if status is not None:
                unconfirmed[prefix + name] = status
                derive = f["value"].get("derive") if isinstance(f["value"], dict) else None
                if section == "facts" and derive in REALISED:  # the document's shape only; the value stays withheld
                    unconfirmed_realised[name] = Realisation(derive, len(f["value"]["operands"]) if derive == "allOf" else 0)
                continue
            target[name] = _fact_binding(name, f["value"], _by_class(name, f, f["value"]))
    evidence: dict[str, EvidenceBinding] = {}
    for key, ev in (data.get("evidence") or {}).items():
        if (status := withheld(ev)) is not None:
            unconfirmed[f"evidence {key}"] = status
            continue
        by_class = {cls: s["from"] for cls, s in (ev.get("byClass") or {}).items()}

        def read(spec: dict, label: str) -> FactBinding:
            return _fact_binding(label, spec, {cls: _prefixed(spec, pre) for cls, pre in by_class.items()})

        evidence[key] = EvidenceBinding(key, read(ev["present"], f"evidence {key}"),
                                        {st: read(spec, f"evidence {key} state {st}") for st, spec in (ev.get("states") or {}).items()},
                                        bool(ev.get("partial", False)))
    for name, reason in (data.get("unmapped") or {}).items():
        unconfirmed.setdefault(name, f"unmapped: {reason}")
    return TwinBinding(entities, facts, data.get("note"), evidence, actions, frozenset(exact), unconfirmed, unconfirmed_types,
                       data["id"], canonical_sha256(data), unconfirmed_realised)


# ── deterministic checks against the twin schema and the rule set ───────────────────────────────────────────────────

# `Schema` lives in odos.validation.shared.twin_schema (engine-independent); imported above and re-exported here.


def _suffix_unit(prop: str) -> str | None:
    m = re.search(r"_([a-z]+)$", prop)
    return UNIT_SUFFIXES.get(m.group(1)) if m else None


def check_mapping(data: dict, schema_documents: list[dict], ruleset: dict | None = None) -> list[MappingIssue]:
    """Check a mapping against the twin schema (and the rule set): classes, properties, relation paths and list steps,
    units against property-name suffixes, declared entities and facts. Errors make a reading impossible; warnings
    need a reviewer's attention. Deterministic; nothing is guessed or repaired."""
    parse_mapping(data)
    schema = Schema(schema_documents)
    issues: list[MappingIssue] = []
    entities = data.get("entities") or {}
    rs_entities = (ruleset or {}).get("entities") or {}
    rs_facts = (ruleset or {}).get("facts") or {}

    def err(where: str, msg: str) -> None:
        issues.append(MappingIssue("error", where, msg))

    def warn(where: str, msg: str) -> None:
        issues.append(MappingIssue("warning", where, msg))

    for name, e in entities.items():
        if ruleset is not None and name not in rs_entities:
            err(f"entity {name}", "not an entity of the rule set")
        for other in e.get("sharedWith") or []:
            if other not in entities:
                err(f"entity {name}", f"sharedWith names {other!r}, which the mapping does not map")
            elif ruleset is not None and (_is_a(rs_entities, name, other) or _is_a(rs_entities, other, name)):
                err(f"entity {name}", f"shares classes with {other!r}, its sub- or supertype: map the subtype's classes "
                                      "to the subtype only (they are read as the supertype too)")
        for c in e["classes"]:
            if c not in schema.classes:
                err(f"entity {name}", f"{c!r} is not a class of the twin schema")

    def classes_of(entity: str) -> list[str]:
        """The twin classes whose objects carry facts of `entity`: its own classes and those of its subtypes (known only
        with the rule set; without it, only its own classes are checked)."""
        out: list[str] = []
        for name, e in entities.items():
            if name == entity or (ruleset is not None and _is_a(rs_entities, name, entity)):
                out += [c for c in e["classes"] if c in schema.classes]
        return sorted(set(out))

    def check_value(where: str, cls: str, spec: dict, fact_type: str | None) -> None:
        def check_path(path: list[str], what: str) -> tuple[str | None, bool]:
            end, is_list, problem = schema.walk(cls, path)
            if problem:
                err(where, f"{what} from {cls}: {problem}")
            return end, is_list

        derive = spec.get("derive")
        if derive in ("difference", "allOf", "calendarSpan"):
            for i, op in enumerate(spec["operands"]):
                check_value(f"{where} operand {i + 1}", cls, {**({"unit": spec["unit"]} if "unit" in spec else {}), **op},
                            {"allOf": "boolean", "calendarSpan": "date"}.get(derive, fact_type))
            return
        if derive == "self":
            if fact_type is not None and fact_type != "relation":
                err(where, f"derive self realises a relation, not a {fact_type} fact")
            return
        if derive == "referencedBy":
            for c in spec["referencedBy"]["classes"]:
                decl = schema.prop(c, spec["referencedBy"]["property"]) if c in schema.classes else None
                if decl is None:
                    err(where, f"{c}.{spec['referencedBy']['property']} does not exist")
                elif schema.target(decl)[0] not in schema.ancestors(cls):
                    err(where, f"{c}.{spec['referencedBy']['property']} does not refer to {cls} objects")
            return
        end, is_list = check_path(spec["path"], "path")
        if derive is None and end is not None and is_list:  # cardinality: the twin may hold several values here
            if fact_type in SCALAR_TYPES:
                err(where, f"path from {cls} ends at a property that may hold several values; a {fact_type} fact needs "
                           "one (read it with an aggregate, or map another property)")
            elif fact_type == "relation":
                warn(where, f"path from {cls} ends at a list of references; a relation reads one object, so an object "
                            "with several stays unknown")
        for what in ("requires", "sameAs"):
            for p in spec.get(what) or []:
                check_path(p, what)
        for p in [p for ps in (spec.get("requiresFor") or {}).values() for p in ps]:
            check_path(p, "requiresFor")
        if derive in ("series", "nonEmpty", *AGGREGATES) and end is not None and not is_list:
            err(where, f"{derive} needs a list at the end of the path")
        if derive == "positive" and is_list:
            err(where, "positive reads one number, the path ends at a list (use count for the number of items)")
        if derive in AGGREGATES and end is not None:
            for cond in spec.get("where") or []:
                _, _, problem = schema.walk(end, cond["path"]) if end in schema.classes else (None, False, f"{end!r} is not a class")
                if problem:
                    err(where, f"where from {end}: {problem}")
            if isinstance(spec.get("item"), dict):  # each item's number is an aggregate over a list of the item
                inner = spec["item"]
                iend, ilist, problem = schema.walk(end, inner["path"]) if end in schema.classes else (None, False, f"{end!r} is not a class")
                if problem:
                    err(where, f"item list from {end}: {problem}")
                elif not ilist:
                    err(where, f"item {inner['derive']} needs a list at the end of {' → '.join(inner['path'])} (from {end})")
                elif iend is not None and iend in schema.classes:
                    for cond in inner.get("where") or []:
                        if problem := schema.walk(iend, cond["path"])[2]:
                            err(where, f"item where from {iend}: {problem}")
                    if "item" in inner:
                        if problem := schema.walk(iend, inner["item"])[2]:
                            err(where, f"item value from {iend}: {problem}")
                        _check_unit(where, inner["item"][-1], spec.get("unit"), warn)
                if fact_type == "quantity" and "unit" not in spec:
                    err(where, "a quantity needs the unit of its twin value")
                if fact_type == "quantity" and inner["derive"] == "count":
                    err(where, "a count of items is a plain number, the fact is a quantity")
            elif "item" in spec:
                _, _, problem = schema.walk(end, spec["item"]) if end in schema.classes else (None, False, f"{end!r} is not a class")
                if problem:
                    err(where, f"item from {end}: {problem}")
                if derive in ("sum", "min", "max"):
                    _check_unit(where, spec["item"][-1], spec.get("unit"), warn)
                    if fact_type == "quantity" and "unit" not in spec:
                        err(where, "a quantity needs the unit of its twin value")
        if derive == "series" and end is not None:
            vend, _, problem = schema.walk(end, spec["item"]) if end in schema.classes else (None, False, f"{end!r} is not a class")
            if problem:
                err(where, f"item from {end}: {problem}")
            last = spec["item"][-1]
            _check_unit(where, last, spec.get("unit"), warn)
        elif derive is None and spec.get("path"):
            last = spec["path"][-1].removesuffix("[]")
            _check_unit(where, last, spec.get("unit"), warn)
            if fact_type == "quantity" and "unit" not in spec:
                err(where, "a quantity needs the unit of its twin value")
            if end in schema.enums and spec.get("values"):
                missing = set(schema.enums[end]["@value"]) - set(spec["values"])
                extra = set(spec["values"]) - set(schema.enums[end]["@value"])
                if extra:
                    err(where, f"values maps {sorted(extra)}, which are not values of {end}")
                if missing:
                    warn(where, f"values does not map {sorted(missing)} of {end}: such objects are reported, not read")

    for section in ("facts", "actions"):
        for name, f in (data.get(section) or {}).items():
            where = f"{section[:-1]} {name}"
            decl = rs_facts.get(name) if section == "facts" else None
            if ruleset is not None and section == "facts" and decl is None:
                err(where, "not a fact of the rule set")
            owner = name.split(".")[0] if section == "facts" else None
            by_class = _by_class(where, f, f["value"])
            classes = classes_of(owner) if owner else sorted({c for e in entities.values() for c in e["classes"]})
            if section == "facts" and owner and not classes:
                warn(where, f"no mapped class carries facts of {owner!r}")
            for cls in by_class:
                if cls not in schema.classes:
                    err(where, f"byClass {cls!r} is not a class of the twin schema")
                elif classes and cls not in classes:
                    warn(where, f"byClass {cls!r} is not a class mapped to {owner!r} or a subtype")
            default = f["value"]
            if section == "facts" and isinstance(default, dict) and default.get("derive") == "self":
                target = (decl or {}).get("items")
                if ruleset is not None and not (target and owner and target in (entities.get(owner, {}).get("sharedWith") or [])
                                                and owner in (entities.get(target, {}).get("sharedWith") or [])):
                    err(where, f"derive self: the object realises {target or 'the related entity'!s} too only if {owner!r} and "
                               f"{target!r} share their classes (sharedWith on both)")
            if decl is not None and decl.get("type") == "enum" and isinstance(decl.get("values"), list):
                _check_enum_values(where, decl["values"], [default, *by_class.values()], err, warn)
            # An open-world value read by a plain path that some classes of the entity carry and others do not (a supertype
            # mapped to several classes): objects of the others do not record the fact, which stays missing (unknown) for
            # them. No class carries it: the path is wrong (an error, below).
            open_world = isinstance(default, dict) and default.get("derive") in (None, "exists") and default.get("missing") != "none" \
                and isinstance(default.get("path"), list)
            carried = [c for c in classes if open_world and not schema.walk(c, default["path"])[2]] if section == "facts" else []
            for cls in classes if section == "facts" else []:
                spec = by_class.get(cls) or by_class.get(next((a for a in schema.ancestors(cls) if a in by_class), ""), f["value"])
                if spec is default and carried and cls not in carried:
                    warn(f"{where} ({cls})", f"path from {cls}: {schema.walk(cls, default['path'])[2]}; other classes of {owner!r} "
                                             f"carry it ({', '.join(carried)}): the fact stays missing for {cls} objects")
                    continue
                check_value(f"{where} ({cls})", cls, spec, (decl or {}).get("type"))
    return issues  # evidence paths are not checked here: evidence keys are ids inside rules, not schema terms


def _check_enum_values(where: str, named: list, specs: list, err, warn) -> None:
    """The Rule JSON values an enum fact's `values` tables map to: a named value, or the explicit marker `NOT_NAMED`
    (a known twin value that is none of them: a warning, the reviewer said so); anything else can never be read."""
    seen: list[tuple[str, object]] = []  # byClass entries read through a relation repeat the default's table: once each
    for spec in specs:
        if not isinstance(spec, dict) or not isinstance(spec.get("values"), dict):
            continue
        for twin_value, value in spec["values"].items():
            if (twin_value, value) in seen:
                continue
            seen.append((twin_value, value))
            if is_not_named(value):
                warn(where, f"declared values are the values the document names; {twin_value!r} is mapped as none of "
                            f"them ({json.dumps(NOT_NAMED)}): unequal to every named value")
            elif not isinstance(value, (str, int, float)) or isinstance(value, bool) or value not in named:
                err(where, f"values maps {twin_value!r} to {value!r}, which is not a declared value {named}: mark it "
                           f"{json.dumps(NOT_NAMED)} if it is none of them")


def _check_unit(where: str, prop: str, unit: str | None, warn) -> None:
    suffix = _suffix_unit(prop)
    if unit and suffix and suffix != unit:
        warn(where, f"unit {unit!r}, but the property name {prop!r} suggests {suffix!r}")
    if suffix and not unit:
        warn(where, f"{prop!r} looks like a value in {suffix}, but no unit is declared")


def _is_a(entities: dict, entity: str, ancestor: str) -> bool:
    from odos.rule_json.model import is_a
    return is_a(entities, entity, ancestor)


__all__ = ["MAPPING_FORMAT", "MappingIssue", "Schema", "check_mapping", "compile_mapping", "parse_mapping"]
