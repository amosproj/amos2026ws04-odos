"""Layouts the technical-standard parser must read by structure: displayed formulas, numbered paragraphs labelled as
footnotes, tables and captions out of order, text inside figures, cover metadata of specifications outside the standard
families, and contents lists without dot leaders.

All technical-standard test fixtures, document identifiers, requirements, definitions, tables, and examples are entirely
fictional and independently created for software testing purposes. They do not reproduce or represent the contents of
any published technical standard.
"""

from __future__ import annotations

import json

import pytest
from technical_standard_pdf import COMPANY, GUIDELINE, standard_pdf
from test_technical_standard_parser import Doc, parse, route

from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.llm.inputs.artifacts import build_inputs
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.parsing.profiles import get
from odos.parsing.profiles.technical_standard.cover import year_month
from odos.parsing.profiles.technical_standard.expressions import equation_number, is_formula, is_quantity_rest
from odos.parsing.profiles.technical_standard.report import build_ts_report


def checked(doc: Doc, tmp_path):
    """The parsed model, after asserting that every item appears exactly once and the Legal JSON is valid."""
    model, path = parse(doc, tmp_path)
    assert build_ts_report(model, path).accounting["exact"]
    built = build_legal_json_artifacts(model, path, tmp_path)
    report = built["report"]
    assert report["valid"], (report["schema_errors"], report["structure_errors"])
    return model


def only(model, type_, **where):
    found = [e for e in model.elements if e.type == type_ and all(getattr(e, k) == v for k, v in where.items())]
    assert len(found) == 1, [(e.id, e.original_text) for e in found]
    return found[0]


def element(model, text: str):
    found = [e for e in model.elements if text in e.original_text]
    assert len(found) == 1, [(e.id, e.original_text) for e in found]
    return found[0]


def top_numbers(model) -> list[str]:
    return [model.by_id()[c].number for c in model.by_id()["doc"].children_ids if model.by_id()[c].type == T.CLAUSE]


# ---- expressions -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("line,number", [
    ("30 ml ≤ 5 × q − r ≤ 45 ml (4)", "4"),
    ("120 ml ≤ 4 × t + k ≤ 180 ml (7)", "7"),
    ("d_top = min(40 cm; b_R / 3) (A.1)", "A.1"),
    ("F = m · g", None),
    ("v = s / t (12)", "12"),
    ("η = P_ab / P_zu (2.3)", "2.3"),
    ("Gießmenge = Beetfläche × Faktor (5)", "5"),
    ("Mean rope length = sum of rope lengths / number of ropes (8)", "8"),
    ("U = 2 × (a + b)", None),
    ("p ≥ 0,4 bar", None),
    ("n = 7", None),
])  # fmt: skip
def test_formulas_are_recognised_in_both_languages_and_notations(line, number):
    assert is_formula(line) and equation_number(line) == number


@pytest.mark.parametrize("line", [
    "Die Länge L = 5 m darf bei keiner Kanne überschritten werden.",
    "The value x = 3 applies to all paper kites of this leaflet (2)",
    "Kategorie A = niedrig",
    "5.2 Beispiele (1)",
    "Siehe Gleichung (4)",
    "= 5 mm",
    "Wenn t > 4 gilt, ist die Kanne zu leeren.",
    "1 Anwendungsbereich",
])  # fmt: skip
def test_prose_and_headings_are_not_formulas(line):
    assert not is_formula(line)


@pytest.mark.parametrize("rest,value", [
    ("ml <= 5 × q", True), ("mm", True), ("× 4 = 12", True), ("<= q", True), ("kN + F", True), ("% = q", True), ("m/s²", True),
    ("Anwendungsbereich", False), ("A-Bewertung", False), ("m-Raster", False), ("A/B-Vergleich", False), ("% Regel", False),
    ("Scope", False), ("min requirements", False), ("s and t values", False),
])  # fmt: skip
def test_a_leading_value_is_told_from_a_clause_number(rest, value):
    assert is_quantity_rest(rest) is value


