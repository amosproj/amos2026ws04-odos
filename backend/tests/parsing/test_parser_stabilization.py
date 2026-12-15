"""Parser regressions found by reparsing the whole document corpus (stabilization of 2026-12): each defect is rebuilt on
invented text, next to a faithful counterpart that must stay as it is. The acts below do not exist.

* A heading block Docling emits after the body of its page ("ANHANG I" + title printed at the top) is put back by geometry.
* "ANHANG II" labelled as a page header is the annex heading when it continues the annex numbering; a running header is not.
* "KAPITEL 1" (arabic), "Artikel 4 Umsetzung" (heading and title in one line), "Geschehen zu ..." (directives).
* Quoted text of an amended act keeps its own "(2)", "a)" as text.
* A numbered heading whose content is numbered from 1 again holds the numbered lines that follow.
* "(4)" inside the unmarked continuation of paragraph (3) is the next paragraph, unless a real "(4)" follows."""

from __future__ import annotations

from docling_synthetic import build, item

from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.parsing import parse_document

MOVED = "reading_order_repaired_heading_moved_before_lower_page_items"


def at(label: str, text: str, page: int, top: float, bottom: float, **kw) -> dict:
    return {**item(label, text, page, **kw), "t": top, "b": bottom}


def preamble() -> list[dict]:
    return [
        item("text", "DAS EUROPÄISCHE PARLAMENT UND DER RAT DER EUROPÄISCHEN UNION -", 1),
        item("text", "in Erwägung nachstehender Gründe:", 1),
        item("text", "(1) Gartenlauben sollen sicher aufgestellt werden.", 1),
        item("text", "HABEN FOLGENDE RICHTLINIE ERLASSEN:", 1),
    ]


def directive(annex_page: list[dict]) -> list[dict]:
    return [
        *preamble(),
        item("section_header", "KAPITEL 1", 2), item("section_header", "ALLGEMEINE BESTIMMUNGEN", 2),
        item("section_header", "Artikel 1", 2), item("section_header", "Gegenstand", 2),
        item("text", "(1) Diese Richtlinie gilt für Gartenlauben.", 2),
        item("text", "(2) Sie gilt nicht für Gewächshäuser.", 2),
        item("section_header", "KAPITEL 2", 2), item("section_header", "PFLICHTEN", 2),
        item("section_header", "Artikel 2", 2), item("section_header", "Aufstellung", 2),
        item("text", "Der Aufsteller verankert die Gartenlaube nach Anhang I.", 2),
        item("section_header", "Artikel 3 Umsetzung", 2),
        item("text", "(1) Die Mitgliedstaaten setzen diese Richtlinie bis zum 1. März 2061 um.", 2),
        item("section_header", "Artikel 4", 2), item("section_header", "Adressaten", 2),
        item("text", "Diese Richtlinie ist an die Mitgliedstaaten gerichtet.", 2),
        item("text", "Geschehen zu Neustadt am 3. Mai 2060.", 2),
        *annex_page,
    ]


def model_of(tmp_path, items: list[dict], mode: str = "eu_legislation", pages: int = 4):
    return parse_document(build(tmp_path / "doc.json", pages, items), mode)


def ids(model) -> dict:
    return {e.id: e for e in model.elements}


# ---- chapters, titled article heading, directive conclusions ---------------------------------------------------------------
def test_arabic_chapters_titled_article_line_and_directive_conclusions(tmp_path):
    model = model_of(tmp_path, directive([]))
    el = ids(model)
    assert [e.id for e in model.of_type(T.CHAPTER)] == ["doc/chp-1", "doc/chp-2"]
    assert el["doc/chp-1"].title == "ALLGEMEINE BESTIMMUNGEN"
    art = el["doc/chp-2/art-3"]
    assert (art.marker, art.title) == ("Artikel 3", "Umsetzung") and "heading_and_title_in_one_line" in art.hygiene_flags
    assert el["doc/chp-2/art-3/para-1"].content_text.startswith("Die Mitgliedstaaten setzen")
    assert [e.number for e in model.of_type(T.ARTICLE)] == ["1", "2", "3", "4"]
    final = next(e for e in model.elements if e.type == T.FINAL_FORMULA)
    assert final.content_text.startswith("Geschehen zu Neustadt") and final.parent_id == "doc/conclusions"
    assert not [w for w in model.warnings if w.code in ("UNRECOGNIZED_HEADING", "SEQUENCE_BREAK")]


