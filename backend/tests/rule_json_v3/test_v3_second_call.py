"""Extraction with at most two requests per part: the answer and, only where a check finds a rule that is not valid or
states something else than its wording, one correction. No request reads the source a second time.

What a correction may change by itself is decided here (`odos.llm.extraction.correction`): the record a check has shown
to be wrong, and what no record states. Everything it changes is marked for the reviewer. The hall rules are invented."""

from __future__ import annotations

import copy

import pytest

from odos.llm.bedrock import BedrockQuotaError
from odos.llm.extraction import correction, prompt
from odos.llm.extraction.runner import extract_document
from odos.rule_json.validate import validate

from .test_v3_extraction import Fake
from .records import ENTITIES, codes, document, excepted, f, op, q, quantity, rule, yes_no

PART, FIRST = "doc/par-1", "doc/par-1/abs-1"
KEY = "Die Halle darf nur mit dem Hallenschlüssel geöffnet werden."
OPENED = yes_no(("halle.mit_schluessel_geoeffnet", "mit dem Hallenschlüssel geöffnet"))
INVERTED = rule(KEY, subject="halle", modality="must_not", reading={"modal": "darf nur"}, require=f("halle.mit_schluessel_geoeffnet"))
RIGHT = {**INVERTED, "modality": "must"}


def answer(facts, *rules, scopes=(), **more):
    return {"entities": ENTITIES, "facts": facts, "scopes": list(scopes), "rules": [copy.deepcopy(r) for r in rules], **more}


def run(provisions, first, *replies, calls=2):
    """(rules by ID, the part's correction report, the kinds of the requests, the whole result)."""
    fake = Fake({PART: [first, *replies]})
    result = extract_document(document(*provisions), client=fake, max_workers=1, max_model_calls=calls)
    return {r["id"]: r for r in result.rules}, result.report["chunks"][0]["report"]["correction"], [r["kind"] for r in fake.requests], result


def counts(result):
    """What the reviewer is told of the second requests of the whole run, without the zeros."""
    return {k: n for k, n in result.generation["workflow"]["corrections"].items() if n}


def outcome(report, target="r-1"):
    return next(o for o in report["outcomes"] if o["target"] == target)


def marks(record):
    return " ".join(a["text"] for a in record["review"].get("ambiguities", []) if isinstance(a, dict))


def finding_codes(result, rule_id="r-1"):
    return {x["code"] for x in result.report["validation"]["findings"] if x["rule"] == rule_id}


# ── when a second request is sent ─────────────────────────────────────────────────────────────────────────────────────
def test_a_rule_that_states_the_opposite_of_its_wording_is_corrected_and_marked():
    rules, report, asked, result = run([KEY], answer(OPENED, INVERTED), answer({}, RIGHT))
    assert asked == ["initial", "correction"]  # and no source check
    done = outcome(report)
    assert done["outcome"] == "applied" and done["corrects"] == ["restriction_inverted"] and done["replaced"]["modality"] == "must_not"
    assert rules["r-1"]["modality"] == "must" and rules["r-1"]["review"]["status"] == "draft"  # a person still decides
    assert "Corrected by a second request" in marks(rules["r-1"]) and "Confirm it against the source" in marks(rules["r-1"])
    assert "restriction_inverted" not in finding_codes(result)
    assert result.report["chunks"][0]["report"]["verification"]["status"] == "not_planned"
    assert counts(result) == {"requested": 1, "applied": 1, "changed": 1}


def test_a_limit_on_the_wrong_side_of_its_value_is_corrected():
    text = "Seile müssen mindestens 9 mm dick sein."
    thickness = quantity("seil.dicke", "Dicke", "mm")
    wrong = rule(text, subject="seil", require=op("<=", f("seil.dicke"), q(9, "mm")), reading={"modal": "müssen"})
    rules, report, asked, result = run([text], answer(thickness, wrong), answer({}, {**wrong, "require": op(">=", f("seil.dicke"), q(9, "mm"))}))
    assert asked == ["initial", "correction"] and outcome(report)["outcome"] == "applied" and "inverted_limit" in outcome(report)["corrects"]
    assert rules["r-1"]["require"]["op"] == ">=" and "inverted_limit" not in finding_codes(result)


def test_with_one_request_the_same_finding_stays_for_the_reviewer():
    rules, report, asked, result = run([KEY], answer(OPENED, INVERTED), answer({}, RIGHT), calls=1)
    assert asked == ["initial"] and report["outcomes"] == [] and rules["r-1"]["modality"] == "must_not"
    assert "restriction_inverted" in finding_codes(result)


def test_a_question_about_the_wording_alone_is_not_worth_a_request():
    text = "Seile sind zum Schutz gegen Abstürze an Außenwänden zu prüfen."
    first = rule(text, subject="seil", require=f("seil.geprueft"), reading={"modal": "sind … zu prüfen", "conditions": ["zum Schutz gegen Abstürze an Außenwänden"]})
    _, report, asked, result = run([text], answer(yes_no(("seil.geprueft", "geprüft")), first))
    assert "condition_not_in_logic" in finding_codes(result) and asked == ["initial"] and report["requested"] == 0


def test_the_request_names_only_what_is_decisive():
    text = "Seile sind zum Schutz gegen Abstürze an Außenwänden zu prüfen."
    open_question = {**rule(text, at="doc/par-1/abs-2", subject="seil", require=f("seil.geprueft"),
                            reading={"modal": "sind … zu prüfen", "conditions": ["zum Schutz gegen Abstürze an Außenwänden"]}), "id": "r-2"}
    fake = Fake({PART: [answer({**OPENED, **yes_no(("seil.geprueft", "geprüft"))}, INVERTED, open_question), answer({}, RIGHT)]})
    extract_document(document(KEY, text), client=fake, max_workers=1, max_model_calls=2)
    sent = fake.requests[1]["user"]
    assert sent.startswith(prompt.CORRECTION_HEADER) and "rule r-1" in sent and "rule r-2" not in sent


def test_what_is_decisive_is_chosen_before_the_request_is_cut():
    question = {"target": "r-1", "kind": "rule", "path": "", "origin": "check", "code": "condition_not_in_logic", "severity": "semantic", "message": ""}
    many, wrong = [{**question, "target": f"r-{n}"} for n in range(correction.MAX_PROBLEMS)], {**question, "code": "restriction_inverted"}
    assert correction.to_send([*many, wrong], 2) == [wrong]
    assert correction.to_send([*many, wrong], 3) == many


