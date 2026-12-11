"""German legislation whose § and division headings Docling delivers in unusual forms.

Found in a benchmark of German building regulations (Landesbauordnungen and Sonderbauverordnungen of several Länder):
the same printed layout "§ 3" above "Tragende Bauteile" reaches the parser as a section header, as body text, as a
caption, as a page header or footer, or merged with the provisions around it into one large text item or one section
header. Every § heading must still be found, and nothing that is not a heading may become one. All texts below are
invented; only the layouts are taken from the benchmark (see Documentation/parsing.md).
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from docling_synthetic import build, item

from odos.artifact_names import READING_ORDER_EVIDENCE
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.normalization.docling_reader import SourceItem, read_docling_json, read_page_sizes
from odos.normalization.hygiene import detect_running_furniture, heading_line_spans
from odos.normalization.reading_order import TextLayerEvidence
from odos.parsing import parse_document


def parse(tmp_path, items: list[dict], pages: int = 3, item_text: dict[str, list[str]] | None = None):
    path = build(tmp_path / "docling_raw.json", pages, items)
    if item_text is not None:  # the PDF text layer inside the items' boxes, bound to this Docling JSON
        ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                               extractor="synthetic", pages={}, item_text=item_text)  # fmt: skip
        (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")
    return parse_document(path, "german_law")


def parse_with_furniture_in_order(tmp_path, items: list[dict], pages: int, ref: str):
    """Like Docling for these PDFs: the page header or footer `ref` stays in reading order (the body tree) although it is
    marked as furniture."""
    path = build(tmp_path / "docling_raw.json", pages, items)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["furniture"]["children"].remove({"$ref": ref})
    doc["body"]["children"].insert(int(ref.rsplit("/", 1)[1]), {"$ref": ref})
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return parse_document(path, "german_law")


def paragraphs(model) -> list[tuple[str, str | None]]:
    return [(e.number, e.title) for e in model.of_type(T.PARAGRAPH) if e.region == "body"]


def at(label: str, text: str, page: int, top: float, bottom: float, left: float = 57.0, right: float = 538.0) -> dict:
    """An item at an exact place on its page (points from the page bottom)."""
    return {**item(label, text, page), "t": top, "b": bottom, "l": left, "r": right}


HEAD = [item("section_header", "Verordnung über das Lagern von Gießkannen", 1)]


# ---- § headings Docling did not label as section headers ------------------------------------------------------------
def test_bare_paragraph_marker_labelled_text_opens_the_paragraph(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 1),
        item("text", "§ 2", 1),
        item("section_header", "Begriffe", 1),
        item("text", "(1) Gießkannen sind Behälter zum Gießen.", 1),
        item("section_header", "§ 3 Pflichten", 2),
        item("text", "Der Betreiber hat die Lagerräume zu prüfen.", 2),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Begriffe"), ("3", "Pflichten")]
    par2 = model.by_id()["doc/par-2"]
    assert par2.docling_label == "text"  # provenance stays truthful
    assert "paragraph_heading_labelled_text_by_docling_confirmed" in par2.hygiene_flags
    assert [model.by_id()[c].content_text for c in par2.children_ids] == ["Gießkannen sind Behälter zum Gießen."]


def test_a_provision_printed_in_brackets_is_a_provision_and_keeps_its_printed_text(tmp_path):
    """A model act prints a provision the Länder may adopt in brackets: "[§ 2] [Prüfungen]". It is § 2, and the next
    § heading (labelled caption by Docling) continues the sequence from it."""
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 1),
        item("section_header", "[§ 2] [Prüfungen]", 1),
        item("text", "- aufgehoben -", 1),
        item("caption", "§ 3 Weitergehende Anforderungen", 1),
        item("text", "An Lagerräume können weitergehende Anforderungen gestellt werden.", 1),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Prüfungen"), ("3", "Weitergehende Anforderungen")]
    assert model.by_id()["doc/par-2"].original_text == "[§ 2] [Prüfungen]"


def test_division_headings_labelled_text_are_headings_when_a_provision_follows(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 1),
        item("text", "Teil 2 Bauvorschriften", 1),
        item("text", "Abschnitt 1", 1),
        item("text", "Wände", 1),
        item("section_header", "§ 2", 1),
        item("section_header", "Trennwände", 1),
        item("text", "(1) Trennwände müssen feuerhemmend sein.", 1),
        item("text", "§ 3 (frei)", 1),
        item("section_header", "§ 4 Decken", 1),
        item("text", "Decken müssen feuerhemmend sein.", 1),
    ])
    assert model.by_id()["doc/teil-2"].title == "Bauvorschriften"
    assert model.by_id()["doc/teil-2/abschnitt-1"].title == "Wände"
    assert model.by_id()["doc/teil-2/abschnitt-1/par-2"].title == "Trennwände"
    assert "division_heading_labelled_text_by_docling_confirmed" in model.by_id()["doc/teil-2"].hygiene_flags
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Trennwände"), ("3", "(frei)"), ("4", "Decken")]


def test_division_lines_of_an_unrecognised_contents_list_stay_text(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("text", "Teil 2 Bauvorschriften", 1),
        item("section_header", "§ 2 Trennwände", 1),
        item("section_header", "§ 3 Decken", 1),
        item("section_header", "§ 1 Anwendungsbereich", 2),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 2),
    ])
    assert not model.of_type(T.TEIL)


def test_first_paragraph_labelled_text_is_not_swallowed_by_the_contents(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "Inhaltsübersicht", 1),
        item("list_item", "§ 1 Anwendungsbereich", 1),
        item("list_item", "§ 2 Begriffe", 1),
        item("text", "§ 1", 2),
        item("section_header", "Anwendungsbereich", 2),
        item("text", "Diese Verordnung gilt für Lagerräume.", 2),
        item("text", "§ 2", 2),
        item("section_header", "Begriffe", 2),
        item("text", "Gießkannen sind Behälter zum Gießen.", 2),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Begriffe")]
    toc = [e.original_text for e in model.elements if e.type == T.TOC_ENTRY]
    assert toc == ["§ 1 Anwendungsbereich", "§ 2 Begriffe"]


def test_contents_title_labelled_text_opens_the_contents(tmp_path):
    """Otherwise a later "Inhaltsübersicht" header (of another act in the same gazette) is taken for the contents, and
    the whole act before it becomes front matter."""
    model = parse(tmp_path, [
        *HEAD,
        item("text", "Inhaltsverzeichnis", 1),
        item("list_item", "§ 1 Anwendungsbereich", 1),
        item("list_item", "§ 2 Begriffe", 1),
        item("text", "§ 1", 2),
        item("section_header", "Anwendungsbereich", 2),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 2),
        item("section_header", "§ 2 Begriffe", 2),
        item("text", "Gießkannen sind Behälter zum Gießen.", 2),
        item("section_header", "Inhaltsübersicht", 3),
        item("text", "Anlage zur Änderung der Gießkannenordnung", 3),
    ])
    assert model.by_id()["doc/toc"].title == "Inhaltsverzeichnis"
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Begriffe")]
    assert not model.of_type(T.FRONT_MATTER)[1:]  # only the act's title line


def test_a_contents_title_merged_with_its_first_entry_opens_the_contents(tmp_path):
    """"Inhaltsübersicht: Teil 1" above the contents lines: the title and the first division entry in one header."""
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "Inhaltsübersicht: Teil 1", 1),
        item("section_header", "Allgemeine Vorschriften", 1),
        item("list_item", "§ 1 Anwendungsbereich", 1),
        item("list_item", "§ 2 Begriffe", 1),
        item("section_header", "Teil 1", 2),
        item("section_header", "Allgemeine Vorschriften", 2),
        item("section_header", "§ 1 Anwendungsbereich", 2),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 2),
        item("section_header", "§ 2 Begriffe", 2),
        item("text", "Gießkannen sind Behälter zum Gießen.", 2),
    ])
    assert model.by_id()["doc/toc"].title == "Inhaltsübersicht: Teil 1"
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Begriffe")]
    assert not [e for e in model.elements if e.type == T.UNRECOGNIZED]


def test_bare_paragraph_marker_labelled_page_footer_continues_on_the_next_page(tmp_path):
    model = parse_with_furniture_in_order(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        at("page_footer", "§ 2", 1, 60.0, 50.0, 280.0, 300.0),
        at("page_header", "Amtsblatt der Gartenverwaltung", 2, 815.0, 805.0),
        item("section_header", "Prüfungen", 2, "top"),
        item("text", "Lagerräume sind jährlich zu prüfen.", 2),
    ], 3, "#/texts/3")
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Prüfungen")]
    par2 = model.by_id()["doc/par-2"]
    assert par2.docling_label == "page_footer"
    assert par2.pages == [1, 2]


def test_one_line_heading_labelled_page_footer_once(tmp_path):
    model = parse_with_furniture_in_order(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        at("page_footer", "§ 2 Abschrankung von Lagerräumen", 1, 100.0, 88.0),
        item("text", "(1) Lagerräume sind abzuschranken.", 2, "top"),
        item("text", "§ 3 Einfriedungen", 2),
        item("text", "(1) Lagerräume sind einzufrieden.", 2),
    ], 2, "#/texts/3")
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Abschrankung von Lagerräumen"), ("3", "Einfriedungen")]


def test_repealed_and_one_line_paragraphs_labelled_text_or_caption(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("text", "§ 2 (aufgehoben)", 1),
        item("caption", "§ 3 Kennzeichnung", 1),
        item("list_item", "(1) Lagerräume sind zu kennzeichnen.", 1),
        item("formula", "§ 4 Inkrafttreten", 2),
        item("text", "Diese Verordnung tritt am Tag nach der Verkündung in Kraft.", 2),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "(aufgehoben)"), ("3", "Kennzeichnung"), ("4", "Inkrafttreten")]


def test_bare_marker_and_title_both_labelled_text(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("text", "§ 2", 1),
        item("text", "Übernahme von Abständen", 1),
        item("list_item", "(1) Abstände dürfen übernommen werden, wenn der Nachbar zustimmt.", 1),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Übernahme von Abständen")]
    par2 = model.by_id()["doc/par-2"]
    assert "heading_title_labelled_text_by_docling_confirmed" in par2.hygiene_flags


def test_one_line_heading_whose_title_wraps_into_a_header_line(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("caption", "§ 2 Kannen, Eimer und sonstige Behälter", 1),
        item("section_header", "zur Bewässerung", 1),
        item("list_item", "(1) Behälter sind standsicher aufzustellen.", 1),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", "Kannen, Eimer und sonstige Behälter zur Bewässerung")]
    assert [e.number for e in model.children("doc/par-2")] == ["1"]


def test_bare_marker_whose_title_is_merged_into_the_provision_text(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("caption", "§ 2", 1),
        item("text", "Entwässerung der Lagerräume Lagerräume müssen entwässert werden können.", 1),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich"), ("2", None)]  # the title is not invented
    assert model.children("doc/par-2")[0].original_text.startswith("Entwässerung der Lagerräume")


@pytest.mark.parametrize("text", [
    "§ 5 Absatz 2 gilt entsprechend.",  # a citation at the start of a sentence
    "§ 2 Satz 1 gilt auch für Kellerräume",  # a citation word after the number
    "§ 9 Kennzeichnung",  # out of sequence (after § 1)
])
def test_paragraph_patterns_that_are_no_headings_stay_text(tmp_path, text):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("text", text, 1),
        item("text", "Lagerräume sind trocken zu halten.", 1),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich")]
    assert text in [e.original_text for e in model.elements if e.type == T.TEXT]


def test_contents_lines_labelled_like_headings_stay_contents(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "Inhaltsübersicht", 1),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("caption", "§ 2 Begriffe", 1),
        item("caption", "§ 3 Pflichten", 1),
        item("section_header", "§ 1 Anwendungsbereich", 2),
        item("text", "Diese Verordnung gilt für Lagerräume.", 2),
    ])
    assert paragraphs(model) == [("1", "Anwendungsbereich")]


def test_list_intro_labelled_as_header_inside_an_absatz_is_text(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Wandhöhe", 1),
        item("text", "(1) Auf die Wandhöhe werden angerechnet", 1),
        item("list_item", "1. die Höhe von Dächern zu einem Drittel,", 1),
        item("list_item", "2. die Höhe von Giebeln zu einem Viertel.", 1),
        item("section_header", "Auf die Wandhöhe werden nicht angerechnet", 1),
        item("list_item", "1. Solaranlagen auf dem Dach,", 1),
        item("list_item", "2. die nachträgliche Dämmung des Daches.", 1),
        item("text", "(2) Die Wandhöhe ist zu messen.", 1),
    ])
    intro = next(e for e in model.elements if e.original_text == "Auf die Wandhöhe werden nicht angerechnet")
    assert intro.type == T.TEXT and intro.parent_id == "doc/par-1/abs-1"
    assert "list_intro_labelled_as_heading_by_docling" in intro.hygiene_flags
    assert not model.of_type(T.UNRECOGNIZED)[1:]  # only the act's title line stays unrecognised
    assert [e.number for e in model.children("doc/par-1")] == ["1", "2"]


def test_subheading_between_paragraphs_stays_a_heading_candidate(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Wandhöhe", 1),
        item("text", "Die Wandhöhe ist zu messen.", 1),
        item("section_header", "Besondere Regeln für Gärten", 1),
        item("list_item", "1. Gießkannen sind zu leeren.", 1),
    ])
    assert [e.original_text for e in model.of_type(T.UNRECOGNIZED)][1:] == ["Besondere Regeln für Gärten"]


# ---- a § heading that opens a page is no running header ------------------------------------------------------------
def test_heading_markers_at_page_tops_are_not_running_headers(tmp_path):
    rows = [*HEAD]
    for n, title in enumerate(["Anwendungsbereich", "Begriffe", "Pflichten", "Prüfungen"], start=1):
        rows += [at("section_header", f"§ {n}", n, 790.0, 780.0, 280.0, 300.0),
                 at("section_header", title, n, 776.0, 766.0, 240.0, 340.0),
                 item("text", f"Satz {n} dieser Verordnung gilt für Lagerräume.", n)]
    model = parse(tmp_path, rows, pages=4)
    assert [n for n, _ in paragraphs(model)] == ["1", "2", "3", "4"]


def test_a_real_running_header_is_still_furniture(tmp_path):
    rows = [at("page_header" if p == 1 else "text", "Amtsblatt der Gartenverwaltung", p, 815.0, 805.0) for p in (1, 2, 3, 4)]
    path = build(tmp_path / "docling_raw.json", 4, rows)
    _, items = read_docling_json(path)
    flags = detect_running_furniture(items, read_page_sizes(path))
    assert {flags[it.ref] for it in items if it.orig.startswith("Amtsblatt")} == {"running_header"}


# ---- division headings in capitals or Roman numerals -----------------------------------------------------------------
def test_division_headings_in_capitals_and_roman_numerals(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "ERSTER TEIL Allgemeine Vorschriften", 1),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lagerräume.", 1),
        item("section_header", "TEIL 2 BETRIEBSVORSCHRIFTEN", 1),
        item("section_header", "Abschnitt I", 1),
        item("section_header", "Prüfungen", 1),
        item("section_header", "§ 2 Prüffristen", 1),
        item("text", "Lagerräume sind jährlich zu prüfen.", 1),
    ])
    teile = [(e.number, e.title) for e in model.of_type(T.TEIL)]
    assert teile == [("1", "Allgemeine Vorschriften"), ("2", "BETRIEBSVORSCHRIFTEN")]
    assert [(e.number, e.title) for e in model.of_type(T.ABSCHNITT)] == [("I", "Prüfungen")]
    assert model.by_id()["doc/teil-2/abschnitt-I/par-2"].parent_id == "doc/teil-2/abschnitt-I"
    assert not [w for w in model.warnings if w.code in ("HEADING_SEQUENCE", "UNRECOGNIZED_HEADING") and w.source_ref != "#/texts/0"]


# ---- headings merged into a larger Docling item: the PDF text layer decides ------------------------------------------
MERGED = ("(2) Gießkannen sind leer zu lagern. Zweiter Teil Betrieb § 4 Prüfungen (1) Lagerräume sind jährlich zu prüfen. "
          "(2) Die Prüfung ist zu dokumentieren.")
MERGED_LINES = ["(2) Gießkannen sind leer zu lagern.", "Zweiter Teil", "Betrieb", "§ 4", "Prüfungen",
                "(1) Lagerräume sind jährlich zu prüfen.", "(2) Die Prüfung ist zu dokumentieren."]


def source(text: str, label: str = "text") -> SourceItem:
    return SourceItem(ref="#/texts/9", label=label, layer="body", orig=text, text=text)


def test_heading_lines_inside_a_merged_item_are_found_from_the_text_layer():
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(MERGED_LINES)]})
    spans = heading_line_spans(source(MERGED), evidence)
    assert [MERGED[a:b] for a, b in spans] == ["Zweiter Teil Betrieb", "§ 4 Prüfungen"]


@pytest.mark.parametrize("lines", [
    # a § line inside a sentence: the line before ends no sentence
    ["(2) Gießkannen sind nach", "§ 4 Prüfungen", "(1) Lagerräume sind jährlich zu prüfen."],
    # a contents list: several § lines in one block
    ["Inhaltsübersicht.", "§ 4 Prüfungen", "§ 5 Kennzeichnung", "(1) Lagerräume sind jährlich zu prüfen."],
    # no provision text after the heading in this item
    ["(2) Gießkannen sind leer zu lagern.", "§ 4 Prüfungen"],
])
def test_heading_lines_need_the_whole_layout_evidence(lines):
    text = " ".join(lines)
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\n".join(lines)]})
    assert heading_line_spans(source(text), evidence) == []


def test_a_long_heading_line_directly_below_a_division_heading_is_cut_too():
    """"Abschnitt IV …" above "Art. 24 …": both lines are longer than a short title line, the second follows no
    sentence end. A heading line directly below a heading still belongs to the heading block."""
    lines = ["(4) Die Behörde kann Prüfzeugnisse für Gießkannen widerrufen.",
             "Abschnitt IV Lagerung von Gießkannen und Kannen; Wände, Decken, Dächer",
             "Art. 24 Allgemeine Anforderungen an die Lagerung von Gießkannen und Kannen",
             "(1) Gießkannen werden nach ihrem Fassungsvermögen unterschieden."]
    text = " ".join(lines)
    spans = heading_line_spans(source(text), SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]}))
    assert [text[a:b] for a, b in spans] == [lines[1], lines[2]]


def test_a_bare_heading_at_the_foot_of_an_item_takes_its_title_from_the_next_header():
    """"§ 51" ends the page's text item; its title "Lagerräume" is a header on the next page, provision text follows."""
    lines = ["(5) Die Prüfung ist zu dokumentieren.", "§ 51"]
    text = " ".join(lines)
    nxt = [SourceItem(ref="#/texts/10", label="section_header", layer="body", orig="Lagerräume", text="Lagerräume"),
           SourceItem(ref="#/texts/11", label="text", layer="body", orig="(1) Lagerräume müssen trocken sein.",
                      text="(1) Lagerräume müssen trocken sein.")]
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    assert [text[a:b] for a, b in heading_line_spans(source(text), evidence, nxt)] == ["§ 51"]
    assert heading_line_spans(source(text), evidence, nxt[:1]) == []  # no provision text after the title
    assert heading_line_spans(source(text), evidence, nxt[1:]) == []  # no title


