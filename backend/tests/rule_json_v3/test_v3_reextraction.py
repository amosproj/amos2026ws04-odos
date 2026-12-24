"""Extracting the same text again (`odos.llm.extraction.incremental`): what stays, what is replaced, what is added.

Two runs of a model never word a rule alike, so a second extraction used to add a near-duplicate of almost every rule
under a revision ID, with conflicting declarations. Decided rules must stay exactly as they were decided, drafts must not
pile up, and a requirement of its own must never be taken for another version of its neighbour. The climbing hall is
invented."""

from __future__ import annotations

import copy

import pytest

from odos.llm.extraction.incremental import NOT_FOUND, merge_previous
from odos.llm.extraction.results import ExtractionResult
from odos.llm.extraction.vocabulary import Part, Vocabulary, merge
from odos.rule_json.model import walk
from odos.rule_json.review import dependency_sha256, scope_dependency_sha256, scope_key, sha256
from odos.rule_json.validate import validate

from .records import ENTITIES, document, f, op, q, quantity, yes_no

TEXTS = ["Seile müssen mindestens 8 mm dick und unbeschädigt sein.",
         "Matten müssen mindestens 30 cm hoch sein.",
         "Die Halle darf nicht bei Sturm geöffnet sein.",
         "Die Absätze 1 und 2 gelten nicht für Vorführungen. Absatz 3 gilt nur für Hallen im Freien."]
LEGAL = document(*TEXTS)
FACTS = {**quantity("seil.dicke", "Dicke", "mm"), **yes_no(("seil.unbeschaedigt", "unbeschädigt"), ("halle.geoeffnet", "geöffnet"), ("halle.sturm", "Sturm"),
                                                           ("halle.im_freien", "im Freien"), ("halle.vorfuehrung", "Vorführung")),
         **quantity("matte.hoehe", "Höhe", "cm")}


def rule(rule_id, n, **parts):
    return {"id": rule_id, "type": "requirement", "modality": "must", "src": [f"doc/par-1/abs-{n}"], "text": TEXTS[n - 1],
            "review": {"status": "draft", "origin": "llm"}, **parts}


THICK = rule("r-1-1", 1, subject="seil", require=op(">=", f("seil.dicke"), q(8, "mm")))
SOUND = rule("r-1-2", 1, subject="seil", require=f("seil.unbeschaedigt"))
MATS = rule("r-2", 2, subject="matte", require=op(">=", f("matte.hoehe"), q(30, "cm")))
STORM = rule("r-3", 3, subject="halle", modality="must_not", when=f("halle.sturm"), require=f("halle.geoeffnet"))


def ruleset(*rules, facts=None, scopes=(), covered=("doc/par-1",)):
    return {"schemaVersion": "3.0", "document": {"id": LEGAL["id"], "title": LEGAL["title"], "language": "de"}, "entities": copy.deepcopy(ENTITIES),
            "facts": copy.deepcopy(facts or FACTS), **({"scopes": copy.deepcopy(list(scopes))} if scopes else {}), "rules": copy.deepcopy(list(rules)),
            "_generation": {"runId": "f" * 32, "coverage": {"scope": list(covered)}, "counts": {}}}


def again(previous, *rules, facts=None, scopes=(), decisions=None, scope_decisions=None, covered=("doc/par-1",), **generated):
    """The rule set after a second run that found `rules` (`generated`: what else the run recorded in `_generation`)."""
    found = ruleset(*rules, facts=facts, scopes=scopes, covered=covered or ())
    found["_generation"] |= {"runId": "a1b2c3d4" * 4, **generated}
    found["_generation"]["coverage"] = {"scope": list(covered) if covered else None, **generated.get("coverage", {})}
    generation, header = found.pop("_generation"), {k: v for k, v in found.items() if k != "rules"}
    result = ExtractionResult(rules=found["rules"], generation=generation, report={}, header=header)
    return merge_previous(result, previous, {"extractionId": "first", "rules": decisions or {}, "scopes": scope_decisions or {}}, LEGAL)


def decided(record, state="accepted", **entry):
    return {"state": state, "edited": False, "ruleSha256": sha256(record), "effectiveRule": None, **entry}


def ids(result):
    return [r["id"] for r in result.rules]


def by_id(result):
    return {r["id"]: r for r in result.rules}


# ── the same statement ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("repeated", [
    {**THICK, "id": "r-1a", "text": "Die Seile haben eine Dicke von wenigstens 8 mm.", "reading": {"modal": "müssen … sein"}},
    {**STORM, "id": "r-3a", "modality": "must", "require": op("not", f("halle.geoeffnet"))},  # "must not X" is "must not-X"
    {**THICK, "id": "r-1b", "modality": "must_not", "require": op("<", f("seil.dicke"), q(8, "mm"))},
    {**THICK, "id": "r-1c", "require": op("<=", q(0.8, "cm"), f("seil.dicke"))},  # turned round, in another unit
    {**THICK, "id": "r-1d", "require": op(">=", f("seil.dicke"), q(8.0, "mm"))},
])
def test_a_rule_that_says_the_same_is_not_added(repeated):
    result = again(ruleset(THICK, STORM), repeated)
    assert ids(result) == ["r-1-1", "r-3"]
    [same] = result.generation["incremental"]["alreadyStated"]
    assert same["candidate"] == repeated["id"] and by_id(result)[same["id"]]["text"] == {"r-1-1": THICK, "r-3": STORM}[same["id"]]["text"]


