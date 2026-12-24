"""Regression tests for the confirmed defects of the definition-extraction audit (Phase 1 probes, Phase 2 findings).

Each test states the generic behaviour that was wrong; all documents are invented (fictional fog, frost and tone devices),
no wording of the audited documents or of the benchmark is used.
"""

import copy
import json

from test_definitions_extraction import GERMAN_LAW, by_term, legal, node, run

from odos.artifact_names import DEFINITIONS_JSON, LEGAL_JSON
from odos.definitions import artifacts


def one(document: dict, term: str) -> dict:
    found = by_term(document)[term]
    assert len(found) == 1, found
    return found[0]


def context(definition: dict, type_: str) -> list[dict]:
    return [c for c in definition["context"] if c["type"] == type_]


# ── Phase 1 probes ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_notes_and_examples_never_become_normative_definitions():
    out = run(legal(node("c-1", "clause", None,
                         node("c-1/note-1", "note", "Nebelzähler sind Messgeräte, die Nebel erfassen."),
                         node("c-1/example-1", "example", "Nebelsenken sind Vertiefungen, in denen Nebel liegt."),
                         marker="1", title="Messung")))
    assert out["definitions"] == []


def test_a_nested_definitions_unit_does_not_hide_the_definitions_of_the_outer_unit():
    out = run(legal(node("par-1", "section", None,
                         node("par-1/txt-1", "text", "Nebelharfe: ein Instrument, das Nebel sichtbar macht."),
                         node("par-1/symbols", "clause", None, node("par-1/symbols/txt-1", "text", "N = Nebelanzahl"),
                              marker="1.1", title="Symbole"),
                         marker="§ 1", title="Begriffsbestimmungen")))
    terms = by_term(out)
    assert terms["Nebelharfe"][0]["definiens"]["text"] == "ein Instrument, das Nebel sichtbar macht"
    assert terms["N"][0]["definiens"]["text"] == "Nebelanzahl"


def test_a_reused_symbol_keeps_one_meaning_per_provision_without_cross_formula_context():
    out = run(legal(
        node("c-4", "clause", None,
             node("c-4/f-1", "formula", "Y = 2 X", variables=[{"symbol": "X", "description": "Nebellänge im ersten Abschnitt", "elementId": "c-4/leg-1"}]),
             node("c-4/leg-1", "text", "X = Nebellänge im ersten Abschnitt"), marker="4", title="Erste Messung"),
        node("c-5", "clause", None,
             node("c-5/f-1", "formula", "Z = 3 X", variables=[{"symbol": "X", "description": "Nebellänge im zweiten Abschnitt", "elementId": "c-5/leg-1"}]),
             node("c-5/leg-1", "text", "X = Nebellänge im zweiten Abschnitt"), marker="5", title="Zweite Messung")))
    first, second = sorted(by_term(out)["X"], key=lambda d: d["provenance"]["anchorElementId"])
    assert (first["scope"]["kind"], first["scope"]["governsElementId"]) == ("clause", "c-4")
    assert (second["scope"]["kind"], second["scope"]["governsElementId"]) == ("clause", "c-5")
    assert {c["targetElementId"] for c in context(first, "formula")} == {"c-4/f-1"}
    assert {c["targetElementId"] for c in context(second, "formula")} == {"c-5/f-1"}


def test_an_ordinary_statement_under_a_definitions_heading_is_not_a_definition():
    out = run(legal(node("par-2", "section", None, node("par-2/abs-1", "subsection", "Die Anlage ist betriebsbereit.", marker="(1)"),
                         marker="§ 2", title="Begriffe")))
    assert out["definitions"] == []


def test_a_requirement_after_a_formula_legend_is_not_a_qualification_of_its_symbols():
    out = run(legal(node("c-4", "clause", None,
                         node("c-4/f-1", "formula", "Y = 2 X", variables=[{"symbol": "X", "description": "calibration distance", "elementId": "c-4/leg-1"}]),
                         node("c-4/leg-1", "text", "X = calibration distance"),
                         node("c-4/txt-1", "text", "The device shall be inspected annually."),
                         marker="4", title="Calibration"), language="en"))
    x = one(out, "X")
    assert not any(c["elementId"] == "c-4/txt-1" for c in x["context"])


