"""Source identity and structure the definition extraction relies on: nested list levels, titled annexes, Greek
symbols a PDF prints in a symbol font, footnote reference marks that are no part of the sentence, and page footnotes
that Docling read as body text.

Every document here is invented. The Docling items mimic what Docling reports for such layouts: a double-letter item
as an unnumbered list item ("aa) …"), a whole EU paragraph with its points and sub-points in one list item, an annex
heading with its title on the same line."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from docling_synthetic import build, item

from odos.document_model import BoundingBox, ElementType as T, FootnoteRef, Provenance
from odos.normalization.docling_reader import SourceItem
from odos.normalization.hygiene import FOOTNOTE_FLAG, HEADING_MOVED_FLAG, recognise_page_footnotes, restore_page_top_headings
from odos.normalization.source_text import Lexicon, restore
from odos.parsing import parse_document
from odos.parsing.footnotes import _mark_span, separate_marks


def parsed(tmp_path, items: list[dict], mode: str, pages: int):
    model = parse_document(build(tmp_path / "docling_raw.json", pages, items), mode)
    return {e.id: e for e in model.elements}


# ── nested list levels ────────────────────────────────────────────────────────────────────────────────────────────────
def test_double_letters_are_items_of_the_letter_they_follow(tmp_path):
    el = parsed(tmp_path, [
        item("section_header", "Verordnung über erfundene Leuchtpunkte", 1),
        item("section_header", "§ 1 Begriffe", 1),
        item("text", "(1) Kritischer Leuchtpunkt ist ein Leuchtpunkt, der", 1),
        item("list_item", "in einem frei zugänglichen Hof liegt und", 1, marker="a)", enumerated=True),
        item("list_item", "mindestens eines der folgenden Merkmale aufweist:", 1, marker="b)", enumerated=True),
        item("list_item", "aa) mehr als zwölf Lampen trägt oder", 1, marker="", enumerated=False),
        item("list_item", "bb) ohne Rückstellung neu startet.", 1, marker="", enumerated=False),
        item("text", "(2) Leuchtpunkte sind nach Anhang A zu prüfen.", 1),
        item("section_header", "Anhang A Prüfung der Leuchtpunkte", 2),
        item("text", "Die Prüfung erfolgt bei Dunkelheit.", 2),
    ], "german_law", 2)
    aa, bb = el["doc/par-1/abs-1/lit-b/lit2-aa"], el["doc/par-1/abs-1/lit-b/lit2-bb"]
    assert (aa.marker, aa.content_text) == ("aa)", "mehr als zwölf Lampen trägt oder")  # the label is the marker, not text
    assert (bb.marker, bb.content_text) == ("bb)", "ohne Rückstellung neu startet.")
    # an annex named by a letter is an annex of its own, with its title
    assert (el["doc/anlage-A"].marker, el["doc/anlage-A"].title) == ("Anhang A", "Prüfung der Leuchtpunkte")
    assert el["doc/anlage-A/txt-1"].content_text == "Die Prüfung erfolgt bei Dunkelheit."


def test_a_paragraph_and_its_lettered_items_merged_into_the_text_after_two_paragraphs_in_one_item_are_restored(tmp_path):
    """Docling may put "(1) … (2) …" into one item and the rest of paragraph 2, paragraph 3 and its lettered items into
    the next. Paragraph 2 is open then, so "(3)" starts a paragraph, and its "a) … b) … aa) … bb) …" are its items."""
    el = parsed(tmp_path, [
        item("section_header", "Verordnung über erfundene Leuchtpunkte", 1),
        item("section_header", "§ 1 Begriffe", 1),
        item("text", "(1) Diese Verordnung gilt für erfundene Leuchtpunkte. (2) Ein fester Leuchtpunkt ist ein Leuchtpunkt, der "
                     "dauerhaft an eine Mauer gebunden ist.", 1),
        item("text", "Als fester Leuchtpunkt gilt auch ein Punkt, der seit achtzehn Monaten unverändert leuchtet. (3) Kritischer "
                     "Leuchtpunkt ist ein Leuchtpunkt, der a) in einem frei zugänglichen Hof liegt und b) mindestens eines der "
                     "folgenden Merkmale aufweist: aa) mehr als zwölf Lampen trägt oder bb) ohne Rückstellung neu startet.", 1),
        item("section_header", "§ 2 Prüfung", 1),
        item("text", "(1) Leuchtpunkte sind jährlich zu prüfen. Eine Prüfung nach Absatz (3) Satz 1 bleibt unberührt.", 1),
        item("text", "Die Prüfung ist a) schriftlich festzuhalten.", 1),
    ], "german_law", 1)
    assert el["doc/par-1/abs-2"].content_text == "Ein fester Leuchtpunkt ist ein Leuchtpunkt, der dauerhaft an eine Mauer gebunden ist."
    assert el["doc/par-1/abs-3"].content_text == "Kritischer Leuchtpunkt ist ein Leuchtpunkt, der"
    assert "segment_boundary_uncertain:item_has_no_leading_paragraph_marker" in el["doc/par-1/abs-3"].uncertainty_reasons
    assert [(el[i].marker, el[i].content_text) for i in ("doc/par-1/abs-3/lit-a", "doc/par-1/abs-3/lit-b")] == [
        ("a)", "in einem frei zugänglichen Hof liegt und"), ("b)", "mindestens eines der folgenden Merkmale aufweist:")]
    assert el["doc/par-1/abs-3/lit-b/lit2-bb"].content_text == "ohne Rückstellung neu startet."
    # a cited "(3)" opens no paragraph, and a lone "a)" in running text starts no list
    assert not any(i.startswith(("doc/par-2/abs-2", "doc/par-2/abs-3", "doc/par-2/abs-1/lit")) for i in el)


def eu_regulation() -> list[dict]:
    return [
        item("text", "DAS EUROPÄISCHE PARLAMENT UND DER RAT DER EUROPÄISCHEN UNION -", 1),
        item("text", "in Erwägung nachstehender Gründe:", 1),
        item("text", "(1) Echokapseln sollen sicher betrieben werden.", 1),
        item("text", "HABEN FOLGENDE VERORDNUNG ERLASSEN:", 1),
        item("section_header", "Artikel 1", 2), item("section_header", "Gesteuerte Kapseln", 2),
        item("list_item", "Gesteuerte Echokapsel ist eine Echokapsel, die a) eine dauerhafte Steuerung besitzt und b) mindestens eine der "
                          "folgenden Bedingungen erfüllt: i) aus der Ferne abgeschaltet werden kann oder ii) in einem frei zugänglichen "
                          "Raum betrieben wird.", 2, marker="(1)", enumerated=True),
        item("section_header", "Artikel 2", 2), item("section_header", "Inkrafttreten", 2),
        item("text", "Diese Verordnung tritt am 1. März 2061 in Kraft.", 2),
        item("text", "Geschehen zu Neustadt am 3. Mai 2060.", 2),
        item("section_header", "ANHANG I Prüfverfahren", 3),
        item("text", "Die Kapsel wird im Ruhezustand geprüft.", 3),
        item("section_header", "ANHANG II Abgedeckte Prüfmuster", 3),
        item("text", "Für die Zwecke dieses Anhangs ist ein abgedecktes Prüfmuster eine Echokapsel ohne Zuleitung.", 3),
    ]


def test_roman_sub_points_merged_into_their_paragraph_become_sub_points_of_their_point(tmp_path):
    el = parsed(tmp_path, eu_regulation(), "eu_legislation", 3)
    assert [(el[k].marker, el[k].content_text) for k in ("doc/art-1/pt-a", "doc/art-1/pt-b")] == [
        ("a)", "eine dauerhafte Steuerung besitzt und"), ("b)", "mindestens eine der folgenden Bedingungen erfüllt:")]
    assert [(el[k].marker, el[k].content_text) for k in ("doc/art-1/pt-b/sub-i", "doc/art-1/pt-b/sub-ii")] == [
        ("i)", "aus der Ferne abgeschaltet werden kann oder"), ("ii)", "in einem frei zugänglichen Raum betrieben wird.")]


def test_an_annex_heading_with_its_title_on_the_same_line_opens_an_annex(tmp_path):
    el = parsed(tmp_path, eu_regulation(), "eu_legislation", 3)
    assert [(el[k].type, el[k].marker, el[k].title) for k in ("doc/annex-1", "doc/annex-2")] == [
        (T.ANNEX, "ANHANG I", "Prüfverfahren"), (T.ANNEX, "ANHANG II", "Abgedeckte Prüfmuster")]
    assert el["doc/annex-2/txt-1"].content_text.startswith("Für die Zwecke dieses Anhangs")  # the annex's text is its child
    assert not any(k.startswith("doc/art-2/") and "Anhang" in (e.content_text or "") for k, e in el.items())


# ── Greek symbols ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_latin_letter_docling_read_from_a_symbol_font_is_restored_from_the_pdf_text_layer():
    lexicon = Lexicon(["Die Leuchtgüte z = H / A wird gemessen."])
    text, repairs, _ = restore("Die Leuchtgüte z = H / A wird gemessen.", ["Die Leuchtgüte ζ = H / A wird gemessen."], "#/texts/0", [1], lexicon,
                               "pdf-text-layer")
    assert text == "Die Leuchtgüte ζ = H / A wird gemessen."
    assert [(r.rule, r.status, r.docling, r.restored) for r in repairs] == [("symbol_font_letter_from_pdf", "verified", "z", "ζ")]


def test_a_latin_letter_the_pdf_prints_as_latin_is_never_turned_into_greek():
    text = "Die Leuchtgüte z = H / A wird gemessen."
    assert restore(text, [text], "#/texts/0", [1], Lexicon([text]), "pdf-text-layer")[:2] == (text, [])
    # a different word in the PDF is no symbol-font reading: nothing is restored on such evidence
    assert restore(text, ["Die Leuchtgüte ζ = H / B wird gemessen."], "#/texts/0", [1], Lexicon([text]), "pdf-text-layer") is None


# ── footnote reference marks ──────────────────────────────────────────────────────────────────────────────────────────
def mark(text: str, before: str, after: str) -> SimpleNamespace:
    return SimpleNamespace(text=text, prev_glyph=before, next_glyph=after)


def test_the_place_of_a_reference_mark_is_settled_by_the_glyphs_printed_around_it():
    assert _mark_span("ausgenommen Lauben 3 einschließlich Lager", mark("3", "n", "e")) == (19, 21)  # one space goes with it
    assert _mark_span("der Behörde 2 , die prüft", mark("2", "e", ",")) == (11, 14)  # no space stays before the comma
    assert _mark_span("gilt für Lauben1 und Lager", mark("1", "n", "u")) == (15, 16)
    assert _mark_span("nach Absatz 3 und Nummer 3 gilt", mark("3", "z", "u")) == (12, 14)  # the "3" after "Nummer" has other neighbours
    assert _mark_span("3 Lauben und 3 Lager", mark("3", "", "L")) is None  # both fit: not settled
    assert _mark_span("gilt für Lauben", mark("1", "n", "u")) is None


def test_proven_marks_leave_the_text_and_keep_their_place_while_headings_and_doubtful_marks_stay():
    text = SimpleNamespace(id="doc/par-1/abs-1", title=None, content_text="ausgenommen Lauben 3 einschließlich Lager 4 .", hygiene_flags=[])
    heading = SimpleNamespace(id="doc/par-1", title="Lauben 5", content_text="Lauben 5", hygiene_flags=[])
    refs = [FootnoteRef(element_id=eid, mark=m, page=1, mark_class="reference_attached", evidence="invented")
            for eid, m in (("doc/par-1/abs-1", "3"), ("doc/par-1/abs-1", "4"), ("doc/par-1", "5"))]
    model = SimpleNamespace(by_id=lambda: {text.id: text, heading.id: heading})
    separate_marks(model, [(refs[0], mark("3", "n", "e")), (refs[1], mark("4", "r", ".")), (refs[2], mark("5", "n", ""))])
    assert text.content_text == "ausgenommen Lauben einschließlich Lager."
    assert [r.offset for r in refs] == [19, 39, None]  # where each mark stood in the text that no longer holds it
    assert text.hygiene_flags == ["footnote_reference_mark_outside_text"]
    assert (heading.content_text, heading.hygiene_flags) == ("Lauben 5", [])


# ── page footnotes Docling read as body text ──────────────────────────────────────────────────────────────────────────
def source_item(ref: str, text: str, page: int, top: float, bottom: float) -> SourceItem:
    box = BoundingBox(l=57.0, t=top, r=538.0, b=bottom, coord_origin="BOTTOMLEFT")
    return SourceItem(ref=ref, label="text", layer="body", orig=text, text=text, provenance=[Provenance(page_no=page, bbox=box)])


def small_mark(text: str, bottom: float, before: str, after: str, *, line: str = "Gemeinden (Ämter") -> SimpleNamespace:
    """A raised small run of the text layer, glued to the glyphs around it."""
    return SimpleNamespace(text=text, bottom=bottom, prev_glyph=before, next_glyph=after, gap_before=0.2, gap_after=0.3, before=line)


def recognised(sizes: dict[str, float], marks: dict[int, list], *, items: list[SourceItem] | None = None) -> dict[str, str]:
    items = items or [source_item("#/texts/0", "Die Aufsicht kann auf Gemeinden (Ämter) übertragen werden.", 1, 700, 600),
                      source_item("#/texts/1", "3 nach Landesrecht", 1, 90, 80)]
    evidence = SimpleNamespace(letter_size={1: 10.0, 2: 10.0}, item_letter_size=sizes, small_marks=marks)
    out = recognise_page_footnotes(items, evidence)
    assert all(it.hygiene_flags == ([FOOTNOTE_FLAG] if it.label == "footnote" else []) for it in out)
    return {it.ref: it.label for it in out}


def test_a_small_marked_text_at_the_foot_of_the_page_whose_mark_is_raised_in_the_text_above_is_a_page_footnote():
    reference = small_mark("3", 640, "r", ")")  # "(Ämter³)"
    assert recognised({"#/texts/0": 10.0, "#/texts/1": 7.0}, {1: [reference]})["#/texts/1"] == "footnote"
    # the mark may stand on the page before the note
    items = [source_item("#/texts/0", "Die Aufsicht kann auf Gemeinden (Ämter) übertragen werden.", 1, 700, 600),
             source_item("#/texts/1", "3 nach Landesrecht", 2, 90, 80)]
    assert recognised({"#/texts/0": 10.0, "#/texts/1": 7.0}, {1: [reference]}, items=items)["#/texts/1"] == "footnote"


def test_without_a_reference_mark_smaller_type_or_a_place_below_all_body_text_the_text_stays_body_text():
    reference, sizes = small_mark("3", 640, "r", ")"), {"#/texts/0": 10.0, "#/texts/1": 7.0}
    assert recognised(sizes, {})["#/texts/1"] == "text"  # no mark at all
    assert recognised(sizes, {1: [small_mark("4", 640, "r", ")")]})["#/texts/1"] == "text"  # another mark
    assert recognised(sizes, {1: [small_mark("3", 640, ".", "D")]})["#/texts/1"] == "text"  # a Satz number before "Die …"
    assert recognised(sizes, {1: [small_mark("3", 640, "m", " ", line="ein Raum von 30 m")]})["#/texts/1"] == "text"  # m³
    assert recognised(sizes, {1: [small_mark("3", 70, "r", ")")]})["#/texts/1"] == "text"  # the mark stands below the note
    assert recognised({**sizes, "#/texts/1": 9.5}, {1: [reference]})["#/texts/1"] == "text"  # not set smaller
    below = source_item("#/texts/2", "Die Behörde entscheidet.", 1, 60, 50)  # body-size text below it
    items = [source_item("#/texts/0", "Die Aufsicht kann auf Gemeinden (Ämter) übertragen werden.", 1, 700, 600),
             source_item("#/texts/1", "3 nach Landesrecht", 1, 90, 80), below]
    assert recognised({**sizes, "#/texts/2": 10.0}, {1: [reference]}, items=items)["#/texts/1"] == "text"


# ── an annex heading Docling emitted after the body of its page ───────────────────────────────────────────────────────
def page_items(heading_top: float) -> list[SourceItem]:
    """An invented page 2 whose annex heading Docling labelled plain text and emitted after the page's body."""
    return [source_item("#/texts/0", "Geschehen zu Musterstadt am 1. April 2061.", 1, 640, 630),
            source_item("#/texts/1", "1. Allgemeine Anforderungen", 2, 710, 703),
            source_item("#/texts/2", "Erfundene Geräte müssen so gebaut sein, dass sie keine Störungen verursachen.", 2, 694, 687),
            source_item("#/texts/3", "ANHANG I", 2, heading_top, heading_top - 7),
            source_item("#/texts/4", "GRUNDLEGENDE ANFORDERUNGEN", 2, heading_top - 29, heading_top - 35)]


