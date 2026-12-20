"""Patterns the German parser used to flag for review although the document's own evidence settles them, and the
look-alikes that stay flagged because nothing settles them.

* a contents title with a footnote mark ("Inhaltsübersicht 1") is still the contents title;
* a line that starts with a cited provision ("§ 12 Absatz 3 gilt entsprechend.") is no heading;
* a bullet item ("– …") whose list is evident (introduced, or one more item of the same bullet) is no unmarked item;
* a list item without a marker that closes the enumeration ("… zulässig, wenn …") is placed by that evidence;
* text after a list that starts at the left edge of its Absatz, below an indented item, belongs to the Absatz;
* the PDF's columns place text after a hanging list (number at the Absatz margin, its text indented): at an item's text
  column it is more of that item, at the number column it is the Absatz's text again (when the items hang);
* one text block that Docling split on a page is one element again when the second piece starts in lowercase right
  under the first, nearer than the document's own spacing between two Absätze;
* an annex heading labelled as text ("Anlage 1" above "(zu § 3)") opens the annex;
* text cut at the foot of a column of a two-column page continues at the head of the next column;
* a contents list printed without a title is known by the provision headings of the body it repeats.

All texts are invented; only the layouts are taken from real acts.
"""

from __future__ import annotations

import hashlib

import pytest

from docling_synthetic import build, item

from odos.artifact_names import READING_ORDER_EVIDENCE
from odos.document_model import ElementType as T
from odos.normalization.reading_order import LineStart, TextLayerEvidence
from odos.parsing import parse_document

HEAD = item("section_header", "Verordnung über das Lagern von Gießkannen", 1)


def at(it: dict, top: float, height: float = 18.0) -> dict:
    """The item `it` with its box at `top` points from the page bottom (its left edge as it is)."""
    return {**it, "t": top, "b": top - height}


def stacked(items: list[dict], top: float = 780.0, gap: float = 20.0) -> list[dict]:
    """Items one below the other on their page, `gap` points apart (unless placed already with `at`)."""
    out, y = [], {}
    for it in items:
        if it.get("placed"):
            out.append({k: v for k, v in it.items() if k != "placed"})
            y[it["page"]] = it["b"] - gap
            continue
        t = y.get(it["page"], top)
        out.append(at(it, t))
        y[it["page"]] = t - 18.0 - gap
    return out


def parse(tmp_path, items: list[dict]):
    return parse_document(build(tmp_path / "docling_raw.json", 3, stacked([HEAD, *items])), "german_law")


def absatz(n: int, text: str, page: int = 1) -> dict:
    return item("list_item", f"({n}) {text}", page, marker=f"({n})", enumerated=True)


def nummer(n: int, text: str, page: int = 1, left: float = 57.0) -> dict:
    return {**item("list_item", f"{n}. {text}", page, marker=f"{n}.", enumerated=True), "l": left}


def reasons(model) -> list[str]:
    return [r for e in model.elements for r in e.uncertainty_reasons]


# ---- contents title with a footnote mark ---------------------------------------------------------------------------------
def test_a_contents_title_with_a_footnote_mark_still_opens_the_contents(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "Inhaltsübersicht 1", 1),
        item("list_item", "§ 1 Anwendungsbereich", 1, marker="", enumerated=False),
        item("list_item", "§ 2 Begriffe", 1, marker="", enumerated=False),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lager von Gießkannen.", 1),
        item("section_header", "§ 2 Begriffe", 1),
        item("text", "Gießkannen sind Gefäße zum Gießen.", 1),
    ])
    assert len(model.toc_entries) == 2
    assert "list_item_without_recognized_marker" not in reasons(model) and "text_outside_paragraph" not in reasons(model)
    assert [e.number for e in model.of_type(T.PARAGRAPH)] == ["1", "2"]


def _untitled_contents(entries: int) -> list[dict]:
    titles = ["Anwendungsbereich", "Begriffe", "Lagerung", "Prüfungen"][:entries]
    contents = [item("list_item", f"§ {n} {t}", 1, marker="", enumerated=False) for n, t in enumerate(titles, 1)]
    body = [x for n, t in enumerate(titles, 1)
            for x in (item("section_header", f"§ {n} {t}", 1), item("text", f"Die Vorschrift {n} gilt für Gießkannen.", 1))]
    return [*contents, *body]


