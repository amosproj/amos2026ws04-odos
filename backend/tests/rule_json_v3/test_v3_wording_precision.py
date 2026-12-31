"""What the wording checks report and what they leave alone, where correct rules used to be reported.

A finding on a correct rule costs the reviewer as much as one on a wrong rule, and a wrong correction request costs a
model call. Each case here stands next to a look-alike that must still be reported. All documents are invented."""

from __future__ import annotations

import pytest

from odos.rule_json import units
from odos.rule_json.source_text import quantities

from .records import codes, excepted, f, op, q, quantity, rule, yes_no

CHECKED = yes_no(("seil.geprueft", "täglich geprüft"))
WIDTH = quantity("halle.fluchtwegbreite", "Breite des Fluchtwegs", "m")


# ── quotes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("quote, reported", [
    ("muss geprüft sein", False),  # words left out without an ellipsis
    ("muss … geprüft sein", False),
    ("muss sein geprüft", True),  # another order
    ("muss gereinigt sein", True),  # another word
])
def test_a_quote_may_leave_words_out_but_not_change_them(quote, reported):
    text = "Das Seil muss vor jeder Ausgabe täglich geprüft sein."
    found = codes(rule(text, subject="seil", require=f("seil.geprueft"), reading={"modal": quote}), CHECKED)
    assert ("quote_not_in_source" in found) is reported


@pytest.mark.parametrize("text, quote, modality, language, subject", [
    ("Die Halle darf ohne Aufsicht nicht geöffnet sein.", "darf geöffnet sein", "may", "de", "halle"),
    ("Die Halle darf nur mit Aufsicht geöffnet sein.", "darf geöffnet sein", "may", "de", "halle"),
    ("The hall may only with supervision be open.", "may be open", "may", "en", "hall"),
    # it may also stand before the modal verb
    ("Keinesfalls darf die Halle geöffnet sein.", "darf geöffnet sein", "may", "de", "halle"),
    ("Nur mit Aufsicht darf die Halle geöffnet sein.", "darf geöffnet sein", "may", "de", "halle"),
    ("At no time shall the hall be open.", "shall be open", "must", "en", "hall"),
])
def test_a_quote_that_leaves_out_what_turns_the_sentence_round_is_reported(text, quote, modality, language, subject):
    facts = yes_no((f"{subject}.offen", "geöffnet, open"))
    assert "quote_not_in_source" in codes(rule(text, subject=subject, modality=modality, require=f(f"{subject}.offen"), reading={"modal": quote}),
                                          facts, language=language)


@pytest.mark.parametrize("text, quote, language, subject", [
    ("Wenn keine Aufsicht anwesend ist, muss die Halle geschlossen sein.", "muss geschlossen sein", "de", "halle"),
    ("If no supervisor is present, the hall shall be closed.", "shall be closed", "en", "hall"),
])
def test_a_negation_of_the_condition_does_not_turn_the_duty_round(text, quote, language, subject):
    facts = yes_no((f"{subject}.zu", "geschlossen, closed"))
    found = codes(rule(text, subject=subject, require=f(f"{subject}.zu"), reading={"modal": quote}), facts, language=language)
    assert not found & {"quote_not_in_source", "modality_wording"}


def test_a_quote_with_an_ellipsis_still_says_what_stands_before_its_verb():
    text = "Keinesfalls darf die Halle geöffnet sein."
    opened = rule(text, subject="halle", modality="may", require=f("halle.offen"), reading={"modal": "darf … geöffnet sein"})
    facts = yes_no(("halle.offen", "geöffnet"))
    assert "modality_wording" in codes(opened, facts)
    assert "modality_wording" not in codes({**opened, "modality": "must_not", "reading": {"modal": "Keinesfalls darf"}}, facts)


# ── modal words ───────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, modal, language", [
    ("Eine Prüfung des Seils ist nicht erforderlich.", "ist nicht erforderlich", "de"),
    ("A check of the rope is not required.", "is not required", "en"),
])
def test_what_is_not_required_is_a_permission(text, modal, language):
    subject = "seil" if language == "de" else "rope"
    facts = yes_no((f"{subject}.ungeprueft", "Prüfung des Seils entfällt, check of the rope omitted"))
    waiver = rule(text, subject=subject, modality="may", require=f(f"{subject}.ungeprueft"), reading={"modal": modal})
    assert "modality_wording" not in codes(waiver, facts, language=language)
    assert "modality_wording" in codes({**waiver, "modality": "must"}, facts, language=language)


