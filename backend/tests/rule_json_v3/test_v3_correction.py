"""The source check and the correction of a Rule JSON 3.0 extraction, with canned model answers (no request is sent).

`max_model_calls` 3 is: extraction, a source check by a second reading (`odos.llm.extraction.verification`), and one
correction request that names the records with problems and takes a patch (`odos.llm.extraction.correction`). What is tested
here: what each request contains, that a claim of the source check counts only with a quote of the source and is never
proof, that a correction replaces a rule only where it is a technical repair that leaves what the rule states unchanged
(a semantic correction is kept as a suggestion for the reviewer, the original rule stays with its findings), that every
other rule stays byte for byte, and that review decisions of unaffected rules are kept.

The document is the fictional boat-house ordinance of `test_v3_fidelity`."""

from __future__ import annotations

import copy
import json

import pytest

from odos import rule_extraction_jobs as rx
from odos import rule_reviews as rv
from odos.artifact_names import LEGAL_JSON
from odos.llm.extraction.replay import reprocess
from odos.llm.extraction import correction, prompt, verification
from odos.llm.extraction.runner import extract_document
from odos.rule_json.validate import validate
from odos.llm.extraction.vocabulary import Part

from .test_v3_extraction import Fake, stable
from .test_v3_fidelity import ENTITIES, FACTS, HEATED, LOGBOOK, ORDINANCE, SCOPE, WEIGHT, WINCH, changed, cmp, rule
from .test_v3_review import Storage

PART = "doc/par-2"


def declared(*records):
    """The entities and facts the records use, as a part declares them."""
    text = json.dumps(records, ensure_ascii=False)
    facts = {n: d for n, d in FACTS.items() if f'"{n}"' in text or f'"{n}.' in text}
    for name in list(facts):  # a relation path reads the facts of the object it leads to
        if facts[name].get("items"):
            facts.update({n: d for n, d in FACTS.items() if n.startswith(facts[name]["items"] + ".") and n.split(".")[1] in text})
    entities = {n: d for n, d in ENTITIES.items() if any(f.startswith(n + ".") for f in facts) or f'"subject": "{n}"' in text
                or any(d.get("items") == n for d in facts.values())}
    return entities, facts


def answer(*records, scopes=()):
    entities, facts = declared(*records, *scopes)
    return {"entities": entities, "facts": facts, "scopes": list(scopes), "rules": list(records)}


def extract(par_2, calls=3, checks=None, par_1=None):
    fake = Fake({"doc/par-1": par_1 or answer(scopes=[SCOPE]), PART: par_2}, checks=checks)
    return extract_document(ORDINANCE, client=fake, max_workers=1, max_model_calls=calls), fake


def part_report(result, target=PART):
    return next(c for c in result.report["chunks"] if c["targetId"] == target)["report"]


def by_id(result):
    return {r["id"]: r for r in result.rules}


NO_TRIGGER = changed(LOGBOOK, when=None)  # the reading quotes "auf Verlangen", the logic holds no condition
PATCH = {"facts": {"wartungsbuch.von_hafenbehoerde_verlangt": FACTS["wartungsbuch.von_hafenbehoerde_verlangt"]}, "rules": [LOGBOOK]}


# ── the three requests ────────────────────────────────────────────────────────────────────────────────────────────────
def test_one_call_checks_without_a_model_and_asks_nothing_back():
    result, fake = extract(answer(HEATED, NO_TRIGGER, WEIGHT), calls=1)
    assert [r["kind"] for r in fake.requests] == ["initial", "initial"]
    report = part_report(result)
    assert report["verification"]["performed"] is False and report["correction"]["requested"] == 0
    assert "when" not in by_id(result)["r-2-1"]
    assert any(f["code"] == "condition_not_in_logic" and f["rule"] == "r-2-1" for f in result.report["validation"]["findings"])
    assert any("condition_not_in_logic" in p for p in report["rounds"][0]["problems"])  # found, reported, not sent


