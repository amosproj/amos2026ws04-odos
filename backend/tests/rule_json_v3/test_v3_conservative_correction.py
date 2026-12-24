"""The conservative correction policy of Rule JSON 3.0 (`odos.llm.extraction.correction`) and the false positives the final
replay of 2026-12-04 left open, on invented records of the fictional boat-house ordinance of `test_v3_fidelity`.

A technical repair is applied: what the record states is the same (subject, actor, scope, modality, conditions,
exceptions, thresholds, relations and the requirement), only how it is written or quoted changes. So is an addition that
a confirmed problem asked for, marked for the reviewer. A correction that restates a sound record otherwise is kept as a
suggestion and the original stays with its findings. A correction that only rewrites the documentation of a semantic
finding hides it and is rejected; a correction that is not valid Rule JSON 3.0 is rejected with its reasons. (Records
that could not be evaluated, or that a check shows to be wrong: `test_v3_second_call`.)"""

from __future__ import annotations

import copy
import json

import pytest
from fastapi import HTTPException

from odos import rule_extraction_jobs as rx
from odos import rule_reviews as rv
from odos.llm.extraction import correction
from odos.rule_json.validate import validate
from odos.llm.extraction.vocabulary import Part

from odos.artifact_names import LEGAL_JSON

from .test_v3_correction import LOGBOOK, NO_TRIGGER, PART, PATCH, answer, extract, part_report
from .test_v3_extraction import Fake
from .test_v3_review import Storage
from .test_v3_fidelity import ENTITIES, FACTS, HEATED, KAYAKS, ORDINANCE, SCOPE, WEIGHT, changed, cmp, codes, node, rule, rules


# ── what a correction changes ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("after", [
    changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 500, "cm")),  # the same threshold in another unit
    changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 5.0, "m")),
    changed(HEATED, reading={"modal": "muss"}, text="Der Abstand muss mindestens 5 m betragen."),
])
def test_a_repair_of_how_a_rule_is_written_is_technical(after):
    assert correction.changed(HEATED, after) == [] and correction.technical(HEATED, after)


@pytest.mark.parametrize("after, what", [
    (changed(HEATED, when={"op": "and", "args": [HEATED["when"], {"fact": "bootshaus.gewerblich"}]}), ["conditions"]),  # additive
    (changed(HEATED, when=None), ["conditions"]),
    (changed(HEATED, exceptions=[*HEATED["exceptions"], {"when": {"fact": "bootshaus.ist_schwimmsteg"}, "effect": "not_applicable"}]),
     ["exceptions"]),
    (changed(HEATED, require=cmp(">=", "bootshaus.uferabstand", 4, "m")), ["requirement"]),
    (changed(HEATED, modality="should"), ["modality"]),
    (changed(HEATED, subject="slipanlage"), ["subject"]),
    (changed(HEATED, actor="Betreiber"), ["actor"]),
])
def test_a_change_of_what_a_rule_states_is_never_technical(after, what):
    assert correction.changed(HEATED, after) == what and not correction.technical(HEATED, after)


def test_a_new_primary_source_is_no_technical_repair_and_a_dropped_unknown_one_is():
    cited = changed(HEATED, src=["doc/par-2/abs-4", "doc/par-2/abs-10"])
    assert correction.changed(HEATED, cited) == [] and not correction.technical(HEATED, cited)
    unknown = changed(HEATED, src=["doc/par-2/abs-4", "doc/par-9/abs-1"])
    assert correction.technical(unknown, HEATED, {"unknown_element"}) and not correction.technical(unknown, HEATED, {"condition_not_in_logic"})


# ── applying a correction ─────────────────────────────────────────────────────────────────────────────────────────────
def apply(original, corrected, code, **problem):
    part = Part(PART, 0, dict(ENTITIES), dict(FACTS), [],
                [copy.deepcopy(original)])
    patch = Part(PART, 0, {}, {}, [], [copy.deepcopy(corrected)])
    requested = [{"target": original["id"], "kind": "rule", "path": "/reading", "origin": "check", "code": code, "severity": "semantic",
                  "message": "…", **problem}]

    def check(candidate):
        rs = {"schemaVersion": "3.0", "document": {"id": "bootshausordnung", "language": "de"}, "entities": candidate.entities,
              "facts": candidate.facts, "rules": candidate.rules}
        return validate(rs, ORDINANCE, scope=[PART]).findings, rs

    return correction.apply(part, patch, [], [], requested, check)


