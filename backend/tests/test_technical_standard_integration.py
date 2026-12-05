"""A technical standard through the API, persistence and human review.

The standard is fictional and every model answer is faked: no request reaches AWS. The review test needs
the PostgreSQL test database (see conftest) and skips without it."""

import json
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from technical_standard_synthetic import EDITION, INFORMATIVE, REQUIREMENT, RULES, FakeModel, primary, standard_legal_json
from test_rule_extraction_api import start, use, wait_for_extraction

from odos.api import app
from odos.artifact_names import RULE_JSON


@pytest.fixture(scope="module")
def legal(tmp_path_factory) -> dict:
    return standard_legal_json(tmp_path_factory.mktemp("standard"))


def test_the_api_extracts_rules_from_a_technical_standard(legal, monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test-key-not-real")
    use(monkeypatch, FakeModel(*RULES))
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=legal)):
        with TestClient(app) as client:
            job_id = wait_for(client, upload(client).json()["id"])["id"]
            assert start(client, job_id).status_code == 202
            done = wait_for_extraction(client, job_id)
            assert done["status"] == "completed", done
            saved = client.get(f"/api/jobs/{job_id}/files/{RULE_JSON}").json()
    assert len(saved["rules"]) == len(RULES) and done["counts"]["invalid"] == 0


def test_a_standard_and_its_review_are_stored_and_only_accepted_rules_are_exported(legal, db, tmp_path, monkeypatch):
    from odos.database import connect

    monkeypatch.setenv("ODOS_DATABASE_ENABLED", "1")
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test-key-not-real")
    use(monkeypatch, FakeModel(*RULES))
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=legal)):
        with TestClient(app) as client:
            job_id = wait_for(client, upload(client).json()["id"])["id"]
            assert start(client, job_id).status_code == 202
            assert wait_for_extraction(client, job_id)["status"] == "completed"
            url = f"/api/jobs/{job_id}/rule-reviews"
            state = client.get(url).json()
            rules = json.loads((tmp_path / job_id / RULE_JSON).read_text(encoding="utf-8"))["rules"]
            accepted = next(r for r in rules if primary(r) == REQUIREMENT)
            rejected = next(r for r in rules if primary(r) == INFORMATIVE)
            for record, action in ((accepted, "accept"), (rejected, "reject")):
                entry = state["rules"][record["id"]]
                response = client.post(url, json={
                    "ruleId": record["id"], "extractionId": state["extractionId"], "expectedRuleSha256": entry["ruleSha256"],
                    "expectedLastEventId": entry["lastEventId"], "action": action, "reviewer": "Test Reviewer",
                    "reason": "Informative annex" if action == "reject" else None})
                assert response.status_code == 201, response.text
            scope = state["scopes"]["scope:scope-document"]
            response = client.post(url, json={"ruleId": "scope:scope-document", "extractionId": state["extractionId"],
                                              "expectedRuleSha256": scope["ruleSha256"], "expectedLastEventId": scope["lastEventId"],
                                              "action": "accept", "reviewer": "Test Reviewer"})
            assert response.status_code == 201, response.text
            export = client.get(f"{url}/approved-export")
    assert export.status_code == 200, export.text
    assert [r["id"] for r in export.json()["rules"]] == [accepted["id"]]
    assert export.json()["document"]["version"] == EDITION
    with connect() as conn:
        stored = conn.execute("SELECT document_type, legal_json FROM documents WHERE id = %s", (job_id,)).fetchone()
    assert stored[0] == "technical_standard" and stored[1]["id"] == legal["id"]
