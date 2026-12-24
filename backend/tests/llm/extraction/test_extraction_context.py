"""The shared context of an extraction chunk, for German law, EU legislation and technical standards: the provisions
that state where the document (or a part) applies, the definitions of the terms a target uses, and the EU act's own
articles and annexes. All documents here are invented; the standard's figures are fictional."""

import copy
import json

import pytest

from odos.llm.bedrock import BedrockConfig
from odos.llm.extraction.request_context import defined_terms, prepare_chunk, scope_provisions
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.inputs.common import walk
from odos.llm.chunking.scope import estimate_tokens, scope_document
from odos.llm.extraction import prompt
from odos.llm.extraction.runner import finalize, link_citations
from odos.llm.inputs.artifacts import build_inputs


def section(id_, number, title, *texts):
    return {"id": id_, "type": "section", "germanType": "Paragraph", "marker": f"§ {number}", "number": number, "title": title,
            "pages": [1], "children": [{"id": f"{id_}/abs-{i}", "type": "subsection", "marker": f"({i})", "number": str(i),
                                        "text": text, "pages": [1]} for i, text in enumerate(texts, 1)]}


GERMAN = {
    "schemaVersion": "2.0", "id": "demo-law", "title": "Erfundenes Anlagengesetz", "documentType": "de_legislation",
    "legalSystem": "de", "language": "de", "structure": [
        {"id": "doc/teil-1", "type": "part", "title": "Allgemeine Vorschriften", "children": [
            section("doc/teil-1/par-1", "1", "Anwendungsbereich", "Dieses Gesetz gilt für Pavillons.",
                    "Es gilt nicht für Zelte auf Volksfesten."),
            section("doc/teil-1/par-2", "2", "Begriffe", "Pavillons sind überdachte Anlagen ohne Wände.",
                    "Ein Vordach ist ein auskragendes Dach.")]},
        {"id": "doc/teil-2", "type": "part", "title": "Anforderungen", "children": [
            section("doc/teil-2/par-5", "5", "Abstand", "Pavillons müssen mindestens 3 m vom Weg entfernt sein."),
            section("doc/teil-2/par-6", "6", "Wege", "Wege müssen befestigt sein.")]},
        {"id": "doc/teil-3", "type": "part", "title": "Sonderanlagen", "children": [
            section("doc/teil-3/par-9", "9", "Anwendungsbereich dieses Teils", "Dieser Teil gilt für beheizte Anlagen."),
            section("doc/teil-3/par-10", "10", "Heizung", "Heizungen müssen geprüft sein.")]},
    ],
}


def chunk_body(legal: dict, chunk_id: str):
    chunk = next(c for c in plan_chunks(legal)[1] if c.id == chunk_id)
    request, findings = prepare_chunk(legal, chunk, BedrockConfig())
    return json.loads(request.user.split("\n", 1)[1]), findings, request


def ids(items: list[dict]) -> list[str]:
    return [item["elementId"] for item in items]


def test_german_law_scope_reaches_every_chunk_and_a_part_scope_only_its_part():
    assert scope_provisions(GERMAN) == [("doc/teil-1/par-1", None), ("doc/teil-3/par-9", "doc/teil-3")]
    body, findings, _ = chunk_body(GERMAN, "doc/teil-2/par-5")
    assert ids(body["context"]["applicability"]) == ["doc/teil-1/par-1"]
    assert body["context"]["applicability"][0]["appliesTo"] == "document"
    assert {"context": "applicability", "elementId": "doc/teil-1/par-1", "appliesTo": "document", "status": "included"} in findings
    body, _, _ = chunk_body(GERMAN, "doc/teil-3/par-10")
    assert ids(body["context"]["applicability"]) == ["doc/teil-1/par-1", "doc/teil-3/par-9"]
    assert body["context"]["applicability"][1]["appliesTo"] == "doc/teil-3"
    body, _, _ = chunk_body(GERMAN, "doc/teil-1/par-1")  # the scope provision itself is the target, not its own context
    assert "applicability" not in body["context"]


