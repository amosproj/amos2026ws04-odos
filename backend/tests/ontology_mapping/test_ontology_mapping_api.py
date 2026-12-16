"""The ontology mapping workflow through the API: upload, suggestions, review decisions, persistence, ontology and
legal text versions, JSON and SSSOM export."""

import json
from unittest.mock import patch

import pytest
import yaml
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from ontology_samples import TURTLE
from synthetic_domains import SCHOOL_LEGAL, SCHOOL_ONTOLOGY

import odos.api
from odos.api import app
from odos.ontology_mapping import sssom
from odos.ontology_mapping import store as om

BASE = "https://example.invalid/odos/fixtures/school-building/schema#"


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path / "jobs"))
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=SCHOOL_LEGAL)):
        with TestClient(app) as client:
            job = wait_for(client, upload(client).json()["id"])
            assert job["status"] == "completed"
            yield client, job["id"], tmp_path / "jobs" / job["id"]


def put_ontology(client, job_id, data=None, name="school.json", source="enterprise"):
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/ontology", data={"source": source},
                       files={"file": (name, data if data is not None else SCHOOL_ONTOLOGY.read_bytes(), "application/json")})


def row(view, term):
    return next(r for r in view["rows"] if r["definition"]["term"] == term)


def decide(client, job_id, **body):
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/decisions", json={"reviewer": "Reviewer A", **body})


def test_without_an_ontology_the_state_is_empty_and_exports_are_404(api):
    client, job_id, _ = api
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping").json() == {"ontology": None, "definitionsCount": 6}
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping/llm-context").json() == {"ontology": None, "entries": []}


def test_upload_ranks_candidates_with_evidence_and_leaves_unmatched_definitions_pending(api):
    client, job_id, directory = api
    response = put_ontology(client, job_id)
    assert response.status_code == 200
    view = response.json()
    assert view["ontology"]["format"] == "terminusdb" and view["ontologySource"] == "enterprise" and view["counts"]["pending"] == 6
    rooms = row(view, "Aufenthaltsräume")
    top = rooms["candidates"][0]
    assert top["objectId"] == BASE + "OccupiedRoom" and top["evidence"] and 0 < top["score"] <= 1
    assert rooms["terms"][top["objectId"]]["parents"] == [{"id": BASE + "Room", "label": "Room"}]
    assert row(view, "Werbeanlagen")["candidates"] == [] and row(view, "Werbeanlagen")["suggestionStatus"] == "no_match"
    sha = view["ontology"]["sha256"]
    assert (directory / om.DIRECTORY / om.STATE).is_file()
    assert (directory / om.DIRECTORY / om.VERSIONS / f"{sha}.source").read_bytes() == SCHOOL_ONTOLOGY.read_bytes()


@pytest.mark.parametrize("data, code", [(b"{broken", "invalid_json"), (b'{"x": 1}', "unsupported_format")])
def test_invalid_ontologies_are_refused_and_change_nothing(api, data, code):
    client, job_id, directory = api
    response = put_ontology(client, job_id, data)
    assert response.status_code == 422 and response.headers["X-ODOS-Error"] == code
    assert not (directory / om.DIRECTORY / om.STATE).exists()


