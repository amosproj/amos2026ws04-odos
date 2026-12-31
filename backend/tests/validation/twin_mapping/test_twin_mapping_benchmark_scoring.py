"""Regression tests for status-aware benchmark metrics."""

from .benchmark_scoring import score


def example():
    proposal = {
        "entities": {
            "guard": {
                "status": "proposed",
                "classes": ["Guardrail"],
                "alternatives": [
                    {"classes": ["Guardrail"], "score": 0.90},
                ],
            },
            "cell": {
                "status": "ambiguous",
                "classes": ["RobotCell"],
                "alternatives": [
                    {"classes": ["RobotCell"], "score": 0.80},
                ],
            },
        },
        "twinProfile": {
            "classes": {
                "Guardrail": {"instances": ["g1"]},
                "RobotCell": {"instances": ["c1"]},
            }
        },
        "facts": {
            "guard.correct": {
                "status": "proposed",
                "chosen": "a",
                "candidates": [{
                    "id": "a",
                    "value": {
                        "path": ["material"],
                        "values": {"one": "1"},
                    },
                }],
            },
            "guard.withheld": {
                "status": "ambiguous",
                "chosen": "b",
                "candidates": [{
                    "id": "b",
                    "value": {"path": ["width"]},
                }],
            },
            "guard.wrong": {
                "status": "proposed",
                "chosen": "c",
                "candidates": [{
                    "id": "c",
                    "value": {"path": ["wrong_path"]},
                }],
            },
            "guard.absent": {
                "status": "ambiguous",
                "chosen": "d",
                "candidates": [{
                    "id": "d",
                    "value": {"path": ["unreliable"]},
                }],
            },
        },
    }

    gold_entities = {
        "guard": ["Guardrail"],
        "cell": ["RobotCell"],
    }

    gold_facts = {
        "guard.correct": {
            "path": ["material"],
            "values": {
                "one": "1",
                "two": "2",
            },
        },
        "guard.withheld": {"path": ["width"]},
        "guard.wrong": {"path": ["correct_path"]},
        "guard.missing": {"path": ["missing"]},
        "guard.inactive": {"path": ["inactive"]},
    }

    gold_absent = {"guard.absent"}

    demanded = {
        "guard.correct",
        "guard.withheld",
        "guard.wrong",
        "guard.missing",
        "guard.absent",
        "guard.unreviewed",
    }

    return (
        proposal,
        gold_entities,
        gold_facts,
        gold_absent,
        demanded,
    )


def test_positive_coverage_and_metadata_are_separate():
    result = score(*example())

    assert result["active_positive"] == 4
    assert result["inactive_positive"] == 1
    assert result["unreviewed_active"] == 1
    assert result["missing_positive_output"] == 1

    assert result["top1_correct"] == 2
    assert result["auto_correct_structural"] == 1
    assert result["auto_wrong_structural"] == 1
    assert result["auto_withheld"] == 1

    # Correct path does not imply complete enum translation.
    assert result["gold_metadata_conflicts"] == 1
    assert result["gold_metadata_complete"] == 0


def test_ambiguous_candidate_is_not_automatic_proposal():
    result = score(*example())

    assert result["active_negative"] == 1
    assert result["negative_false_proposed"] == 0
    assert result["negative_withheld"] == 1
    assert result["negative_with_chosen"] == 1

    assert result["entity_gold"] == 2
    assert result["entity_top1_correct"] == 2
    assert result["entity_proposed_correct"] == 1
    assert result["entity_withheld"] == 1


def test_false_negative_gold_proposal_is_detected():
    data = example()

    data[0]["facts"]["guard.absent"]["status"] = "proposed"

    result = score(*data)

    assert result["negative_false_proposed"] == 1
    assert result["negative_withheld"] == 0


def test_uninstantiated_class_mismatch_is_not_correct():
    """Different uninstantiated classes must not compare equal."""

    proposal = {
        "entities": {
            "asset": {
                "status": "proposed",
                "classes": ["WrongUninstantiated"],
            },
        },
        "twinProfile": {
            "classes": {
                "Real": {"instances": ["real-1"]},
                "WrongUninstantiated": {"instances": []},
                "GoldUninstantiated": {"instances": []},
            },
        },
        "facts": {},
    }

    result = score(
        proposal,
        {"asset": ["GoldUninstantiated"]},
        {},
        set(),
        set(),
    )

    assert result["entity_proposed_correct"] == 0
    assert result["entity_proposed_wrong"] == 1


def test_top1_uses_first_ranked_not_later_chosen_candidate():
    """A correct second choice is not a correct top-ranked choice."""

    proposal = {
        "facts": {
            "asset.value": {
                "status": "ambiguous",
                "chosen": "second",
                "candidates": [
                    {
                        "id": "first",
                        "value": {"path": ["wrong"]},
                    },
                    {
                        "id": "second",
                        "value": {"path": ["correct"]},
                    },
                ],
            },
        },
    }

    result = score(
        proposal,
        {},
        {"asset.value": {"path": ["correct"]}},
        set(),
        {"asset.value"},
    )

    assert result["top1_correct"] == 0
    assert result["auto_withheld"] == 1


def test_extra_metadata_prevents_full_metadata_match():
    """Unexpected proposal fields prevent full metadata equality."""

    proposal = {
        "facts": {
            "asset.value": {
                "status": "proposed",
                "chosen": "first",
                "candidates": [{
                    "id": "first",
                    "value": {
                        "path": ["correct"],
                        "requires": ["unexpected_condition"],
                    },
                }],
            },
        },
    }

    result = score(
        proposal,
        {},
        {"asset.value": {"path": ["correct"]}},
        set(),
        {"asset.value"},
    )

    assert result["auto_correct_structural"] == 1
    assert result["additional_proposal_fields"] == 1
    assert result["gold_metadata_complete"] == 0
    assert result["gold_metadata_conflicts"] == 1

def test_entity_top1_uses_first_ranked_alternative_not_selected_class():
    """A correct selected class does not make a wrong rank-1 correct."""
    proposal = {
        "entities": {
            "asset": {
                "status": "proposed",
                "classes": ["CorrectClass"],
                "alternatives": [
                    {"classes": ["WrongClass"], "score": 0.90},
                    {"classes": ["CorrectClass"], "score": 0.80},
                ],
            }
        },
        "twinProfile": {
            "classes": {
                "CorrectClass": {"instances": ["correct-1"]},
                "WrongClass": {"instances": ["wrong-1"]},
            }
        },
        "facts": {},
    }

    result = score(
        proposal,
        {"asset": ["CorrectClass"]},
        {},
        set(),
        set(),
    )

    assert result["entity_proposed_correct"] == 1
    assert result["entity_top1_correct"] == 0


def test_entity_top1_can_be_correct_when_entity_is_withheld():
    """Correct rank-1 remains correct even if selection differs."""
    proposal = {
        "entities": {
            "asset": {
                "status": "ambiguous",
                "classes": ["WrongClass"],
                "alternatives": [
                    {"classes": ["CorrectClass"], "score": 0.90},
                    {"classes": ["WrongClass"], "score": 0.85},
                ],
            }
        },
        "twinProfile": {
            "classes": {
                "CorrectClass": {"instances": ["correct-1"]},
                "WrongClass": {"instances": ["wrong-1"]},
            }
        },
        "facts": {},
    }

    result = score(
        proposal,
        {"asset": ["CorrectClass"]},
        {},
        set(),
        set(),
    )

    assert result["entity_withheld"] == 1
    assert result["entity_proposed_correct"] == 0
    assert result["entity_top1_correct"] == 1
