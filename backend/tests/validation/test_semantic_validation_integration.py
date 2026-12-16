"""The integrated semantic validation workflow through the application's API (`odos.api`): a document's rules, its
reviewed ontology mappings, the twin-mapping proposals and the RUML input check, with and without an ontology.

* The alignment is computed for exactly the rule set the twin mapping reads; its anchors only preselect classes.
* `useJobOntology` uses the document's stored ontology as the twin schema (no second upload); explicit files still work.
* A partial approved export is used only with the plan a person confirmed (422 without, 409 for a changed plan); its
  identity and coverage travel with the proposal and the RUML inputs.

All data is fictional (the school-building fixtures of the validation test suite and invented rule sets)."""

from __future__ import annotations

import copy
import json
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_ontology_mapping_api import BASE, accept, api, put_ontology  # noqa: F401 (api: fixture)

import odos.api
from odos.artifact_names import RULE_JSON
from odos.ontology_mapping import store as om
from odos.rule_json import review as review3
from odos import rule_reviews as rv
from odos.validation.shared.anchors import canonical_sha256

SCHOOL = Path(__file__).resolve().parents[3] / "dev-fixtures" / "validation-test-suite" / "01-school-building"
TWIN = (SCHOOL / "twin.json").read_bytes()
SCHEMA = (SCHOOL / "ontology.json").read_bytes()

RULES = {
    "schemaVersion": "3.0",
    "document": {"id": "fictional-building-ordinance", "title": "Erfundene Bauordnung (fiktiv)", "language": "de"},
    "entities": {"aufenthaltsraum": {"label": "Aufenthaltsraum"}},
    "facts": {"aufenthaltsraum.lichte_hoehe": {"label": "lichte Höhe", "type": "quantity", "unit": "m"}},
    "rules": [{"id": "r-3", "type": "requirement", "modality": "must", "subject": "aufenthaltsraum",
               "text": "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m haben.",
               "require": {"op": ">=", "args": [{"fact": "aufenthaltsraum.lichte_hoehe"}, {"value": 2.4, "unit": "m"}]},
               "src": ["doc/par-3"]}],
}


@pytest.fixture
def job(api):  # noqa: F811
    """A completed fictional document with its draft rules (no database needed for drafts)."""
    client, job_id, directory = api
    (directory / RULE_JSON).write_text(json.dumps(RULES, ensure_ascii=False), encoding="utf-8")
    return client, job_id, directory


def propose(client, job_id, **form):
    files = {"twin": ("twin.json", TWIN, "application/json")}
    if form.pop("schema_file", False):
        files["twinSchema"] = ("schema.json", SCHEMA, "application/json")
    return client.post("/api/twin-mapping/proposals", data={"rulesJobId": job_id, "ruleSet": "draft", "semantic": "off", **form},
                       files=files)


def reviewed_ontology(client, job_id):
    assert put_ontology(client, job_id).status_code == 200
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom", "skos:exactMatch", "Same room concept.")


# ── without an ontology: nothing changes ─────────────────────────────────────────────────────────────────────────────

def test_without_an_ontology_proposals_have_no_anchors_and_the_inspection_is_404(job):
    client, job_id, _ = job
    res = propose(client, job_id)
    assert res.status_code == 200, res.text
    proposal = res.json()["proposal"]
    assert proposal["configuration"]["anchors"] is None and "anchors" not in proposal
    assert proposal["inputs"]["ruleSource"] == {"jobId": job_id, "ruleSet": "draft"} and proposal["inputs"]["schemaSource"] == "inferred"
    missing = client.get(f"/api/jobs/{job_id}/ontology-mapping/rule-alignment", params={"ruleSet": "draft"})
    assert missing.status_code == 404 and missing.headers["X-ODOS-Error"] == "no_ontology"
    refused = propose(client, job_id, useJobOntology="true")
    assert refused.status_code == 404 and refused.json()["code"] == "no_ontology"


# ── with an ontology: the alignment of exactly these rules, verified on the stored ontology file ─────────────────────