def test_a_semantic_correction_is_a_suggestion_and_every_rule_stays_byte_for_byte():
    untouched, _ = extract(answer(HEATED, NO_TRIGGER, WEIGHT), calls=1)
    result, fake = extract([answer(HEATED, NO_TRIGGER, WEIGHT), PATCH])
    requests = [r for r in fake.requests if r["target"] == PART]
    assert [r["kind"] for r in requests] == ["initial", "verify", "correction"]
    asked = requests[2]
    # the correction request: the precise requirement, and through the history the source text and the original rule
    assert asked["user"].startswith(prompt.CORRECTION_HEADER) and "rule r-2-1" in asked["user"] and "condition_not_in_logic" in asked["user"]
    assert "r-2-4" not in asked["user"] and "r-2-3" not in asked["user"]
    (_, first_request), (_, first_answer) = asked["history"]
    assert "auf Verlangen das Wartungsbuch vor" in first_request and '"r-2-1"' in first_answer
    rules, before = by_id(result), by_id(untouched)
    for kept in ("r-2-4", "r-2-3", "r-2-1"):  # the corrected rule too: a new condition changes what it states
        assert json.dumps(rules[kept], sort_keys=True, ensure_ascii=False) == json.dumps(before[kept], sort_keys=True, ensure_ascii=False)
    assert result.to_json_dict()["scopes"] == untouched.to_json_dict()["scopes"]
    assert "when" not in rules["r-2-1"] and rules["r-2-1"]["review"]["status"] == "draft"
    report = part_report(result)
    assert report["modelCalls"] == 3 and report["verificationCalls"] == 1 and report["feedbackRounds"] == 1
    outcome = report["correction"]["outcomes"][0]
    assert (report["correction"]["applied"], report["correction"]["suggested"]) == (0, 1) and outcome["outcome"] == "suggested"
    assert outcome["resolved"] == ["condition_not_in_logic"] and outcome["changes"] == ["conditions"]
    assert outcome["suggestion"]["when"] == LOGBOOK["when"] and "wartungsbuch.von_hafenbehoerde_verlangt" in outcome["declarations"]["facts"]
    assert "kept as a suggestion for the reviewer" in outcome["reason"]
    assert result.report["corrections"]["suggested"] == 1 and result.generation["workflow"]["corrections"]["applied"] == 0
    [suggestion] = result.generation["correctionSuggestions"]  # stored with the rule set: the review shows it
    assert (suggestion["kind"], suggestion["target"], suggestion["part"]) == ("rule", "r-2-1", PART)
    assert suggestion["record"]["when"] == LOGBOOK["when"] and suggestion["resolves"] == ["condition_not_in_logic"]
    assert "wartungsbuch.von_hafenbehoerde_verlangt" not in result.to_json_dict()["facts"]  # declared only with the suggestion
    assert any(f["code"] == "condition_not_in_logic" and f["rule"] == "r-2-1" for f in result.report["validation"]["findings"])


def test_the_source_check_gets_the_source_and_the_rules_and_no_schema():
    result, fake = extract(answer(HEATED, WEIGHT))
    check = next(r for r in fake.requests if r["kind"] == "verify" and r["target"] == PART)
    assert check["system"] == verification.SYSTEM and "$defs" not in check["system"] and check["history"] is None
    head, body = check["user"].split("\n", 1)
    payload = json.loads(body)
    assert head == verification.HEADER and {e["id"] for e in payload["source"]} >= {"doc/par-2/abs-3", "doc/par-2/abs-4"}
    assert [r["id"] for r in payload["rules"]["rules"]] == ["r-2-4", "r-2-3"] and all("review" not in r for r in payload["rules"]["rules"])
    assert payload["rules"]["rules"][1]["require"]["op"] == ">" and "forbid" not in payload["rules"]["rules"][1]  # plain 3.0
    assert len(check["system"]) + len(check["user"]) < 0.5 * len(fake.requests[0]["system"])
    # no rule to correct; the third request asks for the statements of the part that no rule makes
    assert [r["kind"] for r in fake.requests if r["target"] == PART] == ["initial", "verify", "correction"]
    asked = fake.requests[-1]["user"] if fake.requests[-1]["target"] == PART else next(r["user"] for r in fake.requests if r["target"] == PART and r["kind"] == "correction")
    assert "\n- passage " in asked and "\n- rule " not in asked
    assert part_report(result)["verification"] == {**part_report(result)["verification"], "performed": True, "reported": 0, "grounded": 0, "open": 0}