def test_a_contents_list_without_a_title_is_known_by_the_body_headings_it_repeats(tmp_path):
    model = parse(tmp_path, _untitled_contents(4))
    (toc,) = model.of_type(T.TOC)
    assert "contents_list_without_title_confirmed_by_body_headings" in toc.hygiene_flags
    assert len(model.toc_entries) == 4 and [e.number for e in model.of_type(T.PARAGRAPH)] == ["1", "2", "3", "4"]
    assert "list_item_without_recognized_marker" not in reasons(model) and "text_outside_paragraph" not in reasons(model)


def test_two_lines_that_repeat_body_headings_are_no_contents_list(tmp_path):
    model = parse(tmp_path, _untitled_contents(2))
    assert not model.of_type(T.TOC) and "list_item_without_recognized_marker" in reasons(model)


# ---- a provision cited at the start of a line ----------------------------------------------------------------------------
def test_a_line_that_starts_with_a_cited_provision_is_no_heading(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Lagerräume", 1),
        absatz(1, "Lagerräume müssen belüftet sein."),
        item("text", "§ 3 Absatz 2 gilt entsprechend.", 1),
        item("text", "§ 4 geändert durch Verordnung vom 1. Mai 2090.", 1),
    ])
    assert "heading_pattern_in_text_label_not_promoted" not in reasons(model)
    cited = [e for e in model.elements if "provision_citation_at_line_start" in e.hygiene_flags]
    assert [e.original_text for e in cited] == ["§ 3 Absatz 2 gilt entsprechend.", "§ 4 geändert durch Verordnung vom 1. Mai 2090."]


# ---- bullet items --------------------------------------------------------------------------------------------------------
def test_bullet_items_of_an_introduced_list_are_not_flagged(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Lagerräume", 1),
        absatz(1, "Lagerräume müssen insbesondere"),
        item("list_item", "– belüftet,", 1, marker="-", enumerated=False),
        item("list_item", "– beleuchtet und", 1, marker="-", enumerated=False),
        item("list_item", "– trocken sein.", 1, marker="-", enumerated=False),
    ])
    items = model.of_type(T.UNMARKED_LIST_ITEM)
    assert len(items) == 3 and not any(e.uncertain for e in items)
    assert items[0].hygiene_flags[-1] == "bullet_item_after_list_introduction_confirmed"
    assert all("bullet_item_continues_bullet_list_confirmed" in e.hygiene_flags for e in items[1:])


def test_a_bullet_item_right_under_a_heading_stays_flagged(tmp_path):
    """A heading's title introduces no list: where such an item belongs is not settled."""
    model = parse(tmp_path, [
        item("section_header", "§ 1 Lagerräume", 1),
        item("list_item", "• belüftete Räume", 1, marker="·", enumerated=False),
    ])
    (kept,) = model.of_type(T.UNMARKED_LIST_ITEM)
    assert "list_item_without_recognized_marker" in kept.uncertainty_reasons


def test_bullets_of_a_symbol_font_count_as_bullets(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Lagerräume", 1),
        absatz(1, "Zu prüfen sind:"),
        item("list_item", " die Belüftung,", 1, marker="", enumerated=False),
        item("list_item", " die Beleuchtung.", 1, marker="", enumerated=False),
    ])
    assert not any(e.uncertain for e in model.of_type(T.UNMARKED_LIST_ITEM))


# ---- an unmarked list item that closes the enumeration ------------------------------------------------------------------
def test_an_unmarked_list_item_that_closes_the_enumeration_is_not_flagged(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Bedachungen", 1),
        absatz(1, "Abweichend von Satz 1 sind"),
        nummer(1, "Glasdächer,"),
        nummer(2, "begrünte Bedachungen"),
        item("list_item", "zulässig, wenn keine Bedenken wegen des Brandschutzes bestehen.", 1, marker="", enumerated=False),
    ])
    (closing,) = model.of_type(T.UNMARKED_LIST_ITEM)
    assert not closing.uncertain and "enumeration_closing_clause_confirmed" in closing.hygiene_flags
    assert closing.parent_id.endswith("abs-1")
    assert not [w for w in model.warnings if w.code == "LIST_ITEM_WITHOUT_RECOGNIZED_MARKER"]


