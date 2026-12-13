"""The RUML validation API (`/api/ruml`, phase 5): engine states, input checks, asynchronous runs, per-rule outcomes,
failures, a document's approved or draft rules as the rule source, and the inconclusive outcome. Fictional data only (FTS-1, validation-test-suite 03).

Most tests run the router with a fake engine (it replays consistent node statuses and evaluates nothing); the last test
compares the API's result with the pipeline's own on the REAL engine (skipped without one; FAILS with
ODOS_RUML_ENGINE_TESTS=required)."""

from __future__ import annotations

from test_rule_reviews import ID1, ID2, edited, reviewed  # noqa: F401 (reviewed: fixture)

import copy
import json
import os
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import odos.api
from odos.artifact_names import RULE_JSON
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.engine import ENV_BINARY, parse_response
from odos.validation.ruml.errors import EngineTimeout, EngineUnavailable
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.router import create_router
from odos.validation.ruml.service import RumlInputError, RumlRunner
import pytest

from .canned import consistent_statuses
from .conftest import SPEC_RULES, TWIN_03, bundle
from .test_ruml_mapping import FTS_MAPPING, FTS_ONTOLOGY


REQUIRED = os.environ.get("ODOS_RUML_ENGINE_TESTS") == "required"


SPEC = json.loads(SPEC_RULES.read_text(encoding="utf-8"))


MAPPING = json.loads(FTS_MAPPING.read_text(encoding="utf-8"))


CLOCK = "2026-12-10T12:00:00Z"


ROBOT_RULES = bundle("robot")["rules"]


class FakeEngine:
    """Answers every request of every rule with consistent statuses: `plan[rule id]` where given, else all leaves true.
    `reject` (rule ids): answered as an invalid document; `fail`: raised on the first call."""

    def __init__(self, plan=None, reject=(), fail: Exception | None = None, provenance: dict | None = None):
        self.plan, self.reject, self.fail, self._prov = plan or {}, set(reject), fail, provenance
        self.binding = compile_mapping(copy.deepcopy(MAPPING))
        self.clock = None
        self.calls = 0

    def evaluate(self, requests):
        self.calls += 1
        if self.fail:
            raise self.fail
        out = []
        for r in requests:
            rule_id = r.case_id.split("@", 1)[0]
            conv = convert_rule(SPEC, rule_id, realisations=self.binding.realisations())
            scopes = {p: "true" for p, n in conv.nodes.items() if n.role.startswith("scope:")}
            statuses = consistent_statuses(conv, {**scopes, **self.plan.get(rule_id, {})})
            valid = rule_id not in self.reject
            data = {"caseId": r.case_id, "op": "evaluate", "valid": valid, "error": None, "inputIssues": [],
                    "issues": [] if valid else [{"severity": "error", "rule": "NODE-06", "path": "/rulemap", "message": "x"}],
                    "status": statuses.get("1") if valid else None,
                    "result": {"$format": "RUML-Result", "evaluation": {"mode": "complete", "results": {
                        p: {"status": s, "reason": "fake"} for p, s in statuses.items()}}} if valid else None}
            out.append(parse_response(json.dumps(data), r.case_id))
        return out


class WithProvenance(FakeEngine):
    def provenance(self):
        return {"status": "unverified", "reason": "test double", "binarySha256": "0" * 64}


def _approved_spec() -> bytes:
    approved = copy.deepcopy(SPEC)
    for rule in approved["rules"]:
        rule["review"] = {"status": "approved"}
    return json.dumps(approved).encode()