def test_a_technical_repair_is_applied_and_says_so():
    misquoted = changed(HEATED, reading={**HEATED["reading"], "modal": "müssen"})  # not the wording of the source
    result, [outcome] = apply(misquoted, HEATED, "quote_not_in_source")
    assert outcome["outcome"] == "applied" and result.rules[0]["reading"]["modal"] == "muss"
    assert any(n.startswith("Technical repair by the correction") for n in result.rules[0]["review"]["notes"])


def test_a_correction_that_only_rewrites_the_documentation_of_a_semantic_finding_is_rejected():
    duty = changed(KAYAKS, modality="must")  # "ist zulässig" read as a duty
    requoted = changed(duty, reading={**KAYAKS["reading"], "modal": "Das Abstellen von Kajaks im Vorraum"})  # no modal word left
    result, [outcome] = apply(duty, requoted, "modality_wording")
    assert outcome["outcome"] == "rejected" and "documented" in outcome["reason"] and "modality_wording" in outcome["reason"]
    assert result.rules[0] == duty
    quiet = changed(NO_TRIGGER, reading={"modal": "legt … vor"})  # drops the quoted condition instead of stating it
    result, [outcome] = apply(NO_TRIGGER, quiet, "condition_not_in_logic")
    assert outcome["outcome"] == "rejected" and result.rules[0] == NO_TRIGGER


def test_an_additive_correction_of_an_unconfirmed_word_pattern_is_a_suggestion_with_its_declarations():
    result, [outcome] = apply(NO_TRIGGER, LOGBOOK, "condition_not_in_logic", confirmed=False)
    assert outcome["outcome"] == "suggested" and outcome["changes"] == ["conditions"] and result.rules[0] == NO_TRIGGER
    assert outcome["suggestion"]["when"] == LOGBOOK["when"] and outcome["suggestion"]["id"] == NO_TRIGGER["id"]


def test_an_additive_correction_of_a_confirmed_problem_is_applied_and_marked_for_the_reviewer():
    # the correction keeps everything the first version states and adds the condition a confirmed problem named
    result, [outcome] = apply(NO_TRIGGER, LOGBOOK, "condition_not_in_logic", confirmed=True)
    assert outcome["outcome"] == "applied" and outcome["changes"] == ["conditions"] and outcome["completes"] == ["condition_not_in_logic"]
    assert outcome["replaced"] == NO_TRIGGER and result.rules[0]["when"] == LOGBOOK["when"]
    assert "Completed by a second request" in result.rules[0]["review"]["ambiguities"][-1]["text"]


def test_adds_only_tells_an_addition_from_a_reinterpretation():
    extra = {"op": "and", "args": [HEATED["require"], {"fact": "bootshaus.nachts_beleuchtet"}]}
    assert correction.adds_only(HEATED, changed(HEATED, require=extra))  # one more part of the requirement
    assert correction.adds_only(NO_TRIGGER, LOGBOOK)  # a condition where there was none
    assert not correction.adds_only(LOGBOOK, NO_TRIGGER)  # a condition dropped
    assert not correction.adds_only(HEATED, changed(HEATED, modality="should"))
    assert not correction.adds_only(HEATED, changed(HEATED, require={"fact": "bootshaus.nachts_beleuchtet"}))  # another requirement
    assert not correction.adds_only(HEATED, HEATED)  # nothing added


def test_a_scope_correction_that_is_not_valid_3_0_is_reported_as_rejected_with_its_reasons():
    half = {**copy.deepcopy(SCOPE), "unless": SCOPE["unless"][:1]}
    invalid = {**copy.deepcopy(SCOPE), "review": {"status": "draft"}}
    result, _ = extract(answer(HEATED, WEIGHT), par_1=[answer(scopes=[half]), {"rules": [], "scopes": [invalid]}])
    [outcome] = part_report(result, "doc/par-1")["correction"]["outcomes"]
    assert (outcome["target"], outcome["kind"], outcome["outcome"]) == ("s-1", "scope", "rejected")
    assert "the corrected scope is not valid Rule JSON 3.0" in outcome["reason"] and "review" in outcome["reason"]
    assert result.to_json_dict()["scopes"][0]["unless"] == half["unless"]  # the scope as extracted, with its finding
    valid, _ = extract(answer(HEATED, WEIGHT), par_1=[answer(scopes=[half]), answer(scopes=[SCOPE])])
    [outcome] = part_report(valid, "doc/par-1")["correction"]["outcomes"]
    assert outcome["outcome"] == "suggested" and outcome["suggestion"]["unless"] == SCOPE["unless"]


