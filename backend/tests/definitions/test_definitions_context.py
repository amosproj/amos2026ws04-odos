"""Context enrichment of definitions (odos.definitions.context) and the citation resolution it
relies on (odos.definitions.citations).

What a definition's surrounding text says about it: exclusions and inclusions, related definitions, symbols and
calculation candidates, provisions that cite it, and the status of its scope. Every item quotes its evidence verbatim
with its location; a term or symbol that merely occurs is never a semantic relation. All documents are invented
(fictional acts and standards, numbers 99xxx, years 2060+); the German law and the standard go through the real parser.
"""

import json

import pytest
from docling_synthetic import build, item
from jsonschema import Draft202012Validator
from test_definitions_extraction import legal, node, run
from test_technical_standard_parser import Doc

from odos.definitions.citations import Citations, Sentences
from odos.definitions.model import published_schema
from odos.definitions.structure import Document
from odos.legal_json.exporter import to_legal_json
from odos.parsing import parse_document


def li(text: str, page: int, marker: str) -> dict:
    return item("list_item", text, page, marker=marker, enumerated=True)


LAW_ITEMS = [
    item("section_header", "Gesetz über erfundene Glimmtürme (Glimmturmgesetz – GlTG)", 1),
    item("section_header", "§ 1 Anwendungsbereich", 1),
    item("text", "(1) Dieses Gesetz gilt für Glimmtürme.", 1),
    item("text", "(2) Es gilt nicht für Glimmtürme auf Schiffen.", 1),
    item("text", "(3) Glimmtürme müssen jährlich geprüft werden.", 1),
    item("section_header", "§ 2 Begriffsbestimmungen", 1),
    item("text", "(1) Im Sinne dieses Gesetzes sind", 1),
    li("Glimmtürme: erdachte Türme, die nachts schwach leuchten;", 1, "1."),
    li("Turmwarte: Personen, die einen Glimmturm beaufsichtigen.", 1, "2."),
    item("text", "(2) 1 Leuchtsäulen aus Papier gelten nicht als Glimmtürme. 2 Als Turmwarte gelten auch Gemeinden, die einen Glimmturm "
                 "betreiben.", 1),
    item("section_header", "§ 3 Abstände", 2),
    item("text", "(1) 1 Der Schutzabstand bemisst sich nach der Glimmhöhe. 2 Glimmhöhe ist das Maß vom Boden bis zur Spitze des Glimmturms. "
                 "3 Antennen werden der Glimmhöhe hinzugerechnet. 4 Die Sätze 1 bis 3 gelten für Glimmmasten entsprechend. "
                 "5 Das sich ergebende Maß ist G.", 2),
    item("text", "(2) Der Schutzabstand beträgt 0,5 G, mindestens 3 m.", 2),
    item("section_header", "§ 4 Verweisungen", 2),
    item("text", "(1) Für Glimmtürme im Sinne des § 2 Absatz 1 Nummer 1 gilt die Anlage.", 2),
    item("text", "(2) Die Glimmhöhe nach § 3 Absatz 1 Satz 2 darf 40 m nicht überschreiten.", 2),
    item("text", "(3) § 2 Absatz 1 des erfundenen Turmgesetzes bleibt unberührt.", 2),
    item("text", "(4) Der Begriff des Turmwarts bestimmt sich im Übrigen nach § 9 der erfundenen Wartenverordnung.", 2),
    item("section_header", "§ 5 Prüfung", 3),
    item("text", "(1) Im Sinne dieses Absatzes ist Prüftag der erste Montag eines Monats.", 3),
    item("text", "(2) Ein Prüfbericht ist eine Liste der Prüftage eines Jahres.", 3),
]

EU_ENGLISH = legal(
    node("art-1", "article", None,
         node("art-1/para-1", "paragraph", "This Regulation lays down rules for fictional snow fences.", marker="1."),
         node("art-1/para-2", "paragraph", "This Regulation shall not apply to snow fences used by the armed forces.", marker="2."),
         node("art-1/para-3", "paragraph", "A Fence Register (hereinafter ‘the Register’) is established.", marker="3."),
         marker="Article 1", title="Subject matter"),
    node("art-2", "article", None,
         node("art-2/intro", "text", "For the purposes of this Regulation, the following definitions apply:"),
         node("art-2/pt-1", "point", "‘snow fence’ means a fictional barrier that slows drifting snow;", marker="(1)"),
         node("art-2/pt-2", "point", "‘fence keeper’ means any person responsible for a snow fence;", marker="(2)"),
         marker="Article 2", title="Definitions"),
    node("art-3", "article", None,
         node("art-3/para-1", "paragraph", "Wooden pallets shall not be considered as snow fences.", marker="1."),
         node("art-3/para-2", "paragraph", "Fence keepers of snow fences as defined in point (1) of Article 2 shall enter them in the Register.",
              marker="2."),
         node("art-3/para-3", "paragraph", "Point (2) of Article 2 of Directive (EU) 2069/99031 shall remain unaffected.", marker="3."),
         marker="Article 3", title="Obligations"),
    language="en",
)


