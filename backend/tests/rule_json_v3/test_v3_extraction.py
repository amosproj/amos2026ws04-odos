"""The Rule JSON 3.0 extraction pipeline with canned model answers (no request is sent, nothing is paid).

The answers are the handwritten specification rule set, split by the part that states each rule. Merged again, it must
come back whole and consistent, and identical whatever order the parts finish in. Failed parts, unreadable answers,
invalid logic, conflicting declarations and colliding IDs are each forced once."""

from __future__ import annotations

import copy
import json
import random
import threading
import time
from pathlib import Path

import pytest

from odos.llm.bedrock import BedrockConfig, BedrockQuotaError, BedrockResponse, BedrockThrottledError
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.rule_json import model, review
from odos.llm.extraction import prompt, verification
from odos.llm.extraction.runner import extract_document, write_forms
from odos.rule_json.schemas import rule_set_validator
from odos.llm.extraction.vocabulary import Part, Vocabulary, merge

FIX = Path(__file__).parent / "fixtures"
LEGAL = json.loads((FIX / "spec.legal.json").read_text(encoding="utf-8"))
SPEC = json.loads((FIX / "spec.rules-3.0.json").read_text(encoding="utf-8"))
_, CHUNKS = plan_chunks(LEGAL, None)


def _part_of(element: str) -> str:
    return next(c.id for c in CHUNKS if model.within(element, c.id))


def _declarations(items: list[dict]) -> tuple[dict, dict]:
    facts = {item["defines"] for item in items if isinstance(item.get("defines"), str)}
    for item in items:
        facts |= review.read_facts({k: v for k, v in item.items() if k not in ("review", "text", "title", "src")}, SPEC)
    entities = set()
    for name in facts:
        entities |= set(model.lineage(SPEC["entities"], name.split(".", 1)[0]))
        if SPEC["facts"].get(name, {}).get("items"):
            entities |= set(model.lineage(SPEC["entities"], SPEC["facts"][name]["items"]))
    for item in items:
        entities |= set(model.lineage(SPEC["entities"], item.get("subject")))
    return ({e: SPEC["entities"][e] for e in sorted(entities) if e in SPEC["entities"]},
            {f: SPEC["facts"][f] for f in sorted(facts) if f in SPEC["facts"]})


def answers_by_part() -> dict[str, dict]:
    out = {}
    for chunk in CHUNKS:
        rules = [r for r in SPEC["rules"] if _part_of(model.primary_elements(r)[0]) == chunk.id]
        scopes = [s for s in SPEC.get("scopes", []) if _part_of(model.sources(s["src"])[0].element) == chunk.id]
        entities, facts = _declarations(rules + scopes)
        out[chunk.id] = {"entities": entities, "facts": facts, "scopes": scopes, "rules": rules}
    return out


def response(body, stop="end_turn") -> BedrockResponse:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return BedrockResponse(text, stop, 1000, 500, 1, "m")


class Fake:
    """Answers each part with `answers[part]` (a list is consumed in order, one item per extraction or correction
    request); `delay` scrambles the order in which parallel parts finish. A source check is answered with `checks`
    (per part; default: nothing found), so it does not consume an answer of the part. A correction nobody prepared an
    answer for (the handwritten rule set leaves passages of its document without a rule) gets an empty patch."""

    def __init__(self, answers, delay=None, checks=None):
        self.config = BedrockConfig()
        self.answers = {k: (list(v) if isinstance(v, list) else v) for k, v in answers.items()}
        self.delay, self.requests, self.lock, self.checks = delay or {}, [], threading.Lock(), checks or {}

    def converse(self, system, user, history=None, **_):
        head, _, body = user.partition("\n")
        verify = head == verification.HEADER
        if verify:
            first = json.loads(body)["source"][0]["id"]
            target = max((k for k in self.answers if model.within(first, k)), key=len)
        else:
            target = json.loads((history[0][1] if history else user).split("\n", 1)[1])["target"]["structure"][0]["id"]
        kind = "verify" if verify else "correction" if user.startswith(prompt.CORRECTION_HEADER) else "repair" if history else "initial"
        with self.lock:
            self.requests.append({"system": system, "user": user, "history": history, "target": target, "kind": kind})
        time.sleep(self.delay.get(target, 0))
        if verify:
            return response(self.checks.get(target, {"findings": []}))
        answer = self.answers[target]
        if kind == "correction" and not (isinstance(answer, list) and answer):
            answer = {"rules": [], "unchanged": []}
        elif isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, BedrockResponse) else response(answer)