@pytest.mark.parametrize("text, modal, modality, reported, language", [
    ("Eine Kennzeichnung kann erforderlich sein.", "kann erforderlich sein", "may", False, "de"),
    ("Marking may be required by the operator.", "may be required", "may", False, "en"),
    ("Eine Kennzeichnung ist erforderlich.", "ist erforderlich", "may", True, "de"),
    ("Marking is required.", "is required", "may", True, "en"),
    ("Eine Kennzeichnung ist erforderlich.", "ist erforderlich", "must", False, "de"),
])
def test_what_may_be_required_is_no_duty(text, modal, modality, reported, language):
    subject = "seil" if language == "de" else "rope"
    facts = yes_no((f"{subject}.gekennzeichnet", "Kennzeichnung, marking"))
    found = codes(rule(text, subject=subject, modality=modality, require=f(f"{subject}.gekennzeichnet"), reading={"modal": modal}), facts, language=language)
    assert ("modality_wording" in found) is reported


@pytest.mark.parametrize("text, modal, modality, comparison, reported", [
    ("Der Fluchtweg der Halle darf eine Breite von 2 m nicht unterschreiten.", "darf … nicht unterschreiten", "must", ">=", False),
    ("Der Fluchtweg der Halle muss mindestens 2 m breit sein.", "muss", "must_not", "<", False),
    # no limit: a duty and a prohibition are not interchangeable
    ("Die Halle darf nicht unbeaufsichtigt sein.", "darf nicht", "must", None, True),
])
def test_a_limit_may_be_stated_by_the_other_modality(text, modal, modality, comparison, reported):
    facts = {**WIDTH, **yes_no(("halle.unbeaufsichtigt", "unbeaufsichtigt"))}
    require = op(comparison, f("halle.fluchtwegbreite"), q(2, "m")) if comparison else f("halle.unbeaufsichtigt")
    found = codes(rule(text, subject="halle", modality=modality, require=require, reading={"modal": modal}), facts)
    assert ("modality_wording" in found) is reported
    assert "inverted_limit" not in found and "limit_boundary" not in found


@pytest.mark.parametrize("text, reported", [
    ("Diese Verordnung gilt für gebrauchte Seile.", True),
    ("Diese Hallenordnung gilt für gebrauchte Seile.", True),
    ("Diese Zuordnung gilt für gebrauchte Seile.", False),  # an arrangement the text describes, no act
    ("Diese Anordnung gilt für gebrauchte Seile.", False),
    ("Diese Rangordnung gilt für gebrauchte Seile.", False),
])
def test_only_an_act_has_a_scope(text, reported):
    facts = yes_no(("seil.gebraucht", "gebraucht"), ("seil.zugeordnet", "einer Klasse zugeordnet"))
    assert ("scope_missing" in codes(rule(text, subject="seil", when=f("seil.gebraucht"), require=f("seil.zugeordnet")), facts)) is reported


def test_a_duty_and_a_convention_in_one_sentence_are_two_statements():
    text = "Fluchtwege der Halle müssen mindestens 2 m breit sein; Geländer bleiben bei der Messung außer Betracht."
    duty = rule(text, subject="halle", require=op(">=", f("halle.fluchtwegbreite"), q(2, "m")), reading={"modal": "müssen"})
    assert "convention_as_duty" not in codes(duty, WIDTH)
    of_the_convention = rule(text, subject="halle", require=f("halle.gelaender_unberuecksichtigt"), reading={"modal": "bleiben … außer Betracht"})
    assert "convention_as_duty" in codes(of_the_convention, yes_no(("halle.gelaender_unberuecksichtigt", "Geländer außer Betracht")))


def test_a_convention_that_only_an_exception_cites_makes_the_rule_no_convention():
    duty, convention = "Fluchtwege der Halle müssen mindestens 2 m breit sein.", "Bei Geländern bleibt die Breite außer Betracht."
    record = rule(duty, subject="halle", require=op(">=", f("halle.fluchtwegbreite"), q(2, "m")), reading={"modal": "müssen", "exceptions": ["Bei Geländern"]},
                  exceptions=[{**excepted(f("halle.gelaender"), "Bei Geländern"), "src": "doc/par-1/abs-2"}])
    assert "convention_as_duty" not in codes(record, {**WIDTH, **yes_no(("halle.gelaender", "Geländer"))}, duty, convention, rule_id="r-1")