def test_a_sentence_that_starts_with_an_article_reference_is_not_a_heading(tmp_path):
    """The faithful counterpart: "Artikel 2 gilt entsprechend." is a sentence, and "Artikel 7 Umsetzung" does not continue
    the article numbering, so neither opens an article."""
    items = directive([])
    i = next(k for k, it in enumerate(items) if it["text"] == "Artikel 3 Umsetzung")
    items[i] = item("section_header", "Artikel 7 Umsetzung", 2)
    items.insert(i, item("text", "Artikel 1 gilt entsprechend.", 2))
    model = model_of(tmp_path, items)
    assert [e.number for e in model.of_type(T.ARTICLE)] == ["1", "2", "4"]
    assert any(w.code == "UNRECOGNIZED_HEADING" for w in model.warnings)  # the odd heading stays visible


# ---- reading order of the heading block that tops a page -----------------------------------------------------------------
def annex_body() -> list[dict]:
    return [
        at("text", "1. Die Gartenlaube wird an vier Punkten verankert.", 3, 700, 680),
        at("text", "2. Die Verankerung wird jährlich geprüft.", 3, 660, 640),
    ]


def test_annex_heading_emitted_after_its_page_body_is_restored_by_geometry(tmp_path):
    late = [*annex_body(), at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "VERANKERUNG", 3, 750, 735)]
    model = model_of(tmp_path, directive(late))
    el = ids(model)
    assert el["doc/annex-1"].title == "VERANKERUNG" and MOVED in el["doc/annex-1"].hygiene_flags
    assert [e.id for e in model.elements if e.type == T.NUMBERED_POINT] == ["doc/annex-1/pt-1", "doc/annex-1/pt-2"]
    assert not any(e.region == "annex" for e in model.elements if e.id.startswith("doc/chp-"))


def test_a_heading_printed_below_the_body_is_left_where_it_is(tmp_path):
    """Counterpart: the heading really stands at the foot of the page (a new annex starts there): nothing moves."""
    foot = [at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "VERANKERUNG", 3, 750, 735), *annex_body(),
            at("section_header", "ANHANG II", 3, 200, 185), at("section_header", "PRÜFUNG", 3, 170, 155),
            at("text", "Die Prüfung umfasst alle Verankerungspunkte.", 4, 700, 680)]
    model = model_of(tmp_path, directive(foot))
    el = ids(model)
    assert not any(MOVED in e.hygiene_flags for e in model.elements)
    assert [c for c in el["doc/annex-1"].children_ids] == ["doc/annex-1/pt-1", "doc/annex-1/pt-2"]
    assert el["doc/annex-2"].title == "PRÜFUNG" and len(el["doc/annex-2"].children_ids) == 1


# ---- an annex heading labelled as a page header -----------------------------------------------------------------------------
def test_annex_heading_labelled_page_header_is_the_heading(tmp_path):
    pages = [at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "VERANKERUNG", 3, 750, 735), *annex_body(),
             at("page_header", "ANHANG II", 4, 780, 765), at("section_header", "PRÜFUNG", 4, 750, 735),
             at("text", "Die Prüfung umfasst alle Verankerungspunkte.", 4, 700, 680)]
    model = model_of(tmp_path, directive(pages))
    el = ids(model)
    assert el["doc/annex-2"].title == "PRÜFUNG" and "heading_labelled_page_header_by_docling" in el["doc/annex-2"].hygiene_flags
    assert el["doc/annex-2/txt-1"].content_text.startswith("Die Prüfung umfasst")


def test_a_page_header_that_repeats_the_open_annex_stays_furniture(tmp_path):
    """Counterpart: "ANHANG I" printed again as the header of the annex's second page does not continue the numbering."""
    pages = [at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "VERANKERUNG", 3, 750, 735), *annex_body(),
             at("page_header", "ANHANG I", 4, 820, 808), at("text", "3. Die Prüfung wird dokumentiert.", 4, 700, 680)]
    model = model_of(tmp_path, directive(pages))
    assert [e.number for e in model.of_type(T.ANNEX)] == ["I"]
    assert [e.number for e in model.elements if e.type == T.NUMBERED_POINT] == ["1", "2", "3"]


# ---- quoted text of an amended act ---------------------------------------------------------------------------------------------
def amending(lines: list[dict]) -> list[dict]:
    items = directive([])
    i = next(k for k, it in enumerate(items) if it["text"] == "Artikel 3 Umsetzung")
    items[i:i + 2] = [item("section_header", "Artikel 3", 2), item("section_header", "Änderung der Richtlinie 2059/44/EU", 2),
                      item("text", "Die Richtlinie 2059/44/EU wird wie folgt geändert:", 2), *lines]
    return items


