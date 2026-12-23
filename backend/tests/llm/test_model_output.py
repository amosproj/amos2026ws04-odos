"""Conservative parsing of the model's answer object and the redaction of stored answers. Answers are canned; no test
calls Bedrock. The repair of an unusable answer is tested with the 3.0 extraction (`rule_json_v3`)."""

import json

import pytest

from odos.llm.model_output import OutputParseError, parse_model_output, redact

SECRET_WORD = "Abstandsflächengeheimnis"  # stands for document text: must never reach a message or the log


def record(rule_id="par-1-abs-1", element="doc/par-1/abs-1"):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": "building", "src": [element],
            "text": f"Gebäude halten 3 m Abstand. {SECRET_WORD}",
            "require": {"op": ">=", "args": [{"fact": "building.distance"}, {"value": 3, "unit": "m"}]}}


VALID = json.dumps({"rules": [record()]}, ensure_ascii=False)
# a defect in the second record (an unescaped quote), after one complete record
BROKEN = '{"rules": [' + json.dumps(record(), ensure_ascii=False) + ', {"id": "x", "text": "a "quoted" ' + SECRET_WORD + '"}]}'


# ── parsing ───────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text, mode", [
    (VALID, "exact"),
    ("```json\n" + VALID + "\n```", "exact"),
    ("Hier sind die Regeln:\n" + VALID + "\nIch hoffe, das hilft {sehr}.", "embedded"),
])
def test_valid_json_is_used_as_is_and_surrounding_text_is_ignored(text, mode):
    parsed = parse_model_output(text)
    assert parsed.mode == mode and parsed.rules[0]["id"] == "par-1-abs-1"


def test_a_defect_is_located_without_quoting_the_answer_and_complete_records_are_offered():
    with pytest.raises(OutputParseError) as caught:
        parse_model_output(BROKEN)
    e = caught.value
    assert e.line == 1 and e.column > 0 and "delimiter" in e.reason
    assert SECRET_WORD not in str(e)
    assert [r["id"] for r in e.salvaged] == ["par-1-abs-1"]  # only the complete record before the defect


@pytest.mark.parametrize("text", ['{"result": []}', "keine Regeln", '{"rules": {"a": 1}}', "", json.dumps([record()])])
def test_json_without_an_answer_object_with_a_rules_list_is_not_usable(text):
    with pytest.raises(OutputParseError):
        parse_model_output(text)


@pytest.mark.parametrize("text, read", [
    ('{"rules":[{"id":"a","when":{"in":[1,2]}}}],"unchanged":[]}', {"rules": [{"id": "a", "when": {"in": [1, 2]}}], "unchanged": []}),  # } inside a list
    ('{"rules":[{"id":"a","text":"ein \\" } im Text","when":{"in":[1,2]]}}]}', {"rules": [{"id": "a", "text": 'ein " } im Text', "when": {"in": [1, 2]}}]}),
])
def test_a_closing_bracket_without_a_partner_is_dropped_and_reported(text, read):
    parsed = parse_model_output(text)
    assert parsed.data == read
    [repair] = parsed.repairs
    assert repair["from"] in "]}" and repair["to"] == " " and text[repair["position"]] == repair["from"]
    assert parsed.notes == ["1 unpaired bracket(s) removed"]


def test_a_missing_bracket_is_never_guessed():
    # where it belongs decides what the rule says: here the exception could be the rule's or part of its condition
    with pytest.raises(OutputParseError):
        parse_model_output('{"rules":[{"id":"a","when":{"fact":"x","exceptions":[]}],"unchanged":[]}')


# ── redaction (stored run reports) ────────────────────────────────────────────────────────────────────────────────────


def test_reports_never_contain_keys():
    # Assembled at runtime so no complete credential-shaped literal appears in this source file.
    _bearer = "Bearer " + "abcdefghijklmnopqrstuvwx"           # matches bearer-token branch of _SECRETS
    _absk = "ABSK" + "QmVkcm9ja0FQSUtleS1leGFtcGxlMTIzNDU2"   # Bedrock key format; value decodes to "BedrockAPIKey-example123456"
    _akia = "AKIA" + "ABCDEFGHIJKLMNOP"                        # AWS access-key-ID format; clearly synthetic
    text = " ".join([_bearer, _absk, _akia, "my-own-secret-value"])
    assert redact(text, ("my-own-secret-value",)) == "*** *** *** ***"
