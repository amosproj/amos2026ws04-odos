"""Structures of technical standards that are read generically: qualified forewords, the end of the contents, unnumbered
contents lines, contents tables read from the PDF text layer, cover titles and editions, tables over page breaks (and tables
that only look alike), notes in ordinary case, equation numbers beside their formula, formula legends, internal
cross-references, merged table cells, image-only content and how cross-references reach the model input.

All technical-standard test fixtures, document identifiers, requirements, definitions, tables, and examples are entirely
fictional and independently created for software testing purposes. They do not reproduce or represent the contents of
any published technical standard. Document numbers start with 99 and dates lie in 2060 or later.
"""

from __future__ import annotations

import copy
import hashlib
import json

import pytest
from jsonschema import Draft202012Validator
from test_technical_standard_layouts import checked, only
from test_technical_standard_parser import Doc

from odos.artifact_names import READING_ORDER_EVIDENCE
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts, published_schema
from odos.parsing import parse_document
from odos.llm.bedrock import BedrockConfig
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.inputs.common import prune_document
from odos.normalization.reading_order import PageInventory, RegionLine, TextLayerEvidence
from odos.parsing.profiles import get
from odos.parsing.profiles.technical_standard import recognizer as R
from odos.parsing.profiles.technical_standard.references import find_references


def with_evidence(doc: Doc, tmp_path, **evidence):
    """Save the Docling JSON with a text-layer evidence file made for exactly it (what write_evidence produces from a PDF)."""
    path = doc.save(tmp_path / "docling_raw.json")
    ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           extractor="synthetic", pages={}, **evidence)  # fmt: skip
    (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")
    return path


def legal(model, tmp_path) -> dict:
    built = build_legal_json_artifacts(model, tmp_path / "docling_raw.json", tmp_path)
    assert built["report"]["valid"], (built["report"]["schema_errors"], built["report"]["structure_errors"])
    return json.loads((tmp_path / "document.json").read_text("utf-8"))


def texts(model, type_) -> list[str]:
    return [e.content_text for e in model.elements if e.type == type_]


# ---- forewords ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("first,second", [
    ("Nationales Vorwort", "Europäisches Vorwort"),
    ("European foreword", "Foreword"),
    ("Avant-propos", "Foreword"),
])  # fmt: skip
def test_qualified_forewords_of_the_front_matter_are_forewords(first, second, tmp_path):
    d = Doc(3, header="DIN EN 9900062:2088-03").h("DIN EN 9900062:2088-03", 1).h("Erfundene Wolkenharfen", 1)
    d.h(first, 2).x("Die erfundene Arbeitsgruppe Wolkenharfe hat dieses Blatt vorbereitet.", 2)
    d.h(second, 2).x("Ein zweiter, ebenso erfundener Vorspann.", 2)
    d.h("1 Anwendungsbereich", 3).x("The foreword of the series explains the order of the harps.", 3)
    d.h("2 Vorwort zur Wartung", 3).x("Ein Abschnitt, dessen Titel das Wort nur enthält.", 3)
    m = checked(d, tmp_path)
    assert [e.title for e in m.of_type(T.FOREWORD)] == [first, second]
    assert [c.number for c in m.of_type(T.CLAUSE)] == ["1", "2"]  # a numbered heading naming a foreword stays a clause
    assert any(t.startswith("The foreword of the series") for t in texts(m, T.TEXT))


def test_a_long_or_lower_case_line_naming_a_foreword_is_no_heading(tmp_path):
    d = Doc(2, header="ISO 9900063:2089").h("ISO 9900063:2089", 1).h("Invented rain chimes", 1)
    d.h("Foreword", 1).x("Text.", 1)
    d.h("1 Scope", 2).x("national foreword texts are kept in the archive of the invented chime club", 2)
    m = checked(d, tmp_path)
    assert len(m.of_type(T.FOREWORD)) == 1


# ---- table of contents ----------------------------------------------------------------------------------------------------
def contents_doc() -> Doc:
    d = Doc(4, header="DIN 9900064:2089-05").h("DIN 9900064:2089-05", 1).h("Erfundene Mondlaternen", 1)
    d.h("Inhalt", 2).x("Vorwort .......... 3", 2, label="text").x("1 Anwendungsbereich .......... 4", 2)
    d.x("2 Begriffe .......... 4", 2)
    d.h("Inhalt", 3, top=790)  # the contents heading printed again on the next contents page
    d.x("Literaturhinweise .......... 4", 3, top=760)
    d.h("Vorwort", 3, top=600).x("Die erfundene Laternengilde hat dieses Blatt geschrieben.", 3, top=580)
    d.h("1 Anwendungsbereich", 4).x("Dieses Blatt gilt für Laternen aus Mondstein.", 4).h("2 Begriffe", 4).x("Keine.", 4)
    d.h("Literaturhinweise", 4).x("[1] DIN 9900065, Erfundene Lampenschirme", 4)
    return d


