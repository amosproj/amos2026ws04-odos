"""Which object of a reply is the answer (defects D1 and D2 of the benchmark of 2026-12-03).

A model that reasons before it answers puts prose around the JSON. The shapes below are the ones the benchmark answers
had, with invented content: a number pair in the prose, a quoted piece of logic, a draft followed by the answer the model
means, and an answer with a quotation closed by an ASCII quote. No request is sent."""

from __future__ import annotations

import json

import pytest

from odos.llm.model_output import OutputParseError, json_objects, parse_model_output
from odos.rule_json import model
from odos.llm.extraction import verification
from odos.llm.extraction.runner import extract_document
from .test_v3_extraction import LEGAL, Fake, answers_by_part


def answer(*ids: str) -> dict:
    return {"entities": {"stair": {"label": "Stair"}}, "facts": {"stair.width": {"label": "Width", "type": "quantity", "unit": "mm"}},
            "rules": [{"id": i, "text": f"Rule {i}"} for i in ids]}


def fenced(value) -> str:
    return "```json\n" + (value if isinstance(value, str) else json.dumps(value, indent=2)) + "\n```"


PROSE = "**c-5.2.1:** each step: h in [145, 195] mm.\n\nI will use `{\"op\": \"not\", …}` for the second sentence.\n\n"


# ── extraction and correction answers ─────────────────────────────────────────────────────────────────────────────────
def test_a_number_pair_in_the_prose_is_not_the_answer():
    text = PROSE + fenced(answer("r-1", "r-2", "r-3"))
    parsed = parse_model_output(text)
    assert [r["id"] for r in parsed.rules] == ["r-1", "r-2", "r-3"] and parsed.mode == "embedded"
    assert parsed.data["facts"] and parsed.ignored_chars > len(PROSE)


def test_the_answer_behind_the_prose_gets_the_quotation_mark_repair():
    body = json.dumps(answer("r-1", "r-2"), indent=2, ensure_ascii=False).replace("Rule r-1", "Zweck „Wartungszugang\"; sonst nicht")
    parsed = parse_model_output(PROSE + fenced(body))
    assert [r["id"] for r in parsed.rules] == ["r-1", "r-2"] and len(parsed.repairs) == 1
    assert parsed.rules[0]["text"] == "Zweck „Wartungszugang“; sonst nicht"


def test_of_a_draft_and_a_revised_answer_the_revised_one_is_read():
    text = "Plan.\n\n" + fenced(answer("draft-1", "draft-2")) + "\n\nWait, I need to reconsider.\n\n" + json.dumps(answer("final-1", "final-2"))
    parsed = parse_model_output(text)
    assert [r["id"] for r in parsed.rules] == ["final-1", "final-2"] and parsed.answer_objects == 2
    assert any("2 answer objects" in note for note in parsed.notes)


def test_a_broken_answer_is_unreadable_and_no_piece_of_it_is_taken_for_the_answer():
    body = json.dumps(answer("r-1", "r-2", "r-3"), indent=2).replace('"id": "r-3"', '"id" "r-3"')
    with pytest.raises(OutputParseError) as caught:
        parse_model_output(PROSE + fenced(body))
    assert [r["id"] for r in caught.value.salvaged] == ["r-1", "r-2"] and caught.value.line is not None


def test_a_broken_revised_answer_is_not_replaced_by_the_draft_before_it():
    broken = json.dumps(answer("final-1", "final-2"), indent=2).replace('"id": "final-2"', '"id" "final-2"')
    text = fenced(answer("draft-1")) + "\n\nLet me correct that.\n\n" + fenced(broken)
    with pytest.raises(OutputParseError) as caught:
        parse_model_output(text)
    assert [r["id"] for r in caught.value.salvaged] == ["final-1"]


def test_a_complete_answer_after_a_broken_draft_is_read():
    broken = json.dumps(answer("draft-1", "draft-2"), indent=2).replace('"id": "draft-2"', '"id" "draft-2"')
    text = fenced(broken) + "\n\nThat was malformed. Final:\n\n" + fenced(answer("final-1"))
    parsed = parse_model_output(text)
    assert [r["id"] for r in parsed.rules] == ["final-1"] and parsed.answer_objects == 1


@pytest.mark.parametrize("text", ['[{"id": "r-1"}]', '{"entities": {}}', "no json at all", PROSE])
def test_only_an_object_with_a_rules_list_is_an_answer(text):
    with pytest.raises(OutputParseError):
        parse_model_output(text)


def test_an_exact_answer_and_a_fenced_one_are_read_as_before():
    for text in (json.dumps(answer("r-1")), fenced(answer("r-1"))):
        parsed = parse_model_output(text)
        assert parsed.mode == "exact" and [r["id"] for r in parsed.rules] == ["r-1"] and parsed.answer_objects == 1