def test_the_order_of_conditions_makes_no_new_rule():
    both = rule("r-3", 3, subject="halle", modality="must_not", when=op("and", f("halle.sturm"), f("halle.im_freien")), require=f("halle.geoeffnet"))
    turned = {**both, "id": "r-3b", "when": op("and", f("halle.im_freien"), f("halle.sturm"))}
    assert ids(again(ruleset(both), turned)) == ["r-3"]


def test_repeating_an_extraction_does_not_grow_the_rule_set():
    current = ruleset(THICK, SOUND, MATS)
    for thickness in (9, 8, 9):  # the runs differ in one value, back and forth
        other = {**THICK, "id": "r-1-x", "require": op(">=", f("seil.dicke"), q(thickness, "mm"))}
        result = again(current, other, {**SOUND, "id": "r-1-y"}, MATS)
        assert sorted(ids(result)) == ["r-1-1", "r-1-2", "r-2"]
        current = {**result.header, "rules": result.rules, "_generation": result.generation}
    assert not result.generation["incremental"]["vocabularyConflicts"]


WRONG = {**THICK, "require": op(">=", f("seil.dicke"), q(80, "mm"))}  # not the number of the text


# ── another version ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_draft_nobody_decided_on_is_replaced_under_its_id_and_references_follow():
    corrected = {**THICK, "id": "r-1-9"}
    dependent = {**MATS, "references": [{"citation": "Absatz 1", "rule": "r-1-9", "relationship": "related"}]}
    result = again(ruleset(WRONG), corrected, dependent)
    assert by_id(result)["r-1-1"]["require"] == THICK["require"] and "r-1-9" not in ids(result)
    assert by_id(result)["r-2"]["references"][0]["rule"] == "r-1-1"
    assert result.generation["incremental"]["draftsReplaced"] == [{"id": "r-1-1", "by": "r-1-9"}]


HIGH = {**MATS, "require": f("matte.hoch_genug")}  # the same sentence, read as a yes/no fact
HIGH_FACTS = {**FACTS, **yes_no(("matte.hoch_genug", "mindestens 30 cm hoch"), ("matte.weich", "weich"))}


def questions(record):
    """The open points of a rule."""
    return [a["text"] for a in record["review"].get("ambiguities", [])]


def test_a_fact_that_only_names_the_limit_is_the_same_statement_and_the_limit_says_more():
    """The other names a run chooses are no new requirement. A limit that can be checked is more than its name."""
    for decisions in ({}, {"r-2": decided(MATS)}):
        result = again(ruleset(MATS), HIGH, facts=HIGH_FACTS, decisions=decisions)
        assert result.rules == [MATS] and [x["id"] for x in result.generation["incremental"]["alreadyStated"]] == ["r-2"]
    result = again(ruleset(HIGH, facts=HIGH_FACTS), {**MATS, "id": "r-2b"})
    assert result.rules == [MATS] and [x["record"]["require"] for x in result.generation["otherReadings"]] == [HIGH["require"]]
    result = again(ruleset(HIGH, facts=HIGH_FACTS), MATS, decisions={"r-2": decided(HIGH)})
    assert result.rules[0] == HIGH and result.rules[1]["require"] == MATS["require"]
    assert [q.startswith("r-2 states this passage too and demands less") for q in questions(result.rules[1])] == [True]


def test_the_same_words_are_no_evidence_of_one_statement():
    """Both runs copy the sentence as their text: one states its limit, the other something the sentence has no word for."""
    soft = {**MATS, "id": "r-2b", "require": f("matte.weich")}
    for first, second in ((MATS, soft), (soft, MATS)):
        result = again(ruleset(first, facts=HIGH_FACTS), second, facts=HIGH_FACTS)
        assert ids(result) == [first["id"], second["id"]] and result.generation["incremental"]["draftsReplaced"] == []
        assert first["id"] in questions(result.rules[1])[0] and result.generation["incremental"]["draftsNotFoundAgain"] == [first["id"]]


LOG = rule("r-1-1", 1, subject="halle", require={"action": "Prüfbuch führen", "id": "pruefbuch"})
REPORT = rule("r-1-2", 1, subject="halle", require={"action": "Unfälle der Behörde melden", "id": "melden"})
THIN = rule("r-1-3", 1, subject="seil", require=op("<=", f("seil.dicke"), q(12, "mm")))
SHOW = {"id": "g-1", "type": "derogation", "src": ["doc/par-1/abs-4"], "subject": "seil", "target": {"rule": "r-1-1"}, "effect": "not_applicable",
        "when": f("halle.vorfuehrung"), "text": TEXTS[3], "review": {"status": "draft", "origin": "llm"}}
MATS_SHOW = {**SHOW, "id": "g-2", "subject": "matte", "target": {"rule": "r-2"}}


