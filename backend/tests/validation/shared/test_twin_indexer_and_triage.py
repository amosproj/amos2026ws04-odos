"""Offline tests of the engine-independent validation parts (`odos.validation.shared`): twin indexing and rule triage."""

from __future__ import annotations

from odos.validation import index_twin, load_rule_json, scout_patterns, triage_rules
from validation_fixtures import (
    DUPLEX_TTL,
    FLAT_WINDOW_FAIL_TTL,
    FLAT_WINDOW_PASS_WITH_SOLAR_TTL,
    GRUNDSCHULE_JSON,
    MBO_RULES_JSON,
    SAMPLE_WINDOW_RULE,
)


def test_s1_pattern_hash_is_invariant_to_entity_values() -> None:
    _, idx1 = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="w_fail.ttl")
    _, idx2 = index_twin(FLAT_WINDOW_PASS_WITH_SOLAR_TTL, twin_name="w_pass.ttl")

    win1 = next(c for c in idx1.patternCards if "EscapeWindow" in c.classLabel)
    win2 = next(c for c in idx2.patternCards if "EscapeWindow" in c.classLabel)

    assert win1.patternHash == win2.patternHash
    assert any("clearWidthM" in p.path for p in win1.paths)
    assert "0.89" in win1.sampleTurtle


def test_s1_plain_json_lifting_without_context() -> None:
    raw = '{"id": "room-101", "type": "Classroom", "areaSqm": 65, "students": 24}'
    graph, idx = index_twin(raw, twin_name="plain_room.json")

    assert idx.sourceFormat == "json"
    assert len(graph) > 0
    assert any("Classroom" in c.classLabel for c in idx.patternCards)


def test_s1_real_workspace_twins_duplex_and_grundschule() -> None:
    if DUPLEX_TTL.is_file():
        _, duplex_idx = index_twin(DUPLEX_TTL)
        assert duplex_idx.tripleCount > 10_000
        assert any("IfcWindow" in c.classLabel for c in duplex_idx.patternCards)

    if GRUNDSCHULE_JSON.is_file():
        _, school_idx = index_twin(GRUNDSCHULE_JSON)
        assert school_idx.tripleCount > 0
        assert len(school_idx.patternCards) >= 1


def test_s2_triage_and_bilingual_scout_on_real_mbo_rules() -> None:
    if MBO_RULES_JSON.is_file():
        rules = load_rule_json(MBO_RULES_JSON)
        triaged = triage_rules(rules)
        categories = {t.category for t in triaged}
        assert "skip" in categories
        assert "shacl_candidate" in categories

    _, twin_idx = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="flat.ttl")
    triaged_win = triage_rules([SAMPLE_WINDOW_RULE])[0]
    assert triaged_win.category == "shacl_candidate"

    bundle = scout_patterns(triaged_win, twin_idx, top_k=2)
    assert bundle.matches
    assert "EscapeWindow" in bundle.matches[0].patternCard.classLabel
