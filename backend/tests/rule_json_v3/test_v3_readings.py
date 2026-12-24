"""Whether two records state one requirement (`odos.llm.extraction.readings`), and what a merge does with them.

A fact or a sentence in common proves nothing: "indoors at least 30 cm, outdoors at least 50 cm" are two requirements of
one sentence that read the same fact. Taken for two versions of one rule, one of them was lost without a finding. The
climbing hall and its rules are invented."""

from __future__ import annotations

import copy
import itertools

import pytest

from odos.llm.extraction.incremental import merge_previous
from odos.llm.extraction.readings import Names, Reading, compare
from odos.llm.extraction.results import ExtractionResult
from odos.rule_json.fidelity import wording_of
from odos.rule_json.review import dependency_sha256, sha256
from odos.rule_json.validate import validate

from .records import document, f, op, q, quantity, yes_no

ENTITIES = {"matte": {"label": "Matte"}, "seil": {"label": "Seil"}, "kinderseil": {"label": "Kinderseil", "is": "seil"},
            "winde": {"label": "Winde"}, "halle": {"label": "Halle"}, "person": {"label": "Person"}, "haken": {"label": "Haken"},
            "hersteller": {"label": "Hersteller"}, "betreiber": {"label": "Betreiber"}, "ausgang": {"label": "Ausgang"}}
FACTS = {**quantity("matte.hoehe", "Höhe", "cm"), **quantity("seil.dicke", "Dicke", "mm"), **quantity("winde.drehzahl", "Drehzahl", "1/min"),
         **quantity("halle.temperatur", "Temperatur", "°C"), **quantity("matte.breite", "Breite", "cm"),
         **quantity("winde.pruefintervall", "Prüfintervall", "month"), **quantity("winde.wartungsintervall", "Wartungsintervall", "month"),
         "halle.ausgaenge": {"label": "Ausgänge", "type": "collection", "items": "ausgang"},
         "matte.bereich": {"label": "Bereich", "type": "enum", "values": ["innen", "aussen"]},
         "winde.betriebsart": {"label": "Betriebsart", "type": "enum", "values": ["automatik", "einrichten"]},
         "haken.gruppe": {"label": "Gruppe", "type": "enum", "values": ["1", "2", "3"]},
         "winde.betrieb": {"label": "Betrieb", "type": "enum", "values": ["mit Last", "ohne Last"]},
         "winde.zugseil": {"label": "Zugseil", "type": "relation", "items": "seil"},
         "winde.hersteller": {"label": "Hersteller", "type": "relation", "items": "hersteller"}, **quantity("winde.last", "Last", "kg"), **quantity("seil.last", "Last", "kg"),
         **yes_no(("seil.fuer_kinder", "für Kinder"), ("seil.unbeschaedigt", "unbeschädigt"), ("seil.uebungsseil", "Übungsseil"), ("seil.zierseil", "Zierseil"),
                  ("halle.geoeffnet", "geöffnet"), ("halle.sturm", "Sturm"), ("halle.regen", "Regen"), ("person.helm", "trägt Helm"),
                  ("person.vorstieg", "im Vorstieg"), ("person.toprope", "im Toprope"), ("haken.geprueft", "geprüft"), ("haken.gekennzeichnet", "gekennzeichnet"),
                  ("winde.geprueft", "geprüft"), ("matte.geprueft", "geprüft"), ("matte.vorfuehrung", "Vorführung"), ("matte.mit_kindern", "mit Kindern"),
                  ("winde.name", "Name angegeben"), ("hersteller.name", "Name angegeben"), ("winde.name_winde", "Name der Winde angegeben"),
                  ("winde.name_hersteller", "Name des Herstellers angegeben"), ("winde.anschrift_hersteller", "Anschrift des Herstellers angegeben"),
                  ("winde.anschrift_betreiber", "Anschrift des Betreibers angegeben"), ("winde.neu", "neu"), ("winde.nicht_neu", "nicht neu"),
                  ("winde.geeignet", "geeignet"), ("winde.ungeeignet", "ungeeignet"), ("winde.zone_1", "Zone 1"), ("winde.zone_2", "Zone 2"),
                  ("winde.angabe_a", "Angabe a"), ("winde.angabe_b", "Angabe b"))}


