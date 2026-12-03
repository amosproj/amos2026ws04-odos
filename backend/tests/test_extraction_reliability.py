"""Reliability of one extraction across German law, EU legislation and technical standards: the local repair of
quotation marks in the model's answer, the honest status of every part, coverage by category, numbers that are no
values, related records, scope provisions, prompt v8 and offline reprocessing. Every document is invented (standards:
numbers beginning with 99, years from 2060); no test calls Bedrock."""

import copy
import json
import logging

import pytest

from odos.cli import main
from odos.llm import model_output
from odos.llm.bedrock import BedrockConfig, BedrockResponse, BedrockUnavailableError
from odos.llm.document_extraction import RESPONSE_ACTIONS, extract_document
from odos.llm.extraction_workflow import extract_rules_workflow
from odos.llm.model_output import OutputParseError, parse_model_output
from odos.llm.profiles import PROMPT_VERSION
from odos.llm.reprocess import StoredRunMismatch, reprocess
from odos.llm.rule_checks import check_rule_set
from odos.llm.rule_extraction import build_system_prompt, rule_validator
from odos.llm.source_checks import SourceText, check_scope, coverage, quantities, stated_quantities
from technical_standard_synthetic import INFORMATIVE, NORMATIVE_ANNEX, NOTE, REQUIREMENT, TABLE, standard_legal_json
from test_rule_extraction import ABS1, ABS2, LEGAL, MODEL, model_rule

PAR1, PAR2 = "doc/teil-1/par-1", "doc/teil-1/par-2"
SECRET_WORD = "Grenzabstandsgeheimnis"  # stands for document text: never in a log line


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("ODOS_RULE_EXTRACTION_ARCHIVE_DIR", raising=False)
    monkeypatch.delenv("ODOS_RULE_EXTRACTION_REPORT_DIR", raising=False)
    monkeypatch.setattr("odos.llm.document_extraction.MAX_PARALLEL_CHUNKS", 1)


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


def workflow(answer):
    return extract_rules_workflow(copy.deepcopy(LEGAL), client=Answers(answer), element_ids=[ABS1], max_model_calls=1)


def quoted_rule():
    return model_rule(classification={"type": "obligation", "summary": "Gebäude halten den „Grenzabstand“ ein."})


def test_a_repaired_answer_is_complete_and_its_records_go_through_all_checks():
    result = workflow(ascii_closed([quoted_rule()]))
    assert result.report["response"] == "repaired" and result.report["quoteRepairs"] == 1
    assert result.generation["modelOutput"]["partial"] is False
    assert result.generation["modelOutput"]["response"] == "repaired"
    assert [r["classification"]["summary"] for r in result.rules] == ["Gebäude halten den „Grenzabstand“ ein."]
    assert result.report["rounds"][0]["quoteRepairs"][0]["to"] == "“"
    assert result.report["rounds"][0]["rawResponse"] == ascii_closed([quoted_rule()])  # the raw answer is kept
    assert result.rules[0]["source"]["documentId"] == "demo"  # provenance still comes from the Legal JSON


def test_answer_states_are_distinguished():
    valid = json.dumps({"rules": [model_rule()]})
    broken = valid[:-2] + ', {"id": "x", "summary": "a "b" c"}]}'
    cases = {"complete": valid, "empty": {"rules": []}, "partially_recovered": broken, "unreadable": "no JSON",
             "truncated": BedrockResponse(valid[:40], "max_tokens", 100, 8000, 1, MODEL)}
    for state, answer in cases.items():
        result = workflow(answer)
        assert result.report["response"] == state, state
        assert result.generation["modelOutput"]["partial"] is (state not in ("complete", "empty")), state
    assert len(workflow(broken).rules) == 1  # recovered records are kept


def test_the_log_names_the_answer_by_hash_and_never_its_text(caplog):
    rule = quoted_rule()
    rule["classification"]["summary"] += f" {SECRET_WORD}"
    with caplog.at_level(logging.WARNING, logger="odos.llm.extraction_workflow"):
        workflow(ascii_closed([rule]))
        workflow('{"rules": [{"summary": "a "' + SECRET_WORD + '" c"}]}')
    messages = [r.getMessage() for r in caplog.records]
    assert any("quotation mark(s)" in m for m in messages) and any("records kept" in m for m in messages)
    assert all(SECRET_WORD not in m and "Grenzabstand" not in m for m in messages)
    assert all("sha256" in m for m in messages)


def other_rule():
    rule = model_rule(id="other")
    rule["source"]["elements"] = [{"elementId": PAR2 + "/abs-1", "role": "primary"}]
    rule["classification"]["summary"] = "Anderer Text."
    return rule