def test_a_rule_its_scope_excludes_asks_for_both_because_either_may_be_wrong():
    wet, rented = "Seile müssen geprüft sein, wenn sie nass sind.", "Absatz 1 gilt nicht für Leihseile."
    first = rule(wet, subject="seil", when=f("seil.nass"), require=f("seil.geprueft"), reading={"modal": "müssen", "conditions": ["wenn sie nass sind"]})
    scope = {"id": "s-1", "src": ["doc/par-1/abs-2"], "governs": [FIRST], "text": rented, "unless": [f("seil.nass")]}
    right = {**scope, "unless": [f("seil.leihseil")]}
    facts = yes_no(("seil.geprueft", "geprüft"), ("seil.nass", "nass"))
    _, report, asked, _ = run([wet, rented], answer(facts, first, scopes=[scope]), answer(yes_no(("seil.leihseil", "Leihseil")), scopes=[right]))
    assert asked == ["initial", "correction"]
    assert outcome(report, "s-1")["outcome"] == "suggested" and outcome(report, "s-1")["suggestion"]["unless"] == right["unless"]
    # a change of a scope that nobody asked for is not made, and the report says so
    fine = {**scope, "unless": [f("seil.geprueft")]}
    _, report, _, result = run([wet, rented, KEY], answer({**facts, **OPENED}, first, {**INVERTED, "id": "r-3", "src": ["doc/par-1/abs-3"]}, scopes=[fine]),
                               answer({}, {**RIGHT, "id": "r-3", "src": ["doc/par-1/abs-3"]}, scopes=[{**fine, "governs": "document"}]))
    assert [o["reason"] for o in report["outcomes"] if o["kind"] == "scopes"] == [
        "the reply also returns the scope(s) s-1, which no problem asks for; no scope is added or changed for it"]
    assert result.to_json_dict()["scopes"][0]["governs"] == [FIRST]


def test_a_passage_may_be_asked_for_and_the_answer_may_say_that_it_states_nothing():
    text = prompt.CORRECTION.format(problems="- passage doc/par-1/abs-2: …")
    assert "`passage` names text of the target that no rule states" in text and '{"passage": id, "reason": …}' in text
    assert "rule or definition it states" in text and "is a rule of its own with the case as `when`" in text


# ── what is not taken ─────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("reply, reason", [
    ({**INVERTED, "actor": "Hallenwart"}, "none of the problems"),
    ({**RIGHT, "when": f("halle.mit_schluessel_geoeffnet")}, "introduces cannot_be_violated"),
    ({**RIGHT, "require": f("halle.zustand")}, "no longer reads halle.mit_schluessel_geoeffnet"),
    ({**RIGHT, "modality": "may"}, "introduces"),
])
def test_a_correction_that_solves_nothing_or_brings_another_problem_leaves_the_first_answer(reply, reason):
    rules, report, _, result = run([KEY], answer(OPENED, INVERTED), answer({}, reply))
    assert outcome(report)["outcome"] == "rejected" and reason in outcome(report)["reason"]
    assert rules["r-1"]["modality"] == "must_not" and "restriction_inverted" in finding_codes(result)


def test_a_rule_of_the_same_part_that_is_about_another_object_is_known_to_be_the_wrong_one():
    """Only a rule the part does not hold may turn up in another part."""
    lock, rope = "Die Halle ist abzuschließen.", "Seile sind aufzuhängen; dies gilt nicht im Fall des Absatzes 1."
    facts = yes_no(("halle.abgeschlossen", "abgeschlossen"), ("seil.haengt", "aufgehängt"), ("seil.in_benutzung", "in Benutzung"))
    closed = rule(lock, subject="halle", require=f("halle.abgeschlossen"), reading={"modal": "ist abzuschließen"}) | {"id": "r-2"}
    hung = rule(rope, at="doc/par-1/abs-2", subject="seil", require=f("seil.haengt"), reading={"modal": "sind aufzuhängen", "exceptions": ["dies gilt nicht im Fall des Absatzes 1"]})
    other = lambda name: {**hung, "exceptions": [excepted({"rule": name, "is": "applicable"}, "dies gilt nicht im Fall des Absatzes 1", src="doc/par-1/abs-2")]}  # noqa: E731
    always = {**hung, "exceptions": [excepted(True, "dies gilt nicht im Fall des Absatzes 1", src="doc/par-1/abs-2")]}
    # the first answer: asked about, with what is wrong
    rules, report, requests, _ = run([lock, rope], answer(facts, closed, other("r-2")), answer({}, {**hung, "exceptions": [
        excepted(f("seil.in_benutzung"), "dies gilt nicht im Fall des Absatzes 1", src="doc/par-1/abs-2")]}))
    assert len(requests) == 2 and "rule_ref_subject" in outcome(report)["problems"]
    # a correction that brings it in is not taken
    rules, report, _, _ = run([lock, rope], answer(facts, closed, always), answer({}, other("r-2")))
    assert outcome(report)["outcome"] == "rejected" and "rule_ref_subject" in outcome(report)["reason"]
    # a rule nobody in the part knows is left to the merge
    _, report, requests, _ = run([lock, rope], answer(facts, closed, other("r-77")))
    assert len(requests) == 1


def test_a_correction_that_loses_part_of_the_wording_is_not_taken():
    text = "Seile dürfen höchstens 60 m lang sein; für die Außenwand genügen 80 m."
    facts = {**quantity("seil.laenge", "Länge", "m"), **yes_no(("seil.fuer_aussenwand", "für die Außenwand"))}
    more = excepted(True, "für die Außenwand genügen 80 m", "alternative", require=op("<=", f("seil.laenge"), q(80, "m")))
    first = rule(text, subject="seil", reading={"modal": "dürfen", "exceptions": ["für die Außenwand genügen 80 m"]},
                 require=op("<=", f("seil.laenge"), q(60, "m")), exceptions=[more])
    without = {k: v for k, v in first.items() if k != "exceptions"} | {"reading": {"modal": "dürfen"}}
    rules, report, _, _ = run([text], answer(facts, first), answer({}, without))
    assert outcome(report)["outcome"] == "rejected" and len(rules["r-1"]["exceptions"]) == 1
    with_its_case = {**first, "exceptions": [{**more, "when": f("seil.fuer_aussenwand")}]}
    rules, report, _, _ = run([text], answer(facts, first), answer({}, with_its_case))
    assert outcome(report)["corrects"] == ["alternative_voids_limit"] and rules["r-1"]["exceptions"][0]["when"] == f("seil.fuer_aussenwand")