def test_the_inspection_endpoint_names_the_rule_set_and_the_mapping_set(job):
    client, job_id, directory = job
    reviewed_ontology(client, job_id)
    res = client.get(f"/api/jobs/{job_id}/ontology-mapping/rule-alignment", params={"ruleSet": "draft"})
    assert res.status_code == 200, res.text
    alignment = res.json()
    state, _ = om.read(directory)
    assert alignment["version"] == "0.2" and alignment["mappingSetId"] == state["mappingSetId"]
    assert alignment["ruleSet"] == {"document": "fictional-building-ordinance", "sha256": canonical_sha256(RULES)}
    assert res.headers["X-ODOS-Rules-SHA256"] == canonical_sha256(RULES)
    assert alignment["entities"]["aufenthaltsraum"]["reuse"]["termId"] == BASE + "OccupiedRoom"
    assert alignment["summary"]["definitionsState"] == "current"


def test_the_document_ontology_verifies_the_anchor_but_the_entry_stays_proposed(job):
    client, job_id, _ = job
    reviewed_ontology(client, job_id)
    res = propose(client, job_id, useJobOntology="true")
    assert res.status_code == 200, res.text
    mapping, proposal = res.json()["mapping"], res.json()["proposal"]
    assert proposal["inputs"]["schemaSource"] == "document-ontology"
    conf = proposal["configuration"]["anchors"]
    assert conf["source"] == "document" and conf["schemaSha256"] == conf["ontology"]["sha256"]
    assert proposal["anchors"]["entities"]["aufenthaltsraum"]["state"] == "confirmed"  # verified ...
    entry = mapping["entities"]["aufenthaltsraum"]
    assert entry["mapping"]["status"] == "proposed" and "review" not in entry["mapping"]  # ... but never confirmed by it
    assert "OccupiedRoom" in entry["classes"] or set(entry["classes"]) <= {"Classroom", "SpecialtyRoom", "StaffRoom", "AdministrationRoom"}
    review = mapping["reviews"][mapping["provenance"]["anchors"]["aufenthaltsraum"]]
    assert review["source"] == "odos-rule-alignment" and review["reviewer"] == "Reviewer A"


def test_an_explicit_schema_file_is_still_an_alternative(job):
    client, job_id, _ = job
    reviewed_ontology(client, job_id)
    body = propose(client, job_id, schema_file=True).json()
    assert body["proposal"]["inputs"]["schemaSource"] == "upload"
    assert body["proposal"]["anchors"]["entities"]["aufenthaltsraum"]["state"] == "confirmed"  # the same bytes: verified
    both = propose(client, job_id, schema_file=True, useJobOntology="true")
    assert both.status_code == 422 and both.json()["code"] == "invalid_request"


def test_without_the_ontology_file_the_anchor_is_only_proposed(job):
    client, job_id, _ = job
    reviewed_ontology(client, job_id)
    proposal = propose(client, job_id).json()["proposal"]  # schema inferred from the twin: nothing to compare it with
    # here the inferred schema does not even know the abstract class; in no case is the anchor verified
    assert proposal["anchors"]["entities"]["aufenthaltsraum"]["state"] in ("proposed", "unknown_class")
    assert [c for c in proposal["checks"] if c["where"] == "anchors"]


def test_rules_extracted_with_another_mapping_set_are_not_verified(job):
    client, job_id, directory = job
    reviewed_ontology(client, job_id)
    other = copy.deepcopy(RULES)
    other["_generation"] = {"ontologyMapping": {"mappingSetId": "urn:odos:mapping-set:another:" + "0" * 16}}
    (directory / RULE_JSON).write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8")
    proposal = propose(client, job_id, useJobOntology="true").json()["proposal"]
    assert proposal["anchors"]["entities"]["aufenthaltsraum"]["state"] == "proposed"
    assert any("mapping set" in c["message"] for c in proposal["checks"])


def test_an_uploaded_alignment_of_other_rules_is_never_verified(job):
    client, job_id, _ = job
    reviewed_ontology(client, job_id)
    alignment = client.get(f"/api/jobs/{job_id}/ontology-mapping/rule-alignment", params={"ruleSet": "draft"}).json()
    alignment["ruleSet"]["sha256"] = "0" * 64  # computed for another version of the rules
    res = client.post("/api/twin-mapping/proposals", data={"rulesJobId": job_id, "ruleSet": "draft", "semantic": "off", "useJobOntology": "true"},
                      files={"twin": ("twin.json", TWIN, "application/json"),
                             "alignment": ("a.json", json.dumps(alignment).encode(), "application/json")})
    proposal = res.json()["proposal"]
    assert proposal["configuration"]["anchors"]["source"] == "upload"
    assert proposal["anchors"]["entities"]["aufenthaltsraum"]["state"] == "stale"