# ---- a German association guideline outside the standard families -------------------------------------------------------
def guideline() -> Doc:
    """An invented guideline about chime gardens: cover table, contents with a page column, a table Docling reads late,
    a formula labelled as a heading, a numbered paragraph labelled as a table footnote, a caption below its figure."""
    d = Doc(4, header="KLGB-RL 9970:2087-04 / Fassung 2")
    d.h("Richtlinie für Klangbeete", 1, top=700).h("Töne, Beete und Gießkannen", 1, top=640)
    d.table(1, [["Merkmal", "Angabe"], ["Dokumentnummer", "KLGB-RL 9970"], ["Ausgabedatum", "12. April 2087"], ["Sprache", "Deutsch"]],
            top=560, height=80)
    d.h("Inhalt", 2, top=790)
    d.table(2, [["Nr.", "Titel", "Seite"], ["-", "Vorwort und Einleitung", "2"], ["1", "Anwendungsbereich", "2"],
                ["2", "Normative Verweisungen", "2"], ["3", "Begriffe", "3"], ["4", "Gießplan", "3"],
                ["Anhang A", "(informativ) Beetskizzen", "4"]], top=770, height=150)
    d.h("1 Anwendungsbereich", 2, top=500).x("Dieses erfundene Blatt gilt für Beete, die beim Gießen klingen.", 2, top=480)
    d.h("2 Normative Verweisungen", 2, top=450)
    d.x("2.1 Die folgende Liste nennt die erfundenen Verweise dieses Blattes.", 2, top=420, label="list_item")
    d.x("2.2 Jeder Verweis muss vor dem ersten Gießen gelesen werden.", 2, top=250, label="list_item")
    d.table(2, [["Ziel", "Inhalt"], ["Abschnitt 4", "Gießen"]], top=390, height=100)  # printed between 2.1 and 2.2
    d.h("3 Begriffe", 3, top=790).h("3.1 Klangbeet", 3, top=760).x("erfundenes Beet, das beim Gießen einen Ton gibt", 3, top=740)
    d.table(3, [["Zeichen", "Bedeutung"], ["t", "Tropfen"]], top=720, height=60,
            nested=[("footnote", "3.2 Jede Maßangabe wird mit Kreide auf der Kanne vermerkt.", 640)])
    d.h("4 Gießplan", 3, top=600).h("4.1 Wassermenge", 3, top=575)
    d.x("4.1.1 Jede Kanne muss die Gleichung (7) erfüllen.", 3, top=550, label="list_item")
    d.h("120 ml <= 4 × t + k <= 180 ml (7)", 3, top=520)
    d.x("4.1.2 Zwei Kannen dürfen nicht gleichzeitig klingen.", 3, top=490, label="list_item")
    d.picture(3, top=460, height=150, nested=[("section_header", "1 Griff", 420), ("text", "Tülle", 380),
                                               ("caption", "Ansicht von der Seite", 320)])
    d.x("Bild 3 - Anordnung der Kannen nach 4.1.1", 3, top=295)
    d.h("Anhang A", 4, top=790).x("(informativ)", 4, top=770).h("Beetskizzen", 4, top=750)
    d.h("A.1 Raster", 4, top=720).h("d_top = min(40 cm; b / 3) (A.1)", 4, top=690).x("s = v · t", 4, top=660, label="formula")
    return d


@pytest.fixture
def garden(tmp_path):
    return checked(guideline(), tmp_path)


def test_a_formula_labelled_as_a_heading_stays_in_the_paragraph_that_introduces_it(garden):
    assert top_numbers(garden) == ["1", "2", "3", "4"]
    formula = only(garden, T.FORMULA, number="7")
    assert garden.by_id()[formula.parent_id].number == "4.1.1" and formula.marker == "(7)"
    assert formula.content_text == "120 ml <= 4 × t + k <= 180 ml (7)"
    follower = only(garden, T.CLAUSE, number="4.1.2")
    assert garden.by_id()[follower.parent_id].number == "4.1"


def test_annex_formulas_with_and_without_numbers_keep_their_annex_clause(garden):
    formulas = [e for e in garden.elements if e.type == T.FORMULA and e.region == "annex"]
    assert [(e.number, garden.by_id()[e.parent_id].number) for e in formulas] == [("A.1", "A.1"), (None, "A.1")]


def test_a_numbered_paragraph_labelled_as_a_table_footnote_is_a_clause(garden):
    clause = only(garden, T.CLAUSE, number="3.2")
    assert garden.by_id()[clause.parent_id].number == "3" and "footnote_label_overridden_by_numbering" in clause.uncertainty_reasons
    assert not [e for e in garden.elements if e.type == T.FOOTNOTE]


