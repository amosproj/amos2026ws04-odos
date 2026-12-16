"""A numbered sentence printed below a list, which Docling delivers as one more item of that list.

German statutes number the sentences of an Absatz with superscripts. Docling flattens the superscript at the start of a
line to a leading digit, and when that line follows a numbered list it stays in the list's group: a list item without a
marker ("2 Satz 1 gilt nicht für …" below "2. … ."). The line is the next sentence of the Absatz (text of the Absatz in
Legal JSON), not an item of the list. A list item without a marker that is no such sentence stays an item. All texts
below are invented; only the layout is taken from real statutes.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from docling_synthetic import BOXES, build, item

from odos.artifact_names import READING_ORDER_EVIDENCE
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.legal_json.exporter import to_legal_json
from odos.normalization.reading_order import SmallMark, TextLayerEvidence
from odos.parsing import parse_document

HEAD = [item("section_header", "Verordnung über das Lagern von Gießkannen", 1)]
PARAGRAPH = item("section_header", "§ 4 Räumung von Regalen", 1)
SATZ_FLAG = "satz_labelled_list_item_by_docling_confirmed"
UNMARKED_WARNING = "LIST_ITEM_WITHOUT_RECOGNIZED_MARKER"


def absatz(text: str, number: int = 1, page: int = 1) -> dict:
    return item("list_item", f"({number}) {text}", page, marker=f"({number})", enumerated=True)


def li(text: str, marker: str, page: int = 1) -> dict:
    return item("list_item", f"{marker} {text}", page, marker=marker, enumerated=True)


def unmarked(text: str, page: int = 1, where: str = "middle") -> dict:
    """A list item as Docling delivers the line after a list: in the list's group, not enumerated, without a marker."""
    return item("list_item", text, page, where, marker="", enumerated=False)


def laid_out(items: list[dict]) -> list[dict]:
    """Every item on a line of its own, top down, as Docling's boxes do not overlap; an item placed at the foot or the
    head of its page keeps its place."""
    out: list[dict] = []
    rows: dict[int, int] = {}  # page -> lines laid out on it so far
    for it in items:
        if (it["t"], it["b"]) == BOXES["middle"]:
            row = rows[it["page"]] = rows.get(it["page"], 0) + 1
            it = {**it, "t": 760.0 - 30 * row, "b": 740.0 - 30 * row}
        out.append(it)
    return out


def parse(tmp_path, items: list[dict]):
    """Three pages, so that the page numbers are found as running furniture."""
    return parse_document(build(tmp_path / "docling_raw.json", 3, laid_out([*HEAD, *items])), "german_law")


def legal_nodes(model, parent_id: str) -> list[tuple[str, str]]:
    """(public type, last id segment) of the Legal JSON children of `parent_id`."""
    found: dict[str, list] = {}

    def walk(node):
        found[node.id] = node.children
        for child in node.children:
            walk(child)

    for node in to_legal_json(model).structure:
        walk(node)
    return [(n.type, n.id.rsplit("/", 1)[1]) for n in found[parent_id]]


def warnings(model, code: str) -> list:
    return [w for w in model.warnings if w.code == code]


# ---- the sentence after the list -----------------------------------------------------------------------------------------
def test_a_numbered_sentence_below_a_list_is_text_of_the_absatz_not_an_item(tmp_path):
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz("1 Die Lagerleitung kann die Räumung eines Regals verlangen, wenn"),
        li("die Kannen undicht sind oder", "1."),
        li("das Regal überladen ist.", "2."),
        unmarked("2 Satz 1 gilt nicht für Regale im Außenlager."),
        absatz("Die Räumung ist im Lagerbuch zu vermerken.", 2),
    ])
    sentence = model.by_id()["doc/par-4/abs-1/txt-1"]
    assert (sentence.type, sentence.parent_id) == (T.TEXT, "doc/par-4/abs-1")
    assert sentence.original_text == sentence.content_text == "2 Satz 1 gilt nicht für Regale im Außenlager."
    assert sentence.docling_label == "list_item"  # provenance stays truthful
    assert SATZ_FLAG in sentence.hygiene_flags and not sentence.uncertain
    assert legal_nodes(model, "doc/par-4/abs-1") == [("number", "nr-1"), ("number", "nr-2"), ("text", "txt-1")]
    assert not model.of_type(T.UNMARKED_LIST_ITEM) and not warnings(model, UNMARKED_WARNING)
    assert model.by_id()["doc/par-4/abs-2"].parent_id == "doc/par-4"  # the next Absatz follows as before


