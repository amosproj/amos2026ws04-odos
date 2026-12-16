"""A profile of a digital twin: its classes and properties (from its TerminusDB schema, or inferred from the instances
when no schema is given), the units its properties state, and what the instances actually record.

The profile is the only view of the twin the generator and the review use. It is expressed as TerminusDB schema
documents (given or inferred), so paths are walked by the same `Schema.walk` that `check_mapping` uses, and the final
mapping is checked by `check_mapping` in both cases. An inferred schema is marked as inferred: it is what the instances
show (a property absent from every instance cannot be seen), not what the twin's author declared. A reference whose
objects are of several classes gets an abstract class that those classes inherit from (`Union_A_B`, documented as
inferred), so paths through it, and inverse steps back to any of them, can be checked like declared ones.

Statistics are computed per concrete class (an object's `@type`), because a mapping assigns objects to rule entities by
their `@type`. Values are only counted and sampled; nothing is ever filled in or changed."""

from __future__ import annotations

import datetime
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from odos.validation.shared.twin_schema import inverse_step, OPTIONAL, Schema, cardinality
from odos.validation.twin_mapping.text import dimension, unit_from_doc, unit_from_name

NUMERIC = {"xsd:decimal", "xsd:double", "xsd:float", "xsd:integer", "xsd:int", "xsd:long", "xsd:short",
           "xsd:nonNegativeInteger", "xsd:positiveInteger", "xsd:negativeInteger", "xsd:nonPositiveInteger",
           "xsd:unsignedInt", "xsd:unsignedLong"}
INTEGER = {t for t in NUMERIC if "nteger" in t or t in ("xsd:int", "xsd:long", "xsd:short", "xsd:unsignedInt", "xsd:unsignedLong")}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_DURATION = re.compile(r"^P(?=\d|T)")
MAX_EXAMPLES = 3
MAX_DISTINCT = 24


@dataclass
class PropStats:
    objects: int = 0  # objects of the class
    filled: int = 0  # objects with a value
    examples: list = field(default_factory=list)
    distinct: list | None = None  # distinct scalar values (None: more than MAX_DISTINCT)
    numbers: tuple[float, float] | None = None
    max_items: int = 0  # the most values one object has (lists)
    multi: int = 0  # objects with more than one value on a single-valued reading

    def as_json(self) -> dict:
        out: dict = {"objects": self.objects, "filled": self.filled, "examples": [_plain(v) for v in self.examples]}
        if self.distinct is not None:
            out["distinct"] = [_plain(v) for v in self.distinct]
        if self.numbers:
            out["range"] = list(self.numbers)
        if self.max_items:
            out["maxItems"] = self.max_items
        return out


def _plain(v: object) -> object:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


@dataclass
class PropInfo:
    cls: str  # the class it is read on (not necessarily the one that declares it)
    name: str
    range: str | None  # xsd type, class or enum id
    is_list: bool
    optional: bool
    doc: str
    kind: str  # boolean | integer | number | text | date | datetime | duration | enum | ref | unknown
    unit: str | None = None
    unit_source: str | None = None  # name | documentation
    unit_note: str | None = None  # conflicting hints
    enum_values: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        out: dict = {"range": self.range, "kind": self.kind, "list": self.is_list, "optional": self.optional}
        if self.doc:
            out["doc"] = self.doc
        if self.unit:
            out["unit"], out["unitSource"] = self.unit, self.unit_source
        if self.unit_note:
            out["unitNote"] = self.unit_note
        if self.enum_values:
            out["values"] = self.enum_values
        return out


def _kind(range_: str | None, enums: dict, classes: dict) -> str:
    if range_ is None:
        return "unknown"
    if range_ == "xsd:boolean":
        return "boolean"
    if range_ in INTEGER:
        return "integer"
    if range_ in NUMERIC:
        return "number"
    if range_ in ("xsd:string", "xsd:anyURI", "xsd:token", "xsd:normalizedString", "xsd:language"):
        return "text"
    if range_ == "xsd:date":
        return "date"
    if range_ in ("xsd:dateTime", "xsd:dateTimeStamp"):
        return "datetime"
    if range_ == "xsd:duration":
        return "duration"
    if range_ in enums:
        return "enum"
    if range_ in classes:
        return "ref"
    return "unknown"


def _units(name: str, doc: str) -> tuple[str | None, str | None, str | None]:
    by_name, by_doc = unit_from_name(name), unit_from_doc(doc)
    if by_name and by_doc and by_name != by_doc:
        if dimension(by_name) != dimension(by_doc):
            return None, None, f"the name suggests {by_name}, the documentation {by_doc}"
        return by_doc, "documentation", f"the name suggests {by_name}, the documentation says {by_doc}"
    if by_doc:
        return by_doc, "documentation", None
    if by_name:
        return by_name, "name", None
    return None, None, None


