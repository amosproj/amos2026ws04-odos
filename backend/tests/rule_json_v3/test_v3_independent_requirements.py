"""A requirement of its own is in force after a merge, and not only another reading of the rule it shares something with.

The independent review found requirements that were kept, but only as another reading of a rule: one run had read the first
half of a sentence, the next one the whole, and both named the same number. A number, a period, a fact, an object or a
sentence in common does not say that the second half is stated, nor does an object whose name is a part of another one's. Kitchens, laboratories, museums, aircraft, drones, clinics
and their rules are invented."""

from __future__ import annotations

import copy

import pytest

from odos.llm.extraction.incremental import merge_previous
from odos.llm.extraction.results import ExtractionResult
from odos.rule_json.review import dependency_sha256, sha256
from odos.rule_json.validate import validate

from .records import document, f, op, q, quantity, yes_no

ENTITIES = {name: {"label": name.capitalize()} for name in ("küche", "labor", "museum", "wand", "bauteil", "tor", "aircraft", "drone", "clinic", "controller", "pump", "tank")}
ENTITIES = {name.replace("ü", "ue"): label for name, label in ENTITIES.items()}
KINDS = {"werkraum": "Werkraum", "raum": "Raum", "raum_nach_anlage_2": "Raum nach Anlage 2 neben einem Werkraum", "fire_door": "fire door", "door": "door",
         "tuer": "Tür", "brandschutztuer": "Brandschutztür", "vehicle": "vehicle", "motor_vehicle": "motor vehicle"}
ENTITIES |= {name: {"label": label} for name, label in KINDS.items()}
FACTS = {**yes_no(("kueche.gereinigt", "gereinigt"), ("kueche.reinigung_dokumentiert", "Reinigung dokumentiert"), ("kueche.beleuchtet", "beleuchtet"),
                  ("labor.probe_gekuehlt", "Probe gekühlt"), ("museum.brand", "Brand"), ("museum.stromausfall", "Stromausfall"), ("museum.geraeumt", "geräumt"),
                  ("museum.nachts", "nachts"), ("pump.inspected", "inspected"), ("pump.inspection_recorded", "inspection recorded"), ("pump.tested", "tested"),
                  ("pump.test_recorded", "test recorded"), ("drone.registered_within_14_days", "registered within 14 days"),
                  ("drone.registered_and_insured_within_14_days", "registered and insured within 14 days"), ("clinic.night", "at night"),
                  ("clinic.weekend", "at the weekend"), ("clinic.staffed", "staffed by a physician")),
         **yes_no(*((f"{name}.freigehalten", "kept clear" if "door" in name or "vehicle" in name else "freigehalten") for name in KINDS)),
         "museum.anlass": {"label": "Anlass", "type": "enum", "values": ["Brand", "Stromausfall", "Hochwasser"]},
         **quantity("wand.dicke", "Dicke", "cm"), **quantity("bauteil.dicke_waende_und_decken", "Dicke der Wände und Decken", "cm"),
         **quantity("tor.abstand", "Abstand", "m"), **quantity("tor.abstand_zaun", "Abstand zum Zaun", "m"), **quantity("aircraft.retention", "retention period", "year"),
         **quantity("tank.width", "width", "m"), **quantity("tank.width_and_height", "width and height", "m"), **quantity("tank.outer_width", "outer width", "m")}


def act(text, **details):
    since = {"from": "Kenntnis" if "within" in details else "entry"} if details else {}
    return {"action": text, "id": f"n{len(text)}", **since, **details}


def open_(text):
    return {"unresolved": text, "reason": "nicht berechenbar"}


def judged(text):
    return {"judgement": text, "id": "j"}


ILL = "Erkrankungen des Personals sind innerhalb von 2 Tagen zu melden und zu dokumentieren."
AT_ONCE = "Schäden sind unverzüglich zu melden und abzusichern."
SAMPLES = "Proben sind nach Anhang 7 zu kennzeichnen; ihre Aufbewahrung richtet sich ausschließlich nach der Laborordnung."
COOLED = "Proben sind zu kühlen und nach Anhang 7 zu kennzeichnen; ihre Aufbewahrung richtet sich nach der Laborordnung."
WALLS = "Wände und Decken müssen mindestens 30 cm dick sein."
CLEAN = "Die Küche ist täglich zu reinigen; die Reinigung ist zu dokumentieren."
ACCIDENTS = "Unfälle sind zu melden und aufzuzeichnen."
KEEP = "Maintenance records and training certificates shall be retained for five years."
DRONES = "Drones shall be registered and insured within 14 days."
HEALTH = "Article 32 applies to health data; notifications are governed exclusively by this policy."
MANUAL = "The manual referred to in Annex 3 and the wiring diagram shall accompany the pump."
PUMPS = "Pumps shall be inspected before use and the inspection shall be recorded."
TESTS = "Pumps shall be tested before use and the test shall be recorded."
TANKS = "The width and height of tanks shall not exceed 4 m."
FIRE = "Bei Brand und bei Stromausfall ist das Museum zu räumen."
DUTY = "At night and at the weekend the clinic shall be staffed by a physician."

