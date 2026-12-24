"""Rule JSON 3.0 in the job runner, the CLI and offline reprocessing, and historical 2.0 jobs. Nothing is sent to Bedrock.

The review storage is the in-memory stand-in of `test_v3_review`."""

from __future__ import annotations

import copy
import json

import pytest

from odos import rule_extraction_jobs as rx
from odos import rule_reviews as rv
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.cli import main
from odos.llm.extraction.replay import StoredRunMismatch, reprocess
from odos.llm.chunking.scope import estimate_tokens
from odos.rule_json import model, review
from odos.rule_json.schemas import file_version

from .test_v3_extraction import LEGAL, SPEC, Fake, answers_by_part, response
from .test_v3_review import Storage


@pytest.fixture
def job(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    monkeypatch.delenv(rx.VOCABULARY_ENV, raising=False)
    (tmp_path / LEGAL_JSON).write_text(json.dumps(LEGAL, ensure_ascii=False), encoding="utf-8")
    return tmp_path, storage


def run(directory, answers, **body):
    request = rx.RuleExtractionRequest(**body)
    state = rx.RuleExtraction.queued(request)
    result = rx.run(directory, request, state, client=Fake(answers))
    assert result is not None, state
    rx.save_rules(result, directory)
    return result, state


def test_a_3_0_job_writes_a_complete_rule_set_and_reviews_it(job):
    directory, _ = job
    result, state = run(directory, answers_by_part())
    data = json.loads((directory / RULE_JSON).read_text(encoding="utf-8"))
    assert file_version(data) == "3.0" and len(data["rules"]) == len(SPEC["rules"])
    assert state.status == "completed" and state.ruleJsonVersion == "3.0" and state.promptVersion == "21"
    assert state.coverage["sentences"] > 0 and state.workflow["ruleJsonVersion"] == "3.0"
    reviews = rv.review_state(directory.name, directory)
    assert reviews["schemaVersion"] == "3.0" and reviews["counts"]["pending"] == len(SPEC["rules"])


def test_a_revision_keeps_the_previous_rules_and_their_decisions_while_dependencies_are_unchanged(job):
    directory, storage = job
    answers = answers_by_part()
    first_parts = ("doc/c-1", "doc/c-5", "doc/c-7")  # c-1 states the document's scope, which governs every rule
    first = {k: v if k in first_parts else {"rules": []} for k, v in answers.items()}
    run(directory, first)
    state = rv.review_state(directory.name, directory)
    for rule_id in ("r-5.1.2", "r-7.1.1"):
        entry = state["rules"][rule_id]
        rv.record_review(directory.name, directory, rv.ReviewRequest(ruleId=rule_id, extractionId=state["extractionId"],
                         expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    # the second run finds the rest; c-8 adds r-8.1.1, which depends on r-7.1.1 (that does not change r-7.1.1 itself)
    second = {k: (v if k not in first_parts else {"rules": []}) for k, v in answers.items()}
    result, _ = run(directory, second)
    data = json.loads((directory / RULE_JSON).read_text(encoding="utf-8"))
    assert {r["id"] for r in data["rules"]} == {r["id"] for r in SPEC["rules"]}
    assert result.generation["incremental"]["previousRulesRetained"] == 9
    assert set(result.generation["carriedReviews"]) == {"r-5.1.2", "r-7.1.1"}
    after = rv.review_state(directory.name, directory)
    assert after["extractionId"] != state["extractionId"]
    assert after["rules"]["r-5.1.2"]["state"] == "accepted" and after["rules"]["r-7.1.1"]["state"] == "accepted"
    assert (directory / "extraction-runs" / result.generation["runId"] / "previous-rules.json").is_file()


def test_a_decision_on_a_scope_stays_in_force_after_a_later_extraction(job):
    directory, _ = job
    answers = answers_by_part()
    run(directory, answers)
    state = rv.review_state(directory.name, directory)
    key, entry = next(iter(state["scopes"].items()))
    rv.record_review(directory.name, directory, rv.ReviewRequest(ruleId=key, extractionId=state["extractionId"], reason="Bereich geprüft",
                     expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    run(directory, answers)
    after = rv.review_state(directory.name, directory)
    assert after["extractionId"] != state["extractionId"] and set(after["scopes"]) == set(state["scopes"])
    kept = after["scopes"][key]
    assert (kept["state"], kept["reviewer"], kept["lastEventId"]) == ("accepted", "T", 0) and not kept["stale"]


def test_a_new_document_scope_makes_the_carried_decisions_it_governs_stale(job):
    directory, _ = job
    answers = answers_by_part()
    run(directory, {k: answers[k] if k == "doc/c-5" else {"rules": []} for k in answers})
    state = rv.review_state(directory.name, directory)
    entry = state["rules"]["r-5.1.2"]
    rv.record_review(directory.name, directory, rv.ReviewRequest(ruleId="r-5.1.2", extractionId=state["extractionId"],
                     expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    run(directory, {k: answers[k] if k == "doc/c-1" else {"rules": []} for k in answers})
    entry = rv.review_state(directory.name, directory)["rules"]["r-5.1.2"]
    assert entry["state"] == "pending" and entry["staleDecision"] == "accepted"  # its applicability changed


def test_a_new_derogation_of_an_accepted_rule_makes_its_carried_decision_stale(job):
    directory, _ = job
    answers = answers_by_part()
    base = copy.deepcopy(answers["doc/c-5"])
    run(directory, {k: base if k == "doc/c-5" else {"rules": []} for k in answers})
    state = rv.review_state(directory.name, directory)
    entry = state["rules"]["r-5.2.2"]
    rv.record_review(directory.name, directory, rv.ReviewRequest(ruleId="r-5.2.2", extractionId=state["extractionId"],
                     expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    derogation = copy.deepcopy(answers["doc/c-6"])
    next(r for r in derogation["rules"] if r["id"] == "d-6.1.3")["subject"] = "access_component"  # now reaches r-5.2.2
    run(directory, {k: derogation if k == "doc/c-6" else {"rules": []} for k in answers})
    entry = rv.review_state(directory.name, directory)["rules"]["r-5.2.2"]
    assert entry["state"] == "pending" and entry["stale"] and entry["staleDecision"] == "accepted"


def test_the_preview_estimates_the_3_0_requests_that_are_sent(job, monkeypatch):
    directory, _ = job
    old = {"rules": []}
    (directory / RULE_JSON).write_text(json.dumps(old), encoding="utf-8")
    preview = rx.preview_request(LEGAL, rx.RuleExtractionRequest(), directory)
    assert preview["ruleJsonVersion"] == "3.0" and preview["promptVersion"] == "21"
    assert preview["replacedRules"] == {"ruleJsonVersion": "2.0", "rules": 0}
    client = Fake(answers_by_part())
    request = rx.RuleExtractionRequest()
    assert rx.run(directory, request, rx.RuleExtraction.queued(request), client=client) is not None
    sent = sum(estimate_tokens(r["system"]) + estimate_tokens(r["user"]) for r in client.requests)
    assert preview["estimatedInitialInputTokens"] == sent
    assert all('"3.0"' in r["system"] for r in client.requests)


def test_the_preview_says_which_rules_a_repeated_extraction_leaves_alone(job):
    directory, _ = job
    before = rx.preview_request(LEGAL, rx.RuleExtractionRequest(), directory)
    assert (before["preservedRules"], before["decidedRules"], before["replaceableDrafts"]) == (0, 0, 0)
    run(directory, answers_by_part())
    state = rv.review_state(directory.name, directory)
    entry = state["rules"]["r-5.1.2"]
    rv.record_review(directory.name, directory, rv.ReviewRequest(ruleId="r-5.1.2", extractionId=state["extractionId"],
                     expectedRuleSha256=entry["ruleSha256"], expectedLastEventId=0, action="accept", reviewer="T"))
    whole = rx.preview_request(LEGAL, rx.RuleExtractionRequest(), directory)
    assert whole["preservedRules"] == len(SPEC["rules"]) and whole["decidedRules"] == 1
    # only drafts about the selected clause can be replaced, and the accepted rule is none of them
    clause = [r for r in SPEC["rules"] if model.primary_elements(r)[0].startswith("doc/c-5/")]
    one = rx.preview_request(LEGAL, rx.RuleExtractionRequest(elementIds=["doc/c-5"]), directory)
    assert one["decidedRules"] == 1 and one["replaceableDrafts"] == len(clause) - 1 < whole["replaceableDrafts"]
    assert [d["ontologyMappings"] for d in one["details"]] == [0] and one["details"][0]["definitions"] > 0


def test_one_clause_of_a_technical_standard_can_be_selected_and_extracted_alone(job, monkeypatch):
    directory, _ = job
    offered = rx.preview_request(LEGAL, rx.RuleExtractionRequest(articleIds=[]), directory)["availableArticles"]
    assert {"doc/c-5", "doc/annex-a"} <= {a["id"] for a in offered}
    assert {a["type"] for a in offered} <= {"clause", "annex", "standard_annex"}
    request = rx.RuleExtractionRequest(articleIds=["doc/c-5"])
    preview = rx.preview_request(LEGAL, request, directory)
    assert preview["chunks"] == 1 and preview["maximumModelCalls"] == 1
    answer = answers_by_part()["doc/c-5"]

    class One(Fake):
        def converse(self, system, user, history=None, **_):
            self.requests.append({"system": system, "user": user})
            return response(answer)

    client = One({})
    result = rx.run(directory, request, rx.RuleExtraction.queued(request), client=client)
    assert result is not None and len(client.requests) == 1
    sent = estimate_tokens(client.requests[0]["system"]) + estimate_tokens(client.requests[0]["user"])
    assert preview["estimatedInitialInputTokens"] == sent
    assert {r["id"] for r in result.rules} == {r["id"] for r in answer["rules"]}
    assert result.generation["promptVersion"] == "21" and result.generation["modelOutput"]["partial"]


def test_a_historical_2_0_job_is_replaced_and_its_decisions_stay_with_the_old_extraction(job):
    directory, storage = job
    old = {"_generation": {"generatedAt": "2026-11-01T00:00:00+00:00"},
           "rules": [{"id": "r-1", "type": "obligation", "text": "x", "source": {"documentId": "doc", "elements": ["doc/c-5"]}}]}
    (directory / RULE_JSON).write_text(json.dumps(old), encoding="utf-8")
    storage.append_event(directory.name, "2026-11-01T00:00:00+00:00", "r-1", "sha256:x", 0, "accept", "accepted", "T", None, None)
    assert rx.preview_request(LEGAL, rx.RuleExtractionRequest(), directory)["replacedRules"] == {"ruleJsonVersion": "2.0", "rules": 1}
    result, _ = run(directory, answers_by_part())
    snapshot = directory / "extraction-runs" / result.generation["runId"] / "replaced-rules.json"
    assert json.loads(snapshot.read_text(encoding="utf-8")) == old
    assert result.generation["replacedRules"]["ruleJsonVersion"] == "2.0"
    state = rv.review_state(directory.name, directory)
    assert state["schemaVersion"] == "3.0" and state["counts"]["accepted"] == 0  # no decision is carried over
    assert len(storage.events) == 1  # and none is deleted


def test_a_bare_list_of_2_0_records_is_replaced_too(job):
    directory, _ = job
    (directory / RULE_JSON).write_text(json.dumps([{"id": "r-1", "type": "obligation"}]), encoding="utf-8")
    assert rx.plan_request(LEGAL, rx.RuleExtractionRequest(), directory)["replaced"] == [{"id": "r-1", "type": "obligation"}]


def test_a_3_0_run_can_be_reprocessed_offline_and_gives_the_same_rule_set(job):
    directory, _ = job
    result, _ = run(directory, answers_by_part())
    report = json.loads((directory / "rule_extraction_report.json").read_text(encoding="utf-8"))
    again = reprocess(report, LEGAL, result.generation)
    assert again.generation["reprocessing"]["modelCalls"] == 0
    strip = lambda d: {k: v for k, v in d.items() if k != "_generation"}  # noqa: E731
    assert strip(again.to_json_dict()) == strip(result.to_json_dict())


def test_a_stored_2_0_run_is_not_reprocessed():
    with pytest.raises(StoredRunMismatch, match="Rule JSON 2.0"):
        reprocess({"ruleJsonVersion": None, "chunks": []}, LEGAL)


def test_the_cli_has_no_version_switch_or_converter(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["convert-rules", str(tmp_path / "x.json")])
    with pytest.raises(SystemExit):
        main(["extract-rules", str(tmp_path / "x.json"), "--rule-json-version", "2.0", "--dry-run"])
    capsys.readouterr()


def test_hashes_of_a_written_3_0_job_match_the_review_module(job):
    directory, _ = job
    run(directory, answers_by_part())
    data = json.loads((directory / RULE_JSON).read_text(encoding="utf-8"))
    hashes = review.dependency_hashes(data, model.parent_map(LEGAL))
    state = rv.review_state(directory.name, directory)
    assert {k: v["dependencySha256"] for k, v in state["rules"].items()} == hashes