def test_a_later_requirement_is_neither_definition_text_nor_a_used_definition():
    out = run(legal(node("art-2", "article", None,
                         node("art-2/para-1", "paragraph", "A fog collector is a receptacle for condensed fog. The operator shall use a fog target.",
                              marker="1."),
                         node("art-2/para-2", "paragraph", "A fog target is a reference surface for calibration.", marker="2."),
                         marker="Article 2", title="Definitions"), language="en"))
    collector = one(out, "fog collector")
    assert collector["text"] == "A fog collector is a receptacle for condensed fog."
    assert context(collector, "uses_definition") == []


def test_a_citation_of_several_paragraphs_keeps_every_target_and_never_claims_the_parent():
    out = run(legal(
        node("art-1", "article", None, node("art-1/para-1", "paragraph", "Erster Absatz.", marker="1."),
             node("art-1/para-2", "paragraph", "Zweiter Absatz.", marker="2."), marker="Article 1", title="Anwendungsbereich"),
        node("art-2", "article", None, node("art-2/pt-1", "point", "„Nebelraum“ ein Raum nach Artikel 1 Absatz 1 und 2;", marker="(1)"),
             marker="Article 2", title="Begriffsbestimmungen")))
    refs = one(out, "Nebelraum")["references"]
    assert {(r["targetElementId"], r["status"]) for r in refs} == {("art-1/para-1", "resolved"), ("art-1/para-2", "resolved")}
    assert all(r["citationStatus"] == "resolved" and r["text"] == "Artikel 1 Absatz 1 und 2" for r in refs)


def test_a_damaged_but_parseable_artifact_is_regenerated_instead_of_served(tmp_path):
    (tmp_path / LEGAL_JSON).write_text(json.dumps(GERMAN_LAW, ensure_ascii=False), encoding="utf-8")
    artifacts.write_definitions(tmp_path)
    good = json.loads((tmp_path / DEFINITIONS_JSON).read_text(encoding="utf-8"))
    damaged = copy.deepcopy(good)
    damaged.pop("version")
    damaged["definitions"] = []
    (tmp_path / DEFINITIONS_JSON).write_text(json.dumps(damaged, ensure_ascii=False), encoding="utf-8")
    assert artifacts.definitions_status(tmp_path)["state"] == "stale"
    served = artifacts.current_definitions(tmp_path)
    assert served == good
    assert json.loads((tmp_path / DEFINITIONS_JSON).read_text(encoding="utf-8")) == good


# ── Phase 3 findings: citations ──────────────────────────────────────────────────────────────────────────────────────
def test_an_external_citation_names_the_instrument_first_without_inflection():
    out = run(legal(node("art-2", "article", None,
                         node("art-2/pt-1", "point", "„Dunstnorm“ eine Norm im Sinne des Artikels 3 Nummer 2 Buchstabe b der Verordnung (EU) Nr. 9999/2099;",
                              marker="1."), marker="Artikel 2", title="Begriffsbestimmungen")))
    refs = one(out, "Dunstnorm")["references"]
    assert [(r["kind"], r["target"]) for r in refs] == [("external", "Verordnung (EU) Nr. 9999/2099 Artikel 3 Nummer 2 Buchstabe b")]
    text = "Dunstnorm“ eine Norm im Sinne des Artikels 3 Nummer 2 Buchstabe b der Verordnung (EU) Nr. 9999/2099;"
    assert text[refs[0]["start"] - 1:refs[0]["end"] - 1] == refs[0]["text"] and refs[0]["text"].startswith("im Sinne des Artikels 3")


def test_an_inserted_definition_refers_to_the_provision_of_the_amended_act():
    out = run(legal(node("par-9", "section", None,
                         node("par-9/txt-1", "text", "In § 7 der Dunstverordnung wird folgender Satz eingefügt: „Dunstfalle ist eine Vorrichtung, "
                                                     "die Dunst vor dem Eintritt in eine Kammer abscheidet.“"),
                         marker="§ 9", title="Änderung der Dunstverordnung")))
    refs = one(out, "Dunstfalle")["references"]
    assert [(r["kind"], r["text"], r["target"]) for r in refs] == [("external", "§ 7 der Dunstverordnung", "Dunstverordnung § 7")]