def infer_schema(objects: list[dict]) -> list[dict]:
    """TerminusDB schema documents as the instances show them (flat: no inheritance, no enums)."""
    ids = {o["@id"]: o["@type"] for o in objects}
    by_type: dict[str, list[dict]] = defaultdict(list)
    for o in objects:
        by_type[o["@type"]].append(o)
    docs: list[dict] = [{"@type": "@context", "@schema": "inferred:", "@base": "inferred:"}]
    unions: dict[frozenset[str], dict] = {}
    class_docs: dict[str, dict] = {}

    def union(members: frozenset[str], cls: str, key: str) -> str:
        """The abstract class of the objects a reference reaches when they are of several classes."""
        if members not in unions:
            name = "Union_" + "_".join(sorted(members))
            unions[members] = {"@type": "Class", "@id": name, "@abstract": [], "@documentation": {
                "@label": " or ".join(sorted(members)),
                "@comment": f"Inferred: the objects that {cls}.{key} refers to are of several classes."}}
        return unions[members]["@id"]

    for cls, objs in sorted(by_type.items()):
        doc: dict = {"@type": "Class", "@id": cls}
        keys = sorted({k for o in objs for k in o if not k.startswith("@")})
        for key in keys:
            present = [o[key] for o in objs if key in o and o[key] is not None]
            listed = any(isinstance(v, list) for v in present)
            scalars = [x for v in present for x in (v if isinstance(v, list) else [v])]
            refs = Counter(ids[x] for x in scalars if isinstance(x, str) and x in ids)
            if scalars and len(refs) and sum(refs.values()) == len(scalars):
                rng = refs.most_common(1)[0][0] if len(refs) == 1 else union(frozenset(refs), cls, key)
            elif scalars and all(isinstance(x, bool) for x in scalars):
                rng = "xsd:boolean"
            elif scalars and all(isinstance(x, (int, Decimal, float)) and not isinstance(x, bool) for x in scalars):
                rng = "xsd:integer" if all(isinstance(x, int) or (isinstance(x, Decimal) and x == x.to_integral_value()) for x in scalars) else "xsd:decimal"
            elif scalars and all(isinstance(x, str) and _DATE.match(x) for x in scalars):
                rng = "xsd:date"
            elif scalars and all(isinstance(x, str) and _DATETIME.match(x) for x in scalars):
                rng = "xsd:dateTime"
            elif scalars and all(isinstance(x, str) and _DURATION.match(x) for x in scalars):
                rng = "xsd:duration"
            elif scalars and all(isinstance(x, str) for x in scalars):
                rng = "xsd:string"
            else:
                continue  # nested objects or mixed values: not read
            if listed:
                doc[key] = {"@type": "Set", "@class": rng}
            elif len(present) < len(objs):
                doc[key] = {"@type": "Optional", "@class": rng}
            else:
                doc[key] = rng
        docs.append(doc)
        class_docs[cls] = doc
    for members, udoc in sorted(unions.items(), key=lambda kv: kv[1]["@id"]):
        for m in sorted(members):
            class_docs[m].setdefault("@inherits", []).append(udoc["@id"])
        # the properties every member records alike can be read through the union (a path may continue there)
        first = class_docs[min(members)]
        for key in sorted(k for k in first if not k.startswith("@")):
            if all(class_docs[m].get(key) == first[key] for m in members):
                udoc[key] = first[key]
        docs.append(udoc)
    return docs


