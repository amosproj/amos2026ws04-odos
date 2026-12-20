"""Docling runs in a child process with bounded page buffers (odos.docling_extraction); no Docling model is loaded here.

The child is replaced by small Python commands so that the real process boundary is exercised: a successful child
that writes its result file, one that fails, one that is killed with SIGKILL as the kernel's OOM killer does, and
long-running ones that are stopped on request or by the time limit. One test runs the real child on an invalid PDF,
which Docling rejects before any model is loaded.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient

import odos.docling_extraction as de
from odos.api import FAILED_MESSAGE, OUT_OF_MEMORY_MESSAGE, app
from odos.artifact_names import DOCLING_MARKDOWN, DOCLING_RAW
from odos.docling_extraction import (
    ExtractionCancelled,
    ExtractionError,
    ExtractionOutOfMemory,
    ExtractionResult,
    ExtractionTimeout,
    extract_pdf,
    extraction_timeout,
    stop_extraction_when,
)

REAL_POPEN = subprocess.Popen


@pytest.fixture
def pdf(tmp_path) -> Path:
    path = tmp_path / "in.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def child_runs(code: str):
    """subprocess.Popen as extract_pdf calls it, but the child runs `code` (argv: pdf, out_dir, result_file) instead of
    Docling. Records the command extract_pdf built."""
    seen = {}

    def run(cmd, **kwargs):
        seen["cmd"], seen["env"] = cmd, kwargs.get("env")
        seen["proc"] = REAL_POPEN([sys.executable, "-c", code, *cmd[3:]], **kwargs)
        return seen["proc"]

    return run, seen


def test_the_child_process_result_is_returned(monkeypatch, pdf, tmp_path):
    out = tmp_path / "out"
    result = ExtractionResult(source=pdf, json_path=out / DOCLING_RAW, markdown_path=out / DOCLING_MARKDOWN,
                              status="success", pages=3, text_items=10, tables=1, warnings=["w"])  # fmt: skip
    code = f"import sys, pathlib; pathlib.Path(sys.argv[3]).write_text({result.model_dump_json()!r})"
    run, seen = child_runs(code)
    monkeypatch.setattr(de.subprocess, "Popen", run)
    assert extract_pdf(pdf, out) == result
    assert seen["cmd"][:3] == [sys.executable, "-m", "odos.docling_extraction"]
    assert seen["cmd"][3:5] == [str(pdf), str(out)] and "--ocr" not in seen["cmd"]
    assert not Path(seen["cmd"][5]).exists()  # the result file is temporary
    assert seen["env"][de.PARENT_PID_ENV] == str(
        os.getpid()
    )  # lets the child end itself if the server is gone


def test_ocr_is_passed_to_the_child(monkeypatch, pdf, tmp_path):
    run, seen = child_runs("import sys; sys.exit(3)")
    monkeypatch.setattr(de.subprocess, "Popen", run)
    with pytest.raises(ExtractionError):
        extract_pdf(pdf, tmp_path, do_ocr=True)
    assert seen["cmd"][-1] == "--ocr"


def test_a_killed_child_is_reported_as_out_of_memory(monkeypatch, pdf, tmp_path):
    run, seen = child_runs("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
    monkeypatch.setattr(de.subprocess, "Popen", run)
    with pytest.raises(ExtractionOutOfMemory):
        extract_pdf(pdf, tmp_path)
    assert not Path(seen["cmd"][5]).exists()


@pytest.mark.parametrize(
    "code", ["raise SystemExit(1)", "pass"]
)  # an error in the child; a child that wrote nothing
def test_a_failed_child_is_an_extraction_error_not_out_of_memory(
    monkeypatch, pdf, tmp_path, code
):
    monkeypatch.setattr(de.subprocess, "Popen", child_runs(code)[0])
    with pytest.raises(ExtractionError) as info:
        extract_pdf(pdf, tmp_path)
    assert not isinstance(info.value, ExtractionOutOfMemory)


def test_the_real_child_reports_a_docling_error_and_cleans_up(tmp_path, monkeypatch):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(de.tempfile, "tempdir", str(tmp_path / "tmp"))
    with pytest.raises(ExtractionError) as info:
        extract_pdf(bad, tmp_path / "out")
    assert "exit status 1" in str(
        info.value
    )  # an exception in the child, not a kill or a hung teardown
    assert list((tmp_path / "tmp").iterdir()) == []


def test_the_child_ends_itself_when_the_server_is_gone(monkeypatch):
    monkeypatch.setenv(de.PARENT_PID_ENV, str(os.getppid()))
    de._exit_with_parent()  # its parent is alive: carries on
    monkeypatch.setenv(
        de.PARENT_PID_ENV, str(os.getppid() + 1)
    )  # reparented: the parent that started it died
    with pytest.raises(SystemExit):
        de._exit_with_parent()


def test_a_missing_pdf_fails_before_a_child_starts(monkeypatch, tmp_path):
    monkeypatch.setattr(
        de.subprocess, "Popen", lambda *a, **k: pytest.fail("no child for a missing PDF")
    )
    with pytest.raises(FileNotFoundError):
        extract_pdf(tmp_path / "missing.pdf", tmp_path)


def test_the_child_entry_point_writes_the_conversion_result(monkeypatch, pdf, tmp_path):
    out, result_file = tmp_path / "out", tmp_path / "result.json"
    result = ExtractionResult(source=pdf, json_path=out / DOCLING_RAW, markdown_path=out / DOCLING_MARKDOWN,
                              status="success", pages=1, text_items=0, tables=0, warnings=[])  # fmt: skip
    calls = []
    monkeypatch.setattr(
        de,
        "convert_in_process",
        lambda p, o, do_ocr=False: calls.append((p, o, do_ocr)) or result,
    )
    monkeypatch.delenv(de.PARENT_PID_ENV, raising=False)
    assert de._child_main([str(pdf), str(out), str(result_file), "--ocr"]) == 0
    assert calls == [(pdf, out, True)]
    assert ExtractionResult.model_validate_json(result_file.read_text()) == result


def test_the_converter_bounds_the_pages_in_flight():
    from docling.datamodel.base_models import InputFormat

    option = de.build_converter().format_to_options[InputFormat.PDF]
    assert option.pipeline_options.queue_max_size == de.PAGE_QUEUE_SIZE
    assert option.backend_options.max_concurrent_results == de.PARSER_LOOKAHEAD_PAGES
    # enough pages for Docling's batches (4 per model call) on both sides of every stage
    assert de.PAGE_QUEUE_SIZE >= 2 * option.pipeline_options.layout_batch_size
    assert not option.pipeline_options.do_ocr and de.build_converter(do_ocr=True).format_to_options[
        InputFormat.PDF].pipeline_options.do_ocr  # fmt: skip


@pytest.fixture
def in_memory_api(monkeypatch):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.delenv("ODOS_STORAGE_DIR", raising=False)


def test_out_of_memory_fails_only_that_job(in_memory_api):
    """The job gets its own message, and the server goes on to process the next upload."""
    ok = fake_pipeline()
    calls = []

    def pipeline(pdf, out_dir, progress):
        calls.append(pdf)
        if len(calls) == 1:
            raise ExtractionOutOfMemory("killed")
        return ok(pdf, out_dir, progress)

    with patch("odos.api.run_pipeline", side_effect=pipeline):
        with TestClient(app) as client:
            failed = wait_for(client, upload(client).json()["id"])
            assert (failed["status"], failed["message"]) == (
                "failed",
                OUT_OF_MEMORY_MESSAGE,
            )
            assert (
                wait_for(client, upload(client).json()["id"])["status"] == "completed"
            )
    assert OUT_OF_MEMORY_MESSAGE != FAILED_MESSAGE


def test_other_extraction_errors_keep_the_generic_message(in_memory_api):
    with patch("odos.api.run_pipeline", side_effect=ExtractionError("exit status 1")):
        with TestClient(app) as client:
            job = wait_for(client, upload(client).json()["id"])
    assert (job["status"], job["message"]) == ("failed", FAILED_MESSAGE)


SLEEPS = "import time; time.sleep(30)"


def test_a_stop_request_terminates_the_child_and_is_not_out_of_memory(monkeypatch, pdf, tmp_path):
    run, seen = child_runs(SLEEPS)
    monkeypatch.setattr(de.subprocess, "Popen", run)
    asked = time.monotonic() + 0.3
    started = time.monotonic()
    with stop_extraction_when(lambda: time.monotonic() > asked), pytest.raises(ExtractionCancelled):
        extract_pdf(pdf, tmp_path)
    assert time.monotonic() - started < 5  # not the 30 s of the child
    assert seen["proc"].returncode == -signal.SIGTERM  # terminated gracefully, and it has exited
    assert not Path(seen["cmd"][5]).exists()
    assert de._should_stop.get() is None  # the stop check applies only inside the block


def test_a_child_that_ignores_sigterm_is_killed_and_still_reported_as_stopped(monkeypatch, pdf, tmp_path):
    code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    run, seen = child_runs(code)
    monkeypatch.setattr(de.subprocess, "Popen", run)
    monkeypatch.setattr(de, "TERMINATE_GRACE_SECONDS", 0.5)
    with stop_extraction_when(lambda: True), pytest.raises(ExtractionCancelled) as info:
        extract_pdf(pdf, tmp_path)
    assert not isinstance(info.value, ExtractionOutOfMemory)
    assert seen["proc"].returncode == -signal.SIGKILL


def test_the_time_limit_terminates_the_child(monkeypatch, pdf, tmp_path):
    run, seen = child_runs(SLEEPS)
    monkeypatch.setattr(de.subprocess, "Popen", run)
    monkeypatch.setenv(de.TIMEOUT_ENV, "0.5")
    with pytest.raises(ExtractionTimeout):
        extract_pdf(pdf, tmp_path)
    assert seen["proc"].returncode == -signal.SIGTERM


def test_a_child_that_finishes_is_not_stopped(monkeypatch, pdf, tmp_path):
    out = tmp_path / "out"
    result = ExtractionResult(source=pdf, json_path=out / DOCLING_RAW, markdown_path=out / DOCLING_MARKDOWN,
                              status="success", pages=1, text_items=0, tables=0, warnings=[])  # fmt: skip
    code = f"import sys, pathlib; pathlib.Path(sys.argv[3]).write_text({result.model_dump_json()!r})"
    monkeypatch.setattr(de.subprocess, "Popen", child_runs(code)[0])
    with stop_extraction_when(lambda: False):
        assert extract_pdf(pdf, out) == result


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 7200), ("", 7200), ("900", 900), ("0", None), ("-1", None), ("soon", 7200)],
)
def test_extraction_timeout_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(de.TIMEOUT_ENV, raising=False)
    else:
        monkeypatch.setenv(de.TIMEOUT_ENV, value)
    assert extraction_timeout() == expected