def test_an_equation_number_is_cited_whether_the_equation_is_a_formula_or_a_numbered_text():
    for formula_type, cue in (("formula", "equation"), ("text", "Gleichung")):
        out = run(legal(node("c-5", "clause", None,
                             node("c-5/f-1", formula_type, "D = M / v (1)", marker="(1)"),
                             node("c-5/txt-1", "text", f"D ist die Dunstdichte nach {cue} (1)."), marker="5", title="Dunstdichte")))
        refs = [r for d in out["definitions"] for r in d["references"] if r["text"].endswith("(1)")]
        assert {(r["targetElementId"], r["status"], r["citationStatus"]) for r in refs} == {("c-5/f-1", "resolved", "resolved")}, formula_type


def test_a_citation_in_a_term_table_row_is_resolved_without_offsets():
    out = run(legal(
        node("c-2", "clause", None, node("c-2/c-2_1", "definition", None, node("c-2/c-2_1/txt-1", "text", "fog cell without condensate"),
                                         marker="2.1", title="empty fog cell"), marker="2", title="Terms and definitions"),
        node("annex-a", "annex", None, node("annex-a/tab-1", "table", rows=[["Term", "Definition"], ["dry volume", "volume of an empty fog cell as defined in 2.1"]]),
             marker="Annex A", title="Term table"), language="en"))
    refs = one(out, "dry volume")["references"]
    assert [(r["targetElementId"], r["elementId"], r["start"]) for r in refs] == [("c-2/c-2_1", "annex-a/tab-1", None)]


def test_a_citation_of_two_parts_of_an_annex_keeps_both_targets():
    out = run(legal(
        node("art-2", "article", None, node("art-2/pt-1", "point", "„Dunstakte“ die Angaben nach Anhang IV Teil A und Teil B;", marker="1."),
             marker="Artikel 2", title="Begriffsbestimmungen"),
        node("annex-4", "annex", None, node("annex-4/part-a", "part", None, node("annex-4/part-a/txt-1", "text", "Erste Angaben."), marker="Teil A"),
             node("annex-4/part-b", "part", None, node("annex-4/part-b/txt-1", "text", "Weitere Angaben."), marker="Teil B"), marker="ANHANG IV")))
    refs = one(out, "Dunstakte")["references"]
    assert {(r["targetElementId"], r["citationStatus"]) for r in refs} == {("annex-4/part-a", "resolved"), ("annex-4/part-b", "resolved")}


def test_an_anaphor_after_an_inclusion_excludes_from_the_same_definition():
    out = run(legal(node("par-2", "section", None,
                         node("par-2/abs-1", "subsection", "Dunstrohr ist eine Leitung, die zwei Dunstkammern verbindet.", marker="(1)"),
                         node("par-2/abs-2", "subsection", "Zu den Dunstrohren gehören insbesondere Ringleitungen. Steigrohre gehören nicht dazu.",
                              marker="(2)"), marker="§ 2", title="Begriffsbestimmungen")))
    pipe = one(out, "Dunstrohr")
    assert [c["text"] for c in context(pipe, "inclusion")] == ["Zu den Dunstrohren gehören insbesondere Ringleitungen."]
    assert [c["text"] for c in context(pipe, "exclusion")] == ["Steigrohre gehören nicht dazu."]


# ── Final improvement round ──────────────────────────────────────────────────────────────────────────────────────────
def test_a_closing_exception_or_inclusion_is_a_qualification_not_part_of_the_definiens():
    out = run(legal(node("c-3", "clause", None,
                         node("c-3/c-3_1", "definition", None, node("c-3/c-3_1/txt-1", "text", "Dunstkammer ohne Dunst; ausgenommen Kammern mit Restdunst"),
                              marker="3.1", title="Leerkammer"),
                         node("c-3/c-3_2", "definition", None,
                              node("c-3/c-3_2/txt-1", "text", "Dunstkammer mit Messfenster, einschließlich ihrer Halterung"),
                              marker="3.2", title="Sichtkammer"),
                         marker="3", title="Begriffe")))
    empty, sight = one(out, "Leerkammer"), one(out, "Sichtkammer")
    assert empty["definiens"]["text"] == "Dunstkammer ohne Dunst"
    assert [(q["kind"], q["text"]) for q in empty["qualifications"]] == [("exception", "ausgenommen Kammern mit Restdunst")]
    assert sight["definiens"]["text"] == "Dunstkammer mit Messfenster"
    assert [(q["kind"], q["text"]) for q in sight["qualifications"]] == [("inclusion", "einschließlich ihrer Halterung")]