def test_the_sentence_number_continues_the_sentences_the_absatz_holds_before_its_list(tmp_path):
    """Satz 3 after a list that Satz 2 introduces, below a list with letters."""
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz("1 Die Lagerleitung soll Ausnahmen von der Räumung zulassen. 2 Dies gilt für"),
        li("Regale, die", "1."),
        li("leer stehen oder", "a)"),
        li("gesperrt sind,", "b)"),
        li("Regale im Schaulager.", "2."),
        unmarked("3 § 9 Abs. 1 Satz 2 bleibt unberührt; [die Hausordnung gilt entsprechend]."),
    ])
    sentence = model.by_id()["doc/par-4/abs-1/txt-1"]
    assert (sentence.type, sentence.parent_id) == (T.TEXT, "doc/par-4/abs-1")
    assert [e.id.rsplit("/", 1)[1] for e in model.children("doc/par-4/abs-1/nr-1")] == ["lit-a", "lit-b"]
    assert legal_nodes(model, "doc/par-4/abs-1") == [("number", "nr-1"), ("number", "nr-2"), ("text", "txt-1")]


def test_a_list_that_the_sentence_introduces_follows_it_under_the_absatz(tmp_path):
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz("1 In das Lagerbuch wird eingetragen, wer"),
        li("eine Unterweisung erhalten hat und", "1."),
        li("ein Regal betreut.", "2."),
        unmarked("2 Satz 1 gilt auch für Personen, die nachweisen, dass sie"),
        li("eine Kanne geführt haben oder", "1."),
        li("ein Lager geleitet haben.", "2."),
    ])
    children = model.children("doc/par-4/abs-1")
    assert [(e.type, e.id.rsplit("/", 1)[1]) for e in children] == [
        (T.NUMMER, "nr-1"), (T.NUMMER, "nr-2"), (T.TEXT, "txt-1"), (T.NUMMER, "run2-nr-1"), (T.NUMMER, "run2-nr-2")]
    assert not model.of_type(T.UNMARKED_LIST_ITEM)


def test_the_sentence_of_a_paragraph_without_absaetze_is_text_of_the_paragraph(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "§ 5 Kennzeichnung", 1),
        item("text", "1 Kannen sind zu kennzeichnen, wenn sie", 1),
        li("mehr als zehn Liter fassen oder", "1."),
        li("im Außenlager stehen.", "2."),
        unmarked("2 Die Kennzeichnung ist dauerhaft anzubringen."),
    ])
    sentence = model.by_id()["doc/par-5/txt-2"]
    assert (sentence.type, sentence.parent_id) == (T.TEXT, "doc/par-5") and SATZ_FLAG in sentence.hygiene_flags
    assert legal_nodes(model, "doc/par-5") == [("text", "txt-1"), ("number", "nr-1"), ("number", "nr-2"), ("text", "txt-2")]


def test_the_sentence_cut_by_a_page_break_is_one_text_over_both_pages(tmp_path):
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz("1 Die Lagerleitung kann die Räumung eines Regals verlangen, wenn"),
        li("die Kannen undicht sind oder", "1."),
        li("das Regal überladen ist.", "2."),
        unmarked("2 Satz 1 gilt nicht, wenn die Lagerleitung vor Ablauf der", 1, "bottom"),
        item("text", "Frist schriftlich auf die Räumung verzichtet hat.", 2, "top"),
    ])
    sentence = model.by_id()["doc/par-4/abs-1/txt-1"]
    assert (sentence.type, sentence.pages) == (T.TEXT, [1, 2])
    assert sentence.content_text == ("2 Satz 1 gilt nicht, wenn die Lagerleitung vor Ablauf der "
                                     "Frist schriftlich auf die Räumung verzichtet hat.")
    assert [e.id.rsplit("/", 1)[1] for e in model.children("doc/par-4/abs-1")] == ["nr-1", "nr-2", "txt-1"]