def test_german_law_definitions_are_supplied_only_for_terms_the_target_uses():
    assert [(t, e) for t, e, _ in defined_terms(GERMAN)] == [("Pavillons", "doc/teil-1/par-2/abs-1"), ("Vordach", "doc/teil-1/par-2/abs-2")]
    body, _, _ = chunk_body(GERMAN, "doc/teil-2/par-5")  # "Pavillons" is used
    assert [(d["term"], d["elementId"]) for d in body["context"]["definitions"]] == [("Pavillons", "doc/teil-1/par-2/abs-1")]
    body, _, _ = chunk_body(GERMAN, "doc/teil-2/par-6")  # neither term is used
    assert "definitions" not in body["context"]


def test_context_items_carry_only_structure_and_keep_source_ids_so_a_record_can_cite_them():
    body, _, request = chunk_body(GERMAN, "doc/teil-2/par-5")
    scope = body["context"]["applicability"][0]["document"]
    assert set(scope) <= {"structure", "sentences", "footnotes"}
    assert "doc/teil-1/par-1/abs-2" in {n["id"] for n in walk(scope["structure"])}
    rule = {"id": "r", "type": "requirement", "modality": "must", "subject": "building", "text": "Abstand.",
            "src": ["doc/teil-2/par-5/abs-1", {"element": "doc/teil-1/par-1", "role": "context"}],
            "require": {"op": ">=", "args": [{"fact": "building.distance_to_path"}, {"value": 3, "unit": "m"}]}}
    targets = {n["id"] for n in walk(body["target"]["structure"])}
    part, rejected, notes = finalize({}, [rule], "doc/teil-2/par-5", 0, targets)
    assert rejected == [] and notes["contextOnlyRules"] == [] and part.rules[0]["src"] == rule["src"]


def test_framing_context_comes_before_references_and_what_does_not_fit_is_reported(monkeypatch):
    legal = copy.deepcopy(GERMAN)
    legal["structure"][1]["children"][0]["children"][0]["text"] += " § 6 gilt entsprechend."
    reference = scope_document(build_inputs(legal)[1], ["doc/teil-2/par-6"])
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", estimate_tokens(json.dumps(reference, ensure_ascii=False)))
    body, findings, _ = chunk_body(legal, "doc/teil-2/par-5")
    # what decides how the target is read (its scope, its terms) takes the budget first; what does not fit is reported
    assert [(d["term"], d["elementId"]) for d in body["context"]["definitions"]] == [("Pavillons", "doc/teil-1/par-2/abs-1")]
    assert "applicability" not in body["context"]
    omitted = [f for f in findings if f["status"] == "omitted"]
    assert [(f["context"], f["elementId"]) for f in omitted] == [("applicability", "doc/teil-1/par-1")]
    assert all("token budget" in f["reason"] for f in omitted)
    # the cited provision gets what is left: its outline, reported as such
    assert ids(body["context"]["referencedProvisions"]) == ["doc/teil-2/par-6"]
    assert next(f for f in findings if f.get("citation") == "§ 6")["status"] == "outline"


EU = {
    "schemaVersion": "2.0", "id": "demo-eu", "title": "Erfundene Verordnung über Messgeräte", "documentType": "eu_regulation",
    "legalSystem": "eu", "language": "de", "structure": [
        {"id": "doc/chp-1", "type": "chapter", "number": "I", "title": "ALLGEMEINE BESTIMMUNGEN", "children": [
            {"id": "doc/chp-1/art-2", "type": "article", "number": "2", "title": "Anwendungsbereich", "children": [
                {"id": "doc/chp-1/art-2/para-1", "type": "paragraph", "number": "1", "text": "Diese Verordnung gilt für Messgeräte."},
                {"id": "doc/chp-1/art-2/para-2", "type": "paragraph", "number": "2", "text": "Sie gilt nicht für Spielzeug."}]},
            {"id": "doc/chp-1/art-3", "type": "article", "number": "3", "title": "Begriffsbestimmungen", "children": [
                {"id": "doc/chp-1/art-3/pt-1", "type": "point", "number": "1", "text": "„Messgerät“ bezeichnet ein Gerät zum Messen;"}]}]},
        {"id": "doc/chp-2", "type": "chapter", "number": "II", "title": "PFLICHTEN", "children": [
            {"id": "doc/chp-2/art-7", "type": "article", "number": "7", "title": "Pflichten der Hersteller", "children": [
                {"id": "doc/chp-2/art-7/para-1", "type": "paragraph", "number": "1",
                 "text": "Hersteller stellen sicher, dass jedes Messgerät die Anforderungen nach Anhang II und Artikel 2 Absatz 1 "
                         "erfüllt; Artikel 5 der Verordnung (EU) 2099/1 bleibt unberührt."}]}]},
        {"id": "doc/annex-2", "type": "annex", "number": "II", "title": "ANFORDERUNGEN", "children": [
            {"id": "doc/annex-2/txt-1", "type": "text", "text": "Die Anzeige ist ablesbar."}]},
    ],
}


