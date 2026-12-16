"""Candidate quality on three domains with manually curated expectations, and the matcher's guarantees: no exact match
is ever suggested, unmapped definitions stay unmapped, results are deterministic and every score has evidence.

The floors below are the measured values of matcher 1.1.0 (rounded down): a change that lowers them is a regression.
The measurement harness (with the earlier frontend matcher as baseline) is archived outside the repository."""

import json

import pytest
from ontology_samples import TURTLE, terminus
from synthetic_domains import (EQUIPMENT_EXPECTED, EQUIPMENT_LEGAL, EQUIPMENT_ONTOLOGY, ROBOT_EXPECTED, ROBOT_LEGAL, ROBOT_ONTOLOGY,
                               SCHOOL_EXPECTED, SCHOOL_LEGAL, SCHOOL_ONTOLOGY)

from odos.definitions import extract_definitions
from odos.ontology_mapping import text as tx
from odos.ontology_mapping.matching import Matcher, auto_acceptable, documented_names, lead_terms, suggest_all
from odos.ontology_mapping.parsers import parse_ontology

DOMAINS = {
    "school": (SCHOOL_LEGAL, SCHOOL_ONTOLOGY, SCHOOL_EXPECTED, {"precisionAt1": 0.75, "recallAt1": 0.75, "falseSuggestions": 1}),
    "robot": (ROBOT_LEGAL, ROBOT_ONTOLOGY, ROBOT_EXPECTED, {"precisionAt1": 0.75, "recallAt1": 0.75, "falseSuggestions": 1}),
    "equipment": (EQUIPMENT_LEGAL, EQUIPMENT_ONTOLOGY, EQUIPMENT_EXPECTED, {"precisionAt1": 0.85, "recallAt1": 0.9, "falseSuggestions": 1}),
}


def definitions_of(legal):
    return extract_definitions(legal).dump()


def top_candidates(legal, ontology_file, expected):
    """(precision@1, recall@1, recall@5, false suggestions) of the matcher against `expected` (term -> local ids)."""
    ontology = parse_ontology(ontology_file.read_bytes(), "ontology.json")
    local = {t.id[len(t.namespace):]: t.id for t in ontology.terms}
    assert not {e for ids in expected.values() for e in ids} - set(local), "an expected element is not in the ontology"
    definitions = definitions_of(legal)["definitions"]
    assert not set(expected) - {d["term"]["original"] for d in definitions}, "an expected term was not extracted"
    ranked = {d["term"]["original"]: [c.objectId for c in s.candidates]
              for d, s in zip(definitions, suggest_all(definitions, ontology), strict=True)}
    gold = {term: {local[e] for e in ids} for term, ids in expected.items()}
    proposed = [t for t, c in ranked.items() if c]
    top1 = [t for t in proposed if t in gold and ranked[t][0] in gold[t]]
    top5 = [t for t in gold if set(ranked[t][:5]) & gold[t]]
    return (len(top1) / len(proposed), len(top1) / len(gold), len(top5) / len(gold),
            len([t for t in proposed if t not in gold]))


@pytest.mark.parametrize("domain", DOMAINS)
def test_quality_against_curated_expectations(domain):
    legal, ontology, expected, floor = DOMAINS[domain]
    precision, recall1, recall5, false_suggestions = top_candidates(legal, ontology, expected)
    assert precision >= floor["precisionAt1"] and recall1 >= floor["recallAt1"]
    assert false_suggestions <= floor["falseSuggestions"] and recall5 >= recall1


def test_german_terms_find_english_labels_through_the_documented_german_names():
    suggestions = {s.term: s for s in suggest_all(definitions_of(SCHOOL_LEGAL)["definitions"],
                                                  parse_ontology(SCHOOL_ONTOLOGY.read_bytes(), "o.json"))}
    top = suggestions["Aufenthaltsräume"].candidates[0]
    assert top.objectId.endswith("#OccupiedRoom") and top.suggestedPredicate == "skos:closeMatch"
    assert any(e.stage == "synonym" and e.matched == "Aufenthaltsraum" for e in top.evidence)
    building = suggestions["Gebäude"].candidates[0]  # "Schulgebäude": the ontology term is narrower than the legal term
    assert building.objectId.endswith("#SchoolBuilding") and building.suggestedPredicate == "skos:narrowMatch"
    assert suggestions["Werbeanlagen"].status == "no_match" and suggestions["Werbeanlagen"].candidates == []


