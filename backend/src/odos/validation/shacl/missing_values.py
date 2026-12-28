"""Does a reported violation rest on a value that nobody recorded?

SHACL knows two answers. A shape with `!BOUND(?hold) || ?hold = false`, `FILTER NOT EXISTS { $this :hold true }` or `sh:minCount 1` reports an
object whose legal hold is simply not recorded, and the report looks the same as for one that has none. Here every reported
object is evaluated again with "not recorded" as unknown (`completeness`). If nothing is reported any more, the object is undecided.

* SPARQL: `BOUND`, `COALESCE`, `EXISTS` and comparisons end in an error where a value is missing or cannot be compared.
* Sums and other aggregates leave a missing value out silently. The violation has to remain with a very small and with a very large value in its place.
* Core: `sh:minCount` and `sh:hasValue` on a value property no longer demand that there is a value.

Only values count. A missing link to another object is an answer, and rules may demand that the object exists. Whatever cannot be analysed
stays a violation, and `Recheck.done` is false.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pyshacl
from pyshacl.helper.sparql_query_helper import SPARQLQueryHelper
from pyshacl.shapes_graph import ShapesGraph
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.paths import AlternativePath, Path, SequencePath

from odos.validation.shacl.completeness import (
    _THIS, TIME_LIMIT_S, _Clock, _copy, _label, _OutOfTime, _property_shapes_within, _Query, lacking_value, link_properties,
)
from odos.validation.shacl.shape_safety import SH

_EXTREMES = (Decimal(0), Decimal(10) ** 12)


@dataclass
class Recheck:
    """`undecided`: reported object → the missing values its violation rests on. `done`: every object was looked at."""

    undecided: dict[str, str] = field(default_factory=dict)
    done: bool = True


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
        for constraint in shape_graph.objects(shape.node, SH.sparql):
            for select in shape_graph.objects(constraint, SH.select):
                helper = SPARQLQueryHelper(shape, constraint, str(select))
                helper.collect_prefixes()
                queries.append((focus, _Violations(helper.apply_prefixes(str(select)), data_graph, clock, links)))
    for node in reported - core:
        missing = set(why.get(node, ()))
        for focus, query in queries:
            if node in focus:
                found = query.unknown_for(node)
                if found is None:
                    break
                missing |= found
        else:
            if missing:
                result.undecided[str(node)] = ", ".join(sorted(missing))


class _Violations(_Query):
    """One query of a shape, evaluated with "not recorded" as unknown."""

    def __init__(self, text: str, data_graph: Graph, clock: _Clock, links: frozenset[Any]) -> None:
        super().__init__(text, data_graph, clock, links)
        self._query = self._prepare()
        self.strict(self._query.algebra)
        self._filled: Graph | None = None

    def _reports(self, node: Any) -> bool:
        self._clock.check()
        return any(True for _ in self._graph.query(self._query, initBindings={"this": node}).bindings)

    def unknown_for(self, node: Any) -> set[str] | None:
        """None: the violation is certain. Otherwise the values it rests on; empty if this query never reported the object."""
        self.unknown = set()
        if not self._reports(node):
            return self.unknown or self._unusable(node)
        return self._incomplete_aggregate(node) if self._aggregates else None

    def _unusable(self, node: Any) -> set[str]:
        reported = any(True for _ in self._graph.query(self._prepare(), initBindings={"this": node}).bindings)
        return {"a value that cannot be compared"} if reported else set()

    def _incomplete_aggregate(self, node: Any) -> set[str] | None:
        labels = self.missing_values(self._algebra, {_THIS: {node}})
        gaps = [(subject, prop) for subject, prop in self.lacking if self._is_number(prop)]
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


def _core_recheck(data_graph: Graph, shape_graph: Graph, reported: set[Any], links: frozenset[Any]) -> tuple[set[Any], dict[Any, set[str]]]:
    """(objects with a certain violation of a core constraint, missing values of the other ones)."""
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
    certain = set(report.objects(None, SH.focusNode))
    why = {}
    for node in reported - certain:
        labels = {_label(prop) for path in optional for _, prop in lacking_value(data_graph, node, path, links)}
        if labels:
            why[node] = labels
    return certain, why


def _path(graph: Graph, node: Any) -> URIRef | Path | None:
    """A SHACL path of properties, sequences and alternatives as an rdflib path; None for any other."""
    if isinstance(node, URIRef) or node is None:
        return node
    alternatives = graph.value(node, SH.alternativePath)
    steps: list[Any] = [_path(graph, step) for step in Collection(graph, alternatives if alternatives is not None else node)]
    if not steps or None in steps:
        return None
    return AlternativePath(*steps) if alternatives is not None else SequencePath(*steps)