def rule(text, **parts):
    return {"id": "r-1", "type": "requirement", "modality": "must", "src": ["doc/par-1/abs-1"], "text": text, "review": {"status": "draft", "origin": "llm"}, **parts}


def is_(fact, value):
    return op("==", f(fact), value)


MATS = "Matten müssen bei Verwendung im Innenbereich mindestens 30 cm und im Außenbereich mindestens 50 cm hoch sein."
WINCH = "Die Drehzahl der Winde darf im Automatikbetrieb höchstens 500 1/min und beim Einrichten höchstens 50 1/min betragen."
ROPES = "Seile müssen mindestens 10 mm, Kinderseile mindestens 8 mm dick sein."
WARM = "In der Halle muss die Temperatur mindestens 15 °C und darf höchstens 26 °C betragen."
SOUND = "Seile müssen unbeschädigt sein; dies gilt nicht für Übungsseile und nicht für Zierseile."
HELMET = "Im Vorstieg müssen Personen einen Helm tragen, im Toprope dürfen sie einen Helm tragen."
STORM = "Die Halle darf bei Sturm nicht geöffnet sein. Sie muss bei Regen geöffnet sein."
HOOKS = "Haken der Gruppen 1 und 2 müssen geprüft, Haken der Gruppe 3 müssen gekennzeichnet und geprüft sein."
SIZE = "Matten müssen mindestens 30 cm hoch und mindestens 30 cm breit sein."
CARE = "Winden sind mindestens alle 12 Monate zu prüfen und mindestens alle 12 Monate zu warten."
BOTH = "Der Hersteller und der Betreiber müssen die Winde prüfen."
REPORT = "Unfälle sind dem Betreiber innerhalb von 3 Tagen und der Behörde innerhalb von 14 Tagen zu melden."
MANUAL = "Die Anleitung der Winde muss den Namen des Herstellers und die Geräuschemission angeben."
EXITS = "Die Halle muss mindestens einen und darf höchstens einen Ausgang haben."
COUNTED = {"op": "count", "over": "halle.ausgaenge", "as": "$a", "args": []}
NAMES = "Der Hersteller muss auf der Winde den Namen der Winde und den Namen des Herstellers angeben."
PLATE = "Auf der Winde sind Name und Anschrift des Herstellers sowie die Anschrift des Betreibers anzugeben."
LOADS = "Die Last der Winde und die Last ihres Seils dürfen höchstens 500 kg betragen."
CHECKS = "Der Betreiber muss die Winde und das Seil prüfen."
USE = "Seile sind vor der Nutzung und nach der Nutzung zu prüfen."
RUNNING = "Winden müssen im Betrieb mit Last und im Betrieb ohne Last geprüft sein."
AGE = "Neue Winden und nicht neue Winden müssen geprüft sein."
FIT = "Geeignete Winden und ungeeignete Winden müssen geprüft sein."
ZONES = "Winden der Zone 1 und Winden der Zone 2 müssen geprüft sein."
LETTERS = "Die Winde muss die Angabe a und die Angabe b tragen."


def told(to, within): return {"action": "Unfälle melden", "id": "melden", "to": to, "within": within, "from": "Unfall"}
def manual(states): return {"evidence": "Anleitung", "id": "anleitung", "states": [states]}
def act(text): return {"action": text, "id": "handlung"}