def test_a_table_read_after_the_following_paragraph_returns_to_its_printed_place(garden):
    table = element_with_row(garden, "Abschnitt 4")
    assert garden.by_id()[table.parent_id].number == "2.1"
    assert "reading_order_repaired_float_moved_to_printed_position" in table.hygiene_flags


def element_with_row(model, cell: str):
    return next(e for e in model.elements if e.table and e.region != "toc" and any(cell in row for row in e.table.rows))


def test_a_caption_below_its_figure_is_joined_and_lettering_stays_inside(garden):
    figure = only(garden, T.FIGURE, number="3")
    assert figure.title == "Anordnung der Kannen nach 4.1.1" and not [e for e in garden.elements if e.type == T.PICTURE]
    inside = [garden.by_id()[c] for c in figure.children_ids]
    assert [(e.type, e.content_text) for e in inside] == [(T.TEXT, "1 Griff"), (T.TEXT, "Tülle"), (T.TEXT, "Ansicht von der Seite")]
    assert garden.by_id()[figure.parent_id].number == "4.1.2"


def test_a_caption_naming_another_unit_is_reported_not_moved(garden):
    (warning,) = [w for w in garden.warnings if w.code == "TS_CAPTION_NAMES_OTHER_UNIT"]
    assert warning.element_id == only(garden, T.FIGURE, number="3").id and "4.1.1" in warning.message


def test_cover_table_and_running_header_supply_the_metadata(garden):
    md = garden.metadata
    assert (md.document_number, md.short_title, md.version_year_month) == ("KLGB-RL 9970", "KLGB-RL 9970:2087-04", "2087-04")
    assert (md.title, md.subject) == ("Richtlinie für Klangbeete", "Töne, Beete und Gießkannen")
    assert (md.language, md.stated_version_text, md.document_type) == ("de", "12. April 2087", None)
    assert md.metadata_provenance["document_number"] and md.metadata_provenance["title"]
    assert "TS_IDENTIFIER_OUTSIDE_KNOWN_FAMILIES" in [w.code for w in garden.warnings]


def test_a_contents_table_with_a_page_column_gives_titles_without_pages(garden):
    entries = [(e.kind, e.number, e.title, e.status) for e in garden.toc_entries]
    assert entries[1:] == [("clause", "1", "Anwendungsbereich", "linked"), ("clause", "2", "Normative Verweisungen", "linked"),
                           ("clause", "3", "Begriffe", "linked"), ("clause", "4", "Gießplan", "linked"),
                           ("annex", "A", "(informativ) Beetskizzen", "linked")]  # fmt: skip
    assert entries[0] == ("foreword", None, "Vorwort und Einleitung", "unmatched")  # the body prints no such heading


def test_the_guideline_is_published_and_reaches_the_model_input(tmp_path):
    res, legal = route(guideline(), tmp_path)
    assert res.summary["profile"] == "technical_standard" and res.summary["json_valid"]
    assert (legal["id"], legal["title"], legal["version"]["date"]) == ("klgb-rl-9970-2087-04", "Richtlinie für Klangbeete", "2087-04")
    assert legal["identifiers"]["documentNumber"] == "KLGB-RL 9970" and "nativeDocumentType" not in legal
    _, effective, _ = build_inputs(legal)
    assert "120 ml <= 4 × t + k <= 180 ml (7)" in str(effective["structure"])
    _, chunks = plan_chunks(legal)
    assert chunks