def test_a_non_terminusdb_ontology_cannot_be_the_twin_schema(job):
    from ontology_samples import TURTLE
    client, job_id, _ = job
    assert put_ontology(client, job_id, TURTLE.encode() if isinstance(TURTLE, str) else TURTLE, name="o.ttl").status_code == 200
    res = propose(client, job_id, useJobOntology="true")
    assert res.status_code == 422 and res.json()["code"] == "job_ontology_incompatible"


# ── a partial approved export: confirmed by a person, never automatically ──────────────────────────────────────────────

def hall() -> dict:
    """An invented ordinance whose definition the reviewer rejects, so two of three accepted rules cannot be exported."""
    def q(fact, op, value):
        return {"op": op, "args": [{"fact": fact}, {"value": value, "unit": "m"}]}
    return {"schemaVersion": "3.0", "document": {"id": "ehallv-2061", "title": "Erfundene Hallenverordnung (fiktiv)", "language": "de"},
            "entities": {"flur": {"label": "Flur"}},
            "facts": {"flur.breite": {"label": "lichte Breite", "type": "quantity", "unit": "m"},
                      "flur.laenge": {"label": "Länge", "type": "quantity", "unit": "m"},
                      "flur.fuehrt_zu_ausgang": {"label": "führt zu einem Ausgang ins Freie", "type": "boolean"},
                      "flur.ist_notwendig": {"label": "notwendiger Flur", "type": "boolean"}},
            "rules": [
                {"id": "def-1", "type": "definition", "defines": "flur.ist_notwendig", "text": "Notwendig ist ein Flur, der zu einem Ausgang führt.",
                 "means": {"fact": "flur.fuehrt_zu_ausgang"}, "src": ["doc/par-1/abs-1"]},
                {"id": "r-2-1", "type": "requirement", "modality": "must", "subject": "flur", "text": "Notwendige Flure: mindestens 1,20 m breit.",
                 "when": {"fact": "flur.ist_notwendig"}, "require": q("flur.breite", ">=", 1.2), "src": ["doc/par-2/abs-1"]},
                {"id": "r-2-2", "type": "requirement", "modality": "must", "subject": "flur", "text": "Notwendige Flure: höchstens 30 m lang.",
                 "when": {"fact": "flur.ist_notwendig"}, "require": q("flur.laenge", "<=", 30), "src": ["doc/par-2/abs-2"]},
                {"id": "r-3", "type": "requirement", "modality": "must", "subject": "flur", "text": "Jeder Flur: mindestens 0,90 m breit.",
                 "require": q("flur.breite", ">=", 0.9), "src": ["doc/par-3"]}]}


HALL_TWIN = json.dumps([{"@id": "Corridor/1", "@type": "Corridor", "width_m": 1.0, "length_m": 12}]).encode()
MAPPING = json.dumps({"mappingFormat": "odos-twin-mapping", "mappingVersion": "0.1", "id": "m-1",
                      "ontology": {"schema": "https://example.invalid/hall#"}, "entities": {}, "facts": {}}).encode()


