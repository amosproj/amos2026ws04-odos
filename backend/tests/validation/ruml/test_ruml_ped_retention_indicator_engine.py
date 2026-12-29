"""Real RUML engine checks for PED Huldra declared retention-year counts.

This is a technical indicator, not a calendar-aware or legally approved
PED compliance assessment. Binding is explicit, not automatically generated.
The underlying PED Rule JSON 2.0 extraction remains a draft.
"""

import copy

import pytest

from odos.validation.ruml.binding import parse_binding
from odos.validation.ruml.pipeline import run_ruml_validation

from tests.validation.twin_mapping.test_twin_mapping_ped_retention_integration import (
    EXPECTED as MAPPING_EXPECTATIONS,
    load_objects,
)


FIELDS = {
    "hersteller": (
        "Manufacturer",
        "technicalFileAndDeclarationRetentionYears",
        "doc/art-6/para-3",
    ),
    "einfuehrer": (
        "Importer",
        "declarationCopyRetentionYears",
        "doc/art-8/para-8",
    ),
}

RULESET = {
    "schemaVersion": "3.0",
    "document": {
        "id": "ped-huldra-declared-retention-year-indicators",
        "language": "en",
    },
    "entities": {
        entity: {"label": cls}
        for entity, (cls, _, _) in FIELDS.items()
    },
    "facts": {
        f"{entity}.declared_year_count": {
            "label": "Declared document-retention year count",
            "type": "integer",
        }
        for entity in FIELDS
    },
    "rules": [
        {
            "id": f"ped-indicator-{entity}",
            "type": "requirement",
            "modality": "must",
            "subject": entity,
            "src": [source],
            "text": (
                "Technical indicator only: the source declares a "
                "retention year count of at least ten. This does "
                "not establish actual calendar-year retention."
            ),
            "require": {
                "op": ">=",
                "args": [
                    {"fact": f"{entity}.declared_year_count"},
                    10,
                ],
            },
        }
        for entity, (_, _, source) in FIELDS.items()
    ],
}

BINDING = parse_binding({
    "bindingVersion": "1.1",
    "entities": {
        entity: [cls]
        for entity, (cls, _, _) in FIELDS.items()
    },
    "facts": {
        f"{entity}.declared_year_count": {
            "path": [prop],
        }
        for entity, (_, prop, _) in FIELDS.items()
    },
})

SHARED = {
    "COMPLIANT": "pass",
    "NON_COMPLIANT": "fail",
    "UNKNOWN": "needs_data",
}

CASES = (
    (
        "PED-Huldra-10-rules-all-pass.ttl",
        "all-pass",
        10,
        "COMPLIANT",
    ),
    (
        "PED-Huldra-10-rules-half-fail.ttl",
        "half-fail",
        5,
        "NON_COMPLIANT",
    ),
    (
        "PED-Huldra-10-rules-all-pass.ttl",
        "missing",
        10,
        "UNKNOWN",
    ),
)


@pytest.mark.parametrize(
    "entity",
    ["hersteller", "einfuehrer"],
)
@pytest.mark.parametrize(
    "filename,scenario,source_value,expected",
    CASES,
    ids=["all-pass", "half-fail", "missing-value"],
)
def test_ped_year_count_indicator_matches_pinned_oracle(
    engine,
    entity,
    filename,
    scenario,
    source_value,
    expected,
):
    """Real CLI status must agree with the pinned fixture-level oracle."""

    assert {
        f"{name}.retention": (cls, prop)
        for name, (cls, prop, _) in FIELDS.items()
    } == MAPPING_EXPECTATIONS

    original = load_objects(filename)

    # The source fixtures contain six separately typed RDF entities.
    assert len(original) == 6

    cls, prop, _ = FIELDS[entity]

    # Isolate all mutations from the in-memory RDF conversion.
    twin = copy.deepcopy(original)

    matches = [
        obj for obj in twin
        if obj.get("@type") == cls
    ]

    assert len(matches) == 1

    obj = matches[0]
    assert prop in obj

    # Guard the independently pinned test data against fixture drift.
    assert type(obj[prop]) is int
    assert obj[prop] == source_value

    if scenario == "missing":
        # Deliberately remove just the tested fact in memory.
        del obj[prop]
        oracle_status = "UNKNOWN"
    else:
        oracle_status = (
            "COMPLIANT"
            if obj[prop] >= 10
            else "NON_COMPLIANT"
        )

    assert oracle_status == expected

    rule_id = f"ped-indicator-{entity}"

    result = run_ruml_validation(
        RULESET,
        rule_id,
        twin,
        BINDING,
        engine,
        twin_name=f"ped-{scenario}-{entity}",
        rule_source_name="ped-declared-year-count-indicator",
    )

    assert result.conversion.supported, (
        result.conversion.unsupported
    )

    assert len(result.records) == 1

    record = result.records[0]

    assert record.objectId == obj["@id"]
    assert record.status == expected, (
        filename,
        entity,
        scenario,
        record.status,
        expected,
    )
    assert record.validationStatus == SHARED[expected]