def test_never_suggests_exact_match_and_every_candidate_has_evidence_and_a_bounded_score():
    for legal, ontology, _, _ in DOMAINS.values():
        for s in suggest_all(definitions_of(legal)["definitions"], parse_ontology(ontology.read_bytes(), "o.json")):
            for c in s.candidates:
                assert c.suggestedPredicate != "skos:exactMatch"
                assert 0.55 <= c.score <= 1 and c.evidence
            assert [c.rank for c in s.candidates] == list(range(1, len(s.candidates) + 1))
            assert [c.score for c in s.candidates] == sorted((c.score for c in s.candidates), reverse=True)


def test_definitions_without_a_fitting_term_stay_unmapped():
    suggestions = {s.term: s for s in suggest_all(definitions_of(ROBOT_LEGAL)["definitions"],
                                                  parse_ontology(ROBOT_ONTOLOGY.read_bytes(), "o.json"))}
    for term in ("market surveillance authority", "harmonised standard", "substantial modification"):
        assert suggestions[term].status == "no_match" and suggestions[term].candidates == []


def test_the_same_word_with_another_meaning_is_at_most_a_candidate_for_review():
    """'controller' (a person who keeps records) and RobotController (a control cabinet): the names cannot tell them
    apart, so the candidate is offered as narrower, never as a close or exact match, and a reviewer rejects it."""
    s = next(s for s in suggest_all(definitions_of(ROBOT_LEGAL)["definitions"], parse_ontology(ROBOT_ONTOLOGY.read_bytes(), "o.json"))
             if s.term == "controller")
    assert s.candidates[0].objectId.endswith("#RobotController") and s.candidates[0].suggestedPredicate == "skos:narrowMatch"


def test_a_relation_property_ranks_below_the_class_it_points_to():
    """`Guardrail/toeboards` (range Toeboard) and `Toeboard`: the definition of a thing maps to the class."""
    s = next(s for s in suggest_all(definitions_of(EQUIPMENT_LEGAL)["definitions"], parse_ontology(EQUIPMENT_ONTOLOGY.read_bytes(), "o.json"))
             if s.term == "Fußleiste")
    ids = [c.objectId.split("#")[1] for c in s.candidates]
    assert ids.index("Toeboard") < ids.index("Guardrail/toeboards")
    relation = next(c for c in s.candidates if c.objectId.endswith("Guardrail/toeboards"))
    assert any(e.measure == "relation_not_the_thing" for e in relation.evidence)


def test_identical_labels_in_two_namespaces_are_both_offered_and_flagged_as_alike():
    ontology = parse_ontology(TURTLE.encode(), "v.ttl")
    definition = {"id": "def-0000000000000001", "term": {"original": "guard", "aliases": []}, "text": "‘guard’ means a fixed barrier.",
                  "provenance": {"anchorElementId": "x", "citation": None}, "scope": {"kind": "document"}}
    s = Matcher(ontology).suggest(definition)
    ids = {c.objectId for c in s.candidates}
    assert {"https://example.invalid/fictional-machinery#Guard", "https://example.invalid/fictional-safety#Guard"} <= ids
    assert "several_candidates_score_alike" in s.warnings


def test_property_names_shared_by_several_classes_are_flagged():
    ontology = parse_ontology(json.dumps(terminus({"@type": "Class", "@id": "Room", "width": "xsd:decimal"},
                                                  {"@type": "Class", "@id": "Door", "width": "xsd:decimal"})).encode(), "o.json")
    definition = {"id": "def-0000000000000002", "term": {"original": "width", "aliases": []}, "text": "The width is measured inside.",
                  "provenance": {"anchorElementId": "x"}, "scope": {"kind": "document"}}
    s = Matcher(ontology).suggest(definition)
    assert len(s.candidates) == 2 and "property_name_shared_by_several_classes" in s.warnings
    assert "several_candidates_score_alike" in s.warnings


def test_ambiguous_and_scoped_definitions_carry_warnings():
    definitions = definitions_of(SCHOOL_LEGAL)["definitions"]
    d = dict(definitions[0], validation={"status": "ambiguous", "reasons": ["elliptical_antecedent"]}, uncertainty=["ambiguous_term"],
             scope={"kind": "section", "governsElementId": "par-3"}, sameTermIds=["def-0000000000000009"])
    s = Matcher(parse_ontology(SCHOOL_ONTOLOGY.read_bytes(), "o.json")).suggest(d)
    assert {"definition_ambiguous", "definition_ambiguous_term", "definition_scope_limited", "term_defined_more_than_once"} <= set(s.warnings)


