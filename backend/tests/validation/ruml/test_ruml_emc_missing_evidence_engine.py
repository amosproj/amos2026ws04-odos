"""Real RUML engine tests for EMC catalogue missing-evidence handling.

The original product twins lack the diagnostic evidence-count field.
Synthetic positive/negative controls exercise the engine's behavior.
Neither the diagnostic nor the controls establish EMC legal compliance.
"""

from pathlib import Path

import pytest
from rdflib import Graph, RDF

from odos.validation.ruml.binding import parse_binding
from odos.validation.ruml.pipeline import run_ruml_validation


FIXTURES = (
    Path(__file__).resolve().parents[4]
    / "dev-fixtures"
    / "digital-twins"
    / "EMC-DT"
)

RULE_ID = "emc-technical-evidence-presence-probe"

RULESET = {
    "schemaVersion": "3.0",
    "document": {
        "id": "emc-technical-evidence-diagnostic",
        "language": "en",
    },
    "entities": {
        "device": {"label": "Catalogue product"},
    },
    "facts": {
        "device.declaration_evidence_count": {
            "label": "Recorded EMC declaration evidence count",
            "type": "integer",
        },
    },
    "rules": [{
        "id": RULE_ID,
        "type": "requirement",
        "modality": "must",
        "subject": "device",
        "src": ["diagnostic/emc/missing-evidence"],
        "text": (
            "Technical diagnostic only: a recorded declaration "
            "evidence count should be at least one. "
            "This is not an EMC legal compliance rule."
        ),
        "require": {
            "op": ">=",
            "args": [
                {"fact": "device.declaration_evidence_count"},
                1,
            ],
        },
    }],
}

BINDING = parse_binding({
    "bindingVersion": "1.1",
    "entities": {"device": ["Product"]},
    "facts": {
        "device.declaration_evidence_count": {
            "path": ["emcDeclarationEvidenceCount"],
        },
    },
})

PRODUCTS = (
    ("IG512A", 224),
    ("VTV121", 132),
)

SCENARIOS = (
    ("original-missing", None, "UNKNOWN", "needs_data"),
    ("synthetic-present", 1, "COMPLIANT", "pass"),
    ("synthetic-zero", 0, "NON_COMPLIANT", "fail"),
)


def local(uri):
    value = str(uri)
    return value.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


@pytest.mark.parametrize(
    "sku,expected_triples",
    PRODUCTS,
    ids=["IG512A", "VTV121"],
)
@pytest.mark.parametrize(
    "scenario,count,expected_status,expected_shared",
    SCENARIOS,
    ids=[item[0] for item in SCENARIOS],
)
def test_emc_evidence_indicator_engine(
    engine,
    sku,
    expected_triples,
    scenario,
    count,
    expected_status,
    expected_shared,
):
    """Check missing and synthetic control cases with the real CLI."""

    path = FIXTURES / f"EMC-ifm-{sku}.ttl"

    assert path.is_file(), path

    graph = Graph()
    graph.parse(path, format="turtle")

    # Guard the original fixture against unnoticed drift.
    assert len(graph) == expected_triples

    products = [
        subject
        for subject, cls in graph.subject_objects(RDF.type)
        if local(cls) == "Product"
    ]

    assert len(products) == 1

    source_product = products[0]

    fields = {
        local(predicate): str(value)
        for predicate, value in graph.predicate_objects(
            source_product
        )
        if local(predicate) in (
            "sku",
            "name",
            "description",
        )
    }

    assert fields.get("sku") == sku

    # This diagnostic property is absent everywhere in both
    # original RDF fixtures, regardless of the control scenario.
    assert not any(
        local(predicate) == "emcDeclarationEvidenceCount"
        for _, predicate, _ in graph
    )

    # Minimal source-grounded projection into the RUML adapter.
    # No actual conformity evidence is inferred from catalogue
    # descriptions or technical-standard references.
    twin = [{
        "@id": f"Product/{sku}",
        "@type": "Product",
        **fields,
    }]

    if scenario != "original-missing":
        # Explicit synthetic control, in memory only.
        assert type(count) is int
        twin[0]["emcDeclarationEvidenceCount"] = count
    else:
        assert count is None

    result = run_ruml_validation(
        RULESET,
        RULE_ID,
        twin,
        BINDING,
        engine,
        twin_name=f"{sku}-{scenario}",
        rule_source_name="emc-technical-diagnostic-only",
    )

    assert result.conversion.supported, (
        result.conversion.unsupported
    )

    assert len(result.records) == 1

    record = result.records[0]

    assert record.objectId == f"Product/{sku}"
    assert record.status == expected_status, (
        sku,
        scenario,
        record.status,
        expected_status,
    )
    assert record.validationStatus == expected_shared