def test_a_header_ending_in_a_repealed_provision_is_cut_without_provision_text_after_it():
    """"Besondere Lagerräume / § 48 / - aufgehoben -" in one header, the next § follows directly."""
    lines = ["Besondere Lagerräume", "§ 48", "- aufgehoben -"]
    text = " ".join(lines)
    nxt = [SourceItem(ref="#/texts/10", label="section_header", layer="body", orig="§ 49", text="§ 49")]
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    assert [text[a:b] for a, b in heading_line_spans(source(text, "section_header"), evidence, nxt)] == ["§ 48 - aufgehoben -"]


def test_a_header_holding_a_whole_region_with_provision_text_is_cut_like_a_text_item():
    """Docling labelled a page region a section header: the end of § 1, two headings and the text of § 2."""
    lines = ["(8) Für Kannen gelten die Absätze 6 und 7 entsprechend.", "Zweiter Abschnitt", "Lagerung", "§ 2",
             "Zu- und Abfahrten", "(1) Zwischen Lagerräumen und Verkehrsflächen müssen Zufahrten vorhanden sein."]
    text = " ".join(lines)
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    spans = heading_line_spans(source(text, "section_header"), evidence)
    assert [text[a:b] for a, b in spans] == ["Zweiter Abschnitt Lagerung", "§ 2 Zu- und Abfahrten"]