def test_a_lost_answer_makes_the_extraction_incomplete_and_says_what_to_do():
    result = extract_document(copy.deepcopy(LEGAL), client=Answers("no JSON", {"rules": []}))
    report, status = result.report, result.generation["extractionStatus"]
    assert report["outcome"] == "incomplete" and report["partial"] is True
    assert report["integration"]["failedChunks"] == [PAR1] and report["integration"]["emptyChunks"] == [PAR2]
    assert (status["complete"], status["failed"], status["partial"], status["empty"]) == (False, 1, 0, 1)
    lost, empty = status["parts"]
    assert (lost["status"], lost["response"], lost["actionRequired"]) == ("failed", "unreadable", RESPONSE_ACTIONS["unreadable"])
    assert (empty["status"], empty["response"]) == ("completed", "empty") and "actionRequired" not in empty
    assert report["extractionStatus"] == status


def test_a_partly_recovered_answer_keeps_its_records_and_is_no_success():
    valid = json.dumps({"rules": [model_rule()]})
    result = extract_document(copy.deepcopy(LEGAL),
                              client=Answers(valid[:-2] + ', {"id": "x", "summary": "a "b" c"}]}', {"rules": [other_rule()]}))
    status = result.generation["extractionStatus"]
    assert [p["status"] for p in status["parts"]] == ["partial", "completed"]
    assert status["parts"][0]["ruleCount"] == 1 and len(result.rules) == 2
    assert result.report["outcome"] == "incomplete" and status["complete"] is False


def test_a_repaired_part_is_complete_and_named():
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(ascii_closed([quoted_rule()]), {"rules": [other_rule()]}))
    status = result.generation["extractionStatus"]
    assert status["complete"] is True and status["repaired"] == 1
    assert result.report["integration"]["repairedChunks"] == [PAR1]
    assert result.report["outcome"] != "incomplete"
    assert "repaired" in status["parts"][0]["notice"] and "actionRequired" not in status["parts"][0]


def test_a_failed_request_is_its_own_state():
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(BedrockUnavailableError("offline"), {"rules": [other_rule()]}))
    part = result.generation["extractionStatus"]["parts"][0]
    assert (part["status"], part["response"], part["actionRequired"]) == ("failed", "request_failed", RESPONSE_ACTIONS["request_failed"])
    assert result.report["outcome"] == "incomplete"


# ── coverage by category ──────────────────────────────────────────────────────────────────────────────────────────────


def uncited(document: dict, rules=()) -> dict[str, str]:
    found = coverage(list(rules), SourceText.of(document))
    return {u["id"]: u["category"] for u in found["uncitedNormative"]}


def test_german_law_text_worded_as_a_rule_is_listed_when_no_record_cites_it():
    assert set(uncited(LEGAL)) == {ABS1 + "/satz-1", ABS2}  # "müssen", "kann"; not "Anderer Text."
    assert set(uncited(LEGAL, [model_rule()])) == {ABS2}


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


# ── related records, never merged ─────────────────────────────────────────────────────────────────────────────────────


def record(rule_id, primary, fact, value=3, context=(), exceptions=None, entity="Gebäude"):
    rule = model_rule(id=rule_id, applicability={"targets": [{"entity": entity}]},
                      requirements=[{"kind": "numeric", "fact": fact, "operator": ">=", "value": value, "unit": "m"}])
    rule["source"]["elements"] = [{"elementId": primary, "role": "primary"},
                                  *({"elementId": c, "role": "context"} for c in context)]
    if exceptions:
        rule["exceptions"] = exceptions
    return rule


def flags_of(*rules):
    kept, duplicates, flags = check_rule_set([copy.deepcopy(r) for r in rules])
    assert len(kept) == len(rules) and not duplicates  # nothing is merged or dropped
    return {rule_id: " ".join(notes) for rule_id, notes in flags.items()}


def test_a_requirement_restated_by_a_referenced_annex_is_flagged_on_both_records():
    flags = flags_of(record("clause", "doc/c-5/txt-1", "tread_depth", 3, context=["doc/annex-a/tab-1"]),
                     record("annex", "doc/annex-a/tab-1", "depth_of_tread", 3000 / 1000))
    assert "possibly the same requirement as rule 'annex'" in flags["clause"]
    assert "possibly the same requirement as rule 'clause'" in flags["annex"]


def test_equal_constants_alone_are_no_equivalence():
    assert flags_of(record("a", "doc/c-5/txt-1", "width"), record("b", "doc/c-6/txt-1", "height")) == {}  # not linked
    linked = flags_of(record("a", "doc/c-5/txt-1", "width", context=["doc/c-6/txt-1"]),
                      record("b", "doc/c-6/txt-1", "height", value=4))
    assert linked == {}  # linked, but another requirement
    shared = flags_of(record("a", "doc/c-5/txt-1", "width"),
                      record("b", "doc/c-5/txt-1", "height", exceptions=[{"kind": "exception", "description": "Garagen.",
                                                                         "effect": "disapplies_rule"}]))
    assert shared == {}  # one source, two requirements with the same constant