def stable(result) -> dict:
    """The rules.json content without what identifies the run (ID, time)."""
    data = copy.deepcopy(result.to_json_dict())
    data.pop("_generation")
    return data


def without_review(rule):
    return {k: v for k, v in rule.items() if k != "review"}


# ── the whole document ────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_parts_merge_back_into_the_handwritten_rule_set():
    result = extract_document(LEGAL, client=Fake(answers_by_part()), max_workers=1)
    data = result.to_json_dict()
    assert data["schemaVersion"] == "3.0" and data["document"]["id"] == LEGAL["id"]
    assert list(rule_set_validator().iter_errors({k: v for k, v in data.items() if k != "_generation"})) == []
    assert sorted(map(without_review, data["rules"]), key=lambda r: r["id"]) == sorted(map(without_review, SPEC["rules"]), key=lambda r: r["id"])
    assert {r["review"]["status"] for r in data["rules"]} == {"draft"} and {r["review"]["origin"] for r in data["rules"]} == {"llm"}
    assert data["facts"] == {k: v for k, v in SPEC["facts"].items() if k in data["facts"]}
    assert result.report["validation"]["counts"]["invalid_logic"] == 0
    assert result.generation["extractionStatus"]["complete"] is True
    assert result.generation["promptVersion"] == prompt.PROMPT_VERSION == "21"
    assert all("rawResponse" in r for c in result.report["chunks"] for r in c["report"]["rounds"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_result_does_not_depend_on_the_order_in_which_parts_finish(seed):
    reference = stable(extract_document(LEGAL, client=Fake(answers_by_part()), max_workers=1))
    rng = random.Random(seed)
    delay = {c.id: rng.random() * 0.03 for c in CHUNKS}
    shuffled = stable(extract_document(LEGAL, client=Fake(answers_by_part(), delay), max_workers=4))
    assert shuffled == reference


def test_merge_is_independent_of_the_order_of_its_input():
    answers = answers_by_part()
    parts = [Part(k, i, a["entities"], a["facts"], a["scopes"], a["rules"]) for i, (k, a) in enumerate(answers.items())]
    reference = merge(parts)
    for seed in range(5):
        shuffled = parts[:]
        random.Random(seed).shuffle(shuffled)
        assert merge(shuffled) == reference


@pytest.mark.parametrize("error, action", [(BedrockThrottledError("throttled"), "Retry this target"),
                                           (BedrockQuotaError("used up"), "daily token quota of Amazon Bedrock is used up")])
def test_a_failed_part_makes_the_extraction_incomplete_and_says_what_to_do(error, action):
    answers = answers_by_part()
    answers["doc/c-7"] = error
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    assert result.report["outcome"] == "incomplete"
    assert result.generation["extractionStatus"]["complete"] is False
    assert result.generation["extractionStatus"]["failed"] == 1
    assert not any(model.within(model.primary_elements(r)[0], "doc/c-7") for r in result.rules)
    part = next(p for p in result.generation["extractionStatus"]["parts"] if p["targetId"] == "doc/c-7")
    assert action in part["actionRequired"]
    unread = result.generation["coverage"]["notRead"]  # what nobody may call "read and not found"
    assert unread and all(model.within(e, "doc/c-7") for e in unread)


def test_an_unreadable_answer_is_kept_and_corrected_once_with_three_calls():
    answers = answers_by_part()
    answers["doc/c-5"] = ['{"rules": [ {"id": oops', answers["doc/c-5"]]
    fake = Fake(answers)
    result = extract_document(LEGAL, client=fake, max_workers=1, max_model_calls=3)
    part = next(c for c in result.report["chunks"] if c["targetId"] == "doc/c-5")
    # the third request is the source check of the repaired answer (nothing was left to correct)
    assert [r["mode"] for r in part["report"]["rounds"]] == ["initial", "json_repair", "verify"]
    assert part["report"]["rounds"][0]["rawResponse"].startswith('{"rules"') and "parseError" in part["report"]["rounds"][0]
    assert part["status"] == "completed" and result.report["outcome"] != "incomplete"


def test_an_unreadable_answer_with_one_call_leaves_the_part_failed():
    answers = answers_by_part()
    answers["doc/c-5"] = '{"rules": [ {"id": oops'
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    assert result.report["outcome"] == "incomplete"
    assert next(c for c in result.report["chunks"] if c["targetId"] == "doc/c-5")["response"] == "unreadable"


def test_invalid_logic_is_sent_back_once_and_the_valid_correction_replaces_it():
    answers = answers_by_part()
    broken = copy.deepcopy(answers["doc/c-6"])
    rule = next(r for r in broken["rules"] if r["id"] == "r-6.1.1")
    rule["require"]["args"].reverse()  # an empty interval
    answers["doc/c-6"] = [broken, answers["doc/c-6"]]
    fake = Fake(answers)
    result = extract_document(LEGAL, client=fake, max_workers=1, max_model_calls=3)
    feedback = [r for r in fake.requests if r["history"] and r["target"] == "doc/c-6"]
    assert len(feedback) == 1 and "r-6.1.1" in feedback[0]["user"]
    # the first version could not be evaluated (an empty interval): the valid correction replaces it and says so
    good = next(r for r in answers_by_part()["doc/c-6"]["rules"] if r["id"] == "r-6.1.1")
    kept = next(r for r in result.rules if r["id"] == "r-6.1.1")
    assert kept["require"] == good["require"] and "invalid logic" in kept["review"]["ambiguities"][-1]["text"]
    assert not [s for s in result.generation["correctionSuggestions"] if s["target"] == "r-6.1.1"]
    outcome = next(o for c in result.report["chunks"] for o in (c["report"].get("correction") or {}).get("outcomes", []) if o["target"] == "r-6.1.1")
    assert outcome["outcome"] == "applied" and outcome["replaced"]["require"] == rule["require"]
    assert result.report["validation"]["counts"]["invalid_logic"] == 0


def test_the_handwritten_rules_are_never_asked_for_again_only_the_passages_they_leave_out():
    """With a second call allowed, no part is asked about a rule that is right; those with uncited requirements are asked
    for them, the others not at all."""
    fake = Fake(answers_by_part())
    result = extract_document(LEGAL, client=fake, max_workers=1, max_model_calls=2)
    asked = [r["target"] for r in fake.requests if r["kind"] == "correction"]
    left_out = {c["targetId"] for c in result.report["chunks"] if any(e["id"].startswith(c["targetId"]) for e in result.generation["coverage"]["uncitedNormative"])}
    assert sorted(asked) == sorted(left_out) and 0 < len(asked) < len(result.report["chunks"])
    assert {o["kind"] for c in result.report["chunks"] for o in c["report"]["correction"]["outcomes"]} == {"statement_missing"}


def test_a_rule_that_is_not_valid_3_0_is_rejected_with_its_reasons_and_kept_for_the_reviewer():
    answers = answers_by_part()
    answers["doc/c-9"] = copy.deepcopy(answers["doc/c-9"])
    answers["doc/c-9"]["rules"][0]["modality"] = "ought"
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    assert [r["id"] for r in result.rejected] == [answers["doc/c-9"]["rules"][0]["id"]]
    assert result.rejected[0]["candidate"]["modality"] == "ought" and result.rejected[0]["reasons"]
    assert result.to_json_dict()["_generation"]["rulesRejected"] == result.rejected


def test_review_status_and_origin_are_set_by_the_system():
    answers = answers_by_part()
    answers["doc/c-9"] = copy.deepcopy(answers["doc/c-9"])
    answers["doc/c-9"]["rules"][0]["review"] = {"status": "approved", "origin": "handwritten"}
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    rule = next(r for r in result.rules if r["id"] == answers["doc/c-9"]["rules"][0]["id"])
    assert rule["review"] == {"status": "draft", "origin": "llm"}


# ── vocabulary (refinement A) ─────────────────────────────────────────────────────────────────────────────────────────
def test_every_part_gets_the_same_vocabulary_and_its_size_is_reported():
    vocabulary = Vocabulary.from_rulesets(("previous", SPEC))
    fake = Fake(answers_by_part())
    result = extract_document(LEGAL, client=fake, vocabulary=vocabulary, max_workers=2)
    systems = {r["system"] for r in fake.requests}
    assert len(systems) == 1 and "stair.clear_width: quantity mm" in systems.pop()
    assert result.report["vocabulary"]["facts"] == len(SPEC["facts"])
    assert result.report["vocabulary"]["estimatedTokensPerRequest"] > 0


def test_a_conflicting_declaration_is_reported_never_merged_and_its_rules_need_review():
    answers = answers_by_part()
    answers["doc/c-6"] = copy.deepcopy(answers["doc/c-6"])
    answers["doc/c-6"]["facts"]["step.riser_height"] = {**SPEC["facts"]["step.riser_height"], "unit": "cm"}
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    conflict = next(c for c in result.report["integration"]["vocabularyConflicts"] if c["name"] == "step.riser_height")
    # one part against one: no majority, so the canonical order decides; both variants are reported
    assert conflict["fields"] == ["unit"] and conflict["reason"] == "canonical order"
    assert sorted(v["declaration"]["unit"] for v in conflict["variants"]) == ["cm", "mm"]
    kept = conflict["kept"]["unit"]
    losing = "doc/c-5" if kept == "cm" else "doc/c-6"
    expected = {r["id"] for r in answers[losing]["rules"] if "riser_height" in json.dumps(r)}
    flagged = {r["id"] for r in result.rules if any(a.get("about") == "term" for a in r["review"].get("ambiguities", []))}
    assert flagged == expected and expected  # only the rules of the part whose declaration lost
    assert result.to_json_dict()["facts"]["step.riser_height"]["unit"] == kept


def test_the_declaration_most_parts_agree_on_is_kept():
    decl = {"label": "d", "type": "quantity", "unit": "m"}
    rule = lambda i: {"id": f"r-{i}", "type": "requirement", "modality": "must", "subject": "x",  # noqa: E731
                      "require": {"op": ">", "args": [{"fact": "x.d"}, {"value": 1, "unit": "m"}]}, "src": [f"doc/{i}"]}
    parts = [Part(str(i), i, {"x": {"label": "X"}}, {"x.d": decl if i else {**decl, "unit": "cm"}}, [], [rule(i)]) for i in range(3)]
    merged = merge(parts)
    assert merged.facts["x.d"]["unit"] == "m" and merged.conflicts[0]["reason"] == "majority"
    assert [r["id"] for r in merged.rules if r.get("review", {}).get("ambiguities")] == ["r-0"]


def test_the_vocabulary_wins_a_conflict_and_keeps_its_ids():
    vocabulary = Vocabulary.from_rulesets(("previous", {"facts": {"stair.clear_width": {"label": "Breite", "type": "quantity", "unit": "m"}}}))
    answers = answers_by_part()
    result = extract_document(LEGAL, client=Fake(answers), vocabulary=vocabulary, max_workers=1)
    conflict = next(c for c in result.report["integration"]["vocabularyConflicts"] if c["name"] == "stair.clear_width")
    assert conflict["reason"] == "vocabulary" and result.to_json_dict()["facts"]["stair.clear_width"]["unit"] == "m"


def test_two_names_of_one_term_with_the_same_meaning_become_one_name():
    answers = answers_by_part()
    answers["doc/c-6"] = copy.deepcopy(answers["doc/c-6"])
    answers["doc/c-6"]["facts"]["stair_ladder.angle"] = {**SPEC["facts"]["stair_ladder.pitch_angle"]}
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    unified = next(u for u in result.report["integration"]["unifiedNames"] if "stair_ladder.angle" in u["names"])
    assert unified["kind"] == "fact" and set(unified["names"]) == {"stair_ladder.angle", "stair_ladder.pitch_angle"}
    facts = result.to_json_dict()["facts"]
    assert unified["into"] in facts and len({"stair_ladder.angle", "stair_ladder.pitch_angle"} & set(facts)) == 1
    assert facts[unified["into"]]["label"] == "Steigungswinkel"  # the label stays as written


def test_same_label_with_a_different_meaning_is_reported_only():
    answers = answers_by_part()
    answers["doc/c-6"] = copy.deepcopy(answers["doc/c-6"])
    answers["doc/c-6"]["facts"]["stair_ladder.angle"] = {**SPEC["facts"]["stair_ladder.pitch_angle"], "unit": "rad"}
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    synonyms = result.report["integration"]["possibleSynonyms"]
    assert {"stair_ladder.angle", "stair_ladder.pitch_angle"} <= set(next(s["names"] for s in synonyms if "stair_ladder.angle" in s["names"]))
    assert not any("stair_ladder.angle" in u["names"] for u in result.report["integration"]["unifiedNames"])
    assert "stair_ladder.angle" in result.to_json_dict()["facts"] and "stair_ladder.pitch_angle" in result.to_json_dict()["facts"]


def test_vocabulary_declarations_a_part_uses_without_declaring_are_added():
    answers = answers_by_part()
    answers["doc/c-5"] = copy.deepcopy(answers["doc/c-5"])
    answers["doc/c-5"]["facts"].pop("stair.clear_width")
    result = extract_document(LEGAL, client=Fake(answers), vocabulary=Vocabulary.from_rulesets(("previous", SPEC)), max_workers=1)
    assert "stair.clear_width" in result.report["integration"]["declarationsFromVocabulary"]
    assert result.report["validation"]["counts"]["invalid_logic"] == 0


def test_colliding_rule_ids_are_made_unique_and_references_follow():
    a = Part("a", 0, {"x": {"label": "X"}}, {"x.d": {"label": "d", "type": "number"}}, [],
             [{"id": "r-1", "type": "requirement", "modality": "must", "subject": "x", "require": {"op": ">", "args": [{"fact": "x.d"}, 1]}, "src": ["doc/a"]}])
    b = Part("b", 1, {"x": {"label": "X"}}, {"x.d": {"label": "d", "type": "number"}}, [],
             [{"id": "r-1", "type": "requirement", "modality": "must", "subject": "x", "require": {"op": ">", "args": [{"fact": "x.d"}, 2]}, "src": ["doc/b"]},
              {"id": "r-2", "type": "requirement", "modality": "must", "subject": "x", "when": {"rule": "r-1", "is": "met"},
               "require": {"op": "<", "args": [{"fact": "x.d"}, 9]}, "src": ["doc/b"]}])
    merged = merge([b, a])
    ids = {r["src"][0] + ":" + str(r["require"]["args"][1]): r["id"] for r in merged.rules}
    assert ids["doc/a:1"] == "r-1" and ids["doc/b:2"] == "r-1-2"
    assert next(r for r in merged.rules if r["id"] == "r-2")["when"]["rule"] == "r-1-2"
    assert merged.renamed == [{"kind": "rule", "part": "b", "from": "r-1", "to": "r-1-2"}]


# ── prompt ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_prompt_example_is_valid_rule_json_3_0():
    # the examples are written as the model answers (`forbid`, `exists`); the system turns them into plain 3.0
    example = {"schemaVersion": "3.0", "document": {"id": "example"}, **copy.deepcopy(prompt.EXAMPLE)}
    forms = [form for rule in example["rules"] for form in write_forms(rule)]
    assert sorted(forms) == ["exists", "forbid"]
    assert list(rule_set_validator().iter_errors(example)) == []


def test_the_system_prompt_stays_within_its_budget():
    # 26,720 characters (about 8.9k estimated tokens) at prompt 15; the retired 2.0 prompt had about 13.7k estimated tokens
    # 27,806 characters at prompt 18 (four instructions added after the live comparison of 2026-12-12)
    # 28,069 characters at prompt 19 (the `args` requirement of the schema shown again, one sentence on aggregates)
    # 30,823 characters at prompt 20 (what the graded comparison of 2026-12-23 showed to be read wrongly); this part of the
    # prompt is the same for every request of a document and read from the provider's cache after the first one
    # 30,996 characters at prompt 21 (six of its sentences made more exact, after the error analysis of 2026-12-24)
    # 31,200 characters at prompt 21 (what a part is governed by, and what a definition says about its reach and its gaps)
    assert len(prompt.system_prompt(LEGAL)) < 31_300