# ---- text after a list ---------------------------------------------------------------------------------------------------
def test_text_after_a_list_at_the_absatz_margin_below_indented_items_belongs_to_the_absatz(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Unterlagen", 1),
        absatz(1, "Dem Antrag sind beizufügen:"),
        nummer(1, "ein Lageplan,", left=75.0),
        nummer(2, "eine Baubeschreibung.", left=75.0),
        item("text", "Weitere Unterlagen kann die Behörde verlangen.", 1),
    ])
    (text,) = model.of_type(T.TEXT)
    assert not text.uncertain and "text_after_list_at_unit_margin_confirmed" in text.hygiene_flags
    assert text.parent_id.endswith("abs-1")


def test_text_after_a_list_without_indentation_evidence_stays_flagged(tmp_path):
    """Items printed at the Absatz margin: the sentence may as well continue the last item."""
    model = parse(tmp_path, [
        item("section_header", "§ 1 Unterlagen", 1),
        absatz(1, "Dem Antrag sind beizufügen:"),
        nummer(1, "ein Lageplan,"),
        nummer(2, "eine Baubeschreibung."),
        item("text", "Weitere Unterlagen kann die Behörde verlangen.", 1),
    ])
    (text,) = model.of_type(T.TEXT)
    assert "text_after_list_attached_to_enclosing_container" in text.uncertainty_reasons


# ---- text after a hanging list, placed by the PDF's columns --------------------------------------------------------------
MARGIN, TEXT_COLUMN, LINE = 57.0, 98.0, 13.0


def lined(it: dict, top: float, *lines: tuple[float, float | None]) -> tuple[dict, list[LineStart]]:
    """`it` printed as `lines` (left edge, text column after its marker or None) from `top` down: its box and lines."""
    marker = it.get("marker") if it.get("enumerated") else None
    starts = [LineStart(top=top - k * LINE, bottom=top - k * LINE - 11.0, left=left, right=530.0,
                        marker=marker if body is not None else None, body_left=body)
              for k, (left, body) in enumerate(lines)]  # fmt: skip
    box = {**it, "t": top + 0.5, "b": top - (len(lines) - 1) * LINE - 11.5, "l": min(left for left, _ in lines)}
    return box, starts


def parse_lined(tmp_path, blocks: list[tuple[dict, list[LineStart]]]):
    """Parse the blocks with the PDF text-layer evidence of their lines (as `reading_order.write_evidence` records it)."""
    path = build(tmp_path / "docling_raw.json", 1, [box for box, _ in blocks])
    ev = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           extractor="synthetic", pages={}, line_starts={1: [ln for _, lines in blocks for ln in lines]})  # fmt: skip
    (tmp_path / READING_ORDER_EVIDENCE).write_text(ev.model_dump_json(), encoding="utf-8")
    return parse_document(path, "german_law")


def _hanging_list(tail: tuple[dict, float], hanging: bool = True) -> list[tuple[dict, list[LineStart]]]:
    """§ 1 (1) with three two-line items and a one-line last item; the items continue at their text column (hanging)
    or at the number (block). `tail`: the text after the list and the left edge of its line."""
    cont = TEXT_COLUMN if hanging else MARGIN
    text, left = tail
    return [
        lined(HEAD, 790.0, (200.0, None)),
        lined(item("section_header", "§ 1 Anhörung", 1), 760.0, (270.0, None)),
        lined(absatz(1, "Die Behörde hört die Stellen an, deren"), 740.0, (MARGIN, TEXT_COLUMN)),
        lined(nummer(1, "Zustimmung zu dem Antrag durch eine Vorschrift vorgeschrieben ist,"), 715.0, (MARGIN, TEXT_COLUMN), (cont, None)),
        lined(nummer(2, "Stellungnahme für die Prüfung des Antrags erforderlich ist,"), 680.0, (MARGIN, TEXT_COLUMN), (cont, None)),
        lined(nummer(3, "Benehmen nach einer anderen Vorschrift herzustellen ist, oder"), 645.0, (MARGIN, TEXT_COLUMN), (cont, None)),
        lined(nummer(4, "Gießkannen betroffen sind;"), 610.0, (MARGIN, TEXT_COLUMN)),
        lined(item("text", text, 1), 585.0, (left, None)),
    ]