APART = {
    "conditions of one sentence": (MATS, rule(MATS, subject="matte", when=is_("matte.bereich", "innen"), require=op(">=", f("matte.hoehe"), q(30, "cm"))),
                                   rule(MATS, subject="matte", when=is_("matte.bereich", "aussen"), require=op(">=", f("matte.hoehe"), q(50, "cm")))),
    "operating modes": (WINCH, rule(WINCH, subject="winde", when=is_("winde.betriebsart", "automatik"), require=op("<=", f("winde.drehzahl"), q(500, "1/min"))),
                        rule(WINCH, subject="winde", when=is_("winde.betriebsart", "einrichten"), require=op("<=", f("winde.drehzahl"), q(50, "1/min")))),
    "object categories, by a condition": (ROPES, rule(ROPES, subject="seil", when=op("not", f("seil.fuer_kinder")), require=op(">=", f("seil.dicke"), q(10, "mm"))),
                                          rule(ROPES, subject="seil", when=f("seil.fuer_kinder"), require=op(">=", f("seil.dicke"), q(8, "mm")))),
    "object categories, by the subject": (ROPES, rule(ROPES, subject="seil", require=op(">=", f("seil.dicke"), q(10, "mm"))),
                                          rule(ROPES, subject="kinderseil", require=op(">=", f("seil.dicke"), q(8, "mm")))),
    "two thresholds of one quantity": (WARM, rule(WARM, subject="halle", require=op(">=", f("halle.temperatur"), q(15, "°C"))),
                                       rule(WARM, subject="halle", require=op("<=", f("halle.temperatur"), q(26, "°C")))),
    "obligation and permission": (HELMET, rule(HELMET, subject="person", when=f("person.vorstieg"), require=f("person.helm")),
                                  rule(HELMET, subject="person", modality="may", when=f("person.toprope"), require=f("person.helm"))),
    "prohibition and obligation": (STORM, rule(STORM, subject="halle", modality="must_not", when=f("halle.sturm"), require=f("halle.geoeffnet")),
                                   rule(STORM, subject="halle", when=f("halle.regen"), require=f("halle.geoeffnet"))),
    "values of an enumeration": (HOOKS, rule(HOOKS, subject="haken", when=op("in", f("haken.gruppe"), ["1", "2"]), require=f("haken.geprueft")),
                                 rule(HOOKS, subject="haken", when=is_("haken.gruppe", "3"), require=f("haken.geprueft"))),
    "two acts under two conditions": (HOOKS, rule(HOOKS, subject="haken", when=op("in", f("haken.gruppe"), ["1", "2"]), require=f("haken.geprueft")),
                                      rule(HOOKS, subject="haken", when=is_("haken.gruppe", "3"), require=f("haken.gekennzeichnet"))),
    "one number for two dimensions": (SIZE, rule(SIZE, subject="matte", require=op(">=", f("matte.hoehe"), q(30, "cm"))),
                                      rule(SIZE, subject="matte", require=op(">=", f("matte.breite"), q(30, "cm")))),
    "one interval for two acts": (CARE, rule(CARE, subject="winde", require=op("<=", f("winde.pruefintervall"), q(12, "month"))),
                                  rule(CARE, subject="winde", require=op("<=", f("winde.wartungsintervall"), q(12, "month")))),
    "one act of two persons": (BOTH, rule(BOTH, subject="winde", actor="hersteller", require=f("winde.geprueft")),
                               rule(BOTH, subject="winde", actor="betreiber", require=f("winde.geprueft"))),
    "one report to two recipients": (REPORT, rule(REPORT, subject="halle", require=told("Betreiber", "P3D")), rule(REPORT, subject="halle", require=told("Behörde", "P14D"))),
    "two contents of one document": (MANUAL, rule(MANUAL, subject="winde", require=manual("Name des Herstellers")), rule(MANUAL, subject="winde", require=manual("Geräuschemission"))),
    "at least one and at most one": (EXITS, rule(EXITS, subject="halle", require=op(">=", COUNTED, 1)), rule(EXITS, subject="halle", require=op("<=", COUNTED, 1))),
    # told apart only by the object or the person the rules are about
    "the name of the object and of who acts": (NAMES, rule(NAMES, subject="winde", actor="hersteller", require=f("winde.name_winde")),
                                               rule(NAMES, subject="winde", actor="hersteller", require=f("winde.name_hersteller"))),
    "one fact of the object and of who acts": (NAMES, rule(NAMES, subject="winde", actor="hersteller", require=f("winde.name")),
                                               rule(NAMES, subject="winde", actor="hersteller", require=f("winde.hersteller.name"))),
    "one limit of an object and of its part": (LOADS, rule(LOADS, subject="winde", require=op("<=", f("winde.last"), q(500, "kg"))),
                                               rule(LOADS, subject="winde", require=op("<=", f("winde.zugseil.last"), q(500, "kg")))),
    "one act on an object and on another": (CHECKS, rule(CHECKS, subject="winde", actor="betreiber", require=act("Winde prüfen")),
                                            rule(CHECKS, subject="winde", actor="betreiber", require=act("Seil prüfen"))),
    "one part of two, in words that both have": (PLATE, *(rule(PLATE, subject="winde", require=op("and", f("winde.name_hersteller"), f(f"winde.{n}")))
                                                         for n in ("anschrift_hersteller", "anschrift_betreiber"))),
    # and only by a small word, a prefix, a number or a letter
    "before and after": (USE, rule(USE, subject="seil", require=act("vor der Nutzung prüfen")), rule(USE, subject="seil", require=act("nach der Nutzung prüfen"))),
    "with and without": (RUNNING, rule(RUNNING, subject="winde", when=is_("winde.betrieb", "mit Last"), require=f("winde.geprueft")),
                         rule(RUNNING, subject="winde", when=is_("winde.betrieb", "ohne Last"), require=f("winde.geprueft"))),
    "new and not new": (AGE, *(rule(AGE, subject="winde", when=f(f"winde.{n}"), require=f("winde.geprueft")) for n in ("neu", "nicht_neu"))),
    "suitable and unsuitable": (FIT, *(rule(FIT, subject="winde", when=f(f"winde.{n}"), require=f("winde.geprueft")) for n in ("geeignet", "ungeeignet"))),
    "zone 1 and zone 2": (ZONES, *(rule(ZONES, subject="winde", when=f(f"winde.{n}"), require=f("winde.geprueft")) for n in ("zone_1", "zone_2"))),
    "letters of a list": (LETTERS, *(rule(LETTERS, subject="winde", require=f(f"winde.{n}")) for n in ("angabe_a", "angabe_b"))),
}


