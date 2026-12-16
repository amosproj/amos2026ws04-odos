"""The mapping generator's HTTP API (/api/twin-mapping): stateless proposals and reviews as the Validation page uses
them (multipart in, JSON round-trip of the proposal back to the review), and the errors it answers with."""

from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from odos.validation.ruml.mapping import check_mapping, compile_mapping
from odos.validation.ruml.service import decision_counts, RumlInputError
from odos.validation.twin_mapping.router import create_router
import pytest

from .conftest import case, CASES, gold_entities, make_client


NO_MODEL = {"ODOS_TWIN_MAPPING_MODEL": "off"}


def job_rules(job_id: str, rule_set: str, acknowledge: str | None = None) -> tuple[bytes, str]:
    if job_id == "electrical":
        return CASES["electrical-de"][0].read_bytes(), f"electrical.{rule_set}.rules.json"
    raise HTTPException(409, "This document has no extracted rules.")


@pytest.fixture
def client(monkeypatch):
    return make_client(monkeypatch, job_rules, NO_MODEL)  # the suite must not depend on which optional model is installed


def upload(name: str, *, schema: bool = False, rules: bool = True, **form) -> dict:
    rules_path, twin_path, schema_path, _ = CASES[name]
    files = {"twin": ("twin.json", twin_path.read_bytes(), "application/json")}
    if rules:
        files["rules"] = ("rules.json", rules_path.read_bytes(), "application/json")
    if schema:
        files["twinSchema"] = ("schema.json", schema_path.read_bytes(), "application/json")
    return {"files": files, "data": form}


def test_status_reports_the_optional_layers_off_by_default(client):
    status = client.get("/api/twin-mapping/status").json()
    assert status["semantic"]["state"] == "off"


def test_without_a_named_model_the_recommended_one_is_tried_and_the_fallback_is_silent(client, monkeypatch, tmp_path):
    monkeypatch.delenv("ODOS_TWIN_MAPPING_MODEL")
    monkeypatch.setenv("ODOS_TWIN_MAPPING_MODEL_DIR", str(tmp_path))  # nothing installed here
    status = client.get("/api/twin-mapping/status").json()["semantic"]
    assert status["state"] == "off" and status["recommended"] == "potion-multilingual-128M"
    res = client.post("/api/twin-mapping/proposals", **upload("electrical-de", schema=True))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["proposal"]["configuration"]["semanticModel"] is None
    assert "recommended semantic model is not installed" in json.dumps(body["proposal"]["configuration"])
    off = client.post("/api/twin-mapping/proposals", **upload("electrical-de", schema=True, semantic="off"))
    assert off.status_code == 200 and off.json()["proposal"]["entities"] == body["proposal"]["entities"]


@pytest.mark.parametrize("schema", [False, True])
def test_proposals_are_all_proposed_and_carry_what_the_review_needs(client, schema):
    res = client.post("/api/twin-mapping/proposals", **upload("electrical-de", schema=schema))
    assert res.status_code == 200, res.text
    body = res.json()
    mapping, proposal = body["mapping"], body["proposal"]
    assert compile_mapping(mapping).facts == {}  # nothing is read before a person confirms it
    assert proposal["inputs"]["schemaInferred"] is (not schema)
    assert set(proposal["ruleSetDeclarations"]) == {"entities", "facts"}
    assert isinstance(proposal["schemaDocuments"], list) and proposal["schemaDocuments"]