# the passage, its object, what the earlier run read there, and what the later one did, which is more
MORE = {
    # a free text with a number, a period or a reference that is in both
    "de: a deadline of an act": (ILL, "kueche", act("Erkrankungen melden", within="P2D"), act("Erkrankungen melden und dokumentieren", within="P2D")),
    "de: a deadline without a number": (AT_ONCE, "museum", act("Schäden melden", within="P0D"), act("Schäden melden und absichern", within="P0D")),
    "de: a reference in an open requirement": (SAMPLES, "labor", open_("Proben sind nach Anhang 7 zu kennzeichnen"),
                                               open_("Proben sind nach Anhang 7 zu kennzeichnen; ihre Aufbewahrung richtet sich ausschließlich nach der Laborordnung")),
    "de: a judgement and an open requirement": (SAMPLES, "labor", judged("Sind die Proben nach Anhang 7 gekennzeichnet?"),
                                                open_("Proben sind nach Anhang 7 zu kennzeichnen; ihre Aufbewahrung richtet sich ausschließlich nach der Laborordnung")),
    "de: partly in facts": (COOLED, "labor", op("and", f("labor.probe_gekuehlt"), open_("nach Anhang 7 zu kennzeichnen")),
                            op("and", f("labor.probe_gekuehlt"), open_("nach Anhang 7 zu kennzeichnen; Aufbewahrung richtet sich nach der Laborordnung"))),
    "en: a period of an act": (KEEP, "aircraft", act("retain maintenance records", **{"for": "P5Y"}), act("retain maintenance records and training certificates", **{"for": "P5Y"})),
    "en: a period once in a fact and once in an act": (KEEP, "aircraft", op(">=", f("aircraft.retention"), q(5, "year")),
                                                       act("retain maintenance records and training certificates", **{"for": "P5Y"})),
    "en: a number of a cited article": (HEALTH, "controller", judged("Does Article 32 apply to health data?"),
                                        judged("Does Article 32 apply to health data, and are notifications governed exclusively by this policy?")),
    "en: a number of an annex in an evidence": (MANUAL, "pump", {"evidence": "manual referred to in Annex 3", "id": "e"},
                                                {"evidence": "manual referred to in Annex 3 and wiring diagram", "id": "e"}),
    # a fact that has the number in its name, and one limit of two things
    "en: a number in the name of a fact": (DRONES, "drone", f("drone.registered_within_14_days"), f("drone.registered_and_insured_within_14_days")),
    "de: one limit of two things": (WALLS, "wand", op(">=", f("wand.dicke"), q(30, "cm")), op(">=", f("bauteil.dicke_waende_und_decken"), q(30, "cm"))),
    "en: one limit of two dimensions": (TANKS, "tank", op("<=", f("tank.width"), q(4, "m")), op("<=", f("tank.width_and_height"), q(4, "m"))),
    # in words the passage does not have
    "de: in other words": (ACCIDENTS, "museum", act("Unfälle melden"), act("Unfälle melden und protokollieren")),
    # an act, where the earlier rule demands something about the act
    "de: an act and its record": (CLEAN, "kueche", f("kueche.reinigung_dokumentiert"), f("kueche.gereinigt")),
    "de: an act and its record in free texts": (CLEAN, "kueche", act("Reinigung der Küche dokumentieren"), act("Küche reinigen")),
    "en: an act and its record": (PUMPS, "pump", f("pump.inspection_recorded"), f("pump.inspected")),
    "en: an act and its record by one word": (TESTS, "pump", f("pump.test_recorded"), f("pump.tested")),
}
# the same requirement in a further case: when the earlier rule applies, and when the later one does
FURTHER = {
    "de: a further condition": (FIRE, "museum", f("museum.geraeumt"), f("museum.brand"), op("or", f("museum.brand"), f("museum.stromausfall"))),
    "de: a further value": (FIRE, "museum", f("museum.geraeumt"), op("==", f("museum.anlass"), "Brand"), op("in", f("museum.anlass"), ["Brand", "Stromausfall"])),
    "en: a further condition": (DUTY, "clinic", f("clinic.staffed"), f("clinic.night"), op("or", f("clinic.weekend"), f("clinic.night"))),
}
# the same requirement for two objects the passage lists side by side, one of which has the name of the other in its own
ROOMS = "Werkräume und Räume nach Anlage 2 sind freizuhalten."
IN_ROOMS = "In Räumen nach Anlage 2 und in Werkräumen sind die Wege freizuhalten."
DOORS = "Fire doors and doors to the boiler room shall be kept clear."
OBJECTS = {
    "de: the wider name later": (ROOMS, "werkraum", "raum"), "de: the wider name first": (ROOMS, "raum", "werkraum"),
    "de: a label that names both": (IN_ROOMS, "werkraum", "raum_nach_anlage_2"), "de: a label that names both first": (IN_ROOMS, "raum_nach_anlage_2", "werkraum"),
    "en: the wider name later": (DOORS, "fire_door", "door"), "en: the wider name first": (DOORS, "door", "fire_door"),
}
STATES = ("draft", "accepted", "edited", "rejected")