def test_eu_articles_annexes_scope_and_definitions_reach_the_chunk_and_another_act_stays_unresolved():
    body, findings, _ = chunk_body(EU, "doc/chp-2/art-7")  # an article is a target; its chapter only a container
    assert ids(body["context"]["referencedProvisions"]) == ["doc/annex-2"]
    assert ids(body["context"]["applicability"]) == ["doc/chp-1/art-2"]  # its exclusion in paragraph 2 is not yet supplied
    # the cited paragraph is inside the applicability article already given: reported, not given twice
    cited = next(f for f in findings if f.get("citation") == "Artikel 2 Absatz 1")
    assert cited["status"] == "included" and cited["elementId"] == "doc/chp-1/art-2/para-1"
    assert [(d["term"], d["elementId"]) for d in body["context"]["definitions"]] == [("Messgerät", "doc/chp-1/art-3/pt-1")]
    external = [f for f in findings if f.get("citation", "").startswith("Artikel 5")]
    assert external and external[0]["status"] == "unresolved" and "External" in external[0]["reason"]


def test_a_citation_of_another_act_with_several_numbers_or_a_named_law_stays_unresolved():
    """Benchmark 2026-12-09: "Artikel 2 Nummern 7 und 8 der Verordnung (EG) Nr. 1272/2008" was read as the act's own
    Article 2, "§ 31 des Gesetzes über überwachungsbedürftige Anlagen" as the law's own § 31."""
    eu = copy.deepcopy(EU)
    eu["structure"][1]["children"][0]["children"][0]["text"] += (" Artikel 3 Nummern 1 und 2 der Richtlinie 2098/1/EU gelten entsprechend;"
                                                                 " Anhang I Teile 2 und 3 der Verordnung (EG) Nr. 2097/1 bleibt unberührt.")
    body, findings, _ = chunk_body(eu, "doc/chp-2/art-7")
    assert ids(body["context"]["referencedProvisions"]) == ["doc/annex-2"]
    for citation in ("Artikel 3", "Anhang I"):  # not reported as a provision of this act that is missing
        external = [f for f in findings if f.get("citation") == citation and f["status"] == "unresolved"]
        assert external and "External" in external[0]["reason"]
    german = copy.deepcopy(GERMAN)
    german["structure"][1]["children"][1]["children"][0]["text"] += " § 5 des Gesetzes über erfundene Anlagen bleibt unberührt."
    body, findings, _ = chunk_body(german, "doc/teil-2/par-6")
    assert "doc/teil-2/par-5" not in ids(body["context"].get("referencedProvisions", []))
    external = next(f for f in findings if f.get("citation") == "§ 5")
    assert external["status"] == "unresolved" and "External" in external["reason"]


def test_a_reference_without_element_is_linked_when_its_whole_citation_names_one_provision_of_the_document():
    rules = [{"id": "r-1", "references": [
        {"citation": "Artikel 2 Absatz 1", "relationship": "depends_on"}, {"citation": "Anhang II"},
        {"citation": "Artikel 5 der Verordnung (EU) 2099/1"}, {"citation": "Artikel 3 Nummern 1 und 2 der Richtlinie 2098/1/EU"},
        {"citation": "Artikel 2 und 3"}, {"citation": "Anhang IX"}, {"citation": "Anhang II", "element": "doc/annex-2"}]}]
    linked = link_citations(rules, EU)
    assert [r.get("element") for r in rules[0]["references"]] == [
        "doc/chp-1/art-2/para-1", "doc/annex-2", None, None, None, None, "doc/annex-2"]
    assert linked == [{"rule": "r-1", "citation": "Artikel 2 Absatz 1", "element": "doc/chp-1/art-2/para-1"},
                      {"rule": "r-1", "citation": "Anhang II", "element": "doc/annex-2"}]
    german = [{"id": "r-2", "references": [{"citation": "§ 1 Abs. 2 Satz 1"}, {"citation": "§ 5 des Gesetzes über erfundene Anlagen"},
                                           {"citation": "§ 34 Abs. 1 BauGB"}]}]
    link_citations(german, GERMAN)
    assert [r.get("element") for r in german[0]["references"]] == ["doc/teil-1/par-1/abs-2", None, None]


