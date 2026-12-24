"""Source structure that Docling's layout boxes lose (definition-extraction audit, Phase 3 upstream findings).

- Two overlapping boxes whose lines interleave: the PDF text layer proves the order, the items are cut and re-ordered,
  and a line set in the size of the page's section headers becomes a header (a § that Docling fused into § 1); a cut
  line that the PDF prints as the next line of the piece before it continues that piece's element.
- A lettered list that continues after a page break in items Docling labelled as plain text.
- The labelled note of a terminological entry that Docling merged into the definition.
- What the Docker (Linux) extraction of the same PDFs merges instead: a run of list items ("1.", "bb)") inside one
  text item, the EU preamble formulas in one item, and one paragraph split into two boxes on the same page; and how it
  labels a closing clause after a numbered list: as a section header.

All documents are invented (fictional dust chambers); the real parsing lifecycle runs on synthetic Docling JSON.
"""

from __future__ import annotations

import hashlib
import json

from docling_synthetic import build, item
from test_technical_standard_parser import Doc, parse

from odos.artifact_names import READING_ORDER_EVIDENCE
from odos.document_model import ElementType as T
from odos.normalization.reading_order import TextLayerEvidence, TextLine
from odos.parsing import parse_document

BODY, HEADER = 8.9, 10.8  # text-layer line heights of the body text and of the section headers


def boxed(label: str, text: str, top: float, bottom: float) -> dict:
    return {**item(label, text, 1), "t": top, "b": bottom}


def line(text: str, top: float, height: float = BODY, left: float = 57.0, right: float = 538.0) -> TextLine:
    return TextLine(top=top, bottom=round(top - height, 2), left=left, right=right, text=text)


FUSED = [
    boxed("section_header", "Gesetz über erfundene Dunstkammern", 790.0, 776.0),
    boxed("section_header", "§ 1 Geltungsbereich", 760.0, 749.2),
    # Docling's first box runs over § 2 and its first number; its second box holds the intro of § 2 (1) and number 2
    boxed("text", '(1) Dieses Gesetz gilt für Dunstkammern. (2) Zuständig ist das Dunstamt. § 2 Begriffsbestimmungen '
                  '1. "Dunstkammer" ein erdachter Raum, der Dunst sammelt;', 740.0, 650.0),
    boxed("text", '(1) Im Sinne dieses Gesetzes bezeichnet der Ausdruck 2. "Dunstrohr" eine erdachte Leitung zwischen '
                  'Dunstkammern;', 682.0, 630.0),
]
PRINTED = [  # the PDF text layer: visual lines top-down (the raised closing quote is a line of its own)
    line("Gesetz über erfundene Dunstkammern", 790.0, 14.0),
    line("§ 1 Geltungsbereich", 760.0, HEADER),
    line("(1) Dieses Gesetz gilt für Dunstkammern.", 740.0),
    line("(2) Zuständig ist das Dunstamt.", 721.0),
    line("§ 2 Begriffsbestimmungen", 700.0, HEADER),
    line("(1) Im Sinne dieses Gesetzes bezeichnet der Ausdruck", 680.0),
    line("“", 661.0, 2.2, 140.0, 143.0),
    line("1. „Dunstkammer ein erdachter Raum, der Dunst sammelt;", 661.0),
    line("2. „Dunstrohr“ eine erdachte Leitung zwischen Dunstkammern;", 642.0),
]