_RUN_ALL_DOMAINS = """
import hashlib, json, sys
from ontology_samples import TURTLE
from synthetic_domains import EQUIPMENT_LEGAL, EQUIPMENT_ONTOLOGY, ROBOT_LEGAL, ROBOT_ONTOLOGY, SCHOOL_LEGAL, SCHOOL_ONTOLOGY
from odos.definitions import extract_definitions
from odos.ontology_mapping.matching import suggest_all
from odos.ontology_mapping.parsers import parse_ontology
out = []
for legal, data, name in [(ROBOT_LEGAL, ROBOT_ONTOLOGY.read_bytes(), "o.json"), (EQUIPMENT_LEGAL, EQUIPMENT_ONTOLOGY.read_bytes(), "o.json"),
                          (SCHOOL_LEGAL, SCHOOL_ONTOLOGY.read_bytes(), "o.json"), (ROBOT_LEGAL, TURTLE.encode(), "o.ttl")]:
    ontology = parse_ontology(data, name)
    out.append([t.model_dump() for t in ontology.terms])
    out.append([s.model_dump() for s in suggest_all(extract_definitions(legal).dump()["definitions"], ontology)])
print(hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest())
"""


def test_matching_is_deterministic_across_processes():
    """Parsing and ranking give the same result in every process: Python's string hash (and so set order) changes per
    process, and a tie broken by set order once changed which terms were compared."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    here = Path(__file__).resolve().parent
    digests = set()
    for seed in ("0", "1", "2", "3", "7", "11"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": os.pathsep.join([str(here), os.environ.get("PYTHONPATH", "")])}
        done = subprocess.run([sys.executable, "-c", _RUN_ALL_DOMAINS], env=env, capture_output=True, text=True, check=True)
        digests.add(done.stdout.strip())
    assert len(digests) == 1


def test_normalization_keys():
    assert tx.key("Gebäude") == tx.key("Gebaeude") == tx.key("gebäude")
    assert tx.key("Geschoss") == tx.key("Geschosse") and tx.key("Raum") == tx.key("Räume")
    assert tx.key("OccupiedRoom") == tx.key("occupied_room") == tx.key("occupied-room")
    assert tx.tokens("Notwendiger Treppenraum / Treppenhaus") == ("notwendig", "treppenraum", "treppenhaus")
    assert lead_terms("Notwendiger Treppenraum / Treppenhaus (MBO § 35): enclosed stairwell (stair well).") == [
        "Notwendiger Treppenraum", "Treppenhaus", "stair well"]


def test_rare_definition_words_are_chosen_without_set_order():
    """When more than eight words of a definition are equally rare, the eight looked up are the first by spelling, not
    the first in set order (which differs between processes)."""
    words = ["kalibrierung", "zwischenlage", "abdeckblech", "fuehrungsrolle", "dichtleiste", "spannhebel", "lagerbock",
             "gleitschiene", "anschlagwinkel", "querstrebe", "haltebuegel", "stellschraube"]
    classes = [{"@type": "Class", "@id": f"Part{i}", "@documentation": {"@comment": word}} for i, word in enumerate(words)]
    matcher = Matcher(parse_ontology(json.dumps(terminus(*classes)).encode(), "parts.json"))
    tokens = tx.tokens(" ".join(words))
    assert len({matcher.idf[t] for t in tokens}) == 1  # all equally rare
    chosen = sorted(tokens)[:8]
    expected = {f"https://example.invalid/t#Part{i}" for i, word in enumerate(words) if tx.tokens(word)[0] in chosen}
    assert matcher._blocked([], tokens) == expected


def bare_definition(term: str, text: str) -> dict:
    return {"id": "def-1", "term": {"original": term, "aliases": [], "designations": []}, "text": text,
            "scope": {"kind": "document"}, "provenance": {"anchorElementId": "p1"}}


def test_a_term_found_only_in_another_inflection_in_a_description_is_offered():
    """'Sonderbauten' (an irregular plural) and a description that says 'Sonderbau': the description words are looked up
    by their beginning, then scored by trigram similarity; an unrelated word with the same beginning is not offered."""
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "Classification", "@documentation": {"@comment": "The building is declared a Sonderbau."}},
        {"@type": "Class", "@id": "Window", "@documentation": {"@comment": "A Sonderanfertigung of a window frame."}})).encode(), "o.json")
    s = Matcher(ontology).suggest(bare_definition("Sonderbauten", "Sonderbauten sind Anlagen besonderer Art oder Nutzung."))
    assert [c.objectId for c in s.candidates] == ["https://example.invalid/t#Classification"]
    assert s.candidates[0].evidence[0].measure == "term_inflection_in_description" and s.candidates[0].suggestedPredicate == "skos:relatedMatch"


def test_a_term_that_is_only_a_part_of_a_hyphenated_compound_in_a_description_is_not_offered():
    """'Anlagen' and a description that says 'Pumpen-Anlage': the compound names a narrower thing, so the class is no
    candidate for the general term; the term as a word of its own, and the whole compound as a term, are found as before."""
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "PumpRoom", "@documentation": {"@comment": "Pumpenraum / Pumpen-Anlage; kein Lager."}},
        {"@type": "Class", "@id": "Plant", "@documentation": {"@comment": "Eine Anlage im Sinne der Vorschrift."}})).encode(), "o.json")
    general = Matcher(ontology).suggest(bare_definition("Anlagen", "Anlagen sind ortsfeste Einrichtungen."))
    assert [c.objectId.rsplit("#", 1)[1] for c in general.candidates] == ["Plant"]
    compound = Matcher(ontology).suggest(bare_definition("Pumpen-Anlage", "Eine Pumpen-Anlage fördert Wasser."))
    assert [c.objectId.rsplit("#", 1)[1] for c in compound.candidates][:1] == ["PumpRoom"]
    assert tx.names_phrase("zwei Türen und eine Brandschutz-Tür", tx.tokens("Tür")) and not tx.names_phrase("eine Brandschutz-Tür", tx.tokens("Tür"))


def test_equal_scores_are_ordered_by_how_close_the_description_is_to_the_definition():
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "A", "@documentation": {"@comment": "Sonderbau label."}},
        {"@type": "Class", "@id": "B", "@documentation": {"@comment": "Sonderbau Nutzung."}},
        *({"@type": "Class", "@id": f"Other{i}", "@documentation": {"@comment": f"Garage Schule Nutzung Raum Anlage Art {i}"}}
          for i in range(6)))).encode(), "o.json")
    s = Matcher(ontology).suggest(bare_definition("Sonderbauten", "Sonderbauten sind Anlagen und Räume besonderer Art oder Nutzung, die einen "
                                                  "der Tatbestände erfüllen: Hochhäuser, Garagen, Verkaufsstätten, Schulen, Krankenhäuser."))
    assert [c.objectId.rsplit("#", 1)[1] for c in s.candidates] == ["B", "A"] and s.candidates[0].score == s.candidates[1].score


# ── matcher 1.2.0: symbols, elliptic compounds, longer terms of the same document, false compound heads ──────────────
def symbol_definition(symbol: str, meaning: str) -> dict:
    return {"id": f"def-{symbol}", "term": {"original": symbol, "aliases": [], "designations": []}, "kind": "symbol", "category": "symbol",
            "definiens": {"text": meaning}, "text": f"{symbol} {meaning}", "scope": {"kind": "document"}, "provenance": {"anchorElementId": "t1"}}


def local_ids(suggestion) -> list[str]:
    return [c.objectId.rsplit("#", 1)[1] for c in suggestion.candidates]


BELL_ONTOLOGY = terminus(
    {"@type": "Class", "@id": "Bell", "rim_width_mm": {"@type": "Optional", "@class": "xsd:decimal"},
     "swing_gap_mm": {"@type": "Optional", "@class": "xsd:decimal"}, "mass_kg": {"@type": "Optional", "@class": "xsd:decimal"},
     "total_gap_mm": {"@type": "Optional", "@class": "xsd:decimal"},
     "@documentation": {"@comment": "Glocke: a cast bell of the tower.", "@properties": {
         "rim_width_mm": "Rim width b (Breite des Schlagrings) in millimetres (mm).",
         "swing_gap_mm": "Free gap q to the yoke in millimetres (mm).",
         "mass_kg": "Mass per 5 q of bronze in kilograms (kg).",
         "total_gap_mm": "Sum of both gaps in millimetres (mm); equals 2 times the free gap q."}}})


def test_a_symbol_is_matched_by_the_quantity_it_stands_for_and_by_the_symbol_a_description_introduces():
    matcher = Matcher(parse_ontology(json.dumps(BELL_ONTOLOGY).encode(), "o.json"))
    named = matcher.suggest(symbol_definition("b", "Breite des Schlagrings"))  # the description documents the quantity's name
    assert local_ids(named) == ["Bell/rim_width_mm"] and named.candidates[0].suggestedPredicate == "skos:closeMatch"
    assert {(e.measure, e.subjectField) for e in named.candidates[0].evidence} >= {("documented_name_equality", "symbol_meaning"),
                                                                                  ("symbol_in_description", "symbol")}
    # no documented name in the definition's language: only the symbol the description introduces its quantity with.
    # "5 q" (a unit after a number) and "… the free gap q" in a later statement of another description do not introduce it
    written = matcher.suggest(symbol_definition("q", "Freier Abstand zum Joch"))
    assert local_ids(written) == ["Bell/swing_gap_mm"]
    assert (written.candidates[0].suggestedPredicate, written.candidates[0].evidence[0].measure) == ("skos:relatedMatch", "symbol_in_description")
    assert "term_too_short_for_matching" not in written.warnings
    # case matters, and a symbol that reads like a function word is never looked up
    assert matcher.suggest(symbol_definition("Q", "Wärmemenge im Turm")).status == "no_match"
    article = matcher.suggest(symbol_definition("a", "Wärmemenge im Turm"))
    assert article.status == "no_match" and "term_too_short_for_matching" not in article.warnings  # the quantity's name was tried
    # a short term that is no symbol definition is still not matched by its letters
    assert "term_too_short_for_matching" in matcher.suggest(bare_definition("q", "q ist der freie Abstand.")).warnings


def test_the_words_of_a_symbols_meaning_are_no_compound_head():
    """"Höhe der Brüstung über dem Boden" describes a quantity; that a documented name ends with its last words ("fester
    Boden") makes that element neither narrower nor broader than the symbol."""
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "Floor", "@documentation": {"@comment": "Fußboden (fester Boden): the walking surface."}})).encode(), "o.json")
    assert Matcher(ontology).suggest(symbol_definition("k", "Höhe der Brüstung über festem Boden")).status == "no_match"
    assert local_ids(Matcher(ontology).suggest(bare_definition("Boden", "Boden ist die begehbare Fläche."))) == ["Floor"]  # a term still is