# ---- an English company specification ----------------------------------------------------------------------------------
def company_spec() -> Doc:
    """An invented wind-chime specification: labelled cover lines, contents lines without leaders, a caption above its
    figure, a table with its caption below, a dimension label read as a heading, real and unmarked footnotes."""
    d = Doc(4, header="ZEPHYR/SP-0093:2085-11")
    d.h("Wind Chime Care", 1, top=700).x("Title: Wind Chime Maintenance", 1, top=600).x("Document number: ZEPHYR/SP-0093", 1, top=580)
    d.x("Issue date: November 3, 2085", 1, top=560).x("Language: English", 1, top=540)
    d.h("Contents", 2, top=790).x("1 Scope 2", 2, top=760).x("2 Normative references 2", 2, top=740)
    d.x("3 Terms and definitions 3", 2, top=720).x("4 Hanging 3", 2, top=700)
    d.h("1 Scope", 2, top=500).x("This invented sheet covers chimes made of imaginary glass.", 2, top=480)
    d.h("2 Normative references", 2, top=450).x("No other sheet is needed.", 2, top=430)
    d.h("3 Terms and definitions", 3, top=790).h("3.1 chime", 3, top=760).x("invented object that rings in a breeze", 3, top=740)
    d.h("4 Hanging", 3, top=700).h("4.1 Points", 3, top=675).x("The chime shall hang from two points.", 3, top=650)
    d.x("Figure 2 — Hanging points", 3, top=620).picture(3, top=595, height=90)
    d.x("F = m · g", 3, top=480)
    d.h("1200 mm", 3, top=450)
    d.table(3, [["Rope", "Length"], ["red", "30"]], top=420, height=60)
    d.x("Table 5 — Rope lengths", 3, top=345)
    d.x("1) Applies to red rope only.", 3, top=120, label="footnote")
    d.h("5 Storage", 4, top=790).x("Chimes shall be stored lying down.", 4, top=760)
    d.x("Keep them away from imaginary moths.", 4, top=100, label="footnote")
    return d


@pytest.fixture
def chime(tmp_path):
    return checked(company_spec(), tmp_path)


def test_labelled_cover_lines_supply_english_metadata(chime):
    md = chime.metadata
    assert (md.document_number, md.title, md.language, md.version_year_month) == ("ZEPHYR/SP-0093", "Wind Chime Maintenance", "en", "2085-11")
    assert md.stated_version_text == "November 3, 2085" and md.short_title == "ZEPHYR/SP-0093:2085-11"


@pytest.mark.parametrize("line", [
    "Document number: ZEPHYR/SP-0093 Issue date: November 3, 2085 Language: English",
    "Kennung: ZEPHYR/SP-0093 Ausgabedatum: 3. November 2085 Sprache: Englisch",
])  # fmt: skip
def test_labelled_lines_joined_into_one_item_are_read_field_by_field(line, tmp_path):
    d = Doc(3, header="Invented sheet").h("Joined Cover", 1).x(line, 1)
    d.h("1 Scope", 2).x("Invented.", 2).h("2 Normative references", 3).x("None.", 3)
    md = checked(d, tmp_path).metadata
    assert (md.document_number, md.version_year_month, md.language) == ("ZEPHYR/SP-0093", "2085-11", "en")


def test_contents_lines_without_leaders_lose_their_page_numbers(chime):
    assert [(e.number, e.title, e.status) for e in chime.toc_entries] == [
        ("1", "Scope", "linked"), ("2", "Normative references", "linked"), ("3", "Terms and definitions", "linked"), ("4", "Hanging", "linked")]


def test_captions_above_a_figure_and_below_a_table(chime):
    figure, table = only(chime, T.FIGURE, number="2"), only(chime, T.TABLE, number="5")
    assert figure.title == "Hanging points" and table.title == "Rope lengths" and table.table.rows[1] == ["red", "30"]
    assert {chime.by_id()[e.parent_id].number for e in (figure, table)} == {"4.1"}


def test_a_dimension_read_as_a_heading_is_kept_as_flagged_text(chime):
    label = element(chime, "1200 mm")
    assert label.type == T.TEXT and label.uncertainty_reasons == ["leading_number_is_a_value_not_a_unit_number"]
    assert top_numbers(chime) == ["1", "2", "3", "4", "5"]
    assert only(chime, T.FORMULA).content_text == "F = m · g"


def test_footnotes_with_a_mark_stay_footnotes_and_unmarked_ones_are_reported(chime):
    marked, unmarked = element(chime, "red rope only"), element(chime, "imaginary moths")
    assert (marked.type, marked.number, marked.uncertain) == (T.FOOTNOTE, "1", False)
    assert unmarked.type == T.FOOTNOTE and unmarked.uncertainty_reasons == ["footnote_without_footnote_mark"]