@pytest.fixture(scope="module")
def law(tmp_path_factory) -> dict:
    path = build(tmp_path_factory.mktemp("law") / "docling_raw.json", 3, LAW_ITEMS)
    return to_legal_json(parse_document(path, "german_law")).model_dump(mode="json", by_alias=True, exclude_none=True)


@pytest.fixture(scope="module")
def standard(tmp_path_factory) -> dict:
    d = Doc(pages=3, header="ISO 99931:2071")
    d.h("ISO 99931:2071", 1).x("Fictional hail counters", 1).x("Invented test document. Not issued by any standards body.", 1)
    d.h("1 Scope", 1).x("This document specifies fictional hail counters.", 1)
    d.h("3 Terms and definitions", 1).x("For the purposes of this document, the following terms and definitions apply.", 1)
    d.h("3.1", 1).h("hail counter", 1).x("device that counts hailstones falling on a plate", 1)
    d.x("Note 1 to entry: A rain gauge is not a hail counter.", 1)
    d.h("3.2", 1).h("plate", 1).x("flat part of the hail counter (3.1) that the hailstones strike", 1)
    d.h("3.3", 1).h("impact rate", 1).x("number of hailstones striking the plate per minute", 1)
    d.h("4 Count", 2).x("The corrected count shall be calculated using Formula (1):", 2).x("N = r × t − e        (1)", 2, label="formula")
    d.x("where", 2).x("N is the corrected count;", 2).x("r is the impact rate;", 2).x("t is the duration, in minutes;", 2)
    d.x("e is the error allowance.", 2).x("The error allowance also covers hailstones that bounce twice.", 2)
    d.h("5 Requirements", 3).h("5.1 Plate", 3).x("The plate shall be made of steel (see 3.2).", 3)
    d.h("5.2 Display", 3).x("The corrected count N shall be displayed at all times.", 3)
    raw = d.save(tmp_path_factory.mktemp("standard") / "docling_raw.json")
    return to_legal_json(parse_document(raw, "technical_standard")).model_dump(mode="json", by_alias=True, exclude_none=True)