def test_a_german_law_is_not_searched_for_eu_citations():
    legal = copy.deepcopy(GERMAN)
    legal["structure"][1]["children"][0]["children"][0]["text"] += " Artikel 2 gilt."
    body, findings, _ = chunk_body(legal, "doc/teil-2/par-5")
    assert body["context"]["referencedProvisions"] == [] and not [f for f in findings if "Artikel" in f.get("citation", "")]


def standard() -> dict:
    def clause(id_, number, title, text=None, children=()):
        node = {"id": id_, "type": "clause", "number": number, "title": title, "pages": [1], "children": list(children)}
        return {**node, "text": text} if text else node
    return {
        "schemaVersion": "2.0", "id": "fts-9901", "title": "Fiktive Prüfspezifikation 9901", "documentType": "technical_standard",
        "language": "de", "version": {"date": "2061-01"}, "structure": [
            clause("doc/c-1", "1", "Anwendungsbereich", "Diese Spezifikation gilt für erfundene Laufstege; sie gilt nicht für Leitern."),
            clause("doc/c-3", "3", "Begriffe", children=[
                {"id": "doc/c-3/c-3_1", "type": "definition", "number": "3.1", "title": "Laufsteg", "pages": [1], "children": [
                    {"id": "doc/c-3/c-3_1/txt-1", "type": "text", "text": "begehbare erfundene Fläche", "pages": [1]}]}]),
            clause("doc/c-5", "5", "Anforderungen", children=[
                clause("doc/c-5/c-5_1", "5.1", "Breite", "Der Laufsteg muss mindestens 993 mm breit sein.")]),
        ]}


def test_a_standard_receives_its_scope_clause_and_the_definition_element_of_a_used_term():
    body, _, _ = chunk_body(standard(), "doc/c-5")
    assert ids(body["context"]["applicability"]) == ["doc/c-1"]
    assert [(d["term"], d["elementId"]) for d in body["context"]["definitions"]] == [("Laufsteg", "doc/c-3/c-3_1")]


@pytest.mark.parametrize("legal", [GERMAN, EU, standard()], ids=["german", "eu", "standard"])
def test_the_system_prompt_explains_global_and_local_applicability(legal):
    chunk = plan_chunks(legal)[1][-1]
    system = prompt.system_prompt(legal)
    request, _ = prepare_chunk(legal, chunk, BedrockConfig(), system)
    assert "Rules do not repeat their scope" in system and "`applicability` (stated elsewhere" in system
    assert request.fits


# ── incoming exceptions: a provision elsewhere that excepts the target ────────────────────────────────────────────────

def with_section(legal: dict, part: int, node: dict) -> dict:
    legal = copy.deepcopy(legal)
    legal["structure"][part]["children"].append(node)
    return legal


def exceptions_of(body: dict) -> list[tuple[str, str, str]]:
    return [(e["elementId"], e["excepts"], e["citation"]) for e in body["context"].get("incomingExceptions", [])]


