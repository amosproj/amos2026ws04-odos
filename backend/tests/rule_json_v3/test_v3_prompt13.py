"""Prompt version 13 of the Rule JSON 3.0 extraction: read, then formalise.

The prompt's two examples are invented (a bicycle rental and an archive). They are written as the model answers
(`reading`, `forbid`, `exists`), must be valid after the system has turned the write forms into plain 3.0, and must
pass the source-fidelity checks against the text they were written from: an example may not show what a check reports.
No wording of them or of the instructions comes from a document the extraction is measured on; set
`ODOS_BENCHMARK_LEGAL_DIR` to a folder of Legal JSON files to check that against documents that are not in the
repository."""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from odos.llm.extraction import correction, prompt
from odos.rule_json import fidelity, schemas
from odos.llm.extraction.runner import _reading, finalize, write_forms
from odos.rule_json.schemas import rule_set_validator
from odos.rule_json.validate import validate

FIX = Path(__file__).parent / "fixtures"


def node(element, kind, text=None, children=(), **extra):
    return {"id": element, "type": kind, **({"text": text} if text else {}), "children": list(children), **extra}


def sentences(element, text):
    out, start = [], 0
    for index, part in enumerate(re.findall(r"[^.]+\.", text), 1):
        at = text.index(part, start)
        out.append({"id": f"{element}/s{index}", "ranges": [{"elementId": element, "start": at, "end": at + len(part)}]})
        start = at + len(part)
    return out


P1 = "Der Reifendruck eines Leihrads muss mindestens dem Wert der Tabelle 2 für seine Radklasse entsprechen. Mit Werkstattfreigabe genügen 2,5 bar."
RENTAL = {"schemaVersion": "2.0", "id": "leihradnorm", "title": "Fiktive Prüfnorm für Leihräder", "documentType": "technical_standard",
          "legalSystem": "ts", "language": "de", "sentences": sentences("doc/c-3/p-1", P1), "structure": [
              node("doc/c-3", "clause", number="3", title="Ausgabe", children=[
                  node("doc/c-3/p-1", "paragraph", P1),
                  node("doc/c-3/p-3", "paragraph", "Hat das Leihrad einen Akku, muss dessen Ladezustand bei der Ausgabe mindestens 30 % betragen."),
                  node("doc/c-3/p-4", "paragraph", "Der Betrieb eines Leihrads über 90 Tage hinaus ohne Wartung ist unzulässig.")]),
              node("doc/tab-2", "table", title="Tabelle 2", rows=[["Radklasse", "Reifendruck in bar"], ["R1", "3"], ["R2", "4,5"]])]}
ARCHIVE = {"schemaVersion": "2.0", "id": "archivordnung", "title": "Fiktive Archivordnung", "documentType": "de_legislation",
           "legalSystem": "de", "language": "de", "structure": [
               node("doc/par-1", "section", number="1", title="Geltung", children=[
                   node("doc/par-1/abs-1", "subsection", "Diese Ordnung gilt für Archivgut."),
                   node("doc/par-1/abs-2", "subsection", "Sie gilt nicht für", [
                       node("doc/par-1/abs-2/nr-1", "number", "Leihgaben,"),
                       node("doc/par-1/abs-2/nr-2", "number", "Archivgut, das jünger als zehn Jahre und noch nicht erschlossen ist.")])]),
               node("doc/par-4", "section", number="4", title="Benutzung", children=[
                   node("doc/par-4/abs-1", "subsection", "Auf Verlangen der Aufsicht legt das Archiv das Findbuch innerhalb von 14 Tagen vor."),
                   node("doc/par-4/abs-2", "subsection", "Die Ausleihe von Archivgut ist zulässig, wenn es digitalisiert ist und sein Zustand dies erlaubt."),
                   node("doc/par-4/abs-3", "subsection", "Archivgut wird jährlich nach einem der folgenden Verfahren geprüft:", [
                       node("doc/par-4/abs-3/nr-1", "number", "Sichtprüfung (nur bei Schutzklasse S1),"),
                       node("doc/par-4/abs-3/nr-2", "number", "Prüfung durch die Restaurierungswerkstatt.")]),
                   node("doc/par-4/abs-4", "subsection", "Schließtage zählen bei der Leihdauer nicht mit.")])]}
EXAMPLES = [(prompt.EXAMPLE, RENTAL), (prompt.EXAMPLE_2, ARCHIVE)]


def as_rule_set(example, legal):
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "language": legal["language"]}, **copy.deepcopy(example)}
    forms = [form for record in [*rs["rules"], *rs.get("scopes", [])] for form in write_forms(record)]
    return rs, forms


