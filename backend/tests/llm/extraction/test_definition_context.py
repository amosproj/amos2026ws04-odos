"""The definitions a rule extraction request is given: which, for which targets, how they are marked and what they cost.

An earlier attempt gave each target the whole provisions its terms are defined in. Rules were then drawn from the
context, and a form of one annex had none. What a request says about a term is therefore short, is no text to extract
from, and is chosen by the words of the target. All documents are invented."""

from __future__ import annotations

import copy
import json

import pytest

from odos.definitions import extract_definitions
from odos.definitions.usage import DefinedTerm
from odos.llm.bedrock import BedrockConfig
from odos.llm.chunking.chunk_planner import estimate_tokens
from odos.llm.extraction import prompt, request_context, runner
from odos.llm.extraction.request_context import DEFINITION_TOKEN_BUDGET, document_terms, plan_chunks, prepare_chunk


def clause(ident, number, title, *paragraphs):
    return {"id": ident, "type": "section", "number": number, "marker": f"§ {number}", "title": title, "children": [
        paragraph(ident, i, text) for i, text in enumerate(paragraphs, 1)]}


def paragraph(section, number, text):
    return {"id": f"{section}/abs-{number}", "type": "paragraph", "number": str(number), "marker": f"({number})", "text": text}


LAW = {"schemaVersion": "2.0", "id": "demo", "title": "Erfundene Lagerordnung", "documentType": "law", "legalSystem": "de", "language": "de",
       "structure": [
           {"id": "doc/teil-1", "type": "part", "number": "1", "title": "Allgemeines", "children": [
               clause("doc/teil-1/par-1", "1", "Begriffe",
                      "Lagerkisten sind verschließbare Behältnisse für Waren.",
                      "Stapelkisten sind Lagerkisten, die übereinander gestellt werden.",
                      "Prüfer ist, wer Lagerkisten im Auftrag des Betreibers untersucht.")]},
           {"id": "doc/teil-2", "type": "part", "number": "2", "title": "Anforderungen", "children": [
               clause("doc/teil-2/par-2", "2", "Aufstellung", "Stapelkisten müssen gesichert sein."),
               clause("doc/teil-2/par-3", "3", "Nachweis", "Die Bescheinigung des Prüfers ist aufzubewahren."),
               clause("doc/teil-2/par-4", "4", "Wege", "Wege müssen frei sein.")]}]}


def request_of(legal, chunk_id, selected=None, **kwargs):
    chunk = next(c for c in plan_chunks(legal, selected)[1] if c.id == chunk_id)
    return prepare_chunk(legal, chunk, BedrockConfig(), **kwargs)


def context_of(legal, chunk_id, **kwargs):
    request, findings = request_of(legal, chunk_id, **kwargs)
    return json.loads(request.user.split("\n", 1)[1])["context"], findings


def given(legal, chunk_id, **kwargs):
    return [d["term"] for d in context_of(legal, chunk_id, **kwargs)[0].get("definitions", [])]


def with_section(number, *paragraphs, part=1, title="Weiteres", at=None):
    legal = copy.deepcopy(LAW)
    sections = legal["structure"][part - 1]["children"]
    sections.insert(len(sections) if at is None else at, clause(f"doc/teil-{part}/par-{number}", number, title, *paragraphs))
    return legal


# ── which definitions a target is given ───────────────────────────────────────────────────────────────────────────────
def test_a_target_is_given_the_terms_it_uses_and_no_other():
    assert given(LAW, "doc/teil-2/par-3") == ["Prüfer"]  # "des Prüfers"
    assert given(LAW, "doc/teil-2/par-2") == ["Stapelkisten"]  # not "Lagerkisten", which only its meaning names
    assert given(LAW, "doc/teil-2/par-4") == []


def test_an_entry_is_short_and_says_what_the_term_means():
    context, _ = context_of(LAW, "doc/teil-2/par-3")
    [entry] = context["definitions"]
    assert set(entry) == {"elementId", "term", "means"} and entry["elementId"] == "doc/teil-1/par-1/abs-3"
    assert "Auftrag des Betreibers" in entry["means"] and "Stapelkisten" not in json.dumps(context["definitions"], ensure_ascii=False)


def test_the_definitions_provision_itself_is_given_no_definition_of_its_own_terms():
    for chunk in plan_chunks(LAW)[1]:
        if chunk.id.startswith("doc/teil-1"):
            assert "definitions" not in context_of(LAW, chunk.id)[0]


