"""Regressions from the root-cause analysis of the prompt-10 and prompt-11 runs (a technical standard, a German statute,
an EU regulation): the correct form of every rule those runs got wrong is expressible in Rule JSON 3.0, passes the
validator and evaluates as the wording says. One defect was the validator's (an aggregate over a relation), one the
parser's (a citation number taken as a Satz number, see `tests/parsing/test_sentence_markers.py`); the others were the model's,
led by the prompt, which version 12 addresses (`odos.llm.extraction.prompt`).

Every fixture is fictional and written for these tests."""

from __future__ import annotations

import copy

from odos.llm.extraction import prompt
from odos.llm.extraction.runner import write_forms
from odos.rule_json.schemas import rule_set_validator
from odos.rule_json.validate import validate
from rule_json_v3 import oracle as H

mm = lambda v: {"value": v, "unit": "mm"}  # noqa: E731


def obj(entity, **facts):
    return {"entity": entity, "facts": {f"{entity}.{k}": v for k, v in facts.items()}, "evidence": {}}


def rule_set(entities, facts, rules, scopes=()):
    return {"schemaVersion": "3.0", "document": {"id": "doc", "language": "de"}, "entities": {e: {"label": e.title()} for e in entities},
            "facts": facts, "scopes": list(scopes), "rules": rules}


def invalid(rs):
    assert list(rule_set_validator().iter_errors(rs)) == []
    return [(f.get("rule"), f["code"]) for f in validate(rs, None).findings if f["category"] == "invalid_logic"]


def status(rs, rule_id, o):
    data = H.RuleSet(rs)
    return H.evaluate(data, data.rules[rule_id], o)["status"]


# ── an aggregate over a relation (the validator was too strict) ──────────────────────────────────────────────────────
GELAENDER = ["podest", "gelaender", "leiste"]
GF = {"podest.hoehe": {"label": "Höhe", "type": "quantity", "unit": "mm"},
      "podest.gelaender": {"label": "Geländer", "type": "relation", "items": "gelaender"},
      "gelaender.leiste": {"label": "Leiste", "type": "relation", "items": "leiste"},
      "leiste.hoehe": {"label": "Höhe der Leiste", "type": "quantity", "unit": "mm"}}
HAS = {"id": "r-1", "type": "requirement", "modality": "must", "subject": "podest", "text": "Ein Podest über 500 mm muss ein Geländer haben.",
       "when": {"op": ">", "args": [{"fact": "podest.hoehe"}, mm(500)]},
       "require": {"op": ">=", "args": [{"op": "count", "over": "podest.gelaender", "as": "$g", "args": [True]}, 1]}, "src": ["doc/p-1"]}
IF_ANY = {"id": "r-2", "type": "requirement", "modality": "must", "subject": "gelaender", "text": "Ist eine Leiste vorhanden, muss sie mindestens 100 mm hoch sein.",
          "when": {"op": ">=", "args": [{"op": "count", "over": "gelaender.leiste", "as": "$l", "args": [True]}, 1]},
          "require": {"op": "all", "over": "gelaender.leiste", "as": "$l", "args": [{"op": ">=", "args": [{"fact": "$l.hoehe"}, mm(100)]}]}, "src": ["doc/p-2"]}


def test_an_aggregate_over_a_relation_counts_zero_or_one_object_and_is_valid():
    rs = rule_set(GELAENDER, GF, [HAS, IF_ANY])
    assert invalid(rs) == []
    assert status(rs, "r-1", obj("podest", hoehe=mm(800), gelaender=[])) == "NON_COMPLIANT"
    assert status(rs, "r-1", obj("podest", hoehe=mm(800), gelaender=obj("gelaender"))) == "COMPLIANT"
    assert status(rs, "r-1", obj("podest", hoehe=mm(800))) == "UNKNOWN"  # not recorded: open world
    assert status(rs, "r-2", obj("gelaender", leiste=False)) == "NOT_APPLICABLE"
    assert status(rs, "r-2", obj("gelaender", leiste=obj("leiste", hoehe=mm(90)))) == "NON_COMPLIANT"


def test_an_aggregate_over_a_value_is_still_invalid():
    wrong = {**HAS, "require": {"op": ">=", "args": [{"op": "count", "over": "podest.hoehe", "as": "$h", "args": [True]}, 1]}}
    assert ("r-1", "not_a_collection") in invalid(rule_set(GELAENDER, GF, [wrong]))