@pytest.fixture
def partial(tmp_path, monkeypatch):
    """A completed document whose review leaves a partial export (`def-1` rejected), read through the application's own
    `_job_rules` (the review events of the database are replaced by fixed ones)."""
    data = hall()
    directory = tmp_path / "doc"
    directory.mkdir()
    (directory / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    hashes = review3.dependency_hashes(data)
    at = datetime(2026, 12, 11, tzinfo=timezone.utc)
    events = {rid: {"id": i, "decision": "accepted", "edited_rule": None, "reviewer": "T", "reason": "r", "rejection": None,
                    "created_at": at, "rule_sha256": hashes[rid]} for i, rid in enumerate(("r-2-1", "r-2-2", "r-3"), start=1)}
    events["def-1"] = {"id": 9, "decision": "rejected", "edited_rule": None, "reviewer": "T", "reason": "wrong", "rejection": "extraction_error",
                       "created_at": at, "rule_sha256": hashes["def-1"]}
    monkeypatch.setattr(rv.repo, "latest_events", lambda document_id, extraction_id: copy.deepcopy(events))
    monkeypatch.setattr(rv.repo, "earlier_event_count", lambda document_id, extraction_id: 0)
    job = types.SimpleNamespace(id="doc", status="completed", filename="hall.pdf")
    monkeypatch.setattr(odos.api, "_job", lambda job_id: job)
    monkeypatch.setattr(odos.api, "_storage", tmp_path)
    monkeypatch.setattr(odos.api, "_review_job", lambda job_id: (job, directory))
    plan = rv.review_state("doc", directory)["export"]
    assert plan["status"] == "partial" and plan["exportableCount"] == 1
    return TestClient(odos.api.app), plan


def check(client, **form):
    return client.post("/api/ruml/check", data={"rulesJobId": "doc", **form},
                       files={"twin": ("t.json", HALL_TWIN, "application/json"), "mapping": ("m.json", MAPPING, "application/json")})


def test_a_partial_export_is_refused_until_a_person_confirms_its_plan(partial):
    client, plan = partial
    res = check(client)
    assert res.status_code == 422 and res.json()["code"] == "approved_export_partial"
    body = res.json()
    assert body["needsAcknowledgement"] is True and body["exportPlan"]["planSha256"] == plan["planSha256"]
    assert {e["id"] for e in body["exportPlan"]["excluded"]} == {"r-2-1", "r-2-2"}
    changed = check(client, acknowledgeExclusions="f" * 64)
    assert changed.status_code == 409 and changed.json()["code"] == "export_plan_changed"
    assert changed.json()["exportPlan"]["planSha256"] == plan["planSha256"]
    assert check(client, acknowledgeExclusions="nope").status_code == 422
    assert check(client, ruleSet="draft", acknowledgeExclusions=plan["planSha256"]).json()["code"] == "invalid_request"


def test_a_confirmed_partial_export_carries_its_identity_and_coverage(partial):
    client, plan = partial
    res = check(client, acknowledgeExclusions=plan["planSha256"])
    assert res.status_code == 200, res.text
    source = res.json()["ruleSource"]
    exported = rv.approved_export("doc", odos.api._storage / "doc", plan["planSha256"])
    assert source["exportSha256"] == rv.export_sha256(exported) == source["sha256"]  # the export's own identity
    coverage = source["coverage"]
    assert coverage["status"] == "partial" and coverage["acknowledged"] is True and coverage["planSha256"] == plan["planSha256"]
    assert [e["id"] for e in coverage["excludedRules"]] == ["r-2-1", "r-2-2"] and source["rules"] == 1


def test_the_twin_mapping_reads_the_same_confirmed_export(partial):
    client, plan = partial
    files = {"twin": ("t.json", HALL_TWIN, "application/json")}
    refused = client.post("/api/twin-mapping/proposals", data={"rulesJobId": "doc", "semantic": "off"}, files=files)
    assert refused.status_code == 422 and refused.json()["code"] == "approved_export_partial"
    assert refused.json()["exportPlan"]["planSha256"] == plan["planSha256"]
    res = client.post("/api/twin-mapping/proposals", data={"rulesJobId": "doc", "semantic": "off",
                                                           "acknowledgeExclusions": plan["planSha256"]}, files=files)
    assert res.status_code == 200, res.text
    source = res.json()["proposal"]["inputs"]["ruleSource"]
    assert source["ruleSet"] == "approved" and source["coverage"]["status"] == "partial"
    assert source["exportSha256"] == rv.export_sha256(rv.approved_export("doc", odos.api._storage / "doc", plan["planSha256"]))


def test_every_run_of_a_partial_export_says_which_rules_were_not_validated(partial):
    from odos.validation.ruml.service import coverage_note
    _, plan = partial
    exported = rv.approved_export("doc", odos.api._storage / "doc", plan["planSha256"])
    note = coverage_note(exported)
    assert note is not None and "r-2-1, r-2-2" in note and "not validated" in note
    assert coverage_note(hall()) is None  # draft rules or a complete export: nothing was left out