def test_an_annex_heading_labelled_text_and_emitted_after_its_page_body_is_moved_before_it():
    items, moves = restore_page_top_headings(page_items(761), {1: (595.0, 842.0), 2: (595.0, 842.0)}, {})
    assert [it.ref for it in items] == ["#/texts/0", "#/texts/3", "#/texts/4", "#/texts/1", "#/texts/2"]
    assert moves == [{"page": 2, "moved": ["#/texts/3", "#/texts/4"], "before": "#/texts/1"}]
    assert [it.hygiene_flags for it in items if it.ref in ("#/texts/3", "#/texts/4")] == [[HEADING_MOVED_FLAG]] * 2


def test_a_marker_line_that_does_not_stand_above_the_page_body_keeps_its_place():
    items, moves = restore_page_top_headings(page_items(600), {1: (595.0, 842.0), 2: (595.0, 842.0)}, {})
    assert [it.ref for it in items] == [f"#/texts/{i}" for i in range(5)] and moves == []
    title_only = [it for it in page_items(761) if it.ref != "#/texts/3"]  # plain text above the body is no heading
    items, moves = restore_page_top_headings(title_only, {1: (595.0, 842.0), 2: (595.0, 842.0)}, {})
    assert [it.ref for it in items] == [it.ref for it in title_only] and moves == []


# ---- line-end hyphens without evidence in the document ---------------------------------------------------------------
@pytest.mark.parametrize(("printed", "canonical", "status"), [
    ("Die Gießkannenau-\ngen sind zu prüfen.", "Die Gießkannenaugen sind zu prüfen.", "verified"),  # noun stem: a word division
    ("Die Überkopf-\nverglasung ist zulässig.", "Die Überkopfverglasung ist zulässig.", "verified"),
    ("Die öffentlich-\nrechtliche Sicherung", "Die öffentlich-rechtliche Sicherung", "unresolved"),  # lowercase stem: undecided
    ("Das CE-\nzeichen fehlt.", "Das CE-zeichen fehlt.", "unresolved"),  # an abbreviation is no noun stem
])
def test_a_line_end_hyphen_after_a_capitalised_noun_stem_is_a_word_division(printed, canonical, status):
    docling = printed.replace("-\n", "")  # Docling drops the line-end hyphen
    text, repairs, _ = restore(docling, [printed], "#/texts/0", [1], Lexicon([printed]), "pdf-text-layer")
    assert text == canonical
    assert [r.status for r in repairs] == [status]
