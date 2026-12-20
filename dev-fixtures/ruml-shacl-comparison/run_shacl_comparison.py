"""Reproduce the fictional stair-width SHACL comparison.

Uses the same JSON scenarios as the RUML runner, with an explicit
mapping into an RDF graph. This is a controlled comparison, not
the complete ODOS SHACL pipeline.
"""

import json
from decimal import Decimal
from pathlib import Path

from rdflib import Graph, Namespace, Literal
from rdflib.namespace import RDF, XSD
from pyshacl import validate

HERE = Path(__file__).resolve().parent
EX = Namespace("https://example.org/")

SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:WidthShape a sh:NodeShape ;
    sh:targetClass ex:StairFlight ;
    sh:property [
        sh:path ex:flightWidthM ;
        sh:minCount 1 ;
        sh:minInclusive "1.00"^^xsd:decimal
    ] .
"""

shape_graph = Graph().parse(data=SHAPE, format="turtle")

scenarios = [
    ("fail_900mm", False),
    ("pass_1100mm", True),
    ("missing_width", False),
]

for name, expected_conforms in scenarios:
    objects = json.loads(
        (HERE / f"{name}.json").read_text(encoding="utf-8-sig")
    )

    stair = next(
        item for item in objects
        if item.get("@type") == "StairFlight"
    )

    data = Graph()
    subject = EX["stair-flight-1"]
    data.add((subject, RDF.type, EX.StairFlight))

    width = stair.get("flight_width_m")
    if width is not None:
        data.add((
            subject,
            EX.flightWidthM,
            Literal(Decimal(str(width)), datatype=XSD.decimal),
        ))

    conforms, results_graph, _ = validate(
        data_graph=data,
        shacl_graph=shape_graph,
        inference="none",
    )

    status = "PASS" if conforms else "FAIL"
    print(f"{name}: SHACL {status}")

    assert conforms == expected_conforms, (
        f"Unexpected SHACL result: {name}"
    )

print("All 3 SHACL comparison checks passed.")
