"""Thin web API over the pipeline (`uvicorn odos.api:app`): upload a PDF, poll its job, read the results.

A single-instance development MVP: jobs live in memory and are processed in a background thread, one at a time by
default (Docling is slow and memory-hungry), in the order they were uploaded: several PDFs uploaded one after another
(the frontend's batch upload) form a queue, each an independent job and document. Each processing document runs
Docling in its own child process (`odos.docling_extraction`), so `MAX_CONCURRENT_DOCUMENTS` (default 1, at most 8) is
also the number of Docling processes at a time, each with its own memory (about 2 GB or more); the limit also holds
across API processes that share ODOS_STORAGE_DIR (`odos.processing_slots`). At most `MAX_QUEUED_DOCUMENTS` (default
50) wait; more uploads are refused with 429. Each upload is streamed to disk. Each job writes the usual `odos process`
files into its own directory under ODOS_STORAGE_DIR (default: a temporary directory, removed at shutdown). Every upload
runs the real pipeline (`run_pipeline`, which recognizes German or EU legislation from the document's own structure);
no precomputed result is ever substituted.

With ODOS_DATABASE_ENABLED=1 (PostgreSQL proof of concept, see Documentation/database-poc.md) every job is also
recorded in the `documents` table (status, summary and Legal JSON as JSONB), the uploaded PDF and the result files
stay in ODOS_STORAGE_DIR, and the jobs are restored at startup: queued documents are queued again in their order, the
one that was being processed is marked as interrupted (failed). `POST /api/jobs/{id}/retry` queues a failed or
cancelled document again from its stored PDF, under the same id. Run a single API process only: the job registry is
per process.

Rule extraction (optional, Amazon Bedrock, paid): `POST /api/jobs/{id}/rule-extraction` starts it for a completed job
from the job's Legal JSON artifact (`document.json`) and returns at once; the model call runs in its own single-worker
executor (one paid extraction at a time, at most `MAX_QUEUED_RULE_EXTRACTIONS` waiting), outside the request. Its state
is part of the job (`ruleExtraction`, also `GET /api/jobs/{id}/rule-extraction`) and is kept as a status file in the
job directory (`RULE_EXTRACTION_STATUS`, restored with the job; the database schema is unchanged). The result is the
job's `rules.json` artifact, served like the other result files. Each run's report with the raw model answers is kept in
the job directory (`extraction-runs/<run>/`, never served).

Human review of the extracted rules (needs the database and `backend/db/002_rule_reviews.sql`): `GET/POST /api/jobs/{id}/rule-reviews`,
`GET .../rule-reviews/history` and `GET .../rule-reviews/approved-export` (a partial export only with `acknowledgeExclusions`). Decisions are append-only events in PostgreSQL bound to one
extraction and one record hash; `rules.json` is never modified (Documentation/review-state-design.md).

Definitions (deterministic, from the Legal JSON; no model call): processing writes the job's `definitions.json` right
after `document.json`. `GET /api/jobs/{id}/definitions` serves the Definitions JSON of the current Legal JSON (with the
text edits of its structure review) and extracts it again first when that text or the extractor changed;
`GET .../definitions/status` says whether the stored file is current, and `POST .../definitions/regenerate` extracts
again (Documentation/definitions-json.md).

Ontology mapping (deterministic; no model call): `POST /api/jobs/{id}/ontology-mapping/ontology` uploads an ontology
(TerminusDB schema JSON, JSON-LD, Turtle, RDF/XML, N-Triples) and ranks candidate terms for every current definition;
`GET .../ontology-mapping` is the review state, `POST .../ontology-mapping/decisions` records a decision,
`GET .../ontology-mapping/export.json` and `.../export.sssom.tsv` export it, and `GET .../ontology-mapping/llm-context`
shows the accepted mappings that rule extraction will give the model. The state is kept in the job directory
(`ontology_mapping/`, Documentation/ontology-mapping.md).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import urllib.parse
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, computed_field

from odos.artifact_names import DEFINITIONS_JSON, DOCUMENT_MODEL, LEGAL_JSON, DOCLING_RAW, RULE_JSON, LLM_INPUT_V1, LLM_INPUT_V2, LLM_INPUT_REPORT
from odos.definitions import artifacts as definitions
from odos.llm.inputs.artifacts import write_input_artifacts
from odos.ontology_mapping import llm_context as om_context
from odos.ontology_mapping import refresh as om_refresh
from odos.ontology_mapping import rule_alignment as om_alignment
from odos.ontology_mapping import sssom as om_sssom
from odos.ontology_mapping import store as om
from odos.ontology_mapping.model import DecisionRequest as MappingDecisionRequest
from odos.ontology_mapping.parsers import MAX_BYTES as MAX_ONTOLOGY_BYTES
from odos.docling_extraction import ExtractionCancelled, ExtractionOutOfMemory, ExtractionTimeout, stop_extraction_when
from odos.pipeline import Outcome, run_pipeline
from odos import rule_extraction_jobs as rx
from odos import rule_reviews as rv
from odos import legal_structure_reviews as lsr
from odos.llm.bedrock import BedrockClient, BedrockConfig, load_bedrock_env
from odos.validation import workspace as vw
from odos.validation.ruml.router import create_router as create_ruml_router
from odos.validation.ruml.service import RumlInputError
from odos.validation.shacl.llm_evaluator import BedrockRuleEvaluator
from odos.validation.shacl.isolated import close_idle_workers
from odos.validation.shacl.model_requests import AnswerMemory, ModelRequests
from odos.validation.shacl.pipeline import ValidationCancelled, run_validation_pipeline
from odos.validation.shacl.saved_reports import withhold_unverified_envelope, withhold_unverified_objects
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, ShaclGenerator, UnconfiguredShaclGenerator
from odos.validation.shacl.shape_cache import FallbackShapeCache, InMemoryShapeCache, PostgresShapeCache, ShapeCacheBackend, ensure_shape_cache
from odos.validation.shared.twin_explorer import build_twin_explorer_snapshot
from odos.validation.shared.twin_indexer import index_twin
from odos.validation.twin_mapping.router import create_router as create_twin_mapping_router
from odos.document_repository import (
    create_document,
    delete_document,
    ensure_cancelled_status,
    finish_document,
    get_pdf_storage_key,
    list_documents,
    list_recent_documents,
    mark_interrupted_jobs,
    requeue_document,
    update_document_status,
)
from odos.processing_slots import ProcessingSlots

log = logging.getLogger("odos.api")


def _log_odos_messages() -> None:
    """Uvicorn configures only its own loggers, so the INFO lines of `odos.*` (Bedrock request outcome and token counts,
    no document text) were not shown in the server log. Give them a handler when the process has none."""
    odos = logging.getLogger("odos")
    if not odos.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        odos.addHandler(handler)
        odos.setLevel(logging.INFO)
        odos.propagate = False


_log_odos_messages()

MAX_UPLOAD_BYTES = int(os.environ.get("ODOS_MAX_UPLOAD_MB", "50")) * 1024 * 1024
MAX_JOBS = 10  # when a new job comes in, the oldest finished ones beyond this are deleted with their files
# the job files the frontend reads; nothing else in a job directory is served
RESULT_FILES = (DOCUMENT_MODEL, LEGAL_JSON, DOCLING_RAW, RULE_JSON, LLM_INPUT_V1, LLM_INPUT_V2, LLM_INPUT_REPORT, "rule_extraction_report.json", lsr.WORKING_FILE,
                DEFINITIONS_JSON)
SOURCE_PDF = "source.pdf"  # the uploaded PDF inside a job directory; kept only with database persistence
FAILED_MESSAGE = "The PDF could not be processed. It may be damaged, encrypted or a scanned image without a text layer."
OUT_OF_MEMORY_MESSAGE = ("The PDF could not be processed: it needs more memory than this server has available. "
                         "Other documents are not affected; splitting the PDF into smaller parts may help.")  # fmt: skip
TIMEOUT_MESSAGE = ("The PDF could not be processed: Docling did not finish within the time limit "
                   "(ODOS_EXTRACTION_TIMEOUT_SECONDS). Other documents are not affected.")  # fmt: skip
NOT_STORED_MESSAGE = "The PDF was processed, but its result could not be stored in the database."
DATABASE_UNAVAILABLE = "The ODOS database is not available. Check that PostgreSQL is running and try again."
CANCELLED_DOCUMENT = "Processing was cancelled."
NO_STORED_PDF = "The uploaded PDF is no longer stored on the server. Upload it again."


class JobCancelled(Exception):
    pass


def _persistent() -> bool:
    return os.environ.get("ODOS_DATABASE_ENABLED") == "1"


class Job(BaseModel):
    id: str
    filename: str  # the uploaded file's name, for display and the download name only
    status: Literal["queued", "processing", "completed", "unsupported", "failed", "cancelled"] = "queued"
    stage: str | None = None  # while processing: run_pipeline's progress ("extracting", "normalizing")
    message: str | None = None
    summary: dict = Field(default_factory=dict)  # run_pipeline's summary (pages, counts, json_schema_valid, ...)
    cancelRequested: bool = False  # set when the user asks to stop document processing
    queuePosition: int | None = None  # while queued: 1 = processed next (in responses only, see _snapshot)
    ruleExtraction: rx.RuleExtraction | None = None  # the latest LLM rule extraction of this job, if one was started

    @computed_field
    @property
    def persistent(self) -> bool:
        """Kept in the database: the frontend then leaves the job in place instead of deleting it when done."""
        return _persistent()


class StoredDocument(BaseModel):
    """A document of the database as listed on the upload page: metadata only."""

    id: str
    filename: str
    status: Literal["queued", "processing", "completed", "unsupported", "failed", "cancelled"]
    stage: str | None = None
    message: str | None = None
    queuePosition: int | None = None
    created_at: datetime


class ValidationRun(BaseModel):
    """State and result of one Digital Twin compliance validation run."""

    validationId: str
    status: Literal["queued", "processing", "completed", "failed", "cancelled"] = "queued"
    progress: str | None = None
    cancelRequested: bool = False
    jobId: str | None = None
    twinName: str
    ruleSourceName: str
    rulesUploaded: bool = False  # the rules came from an uploaded file; `jobId` is then only the document the run was started from
    error: str | None = None
    report: dict | None = None


_ALLOWED_TWIN_EXTENSIONS = {".json", ".jsonld", ".ttl", ".turtle", ".n3"}
_jobs: dict[str, Job] = {}
_lock = threading.Lock()
_storage = Path()


def _setting(name: str, default: int, highest: int) -> int:
    """A positive whole number from the environment, at most `highest`; the default when it is missing or not a number."""
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        log.warning("%s is not a whole number; using %s", name, default)
        return default
    if not 1 <= value <= highest:
        log.warning("%s=%s is outside 1..%s; using %s", name, value, highest, min(highest, max(1, value)))
    return min(highest, max(1, value))


def max_concurrent_documents() -> int:
    """How many documents are processed at the same time (Docling runs): MAX_CONCURRENT_DOCUMENTS, default 1, at most 8.
    Every concurrent run needs Docling's full memory (Documentation/batch-document-upload.md)."""
    return _setting("MAX_CONCURRENT_DOCUMENTS", 1, 8)


