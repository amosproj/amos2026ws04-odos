"""The document processing queue behind batch uploads (no database): order, isolation of failures, queue positions,
cancellation, retry, the MAX_CONCURRENT_DOCUMENTS / MAX_QUEUED_DOCUMENTS limits and the cross-process slots."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import LEGAL_DOCUMENT, upload, wait_for
from fastapi.testclient import TestClient

import odos.api
from odos.api import app, max_concurrent_documents, max_queued_documents
from odos.artifact_names import DOCUMENT_MODEL, LEGAL_JSON
from odos.pipeline import Outcome, PipelineResult
from odos.processing_slots import ProcessingSlots


@pytest.fixture
def api(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.delenv("MAX_CONCURRENT_DOCUMENTS", raising=False)
    monkeypatch.delenv("MAX_QUEUED_DOCUMENTS", raising=False)
    with TestClient(app) as client:
        yield client


class Recorder:
    """A fake pipeline that records which document runs when, blocks each run until released, and can fail one."""

    def __init__(self, fail: set[str] = frozenset()):
        self.order: list[str] = []
        self.running = 0
        self.peak = 0
        self.fail = set(fail)
        self.gates: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def gate(self, name: str) -> threading.Event:
        with self._lock:
            return self.gates.setdefault(name, threading.Event())

    def __call__(self, pdf: Path, out_dir: Path, progress):
        name = pdf.read_bytes().split(b"%%name:")[1].split(b"\n")[0].decode()
        with self._lock:
            self.order.append(name)
            self.running += 1
            self.peak = max(self.peak, self.running)
        try:
            progress("extracting")
            assert self.gate(name).wait(10), f"{name} was never released"
            if name in self.fail:
                raise ValueError("broken PDF")
            (out_dir / LEGAL_JSON).write_text(json.dumps(LEGAL_DOCUMENT | {"title": name}), encoding="utf-8")
            (out_dir / DOCUMENT_MODEL).write_text(json.dumps({"name": name}), encoding="utf-8")
            return PipelineResult(outcome=Outcome.COMPLETED, summary={"pages": 1, "docling_warnings": []})
        finally:
            with self._lock:
                self.running -= 1


def pdf(name: str) -> bytes:
    return f"%PDF-1.4\n%%name:{name}\n%%EOF\n".encode()


def submit(client, *names: str) -> dict[str, str]:
    ids = {}
    for name in names:
        response = upload(client, pdf(name), f"{name}.pdf")
        assert response.status_code == 202, response.text
        ids[name] = response.json()["id"]
    return ids


def until(condition, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def status(client, job_id: str) -> dict:
    return client.get(f"/api/jobs/{job_id}").json()


def test_documents_are_processed_one_at_a_time_in_upload_order(api):
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "MBO", "Hamburg", "EU", "ISO")
        until(lambda: run.order == ["MBO"])
        assert [status(api, ids[n])["queuePosition"] for n in ("MBO", "Hamburg", "EU", "ISO")] == [None, 1, 2, 3]
        assert status(api, ids["MBO"])["status"] == "processing"
        for name in ("MBO", "Hamburg", "EU", "ISO"):
            run.gate(name).set()
        for job_id in ids.values():
            assert wait_for(api, job_id)["status"] == "completed"
    assert run.order == ["MBO", "Hamburg", "EU", "ISO"]
    assert run.peak == 1  # the default limit: never two Docling runs at once
    # every document has its own id and its own results
    assert len(set(ids.values())) == 4
    for name, job_id in ids.items():
        assert api.get(f"/api/jobs/{job_id}/files/{LEGAL_JSON}").json()["title"] == name


def test_a_failed_document_does_not_block_the_queue(api):
    run = Recorder(fail={"broken"})
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "broken", "MBO")
        run.gate("broken").set()
        run.gate("MBO").set()
        assert wait_for(api, ids["broken"])["status"] == "failed"
        assert wait_for(api, ids["MBO"])["status"] == "completed"
    assert run.order == ["broken", "MBO"]


def test_an_invalid_file_is_refused_and_the_next_upload_is_queued(api):
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run):
        assert upload(api, b"not a pdf", "notes.pdf").status_code == 415
        ids = submit(api, "MBO")
        run.gate("MBO").set()
        assert wait_for(api, ids["MBO"])["status"] == "completed"
    assert run.order == ["MBO"]


def test_cancelling_a_queued_document_skips_it_and_moves_the_others_up(api):
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "MBO", "Hamburg", "EU")
        until(lambda: run.order == ["MBO"])
        cancelled = api.post(f"/api/jobs/{ids['Hamburg']}/cancel").json()
        assert (cancelled["status"], cancelled["queuePosition"]) == ("cancelled", None)
        assert status(api, ids["EU"])["queuePosition"] == 1
        run.gate("MBO").set()
        run.gate("EU").set()
        assert wait_for(api, ids["EU"])["status"] == "completed"
    assert run.order == ["MBO", "EU"]  # the cancelled document was never processed


def test_retry_without_a_stored_pdf_asks_for_a_new_upload(api):
    run = Recorder(fail={"broken"})
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "broken")
        run.gate("broken").set()
        wait_for(api, ids["broken"])
    response = api.post(f"/api/jobs/{ids['broken']}/retry")
    assert response.status_code == 409  # without the database the upload is not kept
    assert "Upload it again" in response.json()["detail"]


def test_retry_queues_the_same_document_again_behind_the_waiting_ones(api, monkeypatch):
    run = Recorder(fail={"broken"})
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "broken")
        run.gate("broken").set()
        wait_for(api, ids["broken"])
        # as with the database: the uploaded PDF is still there
        (odos.api._storage / ids["broken"] / odos.api.SOURCE_PDF).write_bytes(pdf("broken"))
        hold = submit(api, "MBO")
        until(lambda: run.order == ["broken", "MBO"])
        submit(api, "EU")
        run.fail.clear()
        run.gates.pop("broken")
        retried = api.post(f"/api/jobs/{ids['broken']}/retry")
        assert retried.status_code == 202
        assert (retried.json()["id"], retried.json()["status"], retried.json()["queuePosition"]) == (ids["broken"], "queued", 2)
        assert retried.json()["message"] is None
        for name in ("MBO", "EU", "broken"):
            run.gate(name).set()
        assert wait_for(api, ids["broken"])["status"] == "completed"
        assert wait_for(api, hold["MBO"])["status"] == "completed"
    assert run.order == ["broken", "MBO", "EU", "broken"]


def test_only_failed_or_cancelled_documents_can_be_retried(api):
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run):
        ids = submit(api, "MBO")
        until(lambda: run.order == ["MBO"])
        assert api.post(f"/api/jobs/{ids['MBO']}/retry").status_code == 409  # still processing
        run.gate("MBO").set()
        wait_for(api, ids["MBO"])
        assert api.post(f"/api/jobs/{ids['MBO']}/retry").status_code == 409  # completed
    assert api.post("/api/jobs/unknown/retry").status_code == 404


def test_the_queue_is_bounded(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.setenv("MAX_QUEUED_DOCUMENTS", "2")
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run), TestClient(app) as api:
        ids = submit(api, "MBO")
        until(lambda: run.order == ["MBO"])  # processing, so no longer waiting
        submit(api, "Hamburg", "EU")
        refused = upload(api, pdf("ISO"), "ISO.pdf")
        assert refused.status_code == 429
        assert "Too many documents" in refused.json()["detail"]
        assert len(list(odos.api._storage.iterdir())) == 4  # three jobs and the slot locks: nothing of the refused upload
        for name in ("MBO", "Hamburg", "EU"):
            run.gate(name).set()
        wait_for(api, ids["MBO"])


def test_two_documents_at_a_time_when_configured(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.setenv("MAX_CONCURRENT_DOCUMENTS", "2")
    run = Recorder()
    with patch("odos.api.run_pipeline", side_effect=run), TestClient(app) as api:
        ids = submit(api, "MBO", "Hamburg", "EU")
        until(lambda: sorted(run.order) == ["Hamburg", "MBO"])
        time.sleep(0.1)
        # Both start at once, in either order; the third waits for a free slot.
        assert sorted(run.order) == ["Hamburg", "MBO"] and run.peak == 2
        assert status(api, ids["EU"])["queuePosition"] == 1
        run.gate("Hamburg").set()
        until(lambda: run.order[2:] == ["EU"])
        run.gate("MBO").set()
        run.gate("EU").set()
        for job_id in ids.values():
            assert wait_for(api, job_id)["status"] == "completed"
    assert run.peak == 2


@pytest.mark.parametrize(("value", "expected"), [(None, 1), ("1", 1), ("2", 2), ("0", 1), ("-3", 1), ("99", 8), ("two", 1)])
def test_max_concurrent_documents_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("MAX_CONCURRENT_DOCUMENTS", raising=False)
    else:
        monkeypatch.setenv("MAX_CONCURRENT_DOCUMENTS", value)
    assert max_concurrent_documents() == expected


def test_max_queued_documents_default(monkeypatch):
    monkeypatch.delenv("MAX_QUEUED_DOCUMENTS", raising=False)
    assert max_queued_documents() == 50


# ── the limit across processes ──────────────────────────────────────────────────────────────────────────────────────

HOLDER = """
import sys, time
from pathlib import Path
from odos.processing_slots import ProcessingSlots
with ProcessingSlots(Path(sys.argv[1]), 1).acquire() as slot:
    print(slot, flush=True)
    time.sleep(30)
"""


def test_slots_hold_the_limit_across_processes(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", HOLDER, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "0"  # another API process holds the only slot
        slots = ProcessingSlots(tmp_path, 1, poll_seconds=0.02)
        started = time.monotonic()
        with slots.acquire(give_up=lambda: time.monotonic() - started > 0.3) as slot:
            assert slot is None  # never got one while the other process ran
        child.kill()  # the operating system releases the lock of a process that died
        child.wait()
        with slots.acquire(give_up=lambda: True) as slot:
            assert slot == 0
    finally:
        child.kill()


def test_slots_within_one_process(tmp_path):
    slots = ProcessingSlots(tmp_path, 2, poll_seconds=0.01)
    with slots.acquire() as a, slots.acquire() as b:
        assert {a, b} == {0, 1}
        with slots.acquire(give_up=lambda: True) as c:
            assert c is None
    with slots.acquire() as again:
        assert again == 0
