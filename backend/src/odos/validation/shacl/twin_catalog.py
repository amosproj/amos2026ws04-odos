"""What the shape generator is told about a digital twin: every class with its properties, not a few classes picked by word overlap.

The catalogue is one compact text per twin. For every class it lists the number of objects and, for every property, how many
objects have it, its data type, the range of numbers, the values of a short list of texts, or the classes it leads to. Classes
also name the properties that lead to them. It is derived from the triples alone and contains no vocabulary of any domain or
language, so finding the class a rule is about is left to the model, which sees all of them.

Twins that store properties as name/value nodes ("Protection class" -> "III") have two properties and all of their content in the
names, so for these the names are listed.

`fingerprint` covers what a shape depends on (classes, properties, data types, links, listed texts, order of magnitude of
numbers in steps of 100) and leaves out counts and single values: a corrected value seldom makes a cached shape stale, a new
class or metres turned into centimetres or millimetres always do.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from rdflib import BNode, Graph, Literal, RDF, URIRef

from odos.validation.shared.twin_indexer import _infer_entity_group_key

MAX_LISTED_TEXTS = 12
"""A text property with more different values is described by examples."""
MAX_LISTED_NAMES = 150
_MAX_TEXT = 60
_NAMING = re.compile(r"(name|label|title|key)$", re.IGNORECASE)
_PLAIN = re.compile(r"[A-Za-z_][\w.\-]*")


@dataclass
class _Property:
    subjects: int = 0
    datatypes: Counter[str] = field(default_factory=Counter)
    texts: Counter[str] = field(default_factory=Counter)
    numbers: list[float] = field(default_factory=list)
    links: Counter[str] = field(default_factory=Counter)
    most_per_subject: int = 0


@dataclass
class CatalogClass:
    """One class of the twin. `key` is the group key of the twin index, `text` its entry in the catalogue."""

    key: str
    label: str
    count: int
    text: str
    properties: list[str]
    signature: Any


@dataclass
class TwinCatalog:
    prefixes: dict[str, str]
    classes: list[CatalogClass]

    def text(self, keys: set[str] | None = None) -> str:
        """The catalogue, or the part of it for the classes `keys`."""
        chosen = [c.text for c in self.classes if keys is None or c.key in keys]
        head = "\n".join(f"@prefix {p}: <{ns}> ." for p, ns in sorted(self.prefixes.items()) if any(f"{p}:" in t for t in chosen))
        return head + "\n\n" + "\n\n".join(chosen)

    def overview(self) -> str:
        """The numbered classes with nothing but their property names, for a twin whose catalogue is too long."""
        return "\n".join(f"{n}. {c.label}: {', '.join(c.properties)}" for n, c in enumerate(self.classes, 1))

    @property
    def fingerprint(self) -> str:
        body = json.dumps([[c.key, c.signature] for c in sorted(self.classes, key=lambda c: c.key)], sort_keys=True, default=str)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


class _Names:
    """Prefixed names that are valid in Turtle and SPARQL, full IRIs for everything else."""

    def __init__(self, graph: Graph) -> None:
        self._namespaces = sorted(((str(ns), p) for p, ns in graph.namespaces() if p), key=lambda n: -len(n[0]))
        self.used: dict[str, str] = {}

    def __call__(self, iri: str) -> str:
        for ns, prefix in self._namespaces:
            if iri.startswith(ns) and _PLAIN.fullmatch(iri[len(ns):]) and not iri.endswith("."):
                self.used[prefix] = ns
                return f"{prefix}:{iri[len(ns):]}"
        return f"<{iri}>"


def _number(value: Literal) -> float | None:
    python = value.toPython()
    if isinstance(python, bool) or not isinstance(python, (int, float)) and type(python).__name__ != "Decimal":
        return None
    number = float(python)
    return number if math.isfinite(number) else None


def _short(text: str) -> str:
    text = " ".join(text.split())
    return json.dumps(text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "…", ensure_ascii=False)


def _describe(prop: _Property, count: int, names: _Names, labels: dict[str, str]) -> tuple[str, Any]:
    parts: list[str] = []
    signature: list[Any] = []
    if prop.links:
        targets = sorted(prop.links)
        parts.append("→ " + " | ".join(labels.get(t, t) for t in targets))
        signature.append(targets)
    for datatype in sorted(prop.datatypes):
        parts.append(datatype if datatype == "text" else names(datatype))
        signature.append(datatype)
    if prop.numbers:
        low, high = min(prop.numbers), max(prop.numbers)
        parts.append(f"{low:g}" if low == high else f"{low:g} … {high:g}")
        middle = median(abs(n) for n in prop.numbers)
        signature.append(math.floor(math.log10(middle) / 2) if middle else 0)
    if prop.texts:
        values = [v for v, _ in prop.texts.most_common()]
        if len(values) <= MAX_LISTED_TEXTS:
            parts.append("values " + " | ".join(_short(v) for v in sorted(values)))
            signature.append(sorted(values) if count >= 2 * len(values) else "texts")
        else:
            parts.append("e.g. " + " | ".join(_short(v) for v in values[:2]))
            signature.append("texts")
    if prop.most_per_subject > 1:
        parts.append(f"up to {prop.most_per_subject} per object")
    parts.append("all objects" if prop.subjects == count else f"{prop.subjects} of {count} objects")
    return "; ".join(parts), signature


def build_twin_catalog(graph: Graph) -> TwinCatalog:
    """Describe every class of the twin graph. One pass over the triples."""
    names = _Names(graph)
    groups: dict[Any, list[str]] = {}
    members: dict[str, list[Any]] = defaultdict(list)
    labels: dict[str, str] = {}
    for subject in sorted(set(graph.subjects(RDF.type, None)), key=str):
        if not isinstance(subject, (URIRef, BNode)):
            continue
        for key, label in _infer_entity_group_key(graph, subject):
            groups.setdefault(subject, []).append(key)
            members[key].append(subject)
            hint = re.fullmatch(r"(.*)#(Ifc\w+)", key)
            refined = hint is not None and (subject, RDF.type, URIRef(key)) not in graph
            labels[key] = f"{names(hint.group(1))} ({hint.group(2)})" if refined and hint else names(key)

    # Nodes without a class are described by the property that leads to them.
    frontier = list(groups)
    while frontier:
        found: list[Any] = []
        for subject in frontier:
            for predicate, value in graph.predicate_objects(subject):
                if predicate == RDF.type or value in groups or isinstance(value, Literal) or (value, None, None) not in graph:
                    continue
                key = f"nodes at {names(str(predicate))} (no class)"
                groups[value] = [key]
                labels[key] = key
                members[key].append(value)
                found.append(value)
        frontier = found

    properties: dict[str, dict[str, _Property]] = {key: defaultdict(_Property) for key in members}
    incoming: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    parents: dict[str, set[Any]] = defaultdict(set)
    for key, subjects in members.items():
        for subject in subjects:
            seen: Counter[str] = Counter()
            for predicate, value in graph.predicate_objects(subject):
                if predicate == RDF.type:
                    continue
                name = str(predicate)
                prop = properties[key][name]
                seen[name] += 1
                if isinstance(value, Literal):
                    number = _number(value)
                    prop.datatypes[str(value.datatype) if value.datatype else "text"] += 1
                    if number is not None:
                        prop.numbers.append(number)
                    elif not isinstance(value.toPython(), bool):
                        prop.texts[str(value)] += 1
                    continue
                for target in groups.get(value, []):
                    prop.links[target] += 1
                    incoming[target][(name, key)] += 1
                    parents[target].add(subject)
                if value not in groups:
                    prop.links["IRI" if isinstance(value, URIRef) else "node"] += 1
            for name, n in seen.items():
                properties[key][name].subjects += 1
                properties[key][name].most_per_subject = max(properties[key][name].most_per_subject, n)

    classes: list[CatalogClass] = []
    for key in sorted(members, key=lambda k: labels[k]):
        count = len(members[key])
        lines = [f"## {labels[key]} — {count} object{'s' if count != 1 else ''}"]
        signature: dict[str, Any] = {}
        for name, prop in sorted(properties[key].items()):
            line, signature[name] = _describe(prop, count, names, labels)
            lines.append(f"- {names(name)}: {line}")
        for source in sorted(incoming[key]):
            lines.append(f"- reached by {labels[source[1]]} {names(source[0])}")
        pairs = _name_value_pairs(graph, members[key], properties[key], len(parents[key]))
        if pairs:
            called, content, rows = pairs
            lines.append(f"- name/value nodes. {names(called)} → {names(content)}: " + "; ".join(f"{_short(n)} → {_short(v)}" for n, v in rows))
            signature["pairs"] = [n for n, _ in rows]
        classes.append(CatalogClass(key, labels[key], count, "\n".join(lines), [names(n) for n in sorted(properties[key])], signature))
    prefixes = {**names.used, "xsd": "http://www.w3.org/2001/XMLSchema#"}
    return TwinCatalog(prefixes, classes)


def _name_value_pairs(graph: Graph, nodes: list[Any], properties: dict[str, _Property], parents: int) -> tuple[str, str, list[tuple[str, str]]] | None:
    """(name property, value property, names with an example) if the nodes of a class are name/value pairs of other objects:
    two or three plain values each, one of them a text that tells the nodes of one object apart and returns with the next.
    With a single object both texts may qualify; then the property that is called a name is taken, else the shorter one."""
    plain = [n for n, p in properties.items() if not p.links and p.subjects >= 0.8 * len(nodes)]
    if parents == 0 or len(nodes) < 3 * parents or any(p.links for p in properties.values()) or not 2 <= len(plain) <= 3:
        return None
    ranked = sorted((n for n in plain if properties[n].texts and not properties[n].numbers), key=lambda n: (-len(properties[n].texts), n))
    for name in sorted(ranked, key=lambda n: (_NAMING.search(n) is None, _length(graph, nodes, n), n)):
        distinct = len(properties[name].texts)
        if distinct < 0.5 * len(nodes) / parents or (parents > 1 and distinct > 0.6 * len(nodes)):
            continue
        value = next(n for n in plain if n != name)
        rows: dict[str, str] = {}
        for node in nodes:
            label, content = graph.value(node, URIRef(name)), graph.value(node, URIRef(value))
            if label is not None and content is not None:
                rows.setdefault(str(label), str(content))
        return name, value, sorted(rows.items())[:MAX_LISTED_NAMES]
    return None


def _length(graph: Graph, nodes: list[Any], name: str) -> float:
    """The average length of the values: names tend to be shorter than what they name."""
    values = [len(str(v)) for node in nodes for v in graph.objects(node, URIRef(name))]
    return sum(values) / max(1, len(values))