def max_queued_documents() -> int:
    """How many documents may wait for processing: MAX_QUEUED_DOCUMENTS, default 50; further uploads are refused (429)."""
    return _setting("MAX_QUEUED_DOCUMENTS", 50, 1000)


def validation_workers() -> int:
    """How many rules of a SHACL validation are checked at the same time: ODOS_VALIDATION_WORKERS, default 4, at most 8. More of them
    finish a run sooner and cost the same, but reach the request limits of the Bedrock account earlier."""
    return _setting("ODOS_VALIDATION_WORKERS", 4, 8)


_executor = ThreadPoolExecutor(max_workers=1)
_slots = ProcessingSlots(Path(), 1)
_rule_executor = ThreadPoolExecutor(max_workers=1)  # paid Bedrock calls: one at a time, never alongside each other
_validation_executor = ThreadPoolExecutor(max_workers=1)  # one run at a time; its rules are checked side by side (`validation_workers`)
_validation_runs: dict[str, ValidationRun] = {}
_validation_cache: ShapeCacheBackend = InMemoryShapeCache()  # the database with database persistence, see `lifespan`
_validation_answers = AnswerMemory()
_rule_run_ids: dict[str, str] = {}  # job_id -> active runId; used by should_stop to detect superseded runs
_doc_futures: dict[str, Future] = {}  # job_id -> document processing future, in queue order; cancels queued jobs at once


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _storage, _executor, _rule_executor, _validation_executor, _validation_cache, _slots
    configured = os.environ.get("ODOS_STORAGE_DIR")

    if _persistent() and not configured:
        raise RuntimeError(
            "ODOS_STORAGE_DIR is required when database persistence is enabled."
        )

    _storage = Path(configured) if configured else Path(
        tempfile.mkdtemp(prefix="odos-jobs-")
    )
    _storage.mkdir(parents=True, exist_ok=True)
    _executor = ThreadPoolExecutor(max_workers=max_concurrent_documents())
    _slots = ProcessingSlots(_storage / ".processing-slots", max_concurrent_documents())
    _rule_executor = ThreadPoolExecutor(max_workers=1)
    _validation_executor = ThreadPoolExecutor(max_workers=1)
    _validation_cache = FallbackShapeCache(PostgresShapeCache(), _storage / "shape_cache_waiting.json") if _persistent() else InMemoryShapeCache()
    if _persistent():
        try:
            ensure_shape_cache()
        except Exception:  # best effort: without the table, the shapes live as long as the server
            log.exception("could not prepare the shape cache; apply backend/db/004_shape_cache.sql and 006_shape_evidence.sql")

    with _lock:
        _jobs.clear()
        _doc_futures.clear()
        if _persistent():
            try:
                ensure_cancelled_status()
            except Exception:  # best effort: a database that is down is reported by the requests that need it
                log.exception("could not allow the 'cancelled' document status; apply backend/db/003_cancelled_status.sql")
            resume = mark_interrupted_jobs() or []  # the queued ids, in queue order
            for row in list_documents():
                job = Job(**row)
                job.ruleExtraction = rx.restore(_storage / job.id)  # an extraction cut off by the restart is failed
                _jobs[job.id] = job
            for job_id in resume:
                _resume(job_id)

    try:
        yield
    finally:
        # queued jobs are cancelled here (with the database they stay queued and are resumed at the next start); with
        # the database the running job is awaited so that its result is stored
        with _lock:  # a validation is not resumed, but the shapes it has written and paid for are in the cache
            for run in _validation_runs.values():
                run.cancelRequested = run.cancelRequested or run.status in ("queued", "processing")
        _validation_executor.shutdown(wait=True, cancel_futures=True)  # takes a moment only: a run stops without waiting for the model
        close_idle_workers()
        _executor.shutdown(wait=_persistent(), cancel_futures=True)
        _rule_executor.shutdown(wait=_persistent(), cancel_futures=True)

        if not _persistent():
            for job_id in list(_jobs):
                _remove(job_id)
            if not configured:
                shutil.rmtree(_storage, ignore_errors=True)


app = FastAPI(title="ODOS", lifespan=lifespan)


@app.post("/api/jobs", status_code=202)
def create_job(file: UploadFile = File(...)) -> Job:
    with _lock:
        _check_queue_room()  # before anything is written
    job = Job(id=uuid.uuid4().hex, filename=Path(file.filename or "document.pdf").name[:200])
    pdf = _storage / job.id / SOURCE_PDF
    pdf.parent.mkdir(parents=True)
    try:
        _save_pdf(file, pdf)
    except HTTPException:
        shutil.rmtree(pdf.parent, ignore_errors=True)
        raise
    if _persistent():
        try:
            create_document(job.id, job.filename, f"{job.id}/{SOURCE_PDF}")  # relative to ODOS_STORAGE_DIR
        except psycopg.Error as e:
            shutil.rmtree(pdf.parent, ignore_errors=True)
            log.exception("could not register job %s", job.id)
            raise HTTPException(503, DATABASE_UNAVAILABLE) from e
        except Exception:
            shutil.rmtree(pdf.parent, ignore_errors=True)
            raise

    with _lock:
        finished = [j for j in _jobs.values() if j.status in ("completed", "unsupported", "failed") and not rx.active(j.ruleExtraction)]
        if not _persistent():
            for old in finished[: max(0, len(_jobs) + 1 - MAX_JOBS)]:
                _remove(old.id)
        _jobs[job.id] = job
        _submit(job, pdf)
        return _snapshot(job)  # as queued: the worker may already be changing `job`


def _check_queue_room() -> None:
    """Refuse a new or retried document while MAX_QUEUED_DOCUMENTS are already waiting. Hold `_lock`."""
    if sum(j.status == "queued" for j in _jobs.values()) >= max_queued_documents():
        raise HTTPException(429, "Too many documents are waiting for processing. Try again when some have finished.")


def _submit(job: Job, pdf: Path) -> None:
    """Append the job to the processing queue (behind every job queued before it). Hold `_lock`."""
    _doc_futures.pop(job.id, None)  # a retried job moves to the end of the queue
    _doc_futures[job.id] = _executor.submit(_process_in_slot, job, pdf)


def _process_in_slot(job: Job, pdf: Path) -> None:
    """Process the job once one of the MAX_CONCURRENT_DOCUMENTS slots is free (in one API process it always is: the
    executor has as many workers). It stays queued while it waits; cancelled or deleted meanwhile, it stops waiting."""
    with _slots.acquire(give_up=lambda: job.cancelRequested or job.id not in _jobs):
        _process(job, pdf)