# ── false positives of the checks, and the true positive next to each ─────────────────────────────────────────────────
TEXTS = {
    "abs-1": "Ruderboote dürfen keine Risse im Rumpf aufweisen.",
    "abs-2": "Dies gilt insbesondere für Bootshäuser mit Stromanschluss. Bootshäuser müssen nachts beleuchtet sein.",
    "abs-3": "Die Zahl der Rettungsringe richtet sich je nach Größe des Bootshauses, der Zahl der Liegeplätze und der Lage.",
    "abs-4": "Bootshäuser müssen in der Nähe der Slipanlage einen Feuerlöscher haben.",
    "abs-5": "Bei jeder Witterung muss das Bootshaus nachts beleuchtet sein.",
    "abs-6": "Bis zum 31. Dezember 2027 genügt ein Abstand zum Ufer von 3 m.",
    "abs-7": "Die Ordnung vom 30. November 1989 bleibt unberührt; der Abstand zum Ufer muss 5 m betragen.",
    "abs-8": "Jedes Bootshaus muss eine Beleuchtung der Slipanlage haben.",
}
LEGAL = copy.deepcopy(ORDINANCE)
LEGAL["structure"].append(node("doc/par-3", "section", number="3", title="Weiteres",
                               children=[node(f"doc/par-3/{k}", "subsection", t) for k, t in TEXTS.items()]))
MORE = {**FACTS, "ruderboot.risse_im_rumpf": {"label": "Risse im Rumpf", "type": "boolean"},
        "bootshaus.feuerloescher_nahe_slipanlage": {"label": "Feuerlöscher in der Nähe der Slipanlage", "type": "boolean"},
        "bootshaus.slipanlagenbeleuchtung": {"label": "Slipanlagenbeleuchtung vorhanden", "type": "boolean"},
        "bootshaus.rettungsringe": {"label": "Zahl der Rettungsringe", "type": "quantity", "unit": "1"},
        "bootshaus.datum": {"label": "Datum", "type": "date"}}


def found(record):
    return codes(rules(record, legal=LEGAL, facts=MORE), LEGAL).get(record["id"], set())


@pytest.mark.parametrize("record, code", [
    # "dürfen keine … aufweisen" quoted as "dürfen … aufweisen": the negation the quote leaves out is read
    (rule("r-3-1", "ruderboot", "doc/par-3/abs-1", modality="must_not", reading={"modal": "dürfen … aufweisen"},
          forbid={"fact": "ruderboot.risse_im_rumpf"}), "modality_wording"),
    # an emphasis ("Dies gilt insbesondere für …") names an example, no condition
    (rule("r-3-2", "bootshaus", "doc/par-3/abs-2", reading={"modal": "müssen", "conditions": ["Dies gilt insbesondere für Bootshäuser mit Stromanschluss"]},
          require={"fact": "bootshaus.nachts_beleuchtet"}), "condition_not_in_logic"),
    # an item of a list that "je nach" opens says by what the requirement is measured
    (rule("r-3-3", "bootshaus", "doc/par-3/abs-3", reading={"modal": "richtet sich", "conditions": ["der Zahl der Liegeplätze"]},
          require={"op": ">=", "args": [{"fact": "bootshaus.rettungsringe"}, {"value": 1, "unit": "1"}]}), "condition_not_in_logic"),
    # a fact that places its owner near another object is no summary of that object
    (rule("r-3-4", "bootshaus", "doc/par-3/abs-4", reading={"modal": "müssen"}, require={"fact": "bootshaus.feuerloescher_nahe_slipanlage"}),
     "boolean_for_object"),
    # a compound (Slipanlagenbeleuchtung) does not name the object Slipanlage
    (rule("r-3-8", "bootshaus", "doc/par-3/abs-8", reading={"modal": "muss … haben"}, require={"fact": "bootshaus.slipanlagenbeleuchtung"}),
     "boolean_for_object"),
    # "bei jeder Witterung" quantifies no declared kind of object
    (rule("r-3-5", "bootshaus", "doc/par-3/abs-5", text=TEXTS["abs-5"], reading={"modal": "muss"}, require={"fact": "bootshaus.nachts_beleuchtet"}),
     "quantifier_not_expressed"),
    # a date that dates a cited document limits nothing
    (rule("r-3-7", "bootshaus", "doc/par-3/abs-7", reading={"modal": "muss"}, require=cmp(">=", "bootshaus.uferabstand", 5, "m")),
     "temporal_condition_missing"),
    # a time limit the logic holds as a date
    (rule("r-3-6", "bootshaus", "doc/par-3/abs-6", modality="may", reading={"modal": "genügt"},
          when={"op": "<=", "args": [{"fact": "bootshaus.datum"}, {"date": "2027-12-31"}]}, require=cmp(">=", "bootshaus.uferabstand", 3, "m")),
     "temporal_condition_missing"),
])
def test_wording_that_is_held_is_not_reported(record, code):
    assert code not in found(record)