def test_a_fragment_of_an_overlapping_box_does_not_block_the_cut():
    """The header's box also holds "rgänzende", the cut-off end of the title box above it, which Docling's text of
    the header does not contain."""
    lines = ["Teil 6", "rgänzende", "§ 46", "Prüfungen"]
    text = "Teil 6 § 46 Prüfungen"
    nxt = [SourceItem(ref="#/texts/10", label="text", layer="body", orig="Die Behörde prüft Lagerräume alle drei Jahre.",
                      text="Die Behörde prüft Lagerräume alle drei Jahre.")]
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    spans = heading_line_spans(source(text, "section_header"), evidence, nxt)
    assert [text[a:b] for a, b in spans] == ["Teil 6", "§ 46 Prüfungen"]


def test_the_body_start_merged_into_the_end_of_the_contents_list_is_cut():
    """Docling merged the last contents lines and the start of the body into one item: the body's first heading follows
    a contents line, not a sentence end. Only the body's printed form (a bare "§ 1" above "(1) …") is cut."""
    lines = ["§ 47 Ordnungswidrigkeiten", "Teil 8", "Schlussvorschriften", "§ 48 Inkrafttreten, Außerkrafttreten",
             "Teil 1", "Allgemeine Vorschriften", "§ 1", "Anwendungsbereich, Anzahl der Gießkannen und Kannen im Lager",
             "(1) Die Vorschriften dieser Verordnung gelten für Lagerräume für Gießkannen."]
    text = " ".join(lines)
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    spans = heading_line_spans(source(text), evidence)
    assert [text[a:b] for a, b in spans] == ["Teil 1 Allgemeine Vorschriften", "§ 1 " + lines[7]]
    contents = lines[:4] + ["Teil 9", "Übergangsvorschriften", "§ 49 Übergangsvorschriften"]  # contents lines only
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(contents)]})
    assert heading_line_spans(source(" ".join(contents)), evidence) == []


