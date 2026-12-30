"""What a generated SHACL shape may contain before anything in it is executed.

Shapes are written by a language model from document and twin text, so they are untrusted input. Two groups are refused:

* **Network access.** rdflib resolves `SERVICE` and `FROM` / `FROM NAMED` with HTTP requests from this server. Queries are
  checked in rdflib's own parse tree, the one that would be executed, so comments, letter case and unicode escapes make
  no difference. A query that cannot be parsed is refused too. As a second line rdflib is switched off for both in this
  process (see the end of this module): pySHACL adds text of the shape to a query (`sh:namespace`), unseen by this check.
* **Terms that are not evaluated here.** pySHACL ignores SHACL terms it does not know (a misspelled `sh:minInclusiv`,
  `sh:js` without its extension), which looks like compliance. Rules, functions and custom constraint components
  (`sh:rule`, ...) can change the data or carry further queries. Only the terms listed below are accepted.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import rdflib.plugins.sparql as rdflib_sparql
from pyparsing import ParseResults
from rdflib import Graph, Namespace, URIRef
from rdflib.plugins.sparql.parserutils import CompValue

from odos.validation.shacl.sparql_semantics import parse_query

SH = Namespace("http://www.w3.org/ns/shacl#")

TARGET_TERMS = frozenset({"targetClass", "targetNode", "targetSubjectsOf", "targetObjectsOf", "target"})
CONSTRAINT_TERMS = frozenset({
    "class", "datatype", "nodeKind", "minCount", "maxCount", "minExclusive", "minInclusive", "maxExclusive", "maxInclusive",
    "minLength", "maxLength", "pattern", "languageIn", "uniqueLang", "equals", "disjoint", "lessThan", "lessThanOrEquals",
    "not", "and", "or", "xone", "node", "property", "qualifiedValueShape", "closed", "hasValue", "in", "sparql"})
_OTHER_TERMS = frozenset({
    "path", "inversePath", "alternativePath", "zeroOrMorePath", "oneOrMorePath", "zeroOrOnePath", "flags",
    "qualifiedMinCount", "qualifiedMaxCount", "qualifiedValueShapesDisjoint", "ignoredProperties", "deactivated",
    "select", "prefixes", "declare", "prefix", "namespace",
    "name", "description", "message", "severity", "order", "group", "defaultValue"})
SUPPORTED_TERMS = TARGET_TERMS | CONSTRAINT_TERMS | _OTHER_TERMS


def _nodes(tree: Any) -> Iterator[Any]:
    """Every node of an rdflib SPARQL parse tree."""
    stack = [tree]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, CompValue):  # not Mapping: ParseResults claims to be one, but hides its unnamed content
            stack.extend(node.values())
        elif isinstance(node, (list, tuple, ParseResults)):
            stack.extend(node)


def _query_problem(query: str) -> str | None:
    try:
        tree = parse_query(query)
    except Exception as exc:
        return f"a SPARQL query cannot be parsed ({exc})"
    for node in _nodes(tree):
        name = getattr(node, "name", None)
        if name == "ServiceGraphPattern":
            return "a SPARQL query uses SERVICE, which would send a network request"
        if name == "DatasetClause":
            return "a SPARQL query uses FROM, which would load a graph over the network"
    return None


def refused_constructs(shape_graph: Graph) -> list[str]:
    """Why this shapes graph must not be executed; empty when it may be. Never executes or loads anything."""
    problems: set[str] = set()
    for _, predicate, value in shape_graph:
        if not isinstance(predicate, URIRef) or not predicate.startswith(str(SH)):
            continue
        term = predicate[len(str(SH)):]
        if term not in SUPPORTED_TERMS:
            problems.add(f"sh:{term} is not a supported SHACL term here and would not be checked")
        elif term == "select" and (problem := _query_problem(str(value))):
            problems.add(problem)
    return sorted(problems)


def _refuse_service(ctx: Any, part: Any) -> Any:
    if part.name == "ServiceGraphPattern":
        raise PermissionError("SPARQL SERVICE is disabled: ODOS sends no network request for a query")
    raise NotImplementedError  # rdflib's sign for "evaluate this part as usual"


# Process-wide and on purpose: no query of ODOS needs a remote endpoint or graph.
rdflib_sparql.CUSTOM_EVALS["odos-no-service"] = _refuse_service
rdflib_sparql.SPARQL_LOAD_GRAPHS = False