def test_contents_end_where_a_heading_it_names_starts_and_its_repeated_heading_is_no_entry(tmp_path):
    m = checked(contents_doc(), tmp_path)
    entries = [(e.kind, e.number, e.title, e.status) for e in m.toc_entries]
    assert entries == [("foreword", None, "Vorwort", "linked"), ("clause", "1", "Anwendungsbereich", "linked"),
                       ("clause", "2", "Begriffe", "linked"), ("bibliography", None, "Literaturhinweise", "linked")]  # fmt: skip
    foreword = only(m, T.FOREWORD)
    assert foreword.region != "toc" and foreword.pages == [3]
    repeated = [e for e in m.elements if R.TOC_HEADING_REPEATED in e.hygiene_flags]
    assert len(repeated) == 1 and repeated[0].region == "toc"


def test_unnumbered_contents_lines_stay_off_for_the_other_profiles():
    for mode in ("german_law", "eu_legislation"):
        voc = get(mode).toc
        assert not voc.unnumbered_entries and not voc.pdf_line_fallback


def test_a_page_cell_holding_two_merged_rows_is_a_page_column(tmp_path):
    d = Doc(3, header="DIN 9900066:2090-01").h("DIN 9900066:2090-01", 1).h("Inhalt", 1)
    d.table(1, [["1", "Anwendungsbereich", "2"], ["2", "Begriffe", "2"], ["3", "Laternen", "3"], ["4", "Pflege", "3 3"]])
    for k, title in enumerate(("Anwendungsbereich", "Begriffe", "Laternen", "Pflege"), start=1):
        d.h(f"{k} {title}", 2 if k < 3 else 3).x("Text.", 2 if k < 3 else 3)
    m = checked(d, tmp_path)
    assert [(e.number, e.title, e.status) for e in m.toc_entries] == [
        ("1", "Anwendungsbereich", "linked"), ("2", "Begriffe", "linked"), ("3", "Laternen", "linked"), ("4", "Pflege", "linked")]


def lost_page_column_doc() -> Doc:
    d = Doc(3, header="DIN 9900067:2090-02").h("DIN 9900067:2090-02", 1).h("Inhalt", 1)
    d.table(1, [["1", "Anwendungsbereich"], ["2", "Begriffe 3 Laternen"]], top=700, height=80)  # a row merged, pages lost
    d.h("1 Anwendungsbereich", 2).x("Text.", 2).h("2 Begriffe", 2).x("Text.", 2).h("3 Laternen", 3).x("Text.", 3)
    return d


def band(*lines: str) -> list[RegionLine]:
    return [RegionLine(page=1, top=690.0 - 20 * k, bottom=678.0 - 20 * k, left=57.0, right=538.0, text=t) for k, t in enumerate(lines)]


def test_a_contents_table_that_lost_entries_is_read_from_the_text_layer(tmp_path):
    lines = band("1 Anwendungsbereich 2", "2 Begriffe 2", "3 Laternen 3")
    with_evidence(lost_page_column_doc(), tmp_path, contents_lines={"#/tables/0": lines})
    m = parse_document(tmp_path / "docling_raw.json", "technical_standard")
    assert [(e.number, e.title, e.status) for e in m.toc_entries] == [
        ("1", "Anwendungsbereich", "linked"), ("2", "Begriffe", "linked"), ("3", "Laternen", "linked")]
    lj = legal(m, tmp_path)
    assert {e.get("textSource") for e in lj["tableOfContentsEntries"]} == {"pdfTextLayer"}


def test_the_text_layer_is_not_used_when_the_contents_table_is_complete(tmp_path):
    d = Doc(3, header="DIN 9900068:2090-03").h("DIN 9900068:2090-03", 1).h("Inhalt", 1)
    d.table(1, [["1", "Anwendungsbereich", "2"], ["2", "Begriffe", "2"], ["3", "Laternen", "3"]], top=700, height=80)
    d.h("1 Anwendungsbereich", 2).x("Text.", 2).h("2 Begriffe", 2).x("Text.", 2).h("3 Laternen", 3).x("Text.", 3)
    with_evidence(d, tmp_path, contents_lines={"#/tables/0": band("1 Anwendungsbereich 2", "2 Begriffe 2", "3 Laternen 3")})
    m = parse_document(tmp_path / "docling_raw.json", "technical_standard")
    assert len(m.toc_entries) == 3 and not any(s.pdf_text for e in m.toc_entries for s in e.source_spans)


# ---- cover --------------------------------------------------------------------------------------------------------------
def test_the_cover_title_replaces_an_identifier_and_the_edition_line_is_read(tmp_path):
    d = Doc(2, header="DIN 9900069:2091-07").h("DIN 9900069", 1).h("Erfundene Nebelglocken", 1).x("Ausgabe 2091-07", 1)
    d.h("1 Anwendungsbereich", 2).x("Text.", 2)
    md = checked(d, tmp_path).metadata
    assert (md.title, md.version_year_month, md.stated_version_text) == ("Erfundene Nebelglocken", "2091-07", "Ausgabe 2091-07")