# ── a claim of the source check ───────────────────────────────────────────────────────────────────────────────────────
# "Öffentlich zugängliche Bootshäuser müssen nachts beleuchtet sein.": the qualifier of the noun limits the rule
EVERYWHERE = rule("r-2-12", "bootshaus", "doc/par-2/abs-12", reading={"modal": "müssen"}, require={"fact": "bootshaus.nachts_beleuchtet"})
PUBLIC_ONLY = changed(EVERYWHERE, when={"fact": "bootshaus.oeffentlich_zugaenglich"})
CLAIM = {"rule": "r-2-12", "defect": "missing_condition", "quote": "Öffentlich zugängliche Bootshäuser", "path": "when",
         "explain": "The wording limits the duty to publicly accessible boat houses; the rule applies to every boat house."}


def test_no_deterministic_check_sees_a_qualifier_that_only_reading_finds():
    rs = {"schemaVersion": "3.0", "document": {"id": "bootshausordnung", "language": "de"}, "entities": ENTITIES, "facts": FACTS,
          "rules": [copy.deepcopy(EVERYWHERE)]}
    assert not [f for f in validate(rs, ORDINANCE).findings if f.get("rule") == "r-2-12" and f["code"] in correction.CORRECTABLE]


def test_a_grounded_claim_becomes_a_correction_requirement_and_an_addition_that_answers_it_is_applied():
    patch = {"facts": {"bootshaus.oeffentlich_zugaenglich": FACTS["bootshaus.oeffentlich_zugaenglich"]}, "rules": [PUBLIC_ONLY]}
    result, fake = extract([answer(EVERYWHERE, WEIGHT), patch], checks={PART: {"findings": [CLAIM]}})
    asked = next(r for r in fake.requests if r["kind"] == "correction")
    assert "[source check: missing_condition]" in asked["user"] and "„Öffentlich zugängliche Bootshäuser“" in asked["user"] and "can be wrong" in asked["user"]
    kept = by_id(result)["r-2-12"]
    # the correction adds the condition the second reading found in the wording and keeps the rest: applied, marked
    assert kept["when"] == PUBLIC_ONLY["when"] and kept["require"] == EVERYWHERE["require"]
    report = part_report(result)
    assert report["verification"]["grounded"] == 1
    outcome = report["correction"]["outcomes"][0]
    assert outcome["outcome"] == "applied" and outcome["completes"] == ["missing_condition"] and "when" not in outcome["replaced"]
    assert any("Completed by a second request" in a["text"] for a in kept["review"]["ambiguities"])


def test_a_claim_without_a_quote_of_the_source_is_dropped_and_an_unanswered_one_is_a_question_never_a_verdict():
    claims = [CLAIM,
              {"rule": "r-2-12", "defect": "wrong_value", "quote": "müssen tagsüber beleuchtet sein", "explain": "not in the source"},
              {"rule": "r-9-9", "defect": "missing_condition", "quote": "Öffentlich zugängliche Bootshäuser"},
              {"rule": "r-2-3", "defect": "too_strict", "quote": "400 kg"},
              "r-2-3 looks fine"]
    declined = {"rules": [], "unchanged": [{"rule": "r-2-12", "reason": "„müssen nachts beleuchtet sein“ gilt für jedes Bootshaus."}]}
    result, _ = extract([answer(EVERYWHERE, WEIGHT), declined], checks={PART: {"findings": claims}})
    report = part_report(result)
    assert (report["verification"]["reported"], report["verification"]["grounded"], report["verification"]["dropped"]) == (5, 1, 4)
    reasons = [d["reason"] for r in report["rounds"] if r["mode"] == "verify" for d in r["dropped"]]
    assert reasons == ["its quote is not in the source of this part", "names no rule or scope of this part", "names no defect of the list", "not an object"]
    assert "No finding does not confirm a rule" in report["verification"]["meaning"]
    kept = by_id(result)["r-2-12"]
    assert "when" not in kept and report["correction"]["outcomes"][0]["outcome"] == "declined"  # the rule is as extracted
    question = kept["review"]["ambiguities"][-1]
    assert question["about"] == "condition" and question["text"].startswith("Source check by a model (a claim to check, no proof): missing condition")
    assert "„Öffentlich zugängliche Bootshäuser“" in question["text"] and report["verification"]["open"] == 1
    # nothing marks a rule as checked, verified or correct: every rule is a draft, with or without a claim
    text = json.dumps(result.to_json_dict(), ensure_ascii=False)
    assert {r["review"]["status"] for r in result.rules} == {"draft"} and "verified" not in text and "confirmed" not in text