def _queue_position(job: Job) -> int | None:
    """1 for the queued job that is processed next, None for a job that is not waiting. Hold `_lock`."""
    if job.status != "queued" or job.cancelRequested:
        return None
    waiting = [i for i in _doc_futures if (j := _jobs.get(i)) is not None and j.status == "queued" and not j.cancelRequested]
    return waiting.index(job.id) + 1 if job.id in waiting else None


def _snapshot(job: Job) -> Job:
    """A copy of the job for a response, with its current place in the queue. Hold `_lock`."""
    return job.model_copy(update={"queuePosition": _queue_position(job)})


def _resume(job_id: str) -> None:
    """At startup: queue a document again that was still waiting when the server stopped. Hold `_lock`."""
    job, pdf = _jobs.get(job_id), _storage / job_id / SOURCE_PDF
    if job is None:
        return
    if pdf.is_file():
        _submit(job, pdf)
        return
    job.status, job.message = "failed", NO_STORED_PDF  # nothing to process, nothing to retry
    try:
        finish_document(job.id, job.status, job.summary, None, job.message)
    except psycopg.Error:
        log.exception("could not mark job %s as failed", job.id)


@app.post("/api/jobs/{job_id}/retry", status_code=202)
def retry_job(job_id: str) -> Job:
    """Queue a failed or cancelled document again from its stored PDF (database persistence keeps it), under the same id
    and behind the documents already waiting. Its earlier outcome is cleared; nothing else of the document changes."""
    with _lock:
        job = _job(job_id)
        if job.status not in ("failed", "cancelled"):
            raise HTTPException(409, "Only a failed or cancelled document can be processed again.")
        pdf = _storage / job.id / SOURCE_PDF
        if not pdf.is_file():  # without the database the upload is not kept
            raise HTTPException(409, NO_STORED_PDF)
        _check_queue_room()
        if _persistent():
            try:
                requeue_document(job.id)
            except psycopg.Error as e:
                log.exception("could not queue job %s again", job.id)
                raise HTTPException(503, DATABASE_UNAVAILABLE) from e
        job.status, job.stage, job.message, job.summary, job.cancelRequested = "queued", None, None, {}, False
        _submit(job, pdf)
        return _snapshot(job)


@app.get("/api/documents")
def list_stored_documents() -> list[StoredDocument]:
    """The most recently stored documents (newest first); empty without database persistence."""
    if not _persistent():
        return []
    try:
        rows = list_recent_documents()
    except psycopg.Error as e:
        log.exception("could not list documents")
        raise HTTPException(503, DATABASE_UNAVAILABLE) from e
    with _lock:
        return [StoredDocument(**row, queuePosition=_queue_position(job) if (job := _jobs.get(row["id"])) else None) for row in rows]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Job:
    with _lock:
        return _snapshot(_job(job_id))


@app.get("/api/jobs/{job_id}/files/{name}")
def get_file(job_id: str, name: str, download: bool = False) -> FileResponse:
    """A result file of a completed job; `download` offers it as an attachment named after the uploaded PDF."""
    job = _job(job_id)
    if name not in RESULT_FILES:
        raise HTTPException(404, "No such result file.")
    if job.status != "completed":
        raise HTTPException(409, "The job has no results.")
    path = _storage / job.id / name
    if name in (LLM_INPUT_V1, LLM_INPUT_V2, LLM_INPUT_REPORT):
        original = _storage / job.id / LEGAL_JSON
        if original.is_file():
            write_input_artifacts(json.loads(original.read_text(encoding="utf-8")), original.parent)
    if name == lsr.WORKING_FILE:
        with _lock:
            lsr._write(path, lsr.working_document(path.parent))
    if name == DEFINITIONS_JSON:  # current for the reviewed Legal JSON, never an older extraction
        with _lock:
            _current_definitions(path.parent)
    if not path.is_file():  # e.g. a restored job whose files were removed or live under another ODOS_STORAGE_DIR
        raise HTTPException(404, "The result file is no longer available.")
    filename = None
    if download:
        suffix = {RULE_JSON: ".rules.json", LLM_INPUT_V1: ".llm-input-v1.json",
                  LLM_INPUT_V2: ".llm-applicability-input-v2.json",
                  LLM_INPUT_REPORT: ".llm-input-report.json",
                  "rule_extraction_report.json": ".report.json",
                  lsr.WORKING_FILE: ".reviewed.legal.json",
                  DEFINITIONS_JSON: ".definitions.json"}.get(name, ".legal.json")
        filename = f"{Path(job.filename).stem}{suffix}"
    return FileResponse(path, media_type="application/json", filename=filename)


@app.get("/api/jobs/{job_id}/pdf")
def get_pdf(job_id: str) -> FileResponse:
    """The original PDF of a completed, stored document (what the viewer shows beside the recognized structure)."""
    job = _job(job_id)
    if job.status != "completed":
        raise HTTPException(409, "The job has no results.")
    path = _stored_pdf(job.id)
    if path is None:  # without persistence the upload is deleted after processing
        raise HTTPException(404, "The original PDF is no longer available.")
    return FileResponse(path, media_type="application/pdf", filename=job.filename, content_disposition_type="inline")


@app.post("/api/jobs/{job_id}/rule-extraction/preview")
def preview_rule_extraction(job_id: str, request: rx.RuleExtractionRequest | None = Body(default=None)) -> dict:
    """Prepare the V2 extraction estimate without starting or charging for inference."""
    with _lock:
        job = _job(job_id)
        if job.status != "completed":
            raise HTTPException(409, "Rules can only be previewed for a completed job.")
        directory = _storage / job.id
        notice = _refresh_mapping(directory)  # the only write of a preview: rules, status and legal text stay untouched
    path = directory / LEGAL_JSON
    if not path.is_file():
        raise HTTPException(404, "The Legal JSON of this job is no longer available.")
    try:
        legal = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(422, "The Legal JSON of this job cannot be read.") from None
    if not isinstance(legal, dict) or not legal.get("structure"):
        raise HTTPException(422, "The Legal JSON of this job has no structure to extract rules from.")
    preview = _review_db(lambda: rx.preview_request(legal, request or rx.RuleExtractionRequest(), directory))
    return {**preview, "ontologyUpdate": notice}


@app.post("/api/jobs/{job_id}/rule-extraction", status_code=202)
def start_rule_extraction(job_id: str, request: rx.RuleExtractionRequest | None = Body(default=None)) -> rx.RuleExtraction:
    """Start an LLM rule extraction (Amazon Bedrock, paid) from the job's Legal JSON; poll the job or
    `GET /api/jobs/{id}/rule-extraction` for its status. The rules become the job's `rules.json` (drafts for review)."""
    request = request or rx.RuleExtractionRequest()
    with _lock:
        job = _job(job_id)
        if job.status != "completed":
            raise HTTPException(409, "Rules can only be extracted from a completed job.")
        if rx.active(job.ruleExtraction):
            raise HTTPException(409, "A rule extraction of this job is already queued or running.")
        if sum(rx.active(j.ruleExtraction) for j in _jobs.values()) >= rx.MAX_QUEUED_RULE_EXTRACTIONS:
            raise HTTPException(429, "Too many rule extractions are waiting. Try again when one has finished.")
        directory = _storage / job.id
        legal = rx.load_legal_json(directory)  # HTTPException 404/422
        _refresh_mapping(directory)
        request._context = _review_db(lambda: rx.plan_request(legal, request, directory))
        rx.check_request(legal, request)  # scope, size and configuration before anything is queued (HTTPException)
        (directory / rx.STOP_FILE).unlink(missing_ok=True)
        extraction = rx.RuleExtraction.queued(request)
        rx.save(directory, extraction)
        job.ruleExtraction = extraction
    queued = extraction.model_copy(deep=True)
    _rule_executor.submit(_extract_rules, job, request)
    return queued


@app.post("/api/jobs/{job_id}/rule-extraction/stop", status_code=202)
def stop_rule_extraction(job_id: str) -> rx.RuleExtraction:
    """Cooperative stop: finish in-flight responses, schedule no more chunks/corrections."""
    with _lock:
        job = _job(job_id)
        if not rx.active(job.ruleExtraction):
            raise HTTPException(409, "There is no queued or running extraction to stop.")
        (_storage / job.id / rx.STOP_FILE).touch()
        job.ruleExtraction.stopRequested = True
        job.ruleExtraction.message = "Stopping: waiting for requests already sent to Bedrock."
        rx.save(_storage / job.id, job.ruleExtraction)
        return job.ruleExtraction.model_copy(deep=True)


@app.get("/api/jobs/{job_id}/rule-extraction")
def get_rule_extraction(job_id: str) -> rx.RuleExtraction:
    job = _job(job_id)
    if job.ruleExtraction is None:
        raise HTTPException(404, "No rule extraction was started for this job.")
    return job.ruleExtraction