def test_a_qualifying_cue_inside_the_defining_phrase_does_not_cut_it():
    out = run(legal(node("c-3", "clause", None,
                         node("c-3/c-3_1", "definition", None,
                              node("c-3/c-3_1/txt-1", "text", "any fog cell other than a sealed one"), marker="3.1", title="open cell"),
                         node("c-3/c-3_2", "definition", None,
                              node("c-3/c-3_2/txt-1", "text", "fog cell, including its lid, that is used for calibration"),
                              marker="3.2", title="reference cell"),
                         marker="3", title="Terms and definitions"), language="en"))
    assert one(out, "open cell")["definiens"]["text"] == "any fog cell other than a sealed one"
    assert one(out, "reference cell")["definiens"]["text"] == "fog cell, including its lid, that is used for calibration"


def test_a_deeming_extends_the_definition_and_a_following_anaphor_still_excludes_from_it():
    out = run(legal(node("art-3", "article", None,
                         node("art-3/para-1", "paragraph", "Dunstmodul ist ein Modul, das Dunst speichert.", marker="1."),
                         node("art-3/para-2", "paragraph", "Als Dunstmodul gilt auch ein Modul mit Fernabschaltung. Module ohne Energieversorgung "
                                                           "zählen nicht dazu.", marker="2."),
                         marker="Artikel 3", title="Begriffsbestimmungen")))
    base = next(d for d in by_term(out)["Dunstmodul"] if d["category"] == "definition")
    assert [c["text"] for c in context(base, "supplementary_definition")] == ["Als Dunstmodul gilt auch ein Modul mit Fernabschaltung."]
    assert context(base, "inclusion") == []
    assert [c["text"] for c in context(base, "exclusion")] == ["Module ohne Energieversorgung zählen nicht dazu."]


def test_a_citation_in_a_term_table_row_makes_the_used_definition_explicit():
    out = run(legal(
        node("c-2", "clause", None, node("c-2/c-2_1", "definition", None, node("c-2/c-2_1/txt-1", "text", "fog cell without condensate"),
                                         marker="2.1", title="empty fog cell"), marker="2", title="Terms and definitions"),
        node("annex-a", "annex", None, node("annex-a/tab-1", "table", rows=[["Term", "Definition"], ["dry volume", "volume of an empty fog cell as defined in 2.1"]]),
             marker="Annex A", title="Term table"), language="en"))
    uses = context(one(out, "dry volume"), "uses_definition")
    assert [(c["certainty"], c["elementId"], c.get("start"), c["targetDefinitionId"]) for c in uses] == \
        [("explicit", "annex-a/tab-1", None, one(out, "empty fog cell")["id"])]


def test_a_list_of_abbreviations_adds_the_short_form_to_the_term_the_document_defines():
    out = run(legal(
        node("c-3", "clause", None, node("c-3/c-3_1", "definition", None, node("c-3/c-3_1/txt-1", "text", "sealed cell that holds fog"),
                                         marker="3.1", title="fog cell"), marker="3", title="Terms and definitions"),
        node("c-4", "clause", None, node("c-4/tab-1", "table", rows=[["Symbol", "Term", "Unit"], ["m", "fog mass", "g"], ["FC", "fog cell", "-"]]),
             marker="4", title="Symbols and abbreviations"), language="en"))
    assert [(d["category"], d["term"]["aliases"]) for d in by_term(out)["fog cell"]] == [("definition", ["FC"])]
    assert ("fog cell", "designation_of_other") in [(x["term"], x["reason"]) for x in out["diagnostics"]]


