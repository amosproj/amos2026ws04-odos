"""SHACL validation runs over HTTP: each run and its saved report name the document they were started from, and whether its
own rules or an uploaded file were checked. No language model is configured, so no shape is generated and nothing is sent."""

import json
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient

import odos.api
from odos.api import app
from odos.artifact_names import RULE_JSON

TWIN = json.dumps({"@context": {"ex": "http://example.org/twin#"}, "@graph": [{"@id": "ex:w1", "@type": "ex:Window"}]})
RULES = [{"schemaVersion": "2.0", "id": "r-1", "source": {"documentId": "d", "citation": "§ 1", "elements": []},
          "classification": {"type": "obligation", "normativeCategory": "substantive", "summary": "Fictional rule."},
          "applicability": {"targets": [{"entity": "Fenster", "entityType": "window"}]},
          "requirements": [{"kind": "numeric", "fact": "clear_width", "operator": ">=", "value": 0.9, "unit": "m"}],
          "review": {"status": "approved", "machineCheckable": True}}]


@pytest.fixture
def client(monkeypatch):
    for name in ("ODOS_DATABASE_ENABLED", "ODOS_STORAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(odos.api, "_build_validation_engines", lambda: (odos.api.UnconfiguredShaclGenerator(), None))
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline()), TestClient(app) as test_client:
        yield test_client


def _document(client, rules=RULES) -> str:
    job_id = wait_for(client, upload(client).json()["id"])["id"]
    if rules is not None:
        (odos.api._storage / job_id / RULE_JSON).write_text(json.dumps(rules), encoding="utf-8")
    return job_id


def _run(client, job_id=None, rule_file=None) -> dict:
    files = {"twin_file": ("twin.json", TWIN)} | ({"rule_file": ("own.rules.json", json.dumps(rule_file))} if rule_file else {})
    started = client.post("/api/validation/run", files=files, data={"job_id": job_id} if job_id else {})
    assert started.status_code == 202, started.text
    odos.api._validation_executor.submit(lambda: None).result(timeout=30)  # one worker: the run before it is done
    run = client.get(f"/api/validation/{started.json()['validationId']}").json()
    assert run["status"] == "completed", run["error"]
    return run


def test_a_run_and_its_saved_report_name_their_document_and_rules(client):
    first, second = _document(client), _document(client)
    own = _run(client, first)
    uploaded = _run(client, second, rule_file=RULES)
    alone = _run(client, rule_file=RULES)
    expected = {own["validationId"]: (first, False), uploaded["validationId"]: (second, True), alone["validationId"]: (None, True)}
    for run in (own, uploaded, alone):
        assert (run["jobId"], run["rulesUploaded"]) == expected[run["validationId"]]
        saved = client.get(f"/api/validation/reports/{run['validationId']}").json()
        assert (saved["jobId"], saved["rulesUploaded"]) == expected[run["validationId"]]
    listed = {r["validationId"]: (r["jobId"], r["rulesUploaded"]) for r in client.get("/api/validation/reports").json()}
    assert listed == expected
    assert uploaded["ruleSourceName"] == "own.rules.json"  # with a file, the document's own rules are not read


def test_a_report_saved_before_this_was_recorded_is_still_listed(client):
    run = _run(client, _document(client))
    path = odos.api._validation_reports_dir() / f"{run['validationId']}.json"
    old = {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if k not in ("jobId", "rulesUploaded")}
    path.write_text(json.dumps(old), encoding="utf-8")
    (listed,) = client.get("/api/validation/reports").json()
    assert (listed["jobId"], listed["rulesUploaded"]) == (None, False)


def test_a_document_without_rules_needs_a_rule_file(client):
    job_id = _document(client, rules=None)
    refused = client.post("/api/validation/run", files={"twin_file": ("twin.json", TWIN)}, data={"job_id": job_id})
    assert refused.status_code == 404
    assert _run(client, job_id, rule_file=RULES)["jobId"] == job_id