def test_quoted_text_of_an_amended_act_is_not_structure_of_this_act(tmp_path):
    lines = [
        item("list_item", "1. In Artikel 1 erhalten die Absätze 2 und 3 folgende Fassung:", 2),
        item("text", "\"(2) Im Sinne dieser Richtlinie gilt als Laube ein Bauwerk,", 2),
        item("list_item", "a) das überdacht ist und", 2),
        item("list_item", "b) das nicht beheizt wird.", 2),
        item("text", "(3) Diese Richtlinie gilt nicht für Zelte.\"", 2),
        item("list_item", "2. Artikel 9 wird gestrichen.", 2),
    ]
    model = model_of(tmp_path, amending(lines))
    el = ids(model)
    art = el["doc/chp-2/art-3"]
    assert [el[c].type for c in art.children_ids] == [T.TEXT, T.NUMBERED_POINT, T.NUMBERED_POINT]
    quoted = [el[c] for c in el["doc/chp-2/art-3/pt-1"].children_ids]
    assert [q.type for q in quoted] == [T.TEXT] * 4 and all("quoted_text_of_amended_act" in q.hygiene_flags for q in quoted)
    assert quoted[0].content_text.startswith("\"(2) Im Sinne") and quoted[-1].content_text.endswith("Zelte.\"")
    assert not [e for e in model.elements if e.type in (T.ARTICLE_PARAGRAPH, T.POINT) and e.id.startswith("doc/chp-2/art-3/")]
    assert not [w for w in model.warnings if w.code == "SEQUENCE_BREAK"]


def test_a_paragraph_that_quotes_a_term_in_one_line_stays_a_paragraph(tmp_path):
    """Counterpart: a quotation opened and closed in the same line opens nothing."""
    lines = [item("text", "(1) Der Ausdruck \"Laube\" wird durch \"Gartenlaube\" ersetzt.", 2),
             item("text", "(2) Artikel 9 wird gestrichen.", 2)]
    model = model_of(tmp_path, amending(lines))
    assert [e.id.rsplit("/", 1)[1] for e in model.elements if e.type == T.ARTICLE_PARAGRAPH and "/art-3/" in e.id] == ["para-1", "para-2"]
    assert not any("quoted_text_of_amended_act" in e.hygiene_flags for e in model.elements)


# ---- numbered headings that contain their own numbering -------------------------------------------------------------------
def modules() -> list[dict]:
    y = iter(range(730, 100, -22))
    line = lambda label, text: at(label, text, 3, n := next(y), n - 14)  # noqa: E731
    return [
        at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "PRÜFVERFAHREN", 3, 760, 745),
        line("list_item", "1. VERFAHREN A: (EIGENPRÜFUNG)"),
        line("list_item", "1. Bei der Eigenprüfung erklärt der Aufsteller die Übereinstimmung."),
        line("section_header", "2. Unterlagen"),
        line("text", "Der Aufsteller erstellt die Unterlagen."),
        line("section_header", "3. Kennzeichnung"),
        line("list_item", "3.1. Der Aufsteller bringt das Prüfzeichen an."),
        line("list_item", "2. VERFAHREN B: (FREMDPRÜFUNG)"),
        line("list_item", "1. Bei der Fremdprüfung prüft eine Stelle die Verankerung."),
        line("section_header", "2. Unterlagen"),
        line("text", "Die Stelle erhält die Unterlagen."),
        line("list_item", "3. Die Stelle stellt eine Bescheinigung aus."),
    ]


def test_numbered_heading_with_its_own_numbering_holds_the_numbered_lines_below_it(tmp_path):
    model = model_of(tmp_path, directive(modules()))
    el = ids(model)
    a, b = el["doc/annex-1/h-1"], el["doc/annex-1/h-2"]
    assert (a.title, b.title) == ("VERFAHREN A: (EIGENPRÜFUNG)", "VERFAHREN B: (FREMDPRÜFUNG)")
    assert a.children_ids == ["doc/annex-1/h-1/pt-1", "doc/annex-1/h-1/h-2", "doc/annex-1/h-1/h-3"]
    assert el["doc/annex-1/h-1/h-3"].children_ids == ["doc/annex-1/h-1/h-3/pt-3.1"]
    assert b.children_ids == ["doc/annex-1/h-2/pt-1", "doc/annex-1/h-2/h-2", "doc/annex-1/h-2/pt-3"]
    assert not [w for w in model.warnings if w.code in ("DUPLICATE_ID_RESOLVED", "SEQUENCE_BREAK", "ANNEX_HEADING_NUMBERING")]
    assert len({e.id for e in model.elements}) == len(model.elements)


