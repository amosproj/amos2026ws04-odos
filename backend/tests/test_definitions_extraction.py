"""Definition extraction from Legal JSON (odos.definitions): German law, EU law and technical standards.

All documents are invented (fictional acts, standard numbers 99xxx, years 2060+); no real legal or standard text.
"""

import copy
import json

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from technical_standard_synthetic import TERM, TERM_ID, standard_legal_json

from odos.definitions import extract_definitions
from odos.definitions.model import SCHEMA_PATH, Definition, json_schema, published_schema


def node(eid: str, type_: str, text: str | None = None, *children: dict, **extra) -> dict:
    out = {"id": eid, "type": type_, **extra}
    if text is not None:
        out["text"] = text
    if children:
        out["children"] = list(children)
    return out


def legal(*structure: dict, language: str = "de", **extra) -> dict:
    return {"id": "fictional", "language": language, "structure": list(structure), **extra}


def by_term(document: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for d in document["definitions"]:
        out.setdefault(d["term"]["citationForm"] or d["term"]["original"], []).append(d)
    return out


def run(document: dict) -> dict:
    return extract_definitions(document).dump()


def core(scope: dict) -> dict:
    """Where a definition applies; its status and evidence are tested in test_definitions_context.py."""
    return {k: v for k, v in scope.items() if k not in ("status", "evidence")}


def texts(document: dict) -> dict[str, str]:
    found = {}

    def walk(items):
        for n in items:
            found[n["id"]] = n.get("text") or ""
            walk(n.get("children", []))

    walk(document["structure"])
    return found


# ── fictional documents ──────────────────────────────────────────────────────────────────────────────────────────────
GERMAN_LAW = legal(
    node("par-1", "section", "Dieses Gesetz gilt für Quirlwerke.", germanType="Paragraph", marker="§ 1", title="Anwendungsbereich", pages=[1]),
    node("par-2", "section", None,
         node("par-2/abs-1", "subsection", "Im Sinne dieses Gesetzes ist",
              node("par-2/abs-1/nr-1", "number", "„Quirlwerk“ eine erdachte Anlage zum Mischen von Wolken, ausgenommen Handquirle;",
                   germanType="Nummer", marker="1.", pages=[1]),
              node("par-2/abs-1/nr-2", "number", "„Betreiberin“ oder „Betreiber“ wer ein Quirlwerk im Sinne der Nummer 1 betreibt;",
                   germanType="Nummer", marker="2.", pages=[1]),
              node("par-2/abs-1/nr-3", "number", "„Mischgut“ jeder Stoff, der",
                   node("par-2/abs-1/nr-3/bst-a", "letter", "in einem Quirlwerk verarbeitet wird oder", germanType="Buchstabe", marker="a)", pages=[1]),
                   node("par-2/abs-1/nr-3/bst-b", "letter", "zur Verarbeitung bereitgehalten wird.", germanType="Buchstabe", marker="b)", pages=[2]),
                   germanType="Nummer", marker="3.", pages=[1]),
              germanType="Absatz", marker="(1)", pages=[1]),
         node("par-2/abs-2", "subsection", "Wohnwolken sind Wolken, die überwiegend dem Wohnen dienen. Sie umfassen auch Ferienwolken, "
                                           "soweit sie dauerhaft bewohnt werden.", germanType="Absatz", marker="(2)", pages=[2]),
         germanType="Paragraph", marker="§ 2", title="Begriffsbestimmungen", pages=[1, 2]),
    node("par-3", "section", None,
         node("par-3/abs-1", "subsection", "Die zuständige Stelle des Landes (Aufsichtsstelle) prüft jedes Quirlwerk jährlich.",
              germanType="Absatz", marker="(1)", pages=[2]),
         node("par-3/abs-2", "subsection", "Unter baulichen Mischanlagen versteht man fest mit dem Boden verbundene Quirlwerke.",
              germanType="Absatz", marker="(2)", pages=[2]),
         node("par-3/abs-3", "subsection", "Im Sinne dieses Absatzes ist Prüfgut auch das Mischgut einer Ferienwolke. "
                                           "Der Antrag ist schriftlich zu stellen.", germanType="Absatz", marker="(3)", pages=[3]),
         germanType="Paragraph", marker="§ 3", title="Prüfung", pages=[2, 3]),
    node("teil-2", "part", None,
         node("teil-2/par-40", "section", None,
              node("teil-2/par-40/abs-1", "subsection", "Quirlwerke sind schwimmende Mischanlagen mit eigenem Antrieb.", germanType="Absatz", marker="(1)", pages=[4]),
              germanType="Paragraph", marker="§ 40", title="Begriffe", pages=[4]),
         germanType="Teil", marker="Teil 2", title="Schwimmende Anlagen", pages=[4]),
)

EU_ENGLISH = legal(
    node("art-1", "article", None,
         node("art-1/para-1", "paragraph", "This Regulation establishes a European Cloud Mixing Registry (‘the Registry’).", marker="1.", pages=[1]),
         germanType="Artikel", marker="Article 1", title="Subject matter", pages=[1]),
    node("art-2", "article", None,
         node("art-2/intro", "text", "For the purposes of this Regulation, the following definitions apply:", pages=[1]),
         node("art-2/pt-1", "point", "‘cloud mixer’ means a fictional device for mixing clouds, including its control unit;", marker="(1)", pages=[1]),
         node("art-2/pt-2", "point", "‘operator’ means any natural or legal person who operates a cloud mixer;", marker="(2)", pages=[1]),
         node("art-2/pt-3", "point", "‘rain cloud’ has the meaning given in point 4 of Article 2 of Regulation (EU) 2061/99017;", marker="(3)", pages=[2]),
         germanType="Artikel", marker="Article 2", title="Definitions", pages=[1, 2]),
    node("art-3", "article", None,
         node("art-3/para-1", "paragraph", "In this Regulation, the expression ‘release’ shall be understood as the controlled emptying of a cloud mixer.",
              marker="1.", pages=[2]),
         germanType="Artikel", marker="Article 3", title="Release", pages=[2]),
    language="en",
)

STANDARD = legal(
    node("c-3", "clause", None,
         node("c-3/intro", "text", "Für die Anwendung dieses Dokuments gelten die Begriffe nach DIN 99071 und die folgenden Begriffe.", pages=[3]),
         node("c-3/c-3_1", "definition", None,
              node("c-3/c-3_1/txt-1", "text", "erdachtes Gerät, das Wolken nach Farbe sortiert", pages=[3]),
              node("c-3/c-3_1/note-1", "note", "Anmerkung 1 zum Begriff: Graue Wolken werden nicht sortiert.", pages=[3]),
              number="3.1", title="Wolkensortierer", pages=[3]),
         node("c-3/c-3_2", "definition", None, number="3.2", title="Farbstufe", pages=[3]),
         node("c-3/c-3_3", "definition", None,
              node("c-3/c-3_3/txt-1", "text", "Ein Wolkenkanal ist ein offener Leitweg. Eine Wolkenschleuse ist ein verschließbarer Leitweg.", pages=[4]),
              number="3.3", title="Wolkenkanal und Wolkenschleuse", pages=[4]),
         number="3", title="Begriffe", germanType="Abschnitt", pages=[3, 4]),
    node("c-4", "clause", None,
         node("c-4/tab-1", "table", None, rows=[["Symbol", "Bedeutung", "Einheit"], ["v", "Sortiergeschwindigkeit", "m/s"], ["n", "Anzahl der Fächer", "1"]],
              pages=[5]),
         node("c-4/f-1", "formula", "L = v · t", variables=[{"symbol": "L", "description": "Leitweglänge", "elementId": "c-4/leg-1"}], pages=[5]),
         node("c-4/leg-1", "text", "L = Leitweglänge in Metern", pages=[5]),
         number="4", title="Sortierung", germanType="Abschnitt", pages=[5]),
)


# ── German law ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_numbered_definitions_with_quoted_terms_aliases_and_nested_letters():
    found = by_term(run(GERMAN_LAW))
    quirlwerk = next(d for d in found["Quirlwerk"] if d["provenance"]["anchorElementId"] == "par-2/abs-1/nr-1")
    assert (quirlwerk["kind"], quirlwerk["location"]) == ("list_item", "dedicated")
    assert quirlwerk["text"] == "„Quirlwerk“ eine erdachte Anlage zum Mischen von Wolken, ausgenommen Handquirle;"
    assert quirlwerk["provenance"]["citation"] == "§ 2 (1) 1."
    assert core(quirlwerk["scope"]) == {"kind": "document", "governsElementId": None, "basis": "text", "phrase": "Im Sinne dieses Gesetzes"}
    assert quirlwerk["scope"]["status"] == "explicit"
    assert quirlwerk["scope"]["evidence"] == [{"type": "phrase", "text": "Im Sinne dieses Gesetzes", "elementId": "par-2/abs-1"}]
    start = quirlwerk["text"].index("ausgenommen")
    assert quirlwerk["qualifications"] == [{"kind": "exception", "text": "ausgenommen Handquirle", "elementId": "par-2/abs-1/nr-1",
                                            "start": start, "end": start + len("ausgenommen Handquirle")}]
    betreiber = found["Betreiberin"][0]
    assert betreiber["term"]["aliases"] == ["Betreiber"]
    # the context layer resolves an internal reference to its element
    assert betreiber["references"] == [{"kind": "internal", "text": "im Sinne der Nummer 1", "target": None,
                                        "targetElementId": "par-2/abs-1/nr-1", "status": "resolved", "citationStatus": "resolved",
                                        "elementId": "par-2/abs-1/nr-2", "start": 49, "end": 70}]
    mischgut = found["Mischgut"][0]  # the item and both of its letters, on two pages
    assert mischgut["provenance"]["elementIds"] == ["par-2/abs-1/nr-3", "par-2/abs-1/nr-3/bst-a", "par-2/abs-1/nr-3/bst-b"]
    assert mischgut["text"] == "„Mischgut“ jeder Stoff, der in einem Quirlwerk verarbeitet wird oder zur Verarbeitung bereitgehalten wird."
    assert mischgut["provenance"]["pages"] == [1, 2] and "spans_pages" in mischgut["uncertainty"]


def test_multi_sentence_provision_keeps_every_sentence_and_its_condition():
    wohnwolken = by_term(run(GERMAN_LAW))["Wohnwolken"][0]
    assert wohnwolken["kind"] == "provision"
    assert wohnwolken["text"] == ("Wohnwolken sind Wolken, die überwiegend dem Wohnen dienen. Sie umfassen auch Ferienwolken, "
                                  "soweit sie dauerhaft bewohnt werden.")
    assert [(q["kind"], q["text"]) for q in wohnwolken["qualifications"]] == [("condition", "soweit sie dauerhaft bewohnt werden")]


def test_embedded_definitions_parenthetical_oblique_case_and_paragraph_scope():
    found = by_term(run(GERMAN_LAW))
    assert found["Aufsichtsstelle"][0]["kind"] == "parenthetical"
    assert found["Aufsichtsstelle"][0]["scope"]["basis"] == "default" and "scope_default" in found["Aufsichtsstelle"][0]["uncertainty"]
    bauliche = found["bauliche Mischanlagen"][0]  # the nominative of the adjective; nouns are kept as written
    assert bauliche["term"] == {"original": "baulichen Mischanlagen", "normalized": "bauliche mischanlagen", "citationForm": "bauliche Mischanlagen",
                                "aliases": [], "designations": []}
    assert bauliche["method"] == ["unter-versteht-man"] and bauliche["location"] == "embedded"
    pruefgut = found["Prüfgut"][0]
    assert core(pruefgut["scope"]) == {"kind": "paragraph", "governsElementId": "par-3/abs-3", "basis": "text", "phrase": "Im Sinne dieses Absatzes"}
    assert pruefgut["text"] == "Im Sinne dieses Absatzes ist Prüfgut auch das Mischgut einer Ferienwolke."
    assert "extension" in pruefgut["uncertainty"]


def test_same_term_with_different_scope_and_meaning_is_kept_twice_and_linked():
    quirlwerke = {d["provenance"]["anchorElementId"]: d for d in run(GERMAN_LAW)["definitions"] if d["term"]["normalized"] in ("quirlwerk", "quirlwerke")}
    assert set(quirlwerke) == {"par-2/abs-1/nr-1", "teil-2/par-40/abs-1"}
    first, second = quirlwerke["par-2/abs-1/nr-1"], quirlwerke["teil-2/par-40/abs-1"]
    assert first["text"] != second["text"]
    assert core(second["scope"]) == {"kind": "part", "governsElementId": "teil-2", "basis": "structure", "phrase": None}
    assert second["scope"]["status"] == "inferred"
    # the normalized terms differ (singular, plural): not linked; a second singular definition would be
    same = copy.deepcopy(GERMAN_LAW)
    same["structure"][3]["children"][0]["children"][0]["text"] = "Quirlwerk ist eine schwimmende Mischanlage mit eigenem Antrieb."
    linked = [d for d in run(same)["definitions"] if d["term"]["normalized"] == "quirlwerk"]
    assert len(linked) == 2 and linked[0]["id"] != linked[1]["id"]
    assert linked[0]["sameTermIds"] == [linked[1]["id"]] and linked[1]["sameTermIds"] == [linked[0]["id"]]
    assert all("duplicate_term" in d["uncertainty"] for d in linked)


def test_ordinary_provisions_are_not_definitions():
    terms = {d["term"]["original"] for d in run(GERMAN_LAW)["definitions"]}
    assert not terms & {"Antrag", "Dieses Gesetz", "Die zuständige Stelle des Landes"}
    obligations = legal(node("par-9", "section", "Der Antrag ist schriftlich zu stellen. Die Behörde kann Ausnahmen zulassen. "
                                                 "Die Anlage muss jährlich geprüft werden.", marker="§ 9", pages=[1]))
    assert run(obligations)["definitions"] == []


def test_soft_hyphens_are_removed_from_the_term_but_kept_in_the_text():
    document = legal(node("par-2", "section", None,
                          node("par-2/nr-1", "number", "„Wolken­ speicher“ eine erdachte Halle für Wolken;", marker="1."),
                          marker="§ 2", title="Begriffsbestimmungen"))
    definition = run(document)["definitions"][0]
    assert definition["term"]["original"] == "Wolkenspeicher"
    assert definition["text"] == "„Wolken­ speicher“ eine erdachte Halle für Wolken;"


# ── EU law (English) ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_eu_points_means_inclusion_and_external_meaning():
    output = run(EU_ENGLISH)
    found = by_term(output)
    mixer = found["cloud mixer"][0]
    assert mixer["provenance"]["citation"] == "Article 2 (1)"
    assert mixer["scope"]["phrase"] == "For the purposes of this Regulation" and mixer["scope"]["kind"] == "document"
    assert [(q["kind"], q["text"]) for q in mixer["qualifications"]] == [("inclusion", "including its control unit")]
    rain = found["rain cloud"][0]
    assert rain["references"][0]["kind"] == "external"
    assert rain["references"][0]["target"] == "Regulation (EU) 2061/99017 Article 2 point 4"  # 1.3: instrument first
    assert "point 4 of Article 2 of Regulation (EU) 2061/99017" in rain["references"][0]["text"]
    assert "external_definition" in rain["uncertainty"]
    assert "external_definition" not in found["operator"][0]["uncertainty"]


def test_eu_understood_as_and_quoted_designation():
    found = by_term(run(EU_ENGLISH))
    release = found["release"][0]
    assert (release["method"], release["kind"], release["location"]) == (["understood-as"], "sentence", "embedded")
    assert release["scope"]["phrase"] == "In this Regulation"
    registry = found["Registry"]
    assert len(registry) == 1 and registry[0]["kind"] == "parenthetical"


def test_definitions_imported_from_another_act():
    document = legal(node("art-2", "article", None,
                          node("art-2/intro", "text", "In addition to the definitions in Regulation (EU) 2062/99018, the following definitions apply:"),
                          node("art-2/pt-1", "point", "‘mixing day’ means a day on which clouds are mixed;", marker="(1)"),
                          marker="Article 2", title="Definitions"), language="en")
    output = run(document)
    assert output["importedDefinitions"] == [{"elementId": "art-2/intro", "text": "In addition to the definitions in Regulation (EU) 2062/99018",
                                              "target": "Regulation (EU) 2062/99018"}]
    assert [d["term"]["original"] for d in output["definitions"]] == ["mixing day"]


# ── technical standards ──────────────────────────────────────────────────────────────────────────────────────────────
def test_term_entries_notes_missing_text_and_two_terms_in_one_entry():
    output = run(STANDARD)
    found = by_term(output)
    sorter = found["Wolkensortierer"][0]
    assert (sorter["kind"], sorter["text"]) == ("term_entry", "erdachtes Gerät, das Wolken nach Farbe sortiert")
    assert [n["text"] for n in sorter["notes"]] == ["Anmerkung 1 zum Begriff: Graue Wolken werden nicht sortiert."]
    assert sorter["provenance"]["anchorElementId"] == "c-3/c-3_1"
    missing = found["Farbstufe"][0]  # a term without definition text: reported, never completed
    assert missing["text"] == "" and missing["parts"] == [] and "missing_definition_text" in missing["uncertainty"]
    assert found["Wolkenkanal"][0]["text"] == "Ein Wolkenkanal ist ein offener Leitweg."
    assert found["Wolkenschleuse"][0]["text"] == "Eine Wolkenschleuse ist ein verschließbarer Leitweg."
    assert output["importedDefinitions"][0]["target"] == "DIN 99071"


def test_two_terms_in_one_entry_that_cannot_be_split_are_flagged_ambiguous():
    document = copy.deepcopy(STANDARD)
    document["structure"][0]["children"][3]["children"][0]["text"] = "offene oder verschließbare Leitwege für Wolken"
    entry = by_term(run(document))["Wolkenkanal und Wolkenschleuse"][0]
    assert "ambiguous_term" in entry["uncertainty"] and entry["text"] == "offene oder verschließbare Leitwege für Wolken"


def test_symbol_table_rows_and_formula_legend():
    found = by_term(run(STANDARD))
    v = found["v"][0]
    assert v["parts"] == [{"elementId": "c-4/tab-1", "start": 0, "end": 0, "row": 1, "text": "v Sortiergeschwindigkeit"}]
    assert v["kind"] == "symbol" and v["method"] == ["symbol-table"]
    legend = found["L"][0]
    # 1.3: a legend symbol governs the provision that contains its formula, not only the formula node
    assert core(legend["scope"]) == {"kind": "clause", "governsElementId": "c-4", "basis": "structure", "phrase": None}
    assert legend["text"] == "L = Leitweglänge in Metern" and legend["provenance"]["anchorElementId"] == "c-4/leg-1"


def test_parsed_technical_standard_from_the_real_parser(tmp_path):
    output = run(standard_legal_json(tmp_path))
    entry = by_term(output)[TERM][0]
    assert entry["provenance"]["anchorElementId"] == TERM_ID
    assert entry["text"] == "erdachtes Instrument mit Glimmrad und Summkapsel"


# ── invariants: provenance, verbatim text, stable ids, schema ────────────────────────────────────────────────────────
@pytest.mark.parametrize("document", [GERMAN_LAW, EU_ENGLISH, STANDARD], ids=["de-law", "eu-en", "standard"])
def test_every_text_part_is_the_verbatim_source_range(document):
    source, output = texts(document), run(document)
    assert output["definitions"]
    for d in output["definitions"]:
        assert d["text"] == " ".join(p["text"] for p in d["parts"])
        for p in d["parts"] + d["notes"]:
            if p["row"] is None:
                assert source[p["elementId"]][p["start"]:p["end"]] == p["text"]
        for q in d["qualifications"]:
            assert source[q["elementId"]][q["start"]:q["end"]] == q["text"]
        assert d["provenance"]["anchorElementId"] in d["provenance"]["elementIds"]


def test_ids_are_stable_and_depend_only_on_place_and_term():
    first = {d["id"]: d["term"]["original"] for d in run(GERMAN_LAW)["definitions"]}
    assert first == {d["id"]: d["term"]["original"] for d in run(copy.deepcopy(GERMAN_LAW))["definitions"]}
    edited = copy.deepcopy(GERMAN_LAW)
    edited["structure"][0]["text"] = "Dieses Gesetz gilt für alle erdachten Quirlwerke."  # unrelated change
    edited["structure"][1]["children"][0]["children"][0]["text"] = "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;"
    second = {d["id"]: d["term"]["original"] for d in run(edited)["definitions"]}
    assert second == first  # a changed definition text keeps its id; the content hash changes instead
    assert run(edited)["legalJsonSha256"] != run(GERMAN_LAW)["legalJsonSha256"]


def test_document_without_definitions_gives_an_empty_valid_result():
    output = run(legal(node("par-1", "section", "Dieses Gesetz tritt am 1. Januar 2061 in Kraft.", marker="§ 1")))
    assert output["definitions"] == [] and output["importedDefinitions"] == []
    assert list(Draft202012Validator(published_schema()).iter_errors(output)) == []


def test_metadata_records_the_source_and_the_extractor():
    output = extract_definitions(EU_ENGLISH, source="reviewed").dump()
    assert output["$schema"].endswith("/odos-definitions/1.3/definitions.schema.json")
    assert (output["version"], output["language"], output["legalJsonSource"]) == ("1.3", "en", "reviewed")
    assert output["extractor"] == {"name": "odos.definitions", "version": "1.3.1", "approach": "legal-json-structure+regex"}
    assert len(output["legalJsonSha256"]) == 64


def test_definitions_json_1_3_is_the_only_published_schema():
    assert [p.relative_to(SCHEMA_PATH.parents[1]).as_posix() for p in SCHEMA_PATH.parents[1].rglob("*.json")] == ["1.3/definitions.schema.json"]
    assert published_schema()["properties"]["version"]["const"] == "1.3"


def test_published_schema_is_generated_from_the_models():
    assert published_schema() == json_schema(), f"regenerate {SCHEMA_PATH.name}: odos.definitions.model.write_schema()"
    Draft202012Validator.check_schema(published_schema())


@pytest.mark.parametrize("document", [GERMAN_LAW, EU_ENGLISH, STANDARD], ids=["de-law", "eu-en", "standard"])
def test_output_is_valid_against_the_published_schema(document):
    assert list(Draft202012Validator(published_schema()).iter_errors(json.loads(json.dumps(run(document))))) == []


def test_schema_and_model_refuse_paraphrased_text_and_unknown_fields():
    definition = run(GERMAN_LAW)["definitions"][0]
    with pytest.raises(ValidationError, match="verbatim"):
        Definition.model_validate({**definition, "text": definition["text"] + " (sinngemäß)"})
    with pytest.raises(ValidationError, match="missing_definition_text"):
        Definition.model_validate({**definition, "text": "", "parts": []})
    output = run(GERMAN_LAW)
    output["definitions"][0]["summary"] = "added"
    assert list(Draft202012Validator(published_schema()).iter_errors(output))


def test_a_title_line_before_the_first_part_does_not_make_its_definitions_part_scoped():
    document = legal(
        node("doc/title", "text", "Gesetz über erfundene Nebelleitungen"),
        node("teil-1", "part", None,
             node("teil-1/par-2", "section", None,
                  node("teil-1/par-2/abs-1", "subsection", "Leitungsabschnitte sind Teile einer Nebelleitung zwischen zwei Absperrungen.",
                       marker="(1)"),
                  marker="§ 2", title="Begriffsbestimmungen"),
             marker="Teil 1", title="Allgemeine Vorschriften"),
        node("teil-2", "part", None,
             node("teil-2/par-20", "section", None,
                  node("teil-2/par-20/abs-1", "subsection", "Inselnetze sind Nebelleitungen ohne Verbindung zum öffentlichen Netz.", marker="(1)"),
                  marker="§ 20", title="Begriffe"),
             marker="Teil 2", title="Inselnetze"))
    scopes = {d["term"]["original"]: d["scope"] for d in run(document)["definitions"]}
    assert core(scopes["Leitungsabschnitte"]) == {"kind": "document", "governsElementId": None, "basis": "structure", "phrase": None}
    assert core(scopes["Inselnetze"]) == {"kind": "part", "governsElementId": "teil-2", "basis": "structure", "phrase": None}