HEIGHT = "1 Regale werden in Klassen eingeteilt. 2 Höhe im Sinne des Satzes 1 ist das Maß der obersten Ablage über dem Boden."


@pytest.mark.parametrize("text, applies", [
    ("Eine Höhe von mehr als 2 m ist anzuzeigen.", False),
    ("Eine Höhe nach § 1 Absatz 4 von mehr als 2 m ist anzuzeigen.", True),
    ("Eine Höhe nach § 1 Abs. 3 und 4 von mehr als 2 m ist anzuzeigen.", True),
    ("Eine Höhe nach § 1 Abs. 2 bis 5 von mehr als 2 m ist anzuzeigen.", True),
    ("Eine Höhe nach § 1 Absatz 3 von mehr als 2 m ist anzuzeigen.", False),  # another subdivision
    ("Eine Höhe nach Absatz 4 von mehr als 2 m ist anzuzeigen.", False),  # of this section, which has no such paragraph
])
def test_a_definition_for_one_subdivision_is_given_where_that_subdivision_is_cited(text, applies):
    legal = with_section("1a", text, title="Zäune")
    legal["structure"][0]["children"][0]["children"].append(paragraph("doc/teil-1/par-1", 4, HEIGHT))
    assert [t.governs for t in document_terms(legal) if t.term == "Höhe"] == ["doc/teil-1/par-1/abs-4"]
    context, findings = context_of(legal, "doc/teil-1/par-1a")
    # as an entry, or by the text of the cited provision where the request gives it in full
    assert ("Maß der obersten Ablage" in json.dumps(context, ensure_ascii=False)) is applies
    assert ("out_of_scope" in [x["status"] for x in findings if x.get("term") == "Höhe"]) is not applies


@pytest.mark.parametrize("text, applies", [("Eine Höhe nach Absatz 4 von mehr als 2 m ist anzuzeigen.", True), ("Eine Höhe von mehr als 2 m ist anzuzeigen.", False),
                                           ("Bei einer Höhe nach den Absätzen 2 bis 4 von mehr als 2 m ist sie anzuzeigen.", True)])
def test_a_definition_of_a_neighbouring_paragraph_is_given_to_the_one_that_cites_it(text, applies):
    legal = copy.deepcopy(LAW)
    legal["structure"][0]["children"][0]["children"] += [paragraph("doc/teil-1/par-1", 4, HEIGHT), paragraph("doc/teil-1/par-1", 5, text)]
    # an article with the number of the cited paragraph is not that paragraph
    legal["structure"][0]["children"].append(clause("doc/teil-1/par-4", "4", "Regale", HEIGHT.replace("obersten", "untersten")))
    context, _ = context_of(legal, "doc/teil-1/par-1", selected=["doc/teil-1/par-1/abs-5"])
    assert [d["elementId"] for d in context.get("definitions", []) if d["term"] == "Höhe"] == ["doc/teil-1/par-1/abs-4"] * applies


def test_a_provision_cited_as_a_whole_does_not_bring_what_a_part_of_it_means_by_a_word():
    legal = with_section("1a", "Zäune mit einer Höhe von mehr als 2 m sind anzuzeigen (siehe Anhang 1).", title="Zäune")
    legal["structure"].append({"id": "doc/annex-1", "type": "annex", "number": "1", "marker": "Anhang 1", "title": "Regale", "children": [
        {"id": "doc/annex-1/pt-1", "type": "point", "number": "1", "marker": "1.", "text": "Höhe ist das Maß der obersten Ablage über dem Boden."}]})
    term = DefinedTerm("d", "Höhe", ("Höhe",), frozenset(), "doc/annex-1/pt-1", ("doc/annex-1/pt-1",), "doc/annex-1", "definition", True, "Maß der obersten Ablage")
    context, findings = context_of(legal, "doc/teil-1/par-1a", terms=[term])
    assert "definitions" not in context and [x["status"] for x in findings if x.get("term") == "Höhe"] == ["out_of_scope"]


