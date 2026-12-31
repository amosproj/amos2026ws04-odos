"""Regression tests for entity ambiguity refinement.

Synthetic candidate evidence keeps these tests independent of
optional semantic model downloads.
"""

from types import SimpleNamespace

import pytest

from odos.validation.twin_mapping.generate import Generator, Settings


def candidate(name, score, classes=None):
    return {
        "via": name,
        "classes": classes if classes is not None else [name],
        "score": score,
        "features": {"support": score},
    }


def make_generator(entities, classes, candidates):
    generator = object.__new__(Generator)

    generator.overrides = {}
    generator.anchors = None
    generator.shared_classes = False
    generator.settings = Settings()

    generator.demand = SimpleNamespace(
        entities={
            name: SimpleNamespace(
                parents=[],
                subtypes=[],
            )
            for name in entities
        }
    )

    generator.profile = SimpleNamespace(
        schema=SimpleNamespace(
            classes={name: {} for name in classes}
        ),
        concrete_classes=lambda: list(classes),
        by_type={},
    )

    generator.entity_candidates = candidates

    return generator


@pytest.mark.parametrize(
    "after,expected_status",
    [
        ((0.90, 0.70), "proposed"),
        ((0.84, 0.81), "ambiguous"),
        ((0.70, 0.90), "ambiguous"),
    ],
)
def test_refinement_requires_stable_support_and_same_winner(
    after, expected_status
):
    """Clear fresh evidence can resolve ambiguity, but not reverse
    or override a still-close assignment.
    """

    def candidates(assigned):
        scores = (
            after
            if "passage" in assigned
            else (0.80, 0.76)
        )

        guard_options = [
            candidate("Guardrail", scores[0]),
            candidate("GuardOpening", scores[1]),
        ]

        guard_options.sort(
            key=lambda item: -item["score"]
        )

        return {
            "passage": [
                candidate("GuardrailPassage", 0.95)
            ],
            "guard": guard_options,
        }

    generator = make_generator(
        entities=["passage", "guard"],
        classes=[
            "GuardrailPassage",
            "Guardrail",
            "GuardOpening",
        ],
        candidates=candidates,
    )

    assigned, info = generator.assign()

    assert assigned["guard"] == ["Guardrail"]
    assert info["guard"]["classes"] == ["Guardrail"]
    assert info["guard"]["status"] == expected_status


def test_ambiguous_entities_cannot_confirm_each_other():
    """A score improvement based only on another ambiguous
    assignment must not automatically confirm the target.
    """

    def candidates(assigned):
        scores = (
            (0.92, 0.65)
            if "other" in assigned
            else (0.80, 0.76)
        )

        return {
            "guard": [
                candidate("Guardrail", scores[0]),
                candidate("GuardOpening", scores[1]),
            ],
            "other": [
                candidate("OtherPrimary", 0.85),
                candidate("OtherAlternative", 0.82),
            ],
        }

    generator = make_generator(
        entities=["guard", "other"],
        classes=[
            "Guardrail",
            "GuardOpening",
            "OtherPrimary",
            "OtherAlternative",
        ],
        candidates=candidates,
    )

    _, info = generator.assign()

    assert info["other"]["status"] == "ambiguous"
    assert info["guard"]["status"] == "ambiguous"


def test_tentative_entity_support_cannot_form_circular_confirmation():
    """A tentative assignment cannot make B stable and then use B
    to resolve A's original ambiguity.
    """

    def candidates(assigned):
        a_sees_b = "beta" in assigned
        b_sees_a = "alpha" in assigned

        return {
            "alpha": [
                candidate("AlphaMain", 0.94 if a_sees_b else 0.80),
                candidate("AlphaOther", 0.52 if a_sees_b else 0.76),
            ],
            "beta": [
                candidate("BetaMain", 0.91 if b_sees_a else 0.40),
                candidate("BetaOther", 0.55 if b_sees_a else 0.30),
            ],
        }

    generator = make_generator(
        entities=["alpha", "beta"],
        classes=[
            "AlphaMain",
            "AlphaOther",
            "BetaMain",
            "BetaOther",
        ],
        candidates=candidates,
    )

    assigned, info = generator.assign()

    # Alpha has no independent evidence to resolve its ambiguity.
    assert info["alpha"]["status"] == "ambiguous"

    # Beta's apparent confidence comes only from tentative Alpha.
    assert info["beta"]["status"] != "proposed"