@pytest.mark.parametrize("first, second", [
    (THICK, SOUND), (LOG, REPORT), (LOG, THICK),  # another fact, another act, a fact and an act
    (THICK, THIN),  # the two limits of one thickness
    (SHOW, MATS_SHOW),  # one sentence takes two requirements out
])
@pytest.mark.parametrize("accepted", [True, False])
def test_requirements_of_one_sentence_are_not_versions_of_each_other(first, second, accepted):
    """Each run found one of them, under the number the other run gave the other one: neither may be lost."""
    result = again(ruleset(THICK, MATS, first) if first is SHOW else ruleset(first), {**second, "id": first["id"]},
                   *([THICK, MATS] if first is SHOW else []), decisions={first["id"]: decided(first)} if accepted else {})
    states = [(r.get("target"), r.get("require")) for r in result.rules]
    assert (first.get("target"), first.get("require")) in states and (second.get("target"), second.get("require")) in states
    changes = result.generation["incremental"]
    assert changes["draftsReplaced"] == changes["otherReadings"] == []


OUTDOORS = {**THICK, "when": f("halle.im_freien")}
SHOWS = rule("r-4", 4, subject="seil", modality="may", when=f("halle.vorfuehrung"), require=op("not", f("seil.unbeschaedigt")))


@pytest.mark.parametrize("before, new, entry, said", [
    (THICK, SOUND, {}, "r-1-1 states something else of this passage"),  # two requirements, each run found one of them
    (THICK, SOUND, decided(THICK), "r-1-1 states something else of this passage"),
    (OUTDOORS, THICK, decided(OUTDOORS, "rejected", rejection="extraction_error"), "r-1-1 states this passage in another way and was rejected"),
    (SHOW, SHOWS, {}, "g-1 states this passage in another way"),  # a permission instead of a derogation, in the same words
])
def test_a_new_rule_names_the_earlier_one_of_its_passage_that_the_run_did_not_state_again(before, new, entry, said):
    """Most of them are one requirement in another version: without a word about it, a person accepts both."""
    result = again(ruleset(before), {**new, "id": "r-9"}, decisions={before["id"]: entry} if entry else {})
    assert ids(result) == [before["id"], "r-9"] and [q.startswith(said) for q in questions(result.rules[1])] == [True]
    assert result.generation["incremental"]["besideOthers"] == [{"id": "r-9", "other": before["id"]}]


def test_what_a_run_states_beside_the_earlier_rule_needs_no_question():
    result = again(ruleset(THICK), THICK, SOUND)
    assert ids(result) == ["r-1-1", "r-1-2"] and not questions(result.rules[1]) and not result.generation["incremental"]["besideOthers"]


@pytest.mark.parametrize("accepted", [True, False])
def test_a_second_limit_beside_a_repeated_or_reworded_first_one_is_added(accepted):
    decisions = {"r-1-1": decided(THICK)} if accepted else {}
    for lower in (THICK, {**THICK, "require": op(">", f("seil.dicke"), q(8, "mm"))}):  # word for word, and read a little differently
        result = again(ruleset(THICK), {**lower, "id": "r-1-1"}, THIN, decisions=decisions)
        assert THIN["require"] in [r["require"] for r in result.rules] and len(result.rules) == 2
    # the second run misses the upper limit: the draft that states it stays
    result = again(ruleset(THICK, THIN), {**THICK, "require": op(">", f("seil.dicke"), q(8, "mm"))}, decisions=decisions)
    assert by_id(result)["r-1-3"]["require"] == THIN["require"] and result.generation["incremental"]["draftsNotFoundAgain"] == ["r-1-3"]


def test_items_of_a_list_are_statements_of_their_own_although_both_cite_its_introduction():
    first = {**SOUND, "src": ["doc/par-1/abs-1", "doc/par-1/abs-1/a"]}
    second = {**SOUND, "when": f("halle.sturm"), "src": ["doc/par-1/abs-1", "doc/par-1/abs-1/b"]}
    assert len(again(ruleset(first), second).rules) == 2


BOTH = {**THICK, "require": op("and", THICK["require"], f("seil.unbeschaedigt"))}


@pytest.mark.parametrize("first, second", [([BOTH], [THICK]), ([BOTH], [THICK, SOUND]), ([THICK, SOUND], [{**BOTH, "id": "r-1-9"}])])
def test_requirements_that_another_run_divides_otherwise_stay_as_they_are(first, second):
    """One rule with two criteria, or two rules with one each: together they say the same, and one criterion alone says no more."""
    result = again(ruleset(*first), *second)
    assert result.rules == first and len(result.generation["incremental"]["alreadyStated"]) == len(second)
    assert result.generation["incremental"]["draftsReplaced"] == result.generation["incremental"]["draftsNotFoundAgain"] == []


def test_a_draft_gives_way_only_to_a_version_that_demands_all_it_demands_as_widely():
    result = again(ruleset(THICK), {**BOTH, "id": "r-1-9"})
    assert result.rules == [BOTH] and result.generation["incremental"]["draftsReplaced"] == [{"id": "r-1-1", "by": "r-1-9"}]
    assert [(x["target"], x["record"]["require"], x["changes"]) for x in result.generation["otherReadings"]] == [("r-1-1", THICK["require"], ["requirement"])]
    # the demand of the draft would be gone where the condition does not hold, or where the rule is no obligation
    storm = {**BOTH, "id": "r-1-9", "when": f("halle.sturm"), "text": f"Bei Sturm: {TEXTS[0]}"}
    for other in (storm, {**BOTH, "id": "r-1-9", "modality": "should"}):
        result = again(ruleset(THICK), other)
        assert result.rules[0]["require"] == THICK["require"] and ids(result) == ["r-1-1", "r-1-9"] and questions(result.rules[1])