def test_decisions_are_validated_recorded_and_kept_on_disk(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id).json()
    rooms = row(view, "Aufenthaltsräume")["definition"]["id"]
    occupied = BASE + "OccupiedRoom"
    ok = decide(client, job_id, definitionId=rooms, objectId=occupied, action="accept", predicate="skos:closeMatch")
    assert ok.status_code == 200 and row(ok.json(), "Aufenthaltsräume")["status"] == "accepted"
    rejected = decide(client, job_id, definitionId=rooms, objectId=BASE + "Storey/rooms", action="reject")  # no reason needed
    decisions = row(rejected.json(), "Aufenthaltsräume")["decisions"]
    assert [(d["objectId"], d["status"], d["applies"]) for d in decisions] == [(occupied, "accepted", True), (BASE + "Storey/rooms", "rejected", False)]
    assert decide(client, job_id, definitionId=rooms, action="unmappable").status_code == 409  # accepted mappings exist
    assert decide(client, job_id, definitionId="def-0000000000000000", objectId=occupied, action="accept",
                  predicate="skos:closeMatch").status_code == 409
    signs = row(rejected.json(), "Werbeanlagen")["definition"]["id"]
    assert row(decide(client, job_id, definitionId=signs, action="unmappable").json(), "Werbeanlagen")["status"] == "unmappable"
    # persistence: a new reading of the job directory (as after a restart) sees the same decisions
    stored = om.read(directory)[0]["decisions"]
    assert {(d["definitionId"], d["objectId"], d["status"]) for d in stored} == {
        (rooms, occupied, "accepted"), (rooms, BASE + "Storey/rooms", "rejected"), (signs, None, "unmappable")}
    events = [e["type"] for e in client.get(f"/api/jobs/{job_id}/ontology-mapping/history").json()]
    assert events == ["ontology_uploaded", "decision", "decision", "decision"]
    manual = decide(client, job_id, definitionId=rooms, objectId=BASE + "Toilet", action="accept", reviewer="")
    assert manual.status_code == 200  # a manual term, no name, relation or comment: close match, reviewer "reviewer"
    stored_manual = next(d for d in om.read(directory)[0]["decisions"] if d["objectId"] == BASE + "Toilet")
    assert (stored_manual["predicate"], stored_manual["reviewer"], stored_manual["origin"]) == ("skos:closeMatch", "reviewer", "manual")
    assert decide(client, job_id, definitionId=rooms, objectId=BASE + "Toilet", action="reset").status_code == 200
    reset = decide(client, job_id, definitionId=rooms, objectId=BASE + "Storey/rooms", action="reset")
    assert len(row(reset.json(), "Aufenthaltsräume")["decisions"]) == 1


def accept(client, job_id, term, object_local, predicate="skos:closeMatch", comment=""):
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    response = decide(client, job_id, definitionId=row(view, term)["definition"]["id"], objectId=BASE + object_local, action="accept",
                      predicate=predicate, comment=comment)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_new_ontology_version_keeps_decisions_on_unchanged_terms_only(api):
    client, job_id, _ = api
    put_ontology(client, job_id)
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    accept(client, job_id, "Geschosse", "Storey")
    documents = json.loads(SCHOOL_ONTOLOGY.read_text())
    storey = next(d for d in documents if d.get("@id") == "Storey")
    storey["@documentation"]["@comment"] = "Geschoss: a floor of the building (changed in version 2)."
    view = put_ontology(client, job_id, json.dumps(documents).encode(), "school-v2.json").json()
    assert view["ontologyHistory"][0]["filename"] == "school.json"
    kept = row(view, "Aufenthaltsräume")["decisions"]
    assert kept[0]["carriedFrom"] and kept[0]["applies"] and kept[0]["ontologySha256"] == view["ontology"]["sha256"]
    assert row(view, "Geschosse")["decisions"] == [] and row(view, "Geschosse")["status"] == "pending"
    history = client.get(f"/api/jobs/{job_id}/ontology-mapping/history").json()
    assert any(e["type"] == "decision_invalidated" and e["objectId"] == BASE + "Storey" for e in history)


def test_a_changed_definition_text_stops_its_mapping_from_applying(api):
    client, job_id, directory = api
    put_ontology(client, job_id)
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping/llm-context").json()["applicableMappings"] == 1
    legal = json.loads((directory / "document.json").read_text())
    legal["structure"][1]["children"][1]["text"] = "Aufenthaltsräume sind Räume, in denen sich Menschen nur kurz aufhalten."
    (directory / "document.json").write_text(json.dumps(legal, ensure_ascii=False))
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()  # extracts the definitions of the new text
    assert view["suggestionsStale"] is True
    context = client.get(f"/api/jobs/{job_id}/ontology-mapping/llm-context").json()
    assert context["applicableMappings"] == 0 and context["excluded"] == {"definition_changed": 1}
    regenerated = client.post(f"/api/jobs/{job_id}/ontology-mapping/regenerate").json()
    assert regenerated["suggestionsStale"] is False and row(regenerated, "Aufenthaltsräume")["decisions"][0]["notApplicableReason"] == "definition_changed"