def with_lines(tmp_path, items: list[dict], lines: list[TextLine], pages: int = 1):
    path = build(tmp_path / "docling_raw.json", pages, items)
    ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           extractor="synthetic", pages={1: lines})  # fmt: skip
    (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")
    return parse_document(path, "german_law")


def outline(model) -> list[tuple[str, str]]:
    return [(e.id, e.content_text) for e in model.elements if e.type in (T.PARAGRAPH, T.ABSATZ, T.NUMMER)]


def test_interleaved_boxes_are_cut_and_reordered_by_the_text_layer(tmp_path):
    model = with_lines(tmp_path, FUSED, PRINTED)
    assert outline(model) == [
        ("doc/par-1", "Geltungsbereich"),
        ("doc/par-1/abs-1", "Dieses Gesetz gilt für Dunstkammern."),
        ("doc/par-1/abs-2", "Zuständig ist das Dunstamt."),
        ("doc/par-2", "Begriffsbestimmungen"),
        ("doc/par-2/abs-1", "Im Sinne dieses Gesetzes bezeichnet der Ausdruck"),
        ("doc/par-2/abs-1/nr-1", '"Dunstkammer" ein erdachter Raum, der Dunst sammelt;'),
        ("doc/par-2/abs-1/nr-2", '"Dunstrohr" eine erdachte Leitung zwischen Dunstkammern;'),
    ]
    repaired = [e for e in model.elements if "reading_order_repaired_from_pdf_text_layer" in e.hygiene_flags]
    assert {e.id for e in repaired} >= {"doc/par-2", "doc/par-2/abs-1/nr-1"}


WRAPPED = [  # Docling's box holds the intro and, below number 1, the last line of number 1 (quotes printed as ASCII)
    boxed("section_header", "§ 1 Dunstfächer", 760.0, 749.2),
    boxed("text", '(1) Ein Studium der "Dunstkunde" umfasst diese Fächer.', 740.0, 731.1),
    boxed("text", "Hierzu gehören: Darstellendes Dunsten,", 720.0, 660.0),
    boxed("text", "1. Fächer, die Grundlagen vermitteln: insbesondere Dunstmechanik, Dunstchemie und", 704.0, 672.0),
    boxed("text", "2. Fächer, die Spezialwissen vermitteln.", 640.0, 631.1),
]


def wrapped_lines(last_left: float) -> list[TextLine]:
    return [
        line("§ 1 Dunstfächer", 760.0, HEADER),
        line("(1) Ein Studium der „Dunstkunde“ umfasst diese Fächer.", 740.0, right=300.0),
        line("Hierzu gehören:", 720.0, right=130.0),
        line("1. Fächer, die Grundlagen vermitteln: insbesondere", 704.0),
        line("Dunstmechanik, Dunstchemie und", 690.0, left=75.0),  # runs to the right edge: the item goes on
        line("Darstellendes Dunsten,", 676.0, left=last_left, right=180.0),
        line("2. Fächer, die Spezialwissen vermitteln.", 640.0, right=260.0),
    ]


def test_a_reordered_line_printed_as_the_next_line_of_an_item_continues_it(tmp_path):
    model = with_lines(tmp_path, WRAPPED, wrapped_lines(75.0))  # at the indent of the item's own lines
    first = next(e for e in model.elements if e.id == "doc/par-1/abs-1/nr-1")
    assert first.content_text == "Fächer, die Grundlagen vermitteln: insbesondere Dunstmechanik, Dunstchemie und Darstellendes Dunsten,"
    assert "block_split_on_page_merged_confirmed" in first.hygiene_flags
    assert not any(e.content_text == "Darstellendes Dunsten," for e in model.elements)


def test_a_reordered_line_at_another_indent_stays_an_element_of_its_own(tmp_path):
    model = with_lines(tmp_path, WRAPPED, wrapped_lines(57.0))  # at the margin: a new paragraph, not the item's line
    first = next(e for e in model.elements if e.id == "doc/par-1/abs-1/nr-1")
    assert first.content_text == "Fächer, die Grundlagen vermitteln: insbesondere Dunstmechanik, Dunstchemie und"
    assert any(e.content_text == "Darstellendes Dunsten," for e in model.elements)


def test_an_order_the_text_layer_proves_leaves_no_doubt_about_the_order(tmp_path):
    """Every line of the region belongs to one item and the region is one column: the pieces follow the PDF's own
    lines, so the elements are not flagged for their order (the repair stays recorded)."""
    model = with_lines(tmp_path, FUSED, PRINTED)
    repaired = [e for e in model.elements if "reading_order_repaired_from_pdf_text_layer" in e.hygiene_flags]
    assert repaired and all("reading_order_proven_by_pdf_text_layer_lines" in e.hygiene_flags for e in repaired)
    assert not any(r.startswith("reading_order_uncertain") for e in model.elements for r in e.uncertainty_reasons)


def test_side_by_side_lines_are_no_proof_of_the_reading_order(tmp_path):
    two_columns = [*PRINTED[:5], line(PRINTED[5].text, 700.0, BODY, 300.0, 538.0), *PRINTED[6:]]  # beside the § 2 line
    model = with_lines(tmp_path, FUSED, two_columns)
    assert not any(e.id == "doc/par-2" for e in model.elements)
    assert any("reading_order_uncertain:layout_box_overlaps_other_item" in e.uncertainty_reasons for e in model.elements)


def test_a_lettered_list_continues_after_a_page_break_in_plain_text_items(tmp_path):
    items = [
        item("section_header", "§ 1 Begriffe", 1, "top"),
        item("text", "(1) Kritische Dunstkammer ist eine Dunstkammer, die", 1),
        item("list_item", "mindestens eines der folgenden Merkmale aufweist:", 1, "bottom", marker="a)", enumerated=True),
        item("text", "aa) mehr als zehn Dunstrohre speist oder", 2, "top"),
        {**item("text", "bb) öffentlich zugänglich ist, und", 2), "t": 730.0, "b": 718.0},
        {**item("text", "b) eine selbsttätige Absperrung hat.", 2), "t": 712.0, "b": 700.0},
        item("section_header", "§ 2 Ausnahmen", 2),
        item("text", "b) Diese Zeile setzt keine Buchstabenliste fort.", 2, "bottom"),
    ]
    model = parse_document(build(tmp_path / "docling_raw.json", 2, items, footers="page_footer"), "german_law")
    letters = [(e.id, e.marker) for e in model.elements if e.type in (T.BUCHSTABE, T.DOPPELBUCHSTABE)]
    assert letters == [("doc/par-1/abs-1/lit-a", "a)"), ("doc/par-1/abs-1/lit-a/lit2-aa", "aa)"),
                       ("doc/par-1/abs-1/lit-a/lit2-bb", "bb)"), ("doc/par-1/abs-1/lit-b", "b)")]
    assert next(e for e in model.elements if e.content_text.startswith("b) Diese")).type == T.TEXT


def test_a_note_merged_into_a_terminological_entry_is_a_note(tmp_path):
    doc = Doc(1).h("3 Terms and definitions", 1).h("3.1 dust cell", 1).x(
        "enclosed chamber that collects fictional dust Note 1 to entry: A dust cell is not a pressure vessel.", 1)
    model, _ = parse(doc, tmp_path)
    entry = next(e for e in model.elements if e.number == "3.1")
    kids = [model.elements[[x.id for x in model.elements].index(k)] for k in entry.children_ids]
    assert [(k.type, k.content_text) for k in kids] == [(T.TEXT, "enclosed chamber that collects fictional dust"),
                                                        (T.NOTE, "A dust cell is not a pressure vessel.")]
    assert json.dumps([k.marker for k in kids]) == json.dumps([None, "Note 1 to entry:"])


def test_list_items_merged_into_one_text_item_are_split_but_references_are_not(tmp_path):
    items = [
        item("section_header", "§ 1 Begriffe", 1, "top"),
        boxed("text", '(1) Im Sinne dieses Gesetzes bezeichnet der Ausdruck 1. "Dunstkammer" einen Raum, der Dunst sammelt; '
                      '2. "Dunstrohr" eine Leitung zwischen Dunstkammern; 3. "Dunstwart" die Person, die eine Dunstkammer prüft. '
                      '(2) Nach Nummer 1. und Buchstabe a) und b) des Anhangs gilt Absatz 1 entsprechend.', 760.0, 700.0),
        boxed("text", "(3) Prüfpflichtig ist eine Dunstkammer, die", 690.0, 680.0),
        {**boxed("list_item", "wenigstens eines dieser Merkmale hat:", 676.0, 666.0), "marker": "a)", "enumerated": True},
        boxed("text", "aa) mehr als zehn Dunstrohre speist oder bb) einen öffentlichen Raum versorgt, und", 662.0, 640.0),
    ]
    model = parse_document(build(tmp_path / "docling_raw.json", 1, items, footers="page_footer"), "german_law")
    units = [(e.id, e.content_text) for e in model.elements if e.type in (T.ABSATZ, T.NUMMER, T.BUCHSTABE, T.DOPPELBUCHSTABE)]
    assert units == [
        ("doc/par-1/abs-1", "Im Sinne dieses Gesetzes bezeichnet der Ausdruck"),
        ("doc/par-1/abs-1/nr-1", '"Dunstkammer" einen Raum, der Dunst sammelt;'),
        ("doc/par-1/abs-1/nr-2", '"Dunstrohr" eine Leitung zwischen Dunstkammern;'),
        ("doc/par-1/abs-1/nr-3", '"Dunstwart" die Person, die eine Dunstkammer prüft.'),
        ("doc/par-1/abs-2", "Nach Nummer 1. und Buchstabe a) und b) des Anhangs gilt Absatz 1 entsprechend."),
        ("doc/par-1/abs-3", "Prüfpflichtig ist eine Dunstkammer, die"),
        ("doc/par-1/abs-3/lit-a", "wenigstens eines dieser Merkmale hat:"),
        ("doc/par-1/abs-3/lit-a/lit2-aa", "mehr als zehn Dunstrohre speist oder"),
        ("doc/par-1/abs-3/lit-a/lit2-bb", "einen öffentlichen Raum versorgt, und"),
    ]


def test_a_closing_clause_that_docling_labels_a_section_header_stays_running_text(tmp_path):
    items = [
        boxed("section_header", "§ 1 Dunstnachweis", 760.0, 749.2),
        boxed("text", "(1) Der Dunstnachweis muss erstellt sein von", 740.0, 731.1),
        boxed("text", "1. einem Dunstmeister,", 720.0, 711.1),
        boxed("text", "2. einem Prüfer für Dunst,", 700.0, 691.1),
        boxed("section_header", "der in einer vom Dunstamt geführten Liste eingetragen ist.", 680.0, 671.1),  # no heading starts in lowercase
    ]
    model = parse_document(build(tmp_path / "docling_raw.json", 1, items, footers="page_footer"), "german_law")
    clause = next(e for e in model.elements if e.content_text.startswith("der in einer"))
    assert (clause.type, clause.parent_id) == (T.TEXT, "doc/par-1/abs-1")
    assert "running_text_labelled_as_heading_by_docling" in clause.hygiene_flags and not clause.uncertain
    assert not [w for w in model.warnings if w.code == "UNRECOGNIZED_HEADING"]


def test_eu_preamble_formulas_merged_into_one_item_still_open_the_enacting_terms(tmp_path):
    items = [
        item("section_header", "VERORDNUNG (EU) 2099/1 des Rates über erfundene Dunstfilter", 1, "top"),
        item("text", "DER RAT DER EUROPÄISCHEN UNION, in Erwägung nachstehender Gründe: HAT FOLGENDE VERORDNUNG ERLASSEN:", 1),
        {**item("section_header", "Artikel 1 Gegenstand", 1), "t": 450.0, "b": 440.0},
        {**item("text", "Diese Verordnung gilt für erfundene Dunstfilter.", 1), "t": 430.0, "b": 420.0},
    ]
    model = parse_document(build(tmp_path / "docling_raw.json", 1, items, footers="page_footer"), "eu_legislation")
    assert [(e.type, e.content_text) for e in model.elements if e.type in (T.PREAMBLE_FORMULA, T.RECITALS_INTRO, T.ENACTING_FORMULA, T.ARTICLE)] == [
        (T.PREAMBLE_FORMULA, "DER RAT DER EUROPÄISCHEN UNION,"), (T.RECITALS_INTRO, "in Erwägung nachstehender Gründe:"),
        (T.ENACTING_FORMULA, "HAT FOLGENDE VERORDNUNG ERLASSEN:"), (T.ARTICLE, "Gegenstand")]


def test_a_paragraph_split_into_two_boxes_on_one_page_is_one_paragraph(tmp_path):
    def law(second_top: float, first_end: str) -> list[dict]:
        return [
            item("section_header", "§ 1 Begriffe", 1, "top"),
            boxed("text", f"(1) Eine Dunstkammer ist ein Raum. (2) Als Dunstkammer gilt auch ein Schrank, der {first_end}", 760.0, 700.0),
            boxed("text", "länger als einen Monat Dunst hält. (3) Dunstrohre sind Leitungen. (4) Dunstwarte prüfen sie.", second_top, 660.0),
        ]
    model = parse_document(build(tmp_path / "docling_raw.json", 1, law(696.0, "ununterbrochen"), footers="page_footer"), "german_law")
    second = next(e for e in model.elements if e.id == "doc/par-1/abs-2")
    assert second.content_text == "Als Dunstkammer gilt auch ein Schrank, der ununterbrochen länger als einen Monat Dunst hält."
    assert "block_split_on_page_merged_confirmed" in second.hygiene_flags and not second.children_ids
    for top, end in ((640.0, "ununterbrochen"), (696.0, "Dunst sammelt, und")):  # a gap between the boxes; a list item end
        model = parse_document(build(tmp_path / "docling_raw.json", 1, law(top, end)[:2] + [{**law(top, end)[2], "b": top - 30}],
                                     footers="page_footer"), "german_law")
        assert [e.id for e in model.elements if e.parent_id == "doc/par-1/abs-2"] == ["doc/par-1/abs-2/txt-1"]


def test_a_heading_inside_a_reordered_item_is_still_cut_from_it(tmp_path):
    """The § 2 heading sits inside the first of two interleaved boxes, printed at body size (so its line size does not
    make it a header): the text layer inside the box ("§ 2" above its title) still cuts it from the re-ordered piece."""
    printed = [ln if not ln.text.startswith("§ 2") else line("§ 2", 700.0) for ln in PRINTED]
    printed.insert(5, line("Begriffsbestimmungen", 690.0))
    fused = [*FUSED[:2], {**FUSED[2], "text": FUSED[2]["text"].replace("§ 2 Begriffsbestimmungen", "§ 2\nBegriffsbestimmungen")}, FUSED[3]]
    path = build(tmp_path / "docling_raw.json", 1, fused)
    box = ["(1) Dieses Gesetz gilt für Dunstkammern.", "(2) Zuständig ist das Dunstamt.", "§ 2", "Begriffsbestimmungen",
           "1. „Dunstkammer“ ein erdachter Raum, der Dunst sammelt;"]
    ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           extractor="synthetic", pages={1: printed}, item_text={"#/texts/2": ["\r\n".join(box)]})  # fmt: skip
    (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")
    model = parse_document(path, "german_law")
    assert [e.number for e in model.of_type(T.PARAGRAPH)] == ["1", "2"]
    assert model.by_id()["doc/par-2"].title == "Begriffsbestimmungen"


def test_a_stray_provision_heading_is_not_moved_into_the_text_around_it():
    """"§ 26" and its title wrapped around the box of the title's first line (a centred heading): the lines of the
    "§ 26 Lagerräume" header interleave with the items around it. Moving "§ 26" to the end of the division title as a
    wrapped line would lose the heading, so the repair is refused and Docling's order kept."""
    from odos.document_model import BoundingBox, Provenance
    from odos.normalization.docling_reader import SourceItem
    from odos.normalization.reading_order import repair_reading_order

    def src(ref, label, text, t, b, left=66.0, right=529.0):
        box = BoundingBox(l=left, t=t, r=right, b=b, coord_origin="BOTTOMLEFT")
        return SourceItem(ref=ref, label=label, layer="body", orig=text, text=text, provenance=[Provenance(page_no=1, bbox=box)])

    items = [src("#/texts/0", "text", "Lagerung von Gießkannen, Kannen, Eimer", 331.0, 322.0),
             src("#/texts/1", "section_header", "Allgemeine Anforderungen an das Lagern von Gießkannen und", 282.0, 270.0),
             src("#/texts/2", "section_header", "§ 26 Lagerräumen", 302.0, 249.0, 267.0, 329.0)]
    lines = [line("Lagerung von Gießkannen, Kannen, Eimer", 331.0), line("§ 26", 300.0, left=280.0, right=310.0),
             line("Allgemeine Anforderungen an das Lagern von Gießkannen und", 282.0), line("Lagerräumen", 262.0, left=270.0, right=330.0)]
    evidence = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256="0" * 64, extractor="synthetic", pages={1: lines})
    out, report = repair_reading_order(items, [{"page": 1, "refs": ["#/texts/1", "#/texts/2"]}], evidence, lambda it: [it])
    assert [it.orig for it in out] == [it.orig for it in items]
    assert report[0]["repaired"] is False and "provision heading" in report[0]["reason"]
