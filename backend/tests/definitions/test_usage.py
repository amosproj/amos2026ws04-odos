"""Which defined terms a passage uses and what a request says about them (`odos.definitions.usage`). Invented documents."""

from __future__ import annotations

import pytest

from odos.definitions import extract_definitions, semantics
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


@pytest.mark.parametrize("text, used", [
    ("Der Prüfdruck beträgt das 1,4-fache von P.", True), ("Der Prüfdruck folgt aus P. Der Hersteller gibt ihn an.", True),
    ("Es gilt der Druck PS. P ist anzugeben.", True), ("Die Kiste ist i. P. geprüft.", False), ("Das gilt z. P. für Kisten.", False),
    ("Es gilt Teil P. Kisten sind zu prüfen.", False), ("Es gilt Teil P.", False), ("Kisten der Klasse P sind zu prüfen.", False),
    ("Es gilt der Druck H. P ist anzugeben.", True), ("Kisten der Klassen O und P sind zu prüfen.", False), ("Die Gruppen O, P und Q bleiben frei.", False),
    ("Die Anhänge O und P gelten.", False), ("Boxes of class P shall be marked.", False), ("Annexes O and P apply.", False), ("Die Maße O und P sind anzugeben.", True),
])
def test_a_symbol_at_the_end_of_a_sentence_is_found_and_the_letter_of_an_abbreviation_or_a_division_is_none(text, used):
    assert (names_used([record("a", "P", "symbol")], text) == ["P"]) is used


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


def test_a_long_meaning_is_whole_and_shortened_only_on_request_with_a_note():
    [term] = terms_of(record("a", "Kiste", text="Behältnis " * 200))
    assert term.entry()["means"] == ("Behältnis " * 200).strip() and "incomplete" not in term.entry()
    short = term.entry(short=True)
    assert len(short["means"]) <= MEANING_LIMIT + 2 and short["means"].endswith("…") and "not shown" in short["incomplete"]
    assert terms_of(record("b", "Kiste"))[0].entry(short=True) == {"term": "Kiste", "means": "Behältnis für Waren"}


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


# ── what limits a term, wherever its provision says so ────────────────────────────────────────────────────────────────
def ordinance(*children, **more):
    return {"schemaVersion": "2.0", "id": "demo", "title": "Erfundene Lagerordnung", "documentType": "law", "legalSystem": "de", "language": "de",
            "structure": [{"id": "doc/par-1", "type": "section", "number": "1", "marker": "§ 1", "title": "Begriffe", "children": list(children)}], **more}


def absatz(number, text, *items):
    return {"id": f"doc/par-1/abs-{number}", "type": "subsection", "number": str(number), "marker": f"({number})", "text": text,
            **({"children": [{"id": f"doc/par-1/abs-{number}/nr-{k}", "type": "number", "number": f"{k}.", "marker": f"{k}.", "text": t}
                             for k, t in enumerate(items, 1)]} if items else {})}


def said_of(legal, term):
    [found] = [t for t in defined_terms(extract_definitions(legal).dump(), legal) if t.term.startswith(term)]
    return " | ".join([found.meaning, *found.clarifications])


LIMITS = ["Stapelräume sind keine Lagerräume.", "Dies gilt nicht für Räume unter Dach.", "Dies gilt nur für Räume mit mehr als 50 m² Grundfläche.",
          "Ausgenommen sind Räume mit einer Grundfläche von weniger als 10 m².", "Räume unter 10 m² Grundfläche bleiben außer Betracht.",
          "Voraussetzung ist, dass der Raum mindestens ein Fenster hat.", "Als Lagerraum gilt auch ein Hof, wenn er überdacht ist.",
          "Satz 1 gilt nicht für Räume, die nur vorübergehend genutzt werden.", "Der Begriff Lagerraum gilt auch für Höfe unter Dach.",
          "Der Begriff Lagerraum umfasst nicht den Hof."]


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("statement", ["Lagerraum ist ein Raum, in dem Waren stehen.", "Als Lagerraum wird ein Raum bezeichnet, in dem Waren stehen.",
                                       "Unter Lagerraum ist ein Raum zu verstehen, in dem Waren stehen."])
def test_a_later_sentence_that_limits_or_extends_the_term_stays_with_it(statement, limit):
    said = said_of(ordinance(absatz(1, f"{statement} {limit}"), absatz(2, "Ware ist jede bewegliche Sache.")), "Lagerraum")
    assert "Raum" in said and limit.rstrip(".") in said


