
from validation.twin_mapping.conftest import case

from odos.validation.twin_mapping.generate import generate


def test_direct_numeric_with_verified_unit_can_be_proposed():
    rules, twin, schema, _ = case("fts1-twin03")

    _, proposal = generate(
        rules,
        twin,
        schema,
        created="2026-12-24",
    )

    info = proposal["facts"]["step.riser_height"]

    assert info["status"] == "proposed"
    assert info["chosen"] is not None

    chosen = next(
        c for c in info["candidates"]
        if c["id"] == info["chosen"]
    )

    assert chosen["kind"] == "direct"
    assert chosen["value"] == {
        "path": ["rise_mm"],
        "unit": "mm",
    }


def test_indirect_instructions_are_not_incorrectly_promoted():
    rules, twin, schema, _ = case("robot-twin02")

    _, proposal = generate(
        rules,
        twin,
        schema,
        created="2026-12-24",
    )

    info = proposal["facts"]["manipulator.instructions_enclosed"]

    if info["chosen"] is not None:
        chosen = next(
            c for c in info["candidates"]
            if c["id"] == info["chosen"]
        )

        assert chosen["value"]["path"] == [
            "assembly_instructions",
            "enclosed_with_product",
        ]

def test_single_weak_numeric_candidate_is_not_auto_promoted():
    from types import SimpleNamespace

    from odos.validation.twin_mapping.generate import (
        Generator,
        Settings,
    )

    generator = object.__new__(Generator)
    generator.settings = Settings()
    generator.scorer = SimpleNamespace(sim=None)
    generator._fact_class = {}

    need = SimpleNamespace(
        name="measurement.height",
        type="quantity",
    )

    candidate = SimpleNamespace(
        partial=False,
        kind="direct",
        hops=0,
        filled=8,
        evidence=0.381,
        score=0.381,
        features={
            "typePrior": 1.0,
            "plausibility": 1.0,
            "structure": 0.0,
        },
        gates={
            "type": "ok: number",
            "unit": "ok: mm",
        },
        value={"path": ["clearance_mm"]},
    )

    status, _, chosen = generator.classify(
        need, [candidate]
    )

    assert status == "unresolved"
    assert chosen is None

def test_weak_relational_structure_does_not_auto_propose():
    from types import SimpleNamespace

    from odos.validation.twin_mapping.generate import (
        Generator,
        Settings,
    )

    generator = object.__new__(Generator)
    generator.settings = Settings()
    generator.scorer = SimpleNamespace(sim=None)
    generator._fact_class = {}

    need = SimpleNamespace(
        name="gebaeude.abstandsflaechen",
        type="collection",
    )

    candidate = SimpleNamespace(
        partial=False,
        kind="relational",
        hops=1,
        filled=1,
        evidence=0.2632,
        score=0.3456,
        features={
            "structure": 0.8,
        },
        gates={
            "path": "ok: valid relation path",
            "target": "ok: compatible inferred class",
            "type": "ok: list of references",
        },
        value={
            "path": [
                "^hatGebaeude",
                "hatFreiflaeche",
            ]
        },
    )

    status, _, chosen = generator.classify(
        need, [candidate]
    )

    assert status == "unresolved"
    assert chosen is None

def test_confirmed_direct_relation_is_preserved():
    rules, twin, schema, _ = case("fts1-twin03")

    _, proposal = generate(
        rules,
        twin,
        schema,
        created="2026-12-25",
    )

    info = proposal["facts"]["passage.gate"]

    assert info["status"] == "proposed"
    assert info["chosen"] is not None

    chosen = next(
        candidate
        for candidate in info["candidates"]
        if candidate["id"] == info["chosen"]
    )

    assert chosen["kind"] == "direct"
    assert chosen["value"]["path"] == [
        "self_closing_leaf"
    ]

def test_boolean_fact_does_not_ignore_important_qualifiers():
    fact = "gebaeude.angebautes_gebaeude_verfahrensfrei"

    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "test-qualifiers"},
        "entities": {
            "gebaeude": {"label": "Gebäude"},
        },
        "facts": {
            fact: {
                "label": "angebaut an verfahrensfreies Gebäude",
                "type": "boolean",
            },
        },
        "rules": [
            {
                "id": "r1",
                "type": "requirement",
                "modality": "must",
                "subject": "gebaeude",
                "src": ["test"],
                "require": {
                    "op": "==",
                    "args": [{"fact": fact}, True],
                },
            },
        ],
    }

    twin = [
        {
            "@id": "Gebaeude/one",
            "@type": "Gebaeude",
            "identifier": "one",
            "hatGebaeudeteil": ["Gebaeudeteil/one"],
        },
        {
            "@id": "Gebaeudeteil/one",
            "@type": "Gebaeudeteil",
            "identifier": "one",
        },
    ]

    _, proposal = generate(rules, twin, None)

    info = proposal["facts"][fact]

    # Having a building part does not establish that the
    # attached building is exempt from a permit.
    assert info["chosen"] is None, (
        f"Unsupported boolean mapping was selected: {info}"
    )