def test_german_law_supplies_a_derogation_elsewhere_to_the_provision_it_excepts_and_only_there():
    legal = with_section(GERMAN, 1, section("doc/teil-2/par-7", "7", "Sonderfälle",
                                            "Abweichend von § 5 genügt für Pavillons auf Messen ein Abstand von 1 m; § 9 bleibt unberührt.",
                                            "§ 6 gilt nicht für Wege nach § 5 aus Holz.",
                                            "Ausgenommen sind Anlagen nach § 10."))
    body, findings, _ = chunk_body(legal, "doc/teil-2/par-5")
    # the derogation is supplied; the sentence that disapplies § 6 only mentions § 5 and is no exception to it
    assert exceptions_of(body) == [("doc/teil-2/par-7/abs-1", "doc/teil-2/par-5", "§ 5")]
    assert "doc/teil-3/par-9" not in json.dumps(body["context"]["incomingExceptions"])  # its own citations are not followed
    body, _, _ = chunk_body(legal, "doc/teil-2/par-6")
    assert exceptions_of(body) == [("doc/teil-2/par-7/abs-2", "doc/teil-2/par-6", "§ 6")]
    body, findings, _ = chunk_body(legal, "doc/teil-3/par-10")  # "ausgenommen" is no clear exception to § 10
    assert "incomingExceptions" not in body["context"]
    assert [(f["status"], f["elementId"]) for f in findings if f.get("context") == "exception"] == [("uncertain", "doc/teil-2/par-7/abs-3")]
    assert not [f for f in body["contextFindings"] if f.get("context")]  # uncertain and included items stay in the report
    body, _, _ = chunk_body(legal, "doc/teil-2/par-7")  # the excepting provision itself gets no incoming context
    assert "incomingExceptions" not in body["context"]


def test_an_incoming_exception_shares_the_budget_and_is_reported_when_omitted(monkeypatch):
    legal = with_section(GERMAN, 1, section("doc/teil-2/par-7", "7", "Sonderfälle", "§ 5 ist auf Messen nicht anzuwenden."))
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", 10)
    body, findings, _ = chunk_body(legal, "doc/teil-2/par-5")
    assert "incomingExceptions" not in body["context"]
    assert {"context": "exception", "elementId": "doc/teil-2/par-7/abs-1", "excepts": "doc/teil-2/par-5", "citation": "§ 5",
            "status": "omitted", "reason": "The exception context exceeds the token budget"} in findings


def selected_body(legal: dict, *selected: str):
    chunks = plan_chunks(legal, list(selected))[1]
    request, findings = prepare_chunk(legal, chunks[0], BedrockConfig())
    return json.loads(request.user.split("\n", 1)[1]), findings


OPENING = "Pavillons müssen einen festen Boden haben."


@pytest.mark.parametrize("exception, excepted", [
    ("Absatz 1 gilt nicht für Pavillons unter 10 m² Grundfläche.", True), ("Abweichend von Absatz 1 genügt bei Messen eine Matte.", True),
    ("Die Absätze 1 und 2 gelten nicht für Zelte.", True), ("Absatz 1 Satz 1 ist auf Messen nicht anzuwenden.", True),
    ("Absatz 1 gilt auch für Zelte.", False), ("Absatz 2 gilt nicht für Zelte nach Absatz 1.", False), ("Zelte nach Absatz 1 sind anzuzeigen.", False),
    # the same exception in another order of words
    ("Für Zelte gilt Absatz 1 nicht.", True), ("Auf Zelte findet Absatz 1 keine Anwendung.", True), ("Auf Zelte ist Absatz 1 nicht anzuwenden.", True),
    ("Zelte sind von Absatz 1 ausgenommen.", True), ("Von Absatz 1 kann auf Messen abgewichen werden.", True),
    ("Die Anforderungen des Absatzes 1 gelten nicht für Zelte.", True), ("Statt des Bodens nach Absatz 1 genügt bei Messen eine Matte.", True),
    # what says "nicht" of something else extends the provision, or leaves it as it is
    ("Absatz 1 gilt auch für nicht genutzte Pavillons.", False), ("Absatz 1 gilt auch, wenn der Pavillon nicht genutzt wird.", False),
    ("Absatz 1 gilt nicht nur für Pavillons, sondern auch für Zelte.", False), ("Absatz 2 gilt für Zelte nach Absatz 1 nicht.", False),
    ("Unbeschadet des Absatzes 1 sind Zelte zu prüfen.", False),
    # it is not the first citation that counts
    ("Zelte nach Absatz 1 sind anzuzeigen. Absatz 1 gilt nicht für Zelte unter 10 m².", True), ("Absatz 1 gilt auch für Zelte. Abweichend von Absatz 1 genügt bei Messen eine Matte.", True),
])
def test_an_exception_that_cites_its_neighbour_reaches_a_neighbour_selected_alone(exception, excepted):
    """"Absatz 1 gilt nicht für …" two paragraphs on: whoever selects Absatz 1 alone gets a requirement without its exception."""
    legal = with_section(GERMAN, 1, section("doc/teil-2/par-7", "7", "Böden", OPENING, "Böden müssen eben sein.", exception))
    body, findings = selected_body(legal, "doc/teil-2/par-7/abs-1")
    assert [(e, x) for e, x, _ in exceptions_of(body)] == [("doc/teil-2/par-7/abs-3", "doc/teil-2/par-7/abs-1")] * excepted
    # with its neighbours in the target, it is no context
    assert exceptions_of(selected_body(legal, "doc/teil-2/par-7")[0]) == []


