"""Corrections that make a finding disappear by making the rule worse, on invented wording (a fictional ordinance on
boat jetties; no real provision). Each guard has the harmful correction it stops and a faithful correction of the same
kind that it must let through. The harmful forms are the kinds a model returned in archived runs; none of their text or
rules is used here.

Covered: a `known` gate on applicability, a phrase that says by what a requirement is measured turned into a
condition, a required state moved into the condition, a condition of the provision removed as "invented", a fact the
provision names lost, a requirement emptied or reduced to the existence of an object, a negated requirement and a
reversed limit; and the finding that asked for most of them (`condition_not_in_logic` on a measuring phrase)."""

from __future__ import annotations

import copy

import pytest

from odos.llm.extraction import correction
from odos.rule_json.fidelity import norm, qualifies
from odos.rule_json.validate import validate

FACTS = {
    "bootssteg.breite": {"label": "Breite", "type": "quantity", "unit": "m"},
    "bootssteg.personenzahl": {"label": "zulässige Personenzahl", "type": "integer"},
    "bootssteg.nutzungsdauer": {"label": "Dauer der Nutzung", "type": "duration"},
    "bootssteg.hat_gelaender": {"label": "Geländer vorhanden", "type": "boolean"},
    "bootssteg.oeffentlich": {"label": "öffentlich zugänglich", "type": "boolean"},
    "bootssteg.wassertiefe_erfordert_leiter": {"label": "Wassertiefe erfordert eine Rettungsleiter", "type": "boolean"},
    "bootssteg.nachts_genutzt": {"label": "nachts genutzt", "type": "boolean"},
    "bootssteg.beleuchtung_nutzung_entsprechend": {"label": "Beleuchtung der Nutzung entsprechend", "type": "boolean"},
    "bootssteg.nutzung_beruecksichtigt": {"label": "Art der Nutzung berücksichtigt", "type": "boolean"},
    "bootssteg.leitern": {"label": "Rettungsleitern", "type": "collection", "items": "leiter"},
    "bootssteg.leiter_gekennzeichnet": {"label": "Rettungsleiter gekennzeichnet", "type": "boolean"},
    "bootssteg.belastung": {"label": "Belastung", "type": "quantity", "unit": "m"},
}
# the provision (one paragraph, three sentences): the second and third continue the first
PROVISION = norm("Erfordert die Wassertiefe eine Rettungsleiter, ist sie am Bootssteg anzubringen. Die Rettungsleiter ist zu "
                 "kennzeichnen. Bootsstege sind entsprechend ihrer zulässigen Personenzahl und der Dauer der Nutzung mit Sitzbänken "
                 "auszustatten.")


def rule(**parts):
    return {"id": "r-1", "type": "requirement", "modality": "must", "subject": "bootssteg", "src": ["doc/art-5/para-1"], **parts}


def changed(record, **parts):
    out = copy.deepcopy(record)
    for key, value in parts.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def f(name):
    return {"fact": name}


def regression(before, after, *codes, named=()):
    return correction.regression(before, after, set(codes), {}, FACTS, PROVISION, {*codes, *named})


BENCHES = rule(text="Bootsstege sind entsprechend ihrer zulässigen Personenzahl und der Dauer der Nutzung mit Sitzbänken auszustatten.",
               reading={"modal": "sind … auszustatten", "conditions": ["entsprechend ihrer zulässigen Personenzahl und der Dauer der Nutzung"]},
               require={"evidence": "Sitzbänke entsprechend Personenzahl und Nutzungsdauer", "id": "sitzbaenke"})
LIGHT = rule(text="Die Beleuchtung ist in Abhängigkeit von der Art der Nutzung zu bemessen.",
             reading={"modal": "ist … zu bemessen", "conditions": ["in Abhängigkeit von der Art der Nutzung"]},
             require=f("bootssteg.beleuchtung_nutzung_entsprechend"))
MARKED = rule(text="Die Rettungsleiter ist zu kennzeichnen.",
              reading={"modal": "ist zu kennzeichnen", "conditions": ["Erfordert die Wassertiefe eine Rettungsleiter"]},
              when=f("bootssteg.wassertiefe_erfordert_leiter"), require=f("bootssteg.leiter_gekennzeichnet"))
RAILING = rule(text="Öffentlich zugängliche Bootsstege müssen ein Geländer haben und mindestens 2 m breit sein.",
               reading={"modal": "müssen", "conditions": ["Öffentlich zugängliche Bootsstege"]}, when=f("bootssteg.oeffentlich"),
               require={"op": "and", "args": [f("bootssteg.hat_gelaender"), {"op": ">=", "args": [f("bootssteg.breite"), {"value": 2, "unit": "m"}]}]})