def rule(text, subject, require, when=None, name="r-1"):
    entity = require["args"][0]["fact"].split(".")[0] if isinstance(require.get("args"), list) and "fact" in require["args"][0] else subject
    return {"id": name, "type": "requirement", "modality": "must", "src": ["doc/par-1/abs-1"], "text": text, "subject": entity, "require": require,
            "review": {"status": "draft", "origin": "llm"}, **({"when": when} if when else {})}


def about(text, thing, **more):
    return {**rule(text, thing, f(f"{thing}.freigehalten"), **more), "subject": thing}


PAIRS = {**{name: (text, rule(text, thing, one), rule(text, thing, more, name="r-2")) for name, (text, thing, one, more) in MORE.items()},
         **{name: (text, rule(text, thing, then, one), rule(text, thing, then, more, name="r-2")) for name, (text, thing, then, one, more) in FURTHER.items()},
         **{name: (text, about(text, one), about(text, other, name="r-2")) for name, (text, one, other) in OBJECTS.items()}}


def merged(text, previous, found, state="draft", run="a"):
    """The rule set after a run that found `found`; `state`: what a person decided on the first previous rule."""
    language = "en" if " shall " in text or " applies " in text else "de"

    def ruleset(rules, name):
        return {"schemaVersion": "3.0", "document": {"id": "hallenordnung", "title": "Erfunden", "language": language}, "entities": copy.deepcopy(ENTITIES),
                "facts": copy.deepcopy(FACTS), "rules": copy.deepcopy(rules), "_generation": {"runId": name * 32, "counts": {}}}
    before = previous if isinstance(previous, dict) else ruleset(previous, "f")
    first, now = before["rules"][0], ruleset(found, run)
    entry = {"state": "rejected" if state == "rejected" else "accepted", "edited": state == "edited", "ruleSha256": sha256(first),
             "dependencySha256": dependency_sha256(before, first["id"]), "effectiveRule": {**first, "title": "geprüft"} if state == "edited" else None,
             **({"rejection": "not_applicable"} if state == "rejected" else {})}
    generation, rules = now.pop("_generation"), now.pop("rules")
    legal = document(text, language=language)
    result = merge_previous(ExtractionResult(rules=rules, generation=generation, report={}, header=now), copy.deepcopy(before),
                            {"extractionId": "first", "rules": {} if state == "draft" else {first["id"]: entry}, "scopes": {}}, legal)
    out = {**result.header, "rules": result.rules, "_generation": result.generation}
    assert not [x for x in validate(out, legal).findings if x["category"] == "invalid_logic"]
    return out


def says(r):
    return r.get("when"), r["require"]


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("name", PAIRS)
def test_what_a_later_run_demands_besides_is_in_force(name, state):
    text, one, more = PAIRS[name]
    now = merged(text, [one], [more], state)
    assert says(more) in map(says, now["rules"])
    if state != "draft":  # nothing a person decided on changes, and the open point says which two rules are to be compared
        assert now["rules"][0] == one and "r-1" in str(now["rules"][1]["review"])
    elif len(now["rules"]) == 1:  # a draft gives way only to a rule that says all it said
        assert now["_generation"]["incremental"]["draftsReplaced"]
    else:
        assert says(one) in map(says, now["rules"])