def test_an_elliptic_compound_in_a_description_is_read_written_out():
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Enum", "@id": "TestKind", "@value": ["first", "second"],
         "@documentation": {"@comment": "Kind of test: Werk-/Turm-Klangprüfung; Sichtprüfung."}})).encode(), "o.json")
    for term in ("Werk-Klangprüfung", "Turm-Klangprüfung"):
        s = Matcher(ontology).suggest(bare_definition(term, f"Die {term} ist die Prüfung des Klangs."))
        assert local_ids(s) == ["TestKind"] and s.candidates[0].evidence[0].measure == "term_phrase_in_description"
    assert tx.expand_ellipsis("A-/B-/C-Wert und Vor- und Haupt-Probe") == "A-Wert / B-Wert / C-Wert und Vor-Probe und Haupt-Probe"
    assert tx.expand_ellipsis("Ein- und Ausgänge, Pumpen-Anlage") == "Ein- und Ausgänge, Pumpen-Anlage"  # where the first divides is not known


def test_a_description_that_uses_a_longer_term_of_the_document_does_not_use_the_term_inside_it():
    """'Glocke' and 'gesprungene Glocke' are both defined: a description about 'gesprungene Glocken' names the longer
    term. The class whose description uses the bare term is still found, and without the longer definition (another
    document) the phrase counts as before."""
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "RepairNote", "@documentation": {"@comment": "Reparaturvermerk für gesprungene Glocken, issued by the founder."}},
        {"@type": "Class", "@id": "Carillon", "@documentation": {"@comment": "Glockenspiel: mehr als eine Glocke an einem Rahmen."}})).encode(), "o.json")
    bell = bare_definition("Glocke", "Eine Glocke ist ein gegossener Klangkörper.")
    cracked = dict(bare_definition("gesprungene Glocke", "Eine gesprungene Glocke ist eine Glocke mit einem Riss."), id="def-2")
    both = {s.term: local_ids(s) for s in suggest_all([bell, cracked], ontology)}
    assert both == {"Glocke": ["Carillon"], "gesprungene Glocke": ["RepairNote"]}
    assert set(local_ids(suggest_all([bell], ontology)[0])) == {"Carillon", "RepairNote"}