def test_legal_json_numbers_the_sentence_as_printed_and_keeps_its_text_and_ranges(tmp_path):
    """With the PDF's superscript Satz numbers as evidence: Satz 1 runs over the Absatz and its list, Satz 2 is the text."""
    def satz_number(number: str, line: dict, word: str) -> SmallMark:
        """The raised small digit the PDF prints in `line`, glued to the first word of its sentence."""
        return SmallMark(text=number, left=80.0, right=84.0, bottom=line["b"] + 10, top=line["b"] + 16, prev=" ", next=word,
                         prev_glyph=")", next_glyph=word, gap_before=4.0, gap_after=0.4)

    items = laid_out([
        *HEAD,
        PARAGRAPH,
        absatz("1 Die Lagerleitung kann die Räumung eines Regals verlangen, wenn"),
        li("die Kannen undicht sind oder", "1."),
        li("das Regal überladen ist.", "2."),
        unmarked("2 Satz 1 gilt nicht für Regale im Außenlager."),
    ])
    path = build(tmp_path / "docling_raw.json", 3, items)
    marks = [satz_number("1", items[2], "D"), satz_number("2", items[5], "S")]
    evidence = TextLayerEvidence(pdf_sha256="0" * 64, docling_json_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                 extractor="synthetic", pages={}, small_marks={1: marks})
    (tmp_path / READING_ORDER_EVIDENCE).write_text(evidence.model_dump_json(), encoding="utf-8")

    built = build_legal_json_artifacts(parse_document(path, "german_law"), path, tmp_path)

    assert built["report"]["valid"] and built["report"]["text_preservation"]["identical_to_model"]
    legal = json.loads((tmp_path / "document.json").read_text("utf-8"))
    unit = "doc/par-4/abs-1"
    (section,) = [n for n in legal["structure"] if n["id"] == "doc/par-4"]
    (subsection,) = section["children"]
    assert [(n["type"], n["id"]) for n in subsection["children"]] == [
        ("number", f"{unit}/nr-1"), ("number", f"{unit}/nr-2"), ("text", f"{unit}/txt-1")]
    assert subsection["children"][2]["text"] == "2 Satz 1 gilt nicht für Regale im Außenlager."
    sentences = {s["number"]: s for s in legal["sentences"] if s["unitId"] == unit}
    assert [[r["elementId"] for r in sentences[n]["ranges"]] for n in ("1", "2")] == [
        [unit, f"{unit}/nr-1", f"{unit}/nr-2"], [f"{unit}/txt-1"]]
    (whole,) = sentences["2"]["ranges"]
    assert (whole["start"], whole["end"]) == (0, len("2 Satz 1 gilt nicht für Regale im Außenlager."))
    assert sentences["2"]["marker"] == {"elementId": f"{unit}/txt-1", "start": 0, "end": 1}


# ---- list items without a marker that are no such sentence stay items ------------------------------------------------------
@pytest.mark.parametrize(("opening", "last_item", "line"), [
    # the list is not complete: the item before the line ends no sentence
    ("1 In einem Regal dürfen höchstens stehen", "fünf Kannen aus Zink,", "2 Kannen aus Kupfer."),
    ("1 In einem Regal dürfen höchstens stehen", "fünf Kannen aus Zink oder", "2 Kannen aus Kupfer."),
    # the number does not continue the sentences of the Absatz: Satz 2 is already there, or no Satz is numbered at all
    ("1 Die Lagerleitung prüft die Regale. 2 Sie führt darüber Buch, wenn", "ein Regal gesperrt ist.", "2 Kannen dürfen nebeneinander stehen."),
    ("1 Die Lagerleitung prüft die Regale, wenn", "ein Regal gesperrt ist.", "4 Kannen dürfen nebeneinander stehen."),
    ("Zulässig sind", "Kannen aus Zink.", "2 Kannen aus Kupfer dürfen daneben stehen."),
    # no number at the start of a sentence
    ("1 Zulässig sind", "Kannen aus Zink.", "2 nach Maßgabe der Hausordnung zugelassene Kannen."),
    ("1 Zulässig sind", "Kannen aus Zink.", "Kannen aus Ton."),
])  # fmt: skip
def test_a_list_item_without_a_marker_that_is_no_numbered_sentence_stays_an_item(tmp_path, opening, last_item, line):
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz(opening),
        li("Kannen aus Blech,", "1."),
        li(last_item, "2."),
        unmarked(line),
    ])
    (kept,) = model.of_type(T.UNMARKED_LIST_ITEM)
    assert kept.original_text == line and SATZ_FLAG not in kept.hygiene_flags
    assert [w.source_ref for w in warnings(model, UNMARKED_WARNING)] == kept.source_refs
    assert ("item", kept.id.rsplit("/", 1)[1]) in legal_nodes(model, kept.parent_id)
    assert [e.number for e in model.of_type(T.NUMMER)] == ["1", "2"]


def test_numbered_items_before_a_closing_clause_stay_numbers_and_the_clause_stays_text(tmp_path):
    """The list is closed by text that completes its sentence and holds the next one; nothing here is a list item without
    a marker, and nothing changes."""
    model = parse(tmp_path, [
        PARAGRAPH,
        absatz("1 Kannen dürfen nur ausgegeben werden, wenn für sie"),
        li("eine allgemeine Freigabe der Lagerleitung oder", "1."),
        li("eine Freigabe im Einzelfall durch die Werkstatt", "2."),
        item("text", "erteilt worden ist. 2 § 7 gilt entsprechend.", 1),
    ])
    assert legal_nodes(model, "doc/par-4/abs-1") == [("number", "nr-1"), ("number", "nr-2"), ("text", "txt-1")]
    clause = model.by_id()["doc/par-4/abs-1/txt-1"]
    assert clause.docling_label == "text" and SATZ_FLAG not in clause.hygiene_flags