def _tail(model):
    return next(e for e in model.of_type(T.TEXT) if len(e.content_text) > 3)  # not the page number


def test_text_at_the_number_column_after_a_hanging_list_belongs_to_the_absatz(tmp_path):
    """The last item ends with ";": only the columns show that the clause is the Absatz's again, not more of Nr. 4."""
    model = parse_lined(tmp_path, _hanging_list(("die Anhörung entfällt, wenn die Stelle bereits zugestimmt hat.", MARGIN)))
    text = _tail(model)
    assert text.parent_id == "doc/par-1/abs-1"
    assert not text.uncertain and "text_after_list_left_of_hanging_item_text_confirmed" in text.hygiene_flags


def test_text_at_the_text_column_of_the_last_item_belongs_to_that_item(tmp_path):
    model = parse_lined(tmp_path, _hanging_list(("Gießkannen aus Zink sind davon ausgenommen.", TEXT_COLUMN)))
    text = _tail(model)
    assert text.parent_id == "doc/par-1/abs-1/nr-4"
    assert not text.uncertain and "text_at_text_column_of_list_item_confirmed" in text.hygiene_flags


def test_text_at_the_number_column_after_a_block_list_stays_flagged(tmp_path):
    """Items that continue at their number: a line there may as well be more of the last item."""
    model = parse_lined(tmp_path, _hanging_list(("die Anhörung entfällt, wenn die Stelle bereits zugestimmt hat.", MARGIN), hanging=False))
    text = _tail(model)
    assert "text_after_list_attached_to_enclosing_container" in text.uncertainty_reasons


def test_text_between_the_number_and_the_text_column_stays_flagged(tmp_path):
    model = parse_lined(tmp_path, _hanging_list(("die Anhörung entfällt, wenn die Stelle bereits zugestimmt hat.", 75.0)))
    text = _tail(model)
    assert "text_after_list_attached_to_enclosing_container" in text.uncertainty_reasons


@pytest.mark.parametrize("entry", ["eee) Die bisherigen Buchstaben i bis m werden die Buchstaben j bis n.",
                                   "„g) Gießkannen aus Zink.“"])
def test_a_list_entry_or_quoted_text_is_not_placed_by_the_columns(tmp_path, entry):
    """An entry with its own enumerator (here one the profile does not know) or text an amendment inserts: its left
    edge says nothing about leaving the list, so it is not placed by the columns."""
    model = parse_lined(tmp_path, _hanging_list((entry, MARGIN)))
    placed = next(e for e in model.elements if e.original_text == entry)
    assert not {"text_after_list_left_of_hanging_item_text_confirmed", "text_at_text_column_of_list_item_confirmed"} & set(placed.hygiene_flags)


def test_text_the_reading_order_puts_after_a_list_from_higher_up_is_not_placed_by_the_columns(tmp_path):
    """A block at the last item's text column but above it on the page: Docling's order, not the page, put it there."""
    items = _hanging_list(("Gießkannen aus Zink sind davon ausgenommen.", TEXT_COLUMN))
    items[-1] = lined(item("text", "Gießkannen aus Zink sind davon ausgenommen.", 1), 728.0, (TEXT_COLUMN, None))
    model = parse_lined(tmp_path, items)
    tail = _tail(model)
    assert "text_at_text_column_of_list_item_confirmed" not in tail.hygiene_flags and tail.uncertain