def test_a_draft_that_also_reads_a_fact_nobody_declared_gives_way_to_the_version_without_it():
    broken = {**MATS, "require": op("and", MATS["require"], f("matte.nicht_deklariert"))}
    result = again(ruleset(broken), {**MATS, "id": "r-2-x"})
    assert ids(result) == ["r-2"] and by_id(result)["r-2"]["require"] == MATS["require"]


def test_a_definition_without_a_meaning_adds_nothing_to_one_that_states_it():
    term = {"id": "d-1", "type": "definition", "src": ["doc/par-1/abs-4"], "defines": "halle", "text": TEXTS[3], "review": {"status": "draft", "origin": "llm"}}
    result = again(ruleset({**term, "means": f("halle.im_freien")}), term)
    assert [r.get("means") for r in result.rules] == [f("halle.im_freien")] and result.generation["incremental"]["alreadyStated"]


@pytest.mark.parametrize("cited, same", [("s1", True), ("s2", False)])
def test_a_rule_that_cites_the_paragraph_and_one_that_cites_its_sentence_are_compared(cited, same):
    first = {**THICK, "src": [{"element": "doc/par-1/abs-1", "sentence": "s1"}]}
    second = {**THICK, "id": "r-9", "src": [{"element": "doc/par-1/abs-1", "sentence": cited}]}
    for old in (first, THICK):
        result = again(ruleset(old), second, decisions={"r-1-1": decided(old)})
        assert len(result.rules) == (1 if same or old is THICK else 2)


def test_rules_are_compared_by_what_they_refer_to_not_by_its_number():
    """The second run finds one rule more in paragraph 1, so its numbers have moved: a derogation names another rule under
    the same number, and the same rule under another one."""
    mark = rule("r-1-1", 1, subject="seil", require={"action": "Seile kennzeichnen", "id": "kennzeichnen"})
    thick, sound = {**THICK, "id": "r-1-2"}, {**SOUND, "id": "r-1-3"}
    moved = [{**SHOW, "target": {"rule": "r-1-2"}}, {**SHOW, "id": "g-2", "target": {"rule": "r-1-3"}}]
    result = again(ruleset(THICK, SOUND, SHOW), mark, thick, sound, *moved)
    targets = {r["id"]: by_id(result)[r["target"]["rule"]]["require"] for r in result.rules if r["type"] == "derogation"}
    assert targets == {"g-1": THICK["require"], "g-2": SOUND["require"]}


def test_an_outdated_declaration_does_not_overrule_the_new_one():
    inches = {**FACTS, "matte.hoehe": {"label": "Höhe", "type": "number"}}
    old = {**MATS, "require": op(">=", f("matte.hoehe"), 30)}
    result = again(ruleset(old, facts=inches), {**MATS, "id": "r-2b"})
    assert result.header["facts"]["matte.hoehe"] == FACTS["matte.hoehe"] and ids(result) == ["r-2"]
    assert not result.generation["incremental"]["vocabularyConflicts"] and not result.generation["counts"]["invalid"]


# ── what a person decided on ──────────────────────────────────────────────────────────────────────────────────────────
OTHER_THICKNESS = {**THICK, "id": "r-1-5", "require": op(">=", f("seil.dicke"), q(10, "mm"))}


@pytest.mark.parametrize("entry", [
    decided(THICK), decided(THICK, "pending", edited=True, effectiveRule={**THICK, "require": op(">=", f("seil.dicke"), q(9, "mm"))}),
    decided(THICK, "rejected", rejection="not_applicable")])
def test_a_decided_rule_stays_as_it_is_and_another_reading_is_only_listed(entry):
    result = again(ruleset(THICK), OTHER_THICKNESS, decisions={"r-1-1": entry})
    assert result.rules == [THICK]
    assert [(o["id"], o["record"]["require"]) for o in result.generation["incremental"]["otherReadings"]] == [("r-1-1", OTHER_THICKNESS["require"])]
    assert result.generation["carriedReviews"]["r-1-1"]["state"] == entry["state"]


def test_a_rule_rejected_as_wrong_gets_the_new_reading_beside_it():
    result = again(ruleset(THICK), {**OTHER_THICKNESS, "id": "r-1-1"}, decisions={"r-1-1": decided(THICK, "rejected", rejection="extraction_error")})
    assert result.rules[0] == THICK and len(result.rules) == 2
    assert result.rules[1]["id"].startswith("r-1-1-revision-") and result.rules[1]["require"] == OTHER_THICKNESS["require"]


def test_the_declaration_a_decision_depends_on_stays():
    metres = {**FACTS, "matte.hoehe": {"label": "Höhe", "type": "quantity", "unit": "m"}}
    entry = decided(MATS)
    result = again(ruleset(MATS), {**MATS, "id": "r-9", "require": op(">=", f("matte.hoehe"), q(0.4, "m"))}, facts=metres, decisions={"r-2": entry})
    assert result.rules == [MATS] and result.header["facts"]["matte.hoehe"]["unit"] == "cm"