# ---- tables ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("caption,number,title,cont", [
    ("Table 99.2 / Invented values", "99.2", "Invented values", None),
    ("Tabelle 3: Erfundene Werte", "3", "Erfundene Werte", None),
    ("Table 4 (cont.)", "4", None, "cont."),
    ("Table 4 (continued)", "4", None, "continued"),
])  # fmt: skip
def test_caption_separators_and_continuation_words(caption, number, title, cont):
    m = R.TABLE_CAPTION_RX.match(caption)
    assert (m.group(2), m.group(3), m.group(4)) == (number, title, cont)


def two_pages(second, *, before=None, left=57.0, right=538.0, caption2=None):
    d = Doc(3, header="DIN 9900070:2092-01").h("DIN 9900070:2092-01", 1).h("1 Laternen", 1)
    d.table(1, [["Laterne", "Farbe"], ["L1", "blau"]], caption="Tabelle 1 - Laternenfarben")
    if before:
        d.x(before, 2)
    d.table(2, second, caption=caption2, left=left, right=right)
    return d


def test_an_uncaptioned_segment_with_the_same_header_and_edges_continues_the_table(tmp_path):
    m = checked(two_pages([["Laterne", "Farbe"], ["L2", "rot"]]), tmp_path)
    (tab,) = m.of_type(T.TABLE)
    assert tab.table.rows == [["Laterne", "Farbe"], ["L1", "blau"], ["L2", "rot"]]  # the repeated header row once
    assert [s.repeated_header_rows for s in tab.table.segments] == [0, 1]


@pytest.mark.parametrize("case", ["text before it", "other edges", "other columns", "other caption number"])
def test_tables_that_only_look_alike_are_not_joined(case, tmp_path):
    second = [["Laterne", "Farbe"], ["L2", "rot"]]
    doc = {"text before it": lambda: two_pages(second, before="Ein Absatz trennt die beiden Tabellen."),
           "other edges": lambda: two_pages(second, left=120.0, right=420.0),
           "other columns": lambda: two_pages([["Laterne", "Farbe", "Docht"], ["L2", "rot", "kurz"]]),
           "other caption number": lambda: two_pages(second, caption2="Tabelle 2 - Laternenfarben")}[case]()
    tabs = checked(doc, tmp_path).of_type(T.TABLE)
    assert len(tabs) == 2 and not any(R.TABLE_JOINED in t.hygiene_flags for t in tabs)


def test_merged_cells_are_published_with_their_span(tmp_path):
    d = Doc(1, header="DIN 9900071:2092-02").h("DIN 9900071:2092-02", 1).h("1 Laternen", 1)
    d.table(1, [["Laterne", "Maße", "Maße"], ["", "Höhe", "Breite"], ["L1", "3", "2"]], caption="Tabelle 1 - Maße")
    cells = d.tables[0]["data"]["table_cells"]
    cells[:] = [c for c in cells if (c["start_row_offset_idx"], c["start_col_offset_idx"]) != (0, 2)]
    next(c for c in cells if (c["start_row_offset_idx"], c["start_col_offset_idx"]) == (0, 1))["col_span"] = 2
    m = checked(d, tmp_path)
    (node,) = [n for n in walk(legal(m, tmp_path)["structure"]) if n.get("type") == "table"]
    assert node["mergedCells"] == [{"row": 0, "col": 1, "rowSpan": 1, "colSpan": 2}]
    assert node["rows"][0] == ["Laterne", "Maße", "Maße"]  # the grid still repeats the text in every covered position


def walk(nodes):
    for n in nodes:
        yield n
        yield from walk(n.get("children", []))


# ---- notes ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("line,is_note", [
    ("Note 1 to entry: The invented lantern glows twice.", True),
    ("Anmerkung: Die erfundene Laterne glüht zweimal.", True),
    ("Note that the invented lantern glows twice.", False),
    ("Anmerkungen der Gilde stehen im Anhang.", False),
    ("Notenblätter liegen bei.", False),
])  # fmt: skip
def test_notes_in_ordinary_case_need_their_colon(line, is_note, tmp_path):
    d = Doc(1, header="ISO 9900072:2093").h("ISO 9900072:2093", 1).h("1 Scope", 1).x(line, 1)
    m = checked(d, tmp_path)
    assert (line in texts(m, T.NOTE) or any(line.split(":", 1)[-1].strip() in t for t in texts(m, T.NOTE))) == is_note


# ---- formulas ----------------------------------------------------------------------------------------------------------------
def formula_doc(number_top: float, legend=(), formula="v = s / t") -> Doc:
    d = Doc(1, header="DIN 9900073:2093-04").h("DIN 9900073:2093-04", 1).h("1 Laternenlauf", 1)
    d.x("Die Laufzeit folgt aus", 1, top=700)
    d.x(formula, 1, top=660, label="formula", right=300.0)
    d.x("(3)", 1, top=number_top, left=500.0, right=520.0)
    for k, line in enumerate(legend):
        d.x(line, 1, top=600 - 20 * k)
    d.x("Ein gewöhnlicher Absatz folgt.", 1, top=480)
    return d


