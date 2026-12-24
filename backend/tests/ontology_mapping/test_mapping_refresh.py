"""A saved mapping after an update of ODOS or of the legal text: whoever uses it first brings it up to date. No page has to
be opened, decisions of people are kept, automatic ones are judged again, and what cannot be used any more is reported."""

import json
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from synthetic_domains import SCHOOL_LEGAL, SCHOOL_ONTOLOGY

from odos import legal_structure_reviews as lsr
from odos.api import app
from odos.definitions.model import EXTRACTOR_VERSION
from odos.ontology_mapping import refresh, sssom, store
from odos.ontology_mapping.matching import MATCHER_VERSION

BASE = "https://example.invalid/odos/fixtures/school-building/schema#"


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("ODOS_ENV_FILE", str(tmp_path / "no.env"))
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=SCHOOL_LEGAL)):
        with TestClient(app) as client:
            job = wait_for(client, upload(client).json()["id"])
            yield client, job["id"], tmp_path / "jobs" / job["id"]


def put_ontology(client, job_id):
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/ontology", files={"file": ("school.json", SCHOOL_ONTOLOGY.read_bytes())}).json()


def get(client, job_id, path=""):
    return client.get(f"/api/jobs/{job_id}/ontology-mapping{path}").json()


def row(view, term):
    return next(r for r in view["rows"] if r["definition"]["term"] == term)


def decide(client, job_id, view, term, object_id, action="accept", **more):
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/decisions", json={
        "definitionId": row(view, term)["definition"]["id"], "objectId": object_id and BASE + object_id, "action": action, "reviewer": "R", **more})


def preview(client, job_id):
    return client.post(f"/api/jobs/{job_id}/rule-extraction/preview", json={}).json()


def dismiss(client, job_id, notice):
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/dismiss-update", params={"at": notice["at"]}).json()


def another_version(client, job_id, *ids):
    """Upload the same ontology with a changed description of these terms."""
    documents = json.loads(SCHOOL_ONTOLOGY.read_text())
    for document in documents:
        if document.get("@id") in ids:
            document["@documentation"]["@comment"] += " Changed in version 2."
    return client.post(f"/api/jobs/{job_id}/ontology-mapping/ontology", files={"file": ("v2.json", json.dumps(documents).encode())}).json()


def reasons(notice):
    return [(a["term"], a["objectLabel"], a["reason"]) for a in (notice or {"attention": []})["attention"]]


def stored(directory):
    return json.loads((directory / store.DIRECTORY / store.STATE).read_text())


def made_by_an_earlier_version(directory, change=lambda definitions: None, matcher="1.0.0"):
    """The job folder as an earlier ODOS left it: other versions, and definitions that `change` turns into the earlier
    extraction. The decisions were made on those."""
    path = directory / "definitions.json"
    definitions = json.loads(path.read_text())
    definitions["extractor"]["version"] = "1.0.0"
    change(definitions["definitions"])
    path.write_text(json.dumps(definitions, ensure_ascii=False))
    status = json.loads((directory / "definitions_status.json").read_text())
    (directory / "definitions_status.json").write_text(json.dumps({**status, "extractorVersion": "1.0.0", "definitionsSha256": lsr.digest(definitions)}))
    state = stored(directory)
    state.pop("update", None)
    state["definitions"]["extractorVersion"], state["matcher"]["version"] = "1.0.0", matcher
    prints = {d["id"]: store.definition_fingerprint(d) for d in definitions["definitions"]}
    for d in state["decisions"]:
        d["definitionFingerprint"] = prints[d["definitionId"]]
    (directory / store.DIRECTORY / store.STATE).write_text(json.dumps(state, ensure_ascii=False))


def edit_text(directory, text="Aufenthaltsräume sind Räume, in denen sich Menschen nur kurz aufhalten."):
    legal = json.loads((directory / "document.json").read_text())
    legal["structure"][1]["children"][1]["text"] = text
    (directory / "document.json").write_text(json.dumps(legal, ensure_ascii=False))