def ruleset(*rules, facts=None, run="f" * 32):
    return {"schemaVersion": "3.0", "document": {"id": "hallenordnung", "title": "Hallenordnung (erfunden)", "language": "de"}, "entities": copy.deepcopy(ENTITIES),
            "facts": copy.deepcopy(facts or FACTS), "rules": copy.deepcopy(list(rules)), "_generation": {"runId": run, "counts": {}}}


def merged(previous, found, text, decisions=None):
    """The rule set after a run that found `found`."""
    found = copy.deepcopy(found)
    generation, rules = found.pop("_generation"), found.pop("rules")
    result = merge_previous(ExtractionResult(rules=rules, generation=generation, report={}, header=found), copy.deepcopy(previous),
                            {"extractionId": "first", "rules": decisions or {}, "scopes": {}}, document(text))
    return {**result.header, "rules": result.rules, "_generation": result.generation}


def related(text, new, previous, facts=None):
    """How `new` stands to `previous`, each a rule of a run of its own (`facts`: the declarations of the new one)."""
    wording = wording_of(document(text))
    return compare(Reading(new, Names(ruleset(new, facts=facts), wording)), Reading(previous, Names(ruleset(previous), wording)))


def stated(rs):
    return [{k: r.get(k) for k in ("subject", "actor", "modality", "when", "require")} for r in rs["rules"]]


@pytest.mark.parametrize("name", APART)
def test_requirements_with_their_own_applicability_are_two(name):
    text, one, other = APART[name]
    assert not related(text, one, other).same and not related(text, other, one).same


@pytest.mark.parametrize("state", ["draft", "accepted", "edited", "rejected"])
@pytest.mark.parametrize("same_id", [True, False])
@pytest.mark.parametrize("name", APART)
def test_neither_of_two_requirements_of_one_sentence_is_lost(name, same_id, state):
    """The finding of the independent review: each run found one of the two. The second used to replace the first when it was
    a draft, and to be put aside when it was decided on, both without a finding."""
    text, *both = APART[name]
    for first, second in (both, both[::-1]):
        before, second = ruleset(first), {**second, "id": "r-1" if same_id else "r-2"}
        entry = {"state": "rejected" if state == "rejected" else "accepted", "edited": state == "edited", "ruleSha256": sha256(first),
                 "dependencySha256": dependency_sha256(before, "r-1"), "effectiveRule": {**first, "title": "geprüft"} if state == "edited" else None,
                 **({"rejection": "not_applicable"} if state == "rejected" else {})}
        now = merged(before, ruleset(second, run="a" * 32), text, {} if state == "draft" else {"r-1": entry})
        assert stated(now) == stated(ruleset(first, second)) and (state == "draft" or now["rules"][0] == first)
        changes = now["_generation"]["incremental"]
        assert changes["draftsReplaced"] == changes["otherReadings"] == changes["alreadyStated"] == []
        assert not [x for x in validate(now, document(text)).findings if x["category"] == "invalid_logic"]
        again = merged(now, ruleset(second, first | {"id": "r-7"}, run="b" * 32), text)  # both, in whatever order and numbering
        assert [r["id"] for r in again["rules"]] == [r["id"] for r in now["rules"]]