# ---- numbering: what must and must not become a clause ----------------------------------------------------------------
def numbered(*headings: str) -> Doc:
    d = Doc(2, header="DIN 9900071:2088-01")
    for text in headings:
        d.h(text, 2).x("Erfundener Satz.", 2)
    return d


def test_a_number_that_interrupts_two_consecutive_clauses_is_not_one(tmp_path):
    model = checked(numbered("1 Anwendungsbereich", "2 Spiele", "250 Murmeln je Korb", "3 Körbe"), tmp_path)
    assert top_numbers(model) == ["1", "2", "3"]
    assert element(model, "250 Murmeln").uncertainty_reasons == ["number_interrupts_the_numbering"]


def test_a_lower_case_title_far_out_of_sequence_is_not_a_top_level_clause(tmp_path):
    model = checked(numbered("1 Scope", "2 Games", "400 marbles in one basket"), tmp_path)
    assert top_numbers(model) == ["1", "2"]
    assert element(model, "400 marbles").uncertainty_reasons == ["number_does_not_continue_the_numbering"]


def test_a_capitalised_gap_in_an_excerpt_stays_a_clause_and_is_reported(tmp_path):
    model = checked(numbered("1 Anwendungsbereich", "2 Spiele", "7 Körbe"), tmp_path)
    assert top_numbers(model) == ["1", "2", "7"]
    assert "TS_CLAUSE_NUMBER_GAP" in [w.code for w in model.warnings]


def test_headings_with_units_letters_or_an_equals_sign_stay_clauses(tmp_path):
    model = checked(numbered("1 A-Bewertung", "2 m-Raster", "3 Verhältnis", "3.1 Soll = Ist", "4 % Anteile"), tmp_path)
    assert [e.number for e in model.elements if e.type == T.CLAUSE] == ["1", "2", "3", "3.1", "4"]
    assert not [e for e in model.elements if e.type == T.FORMULA]


def test_an_unmarked_footnote_that_does_not_continue_the_numbering_is_not_promoted(tmp_path):
    d = numbered("1 Anwendungsbereich", "2 Spiele")
    d.x("7.4 Dieser Hinweis gehört zu keinem offenen Abschnitt.", 2, label="footnote")
    d.x("2.1 mm sind für Murmeln zu wenig.", 2, label="footnote")
    model = checked(d, tmp_path)
    notes = [e for e in model.elements if e.type == T.FOOTNOTE]
    assert len(notes) == 2 and all(e.uncertainty_reasons == ["footnote_without_footnote_mark"] for e in notes)


# ---- floats and captions ----------------------------------------------------------------------------------------------
def one_page() -> Doc:
    d = Doc(2, header="DIN 9900072:2088-02")
    return d.h("1 Anwendungsbereich", 2, top=790)


def test_a_table_in_the_right_column_is_not_moved_over_the_left_column(tmp_path):
    d = one_page().x("Linke Spalte, erster Satz.", 2, top=600, left=57, right=280).x("Linke Spalte, zweiter Satz.", 2, top=300, left=57, right=280)
    d.table(2, [["a", "b"]], top=700, height=50, left=310, right=538)
    table = only(checked(d, tmp_path), T.TABLE)
    assert not table.hygiene_flags


def test_a_table_read_in_its_printed_place_is_not_moved(tmp_path):
    d = one_page().x("Davor steht ein Satz.", 2, top=700).table(2, [["a", "b"]], top=650, height=50).x("Danach auch.", 2, top=560)
    model = checked(d, tmp_path)
    assert not only(model, T.TABLE).hygiene_flags


def test_captions_below_a_series_of_figures_each_find_their_own(tmp_path):
    d = one_page()
    d.picture(2, top=760, height=100).x("Bild 1 - Erster Korb", 2, top=645)
    d.picture(2, top=620, height=100).x("Bild 2 - Zweiter Korb", 2, top=505)
    d.picture(2, top=480, height=100).x("Bild 3 - Dritter Korb", 2, top=365)
    model = checked(d, tmp_path)
    figures = {e.number: e for e in model.elements if e.type == T.FIGURE}
    assert sorted(figures) == ["1", "2", "3"] and not [e for e in model.elements if e.type == T.PICTURE]
    tops = {n: figures[n].provenance[0].bbox.t for n in figures}
    assert tops == {"1": 760, "2": 620, "3": 480}