def test_an_equation_number_beside_its_formula_is_joined(tmp_path):
    f = only(checked(formula_doc(660), tmp_path), T.FORMULA)
    assert (f.number, f.marker, len(f.source_refs)) == ("3", "(3)", 2) and R.EQUATION_NUMBER_JOINED in f.hygiene_flags


def test_an_equation_number_on_another_line_is_not_joined(tmp_path):
    f = only(checked(formula_doc(560), tmp_path), T.FORMULA)
    assert f.number is None and len(f.source_refs) == 1


def test_the_legend_below_a_formula_gives_its_variables(tmp_path):
    m = checked(formula_doc(660, legend=("Dabei ist", "v = Laufgeschwindigkeit", "s = Weg der Laterne", "t = Zeit")), tmp_path)
    f = only(m, T.FORMULA)
    assert [(v.symbol, v.description, v.in_expression) for v in f.variables] == [
        ("v", "Laufgeschwindigkeit", True), ("s", "Weg der Laterne", True), ("t", "Zeit", True)]
    assert sum(R.FORMULA_LEGEND in e.hygiene_flags for e in m.elements) == 4  # the intro and three lines, kept as text


def test_a_legend_written_with_a_space_instead_of_an_equals_sign_gives_its_variables(tmp_path):
    # "L0 Anfangsschallpegel, in Dezibel": only symbols the formula uses are read (exponents count as separators)
    m = checked(formula_doc(660, formula="L = L0 · e⁻ᴰᵗ + k²", legend=("Dabei ist", "L0 Anfangslaternenhelligkeit, in Lux", "k Konstante der Gilde",
                                                                     "Zwischentext ohne Symbol.")), tmp_path)
    assert [(v.symbol, v.description) for v in only(m, T.FORMULA).variables] == [
        ("L0", "Anfangslaternenhelligkeit, in Lux"), ("k", "Konstante der Gilde")]


def test_a_spaced_line_whose_first_word_is_not_a_formula_symbol_is_no_legend(tmp_path):
    m = checked(formula_doc(660, legend=("Dabei ist", "v = Laufgeschwindigkeit", "Die Zeit wird gemessen.")), tmp_path)
    assert [v.symbol for v in only(m, T.FORMULA).variables] == ["v"]


def test_a_legend_ends_at_a_symbol_the_formula_does_not_use(tmp_path):
    m = checked(formula_doc(660, legend=("v = Laufgeschwindigkeit", "k = Konstante der Gilde")), tmp_path)
    assert [v.symbol for v in only(m, T.FORMULA).variables] == ["v"]


def test_an_image_formula_is_reported_and_keeps_only_symbol_like_legend_lines(tmp_path):
    m = checked(formula_doc(660, formula="", legend=("v = Laufgeschwindigkeit", "Es ist eine erfundene Regel.")), tmp_path)
    f = only(m, T.FORMULA)
    assert [(v.symbol, v.in_expression) for v in f.variables] == [("v", None)]
    assert [w.category for w in m.warnings if w.code == "TS_IMAGE_ONLY_CONTENT"] == ["unsupported_content"]


def test_a_formula_read_after_the_legend_printed_below_it_still_gets_its_variables(tmp_path):
    # only the equation number of an image formula was read, and the layout model put it after the text below it
    d = Doc(1, header="DIN 9900073:2093-04").h("DIN 9900073:2093-04", 1).h("1 Laternenlauf", 1)
    d.x("Die Laufzeit folgt aus", 1, top=700)
    for k, line in enumerate(("v = Laufgeschwindigkeit", "s = Weg der Laterne")):
        d.x(line, 1, top=600 - 20 * k)
    d.x("Ein gewöhnlicher Absatz folgt.", 1, top=480)
    d.x("(3)", 1, top=660, label="formula", left=500.0, right=520.0)
    m = checked(d, tmp_path)
    f = only(m, T.FORMULA)
    assert [(v.symbol, v.description, v.in_expression) for v in f.variables] == [
        ("v", "Laufgeschwindigkeit", None), ("s", "Weg der Laterne", None)]
    assert (f.number, f.marker, f.content_text) == ("3", "(3)", "")  # the number is the marker, not the formula's text


def test_lines_above_a_formula_read_late_are_no_legend(tmp_path):
    d = Doc(1, header="DIN 9900073:2093-04").h("DIN 9900073:2093-04", 1).h("1 Laternenlauf", 1)
    d.x("v = Laufgeschwindigkeit", 1, top=700)  # printed above the formula
    d.x("Ein gewöhnlicher Absatz folgt.", 1, top=480)
    d.x("(3)", 1, top=660, label="formula", left=500.0, right=520.0)
    assert only(checked(d, tmp_path), T.FORMULA).variables == []


