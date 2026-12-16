"""The saved validation state of a document (`odos.validation.workspace`): a RUML run of a document's rules is saved with
its inputs and result, can be reopened after a "restart" (a new router on the same directory), and is reported as
historical, with the reason, as soon as the rules, the twin, the mapping, the schema, the converter or the engine
differ from what it used. Proposals and reviews are kept as generated and decided. Fictional data only (FTS-1)."""

from __future__ import annotations

import copy
import gzip
import json

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from odos.validation import workspace as vw
from odos.validation.ruml.router import create_router
from odos.validation.ruml.service import RumlRunner

from .test_ruml_api import SPEC, TWIN_03, WithProvenance, files, finished


class Document:
    """One document with approved rules that a test can change (as a Rule Review decision would)."""

    def __init__(self):
        self.rules = copy.deepcopy(SPEC)
        for rule in self.rules["rules"]:
            rule["review"] = {"status": "approved"}

    def __call__(self, job_id: str, rule_set: str, acknowledge: str | None = None):
        if job_id != "doc-1":
            raise HTTPException(404, "no such document")
        return json.dumps(self.rules).encode(), "doc.approved.rules.json"


def app_for(root, doc: Document, engine=WithProvenance, binary="0" * 64) -> TestClient:
    def directory(job_id: str):
        if job_id != "doc-1":
            raise HTTPException(404, "no such document")
        return root / job_id

    ws = lambda job_id: vw.Workspace(directory(job_id))  # noqa: E731
    app = FastAPI()
    app.include_router(create_router(doc, RumlRunner(engine),
                                     save_inputs=lambda job, f: ws(job).save_inputs(f, origin="run"),
                                     save_run=lambda job, result, fp: ws(job).add_run(
                                         result.run.id, result.model_dump(mode="json", by_alias=True), fp, {"counts": result.run.counts})))
    app.include_router(vw.create_router(directory, doc, lambda: binary))
    return TestClient(app)


def run(client, **kw) -> dict:
    body = files(rules=False, **kw)
    res = client.post("/api/ruml/validations", data={"rulesJobId": "doc-1"}, files=body)
    assert res.status_code == 202, res.text
    done = finished(client, res.json()["id"])
    assert done["status"] == "completed" and done["saved"] is True and done["saveError"] is None
    return done


def test_a_completed_run_is_saved_with_its_inputs_and_reopens_identically_after_a_restart(tmp_path):
    doc = Document()
    client = app_for(tmp_path, doc)
    done = run(client)
    live = client.get(f"/api/ruml/validations/{done['id']}/result").json()

    restarted = app_for(tmp_path, doc)  # a new process: nothing in memory
    assert restarted.get(f"/api/ruml/validations/{done['id']}").status_code == 404
    overview = restarted.get("/api/jobs/doc-1/validation-workspace").json()
    assert [r["id"] for r in overview["runs"]] == [done["id"]]
    assert overview["runs"][0]["current"] is True and overview["runs"][0]["changes"] == []
    assert overview["inputs"]["twin"]["name"] == "twin03.json" and overview["inputs"]["schema"] is None
    saved = restarted.get(f"/api/jobs/doc-1/validation-workspace/runs/{done['id']}").json()
    assert saved["saved"]["current"] is True
    assert {k: v for k, v in saved.items() if k != "saved"} == live  # exactly the result that was produced
    twin = restarted.get(f"/api/jobs/doc-1/validation-workspace/files/{overview['inputs']['twin']['sha256']}")
    assert twin.status_code == 200 and twin.content == TWIN_03.read_bytes()


def test_a_run_becomes_historical_with_the_reason_when_an_input_changes(tmp_path):
    doc = Document()
    client = app_for(tmp_path, doc)
    first = run(client)
    # a Rule Review decision changes the approved rules: the saved run is no longer current
    doc.rules["rules"] = doc.rules["rules"][:-1]
    runs = client.get("/api/jobs/doc-1/validation-workspace").json()["runs"]
    assert runs[0]["current"] is False and [c["what"] for c in runs[0]["changes"]] == ["rules"]
    assert "rule set changed" in runs[0]["changes"][0]["text"]
    # a new run with another twin: it is current, the first one stays historical (now also for the twin)
    twin = json.loads(TWIN_03.read_text(encoding="utf-8"))
    second = run(client, twin_data=json.dumps(twin[:-1]).encode())
    runs = {r["id"]: r for r in client.get("/api/jobs/doc-1/validation-workspace").json()["runs"]}
    assert runs[second["id"]]["current"] is True
    assert {c["what"] for c in runs[first["id"]]["changes"]} == {"rules", "twin"}
    saved = client.get(f"/api/jobs/doc-1/validation-workspace/runs/{first['id']}").json()["saved"]
    assert saved["current"] is False  # a reopened historical run says so; it is never presented as current


