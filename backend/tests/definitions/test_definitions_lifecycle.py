"""definitions.json in the document lifecycle: written after processing, kept current with the reviewed Legal JSON,
never stale, failures recorded without failing the document; the API and its persistence. Fictional documents only."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from test_definitions_extraction import GERMAN_LAW, legal, node
from test_technical_standard_parser import Doc

import odos.api
import odos.pipeline as pipeline
from odos import legal_structure_reviews as reviews
from odos.api import app
from odos.artifact_names import DEFINITIONS_JSON, DEFINITIONS_STATUS, DOCLING_RAW, LEGAL_JSON
from odos.definitions import artifacts
from odos.document_repository import get_document
from odos.pipeline import Outcome

NO_DEFINITIONS = legal(node("par-1", "section", "Dieses Gesetz tritt am 1. Januar 2061 in Kraft.", marker="§ 1"))
QUIRLWERK = "par-2/abs-1/nr-1"


def job_directory(tmp_path: Path, document: dict = GERMAN_LAW) -> Path:
    (tmp_path / LEGAL_JSON).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def edit(directory: Path, element: str, text: str) -> None:
    state = reviews.review_view(directory)
    reviews.record_decision(directory, reviews.StructureDecision(elementId=element, reviewer="Reviewer", action="edit", text=text,
                                                                 expectedRevision=state["revision"], sourceSha256=state["sourceSha256"]))


def stored(directory: Path) -> dict:
    return json.loads((directory / DEFINITIONS_JSON).read_text(encoding="utf-8"))


def text_of(document: dict, element: str) -> str:
    return next(d["text"] for d in document["definitions"] if d["provenance"]["anchorElementId"] == element)


# ── storage and stale results ────────────────────────────────────────────────────────────────────────────────────────
def test_written_once_and_reused_while_current(tmp_path):
    directory = job_directory(tmp_path)
    assert artifacts.definitions_status(directory)["state"] == "missing"
    assert artifacts.write_definitions(directory) == {"definitions_status": "current", "definitions_count": 8}
    status = artifacts.definitions_status(directory)
    assert (status["state"], status["count"], status["legalJsonSource"], status["error"]) == ("current", 8, "original", None)
    assert status["legalJsonSha256"] == stored(directory)["legalJsonSha256"] == reviews.digest(GERMAN_LAW)
    with patch.object(artifacts, "extract_definitions", side_effect=AssertionError("extracted again")):
        assert artifacts.current_definitions(directory) == stored(directory)
    assert not list(directory.glob(".*.tmp"))  # atomic writes leave no temporary files


def test_reviewed_text_edit_makes_definitions_stale_and_they_are_extracted_again(tmp_path):
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    before = stored(directory)
    edit(directory, QUIRLWERK, "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;")
    assert artifacts.definitions_status(directory)["state"] == "stale"
    assert stored(directory) == before  # recording a review decision writes no other file
    current = artifacts.current_definitions(directory)
    assert current["legalJsonSource"] == "reviewed" and current["legalJsonSha256"] != before["legalJsonSha256"]
    assert text_of(current, QUIRLWERK) == "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;"
    assert [d["id"] for d in current["definitions"]] == [d["id"] for d in before["definitions"]]
    assert artifacts.definitions_status(directory)["state"] == "current"
    assert json.loads((directory / LEGAL_JSON).read_text(encoding="utf-8")) == GERMAN_LAW  # the original stays unchanged

    state = reviews.review_view(directory)  # resetting the edit returns to the original text
    reviews.record_decision(directory, reviews.StructureDecision(elementId=QUIRLWERK, reviewer="Reviewer", action="reset",
                                                                 expectedRevision=state["revision"], sourceSha256=state["sourceSha256"]))
    assert artifacts.current_definitions(directory) == before


def test_a_newer_extractor_makes_definitions_stale(tmp_path, monkeypatch):
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    monkeypatch.setattr(artifacts, "EXTRACTOR_VERSION", "9.9.9")
    assert artifacts.definitions_status(directory)["state"] == "stale"


@pytest.mark.parametrize("outdated", ["schema", "extractor"])
def test_an_outdated_definitions_json_is_stale_and_extracted_again_from_the_legal_json(tmp_path, outdated):
    """Another schema or extractor version, with a status record that matches the file: nothing is migrated or served,
    the next request extracts the current Definitions JSON from the Legal JSON again."""
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    current = stored(directory)
    old = json.loads(json.dumps(current))
    if outdated == "schema":
        old.update({"$schema": current["$schema"].replace("/1.3/", "/0.9/"), "version": "0.9"})
    else:
        old["extractor"]["version"] = "0.9.0"
    (directory / DEFINITIONS_JSON).write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    status = json.loads((directory / DEFINITIONS_STATUS).read_text(encoding="utf-8"))
    status.update({"extractorVersion": old["extractor"]["version"], "definitionsSha256": reviews.digest(old)})
    (directory / DEFINITIONS_STATUS).write_text(json.dumps(status), encoding="utf-8")
    assert artifacts.definitions_status(directory)["state"] == "stale"
    assert artifacts.current_definitions(directory) == current == stored(directory)
    assert (current["version"], current["extractor"]["version"]) == ("1.3", artifacts.EXTRACTOR_VERSION)
    assert artifacts.definitions_status(directory)["state"] == "current"


def test_a_damaged_or_foreign_definitions_file_is_never_served(tmp_path):
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    good = stored(directory)
    (directory / DEFINITIONS_JSON).write_text("{not json", encoding="utf-8")
    assert artifacts.current_definitions(directory) == good
    (directory / DEFINITIONS_JSON).write_text(json.dumps({**good, "legalJsonSha256": "0" * 64}), encoding="utf-8")
    assert artifacts.current_definitions(directory) == good


def test_a_document_without_definitions_is_current_with_none(tmp_path):
    directory = job_directory(tmp_path, NO_DEFINITIONS)
    assert artifacts.write_definitions(directory) == {"definitions_status": "current", "definitions_count": 0}
    assert stored(directory)["definitions"] == [] and artifacts.definitions_status(directory)["count"] == 0


def test_a_failed_extraction_is_recorded_and_leaves_no_definitions(tmp_path, caplog):
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    edit(directory, QUIRLWERK, "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;")
    with patch.object(artifacts, "extract_definitions", side_effect=RuntimeError("broken rule")):
        with pytest.raises(artifacts.DefinitionsError) as caught:
            artifacts.current_definitions(directory)
    assert (caught.value.status_code, caught.value.code) == (500, "extraction_failed")
    assert "broken rule" not in caught.value.message and "definition extraction failed" in caplog.text
    assert not (directory / DEFINITIONS_JSON).exists()  # the definitions of the unedited text are gone
    status = artifacts.definitions_status(directory)
    assert status["state"] == "failed" and status["error"]["code"] == "extraction_failed" and status["count"] is None
    assert artifacts.current_definitions(directory)["legalJsonSource"] == "reviewed"  # a later request extracts again


def test_missing_legal_json_and_outdated_review_state(tmp_path):
    with pytest.raises(artifacts.DefinitionsError) as caught:
        artifacts.current_definitions(tmp_path)
    assert (caught.value.status_code, caught.value.code) == (404, "legal_json_missing")
    directory = job_directory(tmp_path)
    artifacts.write_definitions(directory)
    edit(directory, QUIRLWERK, "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;")
    job_directory(tmp_path, NO_DEFINITIONS)  # document.json produced again, e.g. by processing it once more
    assert artifacts.write_definitions(directory) == {"definitions_status": "failed", "definitions_error": "structure_review_outdated"}
    assert not (directory / DEFINITIONS_JSON).exists()
    assert json.loads((directory / DEFINITIONS_STATUS).read_text())["error"]["code"] == "structure_review_outdated"


# ── automatic extraction after processing ────────────────────────────────────────────────────────────────────────────
def law(directory: Path) -> None:
    d = Doc(pages=1, header="")
    d.h("§ 1 Anwendungsbereich", 1).x("(1) Dieses erfundene Gesetz gilt fuer Quirlophone.", 1)
    d.h("§ 2 Begriffe", 1).x("(1) Quirlophone sind erdachte Instrumente mit einem Glimmrad.", 1)
    d.save(directory / DOCLING_RAW)


def test_processing_writes_definitions_right_after_the_legal_json(tmp_path, monkeypatch):
    law(tmp_path)
    monkeypatch.setattr(pipeline, "extract_pdf", lambda *a, **k: pytest.fail("Docling must not run again"))
    result = pipeline._run_structured([pipeline.get("german_law")], tmp_path, {}, lambda stage: None)
    assert result.outcome == Outcome.COMPLETED
    assert (result.summary["definitions_status"], result.summary["definitions_count"]) == ("current", 1)
    definitions = stored(tmp_path)
    assert definitions["legalJsonSha256"] == reviews.digest(json.loads((tmp_path / LEGAL_JSON).read_text(encoding="utf-8")))
    assert [(d["term"]["original"], d["text"]) for d in definitions["definitions"]] == [
        ("Quirlophone", "Quirlophone sind erdachte Instrumente mit einem Glimmrad.")]


def test_a_failed_extraction_does_not_fail_the_document(tmp_path, monkeypatch):
    law(tmp_path)
    monkeypatch.setattr(artifacts, "extract_definitions", lambda *a, **k: (_ for _ in ()).throw(ValueError("broken")))
    result = pipeline._run_structured([pipeline.get("german_law")], tmp_path, {}, lambda stage: None)
    assert result.outcome == Outcome.COMPLETED and (tmp_path / LEGAL_JSON).is_file()
    assert (result.summary["definitions_status"], result.summary["definitions_error"]) == ("failed", "extraction_failed")
    assert not (tmp_path / DEFINITIONS_JSON).exists()


# ── API ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=GERMAN_LAW)):
        with TestClient(app) as test_client:
            yield test_client


def completed(client) -> tuple[str, Path]:
    job = wait_for(client, upload(client, name="Quirlwerkgesetz.pdf").json()["id"])
    assert job["status"] == "completed"
    return job["id"], odos.api._storage / job["id"]


def test_api_serves_current_definitions_status_download_and_regeneration(client):
    job_id, directory = completed(client)  # processed before definitions existed: extracted on first request
    assert client.get(f"/api/jobs/{job_id}/definitions/status").json()["state"] == "missing"
    with patch("odos.api.run_pipeline", side_effect=AssertionError("the pipeline must not run again")):
        response = client.get(f"/api/jobs/{job_id}/definitions")
    assert response.status_code == 200
    definitions = response.json()
    assert len(definitions["definitions"]) == 8 and definitions == stored(directory)
    status = client.get(f"/api/jobs/{job_id}/definitions/status").json()
    assert (status["state"], status["count"], status["file"]) == ("current", 8, DEFINITIONS_JSON)
    download = client.get(f"/api/jobs/{job_id}/files/{DEFINITIONS_JSON}?download=true")
    assert download.status_code == 200 and "Quirlwerkgesetz.definitions.json" in download.headers["content-disposition"]
    assert download.json() == definitions
    regenerated = client.post(f"/api/jobs/{job_id}/definitions/regenerate?force=true")
    assert regenerated.status_code == 200 and regenerated.json()["state"] == "current"
    assert [d["id"] for d in stored(directory)["definitions"]] == [d["id"] for d in definitions["definitions"]]


def test_api_answers_with_the_reviewed_text_never_with_stale_definitions(client):
    job_id, directory = completed(client)
    client.get(f"/api/jobs/{job_id}/definitions")
    review = client.get(f"/api/jobs/{job_id}/legal-structure-review").json()
    decision = {"elementId": QUIRLWERK, "action": "edit", "reviewer": "Reviewer", "text": "„Quirlwerk“ eine erdachte Anlage zum Rühren von Wolken;",
                "expectedRevision": review["revision"], "sourceSha256": review["sourceSha256"]}
    assert client.post(f"/api/jobs/{job_id}/legal-structure-review", json=decision).status_code == 200
    assert client.get(f"/api/jobs/{job_id}/definitions/status").json()["state"] == "stale"
    download = client.get(f"/api/jobs/{job_id}/files/{DEFINITIONS_JSON}").json()  # the file route is never stale either
    assert download["legalJsonSource"] == "reviewed" and text_of(download, QUIRLWERK).endswith("zum Rühren von Wolken;")
    assert client.get(f"/api/jobs/{job_id}/definitions").json() == download


def test_api_errors_carry_a_code_and_never_return_stale_definitions(client):
    job_id, directory = completed(client)
    client.get(f"/api/jobs/{job_id}/definitions")
    with patch.object(artifacts, "extract_definitions", side_effect=RuntimeError("broken")):
        response = client.post(f"/api/jobs/{job_id}/definitions/regenerate?force=true")
    assert response.status_code == 500 and response.json()["code"] == "extraction_failed"
    assert client.get(f"/api/jobs/{job_id}/definitions/status").json()["state"] == "failed"
    assert client.get(f"/api/jobs/{job_id}/definitions").status_code == 200  # extracted again once it works
    (directory / LEGAL_JSON).unlink()
    for url in (f"/api/jobs/{job_id}/definitions", f"/api/jobs/{job_id}/definitions/status", f"/api/jobs/{job_id}/files/{DEFINITIONS_JSON}"):
        response = client.get(url)
        assert response.status_code == 404 and response.json()["code"] == "legal_json_missing", url
    assert client.get("/api/jobs/unknown/definitions").status_code == 404


def test_api_refuses_definitions_of_unfinished_documents(client):
    job_id, _ = completed(client)
    odos.api._jobs[job_id].status = "processing"
    assert client.get(f"/api/jobs/{job_id}/definitions").status_code == 409
    assert client.get(f"/api/jobs/{job_id}/definitions/status").status_code == 409
    assert client.post(f"/api/jobs/{job_id}/definitions/regenerate").status_code == 409


# ── persistence (PostgreSQL) ─────────────────────────────────────────────────────────────────────────────────────────
def processing_with_definitions(pdf, out_dir, progress):
    """The fake pipeline plus the real step that follows the Legal JSON in `_run_structured`."""
    result = fake_pipeline(legal=GERMAN_LAW)(pdf, out_dir, progress)
    return result.model_copy(update={"summary": result.summary | pipeline._definitions(out_dir)})


def test_definitions_are_stored_with_the_document_and_survive_a_restart(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ODOS_DATABASE_ENABLED", "1")
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path))
    with patch("odos.api.run_pipeline", side_effect=processing_with_definitions):
        with TestClient(app) as client:
            job_id, directory = completed(client)
            first = client.get(f"/api/jobs/{job_id}/definitions").json()
    row = get_document(job_id)
    assert (row["status"], row["summary"]["definitions_status"], row["summary"]["definitions_count"]) == ("completed", "current", 8)
    with patch.object(artifacts, "extract_definitions", side_effect=AssertionError("extracted again")):
        with TestClient(app) as client:  # restarted: the job is restored from PostgreSQL, its files from ODOS_STORAGE_DIR
            assert client.get(f"/api/jobs/{job_id}/definitions/status").json()["state"] == "current"
            assert client.get(f"/api/jobs/{job_id}/definitions").json() == first
            assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    assert not (tmp_path / job_id).exists()