# ---- cross-references -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,found", [
    ("siehe 4.2", [("clause", "4.2")]),
    ("nach Abschnitt 5 und 6", [("clause", "5"), ("clause", "6")]),
    ("see Table 99.1 and Figure B.2", [("table", "99.1"), ("figure", "B.2")]),
    ("nach Gleichung (3)", [("formula", "3")]),
    ("in Anhang C", [("annex", "C")]),
    ("nach 2.5 mm", []),  # a value
    ("nach 4 Tagen", []),  # "nach" before a single number is no reference
    ("DIN 9900074, Abschnitt 4", []),  # a clause of another document
    ("ISO 9900075:2094, 5.1", []),
    ("seit 2071", []),
])  # fmt: skip
def test_internal_references_are_recognised_only_where_the_wording_names_them(text, found):
    assert [(f.kind, f.number) for f in find_references(text)] == found


def range_doc(sentence: str) -> Doc:
    d = Doc(3, header="DIN 9900080:2095-03").h("DIN 9900080:2095-03", 1).h("Erfundene Glockenbojen", 1)
    d.h("1 Anwendungsbereich", 1).x(sentence, 1).h("2 Bojen", 2)
    for n in ("2.1", "2.2", "2.3", "2.5", "2.6"):  # 2.4 is not printed
        d.h(f"{n} Boje", 2).x("Text.", 2)
    d.h("Anhang A", 3).x("(informativ)", 3).h("Beispiele", 3).h("Anhang B", 3).x("(normativ)", 3).h("Proben", 3)
    d.h("Anhang C", 3).x("(informativ)", 3).h("Skizzen", 3)
    return d


def test_a_range_links_its_ends_and_every_printed_clause_between_them(tmp_path):
    m = checked(range_doc("Die Bojen nach 2.2 bis 2.5 und Anhang A bis C."), tmp_path)
    refs = [(r.text, r.number, r.status, tuple(r.range)) for r in m.cross_references]
    assert refs == [("nach 2.2", "2.2", "resolved", ("2.2", "2.5")), ("2.5", "2.5", "resolved", ("2.2", "2.5")),
                    ("nach 2.2 bis 2.5", "2.3", "resolved", ("2.2", "2.5")),  # 2.4 does not exist and is not invented
                    ("Anhang A", "A", "resolved", ("A", "C")), ("C", "C", "resolved", ("A", "C")),
                    ("Anhang A bis C", "B", "resolved", ("A", "C"))]  # fmt: skip
    assert not [w for w in m.warnings if "INTERNAL_REFERENCE" in w.code]
    published = legal(m, tmp_path)["crossReferences"]
    assert [r["range"] for r in published] == [["2.2", "2.5"]] * 3 + [["A", "C"]] * 3


def test_a_range_over_two_levels_links_only_its_ends_and_is_reported(tmp_path):
    m = checked(range_doc("Die Bojen siehe 2.2 bis 3 sind erfunden."), tmp_path)
    assert [(r.number, r.status) for r in m.cross_references] == [("2.2", "resolved"), ("3", "unresolved")]
    assert sorted(w.code for w in m.warnings if "INTERNAL_REFERENCE" in w.code) == [
        "INTERNAL_REFERENCE_RANGE_NOT_EXPANDED", "UNRESOLVED_INTERNAL_REFERENCE"]


def test_the_report_lists_the_normativity_of_each_annex(tmp_path):
    from odos.parsing.profiles.technical_standard.report import build_ts_report

    d = range_doc("Text.")
    m = checked(d, tmp_path)
    report = build_ts_report(m, tmp_path / "docling_raw.json")
    assert [(a["letter"], a["normativity"]) for a in report.annexes] == [("A", "informative"), ("B", "normative"), ("C", "informative")]


def reference_doc() -> Doc:
    d = Doc(3, header="DIN 9900076:2094-06").h("DIN 9900076:2094-06", 1).h("Erfundene Leuchtbojen", 1)
    d.h("1 Anwendungsbereich", 2).x("Die Bojen nach 2.1 leuchten; siehe Tabelle 1 und Anhang Z.", 2)
    d.h("2 Bojen", 2).h("2.1 Leuchtbojen", 2).x("Siehe Tabelle 7.", 2)
    d.table(2, [["Boje", "Farbe"], ["B1", "grün"]], caption="Tabelle 1 - Bojenfarben")
    d.h("Anhang A", 3).x("(informativ)", 3).h("Beispiele", 3).table(3, [["Boje", "Farbe"], ["B2", "gelb"]], caption="Tabelle 1 - Beispiele")
    return d