# ── the examples ──────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("example, legal", EXAMPLES)
def test_an_example_is_valid_and_says_what_the_text_it_was_written_from_says(example, legal):
    assert list(Draft202012Validator(prompt.answer_schema()).iter_errors(example)) == []  # as the model writes it
    rs, _ = as_rule_set(example, legal)
    assert list(rule_set_validator().iter_errors(rs)) == []  # as the system stores it
    findings = validate(rs, legal).findings
    assert [f for f in findings if f["category"] == "invalid_logic" or f["code"] in correction.CORRECTABLE] == []
    assert not [f for f in findings if f["code"] in ("unknown_element", "unknown_sentence", "uncited_normative")]
    wording = fidelity.wording_of(legal)
    for record in [*rs["rules"], *rs.get("scopes", [])]:  # every quote of every reading stands in the text it cites
        for quotes in (record.get("reading") or {}).values():
            for quote in [quotes] if isinstance(quotes, str) else quotes:
                assert fidelity.quoted_in(quote, wording.cited(record)), (record["id"], quote)


def test_the_examples_show_each_form_the_instructions_ask_for():
    first, forms_1 = as_rule_set(*EXAMPLES[0])
    second, forms_2 = as_rule_set(*EXAMPLES[1])
    assert sorted(forms_1) == ["exists", "forbid"] and forms_2 == []
    rules = {r["id"]: r for r in [*first["rules"], *second["rules"]]}
    assert all("reading" in r for r in rules.values() if r["type"] == "requirement") and "reading" in second["scopes"][0]
    assert "lookup" in json.dumps(rules["r-3.1"]["require"]) and rules["r-3.1"]["exceptions"][0]["effect"] == "alternative"
    assert rules["r-3.3"]["when"]["args"][0]["op"] == "count" and rules["r-3.3"]["require"]["args"][0] == {"fact": "leihrad.akku.ladezustand"}
    assert rules["r-3.4"]["modality"] == "must_not" and rules["r-3.4"]["require"]["op"] == ">"  # the forbidden state, written directly
    assert rules["r-4.1"]["when"] == {"fact": "findbuch.von_aufsicht_verlangt"} and "action" in rules["r-4.1"]["require"]  # a trigger
    assert rules["r-4.2"]["modality"] == "may" and len(rules["r-4.2"]["when"]["args"]) == len(rules["r-4.2"]["reading"]["conditions"])
    assert rules["r-4.3"]["require"]["op"] == "or"  # a choice left to the addressee, one alternative with its own condition
    assert rules["d-4.4"]["type"] == "definition" and rules["d-4.4"]["means"]["op"] == "-"  # a counting rule is no duty
    scope = second["scopes"][0]
    assert len(scope["unless"]) == len(scope["reading"]["exclusions"]) == 2 and not any("unresolved" in json.dumps(u) for u in scope["unless"])


def benchmark_documents():
    """Legal JSON the extraction is measured on: the fictional specification of the fixtures and, when given, the files
    of `ODOS_BENCHMARK_LEGAL_DIR` (documents that are not in the repository)."""
    paths = [FIX / "spec.legal.json"]
    extra = os.environ.get("ODOS_BENCHMARK_LEGAL_DIR")
    if extra:
        paths += sorted(Path(extra).glob("*.json"))
    return [(p.name, fidelity.Wording(json.loads(p.read_text(encoding="utf-8"))).document) for p in paths]


def prompt_wording():
    """What the prompt shows as wording: the descriptions and quotes of the examples and what the instructions quote."""
    out = []
    for example in (prompt.EXAMPLE, prompt.EXAMPLE_2):
        for record in [*example["rules"], *example.get("scopes", [])]:
            out.append(record["text"])
            for quotes in (record.get("reading") or {}).values():
                out += [quotes] if isinstance(quotes, str) else quotes
    out += re.findall(r'"([^"]{12,})"', prompt.INSTRUCTIONS + " ".join(prompt.LANGUAGE_NOTES.values()))
    return [fidelity.norm(t) for t in out]


def example_terms():
    terms = set()
    for example in (prompt.EXAMPLE, prompt.EXAMPLE_2):
        terms |= {fidelity.norm(d["label"]) for d in example["entities"].values()}
    return {t for t in terms if len(t) >= 5}


@pytest.mark.parametrize("name, text", benchmark_documents())
def test_no_wording_of_the_prompt_comes_from_a_document_the_extraction_is_measured_on(name, text):
    words = text.split()
    grams = {" ".join(words[i:i + 4]) for i in range(len(words) - 3)}
    for wording in prompt_wording():
        mine = wording.replace("…", " ").split()
        shared = [" ".join(mine[i:i + 4]) for i in range(len(mine) - 3) if " ".join(mine[i:i + 4]) in grams]
        assert not shared, (name, wording, shared)
    assert not [t for t in example_terms() if re.search(rf"(?<![\wäöüß]){re.escape(t)}", text)], name