def test_so_does_a_declaration_only_the_edited_version_reads():
    """The reviewer added a condition from the vocabulary; the one draft that also read this fact gets a new version."""
    soft = rule("r-2c", 2, subject="matte", require=f("matte.weich"))
    entry = decided(soft, edited=True, effectiveRule={**soft, "when": f("matte.hoch_genug")})
    result = again(ruleset(HIGH, soft, facts=HIGH_FACTS), MATS, decisions={"r-2c": entry})
    assert by_id(result)["r-2"]["require"] == MATS["require"] and "matte.hoch_genug" in result.header["facts"]


def test_a_decision_that_lapsed_stays_recorded_as_lapsed():
    """It is not in force (`dependencySha256` is gone), but the rule is no draft that a later run may replace."""
    lapsed = decided(THICK, "pending", staleDecision="accepted", dependencySha256="0" * 64)
    result = again(ruleset(THICK), THICK, decisions={"r-1-1": lapsed})
    entry = result.generation["carriedReviews"]["r-1-1"]
    assert entry["state"] == "accepted" and entry["dependencySha256"] is None
    assert again(ruleset(THICK), OTHER_THICKNESS, decisions={"r-1-1": lapsed}).rules == [THICK]


# ── what the second run did not find ──────────────────────────────────────────────────────────────────────────────────
def test_a_draft_that_is_not_found_again_stays_and_says_so():
    result = again(ruleset(THICK, SOUND), {**THICK, "id": "r-1-9"})
    assert ids(result) == ["r-1-1", "r-1-2"] and by_id(result)["r-1-2"]["review"]["notes"] == [NOT_FOUND]
    assert result.generation["incremental"]["draftsNotFoundAgain"] == ["r-1-2"]


@pytest.mark.parametrize("read", [
    {"covered": ("doc/par-1/abs-2",)},
    {"covered": None, "coverage": {"notRead": ["doc/par-1/abs-1"]}},  # the part that holds it failed
])
def test_a_draft_of_a_passage_the_second_run_did_not_read_has_no_note(read):
    result = again(ruleset(THICK, MATS), MATS, **read)
    assert ids(result) == ["r-1-1", "r-2"] and "notes" not in by_id(result)["r-1-1"]["review"]
    assert result.generation["incremental"]["draftsNotFoundAgain"] == []


def test_the_note_stands_only_while_the_statement_is_missing():
    """A run of the whole document (no scope) read every passage; the next one finds the statement, another reads elsewhere."""
    first = again(ruleset(THICK, SOUND), THICK, covered=None)
    assert first.generation["incremental"]["draftsNotFoundAgain"] == ["r-1-2"] and by_id(first)["r-1-2"]["review"]["notes"] == [NOT_FOUND]
    before = {**first.header, "rules": first.rules, "_generation": first.generation}
    elsewhere = again(before, MATS, covered=("doc/par-1/abs-2",))
    assert elsewhere.generation["incremental"]["draftsNotFoundAgain"] == [] and by_id(elsewhere)["r-1-2"]["review"]["notes"] == [NOT_FOUND]
    found = again(before, THICK, SOUND, covered=None)
    assert found.generation["incremental"]["draftsNotFoundAgain"] == [] and "notes" not in by_id(found)["r-1-2"]["review"]


# ── corrections kept for the reviewer ─────────────────────────────────────────────────────────────────────────────────
def suggestion(record, **parts):
    return {"kind": "governs" in record and "scope" or "rule", "target": record["id"], "problems": ["limit_boundary"], "resolves": ["limit_boundary"],
            "changes": ["requirement"], "reason": "…", "record": {**record, **parts}, "declarations": {"entities": {}, "facts": {}}}


def offered(result):
    """{the rule: the requirement its suggestion states}"""
    assert all(s["record"]["id"] == s["target"] for s in result.generation["correctionSuggestions"])
    return {s["target"]: s["record"].get("require") for s in result.generation["correctionSuggestions"]}


THICKER = op(">", f("seil.dicke"), q(8, "mm"))


def test_a_suggestion_follows_its_rule_to_the_id_the_merge_gives_it():
    """The second run numbers its rules anew: by the numbers alone the correction of one rule would stand on another."""
    sound, thick = {**SOUND, "id": "r-1-1"}, {**THICK, "id": "r-1-2"}
    result = again(ruleset(THICK, SOUND), sound, thick, correctionSuggestions=[suggestion(thick, require=THICKER)])
    assert ids(result) == ["r-1-1", "r-1-2"] and by_id(result)["r-1-1"] == THICK
    assert offered(result) == {"r-1-1": THICKER}
    # a new version of a draft takes over its ID, and the suggestion with it
    better = {**THICK, "id": "r-1-9"}
    assert offered(again(ruleset(WRONG), better, correctionSuggestions=[suggestion(better, require=THICKER)])) == {"r-1-1": THICKER}
    # another reading of a decided rule is only listed: nobody is offered a correction of it on the decided rule
    version = {**THICK, "id": "r-1-9", "require": op(">=", f("seil.dicke"), q(9, "mm"))}
    result = again(ruleset(THICK), version, decisions={"r-1-1": decided(THICK)}, correctionSuggestions=[suggestion(version, require=THICKER)])
    assert ids(result) == ["r-1-1"] and offered(result) == {}


