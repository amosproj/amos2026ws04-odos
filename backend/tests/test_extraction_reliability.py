"""Reliability of one extraction across German law, EU legislation and technical standards: the local repair of
quotation marks in the model's answer, the honest status of every part, coverage by category and numbers that are no
values. Every document is invented (standards: numbers beginning with 99, years from 2060); no test calls Bedrock."""

import copy
import json

import pytest

from odos.llm import model_output
from odos.llm.bedrock import BedrockConfig, BedrockResponse, BedrockUnavailableError
from odos.llm.extraction.request_context import RESPONSE_ACTIONS
from odos.llm.model_output import OutputParseError, parse_model_output
from odos.rule_json.source_text import SourceText, coverage, quantities, stated_quantities
from odos.rule_json.model import Source
from odos.llm.extraction.runner import extract_document
from technical_standard_synthetic import INFORMATIVE, NORMATIVE_ANNEX, NOTE, REQUIREMENT, TABLE, standard_legal_json
from test_rule_extraction import ABS1, ABS2, LEGAL, MODEL, SATZ1, answer, model_rule

PAR1, PAR2 = "doc/teil-1/par-1", "doc/teil-1/par-2"


def ascii_closed(rules: list[dict], closing: str = "“") -> str:
    """The answer as a model writes it when it closes a quotation of the source with an ASCII quote."""
    return json.dumps({"rules": rules}, ensure_ascii=False).replace(closing, '"')


# ── quotation-mark repair ─────────────────────────────────────────────────────────────────────────────────────────────


def test_strict_json_is_never_touched_also_with_escaped_quotes_and_open_quotations():
    for text in ['{"rules": [{"summary": "Er sagte \\"Halt\\" und ging."}]}',
                 '{"rules": [{"summary": "„Wartungszugang"}]}',  # valid: the string simply ends inside the quotation
                 '{"rules": [{"summary": "Die „Tür“ ist offen."}]}']:
        parsed = parse_model_output(text)
        assert parsed.mode == "exact" and parsed.repairs == [] and parsed.rules == json.loads(text)["rules"]


@pytest.mark.parametrize("opening, closing, text", [
    ("„", "“", "Der „Wartungszugang“ muss frei bleiben."),  # German
    ("“", "”", "The “exit door” shall open outwards."),  # English (EU legislation, technical standards)
])
def test_an_ascii_quote_closing_an_open_quotation_is_repaired_locally(opening, closing, text):
    raw = ascii_closed([{"summary": text, "id": "a"}], closing)
    with pytest.raises(json.JSONDecodeError):
        json.loads(raw)
    parsed = parse_model_output(raw)
    assert parsed.rules == [{"summary": text, "id": "a"}]  # only the mark changes; nothing is added or removed
    [repair] = parsed.repairs
    assert (repair["from"], repair["to"], raw[repair["position"]]) == ('"', closing, '"')
    assert repair["line"] == 1 and repair["column"] == repair["position"] + 1
    assert parsed.notes == ["1 quotation mark(s) repaired"]


def test_escaped_quotes_in_a_repaired_string_stay_as_they_are():
    raw = '{"rules": [{"summary": "Er sagte \\"Halt\\" vor dem „Tor" und ging."}]}'
    parsed = parse_model_output(raw)
    assert parsed.rules[0]["summary"] == 'Er sagte "Halt" vor dem „Tor“ und ging.'
    assert len(parsed.repairs) == 1


def test_several_defects_are_repaired_one_by_one_in_order():
    german = {"summary": "Der „Zugang“ und der „Ausgang“.", "description": "Die „Notleiter“ ist rot."}
    english = {"summary": "The “gate” and the “door”."}
    raw = ('{"rules": [' + json.dumps(german, ensure_ascii=False).replace("“", '"') + ", "
           + json.dumps(english, ensure_ascii=False).replace("”", '"') + "]}")
    rules = [german, english]
    parsed = parse_model_output(raw)
    assert parsed.rules == rules
    assert [r["to"] for r in parsed.repairs] == ["“", "“", "“", "”", "”"]
    assert [r["position"] for r in parsed.repairs] == sorted(r["position"] for r in parsed.repairs)