def test_rule_extraction_uses_the_reviewed_mappings_of_an_earlier_version_without_any_page_opened(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    decide(client, job_id, view, "Gebäude", "SchoolBuilding", "reject", comment="A school only.")
    decide(client, job_id, view, "Werbeanlagen", None, "unmappable")
    before = stored(directory)["decisions"]
    made_by_an_earlier_version(directory)
    answer = preview(client, job_id)  # the first request after the update goes straight to rule extraction
    assert answer["ontologyContext"]["definitionsState"] == "current" and answer["ontologyContext"]["applicableMappings"] == 1
    assert answer["ontologyContext"]["excluded"] == {"rejected": 1, "unmappable": 1} and answer["ontologyUpdate"] is None
    state = stored(directory)
    assert state["decisions"] == before  # accepted, rejected and "no term fits": word for word as they were
    assert state["definitions"]["extractorVersion"] == EXTRACTOR_VERSION and state["matcher"]["version"] == MATCHER_VERSION
    event = store.history(directory)[-1]
    assert event["type"] == "suggestions_regenerated" and event["causes"] == ["definition_extractor", "matcher"]


@pytest.mark.parametrize("path, method", [("definitions", "get"), ("files/definitions.json", "get"), ("definitions/regenerate", "post"),
                                          ("ontology-mapping", "get"), ("ontology-mapping/llm-context", "get"),
                                          ("ontology-mapping/export.json", "get"), ("ontology-mapping/export.sssom.tsv", "get")])
def test_every_way_into_a_document_updates_its_mapping_and_keeps_the_decisions(api, path, method):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    longer = lambda ds: [d.update(text=d["text"] + " Weiterer Satz.") for d in ds if d["term"]["original"] == "Aufenthaltsräume"]
    made_by_an_earlier_version(directory, longer)
    assert getattr(client, method)(f"/api/jobs/{job_id}/{path}").status_code == 200
    assert stored(directory)["matcher"]["version"] == MATCHER_VERSION
    # the same passage of the same text, only cut differently: the reviewer's decision goes on applying
    mine = row(get(client, job_id), "Aufenthaltsräume")
    assert mine["lane"] == "approved" and mine["decisions"][0]["applies"] and mine["returned"] is None
    assert any(e.get("decisionsFollowed") for e in store.history(directory))


def test_an_update_writes_once_and_a_current_mapping_is_left_alone(api):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    path, events = directory / store.DIRECTORY / store.STATE, lambda: len(store.history(directory))
    for expected in (0, 1):  # current already, then made by an earlier version
        count = events()
        for _ in range(3):
            get(client, job_id), preview(client, job_id)
        assert events() == count + expected
        content = path.read_bytes()
        assert refresh.up_to_date(directory)[1] is False and path.read_bytes() == content
        made_by_an_earlier_version(directory)


@pytest.mark.auto_accept
def test_an_earlier_automatic_match_is_judged_again(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    auto = [r for r in view["rows"] if r["lane"] == "auto"]
    waiting = next(r for r in view["rows"] if r["lane"] == "review")
    made_by_an_earlier_version(directory)
    state = stored(directory)  # an earlier matcher had also accepted a suggestion that waits for a person today
    state["decisions"].append({**auto[0]["decisions"][0], "definitionId": waiting["definition"]["id"], "objectId": waiting["candidates"][0]["objectId"],
                               "objectFingerprint": store.term_fingerprint(store.read(directory)[1].by_id()[waiting["candidates"][0]["objectId"]]),
                               "definitionFingerprint": store.definition_fingerprint(next(
                                   d for d in json.loads((directory / "definitions.json").read_text())["definitions"] if d["id"] == waiting["definition"]["id"]))})
    for key in ("applies", "notApplicableReason"):
        state["decisions"][-1].pop(key)
    (directory / store.DIRECTORY / store.STATE).write_text(json.dumps(state))
    answer = preview(client, job_id)
    assert answer["ontologyContext"]["applicableMappings"] == len(auto)  # the good ones stay, the doubtful one is not used
    term = waiting["definition"]["term"]
    assert [(a["term"], a["reason"], a["objectLabel"]) for a in answer["ontologyUpdate"]["attention"]] == [
        (term, "automatic_match_withdrawn", waiting["terms"][waiting["candidates"][0]["objectId"]]["label"])]
    view = get(client, job_id)
    assert row(view, term)["lane"] == "review" and row(view, term)["returned"] == "automatic_match_withdrawn"
    assert view["update"]["attention"] == answer["ontologyUpdate"]["attention"]
    # the notice stays until somebody decides (here) or dismisses it (below)
    assert preview(client, job_id)["ontologyUpdate"] is not None
    decide(client, job_id, view, term, waiting["candidates"][0]["objectId"].removeprefix(BASE))
    assert get(client, job_id)["update"] is None and preview(client, job_id)["ontologyUpdate"] is None


def test_decisions_without_their_definition_are_kept_reported_and_apply_again_when_it_returns(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    decide(client, job_id, view, "Geschosse", "Storey")
    original = (directory / "document.json").read_text()
    edit_text(directory, "Der Bauherr teilt die Nutzung mit.")  # no definition any more
    answer = preview(client, job_id)
    assert answer["ontologyContext"]["applicableMappings"] == 1 and answer["ontologyContext"]["excluded"] == {"definition_removed": 1}
    lost = {"term": "Aufenthaltsräume", "objectLabel": "Room for staying (Aufenthaltsraum)", "status": "accepted", "approval": "human", "reason": "definition_removed"}
    assert [{k: a[k] for k in lost} for a in answer["ontologyUpdate"]["attention"]] == [lost]
    edit_text(directory, "Der Bauherr teilt die Nutzung schriftlich mit.")  # another edit: still reported, once
    assert len(preview(client, job_id)["ontologyUpdate"]["attention"]) == 1
    assert preview(client, job_id)["ontologyUpdate"]["causes"] == ["legal_text"]
    state = stored(directory)
    (directory / store.DIRECTORY / store.STATE).write_text(json.dumps({**state, "matcher": {**state["matcher"], "version": "0"}}))
    assert preview(client, job_id)["ontologyUpdate"]["causes"] == ["legal_text", "matcher"]  # what is still listed keeps its cause
    dismissed = dismiss(client, job_id, preview(client, job_id)["ontologyUpdate"])
    assert dismissed["update"] is None and dismissed["counts"]["approved"] == 1
    edit_text(directory, "Der Bauherr teilt die Nutzung vorab mit.")
    assert preview(client, job_id)["ontologyUpdate"] is None  # not reported again
    (directory / "document.json").write_text(original)
    view = get(client, job_id)
    assert row(view, "Aufenthaltsräume")["lane"] == "approved" and view["counts"]["applicable"] == 2


def test_a_changed_definition_needs_a_new_look_everywhere(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    edit_text(directory)
    view = get(client, job_id)
    mine = row(view, "Aufenthaltsräume")
    assert mine["lane"] == "review" and mine["returned"] == mine["decisions"][0]["notApplicableReason"] == "definition_changed"
    assert view["counts"]["approved"] == view["counts"]["applicable"] == view["counts"]["accepted"] == 0
    assert "OccupiedRoom" not in client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").text  # page and export agree
    assert decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom", expectedRevision=mine["revision"]).status_code == 200
    view = get(client, job_id)
    assert row(view, "Aufenthaltsräume")["lane"] == "approved" and view["update"] is None
    tsv = client.get(f"/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv").text
    assert "OccupiedRoom" in tsv and sssom.validate(tsv) == []


def test_an_outdated_approval_does_not_stand_in_the_way_of_another_decision(api):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    assert decide(client, job_id, get(client, job_id), "Aufenthaltsräume", None, "unmappable").status_code == 409  # still in force
    edit_text(directory)
    assert decide(client, job_id, get(client, job_id), "Aufenthaltsräume", None, "unmappable").status_code == 200
    mine = row(get(client, job_id), "Aufenthaltsräume")
    assert mine["lane"] == "unmappable" and [d["status"] for d in mine["decisions"]] == ["unmappable"]
    assert [e["status"] for e in store.history(directory) if e["type"] == "decision"] == ["accepted", "unmappable"]  # the history keeps both


def test_a_decision_on_a_page_opened_before_the_update_is_refused(api):
    client, job_id, directory = api
    old = put_ontology(client, job_id)
    edit_text(directory)
    refused = decide(client, job_id, old, "Aufenthaltsräume", "OccupiedRoom")
    assert refused.status_code == 409 and refused.headers["X-ODOS-Error"] == "definitions_changed"
    # also when another tab has caused the update meanwhile: the row the decision was made on is no longer the same
    refused = decide(client, job_id, old, "Aufenthaltsräume", "OccupiedRoom", expectedRevision=row(old, "Aufenthaltsräume")["revision"])
    assert refused.status_code == 409 and refused.headers["X-ODOS-Error"] == "decision_conflict"
    assert stored(directory)["decisions"] == []


def test_a_restart_and_a_new_document_need_no_update(api):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    made_by_an_earlier_version(directory)
    earlier = store.read(directory)[0]
    first, updated = refresh.up_to_date(directory)
    assert updated and earlier["decisions"] == stored(directory)["decisions"]
    content = (directory / store.DIRECTORY / store.STATE).read_bytes()
    assert refresh.up_to_date(directory) == (first, False)  # as another server process would find it
    assert (directory / store.DIRECTORY / store.STATE).read_bytes() == content
    second = wait_for(client, upload(client).json()["id"])["id"]
    assert preview(client, second)["ontologyContext"] is None and preview(client, second)["ontologyUpdate"] is None
    assert not (directory.parent / second / store.DIRECTORY).exists()


def parsed_by_an_earlier_version(directory):
    """The stored form of the ontology without the languages of its descriptions, as the parser wrote it before."""
    path = next((directory / store.DIRECTORY / store.VERSIONS).glob("*.json"))
    ontology = json.loads(path.read_text())
    for term in ontology["terms"]:
        term.pop("descriptions")
    path.write_text(json.dumps(ontology, ensure_ascii=False))
    return path


def test_an_update_reads_the_ontology_file_again(api):
    """An existing document gets what a new upload of the same ontology would give, and keeps its decisions."""
    client, job, directory = api
    view = put_ontology(client, job)
    fresh, path = stored(directory)["suggestions"], next((directory / store.DIRECTORY / store.VERSIONS).glob("*.json"))
    parsed = path.read_text()
    decide(client, job, view, "Aufenthaltsräume", "OccupiedRoom")
    decisions = stored(directory)["decisions"]
    made_by_an_earlier_version(directory)
    parsed_by_an_earlier_version(directory)
    preview(client, job)
    assert path.read_text() == parsed and stored(directory)["suggestions"] == fresh
    assert [(d["definitionId"], d["objectId"], d["approval"]) for d in stored(directory)["decisions"]] == [(d["definitionId"], d["objectId"], d["approval"]) for d in decisions]


@pytest.mark.parametrize("damage", [lambda source: source.unlink(), lambda source: source.write_bytes(b"{"),
                                    lambda source: source.write_bytes(source.read_bytes() + b"\n")])  # not the file that was uploaded
def test_an_update_without_a_readable_ontology_file_uses_the_stored_form(api, damage):
    client, job, directory = api
    view = put_ontology(client, job)
    decide(client, job, view, "Aufenthaltsräume", "OccupiedRoom")
    made_by_an_earlier_version(directory)
    damage(next((directory / store.DIRECTORY / store.VERSIONS).glob("*.source")))
    preview(client, job)
    assert stored(directory)["matcher"]["version"] == MATCHER_VERSION
    assert [d["objectId"] for d in stored(directory)["decisions"] if d["approval"] == "human"] == [BASE + "OccupiedRoom"]


def test_a_mapping_that_cannot_be_updated_never_stops_the_extraction_and_says_why(api):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    made_by_an_earlier_version(directory)
    with patch("odos.definitions.artifacts.extract_definitions", side_effect=RuntimeError("broken")):
        answer = preview(client, job_id)
    assert answer["readyChunks"] and answer["ontologyContext"]["applicableMappings"] == 0
    assert answer["ontologyContext"]["definitionsState"] == "failed" and answer["ontologyContext"]["excluded"] == {"definitions_not_current": 1}
    assert len(stored(directory)["decisions"]) == 1  # nothing lost
    (directory / store.DIRECTORY / store.STATE).write_text("{broken")
    assert preview(client, job_id)["ontologyContext"]["definitionsState"] == "mapping_unreadable"
    assert client.get(f"/api/jobs/{job_id}/definitions").status_code == 200  # the definitions themselves are still served
    assert client.get(f"/api/jobs/{job_id}/ontology-mapping").status_code == 500


def test_a_new_ontology_version_reports_the_decisions_it_could_not_keep(api):
    client, job_id, _ = api
    decide(client, job_id, put_ontology(client, job_id), "Geschosse", "Storey")
    view = another_version(client, job_id, "Storey")
    assert reasons(view["update"]) == [("Geschosse", "Storey", "ontology_term_changed")]
    assert row(view, "Geschosse")["lane"] == "review" and row(view, "Geschosse")["returned"] == "ontology_term_changed"


@pytest.mark.auto_accept
@pytest.mark.parametrize("action", ["reject", "broad", "reset", "accept and reset"])
def test_a_new_ontology_version_never_overrides_a_person_with_an_automatic_match(api, action):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    mine = next(r for r in view["rows"] if r["lane"] == "auto")
    term, name = mine["definition"]["term"], mine["decisions"][0]["objectId"].removeprefix(BASE)
    if action == "broad":  # the relation corrected by a person
        decide(client, job_id, view, term, name, predicate="skos:broadMatch")
    else:
        for step in action.split(" and "):
            assert decide(client, job_id, view, term, name, step).status_code == 200
    if "reset" in action:  # also with the very same file
        assert row(put_ontology(client, job_id), term)["lane"] == "review"
    view = another_version(client, job_id, name)
    assert row(view, term)["lane"] == "review" and row(view, term)["decisions"] == []
    assert [x[2] for x in reasons(view["update"])] == ([] if "reset" in action else ["ontology_term_changed"])


def test_every_unusable_mapping_is_reported_until_it_is_looked_at(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    decide(client, job_id, view, "Geschosse", "Storey")
    decide(client, job_id, view, "Geschosse", "SchoolBuilding")  # two mappings of one definition
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    decide(client, job_id, view, "Werbeanlagen", None, "unmappable")
    edit_text(directory)
    assert [x[0::2] for x in reasons(get(client, job_id)["update"])] == [("Aufenthaltsräume", "definition_changed")]
    view = another_version(client, job_id, "Storey")  # unread entries stay; the mapping that remains does not hide the lost one,
    assert sorted(reasons(view["update"])) == [        # and what had no fitting term may have one in the new version
        ("Aufenthaltsräume", "Room for staying (Aufenthaltsraum)", "definition_changed"), ("Geschosse", "Storey", "ontology_term_changed"),
        ("Werbeanlagen", None, "other_ontology_version")]
    assert row(view, "Geschosse")["lane"] == "approved"
    decide(client, job_id, view, "Geschosse", "SchoolBuilding")  # another mapping says nothing about the lost one
    assert [x[0] for x in reasons(get(client, job_id)["update"])] == ["Aufenthaltsräume", "Geschosse", "Werbeanlagen"]
    decide(client, job_id, view, "Geschosse", "Storey")
    assert [x[0] for x in reasons(get(client, job_id)["update"])] == ["Aufenthaltsräume", "Werbeanlagen"]


def test_confirming_one_of_two_returned_mappings_keeps_the_other_in_the_notice(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    for name in ("OccupiedRoom", "Storey"):
        decide(client, job_id, view, "Aufenthaltsräume", name)
    edit_text(directory)
    view = get(client, job_id)
    assert len(view["update"]["attention"]) == 2
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    view = get(client, job_id)
    assert [x[1:] for x in reasons(view["update"])] == [("Storey", "definition_changed")] and row(view, "Aufenthaltsräume")["lane"] == "approved"
    decide(client, job_id, view, "Aufenthaltsräume", "Storey", "reset")
    assert get(client, job_id)["update"] is None


def test_dismissing_a_notice_does_not_hide_a_later_one(api):
    client, job_id, directory = api
    view = put_ontology(client, job_id)
    decide(client, job_id, view, "Aufenthaltsräume", "OccupiedRoom")
    decide(client, job_id, view, "Geschosse", "Storey")
    edit_text(directory)
    shown = get(client, job_id)["update"]
    legal = json.loads((directory / "document.json").read_text())
    legal["structure"][1]["children"] = [c for c in legal["structure"][1]["children"] if "Geschosse" not in json.dumps(c, ensure_ascii=False)]
    (directory / "document.json").write_text(json.dumps(legal, ensure_ascii=False))
    assert [x[0] for x in reasons(dismiss(client, job_id, shown)["update"])] == ["Aufenthaltsräume", "Geschosse"]
    assert dismiss(client, job_id, get(client, job_id)["update"])["update"] is None


@pytest.mark.parametrize("interruption", ["stopped", "failed"])
def test_an_interrupted_update_is_completed_by_the_next_request(api, interruption):
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")

    def cut(definitions):
        mine = next(d for d in definitions if d["term"]["original"] == "Aufenthaltsräume")
        mine["text"] = mine["text"][:40]

    made_by_an_earlier_version(directory, cut)
    broken = "odos.ontology_mapping.store.refresh" if interruption == "stopped" else "odos.definitions.artifacts.extract_definitions"
    with patch(broken, side_effect=RuntimeError("the process stops here")):
        try:
            refresh.up_to_date(directory)
        except Exception as error:
            assert "stops here" in str(error) or interruption == "failed"
    made_again = json.loads((directory / "definitions_status.json").read_text())
    if interruption == "failed":  # the failure is remembered until the text or the version changes
        (directory / "definitions_status.json").write_text(json.dumps({**made_again, "extractorVersion": "1.0.0"}))
    answer = preview(client, job_id)
    assert answer["ontologyContext"]["applicableMappings"] == 1 and answer["ontologyUpdate"] is None
    assert row(get(client, job_id), "Aufenthaltsräume")["lane"] == "approved"
    assert not (directory / store.DIRECTORY / refresh.EARLIER).exists()


def test_a_file_left_by_an_update_that_finished_is_not_mistaken_for_the_definitions_of_the_decisions(api):
    """The process stopped after the mapping was written and before the copy of the earlier definitions was removed."""
    client, job_id, directory = api
    decide(client, job_id, put_ontology(client, job_id), "Aufenthaltsräume", "OccupiedRoom")
    made_by_an_earlier_version(directory)
    left = (directory / "definitions.json").read_text()
    get(client, job_id)
    (directory / store.DIRECTORY / refresh.EARLIER).write_text(left)
    edit_text(directory)
    assert [x[0::2] for x in reasons(preview(client, job_id)["ontologyUpdate"])] == [("Aufenthaltsräume", "definition_changed")]
    assert not (directory / store.DIRECTORY / refresh.EARLIER).exists()