def test_a_listed_abbreviation_is_searched_as_its_short_form_not_as_its_full_form():
    out = run(legal(
        node("c-3", "clause", None, node("c-3/c-3_1", "definition", None, node("c-3/c-3_1/txt-1", "text", "sealed box that holds sand"),
                                         marker="3.1", title="sand box"), marker="3", title="Terms and definitions"),
        node("c-4", "clause", None, node("c-4/tab-1", "table", rows=[["Symbol", "Term", "Unit"], ["m", "fog mass", "g"], ["FC", "fog cell", "-"]]),
             marker="4", title="Symbols and abbreviations"),
        node("c-5", "clause", None, node("c-5/txt-1", "text", "A fog cell is not a pressure vessel."), marker="5", title="Handling"),
        language="en"))
    listed = [d for d in by_term(out)["fog cell"] if d["category"] == "alias"]
    assert [d["term"]["aliases"] for d in listed] == [["FC"]]
    assert context(listed[0], "symbol_usage") == []  # "A fog cell is not …" uses the full form, not the abbreviation


def test_a_formula_is_cited_by_its_provision_without_its_equation_number():
    out = run(legal(node("par-3", "section", None,
                         node("par-3/abs-1", "subsection", None,
                              node("par-3/abs-1/txt-1", "text", "Die Dunstrate R wird wie folgt berechnet:"),
                              node("par-3/abs-1/f-1", "formula", "R = H / u", marker="(1)"), marker="(1)"),
                         marker="§ 3", title="Berechnung")))
    r = one(out, "R")
    assert (r["provenance"]["anchorElementId"], r["provenance"]["citation"]) == ("par-3/abs-1/f-1", "§ 3 (1)")


def test_an_equation_number_printed_after_an_equation_in_a_text_is_no_provision_marker():
    out = run(legal(node("par-3", "section", None,
                         node("par-3/abs-1", "subsection", None,
                              node("par-3/abs-1/txt-1", "text", "Die Dunstrate R wird nach Gleichung (1) bestimmt."),
                              node("par-3/abs-1/f-1", "text", "R = H / u (1)", marker="(1)"),
                              node("par-3/abs-1/txt-2", "text", "H die Dunstmasse in Gramm;"), marker="(1)"),
                         marker="§ 3", title="Berechnung")))
    assert {d["provenance"]["citation"] for d in out["definitions"]} == {"§ 3 (1)"}


# ── Phase 2 document findings: branches, conditions and boundaries (invented wording) ─────────────────────────────────
def quals(definition: dict) -> list[tuple[str, str]]:
    return [(q["kind"], q["text"]) for q in definition["qualifications"]]


def definitions_unit(*items: dict, lead: str = "Im Sinne dieses Gesetzes sind") -> dict:
    return legal(node("par-2", "section", None, node("par-2/abs-1", "subsection", lead, *items, marker="(1)"),
                      marker="§ 2", title="Begriffsbestimmungen"))


def test_dash_items_continue_a_defining_sentence_that_does_not_end():
    out = run(legal(node("art-4", "article", None,
                         node("art-4/txt-1", "text", "Im Sinne dieser Richtlinie gilt als „Nebelheber“ ein Hebezeug, das Nebel anhebt und bestimmt ist"),
                         node("art-4/txt-2", "text", "- zur Befüllung von Nebelkammern,"),
                         node("art-4/txt-3", "text", "- zur Entleerung von Nebelkammern."),
                         marker="Artikel 4", title="Nebelheber")))
    assert one(out, "Nebelheber")["definiens"]["text"] == ("ein Hebezeug, das Nebel anhebt und bestimmt ist - zur Befüllung von Nebelkammern, "
                                                          "- zur Entleerung von Nebelkammern")