def test_a_requirement_split_from_its_exception_is_flagged():
    exception = {"kind": "exception", "description": "Das gilt nicht für Garagen.", "effect": "disapplies_rule",
                 "condition": {"kind": "comparison", "fact": "is_garage", "operator": "==", "value": True, "valueType": "boolean"}}
    flags = flags_of(record("main", ABS1, "distance"), record("with-exception", ABS1, "distance", exceptions=[exception]))
    assert "other exceptions" in flags["main"] and "other exceptions" in flags["with-exception"]


def test_an_alternative_evaluated_as_a_duty_of_its_own_is_flagged():
    alternative = {"kind": "alternative", "description": "Alternativ genügt eine Brandwand.", "effect": "adds_alternative",
                   "requirements": [{"kind": "text", "fact": "has_firewall", "operator": "==", "value": True}]}
    duty = model_rule(id="firewall", requirements=[{"kind": "text", "fact": "has_firewall", "operator": "==", "value": True}])
    flags = flags_of(record("distance", ABS1, "distance", exceptions=[alternative]), duty)
    assert "allows only as an alternative" in flags["firewall"] and "distance" not in flags


# ── scope is no prohibition ───────────────────────────────────────────────────────────────────────────────────────────


GERMAN = {"schemaVersion": "2.0", "id": "demo-law", "title": "Erfundenes Anlagengesetz", "documentType": "de_legislation",
          "legalSystem": "de", "language": "de", "structure": [
              {"id": "doc/par-1", "type": "section", "marker": "§ 1", "number": "1", "title": "Anwendungsbereich", "children": [
                  {"id": "doc/par-1/abs-1", "type": "subsection", "text": "Dieses Gesetz gilt für Pavillons."},
                  {"id": "doc/par-1/abs-2", "type": "subsection", "text": "Es gilt nicht für Zelte."}]},
              {"id": "doc/par-5", "type": "section", "marker": "§ 5", "number": "5", "title": "Abstand", "children": [
                  {"id": "doc/par-5/abs-1", "type": "subsection", "text": "Pavillons müssen 3 m Abstand halten."}]}]}


def typed(rule_id, kind, element, **extra):
    return {"id": rule_id, "classification": {"type": kind}, "source": {"elements": [{"elementId": element, "role": "primary"}]}, **extra}


def test_a_scope_exclusion_written_as_a_prohibition_is_flagged_in_every_document_type(tmp_path):
    flags = check_scope([typed("tents", "prohibition", "doc/par-1/abs-2"), typed("scope", "definition", "doc/par-1/abs-1"),
                         typed("distance", "obligation", "doc/par-5/abs-1")], GERMAN)
    assert list(flags) == ["tents"] and "no prohibition" in flags["tents"][0] and "scopeExclusions" in flags["tents"][0]
    assert list(check_scope([typed("lamps", "obligation", "doc/art-1/par-1")], EU)) == ["lamps"]
    standard = standard_legal_json(tmp_path)
    scope_clause = next(n for n in standard["structure"] if (n.get("title") or "").startswith("Anwendungsbereich"))
    element = scope_clause["children"][0]["id"] if scope_clause.get("children") else scope_clause["id"]
    assert list(check_scope([typed("s", "prohibition", element), typed("r", "obligation", REQUIREMENT)], standard)) == ["s"]


def test_a_rule_that_only_cites_the_scope_as_context_is_not_flagged():
    rule = typed("distance", "obligation", "doc/par-5/abs-1")
    rule["source"]["elements"].append({"elementId": "doc/par-1/abs-1", "role": "context"})
    assert check_scope([rule], GERMAN) == {}


# ── prompt v8 ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_prompt_v8_states_the_new_rules_for_every_document_type(tmp_path):
    assert PROMPT_VERSION == "8"
    for document in (LEGAL, EU, standard_legal_json(tmp_path)):
        system = build_system_prompt(document)
        assert 'write every other double quote as \\"' in system
        assert "an exclusion from that scope is never a `prohibition`" in system
        assert "`applicability.scopeExclusions`" in system and "never assumed false or met" in system
        assert "adds_alternative" in system


# ── offline reprocessing ──────────────────────────────────────────────────────────────────────────────────────────────


def stored_run(*answers):
    result = extract_document(copy.deepcopy(LEGAL), client=Answers(*answers))
    return json.loads(json.dumps(result.report)), json.loads(json.dumps(result.generation))


