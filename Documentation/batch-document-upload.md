# Batch document upload and the processing queue

Users can choose or drop several PDFs at once. Each PDF becomes an **independent document** with its own id, parsing
result, definitions, flagged passages, rules and workflow (Document → Ontology Mapping → Rule Extraction → Rule Review →
Compliance Validation). Nothing is merged, and ontology mapping or rule extraction never starts by itself.

## 1. How it works

```
browser                                   backend (one API process)                      PostgreSQL
───────                                   ─────────────────────────                      ──────────
choose / drop PDFs ─► selection list
"Process N documents"
  upload 1 ── POST /api/jobs ───────────► stream to <storage>/<id>/source.pdf ─────────► row: queued
  upload 2 ── POST /api/jobs ───────────►   (one request at a time, in order)            row: queued
  ...                                     queue (ThreadPoolExecutor, FIFO)
poll GET /api/jobs/{id} ◄──────────────── worker(s) ≤ MAX_CONCURRENT_DOCUMENTS ────────► processing → completed/failed
library GET /api/documents ◄──────────── status, stage, message, queuePosition
```

* **No new infrastructure.** The existing single-worker executor of the API already processed documents one after
  another; it is now the queue for batches as well. Its worker count is `MAX_CONCURRENT_DOCUMENTS` (default 1). No
  Redis, Celery or extra service.
* **One upload per request.** The frontend sends the files one after another to the unchanged `POST /api/jobs`, so the
  queue order is the selection order, each file gets its own validation answer (not a PDF → 415, too large → 413, queue
  full → 429), and only one upload is in flight. The backend streams each upload to disk in 1 MiB chunks; only the
  documents being processed are in memory. Single uploads work exactly as before (one file → *Process document*,
  which opens the result when it is done).
* **Failures stay local.** A document that fails (or is not recognized, or is cancelled) ends with its own status; the
  worker takes the next one.

### API

| Endpoint | Change |
|---|---|
| `POST /api/jobs` | unchanged request; `429` while `MAX_QUEUED_DOCUMENTS` documents wait (nothing is written) |
| `GET /api/jobs/{id}` | adds `queuePosition` (1 = processed next; `null` when not waiting) |
| `POST /api/jobs/{id}/cancel` | unchanged request: a queued document is cancelled at once; a processing one stops within seconds (its Docling child process is terminated; after Docling, the running stage ends first) |
| `POST /api/jobs/{id}/retry` | **new**: a `failed` or `cancelled` document is queued again from its stored PDF, same id, behind the waiting ones; `409` for other states or when the PDF is not kept (no database) |
| `GET /api/documents` | adds `stage`, `message`, `queuePosition`; lists up to 100 documents (was 20) |

### Restart and reload

* **Browser reload.** Uploaded documents keep being processed by the backend. The queue panel belongs to the page and
  is gone after a reload, but the Document Library shows every document with its status, place in the queue, stage or
  failure reason, and offers *Cancel* (queued/processing, with a confirmation for a running one), *Process again*
  (failed/cancelled), *Open* and *Delete*. Files that were selected but not uploaded yet cannot survive a reload
  (browsers do not keep file handles), so the page asks before it is left while uploads are pending.
* **Backend restart** (with the database, as in Docker Compose). Queued documents stay queued and are resumed in their
  order. The document that was being processed is marked `failed` (*Processing was interrupted by a server restart.*),
  or `cancelled` if a stop had been requested. It is **not** resumed automatically: if it is what crashed the server
  (for example an out-of-memory kill), resuming it would crash the server again in a loop. It can be retried
  individually. A queued document whose PDF is missing is marked failed.
* **Shutdown.** The running document is finished and stored (as before); queued ones are resumed at the next start.

## 2. Frontend

* The drop zone accepts several PDFs (`multiple`); dropped or chosen files are added to a selection list with size and
  a remove button; files that cannot be PDFs (type/extension, empty) are left out with a message naming them; the same
  file is not added twice.
* *Process N documents* moves the selection into the **Processing queue** panel: per file *Waiting → Uploading →
  Queued (position n) → Processing (stage) → Completed / Not recognized / Failed / Cancelled / Not uploaded*, a summary
  line and a progress bar, and per file *Open*, *Cancel*, *Stop* (with confirmation), *Retry* and *Remove*. While a
  batch runs, further files are added to it.
* A completed document opens while the rest is still processed; the queue state lives with the workspace, so uploads
  and status updates continue while a document is open, and the panel shows the current state on return.