@pytest.mark.parametrize("sentence, kind", [
    ("Dies gilt nicht für Höfe.", "exclusion"), ("Höfe bleiben bei der Zählung außer Betracht.", "exclusion"), ("Lagerräume umfassen nicht den Hof.", "exclusion"),
    ("Der Begriff Lagerraum gilt nicht für Höfe.", "exclusion"), ("Ausgenommen sind Höfe.", "exception"), ("Hiervon ausgenommen sind Höfe.", "exception"),
    ("Dies gilt nur für Räume unter Dach.", "condition"), ("Voraussetzung hierfür ist ein Dach.", "condition"),
    ("Dies gilt auch für Höfe.", "inclusion"), ("Der Begriff Lagerraum gilt auch für Höfe.", "inclusion"), ("Lagerräume umfassen auch Höfe.", "inclusion"),
    ("This does not apply to yards.", "exclusion"), ("This applies only to roofed rooms.", "condition"), ("This also applies to yards.", "inclusion"),
    ("Dies ist dem Betreiber mitzuteilen.", None), ("Höfe sind zu kehren.", None), ("Der Begriff Hof gilt auch für Zufahrten.", None),
])
def test_what_a_later_sentence_says_of_the_term(sentence, kind):
    assert semantics.role(sentence, "Lagerraum") == kind


def test_a_sentence_about_another_term_is_no_limit_of_this_one():
    said = said_of(ordinance(absatz(1, "Als Lagerraum wird ein Raum bezeichnet, in dem Waren stehen. Der Begriff Hof gilt auch für Zufahrten.")), "Lagerraum")
    assert "Zufahrten" not in said


def test_the_text_after_a_list_is_said_of_each_of_its_items():
    text = absatz(1, "1 Lagerräume werden in folgende Lagerklassen eingeteilt:", "Lagerklasse A: Lagerräume mit einer Höhe bis zu 3 m,", "Lagerklasse B: sonstige Lagerräume.")
    text["children"].append({"id": "doc/par-1/abs-1/txt-1", "type": "text", "text": "2 Höhe im Sinne des Satzes 1 ist das Maß der obersten Ablage über dem Boden."})
    legal = ordinance(text)
    terms = {t.term: t for t in defined_terms(extract_definitions(legal).dump(), legal)}
    height = next(t for name, t in terms.items() if name.startswith("Höhe"))
    assert height.id in terms["Lagerklasse A"].needs


def test_a_note_to_an_entry_is_given_where_it_limits_or_extends_the_term():
    entry = {"id": "doc/c-3.1", "type": "definition", "number": "3.1", "marker": "3.1", "title": "Behälter", "children": [
        {"id": "doc/c-3.1/txt-1", "type": "text", "text": "Hohlkörper zur Aufnahme von Stoffen"},
        {"id": "doc/c-3.1/n-1", "type": "note", "text": "Anmerkung 1 zum Begriff: Rohrleitungen sind keine Behälter."},
        {"id": "doc/c-3.1/n-2", "type": "note", "text": "Anmerkung 2 zum Begriff: In anderen Normen ist auch von Kesseln die Rede."}]}
    legal = {"schemaVersion": "2.0", "id": "norm", "title": "Erfundene Norm", "documentType": "technical_standard", "language": "de",
             "structure": [{"id": "doc/c-3", "type": "clause", "number": "3", "marker": "3", "title": "Begriffe", "children": [entry]}]}
    said = said_of(legal, "Behälter")
    assert "Rohrleitungen sind keine Behälter" in said and "Kesseln" not in said


CASES = [f"Lagerräume der Bauart {k} mit {'verschließbaren und gekennzeichneten ' * 6}Türen," for k in range(1, 13)]


def test_a_long_list_keeps_what_is_said_of_the_whole_term_and_whole_items():
    text = absatz(1, "Großlager sind Lagerräume, die einen der folgenden Tatbestände erfüllen:", *CASES)
    text["children"].append({"id": "doc/par-1/abs-1/txt-1", "type": "text", "text": "Ausgenommen sind Räume, die nur vorübergehend genutzt werden."})
    legal = ordinance(text)
    [term] = [t for t in defined_terms(extract_definitions(legal).dump(), legal) if t.term == "Großlager"]
    assert all(case.rstrip(",") in term.entry()["means"] for case in CASES) and "incomplete" not in term.entry()
    short = term.entry(short=True)
    said = " ".join([short["means"], *short.get("clarified", [])])
    assert len(short["means"]) <= MEANING_LIMIT + 10 and "einen der folgenden Tatbestände" in said and "nur vorübergehend genutzt" in said
    shown = [case for case in CASES if case.rstrip(",") in short["means"]]
    assert 0 < len(shown) < len(CASES) and short["means"].count("Bauart") == len(shown)  # no half of an item
    assert f"{len(CASES) - len(shown)} of the" in short["incomplete"]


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