def _settle_document_cancel(job: Job, pdf: Path) -> None:
    """Mark the job as cancelled and clean up. Caller must hold _lock."""
    job.stage = None
    job.cancelRequested = False
    job.status = "cancelled"
    job.message = CANCELLED_DOCUMENT
    if _persistent():
        try:
            update_document_status(job.id, "cancelled")
        except psycopg.Error:
            log.exception("could not persist cancelled status for job %s", job.id)
    else:
        pdf.unlink(missing_ok=True)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> Job:
    """Stop a document that is queued or processing. A queued document is cancelled at once; a running Docling
    extraction is terminated (its child process, within seconds); a later stage stops when it ends. No result is kept."""
    with _lock:
        job = _job(job_id)
        if job.status not in ("queued", "processing"):
            raise HTTPException(409, "This document is no longer being processed.")
        job.cancelRequested = True
        future = _doc_futures.get(job.id)
        if job.status == "queued" and future is not None and future.cancel():
            _settle_document_cancel(job, _storage / job.id / SOURCE_PDF)
        else:
            job.stage = "cancelling"
            if _persistent():
                try:
                    update_document_status(job.id, "processing", "cancelling")
                except psycopg.Error:
                    log.exception("could not record cancellation of job %s", job.id)
        return _snapshot(job)


@app.post("/api/jobs/{job_id}/rule-extraction/cancel")
def cancel_rule_extraction(job_id: str) -> rx.RuleExtraction:
    """Ask the running extraction to stop. Returns the current status at once; keep polling until it is terminal."""
    with _lock:
        job = _job(job_id)
        if job.ruleExtraction is None:
            raise HTTPException(404, "No rule extraction was started for this job.")
        if not rx.active(job.ruleExtraction):
            if job.ruleExtraction.status == "cancelled":
                return job.ruleExtraction
            raise HTTPException(409, "The rule extraction has already finished.")
        job.ruleExtraction.cancelRequested = True
        rx.save(_storage / job.id, job.ruleExtraction)
    return job.ruleExtraction


def _extract_rules(job: Job, request: rx.RuleExtractionRequest) -> None:
    """The worker: runs outside the HTTP request; the status file is written before each published change."""
    directory = _storage / job.id
    with _lock:
        extraction = job.ruleExtraction.model_copy(deep=True)
        run_id = extraction.runId
        _rule_run_ids[job.id] = run_id
        extraction.mark_running()
        extraction.stopRequested = (directory / rx.STOP_FILE).exists()
        rx.save(directory, extraction)
        job.ruleExtraction = extraction

    def should_stop() -> bool:
        with _lock:
            current = job.ruleExtraction
            return (current is None or current.runId != run_id or current.cancelRequested
                    or _rule_run_ids.get(job.id) != run_id)

    def on_stage(stage: str) -> None:
        with _lock:
            current = job.ruleExtraction
            if current is not None and current.runId == run_id:
                current.stage = stage
                try:
                    rx.save(directory, current)
                except OSError:
                    pass

    def on_request() -> None:
        with _lock:
            current = job.ruleExtraction
            if current is not None and current.runId == run_id:
                current.externalRequestStarted = True
                try:
                    rx.save(directory, current)
                except OSError:
                    pass

    # run() sets the final status on the object it gets: a private copy, so that clients never see "completed" before
    # rules.json and its report are written (they would load a missing or the previous run's file)
    work = extraction.model_copy(deep=True)
    result = rx.run(directory, request, work,  # never raises
                    should_stop=should_stop, on_stage=on_stage, on_request=on_request)

    with _lock:
        current = job.ruleExtraction
        cancelled = (current is None or current.runId != run_id or current.cancelRequested
                     or _rule_run_ids.get(job.id) != run_id)
        if current is not None and current.runId == run_id:  # set on the published object by on_request / cancel
            work.externalRequestStarted = work.externalRequestStarted or current.externalRequestStarted
            work.cancelRequested = work.cancelRequested or current.cancelRequested
        if result is not None and not cancelled:
            try:
                rx.save_rules(result, directory)
            except OSError:
                log.exception("could not write rules.json for job %s", job.id)
                work.status, work.rulesFile = "failed", None
                work.errorCode, work.message = rx.FAILED
        elif (result is not None and cancelled) or work.status == "cancelled":
            work.mark_cancelled()  # (again) with the merged flags, so a possible charge is reported
        _rule_run_ids.pop(job.id, None)

        finished = work
        try:
            rx.save(directory, finished)
        except OSError:
            log.exception("could not store the rule extraction status of job %s", job.id)
        job.ruleExtraction = finished  # publish under the same lock as the cancellation check and artifact save


@app.get("/api/jobs/{job_id}/legal-structure-review")
def get_legal_structure_review(job_id: str) -> dict:
    with _lock:
        job = _job(job_id)
        if job.status != "completed":
            raise HTTPException(409, "The document has no legal structure yet.")
        return lsr.review_view(_storage / job.id)


@app.post("/api/jobs/{job_id}/legal-structure-review")
def post_legal_structure_review(job_id: str, request: lsr.StructureDecision) -> dict:
    with _lock:
        job = _job(job_id)
        if job.status != "completed":
            raise HTTPException(409, "The document has no legal structure yet.")
        return lsr.record_decision(_storage / job.id, request)


# ── definitions (from the Legal JSON, deterministic; extracted under the job lock, like the reviewed Legal JSON) ───────


class DefinitionsUnavailable(Exception):
    def __init__(self, error: definitions.DefinitionsError):
        self.error = error


@app.exception_handler(DefinitionsUnavailable)
def _definitions_unavailable(_request, exc: DefinitionsUnavailable) -> JSONResponse:
    return JSONResponse({"detail": exc.error.message, "code": exc.error.code}, status_code=exc.error.status_code)


def _definitions(call):
    try:
        return call()
    except definitions.DefinitionsError as error:
        raise DefinitionsUnavailable(error) from None


def _current_definitions(directory: Path, force: bool = False) -> dict:
    """The current definitions; a stored ontology mapping follows them. One that cannot be read does not hide the
    definitions: the mapping page reports it. Hold `_lock`."""
    def load() -> dict:
        try:
            return om_refresh.up_to_date(directory, force)[0]
        except om.MappingError:
            return definitions.current_definitions(directory)
    return _definitions(load)


def _definitions_directory(job_id: str) -> Path:
    job = _job(job_id)
    if job.status != "completed":
        raise HTTPException(409, "The job has no results.")
    return _storage / job.id


@app.get("/api/jobs/{job_id}/definitions")
def get_definitions(job_id: str) -> JSONResponse:
    """The Definitions JSON of the document's current Legal JSON (with its reviewed text edits); extracted again first
    when that text or the extractor has changed since the stored extraction."""
    with _lock:
        directory = _definitions_directory(job_id)
        return JSONResponse(_current_definitions(directory))


@app.get("/api/jobs/{job_id}/definitions/status")
def get_definitions_status(job_id: str) -> dict:
    """Whether the stored definitions are current (`state`: current, stale, missing or failed), without extracting."""
    with _lock:
        directory = _definitions_directory(job_id)
        return _definitions(lambda: definitions.definitions_status(directory))


@app.post("/api/jobs/{job_id}/definitions/regenerate")
def regenerate_definitions(job_id: str, force: bool = False) -> dict:
    """Extract the definitions again if they are not current (`force`: in any case); returns the new status."""
    with _lock:
        directory = _definitions_directory(job_id)
        _current_definitions(directory, force)
        return _definitions(lambda: definitions.definitions_status(directory))


# ── ontology mapping (job directory; decisions are appended to an event log; nothing calls a model) ───────────────────


def _mapping(call):
    try:
        return call()
    except om.MappingError as error:
        raise HTTPException(error.status_code, error.message, headers={"X-ODOS-Error": error.code}) from None


def _mapping_directory(job_id: str) -> tuple[Path, dict]:
    """The job directory and its current definitions, with the stored mapping brought up to date to them. Hold `_lock`."""
    directory = _definitions_directory(job_id)
    return directory, _mapping(lambda: _definitions(lambda: om_refresh.up_to_date(directory)))[0]


def _refresh_mapping(directory: Path) -> dict | None:
    """Before the mapping is used for rules: bring it up to date, whichever page was opened before. Returns what the
    reviewer still has to look at. A document without an ontology is left alone, and a mapping that cannot be updated never
    stops the work: its context then says why it is not used. Hold `_lock`."""
    try:
        if om.read(directory)[0] is None:
            return None
        defs, _ = om_refresh.up_to_date(directory)
        state, ontology = om.read(directory)
        return om.update_notice(state, ontology, defs) if state is not None and ontology is not None else None
    except (definitions.DefinitionsError, om.MappingError) as error:
        log.warning("the ontology mapping of %s could not be brought up to date: %s", directory.name, error)
        return None


