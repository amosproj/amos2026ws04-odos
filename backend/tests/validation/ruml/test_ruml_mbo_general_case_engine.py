"""MBO setback general-case technical regression with the real RUML CLI.

The expectations come from the existing MBO Digital Twin prototype.
This is not a legally approved rule or an automatic mapping benchmark.
It excludes statutory overrides and other legal exceptions.
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from odos.validation.ruml.binding import parse_binding
from odos.validation.ruml.pipeline import run_ruml_validation


FIXTURES = (
    Path(__file__).resolve().parents[4]
    / "dev-fixtures"
    / "digital-twin-examples"
)

RULE_ID = "mbo-technical-setback-general-case"

RULESET = {
    "schemaVersion": "3.0",
    "document": {
        "id": "mbo-setback-general-case-technical-test",
        "language": "de",
    },
    "entities": {
        "wall": {"label": "Exterior wall"},
    },
    "facts": {
        "wall.actual_setback": {
            "label": "Available setback depth",
            "type": "quantity",
            "unit": "m",
        },
        "wall.measure_h": {
            "label": "Previously calculated legal measure H",
            "type": "quantity",
            "unit": "m",
        },
    },
    "rules": [{
        "id": RULE_ID,
        "type": "requirement",
        "modality": "must",
        "subject": "wall",
        "src": ["doc/teil-2/par-6/abs-5"],
        "text": (
            "General-case technical check: setback >= max(0.4 H, 3 m). "
            "Legal exceptions and statutory overrides are excluded."
        ),
        "require": {
            "op": ">=",
            "args": [
                {"fact": "wall.actual_setback"},
                {
                    "op": "max",
                    "args": [
                        {
                            "op": "*",
                            "args": [
                                0.4,
                                {"fact": "wall.measure_h"},
                            ],
                        },
                        {"value": 3, "unit": "m"},
                    ],
                },
            ],
        },
    }],
}

BINDING = parse_binding({
    "bindingVersion": "1.1",
    "entities": {"wall": ["ExteriorWall"]},
    "facts": {
        "wall.actual_setback": {
            "path": ["actual_setback_m"],
            "unit": "m",
        },
        "wall.measure_h": {
            "path": ["measure_h_m"],
            "unit": "m",
        },
    },
})

EXPECTED = {
    "mbo-above-threshold": {
        "wall-1": "COMPLIANT",
    },
    "mbo-below-threshold": {
        "wall-1": "NON_COMPLIANT",
    },
    "mbo-exact-threshold": {
        "wall-1": "COMPLIANT",
    },
    "mbo-missing-height": {
        "wall-1": "UNKNOWN",
    },
    "mbo-multiple-walls": {
        "wall-1": "COMPLIANT",
        "wall-2": "NON_COMPLIANT",
    },
}

SHARED_STATUS = {
    "COMPLIANT": "pass",
    "NON_COMPLIANT": "fail",
    "UNKNOWN": "needs_data",
}


@pytest.mark.parametrize(
    "name",
    sorted(EXPECTED),
)
def test_mbo_general_case_matches_independent_oracle(name, engine):
    """Compare every wall against independently pinned expectations."""

    data = json.loads(
        (FIXTURES / f"{name}.json").read_text(
            encoding="utf-8"
        )
    )

    buildings = [
        node
        for node in data["nodes"]
        if node["type"] == "Building"
    ]

    walls = {
        node["id"]: node
        for node in data["nodes"]
        if node["type"] == "ExteriorWall"
    }

    assert len(buildings) == 1
    assert set(walls) == set(EXPECTED[name])

    building = buildings[0]
    properties = building["properties"]

    # Explicitly limit this test to the documented general case.
    assert properties["zone"] == "general"
    assert properties["residential"] is False
    assert properties["building_class"] == 3
    assert properties["storeys"] == 4
    assert properties["statutory_override"] is False

    links = [
        edge
        for edge in data["edges"]
        if edge["type"] == "hasExteriorWall"
    ]

    assert len(links) == len(walls)
    assert {
        edge["source"] for edge in links
    } == {building["id"]}
    assert {
        edge["target"] for edge in links
    } == set(walls)

    # Convert the existing fixture into the RUML adapter's
    # object-list representation without introducing defaults.
    twin = [{
        "@type": "Building",
        "@id": f"Building/{building['id']}",
        **properties,
    }]

    for wall_id, wall in sorted(walls.items()):
        twin.append({
            "@type": "ExteriorWall",
            "@id": f"ExteriorWall/{wall_id}",
            **wall["properties"],
        })

    result = run_ruml_validation(
        RULESET,
        RULE_ID,
        twin,
        BINDING,
        engine,
        twin_name=name,
        rule_source_name="mbo-technical-test",
    )

    assert result.conversion.supported, (
        result.conversion.unsupported
    )

    records = {
        record.objectId.rsplit("/", 1)[-1]: record
        for record in result.records
    }

    # Verify that no wall disappeared or was duplicated.
    assert len(result.records) == len(EXPECTED[name])
    assert set(records) == set(EXPECTED[name])

    for wall_id, pinned_status in EXPECTED[name].items():
        values = walls[wall_id]["properties"]
        height = values.get("measure_h_m")
        actual = Decimal(str(values["actual_setback_m"]))

        if height is None:
            oracle_status = "UNKNOWN"
        else:
            required = max(
                Decimal("0.4") * Decimal(str(height)),
                Decimal("3"),
            )
            oracle_status = (
                "COMPLIANT"
                if actual >= required
                else "NON_COMPLIANT"
            )

        assert oracle_status == pinned_status, (
            name, wall_id, oracle_status, pinned_status
        )

        record = records[wall_id]

        assert record.status == pinned_status, (
            name, wall_id, record.status, pinned_status
        )

        assert record.validationStatus == SHARED_STATUS[
            pinned_status
        ]
