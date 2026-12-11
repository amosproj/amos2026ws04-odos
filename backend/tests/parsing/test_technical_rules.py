"""Technical rules of building authorities ("Muster-Richtlinie über …"): numbered clauses like a standard, but no
standard identifier and no "Normative Verweisungen" clause. The technical-standard profile reads them when their scope
is one of the first top-level clauses and the clauses form a numbered hierarchy; a manual or a contract stays refused.
All texts are invented."""

from __future__ import annotations

from docling_synthetic import build, item

from odos.parsing import parse_document
from odos.parsing.profiles import PROFILES


def accepted(tmp_path, items) -> list[str]:
    path = build(tmp_path / "docling_raw.json", 2, items)
    return [name for name, p in PROFILES.items() if p.has_structure(parse_document(path, name))]


def clauses(*rows: tuple[str, str]) -> list[dict]:
    out = []
    for heading, text in rows:
        out += [item("section_header", heading, 1), item("text", text, 1)]
    return out


GUIDELINE = [
    item("section_header", "Muster-Richtlinie über das Lagern von Gießkannen", 1),
    *clauses(("1 Ziel", "Die Richtlinie regelt die Lagerung von Gießkannen."),
             ("2 Anwendungsbereich", "Die Richtlinie gilt für Lager mit mehr als 100 Gießkannen."),
             ("3 Begriffe", "Ein Gießkannenlager ist ein Raum zur Lagerung von Gießkannen."),
             ("3.1 Lagerfläche", "Die Lagerfläche ist die Grundfläche des Lagers."),
             ("4 Anforderungen", "Lager müssen trocken sein."),
             ("4.1 Wände", "Wände müssen feuerhemmend sein."),
             ("5 Betrieb", "Der Betreiber hat das Lager jährlich zu prüfen.")),
]


def test_a_numbered_technical_rule_with_a_scope_clause_is_a_technical_standard(tmp_path):
    assert accepted(tmp_path, GUIDELINE) == ["technical_standard"]


def test_a_manual_with_numbered_chapters_is_refused(tmp_path):
    assert accepted(tmp_path, [
        item("section_header", "Bedienungsanleitung Gießkanne GK 12", 1),
        *clauses(("1 Einleitung", "Vielen Dank für den Kauf dieser Gießkanne."),
                 ("2 Sicherheitshinweise", "Die Gießkanne ist kein Spielzeug."),
                 ("2.1 Kinder", "Kinder dürfen die Gießkanne nur unter Aufsicht benutzen."),
                 ("3 Bedienung", "Füllen Sie die Gießkanne mit Wasser."),
                 ("4 Reinigung", "Reinigen Sie die Gießkanne mit klarem Wasser.")),
    ]) == []


def test_a_contract_with_a_scope_clause_late_in_the_text_is_refused(tmp_path):
    assert accepted(tmp_path, [
        item("section_header", "Liefervertrag über Gießkannen", 1),
        *clauses(("1 Vertragsgegenstand", "Der Lieferant liefert Gießkannen."),
                 ("2 Preise", "Die Preise verstehen sich ab Werk."),
                 ("2.1 Zahlung", "Die Zahlung erfolgt binnen 30 Tagen."),
                 ("3 Lieferung", "Die Lieferung erfolgt frei Haus."),
                 ("4 Gewährleistung", "Es gilt die gesetzliche Gewährleistung."),
                 ("5 Geltungsbereich", "Dieser Vertrag gilt für alle Lieferungen.")),
    ]) == []


def test_a_flat_list_of_numbered_headings_is_refused(tmp_path):
    assert accepted(tmp_path, [
        item("section_header", "Hinweise zum Lagern von Gießkannen", 1),
        *clauses(("1 Anwendungsbereich", "Die Hinweise gelten für Lager."),
                 ("2 Lagerung", "Gießkannen sind trocken zu lagern."),
                 ("3 Prüfung", "Lager sind jährlich zu prüfen."),
                 ("4 Ansprechpartner", "Fragen beantwortet das Bauamt.")),
    ]) == []