@app.post("/api/jobs/{job_id}/ontology-mapping/ontology")
def upload_ontology(job_id: str, file: UploadFile = File(...), source: Literal["enterprise", "industry"] = Form("enterprise")) -> dict:
    """Upload (or replace with a new version) the ontology of a document and rank candidates for its definitions.
    Decisions on terms that are unchanged in the new version are kept."""
    data = file.file.read(MAX_ONTOLOGY_BYTES + 1)
    if len(data) > MAX_ONTOLOGY_BYTES:
        raise HTTPException(413, f"The ontology file is larger than {MAX_ONTOLOGY_BYTES // (1024 * 1024)} MB.")
    ontology = _mapping(lambda: om.parse(data, Path(file.filename or "ontology").name[:200]))  # outside the lock: may take seconds
    with _lock:
        directory, defs = _mapping_directory(job_id)
        _mapping(lambda: om.upload(directory, ontology, data, source, defs))
        return _mapping(lambda: om.view(directory, defs))


@app.get("/api/jobs/{job_id}/ontology-mapping")
def get_ontology_mapping(job_id: str) -> dict:
    """Every definition with its ranked candidates, evidence, warnings and decisions (`ontology: null` without one)."""
    with _lock:
        directory, defs = _mapping_directory(job_id)
        return _mapping(lambda: om.view(directory, defs))


@app.post("/api/jobs/{job_id}/ontology-mapping/regenerate")
def regenerate_ontology_mapping(job_id: str) -> dict:
    with _lock:
        directory, defs = _mapping_directory(job_id)
        _mapping(lambda: om.regenerate(directory, defs))
        return _mapping(lambda: om.view(directory, defs))


@app.post("/api/jobs/{job_id}/ontology-mapping/decisions")
def post_ontology_mapping_decision(job_id: str, request: MappingDecisionRequest) -> dict:
    """Accept (with a SKOS relation), reject, mark as having no fitting term, or reset one mapping."""
    with _lock:
        directory = _definitions_directory(job_id)
        defs, updated = _mapping(lambda: _definitions(lambda: om_refresh.up_to_date(directory)))
        if updated:  # the reviewer decided on what was shown before
            raise HTTPException(409, "The mapping was updated to the current definitions since you opened it. Check this definition "
                                     "again before deciding.", headers={"X-ODOS-Error": "definitions_changed"})
        _mapping(lambda: om.decide(directory, request, defs))
        return _mapping(lambda: om.view(directory, defs))


@app.post("/api/jobs/{job_id}/ontology-mapping/dismiss-update")
def dismiss_ontology_mapping_update(job_id: str, at: str) -> dict:
    """The reviewer has read which mappings the update made `at` returned to review; decisions are not changed."""
    with _lock:
        directory, defs = _mapping_directory(job_id)
        _mapping(lambda: om.dismiss_update(directory, at))
        return _mapping(lambda: om.view(directory, defs))


@app.delete("/api/jobs/{job_id}/ontology-mapping", status_code=204)
def delete_ontology_mapping(job_id: str) -> Response:
    with _lock:
        om.remove(_definitions_directory(job_id))
    return Response(status_code=204)


@app.get("/api/jobs/{job_id}/ontology-mapping/terms")
def search_ontology_terms(job_id: str, q: str = "", limit: int = 25) -> list[dict]:
    with _lock:
        directory = _definitions_directory(job_id)
        return _mapping(lambda: om.search_terms(directory, q[:200], limit))


@app.get("/api/jobs/{job_id}/ontology-mapping/history")
def get_ontology_mapping_history(job_id: str) -> list[dict]:
    with _lock:
        return om.history(_definitions_directory(job_id))


def _attachment(job: Job, suffix: str) -> dict[str, str]:
    name = urllib.parse.quote(f"{Path(job.filename).stem}.{suffix}")
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{name}"}


@app.get("/api/jobs/{job_id}/ontology-mapping/export.json")
def export_ontology_mapping(job_id: str, download: bool = False) -> JSONResponse:
    """The internal mapping document: the SSSOM-relevant fields plus the ODOS facts SSSOM does not carry (legal
    citation, scope, ambiguity, review comments and history, ontology versions)."""
    with _lock:
        directory, defs = _mapping_directory(job_id)
        body = _mapping(lambda: om.view(directory, defs))
        if body.get("ontology") is None:
            raise HTTPException(404, "No ontology has been uploaded for this document.")
        body = {"artifactType": "odos-ontology-mapping", "version": "1.0", **body, "history": om.history(directory)}
        job = _job(job_id)
    return JSONResponse(body, headers=_attachment(job, "ontology-mapping.json") if download else {})


@app.get("/api/jobs/{job_id}/ontology-mapping/export.sssom.tsv")
def export_ontology_mapping_sssom(job_id: str, candidates: bool = False, download: bool = False) -> PlainTextResponse:
    """SSSOM TSV of the reviewed mappings (rejected ones as `predicate_modifier: Not`); `candidates`: also the pending
    machine candidates."""
    with _lock:
        directory, defs = _mapping_directory(job_id)
        state, ontology = _mapping(lambda: om.read(directory))
        if state is None or ontology is None:
            raise HTTPException(404, "No ontology has been uploaded for this document.")
        text = om_sssom.export(state, ontology, defs, include_candidates=candidates)
        job = _job(job_id)
    return PlainTextResponse(text, media_type="text/tab-separated-values; charset=utf-8",
                             headers=_attachment(job, "sssom.tsv") if download else {})


@app.get("/api/jobs/{job_id}/ontology-mapping/llm-context")
def get_ontology_mapping_llm_context(job_id: str) -> dict:
    """What rule extraction will receive: the accepted mappings that apply, and why others are left out."""
    with _lock:
        directory = _definitions_directory(job_id)
        _refresh_mapping(directory)
        context = om_context.load(directory)
    if context is None:
        return {"ontology": None, "entries": []}
    return {**context.summary(), "entries": context.entries}


# ── human review of the extracted rules (decisions are events in PostgreSQL; rules.json is never modified) ──────────────


def _review_job(job_id: str) -> tuple[Job, Path]:
    job = _job(job_id)
    if job.status != "completed":
        raise HTTPException(409, "The job has no results.")
    rv.require_storage(_persistent())
    return job, _storage / job.id


def _review_db(call):
    """Runs a review database operation; database errors become 503 (an unknown document, deleted meanwhile, 404)."""
    try:
        return call()
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(404, "Unknown job.") from None
    except psycopg.Error as e:
        log.exception("review database error")
        raise HTTPException(503, DATABASE_UNAVAILABLE) from e


@app.get("/api/jobs/{job_id}/rule-reviews")
def get_rule_reviews(job_id: str) -> dict:
    """The review state of every rule of the job's current rules.json (see Documentation/review-state-design.md)."""
    job, directory = _review_job(job_id)
    return _review_db(lambda: rv.review_state(job.id, directory))


@app.post("/api/jobs/{job_id}/rule-reviews", status_code=201)
def post_rule_review(job_id: str, request: rv.ReviewRequest) -> dict:
    """Append one review event (accept, reject, edit, reset) to one rule; returns the rule's new review entry."""
    # Serialize the last human decision with taking an incremental-run snapshot.
    with _lock:
        job, directory = _review_job(job_id)
        if rx.active(job.ruleExtraction):
            raise HTTPException(409, "A rule extraction of this job is running; rules can be reviewed when it has finished.")
        return _review_db(lambda: rv.record_review(job.id, directory, request))


@app.get("/api/jobs/{job_id}/rule-reviews/history")
def get_rule_review_history(job_id: str, ruleId: str) -> list[dict]:
    """The audit trail of one rule, oldest first."""
    job, directory = _review_job(job_id)
    return _review_db(lambda: rv.rule_history(job.id, directory, ruleId))


