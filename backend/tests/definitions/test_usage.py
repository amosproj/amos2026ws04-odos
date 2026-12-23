"""Which defined terms a passage uses and what a request says about them (`odos.definitions.usage`). Invented documents."""

from __future__ import annotations

import pytest

from odos.definitions import extract_definitions
from odos.definitions.usage import MEANING_LIMIT, Wording, defined_terms, term_key, used_terms


def record(ident, term, category="definition", text="Behältnis für Waren", reasons=(), location="dedicated", governs=None, **parts):
    """A definition as it stands in definitions.json, reduced to what is read of it."""
    names = parts.pop("names", {})
    return {"id": ident, "category": category, "text": text, "location": location, "scope": {"governsElementId": governs},
            "validation": {"reasons": list(reasons)}, "term": {"original": term, "aliases": [], **names},
            "provenance": {"anchorElementId": ident, "elementIds": [ident]}, **parts}


def terms_of(*records):
    return defined_terms({"definitions": list(records)})


def names_used(records, text):
    return [t.term for t in used_terms(terms_of(*records), text)]


# ── finding a term ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", ["Jede Lagerkiste ist zu kennzeichnen.", "Die Beschriftung der Lagerkisten fehlt.", "Die Lager\u00ad kiste ist leer."])
def test_a_term_is_found_in_any_inflection_and_across_a_line_break_of_the_pdf(text):
    assert names_used([record("a", "Lagerkiste")], text) == ["Lagerkiste"]


@pytest.mark.parametrize("text", ["Der Lagerkistenraum ist abzuschließen.", "Das Lager ist abzuschließen."])
def test_a_term_inside_a_longer_word_is_not_used(text):
    assert names_used([record("a", "Lagerkiste")], text) == []


@pytest.mark.parametrize("term, text, used", [
    # a word of the same stem: a German noun has a capital letter, an English one in -er keeps its ending
    ("Betreiber", "Jede Kiste ist sicher zu betreiben.", False), ("Betreiber", "Die Pflichten der Betreiber bleiben unberührt.", True),
    ("Leiter", "Abwasser ist in den Kanal zu leiten.", False), ("Leiter", "Die (Leitern) sind zu prüfen.", True),
    ("manufacturer", "The design and manufacture of the boxes shall be recorded.", False), ("manufacturer", "The manufacturers' marks shall be legible.", True),
    ("container", "The boxes shall contain a label.", False), ("container", "The boxes and containers shall be dry.", True),
    # an adjective has a capital letter only where its definition begins with it
    ("Barrierefrei", "Es sind barrierefreie Wege und Türen anzulegen.", True), ("Barrierefrei", "Die Wege müssen barrierefrei sein.", True),
])
def test_another_word_of_the_same_stem_is_not_the_term(term, text, used):
    assert (names_used([record("a", term)], text) == [term]) is used


@pytest.mark.parametrize("text, used", [
    ("Der AN muss die Kiste prüfen.", True), ("Die Pflichten des AN (Auftragnehmers) bleiben.", True),
    ("Das Schild ist an der Kiste anzubringen.", False), ("Die AN-Liste ist zu führen.", False),
])
def test_an_abbreviation_is_found_as_it_is_written(text, used):
    contractor = record("a", "Auftragnehmerin", names={"aliases": ["AN"]})
    assert (names_used([contractor], text) == ["Auftragnehmerin"]) is used
    assert names_used([record("b", "ART")], "Die Art der Kiste ist anzugeben.") == []


def test_a_term_inside_a_longer_defined_term_is_not_used_but_beside_it():
    records = [record("a", "Kiste"), record("b", "unvollständige Kiste")]
    assert names_used(records, "Eine unvollständige Kiste ist zu melden.") == ["unvollständige Kiste"]
    assert names_used(records, "Eine unvollständige Kiste ist wie eine Kiste zu lagern.") == ["Kiste", "unvollständige Kiste"]


def test_every_name_of_a_term_finds_it():
    ladder = record("a", "Leiter mit Rückenschutz", names={"aliases": ["Schutzleiter", "LRS"], "citationForm": "Leiter mit Rückenschutz"})
    for text in ("Jede Schutzleiter ist zu prüfen.", "Die LRS ist zu prüfen.", "Leitern mit Rückenschutz sind zu prüfen."):
        assert names_used([ladder], text) == ["Leiter mit Rückenschutz"], text
    assert terms_of(ladder)[0].entry()["alsoCalled"] == ["Schutzleiter", "LRS"]


@pytest.mark.parametrize("text, used", [
    ("Der Druck V darf 3 bar nicht überschreiten.", True), ("v ist die Geschwindigkeit.", False), ("Es gilt Anhang V.", False),
    ("Die Anhänge III, IV und V bleiben unberührt, V = 2 l.", True), ("Die Steigung beträgt 24 V", False),
])
def test_a_symbol_is_found_only_as_written_and_not_as_the_number_of_an_annex_or_a_unit(text, used):
    assert (names_used([record("a", "V", "symbol")], text) == ["V"]) is used


