"""Does a reported violation rest on a value that nobody recorded?

SHACL knows two answers. A shape with `!BOUND(?hold) || ?hold = false`, `FILTER NOT EXISTS { $this :hold true }` or `sh:minCount 1` reports an
object whose legal hold is simply not recorded, and the report looks the same as for one that has none. Here every reported
object is evaluated again with "not recorded" as unknown (`completeness`). If nothing is reported any more, the object is undecided.

* SPARQL: `BOUND`, `COALESCE`, `EXISTS` and comparisons end in an error where a value is missing or cannot be compared.
* Sums and other aggregates leave a missing value out silently. The violation has to remain with a very small and with a very large value in its place.
* A query that only repeats the class of its objects (`SELECT $this WHERE { $this a :Pipe }`) reports all of them and has read nothing about
  any. Shapes contain such queries for a class without the property the rule needs, so its objects are undecided. It is a violation if the
  rule forbids such objects as such, which the shape then has to state (`FORBIDDEN_CLASS`).
* Core: `sh:minCount` and `sh:hasValue` on a value property no longer demand that there is a value.

Only values count. A missing link to another object is an answer, and rules may demand that the object exists. Whatever cannot be analysed
stays reported, but is not certain: `Recheck.done` is false, or the object is in `Recheck.inconclusive`. That is the case for a missing
value that is counted, compared with another property, or read below `sh:not`, `sh:xone`, `sh:qualifiedValueShape` or a linked object.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pyshacl
from pyshacl.helper.sparql_query_helper import SPARQLQueryHelper
from pyshacl.shapes_graph import ShapesGraph
from rdflib import BNode, Graph, Literal, RDF, URIRef
from rdflib.collection import Collection
from rdflib.paths import AlternativePath, Path, SequencePath

from odos.validation.shacl.completeness import (
    _THIS, TIME_LIMIT_S, _Clock, _copy, _everything, _label, _OutOfTime, _property_shapes_within, _Query, lacking_value, link_properties,
)
from odos.validation.shacl.shape_safety import SH
from odos.validation.shacl.sparql_semantics import prepare_query

_EXTREMES = (Decimal(0), Decimal(10) ** 12)
_MONOTONE = {"Aggregate_Sum", "Aggregate_Avg", "Aggregate_Min", "Aggregate_Max", "Aggregate_Sample"}
"""Aggregates for which the extremes show what any value would do. rdflib adds `SAMPLE` for the variables of `GROUP BY`."""
_ABOUT_VALUES = {SH[f"{name}ConstraintComponent"] for name in (
    "Class", "Datatype", "NodeKind", "In", "Pattern", "MinLength", "MaxLength", "LanguageIn", "UniqueLang", "MinInclusive", "MinExclusive",
    "MaxInclusive", "MaxExclusive", "MaxCount", "Closed", "Disjoint", "LessThan", "LessThanOrEquals")}
"""Constraints that only a recorded value can violate."""
FORBIDDEN_CLASS = URIRef("urn:odos:shacl:forbiddenClass")
"""Stated in the shapes graph for every class whose objects must not exist at all according to the rule."""
_COMPARED = (SH.equals, SH.disjoint, SH.lessThan, SH.lessThanOrEquals)


@dataclass
class Recheck:
    """`undecided`: reported object → the missing values its violation rests on. `inconclusive`: reported objects whose violation may
    rest on a missing value. `done`: every object was looked at."""

    undecided: dict[str, str] = field(default_factory=dict)
    inconclusive: set[str] = field(default_factory=set)
    done: bool = True

    def certain(self, iri: str) -> bool:
        """Was the violation of a reported object shown to stand without the missing values?"""
        return self.done and iri not in self.inconclusive and iri not in self.undecided


def recheck_violations(data_graph: Graph, shape_graph: Graph, reported: set[Any], *, links: frozenset[Any] | None = None,
                       time_limit_s: float = TIME_LIMIT_S) -> Recheck:
    """`reported`: the objects pySHACL reported. `links`: see `check_completeness`."""
    result = Recheck()
    try:
        _recheck(data_graph, shape_graph, reported, link_properties(data_graph) if links is None else links, result, _Clock(time_limit_s))
    except _OutOfTime:
        result.done = False
    except Exception:  # what cannot be analysed stays a violation
        result.done = False
    return result


def _recheck(data_graph: Graph, shape_graph: Graph, reported: set[Any], links: frozenset[Any], result: Recheck, clock: _Clock) -> None:
    shapes = [s for s in ShapesGraph(_copy(shape_graph)).shapes if (s.node, SH.sparql, None) in shape_graph]
    if any(s.is_property_shape or not (any(list(kind) for kind in s.target()) or s.advanced_target()) for s in shapes):
        result.done = False  # a nested query is evaluated for other objects than the reported one
        return
    core, why = _core_recheck(data_graph, shape_graph, reported, links)
    queries = []
    for shape in shapes:
        shape.set_advanced(True)
        focus = shape.focus_nodes(data_graph)
        by_class = _targets_classes_only(shape_graph, shape)
        for constraint in shape_graph.objects(shape.node, SH.sparql):
            for select in shape_graph.objects(constraint, SH.select):
                helper = SPARQLQueryHelper(shape, constraint, str(select))
                helper.collect_prefixes()
                text = helper.apply_prefixes(str(select))
                queries.append((focus, _Violations(text, data_graph, clock, links, reads_nothing=by_class and _nothing_read(text, shape_graph))))
    result.inconclusive = {str(node) for node, certain in core.items() if not certain}
    for node in {n for n in reported if not core.get(n)}:
        missing = set(why.get(node, ()))
        for focus, query in queries:
            if node in focus:
                found = query.unknown_for(node)
                if found is None:
                    if query.unclear:
                        result.inconclusive.add(str(node))
                        continue  # another query may report the object with certainty
                    result.inconclusive.discard(str(node))
                    break
                missing |= found
        else:
            if missing and str(node) not in result.inconclusive:
                result.undecided[str(node)] = ", ".join(sorted(missing))


class _Violations(_Query):
    """One query of a shape, evaluated with "not recorded" as unknown."""

    def __init__(self, text: str, data_graph: Graph, clock: _Clock, links: frozenset[Any], *, reads_nothing: bool = False) -> None:
        super().__init__(text, data_graph, clock, links)
        self._reads_nothing = reads_nothing
        self._query = self._prepare()
        self.strict(self._query.algebra)
        self._filled: Graph | None = None
        self.unclear = False  # the last violation may rest on a missing value that no test value can stand for
        self._counts = any(n.name not in _MONOTONE for n in _everything(self._query.algebra) if n.name.startswith("Aggregate_"))

    def _reports(self, node: Any) -> bool:
        self._clock.check()
        return any(True for _ in self._graph.query(self._query, initBindings={"this": node}).bindings)

    def unknown_for(self, node: Any) -> set[str] | None:
        """None: the violation is certain. Otherwise the values it rests on; empty if this query never reported the object."""
        self.unknown = set()
        self.unclear = False
        if not self._reports(node):
            return self.unknown or self._unusable(node)
        if self._reads_nothing:
            return {"every value the rule needs"}
        return self._incomplete_aggregate(node) if self._aggregates else None

    def _unusable(self, node: Any) -> set[str]:
        reported = any(True for _ in self._graph.query(self._prepare(), initBindings={"this": node}).bindings)
        return {"a value that cannot be compared"} if reported else set()

    def _incomplete_aggregate(self, node: Any) -> set[str] | None:
        labels = self.missing_values(self._algebra, {_THIS: {node}})
        gaps = [(subject, prop) for subject, prop in self.lacking if self._is_number(prop)]
        self.unclear = bool(self.lacking) and (self._counts or len(gaps) < len(self.lacking))
        if not gaps:
            return None
        whole = self._graph
        if self._filled is None:
            self._filled = _copy(whole)
        self._graph = self._filled
        try:
            for extreme in _EXTREMES:
                for subject, prop in gaps:
                    self._filled.set((subject, prop, Literal(extreme)))
                if not self._reports(node):
                    return labels
        finally:
            for subject, prop in gaps:
                self._filled.remove((subject, prop, None))
            self._graph = whole
        return None

    def _is_number(self, prop: Any) -> bool:
        known = next((o for o in self._graph.objects(None, prop) if isinstance(o, Literal)), None)
        return known is None or (isinstance(known.value, (int, float, Decimal)) and not isinstance(known.value, bool))


def _classes_only(query: str) -> set[Any] | None:
    """The classes of `$this` that the query names, if it asks for nothing else. With a filter or another variable
    it may ask whether some other object exists."""
    nodes = list(_everything(prepare_query(query.replace("$", "?")).algebra))
    triples = [t for n in nodes if n.name == "BGP" for t in n.triples]
    if any(n.name == "Filter" or "EXISTS" in n.name for n in nodes):
        return None
    return {o for _, _, o in triples} if all(s == _THIS and p == RDF.type and isinstance(o, URIRef) for s, p, o in triples) else None


def _nothing_read(query: str, shapes: Graph) -> bool:
    """Does the query report objects only because they exist, although the shape does not state that the rule forbids them?"""
    classes = _classes_only(query)
    return classes is not None and (not classes or not classes <= set(shapes.objects(None, FORBIDDEN_CLASS)))


def classes_without_a_check(shape_graph: Graph) -> set[str]:
    """The classes whose objects a shape reports without reading anything about them."""
    found: set[str] = set()
    for shape in ShapesGraph(_copy(shape_graph)).shapes:
        if (shape.node, SH.sparql, None) not in shape_graph or not _targets_classes_only(shape_graph, shape):
            continue
        for constraint in shape_graph.objects(shape.node, SH.sparql):
            for select in shape_graph.objects(constraint, SH.select):
                helper = SPARQLQueryHelper(shape, constraint, str(select))
                helper.collect_prefixes()
                if _nothing_read(text := helper.apply_prefixes(str(select)), shape_graph):
                    found |= {str(c) for c in _classes_only(text) or shape_graph.objects(shape.node, SH.targetClass)}
    return found


def _targets_classes_only(shapes: Graph, shape: Any) -> bool:
    """False if the target selects its objects by a value: then the target may be the check itself."""
    if any((shape.node, SH[term], None) in shapes for term in ("targetNode", "targetSubjectsOf", "targetObjectsOf")):
        return False
    for target in shapes.objects(shape.node, SH.target):
        for select in shapes.objects(target, SH.select):
            helper = SPARQLQueryHelper(shape, target, str(select))
            helper.collect_prefixes()
            if _classes_only(helper.apply_prefixes(str(select))) is None:
                return False
    return True


def _core_recheck(data_graph: Graph, shape_graph: Graph, reported: set[Any], links: frozenset[Any]) -> tuple[dict[Any, bool], dict[Any, set[str]]]:
    """(object with a violation of a core constraint → is one of them certain, missing values of the other objects)."""
    relaxed = _copy(shape_graph)
    relaxed.remove((None, SH.sparql, None))
    optional: list[Any] = []
    for shape in {s for s in shape_graph.subjects() if (None, None, s) not in shape_graph}:
        for prop in _property_shapes_within(shape_graph, shape):
            path = _path(shape_graph, shape_graph.value(prop, SH.path))
            last = path.args[-1] if isinstance(path, SequencePath) else path
            ends = set(last.args) if isinstance(last, AlternativePath) else {last}
            if path is None or ends & links:
                continue
            optional.append(path)
            relaxed.remove((prop, SH.minCount, None))
            for value in list(relaxed.objects(prop, SH.hasValue)):
                relaxed.remove((prop, SH.hasValue, value))
                members = BNode()
                Collection(relaxed, members, [value])
                relaxed.add((prop, SH["in"], members))
    _, report, text = pyshacl.validate(data_graph, shacl_graph=relaxed, inference="none", advanced=True)
    if not isinstance(report, Graph):
        raise ValueError(text)
    certain: dict[Any, bool] = {}
    for found in report.subjects(RDF.type, SH.ValidationResult):
        node, source = report.value(found, SH.focusNode), report.value(found, SH.sourceShape)
        about_values = report.value(found, SH.sourceConstraintComponent) in _ABOUT_VALUES
        certain[node] = certain.get(node, False) or about_values or not _rests_on_gap(data_graph, relaxed, source, {node}, links)
    why = {}
    for node in reported - set(certain):
        labels = {_label(prop) for path in optional for _, prop in lacking_value(data_graph, node, path, links)}
        if labels:
            why[node] = labels
    return certain, why


def _rests_on_gap(data_graph: Graph, shapes: Graph, shape: Any, nodes: set[Any], links: frozenset[Any], *, inside: bool = False,
                  strict: bool = False) -> bool:
    """May a violation of the shape rest on a missing value, although the demands for values were left out? `inside`: not the shape
    that reported it, but one it uses. `strict`: below a negation or a count, where leaving out a demand does not help."""
    def lacks(path: Any) -> bool:
        return any(lacking_value(data_graph, n, path, links) for n in nodes)

    path = shapes.value(shape, SH.path)
    values = nodes
    if path is not None:
        steps = _path(shapes, path)
        if steps is None:
            return (path, SH.inversePath, None) not in shapes  # an inverse path reads links
        demanded = strict or any((shape, term, None) in shapes for term in (SH.minCount, SH.hasValue, SH.qualifiedValueShape))
        if (demanded and lacks(steps)) or any(lacks(other) for term in _COMPARED for other in shapes.objects(shape, term)):
            return True
        values = {o for n in nodes for o in data_graph.objects(n, steps) if not isinstance(o, Literal)}

    def members(*terms: Any) -> list[Any]:
        return [m for term in terms for listed in shapes.objects(shape, term) for m in Collection(shapes, listed)]

    same = [*shapes.objects(shape, SH.node), *members(SH["and"], SH["or"])]
    if inside:  # a violation of its own `sh:property` is a result of its own
        same += shapes.objects(shape, SH.property)
    negated = [*shapes.objects(shape, SH["not"]), *shapes.objects(shape, SH.qualifiedValueShape), *members(SH.xone)]
    return any(_rests_on_gap(data_graph, shapes, m, values, links, inside=True, strict=strict) for m in same) or any(
        _rests_on_gap(data_graph, shapes, m, values, links, inside=True, strict=True) for m in negated)


def _path(graph: Graph, node: Any) -> URIRef | Path | None:
    """A SHACL path of properties, sequences and alternatives as an rdflib path; None for any other."""
    if isinstance(node, URIRef) or node is None:
        return node
    alternatives = graph.value(node, SH.alternativePath)
    steps: list[Any] = [_path(graph, step) for step in Collection(graph, alternatives if alternatives is not None else node)]
    if not steps or None in steps:
        return None
    return AlternativePath(*steps) if alternatives is not None else SequencePath(*steps)
