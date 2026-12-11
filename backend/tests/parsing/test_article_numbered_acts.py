"""German acts that number their provisions as articles ("Art. 6 Abstandsflächen") instead of "§ 6".

The Basic Law and the Bavarian statutes are drafted this way; their structure below the provision (Absatz, Nummer,
Buchstabe, Teil/Abschnitt above it) is the one of a § act. An article provision is a Legal JSON `article` (native term
"Artikel", id `art-<n>`); a § act and an EU act keep their own reading. All texts are invented.
"""

from __future__ import annotations

from docling_synthetic import build, item

from odos.document_model import ElementType as T
from odos.legal_json.exporter import to_legal_json
from odos.legal_json.nesting import validate_structure
from odos.llm.extraction.request_context import _citation_formats, own_citation
from odos.parsing import parse_document
from odos.parsing.profiles import PROFILES

ACT = [
    item("section_header", "Gießkannengesetz (GießG)", 1),
    item("section_header", "Erster Teil Allgemeine Vorschriften", 1),
    item("section_header", "Art. 1 Anwendungsbereich", 1),
    item("text", "(1) Dieses Gesetz gilt für das Lagern von Gießkannen.", 1),
    item("text", "(2) Es gilt nicht für", 1),
    item("list_item", "1. Gießkannen in Gärten,", 1, marker="1.", enumerated=True),
    item("list_item", "2. Gießkannen in Verkaufsräumen.", 1, marker="2.", enumerated=True),
    item("section_header", "Art. 2 Begriffe", 1),
    item("text", "(1) Gießkannen sind Behälter zum Gießen. (2) Lagerräume sind Räume nach Art. 1 Abs. 1.", 2),
    item("section_header", "Zweiter Teil Lagerung", 2),
    item("section_header", "Art. 3 Pflichten", 2),
    item("text", "Der Betreiber hat Lagerräume nach Art. 2 Abs. 2 zu prüfen; Art. 4 des Bayerischen Denkmalschutzgesetzes bleibt unberührt.", 2),
    item("section_header", "Art. 3a Prüfung", 3),
    item("text", "Die Prüfung ist jährlich zu wiederholen.", 3),
]


def parse(tmp_path, items, profile="german_law"):
    return parse_document(build(tmp_path / "docling_raw.json", 3, items), profile)


def articles(model) -> list[tuple[str, str, str | None]]:
    return [(e.id, e.marker, e.title) for e in model.of_type(T.ARTICLE)]


def test_article_provisions_are_articles_with_the_structure_of_a_section_act(tmp_path):
    model = parse(tmp_path, ACT)
    assert not model.of_type(T.PARAGRAPH)
    assert articles(model) == [("doc/teil-1/art-1", "Art. 1", "Anwendungsbereich"), ("doc/teil-1/art-2", "Art. 2", "Begriffe"),
                               ("doc/teil-2/art-3", "Art. 3", "Pflichten"), ("doc/teil-2/art-3a", "Art. 3a", "Prüfung")]
    index = model.by_id()
    assert [index[c].id for c in index["doc/teil-1/art-1"].children_ids] == ["doc/teil-1/art-1/abs-1", "doc/teil-1/art-1/abs-2"]
    assert [index[c].marker for c in index["doc/teil-1/art-1/abs-2"].children_ids] == ["1.", "2."]
    assert [index[c].id for c in index["doc/teil-1/art-2"].children_ids] == ["doc/teil-1/art-2/abs-1", "doc/teil-1/art-2/abs-2"]
    assert not [w for w in model.warnings if w.code in ("PARAGRAPH_GAP", "PARAGRAPH_ORDER", "ABSATZ_OUTSIDE_PARAGRAPH")]


def test_only_the_german_profile_reads_an_article_numbered_act(tmp_path):
    found = [name for name, p in PROFILES.items() if p.has_structure(parse(tmp_path, ACT, name))]
    assert found == ["german_law"]