class TwinProfile:
    def __init__(self, objects: list[dict], schema_documents: list[dict] | None = None):
        self.objects = objects
        self.inferred = schema_documents is None
        self.schema_documents = schema_documents if schema_documents is not None else infer_schema(objects)
        self.schema = Schema(self.schema_documents)
        self.by_id = {o["@id"]: o for o in objects}
        self.by_type: dict[str, list[dict]] = defaultdict(list)
        for o in objects:
            self.by_type[o["@type"]].append(o)
        self._props: dict[str, dict[str, PropInfo]] = {}
        self._stats: dict[tuple[str, tuple[str, ...]], PropStats] = {}
        self._referrers: dict[str, dict[str, list[str]]] | None = None

    # ── schema view ───────────────────────────────────────────────────────────────────────────────────────────────
    @property
    def namespace(self) -> str:
        return self.schema.namespace

    def concrete_classes(self) -> list[str]:
        """Classes that objects can have as `@type`: classes with instances, and non-abstract schema classes."""
        out = set(self.by_type)
        out |= {c for c, d in self.schema.classes.items() if "@abstract" not in d}
        return sorted(c for c in out if c in self.schema.classes)

    def doc(self, cls: str) -> tuple[str, str]:
        d = (self.schema.classes.get(cls) or {}).get("@documentation") or {}
        if isinstance(d, list):
            d = d[0] if d else {}
        return str(d.get("@label") or ""), str(d.get("@comment") or "")

    def props(self, cls: str) -> dict[str, PropInfo]:
        """The properties objects of `cls` have, own and inherited (nearest declaration wins)."""
        if cls in self._props:
            return self._props[cls]
        out: dict[str, PropInfo] = {}
        for anc in reversed(self.schema.ancestors(cls)):
            decl = self.schema.classes[anc]
            documentation = decl.get("@documentation") or {}
            if isinstance(documentation, list):
                documentation = documentation[0] if documentation else {}
            prop_docs = documentation.get("@properties") or {}
            for name, spec in decl.items():
                if name.startswith("@"):
                    continue
                rng, is_list = self.schema.target(spec)
                doc = prop_docs.get(name, "")
                doc = doc.get("@comment", "") if isinstance(doc, dict) else str(doc)
                kind = _kind(rng, self.schema.enums, self.schema.classes)
                unit, source, note = _units(name, doc) if kind in ("number", "integer") else (None, None, None)
                enum_values = [str(v) for v in self.schema.enums[rng].get("@value", [])] if kind == "enum" and rng else []
                out[name] = PropInfo(cls, name, rng, is_list, cardinality(spec) == OPTIONAL,
                                     doc, kind, unit, source, note, enum_values)
        self._props[cls] = out
        return out

    # ── instances ─────────────────────────────────────────────────────────────────────────────────────────────────
    def referrers(self, target_id: str, prop: str) -> list[str]:
        if self._referrers is None:
            index: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
            for o in self.objects:
                for key, value in o.items():
                    if key.startswith("@"):
                        continue
                    for v in value if isinstance(value, list) else [value]:
                        if isinstance(v, str) and v in self.by_id:
                            index[key][v].append(o["@id"])
            self._referrers = index
        return self._referrers.get(prop, {}).get(target_id, [])

    def read(self, obj: dict, path: list[str]) -> list:
        """The values at `path` from one object (references followed, `name[]` flattened, `^name` inverse). A list of
        the values found; an empty list when nothing is recorded. Several values on a single-valued step are kept, so
        the caller can see them (a relation that is not unique)."""
        current: list = [obj]
        for i, raw in enumerate(path):
            step, every = (raw[:-2], True) if raw.endswith("[]") else (raw, False)
            last = i == len(path) - 1
            nxt: list = []
            for item in current:
                if isinstance(item, str) and item in self.by_id:
                    item = self.by_id[item]
                if not isinstance(item, dict):
                    continue
                if step.startswith("^"):
                    prop, classes = inverse_step(step)
                    nxt += [self.by_id[r] for r in self.referrers(item["@id"], prop)
                            if classes is None or self.by_id[r].get("@type") in classes]
                    continue
                if step not in item or item[step] is None:
                    continue
                value = item[step]
                if isinstance(value, list):
                    nxt += value if (every or last) else [value]
                else:
                    nxt.append(value)
            current = nxt
        return current

    def stats(self, cls: str, path: list[str]) -> PropStats:
        key = (cls, tuple(path))
        if key in self._stats:
            return self._stats[key]
        st = PropStats(objects=len(self.by_type.get(cls, [])))
        distinct: list = []
        numbers: list[float] = []
        for obj in self.by_type.get(cls, []):
            values = self.read(obj, path)
            if not values:
                continue
            st.filled += 1
            st.max_items = max(st.max_items, len(values))
            if len(values) > 1:
                st.multi += 1
            for v in values:
                if isinstance(v, dict):
                    v = v.get("@id")
                if len(st.examples) < MAX_EXAMPLES and v not in st.examples:
                    st.examples.append(v)
                if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
                    numbers.append(float(v))
                if distinct is not None and isinstance(v, (str, bool, int, Decimal)) and v not in distinct:
                    distinct.append(v)
                    if len(distinct) > MAX_DISTINCT:
                        distinct = None  # type: ignore[assignment]
        st.distinct = sorted(distinct, key=str) if distinct is not None else None
        st.numbers = (min(numbers), max(numbers)) if numbers else None
        self._stats[key] = st
        return st

    # ── export ────────────────────────────────────────────────────────────────────────────────────────────────────
    def as_json(self) -> dict:
        """The compact profile stored with a proposal (enough to check a reviewer's edited path without the twin)."""
        classes = {}
        for cls in self.concrete_classes():
            label, comment = self.doc(cls)
            classes[cls] = {"label": label, "comment": comment, "instances": len(self.by_type.get(cls, [])),
                            "ancestors": self.schema.ancestors(cls)[1:],
                            "props": {n: {**p.as_json(), "filled": self.stats(cls, [n]).filled} for n, p in self.props(cls).items()}}
        return {"inferredSchema": self.inferred, "namespace": self.namespace, "objects": len(self.objects), "classes": classes}


def today() -> str:
    return datetime.date.today().isoformat()