def test_the_suggestions_of_an_earlier_run_stay_with_the_rules_that_stay():
    low = {**MATS, "require": op(">=", f("matte.hoehe"), q(3, "cm"))}
    before = ruleset(THICK, low, STORM)
    higher = op(">", f("matte.hoehe"), q(30, "cm"))
    before["_generation"]["correctionSuggestions"] = [suggestion(THICK, require=THICKER), suggestion(low, require=higher)]
    assert offered(again(before, low, covered=("doc/par-1/abs-2",))) == {"r-1-1": THICKER, "r-2": higher}
    # the draft it was made for is replaced: its correction goes with it
    assert offered(again(before, MATS, covered=("doc/par-1/abs-2",))) == {"r-1-1": THICKER}


def test_references_and_names_in_a_suggestion_follow_too():
    """The rule it refers to took over a draft's ID, and its fact, which this rule set declares in another way, got a name of its own."""
    version = {**THICK, "id": "r-1-9", "require": op(">=", f("seil.dicke"), q(9, "mm"))}
    mats = {**MATS, "require": f("matte.hoehe")}
    facts = {**FACTS, "matte.hoehe": {"label": "Höhe ausreichend", "type": "boolean"}}
    depending = suggestion(mats, when={"rule": "r-1-9", "is": "applicable"})
    named = {**STORM, "when": op("<", f("matte.hoehe"), q(50, "cm"))}  # stays, and with it the name of the fact
    result = again(ruleset(THICK, named), version, mats, facts=facts, correctionSuggestions=[depending])
    record = result.generation["correctionSuggestions"][0]["record"]
    assert by_id(result)["r-2"]["require"] == record["require"] == f("matte.hoehe_2")
    assert record["when"]["rule"] == "r-1-1"


# ── scopes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def scope(scope_id, governs, **parts):
    return {"id": scope_id, "src": ["doc/par-1/abs-4"], "governs": governs, "text": TEXTS[3], **parts}


SHOWS = scope("s-1", ["doc/par-1/abs-1", "doc/par-1/abs-2"], unless=[{**f("halle.vorfuehrung"), "src": "doc/par-1/abs-4"}])
OUTDOORS = scope("s-2", ["doc/par-1/abs-3"], when=f("halle.im_freien"))


def test_two_scopes_of_one_passage_that_govern_different_parts_are_two_scopes():
    result = again(ruleset(THICK, scopes=[SHOWS]), THICK, scopes=[{**OUTDOORS, "id": "s-9"}])
    assert [s["id"] for s in result.header["scopes"]] == ["s-1", "s-9"]


def test_the_scope_of_the_earlier_extraction_counts_for_the_whole_rule_set():
    """The second run did not select the provision that says where the document applies; the first one had read it."""
    alone = {"extractionStatus": {"complete": True, "parts": [], "applicabilityNotSelected": ["doc/par-1/abs-4"]}}
    result = again(ruleset(THICK, scopes=[SHOWS]), MATS, covered=("doc/par-1/abs-2",), **alone)
    assert [s["id"] for s in result.header["scopes"]] == ["s-1"] and "applicabilityNotSelected" not in result.generation["extractionStatus"]


def test_a_decision_on_a_scope_is_carried_and_its_other_reading_only_listed():
    narrower = {**SHOWS, "id": "s-7", "governs": ["doc/par-1/abs-1"]}
    result = again(ruleset(THICK, scopes=[SHOWS]), THICK, scopes=[narrower], scope_decisions={scope_key("s-1"): decided(SHOWS)})
    assert result.header["scopes"] == [SHOWS] and result.generation["carriedReviews"][scope_key("s-1")]["state"] == "accepted"
    assert [(o["id"], o["kind"]) for o in result.generation["incremental"]["otherReadings"]] == [("s-1", "scope")]


# ── the names of the second run ───────────────────────────────────────────────────────────────────────────────────────
KNOWN = Vocabulary({"kiste": {"label": "Kiste"}, "bauteil": {"label": "Bauteil"}, "deckel": {"label": "Deckel", "is": "bauteil"}, "griff": {"label": "Griff"}},
                   {"kiste.deckel": {"label": "Deckel", "type": "collection", "items": "deckel"}, **quantity("bauteil.masse", "Masse", "kg")})


def every(over, limit, fact="$item.gewicht", **more):
    return {"op": "all", "over": over, **more, "args": [op("<=", f(fact), q(limit, "kg"))]}


@pytest.mark.parametrize("written, expected", [
    (every("kiste.deckel", 5, "$d.gewicht", **{"as": "$d"}), {"$d.masse"}),
    (every("kiste.deckel", 5), {"$item.masse"}),
    (op("<=", f("kiste.hauptdeckel.gewicht"), q(5, "kg")), {"kiste.hauptdeckel.masse"}),  # through a relation
    # the same variable for the parts of another collection, whose fact keeps its name
    (op("and", every("kiste.deckel", 5), every("kiste.griffe", 1)), {"$item.masse", "$item.gewicht"}),
])
def test_a_fact_that_gets_its_known_name_is_renamed_where_it_is_read_through_a_variable_or_a_relation(written, expected):
    """The second run calls the mass of the lid `gewicht`; a rule that still read the old name would be invalid."""
    facts = {"kiste.deckel": KNOWN.facts["kiste.deckel"], "kiste.hauptdeckel": {"label": "Hauptdeckel", "type": "relation", "items": "deckel"},
             "kiste.griffe": {"label": "Griffe", "type": "collection", "items": "griff"}, **quantity("bauteil.gewicht", "Masse", "kg"),
             **quantity("griff.gewicht", "Gewicht des Griffs", "kg")}
    merged = merge([Part("p", 1, dict(KNOWN.entities), facts, [], [rule("r-1", 1, subject="kiste", require=written)])], KNOWN)
    read = {n["fact"] for n, _ in walk(merged.rules[0]["require"]) if "fact" in n}
    assert read == expected and "bauteil.masse" in merged.facts and "bauteil.gewicht" not in merged.facts
    found = validate({"schemaVersion": "3.0", "document": ruleset()["document"], "entities": merged.entities, "facts": merged.facts, "rules": merged.rules}, LEGAL)
    assert "undeclared_fact" not in {x["code"] for x in found.findings}