def test_a_selected_list_item_is_given_what_introduces_its_list():
    """Selected alone, an item is half a sentence: the target names the paragraph above it, but not its text."""
    legal = with_section("5", "Eine Rampe im Sinne dieses Absatzes ist jede Fläche mit mehr als 6 % Neigung; an einer Rampe sind:", part=2)
    legal["structure"][1]["children"][-1]["children"][0]["children"] = [
        {"id": f"doc/teil-2/par-5/abs-1/nr-{n}", "type": "number", "number": f"{n}.", "text": text}
        for n, text in enumerate(("Handläufe anzubringen,", "Radabweiser an jeder Seite der Rampe anzubringen."), 1)]
    context, findings = context_of(legal, "doc/teil-2/par-5", selected=["doc/teil-2/par-5/abs-1/nr-2"])
    [above] = context["governingText"]
    assert above["elementId"] == "doc/teil-2/par-5/abs-1" and "an einer Rampe sind:" in json.dumps(above, ensure_ascii=False)
    assert "Handläufe" not in json.dumps(context, ensure_ascii=False) and "definitions" not in context  # the definition stands in that text
    assert "governingText" not in context_of(legal, "doc/teil-2/par-5")[0]  # selected as a whole, the section has it


def test_a_definition_whose_text_the_target_does_not_show_is_given():
    """A clause above the selected one defines the term in its own text; the target names that clause without its text."""
    legal = {**STANDARD, "structure": [*STANDARD["structure"], {
        "id": "doc/c-7", "type": "clause", "number": "7", "title": "Begriffe und Maße", "text": "Spaltmaß: Abstand zwischen Abdeckung und Kessel", "children": [
            {"id": "doc/c-7.1", "type": "clause", "number": "7.1", "title": "Messung", "text": "Das Spaltmaß muss auf der Abdeckung stehen."}]}]}
    terms = [DefinedTerm("d", "Spaltmaß", ("Spaltmaß",), frozenset(), "doc/c-7", ("doc/c-7",), None, "definition", True, "Abstand zwischen Abdeckung und Kessel")]
    assert given(legal, "doc/c-7", selected=["doc/c-7.1"], terms=terms) == ["Spaltmaß"]
    assert given(legal, "doc/c-7", terms=terms) == []  # the whole clause shows it


def test_a_part_that_defines_a_term_for_itself_is_given_its_own_definition():
    legal = with_section("1b", "Prüfer im Sinne dieses Teils ist, wer dafür staatlich anerkannt ist.", part=2, title="Begriffe", at=0)
    context, findings = context_of(legal, "doc/teil-2/par-3")
    assert [d["elementId"] for d in context["definitions"]] == ["doc/teil-2/par-1b/abs-1"]
    assert [(x["elementId"], x["status"]) for x in findings if x.get("status") == "superseded"] == [("doc/teil-1/par-1/abs-3", "superseded")]


STANDARD = {"schemaVersion": "2.0", "id": "norm", "title": "Erfundene Norm für Rührwerke", "documentType": "technical_standard", "language": "de",
            "structure": [
                {"id": "doc/c-3", "type": "clause", "number": "3", "title": "Begriffe", "children": [
                    {"id": "doc/c-3.1", "type": "definition", "number": "3.1", "title": "Abdeckung", "text": "Bauteil, das den Kessel verschließt", "children": [
                        {"id": "doc/c-3.1.1", "type": "definition", "number": "3.1.1", "title": "bewegliche Abdeckung", "text": "Abdeckung, die ohne Werkzeug geöffnet wird"}]}]},
                {"id": "doc/c-5", "type": "clause", "number": "5", "title": "Anforderungen", "text": "Jede Abdeckung muss dicht sein."},
                {"id": "doc/c-6", "type": "clause", "number": "6", "title": "Prüfung", "text": "Eine bewegliche Abdeckung muss verriegelt sein."}]}


def test_a_nested_definition_is_given_by_itself_and_a_parent_does_not_bring_its_nested_entries():
    assert given(STANDARD, "doc/c-6") == ["bewegliche Abdeckung"]
    context, _ = context_of(STANDARD, "doc/c-5")
    assert [d["term"] for d in context["definitions"]] == ["Abdeckung"] and "ohne Werkzeug" not in json.dumps(context["definitions"], ensure_ascii=False)


# ── the context is no source of rules ─────────────────────────────────────────────────────────────────────────────────
ACT = {"schemaVersion": "2.0", "id": "act", "title": "Erfundene Richtlinie über Rührwerke", "documentType": "eu_directive", "language": "de",
       "structure": [clause("doc/art-1", "1", "Begriffsbestimmungen", "Für die Zwecke dieser Richtlinie bezeichnet der Ausdruck "
                            "„Rührwerk“ ein Gerät zum Mischen von Teig; „Aufsteller“ jede Person, die ein Rührwerk aufstellt."),
                     clause("doc/art-2", "2", "Pflichten der Käufer", "Ein Käufer gilt als Aufsteller für die Zwecke dieser Richtlinie "
                            "und unterliegt den Pflichten nach Artikel 3, wenn er ein Rührwerk verändert."),
                     clause("doc/art-3", "3", "Pflichten", "Der Aufsteller prüft das Rührwerk.")]}