def test_a_review_round_trip_without_the_rule_set_checks_like_a_run(client):
    """The browser sends the proposal back as JSON. Confirmed readings on an inferred schema must not be reported as
    errors on the classes of other entities (regression: without the rule set every class was checked)."""
    gold = json.loads(CASES["electrical-de"][3].read_text())
    first = client.post("/api/twin-mapping/proposals",
                        **upload("electrical-de", entityClasses=json.dumps(gold_entities(gold)))).json()
    decisions = [{"kind": "entity", "name": n, "decision": "confirm"} for n in gold["entities"]]
    decisions += [{"kind": "fact", "name": n, "decision": "confirm"} for n, f in first["proposal"]["facts"].items() if f["chosen"]]
    res = client.post("/api/twin-mapping/review", json={**first, "decisions": decisions, "reviewer": "Test Reviewer"})
    assert res.status_code == 200, res.text
    reviewed = res.json()
    assert [i for i in reviewed["issues"] if i["severity"] == "error"] == []
    assert reviewed["coverage"]["entitiesConfirmed"] == len(gold["entities"])
    # the reviewed mapping reads exactly the confirmed facts
    confirmed = {d["name"] for d in decisions if d["kind"] == "fact"}
    assert set(compile_mapping(reviewed["mapping"]).facts) == confirmed


def test_a_wrong_correction_is_reported(client):
    gold = json.loads(CASES["electrical-de"][3].read_text())
    first = client.post("/api/twin-mapping/proposals",
                        **upload("electrical-de", entityClasses=json.dumps(gold_entities(gold)))).json()
    decisions = [{"kind": "entity", "name": n, "decision": "confirm"} for n in gold["entities"]]
    decisions.append({"kind": "fact", "name": "cable.length", "decision": "correct", "value": {"path": ["no_such_property"], "unit": "m"}})
    reviewed = client.post("/api/twin-mapping/review", json={**first, "decisions": decisions, "reviewer": "R"}).json()
    assert any(i["severity"] == "error" and "no_such_property" in i["message"] for i in reviewed["issues"])


def test_document_rules_are_used_through_the_job(client):
    res = client.post("/api/twin-mapping/proposals", **upload("electrical-de", rules=False, rulesJobId="electrical", ruleSet="approved"))
    assert res.status_code == 200, res.text
    res = client.post("/api/twin-mapping/proposals", **upload("electrical-de", rules=False, rulesJobId="none", ruleSet="approved"))
    assert res.status_code == 409


@pytest.mark.parametrize("change, code", [
    (lambda u: u["files"].update(twin=("twin.json", b"{}", "application/json")), "invalid_twin"),
    (lambda u: u["files"].update(twin=("twin.json", b"not json", "application/json")), "invalid_twin"),
    (lambda u: u["files"].update(rules=("rules.json", b'{"schemaVersion": "1.0"}', "application/json")), "invalid_rules"),
    (lambda u: u["data"].update(entityClasses='["Leitung"]'), "invalid_request"),
    (lambda u: u["data"].update(semantic="always"), "invalid_request"),
    (lambda u: u["files"].pop("twin"), "missing_twin"),
])
def test_bad_inputs_are_refused_with_a_code(client, change, code):
    u = upload("electrical-de")
    change(u)
    res = client.post("/api/twin-mapping/proposals", **u)
    assert res.status_code in (413, 422), res.text
    assert res.headers["X-ODOS-Error"] == code and res.json()["code"] == code


def test_a_review_needs_a_reviewer_and_its_own_proposal(client):
    first = client.post("/api/twin-mapping/proposals", **upload("electrical-de")).json()
    res = client.post("/api/twin-mapping/review", json={**first, "decisions": [], "reviewer": ""})
    assert res.status_code == 422 and res.json()["code"] == "invalid_review"
    other = {**first["proposal"], "mappingId": "another"}
    res = client.post("/api/twin-mapping/review", json={**first, "proposal": other, "decisions": [], "reviewer": "R"})
    assert res.status_code == 422 and res.json()["code"] == "invalid_review"
    res = client.post("/api/twin-mapping/review", content=b"[]", headers={"content-type": "application/json"})
    assert res.status_code == 422 and res.json()["code"] == "invalid_request"


def test_check_mapping_without_a_rule_set_checks_each_fact_on_its_own_entity():
    _, _, schema_path, gold_path = CASES["electrical-de"]
    gold = json.loads(gold_path.read_text())
    schema = json.loads(schema_path.read_text())
    assert [i for i in check_mapping(gold, schema) if i.severity == "error"] == []


