"""The mapping generator's HTTP API (/api/twin-mapping): stateless proposals and reviews as the Validation page uses
them (multipart in, JSON round-trip of the proposal back to the review), and the errors it answers with."""

from __future__ import annotations

import json

from fastapi import HTTPException
from odos.validation.ruml.mapping import check_mapping, compile_mapping
from odos.validation.ruml.service import decision_counts, RumlInputError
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


def test_draft_rules_report_rule_review_decisions():
    assert decision_counts({"r1": "accepted", "r2": "rejected"}, ["r1", "r2", "r3"]) == {"accepted": 1, "rejected": 1, "pending": 1}