def test_a_title_wrapped_onto_a_line_starting_with_a_joining_word_is_part_of_the_heading():
    lines = ["(2) Die Prüfung ist zu dokumentieren.", "§ 40", "Aufgaben und Pflichten der Verantwortlichen",
             "für Gießkannentechnik, technische Probe", "(1) Die Verantwortlichen müssen die Gießkannen kennen."]
    text = " ".join(lines)
    spans = heading_line_spans(source(text), SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]}))
    assert [text[a:b] for a, b in spans] == [" ".join(lines[1:4])]


def test_heading_title_wrapped_after_a_comma():
    lines = ["(2) Gießkannen sind leer zu lagern.", "§ 4", "Kannen, Eimer,", "Gießkannen", "(1) Lagerräume sind jährlich zu prüfen."]
    text = " ".join(lines)
    spans = heading_line_spans(source(text), SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]}))
    assert [text[a:b] for a, b in spans] == ["§ 4 Kannen, Eimer, Gießkannen"]


def test_bare_heading_at_the_end_of_a_merged_item():
    """The provision text of the heading starts in the next Docling item."""
    lines = ["(5) Die Prüfung ist zu dokumentieren.", "§ 5", "Kennzeichnung"]
    text = " ".join(lines)
    spans = heading_line_spans(source(text), SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]}))
    assert [text[a:b] for a, b in spans] == ["§ 5 Kennzeichnung"]


