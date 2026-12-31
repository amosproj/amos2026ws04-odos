"""Reviewed real-fixture regressions for entity refinement.

Uses the pinned optional multilingual model when installed.
Deterministic synthetic tests cover the algorithm in CI without it.
"""

import pytest

from odos.validation.twin_mapping import generate, semantic
from .conftest import case
from .evaluation import gold_sets, same


@pytest.fixture(scope="module")
def similarity():
    try:
        embedder = semantic.load(semantic.RECOMMENDED)
    except semantic.ModelUnavailable as exc:
        pytest.skip(
            f"Pinned multilingual model unavailable: {exc}"
        )
    return semantic.Similarity(embedder)


def run_case(name, similarity):
    rules, twin, schema, gold = case(name)

    _, proposal = generate(
        rules,
        twin,
        schema,
        similarity=similarity,
        created="2026-12-27",
    )

    return proposal, gold


def chosen_value(fact):
    chosen_id = fact.get("chosen")

    if chosen_id is None:
        return None

    candidates = (
        fact.get("candidates", [])
        + fact.get("moreCandidates", [])
    )

    matches = [
        candidate
        for candidate in candidates
        if candidate.get("id") == chosen_id
    ]

    assert len(matches) == 1
    return matches[0]["value"]


def test_fts_guard_and_direct_relation_are_proposed(similarity):
    proposal, gold = run_case("fts1-twin03", similarity)

    gold_entities, gold_facts, _ = gold_sets(gold)

    entity = proposal["entities"]["guard"]

    assert gold_entities["guard"] == ["Guardrail"]
    assert entity["status"] == "proposed"
    assert entity["classes"] == ["Guardrail"]

    relation = proposal["facts"]["passage.guard"]

    assert relation["status"] == "proposed"
    assert relation["chosen"] is not None
    assert chosen_value(relation) == {"path": ["guardrail"]}
    assert same(
        chosen_value(relation),
        gold_facts["passage.guard"],
    )

    # Restoring this relation must not remove the
    # height/reference-frame safety safeguards.
    assert proposal["facts"]["guard.height"]["status"] != "proposed"
    assert proposal["facts"]["guard.platform_height"]["status"] != "proposed"


def test_gewaesser_parcel_needs_independent_reviewed_support(similarity):
    rules, twin, schema, gold = case("gewaesser-en")
    gold_entities, _, _ = gold_sets(gold)

    assert gold_entities["flaeche"] == ["Parcel"]

    # Without independent confirmation, the Parcel/Farm
    # choice must not become proposed through a circular chain.
    _, unreviewed = generate(
        rules,
        twin,
        schema,
        similarity=similarity,
        created="2026-12-27",
    )

    unreviewed_parcel = unreviewed["entities"]["flaeche"]
    assert unreviewed_parcel["status"] != "proposed"
    assert unreviewed_parcel["classes"] == ["Parcel"]

    # A genuine reviewer decision is independent support.
    _, reviewed = generate(
        rules,
        twin,
        schema,
        similarity=similarity,
        entity_classes={"gewaesser": ["WaterBody"]},
        created="2026-12-27",
    )

    assert reviewed["entities"]["gewaesser"]["reviewed"] is True

    parcel = reviewed["entities"]["flaeche"]
    assert parcel["status"] == "proposed"
    assert parcel["classes"] == ["Parcel"]


def test_robot_multiclass_entity_is_not_forced(similarity):
    proposal, gold = run_case("robot-twin02", similarity)

    gold_entities, gold_facts, _ = gold_sets(gold)

    assert len(gold_entities["cell"]) > 1

    cell = proposal["entities"]["cell"]

    # Do not silently force a heterogeneous cell entity
    # into a single class based on its leading candidate.
    assert cell["status"] == "ambiguous"

    # Existing correct fact proposals must survive the
    # entity refinement.
    for fact_id in (
        "cell.completed_on",
        "cell.estop_devices",
        "cell.file_retention_end",
        "cell.placed_on_market",
    ):
        fact = proposal["facts"][fact_id]

        assert fact["status"] == "proposed", fact_id
        assert fact["chosen"] is not None, fact_id
        assert same(
            chosen_value(fact),
            gold_facts[fact_id],
        ), fact_id
