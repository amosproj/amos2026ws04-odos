"""Reproduce the fictional stair-width SHACL comparison.

Uses the same JSON scenarios as the RUML runner, with an explicit
mapping into an RDF graph. This is a controlled comparison, not
the complete ODOS SHACL pipeline.
"""

import json
from decimal import Decimal
from pathlib import Path

from rdflib import Graph, Namespace, Literal
from rdflib.namespace import RDF, XSD, SH
from pyshacl import validate

HERE = Path(__file__).resolve().parent
EX = Namespace("https://example.org/")

# Read the threshold from the same Rule JSON used by RUML.
rules = json.loads(
    (HERE / "stair-width.rules.json").read_text(encoding="utf-8-sig")
)

rule = next(
    rule for rule in rules["rules"]
    if rule["id"] == "fictional-stair-width-min"
)

requirement = rule["require"]
assert requirement["op"] == ">="
assert requirement["args"][0] == {"fact": "stair.width"}
assert requirement["args"][1]["unit"] == "m"

minimum_width = Decimal(str(requirement["args"][1]["value"]))

SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:WidthShape a sh:NodeShape ;
    sh:targetClass ex:StairFlight ;
    sh:property [
        sh:path ex:flightWidthM ;
        sh:minCount 1 ;
        sh:minInclusive "__MIN_WIDTH__"^^xsd:decimal
    ] .
"""

shape_graph = Graph().parse(
    data=SHAPE.replace("__MIN_WIDTH__", str(minimum_width)),
    format="turtle",
)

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

    # Verify the actual constraint violation, not only conforms.
    reasons = {
        str(component)
        for component in results_graph.objects(
            None, SH.sourceConstraintComponent
        )
    }

    expected_reasons = {
        "fail_900mm": {str(SH.MinInclusiveConstraintComponent)},
        "pass_1100mm": set(),
        "missing_width": {str(SH.MinCountConstraintComponent)},
    }

    assert reasons == expected_reasons[name], (
        f"Unexpected SHACL violation reasons for {name}: {reasons}"
    )

# Without sh:minCount, sh:minInclusive alone does not require
# the width property to exist.
shape_without_min_count = Graph().parse(
    data=SHAPE.replace(
        "sh:minCount 1 ;",
        "",
    ).replace(
        "__MIN_WIDTH__",
        str(minimum_width),
    ),
    format="turtle",
)

missing_objects = json.loads(
    (HERE / "missing_width.json").read_text(encoding="utf-8-sig")
)
assert any(
    obj.get("@type") == "StairFlight"
    and "flight_width_m" not in obj
    for obj in missing_objects
)

missing_data = Graph()
missing_subject = EX["stair-flight-1"]
missing_data.add((missing_subject, RDF.type, EX.StairFlight))

conforms_without_min_count, missing_results, _ = validate(
    data_graph=missing_data,
    shacl_graph=shape_without_min_count,
    inference="none",
)

assert conforms_without_min_count is True
assert not list(
    missing_results.objects(None, SH.sourceConstraintComponent)
)

print("Missing width without minCount: SHACL PASS")

print("All 3 SHACL comparison checks passed.")