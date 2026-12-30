"""SHACL validation runs over HTTP: each run and its saved report name the document they were started from, and whether its
own rules or an uploaded file were checked. No language model is configured, so no shape is generated and nothing is sent."""

import hashlib
import json
import threading
import time
from types import SimpleNamespace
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
_BUILD_ENGINES = odos.api._build_validation_engines


@pytest.fixture
def client(monkeypatch):
    for name in ("ODOS_DATABASE_ENABLED", "ODOS_STORAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(odos.api, "_build_validation_engines", lambda regenerate=False: (odos.api.UnconfiguredShaclGenerator(), None, None))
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


class _Slow:
    """A generator that waits for `go`, as for an answer of the model."""

    version = "slow"

    def __init__(self):
        self.asked, self.go = threading.Event(), threading.Event()

    def generate(self, bundle, twin):
        self.asked.set()
        self.go.wait(60)
        return odos.api.UnconfiguredShaclGenerator().generate(bundle, twin)


def _start(client, **data) -> str:
    return client.post("/api/validation/run", files={"twin_file": ("twin.json", TWIN), "rule_file": ("own.rules.json", json.dumps(RULES))},
                       data=data).json()["validationId"]


def test_a_cancelled_run_ends_without_waiting_for_the_model(client, monkeypatch):
    slow = _Slow()
    monkeypatch.setattr(odos.api, "_build_validation_engines", lambda regenerate=False: (slow, None, None))
    run_id = _start(client)
    assert slow.asked.wait(30)
    assert client.get(f"/api/validation/{run_id}").json()["progress"].startswith("0 of 1 rules checked")
    started = time.monotonic()
    assert client.post(f"/api/validation/{run_id}/cancel").json()["cancelRequested"]
    odos.api._validation_executor.submit(lambda: None).result(timeout=30)
    assert time.monotonic() - started < 5
    assert client.get(f"/api/validation/{run_id}").json()["status"] == "cancelled"
    slow.go.set()
    assert client.get("/api/validation/reports").json() == []


def test_the_server_stops_and_starts_again_during_a_run(monkeypatch):
    for name in ("ODOS_DATABASE_ENABLED", "ODOS_STORAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    slow = _Slow()
    monkeypatch.setattr(odos.api, "_build_validation_engines", lambda regenerate=False: (slow, None, None))
    with TestClient(app) as first:
        run_id = _start(first)
        assert slow.asked.wait(30)
        started = time.monotonic()
    assert time.monotonic() - started < 5
    slow.go.set()
    with TestClient(app) as second:
        assert second.get(f"/api/validation/{run_id}").json()["status"] == "cancelled"
        _run(second, rule_file=RULES)


class _Model:
    """Bedrock for several runs: it notes every question by the text of its rule, and answers those in `held` only when `go` is set."""

    def __init__(self, *_):
        self.config, self.asked, self.held, self.go, self.waiting = SimpleNamespace(model_id="m"), [], set(), threading.Event(), threading.Event()

    def converse(self, system, user, **options):
        rule = "A" if "Rule A." in str(user) + str(options.get("history")) else "B"
        number = len([a for a in self.asked if a[0] == rule])
        self.asked.append((rule, hashlib.sha256(json.dumps([system, user, options.get("history")]).encode()).hexdigest()))
        if (rule, number) in self.held:
            self.waiting.set()
            self.go.wait(60)
        return SimpleNamespace(text="This is no usable answer.", input_tokens=1, output_tokens=1)

    def of(self, rule, since=0):
        return [question for r, question in self.asked[since:] if r == rule]


@pytest.fixture
def model(client, monkeypatch):
    """The real way from the request to the client of Bedrock, with `_Model` instead of the latter."""
    monkeypatch.setattr(odos.api, "_build_validation_engines", _BUILD_ENGINES)
    monkeypatch.setattr(odos.api, "_validation_answers", odos.api.AnswerMemory())
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "not-a-key")
    fake = _Model()
    monkeypatch.setattr(odos.api, "BedrockClient", lambda *_: fake)
    yield fake
    fake.go.set()


def _named(name) -> list:
    return [{**RULES[0], "id": f"r-{name}", "classification": {**RULES[0]["classification"], "summary": f"Rule {name}."}}]


def _cancelled(client, model, name) -> None:
    """A run that is stopped while a question is on its way."""
    started = client.post("/api/validation/run", files={"twin_file": ("twin.json", TWIN), "rule_file": ("own.rules.json", json.dumps(_named(name)))})
    assert model.waiting.wait(30)
    client.post(f"/api/validation/{started.json()['validationId']}/cancel")
    odos.api._validation_executor.submit(lambda: None).result(timeout=30)
    assert client.get(f"/api/validation/{started.json()['validationId']}").json()["status"] == "cancelled"


def _late_answer(model) -> None:
    model.go.set()
    for thread in threading.enumerate():
        if thread.name.startswith("shacl-rule"):
            thread.join(30)


def test_another_run_does_not_take_the_answers_of_a_cancelled_one(client, model):
    model.held = {("A", 1)}
    _cancelled(client, model, "A")
    _late_answer(model)
    paid = model.of("A")
    assert len(paid) == 2
    _run(client, rule_file=_named("B"))
    before = len(model.asked)
    _run(client, rule_file=_named("A"))
    again = model.of("A", before)
    assert again and not set(paid) & set(again)  # it went on where the cancelled run was


def test_an_answer_that_comes_after_the_next_run_does_not_settle_the_one_after_it(client, model):
    """A rule without a usable shape gets a new chance in every run. The late answer used to be taken for a new one."""
    model.held = {("A", 0)}
    _cancelled(client, model, "A")
    _run(client, rule_file=_named("A"))
    complete = model.of("A")[1:]
    _late_answer(model)
    before = len(model.asked)
    _run(client, rule_file=_named("A"))
    assert model.of("A", before) == complete


def test_an_answer_that_comes_before_the_next_run_is_used_by_it(client, model):
    model.held = {("A", 0)}
    _cancelled(client, model, "A")
    _late_answer(model)
    _run(client, rule_file=_named("A"))
    assert len(set(model.of("A"))) == len(model.of("A"))


def test_a_validation_does_not_wait_as_long_for_an_answer_as_an_extraction(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "not-a-key")
    monkeypatch.delenv("ODOS_BEDROCK_READ_TIMEOUT_SECONDS", raising=False)
    client_of = lambda: odos.api._build_validation_engines()[0]._client  # noqa: E731
    assert client_of().config.read_timeout == odos.api.VALIDATION_READ_TIMEOUT_SECONDS
    monkeypatch.setenv("ODOS_BEDROCK_READ_TIMEOUT_SECONDS", "900")
    assert client_of().config.read_timeout == 900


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


# ── reports saved before a verdict needed a verified shape ───────────────────────────────────────────────────────────

def _finding(rule_id, status, *, n=1, **provenance) -> dict:
    return {"id": f"finding-{rule_id}-{n}", "ruleId": rule_id, "title": rule_id, "status": status, "explanation": f"{rule_id} said {status}",
            "observed": "0.5" if status == "fail" else None, "provenance": {"targetCount": 2, **provenance}}


def _check(rule_id, status) -> dict:
    return {"ruleId": rule_id, "title": rule_id, "status": status, "explanation": f"{rule_id} said {status}"}


def _save(report_id, findings, summary, entities=(), rules=(), **envelope) -> None:
    folder = odos.api._validation_reports_dir()
    report = {"schemaVersion": "1.0", "source": "evaluator", "twinName": "t.json", "ruleSourceName": "r.json", "summary": summary, "findings": findings}
    saved = {"validationId": report_id, "createdAt": "2026-12-01T10:00:00+01:00", "summary": summary, "report": report, **envelope}
    (folder / f"{report_id}.json").write_text(json.dumps(saved), encoding="utf-8")
    (folder / f"{report_id}.explorer.json").write_text(json.dumps({"twinName": "t.json", "entities": list(entities), "checkedRules": list(rules)}), encoding="utf-8")


def _summary(rules, findings, passed, failed, open_) -> dict:
    return {"totalRules": rules, "totalFindings": findings, "pass": passed, "fail": failed, "needs_data": open_, "not_applicable": 0,
            "cacheHits": 1, "llmGenerated": 2}


def test_an_old_report_shows_no_verdict_of_a_shape_that_was_never_verified(client):
    _save("old1", [_finding("good", "pass"), _finding("bad", "fail"), _finding("bad", "fail", n=2), _finding("open", "needs_data")], _summary(3, 4, 1, 1, 1),
          entities=[{"iri": "a", "status": "fail", "ruleChecks": [_check("bad", "fail"), _check("good", "pass")]},
                    {"iri": "b", "status": "pass", "ruleChecks": [_check("good", "pass")]},
                    {"iri": "c", "status": "unchecked", "ruleChecks": []}],
          rules=[{"ruleId": "good", "passCount": 700, "failCount": 0}, {"ruleId": "bad", "passCount": 0, "failCount": 2}])
    path = odos.api._validation_reports_dir() / "old1.json"
    before = path.read_bytes()

    listed = client.get("/api/validation/reports").json()[0]
    latest = client.get("/api/validation/reports/latest").json()
    saved = client.get("/api/validation/reports/old1").json()
    assert saved == latest
    for summary in (listed["summary"], saved["summary"], saved["report"]["summary"]):
        assert (summary["pass"], summary["fail"], summary["needs_data"], summary["unverifiedViolations"]) == (0, 0, 3, 1)
        assert (summary["totalRules"], summary["cacheHits"], summary["llmGenerated"]) == (3, 1, 2)
    assert saved["report"]["verdictsWithheld"] is True
    good, bad, *_ = saved["report"]["findings"]
    assert good["status"] == bad["status"] == "needs_data"
    assert good["explanation"] != "good said pass" and good["provenance"]["unverifiedViolation"] is False
    assert (bad["observed"], bad["explanation"], bad["provenance"]["unverifiedViolation"]) == ("0.5", "bad said fail", True)  # still visible

    explorer = client.get("/api/validation/reports/old1/explorer").json()
    assert [(e["iri"], e["status"], e["unverifiedViolation"]) for e in explorer["entities"]] == [
        ("a", "needs_data", True), ("b", "needs_data", False), ("c", "unchecked", False)]
    assert {c["status"] for e in explorer["entities"] for c in e["ruleChecks"]} == {"needs_data"}
    assert [(r["passCount"], r["failCount"], r["openCount"]) for r in explorer["checkedRules"]] == [(0, 0, 700), (0, 0, 2)]
    assert path.read_bytes() == before  # the file stays as it was saved


def test_a_report_of_verified_shapes_and_another_engines_report_stay_as_they_are(client):
    entities = [{"iri": "a", "status": "pass", "unverifiedViolation": False, "ruleChecks": [_check("good", "pass")]}]
    rules = [{"ruleId": "good", "passCount": 1, "failCount": 0, "openCount": 0}]
    _save("new1", [_finding("good", "pass", shapeVerified=True), _finding("bad", "fail", shapeVerified=True)], _summary(2, 2, 1, 1, 0), entities, rules)
    _save("other1", [_finding("good", "pass"), _finding("bad", "fail")], _summary(2, 2, 1, 1, 0), engine="ruml")
    for report_id in ("new1", "other1"):
        saved = json.loads((odos.api._validation_reports_dir() / f"{report_id}.json").read_text(encoding="utf-8"))
        assert client.get(f"/api/validation/reports/{report_id}").json() == saved
    assert client.get("/api/validation/reports/new1/explorer").json()["entities"] == entities
    assert client.get("/api/validation/reports/new1/explorer").json()["checkedRules"] == rules


def test_without_its_report_an_explorer_snapshot_confirms_nothing(client):
    _save("lone1", [], {}, [{"iri": "a", "status": "pass", "ruleChecks": [_check("good", "pass")]}])
    (odos.api._validation_reports_dir() / "lone1.json").unlink()
    assert [e["status"] for e in client.get("/api/validation/reports/lone1/explorer").json()["entities"]] == ["needs_data"]