* The library is reloaded when a document was added or finished; no manual refresh.
* Without database persistence (development without PostgreSQL) the batch still works: *Open* uses the browser's copy
  of the PDF, and *Retry* uploads that copy again as a new document.
* Polling: processing documents every 1.5 s, waiting ones every 4.5 s; the library every 3 s while something is
  unsettled.

Files: `frontend/src/demo/useBatchQueue.ts` (upload loop, polling, cancel/retry), `frontend/src/demo/BatchQueue.tsx`
(panel), `frontend/src/demo/DemoApp.tsx` (selection), `frontend/src/components/RecentDocuments.tsx` (library status
and actions), `frontend/src/demo/live.ts` (`uploadPdf`, `getJob`, `retryJob`).

## 3. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `MAX_CONCURRENT_DOCUMENTS` | `1` | Documents processed at the same time (1–8; out-of-range values are clamped and logged). Every concurrent document needs Docling's full memory. |
| `MAX_QUEUED_DOCUMENTS` | `50` | Documents allowed to wait; further uploads and retries are refused with `429` until some have finished. |
| `ODOS_EXTRACTION_TIMEOUT_SECONDS` | `7200` | Time limit of one Docling run (§4); `0` switches it off. |

All three are passed through `compose.yaml` (`MAX_CONCURRENT_DOCUMENTS=2 docker compose up -d` or `.env`); no code change.

**Across processes.** Inside one API process the executor never runs more than `MAX_CONCURRENT_DOCUMENTS` jobs. In
addition, a job holds one of `MAX_CONCURRENT_DOCUMENTS` lock files (`flock`) in `<ODOS_STORAGE_DIR>/.processing-slots/`
while it is processed (`backend/src/odos/processing_slots.py`), so the limit also holds when several API processes or
uvicorn workers share the storage folder. The operating system releases the lock of a process that dies, so a crash
never leaves a slot taken. A job waiting for a slot stays `queued`, and a cancel ends the wait. (The API still has to
run as a single process for its job registry; the slots only make sure that a second process cannot double the memory
load.)

## 4. Docling child processes, thread safety and memory

Since the large-document work ([large-document-processing.md](large-document-processing.md)), every document runs
Docling in its own short-lived child process (`python -m odos.docling_extraction`, started by `extract_pdf`). The queue
and the child processes fit together without extra code:

```
queue worker (thread, ≤ MAX_CONCURRENT_DOCUMENTS)
  └─ processing slot (flock, ≤ MAX_CONCURRENT_DOCUMENTS across API processes)
       └─ _process → run_pipeline → extract_pdf → one Docling child process (waits for it), then parsing in the server
```

* **The limit counts Docling processes.** A job holds its slot for its whole run, and `run_pipeline` starts exactly one
  child per document (none when `docling_raw.json` of the same PDF is reused). So at most `MAX_CONCURRENT_DOCUMENTS`
  Docling children exist at any time. Verified with real child processes in tests and in Docker (§5).
* **Release in every case.** The slot is a context manager around the whole job, so it is released after completion,
  failure, cancellation, time-out and an out-of-memory kill alike. `extract_pdf` returns or raises only after its child
  has exited, so the slot is freed only then, and a finished, failed, stopped or killed child is always reaped. The child exits with the server (`PR_SET_PDEATHSIG` on Linux), and
  a container restart ends all of them, so no child outlives the job or the server.
* **Out of memory.** The kernel kills the child (it sets `oom_score_adj=1000`), not the server. The job fails with
  *needs more memory than this server has available*, its slot goes to the next queued document, and other running
  documents continue.
* **Cancellation.** A queued document is cancelled at once. For a processing document, the API runs the pipeline
  inside `stop_extraction_when(...)`: while Docling runs, `extract_pdf` checks every 0.5 s whether a stop was
  requested (or the document deleted) and then terminates **only that document's child**: SIGTERM, and SIGKILL only if
  it has not exited after 10 s. The job ends as `cancelled` (*Processing was cancelled.*), never as out of memory: a
  stop is recognized by the request, not by the signal, so even a child that had to be killed is reported as stopped,
  while an unrequested SIGKILL stays *out of memory*. After Docling, the parsing stages are short and stop when the
  running stage ends (as before). Measured live in Docker: §5. The stopped document can be retried; it runs Docling again
  from the start (an interrupted extraction is never reused, as its metadata is written only after success).
* **Time limit.** Each Docling run may take at most `ODOS_EXTRACTION_TIMEOUT_SECONDS` (default 7200 s, 0 = no limit).
  The largest measured documents needed 15–30 minutes alone and up to about twice as long with two documents sharing
  the CPUs, so the default only ends runs that are stuck. The child is terminated in the same way, the document fails
  with its own message (*did not finish within the time limit*), can be retried, and the slot goes to the next one.