def test_an_exception_to_one_sentence_reaches_only_the_part_that_holds_the_sentence():
    legal = with_section(GERMAN, 1, section("doc/teil-2/par-7", "7", "Böden", "1 Pavillons müssen einen festen Boden haben. 2 Er muss eben sein.",
                                            "Absatz 1 Satz 2 gilt nicht für Pavillons auf Messen.", "Abweichend von Satz 1 genügt eine Matte."))
    body, _ = selected_body(legal, "doc/teil-2/par-7/abs-1")
    # "Satz 1" in Absatz 3 is the first sentence of Absatz 3 itself: no exception to Absatz 1
    assert [e for e, *_ in exceptions_of(body)] == ["doc/teil-2/par-7/abs-2"]


@pytest.mark.parametrize("exception, excepted", [("Paragraph 1 shall not apply to booths.", True), ("Paragraphs 1 and 2 do not apply to tents.", True), ("By way of derogation from paragraph 1, a mat suffices at fairs.", True),
                                                 ("Tents shall be exempt from paragraph 1.", True), ("Booths are not subject to the requirements of paragraph 1.", True),
                                                 ("Paragraph 1 shall also apply to tents.", False), ("Paragraph 1 applies also to pavilions that are not used.", False)])
def test_a_relative_exception_of_an_eu_act_is_found_as_well(exception, excepted):
    legal = {"schemaVersion": "2.0", "id": "act", "title": "Invented Regulation on Pavilions", "documentType": "eu_regulation", "legalSystem": "eu", "language": "en", "structure": [
        {"id": "doc/art-4", "type": "article", "number": "4", "title": "Floors", "children": [
            {"id": f"doc/art-4/para-{k}", "type": "paragraph", "number": str(k), "marker": f"{k}.", "text": text}
            for k, text in enumerate(("Pavilions shall have a firm floor.", exception), 1)]}]}
    body, _ = selected_body(legal, "doc/art-4/para-1")
    assert [(e, x) for e, x, _ in exceptions_of(body)] == [("doc/art-4/para-2", "doc/art-4/para-1")] * excepted


def test_the_text_that_closes_a_divided_list_is_given_to_every_part_of_it():
    """"Satz 1 gilt nicht für Zelte." after the last of sixty items holds for each of them. It was in the last part only."""
    items = [f"eine Vorrichtung der Bauart {k} mit verschließbaren, besonders gekennzeichneten und jährlich geprüften Türen aus nicht brennbaren Stoffen, "
             f"die von außen ohne Schlüssel zu öffnen sind und höchstens {k} kg wiegen," for k in range(1, 61)]
    legal = with_section(GERMAN, 1, section("doc/teil-2/par-7", "7", "Pavillons auf Messen", "Pavillons müssen haben:", "Sie sind jährlich zu prüfen."))
    listed = legal["structure"][1]["children"][-1]["children"][0]
    listed["children"] = [{"id": f"{listed['id']}/nr-{k}", "type": "number", "number": f"{k}.", "marker": f"{k}.", "text": t, "pages": [1]} for k, t in enumerate(items, 1)]
    listed["children"].append({"id": f"{listed['id']}/txt-1", "type": "text", "text": "Satz 1 gilt nicht für Zelte.", "pages": [1]})
    said = [prepare_chunk(legal, c, BedrockConfig())[0].user for c in plan_chunks(legal)[1]]
    holding = [s for s in said if "Vorrichtung der Bauart" in s]
    assert len(holding) > 1 and all(s.count("Satz 1 gilt nicht für Zelte.") == 1 and "Pavillons müssen haben:" in s for s in holding)
    # so it is for an item that is selected alone, and the next paragraph closes no list
    body, _ = selected_body(legal, f"{listed['id']}/nr-2")
    said = json.dumps(body["context"]["governingText"], ensure_ascii=False)
    assert "Satz 1 gilt nicht für Zelte." in said and "jährlich zu prüfen" not in said and "Bauart 3 " not in said


