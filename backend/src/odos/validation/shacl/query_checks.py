"""Mistakes in the SPARQL of a shape that can be found without the rule and without data.

A `FILTER` sees only what its own group binds. In

    $this ex:drop ?drop . { FILTER(?drop <= 12) ... } UNION { FILTER(?drop > 12) ... }

both filters end in an error, no object is ever reported, and nothing in the result shows why. The model that wrote the query
does not find such a mistake from "no violation" either, so it is named here. The same holds for a query that names only some of the
classes that the shape targets: objects of the others are never reported.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, Variable
from rdflib.paths import Path
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue

from odos.validation.shacl.completeness import _children, _everything
from odos.validation.shacl.twin_catalog import TwinCatalog

SH = Namespace("http://www.w3.org/ns/shacl#")
_THIS = Variable("this")
_EXISTS = {"Builtin_EXISTS", "Builtin_NOTEXISTS"}


def _bound(node: Any) -> set[Any]:
    """The variables that a pattern can bind."""
    if not isinstance(node, CompValue):
        return set()
    if node.name == "BGP":
        return {term for triple in node.triples for term in triple if isinstance(term, Variable)}
    if node.name == "Project":
        return set(node.PV)
    if node.name == "AggregateJoin":
        return {aggregate.res for aggregate in node.A}
    if node.name == "values":
        return {variable for row in node.res for variable in row}
    found = {node.var} if node.name == "Extend" else {node.term} if node.name == "Graph" else set()
    for key in ("p", "p1") if node.name == "Minus" else ("p", "p1", "p2"):
        found |= _bound(node.get(key))
    return found


def _used(expr: Any) -> Iterator[Variable]:
    """The variables an expression reads: not those it only asks for (`BOUND`, `COALESCE`) and not those of an `EXISTS`."""
    if isinstance(expr, Variable):
        yield expr
    elif isinstance(expr, CompValue):
        if expr.name in _EXISTS or expr.name in ("Builtin_BOUND", "Builtin_COALESCE"):
            return
        for _, value in _children(expr):
            yield from _used(value)
    elif isinstance(expr, (list, tuple)):
        for value in expr:
            yield from _used(value)


def _unbound(node: Any, outer: set[Any]) -> Iterator[Variable]:
    """Variables that an expression reads although its group cannot bind them. `outer`: what an `EXISTS` gets from outside."""
    if isinstance(node, (list, tuple)):
        for value in node:
            yield from _unbound(value, outer)
        return
    if not isinstance(node, CompValue):
        return
    here = outer
    if node.name in ("Filter", "Extend", "LeftJoin"):
        here = outer | _bound(node.p if node.name != "LeftJoin" else node.p1) | (_bound(node.p2) if node.name == "LeftJoin" else set())
        yield from (v for v in _used(node.expr) if v not in here)
    for key, value in _children(node):
        yield from _unbound(value, here if key == "expr" else outer)


def _types_of_this(node: Any) -> Iterator[URIRef]:
    """The classes that a pattern asks `$this` to have, in any of its branches."""
    if isinstance(node, CompValue):
        if node.name == "BGP":
            yield from (o for s, p, o in node.triples if s == _THIS and p == RDF.type and isinstance(o, URIRef))
        for key in ("p", "p1") if node.name in ("Minus", "LeftJoin") else ("p", "p1", "p2"):
            yield from _types_of_this(node.get(key))


def _admits(node: Any, cls: URIRef) -> bool:
    """Can the pattern match an object that has this class only? What it asks for beside the class does not count."""
    if not isinstance(node, CompValue):
        return True
    if node.name == "BGP":
        return all(o == cls for s, p, o in node.triples if s == _THIS and p == RDF.type and isinstance(o, URIRef))
    if node.name == "Union":
        return _admits(node.p1, cls) or _admits(node.p2, cls)
    return all(_admits(node.get(key), cls) for key in (("p", "p1") if node.name in ("Minus", "LeftJoin") else ("p", "p1", "p2")))


def _targeted(shape_graph: Graph, shape: Any, prefixes: dict[str, Any]) -> set[URIRef]:
    found = {o for o in shape_graph.objects(shape, SH.targetClass) if isinstance(o, URIRef)}
    for target in shape_graph.objects(shape, SH.target):
        for select in shape_graph.objects(target, SH.select):
            try:
                found |= set(_types_of_this(prepareQuery(str(select).replace("$", "?"), initNs=prefixes).algebra))
            except Exception:  # reported by the checks that run the query
                continue
    return found


def _classes_left_out(shape_graph: Graph, prefixes: dict[str, Any]) -> list[str]:
    """Targeted classes whose objects a query can never report because it repeats the classes and forgets some. A class that is no
    target itself, a general one that the objects have in addition, says nothing."""
    problems = []
    for shape, constraint in shape_graph.subject_objects(SH.sparql):
        targeted = _targeted(shape_graph, shape, prefixes)
        for select in shape_graph.objects(constraint, SH.select):
            try:
                algebra = prepareQuery(str(select).replace("$", "?"), initNs=prefixes).algebra
            except Exception:
                continue
            named = set(_types_of_this(algebra))
            left_out = sorted(c for c in targeted if not _admits(algebra, c)) if named <= targeted else []
            if left_out:
                problems.append(
                    f"SPARQL: the shape targets {', '.join(f'<{c}>' for c in left_out)}, but the query asks $this for another class, so these objects are "
                    "never reported. The target alone decides which objects are checked: leave the class of $this out of the query.")
    return problems


def query_mistakes(shape_graph: Graph) -> list[str]:
    """What is wrong in the queries of a shapes graph, in words that say how to repair it."""
    problems: list[str] = []
    prefixes = {p: ns for p, ns in shape_graph.namespaces() if p}
    for select in shape_graph.objects(None, SH.select):
        try:
            algebra = prepareQuery(str(select).replace("$", "?"), initNs=prefixes).algebra
        except Exception:
            continue  # reported by the checks that run the query
        names = sorted({f"?{v}" for v in _unbound(algebra, {_THIS})})
        if names:
            problems.append(
                f"SPARQL: {', '.join(names)} is read in a FILTER or BIND, but the group in curly brackets around it does not bind it, so "
                "the comparison always fails and no object is ever reported. Values bound outside of the brackets are not visible "
                "inside: repeat the triple patterns in every branch of a UNION, or use one FILTER with || instead of the UNION.")
    return problems + _classes_left_out(shape_graph, prefixes)


def _properties(path: Any) -> Iterator[URIRef]:
    if isinstance(path, URIRef):
        yield path
    elif isinstance(path, Path):
        for part in (*getattr(path, "args", ()), getattr(path, "arg", None), getattr(path, "path", None)):
            yield from _properties(part)


def shape_properties(shape_graph: Graph) -> set[Any]:
    """Every property that the paths and queries of a shapes graph read."""
    found: set[Any] = {o for term in (SH.equals, SH.disjoint, SH.lessThan, SH.lessThanOrEquals) for o in shape_graph.objects(None, term)}
    pending = list(shape_graph.objects(None, SH.path))
    while pending:
        node = pending.pop()
        found |= {node} if isinstance(node, URIRef) and node != RDF.nil else set()
        pending += [] if isinstance(node, URIRef) else list(shape_graph.objects(node, None))
    prefixes: dict[str, Any] = {p: ns for p, ns in shape_graph.namespaces() if p}
    prefixes |= {str(p): str(shape_graph.value(node, SH.namespace)) for node, p in shape_graph.subject_objects(SH.prefix)}
    for select in shape_graph.objects(None, SH.select):
        algebra = prepareQuery(str(select).replace("$", "?"), initNs=prefixes).algebra
        found |= {p for node in _everything(algebra) if node.name == "BGP" for t in node.triples for p in _properties(t[1])}
    return found


def unknown_terms(shape_graph: Graph, catalog: TwinCatalog) -> list[str]:
    """Classes, properties and names of name/value nodes that a shape asks for although the twin does not have them. Such a
    question has no answer in the twin, so it cannot be left to the run."""
    used: set[Any] = {o for term in (SH.targetClass, SH["class"], SH.targetSubjectsOf, SH.targetObjectsOf, SH.path, SH.equals, SH.disjoint,
                                     SH.lessThan, SH.lessThanOrEquals) for o in shape_graph.objects(None, term) if isinstance(o, URIRef)}
    names: set[tuple[str, str]] = set()
    naming = {prop for _, prop in catalog.names}
    prefixes = {p: ns for p, ns in shape_graph.namespaces() if p}
    for select in shape_graph.objects(None, SH.select):
        try:
            algebra = prepareQuery(str(select), initNs=prefixes).algebra
        except Exception:  # reported by the gate
            continue
        for _, predicate, value in (t for node in _everything(algebra) if node.name == "BGP" for t in node.triples):
            used |= set(_properties(predicate))
            if predicate == RDF.type and isinstance(value, URIRef):
                used.add(value)
            if str(predicate) in naming and isinstance(value, Literal):
                names.add((str(predicate), str(value)))
    own = (str(RDF), str(RDFS))
    problems = [f"The twin has no class or property <{t}>." for t in sorted(used) if str(t) not in catalog.terms and not str(t).startswith(own)]
    known = {(prop, name) for (_, prop), found in catalog.names.items() for name in found}
    problems += [f"No node of the twin has the name \"{name}\" (<{prop}>)." for prop, name in sorted(names - known)]
    hint = "Use only what the catalogue shows. What the twin does not record belongs into `conditions` with null, or makes the rule not checkable."
    return [f"{p} {hint}" for p in problems]