def test_a_caption_halfway_between_two_figures_is_left_open_and_reported(tmp_path):
    d = one_page().picture(2, top=760, height=100).x("Bild 4 - Unklarer Korb", 2, top=640, label="text").picture(2, top=606, height=100)
    model = checked(d, tmp_path)
    figure = only(model, T.FIGURE, number="4")
    assert figure.uncertainty_reasons == ["figure_caption_without_picture", "caption_between_two_objects"]
    assert len([e for e in model.elements if e.type == T.PICTURE]) == 2


def test_a_caption_separated_from_a_figure_by_text_is_not_joined(tmp_path):
    d = one_page().picture(2, top=760, height=60).x("Dazwischen steht ein Satz.", 2, top=690).x("Bild 5 - Ferner Korb", 2, top=665)
    model = checked(d, tmp_path)
    assert only(model, T.FIGURE, number="5").uncertainty_reasons == ["figure_caption_without_picture"]
    assert only(model, T.PICTURE)


# ---- cover metadata: what must not be invented ------------------------------------------------------------------------
def cover_doc(header: str, rows, body=("1 Scope", "2 Normative references")) -> Doc:
    d = Doc(4, header=header)
    d.h("Imaginary Basket Sheet", 1, top=700)
    if rows:
        d.table(1, rows, top=600, height=60)
    for page, text in enumerate(body, 2):
        d.h(text, page, top=790).x("Invented sentence.", page, top=760)
    return d


def test_conflicting_identifiers_are_reported_and_none_is_chosen(tmp_path):
    model = checked(cover_doc("AAB-SP 12:2088-01", [["Key", "Value"], ["Document number", "CCD-SP 99"]]), tmp_path)
    assert model.metadata.document_number is None and model.metadata.short_title is None
    assert "TS_METADATA_CONFLICT" in [w.code for w in model.warnings]


@pytest.mark.parametrize("header", ["Part 3 / Version 2", "Invented basket sheet", "AAB-SP 12", "Page 2 / Edition 4"])
def test_ordinary_running_headers_are_not_identifiers(header, tmp_path):
    assert checked(cover_doc(header, None), tmp_path).metadata.document_number is None


def test_the_identifier_of_a_known_family_wins_over_cover_fields(tmp_path):
    d = cover_doc("DIN EN 9900073:2088-03", [["Key", "Value"], ["Document number", "CCD-SP 99"], ["Language", "German"]])
    md = checked(d, tmp_path).metadata
    assert (md.document_type, md.document_number, md.language) == ("DIN EN", "9900073", None)


def test_a_specification_identifier_alone_does_not_make_a_manual_a_standard(tmp_path):
    from odos.pipeline import Outcome

    manual = cover_doc("AAB-SP 12:2088-01", [["Key", "Value"], ["Document number", "AAB-SP 12"]], body=("1 Unpacking", "2 Cleaning"))
    model, _ = parse(manual, tmp_path)
    assert model.metadata.document_number == "AAB-SP 12" and not get("technical_standard").has_structure(model)
    res, legal = route(manual, tmp_path)
    assert res.outcome == Outcome.UNSUPPORTED and not legal


@pytest.mark.parametrize("text,expected", [
    ("2091-03-01", "2091-03"), ("30. November 2091", "2091-11"), ("November 30, 2091", "2091-11"), ("March 2091", "2091-03"),
    ("01.07.2091", "2091-07"), ("1.4 / 3. Mai 2091", "2091-05"), ("Revision 7", None), ("Room 2091", None),
])  # fmt: skip
def test_printed_dates(text, expected):
    assert year_month(text) == expected


# ---- contents lists: numbers that belong to a title ------------------------------------------------------------------
@pytest.mark.parametrize("titles", [
    ["Klasse 1", "Klasse 2", "Klasse 3"],  # the body prints the numbers too
    ["Stufe 9", "Stufe 4", "Stufe 2"],  # they fall: not page numbers
])  # fmt: skip
def test_numbers_that_belong_to_titles_stay(titles, tmp_path):
    d = Doc(3, header="DIN 9900074:2088-04").h("Inhalt", 2)
    for n, title in enumerate(titles, 1):
        d.x(f"{n} {title}", 2)
    for n, title in enumerate(titles, 1):
        d.h(f"{n} {title}", 3).x("Erfundener Satz.", 3)
    assert [e.title for e in checked(d, tmp_path).toc_entries] == titles