# ── a duty about an object that is no component: a state of that object, not `require: true` ────────────────────────
ZONE = ["zone", "wand", "halle"]
ZF = {"zone.wand": {"label": "Wand", "type": "relation", "items": "wand"},
      "wand.halle": {"label": "Halle", "type": "relation", "items": "halle"},
      "zone.frei": {"label": "freigehalten", "type": "boolean"},
      "zone.ueberdeckt_andere_zone": {"label": "überdeckt eine andere Zone", "type": "boolean"},
      "wand.winkel": {"label": "Winkel zur anderen Wand", "type": "quantity", "unit": "deg"},
      "wand.zu_innenhof": {"label": "zu einem Innenhof", "type": "boolean"},
      "halle.klasse": {"label": "Klasse", "type": "enum", "values": ["1", "2", "3"]},
      "halle.in_zonen_zulaessig": {"label": "in Zonen zulässig", "type": "boolean"}}
KEEP_FREE = {"id": "r-3", "type": "requirement", "modality": "must", "subject": "zone", "text": "Vor Wänden sind Zonen freizuhalten.",
             "require": {"fact": "zone.frei"}, "src": ["doc/p-3"]}
NO_OVERLAP = {"id": "r-4", "type": "requirement", "modality": "must_not", "subject": "zone", "text": "Zonen dürfen sich nicht überdecken; dies gilt nicht für …",
              "require": {"fact": "zone.ueberdeckt_andere_zone"}, "src": ["doc/p-4"], "exceptions": [
                  {"when": {"op": ">", "args": [{"fact": "zone.wand.winkel"}, {"value": 75, "unit": "deg"}]}, "effect": "not_applicable", "src": "doc/p-4/nr-1"},
                  {"when": {"op": "and", "args": [{"fact": "zone.wand.zu_innenhof"}, {"op": "in", "args": [{"fact": "zone.wand.halle.klasse"}, ["1", "2"]]}]},
                   "effect": "not_applicable", "src": "doc/p-4/nr-2"},
                  {"when": {"fact": "zone.wand.halle.in_zonen_zulaessig"}, "effect": "not_applicable", "src": "doc/p-4/nr-3"}]}


def test_a_duty_on_a_zone_is_a_state_of_the_zone_and_its_exceptions_read_the_wall_and_hall_through_relations():
    rs = rule_set(ZONE, ZF, [KEEP_FREE, NO_OVERLAP])
    assert invalid(rs) == []
    assert status(rs, "r-3", obj("zone", frei=False)) == "NON_COMPLIANT"
    wall = lambda **f: obj("wand", halle=obj("halle", klasse="3", in_zonen_zulaessig=False), **f)  # noqa: E731
    assert status(rs, "r-4", obj("zone", ueberdeckt_andere_zone=True, wand=wall(winkel={"value": 80, "unit": "deg"}, zu_innenhof=False))) == "NOT_APPLICABLE"
    assert status(rs, "r-4", obj("zone", ueberdeckt_andere_zone=True, wand=wall(winkel={"value": 60, "unit": "deg"}, zu_innenhof=False))) == "NON_COMPLIANT"
    small = obj("wand", winkel={"value": 60, "unit": "deg"}, zu_innenhof=True, halle=obj("halle", klasse="2", in_zonen_zulaessig=False))
    assert status(rs, "r-4", obj("zone", ueberdeckt_andere_zone=True, wand=small)) == "NOT_APPLICABLE"
    # the version the runs produced: `require: true` and a class exception with `when: true`
    as_run = [{**KEEP_FREE, "require": True}, {**NO_OVERLAP, "require": True, "exceptions": NO_OVERLAP["exceptions"][:2] + [{"when": True, "effect": "not_applicable", "src": "doc/p-4/nr-3"}]}]
    assert {c for _, c in invalid(rule_set(ZONE, ZF, as_run))} == {"constant_requirement", "always_true"}


# ── a choice of procedures, a condition only one alternative has, and a condition someone assesses ─────────────────
PF = {"geraet.in_liste_b": {"label": "in Liste B", "type": "boolean"}, "geraet.normkonform": {"label": "nach Normen gebaut", "type": "boolean"}}
A = lambda label, i: {"action": label, "id": i, "by": "Anbieter"}  # noqa: E731
CHOICE = {"id": "r-5", "type": "requirement", "modality": "must", "subject": "geraet", "actor": "Anbieter",
          "text": "Für Geräte der Liste B wendet der Anbieter eines der Verfahren an: a) Eigenkontrolle, nur bei Normkonformität; b) Prüfung und Überwachung; c) Einzelprüfung.",
          "when": {"fact": "geraet.in_liste_b"},
          "require": {"op": "or", "args": [{"op": "and", "args": [{"fact": "geraet.normkonform"}, A("Eigenkontrolle", "a")]},
                                           {"op": "and", "args": [A("Baumusterprüfung", "b1"), A("Überwachung der Fertigung", "b2")]}, A("Einzelprüfung", "c")]},
          "src": ["doc/art-5"]}
