"""Safety regressions for automatic enum mapping decisions."""

import pytest

from odos.validation.twin_mapping import generate, semantic
from .conftest import case
from .evaluation import gold_sets


@pytest.fixture(scope="module")
def similarity():
    try:
        model = semantic.load(semantic.RECOMMENDED)
    except semantic.ModelUnavailable as exc:
        pytest.skip(
            f"Pinned multilingual model unavailable: {exc}"
        )

    return semantic.Similarity(model)


@pytest.mark.parametrize(
    "dataset,fact_id",
    [
        ("electrical-de", "cable.material"),
        ("gewaesser-en", "gewaesser.ordnung"),
    ],
)
def test_incomplete_observed_enum_requires_review(
    dataset, fact_id, similarity
):
    """Known but untranslated categorical values must not
    be silently accepted as a complete automatic mapping.
    """
    rules, twin, schema, gold = case(dataset)
    _, gold_facts, _ = gold_sets(gold)

    # The Gewaesser enum is evaluated after an explicit
    # reviewer choice; the decision is not inferred.
    reviewed_classes = (
        {"gewaesser": ["WaterBody"]}
        if dataset == "gewaesser-en"
        else None
    )

    _, proposal = generate(
        rules,
        twin,
        schema,
        similarity=similarity,
        entity_classes=reviewed_classes,
        created="2026-12-27",
    )

    if dataset == "gewaesser-en":
        assert proposal["entities"]["gewaesser"]["reviewed"] is True

    fact = proposal["facts"][fact_id]
    expected = gold_facts[fact_id]

    candidates = (
        fact.get("candidates", [])
        + fact.get("moreCandidates", [])
    )

    partial = [
        candidate
        for candidate in candidates
        if (
            candidate.get("value", {}).get("path")
            == expected["path"]
            and isinstance(
                candidate.get("value", {}).get("values"),
                dict,
            )
            and (
                set(expected["values"])
                - set(candidate["value"]["values"])
            )
        )
    ]

    # Keep partially supported candidates available to a
    # reviewer, rather than fabricating translations.
    assert partial, (
        f"{fact_id}: expected a reviewable partial candidate"
    )

    assert any(
        "not matched" in str(
            candidate.get("gates", {}).get("values", "")
        )
        for candidate in partial
    ), fact_id

    # An incomplete table must not be approved automatically.
    assert fact["status"] != "proposed", (
        f"{fact_id}: partial enum mapping was auto-proposed"
    )


def test_complete_enum_stays_automatically_proposable(
    similarity
):
    """Conservative safety checks must preserve complete
    unambiguous categorical mappings.
    """
    rules, twin, schema, gold = case("fts1-twin03")

    _, proposal = generate(
        rules,
        twin,
        schema,
        similarity=similarity,
        created="2026-12-27",
    )

    fact = proposal["facts"][
        "access_component.usage_class"
    ]

    assert fact["status"] == "proposed"

    selected = [
        candidate
        for candidate in (
            fact.get("candidates", [])
            + fact.get("moreCandidates", [])
        )
        if candidate.get("id") == fact.get("chosen")
    ]

    assert len(selected) == 1

    table = selected[0]["value"]["values"]

    assert table == {
        "T1": "T1",
        "T2": "T2",
        "T3": "T3",
    }