def test_a_contents_entry_on_two_lines_is_not_cut():
    lines = ["§ 13", "Schutz gegen schädliche Einflüsse"]
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    assert heading_line_spans(source(" ".join(lines), "list_item"), evidence) == []


def test_a_long_contents_entry_wrapped_onto_a_second_line_is_not_cut():
    """The wrapped rest of a contents title is a long line, but it ends no sentence: no provision text follows."""
    lines = ["§ 85 Lagerung von Gießkannen im Rahmen von nicht in die Anwendungsbereiche der",
             "Gießkannenverordnung (GV) 2031/7 und der Richtlinie 2031/8 fallenden Tätigkeiten"]
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    assert heading_line_spans(source(" ".join(lines), "list_item"), evidence) == []


def test_a_merged_header_in_a_contents_list_is_not_cut(tmp_path):
    """"Kapitel 6 … § 82 …" in one header of the contents, followed by the next contents line, not by provision text:
    cutting it would make "§ 82" look like the first heading of the body and end the contents there."""
    header = "Kapitel 6 Zusammenarbeit der Behörden § 2 Gegenseitige Amtshilfe"
    lines = ["Kapitel 6", "Zusammenarbeit der Behörden", "§ 2 Gegenseitige Amtshilfe"]
    rows = [
        *HEAD,
        item("section_header", "Inhaltsübersicht", 1),
        item("list_item", "§ 1 Lagerung", 1),
        item("section_header", header, 1),
        item("text", "Kapitel 7", 1),
        item("text", "Haftung", 1),
        item("list_item", "§ 3 Schadensersatz", 1),
        item("section_header", "Kapitel 1 Allgemeines", 2),
        item("section_header", "§ 1 Lagerung", 2),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 2),
        item("section_header", "§ 2 Gegenseitige Amtshilfe", 2),
        item("text", "Die Behörden leisten einander Amtshilfe.", 2),
    ]
    model = parse(tmp_path, rows, pages=2, item_text={"#/texts/3": ["\n".join(lines)]})
    assert paragraphs(model) == [("1", "Lagerung"), ("2", "Gegenseitige Amtshilfe")]
    assert model.by_id()["doc/kapitel-1/par-1"].region == "body"
    assert all(e.region == "toc" for e in model.elements if "#/texts/3" in e.source_refs)


