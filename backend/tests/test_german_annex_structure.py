"""German legislation with an unnumbered annex that carries its own contents list and numbered sections.

The ordinance below is invented (no real act has these provisions): § 1-3, then "Anhang <title> Inhaltsübersicht", a
source note, the annex's contents list (partly text, partly a table), and numbered sections on three levels ("1", "2.1",
"2.1.1") with Absätze, letters, a letter-spaced heading and a heading Docling labelled as text. It checks the structure,
stable IDs, the Legal JSON, the citations of annex sections ("Anhang Nummer 2.1", "Nummer 3.2 Absatz 1 des Anhangs",
"Nummer 2.1.1") and the division of a large annex into extraction parts."""

from __future__ import annotations

import json

import pytest
from docling_synthetic import build, item, table

from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.llm.extraction import request_context as de
from odos.llm.chunking import selection as sampling
from odos.llm.chunking.chunk_planner import Budget, Index, selectable_units
from odos.llm.chunking.scope import _walk
from odos.rule_json.source_text import SCOPE_TITLE
from odos.parsing import parse_document


def items() -> list[dict]:
    return [
        item("section_header", "Verordnung über die Lagerung von Gartengeräten", 1),
        item("section_header", "Inhaltsübersicht", 1),
        item("text", "§ 1 Zweck und Anwendungsbereich", 1),
        item("text", "§ 2 Begriffsbestimmungen", 1),
        item("text", "§ 3 Pflichten des Betreibers", 1),
        item("text", "Anhang Lageranforderungen nach § 3 Absatz 1", 1),
        item("section_header", "§ 1 Zweck und Anwendungsbereich", 2),
        item("text", "(1) Diese Verordnung gilt für Lagerräume für Gartengeräte.", 2),
        item("text", "(2) Für Lagerräume im Freien gilt nur der Anhang Nummer 2.1.", 2),
        item("section_header", "§ 2 Begriffsbestimmungen", 2),
        item("text", "(1) Lagerräume sind Räume, in denen Gartengeräte aufbewahrt werden.", 2),
        item("section_header", "§ 3 Pflichten des Betreibers", 2),
        item("text", "(1) Der Betreiber hat Lagerräume nach dem Anhang einzurichten.", 2),
        item("text", "(2) Ordnungswidrig handelt, wer entgegen Nummer 3.2 Absatz 1 des Anhangs einen Fluchtweg nicht kennzeichnet. "
                     "Anhang II der Richtlinie 2001/99/EG bleibt unberührt.", 2),
        item("section_header", "Anhang Lageranforderungen nach § 3 Absatz 1 Inhaltsübersicht", 3),
        item("text", "(Fundstelle: Amtsblatt der Gartenverwaltung 2031, 17)", 3),
        item("text", "1 Allgemeines", 3),
        item("text", "2 Regale", 3),
        item("text", "2.1 Standsicherheit", 3),
        table([["2.1.1", "Verankerung von Regalen"], ["3", "Beleuchtung und Kennzeichnung"], ["3.1", "Beleuchtung"],
               ["3.2", "Kennzeichnung"]], 3),
        item("section_header", "1 A l l geme i nes", 3),
        item("text", "Lagerräume müssen trocken sein.", 3),
        item("section_header", "2 Re ga l e", 3),
        item("section_header", "2.1 Standsicherheit", 3),
        item("text", "(1) Regale müssen standsicher sein.", 3),
        item("text", "(2) Regale über 2 Meter Höhe müssen", 4),
        item("list_item", "verankert oder", 4, marker="a)", enumerated=True),
        item("list_item", "gegen Kippen gesichert sein.", 4, marker="b)", enumerated=True),
        item("section_header", "2.1.1 Verankerung von Regalen", 4),
        item("text", "2 Meter hohe Regale sind an der Wand zu befestigen.", 4),
        item("text", "3 Beleuchtung und Kennzeichnung", 4),
        item("section_header", "3.1 Beleuchtung", 4),
        item("text", "(1) Lagerräume müssen beleuchtet sein. Die Anforderungen nach Nummer 2.1.1 bleiben unberührt.", 4),
        item("section_header", "3.2 Kennzeichnung", 4),
        item("text", "(1) Fluchtwege sind zu kennzeichnen.", 4),
    ]


@pytest.fixture(scope="module")
def parsed(tmp_path_factory):
    path = tmp_path_factory.mktemp("annex") / "docling_raw.json"
    model = parse_document(build(path, 4, items()), "german_law")
    report = build_legal_json_artifacts(model, path, path.parent)["report"]
    legal = json.loads((path.parent / "document.json").read_text(encoding="utf-8"))
    return model, legal, report, path


