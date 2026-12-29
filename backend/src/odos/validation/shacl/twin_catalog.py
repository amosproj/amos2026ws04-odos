"""What the shape generator is told about a digital twin: every class with its properties, not a few classes picked by word overlap.

The catalogue is one compact text per twin. For every class it lists the number of objects and, for every property, how many
objects have it, its data type, the range of numbers, the values of a short list of texts, or the classes it leads to. Classes
also name the properties that lead to them. It is derived from the triples alone and contains no vocabulary of any domain or
language, so finding the class a rule is about is left to the model, which sees all of them.

Twins that store properties as name/value nodes ("Protection class" -> "III") have two properties and all of their content in the
names, so for these the names are listed.

`fingerprint` tells whether a shape written for one state of the twin fits another one. It covers

* classes, properties, data types and links,
* everything that can state a unit, without knowing any unit: what surrounds the number in a text ("2.4 m"), short texts ("m") and IRIs
  outside of the twin (`unit:M`). These are kept for each way that leads to a node and for each name of a name/value node, because "m" may still
  occur elsewhere when the height changes to "mm"; and what the twin states about a property itself,
* the order of magnitude of numbers in steps of 100, for a unit that is stated nowhere.

It leaves out counts, numbers and long texts, so a corrected number seldom makes a cached shape stale. A changed short text does:
it cannot be told apart from a unit, and a shape that is written once too often is better than one with the wrong unit.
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

from rdflib import BNode, Graph, Literal, RDF, URIRef, XSD

from odos.validation.shared.twin_indexer import _infer_entity_group_key

MAX_LISTED_TEXTS = 12
"""A text property with more different values is described by examples."""
MAX_LISTED_NAMES = 150
_MAX_TEXT = 60
_MAX_CODE = 30
"""A longer text is a description, not a unit or a code."""
_NUMBER = re.compile(r"(?<![^\W_])\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?")
_STARTS_WITH_NUMBER = re.compile(r"[^\w\s]{0,2}\s*\d")
_NAMING = re.compile(r"(name|label|title|key)$", re.IGNORECASE)
_PLAIN = re.compile(r"[A-Za-z_][\w.\-]*")


@dataclass
class _Property:
    subjects: int = 0
    datatypes: Counter[str] = field(default_factory=Counter)
    texts: Counter[str] = field(default_factory=Counter)
    numbers: list[float] = field(default_factory=list)
    links: Counter[str] = field(default_factory=Counter)
    iris: Counter[str] = field(default_factory=Counter)
    codes: set[str] = field(default_factory=set)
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
    terms: set[str] = field(default_factory=set)
    """Every class and property of the twin."""
    names: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    """The names that are in use, by class and name property of name/value nodes."""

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


def _code(text: str) -> str:
    """A text without its numbers if it starts with one ("2.4 m" → "# m", "2025-03-01" → "#-#-#"), else the text."""
    return _NUMBER.sub("#", text) if _STARTS_WITH_NUMBER.match(text) else text


def _stated_units(texts: set[str], iris: set[str]) -> list[Any]:
    """What may state a unit among the values of one property (see the module text)."""
    codes = {_code(t) for t in texts}
    measures, others = {c for c in codes if "#" in c and c not in texts}, codes & texts
    short = sorted(others) if len(others) <= MAX_LISTED_TEXTS and all(len(t) <= _MAX_CODE for t in others) else "texts"
    return [sorted(measures) if len(measures) <= MAX_LISTED_NAMES else "measures", short,
            sorted(iris) if len(iris) <= MAX_LISTED_TEXTS else "IRIs"]


def _magnitude(numbers: list[float]) -> int | None:
    middle = median(abs(n) for n in numbers) if numbers else 0
    return math.floor(math.log10(middle) / 2) if middle else None


def _describe(prop: _Property, count: int, names: _Names, labels: dict[str, str]) -> tuple[str, Any]:
    parts: list[str] = []
    signature: list[Any] = []
    if prop.links:
        targets = sorted(prop.links)
        parts.append("→ " + " | ".join(labels.get(t, t) for t in targets))
        signature.append(targets)
        if prop.iris and len(prop.iris) <= MAX_LISTED_TEXTS:
            parts.append("values " + " | ".join(names(i) for i in sorted(prop.iris)))
    for datatype in sorted(prop.datatypes):
        parts.append(datatype if datatype == "text" else names(datatype))
        signature.append(datatype)
    if prop.numbers:
        low, high = min(prop.numbers), max(prop.numbers)
        parts.append(f"{low:g}" if low == high else f"{low:g} … {high:g}")
        signature.append(_magnitude(prop.numbers))
    if prop.texts:
        values = sorted(prop.texts, key=lambda v: (-prop.texts[v], v))  # the same for every run
        if len(values) <= MAX_LISTED_TEXTS:
            parts.append("values " + " | ".join(_short(v) for v in sorted(values)))
        else:
            parts.append("e.g. " + " | ".join(_short(v) for v in values[:2]))
        signature.append("texts")
    signature.append(_stated_units(prop.codes, set(prop.iris)))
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
                        if not str(subject).endswith(str(value)):  # an identifier is part of the name of the object
                            prop.codes.add(str(value))
                    continue
                for target in groups.get(value, []):
                    prop.links[target] += 1
                    incoming[target][(name, key)] += 1
                    parents[target].add(subject)
                if value not in groups:
                    prop.links["IRI" if isinstance(value, URIRef) else "node"] += 1
                    if isinstance(value, URIRef):
                        prop.iris[str(value)] += 1
            for name, n in seen.items():
                properties[key][name].subjects += 1
                properties[key][name].most_per_subject = max(properties[key][name].most_per_subject, n)

    reached = _by_way(graph, members, groups)
    classes: list[CatalogClass] = []
    in_use: dict[tuple[str, str], set[str]] = {}
    for key in sorted(members, key=lambda k: labels[k]):
        count = len(members[key])
        lines = [f"## {labels[key]} — {count} object{'s' if count != 1 else ''}"]
        signature: dict[str, Any] = {}
        for name, prop in sorted(properties[key].items()):
            line, signature[name] = _describe(prop, count, names, labels)
            stated = _statements(graph, name)
            if stated:
                line += "; stated about it: " + ", ".join(f"{names(p)} {names(v) if is_iri else _short(v)}" for p, v, is_iri in stated[:4])
                signature[f"about {name}"] = stated
            lines.append(f"- {names(name)}: {line}")
        signature["by way"] = reached.get(key, [])
        for source in sorted(incoming[key]):
            lines.append(f"- reached by {labels[source[1]]} {names(source[0])}")
        pairs = _name_value_pairs(graph, members[key], properties[key], len(parents[key]))
        if pairs:
            called, content, rows, stated_units = pairs
            lines.append(f"- name/value nodes. {names(called)} → {names(content)}: " + "; ".join(
                f"{_short(n)} → {_short(v)}" + "".join(f" ({names(p)} {_short(x)})" for p, x in more) for n, v, more in rows))
            signature["pairs"] = stated_units
            in_use[key, called] = set(stated_units)
        classes.append(CatalogClass(key, labels[key], count, "\n".join(lines), [names(n) for n in sorted(properties[key])], signature))
    prefixes = {**names.used, "xsd": "http://www.w3.org/2001/XMLSchema#"}
    terms = {str(t) for t in (RDF.type, *graph.predicates(unique=True), *graph.objects(None, RDF.type, unique=True))}
    return TwinCatalog(prefixes, classes, terms, in_use)


def _statements(graph: Graph, predicate: str) -> list[tuple[str, str, bool]]:
    """What the twin says about a property itself, e.g. its unit: (property, value, is it an IRI). An object of the twin that
    has the same name as a property is described with its class."""
    if (None, None, URIRef(predicate)) in graph:
        return []
    return sorted((str(p), str(v), isinstance(v, URIRef)) for p, v in graph.predicate_objects(URIRef(predicate))
                  if p != RDF.type and not isinstance(v, BNode))


def _values(graph: Graph, node: Any) -> dict[str, tuple[set[str], set[str], list[float]]]:
    """The texts, the IRIs outside of the twin and the numbers of a node, by property."""
    found: dict[str, tuple[set[str], set[str], list[float]]] = {}
    for predicate, value in graph.predicate_objects(node):
        if predicate == RDF.type:
            continue
        texts, iris, numbers = found.setdefault(str(predicate), (set(), set(), []))
        if isinstance(value, Literal):
            number = _number(value)
            if number is not None:
                numbers.append(number)
            elif not isinstance(value.toPython(), bool) and not str(node).endswith(str(value)):
                texts.add(str(value))
        elif isinstance(value, URIRef) and (value, None, None) not in graph:
            iris.add(str(value))
    return found


def _merged(graph: Graph, nodes: Any) -> dict[str, list[Any]]:
    """What may state a unit in a set of nodes, by property."""
    merged: dict[str, tuple[set[str], set[str], list[float]]] = {}
    for node in nodes:
        for name, (texts, iris, numbers) in _values(graph, node).items():
            into = merged.setdefault(name, (set(), set(), []))
            into[0].update(texts)
            into[1].update(iris)
            into[2].extend(numbers)
    return {name: [*_stated_units(texts, iris), _magnitude(numbers)] for name, (texts, iris, numbers) in sorted(merged.items())}


def _by_way(graph: Graph, members: dict[str, list[Any]], groups: dict[Any, list[str]]) -> dict[str, list[Any]]:
    """For the nodes of a class that several ways lead to, the units on each way (class and property that lead there)."""
    ways: dict[str, dict[tuple[str, str], set[Any]]] = defaultdict(lambda: defaultdict(set))
    for source, subjects in members.items():
        for subject in subjects:
            for predicate, value in graph.predicate_objects(subject):
                if predicate != RDF.type:
                    for target in groups.get(value, []):
                        ways[target][(source, str(predicate))].add(value)
    return {target: [[way, _merged(graph, nodes)] for way, nodes in sorted(found.items())]
            for target, found in ways.items() if len(found) > 1}


def _name_value_pairs(graph: Graph, nodes: list[Any], properties: dict[str, _Property], parents: int,
                      ) -> tuple[str, str, list[tuple[str, str, list[tuple[str, str]]]], dict[str, Any]] | None:
    """(name property, value property, names with an example, units by name) if the nodes of a class are name/value pairs of other
    objects: a few plain values each, one of them a text that tells the nodes of one object apart and returns with the next.
    With a single object both texts may qualify; then the property that is called a name is taken, else the shorter one.
    Properties besides name and value (a unit) need not be there on every node."""
    if parents == 0 or len(nodes) < 3 * parents or not 2 <= len(properties) <= 6 or any(set(p.links) - {"IRI"} for p in properties.values()):
        return None
    full = [n for n, p in properties.items() if p.subjects >= 0.8 * len(nodes)]
    ranked = sorted((n for n in full if properties[n].texts and not properties[n].numbers and not properties[n].links),
                    key=lambda n: (-len(properties[n].texts), n))
    for name in sorted(ranked, key=lambda n: (_NAMING.search(n) is None, _length(graph, nodes, n), n)):
        distinct = len(properties[name].texts)
        if distinct < 0.5 * len(nodes) / parents or (parents > 1 and distinct > 0.6 * len(nodes)):
            continue
        others = [n for n in full if n != name]
        if not others:
            return None
        value = max(others, key=lambda n: (len(properties[n].texts) + len(set(properties[n].numbers)), n))
        if any(properties[n].numbers or str(XSD.boolean) in properties[n].datatypes for n in properties if n not in (name, value)):
            return None  # more than one value: an object with properties of its own
        called: dict[str, list[Any]] = defaultdict(list)
        for node in nodes:
            label = graph.value(node, URIRef(name))
            if label is not None:
                called[str(label)].append(node)
        rows: list[tuple[str, str, list[tuple[str, str]]]] = []
        for label, own in sorted(called.items()):
            first = next((n for n in own if graph.value(n, URIRef(value)) is not None), None)
            if first is not None:
                more = [(p, str(v)) for p in sorted(properties) if p not in (name, value) and (v := graph.value(first, URIRef(p))) is not None]
                rows.append((label, str(graph.value(first, URIRef(value))), more))
        units = {}
        for label, own in called.items():
            merged = _merged(graph, own)
            merged.pop(name, None)
            if value in merged:
                merged[value][1] = "texts"  # a plain text is the value here ("yes"), not a unit
            units[label] = merged
        return name, value, rows[:MAX_LISTED_NAMES], units
    return None


def _length(graph: Graph, nodes: list[Any], name: str) -> float:
    """The average length of the values: names tend to be shorter than what they name."""
    values = [len(str(v)) for node in nodes for v in graph.objects(node, URIRef(name))]
    return sum(values) / max(1, len(values))