def test_a_bare_paragraph_line_with_a_long_title_at_the_end_of_an_item_is_cut():
    """"§ 6" above a title of over 50 characters ends a merged item; the provision text follows in the next item, so no
    sentence ends after the block. The bare "§ n" line is the printed form of a body heading, not of a contents entry."""
    lines = ["(2) Gießkannen sind leer zu lagern.", "Abschnitt 3", "Gießkannen", "§ 6",
             "Allgemeine Anforderungen an die Verwendung von Gießkannen in Lagerräumen"]
    text = " ".join(lines)
    evidence = SimpleNamespace(item_text={"#/texts/9": ["\r\n".join(lines)]})
    spans = heading_line_spans(source(text), evidence)
    assert [text[a:b] for a, b in spans] == ["Abschnitt 3 Gießkannen", "§ 6 " + lines[4]]  # the title below "§ 6", however long


def test_a_header_ending_in_a_bare_paragraph_line_is_cut_before_its_separate_title(tmp_path):
    """"Abschnitt 2 Pflichten § 3" in one header, the § title as a header of its own, then the provision text."""
    header = "Abschnitt 2 Pflichten § 3"
    rows = [
        *HEAD,
        item("section_header", "Abschnitt 1 Allgemeines", 1),
        item("section_header", "§ 1 Lagerung", 1),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 1),
        item("section_header", "§ 2 Prüfung", 1),
        item("text", "(1) Lagerräume sind jährlich zu prüfen.", 1),
        item("section_header", header, 1),
        item("section_header", "Pflichten der Betreiberinnen und Betreiber von Lagerräumen und ihrer Beauftragten", 1),
        item("text", "(1) Die Betreiberin oder der Betreiber ist für die Sicherheit verantwortlich.", 1),
    ]
    model = parse(tmp_path, rows, pages=1, item_text={"#/texts/6": ["\n".join(["Abschnitt 2", "Pflichten", "§ 3"])]})
    assert [n for n, _ in paragraphs(model)] == ["1", "2", "3"]
    assert model.by_id()["doc/abschnitt-2/par-3"].parent_id == "doc/abschnitt-2"


def test_a_header_followed_by_the_lead_in_of_a_numbered_list_is_cut(tmp_path):
    """The provision text after the header is a short list lead-in ("Lagerbehörden sind") above "1. …"."""
    rows = [
        *HEAD,
        item("section_header", "Abschnitt 1 Allgemeines", 1),
        item("section_header", "§ 1 Lagerung", 1),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 1),
        item("section_header", "Abschnitt 2 Aufsicht § 2 Lagerbehörden", 1),
        item("text", "Lagerbehörden sind", 1),
        item("list_item", "1. die oberste Lagerbehörde,", 1),
        item("list_item", "2. die unteren Lagerbehörden.", 1),
    ]
    model = parse(tmp_path, rows, pages=1, item_text={"#/texts/4": ["\n".join(["Abschnitt 2", "Aufsicht", "§ 2", "Lagerbehörden"])]})
    assert paragraphs(model) == [("1", "Lagerung"), ("2", "Lagerbehörden")]
    assert model.by_id()["doc/abschnitt-2/par-2"].parent_id == "doc/abschnitt-2"


def test_a_one_line_heading_with_a_long_title_above_the_first_absatz_is_promoted(tmp_path):
    """A "§ n Title" line labelled text, its title over 160 characters, directly above "(1) …"."""
    title = ("Nutzungsänderungen und bauliche Änderungen im Bestand bei tragenden, aussteifenden und raumabschließenden "
             "Bauteilen von Lagerräumen und Dachgeschossausbauten oder Aufstockungen zu Lagerzwecken")
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Lagerung", 1),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 1),
        item("text", f"§ 2 {title}", 1),
        item("text", "(1) Nutzungsänderungen von Lagerräumen sind zulässig.", 1),
    ])
    assert paragraphs(model) == [("1", "Lagerung"), ("2", title)]


def test_no_text_layer_no_cut():
    assert heading_line_spans(source(MERGED), None) == []
    assert heading_line_spans(source(MERGED), SimpleNamespace(item_text={})) == []


def test_merged_item_becomes_division_paragraph_and_absaetze(tmp_path):
    rows = [
        *HEAD,
        item("section_header", "Erster Teil Allgemeines", 1),
        item("section_header", "§ 3 Lagerung", 1),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 1),
        item("text", MERGED, 1),
    ]
    model = parse(tmp_path, rows, pages=1, item_text={"#/texts/4": ["\n".join(MERGED_LINES)]})
    assert paragraphs(model) == [("3", "Lagerung"), ("4", "Prüfungen")]
    assert model.by_id()["doc/teil-2/par-4"].parent_id == "doc/teil-2"
    assert [e.number for e in model.children("doc/teil-2/par-4")] == ["1", "2"]
    assert [e.number for e in model.children("doc/teil-1/par-3")] == ["1", "2"]
    heading = model.by_id()["doc/teil-2/par-4"]
    assert "heading_line_cut_from_merged_item_by_pdf_text_layer" in heading.hygiene_flags
    assert heading.source_spans and heading.source_spans[0].ref == "#/texts/4"