def test_an_answer_of_the_source_check_that_cannot_be_read_changes_nothing():
    plain, _ = extract(answer(HEATED, WEIGHT), calls=1)
    result, _ = extract(answer(HEATED, WEIGHT), checks={PART: "The rules look correct to me."})
    assert stable(result)["rules"] == stable(plain)["rules"]
    assert part_report(result)["verification"]["performed"] is False and "could not be read" in part_report(result)["verification"]["reason"]


def test_the_answer_of_the_source_check_is_parsed_and_grounded():
    assert verification.parse('```json\n{"findings": []}\n```') == [] and verification.parse('Here: {"findings": [{"rule": "r"}]} done') == [{"rule": "r"}]
    assert verification.parse("no json") is None and verification.parse('{"rules": []}') is None and verification.parse('[1]') is None
    rs = {"rules": [{"id": "r-1"}], "scopes": [{"id": "s-1"}]}
    source = "die tür muss in höchstens 5 s schließen. ¶ dies gilt nicht für tore."
    found = [{"rule": "r-1", "defect": "wrong_value", "quote": "in höchstens  5 s", "path": "/require/"},
             {"rule": "r-1", "defect": "wrong_value", "quote": "In höchstens 5 s"},  # the same claim again
             {"rule": "s-1", "defect": "invented_condition", "quote": "gilt nicht für Tore"}]
    kept, dropped = verification.ground(found, rs, source)
    assert [(k["rule"], k["kind"], k["path"]) for k in kept] == [("r-1", "rule", "require"), ("s-1", "scope", None)]
    assert [d["reason"] for d in dropped] == ["repeats a finding"]
    assert set(verification.DEFECTS) == set(verification.ABOUT) and all(name in verification.SYSTEM for name in verification.DEFECTS)


# ── the guards of a correction ────────────────────────────────────────────────────────────────────────────────────────
FOREIGN_FACT = changed(WINCH, require=cmp("<=", "slipanlage.tage_seit_windenpruefung", 365, "d"))  # no relation: invalid logic


def test_a_correction_that_only_names_the_requirement_is_rejected_and_one_that_states_it_replaces_the_invalid_rule():
    vague = {"facts": {"bootshaus.slipanlage_geprueft": FACTS["bootshaus.slipanlage_geprueft"]},
             "rules": [changed(WINCH, require={"fact": "bootshaus.slipanlage_geprueft"})]}
    result, fake = extract([answer(HEATED, FOREIGN_FACT), vague])
    asked = next(r for r in fake.requests if r["kind"] == "correction")
    assert "fact_of_other_entity" in asked["user"] and "relation" in asked["user"]
    outcome = part_report(result)["correction"]["outcomes"][0]
    assert outcome["outcome"] == "rejected" and ("yes/no fact" in outcome["reason"] or "boolean_for_object" in outcome["reason"])
    kept = by_id(result)["r-2-7"]
    assert kept["require"] == FOREIGN_FACT["require"] and "bootshaus.slipanlage_geprueft" not in result.to_json_dict()["facts"]  # as extracted
    assert result.report["validation"]["counts"]["invalid_logic"] >= 1 and part_report(result)["correction"]["rejected"] == 1

    stated = {"facts": {"bootshaus.slipanlage": FACTS["bootshaus.slipanlage"]}, "rules": [WINCH]}
    result, _ = extract([answer(HEATED, FOREIGN_FACT), stated])
    outcome = part_report(result)["correction"]["outcomes"][0]
    # the original had invalid logic and could not be evaluated: the valid correction replaces it, marked for the reviewer
    assert outcome["outcome"] == "applied" and outcome["repairs"] == ["fact_of_other_entity"]
    assert outcome["replaced"]["require"] == FOREIGN_FACT["require"]
    kept = by_id(result)["r-2-7"]
    assert kept["require"] == WINCH["require"] and "bootshaus.slipanlage" in result.to_json_dict()["facts"]
    assert "invalid logic (fact_of_other_entity)" in kept["review"]["ambiguities"][-1]["text"]
    assert result.report["validation"]["counts"]["invalid_logic"] == 0