class Jobs:
    """The application's way to read a document's rules, as the router is given it: every call is recorded, so a test can
    see that the draft rules were never read when the approved ones were asked for."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def __call__(self, job_id: str, rule_set: str, acknowledge: str | None = None):
        self.calls.append((job_id, rule_set))
        if job_id == "with-rules":
            return (_approved_spec(), "fts1.approved.rules.json") if rule_set == "approved" else (SPEC_RULES.read_bytes(), "fts1.draft.rules.json")
        if job_id == "nothing-accepted" and rule_set == "approved":
            return json.dumps({**SPEC, "rules": []}).encode(), "fts1.approved.rules.json"
        if job_id == "blocked" and rule_set == "approved":
            raise RumlInputError("approved_export_blocked", "The approved rules of this document cannot be exported yet.",
                                 issues=[{"severity": "error", "where": "r-1", "message": "not self-contained"}])
        if job_id in ("nothing-accepted", "blocked"):
            return SPEC_RULES.read_bytes(), "fts1.draft.rules.json"
        raise HTTPException(409, "This document has no extracted rules.")


def client_for(factory, jobs=None) -> TestClient:
    app = FastAPI()
    app.include_router(create_router(jobs or Jobs(), RumlRunner(factory)))
    return TestClient(app)


def files(rules=True, twin=True, mapping=True, schema=False, mapping_data=None, rules_data=None, twin_data=None):
    out = {}
    if rules:
        out["rules"] = ("fts1.rules.json", rules_data if rules_data is not None else SPEC_RULES.read_bytes(), "application/json")
    if twin:
        out["twin"] = ("twin03.json", twin_data if twin_data is not None else TWIN_03.read_bytes(), "application/json")
    if mapping:
        body = mapping_data if mapping_data is not None else FTS_MAPPING.read_bytes()
        out["mapping"] = ("fts1-twin03.mapping.json", body if isinstance(body, bytes) else json.dumps(body).encode(), "application/json")
    if schema:
        out["twinSchema"] = ("ontology.json", FTS_ONTOLOGY.read_bytes(), "application/json")
    return out


def finished(client, run_id: str) -> dict:
    for _ in range(1000):
        run = client.get(f"/api/ruml/validations/{run_id}").json()
        if run["status"] in ("completed", "failed"):
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not finish: {run}")


def test_the_standard_odos_api_reports_the_engine_as_disabled(monkeypatch):
    monkeypatch.delenv(ENV_BINARY, raising=False)
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    with TestClient(odos.api.app) as client:
        status = client.get("/api/ruml/status").json()
        assert status["experimental"] is True and status["engine"]["state"] == "disabled"
        res = client.post("/api/ruml/validations", files=files())
        assert res.status_code == 503 and res.headers["X-ODOS-Error"] == "engine_disabled"
        assert res.json()["code"] == "engine_disabled" and "not enabled" in res.json()["detail"]


def test_a_configured_engine_that_is_missing_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_BINARY, str(tmp_path / "no-such-ruml-cli"))
    monkeypatch.delenv("ODOS_RUML_REQUIRE_PROVENANCE", raising=False)
    client = client_for(RumlRunner().engine_factory)
    state = client.get("/api/ruml/status").json()["engine"]
    assert state["state"] == "unavailable" and "does not exist" in state["reason"]
    res = client.post("/api/ruml/validations", files=files())
    assert res.status_code == 503 and res.json()["code"] == "engine_unavailable"
    assert client.get("/api/ruml/validations").json() == []  # nothing was queued


def test_an_engine_that_cannot_be_built_is_unavailable():
    def broken():
        raise EngineUnavailable("ODOS_RUML_CLI_TIMEOUT='x' is not a number")

    client = client_for(broken)
    assert client.get("/api/ruml/status").json()["engine"]["state"] == "unavailable"
    assert client.post("/api/ruml/validations", files=files()).status_code == 503


def test_check_summarises_the_inputs_and_the_withheld_mapping_entries():
    client = client_for(lambda: (_ for _ in ()).throw(EngineUnavailable("disabled")))  # check never needs the engine
    res = client.post("/api/ruml/check", files=files(schema=True))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ruleSource"]["rules"] == len(SPEC["rules"]) and body["ruleSource"]["kind"] == "upload"
    assert body["twin"]["objects"] == len(json.loads(TWIN_03.read_text(encoding="utf-8")))
    mapping = body["mapping"]
    assert mapping["id"] == MAPPING["id"]
    # the open assumptions A-4 and A-5 withhold what rests on them; nothing of them is confirmed here
    assert mapping["assumptions"]["A-4"]["status"] == "open" and mapping["assumptions"]["A-5"]["status"] == "open"
    assert mapping["unconfirmed"]["edge.platform_height"] == "open assumption A-4"
    assert mapping["unconfirmed"]["edge.guard_assigned"] == "open assumption A-5"
    assert body["schema"]["name"] == "ontology.json"
    assert all(i["severity"] == "warning" for i in mapping["issues"])


def test_without_a_schema_the_mapping_is_flagged_as_not_checked_against_it():
    client = client_for(FakeEngine)
    issues = client.post("/api/ruml/check", files=files()).json()["mapping"]["issues"]
    assert any("No twin schema" in i["message"] for i in issues)


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"mapping": False}, "missing_mapping"),
    ({"twin": False}, "missing_twin"),
    ({"rules": False}, "invalid_request"),
    ({"mapping_data": b"{not json"}, "invalid_mapping"),
    ({"mapping_data": {"mappingFormat": "sssom"}}, "invalid_mapping"),
    ({"mapping_data": {**MAPPING, "entities": {"guard": {"classes": "Guardrail"}}}}, "invalid_mapping"),
    ({"rules_data": b"[]"}, "invalid_rules"),
    ({"rules_data": json.dumps({"schemaVersion": "3.0", "rules": [{"id": "x"}]}).encode()}, "invalid_rules"),
    ({"rules_data": json.dumps([{"schemaVersion": "2.0", "id": "r1"}]).encode()}, "invalid_rules"),
    ({"twin_data": b'{"@id": "x"}'}, "invalid_twin"),
    ({"twin_data": b'[{"name": "no id"}]'}, "invalid_twin"),
])
def test_unusable_inputs_are_refused_before_anything_runs(kwargs, code):
    engine = FakeEngine()
    client = client_for(lambda: engine)
    for endpoint in ("/api/ruml/check", "/api/ruml/validations"):
        res = client.post(endpoint, files=files(**kwargs))
        assert res.status_code == 422, res.text
        assert res.json()["code"] == code and res.headers["X-ODOS-Error"] == code
    assert engine.calls == 0 and client.get("/api/ruml/validations").json() == []


def test_schema_errors_of_the_rule_set_are_listed():
    bad = copy.deepcopy(SPEC)
    bad["rules"][0]["modality"] = "perhaps"
    body = client_for(FakeEngine).post("/api/ruml/check", files=files(rules_data=json.dumps(bad).encode())).json()
    assert body["code"] == "invalid_rules" and body["issues"] and body["issues"][0]["where"].startswith("/rules/0")


def test_a_mapping_that_does_not_fit_the_schema_is_refused_with_its_issues():
    mapping = copy.deepcopy(MAPPING)
    mapping["entities"]["guard"]["classes"] = ["NoSuchClass"]
    res = client_for(FakeEngine).post("/api/ruml/check", files={**files(mapping_data=mapping, schema=True)})
    assert res.status_code == 422 and res.json()["code"] == "invalid_mapping"
    assert any(i["severity"] == "error" and "NoSuchClass" in i["message"] for i in res.json()["issues"])


def test_both_or_neither_rule_source_is_refused():
    client = client_for(FakeEngine)
    res = client.post("/api/ruml/check", data={"rulesJobId": "with-rules"}, files=files())
    assert res.status_code == 422 and res.json()["code"] == "invalid_request"


def test_unknown_rule_ids_and_bad_reference_times_are_refused():
    client = client_for(FakeEngine)
    res = client.post("/api/ruml/validations", data={"ruleIds": "r-5.2.2,r-nope"}, files=files())
    assert res.status_code == 422 and "r-nope" in res.json()["detail"]
    res = client.post("/api/ruml/validations", data={"clock": "tomorrow"}, files=files())
    assert res.status_code == 422 and res.json()["code"] == "invalid_request"


def test_a_run_reports_progress_and_a_complete_auditable_result():
    engine = WithProvenance()
    client = client_for(lambda: engine)
    res = client.post("/api/ruml/validations", data={"clock": CLOCK}, files=files())
    assert res.status_code == 202, res.text
    run = res.json()
    assert run["status"] in ("queued", "running", "completed") and run["experimental"] is True
    assert run["progress"]["total"] == len(SPEC["rules"])
    run = finished(client, run["id"])
    assert run["status"] == "completed" and run["error"] is None
    assert run["progress"] == {"done": len(SPEC["rules"]), "total": len(SPEC["rules"]), "currentRule": None}
    assert run["clock"] == CLOCK and engine.clock == CLOCK
    assert run["engine"]["status"] == "unverified" and run["engine"]["binarySha256"] == "0" * 64

    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    records, findings, rules = result["records"], result["report"]["findings"], result["rules"]
    assert [r["ruleId"] for r in rules] == [r["id"] for r in SPEC["rules"]]
    assert sum(run["counts"].values()) == len(records)
    # the report is exactly the records with a status of the shared contract; advisory ones stay in the records
    assert sorted(f["id"] for f in findings) == sorted(f"ruml:{r['ruleId']}:{r['objectId']}" for r in records
                                                         if r["validationStatus"] is not None)
    by_rule = {r["id"]: r for r in SPEC["rules"]}
    for f in findings:
        assert f["citation"] == ", ".join(by_rule[f["ruleId"]]["src"])  # source reference of the rule
        assert f["provenance"]["focusNodeIri"]  # the twin object
    evaluated = [r for r in records if r["engineResponseSha256"]]
    assert evaluated and all(r["engine"]["binarySha256"] == "0" * 64 and r["mappingId"] == MAPPING["id"] for r in evaluated)
    assert {o["outcome"] for o in rules} <= {"evaluated", "not_evaluated", "unmapped_subject", "unconfirmed_mapping", "no_twin_objects"}
    counted = run["rules"]
    assert counted["total"] == len(rules) == len(SPEC["rules"]) and counted["evaluated"] == sum(o["outcome"] == "evaluated" for o in rules)
    assert counted["evaluated"] > 0 and run["conclusion"] == "conclusive" and run["conclusionReason"] is None
    assert counted["total"] == sum(v for k, v in counted.items() if k != "total")  # every rule is counted once
    summary = result["report"]["summary"]
    assert summary["totalFindings"] == len(findings)
    assert client.get("/api/ruml/validations").json()[0]["id"] == run["id"]


def test_unsupported_rules_are_reported_as_not_evaluated_never_as_pass():
    rules = copy.deepcopy(SPEC)
    target = next(r for r in rules["rules"] if r["id"] == "r-5.2.2")
    target["require"] = {"op": "/", "args": [{"fact": "stair.rise"}, {"fact": "stair.rise"}]}  # division by a measured value
    client = client_for(FakeEngine)
    res = client.post("/api/ruml/validations", data={"ruleIds": "r-5.2.2"}, files=files(rules_data=json.dumps(rules).encode()))
    assert res.status_code == 202, res.text  # schema-valid Rule JSON the converter cannot express
    run = finished(client, res.json()["id"])
    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    assert result["rules"][0]["outcome"] == "not_evaluated" and result["rules"][0]["unsupported"]
    assert all(f["status"] == "needs_data" and f["explanation"].startswith("Needs review") for f in result["report"]["findings"])


def test_a_rule_whose_document_the_engine_rejects_is_an_error_of_that_rule_only():
    client = client_for(lambda: FakeEngine(reject={"r-5.2.2"}))
    run = finished(client, client.post("/api/ruml/validations", files=files()).json()["id"])
    assert run["status"] == "completed"
    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    rejected = next(o for o in result["rules"] if o["ruleId"] == "r-5.2.2")
    assert rejected["outcome"] == "error" and rejected["error"]["code"] == "DocumentRejected"
    assert not [f for f in result["report"]["findings"] if f["ruleId"] == "r-5.2.2"]
    assert any(o["outcome"] == "evaluated" for o in result["rules"])


def test_an_engine_failure_fails_the_whole_run_without_a_result():
    client = client_for(lambda: FakeEngine(fail=EngineTimeout("RUML engine did not answer within 60 s")))
    run = finished(client, client.post("/api/ruml/validations", files=files()).json()["id"])
    assert run["status"] == "failed" and run["error"]["code"] == "engine_EngineTimeout" and run["counts"] is None
    res = client.get(f"/api/ruml/validations/{run['id']}/result")
    assert res.status_code == 409 and res.json()["code"] == "run_failed" and "did not answer" in res.json()["detail"]


def test_unconfirmed_entries_never_decide():
    """Every mapping entry proposed instead of confirmed: nothing is read from the twin, so no object is decided --
    even an engine that would answer `true` everywhere is never asked about an object whose class is unconfirmed."""
    mapping = copy.deepcopy(MAPPING)
    for section in ("entities", "facts", "evidence", "actions"):
        for entry in (mapping.get(section) or {}).values():
            entry["mapping"]["status"] = "proposed"
            entry["mapping"].pop("review", None)
    engine = FakeEngine()
    client = client_for(lambda: engine)
    check = client.post("/api/ruml/check", files=files(mapping_data=mapping)).json()
    assert check["mapping"]["confirmedFacts"] == 0 and check["mapping"]["unconfirmedTypes"]
    run = finished(client, client.post("/api/ruml/validations", files=files(mapping_data=mapping)).json()["id"])
    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    assert result["report"]["findings"] and all(f["status"] == "needs_data" for f in result["report"]["findings"])
    assert result["report"]["summary"]["pass"] == 0 and result["report"]["summary"]["fail"] == 0


def test_source_references_as_objects_are_read_like_the_converter_reads_them():
    """Extracted Rule JSON 3.0 cites `{"element", "role"}` objects (the fixture cites strings): the run completes and the
    findings cite the element ids."""
    rules = copy.deepcopy(SPEC)
    for rule in rules["rules"]:
        rule["src"] = [{"element": e, "role": "primary"} if i == 0 else {"element": e} for i, e in enumerate(rule.get("src") or [])]
    client = client_for(FakeEngine)
    run = finished(client, client.post("/api/ruml/validations", files=files(rules_data=json.dumps(rules).encode())).json()["id"])
    assert run["status"] == "completed", run
    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    by_rule = {r["id"]: r for r in SPEC["rules"]}
    assert all(o["src"] == by_rule[o["ruleId"]].get("src", []) for o in result["rules"])
    assert all(f["citation"] == ", ".join(by_rule[f["ruleId"]]["src"]) for f in result["report"]["findings"])


def test_unknown_runs_and_unfinished_results():
    client = client_for(FakeEngine)
    assert client.get("/api/ruml/validations/nope").status_code == 404
    assert client.get("/api/ruml/validations/nope/result").status_code == 404


def test_a_documents_rules_are_its_approved_rules_unless_drafts_are_asked_for():
    jobs = Jobs()
    client = client_for(FakeEngine, jobs)
    default = client.post("/api/ruml/check", data={"rulesJobId": "with-rules"}, files=files(rules=False)).json()
    assert jobs.calls == [("with-rules", "approved")]  # the default reads the approved rules only
    assert default["ruleSource"]["ruleSet"] == "approved" and default["ruleSource"]["kind"] == "job"
    assert default["ruleSource"]["review"] == {"approved": len(SPEC["rules"]), "reviewed": 0, "draft": 0, "unrecorded": 0}

    draft = client.post("/api/ruml/check", data={"rulesJobId": "with-rules", "ruleSet": "draft"}, files=files(rules=False)).json()
    assert jobs.calls[-1] == ("with-rules", "draft")
    assert draft["ruleSource"]["ruleSet"] == "draft" and draft["ruleSource"]["name"] == "fts1.draft.rules.json"
    assert draft["ruleSource"]["review"] == {"approved": 0, "reviewed": 0, "draft": 1, "unrecorded": len(SPEC["rules"]) - 1}


def test_a_failing_approved_export_is_an_error_and_never_a_fallback_to_drafts():
    jobs = Jobs()
    client = client_for(FakeEngine, jobs)
    blocked = client.post("/api/ruml/validations", data={"rulesJobId": "blocked"}, files=files(rules=False))
    assert blocked.status_code == 422 and blocked.json()["code"] == "approved_export_blocked"
    assert blocked.json()["issues"][0]["where"] == "r-1"
    nothing = client.post("/api/ruml/check", data={"rulesJobId": "nothing-accepted"}, files=files(rules=False))
    assert nothing.status_code == 422 and nothing.json()["code"] == "no_approved_rules" and "draft" in nothing.json()["detail"]
    assert {rule_set for _, rule_set in jobs.calls} == {"approved"}  # the drafts were never read
    assert client.get("/api/ruml/validations").json() == []  # and no run was started


def test_rule_set_choices_are_checked():
    client = client_for(FakeEngine)
    for data in ({"ruleSet": "draft"}, {"ruleSet": "approved"}):  # an uploaded file is not a document's rule set
        res = client.post("/api/ruml/check", data=data, files=files())
        assert res.status_code == 422 and res.json()["code"] == "invalid_request"
    res = client.post("/api/ruml/check", data={"rulesJobId": "with-rules", "ruleSet": "all"}, files=files(rules=False))
    assert res.status_code == 422 and res.json()["code"] == "invalid_request"


def test_an_uploaded_rule_file_reports_the_review_state_of_its_rules():
    body = client_for(FakeEngine).post("/api/ruml/check", files=files()).json()
    assert body["ruleSource"]["ruleSet"] == "upload" and body["ruleSource"]["kind"] == "upload"
    assert body["ruleSource"]["review"] == {"approved": 0, "reviewed": 0, "draft": 1, "unrecorded": len(SPEC["rules"]) - 1}


def test_each_rule_reports_its_own_review_state_and_ambiguities():
    client = client_for(FakeEngine)
    run = finished(client, client.post("/api/ruml/validations", files=files()).json()["id"])
    rules = {r["ruleId"]: r for r in client.get(f"/api/ruml/validations/{run['id']}/result").json()["rules"]}
    assert rules["r-9.2.1"]["reviewStatus"] == "draft" and any("Ambiguity:" in n for n in rules["r-9.2.1"]["notes"])
    assert rules["r-5.2.2"]["reviewStatus"] is None and rules["r-5.2.2"]["notes"] == []


def test_the_real_api_reads_draft_rules_only_on_request_and_needs_the_database_for_approved_ones(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    with TestClient(odos.api.app) as client:
        job_id = uuid.uuid4().hex
        odos.api._jobs[job_id] = odos.api.Job(id=job_id, filename="fts1.pdf", status="completed")
        (odos.api._storage / job_id).mkdir()
        try:
            draft = {"rulesJobId": job_id, "ruleSet": "draft"}
            no_rules = client.post("/api/ruml/check", data=draft, files=files(rules=False))
            assert no_rules.status_code == 409 and "no extracted rules" in no_rules.json()["detail"]
            (odos.api._storage / job_id / RULE_JSON).write_text(json.dumps({**SPEC, "_generation": {"note": "fixture"}}), encoding="utf-8")
            body = client.post("/api/ruml/check", data=draft, files=files(rules=False)).json()
            assert body["ruleSource"] | {"sha256": None} == {
                "kind": "job", "name": "fts1.draft.rules.json", "jobId": job_id, "sha256": None, "ruleSet": "draft",
                "review": {"approved": 0, "reviewed": 0, "draft": 1, "unrecorded": len(SPEC["rules"]) - 1},
                "rules": len(SPEC["rules"]), "document": SPEC["document"]["id"]}
            # without a database there is no review, so no approved rules: an error, not the drafts
            approved = client.post("/api/ruml/check", data={"rulesJobId": job_id}, files=files(rules=False))
            assert approved.status_code == 503 and "database" in approved.json()["detail"].lower()
            assert client.post("/api/ruml/check", data={"rulesJobId": "unknown", "ruleSet": "draft"}, files=files(rules=False)).status_code == 404
        finally:
            odos.api._jobs.pop(job_id, None)


def _run(client, ids: str, **file_args) -> tuple[dict, dict]:
    started = client.post("/api/ruml/validations", data={"ruleIds": ids}, files=files(**file_args))
    assert started.status_code == 202, started.text
    run = finished(client, started.json()["id"])
    return run, client.get(f"/api/ruml/validations/{run['id']}/result").json()


def _inconclusive(run: dict, result: dict, outcome: str, counter: str) -> None:
    assert run["status"] == "completed" and run["conclusion"] == "inconclusive"
    assert run["rules"]["evaluated"] == 0 and run["rules"][counter] == 1 and run["rules"]["total"] == 1
    assert [r["outcome"] for r in result["rules"]] == [outcome]
    assert "No rule was evaluated" in run["conclusionReason"] and "not a compliance result" in run["conclusionReason"]
    assert not any(f["status"] == "pass" for f in result["report"]["findings"])  # nothing here may read as compliant


def test_a_rule_the_converter_does_not_support_is_not_evaluated_and_the_run_is_inconclusive():
    run, result = _run(client_for(FakeEngine), "d-6.1.3")
    _inconclusive(run, result, "not_evaluated", "notEvaluated")
    assert "do not support" in run["conclusionReason"] or "does not support" in run["conclusionReason"]


def test_a_subject_the_mapping_does_not_cover_is_unmapped_and_the_run_is_inconclusive():
    robot = (ROBOT_RULES.read_bytes())  # rules about robot cells, checked against the FTS-1 mapping: nothing of it applies
    run, result = _run(client_for(FakeEngine), "t-estop-count", rules_data=robot)
    _inconclusive(run, result, "unmapped_subject", "unmappedSubject")
    assert "mapping does not cover" in run["conclusionReason"]


def test_a_subject_without_twin_objects_is_its_own_outcome():
    twin = [o for o in json.loads(TWIN_03.read_bytes()) if o["@type"] != "ModelStair"]  # the twin has no stair at all
    run, result = _run(client_for(FakeEngine), "r-5.2.2", twin_data=json.dumps(twin).encode())
    _inconclusive(run, result, "no_twin_objects", "noTwinObjects")
    assert "no object of their subject" in run["conclusionReason"]


def test_a_subject_with_an_unconfirmed_mapping_is_withheld_and_the_run_is_inconclusive():
    mapping = copy.deepcopy(MAPPING)
    mapping["entities"]["stair"]["mapping"]["status"] = "proposed"  # a suggestion: it never decides
    run, result = _run(client_for(FakeEngine), "r-5.2.2", mapping_data=mapping)
    _inconclusive(run, result, "unconfirmed_mapping", "unconfirmedMapping")
    assert {f["status"] for f in result["report"]["findings"]} == {"needs_data"}


def test_a_run_that_evaluates_a_rule_is_conclusive():
    run, result = _run(client_for(FakeEngine), "r-5.2.2")
    assert run["conclusion"] == "conclusive" and run["rules"]["evaluated"] == 1 and run["conclusionReason"] is None
    assert [r["outcome"] for r in result["rules"]] == ["evaluated"]


def test_the_api_result_is_the_pipeline_result_on_the_real_engine():
    """Through the API with the real engine: every record equals the one the pipeline gives for the same rule, twin,
    mapping and reference time (same status, deciding node, engine response hash)."""
    from odos.validation.ruml.binding import load_twin
    from odos.validation.ruml.engine import RumlCliEngine
    from odos.validation.ruml.pipeline import run_ruml_validation

    engine = RumlCliEngine(clock=CLOCK, timeout_s=600)
    try:
        engine.provenance()
    except EngineUnavailable as exc:
        if REQUIRED:
            raise
        pytest.skip(f"no RUML engine configured ({exc})")
    client = client_for(lambda: RumlCliEngine(timeout_s=600))
    run = finished(client, client.post("/api/ruml/validations", data={"clock": CLOCK}, files=files(schema=True)).json()["id"])
    assert run["status"] == "completed", run
    result = client.get(f"/api/ruml/validations/{run['id']}/result").json()
    twin, binding = load_twin(TWIN_03), compile_mapping(copy.deepcopy(MAPPING))
    expected = []
    for rule in SPEC["rules"]:
        expected += run_ruml_validation(SPEC, rule["id"], twin, binding, engine, twin_name="t", rule_source_name="s").records
    key = lambda r: (r["ruleId"], r["objectId"])  # noqa: E731
    got = sorted(result["records"], key=key)
    want = sorted((r.model_dump(mode="json") for r in expected), key=key)
    assert [(r["ruleId"], r["objectId"], r["status"], r["decidingNodePath"], r["engineResponseSha256"]) for r in got] == \
           [(r["ruleId"], r["objectId"], r["status"], r["decidingNodePath"], r["engineResponseSha256"]) for r in want]
    assert run["engine"]["binarySha256"] == engine.provenance()["binarySha256"]


def check(review, **data):
    body = {"rulesJobId": review.job_id, **data}
    return review.client.post("/api/ruml/check", data=body, files=files(rules=False))


def test_by_default_only_accepted_rules_are_validated_and_pending_ones_are_not(reviewed):  # noqa: F811
    nothing = check(reviewed)
    assert nothing.status_code == 422 and nothing.json()["code"] in ("no_approved_rules", "approved_export_blocked")
    assert "draft" in nothing.json()["detail"].lower()  # it points at the explicit option; it does not use it

    assert reviewed.post(ID1, "accept").status_code == 201
    source = check(reviewed).json()["ruleSource"]
    assert source["ruleSet"] == "approved" and source["rules"] == 1 and source["name"].endswith(".approved.rules.json")
    assert source["review"] == {"approved": 1, "reviewed": 0, "draft": 0, "unrecorded": 0}  # ID2 is pending: left out


def test_rejected_rules_are_left_out_and_drafts_need_the_explicit_option(reviewed):  # noqa: F811
    assert reviewed.post(ID1, "accept").status_code == 201
    assert reviewed.post(ID2, "reject", reason="not a rule").status_code == 201
    assert check(reviewed).json()["ruleSource"]["rules"] == 1

    draft = check(reviewed, ruleSet="draft").json()["ruleSource"]
    assert draft["ruleSet"] == "draft" and draft["rules"] == 2  # as extracted: both, whatever was decided
    assert draft["review"]["approved"] == 0 and draft["review"]["draft"] == 2


def test_an_accepted_edit_is_what_gets_validated(reviewed):  # noqa: F811
    new = edited(reviewed, **{"text": "Gebäude halten mindestens 4 m Abstand.", "require.args.1.value": 4})
    assert reviewed.post(ID1, "edit", editedRule=new).status_code == 201
    assert check(reviewed).status_code == 422  # an edit returns the rule to pending: still nothing approved
    assert reviewed.post(ID1, "accept").status_code == 201

    exported = reviewed.client.get(f"{reviewed.url}/approved-export").json()["rules"][0]
    assert exported["text"] == "Gebäude halten mindestens 4 m Abstand."  # what the RUML run reads is this very export
    assert check(reviewed).json()["ruleSource"]["rules"] == 1
    assert reviewed.unchanged()  # RUML never modifies rules.json or the review


def test_a_run_never_falls_back_to_drafts_when_nothing_is_approved(reviewed):  # noqa: F811
    res = reviewed.client.post("/api/ruml/validations", data={"rulesJobId": reviewed.job_id}, files=files(rules=False))
    assert res.status_code in (422, 503), res.text  # refused (or no engine in this test): no run on the drafts
    assert res.json().get("code") in ("no_approved_rules", "approved_export_blocked", "engine_disabled", "engine_unavailable")
    assert reviewed.client.get("/api/ruml/validations").json() == []
