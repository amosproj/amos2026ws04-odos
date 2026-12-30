"""Did a SHACL run without violations really check every target object?

SHACL reports violations only. A missing value, a value that cannot be compared (`"2.3 m"`) and a constraint that was never
evaluated all look like compliance. `check_completeness` looks for these cases after a run and names them, so that "no
violation" becomes a `pass` only when every target had the data the shape reads.

The check leans towards "undecided": it may leave an object open that a person would accept, but it does not decide
anything itself. It knows nothing about the meaning of the rule. A complete run of a wrong shape is still wrong, which is
why the shape itself has to be verified as well (`CachedShape.verified`).

* Core constraints: the shapes run again with `sh:minCount 1` on every property. An object that only fails there has no
  value. The alternatives of `sh:or` keep their meaning.
* SPARQL constraints: every property the query needs is looked up from the target object, and every `FILTER` is asked
  whether it ended in an error instead of true or false. rdflib drops such rows silently, and compares text with numbers
  although SPARQL calls that an error.

**A value that is not recorded is unknown, not "no".** A shape can hide that: `!BOUND(?v)`, `COALESCE(?v, false)` and
`FILTER NOT EXISTS { $this :p true }` all turn a missing value into an answer. Whoever writes the shape cannot be relied on to avoid
them, so here they are evaluated as an error if the reason is a missing value (`_Query._strict`). A missing *link* stays an answer: a
machine without an emergency stop has none. The two are told apart by the twin: only a property that leads to an object anywhere in it is a
link. A twin that links no emergency stop at all does not record them.
`missing_values` uses the same evaluation for reported violations.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MethodType
from typing import Any

import pyshacl
from pyshacl.helper.sparql_query_helper import SPARQLQueryHelper
from pyshacl.shapes_graph import ShapesGraph
from rdflib import BNode, Graph, Literal, RDF, URIRef, Variable
from rdflib.collection import Collection
from rdflib.paths import AlternativePath, SequencePath
from rdflib.plugins.sparql.evalutils import _eval
from rdflib.plugins.sparql.operators import EBV
from rdflib.plugins.sparql.parserutils import CompValue, Expr, value as _value
from rdflib.plugins.sparql.sparql import SPARQLError

from odos.validation.shacl.shape_safety import CONSTRAINT_TERMS, SH
from odos.validation.shacl.sparql_semantics import prepare_query
from odos.validation.shared.models import UndecidedReason

TIME_LIMIT_S = 10.0
_CONSTRAINTS = {SH[t] for t in CONSTRAINT_TERMS}
_THIS = Variable("this")
NOT_APPLICABLE = "the condition of the query holds for none of the matched objects"
NO_TARGET = "a shape matched no object of the twin"


@dataclass
class Completeness:
    """`undecided`: target object → why it was not decided. `not_evaluated`: why the run as a whole cannot count."""

    undecided: dict[str, tuple[UndecidedReason, str]] = field(default_factory=dict)
    not_evaluated: list[str] = field(default_factory=list)

    not_applicable: set[str] = field(default_factory=set)
    """The targets whose data does not match the condition of any query."""

    @property
    def complete(self) -> bool:
        return not self.undecided and not self.not_evaluated


def link_properties(graph: Graph) -> frozenset[Any]:
    """The properties by which a twin records other objects. Any other one records a value, or nothing at all in this twin."""
    return frozenset(predicate for _, predicate, obj in graph if not isinstance(obj, Literal))


def lacking_value(graph: Graph, node: Any, path: Any, links: frozenset[Any]) -> list[tuple[Any, Any]]:
    """(object, property) for every value that is missing at the end of the path. A missing link on the way is not one."""
    if isinstance(path, SequencePath):
        nodes = {node}
        for step in path.args[:-1]:
            nodes = {o for n in nodes for o in graph.objects(n, step)}
        return [found for n in nodes for found in lacking_value(graph, n, path.args[-1], links)]
    if isinstance(path, AlternativePath):
        if next(iter(graph.objects(node, path)), None) is not None:
            return []
        return [found for step in path.args for found in lacking_value(graph, node, step, links)]
    return [(node, path)] if isinstance(path, URIRef) and path not in links and (node, path, None) not in graph else []


class _OutOfTime(Exception):
    pass


class _Clock:
    def __init__(self, limit_s: float) -> None:
        self._end = time.thread_time() + limit_s  # processor time: other work of the machine must not leave a rule undecided

    def check(self) -> None:
        if time.thread_time() > self._end:
            raise _OutOfTime


def check_completeness(data_graph: Graph, shape_graph: Graph, *, links: frozenset[Any] | None = None,
                       time_limit_s: float = TIME_LIMIT_S) -> Completeness:
    """Call after `pyshacl.validate` ran; the shapes must have passed `refused_constructs`. `links`: the link properties
    of the whole twin if `data_graph` is only a small example of one."""
    result = Completeness()
    try:
        _check(data_graph, shape_graph, result, _Clock(time_limit_s), link_properties(data_graph) if links is None else links)
    except _OutOfTime:
        result.not_evaluated.append(f"the check for missing data took longer than {time_limit_s:.0f} s")
    except Exception as exc:  # whatever cannot be analysed has not been shown to be complete
        result.not_evaluated.append(f"the check for missing data failed ({type(exc).__name__}: {exc})")
    return result


def _check(data_graph: Graph, shape_graph: Graph, result: Completeness, clock: _Clock, links: frozenset[Any]) -> None:
    shapes = ShapesGraph(_copy(shape_graph)).shapes
    targets: set[Any] = set()
    applied: set[Any] = set()
    core = False
    for shape in shapes:
        shape.set_advanced(True)
        node = shape.node
        if shape.deactivated:
            result.not_evaluated.append("a shape is deactivated")
        if not any(p in _CONSTRAINTS for p in shape_graph.predicates(node, None)):
            result.not_evaluated.append("a shape states no constraint")
        declared = any(list(kind) for kind in shape.target()) or bool(shape.advanced_target())
        focus = shape.focus_nodes(data_graph) if declared else set()
        targets |= focus
        if declared and not focus:
            result.not_evaluated.append(NO_TARGET)
        if not declared and (None, None, node) not in shape_graph:
            result.not_evaluated.append("a shape has no target and was never used")
        for constraint in shape_graph.objects(node, SH.sparql):
            if not declared or shape.is_property_shape:
                result.not_evaluated.append("a nested SPARQL constraint cannot be checked for missing data")
                continue
            for select in shape_graph.objects(constraint, SH.select):
                helper = SPARQLQueryHelper(shape, constraint, str(select))
                helper.collect_prefixes()
                applied |= _Query(helper.apply_prefixes(str(select)), data_graph, clock, links).check(focus, result)
    if any(shape_graph.subjects(SH.path, None)):
        core = True
        _check_core(data_graph, shape_graph, targets, result)
    elif not any(shape_graph.subjects(SH.sparql, None)):
        core = True  # constraints on the object itself (sh:class, sh:nodeKind): nothing can be missing
    if not core:
        result.not_applicable = {str(node) for node in targets - applied}
        if not applied:
            result.not_evaluated.append(NOT_APPLICABLE)
    result.not_evaluated[:] = sorted(set(result.not_evaluated))


# ── SHACL Core ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _copy(graph: Graph) -> Graph:
    out = Graph()
    for prefix, uri in graph.namespaces():
        out.bind(prefix, uri)
    out += graph
    return out


def _property_shapes_within(graph: Graph, shape: Any) -> Iterator[Any]:
    """The property shapes that apply to the same object as `shape`, through nested logic."""
    if (shape, SH.path, None) in graph:
        yield shape
        return
    yield from graph.objects(shape, SH.property)
    for term in (SH["and"], SH["or"], SH.xone):
        for members in graph.objects(shape, term):
            for member in Collection(graph, members):
                yield from _property_shapes_within(graph, member)
    for term in (SH["not"], SH.node):
        for member in graph.objects(shape, term):
            yield from _property_shapes_within(graph, member)


def _check_core(data_graph: Graph, shape_graph: Graph, targets: set[Any], result: Completeness) -> None:
    strict = _copy(shape_graph)
    strict.remove((None, SH.sparql, None))

    def require_value(owner: Any, path: Any) -> None:
        extra = BNode()
        strict.add((owner, SH.property, extra))
        strict.add((extra, SH.path, path))
        strict.add((extra, SH.minCount, Literal(1)))

    # Under a negation a missing value makes the outcome true, so the value is required outside of it.
    for term in (SH["not"], SH.qualifiedValueShape):
        for owner, member in shape_graph.subject_objects(term):
            for prop in _property_shapes_within(shape_graph, member):
                require_value(owner, shape_graph.value(prop, SH.path))
    for owner, members in shape_graph.subject_objects(SH.xone):
        for member in Collection(shape_graph, members):
            for prop in _property_shapes_within(shape_graph, member):
                require_value(owner, shape_graph.value(prop, SH.path))
    # A comparison with another property needs that one as well.
    for term in (SH.equals, SH.disjoint, SH.lessThan, SH.lessThanOrEquals):
        for prop, other in shape_graph.subject_objects(term):
            for owner in shape_graph.subjects(SH.property, prop):
                require_value(owner, other)

    for prop in set(shape_graph.subjects(SH.path, None)):
        minimum = shape_graph.value(prop, SH.minCount)
        maximum = shape_graph.value(prop, SH.maxCount)
        if maximum is not None and int(str(maximum)) == 0:
            continue  # "must not be there": absence is what the shape asks for
        if minimum is None or int(str(minimum)) < 1:
            strict.remove((prop, SH.minCount, None))
            strict.add((prop, SH.minCount, Literal(1)))

    def failing(shapes: Graph) -> dict[Any, str]:
        _, report, text = pyshacl.validate(data_graph, shacl_graph=shapes, inference="none", advanced=True)
        if not isinstance(report, Graph):
            raise ValueError(text)
        found = report.subject_objects(SH.focusNode)
        return {focus: str(report.value(res, SH.resultPath) or "") for res, focus in found}

    core = _copy(shape_graph)
    core.remove((None, SH.sparql, None))
    missing = failing(strict)
    if not missing:
        return
    violated = failing(core)
    for node, path in missing.items():
        if node in violated:
            continue
        if node in targets:
            result.undecided[str(node)] = ("missing_value", _short(path) or "a property the shape reads")
        else:
            result.not_evaluated.append("an object linked to a target lacks a value the shape reads")


# ── SHACL-SPARQL ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _short(iri: Any) -> str:
    text = str(iri)
    return text.rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _only_excludes(node: CompValue) -> bool:
    """`NOT EXISTS`: it drops a result only for something that is present, so it never hides a missing value."""
    return node.name == "Builtin_NOTEXISTS" or (
        node.name == "UnaryNot" and getattr(node.expr, "name", None) == "Builtin_EXISTS")


def _children(node: CompValue) -> Iterator[tuple[str, Any]]:
    """rdflib keeps the translated pattern of `EXISTS` in an attribute that hides the untranslated dictionary entry."""
    for key, value in node.items():
        yield key, vars(node).get(key, value)


def _walk(node: Any) -> Iterator[CompValue]:
    """The algebra nodes of a query, without what stands in a `NOT EXISTS` (pySHACL refuses `MINUS`)."""
    if isinstance(node, CompValue):
        if _only_excludes(node):
            return
        yield node
        for _, value in _children(node):
            yield from _walk(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _walk(value)


class _Query:
    """One `sh:select` of a constraint, analysed per target object."""

    def __init__(self, text: str, data_graph: Graph, clock: _Clock, links: frozenset[Any]) -> None:
        self._text = text
        self._graph = data_graph
        self._clock = clock
        self._links = links
        self._only_values = False  # look for missing values only, not for missing links
        self.lacking: list[tuple[Any, Any]] = []
        self.unknown: set[str] = set()  # the missing values that made an expression end in an error
        self._error_seen = False
        self._namespaces = dict(data_graph.namespaces())
        self._algebra = self._prepare().algebra
        names = {n.name for n in _walk(self._algebra)}
        self._aggregates = "AggregateJoin" in names
        self._negated = {n.expr for n in _walk(self._algebra) if n.name == "UnaryNot" and isinstance(n.expr, Variable)}
        self._projected = {str(v) for v in self._algebra.get("PV") or []}

    def _prepare(self) -> Any:
        return prepare_query(self._text, self._namespaces)

    def check(self, focus: set[Any], result: Completeness) -> set[Any]:
        """Adds what stayed undecided. Returns the targets the query applied to."""
        if not self._projected & {"this", "value", "path", "failure"}:
            result.not_evaluated.append("a query returns none of $this, ?value and ?path, so pySHACL reports nothing")
        applied: set[Any] = set()
        for node in focus:
            self._clock.check()
            applies, missing = self._needs(self._algebra, {_THIS: {node}}, optional=False)
            if applies:
                applied.add(node)
            if applies and missing:
                result.undecided.setdefault(str(node), ("missing_value", ", ".join(sorted(missing))))
        optional = [t for join in _everything(self._algebra) if join.name == "LeftJoin" for n in _everything(join.p2) if n.name == "BGP"
                    for t in n.triples if t[0] == _THIS and not isinstance(t[1], Variable)]
        for node in self._filter_errors(focus):
            labels = sorted({_label(prop) for t in optional for _, prop in lacking_value(self._graph, node, t[1], self._links)})
            result.undecided.setdefault(str(node), ("missing_value", ", ".join(labels)) if labels else (
                "unusable_value", "a comparison of the query ended in an error"))
        return applied

    # -- values the query needs ----------------------------------------------------------------------------------------

    def _needs(self, node: Any, reach: Mapping[Any, set[Any]], *, optional: bool) -> tuple[bool, set[str]]:
        """(does the pattern apply to the target, the properties without a value on the way). Each branch of a UNION counts
        for itself; alternatives of one value should therefore be written as a property path."""
        required: list[Any] = []
        lenient: list[Any] = []
        unions: list[list[Any]] = []
        self._collect(node, optional, required, lenient, unions)
        reach = {k: set(v) for k, v in reach.items()}
        missing: set[str] = set()
        # constants first: an object of another kind is outside of the pattern, whatever else it lacks
        required.sort(key=lambda t: isinstance(t[2], Variable))
        pending, seeded = [(t, False) for t in required] + [(t, True) for t in lenient], False
        while pending:
            self._clock.check()
            left = []
            for triple, is_optional in pending:
                outcome = self._follow(triple, reach, missing, is_optional, seeded)
                if outcome == "outside":
                    return False, set()
                if outcome == "open":
                    left.append((triple, is_optional))
            if len(left) == len(pending):
                if seeded:
                    break
                seeded = True  # patterns that are not connected with the target start from the whole twin
            pending = left
        if not unions:
            return True, missing
        for branches in unions:
            results = [self._needs(branch, reach, optional=False) for branch in branches]
            if not any(applies for applies, _ in results):
                return False, set()
            for _, lacking in results:
                missing |= lacking
        return True, missing

    def _collect(self, node: Any, optional: bool, required: list, lenient: list, unions: list) -> None:
        if isinstance(node, (list, tuple)):
            for value in node:
                self._collect(value, optional, required, lenient, unions)
            return
        if not isinstance(node, CompValue) or _only_excludes(node):
            return
        if node.name == "BGP":
            (lenient if optional else required).extend(node.triples)
        elif node.name == "Union":
            unions.append([node.p1, node.p2])
        elif node.name == "Extend" and node.var in self._negated:
            self._collect(node.p, optional, required, lenient, unions)  # BIND(EXISTS {...} AS ?ok) FILTER(!?ok)
        elif node.name == "LeftJoin":
            self._collect(node.p1, optional, required, lenient, unions)
            # An unbound OPTIONAL value shows up as a filter error, except in an aggregate, which leaves it out silently.
            self._collect(node.p2, optional or not self._aggregates, required, lenient, unions)
        else:
            for _, value in _children(node):
                self._collect(value, optional, required, lenient, unions)

    def _follow(self, triple: Any, reach: dict, missing: set[str], optional: bool, seeded: bool) -> str:
        subject, predicate, obj = triple
        any_predicate = isinstance(predicate, Variable)
        path = None if any_predicate else predicate
        subjects: set[Any] | None = reach.get(subject) if isinstance(subject, (Variable, BNode)) else {subject}
        objects: set[Any] | None = reach.get(obj) if isinstance(obj, (Variable, BNode)) else {obj}
        if subjects is None and objects is None:
            if not seeded:
                return "open"
            subjects = set(self._graph.subjects(path, None))
            reach[subject] = subjects
        if subjects is None and isinstance(obj, Literal) and not seeded:
            return "open"  # from the value back, the objects without one would never be seen
        if subjects is None:
            found = {s for o in objects or () for s in self._graph.subjects(path, o)}
            reach[subject] = found
            if not found and not optional and not self._only_values:
                missing.add("a value for " + (_label(predicate)))
            return "done"
        values: set[Any] = set()
        matching = set()
        lacking = False
        for node in subjects:
            own = set(self._graph.objects(node, path))
            if not own:
                gaps = lacking_value(self._graph, node, path, self._links) if self._only_values and path is not None else []
                self.lacking += gaps
                lacking = lacking or bool(gaps) or not self._only_values
            elif objects is None or own & objects:
                matching.add(node)
                values |= own if objects is None else own & objects
        if lacking and not optional:
            missing.add(_label(predicate))
        if objects is None:
            reach[obj] = values
        elif not optional and not matching and not lacking and subjects:
            return "outside"
        elif not optional and isinstance(subject, (Variable, BNode)) and not lacking:
            reach[subject] = matching
        return "done"

    # -- "not recorded" is not "no" -------------------------------------------------------------------------------------

    def missing_values(self, node: Any, reach: Mapping[Any, set[Any]]) -> set[str]:
        """The values that are missing for the pattern `node`, given what is known; empty if it does not apply."""
        self._only_values, self.lacking = True, []
        try:
            applies, missing = self._needs(node, reach, optional=False)
        finally:
            self._only_values = False
        return missing if applies else set()

    def strict(self, algebra: Any) -> None:
        """Changes the prepared query: an expression that takes a missing value for an answer ends in an error instead."""
        nodes = list(_everything(algebra))
        patterns = [n for n in nodes if n.name == "BGP"]

        def unknown(pattern: Any, ctx: Any) -> bool:
            reach = {v: {ctx.get(v)} for v in _variables(pattern) if ctx.get(v) is not None}
            missing = self.missing_values(pattern, reach)
            self.unknown |= missing
            return bool(missing)

        def not_recorded(variable: Any, ctx: Any) -> bool:
            return ctx.get(variable) is None and any(
                unknown(p, ctx) for p in patterns if any(t[2] == variable for t in p.triples))

        for node in nodes:
            if not isinstance(node, Expr) or node._evalfn is None:
                continue
            if node.name == "Builtin_BOUND":
                _wrap(node, lambda expression, result, ctx: not result.value and not_recorded(dict.get(expression, "arg"), ctx))
            elif node.name == "Builtin_COALESCE":
                _wrap(node, lambda expression, _result, ctx: _is_default(expression, ctx) and any(
                    not_recorded(v, ctx) for v in _variables(dict.get(expression, "arg"))))
            elif node.name in ("Builtin_EXISTS", "Builtin_NOTEXISTS"):
                errors = _watch_filters(node)
                _wrap(node, lambda expression, result, ctx, errors=errors: (
                    result.value == (expression.name == "Builtin_NOTEXISTS")
                    and (bool(errors) or unknown(vars(expression)["graph"], ctx))), before=errors.clear)
            elif node.name == "RelationalExpression":
                _compare_strictly(node)

    # -- filters that ended in an error --------------------------------------------------------------------------------

    def _filter_errors(self, focus: set[Any]) -> set[Any]:
        """The targets for which a `FILTER` ended in an error while every other filter let the row through."""
        found: set[Any] = set()
        for index in range(len(list(_filters(self._algebra)))):
            query = self._prepare()
            self.strict(query.algebra)
            filters = list(_filters(query.algebra))
            chosen, excluding = filters[index]
            for other, inside in filters:
                if other is not chosen and all(any(e is x for x in excluding) for e in inside):
                    other["expr"] = self._outcome(other.expr, is_error=False)
            chosen["expr"] = self._outcome(chosen.expr, is_error=True)
            for node in excluding:  # look at the rows that NOT EXISTS would have used
                _include(node)
            for n in _walk(query.algebra):  # a LIMIT is meant per object
                for key, value in list(n.items()):
                    while isinstance(value, CompValue) and value.name == "Slice":
                        value = n[key] = value.p
            suspects = focus
            if "this" in self._projected and not self._aggregates and _binds_first(query.algebra, _THIS):
                rows = {row.get(_THIS) for row in self._graph.query(query).bindings}
                suspects = focus if None in rows else focus & rows
            for node in suspects - found:
                self._clock.check()
                self._error_seen = False  # an aggregate returns a row (COUNT = 0) even when nothing ended in an error
                if len(self._graph.query(query, initBindings={"this": node}).bindings) and self._error_seen:
                    found.add(node)
        return found

    def _outcome(self, expression: Any, *, is_error: bool) -> Expr:
        """`is_error`: did the expression end in an error? Otherwise: is it anything but false?"""
        clock = self._clock
        for node in _walk(expression):
            if node.name == "RelationalExpression" and isinstance(node, Expr):
                _compare_strictly(node)

        def evaluate(_self: Expr, ctx: Any) -> Literal:
            clock.check()
            try:
                holds = EBV(_eval(expression, ctx))
            except _OutOfTime:
                raise
            except Exception:
                self._error_seen |= is_error
                return Literal(True)
            return Literal(holds and not is_error)

        return Expr("Outcome", evaluate)


def _everything(node: Any) -> Iterator[CompValue]:
    """Every algebra node of a query, also within `NOT EXISTS`."""
    if isinstance(node, CompValue):
        yield node
        for _, value in _children(node):
            yield from _everything(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _everything(value)


def _binds_first(algebra: Any, variable: Any) -> bool:
    """Is the variable bound before every `OPTIONAL` that uses it? If not, `OPTIONAL { $this :p ?v }` returns only the objects with a
    value when the query runs for the whole twin, and an object without one has to be asked for by itself."""
    def always(node: Any) -> bool:
        if not isinstance(node, CompValue):
            return False
        if node.name == "BGP":
            return any(variable in triple for triple in node.triples)
        if node.name == "Union":
            return always(node.p1) and always(node.p2)
        return always(node.get("p")) or always(node.get("p1")) or (node.name == "Join" and always(node.get("p2")))

    return all(always(n.p1) for n in _everything(algebra) if n.name == "LeftJoin" and variable in _variables(n.p2))


def _variables(node: Any) -> set[Any]:
    if isinstance(node, (Variable, BNode)):
        return {node}
    if isinstance(node, CompValue):
        return {v for _, value in _children(node) for v in _variables(value)}
    return {v for value in node for v in _variables(value)} if isinstance(node, (list, tuple)) else set()


def _is_default(coalesce: Expr, ctx: Any) -> bool:
    """Is the result of `COALESCE` a constant that stands in for the values before it?"""
    for argument in dict.get(coalesce, "arg") or []:
        try:
            found = _value(ctx, argument)
        except SPARQLError:
            continue
        if not isinstance(found, SPARQLError):
            return not _variables(argument)
    return False


def _wrap(node: Expr, is_unknown: Any, before: Any = None) -> None:
    """The expression ends in an error if `is_unknown(expression, result, ctx)`."""
    evaluate = node._evalfn

    def strictly(expression: Expr, ctx: Any) -> Any:
        if before is not None:
            before()
        result = evaluate(ctx)  # type: ignore[misc]
        if is_unknown(expression, result, ctx):
            raise SPARQLError("a value is not recorded")
        return result

    node._evalfn = MethodType(strictly, node)


def _watch_filters(exists: Expr) -> list[bool]:
    """Filled when a `FILTER` of the pattern ends in an error, which would drop the row silently."""
    errors: list[bool] = []
    for inner in _everything(vars(exists)["graph"]):
        if inner.name != "Filter":
            continue

        def evaluate(_self: Expr, ctx: Any, expression: Any = inner.expr) -> Literal:
            try:
                return Literal(EBV(_eval(expression, ctx)))
            except _OutOfTime:
                raise
            except Exception:
                errors.append(True)
                return Literal(False)

        inner["expr"] = Expr("Watched", evaluate, watched=inner.expr)
    return errors


def _filters(node: Any, excluding: tuple[CompValue, ...] = ()) -> Iterator[tuple[CompValue, tuple[CompValue, ...]]]:
    """Every `FILTER` of a query (that of an `OPTIONAL` stands in its join) with every `NOT EXISTS` around it."""
    if isinstance(node, (list, tuple)):
        for value in node:
            yield from _filters(value, excluding)
    elif isinstance(node, CompValue):
        if node.name == "Filter" or (node.name == "LeftJoin" and isinstance(node.expr, Expr)):
            yield node, excluding
        inside = (*excluding, node) if _only_excludes(node) else excluding
        for _, value in _children(node):
            yield from _filters(value, inside)


def _include(node: CompValue) -> None:
    """Turns `NOT EXISTS` into `EXISTS`."""
    if node.name == "Builtin_NOTEXISTS":
        node.name = "Builtin_EXISTS"
    elif isinstance(node, Expr):  # !EXISTS
        node._evalfn = MethodType(lambda e, _ctx: e.expr, node)


def _kind(literal: Literal) -> str:
    if literal.value is None or literal.ill_typed:
        return f"unusable {literal.datatype}"
    if isinstance(literal.value, bool):
        return "boolean"
    return "number" if isinstance(literal.value, (int, float, Decimal)) else type(literal.value).__name__


def _compare_strictly(node: Expr) -> None:
    """SPARQL calls a comparison of text with a number an error; rdflib puts them in some order and answers true or false."""
    compare = node._evalfn
    if compare is None or node.op in ("IN", "NOT IN"):
        return

    def evaluate(expression: Expr, ctx: Any) -> Any:
        left, right = expression.expr, expression.other
        if isinstance(left, Literal) and isinstance(right, Literal) and _kind(left) != _kind(right):
            raise SPARQLError(f"cannot compare {left!r} with {right!r}")
        return compare(ctx)

    node._evalfn = MethodType(evaluate, node)


def _label(predicate: Any) -> str:
    if predicate == RDF.type:
        return "a class"
    if isinstance(predicate, URIRef):
        return _short(predicate)
    return "a property" if isinstance(predicate, Variable) else "a property path"