def test_a_repaired_answer_with_text_around_it_is_still_embedded():
    raw = "Here are the rules:\n" + ascii_closed([{"summary": "Der „Zugang“ bleibt frei."}]) + "\nDone."
    parsed = parse_model_output(raw)
    assert parsed.mode == "embedded" and len(parsed.repairs) == 1
    assert parsed.notes[-1] == "1 quotation mark(s) repaired"


@pytest.mark.parametrize("raw", [
    '{"rules": [{"summary": "a "quoted" word"}]}',  # an ASCII quotation: which quote ends the string is ambiguous
    '{"rules": [{"summary": "Der Zugang" "id": "x"}]}',  # a missing comma, no quotation open
    '{"rules": [{"summary": "ok"} {"summary": "ok"}]}',  # a missing comma between records
    '{"rules": [{"summary": "Der „Zugang“ und" ist frei"}]}',  # the quotation is closed already
    "not JSON at all",
])
def test_other_defects_are_not_repaired(raw):
    with pytest.raises(OutputParseError) as caught:
        parse_model_output(raw)
    assert caught.value.repairs == []


def test_an_escaped_opening_mark_counts_only_once_decoded():
    # the decoder sees the escape, not the character: the string body holds "„", so nothing is open
    with pytest.raises(OutputParseError) as caught:
        parse_model_output('{"rules": [{"summary": "Der \\u201eZugang" ist frei"}]}')
    assert caught.value.repairs == []


def test_repairs_are_bounded_and_an_unreadable_answer_keeps_what_was_repaired(monkeypatch):
    monkeypatch.setattr(model_output, "MAX_QUOTE_REPAIRS", 2)
    raw = ascii_closed([{"id": str(i), "summary": f"Der „Zugang {i}“ bleibt frei."} for i in range(3)])
    with pytest.raises(OutputParseError) as caught:
        parse_model_output(raw)
    assert len(caught.value.repairs) == 2
    assert [r["id"] for r in caught.value.salvaged] == ["0", "1"]  # the repaired records before the defect
    assert "Zugang" not in str(caught.value)  # the message carries the position, never the text


# ── what became of each answer ────────────────────────────────────────────────────────────────────────────────────────


class Answers:
    """Returns the given responses in order (a str is an answer with end_turn)."""

    def __init__(self, *answers):
        self.config, self.answers, self.calls = BedrockConfig(), list(answers), 0

    def converse(self, system, user, **kwargs):
        self.calls += 1
        value = self.answers.pop(0)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, BedrockResponse):
            return value
        return BedrockResponse(value if isinstance(value, str) else json.dumps(value), "end_turn", 100, 50, 1, MODEL)


def part_report(answer_text, accept_partial=False):
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(answer_text), element_ids=[ABS1], max_model_calls=1,
                              accept_partial=accept_partial)
    return result, result.report["chunks"][0]


def quoted_rule():
    rule = model_rule()
    rule["text"] = "Gebäude halten den „Grenzabstand“ ein."
    return rule


def body(*rules):
    return json.loads(answer(*rules).text)


def test_a_repaired_answer_is_complete_and_its_records_go_through_all_checks():
    raw = json.dumps(body(quoted_rule()), ensure_ascii=False).replace("“", '"')
    result, part = part_report(raw)
    assert part["response"] == "repaired" and part["report"]["quoteRepairs"] == 1
    assert result.generation["modelOutput"]["partial"] is False
    assert [r["text"] for r in result.rules] == ["Gebäude halten den „Grenzabstand“ ein."]
    assert part["report"]["rounds"][0]["rawResponse"] == raw  # the raw answer is kept