# "where necessary" asks for one condition: what the rule requires, and everywhere else, is not in question
WHERE_NEEDED = "Matten sind gegebenenfalls gegen Verrutschen zu sichern."
NEEDED = {"judgement": "Ist eine Sicherung der Matten erforderlich?", "id": "erforderlich"}
ALWAYS = rule(WHERE_NEEDED, subject="matte", require=f("matte.gesichert"), reading={"modal": "sind … zu sichern", "conditions": ["gegebenenfalls"]})
ON_MATS = yes_no(("matte.gesichert", "gegen Verrutschen gesichert"), ("matte.trocken", "trocken"), ("matte.gross", "groß"))


def test_a_question_of_necessity_becomes_the_condition_of_the_rule():
    rules, report, _, _ = run([WHERE_NEEDED], answer(ON_MATS, ALWAYS), answer({}, {**ALWAYS, "when": NEEDED}))
    assert outcome(report)["outcome"] == "applied" and rules["r-1"]["when"] == NEEDED and rules["r-1"]["require"] == ALWAYS["require"]


@pytest.mark.parametrize("change, reason", [
    ({"require": op("and", f("matte.gesichert"), f("matte.trocken"))}, "changes what the rule requires"),
    ({"when": op("and", NEEDED, f("matte.gross"))}, "adds more conditions than the one question"),
])
def test_what_nobody_asked_about_stays_as_it_is(change, reason):
    rules, report, _, _ = run([WHERE_NEEDED], answer(ON_MATS, ALWAYS), answer({}, {**ALWAYS, "when": NEEDED, **change}))
    assert outcome(report)["outcome"] == "rejected" and reason in outcome(report)["reason"]
    assert rules["r-1"]["require"] == ALWAYS["require"] and "when" not in rules["r-1"]


def test_another_permitted_way_may_stand_beside_what_the_rule_requires():
    text = "Matten sind gegen Verrutschen zu sichern, ausgenommen fest verklebte Matten."
    facts = {**ON_MATS, **yes_no(("matte.verklebt", "fest verklebt"))}
    first = rule(text, subject="matte", require=f("matte.gesichert"), reading={"modal": "sind … zu sichern"})
    either = {**first, "reading": {"modal": "sind … zu sichern", "exceptions": ["ausgenommen fest verklebte Matten"]},
              "require": op("or", f("matte.gesichert"), f("matte.verklebt"))}
    assert correction.regression(first, either, {"exception_left_out"}, {}, facts) is None
    other = {**either, "require": op("or", f("matte.trocken"), f("matte.verklebt"))}
    assert "changes what the rule requires" in correction.regression(first, other, {"exception_left_out"}, {}, facts)


def test_a_fact_declared_again_for_the_right_object_keeps_the_words_of_its_label():
    text = "Auf jeder Matte muss der Name der Halle angegeben sein."
    first = rule(text, subject="matte", require=f("halle.name_angegeben"), reading={"modal": "muss … angegeben sein"})
    right = {**first, "require": f("matte.hallenname_angegeben")}
    of_the_hall = yes_no(("halle.name_angegeben", "Name der Halle auf der Matte angegeben"))
    _, report, _, result = run([text], answer(of_the_hall, first), answer(yes_no(("matte.hallenname_angegeben", "Name angegeben")), right))
    assert outcome(report)["outcome"] == "applied"
    assert result.to_json_dict()["facts"]["matte.hallenname_angegeben"]["label"] == "Name der Halle auf der Matte angegeben"
    # a label that says something else, or more, is the reply's own
    _, _, _, result = run([text], answer(of_the_hall, first), answer(yes_no(("matte.hallenname_angegeben", "Hallenname lesbar angegeben")), right))
    assert result.to_json_dict()["facts"]["matte.hallenname_angegeben"]["label"] == "Hallenname lesbar angegeben"