# ── the prompt ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("language, document_type", [("de", "de_legislation"), ("de", "eu_regulation"), ("en", "eu_regulation"),
                                                     ("de", "technical_standard"), ("en", "technical_standard"), ("fr", "other")])
def test_every_document_type_and_language_gets_the_same_method(language, document_type):
    text = prompt.system_prompt({"language": language, "documentType": document_type})
    assert "READ, THEN FORMALISE" in text and "`reading` quotes the cited wording word for word" in text
    assert "Every quote goes to exactly one place of the logic" in text and "`forbid`" in text and '"op":"exists"' in text
    assert '"Reading"' in text and '"forbid"' in text and '"exists"' in text  # the answer schema has the write forms
    assert "A rule of measuring or counting" in text and "is a definition, never a duty or prohibition" in text
    assert ("GERMAN." in text) == (language == "de") and ("ENGLISH." in text) == (language == "en")


def test_the_schema_on_disk_has_the_reading_and_not_the_write_forms():
    disk = schemas.rule_schema()
    assert set(disk["$defs"]["Reading"]["properties"]) == {"modal", "conditions", "exceptions", "exclusions"}
    assert "reading" in disk["$defs"]["Rule"]["properties"] and "reading" in disk["$defs"]["Scope"]["properties"]
    assert "forbid" not in disk["$defs"]["Rule"]["properties"] and "exists" not in disk["$defs"]["Operation"]["properties"]["op"]["enum"]
    for sent in (prompt.answer_schema(), json.loads(prompt.prompt_schema())):  # complete, and as the prompt shows it
        assert "forbid" in sent["$defs"]["Rule"]["properties"] and "exists" in sent["$defs"]["Operation"]["properties"]["op"]["enum"]
        # what the system sets is not in the schema of the answer
        assert not {"schemaVersion", "document", "_generation"} & set(sent["properties"])
        assert not {"status", "origin"} & set(sent["$defs"]["Review"]["properties"]) and "description" not in json.dumps(sent)
        Draft202012Validator.check_schema(sent)
    answer = Draft202012Validator(prompt.answer_schema())
    op = {"entities": {}, "facts": {}, "rules": [{"id": "r", "type": "requirement", "modality": "must", "text": "t", "src": ["e"], "require": True}]}
    for when, valid in (({"op": "exists", "over": "a.b"}, True), ({"op": "exists"}, False), ({"op": "known"}, False),
                        ({"op": "known", "args": [{"fact": "a.b"}]}, True), ({"op": "count", "over": "a.b"}, False)):
        op["rules"][0]["when"] = when
        assert (list(answer.iter_errors(op)) == []) is valid, when
    # the schema the prompt shows says what is enforced: every operator but `exists` has `args` (a `count` without them was a rejected rule)
    shown = json.loads(prompt.prompt_schema())["$defs"]["Operation"]
    assert {"if": {"properties": {"op": {"const": "exists"}}}, "then": {"required": ["over"]}, "else": {"required": ["args"]}} in shown["allOf"]
    both = {**op["rules"][0], "when": True, "forbid": True}
    assert list(answer.iter_errors({**op, "rules": [both]})) != []  # `require` or `forbid`, never both


def test_a_malformed_reading_never_costs_the_rule():
    record = {"reading": {"modal": " muss ", "conditions": "wenn es regnet", "exceptions": [3, "", " außer sonntags "], "note": "x"}}
    _reading(record)
    assert record["reading"] == {"modal": "muss", "conditions": ["wenn es regnet"], "exceptions": ["außer sonntags"]}
    for bad in ("a sentence", {"modal": 3}, {}):
        record = {"reading": bad}
        _reading(record)
        assert "reading" not in record
    answer = copy.deepcopy(prompt.EXAMPLE)
    answer["rules"][0]["reading"] = ["muss"]
    part, rejected, notes = finalize(answer, answer["rules"], "doc/c-3", 0, {"doc/c-3/p-1", "doc/c-3/p-3", "doc/c-3/p-4", "doc/tab-2"})
    assert rejected == [] and len(part.rules) == 3 and "reading" not in part.rules[0]
    assert notes["writeForms"] == {"exists": 1, "forbid": 1}


def test_the_requests_of_a_correction_say_what_may_and_may_not_change():
    text = prompt.CORRECTION.format(problems="- rule r-1 /when [check: condition_not_in_logic]: …")
    assert text.startswith(prompt.CORRECTION_HEADER) and "ONLY the rules and scopes listed above" in text
    assert "Never make a problem disappear by saying less" in text and "no yes/no fact in place of" in text
    assert "`unchanged`" in text and "The wording of the source is the only authority" in text
    assert "{error}" in prompt.JSON_REPAIR and "COMPLETE answer" in prompt.JSON_REPAIR