def test_a_correction_answer_with_quoted_logic_before_it_is_read():
    patch = {"rules": [{"id": "r-1", "text": "corrected"}], "unchanged": ["r-2"]}
    text = "Looking at rule #0: the `lookup` needs `{\"fact\": \"stair.width\"}`, not a bare name.\n\n" + fenced(patch)
    parsed = parse_model_output(text)
    assert parsed.rules == patch["rules"] and parsed.data["unchanged"] == ["r-2"]


def test_json_objects_lists_the_outermost_objects_in_order():
    text = 'a {"x": {"y": 1}} b {broken c {"z": 2}'
    assert [value for _, _, value in json_objects(text)] == [{"x": {"y": 1}}, {"z": 2}]


# ── the whole part: an answer that cannot be read is repaired, never reported as complete ────────────────────────────
def test_a_part_whose_answer_object_is_broken_is_sent_back_for_repair():
    answers = answers_by_part()
    good = answers["doc/c-5"]
    broken = json.dumps(good, indent=2, ensure_ascii=False).replace('"rules": [', '"rules": [ {"id": oops},', 1)
    answers["doc/c-5"] = ["Each step: h in [145, 195] mm.\n\n" + fenced(broken), good]
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1, max_model_calls=3)
    part = next(c for c in result.report["chunks"] if c["targetId"] == "doc/c-5")
    assert [r["mode"] for r in part["report"]["rounds"]][:2] == ["initial", "json_repair"]
    assert "parseError" in part["report"]["rounds"][0] and part["status"] == "completed"
    assert sum(model.within(model.primary_elements(r)[0], "doc/c-5") for r in result.rules) == len(good["rules"])


def test_a_part_whose_only_answer_is_broken_is_unreadable_with_one_call():
    answers = answers_by_part()
    broken = json.dumps(answers["doc/c-5"], indent=2, ensure_ascii=False).replace('"rules": [', '"rules": [ {"id": oops},', 1)
    answers["doc/c-5"] = "Each step: h in [145, 195] mm.\n\n" + fenced(broken)
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    part = next(c for c in result.report["chunks"] if c["targetId"] == "doc/c-5")
    assert part["response"] == "unreadable" and result.report["outcome"] == "incomplete"


def test_the_revised_answer_of_a_part_is_the_one_that_is_kept():
    answers = answers_by_part()
    good = answers["doc/c-5"]
    draft = {**good, "rules": good["rules"][:1]}
    answers["doc/c-5"] = "Plan.\n\n" + fenced(draft) + "\n\nWait, that misses rules. Final answer:\n\n" + fenced(good)
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    part = next(c for c in result.report["chunks"] if c["targetId"] == "doc/c-5")
    assert part["report"]["rounds"][0]["answerObjects"] == 2
    assert sum(model.within(model.primary_elements(r)[0], "doc/c-5") for r in result.rules) == len(good["rules"])


# ── source-check answers ──────────────────────────────────────────────────────────────────────────────────────────────
FINDING = {"rule": "r-1", "defect": "missing_condition", "quote": "only where a wall exists", "path": "when", "explain": "x"}


@pytest.mark.parametrize("wrap", [fenced, json.dumps])
def test_a_source_check_that_quotes_logic_before_its_findings_is_read(wrap):
    text = "**r-1**: the `when` is `{\"op\": \"not\", \"args\": [{\"fact\": \"a.b\"}]}`, which is too wide.\n\n" + wrap({"findings": [FINDING]})
    assert verification.parse(text) == [FINDING]


def test_the_last_findings_object_is_the_answer_of_a_source_check():
    text = fenced({"findings": []}) + "\n\nOn a second reading:\n\n" + fenced({"findings": [FINDING]})
    assert verification.parse(text) == [FINDING]


def test_a_source_check_with_a_quotation_closed_by_an_ascii_quote_is_read():
    body = json.dumps({"findings": [FINDING]}, ensure_ascii=False).replace("only where a wall exists", "Die Bedingung „geschlossene Wand\" muss nachgewiesen sein")
    findings = verification.parse("Reading the rules.\n\n" + fenced(body))
    assert findings and findings[0]["quote"] == "Die Bedingung „geschlossene Wand“ muss nachgewiesen sein"


@pytest.mark.parametrize("text", ["no json", '{"rules": []}', "see `{\"op\": \"not\"}` above", '{"findings": "none"}'])
def test_a_reply_without_a_findings_list_is_still_no_source_check(text):
    assert verification.parse(text) is None