def _blocked(job_id: str, rule_set: str, acknowledge: str | None = None) -> tuple[bytes, str]:
    if rule_set == "approved":
        raise RumlInputError("approved_export_blocked", "The approved rules cannot be exported yet.",
                             issues=[{"severity": "error", "where": "r-1", "message": "scope undecided"}])
    return CASES["clinic-nl"][0].read_bytes(), "x.draft.rules.json"


@pytest.fixture
def blocked_client(monkeypatch):
    return make_client(monkeypatch, _blocked, {"ODOS_TWIN_MAPPING_MODEL": None}, raise_server_exceptions=False)


def _twin() -> dict:
    return {"twin": ("twin.json", CASES["clinic-nl"][1].read_bytes(), "application/json")}


def test_a_blocked_approved_export_is_explained(blocked_client):
    res = blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data={"rulesJobId": "j", "ruleSet": "approved"})
    assert res.status_code == 422
    body = res.json()
    assert body["code"] == "approved_export_blocked" and body["issues"][0]["where"] == "r-1"
    assert blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data={"rulesJobId": "j", "ruleSet": "draft"}).status_code == 200


def test_a_class_chosen_twice_is_a_structured_conflict(blocked_client):
    _, _, _, gold = case("clinic-nl")
    chosen = gold_entities(gold)
    a, b = sorted(chosen)[:2]
    chosen[b] = list(chosen[a])
    form = {"rulesJobId": "j", "ruleSet": "draft", "entityClasses": json.dumps(chosen)}
    res = blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data=form)
    assert res.status_code == 422, res.text
    body = res.json()
    assert body["code"] == "entity_class_conflict" and body["conflicts"][0]["entities"] == sorted([a, b])
    res = blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data={**form, "sharedClasses": "true"})
    assert res.status_code == 200, res.text
    assert res.json()["mapping"]["entities"][a]["sharedWith"] == [b]


def test_a_shared_class_survives_the_review(blocked_client):
    _, _, _, gold = case("clinic-nl")
    chosen = gold_entities(gold)
    a, b = sorted(chosen)[:2]
    chosen[b] = list(chosen[a])
    body = blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data={
        "rulesJobId": "j", "ruleSet": "draft", "entityClasses": json.dumps(chosen), "sharedClasses": "true"}).json()
    decisions = [{"kind": "entity", "name": a, "decision": "correct", "classes": chosen[a], "sharedWith": [b]},
                 {"kind": "entity", "name": b, "decision": "correct", "classes": chosen[b], "sharedWith": [a]}]
    res = blocked_client.post("/api/twin-mapping/review", json={**body, "decisions": decisions, "reviewer": "t", "date": "2026-12-11"})
    assert res.status_code == 200, res.text
    binding = compile_mapping(res.json()["mapping"])
    assert set(binding.entities_of(chosen[a][0])) == {a, b}


def test_a_reviewer_can_declare_a_class_exact(blocked_client):
    """`exact` in an entity correction: the person states that objects of the class are this entity and no subtype of
    it. It must name chosen classes; the reviewed mapping carries it to the binding."""
    _, _, _, gold = case("clinic-nl")
    chosen = gold_entities(gold)
    name = sorted(chosen)[0]
    body = blocked_client.post("/api/twin-mapping/proposals", files=_twin(), data={
        "rulesJobId": "j", "ruleSet": "draft", "entityClasses": json.dumps(chosen)}).json()
    review = {**body, "reviewer": "t", "date": "2026-12-11"}
    bad = [{"kind": "entity", "name": name, "decision": "correct", "classes": chosen[name], "exact": ["NotChosen"]}]
    assert blocked_client.post("/api/twin-mapping/review", json={**review, "decisions": bad}).status_code == 422
    good = [{"kind": "entity", "name": name, "decision": "correct", "classes": chosen[name], "exact": chosen[name][:1]}]
    res = blocked_client.post("/api/twin-mapping/review", json={**review, "decisions": good})
    assert res.status_code == 200, res.text
    assert res.json()["mapping"]["entities"][name]["exact"] == chosen[name][:1]
    assert compile_mapping(res.json()["mapping"]).exact_types == frozenset(chosen[name][:1])