# ── one name declared in two ways ─────────────────────────────────────────────────────────────────────────────────────
def classes(*values):
    return {"label": "Klasse", "type": "enum", "values": list(values)}


def is_class(value):
    return op("==", f("seil.klasse"), value)


def two_runs(known, first, declared, second, **options):
    """A rule on ropes of each run that reads `seil.klasse`, declared as `known` in the first run and as `declared` in the second."""
    first, second = rule("r-1", 1, subject="seil", require=first), rule("r-2", 2, subject="seil", require=second)
    result = again(ruleset(first, facts={**FACTS, "seil.klasse": known}), second, facts={**FACTS, "seil.klasse": declared},
                   decisions={"r-1": decided(first)} if options.pop("accepted", False) else {}, **options)
    return result, by_id(result)["r-2"]["require"], [c for c in result.generation["incremental"]["vocabularyConflicts"] if c["name"] == "seil.klasse"]


YES_NO, LOAD = {"label": "Klasse", "type": "boolean"}, {"label": "Klasse", "type": "quantity", "unit": "kN"}


@pytest.mark.parametrize("known, first, declared, second, expected", [
    (YES_NO, f("seil.klasse"), LOAD, op(">=", f("seil.klasse"), q(22, "kN")), op(">=", f("seil.klasse_2"), q(22, "kN"))),
    (classes("1", "2"), is_class("1"), classes("Klasse 1", "Klasse 2"), is_class("Klasse 2"), op("==", f("seil.klasse_2"), "Klasse 2")),  # two scales
    (LOAD, op(">=", f("seil.klasse"), q(22, "kN")), {"label": "Klasse", "type": "number"}, op(">=", f("seil.klasse"), 3), op(">=", f("seil.klasse_2"), 3)),
])
@pytest.mark.parametrize("accepted", [True, False])
def test_a_fact_whose_rules_cannot_be_read_with_the_known_declaration_gets_a_name_of_its_own(known, first, declared, second, expected, accepted):
    """Under the common name the new rule would be invalid, and the declaration of the first rule must not change."""
    result, require, conflicts = two_runs(known, first, declared, second, accepted=accepted)
    assert require == expected and by_id(result)["r-1"]["require"] == first and not result.generation["counts"]["invalid"]
    assert result.header["facts"]["seil.klasse"] == known and result.header["facts"]["seil.klasse_2"] == declared
    assert [v["name"] for c in conflicts for v in c["variants"]] == ["seil.klasse_2"]
    assert "seil.klasse_2" in by_id(result)["r-2"]["review"]["ambiguities"][0]["text"]
    third = again({**result.header, "rules": result.rules, "_generation": result.generation}, rule("r-9", 3, subject="seil", require=second),
                  facts={**FACTS, "seil.klasse": declared})
    assert by_id(third)["r-9"]["require"] == expected  # a third run that declares it so means the same second fact


def test_a_second_fact_the_run_itself_declares_keeps_its_name():
    first, load = rule("r-1", 1, subject="seil", require=f("seil.klasse")), {**LOAD, "label": "Bruchlast"}
    second = rule("r-2", 2, subject="seil", require=op("and", op(">=", f("seil.klasse"), q(22, "kN")), op(">=", f("seil.klasse_2"), q(9, "kN"))))
    result = again(ruleset(first, facts={**FACTS, "seil.klasse": YES_NO}), second, facts={**FACTS, "seil.klasse": LOAD, "seil.klasse_2": load})
    assert [c["args"][0]["fact"] for c in by_id(result)["r-2"]["require"]["args"]] == ["seil.klasse_3", "seil.klasse_2"]
    assert result.header["facts"]["seil.klasse_2"] == load and result.header["facts"]["seil.klasse_3"] == LOAD


def test_a_definition_of_a_fact_declared_in_another_way_gets_the_name_too():
    first = rule("r-1", 1, subject="seil", require=f("seil.klasse"))
    second = {"id": "d-2", "type": "definition", "src": ["doc/par-1/abs-2"], "text": TEXTS[1], "defines": "seil.klasse",
              "means": op("*", f("seil.dicke"), 2), "review": {"status": "draft"}}
    result = again(ruleset(first, facts={**FACTS, "seil.klasse": YES_NO}), second, facts={**FACTS, "seil.klasse": {**LOAD, "unit": "mm"}})
    definition = by_id(result)["d-2"]
    assert definition["defines"] == "seil.klasse_2" and "kept as seil.klasse_2" in str(definition["review"]["ambiguities"])
    assert result.generation["counts"]["invalid"] == 0