# ── the general points of an annex and the opening of a clause reach a section selected alone ─────────────────────────
def annex(*opening):
    return {"schemaVersion": "2.0", "id": "act", "title": "Erfundene Richtlinie", "documentType": "eu_directive", "legalSystem": "eu", "language": "de", "structure": [
        {"id": "doc/annex-1", "type": "annex", "number": "I", "title": "Anforderungen", "children": [
            {"id": "doc/annex-1/txt-1", "type": "text", "text": opening[0]},
            *[{"id": f"doc/annex-1/pt-{k}", "type": "point", "number": str(k), "marker": f"{k}.", "text": text} for k, text in enumerate(opening[1:], 1)],
            {"id": "doc/annex-1/sec-1", "type": "heading", "number": "1.1", "title": "Böden", "children": [
                {"id": "doc/annex-1/sec-1/txt-1", "type": "text", "text": "Böden müssen eben sein."}]},
            {"id": "doc/annex-1/sec-2", "type": "heading", "number": "1.2", "title": "Wände", "children": [
                {"id": "doc/annex-1/sec-2/txt-1", "type": "text", "text": "Wände müssen fest sein."}]}]}]}


GENERAL = ("ALLGEMEINE GRUNDSÄTZE", "Die Anforderungen dieses Anhangs gelten nur, wenn die betreffende Gefährdung besteht.")


def test_a_selected_section_of_an_annex_is_given_the_general_points_that_govern_it():
    body, findings = selected_body(annex(*GENERAL), "doc/annex-1/sec-1")
    assert ids(body["context"]["governingText"]) == ["doc/annex-1/txt-1", "doc/annex-1/pt-1"]
    said = json.dumps(body["context"]["governingText"], ensure_ascii=False)
    assert GENERAL[1] in said and "Wände" not in said and GENERAL[1] not in json.dumps(body["target"], ensure_ascii=False)
    assert "governingText" not in selected_body(annex(*GENERAL), "doc/annex-1")[0]["context"]  # selected as a whole, it has them
    assert ids(selected_body(annex(*GENERAL), "doc/annex-1/pt-1")[0]["context"]["governingText"]) == ["doc/annex-1/txt-1"]  # a point only its introduction


def test_the_provisions_a_table_of_corresponding_articles_names_are_not_given_with_it():
    legal = annex(*GENERAL)
    legal["structure"] += [
        {"id": "doc/art-1", "type": "article", "number": "1", "title": "Böden", "text": "Böden müssen eben sein."},
        {"id": "doc/annex-2", "type": "annex", "number": "II", "title": "Entsprechungstabelle", "children": [
            {"id": "doc/annex-2/txt-1", "type": "text", "text": "Die Angaben folgen Anhang I."},
            {"id": "doc/annex-2/tab-1", "type": "table", "rows": [["Alt", "Neu"], ["Artikel 1", "Artikel 1"]]}]}]
    body, _ = selected_body(legal, "doc/annex-2")
    assert ids(body["context"]["referencedProvisions"]) == ["doc/annex-1"]  # what its text cites


def test_general_points_too_long_for_every_part_are_reported_and_not_cut_silently():
    body, findings = selected_body(annex(GENERAL[0], "Es gelten die folgenden Grundsätze. " * 400, GENERAL[1]), "doc/annex-1/sec-1")
    said = json.dumps(body["context"], ensure_ascii=False)
    assert "Grundsätze. Es gelten" not in said and GENERAL[1] in said  # the short condition after the long point is still given
    [left_out] = [f for f in findings if f.get("context") == "governing" and f["status"] == "omitted"]
    assert left_out["elementId"] == "doc/annex-1/pt-1" and "too long" in left_out["reason"]