def definitions(document: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for d in run(document)["definitions"]:
        out.setdefault(d["term"]["original"], []).append(d)
    return out


def context(definition: dict, type_: str | None = None) -> list[dict]:
    return [c for c in definition["context"] if type_ is None or c["type"] == type_]


def summary(definition: dict) -> set[tuple[str, str, str]]:
    """(type, certainty, verbatim text) of every context item."""
    return {(c["type"], c["certainty"], c["text"]) for c in definition["context"]}


# ── German law ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_exclusion_and_inclusion_but_not_applicability_or_obligations(law):
    found = definitions(law)
    tuerme, warte = found["Glimmtürme"], found["Turmwarte"][0]
    assert len(tuerme) == 1  # "gelten nicht als Glimmtürme" excludes from the term: it is no second (deeming) definition
    assert summary(tuerme[0]) >= {("exclusion", "explicit", "1 Leuchtsäulen aus Papier gelten nicht als Glimmtürme.")}
    texts = {c["text"] for c in tuerme[0]["context"]}
    assert not any("Schiffen" in t or "geprüft" in t for t in texts)  # applicability and an obligation are no context
    # a deeming extends the term: a supplementary definition, not an inclusion ("Hierzu zählen …")
    assert ("supplementary_definition", "explicit", "2 Als Turmwarte gelten auch Gemeinden, die einen Glimmturm betreiben.") in summary(warte)
    assert ("supplementary_definition", "explicit",
            "Der Begriff des Turmwarts bestimmt sich im Übrigen nach § 9 der erfundenen Wartenverordnung.") in summary(warte)


def test_calculation_candidates_result_symbol_and_application_accordingly(law):
    hoehe = definitions(law)["Glimmhöhe"][0]
    # the definition alone stays the definition, without its printed Satz number (extractor 1.3.2)
    assert hoehe["text"] == "Glimmhöhe ist das Maß vom Boden bis zur Spitze des Glimmturms."
    assert {(c["certainty"], c["text"]) for c in context(hoehe, "calculation")} == {
        ("candidate", "1 Der Schutzabstand bemisst sich nach der Glimmhöhe."), ("candidate", "3 Antennen werden der Glimmhöhe hinzugerechnet.")}
    [result] = context(hoehe, "result_symbol")
    assert (result["certainty"], result["symbol"], result["text"]) == ("candidate", "G", "5 Das sich ergebende Maß ist G.")
    [usage] = context(hoehe, "symbol_usage")
    assert (usage["certainty"], usage["symbol"], usage["elementId"]) == ("lexical", "G", "doc/par-3/abs-2")
    [accordingly] = context(hoehe, "applies_accordingly")
    assert accordingly["text"] == "4 Die Sätze 1 bis 3 gelten für Glimmmasten entsprechend." and accordingly["certainty"] == "explicit"


def test_citations_resolve_inside_the_document_and_never_to_another_act(law):
    found = definitions(law)
    [tuerme_cited] = context(found["Glimmtürme"][0], "cited_by")
    assert (tuerme_cited["elementId"], tuerme_cited["citation"]) == ("doc/par-4/abs-1", "§ 4 (1)")
    [hoehe_cited] = context(found["Glimmhöhe"][0], "cited_by")
    assert hoehe_cited["text"] == "Die Glimmhöhe nach § 3 Absatz 1 Satz 2 darf 40 m nicht überschreiten."
    assert hoehe_cited["targetElementId"] == "doc/par-3/abs-1" and hoehe_cited["sentenceId"] == "doc/par-4/abs-2/s1"
    every = [c for ds in found.values() for d in ds for c in d["context"]]
    assert not any("Turmgesetzes" in c["text"] for c in every)  # § 2 Absatz 1 *des erfundenen Turmgesetzes*


def test_scope_status_explicit_inferred_unresolved_with_evidence(law):
    found = definitions(law)
    assert found["Glimmtürme"][0]["scope"]["status"] == "explicit"
    assert found["Glimmtürme"][0]["scope"]["evidence"] == [{"type": "phrase", "text": "Im Sinne dieses Gesetzes", "elementId": "doc/par-2/abs-1"}]
    hoehe = found["Glimmhöhe"][0]["scope"]  # embedded, no phrase: its use in § 4 is recorded but proves nothing
    assert (hoehe["status"], hoehe["kind"], [e["type"] for e in hoehe["evidence"]]) == ("unresolved", "document", ["used_outside"])
    pruefbericht = found["Prüfbericht"][0]  # uses Prüftag, defined for § 5 (1) only: unresolved
    assert pruefbericht["scope"]["status"] == "unresolved"
    assert pruefbericht["scope"]["evidence"] == [{"type": "depends_on_local", "targetDefinitionId": found["Prüftag"][0]["id"]}]
    assert not context(pruefbericht, "uses_definition")  # a term used outside the scope of its definition is not linked


def test_related_definitions_lexical_only_within_scope(law):
    found = definitions(law)
    uses = {(c["certainty"], c["targetDefinitionId"], c["text"]) for c in context(found["Glimmhöhe"][0], "uses_definition")}
    assert uses == {("lexical", found["Glimmtürme"][0]["id"], "Glimmturms")}


# ── technical standard (English, ISO layout) ─────────────────────────────────────────────────────────────────────────
def test_formula_legend_symbols_denote_terms_and_legend_notes_qualify(standard):
    found = definitions(standard)
    for symbol in "rte":  # operands; N is the formula's result
        [formula] = context(found[symbol][0], "formula")
        assert (formula["certainty"], formula["targetElementId"]) == ("explicit", "doc/c-4/f-1")
    [result] = context(found["N"][0], "result_symbol")
    assert (result["certainty"], result["targetElementId"], result["symbol"], result["text"]) == ("explicit", "doc/c-4/f-1", "N", "N = r × t − e")
    [denotes] = context(found["r"][0], "denotes")  # "r is the impact rate": the description names term 3.3
    assert (denotes["targetDefinitionId"], denotes["text"]) == (found["impact rate"][0]["id"], "impact rate")
    assert ("inclusion", "explicit", "The error allowance also covers hailstones that bounce twice.") in summary(found["e"][0])
    # the statement after the legend names the error allowance: it concerns e, not every symbol of the formula
    assert not any(c["type"] == "qualification" for c in found["N"][0]["context"])
    [usage] = context(found["N"][0], "symbol_usage")
    assert (usage["symbol"], usage["elementId"]) == ("N", "doc/c-5/c-5_2/txt-1")
    assert not context(found["N"][0], "exclusion") and not context(found["e"][0], "exclusion")


def test_terms_clause_notes_numbered_references_and_see_citations(standard):
    found = definitions(standard)
    counter, plate = found["hail counter"][0], found["plate"][0]
    assert ("exclusion", "explicit", "A rain gauge is not a hail counter.") in summary(counter)
    assert {(c["certainty"], c["targetDefinitionId"]) for c in context(plate, "uses_definition")} == {("explicit", counter["id"])}
    assert plate["references"] == [{"kind": "internal", "text": "3.1", "target": None, "targetElementId": "doc/c-3/c-3_1", "status": "resolved",
                                    "citationStatus": "resolved", "elementId": "doc/c-3/c-3_2/txt-1", "start": 31, "end": 34}]
    [cited] = context(plate, "cited_by")
    assert (cited["text"], cited["targetElementId"]) == ("The plate shall be made of steel (see 3.2).", "doc/c-3/c-3_2")
    assert counter["scope"]["status"] == "explicit"


# ── EU-style act (English) ───────────────────────────────────────────────────────────────────────────────────────────
def test_eu_exclusion_point_citation_external_directive_and_forward_scope():
    found = definitions(EU_ENGLISH)
    fence, keeper = found["snow fence"][0], found["fence keeper"][0]
    assert summary(fence) == {
        ("exclusion", "explicit", "Wooden pallets shall not be considered as snow fences."),
        ("cited_by", "explicit", "Fence keepers of snow fences as defined in point (1) of Article 2 shall enter them in the Register.")}
    assert summary(keeper) == {("uses_definition", "lexical", "snow fence")}  # point (2) of Article 2 *of Directive …*: not this act
    register = found["Register"][0]["scope"]
    assert register["status"] == "inferred" and {e["type"] for e in register["evidence"]} == {"used_outside", "forward_reference"}


# ── invariants ───────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture(params=["law", "standard", "eu"])
def document(request) -> dict:
    return EU_ENGLISH if request.param == "eu" else request.getfixturevalue(request.param)


def test_every_item_quotes_its_source_verbatim_and_points_at_existing_places(document):
    output = run(document)
    d, ix = Document(document), Sentences(Document(document))
    ids = {x["id"] for x in output["definitions"]}
    assert any(x["context"] for x in output["definitions"])
    for x in output["definitions"]:
        for c in x["context"]:
            assert c["elementId"] in d.nodes and c["citation"]
            if c.get("start") is not None:
                assert d.text(c["elementId"])[c["start"]:c["end"]] == c["text"]
            if c.get("sentenceId"):
                assert any(s.sid == c["sentenceId"] and s.range_at(c["elementId"], c["start"]) for s in ix.in_element(c["elementId"]))
            assert c.get("targetDefinitionId") in (None, *ids) and c.get("targetDefinitionId") != x["id"]
            assert c.get("targetElementId") is None or c["targetElementId"] in d.nodes
        for e in x["scope"]["evidence"]:
            assert e.get("elementId") is None or e["elementId"] in d.nodes
            assert e.get("targetDefinitionId") in (None, *ids)
    assert list(Draft202012Validator(published_schema()).iter_errors(json.loads(json.dumps(output)))) == []


def test_context_is_deterministic(document):
    assert run(document) == run(document)


# ── citation resolution ──────────────────────────────────────────────────────────────────────────────────────────────
CITING = legal(
    node("par-1", "section", None,
         node("par-1/abs-1", "subsection", "Erster Satz. Zweiter Satz. Dritter Satz.", marker="(1)"),
         node("par-1/abs-2", "subsection", "Absatz 1 Satz 2 gilt auch hier. Die Sätze 1 bis 3 von Absatz 1 gelten entsprechend. "
                                           "Die §§ 1 Abs. 1, 2 Abs. 2 bleiben unberührt.", marker="(2)"),
         marker="§ 1", title="Erstens"),
    node("par-2", "section", None,
         node("par-2/abs-1", "subsection", "Noch ein Satz.", marker="(1)"),
         node("par-2/abs-2", "subsection", "Absatz 1 gilt. § 1 Absatz 1 des erfundenen Mühlengesetzes bleibt unberührt.", marker="(2)"),
         marker="§ 2", title="Zweitens"),
)


def resolved(text: str, element: str) -> list[tuple[str, bool, list[tuple[str, list[int] | None]]]]:
    d = Document(CITING)
    found = Citations(d, Sentences(d)).find(text, element)
    return [(c.text, c.external, [(t.element, sorted(t.sentences) if t.sentences else None) for t in c.targets]) for c in found]


def test_relative_citations_resolve_inside_the_citing_section_with_sentences():
    assert resolved("Absatz 1 Satz 2 gilt auch hier.", "par-1/abs-2") == [("Absatz 1 Satz 2", False, [("par-1/abs-1", [2])])]
    assert resolved("Die Sätze 1 bis 3 von Absatz 1 gelten entsprechend.", "par-1/abs-2")[0][2] == [("par-1/abs-1", [1, 2, 3])]
    assert resolved("Absatz 1 gilt.", "par-2/abs-2") == [("Absatz 1", False, [("par-2/abs-1", None)])]  # § 2 (1), not § 1 (1)


def test_citations_of_another_act_and_ambiguous_lists_have_no_target():
    [(_, external, targets)] = resolved("§ 1 Absatz 1 des erfundenen Mühlengesetzes bleibt unberührt.", "par-2/abs-2")
    assert external and targets == []
    # in § 1, "2 Abs. 2" is § 2 Absatz 2: never the Absatz 2 of § 1, and not guessed either
    assert resolved("Die §§ 1 Abs. 1, 2 Abs. 2 bleiben unberührt.", "par-1/abs-2") == [
        ("§§ 1 Abs. 1", False, [("par-1/abs-1", None)]), ("Abs. 2", False, [])]
    assert resolved("Absätze 1 und 2 Satz 1 gelten.", "par-2/abs-2")[0][2] == [("par-2/abs-1", [1]), ("par-2/abs-2", [1])]


def test_internal_reference_wording_is_not_mistaken_for_another_act():
    document = legal(node("par-2", "section", None,
                          node("par-2/abs-1", "subsection", "Im Sinne dieses Gesetzes ist",
                               node("par-2/abs-1/nr-1", "number", "„Glimmturm“ ein erdachter Turm, der nachts leuchtet;", marker="1."),
                               node("par-2/abs-1/nr-2", "number", "„Halter“ eine Person im Sinne der Nummer 1, die Glimmtürme betreiben lassen;",
                                    marker="2."), marker="(1)"),
                          marker="§ 2", title="Begriffsbestimmungen"))
    halter = definitions(document)["Halter"][0]  # "betreiben" ends in "en", "contract" contains "act": neither is an act
    assert halter["references"] == [{"kind": "internal", "text": "im Sinne der Nummer 1", "target": None,
                                     "targetElementId": "par-2/abs-1/nr-1", "status": "resolved", "citationStatus": "resolved",
                                     "elementId": "par-2/abs-1/nr-2", "start": 21, "end": 42}]


def test_an_exclusion_inside_the_definition_text_is_a_qualification_quoting_only_its_clause():
    item_text = ("„Halter“ eine Person, die einen Glimmturm betreibt; Gemeinden, die nur den Strom liefern, gelten jedoch nicht als Halter; "
                 "die Aufsicht bleibt unberührt;")
    document = legal(node("par-2", "section", None,
                          node("par-2/abs-1", "subsection", "Im Sinne dieses Gesetzes ist",
                               node("par-2/abs-1/nr-1", "number", item_text, marker="1."), marker="(1)"),
                          marker="§ 2", title="Begriffsbestimmungen"))
    halter = definitions(document)["Halter"][0]
    clause = "Gemeinden, die nur den Strom liefern, gelten jedoch nicht als Halter"
    assert [q for q in halter["qualifications"] if q["kind"] == "exclusion"] == [
        {"kind": "exclusion", "text": clause, "elementId": "par-2/abs-1/nr-1", "start": item_text.index(clause), "end": item_text.index(clause) + len(clause)}]
    assert not context(halter, "exclusion")  # inside the definition text: a qualification, not context


# ── circular genus words, supplements, names ─────────────────────────────────────────────────────────
def test_a_genus_word_is_not_read_as_the_definition_that_is_built_on_the_defined_term():
    doc = legal(node("par-2", "section", None,
                     node("par-2/abs-1", "subsection", "Leuchtende Anlagen sind aus Glimmsteinen errichtete Anlagen."),
                     node("par-2/abs-2", "subsection", "Anlagen sind leuchtende Anlagen sowie andere Leuchteinrichtungen."),
                     germanType="Paragraph", marker="§ 2", title="Begriffsbestimmungen"))
    found = definitions(doc)
    targets = {d["id"]: d["term"]["original"] for ds in found.values() for d in ds}
    uses = lambda term: {targets[c["targetDefinitionId"]] for c in context(found[term][0], "uses_definition")}  # noqa: E731
    assert uses("Leuchtende Anlagen") == set()  # "… errichtete Anlagen" is the ordinary word: "Anlagen" is defined through it
    assert uses("Anlagen") == {"Leuchtende Anlagen"}


def test_a_definition_that_names_the_narrower_term_only_as_an_alternative_is_still_used_by_it():
    doc = legal(node("art-3", "article", None, node("art-3/txt-1", "text", "Für die Zwecke dieser Verordnung bezeichnet der Ausdruck"),
                     node("art-3/pt-1", "point", "„Glockenspiel“ eine Gesamtheit gestimmter Glocken oder eine Gruppe unvollständiger Glockenspiele;", marker="1."),
                     node("art-3/pt-2", "point", "„unvollständiges Glockenspiel“ eine Gesamtheit, die fast ein Glockenspiel bildet.", marker="2."),
                     title="Begriffsbestimmungen"))
    found = definitions(doc)
    targets = {d["id"]: d["term"]["original"] for ds in found.values() for d in ds}
    uses = {targets[c["targetDefinitionId"]] for c in context(found["unvollständiges Glockenspiel"][0], "uses_definition")}
    assert uses == {"Glockenspiel"}  # its genus is "Gesamtheit"; "Glockenspiel" names only one alternative there


def test_what_is_said_about_a_term_belongs_to_its_definition_not_to_a_supplement():
    doc = legal(
        node("art-2", "article", None, node("art-2/txt-1", "text", "Für die Zwecke dieser Verordnung bezeichnet der Ausdruck"),
             node("art-2/pt-1", "point", "„Glockenanlage“ zwei oder mehr Glocken, die gemeinsam geläutet werden;", marker="1."),
             node("art-2/pt-2", "point", "„Glocke“ ein Klangkörper aus erfundenem Metall.", marker="2."), title="Begriffsbestimmungen"),
        node("art-3", "article", None,
             node("art-3/para-1", "paragraph", "Als Glockenanlage gilt auch eine einzelne Glocke mit mehreren Klöppeln.", marker="1."),
             node("art-3/para-2", "paragraph", "Eine Glockenanlage ist keine Sirene im Sinne der erfundenen Richtlinie 2099/99013/EU.", marker="2."),
             title="Glockenanlagen"))
    found = definitions(doc)
    base, supplement = sorted(found["Glockenanlage"], key=lambda d: d["category"] != "definition")
    assert supplement["category"] == "supplementary" and definiens_text(supplement) == "eine einzelne Glocke mit mehreren Klöppeln"
    assert {c["type"] for c in supplement["context"]} == {"extends", "uses_definition"}  # no distinction here
    assert ("supplementary_definition", "explicit", "Als Glockenanlage gilt auch eine einzelne Glocke mit mehreren Klöppeln.") in summary(base)
    assert any(c["type"] == "distinction" for c in base["context"])


def test_a_lowercase_term_inside_a_title_case_name_is_not_a_use():
    doc = legal(node("art-1", "article", None,
                     node("art-1/para-1", "paragraph", "A Lantern Coordination Office (hereinafter ‘the Office’) is established.", marker="1."),
                     title="Subject matter"),
                node("art-2", "article", None, node("art-2/pt-1", "point", "‘lantern’ means a portable light of invented design;", marker="(1)"),
                     title="Definitions"), language="en")
    found = definitions(doc)
    assert context(found["Office"][0], "uses_definition") == []


def definiens_text(definition: dict) -> str | None:
    return definition["definiens"]["text"] if definition["definiens"] else None