# ── a missing fact never decides applicability ────────────────────────────────────────────────────────────────────────
def test_a_correction_must_not_make_a_rule_apply_only_when_a_fact_is_recorded():
    gate = changed(BENCHES, when={"op": "and", "args": [{"op": "known", "args": [f("bootssteg.personenzahl")]},
                                                        {"op": "known", "args": [f("bootssteg.nutzungsdauer")]}]})
    assert "only when a fact is recorded" in regression(BENCHES, gate, "condition_not_in_logic")
    # the wording itself makes "is known" the condition: a correction may state it
    stated = changed(BENCHES, text="Soweit die Personenzahl bekannt ist, sind Sitzbänke vorzusehen.",
                     reading={"modal": "sind … vorzusehen", "conditions": ["Soweit die Personenzahl bekannt ist"]})
    assert regression(stated, changed(stated, when={"op": "known", "args": [f("bootssteg.personenzahl")]}), "condition_not_in_logic") is None


# ── by what a requirement is measured is no condition of its applicability ────────────────────────────────────────────
@pytest.mark.parametrize("quote, measures", [
    ("entsprechend ihrer zulässigen Personenzahl und der Dauer der Nutzung", True),
    ("in Abhängigkeit von der Art der Nutzung", True),
    ("je nach Wassertiefe", True),
    ("nach Maßgabe der Hafenordnung", True),
    ("depending on the number of persons", True),
    ("in accordance with the mooring plan", True),
    ("wenn der Steg nachts genutzt wird", False),
    ("soweit dies entsprechend der Nutzung erforderlich ist", False),   # a conditional clause stays a condition
    ("if required according to the mooring plan", False),
    ("Öffentlich zugängliche Bootsstege", False),
])
def test_a_phrase_that_says_by_what_a_requirement_is_measured_is_told_from_a_condition(quote, measures):
    assert any(qualifies(quote, language) for language in ("de", "en")) is measures


def findings(record, code):
    rs = {"schemaVersion": "3.0", "document": {"id": "odos-test-bootssteg-002", "language": "de"}, "entities": {"bootssteg": {"label": "Bootssteg"}, "leiter": {"label": "Leiter"}},
          "facts": copy.deepcopy(FACTS), "rules": [{**copy.deepcopy(record), "review": {"status": "draft", "origin": "handwritten"}}]}
    legal = {"schemaVersion": "1.0", "id": "odos-test-bootssteg-002", "language": "de", "structure": [
        {"id": "doc/art-5", "type": "article", "number": "5", "title": "Ausstattung", "children": [
            {"id": "doc/art-5/para-1", "type": "paragraph", "number": "1", "text": record["text"]}]}]}
    return [x for x in validate(rs, legal).findings if x["code"] == code and x["rule"] == record["id"]]


def test_a_measuring_phrase_quoted_as_a_condition_asks_for_no_condition_but_a_conditional_clause_does():
    assert findings(BENCHES, "condition_not_in_logic") == []
    assert findings(LIGHT, "condition_not_in_logic") == []
    night = changed(LIGHT, reading={"modal": "ist … zu bemessen", "conditions": ["wenn der Steg nachts genutzt wird"]})
    assert len(findings(night, "condition_only_quoted")) == 1  # the counterpart: a real condition without a place


def test_a_correction_must_not_turn_the_measure_into_a_condition():
    gate = changed(LIGHT, when=f("bootssteg.nutzung_beruecksichtigt"))
    assert "by what the requirement is measured" in regression(LIGHT, gate, named=["condition_not_in_logic"])
    # a condition that another quote of the reading carries is added as before
    both = changed(LIGHT, reading={"modal": "ist … zu bemessen", "conditions": ["in Abhängigkeit von der Art der Nutzung", "wenn der Steg nachts genutzt wird"]})
    assert regression(both, changed(both, when=f("bootssteg.nachts_genutzt")), named=["condition_not_in_logic"]) is None