def test_json_and_sssom_exports(api):
    client, job_id, _ = api
    put_ontology(client, job_id)
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    accept(client, job_id, "Gebäude", "SchoolBuilding", "skos:narrowMatch")
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    decide(client, job_id, definitionId=row(view, "Aufenthaltsräume")["definition"]["id"], objectId=BASE + "Storey/rooms",
           action="reject", comment="Relation of a storey.")
    exported = client.get(f"/api/jobs/{job_id}/ontology-mapping/export.json?download=true")
    assert exported.headers["content-disposition"].endswith(".ontology-mapping.json")
    body = exported.json()
    assert body["artifactType"] == "odos-ontology-mapping" and body["history"] and body["rows"][0]["definition"]["citation"]
    tsv = client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").text
    assert sssom.validate(tsv) == []
    meta = yaml.safe_load("\n".join(line[1:] for line in tsv.splitlines() if line.startswith("#")))
    assert meta["mapping_set_id"] == view["mappingSetId"] and meta["license"] == sssom.UNSPECIFIED_LICENSE
    assert meta["curie_map"]["school_building"] == BASE and "confidence" not in tsv
    lines = [line.split("\t") for line in tsv.splitlines() if not line.startswith("#")]
    header, rows = lines[0], [dict(zip(lines[0], cells)) for cells in lines[1:]]
    assert header[:4] == ["subject_id", "subject_label", "predicate_id", "predicate_modifier"]
    by_object = {r["object_id"]: r for r in rows}
    assert by_object["school_building:OccupiedRoom"]["predicate_id"] == "skos:closeMatch"
    assert by_object["school_building:OccupiedRoom"]["mapping_justification"] == "semapv:ManualMappingCuration"
    assert by_object["school_building:OccupiedRoom"]["reviewer_label"] == "Reviewer A"
    assert by_object["school_building:SchoolBuilding"]["predicate_id"] == "skos:narrowMatch"
    assert by_object["school_building:Storey/rooms"]["predicate_modifier"] == "Not"
    assert all(r["subject_id"].startswith("odosdef:def-") for r in rows)
    with_candidates = client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv?candidates=true").text
    assert sssom.validate(with_candidates) == [] and "semapv:LexicalSimilarityThresholdMatching" in with_candidates
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").text.split("#publication_date")[0] == tsv.split("#publication_date")[0]


def test_the_validator_finds_broken_sssom():
    bad = "#curie_map:\n#  a: \"urn:a:\"\n#mapping_set_id: \"urn:x\"\nsubject_id\tpredicate_id\tobject_id\tmapping_justification\tsimilarity_score\n" \
          "b:1\towl:sameAs\ta:2\tsemapv:Guessing\t1.5\n"
    problems = sssom.validate(bad)
    assert "missing mapping set slot license" in problems
    assert any("prefix of subject_id" in p for p in problems) and any("not a SKOS" in p for p in problems)
    assert any("mapping_justification" in p for p in problems) and any("outside [0, 1]" in p for p in problems)


def test_rdf_ontologies_upload_through_the_api(api):
    client, job_id, _ = api
    view = put_ontology(client, job_id, TURTLE.encode(), "machinery.ttl", "industry").json()
    assert view["ontology"]["format"] == "turtle" and view["ontology"]["version"] == "2.1" and view["ontologySource"] == "industry"
    terms = client.get(f"/api/jobs/{job_id}/ontology-mapping/terms", params={"q": "guard"}).json()
    assert {t["curie"] for t in terms} >= {"fm:Guard", "safety:Guard"}