def test_answer_states_are_distinguished():
    valid = json.dumps(body(model_rule()))
    broken = valid[:-2] + ', {"id": "x", "text": "a "b" c"}]}'
    cases = {"complete": valid, "empty": {"rules": []}, "partially_recovered": broken, "unreadable": "no JSON",
             "truncated": BedrockResponse(valid[:40], "max_tokens", 100, 8000, 1, MODEL)}
    for state, text in cases.items():  # complete records before a defect are used only when partial answers are accepted
        result, part = part_report(text, accept_partial=True)
        assert part["response"] == state, state
        assert result.generation["modelOutput"]["partial"] is (state not in ("complete", "empty")), state
    assert len(part_report(broken, accept_partial=True)[0].rules) == 1  # recovered records are kept
    assert part_report(broken)[1]["response"] == "unreadable"  # by default a fragment is not used


def other_rule():
    rule = model_rule("other", PAR2 + "/abs-1", None)
    rule["text"] = "Anderer Text."
    return rule


def test_a_lost_answer_makes_the_extraction_incomplete_and_says_what_to_do():
    result = extract_document(copy.deepcopy(LEGAL), client=Answers("no JSON", {"rules": []}), max_workers=1)
    report, status = result.report, result.generation["extractionStatus"]
    assert report["partial"] is True and report["integration"]["failedChunks"] == [PAR1]
    assert (status["complete"], status["failed"], status["partial"], status["empty"]) == (False, 1, 0, 1)
    lost, empty = status["parts"]
    assert (lost["status"], lost["response"], lost["actionRequired"]) == ("failed", "unreadable", RESPONSE_ACTIONS["unreadable"])
    assert (empty["status"], empty["response"]) == ("completed", "empty") and "actionRequired" not in empty


def test_a_partly_recovered_answer_keeps_its_records_and_is_no_success():
    valid = json.dumps(body(model_rule()))
    result = extract_document(copy.deepcopy(LEGAL), max_workers=1, accept_partial=True,
                              client=Answers(valid[:-2] + ', {"id": "x", "text": "a "b" c"}]}', body(other_rule())))
    status = result.generation["extractionStatus"]
    assert [p["status"] for p in status["parts"]] == ["partial", "completed"]
    assert status["parts"][0]["ruleCount"] == 1 and len(result.rules) == 2
    assert status["complete"] is False


def test_a_repaired_part_is_complete_and_named():
    raw = json.dumps(body(quoted_rule()), ensure_ascii=False).replace("“", '"')
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(raw, body(other_rule())), max_workers=1)
    status = result.generation["extractionStatus"]
    assert status["complete"] is True and status["repaired"] == 1
    assert "repaired" in status["parts"][0]["notice"] and "actionRequired" not in status["parts"][0]


def test_a_failed_request_is_its_own_state():
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(BedrockUnavailableError("offline"), body(other_rule())),
                              max_workers=1)
    part = result.generation["extractionStatus"]["parts"][0]
    assert (part["status"], part["response"], part["actionRequired"]) == ("failed", "request_failed", RESPONSE_ACTIONS["request_failed"])


# ── coverage by category ──────────────────────────────────────────────────────────────────────────────────────────────


def uncited(document: dict, rules=()) -> dict[str, str]:
    found = coverage(list(rules), SourceText.of(document))
    return {u["id"]: u["category"] for u in found["uncitedNormative"]}


def test_german_law_text_worded_as_a_rule_is_listed_when_no_record_cites_it():
    assert set(uncited(LEGAL)) == {ABS1 + "/satz-1", ABS2}  # "müssen", "kann"; not "Anderer Text."
    assert set(uncited(LEGAL, [[Source(ABS1, SATZ1)]])) == {ABS2}