def test_what_an_ordinary_provision_adds_to_a_term_is_a_rule_of_that_provision_and_no_context():
    assert [(t.category, t.names_a_rule) for t in document_terms(ACT) if t.anchor.startswith("doc/art-2")] == [("supplementary", True)]
    context, findings = context_of(ACT, "doc/art-3")
    assert {d["elementId"].split("/abs")[0] for d in context["definitions"]} == {"doc/art-1"}
    assert "unterliegt den Pflichten" not in json.dumps(context["definitions"], ensure_ascii=False)
    assert [x["status"] for x in findings if x.get("elementId", "").startswith("doc/art-2") and x["context"] == "definition"] == ["own_rule"]


def test_the_target_stands_apart_and_the_prompt_says_that_context_is_not_extracted():
    request, _ = request_of(LAW, "doc/teil-2/par-3")
    sent = json.loads(request.user.split("\n", 1)[1])
    target = json.dumps(sent["target"], ensure_ascii=False)
    assert "Bescheinigung des Prüfers" in target and "Auftrag des Betreibers" not in target
    assert "definitions" in prompt.CONTEXT_NOTE and "never" in prompt.CONTEXT_NOTE.lower()


# ── cost ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_definitions_have_a_small_budget_and_the_report_names_what_did_not_fit():
    names = [f"Kistentyp{chr(65 + i)}" for i in range(26)]
    legal = with_section("1c", *[f"{n} sind Behältnisse, {'die besonders zu lagern und zu kennzeichnen sind und ' * 6}verschlossen werden." for n in names], title="Begriffe")
    legal["structure"][1]["children"].append(clause("doc/teil-2/par-9", "9", "Alle", " ".join(f"{n} müssen trocken stehen." for n in names)))
    context, findings = context_of(legal, "doc/teil-2/par-9")
    size = sum(estimate_tokens(json.dumps(d, ensure_ascii=False)) for d in context["definitions"])
    left_out = [x for x in findings if x.get("context") == "definition" and x["status"] == "omitted"]
    assert 0 < size <= DEFINITION_TOKEN_BUDGET and len(context["definitions"]) + len(left_out) == len(names)
    assert all("token budget" in x["reason"] for x in left_out)


def test_how_the_definitions_were_chosen_is_in_the_report_and_not_in_the_request():
    legal = with_section("1b", "Prüfer im Sinne dieses Teils ist, wer dafür staatlich anerkannt ist.", part=2, title="Begriffe", at=0)
    request, findings = request_of(legal, "doc/teil-2/par-3")
    assert any(x.get("status") == "superseded" for x in findings)
    assert "superseded" not in request.user and "defines the term for itself" not in request.user


# ── where the definitions come from ───────────────────────────────────────────────────────────────────────────────────
def test_the_stored_definitions_are_used_and_the_structure_is_only_the_fallback(monkeypatch):
    stored = extract_definitions(LAW).dump()
    stored["definitions"] = [d for d in stored["definitions"] if d["term"]["original"] != "Prüfer"]
    assert given(LAW, "doc/teil-2/par-3", terms=document_terms(LAW, stored)) == []

    def broken(legal):
        raise ValueError("unreadable")
    monkeypatch.setattr(request_context, "extract_definitions", broken)
    assert {t.term for t in document_terms(LAW)} >= {"Lagerkisten", "Stapelkisten"}
    assert given(LAW, "doc/teil-2/par-2") == ["Stapelkisten"]  # an extraction never depends on it


def test_the_parts_that_define_terms_are_extracted_first():
    chunks = plan_chunks(LAW)[1]
    first = runner.defining_parts(chunks, document_terms(LAW))
    assert [chunks[i].id.startswith("doc/teil-1") for i in first] == [True] * len(first) and first
    assert runner.defining_parts(chunks, []) == []
    # a term named in running text makes no part a defining one
    named = with_section("7", "Kisten über 50 kg (Schwerkisten) sind zu melden.", part=2)
    chunks = plan_chunks(named)[1]
    assert not any(chunks[i].id == "doc/teil-2/par-7" for i in runner.defining_parts(chunks, document_terms(named)))
