"""Where rdflib decides a SPARQL query differently from the standard or from what a reader expects. Imported by whatever runs shapes.

**Exact numbers.** A twin stores 2.4 m as `xsd:double`, a shape states the limit as `2.4`, which is an `xsd:decimal`. rdflib compares the two
exactly, and the double nearest to 2.4 is a little smaller than 2.4: a room of exactly the required height was reported as a
violation. Sums had the same problem (0.1 + 0.2 is more than 0.3). `with_exact_numbers` therefore lets rdflib calculate with
the decimal number that a double or float is written as. The literals keep their text and their datatype, so `sh:datatype`, `datatype()`,
`sh:in` and everything else that looks at the datatype work as before, and the text of a query is never touched.

**The cast `xsd:date(...)`.** rdflib does not have it and treats the call as an error, which drops the row: a query that
compared two dates that way never reported anything. It is registered here for dates, date-times and texts that are
completely one of the two. Anything else is an error, as the standard says, and leaves the object undecided. rdflib also shortens
typed literals when it loads them (`"2025-03-01+99:99"^^xsd:date` becomes 2025-03-01), so these are read strictly here as well.

**`&&` with an unknown side.** The standard says "unknown and false" is false. rdflib answers with an error if the unknown
side comes first, and the object disappears from the result. With the standard logic a query may compare an `OPTIONAL` value
directly: the result is unknown exactly when the missing value matters, and `completeness` then reports the object as open.
"""

from __future__ import annotations

import math
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from datetime import date, datetime
from decimal import Decimal
from types import MethodType, SimpleNamespace
from typing import Any

from pyshacl.constraints.core.value_constraints import DatatypeConstraintComponent
from rdflib import Graph, Literal, XSD, term
from rdflib.plugins.sparql import operators, parser as sparql_parser
from rdflib.plugins.sparql.algebra import translateQuery
from rdflib.plugins.sparql.evaluate import evalQuery
from rdflib.plugins.sparql.operators import EBV, register_custom_function
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.plugins.sparql.processor import SPARQLProcessor
from rdflib.plugins.sparql.sparql import Query, SPARQLError

from odos.validation.shared.twin_indexer import TwinGraph, recorded_empty

_BINARY = {XSD.double, XSD.float}
_ZONE = r"(Z|[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00))"
_DATE = re.compile(rf"(\d{{4}}-\d{{2}}-\d{{2}})(T\d{{2}}:\d{{2}}:\d{{2}}(?:\.\d+)?)?{_ZONE}?", re.ASCII)


def _is_inexact(node: Any) -> bool:
    return isinstance(node, Literal) and node.datatype in _BINARY and isinstance(node.value, float) and math.isfinite(node.value)


def _exact(node: Any) -> Any:
    """The same literal (text, datatype) with a decimal as its Python value."""
    if not _is_inexact(node):
        return node
    exact = Literal(str(node), datatype=node.datatype, normalize=False)
    exact._value = Decimal(repr(node.value))
    return exact


def with_exact_numbers(graph: Graph) -> Graph:
    """The graph (of a twin or of shapes) with exact numbers; the same object if there is nothing to do. The value is lost
    when the graph is written and read again."""
    if not any(_is_inexact(o) for o in graph.objects(None, None)):
        return graph
    out = TwinGraph()
    out.recorded_empty = recorded_empty(graph)
    for prefix, uri in graph.namespaces():
        out.bind(prefix, uri)
    for s, p, o in graph:
        out.add((s, p, _exact(o)))
    return out


def _relation(left: Any, op: str, right: Any, ctx: Any) -> Literal:
    pair: Any = SimpleNamespace(expr=left, other=right, op=op)
    return operators.RelationalExpression(pair, ctx)


def _compare(expr: Any, ctx: Any) -> Any:
    """A comparison with exact numbers also for constants and results of a calculation. `IN` compares values like `=`."""
    left, right = expr.expr, expr.other
    if right is None:  # a single operand, not a comparison
        return left
    if expr.op not in ("IN", "NOT IN"):
        return _relation(_exact(left), expr.op, _exact(right), ctx)
    unknown: Exception | None = None
    for value in right if isinstance(right, list) else []:
        try:
            if _relation(_exact(left), "=", _exact(value), ctx).value:
                return Literal(expr.op == "IN")
        except SPARQLError as exc:
            unknown = exc
    if unknown is not None:
        raise unknown
    return Literal(expr.op != "IN")


def _cast_number(expr: Any, ctx: Any) -> Any:
    """`xsd:double(...)`, `xsd:float(...)`, `xsd:decimal(...)`: exact, and a decimal also from a double written with an exponent."""
    given = expr.expr
    if expr.iri == XSD.decimal and len(given) == 1 and isinstance(given[0], Literal) and given[0].datatype in _BINARY:
        value = _exact(given[0]).value
        if isinstance(value, Decimal):
            return Literal(value)
    return _exact(operators.default_cast(expr, ctx))


def _read_date(text: str) -> date:
    """The value of an `xsd:date` literal; `ValueError` unless all of the text is a date."""
    match = _DATE.fullmatch(text.strip())
    if match is None or match[2]:
        raise ValueError(f"{text} is not an xsd:date")
    return date.fromisoformat(match[1])