def test_german_citations_spelled_out_resolve_the_absatz_and_another_statute_stays_unresolved():
    legal = copy.deepcopy(GERMAN)
    legal["structure"][1]["children"][1]["children"][0]["text"] += (" § 1 Absatz 2 gilt entsprechend; "
                                                                    "§ 2 Absatz 1 der Strafprozessordnung bleibt unberührt.")
    body, findings, _ = chunk_body(legal, "doc/teil-2/par-6")
    # § 1 is the applicability provision, given in full: the cited Absatz resolves into it and is not given twice
    cited = next(f for f in findings if f.get("citation") == "§ 1 Absatz 2")
    assert cited["status"] == "included" and cited["elementId"] == "doc/teil-1/par-1/abs-2"
    assert "doc/teil-1/par-1/abs-2" not in ids(body["context"].get("referencedProvisions", []))
    external = next(f for f in findings if f.get("citation") == "§ 2 Absatz 1")
    assert external["status"] == "unresolved" and "External" in external["reason"]


def test_eu_derogation_in_an_annex_reaches_the_article_and_an_annex_part_is_resolved():
    legal = copy.deepcopy(EU)
    legal["structure"].append({"id": "doc/annex-3", "type": "annex", "number": "III", "title": "SONDERFÄLLE", "children": [
        {"id": "doc/annex-3/part-a", "type": "part", "number": "A", "children": [
            {"id": "doc/annex-3/part-a/txt-1", "type": "text",
             "text": "Abweichend von Artikel 7 Absatz 1 genügt bei Schulgeräten eine Anzeige ohne Skala."}]},
        {"id": "doc/annex-3/part-b", "type": "part", "number": "B", "children": [
            {"id": "doc/annex-3/part-b/txt-1", "type": "text", "text": "Prüfgeräte werden jährlich geprüft."}]}]})
    legal["structure"][1]["children"][0]["children"].append(
        {"id": "doc/chp-2/art-7/para-2", "type": "paragraph", "number": "2", "text": "Die Prüfung nach Anhang III Teil B wird dokumentiert; "
                                                                                       "Artikel 3 Absatz 1 gilt."})
    body, findings, _ = chunk_body(legal, "doc/chp-2/art-7")
    assert exceptions_of(body) == [("doc/annex-3/part-a/txt-1", "doc/chp-2/art-7/para-1", "Artikel 7 Absatz 1")]
    assert "doc/annex-3/part-b" in ids(body["context"]["referencedProvisions"])  # the part, not the whole annex
    wrong_type = next(f for f in findings if f.get("citation") == "Artikel 3 Absatz 1")  # Article 3 has points, not paragraphs
    assert wrong_type["status"] == "unresolved"


def test_a_standard_supplies_a_disapplication_found_through_its_resolved_cross_references():
    legal = standard()
    text = "Abweichend von 5.1 genügen für Wartungsstege 870 mm."
    legal["structure"].append({"id": "doc/c-6", "type": "clause", "number": "6", "title": "Wartungsstege", "pages": [1], "text": text})
    legal["crossReferences"] = [{"id": "xref/1", "sourceElementId": "doc/c-6", "start": 15, "end": 18, "text": "5.1", "kind": "clause",
                                 "number": "5.1", "targetElementId": "doc/c-5/c-5_1", "status": "resolved"}]
    assert text[15:18] == "5.1"
    body, _, _ = chunk_body(legal, "doc/c-5")
    assert exceptions_of(body) == [("doc/c-6", "doc/c-5/c-5_1", "5.1")]
    body, _, _ = chunk_body(legal, "doc/c-6")  # outgoing, the same reference is ordinary context
    assert ids(body["context"]["referencedProvisions"]) == ["doc/c-5/c-5_1"] and "incomingExceptions" not in body["context"]


@pytest.mark.parametrize("legal", [GERMAN, EU, standard()], ids=["german", "eu", "standard"])
def test_the_system_prompt_explains_incoming_exceptions(legal):
    assert "`incomingExceptions` (provisions elsewhere that derogate from the target" in prompt.system_prompt(legal)