def test_an_error_while_the_correction_is_weighed_never_costs_the_answer(monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("unexpected")
    monkeypatch.setattr(correction, "apply", broken)
    rules, report, asked, result = run([KEY], answer(OPENED, INVERTED), answer({}, RIGHT))
    assert asked == ["initial", "correction"] and rules["r-1"]["modality"] == "must_not"  # as first answered, with its finding
    assert "KeyError" in report["outcomes"][0]["reason"] and "first answer is kept" in report["outcomes"][0]["reason"]
    assert "restriction_inverted" in finding_codes(result) and counts(result) == {"requested": 1, "failed": 1}


@pytest.mark.parametrize("reply", [BedrockQuotaError("used up"), "Die Regel ist richtig."])
def test_a_second_request_that_fails_is_told_and_leaves_the_first_answer(reply):
    rules, _, asked, result = run([KEY], answer(OPENED, INVERTED), reply)
    assert asked == ["initial", "correction"] and rules["r-1"]["modality"] == "must_not"
    assert "restriction_inverted" in finding_codes(result) and counts(result) == {"requested": 1, "failed": 1}


# ── one rule for two statements ───────────────────────────────────────────────────────────────────────────────────────
NOTICE = "Die Hallenordnung ist in deutscher Sprache auszuhängen, auf Verlangen auch in einfacher Sprache."
LANGUAGES = yes_no(("halle.ordnung_deutsch", "Hallenordnung in deutscher Sprache ausgehängt"),
                   ("halle.ordnung_einfach", "Hallenordnung in einfacher Sprache ausgehängt"), ("halle.einfache_sprache_verlangt", "einfache Sprache verlangt"))
EITHER = rule(NOTICE, subject="halle", require=f("halle.ordnung_deutsch"),
              reading={"modal": "ist … auszuhängen", "exceptions": ["auf Verlangen auch in einfacher Sprache"]},
              exceptions=[excepted(f("halle.einfache_sprache_verlangt"), "auf Verlangen auch in einfacher Sprache", "alternative", require=f("halle.ordnung_einfach"))])
GERMAN = {k: v for k, v in EITHER.items() if k != "exceptions"} | {"reading": {"modal": "ist … auszuhängen"}}
SIMPLE = {**rule("Auf Verlangen ist die Hallenordnung auch in einfacher Sprache auszuhängen.", subject="halle", when=f("halle.einfache_sprache_verlangt"),
                 require=f("halle.ordnung_einfach"), reading={"modal": "ist … auszuhängen", "conditions": ["auf Verlangen"]}), "id": "r-1-einfach"}


def test_what_is_demanded_in_addition_becomes_a_rule_beside_the_corrected_one():
    rules, report, _, result = run([NOTICE], answer(LANGUAGES, EITHER), answer({}, GERMAN, SIMPLE))
    assert outcome(report)["outcome"] == "applied" and set(rules) == {"r-1", "r-1-einfach"}
    assert "exceptions" not in rules["r-1"] and "r-1-einfach states the other part" in marks(rules["r-1"])
    assert "beside r-1" in " ".join(rules["r-1-einfach"]["review"]["notes"])
    assert result.report["validation"]["counts"]["invalid_logic"] == 0
    assert counts(result) == {"requested": 1, "applied": 1, "changed": 1, "added": 1}


def test_half_of_a_split_rule_is_not_taken():
    rules, report, _, _ = run([NOTICE], answer(LANGUAGES, EITHER), answer({}, GERMAN))
    assert outcome(report)["outcome"] == "rejected" and set(rules) == {"r-1"} and rules["r-1"]["exceptions"]


# ── a passage no rule states ──────────────────────────────────────────────────────────────────────────────────────────
MATS = "Matten müssen gegen Verrutschen gesichert sein."
SECURED = yes_no(("matte.gesichert", "gegen Verrutschen gesichert"))
SECOND = {**rule(MATS, at="doc/par-1/abs-2", subject="matte", require=f("matte.gesichert"), reading={"modal": "müssen"}), "id": "r-2"}


def test_a_passage_without_a_rule_is_asked_for_and_its_rule_is_added_with_a_note():
    rules, report, asked, result = run([KEY, MATS], answer(OPENED, RIGHT), answer(SECURED, SECOND))
    assert asked == ["initial", "correction"] and set(rules) == {"r-1", "r-2"}
    done = outcome(report, "doc/par-1/abs-2")
    assert done["outcome"] == "applied" and done["rules"] == ["r-2"] and done["resolved"] == ["uncited_normative"]
    assert "no rule of the first answer stated this passage" in " ".join(rules["r-2"]["review"]["notes"])
    assert counts(result) == {"requested": 1, "applied": 1, "added": 1}
    assert rules["r-1"]["modality"] == "must" and "notes" not in rules["r-1"]["review"]  # nobody asked about it


def test_what_a_corrected_or_added_rule_also_states_is_no_repair_of_its_own():
    """Two passages without a rule: one rule states both, or the corrected rule does. Each answer counts once."""
    also = "Dies gilt auch für Matten, sie müssen im Lager gesichert sein."
    both = {**SECOND, "src": ["doc/par-1/abs-2", "doc/par-1/abs-3"]}
    rules, _, _, result = run([KEY, MATS, also], answer(OPENED, RIGHT), answer(SECURED, both))
    assert set(rules) == {"r-1", "r-2"} and counts(result) == {"requested": 2, "applied": 2, "added": 1}
    fetched = "Der Hallenschlüssel ist bei der Aufsicht zu holen."
    wider = {**RIGHT, "src": [FIRST, "doc/par-1/abs-2"], "text": f"{KEY} {fetched}"}
    rules, _, _, result = run([KEY, fetched], answer(OPENED, INVERTED), answer({}, wider))
    assert set(rules) == {"r-1"} and counts(result) == {"requested": 2, "applied": 2, "changed": 1}


@pytest.mark.parametrize("reply, result, reason", [
    (answer({}, unchanged=[{"rule": ["r-1"]}, {"passage": "doc/par-1/abs-2", "reason": "Der Satz erläutert nur."}]), "declined", "erläutert"),
    (answer({}), "not_returned", "no rule that states it"),
    (answer(SECURED, {**SECOND, "require": f("matte.unbekannt.gesichert")}), "rejected", "the new rule r-2 has"),
    (answer({}, {**RIGHT, "id": "r-2", "src": ["doc/par-1/abs-2"]}), "rejected", "says the same as r-1"),
    (answer(SECURED, {**SECOND, "reading": {"modal": "gegebenenfalls"}}), "rejected", "quotes no word that demands anything"),
])
def test_a_passage_that_stays_without_a_rule_stays_reported(reply, result, reason):
    rules, report, _, whole = run([KEY, MATS], answer(OPENED, RIGHT), reply)
    done = outcome(report, "doc/par-1/abs-2")
    assert done["outcome"] == result and reason in done["reason"] and set(rules) == {"r-1"}
    assert "uncited_normative" in {x["code"] for x in whole.report["validation"]["findings"]}


@pytest.mark.parametrize("passage", [
    "Matten müssen gegen Verrutschen gesichert sein. Matten müssen täglich geprüft werden.",
    "Matten müssen gegen Verrutschen gesichert und täglich geprüft sein.",
])
def test_a_passage_with_two_statements_takes_a_rule_for_each(passage):
    """The passage is one finding until the last of its statements has a rule: the first rule alone does not end it."""
    checked = {**rule("Matten müssen täglich geprüft werden.", at="doc/par-1/abs-2", subject="matte", require=f("matte.geprueft"), reading={"modal": "müssen"}), "id": "r-3"}
    facts = {**SECURED, **yes_no(("matte.geprueft", "täglich geprüft"))}
    rules, report, _, whole = run([KEY, passage], answer(OPENED, RIGHT), answer(facts, SECOND, checked))
    done = outcome(report, "doc/par-1/abs-2")
    assert done["outcome"] == "applied" and done["rules"] == ["r-2", "r-3"] and set(rules) == {"r-1", "r-2", "r-3"}
    assert "uncited_normative" not in {x["code"] for x in whole.report["validation"]["findings"]}
    # one of the two is no rule: the other one stays, and the outcome says what became of it
    broken = {**checked, "require": f("matte.unbekannt.geprueft")}
    rules, report, _, _ = run([KEY, passage], answer(OPENED, RIGHT), answer(facts, SECOND, broken))
    done = outcome(report, "doc/par-1/abs-2")
    assert done["outcome"] == "applied" and done["rules"] == ["r-2"] and "the new rule r-3 has" in done["reason"] and set(rules) == {"r-1", "r-2"}


def test_a_part_without_any_rule_is_asked_for_the_rules_of_its_passages():
    rules, _, asked, _ = run([MATS], answer({}), answer(SECURED, {**SECOND, "src": [FIRST]}))
    assert asked == ["initial", "correction"] and set(rules) == {"r-2"}


@pytest.mark.parametrize("applies, code", [
    ("Diese Hallenordnung gilt nur für Kletterhallen mit Außenwand.", "scope_missing"),
    ("Auf Kletterhallen ohne Außenwand ist sie nicht anzuwenden und darf dort nicht ausgehängt werden.", "uncited_normative"),
])
def test_where_the_document_applies_is_asked_for_and_may_be_answered_by_a_scope(applies, code):
    scope = {"id": "s-1", "governs": "document", "subject": "halle", "when": f("halle.mit_aussenwand"), "src": [FIRST], "text": applies}
    second = {**RIGHT, "src": ["doc/par-1/abs-2"]}
    _, report, asked, result = run([applies, KEY], answer(OPENED, second), answer(yes_no(("halle.mit_aussenwand", "mit Außenwand")), scopes=[scope]))
    assert asked == ["initial", "correction"] and outcome(report, FIRST)["resolved"] == [code] and report["added"] == 1
    assert [s["id"] for s in result.to_json_dict()["scopes"]] == ["s-1"]
    assert code not in {x["code"] for x in result.report["validation"]["findings"]}
    # a scope for a passage nobody asked about is not taken
    _, report, _, result = run([KEY, applies], answer(OPENED, RIGHT, {**RIGHT, "id": "r-2", "src": ["doc/par-1/abs-2"], "modality": "must_not"}),
                               answer(yes_no(("halle.mit_aussenwand", "mit Außenwand")), scopes=[scope]))
    assert not result.to_json_dict().get("scopes")


# ── an addition a check asked for ─────────────────────────────────────────────────────────────────────────────────────
def test_a_new_rule_that_leaves_out_a_condition_is_worth_more_than_a_passage_without_a_rule():
    text = "Matten müssen vor dem Verleih gegen Verrutschen gesichert sein."
    gap = {**SECOND, "text": text, "reading": {"modal": "müssen", "conditions": ["vor dem Verleih"]}}
    rules, report, _, result = run([KEY, text], answer(OPENED, RIGHT), answer(SECURED, gap))
    assert outcome(report, "doc/par-1/abs-2")["outcome"] == "applied" and rules["r-2"]["review"]["status"] == "draft"
    assert "condition_only_quoted" in finding_codes(result, "r-2")  # and the reviewer is told what is missing


def test_a_condition_and_an_exception_that_only_the_reading_quotes_are_asked_for():
    text, but = "Matten sind vor dem Verleih gegen Verrutschen zu sichern, ausgenommen fest verklebte Matten.", "ausgenommen fest verklebte Matten"
    facts = {**ON_MATS, **yes_no(("matte.verklebt", "fest verklebt"), ("matte.verleih", "Verleih steht bevor"))}
    first = rule(text, subject="matte", require=f("matte.gesichert"),
                 reading={"modal": "sind … zu sichern", "conditions": ["vor dem Verleih"], "exceptions": [but]})
    whole = {**first, "when": f("matte.verleih"), "exceptions": [excepted(f("matte.verklebt"), but)]}
    rules, report, asked, result = run([text], answer(facts, first), answer({}, whole))
    assert asked == ["initial", "correction"] and outcome(report)["completes"] == ["condition_only_quoted", "exception_only_quoted"]
    assert rules["r-1"]["when"] == whole["when"] and rules["r-1"]["exceptions"]
    assert not finding_codes(result) & {"condition_only_quoted", "exception_only_quoted"}


def test_a_term_that_two_definitions_give_is_asked_for_and_the_second_gets_a_name_of_its_own():
    area, disregarded = "Grundfläche ist die Fläche der Halle mit allen Nebenräumen.", "Lagerfläche ist die Fläche der Räume, in denen Matten lagern."
    facts = quantity("halle.grundflaeche", "Grundfläche", "m²")
    one = {"id": "d-1", "type": "definition", "src": [FIRST], "defines": "halle.grundflaeche", "text": area, "reading": {"modal": "ist"}}
    two = {**one, "id": "d-2", "src": ["doc/par-1/abs-2"], "text": disregarded}
    named = {**two, "defines": "halle.lagerflaeche"}
    rules, report, asked, result = run([area, disregarded], answer(facts, one, two), answer(quantity("halle.lagerflaeche", "Lagerfläche", "m²"), named))
    assert asked == ["initial", "correction"] and outcome(report, "d-2")["corrects"] == ["defined_twice"]
    assert rules["d-1"]["defines"] == "halle.grundflaeche" and rules["d-2"]["defines"] == "halle.lagerflaeche"


def test_a_condition_that_every_object_meets_is_asked_for():
    kept, marked = "Matten müssen gegen Verrutschen gesichert sein.", "Gesicherte Matten müssen trocken sein."
    first = rule(kept, subject="matte", require=f("matte.gesichert"), reading={"modal": "müssen"})
    second = {**rule(marked, at="doc/par-1/abs-2", subject="matte", when={"rule": "r-1", "is": "applicable"}, require=f("matte.trocken"),
                     reading={"modal": "müssen", "conditions": ["Gesicherte Matten"]}), "id": "r-2"}
    rules, report, asked, result = run([kept, marked], answer(ON_MATS, first, second), answer({}, {**second, "when": f("matte.gesichert")}))
    assert asked == ["initial", "correction"] and outcome(report, "r-2")["corrects"] == ["condition_always_met"]
    assert rules["r-2"]["when"] == f("matte.gesichert") and "condition_always_met" not in finding_codes(result, "r-2")


def test_an_exception_the_rule_left_out_is_added():
    text = "Matten sind gegen Verrutschen zu sichern, ausgenommen fest verklebte Matten."
    facts = {**SECURED, **yes_no(("matte.verklebt", "fest verklebt"))}
    first = rule(text, subject="matte", require=f("matte.gesichert"), reading={"modal": "sind … zu sichern"})
    whole = {**first, "reading": {"modal": "sind … zu sichern", "exceptions": ["ausgenommen fest verklebte Matten"]},
             "exceptions": [excepted(f("matte.verklebt"), "ausgenommen fest verklebte Matten")]}
    rules, report, _, _ = run([text], answer(facts, first), answer({}, whole))
    assert outcome(report)["completes"] == ["exception_left_out"] and rules["r-1"]["exceptions"]
    assert "Completed by a second request" in marks(rules["r-1"])


# ── "only permitted …" written as a permission ────────────────────────────────────────────────────────────────────────
HIGH = "Eine Kletterhöhe von mehr als 15 m ist nur in Hallen mit Aufsicht zulässig."
HEIGHT = {**yes_no(("halle.mit_aufsicht", "mit Aufsicht")), **quantity("halle.kletterhoehe", "Kletterhöhe", "m")}
ABOVE = op(">", f("halle.kletterhoehe"), q(15, "m"))
PERMITTED = rule(HIGH, subject="halle", modality="may", when=f("halle.mit_aufsicht"), require=ABOVE,
                 reading={"modal": "ist … zulässig", "conditions": ["nur in Hallen mit Aufsicht"]})
DEMANDED = rule(HIGH, subject="halle", modality="must", when=ABOVE, require=f("halle.mit_aufsicht"),
                reading={"modal": "ist nur … zulässig", "conditions": ["Eine Kletterhöhe von mehr als 15 m"]})


def test_only_permitted_under_a_condition_demands_the_condition():
    rules, report, _, result = run([HIGH], answer(HEIGHT, PERMITTED), answer({}, DEMANDED))
    assert outcome(report)["corrects"] == ["restriction_as_permission"] and rules["r-1"]["modality"] == "must"
    assert not finding_codes(result) & {"restriction_as_permission", "condition_not_in_logic"}
    # a duty that demands nothing is no correction of it
    rules, report, _, _ = run([HIGH], answer(HEIGHT, PERMITTED), answer({}, {**DEMANDED, "require": True}))
    assert outcome(report)["outcome"] == "rejected" and rules["r-1"]["modality"] == "may"


def test_a_real_permission_is_no_restriction():
    text = "Klettern ohne Aufsicht ist in Hallen mit Matten zulässig."
    facts = yes_no(("halle.mit_matten", "mit Matten"), ("halle.klettern_ohne_aufsicht", "Klettern ohne Aufsicht"))
    allowed = rule(text, subject="halle", modality="may", when=f("halle.mit_matten"), require=f("halle.klettern_ohne_aufsicht"),
                   reading={"modal": "ist … zulässig", "conditions": ["in Hallen mit Matten"]})
    _, _, asked, result = run([text], answer(facts, allowed))
    assert asked == ["initial"] and "restriction_as_permission" not in finding_codes(result)


# ── a unit that is none, and what a convention leaves out ─────────────────────────────────────────────────────────────
def test_the_correction_may_replace_a_unit_that_is_none():
    text = "Seile müssen einer Kraft von mindestens 22 kN standhalten."
    symbol, unit = quantity("seil.haltekraft", "Haltekraft", "Fk"), quantity("seil.haltekraft", "Haltekraft", "kN")
    first = rule(text, subject="seil", require=op(">=", f("seil.haltekraft"), q(22, "Fk")), reading={"modal": "müssen"})
    rules, report, _, result = run([text], answer(symbol, first), answer(unit, {**first, "require": op(">=", f("seil.haltekraft"), q(22, "kN"))}))
    assert outcome(report)["outcome"] == "applied" and rules["r-1"]["require"]["args"][1]["unit"] == "kN"
    assert result.to_json_dict()["facts"]["seil.haltekraft"]["unit"] == "kN"
    # a declared unit that is one is never changed by a correction
    metre = quantity("seil.laenge", "Länge", "m")
    _, report, _, result = run([KEY], answer({**OPENED, **metre}, INVERTED), answer(quantity("seil.laenge", "Länge", "cm"), RIGHT))
    assert result.to_json_dict()["facts"]["seil.laenge"]["unit"] == "m" and any(o["kind"] == "declarations" for o in report["outcomes"])


def test_what_the_first_answer_only_read_is_open_until_the_correction_declares_it():
    in_rain = {"when": f("halle.bei_regen")}
    first, right = {**INVERTED, **in_rain}, {**RIGHT, **in_rain}
    rules, _, _, result = run([KEY], answer(OPENED, first), answer({}, right))
    assert rules["r-1"]["modality"] == "must" and "no answer declares it" in marks(rules["r-1"])
    assert result.to_json_dict()["facts"]["halle.bei_regen"] == {"label": "bei regen", "type": "boolean"}
    rules, _, _, result = run([KEY], answer(OPENED, first), answer(yes_no(("halle.bei_regen", "Öffnung bei Regen")), right))
    assert rules["r-1"]["modality"] == "must" and "no answer declares it" not in marks(rules["r-1"])
    assert result.to_json_dict()["facts"]["halle.bei_regen"]["label"] == "Öffnung bei Regen"


def test_what_a_convention_leaves_out_is_left_out_by_the_rule_that_measures():
    measured, convention = "Seile dürfen höchstens 60 m lang sein.", "Bei der Messung der Seillänge bleiben Endknoten außer Betracht."
    facts = {**quantity("seil.laenge", "Länge", "m"), **quantity("seil.endknoten_laenge", "Länge der Endknoten", "m")}
    limit = rule(measured, subject="seil", reading={"modal": "dürfen"}, require=op("<=", f("seil.laenge"), q(60, "m")))
    left_out = {"id": "d-2", "type": "definition", "src": ["doc/par-1/abs-2"], "defines": "seil.endknoten_laenge", "text": convention,
                "reading": {"modal": "bleiben … außer Betracht"}}
    applied = {**limit, "require": op("<=", op("-", f("seil.laenge"), f("seil.endknoten_laenge")), q(60, "m"))}
    rules, report, asked, result = run([measured, convention], answer(facts, limit, left_out), answer({}, applied))
    assert asked == ["initial", "correction"] and rules["r-1"]["require"] == applied["require"]
    assert outcome(report, "d-2")["outcome"] == "applied" and "r-1 now leaves it out" in outcome(report, "d-2")["reason"]
    assert "convention_not_applied" not in finding_codes(result, "d-2")


# ── the object a corrected rule is about ──────────────────────────────────────────────────────────────────────────────
def test_a_rule_may_move_to_the_object_whose_state_decides_it_while_it_still_speaks_of_the_first():
    entities = {"halle": {"label": "Halle"}, "matte": {"label": "Matte"}}
    facts = {"halle.matten": {"label": "Matten", "type": "collection", "items": "matte"}, "halle.gross": {"label": "groß", "type": "boolean"},
             "matte.halle": {"label": "Halle", "type": "relation", "items": "halle"}, "matte.gesichert": {"label": "gesichert", "type": "boolean"}}
    before = {"subject": "matte", "when": f("matte.halle.gross"), "require": f("matte.gesichert")}
    seen_from_hall = {"subject": "halle", "when": f("halle.gross"), "require": {"op": "all", "over": "halle.matten", "as": "$m", "args": [f("$m.gesichert")]}}
    assert correction.subject_change(before, seen_from_hall, entities, entities, facts, []) is None
    loses_the_mats = {"subject": "halle", "when": f("halle.gross"), "require": f("halle.gross")}
    assert correction.subject_change({**before, "when": None}, loses_the_mats, entities, entities, {k: v for k, v in facts.items() if k != "matte.halle"}, [])


def test_the_cases_of_these_tests_are_valid_rule_json():
    for facts, provisions, records in ((OPENED, [KEY], [RIGHT]), (LANGUAGES, [NOTICE], [GERMAN, SIMPLE]), (HEIGHT, [HIGH], [DEMANDED])):
        legal = document(*provisions)
        report = validate({"schemaVersion": "3.0", "document": {"id": legal["id"], "language": "de"}, "entities": ENTITIES, "facts": facts, "rules": records}, legal)
        assert not [x for x in report.findings if x["category"] in ("invalid_logic", "source_mismatch", "potential_issue")], report.findings


def test_a_convention_that_a_rule_reads_for_every_member_of_a_list_is_applied():
    """The requirement reads what the convention defines through the variable of a collection, not by its own name."""
    measured, convention = "Die Seile der Halle dürfen höchstens 60 m lang sein.", "Bei der Messung der Seillänge bleiben Endknoten außer Betracht."
    facts = {**quantity("seil.laenge", "Länge ohne Endknoten", "m"), "halle.seile": {"label": "Seile", "type": "collection", "items": "seil"}}
    limit = rule(measured, subject="halle", reading={"modal": "dürfen"},
                 require={"op": "all", "over": "halle.seile", "as": "$s", "args": [op("<=", f("$s.laenge"), q(60, "m"))]})
    defined = {"id": "d-2", "type": "definition", "src": ["doc/par-1/abs-2"], "defines": "seil.laenge", "text": convention,
               "reading": {"modal": "bleiben … außer Betracht"}, "review": {"status": "draft"}}
    assert "convention_not_applied" not in codes([limit, defined], facts, measured, convention, rule_id="d-2")
    unread = {**limit, "require": {**limit["require"], "args": [f("$s.geprueft")]}}
    assert "convention_not_applied" in codes([unread, defined], {**facts, **yes_no(("seil.geprueft", "geprüft"))}, measured, convention, rule_id="d-2")


# ── a problem that asks for one case changes nothing else (`odos.llm.extraction.case_guard`) ─────────────────────────
LENT = "Seile müssen vor dem Verleih geprüft und trocken sein, ausgenommen Leihseile."
STATE = yes_no(("seil.geprueft", "geprüft"), ("seil.trocken", "trocken"))
CASE = yes_no(("seil.verleih", "Verleih steht bevor"), ("seil.leihseil", "Leihseil"), ("seil.neu", "neu"))
TWO_DUTIES, ONE_OF_THEM = (op(name, f("seil.geprueft"), f("seil.trocken")) for name in ("and", "or"))
ASKED = {"conditions": ["vor dem Verleih"], "exceptions": ["ausgenommen Leihseile"]}
RENTAL = excepted(f("seil.leihseil"), "ausgenommen Leihseile")


def case(first, reply, facts=STATE, text=LENT):
    """The outcome of a reply to the question for what the reading quotes and the logic lacks, and the rule that is left."""
    rules, report, asked, _ = run([text], answer(facts, first), answer(CASE, {**first, **reply}))
    assert asked == ["initial", "correction"]
    return outcome(report), rules["r-1"]


def lent(*quoted, **parts):
    return rule(LENT, subject="seil", **{"require": TWO_DUTIES, "reading": {"modal": "müssen", **{k: ASKED[k] for k in quoted}}, **parts})


@pytest.mark.parametrize("quoted, reply", [
    (["conditions"], {"when": f("seil.verleih")}),
    (["exceptions"], {"exceptions": [RENTAL]}),
    (["exceptions"], {"require": op("or", TWO_DUTIES, f("seil.leihseil"))}),  # another way to meet it
    (["conditions", "exceptions"], {"when": f("seil.verleih"), "exceptions": [RENTAL]}),
], ids=["condition", "exception", "another-way", "both"])
def test_the_case_that_was_asked_for_is_added(quoted, reply):
    done, left = case(lent(*quoted), reply)
    assert done["outcome"] == "applied" and {k: left.get(k) for k in reply} == reply


@pytest.mark.parametrize("quoted, reply", [
    (["conditions"], {"when": f("seil.verleih"), "require": ONE_OF_THEM}),
    (["exceptions"], {"require": ONE_OF_THEM, "exceptions": [RENTAL]}),
    (["conditions", "exceptions"], {"when": f("seil.verleih"), "require": ONE_OF_THEM, "exceptions": [RENTAL]}),
    (["conditions"], {"when": f("seil.trocken"), "require": f("seil.geprueft")}),  # one of the two duties as the condition
    (["conditions"], {"when": op("not", f("seil.trocken")), "require": f("seil.geprueft")}),
    (["conditions"], {"when": f("seil.verleih"), "require": f("seil.geprueft"), "exceptions": [excepted(f("seil.trocken"), "trocken")]}),
], ids=["either", "either-with-exception", "either-with-both", "duty-as-condition", "duty-denied", "duty-as-exception"])
def test_a_reply_that_also_changes_the_requirement_is_not_taken(quoted, reply):
    """The finding would be gone, and the rule would demand something else than its text."""
    first = lent(*quoted)
    done, left = case(first, reply)
    assert done["outcome"] == "rejected" and "changes what the rule requires" in done["reason"]
    assert left["require"] == TWO_DUTIES and "when" not in left and "exceptions" not in left


def test_an_operand_that_the_quoted_clause_states_may_move_into_the_condition():
    text = "Seile, die neu sind, müssen geprüft sein."
    first = rule(text, subject="seil", require=op("and", f("seil.neu"), f("seil.geprueft")), reading={"modal": "müssen", "conditions": ["die neu sind"]})
    asked = {"condition_not_in_logic"}
    facts = {**STATE, **CASE}
    assert correction.changed_elsewhere(first, {**first, "when": f("seil.neu"), "require": f("seil.geprueft")}, asked, facts) is None
    assert correction.changed_elsewhere(first, {**first, "when": f("seil.geprueft"), "require": f("seil.neu")}, asked, facts)


LIMIT = quantity("seil.dicke", "Dicke", "mm")


def test_a_limit_does_not_become_the_condition_of_a_duty_that_nobody_stated():
    text = "Seile müssen vor dem Verleih mehr als 9 mm dick sein."
    first = rule(text, subject="seil", require=op(">", f("seil.dicke"), q(9, "mm")), reading={"modal": "müssen", "conditions": ["vor dem Verleih"]})
    done, left = case(first, {"when": op(">", f("seil.dicke"), q(9, "mm")), "require": f("seil.trocken")}, {**LIMIT, **STATE}, text)
    assert done["outcome"] == "rejected" and left["require"] == first["require"]


@pytest.mark.parametrize("when, kept", [
    (op("or", f("seil.neu"), f("seil.gefaerbt")), False), (f("seil.neu"), False),
    (op("and", f("seil.neu"), op("not", f("seil.gefaerbt"))), False), (op("and", f("seil.neu"), f("seil.gefaerbt")), True)])
def test_the_other_conditions_stay_when_an_exception_is_asked_for(when, kept):
    text = "Seile müssen trocken sein, wenn sie neu und gefärbt sind, ausgenommen Leihseile."
    first = rule(text, subject="seil", when=op("and", f("seil.neu"), f("seil.gefaerbt")), require=f("seil.trocken"),
                 reading={"modal": "müssen", "conditions": ["wenn sie neu und gefärbt sind"], "exceptions": ["ausgenommen Leihseile"]})
    done, left = case(first, {"when": when, "exceptions": [RENTAL]}, {**STATE, **yes_no(("seil.neu", "neu"), ("seil.gefaerbt", "gefärbt"))}, text)
    assert (done["outcome"] == "applied") is kept and left["when"] == first["when"]


@pytest.mark.parametrize("changed_to", [{"effect": "alternative"}, {"require": f("seil.trocken")}, {"when": f("seil.neu")}])
def test_an_exception_that_was_right_stays_as_it_is(changed_to):
    text = "Seile müssen vor dem Verleih geprüft sein; für Leihseile genügt eine Sichtkontrolle."
    facts = {**STATE, **yes_no(("seil.leihseil", "Leihseil"), ("seil.sichtkontrolle", "Sichtkontrolle durchgeführt"))}
    right = excepted(f("seil.leihseil"), "für Leihseile genügt eine Sichtkontrolle", "replace", require=f("seil.sichtkontrolle"))
    first = rule(text, subject="seil", require=f("seil.geprueft"), exceptions=[right],
                 reading={"modal": "müssen", "conditions": ["vor dem Verleih"], "exceptions": ["für Leihseile genügt eine Sichtkontrolle"]})
    done, left = case(first, {"when": f("seil.verleih"), "exceptions": [{**right, **changed_to}]}, facts, text)
    assert done["outcome"] == "rejected" and left["exceptions"] == [right]
    assert case(first, {"when": f("seil.verleih")}, facts, text)[0]["outcome"] == "applied"


@pytest.mark.parametrize("quoted, reply, reason", [
    ("conditions", {"when": f("seil.neu")}, "does not name"),
    ("exceptions", {"exceptions": [excepted(f("seil.neu"), "ausgenommen Leihseile")]}, "does not name"),
    ("exceptions", {"exceptions": [excepted(op("not", f("seil.leihseil")), "ausgenommen Leihseile")]}, "the other way round"),
], ids=["another-condition", "another-exception", "opposite-exception"])
def test_a_case_that_the_clause_does_not_name_or_denies_is_left_to_a_person(quoted, reply, reason):
    text = {"conditions": "Seile müssen vor dem Verleih geprüft und trocken sein.", "exceptions": "Seile müssen geprüft und trocken sein, ausgenommen Leihseile."}[quoted]
    first = rule(text, subject="seil", require=TWO_DUTIES, reading={"modal": "müssen", quoted: ASKED[quoted]})
    done, left = case(first, reply, text=text)
    assert done["outcome"] == "suggested" and reason in done["reason"] and done["suggestion"]
    assert left["require"] == TWO_DUTIES and "when" not in left and "exceptions" not in left
    # what an exception releases is not what the rule is about: it would apply to nothing else
    assert quoted == "conditions" or case(first, {"when": f("seil.leihseil")}, text=text)[0]["outcome"] == "rejected"


@pytest.mark.parametrize("clause, node, reads", [
    ("wenn sie nicht nass sind", op("not", f("seil.nass")), True), ("wenn sie nicht nass sind", f("seil.nass"), False),
    ("wenn sie nass sind", op("==", f("seil.nass"), False), False), ("ungeprüfte Seile", op("not", f("seil.geprueft")), True),
    ("ohne Prüfung", op("not", f("seil.geprueft")), True), ("ohne Prüfung", f("seil.ohne_pruefung"), True),
    ("vor der Prüfung", op("not", f("seil.geprueft")), True),  # "before" may mean "not yet"
    ("Seile der Art Leihseil", op("==", f("seil.art"), "Leihseil"), True), ("Seile der Art Leihseil", op("!=", f("seil.art"), "Leihseil"), False),
])
def test_a_condition_is_compared_with_the_sense_of_its_clause(clause, node, reads):
    facts = {**yes_no(("seil.nass", "nass"), ("seil.geprueft", "geprüft"), ("seil.ohne_pruefung", "ohne Prüfung")),
             "seil.art": {"label": "Art", "type": "enum", "values": ["Leihseil", "eigenes Seil"]}}
    first = rule("Seile müssen trocken sein.", subject="seil", require=f("seil.trocken"), reading={"modal": "müssen", "conditions": [clause]})
    assert (correction.unclear(first, {**first, "when": node}, {"condition_only_quoted"}, facts, "de") is None) is reads


FORBIDDEN = "Seile dürfen nicht im Freien gelagert werden, ausgenommen Leihseile."


@pytest.mark.parametrize("reply, taken", [
    ({"require": op("and", f("seil.im_freien"), op("not", f("seil.leihseil")))}, True), ({"exceptions": [RENTAL]}, True),
    ({"require": op("or", f("seil.im_freien"), f("seil.leihseil"))}, False)], ids=["not-these", "exception", "also-these"])
def test_a_prohibition_leaves_a_case_out_and_does_not_forbid_it(reply, taken):
    """ "A or B" is another way to meet a duty, and one more thing that is forbidden."""
    first = rule(FORBIDDEN, subject="seil", modality="must_not", require=f("seil.im_freien"),
                 reading={"modal": "dürfen nicht", "exceptions": ["ausgenommen Leihseile"]})
    done, left = case(first, reply, yes_no(("seil.im_freien", "im Freien gelagert")), FORBIDDEN)
    assert (done["outcome"] == "applied") is taken and (left["require"] == first["require"]) is ("require" not in reply or not taken)


def test_no_correction_brings_in_a_number_that_the_text_does_not_have():
    text = "Seile müssen geprüft sein, ausgenommen dünne Seile."
    first = rule(text, subject="seil", require=f("seil.geprueft"), reading={"modal": "müssen", "exceptions": ["ausgenommen dünne Seile"]})
    rules, report, _, _ = run([text], answer(STATE, first), answer(LIMIT, {**first, "exceptions": [excepted(op("<", f("seil.dicke"), q(6, "mm")), "ausgenommen dünne Seile")]}))
    assert outcome(report)["outcome"] == "rejected" and "6 mm" in outcome(report)["reason"] and "exceptions" not in rules["r-1"]