def test_a_difference_every_rule_can_be_read_with_needs_no_second_name():
    result, require, conflicts = two_runs(LOAD, op(">=", f("seil.klasse"), q(22, "kN")), {**LOAD, "unit": "N"}, op("<=", f("seil.klasse"), q(30000, "N")))
    assert require["args"][0] == f("seil.klasse") and "seil.klasse_2" not in result.header["facts"] and conflicts[0]["fields"] == ["unit"]


def test_lists_with_a_value_in_common_are_one_scale_unless_a_decision_depends_on_the_list():
    known, declared = classes("A", "B"), classes("B", "C")
    result, require, conflicts = two_runs(known, is_class("A"), declared, is_class("C"))
    assert require == is_class("C") and result.header["facts"]["seil.klasse"]["values"] == ["A", "B", "C"] and not conflicts
    result, require, _ = two_runs(known, is_class("A"), declared, is_class("C"), accepted=True)
    assert require == op("==", f("seil.klasse_2"), "C") and result.header["facts"]["seil.klasse"] == known
    assert not result.generation["counts"]["invalid"]


@pytest.mark.parametrize("accepted", [True, False])
def test_the_supertype_a_second_run_adds_is_kept_unless_a_decision_depends_on_the_entity(accepted):
    """Without it, a rule on ropes that reads a fact of all equipment is invalid."""
    before, equipment = ruleset(THICK), {"ausruestung": {"label": "Ausrüstung"}, "seil": {"label": "Seil", "is": "ausruestung"}}
    tested = rule("r-2", 2, subject="seil", require=f("ausruestung.geprueft"))
    result = ExtractionResult(rules=[tested], generation={"runId": "a" * 32, "coverage": {"scope": ["doc/par-1/abs-2"]}, "counts": {}}, report={}, header={
        "entities": equipment, "facts": yes_no(("ausruestung.geprueft", "geprüft"))})
    merge_previous(result, before, {"extractionId": "first", "rules": {"r-1-1": decided(THICK)} if accepted else {}}, LEGAL)
    assert result.header["entities"]["seil"] == ({"label": "Seil"} if accepted else equipment["seil"])
    # the decision stays bound to its rope, and the rule that needs the other declaration gets a rope of its own
    assert result.generation["rulesWithIssues"] == [] and by_id(result)["r-2"]["subject"] == ("seil_2" if accepted else "seil")
    if accepted:
        assert result.header["entities"]["seil_2"] == equipment["seil"] and "seil_2" in questions(by_id(result)["r-2"])[0]


def test_no_decision_lapses_because_a_second_run_declares_more():
    """Where a term is defined and which other classes there are changes nothing an accepted rule or scope says."""
    graded = {**FACTS, "seil.klasse": classes("A", "B"), "matte.klasse": classes("A", "B")}
    first = rule("r-1", 1, subject="seil", require=is_class("A"))
    before = ruleset(first, facts=graded, scopes=[SHOWS])
    defined = {name: {**d, "src": "doc/par-1/abs-3"} for name, d in {**graded, "matte.klasse": classes("A", "B", "C")}.items()}
    result = again(before, MATS, rule("r-5", 2, subject="matte", require=op("==", f("matte.klasse"), "C")), facts=defined,
                   decisions={"r-1": decided(first)}, scope_decisions={scope_key("s-1"): decided(SHOWS)})
    after = {**result.header, "rules": result.rules}
    assert dependency_sha256(after, "r-1") == dependency_sha256(before, "r-1")
    assert scope_dependency_sha256(after, "s-1") == scope_dependency_sha256(before, "s-1")
    assert after["facts"]["matte.klasse"]["values"] == ["A", "B", "C"] and after["facts"]["matte.hoehe"]["src"]  # nobody decided on these


def test_a_suggestion_reads_the_fact_under_the_name_its_rule_reads_it():
    heavier = rule("r-2", 2, subject="seil", require=op(">=", f("seil.klasse"), q(30, "kN")))
    result, require, _ = two_runs(YES_NO, f("seil.klasse"), LOAD, op(">=", f("seil.klasse"), q(22, "kN")), correctionSuggestions=[suggestion(heavier)])
    assert result.generation["correctionSuggestions"][0]["record"]["require"]["args"][0] == require["args"][0] == f("seil.klasse_2")


def test_which_part_of_a_run_keeps_the_name_does_not_depend_on_their_order():
    lengths = [Part(key, i, {"seil": ENTITIES["seil"]}, {"seil.klasse": LOAD}, [], [rule(f"r-{key}", 1, subject="seil", require=op(">=", f("seil.klasse"), q(n, "kN")))])
               for i, (key, n) in enumerate((("a", 22), ("b", 30)))]
    flag = Part("c", 2, {"seil": ENTITIES["seil"]}, {"seil.klasse": YES_NO}, [], [rule("r-c", 2, subject="seil", require=f("seil.klasse"))])
    results = [merge(parts) for parts in ([*lengths, flag], [flag, *lengths])]
    turned = merge([Part(p.key, 9 - p.order, p.entities, p.facts, [], p.rules) for p in [*lengths, flag]])
    assert {next(r for r in m.rules if r["id"] == "r-c")["require"]["fact"] for m in [*results, turned]} == {"seil.klasse_2"}