def test_removing_the_ontology_and_deleting_the_job(api):
    client, job_id, directory = api
    put_ontology(client, job_id)
    assert client.delete(f"/api/jobs/{job_id}/ontology-mapping").status_code == 204
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping").json()["ontology"] is None
    assert odos.api._jobs[job_id]
    assert not (directory / om.DIRECTORY / om.VERSIONS).exists() and om.history(directory)[-1]["type"] == "ontology_removed"
    put_ontology(client, job_id)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    assert not directory.exists() and client.get(f"/api/jobs/{job_id}/ontology-mapping").status_code == 404


def school_v2() -> bytes:
    documents = json.loads(SCHOOL_ONTOLOGY.read_text())
    next(d for d in documents if d.get("@id") == "Storey")["@documentation"]["@comment"] = "Geschoss (version 2)."
    return json.dumps(documents).encode()


def test_ontology_versions_are_kept_until_two_newer_ones_exist(api):
    client, job_id, directory = api
    first = put_ontology(client, job_id).json()["ontology"]["sha256"]
    second = put_ontology(client, job_id, school_v2(), "v2.json").json()["ontology"]["sha256"]
    versions = directory / om.DIRECTORY / om.VERSIONS
    assert {p.name.split(".")[0] for p in versions.iterdir()} == {first, second}
    put_ontology(client, job_id)  # back to the first: the version before it (second) stays readable
    assert {p.name.split(".")[0] for p in versions.iterdir()} == {first, second}
    third = put_ontology(client, job_id, school_v2().replace(b"version 2", b"version 3"), "v3.json").json()["ontology"]["sha256"]
    assert {p.name.split(".")[0] for p in versions.iterdir()} == {first, third}


def test_an_interrupted_upload_leaves_the_previous_mapping_in_force(api, monkeypatch):
    client, job_id, directory = api
    put_ontology(client, job_id)
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    before = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    real = om._write_json

    def crash_on_state(path, value):
        if path.name == om.STATE:
            raise OSError("disk full")
        real(path, value)
    monkeypatch.setattr(om, "_write_json", crash_on_state)
    with pytest.raises(OSError):
        put_ontology(client, job_id, school_v2(), "v2.json")
    monkeypatch.setattr(om, "_write_json", real)
    after = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    assert after["ontology"] == before["ontology"] and after["counts"] == before["counts"]
    assert [e["type"] for e in om.history(directory)] == ["ontology_uploaded", "decision"]  # no event for what did not happen


def test_a_decision_made_on_an_outdated_view_is_refused(api):
    client, job_id, _ = api
    view = put_ontology(client, job_id).json()
    rooms = row(view, "Aufenthaltsräume")
    seen = rooms["revision"]  # both tabs show the same row
    first = decide(client, job_id, definitionId=rooms["definition"]["id"], objectId=BASE + "OccupiedRoom", action="accept",
                   predicate="skos:closeMatch", expectedRevision=seen)
    assert first.status_code == 200 and row(first.json(), "Aufenthaltsräume")["revision"] != seen
    second = decide(client, job_id, definitionId=rooms["definition"]["id"], objectId=BASE + "OccupiedRoom", action="reject",
                    comment="Not the same.", reviewer="Reviewer B", expectedRevision=seen)
    assert second.status_code == 409 and second.headers["X-ODOS-Error"] == "decision_conflict"
    assert row(client.get(f"/api/jobs/{job_id}/ontology-mapping").json(), "Aufenthaltsräume")["decisions"][0]["status"] == "accepted"


def test_a_line_cut_off_in_the_event_log_does_not_hide_the_history(api):
    client, job_id, directory = api
    put_ontology(client, job_id)
    with (directory / om.DIRECTORY / om.EVENTS).open("a") as stream:
        stream.write('{"type": "decis')
    assert [e["type"] for e in client.get(f"/api/jobs/{job_id}/ontology-mapping/history").json()] == ["ontology_uploaded"]