* **No duplicate processing.** A document is in the queue at most once (`_doc_futures` is keyed by id; retry is only
  allowed for failed or cancelled documents), and after a restart only `queued` rows are resumed.
* **Thread safety and memory.** The children share nothing: each builds its own `DocumentConverter`, loads its own
  layout and table models and has its own PyTorch thread pool (`OMP_NUM_THREADS=4` in the image). Memory of concurrent
  documents therefore adds up: about 2 GB base per child plus the document's page buffers (bounded since the
  large-document work), and CPU threads add up as well. Docling's in-process caches (`_PIPELINE_CACHE_LOCK`, per-run
  pipeline context in `StandardPdfPipeline`) would also make two conversions in one process safe, but that is no longer
  how ODOS runs them.

## 5. Benchmark: concurrency 1 vs 2

Measured 2026-12-20 on the isolated Docker Compose stack (backend image of this branch with develop's Docling child
processes; Docker Desktop VM with 10 CPUs and 7.7 GB shared with other stacks; backend `mem_limit` **5 GB in every
run**; fresh database and storage per run; model cache warm). Six representative PDFs uploaded at once:

| PDF | Pages | Kind |
|---|---|---|
| MusterBauVerordnung.pdf (MBO) | 83 | German building regulation |
| LBO_Hamburg_Hamburgische-Bauordnung-HBauO.pdf | 179 | Hamburg building code (two-column synopsis 2005/2025) |
| RL_2014_30_EU_EMV_Richtlinie_DE.pdf | 28 | EU directive |
| RL_2014_68_EU_Druckgeraeterichtlinie_DE.pdf | 96 | EU directive |
| SBV_Hamburg_Garagenverordnung-GarVO.pdf | 14 | Hamburg regulation |
| din_en_iso_12100.pdf | 98 | ISO standard |

Memory is the backend container's cgroup: peak = `memory.peak` (includes page cache), retained = anonymous memory
(`memory.stat anon`) 10 s after the queue was empty; idle before = 79–81 MiB.

| | Concurrency 1 | Concurrency 2 | Concurrency 2, without HBauO |
|---|---|---|---|
| Total time | 761 s (6 documents) | 491 s (5 completed, 1 OOM-killed) | 342 s (5 documents) |
| Same five documents at concurrency 1 | 423 s | | 423 s |
| Throughput | 0.47 documents/min (0.71 for the five) | 0.61 completed/min | 0.88 documents/min |
| Peak container memory | 4.0 GB (HBauO alone: 3.75 GB sampled) | **5.0 GB = limit**, one child OOM-killed | **5.0 GB = limit** (sampled 4.99 GB) |
| Memory retained after the queue | 242 MiB anon, 0 Docling processes | 262 MiB anon, 0 Docling processes | 253 MiB anon, 0 Docling processes |
| Docling processes at once (sampled) | 1 | 2 | 2 |
| Backend stability | no OOM event | 1 OOM kill (HBauO's child); server kept running, queue continued | no OOM event |
| Output | — | `document.json` and `document_model.json` byte-identical (canonical JSON SHA-256) to concurrency 1 for all 5 completed documents | identical for all 5 |

Per document (seconds of processing; at concurrency 2 two documents share the CPU):

| PDF | Concurrency 1 | Concurrency 2 | Concurrency 2, without HBauO |
|---|---|---|---|
| MBO | 85 | 184 | 132 |
| HBauO | 338 (not recognized as a legal structure) | killed after 225 (out of memory) | — |
| EU 2014/30 | 36 | 70 | 54 |
| EU 2014/68 | 123 | 198 | 190 |
| GarVO | 19 | 33 | 34 |
| ISO 12100 | 160 | 204 | 175 |

**Result.** Two documents at a time made a batch of mid-size documents about 20 % faster (342 s instead of 423 s), but
each document took 1.1–2.2 times as long (two Docling processes with 4 PyTorch threads each share the CPUs), and the
container sat at its 5 GB limit. As soon as one of the two was a large document (HBauO, 3.75 GB on its own), the kernel
killed that document's Docling process; the live browser run at concurrency 2 lost MBO and HBauO the same way.
The isolation worked every time (only the affected documents failed, with the memory message; the server and the other
documents went on; nothing was left running), and results were identical, but **the default stays 1**. Concurrency 2
needs about 4 GB per parallel document plus the server, i.e. a backend with 8 GB or more of its own, which the
default Docker Desktop setup does not have. Memory returns to the server's baseline after every document (about
250 MiB after six documents, against 80 MiB at start and 2–4 GB during Docling), because Docling's memory leaves with its
child process.