def test_a_derivational_ending_with_one_letter_before_it_is_no_compound_head():
    """'Verstrebung' ends with the letters of the English name 'rung', but '-ung' only derives the noun; a real compound
    head of the same length ('Turmwand', 'wand') still makes the class broader."""
    ontology = parse_ontology(json.dumps(terminus({"@type": "Class", "@id": "Rung"}, {"@type": "Class", "@id": "Wand"})).encode(), "o.json")
    assert Matcher(ontology).suggest(bare_definition("Verstrebung", "Die Verstrebung steift den Glockenstuhl aus.")).status == "no_match"
    wall = Matcher(ontology).suggest(bare_definition("Turmwand", "Die Turmwand trägt den Glockenstuhl."))
    assert local_ids(wall) == ["Wand"] and wall.candidates[0].suggestedPredicate == "skos:broadMatch"


def test_german_plurals_in_ungen_share_the_key_of_their_singular():
    from odos.ontology_mapping import text as tx
    assert tx.key("Rohrleitungen") == tx.key("Rohrleitung") and tx.key("dauerhafte Verbindungen") == tx.key("dauerhafte Verbindung")


def test_a_symbol_written_with_a_space_is_the_symbol_the_description_introduces():
    from odos.ontology_mapping.matching import _introduces, _symbol
    definition = {"category": "symbol", "term": {"original": "R e/t"}}
    assert _symbol(definition) == "Re/t" and _introduces("Upper yield strength Re/t at temperature t", "Re/t")


