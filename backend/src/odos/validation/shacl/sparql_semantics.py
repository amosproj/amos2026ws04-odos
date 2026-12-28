"""Where rdflib decides a SPARQL query differently from the standard or from what a reader expects. Imported by whatever runs shapes.

**Numbers as decimals.** A twin stores 2.4 m as `xsd:double`, a shape states the limit as `2.4`, which is an `xsd:decimal`. rdflib compares the two
exactly, and the double nearest to 2.4 is a little smaller than 2.4: a room of exactly the required height was reported as a
violation. Sums had the same problem (0.1 + 0.2 is more than 0.3). Both sides are therefore written as decimals before a
shape runs. Integers and texts stay as they are; infinite values and NaN too.

**The cast `xsd:date(...)`.** rdflib does not have it and treats the call as an error, which drops the row: a query that
compared two dates that way never reported anything. It is registered here for texts, dates and date-times.

**`&&` with an unknown side.** The standard says "unknown and false" is false. rdflib answers with an error if the unknown
side comes first, and the object disappears from the result. With the standard logic a query may compare an `OPTIONAL` value
directly: the result is unknown exactly when the missing value matters, and `completeness` then reports the object as open.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from rdflib import Graph, Literal, Namespace, XSD
from rdflib.plugins.sparql import parser as sparql_parser
from rdflib.plugins.sparql.operators import EBV, register_custom_function
from rdflib.plugins.sparql.sparql import SPARQLError
from rdflib.term import Node

SH = Namespace("http://www.w3.org/ns/shacl#")
_BINARY = {XSD.double, XSD.float}
_TYPE_IN_QUERY = re.compile(r"(\bxsd?:|" + re.escape(str(XSD)) + r")(?:double|float)\b")


def _exact(node: Node) -> Node:
    if isinstance(node, Literal) and node.datatype in _BINARY and isinstance(node.value, float) and math.isfinite(node.value):
        return Literal(Decimal(repr(node.value)))
    return node


def with_exact_numbers(graph: Graph) -> Graph:
    """The twin graph with decimals; the same object if it holds no binary number."""
    if not any(isinstance(o, Literal) and o.datatype in _BINARY for o in graph.objects(None, None)):
        return graph
    out = Graph()
    for prefix, uri in graph.namespaces():
        out.bind(prefix, uri)
    for s, p, o in graph:
        out.add((s, p, _exact(o)))
    return out


def shape_with_exact_numbers(shape_graph: Graph) -> Graph:
    """The shapes graph for a twin of `with_exact_numbers`: its limits, its `sh:datatype` and the types named in queries."""
    out = Graph()
    for prefix, uri in shape_graph.namespaces():
        out.bind(prefix, uri)
    for s, p, o in shape_graph:
        if p == SH.datatype and o in _BINARY:
            o = XSD.decimal
        elif p == SH.select and isinstance(o, Literal):
            o = Literal(_TYPE_IN_QUERY.sub(r"\1decimal", str(o)), datatype=o.datatype, lang=o.language)
        out.add((s, p, _exact(o)))
    return out


def _to_date(value: Any) -> Literal:
    if not isinstance(value, Literal):
        raise SPARQLError("only a literal can be a date")
    known = value.value
    if isinstance(known, datetime):
        return Literal(known.date())
    if isinstance(known, date):
        return value
    try:
        return Literal(date.fromisoformat(str(value).strip()[:10]))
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


# Process-wide and on purpose: both are what the standard says, or an addition to it.
register_custom_function(XSD.date, _to_date, override=True)  # type: ignore[arg-type]  # not raw: gets the value
sparql_parser.ConditionalAndExpression.setEvalFn(_and)