@app.get("/api/jobs/{job_id}/rule-reviews/approved-export")
def get_approved_rules(job_id: str, download: bool = False,
                       acknowledgeExclusions: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$")) -> JSONResponse:  # noqa: N803
    """The accepted rules (`review.status: approved`) as a self-contained Rule JSON 3.0 rule set; rejected, pending and
    stale rules are not included. When some accepted rules cannot be exported (the review state's `export` plan says
    which and why), the export is made only with `acknowledgeExclusions=<planSha256>` of the current plan."""
    job, directory = _review_job(job_id)
    try:
        body = _review_db(lambda: rv.approved_export(job.id, directory, acknowledgeExclusions))
    except rv.ExportBlocked as blocked:  # a validation failure the reviewer can fix, not a server error
        shown = "; ".join(f"{b['id']}: {b['issues'][0]}" for b in blocked.invalid[:5])
        more = f" (and {len(blocked.invalid) - 5} more)" if len(blocked.invalid) > 5 else ""
        plan = blocked.plan.summary() if blocked.plan else None
        if blocked.needs_acknowledgement and plan:
            detail = (f"Only {plan['exportableCount']} of {plan['acceptedCount']} accepted rules can be exported as a self-contained "
                      "Rule JSON 3.0 rule set, so nothing was exported. Confirm the partial export (it leaves out the rules "
                      "named here), or resolve them first")
        else:
            # accepted rules, the rule set itself, or scopes (`scope:<id>`) that govern accepted rules and are not accepted
            detail = (f"{len(blocked.invalid)} problem(s) stop the export of the accepted rules as a self-contained Rule JSON 3.0 "
                      "rule set, so nothing was exported. Resolve them first")
        return JSONResponse({"detail": f"{detail}: {shown}{more}", "invalidRules": blocked.invalid, "exportPlan": plan,
                             "needsAcknowledgement": blocked.needs_acknowledgement}, status_code=422)
    except rv.PlanChanged as changed:
        return JSONResponse({"detail": "The export plan changed since it was confirmed (a decision or the rules changed). "
                                       "Nothing was exported: check which rules will be left out and confirm again.",
                             "exportPlan": changed.plan.summary()}, status_code=409)
    # the export's identity (canonical JSON SHA-256 of the whole document): equal for every export of the same rules and
    # review state, and what the rule alignment names as `ruleSet.sha256`
    identity = rv.export_sha256(body)
    headers = {"X-ODOS-Rules-SHA256": identity, "ETag": f'"{identity}"'}
    if download:
        partial = ((body.get("_generation") or {}).get("review") or {}).get("coverage", {}).get("status") == "partial"
        name = urllib.parse.quote(f"{Path(job.filename).stem}.approved{'.partial' if partial else ''}.rules.json")
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{name}"
    return JSONResponse(body, headers=headers)


VALIDATION_READ_TIMEOUT_SECONDS = 200.0
"""The answers of a validation have at most 5,000 tokens, which take 200 s at a slow 25 tokens per second. The general limit is made for the extraction
of rules (32,000 tokens): a connection that hangs would hold up a rule for more than an hour with it."""


def _build_validation_engines(regenerate: bool = False) -> tuple[ShaclGenerator, BedrockRuleEvaluator | None, ModelRequests | None]:
    env = load_bedrock_env()
    if "AWS_BEARER_TOKEN_BEDROCK" in env.present or os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
        config = BedrockConfig.from_env()
        if not (os.environ.get("ODOS_BEDROCK_READ_TIMEOUT_SECONDS") or "").strip():
            config = replace(config, read_timeout=min(config.read_timeout, VALIDATION_READ_TIMEOUT_SECONDS))
        client = ModelRequests(BedrockClient(config), _validation_answers, reuse=not regenerate)
        return BedrockShaclGenerator(client), BedrockRuleEvaluator(client), client
    return UnconfiguredShaclGenerator(), None, None


def _run_validation_job(
    run: ValidationRun,
    twin_bytes: bytes,
    rules_payload: dict | list,
    regenerate: bool = False,
) -> None:
    with _lock:
        if run.cancelRequested or run.status == "cancelled":
            run.status = "cancelled"
            run.progress = "Cancelled"
            run.error = "Validation cancelled by user."
            return
        run.status = "processing"
        run.progress = "Starting validation…"

    def _on_progress(msg: str) -> None:
        with _lock:
            run.progress = msg

    def _should_cancel() -> bool:
        with _lock:
            return run.cancelRequested

    try:
        generator, evaluator, requests = _build_validation_engines(regenerate)
        report = run_validation_pipeline(
            twin_bytes,
            rules_payload,
            twin_name=run.twinName,
            rule_source_name=run.ruleSourceName,
            cache=_validation_cache,
            generator=generator,
            evaluator=evaluator,
            run_unreviewed_shapes=True,
            regenerate=regenerate,
            workers=validation_workers(),
            on_progress=_on_progress,
            should_cancel=_should_cancel,
        )
        if requests is not None:
            requests.completed()
        report_dict = report.model_dump(by_alias=True)
        _save_validation_report(run, report_dict, twin_bytes)
        with _lock:
            run.report = report_dict
            run.progress = "Completed"
            run.status = "completed"
    except ValidationCancelled:
        with _lock:
            run.status = "cancelled"
            run.progress = "Cancelled"
            run.error = "Validation cancelled by user."
    except Exception as exc:
        log.exception("validation run %s failed", run.validationId)
        with _lock:
            run.error = f"Validation failed: {exc}"
            run.status = "failed"


def _validation_reports_dir() -> Path:
    d = _storage / "validation_reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_validation_report(run: ValidationRun, report_dict: dict, twin_bytes: bytes | None = None) -> None:
    """Persist a completed validation report and its Digital Twin explorer snapshot to disk."""
    try:
        out_dir = _validation_reports_dir()
        created_at = datetime.now().astimezone().isoformat(timespec="seconds")
        envelope = {
            "validationId": run.validationId,
            "engine": "shacl",
            "jobId": run.jobId,
            "createdAt": created_at,
            "twinName": run.twinName,
            "ruleSourceName": run.ruleSourceName,
            "rulesUploaded": run.rulesUploaded,
            "summary": report_dict.get("summary"),
            "report": report_dict,
        }
        (out_dir / f"{run.validationId}.json").write_text(
            json.dumps(envelope, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if twin_bytes:
            twin_graph, _ = index_twin(twin_bytes, twin_name=run.twinName)
            explorer = build_twin_explorer_snapshot(twin_graph, report_dict)
            (out_dir / f"{run.validationId}.explorer.json").write_text(
                json.dumps(explorer, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
    except Exception:
        log.exception("could not persist validation report %s", run.validationId)


def _read_saved_report(validation_id: str) -> dict:
    """A saved report file; verdicts of shapes that were never verified are withheld (`shacl.saved_reports`)."""
    path = _validation_reports_dir() / f"{validation_id}.json"
    return withhold_unverified_envelope(json.loads(path.read_text(encoding="utf-8")))


def _list_saved_reports() -> list[dict]:
    out_dir = _validation_reports_dir()
    items: list[dict] = []
    for path in out_dir.glob("*.json"):
        if path.name.endswith(".explorer.json"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or not data.get("validationId") or not isinstance(data.get("report"), dict):
            continue
        data = withhold_unverified_envelope(data)
        items.append(
            {
                "validationId": data["validationId"],
                "engine": data.get("engine") or "shacl",
                "jobId": data.get("jobId"),
                "createdAt": data.get("createdAt") or "",
                "twinName": data.get("twinName") or data["report"].get("twinName", ""),
                "ruleSourceName": data.get("ruleSourceName") or data["report"].get("ruleSourceName", ""),
                "rulesUploaded": bool(data.get("rulesUploaded")),
                "summary": data.get("summary") or data["report"].get("summary"),
            }
        )
    items.sort(key=lambda x: str(x.get("createdAt") or ""), reverse=True)
    return items


@app.get("/api/validation/reports")
def list_validation_reports() -> list[dict]:
    """List saved Digital Twin validation reports, newest first."""
    return _list_saved_reports()


@app.get("/api/validation/reports/latest")
def get_latest_validation_report() -> dict:
    """Return the most recently persisted Digital Twin validation report."""
    items = _list_saved_reports()
    if not items:
        raise HTTPException(404, "No saved validation report found yet.")
    latest_id = items[0]["validationId"]
    return _read_saved_report(latest_id)


@app.get("/api/validation/reports/{validation_id}/explorer")
def get_saved_validation_explorer(validation_id: str) -> dict:
    """Return the persisted Digital Twin entity-level explorer snapshot for a validation report."""
    if not validation_id.isalnum():
        raise HTTPException(400, "Invalid validation report ID.")
    path = _validation_reports_dir() / f"{validation_id}.explorer.json"
    if not path.is_file():
        raise HTTPException(404, "Digital Twin explorer data is not available for this report. Re-run validation to generate it.")
    # the saved report, not the snapshot, says which shapes were verified; without it none counts as verified
    saved = path.with_name(f"{validation_id}.json")
    report = json.loads(saved.read_text(encoding="utf-8")).get("report") if saved.is_file() else None
    return withhold_unverified_objects(json.loads(path.read_text(encoding="utf-8")), report)


@app.get("/api/validation/reports/{validation_id}")
def get_saved_validation_report(validation_id: str) -> dict:
    """Return a specific persisted Digital Twin validation report by ID."""
    if not validation_id.isalnum():
        raise HTTPException(400, "Invalid validation report ID.")
    if not (_validation_reports_dir() / f"{validation_id}.json").is_file():
        raise HTTPException(404, "Saved validation report not found.")
    return _read_saved_report(validation_id)


@app.post("/api/validation/run", status_code=202)
async def start_validation_run(
    twin_file: UploadFile = File(...),
    rule_file: UploadFile | None = File(None),
    job_id: str | None = Form(None),
    regenerate: bool = Form(False),
) -> dict:
    """Start an asynchronous 08C Digital Twin compliance validation run (supports Rule JSON 2.0 and 3.0).

    The rules are the uploaded `rule_file` or, without one, the extracted rules of the document `job_id`. With a file,
    `job_id` names the document the run was started from, so its saved report can be found (only) with that document.
    `regenerate` writes the SHACL shapes anew instead of using cached unverified ones (this calls the model again)."""
    twin_name = Path(twin_file.filename or "twin.json").name
    ext = Path(twin_name).suffix.lower()
    if ext not in _ALLOWED_TWIN_EXTENSIONS:
        raise HTTPException(
            422,
            f"Unsupported Digital Twin file extension '{ext or '(none)'}'. Supported: .json, .jsonld, .ttl.",
        )

    twin_bytes = await twin_file.read()
    if not twin_bytes:
        raise HTTPException(422, "Uploaded Digital Twin file is empty.")
    if len(twin_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Digital Twin file exceeds the maximum upload size.")

    rules_payload: dict | list
    rule_source_name: str
    if rule_file is not None:
        rule_source_name = Path(rule_file.filename or "rules.json").name
        raw_rules = await rule_file.read()
        if not raw_rules:
            raise HTTPException(422, "Uploaded Rule JSON file is empty.")
        try:
            rules_payload = json.loads(raw_rules.decode("utf-8-sig"))
        except Exception as exc:
            raise HTTPException(422, f"Uploaded Rule JSON is not valid JSON: {exc}") from exc
    elif job_id:
        with _lock:
            job = _job(job_id)
            directory = _storage / job.id
        rules_path = directory / RULE_JSON
        if not rules_path.is_file():
            raise HTTPException(404, "No extracted rules.json found for this document. Extract rules or upload a Rule JSON file.")
        try:
            rules_payload = json.loads(rules_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise HTTPException(500, f"Could not read stored rules.json: {exc}") from exc
        rule_source_name = f"{Path(job.filename).stem}.rules.json"
    else:
        raise HTTPException(422, "Provide either a rule_file upload or a job_id with extracted rules.")

    val_id = uuid.uuid4().hex
    run = ValidationRun(
        validationId=val_id,
        status="queued",
        jobId=job_id,
        twinName=twin_name,
        ruleSourceName=rule_source_name,
        rulesUploaded=rule_file is not None,
    )
    with _lock:
        _validation_runs[val_id] = run
        _validation_executor.submit(_run_validation_job, run, twin_bytes, rules_payload, regenerate)
    return run.model_dump()


@app.post("/api/validation/{validation_id}/cancel")
def cancel_validation_run(validation_id: str) -> dict:
    """Request cancellation of a queued or running Digital Twin validation run."""
    with _lock:
        run = _validation_runs.get(validation_id)
        if run is None:
            raise HTTPException(404, "Unknown validation run.")
        if run.status in ("queued", "processing"):
            run.cancelRequested = True
            run.progress = "Stopping…"
            if run.status == "queued":
                run.status = "cancelled"
                run.progress = "Cancelled"
                run.error = "Validation cancelled by user."
        return run.model_dump()


@app.get("/api/validation/{validation_id}")
def get_validation_run(validation_id: str) -> dict:
    """Poll the status and `ValidationReport` of a Digital Twin validation run."""
    with _lock:
        run = _validation_runs.get(validation_id)
        if run is None:
            raise HTTPException(404, "Unknown validation run.")
        return run.model_dump()


@app.delete("/api/jobs/{job_id}", status_code=204)
def delete_job(job_id: str) -> Response:
    with _lock:
        job = _job(job_id)
        if _persistent() and job.status in ("queued", "processing"):
            raise HTTPException(409, "Cannot delete a running job.")
        if rx.active(job.ruleExtraction):
            raise HTTPException(409, "Cannot delete a job while its rule extraction is running.")
        try:
            _remove(job.id)
        except psycopg.Error as e:  # nothing was removed: the row, the job and its files are kept
            log.exception("could not delete job %s", job.id)
            raise HTTPException(503, DATABASE_UNAVAILABLE) from e
    return Response(status_code=204)


def _job_rules(job_id: str, rule_set: str, acknowledge: str | None = None) -> tuple[bytes, str]:
    """A completed job's rules for the optional RUML validation and twin mapping (read only). "approved": the rule
    review's approved export (accepted rules and edits; rejected and pending rules are left out), which needs the
    database like the review itself; a partial export only with `acknowledge`, the planSha256 a person confirmed, as for
    `GET .../rule-reviews/approved-export`. "draft": the extraction's `rules.json` as it is. One never stands in for the
    other. Refusals are `RumlInputError`s: 422 `approved_export_blocked` / `approved_export_partial` (with the
    `exportPlan`), 409 `export_plan_changed`."""
    job = _job(job_id)
    path = _storage / job.id / RULE_JSON
    if job.status != "completed" or not path.is_file():
        raise HTTPException(409, "This document has no extracted rules. Run the rule extraction first or choose a Rule JSON 3.0 file.")
    stem = Path(job.filename).stem
    if rule_set == "draft":
        return path.read_bytes(), f"{stem}.draft.rules.json"
    job, directory = _review_job(job_id)
    try:
        approved = _review_db(lambda: rv.approved_export(job.id, directory, acknowledge))
    except rv.ExportBlocked as blocked:
        plan = blocked.plan.summary() if blocked.plan else None
        issues = [{"severity": "error", "where": b["id"], "message": str(b["issues"][0]) if b.get("issues") else ""}
                  for b in blocked.invalid[:10]]
        if blocked.needs_acknowledgement and plan:
            raise RumlInputError("approved_export_partial", f"Only {plan['exportableCount']} of {plan['acceptedCount']} accepted rules "
                                 "can be exported. Confirm the partial export to continue: the rules it leaves out are not "
                                 "validated.", issues=issues, extra={"exportPlan": plan, "needsAcknowledgement": True}) from None
        raise RumlInputError("approved_export_blocked", "The approved rules of this document cannot be exported yet, so nothing was "
                             "validated. Resolve the problems in Rule Review, or choose the draft rules (experimental, unreviewed).",
                             issues=issues, extra={"exportPlan": plan, "needsAcknowledgement": False}) from None
    except rv.PlanChanged as changed:
        raise RumlInputError("export_plan_changed", "The export plan changed since the partial export was confirmed (a decision "
                             "or the rules changed). Check which rules are left out and confirm again.", status=409,
                             extra={"exportPlan": changed.plan.summary(), "needsAcknowledgement": True}) from None
    return json.dumps(approved, ensure_ascii=False).encode("utf-8"), f"{stem}.approved.rules.json"


def _rule_decisions(job_id: str) -> dict[str, str] | None:
    """Rule Review's decision per rule of a completed job (read only), shown next to draft rules; None when it cannot be
    read (no database): a draft run does not need it, it only cannot count the decisions then."""
    try:
        job, directory = _review_job(job_id)
        state = _review_db(lambda: rv.review_state(job.id, directory))
    except Exception:  # noqa: BLE001 - optional information
        log.warning("rule review decisions of job %s could not be read", job_id, exc_info=True)
        return None
    return {rid: entry["state"] for rid, entry in (state.get("rules") or {}).items()}


def _job_alignment(job_id: str, rules: dict) -> tuple[dict | None, str | None]:
    """The alignment of a job's reviewed ontology mappings for exactly `rules` (the rule set the twin mapping reads), or
    None and why: a document without an ontology simply has none."""
    try:
        with _lock:
            directory = _definitions_directory(job_id)
            _refresh_mapping(directory)
            alignment = om_alignment.alignment_for(directory, rules)
    except om_alignment.RuleSetIdentityError as error:
        return None, f"No reviewed ontology anchors: {error}."
    except om.MappingError as error:
        return None, f"No reviewed ontology anchors: {error.message}"
    if alignment is None:
        return None, None
    if alignment["summary"].get("definitionsState") != "current":
        return alignment, ("The definitions are not current, so no reviewed ontology mapping is reused "
                           f"({alignment['summary'].get('definitionsState')}).")
    return alignment, None


def _job_ontology(job_id: str) -> tuple[bytes, str]:
    """A job's stored ontology file as the twin schema, when it is a TerminusDB schema (the twin's own format)."""
    with _lock:
        try:
            found = om.current_file(_definitions_directory(job_id))
        except om.MappingError as error:
            raise RumlInputError(error.code, error.message, status=error.status_code) from None
    if found is None:
        raise RumlInputError("no_ontology", "No ontology has been uploaded for this document.", status=404)
    data, ontology = found
    if ontology.format != "terminusdb":
        raise RumlInputError("job_ontology_incompatible", f"The document's ontology ({ontology.format}) is not a TerminusDB schema, "
                             "so it cannot be the twin schema. Choose the twin's schema file instead.")
    return data, ontology.filename or "ontology.json"


@app.get("/api/jobs/{job_id}/ontology-mapping/rule-alignment")
def get_rule_alignment(job_id: str, ruleSet: Literal["approved", "draft"] = "approved",  # noqa: N803
                       acknowledgeExclusions: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$")) -> JSONResponse:  # noqa: N803
    """Inspection: the `odos-rule-alignment` 0.2 of the document's reviewed ontology mappings for its approved (or draft)
    rules, computed as the twin mapping computes it; `X-ODOS-Rules-SHA256` names the rule set. 404 without an ontology;
    the approved export's 422 / 409 (partial export not confirmed, plan changed); 422 for rules without a document id."""
    try:
        data, _ = _job_rules(job_id, ruleSet, acknowledgeExclusions)
    except RumlInputError as exc:
        return JSONResponse({"detail": exc.message, "code": exc.code, "issues": exc.issues, **exc.extra}, status_code=exc.status,
                            headers={"X-ODOS-Error": exc.code})
    try:
        with _lock:
            directory = _definitions_directory(job_id)
            _refresh_mapping(directory)
            alignment = _mapping(lambda: om_alignment.alignment_for(directory, json.loads(data)))
    except om_alignment.RuleSetIdentityError as error:
        raise HTTPException(422, str(error), headers={"X-ODOS-Error": "no_rule_set_identity"}) from None
    if alignment is None:
        raise HTTPException(404, "No ontology has been uploaded for this document.", headers={"X-ODOS-Error": "no_ontology"})
    return JSONResponse(alignment, headers={"X-ODOS-Rules-SHA256": alignment["ruleSet"]["sha256"]})


def _workspace(job_id: str) -> vw.Workspace:
    """The saved validation state of a document (its job directory), for the RUML run and twin mapping routers."""
    return vw.Workspace(_storage / _job(job_id).id)


def _save_inputs(job_id: str, files: dict[str, tuple[bytes, str] | None]) -> dict[str, str]:
    return _workspace(job_id).save_inputs(files, origin="run")


def _save_run(job_id: str, result, fingerprint: dict) -> None:
    run = result.run
    summary = {"counts": run.counts, "rules": run.rules.model_dump() if run.rules else None, "conclusion": run.conclusion,
               "findings": len(result.records), "clock": run.clock, "startedAt": run.startedAt, "finishedAt": run.finishedAt,
               "ruleSource": run.inputs.ruleSource.get("name"), "twinName": run.inputs.twin.get("name"),
               "mappingName": run.inputs.mapping.name, "mappingId": run.inputs.mapping.id,
               "schemaName": (run.inputs.schema_ or {}).get("name"), "confirmedFacts": run.inputs.mapping.confirmedFacts}
    _workspace(job_id).add_run(run.id, result.model_dump(mode="json", by_alias=True), fingerprint, summary)


def _save_proposal(job_id: str, files: dict, bundle: dict, fingerprint: dict, summary: dict) -> str:
    ws = _workspace(job_id)
    ws.save_inputs(files, origin="proposal")
    return ws.add_proposal(bundle, fingerprint, summary)


def _save_review(job_id: str, proposal_id: str, record: dict, summary: dict) -> str:
    try:
        return _workspace(job_id).add_review(proposal_id, record, summary)
    except vw.WorkspaceError as error:
        raise HTTPException(error.status, error.message, headers={"X-ODOS-Error": error.code}) from None


def _job_directory(job_id: str) -> Path:
    return _storage / _job(job_id).id


# Optional, experimental RUML validation (Issue #145): its own endpoints under /api/ruml, independent of the rest of the
# API. Without a configured engine (the standard setup) they only report it as disabled. Runs, mapping proposals and
# mapping reviews of a document's rules are saved with the document (`odos.validation.workspace`).
_ruml_router = create_ruml_router(_job_rules, review_decisions=_rule_decisions, save_inputs=_save_inputs, save_run=_save_run)
app.include_router(_ruml_router)
app.include_router(create_twin_mapping_router(_job_rules, job_alignment=_job_alignment, job_ontology=_job_ontology,
                                              save_proposal=_save_proposal, save_review=_save_review))


def _engine_binary() -> str | None:
    state = _ruml_router.runner.state()  # type: ignore[attr-defined]
    return state.provenance.binarySha256 if state.provenance else None


app.include_router(vw.create_router(_job_directory, _job_rules, _engine_binary, job_alignment=_job_alignment, job_ontology=_job_ontology))


def _job(job_id: str) -> Job:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job.")
    return job


def _stored_pdf(job_id: str) -> Path | None:
    """The PDF file of a stored document, found through its database record; None when there is no such file inside
    ODOS_STORAGE_DIR. Only the stored key is followed, never a path from the request."""
    if not _persistent():
        return None
    try:
        key = get_pdf_storage_key(job_id)
    except psycopg.Error as e:
        log.exception("could not look up the PDF of job %s", job_id)
        raise HTTPException(503, DATABASE_UNAVAILABLE) from e
    if not key:
        return None
    root = _storage.resolve()
    path = (root / key).resolve()  # resolved: a symlink or ".." in the key must not lead out of the storage folder
    return path if path.is_relative_to(root) and path.is_file() else None


def _remove(job_id: str) -> None:
    if _persistent():
        delete_document(job_id)  # first: if it fails, the job and its files stay
    _jobs.pop(job_id, None)
    _doc_futures.pop(job_id, None)
    shutil.rmtree(_storage / job_id, ignore_errors=True)


def _save_pdf(file: UploadFile, dest: Path) -> None:
    size = 0
    with dest.open("wb") as out:
        while chunk := file.file.read(1 << 20):
            if size == 0 and not chunk.startswith(b"%PDF-"):
                raise HTTPException(415, "The file is not a PDF.")
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"The PDF is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
            out.write(chunk)
    if size == 0:
        raise HTTPException(415, "The file is not a PDF.")


def _process(job: Job, pdf: Path) -> None:
    with _lock:
        if job.id not in _jobs:  # deleted while it waited
            return
        if job.cancelRequested or job.status == "cancelled":
            _settle_document_cancel(job, pdf)
            return
        job.status = "processing"

    status, message, summary, legal_json = "failed", FAILED_MESSAGE, job.summary, None
    cancelled = False

    try:
        if _persistent():
            update_document_status(job.id, "processing")

        def on_progress(stage: str) -> None:
            if job.cancelRequested:  # stop before the next stage (a running Docling child is stopped below)
                raise JobCancelled()
            job.stage = stage
            if _persistent():
                update_document_status(job.id, "processing", stage)

        # a stop request (or deleting the job) terminates a running Docling child; the slot is freed once it has exited
        with stop_extraction_when(lambda: job.cancelRequested or job.id not in _jobs):
            res = run_pipeline(pdf, pdf.parent, progress=on_progress)
        if job.cancelRequested:
            raise JobCancelled()

        # Docling's warnings may quote file paths: only their number leaves the server
        summary = res.summary | {
            "docling_warnings": len(res.summary.get("docling_warnings", []))
        }

        if res.outcome == Outcome.COMPLETED and _persistent():
            legal_json = json.loads(
                (pdf.parent / LEGAL_JSON).read_text(encoding="utf-8")
            )

        status = "completed" if res.outcome == Outcome.COMPLETED else "unsupported"
        message = res.message

    except (JobCancelled, ExtractionCancelled):
        cancelled = True
    except ExtractionTimeout:
        log.error("job %s failed: Docling exceeded the time limit", job.id)
        status, message = "failed", TIMEOUT_MESSAGE
    except ExtractionOutOfMemory:
        # only Docling's child process was killed; this server and the other jobs are not affected
        log.error("job %s failed: Docling ran out of memory", job.id)
        status, message = "failed", OUT_OF_MEMORY_MESSAGE
    except Exception:
        log.exception("job %s failed", job.id)  # the details stay in the server log
        status, message = "failed", FAILED_MESSAGE

    # Decision, database write and publication are one step under the lock: a cancel arriving now either came first
    # (and is honoured) or finds the job finished (409); it can never overwrite the stored result.
    with _lock:
        if job.id not in _jobs:  # deleted while it ran
            shutil.rmtree(pdf.parent, ignore_errors=True)
            return
        if cancelled or job.cancelRequested or job.status == "cancelled":
            _settle_document_cancel(job, pdf)
            return

        if _persistent():
            try:
                finish_document(job.id, status, summary, legal_json, message)
            except Exception:
                log.exception("could not persist job %s", job.id)
                # the API must not report a result the database does not have (it would be gone after a restart)
                status, message = "failed", NOT_STORED_MESSAGE
                try:
                    finish_document(job.id, status, summary, None, message)
                except Exception:  # the row stays queued/processing and is marked as interrupted at the next start
                    log.exception("could not mark job %s as failed", job.id)
        else:
            pdf.unlink(missing_ok=True)  # the browser shows its own copy; the upload is not kept

        # published only now, after the database has the result; the status last, as clients poll for it
        job.stage, job.message, job.summary = None, message, summary
        job.cancelRequested = False
        job.status = status
