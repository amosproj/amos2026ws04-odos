"""Status-aware scoring for reviewed twin-mapping benchmarks."""

from collections import Counter

from .evaluation import same


METRICS = (
    "active_positive",
    "active_negative",
    "inactive_positive",
    "unreviewed_active",
    "missing_positive_output",
    "missing_negative_output",
    "top1_correct",
    "auto_correct_structural",
    "auto_wrong_structural",
    "auto_withheld",
    "auto_malformed",
    "gold_metadata_complete",
    "gold_metadata_conflicts",
    "additional_proposal_fields",
    "negative_false_proposed",
    "negative_withheld",
    "negative_with_chosen",
    "entity_gold",
    "entity_top1_correct",
    "entity_proposed_correct",
    "entity_proposed_wrong",
    "entity_withheld",
)


def chosen_value(fact):
    """Return one uniquely selected candidate or None."""
    selected_id = fact.get("chosen")
    if selected_id is None:
        return None

    candidates = (
        list(fact.get("candidates") or [])
        + list(fact.get("moreCandidates") or [])
    )

    matches = [
        candidate
        for candidate in candidates
        if candidate.get("id") == selected_id
    ]

    if len(matches) != 1:
        return None

    return matches[0].get("value")


def score(
    proposal,
    gold_entities,
    gold_facts,
    gold_absent,
    demanded,
):
    """Score only demanded facts against reviewed gold.

    Structural accuracy follows the existing same() comparator.
    Metadata discrepancies are reported separately, not silently
    classified as equivalent or automatically deemed incorrect.
    """
    counts = Counter()

    demanded = set(demanded)
    gold_absent = set(gold_absent)
    positive = demanded & set(gold_facts)
    negative = demanded & gold_absent

    if positive & negative:
        raise ValueError(
            "A demanded fact cannot be both positive and absent."
        )

    counts["active_positive"] = len(positive)
    counts["active_negative"] = len(negative)
    counts["inactive_positive"] = len(set(gold_facts) - demanded)
    counts["unreviewed_active"] = len(
        demanded - positive - negative
    )

    facts = proposal.get("facts") or {}

    for fact_id in sorted(positive):
        fact = facts.get(fact_id)

        if fact is None:
            counts["missing_positive_output"] += 1
            continue

        status = fact.get("status")
        selected = chosen_value(fact)
        expected = gold_facts[fact_id]

        # Top-1 is the first ranked candidate, not the chosen
        # candidate. A reviewer may choose a lower-ranked option.
        ranked = fact.get("candidates") or []
        top = (
            ranked[0].get("value")
            if ranked and isinstance(ranked[0], dict)
            else None
        )
        if isinstance(top, dict) and same(top, expected):
            counts["top1_correct"] += 1

        if status != "proposed":
            counts["auto_withheld"] += 1
            continue

        if selected is None or not isinstance(selected, dict):
            counts["auto_malformed"] += 1
            continue

        if not same(selected, expected):
            counts["auto_wrong_structural"] += 1
            continue

        counts["auto_correct_structural"] += 1

        conflicts = [
            field
            for field, expected_value in expected.items()
            if field not in selected
            or selected[field] != expected_value
        ]

        extra_fields = set(selected) - set(expected)

        # A complete match must neither omit expected metadata
        # nor introduce unexpected fields.
        if conflicts or extra_fields:
            counts["gold_metadata_conflicts"] += 1
        else:
            counts["gold_metadata_complete"] += 1

        if extra_fields:
            counts["additional_proposal_fields"] += 1

    for fact_id in sorted(negative):
        fact = facts.get(fact_id)

        if fact is None:
            counts["missing_negative_output"] += 1
            continue

        if fact.get("status") == "proposed":
            counts["negative_false_proposed"] += 1
        else:
            counts["negative_withheld"] += 1
            if fact.get("chosen") is not None:
                counts["negative_with_chosen"] += 1

    entities = proposal.get("entities") or {}
    profile = (proposal.get("twinProfile") or {}).get("classes") or {}

    instantiated = {
        name for name, info in profile.items()
        if info.get("instances")
    }

    def normalized(classes):
        result = set(classes or [])
        return result & instantiated if instantiated else result

    counts["entity_gold"] = len(gold_entities)

    for name, expected_classes in gold_entities.items():
        entity = entities.get(name) or {}
        selected_classes = entity.get("classes") or []

        selected_set = set(selected_classes)
        expected_set = set(expected_classes)
        selected_live = normalized(selected_classes)
        expected_live = normalized(expected_classes)

        # Filtering uninstantiated classes must not turn
        # two different class sets into equal empty sets.
        correct = bool(selected_set) and (
            selected_set == expected_set
            or (
                bool(selected_live)
                and selected_live == expected_live
            )
        )

        # Top-1 measures the first ranked entity candidate,
        # independently of the selected class and proposal status.
        alternatives = entity.get("alternatives") or []
        first = (
            alternatives[0]
            if isinstance(alternatives, list) and alternatives
            else None
        )
        top_classes = (
            first.get("classes") or []
            if isinstance(first, dict)
            else []
        )
        top_set = set(top_classes)
        top_live = normalized(top_classes)

        top_correct = bool(top_set) and (
            top_set == expected_set
            or (
                bool(top_live)
                and top_live == expected_live
            )
        )

        if top_correct:
            counts["entity_top1_correct"] += 1

        if entity.get("status") != "proposed":
            counts["entity_withheld"] += 1
        elif correct:
            counts["entity_proposed_correct"] += 1
        else:
            counts["entity_proposed_wrong"] += 1

    return {key: counts[key] for key in METRICS}