def test_the_defects_next_to_them_stay_visible():
    wrong_modality = rule("r-3-1", "ruderboot", "doc/par-3/abs-1", reading={"modal": "dürfen … aufweisen"}, require={"fact": "ruderboot.risse_im_rumpf"})
    assert "modality_wording" in found(wrong_modality)  # "dürfen keine" read as a duty
    no_date = rule("r-3-6", "bootshaus", "doc/par-3/abs-6", modality="may", reading={"modal": "genügt"},
                   require=cmp(">=", "bootshaus.uferabstand", 3, "m"))
    assert "temporal_condition_missing" in found(no_date)  # it would apply after 2027 too


# ── the review: suggestions, uncertain scopes, the export ─────────────────────────────────────────────────────────────
HALF = {**copy.deepcopy(SCOPE), "unless": SCOPE["unless"][:1]}  # one of the two exclusions of § 1 (2) is missing


@pytest.fixture
def job(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    monkeypatch.delenv(rx.VOCABULARY_ENV, raising=False)
    (tmp_path / LEGAL_JSON).write_text(json.dumps(ORDINANCE, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def run(directory, par_1, par_2, calls=3):
    request = rx.RuleExtractionRequest(maxModelCalls=calls)
    state = rx.RuleExtraction.queued(request)
    result = rx.run(directory, request, state, client=Fake({"doc/par-1": par_1, PART: par_2}))
    assert result is not None, state
    rx.save_rules(result, directory)
    return rv.review_state(directory.name, directory)


def act(directory, key, action, reason=None, edited=None):
    state = rv.review_state(directory.name, directory)
    entry = state["scopes"].get(key) or state["rules"][key]
    return rv.record_review(directory.name, directory, rv.ReviewRequest(
        ruleId=key, extractionId=state["extractionId"], expectedRuleSha256=entry["ruleSha256"],
        expectedLastEventId=entry.get("lastEventId") or 0, action=action, reviewer="T", reason=reason, editedRule=edited))


def test_a_suggestion_is_shown_with_its_rule_and_the_reviewer_can_take_it_over(job):
    state = run(job, answer(scopes=[SCOPE]), [answer(HEATED, NO_TRIGGER), PATCH])
    entry = state["rules"]["r-2-1"]
    assert entry["suggestion"]["changes"] == ["conditions"] and entry["suggestion"]["record"]["when"] == LOGBOOK["when"]
    assert entry["suggestion"]["problems"] == ["condition_not_in_logic"] and "kept as a suggestion" in entry["suggestion"]["reason"]
    assert any(f["code"] == "condition_not_in_logic" for f in entry["findings"]) and state["rules"]["r-2-4"]["suggestion"] is None
    # the reviewer edits the rule with the suggested logic: the fact only the suggestion declares is declared with it
    original = next(r for r in rv.load_ruleset(job)[1]["rules"] if r["id"] == "r-2-1")
    taken = {**copy.deepcopy(original), "when": entry["suggestion"]["record"]["when"]}
    edited = act(job, "r-2-1", "accept", edited=taken)
    assert edited["state"] == "accepted" and edited["validity"]["valid"]
    data = rv.load_ruleset(job)[1]
    assert "wartungsbuch.von_hafenbehoerde_verlangt" not in data["facts"]  # the stored extraction is not changed
    effective = rv.review3.effective_ruleset(data, {"r-2-1": taken})
    assert effective["facts"]["wartungsbuch.von_hafenbehoerde_verlangt"] == entry["suggestion"]["declarations"]["facts"]["wartungsbuch.von_hafenbehoerde_verlangt"]
    assert rv.review3.effective_ruleset(data, {})["facts"] == data["facts"]  # nothing is declared without an edit that reads it


def test_what_a_later_extraction_read_instead_is_shown_with_the_decided_rule_and_an_edit_can_take_it_over(job):
    """The second extraction leaves the condition out: the accepted rule stays in force, and both are there to compare.
    (A part is read again while one of its rules is undecided, here the weight.)"""
    run(job, answer(scopes=[SCOPE]), answer(HEATED, LOGBOOK, WEIGHT), calls=1)
    assert {act(job, key, "accept", reason="geprüft")["state"] for key in ("scope:s-1", "r-2-1", "r-2-4")} == {"accepted"}
    state = run(job, answer(scopes=[SCOPE]), answer(HEATED, NO_TRIGGER, WEIGHT), calls=1)
    entry, original = state["rules"]["r-2-1"], next(r for r in rv.load_ruleset(job)[1]["rules"] if r["id"] == "r-2-1")
    assert entry["state"] == "accepted" and original["when"] == LOGBOOK["when"]
    [other] = entry["otherReadings"]
    assert other["changes"] == ["conditions"] and "when" not in other["record"] and other["record"]["id"] == "r-2-1"
    assert state["rules"]["r-2-4"]["otherReadings"] == [] and state["scopes"]["scope:s-1"]["otherReadings"] == []
    exported = {r["id"]: r for r in rv.approved_export(job.name, job)["rules"]}
    assert {*exported} == {"r-2-1", "r-2-4"} and exported["r-2-1"]["when"] == LOGBOOK["when"]  # a reading put aside is never in force
    taken = act(job, "r-2-1", "accept", edited={k: v for k, v in original.items() if k != "when"})
    assert taken["state"] == "accepted" and taken["validity"]["valid"]
    again = run(job, answer(scopes=[SCOPE]), answer(HEATED, LOGBOOK, WEIGHT), calls=1)["rules"]["r-2-1"]
    assert again["state"] == "accepted" and again["effectiveRule"].get("when") is None  # the edit stays, whatever a run reads


def test_a_scope_with_an_open_finding_is_accepted_only_with_a_reason_and_the_export_names_it(job):
    state = run(job, [answer(scopes=[HALF]), {"rules": [], "unchanged": [{"scope": "s-1", "reason": "—"}]}], answer(HEATED))
    scope = state["scopes"]["scope:s-1"]
    assert "condition_not_in_logic" in {f["code"] for f in scope["findings"]} and scope["validity"]["valid"]
    act(job, "r-2-4", "accept")
    with pytest.raises(HTTPException, match="open finding"):
        act(job, "scope:s-1", "accept")
    assert act(job, "scope:s-1", "accept", reason="Kurze Bootshäuser ohne Strom gibt es hier nicht")["state"] == "accepted"
    out = rv.approved_export(job.name, job)
    assert "condition_not_in_logic" in out["_generation"]["review"]["scopes"]["s-1"]["openFindings"]
    assert out["_generation"]["review"]["scopes"]["s-1"]["reason"].startswith("Kurze")


def test_the_export_carries_the_relation_through_which_a_rule_reads_another_objects_fact():
    from odos.rule_json import review as review3
    direct = rule("r-2-7", "bootshaus", "doc/par-2/abs-7", reading={"modal": "muss"},
                  require=cmp("<=", "slipanlage.tage_seit_windenpruefung", 365, "d"))  # valid: bootshaus.slipanlage reaches it
    rs = rules(direct, scopes=[SCOPE])
    assert not [f for f in validate(rs, ORDINANCE).findings if f["category"] == "invalid_logic"]
    accepted = {"r-2-7": {**copy.deepcopy(rs["rules"][0]), "review": {"status": "approved", "origin": "llm"}}}
    built = review3.export(rs, accepted, set(), legal=ORDINANCE)
    assert "bootshaus.slipanlage" in built["ruleset"]["facts"] and "slipanlage" in built["ruleset"]["entities"]
    assert not [f for f in validate(built["ruleset"], ORDINANCE).findings if f["category"] == "invalid_logic"]
