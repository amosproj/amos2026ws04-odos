"""The document queue together with Docling's child process (`extract_pdf`): MAX_CONCURRENT_DOCUMENTS bounds the
number of running children, a child killed for lack of memory fails only its own document, stopping a document
terminates its child at once (and only its child), the time limit fails only its document, and no child process or
processing slot is left behind.

The children are real processes started by the real `extract_pdf`; only the program they run is a stand-in for
Docling. Each child waits until the test writes a `go` file into its job directory."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import LEGAL_DOCUMENT, upload
from fastapi.testclient import TestClient

import odos.api
import odos.docling_extraction as de
from odos.api import CANCELLED_DOCUMENT, OUT_OF_MEMORY_MESSAGE, TIMEOUT_MESSAGE, app
from odos.artifact_names import DOCUMENT_MODEL, LEGAL_JSON
from odos.pipeline import Outcome, PipelineResult
from odos.processing_slots import ProcessingSlots

REAL_POPEN = subprocess.Popen

# argv: pdf, out_dir, result_file. Records its pid, dies like an OOM kill for an "oom" PDF, else waits for `go`.
CHILD = """
import json, os, pathlib, signal, sys, time
pdf, out, result = (pathlib.Path(a) for a in sys.argv[1:4])
(out / "child.pid.new").write_text(str(os.getpid()))
(out / "child.pid.new").replace(out / "child.pid")  # in one step: a test that sees the file can read the pid
if b"oom" in pdf.read_bytes():
    os.kill(os.getpid(), signal.SIGKILL)
deadline = time.monotonic() + 20
while not (out / "go").exists() and time.monotonic() < deadline:
    time.sleep(0.02)
result.write_text(json.dumps({"source": str(pdf), "json_path": str(out / "docling_raw.json"),
    "markdown_path": str(out / "extracted.md"), "status": "success", "pages": 1, "text_items": 1, "tables": 0,
    "warnings": []}))
"""


class Children:
    """subprocess.Popen for extract_pdf's child: starts CHILD and counts how many children are alive at once."""

    def __init__(self):
        self.procs: list[subprocess.Popen] = []
        self.peak = 0
        self._lock = threading.Lock()

    @property
    def running(self) -> int:
        with self._lock:
            return sum(p.poll() is None for p in self.procs)

    def __call__(self, cmd, **kwargs):
        proc = REAL_POPEN([sys.executable, "-c", CHILD, *cmd[3:]], **kwargs)
        with self._lock:
            self.procs.append(proc)
            # a child starts only after the previous one in its slot was reaped: the count at each start is the peak
            self.peak = max(self.peak, sum(p.poll() is None for p in self.procs))
        return proc


def pipeline(pdf: Path, out_dir: Path, progress):
    """run_pipeline with the real Docling step (extract_pdf and its child) and a minimal parser step."""
    progress("extracting")
    de.extract_pdf(pdf, out_dir)
    progress("normalizing")
    (out_dir / LEGAL_JSON).write_text(json.dumps(LEGAL_DOCUMENT), encoding="utf-8")
    (out_dir / DOCUMENT_MODEL).write_text("{}", encoding="utf-8")
    return PipelineResult(outcome=Outcome.COMPLETED, summary={"pages": 1, "docling_warnings": []})


@pytest.fixture
def client_with(monkeypatch):
    """A TestClient factory for a given MAX_CONCURRENT_DOCUMENTS, with the stand-in children counted."""
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)
    monkeypatch.delenv("MAX_QUEUED_DOCUMENTS", raising=False)
    children = Children()
    monkeypatch.setattr(de.subprocess, "Popen", children)

    def make(concurrency: int):
        monkeypatch.setenv("MAX_CONCURRENT_DOCUMENTS", str(concurrency))
        return children, TestClient(app)

    with patch("odos.api.run_pipeline", side_effect=pipeline):
        yield make


def submit(client, *names: str) -> dict[str, str]:
    ids = {}
    for name in names:
        response = upload(client, f"%PDF-1.4\n%%{name}\n%%EOF\n".encode(), f"{name}.pdf")
        assert response.status_code == 202, response.text
        ids[name] = response.json()["id"]
    return ids