def _read_date_time(text: str) -> datetime:
    """The value of an `xsd:dateTime` literal; `ValueError` unless all of the text is a date with a time."""
    match = _DATE.fullmatch(text.strip())
    if match is None or not match[2]:
        raise ValueError(f"{text} is not an xsd:dateTime")
    return datetime.fromisoformat(text.strip())


def _to_date(value: Any) -> Literal:
    if not isinstance(value, Literal) or value.language or value.datatype not in (None, XSD.string, XSD.date, XSD.dateTime):
        raise SPARQLError(f"{value!r} cannot be a date")
    match = _DATE.fullmatch(str(value).strip())
    if match is None or value.ill_typed:
        raise SPARQLError(f"{value} is not a date")
    day, time, zone = match.groups()
    try:  # the pattern allows a 13th month and a 25th hour
        if time:
            datetime.fromisoformat(day + time[:9] + (zone or "").replace("Z", "+00:00"))
        return Literal(date.fromisoformat(day))
    except ValueError as exc:
        raise SPARQLError(f"{value} is not a date") from exc


def _and(expr: Any, ctx: Any) -> Any:
    if expr.other is None:  # a single operand, not an "and"
        return expr.expr
    unknown: SPARQLError | None = None
    for operand in [expr.expr, *expr.other]:
        try:
            if not EBV(operand):
                return Literal(False)
        except SPARQLError as exc:
            unknown = exc
    if unknown is not None:
        raise unknown
    return Literal(True)


# ── parsing a query once ─────────────────────────────────────────────────────────────────────────────────────────────
# Parsing takes rdflib ten to a hundred times as long as running a query on a twin, and the same text is needed again for every object.

_parser_lock = threading.Lock()  # the grammar of rdflib is one object for all threads and changes while it is used for the first time


def parse_query(text: str) -> Any:
    """The parse tree of a query, as rdflib's `parseQuery` returns it."""
    with _parser_lock:
        return sparql_parser.parseQuery(text)


@lru_cache(maxsize=256)
def _parsed(text: str, base: str | None, namespaces: tuple[tuple[str, str], ...]) -> Query:
    return translateQuery(parse_query(text), base, dict(namespaces))


def _names(namespaces: Any) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(prefix), str(uri)) for prefix, uri in (namespaces or {}).items()))


def prepare_query(text: str, namespaces: Any = None) -> Query:
    """rdflib's `prepareQuery` with a copy of its own for the caller, who may change it."""
    known = _parsed(text, None, _names(namespaces))
    return Query(known.prologue, _copied(known.algebra, {}))


def _copied(value: Any, done: dict[int, Any]) -> Any:
    """A copy of the nodes of a query. A node that stands in two places is one node in the copy as well. Terms are never changed, so they stay."""
    if isinstance(value, CompValue):
        if id(value) not in done:
            new = done[id(value)] = CompValue.__new__(type(value))
            for key, held in vars(value).items():  # an expression holds the function that evaluates it, bound to itself
                own = isinstance(held, MethodType) and held.__self__ is value
                vars(new)[key] = MethodType(held.__func__, new) if own else _copied(held, done)
            for key in value:
                OrderedDict.__setitem__(new, key, _copied(OrderedDict.__getitem__(value, key), done))
        return done[id(value)]
    if isinstance(value, dict):
        return {key: _copied(held, done) for key, held in value.items()}
    if type(value) in (list, tuple, set):
        return type(value)(_copied(held, done) for held in value)
    return value


def _query(processor: SPARQLProcessor, query: Any, initBindings: Any = None, initNs: Any = None, base: Any = None, DEBUG: bool = False) -> Any:
    if isinstance(query, str):
        query = _parsed(query, base, _names(initNs))
    return evalQuery(processor.graph, query, initBindings, base)


def reuse_parsed_queries() -> None:
    """From now on, pySHACL too has a query parsed only once: it hands rdflib the text again for every object. Only for a process with a single
    thread (`isolated`), because a parsed query holds state while it is evaluated."""
    SPARQLProcessor.query = _query  # type: ignore[method-assign,assignment]


def _actual_datatype(component: Any, literal: Any, datatype: Any) -> bool:
    return (datatype in _BINARY and isinstance(literal.value, Decimal)) or _assert_datatype(component, literal, datatype)


# Process-wide and on purpose: all of it is what the standard says, or an addition to it.
for _datatype in (XSD.double, XSD.float, XSD.decimal):
    register_custom_function(_datatype, _cast_number, override=True, raw=True)
term._toPythonMapping[XSD.date] = _read_date  # rdflib's `bind` would also change how Python dates are written
term._toPythonMapping[XSD.dateTime] = _read_date_time
register_custom_function(XSD.date, _to_date, override=True)  # type: ignore[arg-type]  # not raw: gets the value
sparql_parser.ConditionalAndExpression.setEvalFn(_and)
operators.ConditionalAndExpression = _and  # type: ignore[assignment]  # joins several FILTERs of one group
sparql_parser.RelationalExpression.setEvalFn(_compare)
# pySHACL asks for a Python float where `sh:datatype xsd:float` is stated; the datatype itself is compared before.
_assert_datatype = DatatypeConstraintComponent._assert_actual_datatype
DatatypeConstraintComponent._assert_actual_datatype = _actual_datatype  # type: ignore[method-assign]