EU = {"schemaVersion": "2.0", "id": "demo-eu", "title": "Invented Regulation on Signal Lamps", "documentType": "eu_regulation",
      "legalSystem": "eu", "language": "en", "structure": [
          {"id": "doc/art-1", "type": "article", "marker": "Article 1", "number": "1", "title": "Scope", "children": [
              {"id": "doc/art-1/par-1", "type": "paragraph", "text": "This Regulation applies to signal lamps."}]},
          {"id": "doc/art-2", "type": "article", "marker": "Article 2", "number": "2", "title": "Requirements", "children": [
              {"id": "doc/art-2/par-1", "type": "paragraph", "text": "Signal lamps shall emit at least 40 lx."},
              {"id": "doc/art-2/par-2", "type": "paragraph", "text": "The Commission reviewed the market in 2061."},
              {"id": "doc/art-2/note-1", "type": "note", "text": "Lamps should be green."}]}]}


def test_eu_legislation_notes_and_narrative_text_are_not_uncited_requirements():
    assert uncited(EU) == {"doc/art-1/par-1": "provision", "doc/art-2/par-1": "provision"}
    categories = coverage([], SourceText.of(EU))["byCategory"]
    assert categories == {"provision": {"units": 3, "cited": 0}, "informative": {"units": 1, "cited": 0}}


def test_technical_standard_categories_come_from_the_structure_not_from_clause_numbers(tmp_path):
    document = standard_legal_json(tmp_path)
    found = coverage([], SourceText.of(document))
    category = {u["id"]: u["category"] for u in found["uncitedSentences"]}
    of = lambda element: {c for u, c in category.items() if u.startswith(element)}  # noqa: E731
    assert of(NOTE) == of(INFORMATIVE) == {"informative"} and of(TABLE) == {"table"}
    assert of(REQUIREMENT) == of(NORMATIVE_ANNEX) == {"provision"}
    normative = {u["id"] for u in found["uncitedNormative"]}
    assert any(u.startswith(REQUIREMENT) for u in normative) and any(u.startswith(TABLE) for u in normative)
    assert any(u.startswith(NORMATIVE_ANNEX) for u in normative)
    assert not any(u.startswith((NOTE, INFORMATIVE)) for u in normative)  # "sollte" in an informative annex


# ── numbers that are no values ────────────────────────────────────────────────────────────────────────────────────────


def test_a_section_number_after_referring_words_is_no_value_in_either_language():
    sections = frozenset({"3.1", "4.2"})
    assert quantities("Ein Quirlophon im Sinne von 3.1 hat ein Glimmrad.", "de", sections) == []
    assert quantities("A lamp as defined in 4.2 is green.", "en", sections) == []
    assert [q.value for q in quantities("Ein Quirlophon im Sinne von 3.1 hat ein Glimmrad.", "de")] == [3.1]  # not a section


def test_a_value_equal_to_a_section_number_stays_a_value_without_referring_words():
    sections = frozenset({"3.1", "0.5"})
    assert [q.value for q in quantities("Der Faktor beträgt 3,1.", "de", sections)] == [3.1]
    assert [q.value for q in quantities("The factor shall be 3.1.", "en", sections)] == [3.1]
    assert [q.value for q in quantities("Der Beiwert 0,5 gilt.", "de", sections)] == [0.5]


def test_a_unit_conversion_is_no_threshold_but_a_compared_or_required_value_is():
    assert stated_quantities("0,87 m entsprechen 870 mm.", "de") == []
    assert stated_quantities("0.87 m correspond to 870 mm.", "en") == []
    assert len(stated_quantities("Die Höhe muss mindestens 0,87 m (870 mm) betragen.", "de")) == 2
    assert len(stated_quantities("The height shall be at least 0.87 m (870 mm).", "en")) == 2
    assert len(stated_quantities("0,87 m und 900 mm.", "de")) == 2  # not the same quantity
    assert len(stated_quantities("Die Stufe ist 0,87 m breit. Der Steg ist 870 mm breit.", "de")) == 2  # two sentences