@pytest.mark.parametrize("after, codes, reason", [
    (changed(HEATED, when=None), {"exception_not_in_logic"}, "drops 1 condition(s)"),
    (changed(HEATED, exceptions=None), {"condition_not_in_logic"}, "drops an exception"),
    (changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 4, "m")), {"condition_not_in_logic"}, "drops the value(s) 5"),
    (changed(HEATED, src=["doc/par-2/abs-3"], exceptions=None), {"quote_not_in_source"}, "no longer cites doc/par-2/abs-4"),
    (changed(HEATED, modality="should"), {"condition_not_in_logic"}, "changes the modality from must to should"),
    (changed(HEATED, type="derogation"), {"condition_not_in_logic"}, "changes the rule's type"),
    # the value may change when a problem says so; the requirement may still not shrink to a new yes/no fact
    (changed(HEATED, require={"fact": "bootshaus.abstand_eingehalten"}), {"wrong_value"}, "yes/no fact bootshaus.abstand_eingehalten"),
])
def test_a_correction_must_not_say_less_than_the_original_unless_a_problem_asks_for_it(after, codes, reason):
    added = {"bootshaus.abstand_eingehalten": {"label": "Abstand eingehalten", "type": "boolean"}}
    assert reason in correction.regression(HEATED, after, codes, added, {**FACTS, **added})


def test_what_a_problem_names_may_change():
    assert correction.regression(HEATED, changed(HEATED, when=None), {"condition_not_grounded"}, {}, FACTS) is None
    # a new modality must be one the quoted modal words carry: with its new quote it may change, against "muss" it may not
    permission = changed(HEATED, modality="may", reading={**HEATED.get("reading", {}), "modal": "darf"})
    assert correction.regression(HEATED, permission, {"modality_wording"}, {}, FACTS) is None
    assert "cannot carry" in correction.regression(HEATED, changed(HEATED, modality="may"), {"modality_wording"}, {}, FACTS)
    definition = {"id": "r-2-4", "type": "definition", "src": ["doc/par-2/abs-4"], "defines": "bootshaus.uferabstand", "text": "…",
                  "means": {"value": 5, "unit": "m"}}
    assert correction.regression(HEATED, definition, {"convention_as_duty"}, {}, FACTS) is None
    assert correction.regression(HEATED, changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 5.5, "m")), {"wrong_value"}, {}, FACTS) is None
    more = changed(HEATED, when={"op": "and", "args": [HEATED["when"], {"fact": "bootshaus.gewerblich"}]})
    assert correction.regression(HEATED, more, {"missing_condition"}, {}, FACTS) is None  # saying more is not a regression


def test_an_exception_for_every_case_may_give_up_what_it_repeats_once_it_has_its_case():
    limit = cmp(">=", "bootshaus.uferabstand", 5, "m")
    always = {"when": True, "effect": "replace", "require": limit, "src": "doc/par-2/abs-4", "text": "geringere Abstände sind zulässig, wenn ein Zaun steht"}
    fenced = {"bootshaus.zaun_vorhanden": {"label": "Zaun vorhanden", "type": "boolean"}}
    before = changed(HEATED, exceptions=[always])
    released = changed(before, exceptions=[{k: v for k, v in always.items() if k != "require"}
                                           | {"when": {"fact": "bootshaus.zaun_vorhanden"}, "effect": "not_applicable"}])
    codes = {"always_true", "exception_condition_missing"}
    assert correction.regression(before, released, codes, fenced, {**FACTS, **fenced}) is None
    # a value that the exception's own wording states stays required, and so does the rule's own limit
    lower = {**always, "require": cmp(">=", "bootshaus.uferabstand", 3, "m"), "text": "3 m genügen, wenn ein Zaun steht"}
    lost = correction.regression(changed(before, exceptions=[lower]), released, codes, fenced, {**FACTS, **fenced})
    assert "drops the value(s) 3" in lost
    emptied = changed(released, require={"fact": "bootshaus.zaun_vorhanden"})
    assert "drops the value(s) 5" in correction.regression(before, emptied, codes, fenced, {**FACTS, **fenced})