THIN = "Seile müssen mindestens 8 mm dick und unbeschädigt sein, wenn sie für Kinder sind."
THICK = rule(THIN, subject="seil", when=f("seil.fuer_kinder"), require=op("and", op(">=", f("seil.dicke"), q(8, "mm")), f("seil.unbeschaedigt")))
CHILD = "seil.fuer_kinder"
OTHER_NAMES = {**FACTS, **quantity("seil.durchmesser_dicke", "Dicke", "cm"), **quantity("seil.dicke_seil", "Dicke des Seils", "mm"),
               **yes_no(("seil.nutzung_kinder", "für Kinder"), ("seil.beschaedigt", "beschädigt"))}


@pytest.mark.parametrize("reworded", [
    {"when": f("seil.nutzung_kinder")},  # another name with the same label
    {"require": op("and", op(">=", f("seil.durchmesser_dicke"), q(0.8, "cm")), f("seil.unbeschaedigt"))},  # and another unit
    {"require": op("and", op(">=", f("seil.dicke_seil"), q(8, "mm")), f("seil.unbeschaedigt"))},  # a name that says once more what it is of
    {"require": op("and", f("seil.unbeschaedigt"), op("<=", q(8, "mm"), f("seil.dicke")))},  # turned round
    {"modality": "must_not", "require": op("or", op("<", f("seil.dicke"), q(8, "mm")), op("not", f("seil.unbeschaedigt")))},  # "must not A or B"
    {"when": op("and", f(CHILD)), "text": "Kinderseile haben eine Dicke von wenigstens 8 mm und sind unbeschädigt."},
    {"when": None, "exceptions": [{"when": op("not", f(CHILD)), "effect": "not_applicable", "text": "nur für Kinder", "src": "doc/par-1/abs-1"}]},
])
def test_other_names_units_and_forms_make_no_second_requirement(reworded):
    new = {k: v for k, v in {**THICK, "id": "r-9", **reworded}.items() if v is not None}
    assert related(THIN, new, THICK, OTHER_NAMES).equal
    now = merged(ruleset(THICK), ruleset(new, facts=OTHER_NAMES, run="a" * 32), THIN)
    assert now["rules"] == [THICK] and [x["candidate"] for x in now["_generation"]["incremental"]["alreadyStated"]] == ["r-9"]


@pytest.mark.parametrize("language, sentence, one, other", [
    ("de", "Winden müssen {} geprüft sein.", "vor der Nutzung", "nach der Nutzung"), ("de", "Winden müssen {} geprüft sein.", "mit Last", "ohne Last"),
    ("de", "Winden müssen {} der Halle geprüft sein.", "innerhalb", "außerhalb"), ("en", "Winches shall be tested {}.", "with load", "without load")])
def test_two_requirements_that_only_their_texts_tell_apart_are_two(language, sentence, one, other):
    """Neither run wrote the condition into the logic. A text that says the opposite of another one states something else."""
    text = f"{sentence.format(one)} {sentence.format(other)}"
    first, second = (rule(sentence.format(x), subject="winde", require=f("winde.geprueft")) | {"id": f"r-{n}"} for n, x in ((1, one), (2, other)))
    for a, b in ((first, second), (second, first)):
        assert [r["text"] for r in merged(ruleset(a), ruleset(b, run="a" * 32), text)["rules"]] == [a["text"], b["text"]]


def test_two_rules_with_an_exception_that_always_holds_are_not_one():
    """Written like this, neither demands anything in any case. What they were meant to demand differs, and a person has to see both."""
    text = "Seile müssen unbeschädigt und mindestens 8 mm dick sein; Ausnahmen sind zulässig."
    always = {"when": True, "effect": "not_applicable", "text": "Ausnahmen sind zulässig", "src": "doc/par-1/abs-1"}
    sound, thick = (rule(text, subject="seil", require=x, exceptions=[always]) for x in (f("seil.unbeschaedigt"), op(">=", f("seil.dicke"), q(8, "mm"))))
    for a, b in ((sound, thick), (thick, sound)):
        assert not related(text, a, b).said and related(text, a, a).equal
        assert stated(merged(ruleset(a), ruleset({**b, "id": "r-2"}, run="a" * 32), text)) == stated(ruleset(a, b))


