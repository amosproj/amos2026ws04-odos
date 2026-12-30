"""A twin on its way into another process (`isolated`)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from rdflib import Graph, URIRef

from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shared.twin_indexer import TwinGraph, recorded_empty


def as_payload(twin: Graph, *, prefixes: bool = True) -> dict[str, Any]:
    """`prefixes`: also the names the twin itself has for its namespaces, for a query that uses one without declaring it."""
    return {
        "triples": twin.serialize(format="nt"),
        "empty": sorted([str(s), str(p)] for s, p in recorded_empty(twin) if isinstance(s, URIRef)),
        "prefixes": sorted([str(prefix), str(uri)] for prefix, uri in twin.namespaces()) if prefixes else [],
    }


def from_payload(payload: dict[str, Any]) -> Graph:
    """The twin with exact numbers. The next job of the same run gets the same object, so nobody may change it."""
    return _read(payload["triples"], *(tuple((a, b) for a, b in payload[key]) for key in ("empty", "prefixes")))


@lru_cache(maxsize=2)
def _read(triples: str, empty: tuple[tuple[str, str], ...], prefixes: tuple[tuple[str, str], ...]) -> Graph:
    twin = TwinGraph()
    for prefix, uri in prefixes:
        twin.bind(prefix, uri, replace=True)
    twin.parse(data=triples, format="nt")
    twin.recorded_empty = {(URIRef(s), URIRef(p)) for s, p in empty}
    return with_exact_numbers(twin)
