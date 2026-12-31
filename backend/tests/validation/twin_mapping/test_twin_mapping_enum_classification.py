"""Model-independent regression tests for enum proposal safety."""

import pytest

from odos.validation.twin_mapping.demand import FactNeed
from odos.validation.twin_mapping.generate import (
    Candidate,
    Generator,
    Settings,
)


def classify(
    fact_type="enum",
    values_gate=None,
    *,
    filled=3,
):
    """Exercise the real deterministic classifier without a model."""

    generator = object.__new__(Generator)
    generator.settings = Settings()

    need = FactNeed(
        name="sample.category",
        entity="sample",
        label="Category",
        type=fact_type,
    )

    gates = {
        "path": "ok: category",
        "type": "ok: categorical property",
    }

    if values_gate is not None:
        gates["values"] = values_gate

    candidate = Candidate(
        id="candidate-1",
        kind="direct",
        value={
            "path": ["category"],
            "values": {"one": "1"},
        },
        object_ids=["Sample.category"],
        score=0.95,
        evidence=0.95,
        filled=filled,
        features={"lexical": 0.9},
        gates=gates,
    )

    result = generator._classify(need, [candidate])

    return result, candidate


def test_partial_enum_requires_review():
    """Untranslated observed values cannot be auto-proposed."""

    (status, reason, chosen), candidate = classify(
        values_gate=(
            "warning: two, three not matched; "
            "such objects are reported, not read"
        )
    )

    assert status == "unresolved"
    assert chosen is None
    assert "untranslated" in reason

    # Candidate data remains available for review.
    assert candidate.value["values"] == {"one": "1"}


def test_complete_enum_can_be_proposed():
    """A complete mapping must not be blocked by the guard."""

    (status, reason, chosen), candidate = classify()

    assert status == "proposed"
    assert chosen is candidate


@pytest.mark.parametrize("fact_type", ["text", "boolean"])
def test_enum_guard_does_not_block_other_fact_types(fact_type):
    """The partial-enum guard applies only to enum facts."""

    (status, reason, chosen), candidate = classify(
        fact_type=fact_type,
        values_gate="warning: an unmatched categorical value",
    )

    assert status == "proposed"
    assert chosen is candidate


def test_existing_choose_gate_still_requires_review():
    """An uncertain enum value meaning remains unresolved."""

    (status, reason, chosen), candidate = classify(
        values_gate=(
            "choose: no value is worded like the fact"
        )
    )

    assert status == "unresolved"
    assert chosen is None