def test_plain_capital_headings_stay_siblings_with_their_dotted_sections(tmp_path):
    """Counterpart: "1. ALLGEMEINES", "1.1. ...", "2. ENTWURF", "2.1. Allgemeines" is one numbering, nothing is nested deeper."""
    y = iter(range(730, 100, -22))
    line = lambda label, text: at(label, text, 3, n := next(y), n - 14)  # noqa: E731
    page = [at("section_header", "ANHANG I", 3, 780, 765), at("section_header", "ANFORDERUNGEN", 3, 760, 745),
            line("section_header", "1. ALLGEMEINES"), line("list_item", "1.1. Die Gartenlaube ist standsicher."),
            line("section_header", "2. ENTWURF"), line("section_header", "2.1. Allgemeines"),
            line("text", "Der Entwurf berücksichtigt Windlasten."), line("list_item", "3. Der Aufsteller bewahrt den Entwurf auf.")]
    model = model_of(tmp_path, directive(page))
    el = ids(model)
    assert el["doc/annex-1"].children_ids == ["doc/annex-1/h-1", "doc/annex-1/h-2", "doc/annex-1/pt-3"]
    assert el["doc/annex-1/h-2"].children_ids == ["doc/annex-1/h-2/h-2.1"]
    assert not any("numbered_heading_contains_own_numbering" in e.hygiene_flags for e in model.elements)


# ---- a paragraph merged into the unmarked continuation of the paragraph before it -------------------------------------------
def ordinance(third: list[dict]) -> list[dict]:
    return [
        item("section_header", "Verordnung über Gartenlauben", 1),
        item("section_header", "§ 1 Aufstellung", 1),
        item("text", "(1) Gartenlauben sind standsicher aufzustellen.", 1),
        item("text", "(2) Der Abstand zur Grundstücksgrenze beträgt mindestens 2 Meter.", 1),
        item("text", "(3) Gartenlauben dürfen nicht dauerhaft bewohnt werden.", 1),
        *third,
        item("section_header", "§ 2 Prüfung", 1),
        item("text", "(1) Die Standsicherheit ist jährlich zu prüfen.", 1),
    ]


def test_paragraph_merged_into_the_continuation_text_of_the_one_before_is_split(tmp_path):
    merged = [item("text", "Satz 1 gilt nicht für Wochenendnutzung. (4) Die Verankerung ist zu dokumentieren.", 1)]
    model = model_of(tmp_path, ordinance(merged), "german_law", 1)
    el = ids(model)
    four = el["doc/par-1/abs-4"]
    assert four.content_text == "Die Verankerung ist zu dokumentieren." and four.uncertain  # inferred boundary: reviewed
    assert [e.number for e in model.of_type(T.ABSATZ) if e.parent_id == "doc/par-1"] == ["1", "2", "3", "4"]
    rest = [e for e in model.elements if e.id.startswith("doc/par-1/abs-3/")]
    assert [e.content_text for e in rest] == ["Satz 1 gilt nicht für Wochenendnutzung."]
    out = tmp_path / "out"
    out.mkdir()
    rep = build_legal_json_artifacts(model, tmp_path / "doc.json", out)["report"]
    assert rep["valid"] and "(4) Die Verankerung" not in (out / "document.json").read_text(encoding="utf-8")


def test_a_reference_in_parentheses_is_not_a_paragraph(tmp_path):
    """Counterparts: "(4)" that a real paragraph (4) follows, and "(7)" that does not continue the numbering, stay text."""
    followed = [item("text", "Satz 1 gilt nicht für Wochenendnutzung. (4) Näheres regelt die Gemeinde.", 1),
                item("text", "(4) Die Verankerung ist zu dokumentieren.", 1)]
    model = model_of(tmp_path, ordinance(followed), "german_law", 1)
    assert [e.number for e in model.of_type(T.ABSATZ) if e.parent_id == "doc/par-1"] == ["1", "2", "3", "4"]
    assert ids(model)["doc/par-1/abs-4"].content_text == "Die Verankerung ist zu dokumentieren."
    other = [item("text", "Satz 1 gilt nicht für Wochenendnutzung. (7) Näheres regelt die Gemeinde.", 1)]
    model = model_of(tmp_path, ordinance(other), "german_law", 1)
    assert [e.number for e in model.of_type(T.ABSATZ) if e.parent_id == "doc/par-1"] == ["1", "2", "3"]