def test_a_parenthesis_in_the_explanation_glosses_a_word_and_is_never_accepted_on_its_own():
    """`Garage or other building without habitable rooms (Aufenthaltsräume) and fireplaces (Feuerstätten)`: the
    parentheses gloss words of the explanation, not the class. They stay candidates for the reviewer, but a definition
    of 'Feuerstätten' is not accepted automatically as the ancillary building (nor 'Kellergeschoss' as a whole enum)."""
    assert documented_names("Ancillary building (Nebengebäude) standing in a distance area.") == [
        ("Nebengebäude", True)]
    assert documented_names("Garage or other building without habitable rooms (Aufenthaltsräume) and fireplaces "
                            "(Feuerstätten).") == [("Aufenthaltsräume", False), ("Feuerstätten", False)]
    assert documented_names("Storey kind: basement (Kellergeschoss) or attic (Dachgeschoss).") == [
        ("Storey kind", True), ("Kellergeschoss", False), ("Dachgeschoss", False)]
    assert documented_names("Geschoss (Storey): a floor of the building.") == [("Geschoss", True), ("Storey", True)]
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "AncillaryBuilding", "@documentation": {"@comment": "Garage or other building without "
         "habitable rooms (Aufenthaltsräume) and fireplaces (Feuerstätten) standing in a distance area."}},
        {"@type": "Class", "@id": "Hearth", "@documentation": {"@comment": "Feuerstätte (fireplace): a fire place."}})).encode(), "o.json")
    gloss = Matcher(ontology).suggest(bare_definition("Feuerstätten", "Feuerstätten sind in oder an Gebäuden ortsfest benutzte Anlagen."))
    ancillary = next(c for c in gloss.candidates if c.objectId.endswith("#AncillaryBuilding"))
    assert {e.objectField for e in ancillary.evidence if e.stage == "synonym"} == {"description_gloss"}
    assert auto_acceptable({"candidates": [ancillary.model_dump()], "warnings": []}, "class") is None
    named = Matcher(ontology).suggest(bare_definition("Feuerstätte", "Feuerstätten sind ortsfest benutzte Anlagen."))
    hearth = next(c for c in named.candidates if c.objectId.endswith("#Hearth"))
    assert auto_acceptable({"candidates": [hearth.model_dump()], "warnings": []}, "class")["objectId"].endswith("#Hearth")
