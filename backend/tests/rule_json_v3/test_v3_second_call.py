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
from .records import ENTITIES, document, excepted, f, op, q, quantity, rule, yes_no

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