def test_references_resolve_only_to_one_target_and_are_reported_otherwise(tmp_path):
    m = checked(reference_doc(), tmp_path)
    refs = {(r.text, r.status): r for r in m.cross_references}
    assert set(refs) == {("nach 2.1", "resolved"), ("Tabelle 1", "ambiguous"), ("Anhang Z", "unresolved"), ("Tabelle 7", "unresolved")}
    assert m.by_id()[refs["nach 2.1", "resolved"].target_id].number == "2.1"
    assert len(refs["Tabelle 1", "ambiguous"].candidate_ids) == 2 and refs["Tabelle 1", "ambiguous"].target_id is None
    for r in m.cross_references:
        assert m.by_id()[r.source_element_id].content_text[r.start : r.end] == r.text  # verbatim, with offsets
    codes = sorted(w.code for w in m.warnings if "INTERNAL_REFERENCE" in w.code)
    assert codes == ["AMBIGUOUS_INTERNAL_REFERENCE", "UNRESOLVED_INTERNAL_REFERENCE", "UNRESOLVED_INTERNAL_REFERENCE"]
    published = legal(m, tmp_path)["crossReferences"]
    assert {r["status"] for r in published} == {"resolved", "ambiguous", "unresolved"}
    assert next(r for r in published if r["status"] == "ambiguous")["candidateElementIds"]


def test_a_heading_is_no_reference_source(tmp_path):
    d = Doc(1, header="DIN 9900077:2094-07").h("DIN 9900077:2094-07", 1).h("1 Bojen nach Abschnitt 2", 1).x("Text.", 1)
    d.h("2 Farben", 1).x("Text.", 1)
    assert checked(d, tmp_path).cross_references == []


# ---- image-only pages --------------------------------------------------------------------------------------------------------
def test_an_image_only_page_is_reported_as_unsupported(tmp_path):
    d = Doc(3, header="DIN 9900078:2095-01").h("DIN 9900078:2095-01", 1).h("1 Bojen", 1).x("Text.", 1).h("2 Farben", 3).x("Text.", 3)
    with_evidence(d, tmp_path, page_inventory={1: PageInventory(chars=120, images=0), 2: PageInventory(chars=0, images=1),
                                               3: PageInventory(chars=80, images=1)})  # fmt: skip
    m = parse_document(tmp_path / "docling_raw.json", "technical_standard")
    (w,) = [w for w in m.warnings if w.code == "IMAGE_ONLY_PAGE_NOT_SUPPORTED"]
    assert w.category == "unsupported_content" and w.message.startswith("Page 2 ")


def test_without_evidence_no_page_is_reported(tmp_path):
    m = checked(Doc(1, header="DIN 9900079:2095-02").h("DIN 9900079:2095-02", 1).h("1 Bojen", 1).x("Text.", 1), tmp_path)
    assert not [w for w in m.warnings if w.code == "IMAGE_ONLY_PAGE_NOT_SUPPORTED"]


# ---- schema compatibility ------------------------------------------------------------------------------------------------------
def test_documents_without_the_new_fields_stay_valid(tmp_path):
    lj = legal(checked(reference_doc(), tmp_path), tmp_path)
    old = copy.deepcopy(lj)
    old.pop("crossReferences")
    for n in walk(old["structure"]):
        n.pop("mergedCells", None)
        n.pop("variables", None)
    for e in old.get("tableOfContentsEntries", []):
        e.pop("textSource", None)
    validator = Draft202012Validator(published_schema())
    assert not list(validator.iter_errors(old)) and not list(validator.iter_errors(lj))


# ---- model input -------------------------------------------------------------------------------------------------------------
def test_pruning_keeps_references_only_with_their_source(tmp_path):
    lj = legal(checked(reference_doc(), tmp_path), tmp_path)
    annex = next(n["id"] for n in lj["structure"] if n.get("type") == "annex")
    kept, _ = prune_document(lj, lambda n: "left out" if n["id"] == annex else None)
    assert kept["crossReferences"] == [r for r in lj["crossReferences"] if not r["sourceElementId"].startswith(annex)]
    kept, _ = prune_document(lj, lambda n: "left out" if n.get("number") == "1" and n.get("type") == "clause" else None)
    assert all(not r["sourceElementId"].startswith("doc/c-1") for r in kept["crossReferences"])


def test_a_chunk_receives_the_resolved_targets_of_its_own_references_once(tmp_path, monkeypatch):
    lj = legal(checked(reference_doc(), tmp_path), tmp_path)
    _, chunks = plan_chunks(lj)
    scope = next(c for c in chunks if c.id.endswith("c-1"))
    req, findings = prepare_chunk(lj, scope, BedrockConfig())
    body = json.loads(req.user.split("\n", 1)[1])
    included = [r["elementId"] for r in body["context"]["referencedProvisions"]]
    assert len(included) == 1 and included[0].endswith("c-2_1")
    assert {f["status"] for f in findings} == {"included", "unresolved"}  # "Tabelle 1" ambiguous, "Anhang Z" unresolved
    assert {r["text"] for r in body["target"]["crossReferences"]} == {"nach 2.1", "Tabelle 1", "Anhang Z"}
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", 1)
    _, findings = prepare_chunk(lj, scope, BedrockConfig())
    assert any("budget" in f.get("reason", "") for f in findings)