def test_a_single_page_number_after_a_title_is_dropped_when_the_body_heading_confirms_it(tmp_path):
    """Too few numbered titles to call them a page column: the body heading of the entry shows the number is a page."""
    d = Doc(3, header="DIN 9900074:2088-04").h("Inhalt", 2)
    for line in ("1 Anwendungsbereich 4", "2 Begriffe", "3 Pflege"):
        d.x(line, 2)
    for title in ("1 Anwendungsbereich", "2 Begriffe", "3 Pflege"):
        d.h(title, 3).x("Erfundener Satz.", 3)
    assert [(e.title, e.status) for e in checked(d, tmp_path).toc_entries] == [
        ("Anwendungsbereich", "linked"), ("Begriffe", "linked"), ("Pflege", "linked")]


# ---- the same structures in real PDFs, read by Docling ----------------------------------------------------------------
@pytest.mark.slow
@pytest.mark.parametrize("header,pages,expected", [
    ("KLGB-RL 9970:2087-04 / Fassung 2", GUIDELINE,
     dict(number="KLGB-RL 9970", date="2087-04", title="Richtlinie für Klangbeete", formula="7", holder="3.1.1", figure="1",
          figure_holder="3.1.2", top=["1", "2", "3"], paragraphs=["3.1.1", "3.1.2"], statement="12. April 2087", language="de")),
    ("ZEPHYR/SP-0093:2085-11", COMPANY,
     dict(number="ZEPHYR/SP-0093", date="2085-11", title="Wind Chime Care", formula="A.4", holder="3.1.1", figure="2",
          figure_holder="3.1.2", top=["1", "2", "3"], paragraphs=["3.1.1", "3.1.2"], statement="November 3, 2085", language="en")),
], ids=["german-guideline", "english-company-specification"])  # fmt: skip
def test_specification_pdf_end_to_end(header, pages, expected, tmp_path):
    from odos.artifact_names import LEGAL_JSON, LEGAL_JSON_REPORT, VALIDATION_REPORT
    from odos.pipeline import Outcome, run_pipeline

    pdf = tmp_path / "specification.pdf"
    pdf.write_bytes(standard_pdf(header, pages))
    out = tmp_path / "out"
    result = run_pipeline(pdf, out)
    assert result.outcome == Outcome.COMPLETED, result.message
    doc, rep, acc = (json.loads((out / n).read_text("utf-8")) for n in (LEGAL_JSON, LEGAL_JSON_REPORT, VALIDATION_REPORT))
    assert rep["valid"] and acc["accounting"]["exact"]
    assert (doc["identifiers"]["documentNumber"], doc["version"]["date"], doc["title"]) == (expected["number"], expected["date"], expected["title"])
    assert (doc["version"]["statement"], doc["language"]) == (expected["statement"], expected["language"])
    parents, nodes, stack = {}, [], [(n, None) for n in doc["structure"]]
    while stack:
        node, parent = stack.pop(0)
        nodes.append(node)
        parents[node["id"]] = parent
        stack = [(c, node) for c in node.get("children", [])] + stack
    assert [n["number"] for n in doc["structure"] if n["type"] == "clause"] == expected["top"]
    assert set(expected["paragraphs"]) <= {n.get("number") for n in nodes if n["type"] == "clause"}
    (formula,) = [n for n in nodes if n["type"] == "formula"]
    assert (formula["number"], parents[formula["id"]]["number"]) == (expected["formula"], expected["holder"])
    (figure,) = [n for n in nodes if n["type"] == "figure"]
    assert (figure["number"], parents[figure["id"]]["number"]) == (expected["figure"], expected["figure_holder"])
    for entry in doc.get("tableOfContentsEntries", []):
        if entry["kind"] == "clause":
            assert entry["title"] == next(n["title"] for n in doc["structure"] if n.get("number") == entry["number"])
    if pages is GUIDELINE:
        table = next(n for n in nodes if n["type"] == "table")
        assert parents[table["id"]]["number"] == "2.1"
        assert [e["number"] for e in doc["tableOfContentsEntries"] if e["kind"] == "clause"] == ["1", "2", "3"]