def test_words_that_only_join_others_tell_no_requirement_apart():
    """One run copies the sentence as its text, the other shortens it: "Ausnahme für …" names nothing that "gilt nicht …" leaves out."""
    text = "Seile müssen unbeschädigt und gekennzeichnet sein; dies gilt nicht für Übungsseile."
    copied = rule(text, subject="seil", require=f("seil.unbeschaedigt"), exceptions=[{"when": f("seil.uebungsseil"), "effect": "not_applicable", "src": "doc/par-1/abs-1"}])
    shortened = {**copied, "id": "r-9", "text": "Seile müssen unbeschädigt sein, Ausnahme für Übungsseile."}
    said = {**copied, "text": "Seile müssen unbeschädigt und gekennzeichnet sein, Übungsseile nicht."}
    assert all(related(text, a, b).equal for a, b in ((shortened, said), (said, shortened), (copied, shortened)))


@pytest.mark.parametrize("name, other", {
    "it applies to more": {"when": None},
    "one of two criteria is enough": {"require": op("or", *THICK["require"]["args"])},
}.items())
def test_another_reading_of_a_decided_rule_is_kept_and_not_taken_for_the_same(name, other):
    """It cannot be told which of the two is right: the decided one stays, and the other one is offered with it."""
    new = {k: v for k, v in {**THICK, **other}.items() if v is not None}
    relation = related(THIN, new, THICK)
    assert relation.same and not relation.equal, name
    before = ruleset(THICK)
    accepted = {"r-1": {"state": "accepted", "edited": False, "ruleSha256": sha256(THICK), "dependencySha256": dependency_sha256(before, "r-1"), "effectiveRule": None}}
    now = merged(before, ruleset(new, run="a" * 32), THIN, accepted)
    [reading] = now["_generation"]["otherReadings"]
    assert now["rules"] == [THICK] and reading["target"] == "r-1" and {k: v for k, v in reading["record"].items() if k != "review"} == {k: v for k, v in new.items() if k != "review"}
    assert dependency_sha256(now, "r-1") == accepted["r-1"]["dependencySha256"]


PLAIN_TEXT = "Matten müssen geprüft sein; dies gilt nicht bei Vorführungen, es sei denn, Kinder nehmen teil."
SHOW = {"when": f("matte.vorfuehrung"), "effect": "not_applicable", "text": "bei Vorführungen", "src": "doc/par-1/abs-1"}
PLAIN = rule(PLAIN_TEXT, subject="matte", require=f("matte.geprueft"), exceptions=[SHOW])
NESTED = {**PLAIN, "exceptions": [{**SHOW, "exceptions": [{"when": f("matte.mit_kindern"), "text": "es sei denn, Kinder nehmen teil", "src": "doc/par-1/abs-1"}]}]}


@pytest.mark.parametrize("state, stays, readings", [(None, [NESTED], 1), *((x, [PLAIN, {**NESTED, "id": "r-1-revision-aaaaaaaa"}], 0) for x in ("accepted", "extraction_error"))])
def test_what_cancels_an_exception_belongs_to_what_a_rule_says(state, stays, readings):
    """Whether children take part turned the requirement round, and the comparison did not see it: the rule without it counted
    as the same, also when a person had rejected it for that. It demands the check in a further case, so it is in force: in place
    of a draft, and beside a rule that a person decided on."""
    relation = related(PLAIN_TEXT, NESTED, PLAIN)
    assert relation.same and not relation.equal and not related(PLAIN_TEXT, PLAIN, NESTED).equal
    before = ruleset(PLAIN)
    entry = {"state": "accepted" if state == "accepted" else "rejected", "edited": False, "ruleSha256": sha256(PLAIN), "effectiveRule": None,
             "dependencySha256": dependency_sha256(before, "r-1"), **({"rejection": state} if state != "accepted" else {})}
    now = merged(before, ruleset(NESTED, run="a" * 32), PLAIN_TEXT, {"r-1": entry} if state else None)
    assert [{k: v for k, v in r.items() if k != "review"} for r in now["rules"]] == [{k: v for k, v in r.items() if k != "review"} for r in stays]
    assert len(now["_generation"]["otherReadings"]) == readings