# ---- one text block split by Docling on its page -------------------------------------------------------------------------
def _split_block(gap: float, last: str = "Die Regale sind so aufzustellen, dass die", tail_text: str = "kannen nicht umfallen können.") -> list[dict]:
    """Four Absätze 20 pt apart, the last one cut into two items `gap` points apart."""
    head = item("section_header", "§ 1 Regale", 1)
    a = [absatz(1, "Regale sind standsicher aufzustellen."), absatz(2, "Regale sind zu kennzeichnen."),
         absatz(3, "Regale sind jährlich zu prüfen."), absatz(4, last)]
    placed = [at(x, 700.0 - 38.0 * i) for i, x in enumerate(a)]
    tail = at(item("text", tail_text, 1), placed[-1]["b"] - gap)
    return [head, *({**x, "placed": True} for x in placed), {**tail, "placed": True}]


def test_a_block_split_on_its_page_is_one_absatz_again(tmp_path):
    model = parse(tmp_path, _split_block(gap=3.0))
    (last,) = [e for e in model.of_type(T.ABSATZ) if e.number == "4"]
    assert last.original_text.endswith("dass die\nkannen nicht umfallen können.")
    assert "block_split_on_page_merged_confirmed" in last.hygiene_flags
    assert not model.of_type(T.TEXT) and "possible_continuation_of_previous_element" not in reasons(model)


def test_a_capitalised_next_line_joins_a_block_that_breaks_off_in_an_unfinished_phrase(tmp_path):
    """"… auf genehmigtem Messe- und" / "Ausstellungsgelände errichtet werden": the open phrase, not the case, shows it."""
    model = parse(tmp_path, _split_block(3.0, "Die Regale sind auf dem Messe- und", "Ausstellungsgelände zu verankern."))
    (last,) = [e for e in model.of_type(T.ABSATZ) if e.number == "4"]
    assert last.original_text.endswith("Messe- und\nAusstellungsgelände zu verankern.") and not model.of_type(T.TEXT)


def test_a_capitalised_line_below_a_block_without_an_open_phrase_is_not_merged(tmp_path):
    model = parse(tmp_path, _split_block(3.0, "Die Regale sind standsicher aufzustellen", "Kannen sind gesondert zu lagern."))
    (text,) = model.of_type(T.TEXT)
    assert text.original_text.startswith("Kannen")


def test_a_bullet_line_below_a_block_that_ends_open_is_not_merged(tmp_path):
    """"… geschützt durch" / "■ Verankerung am Boden,": the bullet starts an item of its own."""
    model = parse(tmp_path, _split_block(3.0, "Die Regale sind geschützt durch", "■ Verankerung am Boden,"))
    (last,) = [e for e in model.of_type(T.ABSATZ) if e.number == "4"]
    assert last.original_text.endswith("geschützt durch")


@pytest.mark.parametrize("last, tail", [
    ("Die Regale sind zu prüfen auf Standsicherheit,", "Kennzeichnung,"),  # unmarked list items end with a comma
    ("Die Regale sind zu prüfen auf Standsicherheit,", "3."),  # a bare item number
    ("Die Regale sind zu prüfen sowie", "2.Kennzeichnung der Fächer"),  # an item number set without a space
])
def test_a_list_line_below_a_block_is_not_merged(tmp_path, last, tail):
    model = parse(tmp_path, _split_block(3.0, last, tail))
    (absatz4,) = [e for e in model.of_type(T.ABSATZ) if e.number == "4"]
    assert absatz4.original_text.endswith(last)


def test_a_piece_as_far_below_as_a_new_block_is_not_merged(tmp_path):
    model = parse(tmp_path, _split_block(gap=16.0))
    (text,) = model.of_type(T.TEXT)
    assert "possible_continuation_of_previous_element" in text.uncertainty_reasons


def test_a_lettered_item_is_never_merged_into_the_text_above(tmp_path):
    items = _split_block(gap=3.0)
    items[-1] = {**items[-1], "text": "bb) kein Regal umfallen kann."}
    model = parse(tmp_path, items)
    (last,) = [e for e in model.of_type(T.ABSATZ) if e.number == "4"]
    assert last.original_text.endswith("dass die")