def test_the_model_may_leave_a_rule_as_it_is_and_the_finding_stays_for_the_reviewer():
    for reply, outcome in (({"rules": [], "unchanged": [{"rule": "r-2-1", "reason": "Der Auslöser ist die Vorlagepflicht selbst."}]}, "declined"),
                           ({"rules": [NO_TRIGGER]}, "declined"),  # returned as it was
                           ({"rules": []}, "not_returned")):
        result, _ = extract([answer(HEATED, NO_TRIGGER), reply])
        assert part_report(result)["correction"]["outcomes"][0]["outcome"] == outcome
        assert "when" not in by_id(result)["r-2-1"] and part_report(result)["correction"]["applied"] == 0
        assert any(f["code"] == "condition_not_in_logic" for f in result.report["validation"]["findings"])


def test_a_correction_cannot_change_other_rules_or_declared_names():
    patch = {"facts": {**PATCH["facts"], "bootshaus.uferabstand": {"label": "Abstand", "type": "number"}},
             "rules": [LOGBOOK, changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 1, "m"))]}
    result, _ = extract([answer(HEATED, NO_TRIGGER), patch])
    assert by_id(result)["r-2-4"]["require"] == HEATED["require"] and result.to_json_dict()["facts"]["bootshaus.uferabstand"] == FACTS["bootshaus.uferabstand"]
    assert "when" not in by_id(result)["r-2-1"]
    [suggested] = [o for o in part_report(result)["correction"]["outcomes"] if o["outcome"] == "suggested"]
    assert suggested["target"] == "r-2-1" and suggested["suggestion"]["when"] == LOGBOOK["when"]
    ignored = [o["reason"] for o in part_report(result)["correction"]["outcomes"] if o["outcome"] == "ignored"]
    assert any("bootshaus.uferabstand" in r for r in ignored) and any("r-2-4" in r for r in ignored)


def test_a_rule_the_schema_rejected_is_taken_when_its_correction_is_valid():
    not_valid = changed(WEIGHT, modality="shall_not")
    result, fake = extract([answer(HEATED, not_valid), {"rules": [WEIGHT]}])
    asked = next(r for r in fake.requests if r["kind"] == "correction")
    assert "[schema: schema]" in asked["user"] and "not valid Rule JSON 3.0" in asked["user"]
    assert by_id(result)["r-2-3"]["require"]["op"] == ">" and result.rejected == []
    still, _ = extract([answer(HEATED, not_valid), {"rules": [not_valid]}])
    assert "r-2-3" not in by_id(still) and [r["id"] for r in still.rejected] == ["r-2-3"]


def test_a_correction_that_cannot_be_read_changes_nothing():
    plain, _ = extract(answer(HEATED, NO_TRIGGER), calls=1)
    result, _ = extract([answer(HEATED, NO_TRIGGER), '{"rules": [ {"id": oops'])
    assert stable(result)["rules"] == stable(plain)["rules"]
    assert part_report(result)["correction"]["outcomes"][0]["reason"].startswith("the correction could not be read")


# ── the budget ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_never_more_than_three_requests_for_a_part():
    # an unreadable answer uses the second request for its repair; the third corrects, and no source check is sent
    result, fake = extract(['{"rules": [ {"id": oops', answer(HEATED, NO_TRIGGER), PATCH])
    assert [r["kind"] for r in fake.requests if r["target"] == PART] == ["initial", "repair", "correction"]
    assert part_report(result)["correction"]["outcomes"][0]["outcome"] == "suggested" and part_report(result)["verification"]["performed"] is False
    # a source check is sent only while a request is left for the correction it may ask for
    assert all(sum(r["target"] == part for r in fake.requests) <= 3 for part in ("doc/par-1", PART))
    with pytest.raises(ValueError):
        extract(answer(HEATED), calls=4)