def test_reprocessing_parses_the_stored_answers_again_without_a_request():
    report, generation = stored_run(ascii_closed([quoted_rule()]), {"rules": [other_rule()]})
    for chunk in report["chunks"]:  # as if the answers came from an earlier prompt
        chunk["report"]["promptVersion"] = "7"
    before = json.dumps(report, sort_keys=True)
    result = reprocess(report, copy.deepcopy(LEGAL), generation)
    assert json.dumps(report, sort_keys=True) == before  # the stored run is only read
    assert result.generation["promptVersion"] == "7"  # never relabelled with the current prompt version
    assert {c["report"]["promptVersion"] for c in result.report["chunks"]} == {"7"}
    marker = result.generation["reprocessing"]
    assert marker["modelCalls"] == 0 and marker["storedAnswers"] == 2 and result.report["reprocessing"] == marker
    assert [r["classification"]["summary"] for r in result.rules][0] == "Gebäude halten den „Grenzabstand“ ein."
    assert result.generation["extractionStatus"]["repaired"] == 1


def test_reprocessing_recovers_an_answer_that_was_unreadable_when_it_was_stored():
    report, generation = stored_run({"rules": [model_rule()]}, {"rules": [other_rule()]})
    report["chunks"][0]["report"]["rounds"][0]["rawResponse"] = ascii_closed([quoted_rule()])
    result = reprocess(report, copy.deepcopy(LEGAL), generation)
    assert result.generation["extractionStatus"]["parts"][0]["response"] == "repaired"


def test_reprocessing_refuses_a_document_whose_parts_differ():
    report, generation = stored_run({"rules": [model_rule()]}, {"rules": [other_rule()]})
    with pytest.raises(StoredRunMismatch):
        reprocess(report, EU, generation)
    report["chunks"][0]["targetId"] = PAR2  # the stored answer of one part would be given to another
    with pytest.raises(StoredRunMismatch):
        reprocess(report, copy.deepcopy(LEGAL), generation)
    report, generation = stored_run({"rules": [model_rule()]}, {"rules": [other_rule()]})
    changed = copy.deepcopy(LEGAL)
    changed["structure"][0]["children"][0]["children"][0]["text"] = "Gebäude müssen mindestens 5 m entfernt sein."
    with pytest.raises(StoredRunMismatch, match="not the text its stored answer was given for"):
        reprocess(report, changed, generation)


def test_the_reprocess_command_writes_a_new_artifact_and_never_an_input(tmp_path, capsys):
    report, generation = stored_run(ascii_closed([quoted_rule()]), {"rules": [other_rule()]})
    paths = {name: tmp_path / name for name in ("report.json", "legal.json", "rules.json")}
    for name, data in zip(paths, (report, LEGAL, {"_generation": generation, "rules": []})):
        paths[name].write_text(json.dumps(data))
    originals = {name: p.read_bytes() for name, p in paths.items()}
    out = tmp_path / "again.rules.json"
    assert main(["reprocess-rules", str(paths["report.json"]), str(paths["legal.json"]), "-o", str(out),
                 "--rules", str(paths["rules.json"])]) == 0
    assert "no request sent" in capsys.readouterr().out
    assert json.loads(out.read_text())["_generation"]["reprocessing"]["modelCalls"] == 0
    assert (tmp_path / "again.rules.report.json").is_file()
    for existing in (paths["rules.json"], out):  # an input or an earlier output: nothing is overwritten
        assert main(["reprocess-rules", str(paths["report.json"]), str(paths["legal.json"]), "-o", str(existing)]) == 1
    assert {name: p.read_bytes() for name, p in paths.items()} == originals
    assert "will not overwrite" in capsys.readouterr().err


def test_a_scope_as_a_definition_with_applicability_is_valid_rule_json_without_a_schema_change():
    scope = {"schemaVersion": "2.0", "id": "scope", "source": {"documentId": "demo-law", "elements": [
                 {"elementId": "doc/par-1/abs-1", "role": "primary"}, {"elementId": "doc/par-1/abs-2", "role": "primary"}]},
             "classification": {"type": "definition", "summary": "Das Gesetz gilt für Pavillons, nicht für Zelte."},
             "definition": {"term": "Anwendungsbereich", "text": "Dieses Gesetz gilt für Pavillons. Es gilt nicht für Zelte."},
             "applicability": {"conditions": {"kind": "comparison", "fact": "is_pavilion", "operator": "==", "value": True,
                                               "valueType": "boolean"},
                               "scopeExclusions": [{"kind": "comparison", "fact": "is_tent", "operator": "==", "value": True,
                                                    "valueType": "boolean"}]},
             "review": {"status": "draft"}}
    assert list(rule_validator().iter_errors(scope)) == []
    assert check_scope([scope], GERMAN) == {}
