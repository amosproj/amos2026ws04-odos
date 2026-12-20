"""The document queue with PostgreSQL persistence (needs the `odos_test` database, see conftest.py): a backend restart
resumes queued documents in their order, a document cut off by the restart is marked as interrupted, and a failed or
cancelled document is processed again from its stored PDF under the same id."""

import threading
import time
from unittest.mock import patch

import pytest
from conftest import LEGAL_DOCUMENT, MINIMAL_PDF, fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient

from odos.api import NO_STORED_PDF, app
from odos.artifact_names import LEGAL_JSON
from odos.database import connect
from odos.document_repository import create_document, ensure_cancelled_status, finish_document, get_document, \
    mark_interrupted_jobs, requeue_document, update_document_status


@pytest.fixture
def persistent(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ODOS_DATABASE_ENABLED", "1")
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path))
    monkeypatch.delenv("MAX_CONCURRENT_DOCUMENTS", raising=False)
    monkeypatch.delenv("MAX_QUEUED_DOCUMENTS", raising=False)
    return tmp_path


def stored_upload(storage, doc_id: str, name: str, minutes: int, status: str = "queued", stage: str | None = None):
    """A document as an earlier server left it: its row and its uploaded PDF."""
    create_document(doc_id, name, f"{doc_id}/source.pdf")
    with connect() as conn:  # distinct, known queue times
        conn.execute("UPDATE documents SET created_at = NOW() + make_interval(mins => %s), updated_at = NOW() + "
                     "make_interval(mins => %s) WHERE id = %s", (minutes, minutes, doc_id))
    if status != "queued":
        update_document_status(doc_id, status, stage)
    (storage / doc_id).mkdir()
    (storage / doc_id / "source.pdf").write_bytes(MINIMAL_PDF + doc_id.encode())


def test_restart_resumes_queued_documents_in_order_and_marks_the_running_one_interrupted(persistent):
    ensure_cancelled_status()
    stored_upload(persistent, "running", "MBO.pdf", 0, "processing", "extracting")
    stored_upload(persistent, "stopping", "EU.pdf", 1, "processing", "cancelling")
    stored_upload(persistent, "second", "ISO.pdf", 3)
    stored_upload(persistent, "first", "Hamburg.pdf", 2)
    create_document("lost", "lost.pdf", "lost/source.pdf")  # queued, but its PDF is gone
    order = []

    def run(pdf, out_dir, progress):
        order.append(pdf.parent.name)
        return fake_pipeline()(pdf, out_dir, progress)

    with patch("odos.api.run_pipeline", side_effect=run), TestClient(app) as client:
        assert wait_for(client, "first")["status"] == "completed"
        assert wait_for(client, "second")["status"] == "completed"
        running = client.get("/api/jobs/running").json()
        assert running["status"] == "failed" and "interrupted" in running["message"]
        assert client.get("/api/jobs/stopping").json()["status"] == "cancelled"  # its cancellation was already asked for
        lost = client.get("/api/jobs/lost").json()
        assert (lost["status"], lost["message"]) == ("failed", NO_STORED_PDF)
    assert order == ["first", "second"]  # in queue order; the interrupted one is not run again by itself
    assert get_document("first")["legal_json"] == LEGAL_DOCUMENT
    assert get_document("lost")["status"] == "failed"


def test_an_interrupted_document_can_be_retried_under_the_same_id(persistent):
    stored_upload(persistent, "running", "MBO.pdf", 0, "processing", "extracting")
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline()), TestClient(app) as client:
        assert client.get("/api/jobs/running").json()["status"] == "failed"
        retried = client.post("/api/jobs/running/retry")
        assert retried.status_code == 202
        assert (retried.json()["id"], retried.json()["message"]) == ("running", None)
        job = wait_for(client, "running")
        assert job["status"] == "completed"
        assert client.get(f"/api/jobs/running/files/{LEGAL_JSON}").json() == LEGAL_DOCUMENT
        assert [d["id"] for d in client.get("/api/documents").json()] == ["running"]  # still one document
    stored = get_document("running")
    assert (stored["status"], stored["message"], stored["legal_json"]) == ("completed", None, LEGAL_DOCUMENT)


def test_a_failed_upload_is_retried_from_its_stored_pdf(persistent):
    with TestClient(app) as client:
        with patch("odos.api.run_pipeline", side_effect=ValueError("broken")):
            job_id = wait_for(client, upload(client, name="ISO.pdf").json()["id"])["id"]
        assert get_document(job_id)["status"] == "failed"
        with patch("odos.api.run_pipeline", side_effect=fake_pipeline()):
            assert client.post(f"/api/jobs/{job_id}/retry").status_code == 202
            assert wait_for(client, job_id)["status"] == "completed"
    assert get_document(job_id)["document_type"] == "eu_regulation"


def test_requeue_document_clears_the_earlier_outcome(db):
    create_document("d", "a.pdf", "d/source.pdf")
    finish_document("d", "failed", {"pages": 3}, None, "The PDF could not be processed.")
    requeue_document("d")
    stored = get_document("d")
    assert (stored["status"], stored["stage"], stored["message"], stored["summary"], stored["legal_json"]) == ("queued", None, None, {}, None)
    assert mark_interrupted_jobs() == ["d"]


def test_the_library_lists_stage_and_queue_positions(persistent):
    stored_upload(persistent, "a", "MBO.pdf", 0)
    stored_upload(persistent, "b", "Hamburg.pdf", 1)
    gate = threading.Event()

    def run(pdf, out_dir, progress):
        progress("extracting")
        gate.wait(10)
        return fake_pipeline()(pdf, out_dir, progress)

    with patch("odos.api.run_pipeline", side_effect=run), TestClient(app) as client:
        for _ in range(200):
            documents = {d["id"]: d for d in client.get("/api/documents").json()}
            if documents["a"]["stage"] == "extracting":
                break
            time.sleep(0.02)
        assert (documents["a"]["status"], documents["a"]["queuePosition"]) == ("processing", None)
        assert (documents["b"]["status"], documents["b"]["queuePosition"]) == ("queued", 1)
        gate.set()
        wait_for(client, "b")