def test_merged_header_with_several_headings_is_cut_into_them(tmp_path):
    header = "(3) Gießkannen sind zu leeren. Teil 2 Betrieb Abschnitt 1 Prüfungen § 2 Prüffristen"
    lines = ["(3) Gießkannen sind zu leeren.", "Teil 2 Betrieb", "Abschnitt 1 Prüfungen", "§ 2 Prüffristen"]
    rows = [
        *HEAD,
        item("section_header", "Teil 1 Allgemeines", 1),
        item("section_header", "§ 1 Lagerung", 1),
        item("text", "(1) Gießkannen sind trocken zu lagern.", 1),
        item("text", "(2) Sie sind zu zählen.", 1),
        item("section_header", header, 1),
        item("text", "Lagerräume sind jährlich zu prüfen.", 1),
    ]
    model = parse(tmp_path, rows, pages=1, item_text={"#/texts/5": ["\n".join(lines)]})
    assert paragraphs(model) == [("1", "Lagerung"), ("2", "Prüffristen")]
    assert model.by_id()["doc/teil-2/abschnitt-1/par-2"].title == "Prüffristen"
    assert [e.number for e in model.children("doc/teil-1/par-1")] == ["1", "2", "3"]
    assert not [w for w in model.warnings if w.code == "UNRECOGNIZED_HEADING" and w.source_ref != "#/texts/0"]


# ---- contents titles that end in a page number -----------------------------------------------------------------------
@pytest.mark.parametrize(("title", "expected"), [
    ("Anwendungsbereich 12", ("Anwendungsbereich", 12)),
    ("Anhang A (normativ)  7", ("Anhang A (normativ)", 7)),
    ("§ 3 12345", None),  # five digits are no page
    ("4.2 17", None),  # no letter in the title
    ("Begriffe", None),
])
def test_trailing_page_number_of_a_contents_title(title, expected):
    from odos.parsing.toc import _trailing_page

    assert _trailing_page(title) == expected


def test_trailing_page_number_on_a_page_long_text_is_fast():
    import time

    from odos.parsing.toc import _trailing_page

    text = "(1) Wer eine Anlage betreibt 12 " * 4000 + "hat sie zu prüfen."  # ends in no number: the costly case
    start = time.perf_counter()
    assert _trailing_page(text) is None
    assert time.perf_counter() - start < 0.5


# ---- the PDF text layer of large technical-rule collections ----------------------------------------------------------
def test_text_layer_with_characters_outside_the_bmp_does_not_fail_the_evidence(tmp_path, monkeypatch):
    """pdfium returns UTF-16 code units: "𝟆" comes as two lone surrogates, a damaged character as one. The evidence
    must still be written (the upload failed with "surrogates not allowed"), with the character restored."""
    from odos.normalization import reading_order as ro

    path = build(tmp_path / "docling_raw.json", 1, [*HEAD, item("text", "Formel a𝟆b", 1)])
    for name in ("extract_text_lines", "extract_glyph_lines", "extract_small_marks", "extract_region_lines",
                 "extract_contents_lines", "extract_page_inventory"):  # fmt: skip
        monkeypatch.setattr(ro, name, lambda *a, **k: {})
    monkeypatch.setattr(ro, "extract_letter_sizes", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(ro, "extract_item_texts", lambda *a, **k: {"#/texts/1": ["Formel a𝟆b \udc41"]})
    written = ro.write_evidence(tmp_path / "missing.pdf", path)
    assert written is not None
    evidence = ro.load_evidence(path)
    assert evidence is not None and evidence.item_text["#/texts/1"] == ["Formel a𝟆b �"]


# ---- completeness: provision headings the PDF prints that no element carries -----------------------------------------
def test_a_printed_provision_heading_without_an_element_is_reported_not_invented():
    from odos.normalization.reading_order import PROVISION_LINE, PageInventory
    from odos.parsing.unsupported import report_unextracted_provisions

    model = SimpleNamespace(warnings=[], elements=[SimpleNamespace(type=T.PARAGRAPH, region="body", number=n) for n in ("1", "3")])
    inventory = {1: PageInventory(chars=500, images=0, provision_lines=["§ 1 Anwendungsbereich", "§ 2 Begriffe", "Art. 4 Title"]),
                 2: PageInventory(chars=500, images=0, provision_lines=["§ 2", "§ 3 Lagerräume"])}
    lost = report_unextracted_provisions(model, SimpleNamespace(page_inventory=inventory))
    assert lost == ["§ 2"]  # articles are not this act's provisions
    (w,) = [w for w in model.warnings if w.code == "PROVISION_NOT_EXTRACTED"]
    assert "page 1" in w.message and w.category == "extraction_uncertainty"
    assert len(model.elements) == 2  # nothing inserted
    # citations that wrap to the start of a line are no heading lines
    assert [ln for ln in ["§ 5 Abs. 2 gilt entsprechend.", "§ 2 VollzBekLBO).", "§ 4 der Verordnung", "§ 142 BauGB, in einem", "§ 28 Absatz 3 Satz 2, § 29 Absatz 4", "§ 64 Satz 1 nicht zu prüfen", "§ 12a",
                          "§ 7 Brandwände", "Art. 6 Abstandsflächen"] if PROVISION_LINE.match(ln)] == \
        ["§ 12a", "§ 7 Brandwände", "Art. 6 Abstandsflächen"]


# ---- list nesting the Legal JSON can hold ----------------------------------------------------------------------------
def li(text: str, marker: str) -> dict:
    return item("list_item", f"{marker} {text}", 1, marker=marker, enumerated=True)


def test_dash_items_continuing_a_letter_stay_under_it_and_the_next_letter_follows(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Verfahrensfreie Vorhaben", 1),
        item("text", "Verfahrensfrei sind", 1),
        li("Masten, Antennen und ähnliche Anlagen", "1."),
        li("Masten und Unterstützungen für", "a)"),
        item("list_item", "– Fernsprechleitungen,", 1),
        item("list_item", "– Sirenen,", 1),
        li("Flutlichtmasten bis zu 10 m,", "b)"),
    ])
    by = model.by_id()
    assert [e.original_text for e in model.children("doc/par-1/nr-1/lit-a")] == ["– Fernsprechleitungen,", "– Sirenen,"]
    assert by["doc/par-1/nr-1/lit-b"].parent_id == "doc/par-1/nr-1"