def test_one_of_a_collection_is_not_each_of_it():
    text = "Alle Seile der Halle müssen unbeschädigt sein."
    ropes = {**FACTS, "halle.seile": {"label": "Seile", "type": "collection", "items": "seil"}}
    each, one = (rule(text, subject="halle", require={"op": o, "over": "halle.seile", "as": "$s", "args": [f("$s.unbeschaedigt")]}) for o in ("all", "any"))
    for new, previous in ((each, one), (one, each)):
        wording = wording_of(document(text))
        assert not compare(Reading(new, Names(ruleset(new, facts=ropes), wording)), Reading(previous, Names(ruleset(previous, facts=ropes), wording))).equal


@pytest.mark.parametrize("text, declared, one, other", [
    ("Der Prüfabstand beträgt höchstens ein Jahr.", {"label": "Prüfabstand", "type": "duration"}, op("<=", f("winde.x"), {"duration": "P1Y"}), op("<=", f("winde.x"), {"duration": "P12M"})),
    ("Der Prüfabstand beträgt höchstens 12 Monate.", {"label": "Prüfabstand", "type": "quantity", "unit": "month"}, op("<=", f("winde.x"), q(12, "month")), op("<=", f("winde.x"), q(1, "year"))),
    ("Der Anteil beträgt mindestens 50 %.", {"label": "Anteil", "type": "quantity", "unit": "%"}, op(">=", f("winde.x"), q(50, "%")), op(">=", f("winde.x"), q(0.5, "1"))),
    ("Die Winde muss der Klasse A entsprechen.", {"label": "Klasse", "type": "enum", "values": ["A", "B"]}, op("==", f("winde.x"), "A"), op("in", f("winde.x"), ["A"])),
    ("Die Winde muss der Klasse A entsprechen.", {"label": "Klasse", "type": "enum", "values": ["A", "B"]}, op("==", f("winde.x"), "A"), op("==", f("winde.x"), {"value": "A"})),
])
def test_one_value_in_two_notations_is_one(text, declared, one, other):
    facts = {**FACTS, "winde.x": declared}
    first, second = rule(text, subject="winde", require=one), rule(text, subject="winde", require=other) | {"id": "r-9"}
    now = merged(ruleset(first, facts=facts), ruleset(second, facts=facts, run="a" * 32), text)
    assert now["rules"] == [first] and [x["candidate"] for x in now["_generation"]["incremental"]["alreadyStated"]] == ["r-9"]


@pytest.mark.parametrize("sets, count", [(("Prüflast", "Nennlast"), 2), (("Prüflast", "Prüflast"), 1)])
def test_two_terms_a_sentence_defines_are_two_definitions(sets, count):
    """A definition with no formula says which term it is and where it is defined: nothing else tells two of one sentence apart."""
    text = "Prüflast und Nennlast sind die auf dem Typenschild der Winde angegebenen Lasten."
    names = [f"winde.{'last' if n and count == 1 else name.lower()}" for n, name in enumerate(sets)]
    first, second = ({"id": i, "type": "definition", "defines": name, "src": ["doc/par-1/abs-1"], "text": text, "review": {"status": "draft", "origin": "llm"}}
                     for i, name in zip(("d-1", "d-2"), names))
    (one, label), (other, label_2) = zip(names, sets)
    now = merged(ruleset(first, facts={**FACTS, **quantity(one, label, "kN")}), ruleset(second, facts={**FACTS, **quantity(other, label_2, "kN")}, run="a" * 32), text)
    assert [r["id"] for r in now["rules"]] == ["d-1", "d-2"][:count]


SHOWS = "Die Absätze 1 und 2 gelten nicht für Vorführungen."