def test_a_new_definition_extractor_makes_the_suggestions_stale(api, monkeypatch):
    client, job_id, directory = api
    put_ontology(client, job_id)
    state = json.loads((directory / om.DIRECTORY / om.STATE).read_text())
    state["definitions"]["extractorVersion"] = "0.0.1"  # as if the suggestions were made by an earlier extractor
    (directory / om.DIRECTORY / om.STATE).write_text(json.dumps(state))
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    assert view["suggestionsStale"] is True
    refused = decide(client, job_id, definitionId=row(view, "Gebäude")["definition"]["id"], objectId=BASE + "SchoolBuilding",
                     action="accept", predicate="skos:narrowMatch")
    assert refused.status_code == 409 and refused.headers["X-ODOS-Error"] == "definitions_changed"


def read_sssom(tsv: str) -> tuple[dict, list[dict]]:
    meta = yaml.safe_load("\n".join(line[1:] for line in tsv.splitlines() if line.startswith("#")))
    lines = [line.split("\t") for line in tsv.splitlines() if not line.startswith("#")]
    return meta, [dict(zip(lines[0], cells)) for cells in lines[1:]]


def expand(curie: str, prefixes: dict) -> str:
    prefix, local = curie.split(":", 1)
    return prefixes[prefix] + local


def test_sssom_round_trip_gives_back_every_current_decision(api):
    client, job_id, _ = api
    view = put_ontology(client, job_id).json()
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom", "skos:exactMatch", "Same room concept.")
    accept(client, job_id, "Gebäude", "SchoolBuilding", "skos:narrowMatch")
    rooms, signs = row(view, "Aufenthaltsräume")["definition"]["id"], row(view, "Werbeanlagen")["definition"]["id"]
    decide(client, job_id, definitionId=rooms, objectId=BASE + "Storey/rooms", action="reject", comment="A relation.")
    decide(client, job_id, definitionId=signs, action="unmappable")
    meta, rows = read_sssom(client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").text)
    prefixes = {**sssom.BUILTIN, **meta["curie_map"]}
    exported = {(expand(r["subject_id"], prefixes), r["predicate_id"], r.get("predicate_modifier", ""), expand(r["object_id"], prefixes))
                for r in rows}
    subject = lambda definition_id: meta["curie_map"]["odosdef"] + definition_id
    stored = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    expected = {(subject(d["definitionId"]), d["predicate"] or "skos:relatedMatch", "Not" if d["status"] == "rejected" else "",
                 d["objectId"] or "https://w3id.org/sssom/NoTermFound")
                for r in stored["rows"] for d in r["decisions"]}
    assert exported == expected and len(expected) == 4
    # direction: the subject is the legal term; skos:narrowMatch says the ontology term (School building) is narrower
    narrow = next(r for r in rows if r["predicate_id"] == "skos:narrowMatch")
    assert narrow["subject_label"] == "Gebäude" and narrow["object_label"] == "School building"
    assert meta["subject_source"] == f"odosdoc:{stored['definitions']['legalJsonSha256']}"


def test_decisions_on_an_earlier_definition_text_are_not_exported(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id).json()
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    decide(client, job_id, definitionId=row(view, "Aufenthaltsräume")["definition"]["id"], objectId=BASE + "Storey/rooms",
           action="reject", comment="A relation.")
    accept(client, job_id, "Gebäude", "SchoolBuilding", "skos:narrowMatch")
    legal = json.loads((directory / "document.json").read_text())
    legal["structure"][1]["children"][1]["text"] = "Aufenthaltsräume sind Räume, in denen sich Menschen nur kurz aufhalten."
    (directory / "document.json").write_text(json.dumps(legal, ensure_ascii=False))
    tsv = client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv?candidates=true").text
    assert sssom.validate(tsv) == []
    _, rows = read_sssom(tsv)
    assert [(r["subject_label"], r["object_label"]) for r in rows] == [("Gebäude", "School building")]  # no stale rows, no stale candidates


def test_candidate_justification_says_whether_the_structure_contributed(api):
    client, job_id, _ = api
    view = put_ontology(client, job_id).json()
    _, rows = read_sssom(client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv?candidates=true").text)
    stages = {(r["definition"]["term"], c["objectId"]): {e["stage"] for e in c["evidence"]} for r in view["rows"] for c in r["candidates"]}
    terms = {t: i for r in view["rows"] for i, t in ((i, v["curie"]) for i, v in r["terms"].items())}
    for r in rows:
        structural = "structural" in stages[(r["subject_label"], terms[r["object_id"]])]
        assert r["mapping_justification"] == ("semapv:CompositeMatching" if structural else "semapv:LexicalSimilarityThresholdMatching")


def test_a_damaged_mapping_is_reported_not_silently_dropped(api):
    client, job_id, directory = api
    put_ontology(client, job_id)
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom")
    (directory / om.DIRECTORY / om.STATE).write_text("{broken")
    response = client.get(f"/api/jobs/{job_id}/ontology-mapping")
    assert response.status_code == 500 and response.headers["X-ODOS-Error"] == "state_unreadable"
    context = client.get(f"/api/jobs/{job_id}/ontology-mapping/llm-context").json()
    assert context["definitionsState"] == "mapping_unreadable" and context["applicableMappings"] == 0


# ── automatic acceptance of unambiguous mappings ──────────────────────────────────────────────────────────────────────


@pytest.mark.auto_accept
def test_unambiguous_mappings_are_accepted_automatically_and_stay_reviewable(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id).json()
    lanes = {r["definition"]["term"]: r["lane"] for r in view["rows"]}
    assert view["counts"]["auto"] == list(lanes.values()).count("auto") >= 1
    assert view["counts"]["auto"] + view["counts"]["review"] + view["counts"]["unmatched"] == 6 and view["counts"]["pending"] < 6
    assert {"auto", "review", "unmatched"} <= set(lanes.values())
    for r in view["rows"]:
        automatic = [d for d in r["decisions"] if d["approval"] == "automatic"]
        if r["lane"] == "auto":  # reliable: top candidate, no warning, never exact, never a mere association
            assert len(automatic) == 1 and automatic[0]["reviewer"] == "automatic matching" and automatic[0]["applies"]
            assert automatic[0]["predicate"] not in ("skos:exactMatch", "skos:relatedMatch") and set(r["warnings"]) <= {"definition_scope_default"}
            assert automatic[0]["objectId"] == r["candidates"][0]["objectId"]
        else:
            assert not automatic and (r["lane"] != "unmatched" or not r["candidates"])
    assert "automatic_acceptance" in [e["type"] for e in om.history(directory)]
    # the accepted mappings reach the rule extraction step like human ones
    context = client.get(f"/api/jobs/{job_id}/ontology-mapping/llm-context").json()
    assert context["definitionsWithMappings"] == view["counts"]["auto"]


@pytest.mark.auto_accept
def test_a_reviewer_can_approve_reject_or_reset_an_automatic_mapping_without_input(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id).json()
    autos = [r for r in view["rows"] if r["lane"] == "auto"]
    assert len(autos) >= 2
    first, second = autos[0], autos[1]
    pair = lambda r: dict(definitionId=r["definition"]["id"], objectId=r["decisions"][0]["objectId"])
    approved = decide(client, job_id, **pair(first), action="accept", reviewer="")
    assert approved.status_code == 200
    r1 = next(r for r in approved.json()["rows"] if r["definition"]["id"] == first["definition"]["id"])
    assert r1["lane"] == "approved" and r1["decisions"][0]["approval"] == "human"
    rejected = decide(client, job_id, **pair(second), action="reject", reviewer="")
    r2 = next(r for r in rejected.json()["rows"] if r["definition"]["id"] == second["definition"]["id"])
    assert sum(rejected.json()["counts"][k] for k in ("auto", "approved", "review", "unmatched", "rejected", "unmappable")) == 6  # each row once
    assert r2["lane"] in ("rejected", "review") and r2["decisions"][0]["status"] == "rejected" and not any(d["applies"] for d in r2["decisions"])
    # a human decision stands when the matching runs again
    again = client.post(f"/api/jobs/{job_id}/ontology-mapping/regenerate").json()
    assert next(r for r in again["rows"] if r["definition"]["id"] == first["definition"]["id"])["lane"] == "approved"
    assert next(r for r in again["rows"] if r["definition"]["id"] == second["definition"]["id"])["lane"] != "auto"
    # a reset automatic mapping is not accepted a second time
    third = autos[2] if len(autos) > 2 else None
    if third:
        decide(client, job_id, **pair(third), action="reset")
        again = client.post(f"/api/jobs/{job_id}/ontology-mapping/regenerate").json()
        assert next(r for r in again["rows"] if r["definition"]["id"] == third["definition"]["id"])["lane"] == "review"


def test_auto_acceptable_needs_a_clear_name_match_without_warnings():
    from odos.ontology_mapping.matching import auto_acceptable
    ev = [{"stage": "lexical", "measure": "normalized_label_equality", "score": 1.0}]
    cand = lambda score, pred="skos:closeMatch", evidence=ev: {"objectId": "a", "score": score, "suggestedPredicate": pred, "evidence": evidence}
    assert auto_acceptable({"candidates": [cand(1.0)], "warnings": []})["objectId"] == "a"
    assert auto_acceptable({"candidates": [cand(1.0), cand(0.85)], "warnings": []})["objectId"] == "a"
    assert auto_acceptable({"candidates": [cand(1.0), cand(0.95)], "warnings": []}) is None  # a close runner-up
    assert auto_acceptable({"candidates": [cand(1.0)], "warnings": ["definition_ambiguous"]}) is None
    assert auto_acceptable({"candidates": [cand(1.0)], "warnings": ["definition_scope_limited", "definition_external_definition"]})
    for doubt in ("definition_deeming", "definition_extension", "term_defined_more_than_once", "definition_duplicate_term",
                  "several_candidates_score_alike", "property_name_shared_by_several_classes"):
        assert auto_acceptable({"candidates": [cand(1.0)], "warnings": [doubt]}) is None
    assert auto_acceptable({"candidates": [cand(1.0)], "warnings": ["definition_scope_default"]})["objectId"] == "a"  # the usual scope
    assert auto_acceptable({"candidates": [cand(1.0, "skos:exactMatch")], "warnings": []}) is None
    assert auto_acceptable({"candidates": [cand(0.8)], "warnings": []}) is None
    assert auto_acceptable({"candidates": [cand(0.95, evidence=[{"stage": "fuzzy", "measure": "x", "score": 0.95}])], "warnings": []}) is None
    assert auto_acceptable({"candidates": [], "warnings": []}) is None
    doc = [{"stage": "synonym", "measure": "documented_name_equality", "score": 0.9}]
    assert auto_acceptable({"candidates": [cand(0.93, evidence=doc)], "warnings": []}, "class")["objectId"] == "a"
    assert auto_acceptable({"candidates": [cand(0.93, evidence=doc)], "warnings": []}, "property") is None  # a quantity of the term
    assert auto_acceptable({"candidates": [cand(0.93, evidence=doc)], "warnings": []}, "property", symbol=True)["objectId"] == "a"
    assert auto_acceptable({"candidates": [cand(1.0)], "warnings": []}, "property")["objectId"] == "a"  # the property's own label


def test_the_whole_ontology_is_readable_for_the_graph_explorer(api):
    client, job_id, _ = api
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping/ontology").json() == {"ontology": None, "terms": []}
    view = put_ontology(client, job_id).json()
    body = client.get(f"/api/jobs/{job_id}/ontology-mapping/ontology").json()
    assert body["ontology"] == view["ontology"]
    terms = {t["id"]: t for t in body["terms"]}
    assert len(terms) == view["ontology"]["termCount"]  # every term, not only the ones the mapping refers to
    # the same summaries as the review rows, so the graph never needs a second shape
    for r in view["rows"]:
        for term_id, summary in r["terms"].items():
            assert terms[term_id] == summary
    # parents, owners and ranges are the ontology's own statements: each names a term of the ontology or an outside IRI
    assert any(t["parents"] for t in terms.values()) and any(t["owner"] for t in terms.values())
    for t in terms.values():
        assert {"id", "label"} <= set(t["owner"] or {"id": 0, "label": 0})
    # reading it changes nothing
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping").json()["rows"] == view["rows"]