**Stop during Docling** (live browser, same stack, concurrency 2, 5 GB; MBO, ISO 12100, EU 2014/68, GarVO). With MBO
and ISO 12100 both inside Docling, *Stop* on ISO 12100 in the queue panel cancelled it 1.6 s after the confirmation.
Its child process was gone, MBO's child (same process id) kept running, and the next document took the freed slot at
once. The server logged *Docling was stopped*, and the container's OOM counter stayed at 0. After a page reload,
*Stop* on EU 2014/68 in the library cancelled it after 0.6 s. Both were retried and completed (`technical_standard`,
16 top-level elements; `eu_directive`, 14). Afterwards no Docling process was left, and anonymous memory was 279 MiB.

## 6. Tests

| Test | Covers |
|---|---|
| `backend/tests/api/test_document_queue.py` | upload order = processing order, at most one at a time by default, independent results, a failed document followed by a successful one, invalid file then valid file, cancelling a queued document (positions move up), retry (same id, end of queue, 409 without stored PDF / wrong state), the bounded queue (429, nothing written), `MAX_CONCURRENT_DOCUMENTS=2` (two at once, never three), setting parsing, slots across processes and within one |
| `backend/tests/api/test_document_queue_docling.py` | the queue with real Docling child processes (`extract_pdf`, a stand-in program instead of Docling): at most two children with `MAX_CONCURRENT_DOCUMENTS=2` and one by default, a child killed like an OOM kill fails only its document while the other keeps running and the next starts, stopping a document terminates its child at once (SIGTERM; reported as cancelled, not out of memory) and frees its slot for the next one, stopping one of two running documents leaves the other's child untouched, the time limit fails only its document, no child left alive, every slot free afterwards |
| `backend/tests/test_docling_extraction.py` | added: a stop request terminates the child (SIGTERM) and the call returns only after it exited, a child ignoring SIGTERM is killed and still reported as stopped, the time limit, a finished child is not stopped, the timeout setting |
| `backend/tests/integration/test_document_queue_database.py` | with PostgreSQL: restart resumes queued documents in order, the interrupted one is failed (or cancelled when a stop was requested) and not re-run, a queued row without PDF fails, retry of an interrupted and of a failed upload under the same id, `requeue_document`, stage and queue position in `/api/documents` |
| `backend/tests/integration/test_database_api.py` | updated: queued rows survive `mark_interrupted_jobs`, new list fields |
| `frontend/src/demo/batchUpload.test.tsx` | selection (several files, remove, invalid files, duplicates), single-file flow unchanged, sequential uploads in order, per-document statuses and positions, failed + completed + processing side by side, opening a completed document while the queue continues, refused upload, cancel and retry, stop with confirmation, no-database fallback (re-upload, local PDF), clear finished, leave-page warning |
| `frontend/src/components/recentDocumentsActions.test.tsx` | library: queue position, stage and failure reason, cancel / retry, confirmation before stopping a running document |
| `frontend/e2e/batch.spec.ts` | real browser, real API and database (offline e2e setup): four files with one non-PDF, refused without stopping the others, completed / processing / queued at the same time, cancel + retry, library updated without refresh, open while the queue runs, reload |

## 7. Limitations

* **Memory decides the concurrency.** Each concurrent document is a separate Docling process with its own models;
  concurrency 2 needs about twice the memory and saved only about 20 % of the time in the benchmark (§5). Raise
  `MAX_CONCURRENT_DOCUMENTS` only with about 4 GB per parallel document available to the backend, not on the default
  Docker Desktop VM. With too little memory, documents fail with the memory message (nothing else breaks).
* **Stopping and the time limit act on Docling only.** The parsing stages after Docling cannot be interrupted; they take
  seconds to about a minute for the largest documents. A stopped or timed-out document starts Docling from the beginning
  when it is retried.
* **A server restart interrupts the running documents.** They are marked failed and can be retried; queued ones resume.
  Docker Compose has no restart policy for the backend, so a crashed backend must be started again.
* The queue panel is per page; after a reload the library is the place to follow and act on documents.
* Without database persistence, the queue is lost with the process, cancelled or failed documents cannot be retried on
  the server (the frontend uploads its copy again), and the oldest finished jobs beyond 10 are removed (unchanged).
* The API must still run as one process (in-memory job registry); the slots only keep a second process from doubling the
  Docling load.