def test_a_lead_clause_hands_its_role_to_each_list_item():
    out = run(legal(node("par-2", "section", None,
                         node("par-2/abs-1", "subsection", "Vernebeln ist das Erzeugen von Nebel. Das Vernebeln umfasst insbesondere:",
                              node("par-2/abs-1/nr-1", "number", "das Befüllen der Düsen,", marker="1."),
                              node("par-2/abs-1/nr-2", "number", "das Einstellen des Drucks.", marker="2."), marker="(1)"),
                         node("par-2/abs-2", "subsection", "Nebelanlagen sind ortsfeste Anlagen zur Nebelerzeugung. Nebelanlagen sind auch",
                              node("par-2/abs-2/nr-1", "number", "Nebelwagen und", marker="1."),
                              node("par-2/abs-2/nr-2", "number", "Nebelzelte.", marker="2."), marker="(2)"),
                         marker="§ 2", title="Begriffsbestimmungen")))
    assert quals(one(out, "Vernebeln")) == [("inclusion", "das Befüllen der Düsen"), ("inclusion", "das Einstellen des Drucks")]
    assert quals(one(out, "Nebelanlagen")) == [("supplementary", "Nebelwagen"), ("supplementary", "Nebelzelte")]


def test_later_clauses_about_the_term_extend_or_condition_it():
    out = run(definitions_unit(
        node("par-2/abs-1/nr-1", "number", "Nebelspeicher: mit dem Boden verbundene Behälter; eine Verbindung besteht auch dann, wenn der Behälter "
                                           "nur durch sein Gewicht ruht,", marker="1."),
        node("par-2/abs-1/nr-2", "number", "Nebelplätze: Arbeitsplätze im Freien. Ein Nebelplatz ist erst dann eingerichtet, wenn eine Düse "
                                           "einschließlich Zuleitung installiert ist,", marker="2."),
        node("par-2/abs-1/nr-3", "number", "Nebelwarte: Personen, die Nebelanlagen bedienen. Auszubildende gelten als Nebelwarte.", marker="3.")))
    assert quals(one(out, "Nebelspeicher")) == [("supplementary", "eine Verbindung besteht auch dann, wenn der Behälter nur durch sein Gewicht ruht")]
    assert quals(one(out, "Nebelplätze")) == [("condition", "Ein Nebelplatz ist erst dann eingerichtet, wenn eine Düse einschließlich Zuleitung "
                                                            "installiert ist")]
    assert quals(one(out, "Nebelwarte")) == [("supplementary", "Auszubildende gelten als Nebelwarte")]


def test_a_cue_inside_another_cue_and_a_cue_qualifying_one_conjunct_are_no_components_of_their_own():
    out = run(definitions_unit(
        node("par-2/abs-1/nr-1", "number", "Nebelräume: Räume für Nebel, ausgenommen Kammern einschließlich ihrer Vorräume,", marker="1."),
        node("par-2/abs-1/nr-2", "number", "Nebelschutz: der Schutz von Personen sowie, soweit anwendbar, der Umwelt,", marker="2."),
        node("par-2/abs-1/nr-3", "number", "Nebelzonen: Bereiche mit Nebel, ausgenommen Keller, einschließlich ihrer Schächte.", marker="3.")))
    assert quals(one(out, "Nebelräume")) == [("exception", "ausgenommen Kammern einschließlich ihrer Vorräume")]
    assert quals(one(out, "Nebelschutz")) == []
    assert quals(one(out, "Nebelzonen")) == [("exception", "ausgenommen Keller"), ("inclusion", "einschließlich ihrer Schächte")]


def test_the_conditions_of_a_deeming_are_its_conditions_but_not_those_of_a_parenthetical_designation():
    out = run(legal(node("par-2", "section", None,
                         node("par-2/abs-3", "subsection", "Vereine von Nebelämtern gelten als öffentliche Nebelstellen, wenn",
                              node("par-2/abs-3/nr-1", "number", "sie landesweit tätig sind oder", marker="1."),
                              node("par-2/abs-3/nr-2", "number", "das Land die Mehrheit hält.", marker="2."), marker="(3)"),
                         marker="§ 2", title="Begriffsbestimmungen"),
                    node("par-5", "section", None,
                         node("par-5/abs-1", "subsection", "Die Behörde soll die Eigentümer benachbarter Grundstücke (Nebelnachbarn) benachrichtigen, "
                                                           "wenn Nebel austritt.", marker="(1)"), marker="§ 5", title="Benachrichtigung")))
    assert quals(one(out, "öffentliche Nebelstellen")) == [("condition", "sie landesweit tätig sind"), ("condition", "das Land die Mehrheit hält")]
    assert quals(one(out, "Nebelnachbarn")) == []


