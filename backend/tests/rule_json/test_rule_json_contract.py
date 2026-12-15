"""The Rule JSON 3.0 contract between the backend and the frontend (contracts/rule-json-3.0/, see its README).

The backend writes `rules.json` and `review-state.json` through the real extraction and review workflow; the frontend
writes `edited-rule.json` and `frontend-ruleset.json` with its own editor and test data. Each side checks that it still
produces its files unchanged and that it accepts the other side's. The document and the model answer are invented, and
the model is a fake: no request reaches AWS.

After an intended change: `ODOS_UPDATE_CONTRACTS=1` for this file and for `frontend/src/demo/rule3Contract.test.ts`,
then review the diff of contracts/."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from test_rule_extraction_api import answer, start, use, wait_for_extraction

import odos.api
from odos.api import app
from odos.artifact_names import RULE_JSON
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.extraction import verification
from odos.rule_json.schemas import describe_schema_error, rule_set_validator

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "rule-json-3.0"
UPDATE = os.environ.get("ODOS_UPDATE_CONTRACTS") == "1"


def load(name: str):
    return json.loads((CONTRACT / name).read_text(encoding="utf-8"))


def check_produced(name: str, produced) -> None:
    """The committed file is exactly what this side produces now."""
    if UPDATE:
        (CONTRACT / name).write_text(json.dumps(produced, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert produced == load(name), f"contracts/rule-json-3.0/{name} is not what the backend produces (see the README)"


class ContractModel:
    """Answers the extraction with the committed model answer; a source check finds nothing."""

    config = BedrockConfig()

    def converse(self, system, user, **kwargs):
        if user.startswith(verification.HEADER):
            return answer(text='{"findings": []}')
        return BedrockResponse(json.dumps(load("model-answer.json"), ensure_ascii=False), "end_turn", 900, 400, 5, "m")


def without_run_facts(ruleset: dict) -> dict:
    """rules.json without what differs from run to run: the run's ID, time and durations."""
    generation = ruleset["_generation"]
    generation["runId"] = "<run>"
    generation["generatedAt"] = "2026-01-01T00:00:00+00:00"
    generation["workflow"].pop("timing")
    return ruleset


def extract(client) -> str:
    job_id = wait_for(client, upload(client).json()["id"])["id"]
    assert start(client, job_id).status_code == 202
    done = wait_for_extraction(client, job_id)
    assert done["status"] == "completed", done
    return job_id


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test-key-not-real")
    use(monkeypatch, ContractModel())
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=load("legal.json"))):
        yield


@pytest.mark.parametrize("name", ["rules.json", "frontend-ruleset.json", "edited-rule.json"])
def test_the_committed_files_are_valid_rule_json_3_0(name):
    data = load(name)
    if name == "edited-rule.json":  # one rule: checked within the rule set it was edited in
        ruleset = load("rules.json")
        data = {**ruleset, "rules": [data if r["id"] == data["id"] else r for r in ruleset["rules"]]}
    assert [describe_schema_error(e) for e in rule_set_validator().iter_errors(data)] == []


def test_the_extraction_writes_the_contract_rule_set(model, monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.setattr(odos.api.rv.repo, "latest_events", lambda document_id, extraction_id: {})
    monkeypatch.setattr(odos.api.rv.repo, "earlier_event_count", lambda document_id, extraction_id: 0)
    with TestClient(app) as client:
        job_id = extract(client)
        produced = client.get(f"/api/jobs/{job_id}/files/{RULE_JSON}").json()
    check_produced("rules.json", without_run_facts(produced))


def test_the_review_api_accepts_the_frontend_edit_and_answers_with_the_contract_state(model, db, tmp_path, monkeypatch):
    monkeypatch.setenv("ODOS_DATABASE_ENABLED", "1")
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path))
    edited = load("edited-rule.json")
    with TestClient(app) as client:
        url = f"/api/jobs/{extract(client)}/rule-reviews"

        def review(key: str, action: str, **extra):
            state = client.get(url).json()
            entry = state["scopes" if key.startswith("scope:") else "rules"][key]
            body = {"ruleId": key, "extractionId": state["extractionId"], "expectedRuleSha256": entry["ruleSha256"],
                    "expectedLastEventId": entry["lastEventId"], "action": action, "reviewer": "Contract Reviewer", **extra}
            response = client.post(url, json=body)
            assert response.status_code == 201, response.text

        review(edited["id"], "edit", editedRule=edited)
        review("scope:s-1", "accept")
        review("d-1", "accept")
        review("x-3", "reject", reason="Fictional reason of the contract test")
        state = client.get(url).json()

    state["extractionId"] = "2026-01-01T00:00:00+00:00"
    for name, placeholder in (("planSha256", "<plan>"), ("exportSha256", "<export>")):
        if state["export"].get(name):  # binds the run's extraction id (and decision times), so it differs per run
            assert len(state["export"][name]) == 64
            state["export"][name] = placeholder
    entries = [*state["rules"].values(), *state["scopes"].values()]
    order = {n: i for i, n in enumerate(sorted({e["lastEventId"] for e in entries} - {0}), start=1)}  # database sequence
    for entry in entries:
        entry["lastEventId"] = order.get(entry["lastEventId"], 0)
        if entry["at"]:
            entry["at"] = "2026-01-01T00:00:00+00:00"
    check_produced("review-state.json", state)