def test_what_a_rule_requires_moves_into_its_condition_only_when_a_problem_is_about_a_condition():
    moved = changed(RAILING, when={"op": "and", "args": [f("bootssteg.oeffentlich"), f("bootssteg.hat_gelaender")]},
                    require={"op": ">=", "args": [f("bootssteg.breite"), {"value": 2, "unit": "m"}]})
    assert "moves what the rule requires (bootssteg.hat_gelaender) into its condition" in regression(RAILING, moved, "boolean_for_object")
    # ... and only what the quoted clause states: here the railing is one of the two things that are required
    assert "changes what the rule requires" in regression(RAILING, moved, named=["condition_not_in_logic"])
    with_railing = changed(RAILING, text="Öffentlich zugängliche Bootsstege mit Geländer müssen mindestens 2 m breit sein.",
                           reading={"modal": "müssen", "conditions": ["Öffentlich zugängliche Bootsstege", "mit Geländer"]})
    assert regression(with_railing, changed(with_railing, when=moved["when"], require=moved["require"]), named=["condition_not_in_logic"]) is None
    emptied = changed(RAILING, when={"op": "and", "args": [f("bootssteg.oeffentlich"), *RAILING["require"]["args"]]}, require=True)
    assert "changes what the rule requires" in regression(RAILING, emptied, named=["condition_not_in_logic"])
    assert "replaces the requirement by `true`" in regression(RAILING, emptied, named=["condition_not_in_logic", "fact_of_other_entity"])


# ── a condition the provision states is not removed as invented ───────────────────────────────────────────────────────
def test_a_condition_carried_from_another_sentence_of_the_provision_is_not_removed():
    unconditional = changed(MARKED, when=None, reading={"modal": "ist zu kennzeichnen"})
    reason = regression(MARKED, unconditional, "invented_condition", "quote_outside_sources")
    assert "drops a condition that its provision states" in reason and "Erfordert die Wassertiefe" in reason
    # a condition no sentence of the provision states is removed when a confirmed problem says so
    invented = changed(MARKED, when=f("bootssteg.oeffentlich"), reading={"modal": "ist zu kennzeichnen", "conditions": ["bei öffentlich zugänglichen Stegen"]})
    assert regression(invented, changed(invented, when=None, reading={"modal": "ist zu kennzeichnen"}), "invented_condition") is None


def test_a_fact_the_provision_names_is_not_lost_but_may_be_stated_under_another_name():
    lost = changed(MARKED, when=None)  # the reading still quotes the clause; the logic no longer reads the fact
    assert "no longer reads bootssteg.wassertiefe_erfordert_leiter" in regression(MARKED, lost, "invented_condition")
    facts = {**FACTS, "bootssteg.rettungsleiter_wegen_wassertiefe_noetig": {"label": "Rettungsleiter wegen der Wassertiefe nötig", "type": "boolean"}}
    renamed = changed(MARKED, when=f("bootssteg.rettungsleiter_wegen_wassertiefe_noetig"))
    assert correction.regression(MARKED, renamed, {"vague_fact"}, {}, facts, PROVISION, {"vague_fact"}) is None


# ── the requirement stays a requirement ───────────────────────────────────────────────────────────────────────────────
def test_a_requirement_is_not_reduced_to_the_existence_of_an_object():
    exists = {"op": ">=", "args": [{"op": "count", "over": "bootssteg.leitern", "as": "$item", "args": [True]}, 1]}
    assert "mere existence of bootssteg.leitern" in regression(MARKED, changed(MARKED, require=exists), "boolean_for_object")
    assert "mere existence of bootssteg.leitern" in regression(MARKED, changed(MARKED, when=exists), "fact_of_other_entity")
    # the counterpart: the collection with what is required of its items
    stated = {"op": "all", "over": "bootssteg.leitern", "as": "$l", "args": [{"fact": "$l.gekennzeichnet"}]}
    facts = {**FACTS, "leiter.gekennzeichnet": {"label": "Rettungsleiter gekennzeichnet", "type": "boolean"}}
    assert correction.regression(MARKED, changed(MARKED, require=stated), {"boolean_for_object"}, {}, facts, PROVISION, {"boolean_for_object"}) is None


def test_a_part_of_the_requirement_is_dropped_only_when_a_problem_asks_for_it():
    less = changed(RAILING, require=f("bootssteg.hat_gelaender"))
    assert regression(RAILING, less, "wrong_modality") is not None
    assert regression(RAILING, changed(RAILING, require=RAILING["require"]["args"][1]), "invented_condition") is None


def test_a_requirement_is_negated_or_its_limit_reversed_only_when_a_problem_asks_for_it():
    negated = changed(MARKED, require={"op": "not", "args": [MARKED["require"]]})
    assert "negates the requirement" in regression(MARKED, negated, "vague_fact")
    assert regression(MARKED, negated, "reversed_polarity") is None
    width = rule(text="Bootsstege müssen mindestens 2 m breit sein.", reading={"modal": "müssen"},
                 require={"op": ">=", "args": [f("bootssteg.breite"), {"value": 2, "unit": "m"}]})
    upper = changed(width, require={"op": "<=", "args": [f("bootssteg.breite"), {"value": 2, "unit": "m"}]})
    assert "reverses the limit on bootssteg.breite" in regression(width, upper, "vague_fact")
    assert regression(width, upper, "inverted_limit") is None