def test_a_new_engine_binary_or_mapping_makes_a_saved_run_historical(tmp_path):
    doc = Document()
    run(app_for(tmp_path, doc))
    other_engine = app_for(tmp_path, doc, binary="1" * 64).get("/api/jobs/doc-1/validation-workspace").json()["runs"][0]
    assert other_engine["current"] is False and [c["what"] for c in other_engine["changes"]] == ["engine"]
    client = app_for(tmp_path, doc)
    mapping = json.loads(files()["mapping"][1])
    run(client, mapping_data={**mapping, "id": "another-mapping"})
    runs = client.get("/api/jobs/doc-1/validation-workspace").json()["runs"]
    assert runs[0]["current"] is True and [c["what"] for c in runs[1]["changes"]] == ["mapping"]


def test_rules_that_cannot_be_read_now_never_leave_a_run_current(tmp_path):
    doc = Document()
    client = app_for(tmp_path, doc)
    run(client)

    def blocked(job_id, rule_set, acknowledge=None):
        raise HTTPException(409, "no rules")

    other = TestClient(FastAPI())
    other.app.include_router(vw.create_router(lambda j: tmp_path / j, blocked, lambda: "0" * 64))
    saved = other.get("/api/jobs/doc-1/validation-workspace").json()["runs"][0]
    assert saved["current"] is False and saved["changes"][0]["what"] == "rules" and saved["changes"][0]["now"] is None


def test_only_the_newest_entries_are_kept_and_unused_files_are_removed(tmp_path, monkeypatch):
    monkeypatch.setitem(vw.KEEP, "runs", 2)
    ws = vw.Workspace(tmp_path / "doc-1")
    for n in range(4):
        twin = ws.save_inputs({"twin": (f"[{n}]".encode(), "t.json")}, origin="run")["twin"]
        ws.add_run(f"run-{n}", {"n": n}, {"twin": twin}, {})
    state = ws.state()
    assert [r["id"] for r in state["runs"]] == ["run-3", "run-2"]
    kept = {p.name for p in (tmp_path / "doc-1" / vw.DIRECTORY / vw.FILES).iterdir()}
    assert kept == {state["inputs"]["twin"]["sha256"], vw.sha256(b"[2]"), *(r["bundle"] for r in state["runs"])}
    assert ws.get_json(state["runs"][1]["bundle"]) == {"n": 2}
    # bundles are gzip without a timestamp: the same content is the same file
    assert gzip.decompress(ws.get(state["runs"][0]["bundle"])) == b'{"n": 3}'
    events = (tmp_path / "doc-1" / vw.DIRECTORY / vw.EVENTS).read_text(encoding="utf-8").splitlines()
    assert sum(json.loads(e)["event"] == "run" for e in events) == 4  # the audit trail keeps everything


def test_a_review_needs_a_saved_proposal_and_keeps_the_decisions_as_given(tmp_path):
    ws = vw.Workspace(tmp_path / "doc-1")
    with pytest.raises(vw.WorkspaceError) as refused:
        ws.add_review("nope", {}, {})
    assert refused.value.status == 404
    pid = ws.add_proposal({"mapping": {"id": "m"}, "proposal": {"coverage": {}}}, {"twin": None}, {"step": "entities"})
    decisions = [{"kind": "fact", "name": "a.b", "decision": "missing"}]
    rid = ws.add_review(pid, {"decisions": decisions, "reviewer": "R", "reviewed": {"mapping": {"id": "m"}}}, {"decisions": 1})
    assert ws.get_json(ws.entry("reviews", rid)["bundle"])["decisions"] == decisions
    assert ws.entry("reviews", rid)["proposalId"] == pid


def test_unknown_files_and_entries_are_refused(tmp_path):
    client = app_for(tmp_path, Document())
    assert client.get("/api/jobs/doc-1/validation-workspace/files/" + "a" * 64).status_code == 404
    assert client.get("/api/jobs/doc-1/validation-workspace/files/..%2Fstate.json").status_code == 404
    assert client.get("/api/jobs/doc-1/validation-workspace/runs/unknown").status_code == 404
    assert client.get("/api/jobs/other/validation-workspace").status_code == 404
    empty = client.get("/api/jobs/doc-1/validation-workspace").json()
    assert empty["runs"] == [] and empty["inputs"] == {}


def test_a_run_of_an_uploaded_rule_file_is_not_saved_with_any_document(tmp_path):
    client = app_for(tmp_path, Document())
    res = client.post("/api/ruml/validations", files=files())
    done = finished(client, res.json()["id"])
    assert done["status"] == "completed" and done["saved"] is None
    assert not (tmp_path / "doc-1").exists()


def test_a_failed_save_keeps_the_result_and_says_so(tmp_path):
    doc = Document()

    def broken(job, result, fp):
        raise OSError("disk full")

    app = FastAPI()
    app.include_router(create_router(doc, RumlRunner(WithProvenance), save_inputs=lambda job, f: {"twin": "x", "mapping": "y"},
                                     save_run=broken))
    client = TestClient(app)
    res = client.post("/api/ruml/validations", data={"rulesJobId": "doc-1"}, files=files(rules=False))
    done = finished(client, res.json()["id"])
    assert done["status"] == "completed" and done["saved"] is False and "disk full" in done["saveError"]
    assert client.get(f"/api/ruml/validations/{done['id']}/result").status_code == 200