def test_an_adjective_deeming_after_a_fronted_condition_with_a_meaning_reference():
    out = run(legal(node("annex-1", "annex", None,
                         node("annex-1/h-4", "heading", None, node("annex-1/h-4/txt-1", "text", "Der Behälter muss ausreichend dicht sein."), marker="4."),
                         node("annex-1/h-5", "heading", None,
                              node("annex-1/h-5/txt-1", "text", "Sofern nicht andere Werte gefordert sind, gilt ein Behälter als ausreichend dicht im "
                                                                "Sinne von Nummer 4, wenn sein Nebelverlust höchstens 2 % beträgt."), marker="5."),
                         marker="ANHANG I")))
    tight = one(out, "ausreichend dicht")
    assert tight["definiens"]["text"] == "wenn sein Nebelverlust höchstens 2 % beträgt"
    assert quals(tight) == [("condition", "Sofern nicht andere Werte gefordert sind")]
    assert [r["targetElementId"] for r in tight["references"]] == ["annex-1/h-4"]


def test_a_shorter_wording_reference_inside_a_longer_citation_is_absorbed_by_it():
    out = run(legal(node("art-3", "article", None,
                         node("art-3/pt-1", "point", "„Nebelgerät“ bezeichnet", 
                              node("art-3/pt-1/pt-a", "point", "eine Vorrichtung, die Nebel erzeugt;", marker="a)"),
                              node("art-3/pt-1/pt-b", "point", "eine Vorrichtung, die Nebel bindet;", marker="b)"),
                              node("art-3/pt-1/pt-c", "point", "eine Gesamtheit im Sinne der Buchstaben a und b, die verbunden ist.", marker="c)"),
                              marker="1."),
                         marker="Artikel 3", title="Begriffsbestimmungen")))
    refs = [(r["text"], r["targetElementId"]) for r in one(out, "Nebelgerät")["references"]]
    assert refs == [("im Sinne der Buchstaben a und b", "art-3/pt-1/pt-a"), ("im Sinne der Buchstaben a und b", "art-3/pt-1/pt-b")]


def test_a_label_without_its_colon_in_a_labelled_list_and_a_negated_term_sentence():
    out = run(definitions_unit(
        node("par-2/abs-1/nr-1", "number", "Nebel: sichtbarer Wasserdampf,", marker="1."),
        node("par-2/abs-1/nr-2", "number", "Nebelwart: wer Nebelanlagen gewerbsmäßig bedient,", marker="2."),
        node("par-2/abs-1/nr-3", "number", "Nebelstunde jede Stunde mit Nebel; hierzu gehören auch angebrochene Stunden.", marker="3.")))
    hour = one(out, "Nebelstunde")
    assert hour["definiens"]["text"] == "jede Stunde mit Nebel"
    assert quals(hour) == [("inclusion", "hierzu gehören auch angebrochene Stunden")]
    keeper = run(legal(node("par-3", "section", None, node("par-3/abs-1", "subsection", "Nebelwart ist, wer Nebelanlagen gewerbsmäßig bedient. "
                                                       "Wer nur die eigene Anlage bedient, ist nicht Nebelwart im Sinne dieses Gesetzes.", marker="(1)"),
                                 marker="§ 3", title="Nebelwart")))
    assert quals(one(keeper, "Nebelwart")) == [("exclusion", "Wer nur die eigene Anlage bedient, ist nicht Nebelwart im Sinne dieses Gesetzes")]