@pytest.mark.parametrize("text, used", [
    ("Die Höhe (h) ist anzugeben.", True), ("Die Höhe h ist anzugeben.", True), ("Es gelten die Angaben nach Buchstabe h.", False),
    ("The data of point (h) apply.", False), ("The data of points (g) and (h) apply.", False), ("The data of points (g), (h) apply.", False),
])
def test_a_symbol_in_brackets_is_found_and_the_letter_of_an_item_is_none(text, used):
    assert (names_used([record("a", "h", "symbol")], text) == ["h"]) is used


def test_a_symbol_that_reads_like_a_word_counts_only_in_a_formula():
    a = [record("x", "a", "symbol")]
    assert names_used(a, "2 h + a = 63 cm") == ["a"] and names_used(a, "a room of a hall") == []


# ── what a request says ───────────────────────────────────────────────────────────────────────────────────────────────
def test_the_meaning_is_the_definiens_and_not_the_duty_beside_it():
    text = "Kisten über 50 kg (Schwerkisten) dürfen nur mit einem Stapler bewegt werden."
    inline = record("a", "Schwerkisten", "designation", text, location="inline", definiens={"text": "Kisten über 50 kg"})
    [term] = terms_of(inline)
    assert term.meaning == "Kisten über 50 kg" and "Stapler" not in str(term.entry())
    # in a definitions provision the text goes on about the term
    text = "Kiste ist ein Behältnis; ein Sack ist keine Kiste"
    dedicated = record("b", "Kiste", text=text, definiens={"text": "ein Behältnis"})
    assert terms_of(dedicated)[0].meaning == "ein Behältnis; ein Sack ist keine Kiste"


def test_a_long_meaning_is_cut_and_says_so():
    [term] = terms_of(record("a", "Kiste", text="Behältnis " * 200))
    assert len(term.meaning) <= MEANING_LIMIT + 2 and term.meaning.endswith("…")


def test_clarifications_are_given_once_and_only_with_a_meaning():
    kinds = [{"kind": "exclusion", "text": "Säcke sind keine Kisten."}, {"kind": "exclusion", "text": "Behältnis für Waren"}]
    assert terms_of(record("a", "Kiste", qualifications=kinds))[0].entry()["clarified"] == ["Säcke sind keine Kisten."]
    assert "clarified" not in terms_of(record("a", "Kiste", "alias", qualifications=kinds))[0].entry()


def test_an_abbreviation_and_a_name_for_a_clause_have_no_meaning_and_a_supplement_says_what_it_includes():
    alias, clause = record("a", "LRS", "alias"), record("b", "Rettungsweg", reasons=["clause_designation"], location="inline")
    assert [t.meaning for t in terms_of(alias, clause)] == ["", ""] and terms_of(clause)[0].names_a_rule
    more = record("c", "Kiste", "supplementary", "auch ein Fass", definiens={"text": "auch ein Fass"})
    assert terms_of(more)[0].entry() == {"term": "Kiste", "includes": "auch ein Fass"} and not terms_of(more)[0].names_a_rule
    assert terms_of({**more, "location": "inline"})[0].names_a_rule  # an ordinary provision that extends a term is a rule


def test_formal_definitions_come_first_and_the_text_of_another_act_not_at_all():
    found = terms_of(record("a", "Kurzname", "alias"), record("b", "Zusatz", "supplementary"), record("c", "Kern"),
                     record("d", "Fremd", reasons=["amending_text"]))
    assert [t.term for t in found] == ["Kern", "Zusatz", "Kurzname"]


def test_only_certain_or_special_meanings_are_needed():
    def uses(target, certainty):
        return {"type": "uses_definition", "targetDefinitionId": target, "certainty": certainty}
    first = record("a", "Kiste", context=[uses("b", "explicit"), uses("c", "possible"), uses("d", "possible"), {"type": "other", "targetDefinitionId": "b"}])
    found = terms_of(first, record("b", "Ware"), record("c", "Regal"), record("d", "Höhe", governs="doc/teil-2"))
    assert found[0].needs == ("b", "d")  # cited, or with a special meaning in a part of the document


def test_the_key_of_a_term_is_the_same_for_its_inflections_and_exact_for_a_symbol():
    word, plural, low, high = terms_of(record("a", "Lagerkiste"), record("b", "Lagerkisten"), record("c", "h", "symbol"), record("d", "H", "symbol"))
    assert term_key(word) == term_key(plural) and term_key(low) != term_key(high)


def test_the_terms_of_an_extracted_document():
    legal = {"schemaVersion": "2.0", "id": "demo", "title": "Lagerordnung (erfunden)", "documentType": "law", "legalSystem": "de", "language": "de", "structure": [
        {"id": "doc/par-1", "type": "section", "number": "1", "title": "Begriffe", "children": [
            {"id": "doc/par-1/abs-1", "type": "paragraph", "number": "1", "text": "Lagerkisten sind verschließbare Behältnisse für Waren."}]}]}
    [term] = defined_terms(extract_definitions(legal).dump())
    assert (term.anchor, term.governs, term.dedicated) == ("doc/par-1/abs-1", None, True) and "verschließbare" in term.meaning
    assert Wording("Jede Lagerkiste").uses(term.names, term.symbols)