def until(condition, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def job(client, job_id: str) -> dict:
    return client.get(f"/api/jobs/{job_id}").json()


def finished(client, job_id: str) -> dict:
    until(lambda: job(client, job_id)["status"] not in ("queued", "processing"))
    return job(client, job_id)


def started(job_id: str) -> bool:
    return (odos.api._storage / job_id / "child.pid").is_file()


def release(job_id: str) -> None:
    (odos.api._storage / job_id / "go").touch()


def child_pid(job_id: str) -> int:
    return int((odos.api._storage / job_id / "child.pid").read_text())


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def assert_all_slots_free(limit: int) -> None:
    slots = ProcessingSlots(odos.api._storage / ".processing-slots", limit)
    held = []
    try:
        for _ in range(limit):  # each acquire takes the next free slot; give up at once if there is none
            cm = slots.acquire(give_up=lambda: True)
            held.append(cm)
            assert cm.__enter__() is not None, "a processing slot is still held"
    finally:
        for cm in reversed(held):
            cm.__exit__(None, None, None)


def test_two_children_at_a_time_and_an_oom_kill_fails_only_its_document(client_with):
    children, client = client_with(2)
    with client:
        ids = submit(client, "MBO", "Hamburg", "oom", "EU")
        until(lambda: started(ids["MBO"]) and started(ids["Hamburg"]))
        time.sleep(0.3)
        assert children.running == 2 and not started(ids["oom"])  # the third waits for a free slot
        assert job(client, ids["oom"])["queuePosition"] == 1

        release(ids["MBO"])  # a finished child frees its slot: the next document starts
        assert finished(client, ids["MBO"])["status"] == "completed"
        oom = finished(client, ids["oom"])  # its child is SIGKILLed, as by the kernel's OOM killer
        assert (oom["status"], oom["message"]) == ("failed", OUT_OF_MEMORY_MESSAGE)
        assert job(client, ids["Hamburg"])["status"] == "processing"  # the other running document is unaffected
        until(lambda: started(ids["EU"]))  # and the failed one's slot goes to the next in the queue

        release(ids["Hamburg"])
        release(ids["EU"])
        for name in ("Hamburg", "EU"):
            assert finished(client, ids[name])["status"] == "completed"
        assert children.peak == 2 and children.running == 0
        assert not any(alive(child_pid(i)) for i in ids.values())
        assert_all_slots_free(2)


def test_one_child_at_a_time_by_default(client_with):
    children, client = client_with(1)
    with client:
        ids = submit(client, "MBO", "Hamburg", "EU")
        for name in ("MBO", "Hamburg", "EU"):
            until(lambda: started(ids[name]))
            time.sleep(0.2)
            assert children.running == 1
            release(ids[name])
            assert finished(client, ids[name])["status"] == "completed"
        assert children.peak == 1
        assert_all_slots_free(1)


def test_stopping_a_document_terminates_its_child_at_once_and_frees_the_slot(client_with):
    children, client = client_with(1)
    with client:
        ids = submit(client, "MBO", "Hamburg")
        until(lambda: started(ids["MBO"]))
        assert client.post(f"/api/jobs/{ids['MBO']}/cancel").status_code == 200
        stopped = finished(client, ids["MBO"])  # its child was never released: it is terminated, not awaited
        assert (stopped["status"], stopped["message"]) == ("cancelled", CANCELLED_DOCUMENT)  # not out of memory
        assert not alive(child_pid(ids["MBO"]))
        assert children.procs[0].returncode == -signal.SIGTERM
        until(lambda: started(ids["Hamburg"]))  # the slot went to the next document after the child had exited
        release(ids["Hamburg"])
        assert finished(client, ids["Hamburg"])["status"] == "completed"
        assert children.peak == 1 and children.running == 0
        assert_all_slots_free(1)


def test_stopping_one_of_two_running_documents_leaves_the_other_alone(client_with):
    children, client = client_with(2)
    with client:
        ids = submit(client, "MBO", "Hamburg", "EU")
        until(lambda: started(ids["MBO"]) and started(ids["Hamburg"]))
        hamburg = child_pid(ids["Hamburg"])
        assert client.post(f"/api/jobs/{ids['MBO']}/cancel").status_code == 200
        assert finished(client, ids["MBO"])["status"] == "cancelled"
        until(lambda: started(ids["EU"]))  # the freed slot goes to the next document
        assert job(client, ids["Hamburg"])["status"] == "processing" and alive(hamburg)  # untouched
        release(ids["Hamburg"])
        release(ids["EU"])
        for name in ("Hamburg", "EU"):
            assert finished(client, ids[name])["status"] == "completed"
        assert children.peak == 2 and children.running == 0
        assert not any(alive(child_pid(i)) for i in ids.values())
        assert_all_slots_free(2)


def test_the_time_limit_fails_only_its_document(client_with, monkeypatch):
    monkeypatch.setenv(de.TIMEOUT_ENV, "1")
    children, client = client_with(1)
    with client:
        ids = submit(client, "MBO", "Hamburg")
        late = finished(client, ids["MBO"])  # never released: it runs into the time limit
        assert (late["status"], late["message"]) == ("failed", TIMEOUT_MESSAGE)
        assert not alive(child_pid(ids["MBO"]))
        until(lambda: started(ids["Hamburg"]))
        release(ids["Hamburg"])
        assert finished(client, ids["Hamburg"])["status"] == "completed"
        assert children.running == 0
        assert_all_slots_free(1)