def ids(model):
    return {e.id: e for e in model.elements}


def test_the_annex_is_a_top_level_element_after_the_last_paragraph(parsed):
    model, *_ = parsed
    el = ids(model)
    annex = el["doc/anhang"]
    assert annex.type == T.ANLAGE and annex.parent_id == "doc" and annex.number is None
    assert annex.title == "Lageranforderungen nach § 3 Absatz 1"  # the contents-list word is not part of the title
    assert "unnumbered_annex_heading" in annex.hygiene_flags
    assert el["doc/par-3"].children_ids == ["doc/par-3/abs-1", "doc/par-3/abs-2"]  # § 3 ends where the annex begins
    assert not any(e.id.startswith("doc/par-3/") and e.type == T.ANNEX_HEADING for e in model.elements)


def test_numbered_annex_sections_nest_by_their_numbers(parsed):
    model, *_ = parsed
    el = ids(model)
    assert [c for c in el["doc/anhang"].children_ids] == ["doc/anhang/txt-1", "doc/anhang/h-1", "doc/anhang/h-2", "doc/anhang/h-3"]
    assert el["doc/anhang/txt-1"].original_text.startswith("(Fundstelle")
    assert el["doc/anhang/h-2"].children_ids == ["doc/anhang/h-2/h-2.1"]
    s21 = el["doc/anhang/h-2/h-2.1"]
    assert s21.children_ids == ["doc/anhang/h-2/h-2.1/abs-1", "doc/anhang/h-2/h-2.1/abs-2", "doc/anhang/h-2/h-2.1/h-2.1.1"]
    assert el["doc/anhang/h-2/h-2.1/abs-2"].children_ids == ["doc/anhang/h-2/h-2.1/abs-2/lit-a", "doc/anhang/h-2/h-2.1/abs-2/lit-b"]
    assert [el[c].type for c in el["doc/anhang/h-3"].children_ids] == [T.ANNEX_HEADING, T.ANNEX_HEADING]
    assert el["doc/anhang/h-1"].children_ids == ["doc/anhang/h-1/txt-1"]


def test_a_sentence_that_starts_with_a_number_is_no_heading(parsed):
    model, *_ = parsed
    el = ids(model)
    kids = [el[c] for c in el["doc/anhang/h-2/h-2.1/h-2.1.1"].children_ids]
    assert [k.type for k in kids] == [T.TEXT] and kids[0].original_text.startswith("2 Meter hohe Regale")


def test_a_heading_labelled_as_text_is_accepted_only_where_the_numbering_expects_it(parsed):
    model, *_ = parsed
    h3 = ids(model)["doc/anhang/h-3"]
    assert h3.docling_label == "text" and h3.title == "Beleuchtung und Kennzeichnung"
    assert "annex_heading_labelled_text_by_docling_confirmed" in h3.hygiene_flags


def test_letter_spaced_titles_take_the_spacing_of_the_contents_list_and_keep_the_source_text(parsed):
    model, *_ = parsed
    el = ids(model)
    assert el["doc/anhang/h-1"].title == "Allgemeines" and el["doc/anhang/h-1"].original_text == "1 A l l geme i nes"
    assert el["doc/anhang/h-2"].title == "Regale" and "title_spacing_from_annex_contents" in el["doc/anhang/h-2"].hygiene_flags


def test_the_annex_contents_list_is_navigation_not_annex_text(parsed):
    model, *_ = parsed
    el = ids(model)
    toc = el["doc/anhang-toc"]
    assert toc.type == T.TOC and toc.region == "toc" and toc.parent_id == "doc"
    kinds = [el[c].type for c in toc.children_ids]
    assert kinds == [T.TOC_ENTRY, T.TOC_ENTRY, T.TOC_ENTRY, T.TABLE]
    assert not any(e.type == T.TABLE for e in model.elements if e.region == "body")
    linked = {t.target_id for t in model.toc_entries if t.status == "linked"}
    assert {"doc/par-1", "doc/par-2", "doc/par-3", "doc/anhang"} <= linked


def test_ids_are_unique_and_stable(parsed, tmp_path):
    model, _, _, path = parsed
    all_ids = [e.id for e in model.elements]
    assert len(all_ids) == len(set(all_ids)) and not any("~" in i for i in all_ids)
    again = parse_document(build(tmp_path / "again.json", 4, items()), "german_law")
    assert [e.id for e in again.elements] == all_ids
    assert not [w for w in model.warnings if w.severity == "warning"]