# ── exceptions ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_an_exception_nobody_took_over_is_named():
    text = "Matten sind zu sichern, ausgenommen fest verklebte Matten."
    facts = yes_no(("matte.gesichert", "gesichert"), ("matte.verklebt", "fest verklebt"))
    without = rule(text, subject="matte", require=f("matte.gesichert"), reading={"modal": "sind … zu sichern"})
    assert "exception_left_out" in codes(without, facts)
    as_exception = {**without, "exceptions": [excepted(f("matte.verklebt"), "ausgenommen fest verklebte Matten")],
                    "reading": {"modal": "sind … zu sichern", "exceptions": ["ausgenommen fest verklebte Matten"]}}
    as_condition = {**without, "when": op("not", f("matte.verklebt")),
                    "reading": {"modal": "sind … zu sichern", "conditions": ["ausgenommen fest verklebte Matten"]}}
    assert "exception_left_out" not in codes(as_exception, facts) | codes(as_condition, facts)


def test_an_exception_of_a_sentence_belongs_to_the_rule_it_is_about():
    text = "Seile sind zu prüfen, und Matten sind zu sichern, ausgenommen fest verklebte Matten."
    facts = {**CHECKED, **yes_no(("matte.gesichert", "gesichert"), ("matte.verklebt", "fest verklebt"))}
    ropes = rule("Seile sind zu prüfen.", subject="seil", require=f("seil.geprueft"), reading={"modal": "sind zu prüfen"})
    mats = {**rule("Matten sind zu sichern, ausgenommen fest verklebte Matten.", subject="matte", require=f("matte.gesichert"),
                   reading={"modal": "sind zu sichern", "exceptions": ["ausgenommen fest verklebte Matten"]},
                   exceptions=[excepted(f("matte.verklebt"), "ausgenommen fest verklebte Matten")]), "id": "r-2"}
    assert "exception_left_out" not in codes([ropes, mats], facts, text)


def test_an_exception_that_another_rule_states_as_its_requirement_is_not_missing():
    text = "Seile sind täglich zu prüfen. Abweichend davon sind Reserveseile monatlich zu prüfen."
    facts = {**CHECKED, **yes_no(("seil.reserveseil", "Reserveseil"), ("seil.monatlich_geprueft", "monatlich geprüft"))}
    general = rule("Seile sind täglich zu prüfen, Reserveseile monatlich.", subject="seil", require=f("seil.geprueft"), reading={"modal": "sind … zu prüfen"},
                   exceptions=[excepted(f("seil.reserveseil"), "Abweichend davon sind Reserveseile monatlich zu prüfen", "replace", require=f("seil.monatlich_geprueft"))])
    assert not codes(general, facts, text) & {"exception_left_out", "exception_not_in_logic", "exception_condition_missing"}


# ── numbers and units as documents write them ─────────────────────────────────────────────────────────────────────────
def stated(text, language):
    return [(x.value, x.unit) for x in quantities(text, language)]


@pytest.mark.parametrize("text, language, value", [
    ("a gap of at most 0,80 m", "en", 0.8), ("a gap of at most 0.80 m", "en", 0.8), ("a load of 1,500 kg", "en", 1500.0),
    ("a load of 12,500.5 kg", "en", 12500.5), ("ein Spalt von höchstens 0,80 m", "de", 0.8), ("eine Last von 1.500 kg", "de", 1500.0),
    ("eine Last von 1.500,5 kg", "de", 1500.5),
])
def test_both_decimal_signs_are_read_in_english(text, language, value):
    assert value in [v for v, _ in stated(text, language)]


def test_a_time_of_day_and_the_next_one_are_no_quantities():
    assert stated("The hall shall be closed by 20:00 hours.", "en") == []
    assert 0.0 not in [v for v, _ in stated("Die Halle ist um 20:00 Uhr zu schließen.", "de")]
    assert stated("The hall shall have a second exit.", "en") == []
    assert [v for v, _ in stated("The lamp may flicker for a second.", "en")] == [1]


@pytest.mark.parametrize("unit", ["rpm", "r/min", "U/min", "min-1", "1/min"])
def test_revolutions_per_minute_in_every_usual_spelling(unit):
    assert units.is_known(unit) and units.to_base(1500, unit) == units.to_base(1500, "1/min")


def test_a_decimal_comma_in_an_english_text_supports_the_value_of_the_rule():
    text = "Ropes shall have a diameter of at least 8,5 mm."
    facts = quantity("rope.diameter", "diameter", "mm")
    right = rule(text, subject="rope", require=op(">=", f("rope.diameter"), q(8.5, "mm")), reading={"modal": "shall have"})
    wrong = rule(text, subject="rope", require=op(">=", f("rope.diameter"), q(85, "mm")), reading={"modal": "shall have"})
    number_codes = {"value_not_in_source", "source_value_missing", "description_only", "threshold_not_in_source", "value_unsupported"}
    assert not codes(right, facts, language="en") & number_codes
    assert codes(wrong, facts, language="en") & number_codes