ASSESSED = {"id": "r-6", "type": "requirement", "modality": "must", "subject": "geraet", "actor": "Anbieter",
            "text": "Anbieter, die Grund zur Annahme haben, dass ein Gerät nicht konform ist, ergreifen Korrekturmaßnahmen oder rufen es zurück.",
            "when": {"judgement": "Hat der Anbieter Grund zur Annahme, dass das Gerät nicht konform ist?"},
            "require": {"op": "or", "args": [A("Korrekturmaßnahmen ergreifen", "korrektur"), A("Gerät zurückrufen", "rueckruf")]}, "src": ["doc/art-6"]}


def test_a_choice_of_procedures_is_one_or_of_actions_each_with_its_own_condition():
    rs = rule_set(["geraet"], PF, [CHOICE, ASSESSED])
    assert invalid(rs) == []
    found = {(f.get("rule"), f["code"]) for f in validate(rs, None).findings}
    assert ("r-6", "judgement") in found  # the assessment stays with a person
    assert not any(code == "unresolved" for _, code in found)


# ── a scope's exclusions as class facts, one entry each ─────────────────────────────────────────────────────────────
SF = {"geraet.art": {"label": "Art", "type": "enum", "values": ["Gerät", "Zubehör", "anderes"]},
      "geraet.waffe": {"label": "Waffe", "type": "boolean"}, "geraet.ersatzteil": {"label": "Ersatzteil", "type": "boolean"},
      "geraet.vom_ersthersteller": {"label": "vom ursprünglichen Hersteller geliefert", "type": "boolean"}}
SCOPE = {"id": "doc/art-2", "governs": "document", "subject": "geraet", "src": ["doc/art-2"],
         "when": {"op": "in", "args": [{"fact": "geraet.art"}, ["Gerät", "Zubehör"]]},
         "unless": [{"fact": "geraet.waffe", "src": "doc/art-2/b"},
                    {"op": "and", "args": [{"op": "==", "args": [{"fact": "geraet.art"}, "Zubehör"]}, {"fact": "geraet.ersatzteil"}, {"fact": "geraet.vom_ersthersteller"}], "src": "doc/art-2/a"}]}


def test_each_listed_exclusion_of_a_scope_is_a_condition_over_class_facts():
    rs = rule_set(["geraet"], {**PF, **SF}, [CHOICE], [SCOPE])
    assert invalid(rs) == []
    empty = {**SCOPE, "unless": [{"op": "in", "args": [{"fact": "geraet.art"}, []]}]}  # what the EU run wrote for 17 exclusions
    assert (None, "constant") in invalid(rule_set(["geraet"], {**PF, **SF}, [CHOICE], [empty]))


# ── prompt 12 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_second_prompt_example_is_valid_and_shows_what_the_runs_avoided():
    # the examples are written as the model answers; the system turns the write forms into plain 3.0 (prompt 13)
    example = {"schemaVersion": "3.0", "document": {"id": "example"}, **copy.deepcopy(prompt.EXAMPLE_2)}
    for record in [*example["rules"], *example["scopes"]]:
        write_forms(record)
    assert list(rule_set_validator().iter_errors(example)) == []
    assert [f for f in validate(example, None).findings if f["category"] in ("invalid_logic", "potential_issue")] == []
    rules = {r["id"]: r for r in example["rules"]}
    assert rules["r-4.2"]["require"] == {"fact": "archivgut.ausgeliehen"}  # a state, never `true`
    assert "leihrad.akku.ladezustand" in str(prompt.EXAMPLE["rules"])  # a relation path (in the first example)
    assert rules["r-4.3"]["require"]["op"] == "or"  # a choice of procedures
    assert any("judgement" in c for c in rules["r-4.2"]["when"]["args"])  # a condition someone assesses


def test_the_prompt_still_says_that_declaring_what_a_condition_needs_is_no_invention():
    # what prompt 12 introduced after the root-cause analysis is kept by prompt 13, in its shorter wording
    text = prompt.system_prompt({"language": "de", "documentType": "de_legislation"})
    assert prompt.PROMPT_VERSION == "15"
    assert "Declaring what the wording needs is no invention" in text
    assert "a choice left to the addressee" in text and "`require` (of a duty never true)" in text
    assert "take `over` (a collection or relation)" in text
    assert "An exception for a class of objects has that class's condition as `when`." in text
    assert "Never replace what the text spells out" not in text and "Do not invent facts" not in text