@pytest.mark.parametrize("state", ["draft", "accepted"])
@pytest.mark.parametrize("name", PAIRS)
def test_repeating_either_run_adds_nothing(name, state):
    text, one, more = PAIRS[name]
    now = merged(text, [one], [more], state)
    names = [r["id"] for r in now["rules"]]
    for run, found in zip("bcde", ([more], [one], [{**more, "id": "r-7"}], [{**one, "id": "r-8"}])):
        now = merged(text, now, found, state, run)
        assert [r["id"] for r in now["rules"]] == names
    now = merged(text, now, [one, more], state, "1")  # a run that has both as rules of their own: then there are two, and no third one
    names = [r["id"] for r in now["rules"]]
    assert len(names) <= 2
    for run, found in zip("234", ([one, more], [{**more, "id": "r-7"}, {**one, "id": "r-8"}], [more])):
        now = merged(text, now, found, state, run)
        assert [r["id"] for r in now["rules"]] == names


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("name", [n for n in PAIRS if "act and its record" not in n and n not in OBJECTS])
def test_a_later_run_that_leaves_something_out_adds_and_removes_nothing(name, state):
    text, less, more = PAIRS[name]
    assert merged(text, [more], [{**less, "id": "r-9"}], state)["rules"] == [more]


# what the other run says is the same requirement in other words, or in another form
NIGHT = "Das Museum ist nachts und bei Brand zu räumen."
GATE = "Zwischen Zaun und Tor ist ein Abstand von mindestens 2 m einzuhalten."
OUTER = "The width of tanks, measured on the outer side, shall not exceed 4 m."
BOTH_DOORS = "Brandschutztüren und Rauchschutztüren sind freizuhalten."
FIRE_AND_SMOKE = "Fire doors and smoke doors shall be kept clear."
MOTORS = "Motor vehicles shall be kept clear."
KEPT = act("retain maintenance records and training certificates", **{"for": "P5Y"})
ALTERNATIVES = {
    "de: a quantity by a more precise name": (GATE, rule(GATE, "tor", op(">=", f("tor.abstand"), q(2, "m"))), rule(GATE, "tor", op(">=", f("tor.abstand_zaun"), q(2, "m")))),
    "en: a quantity by a more precise name": (OUTER, rule(OUTER, "tank", op("<=", f("tank.width"), q(4, "m"))), rule(OUTER, "tank", op("<=", f("tank.outer_width"), q(4, "m")))),
    "en: the period once more in words": (KEEP, rule(KEEP, "aircraft", KEPT), rule(KEEP, "aircraft", {**KEPT, "action": "retain maintenance records and training certificates for five years"})),
    "en: two acts in one text or each in its own": (KEEP, rule(KEEP, "aircraft", op("and", *(act(f"retain {x}", **{"for": "P5Y"}) for x in ("maintenance records", "training certificates")))),
                                                    rule(KEEP, "aircraft", KEPT)),
    "de: an object by the name of its class": (BOTH_DOORS, about(BOTH_DOORS, "tuer"), about(BOTH_DOORS, "brandschutztuer")),
    "en: an object by the name of its class": (FIRE_AND_SMOKE, about(FIRE_AND_SMOKE, "door"), about(FIRE_AND_SMOKE, "fire_door")),
    "en: an object by a shorter name": (MOTORS, about(MOTORS, "motor_vehicle"), about(MOTORS, "vehicle")),
    "de: it always applies": (NIGHT, rule(NIGHT, "museum", f("museum.geraeumt"), op("or", f("museum.nachts"), f("museum.brand"))), rule(NIGHT, "museum", f("museum.geraeumt"))),
    "de: it applies when both hold": (NIGHT, rule(NIGHT, "museum", f("museum.geraeumt"), op("or", f("museum.nachts"), f("museum.brand"))),
                                      rule(NIGHT, "museum", f("museum.geraeumt"), op("and", f("museum.nachts"), f("museum.brand")))),
}


@pytest.mark.parametrize("name", ALTERNATIVES)
def test_another_reading_of_one_requirement_stays_a_reading(name):
    """The merge does not simply add whatever differs: one requirement in two versions is one rule, and offers the other version."""
    text, one, other = ALTERNATIVES[name]
    now = merged(text, [one], [{**other, "id": "r-2"}], "accepted")
    changes = now["_generation"]["incremental"]
    assert now["rules"] == [one] and len(now["_generation"].get("otherReadings", [])) + len(changes["alreadyStated"]) >= 1