def test_antecedent_boundaries_of_parenthetical_designations_and_inverted_definitions():
    out = run(legal(node("par-1", "section", None,
                         node("par-1/abs-1", "subsection", "Dieses Gesetz regelt die Errichtung und den Betrieb von Anlagen, die Nebel speichern "
                                                           "(Nebelspeicher).", marker="(1)"),
                         node("par-1/abs-2", "subsection", "Der Betreiber hat den Betrieb der zuständigen Behörde (Nebelamt) anzuzeigen.", marker="(2)"),
                         node("par-1/abs-3", "subsection", "Unter einer Übernebelung ist jede Füllung zu verstehen, die den Grenzwert überschreitet.",
                              marker="(3)"),
                         node("par-1/abs-4", "subsection", "Die Stelle prüft das Muster ohne Öffnung der Kammer (Sichtprüfung).", marker="(4)"),
                         marker="§ 1", title="Anwendungsbereich")))
    assert one(out, "Nebelspeicher")["definiens"]["text"] == "Anlagen, die Nebel speichern"
    assert one(out, "Nebelamt")["definiens"]["text"] == "zuständigen Behörde"
    assert one(out, "Übernebelung")["definiens"]["text"] == "jede Füllung die den Grenzwert überschreitet"
    check = one(out, "Sichtprüfung")  # the designation names what the clause states, not its object
    assert (check["designates"], check["validation"]["status"]) == ("clause", "ambiguous")


def test_an_english_copula_and_an_inserted_scope_phrase_are_not_part_of_the_definiens():
    out = run(legal(node("art-5", "article", None,
                         node("art-5/para-1", "paragraph", "For the purposes of this Article, a ‘fog store’ is a store with a capacity below ten "
                                                           "fillings.", marker="1."),
                         node("art-5/para-2", "paragraph", "‘Fog period’ means, for the purposes of this Article, a period of 24 hours.", marker="2."),
                         marker="Article 5", title="Fog stores"), language="en"))
    assert one(out, "fog store")["definiens"]["text"] == "a store with a capacity below ten fillings"
    assert one(out, "Fog period")["definiens"]["text"] == "a period of 24 hours"


def test_an_inline_equation_ends_before_the_sentence_goes_on_and_operands_use_only_their_own_terms():
    out = run(legal(
        node("par-2", "section", None, node("par-2/abs-1", "subsection", "Im Sinne dieses Gesetzes sind",
                                            node("par-2/abs-1/nr-1", "number", "Nebelfläche: die Fläche, auf der sich Nebel sammelt,", marker="1."),
                                            node("par-2/abs-1/nr-2", "number", "Nebelstunde: jede Stunde mit Nebel.", marker="2."),
                                            marker="(1)"), marker="§ 2", title="Begriffsbestimmungen"),
        node("par-5", "section", None,
             node("par-5/abs-2", "subsection", "Die Nebelausbeute η ist nach der Formel η = M / (F · S) zu ermitteln; dabei ist M die gesammelte "
                                               "Nebelmenge, F die Nebelfläche und S die Anzahl der Nebelstunden.", marker="(2)"),
             marker="§ 5", title="Ausbeute")))
    eta = one(out, "η")
    assert eta["definiens"]["text"] == "Die Nebelausbeute"  # the named quantity; the equation ends before "zu ermitteln"
    assert [c["text"] for c in context(eta, "result_symbol")] == ["η = M / (F · S)"]
    terms = {d["id"]: d["term"]["original"] for d in out["definitions"]}
    used = {s: [terms[c["targetDefinitionId"]] for c in context(one(out, s), "uses_definition")] for s in ("M", "F", "S")}
    assert used == {"M": [], "F": ["Nebelfläche"], "S": ["Nebelstunde"]}


def test_im_sinne_dieses_paragrafen_scopes_the_paragraph():
    out = run(legal(node("par-6", "section", None,
                         node("par-6/abs-1", "subsection", "Die Nebelfläche ist monatlich zu reinigen.", marker="(1)"),
                         node("par-6/abs-2", "subsection", "Im Sinne dieses Paragrafen ist eine Nebelfläche verschmutzt, wenn sie bedeckt ist.",
                              marker="(2)"),
                         marker="§ 6", germanType="Paragraph", title="Reinigung")))
    scope = one(out, "verschmutzt")["scope"]
    assert (scope["kind"], scope["governsElementId"], scope["basis"]) == ("paragraph", "par-6", "text")


def test_the_closing_quotation_mark_of_an_amendment_is_not_part_of_the_definiens():
    out = run(legal(node("art-5", "article", None,
                         node("art-5/para-1", "paragraph", "‘‘Fog trap’ means a device that condenses fog.’", marker="1."),
                         marker="Article 5", title="Amendments"), language="en"))
    assert one(out, "Fog trap")["definiens"]["text"] == "a device that condenses fog"