def test_a_rule_may_cite_the_supplied_target_of_a_reference_as_context(tmp_path):
    from technical_standard_synthetic import FakeModel, rule

    from odos.llm.extraction.runner import extract_document

    lj = legal(checked(reference_doc(), tmp_path), tmp_path)
    source = next(r for r in lj["crossReferences"] if r["status"] == "resolved")
    cited = rule("buoys", source["sourceElementId"], 3)
    cited["src"].append({"element": source["targetElementId"], "role": "context"})
    model = FakeModel(cited)
    result = extract_document(lj, client=model, max_workers=1)
    (system, target) = next((s, t) for s, t in model.prompts if t.get("crossReferences"))
    assert "`referencedProvisions`" in system and source in target["crossReferences"]
    assert [r["id"] for r in result.rules] == ["buoys"]
    integration = result.report["integration"]
    assert integration["contextOnlyRules"] == []
    unresolved = {f["citation"] for c in result.report["chunks"] for f in c.get("contextFindings", []) if f["status"] == "unresolved"}
    assert unresolved == {"Tabelle 1", "Anhang Z", "Tabelle 7"}


# ---- exceptions and other documents ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,found", [
    ("Abweichend von 5.1.1 darf die Boje kleiner sein.", [("Abweichend von 5.1.1", "5.1.1")]),
    ("In Abweichung von 5.1 und ungeachtet 5.2 leuchtet sie.", [("In Abweichung von 5.1", "5.1"), ("ungeachtet 5.2", "5.2")]),
    ("Es darf anstelle der Alternativen aus 8.1.1 eine Kette dienen.", [("Alternativen aus 8.1.1", "8.1.1")]),
    ("Nur unter den Ankerbedingungen aus 7.3.1 auszuwerten.", [("Ankerbedingungen aus 7.3.1", "7.3.1")]),
    ("In diesem Fall bleibt 8.1.1 anzuwenden.", [("bleibt 8.1.1", "8.1.1")]),
    ("Hierfür gilt A.3.", [("gilt A.3", "A.3")]),
    ("Notwithstanding 5.1.1, a buoy may be dim.", [("Notwithstanding 5.1.1", "5.1.1")]),
    ("By way of derogation from 5.1, chains may be used.", [("By way of derogation from 5.1", "5.1")]),
    ("Use a chain instead of the alternatives in 8.1.1.", [("the alternatives in 8.1.1", "8.1.1")]),
    ("A buoy shall meet the general requirements of 4.2.", [("the general requirements of 4.2", "4.2")]),
    ("In this case 8.1.1 applies.", [("8.1.1", "8.1.1")]),
    ("Otherwise, 8.1.1 and 8.1.2 remain applicable.", [("8.1.1", "8.1.1"), ("8.1.2", "8.1.2")]),
    # values, versions, dates and material numbers are no references
    ("Als Beiwert ist 1.5 anzuwenden.", []),
    ("Es gilt 2.5 als Beiwert.", []),
    ("Die Ankerkette aus 9.4712 wird verzinkt.", []),
    ("Use 3.0 instead of 2.5.", []),
    ("Abweichend von 2.5 mm sind 3 mm zulässig.", []),
    ("Die Welle dreht nach 2.5 s weiter.", []),
    ("Siehe die Werte nach 4.2 s. o. im Text.", [("nach 4.2", "4.2")]),
    ("Dies gilt 1.2.2095 nicht mehr.", []),
    ("The lamp software in version 2.1.3 applies.", []),
    ("Types A.1, A.2 apply to buoys.", []),
    # numbers that point into another document
    ("Die Probe nach 5.1 der DIN 9900001 folgt.", []),
    ("Abweichend von 5.1.1 der DIN EN 9900002:2091-03 leuchtet sie.", []),
    ("Siehe Abschnitt 4 der Norm DIN 9900003.", []),
    ("Tested according to 5.2 of ISO 9900004.", []),
    ("Siehe 5.1 der Reihe nach.", [("Siehe 5.1", "5.1")]),
])  # fmt: skip
def test_exception_wordings_are_references_and_values_or_foreign_numbers_are_not(text, found):
    assert [(text[f.start : f.end], f.number) for f in find_references(text)] == found


def exception_doc() -> Doc:
    d = Doc(3, header="DIN 9900081:2096-01").h("DIN 9900081:2096-01", 1).h("Erfundene Ankerbojen", 1)
    d.h("1 Maße", 1).h("1.1 Breite", 1).h("1.1.1 Mindestbreite", 1).x("Die Boje muss 870 mm breit sein, siehe Tabelle A.1.", 1)
    d.h("2 Ausnahmen", 2).h("2.1 Schmale Bojen", 2).x("Abweichend von 1.1.1 darf die Boje unter Gleichung (1) schmaler sein.", 2)
    d.h("Anhang A", 3).x("(normativ)", 3).h("Werte", 3).h("A.1 Klassen", 3)
    d.table(3, [["Klasse", "Breite"], ["K1", "760"]], caption="Tabelle A.1 - Breiten")
    d.h("A.2 Abstand", 3).x("b = 3 × h (1)", 3, label="formula")
    return d