# ---- annex headings labelled as text -------------------------------------------------------------------------------------
def test_an_annex_heading_labelled_as_text_opens_the_annex(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Prüfungen", 1),
        absatz(1, "Die Prüfung richtet sich nach Anlage 1."),
        item("text", "Anlage 1", 2),
        item("text", "(zu § 1 Absatz 1)", 2),
        item("text", "Prüfliste", 2),
        item("text", "Die Regale sind auf Standsicherheit zu prüfen.", 2),
    ])
    (annex,) = model.of_type(T.ANLAGE)
    assert annex.title == "(zu § 1 Absatz 1)" and not annex.uncertain
    assert "annex_heading_labelled_text_by_docling_confirmed" in annex.hygiene_flags
    (par,) = model.of_type(T.PARAGRAPH)
    assert not any(c for c in par.children_ids if "Prüfliste" in model.by_id()[c].original_text)


def test_annex_lines_of_a_contents_list_stay_text(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 1 Prüfungen", 1),
        absatz(1, "Die Prüfung richtet sich nach den Anlagen."),
        item("text", "Anlage 1 (zu § 1)", 1),
        item("text", "Anlage 2 (zu § 2)", 1),
        item("section_header", "§ 2 Prüffristen", 1),
        absatz(1, "Die Regale sind jährlich zu prüfen."),
    ])
    assert not model.of_type(T.ANLAGE)


def test_the_last_division_line_of_the_contents_is_no_heading_of_the_body(tmp_path):
    """"Teil 2 Schlussvorschriften" ends the contents list right above "Teil 1": two headings of one level with nothing
    between them, so the upper one is a contents line, not an empty Teil of the body."""
    model = parse(tmp_path, [
        item("section_header", "Inhaltsverzeichnis", 1),
        item("section_header", "Teil 1 Allgemeine Vorschriften", 1),
        item("text", "§ 1 Anwendungsbereich", 1),
        item("section_header", "Teil 2 Schlussvorschriften", 1),
        item("section_header", "Teil 1 Allgemeine Vorschriften", 1),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Diese Verordnung gilt für Lager von Gießkannen.", 1),
        item("section_header", "Teil 2 Schlussvorschriften", 1),
        item("section_header", "§ 2 Inkrafttreten", 1),
        item("text", "Diese Verordnung tritt am Tag nach der Verkündung in Kraft.", 1),
    ])
    assert [(e.number, len(e.children_ids)) for e in model.of_type(T.TEIL)] == [("1", 1), ("2", 1)]
    assert [e.number for e in model.of_type(T.PARAGRAPH)] == ["1", "2"]


# ---- text cut at the foot of a column of a two-column page -----------------------------------------------------------------
def _two_columns(right_top: float) -> list[dict]:
    left = {**absatz(1, "Bauprodukte dürfen nur mit einem allgemeinen bauauf-"), "l": 57.0, "r": 290.0, "t": 120.0, "b": 92.0, "placed": True}
    right = {**item("list_item", "sichtlichen Prüfzeugnis verwendet werden.", 1), "l": 310.0, "r": 543.0,
             "t": right_top, "b": right_top - 26.0, "placed": True}  # fmt: skip
    heading = {**item("section_header", "§ 1 Bauprodukte", 1), "l": 57.0, "r": 290.0, "t": 742.0, "b": 724.0, "placed": True}
    return [heading, left, right]


def test_text_cut_at_the_foot_of_a_column_continues_at_the_head_of_the_next(tmp_path):
    model = parse(tmp_path, _two_columns(745.0))
    (abs1,) = model.of_type(T.ABSATZ)
    assert abs1.content_text.endswith("bauauf- sichtlichen Prüfzeugnis verwendet werden.")
    assert "column_break_continuation_merged_confirmed" in abs1.hygiene_flags and not reasons(model)[1:]


def test_text_in_the_middle_of_the_next_column_is_no_column_continuation(tmp_path):
    model = parse(tmp_path, _two_columns(420.0))
    (abs1,) = model.of_type(T.ABSATZ)
    assert abs1.content_text.endswith("bauauf-") and "column_break_continuation_merged_confirmed" not in abs1.hygiene_flags