def test_legal_json_is_valid_and_types_annex_sections_as_headings(parsed):
    _, legal, report, _ = parsed
    assert report["schema_valid"] and report["structure_valid"], report
    nodes = {n["id"]: n for n in _walk(legal["structure"])}
    assert nodes["doc/anhang"]["type"] == "annex" and nodes["doc/anhang/h-2/h-2.1"]["type"] == "heading"
    assert nodes["doc/anhang/h-2/h-2.1/abs-1"]["type"] == "subsection"
    assert [t["id"] for t in legal["tableOfContents"]] == ["doc/toc", "doc/anhang-toc"]


def test_sentences_of_a_section_do_not_repeat_its_sub_sections(parsed):
    _, legal, *_ = parsed
    ranges = [(r["elementId"], r["start"], r["end"]) for s in legal.get("sentences", []) for r in s["ranges"]]
    assert len(ranges) == len(set(ranges))
    assert any(r[0] == "doc/anhang/h-2/h-2.1/h-2.1.1/txt-1" for r in ranges)


def resolved(legal) -> dict[str, tuple[str | None, str | None]]:
    out = {}
    for n in _walk(legal["structure"]):
        for pattern, resolve in de._citation_formats(legal):
            for m in pattern.finditer(n.get("text") or ""):
                node, why = resolve(m, n["text"])
                if node or why:
                    out[m.group(0)] = (node["id"] if node else None, why)
    return out


def test_annex_section_citations_resolve_in_both_word_orders(parsed):
    _, legal, *_ = parsed
    found = resolved(legal)
    assert found["Anhang Nummer 2.1"] == ("doc/anhang/h-2/h-2.1", None)
    assert found["Nummer 3.2 Absatz 1 des Anhangs"] == ("doc/anhang/h-3/h-3.2/abs-1", None)
    assert found["Nummer 2.1.1"] == ("doc/anhang/h-2/h-2.1/h-2.1.1", None)
    assert found["Anhang II"][0] is None  # an annex of another act
    assert "Nummer 3.2" not in found and "Nummer 2.1" not in found  # never resolved twice
    assert found["Anhang"] == ("doc/anhang", None)


def test_a_large_annex_is_divided_into_parts_that_cover_each_text_once(parsed):
    _, legal, *_ = parsed
    assert [u.id for u in selectable_units(Index(legal))][-1] == "doc/anhang"  # the annex is one provision
    assert "doc/anhang" in [c.id for c in de.plan_chunks(legal)[1]]  # small: one target
    scoped, chunks = de.plan_chunks(legal, None, Budget(2_600))
    annex = [c for c in chunks if all(r.startswith("doc/anhang") for r in c.roots())]
    assert len(annex) > 1 and {c.kind for c in annex} == {"provision_part"}
    owned = [n["id"] for c in annex for n in _walk(c.target["structure"]) if n.get("text")]
    texts = [n["id"] for n in _walk(scoped["structure"]) if n["id"].startswith("doc/anhang") and n.get("text")]
    assert owned == texts  # every annex text in exactly one part, in source order
    everything = [u.id for u in selectable_units(Index(legal))]
    groups = sampling.selected_groups(legal, {}, {}, everything, Budget(2_600))[0]
    for g in groups:
        assert len({r.startswith("doc/anhang") for r in g.roots()}) == 1  # §§ and annex parts never share a target
    labels = sampling.selected_groups(legal, {}, {}, [])[4]
    assert all(lab["number"] != "None" for lab in labels)


@pytest.mark.parametrize("title, scope", [
    ("Anwendungsbereich", True), ("Ziel, Anwendungsbereich", True), ("Zweck und Anwendungsbereich", True),
    ("Gegenstand und Geltungsbereich", True), ("Purpose and scope", True), ("Zielvereinbarung", False), ("Begriffe", False),
])
def test_scope_titles(title, scope):
    assert bool(SCOPE_TITLE.search(title)) is scope


def test_numbered_annexes_keep_their_ids(tmp_path):
    docs = [
        item("section_header", "§ 1 Geltung", 1),
        item("text", "(1) Es gilt Anlage 2 Nummer 1.", 1),
        item("section_header", "Anlage 1 (zu § 1) Muster", 2),
        item("text", "Ein Muster ist beizufügen.", 2),
        item("section_header", "Anlage 2 Prüffristen", 2),
        item("section_header", "1 Regelprüfung", 2),
        item("text", "Die Prüfung erfolgt jährlich.", 2),
    ]
    model = parse_document(build(tmp_path / "numbered.json", 2, docs), "german_law")
    el = ids(model)
    assert el["doc/anlage-1"].number == "1" and el["doc/anlage-2"].title == "Prüffristen"
    assert el["doc/anlage-2/h-1"].type == T.ANNEX_HEADING
    assert el["doc/par-1"].children_ids == ["doc/par-1/abs-1"]