# ── offline reprocessing and review decisions ─────────────────────────────────────────────────────────────────────────
def test_a_run_with_a_source_check_and_a_correction_is_computed_again_from_its_stored_answers():
    both = {"facts": {**PATCH["facts"], "bootshaus.oeffentlich_zugaenglich": FACTS["bootshaus.oeffentlich_zugaenglich"]}, "rules": [LOGBOOK, PUBLIC_ONLY]}
    result, _ = extract([answer(EVERYWHERE, NO_TRIGGER, WEIGHT), both], checks={PART: {"findings": [CLAIM]}})
    suggested = {s["target"]: s["record"] for s in result.generation["correctionSuggestions"]}
    # the word pattern alone stays a suggestion; the addition the second reading confirmed is in the rule
    assert suggested.keys() == {"r-2-1"} and suggested["r-2-1"]["when"] == LOGBOOK["when"]
    assert by_id(result)["r-2-12"]["when"] == PUBLIC_ONLY["when"]
    again = reprocess(copy.deepcopy(result.report), ORDINANCE, result.generation)
    assert stable(again) == stable(result) and again.generation["correctionSuggestions"] == result.generation["correctionSuggestions"]
    assert [r["mode"] for r in part_report(again)["rounds"]] == ["initial", "verify", "correction"]


@pytest.fixture
def job(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    monkeypatch.delenv(rx.VOCABULARY_ENV, raising=False)
    (tmp_path / LEGAL_JSON).write_text(json.dumps(ORDINANCE, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def run_job(directory, par_2, calls):
    request = rx.RuleExtractionRequest(maxModelCalls=calls)
    state = rx.RuleExtraction.queued(request)
    result = rx.run(directory, request, state, client=Fake({"doc/par-1": answer(scopes=[SCOPE]), PART: par_2}))
    assert result is not None, state
    rx.save_rules(result, directory)
    return result


def test_a_correction_keeps_the_review_decisions_of_the_rules_it_does_not_touch(job):
    run_job(job, answer(HEATED, NO_TRIGGER, WEIGHT), calls=1)
    state = rv.review_state(job.name, job)
    for rule_id in ("r-2-4", "r-2-1"):
        entry = state["rules"][rule_id]
        rv.record_review(job.name, job, rv.ReviewRequest(ruleId=rule_id, extractionId=state["extractionId"],
                         expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    result = run_job(job, [answer(HEATED, NO_TRIGGER, WEIGHT), PATCH], calls=3)
    after = rv.review_state(job.name, job)
    for rule_id in ("r-2-4", "r-2-1"):  # both decisions stand, each on the rule it was made on
        assert after["rules"][rule_id]["state"] == "accepted" and rule_id in result.generation["carriedReviews"]
        assert after["rules"][rule_id]["ruleSha256"] == state["rules"][rule_id]["ruleSha256"]
    # the semantic correction replaces nothing: no new candidate, the accepted rule stays as it was decided on
    assert not [r for r in result.rules if r["id"].startswith("r-2-1-revision-")]
    assert "when" not in next(r for r in result.rules if r["id"] == "r-2-1")
    [suggestion] = result.generation["correctionSuggestions"]
    assert suggestion["target"] == "r-2-1" and suggestion["record"]["when"] == LOGBOOK["when"]


def test_part_level_patches_leave_the_other_records_untouched():
    part = Part(PART, 0, dict(ENTITIES), dict(FACTS), [], [copy.deepcopy(HEATED), copy.deepcopy(NO_TRIGGER)])
    patch = Part(PART, 0, {}, {}, [], [copy.deepcopy(LOGBOOK)])
    requested = [{"target": "r-2-1", "kind": "rule", "path": "/when", "origin": "check", "code": "condition_not_in_logic",
                  "severity": "semantic", "message": "…", "confirmed": False}]

    def check(candidate):
        rs = {"schemaVersion": "3.0", "document": {"id": "bootshausordnung", "language": "de"}, "entities": candidate.entities,
              "facts": candidate.facts, "rules": candidate.rules}
        return validate(rs, ORDINANCE, scope=[PART]).findings, rs

    result, outcomes = correction.apply(part, patch, [], [], requested, check)
    assert outcomes[0]["outcome"] == "suggested" and outcomes[0]["suggestion"]["when"] == LOGBOOK["when"]
    assert result.rules[0] is part.rules[0] and result.rules[1] == NO_TRIGGER
    assert part.rules[1] == NO_TRIGGER  # the input is not changed