def test_rules_that_refer_to_different_rules_are_two():
    one, two = (rule(t, subject="seil", require=f("seil.unbeschaedigt")) | {"id": f"r-{n}", "src": [f"doc/par-1/abs-{n}"]} for n, t in ((1, SOUND), (2, ROPES)))
    two["require"] = op(">=", f("seil.dicke"), q(10, "mm"))
    first, second = ({"id": "r-3", "type": "requirement", "modality": "must", "src": ["doc/par-1/abs-3"], "subject": "seil", "text": SHOWS, "review": {"status": "draft"},
                      "require": {"rule": i, "is": "met"}} for i in ("r-1", "r-2"))
    names = Names(ruleset(one, two), wording_of(document(SOUND, ROPES, SHOWS)))
    assert not compare(Reading(second, names), Reading(first, names)).same
    renumbered = Names(ruleset({**one, "id": "r-8"}, two), wording_of(document(SOUND, ROPES, SHOWS)))
    assert compare(Reading({**first, "require": {"rule": "r-8", "is": "met"}}, renumbered), Reading(first, names)).equal


def test_scopes_that_take_out_different_objects_or_govern_different_parts_are_two():
    text = "Absatz 1 gilt nicht für Übungsseile und Zierseile."
    names = Names(ruleset(), wording_of(document(SOUND, ROPES, text)))

    def scope(**parts):
        return Reading({"id": "s-1", "src": ["doc/par-1/abs-3"], "text": text, "governs": "doc/par-1/abs-1", "subject": "seil", **parts}, names)
    practice, ornament = scope(unless=[f("seil.uebungsseil")]), scope(unless=[f("seil.zierseil")])
    assert not compare(practice, ornament).same
    assert not compare(practice, scope(unless=[f("seil.uebungsseil")], governs="doc/par-1/abs-2")).same
    both = scope(unless=[f("seil.uebungsseil"), f("seil.zierseil")])
    assert compare(both, practice).same and not compare(both, practice).equal  # one of them left something out
    assert compare(both, scope(unless=[f("seil.zierseil"), f("seil.uebungsseil")])).equal


LENGTH = "Die Länge eines Seils ist der Abstand seiner Enden im gestreckten Zustand, ohne Endknoten gemessen."


@pytest.mark.parametrize("first, second", list(itertools.permutations([
    None, {"unresolved": "der Abstand seiner Enden im gestreckten Zustand", "reason": "keine Formel"}, {"unresolved": LENGTH, "reason": "Messvorschrift"}], 2)))
def test_a_definition_that_leaves_its_meaning_open_says_what_its_text_says(first, second):
    """How a quantity is measured is wording either way: in the text only, or as the open meaning of the definition."""
    facts = {**FACTS, **quantity("seil.laenge", "Länge", "m")}
    a, b = ({"id": i, "type": "definition", "defines": "seil.laenge", "src": ["doc/par-1/abs-1"], "text": LENGTH, "review": {"status": "draft", "origin": "llm"},
             **({"means": means} if means else {})} for i, means in (("d-1", first), ("d-9", second)))
    assert merged(ruleset(a, facts=facts), ruleset(b, facts=facts, run="a" * 32), LENGTH)["rules"] == [a]
    # a meaning the logic states is another reading: a formula is no wording
    computed = {**b, "means": op("-", f("seil.gesamtlaenge"), f("seil.knotenlaenge"))}
    more = {**facts, **quantity("seil.gesamtlaenge", "Abstand der Enden", "m"), **quantity("seil.knotenlaenge", "Endknoten", "m")}
    assert not related(LENGTH, computed, a, more).equal


def test_a_value_that_only_one_run_has_and_the_passage_not_makes_no_second_requirement():
    wrong = rule(MATS, subject="matte", when=is_("matte.bereich", "innen"), require=op(">=", f("matte.hoehe"), q(80, "cm")))
    right = APART["conditions of one sentence"][1]
    assert related(MATS, right, wrong).same and related(MATS, wrong, right).same and not related(MATS, wrong, right).equal


def test_the_comparison_does_not_depend_on_what_else_the_rule_sets_declare():
    for name, (text, one, other) in APART.items():
        for a, b in itertools.permutations((one, other)):
            wording = wording_of(document(text))
            alone, among = Names({**ruleset(b), "facts": {n: d for n, d in FACTS.items() if n.split(".")[0] in ("seil", "hersteller", b["subject"])}}, wording), Names(ruleset(b, a), wording)
            assert compare(Reading(a, Names(ruleset(a), wording)), Reading(b, alone)) == compare(Reading(a, among), Reading(b, among)), name