def test_quoted_passages_after_a_letter_ending_with_a_colon_stay_under_it(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Änderung", 1),
        item("text", "Die Verordnung wird wie folgt geändert:", 1),
        li("Die Inhaltsübersicht wird wie folgt geändert:", "1."),
        li("Die Angabe zu § 9 wird wie folgt gefasst:", "a)"),
        item("list_item", "„§ 9 (weggefallen)“.", 1),
        li("Die Angabe zu § 16 wird gestrichen.", "b)"),
    ])
    assert [e.original_text for e in model.children("doc/par-1/nr-1/lit-a")] == ["„§ 9 (weggefallen)“."]
    assert model.by_id()["doc/par-1/nr-1/lit-b"].parent_id == "doc/par-1/nr-1"


def test_list_units_no_unit_can_hold_are_kept_as_flagged_list_text(tmp_path):
    model = parse(tmp_path, [
        *HEAD,
        item("text", "Bekanntmachung der Neufassung der Verordnung", 1),
        li("den am 1. Juni 2004 in Kraft getretenen Artikel 1,", "1."),
        item("section_header", "§ 1 Prüfungen", 1),
        item("text", "Die Behörde prüft bei Werbeanlagen, ausgenommen Sonderbauten,", 1),
        li("die Zulässigkeit,", "a)"),
    ])
    assert not model.of_type(T.NUMMER) and not model.of_type(T.BUCHSTABE)
    kept = [e for e in model.of_type(T.UNMARKED_LIST_ITEM)]
    assert [(e.parent_id, e.original_text) for e in kept] == [
        ("doc", "1. den am 1. Juni 2004 in Kraft getretenen Artikel 1,"), ("doc/par-1", "a) die Zulässigkeit,")]
    assert all(e.uncertain for e in kept)
    assert len([w for w in model.warnings if w.code == "LIST_ITEM_KEPT_AS_TEXT"]) == 2


def test_list_text_kept_for_lack_of_a_unit_reaches_legal_json_and_the_llm_input_unchanged(tmp_path):
    from odos.llm.bedrock import BedrockConfig
    from odos.llm.chunking.chunk_planner import plan_chunks
    from odos.llm.extraction.request_context import prepare_chunk

    model = parse(tmp_path, [
        *HEAD,
        item("section_header", "§ 1 Prüfungen", 1),
        item("text", "Die Behörde prüft bei Werbeanlagen, ausgenommen Sonderbauten,", 1),
        li("die Zulässigkeit,", "a)"),
        li("die Einhaltung der Vorschriften.", "b)"),
    ])
    built = build_legal_json_artifacts(model, tmp_path / "docling_raw.json", tmp_path)
    assert built["report"]["valid"]
    legal = json.loads((tmp_path / "document.json").read_text("utf-8"))
    chunk = next(c for c in plan_chunks(legal)[1] if c.id.endswith("par-1"))
    request, _ = prepare_chunk(legal, chunk, BedrockConfig())
    sent = json.loads(request.user.split("\n", 1)[1])["target"]["structure"]

    def items(nodes):
        return [n for node in nodes for n in [node, *items(node.get("children", []))] if n.get("type") == "item"]

    assert [n["text"] for n in items(sent)] == ["a) die Zulässigkeit,", "b) die Einhaltung der Vorschriften."]
    assert [n["text"] for n in items(legal["structure"])] == [n["text"] for n in items(sent)]


def test_a_printed_provision_without_an_element_is_in_the_job_results(tmp_path):
    """The completeness warning leaves the pipeline the way every parser warning does: in the summary count, in
    document_model.json (served by the API) and in the validation report."""
    from odos.artifact_names import DOCUMENT_MODEL
    from odos.normalization.reading_order import PageInventory
    from odos.parsing.profiles import get
    from odos.pipeline import Outcome, _run_structured

    path = build(tmp_path / "docling_raw.json", 1, [
        *HEAD,
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "(1) Diese Verordnung gilt für Lagerräume.", 1),
        item("section_header", "§ 3 Kennzeichnung", 1),
        item("text", "(1) Lagerräume sind zu kennzeichnen.", 1),
    ])
    inventory = {1: PageInventory(chars=400, images=0, provision_lines=["§ 1 Anwendungsbereich", "§ 2 Begriffe", "§ 3 Kennzeichnung"])}
    ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           extractor="synthetic", pages={}, page_inventory=inventory)  # fmt: skip
    (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")

    result = _run_structured([get("german_law")], tmp_path, {}, lambda stage: None)

    assert result.outcome == Outcome.COMPLETED and result.summary["parser_warnings"] >= 1
    stored = json.loads((tmp_path / DOCUMENT_MODEL).read_text("utf-8"))["warnings"]
    (warning,) = [w for w in stored if w["code"] == "PROVISION_NOT_EXTRACTED"]
    assert warning["category"] == "extraction_uncertainty" and "§ 2" in warning["message"]
    report = json.loads((tmp_path / "validation_report.json").read_text("utf-8"))
    assert report["warning_counts"]["PROVISION_NOT_EXTRACTED"] == 1