def chunk_input(lj: dict, chunk_id: str):
    chunk = next(c for c in plan_chunks(lj)[1] if c.id == chunk_id)
    request, findings = prepare_chunk(lj, chunk, BedrockConfig())
    return json.loads(request.user.split("\n", 1)[1]), findings


def context_nodes(body: dict) -> dict[str, dict]:
    return {c["elementId"]: next(n for n in walk(c["document"]["structure"]) if n["id"] == c["elementId"])
            for c in body["context"]["referencedProvisions"]}  # fmt: skip


def test_a_chunk_carries_the_clause_table_and_formula_it_refers_to(tmp_path):
    lj = legal(checked(exception_doc(), tmp_path), tmp_path)
    body, _ = chunk_input(lj, "doc/c-2")
    context, refs = context_nodes(body), {r["text"]: r for r in body["target"]["crossReferences"]}
    assert set(refs) == {"Abweichend von 1.1.1", "Gleichung (1)"}
    clause = context[refs["Abweichend von 1.1.1"]["targetElementId"]]
    assert any("870 mm" in n.get("text", "") for n in walk([clause]))
    assert context[refs["Gleichung (1)"]["targetElementId"]]["text"].startswith("b = 3 × h")
    body, _ = chunk_input(lj, "doc/c-1")
    (table,) = context_nodes(body).values()
    assert table["rows"] == [["Klasse", "Breite"], ["K1", "760"]]


def split_standard() -> dict:
    """A clause too large for one target: its own text names clause 6, one child names the clause itself."""
    filler = " Die Boje bleibt erfunden." * 700
    def clause(id_, number, text, **extra):
        return {"id": id_, "type": "clause", "number": number, "text": text, **extra}

    def ref(n, source, text, wording, target):
        start = text.index(wording)
        return {"id": f"xref/{n}", "sourceElementId": source, "start": start, "end": start + len(wording), "text": wording,
                "kind": "clause", "number": target.rsplit("-", 1)[-1], "targetElementId": target, "status": "resolved"}

    parent, child = "Es gilt Abschnitt 6.", "Siehe Abschnitt 4." + filler
    return {"schemaVersion": "2.0", "id": "x", "documentType": "technical_standard", "legalSystem": "ts", "language": "de",
            "structure": [clause("doc/c-4", "4", parent, children=[clause("doc/c-4/c-4_1", "4.1", child),
                                                                   clause("doc/c-4/c-4_2", "4.2", "Kurz." + filler)]),
                          clause("doc/c-6", "6", "Die Boje muss blau sein.")],
            "footnotes": [{"id": "doc/c-6/fn-1", "text": "siehe Abschnitt 4", "anchorElementIds": ["doc/c-6"]}],
            "crossReferences": [ref(1, "doc/c-4", parent, "Abschnitt 6", "doc/c-6"), ref(2, "doc/c-4/c-4_1", child, "Abschnitt 4", "doc/c-4"),
                                ref(3, "doc/c-6/fn-1", "siehe Abschnitt 4", "siehe Abschnitt 4", "doc/c-4")]}  # fmt: skip


def test_a_divided_clause_keeps_its_references_and_its_other_part_receives_the_clause_text_it_was_divided_from(monkeypatch):
    lj = split_standard()
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", 100_000)
    first, second = [c for c in plan_chunks(lj)[1] if c.kind == "provision_part"]
    assert (first.roots(), first.exclude, second.roots()) == (["doc/c-4"], ["doc/c-4/c-4_2"], ["doc/c-4/c-4_2"])
    request, _ = prepare_chunk(lj, first, BedrockConfig())
    body = json.loads(request.user.split("\n", 1)[1])
    # the clause's own text and 4.1 are one part: both references are kept; 4.1 cites the whole clause, of which this
    # part owns only its text and 4.1, so the clause is context (4.2 is owned by the other part, never by this one)
    assert [r["id"] for r in body["target"]["crossReferences"]] == ["xref/1", "xref/2"]
    assert list(context_nodes(body)) == ["doc/c-6", "doc/c-4"]
    assert "doc/c-4/c-4_2" not in {n["id"] for n in walk(body["target"]["structure"])}
    assert "governingText" not in body["context"]
    request, findings = prepare_chunk(lj, second, BedrockConfig())
    body = json.loads(request.user.split("\n", 1)[1])
    assert "crossReferences" not in body["target"] and not body["context"]["referencedProvisions"]
    (governing,) = body["context"]["governingText"]  # the clause's own text, whatever the context budget
    assert governing["elementId"] == "doc/c-4"
    assert [n["text"] for n in walk(governing["document"]["structure"]) if n.get("text")] == ["Es gilt Abschnitt 6."]
    assert {"context": "governing", "elementId": "doc/c-4", "status": "included"} in findings


def test_a_reference_printed_in_a_footnote_reaches_the_model_input(monkeypatch):
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", 100_000)
    body, _ = chunk_input(split_standard(), "doc/c-6")
    assert [r["id"] for r in body["target"]["crossReferences"]] == ["xref/3"] and list(context_nodes(body)) == ["doc/c-4"]