def test_draft_rules_report_rule_review_decisions():
    assert decision_counts({"r1": "accepted", "r2": "rejected"}, ["r1", "r2", "r3"]) == {"accepted": 1, "rejected": 1, "pending": 1}


def test_proposals_and_reviews_of_a_document_are_saved_as_generated_and_decided(monkeypatch, tmp_path):
    """With a workspace (the application wires one per document), a proposal for a document's rules is saved exactly as
    returned, with its twin and fingerprint; a review naming that proposal keeps the decisions and the reviewed mapping.
    Uploaded rule files are never saved, and a review cannot name a proposal the document does not have."""
    from odos.validation import workspace as vw

    for key, value in NO_MODEL.items():
        monkeypatch.setenv(key, value) if value else monkeypatch.delenv(key, raising=False)
    ws = vw.Workspace(tmp_path / "electrical")

    def save_proposal(job, files, bundle, fingerprint, summary):
        ws.save_inputs(files, origin="proposal")
        return ws.add_proposal(bundle, fingerprint, summary)

    def save_review(job, pid, record, summary):  # as the application does: a refusal is an HTTP answer
        try:
            return ws.add_review(pid, record, summary)
        except vw.WorkspaceError as error:
            raise HTTPException(error.status, error.message) from None

    app = FastAPI()
    app.include_router(create_router(job_rules, save_proposal=save_proposal, save_review=save_review))
    client = TestClient(app, raise_server_exceptions=False)

    assert "saved" not in client.post("/api/twin-mapping/proposals", **upload("electrical-de")).json()  # a file: not saved
    body = client.post("/api/twin-mapping/proposals", **upload("electrical-de", rules=False, rulesJobId="electrical")).json()
    pid = body.pop("saved")["proposalId"]
    entry = ws.entry("proposals", pid)
    assert ws.get_json(entry["bundle"]) == body
    assert entry["fingerprint"]["ruleSet"] == "approved" and entry["fingerprint"]["schemaSource"] == "inferred"
    assert entry["fingerprint"]["twin"] == ws.state()["inputs"]["twin"]["sha256"]

    decisions = [{"kind": "fact", "name": n, "decision": "missing"} for n in list(body["proposal"]["facts"])[:2]]
    review = {**body, "decisions": decisions, "reviewer": "Test Reviewer", "jobId": "electrical", "proposalId": pid}
    reviewed = client.post("/api/twin-mapping/review", json=review).json()
    saved = ws.get_json(ws.entry("reviews", reviewed.pop("saved")["reviewId"])["bundle"])
    assert saved["decisions"] == decisions and saved["reviewer"] == "Test Reviewer" and saved["reviewed"] == reviewed
    assert client.post("/api/twin-mapping/review", json={**review, "proposalId": "unknown"}).status_code == 404
    assert client.post("/api/twin-mapping/review", json={**review, "jobId": None}).json()["code"] == "invalid_request"


def test_the_generator_runs_off_the_event_loop(client, monkeypatch):
    """A large rule set keeps the generator busy for minutes; on the event loop it stalled every other request of the
    backend (found with a 1025-fact draft rule set: even /api/ruml/status did not answer). It runs in a worker thread,
    where no event loop is running, also without the language-model assistant."""
    import asyncio
    import odos.validation.twin_mapping.router as router_module

    seen: list[bool] = []
    real = router_module.generate

    def spy(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(router_module, "generate", spy)
    res = client.post("/api/twin-mapping/proposals", **upload("electrical-de", schema=True))
    assert res.status_code == 200, res.text
    assert seen == [False]