def test_legal_json_of_an_article_numbered_act_is_valid(tmp_path):
    doc = to_legal_json(parse(tmp_path, ACT))
    assert validate_structure(doc) == []
    art = next(n for n in doc.structure if n.type == "part").children[0]
    assert (art.type, art.marker, art.id) == ("article", "Art. 1", "doc/teil-1/art-1")
    assert art.germanType == "Artikel"


def test_own_article_citations_resolve_and_another_acts_article_does_not(tmp_path):
    legal = to_legal_json(parse(tmp_path, ACT)).model_dump(by_alias=True, exclude_none=True)
    formats = _citation_formats(legal)
    assert own_citation(formats, "Art. 2 Abs. 2") == "doc/teil-1/art-2/abs-2"
    assert own_citation(formats, "Artikel 3a") == "doc/teil-2/art-3a"
    assert own_citation(formats, "Art. 9") is None  # no such article
    assert own_citation(formats, "Art. 4 des Bayerischen Denkmalschutzgesetzes") is None


def test_a_section_act_with_article_citations_stays_a_section_act(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "Verordnung über Gießkannen", 1),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "(1) Diese Verordnung gilt für Lagerräume im Sinne des Art. 2 GießG.", 1),
        item("section_header", "§ 2 Pflichten", 2),
        item("text", "Art. 3 Abs. 1 GießG bleibt unberührt.", 2),
    ])
    assert [e.id for e in model.of_type(T.PARAGRAPH)] == ["doc/par-1", "doc/par-2"]
    assert not model.of_type(T.ARTICLE)


def test_an_amending_act_whose_articles_hold_sections_stays_a_section_act(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "Gesetz zur Neuordnung des Gießkannenrechts", 1),
        item("section_header", "Artikel 1 Gießkannengesetz", 1),
        item("section_header", "§ 1 Anwendungsbereich", 1),
        item("text", "Dieses Gesetz gilt für Gießkannen.", 1),
        item("section_header", "§ 2 Pflichten", 2),
        item("text", "Der Betreiber hat Gießkannen zu prüfen.", 2),
        item("section_header", "Artikel 2 Inkrafttreten", 2),
        item("text", "Dieses Gesetz tritt am Tag nach der Verkündung in Kraft.", 2),
    ])
    assert [e.number for e in model.of_type(T.PARAGRAPH)] == ["1", "2"]
    assert not model.of_type(T.ARTICLE)


def test_an_eu_act_is_not_read_as_a_german_article_act(tmp_path):
    model = parse(tmp_path, [
        item("section_header", "VERORDNUNG (EU) 2031/77 DES EUROPÄISCHEN PARLAMENTS UND DES RATES über Gießkannen", 1),
        item("text", "DAS EUROPÄISCHE PARLAMENT UND DER RAT DER EUROPÄISCHEN UNION -", 1),
        item("section_header", "Artikel 1 Gegenstand", 1),
        item("text", "Diese Verordnung regelt das Inverkehrbringen von Gießkannen.", 1),
        item("section_header", "Artikel 2 Begriffsbestimmungen", 2),
        item("text", "Für die Zwecke dieser Verordnung bezeichnet der Ausdruck Gießkanne einen Behälter.", 2),
    ])
    assert not model.of_type(T.ARTICLE) and not model.of_type(T.PARAGRAPH)


def test_article_heading_labelled_text_is_promoted_on_the_article_sequence(tmp_path):
    model = parse(tmp_path, [
        *ACT[:7],
        item("text", "Art. 2", 1),  # Docling labelled the bare marker text; its title is the next header line
        item("section_header", "Begriffe", 1),
        *ACT[8:],
    ])
    assert articles(model)[1] == ("doc/teil-1/art-2", "Art. 2", "Begriffe")
    assert "paragraph_heading_labelled_text_by_docling_confirmed" in model.by_id()["doc/teil-1/art-2"].hygiene_flags


def test_article_citation_at_the_start_of_a_text_line_is_no_heading(tmp_path):
    model = parse(tmp_path, [
        *ACT[:4],
        item("text", "Art. 2 Abs. 1 gilt entsprechend.", 1),
        *ACT[4:],
    ])
    assert [a[1] for a in articles(model)] == ["Art. 1", "Art. 2", "Art. 3", "Art. 3a"]
