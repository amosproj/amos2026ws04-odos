# Large-document processing (memory)

Measured on the Docker backend image (Docling 2.143, CPU, Docker Desktop VM with 10 CPUs and 7.7 GB), 2026-12-20.

## Root cause

Docling, not the ODOS parser, dominated memory. For the 380-page Hamburg VV TB, the text-layer evidence and the parser profiles added about 50 MB and took 51 s, against 725 s for Docling.

1. **Unbounded page buffering inside Docling.** Docling parses and renders a page about ten times faster than its layout model can process it. Two settings let parsed pages pile up: each stage queue holds up to 100 pages (`queue_max_size`), and the PDF parser decodes another 32 pages ahead. Every waiting page holds its parsed text cells and its rendered image, 10–40 MB on dense table pages.
   - Hamburg VV TB: after 20 s, both queues in front of the layout model were full (200 pages), only 5 pages had passed layout, and anonymous memory was 3.9 GB.
   - When a slow table page later held the pipeline up, up to 100 more pages waited in front of the table model.
   - The document used the full 5 GB limit for its entire run. This is why the seven VV TB documents failed at 4.5 GB.
2. **Growth across uploads.** The backend ran Docling inside the server process. After one document, about 1.1–3 GB stayed resident:
   - `malloc_trim` released 1.25 GB, which was memory already freed but still held by the allocator;
   - the rest was model weights and per-thread PyTorch state.

   The next upload started from that level. A single long-lived process was OOM-killed after about 24 documents.
3. **No graceful failure.** A kernel OOM kill cannot be caught in Python, and the backend service has no restart policy. One PDF that was too large stopped the whole API (exit 137).

## Changes (`backend/src/odos/docling_extraction.py`, `api.py`)

- **Bounded buffers:**
  - `queue_max_size=24` (default 100) and parser look-ahead `max_concurrent_results=8` (default 32).
  - This changes only how many pages wait between Docling's stages. Every page is processed in the same way.
  - `docling_raw.json` is byte-identical to develop for Hamburg VV TB and MBO.
  - For 8 documents from all categories it is identical to the previous benchmark output, apart from `origin.filename`/`name` (those outputs came from uploads stored as `source.pdf`).
- **Docling in a child process per document** (`python -m odos.docling_extraction`):
  - The child writes `docling_raw.json` and `extracted.md` exactly as before.
  - When it exits, all of Docling's memory is returned to the operating system.
  - The child sets `oom_score_adj=1000`, so under memory pressure the kernel kills it rather than the server.
  - A SIGKILLed child raises `ExtractionOutOfMemory`. The job then fails with its own message, and the server continues with the next upload. Any other failure raises `ExtractionError` and keeps the generic message.
  - The child never outlives the server. On Linux it asks to be killed when its parent dies (`PR_SET_PDEATHSIG`), and it exits at once if the parent is already gone. If the waiting thread is interrupted, `subprocess.run` kills the child.
  - The child leaves through `os._exit`, also after an error, so Docling's leftover threads cannot abort or block its exit.
  - The temporary result file is removed in every case.
  - Cost: about 4 s per document for the child's imports. Docling's model initialisation (about 3 s) already ran for every upload before this change.

No document-specific logic, no change to the Docker memory limit or the compose architecture.

## Measurements

| | develop | this branch |
|---|---|---|
| Hamburg VV TB (380 p.) at 4.5 GB limit | OOM-killed | completes, 865 s, peak anon 3.65 GB |
| Hamburg VV TB at 5 GB limit, queue size only (in process, default read-ahead) | 778 s, pinned at the 5 GB limit | queue 24: 829 s, 3.53 GB (queue 8: 958 s, 2.83 GB) |
| Bremen MVV TB (2) (354 p.) at 4.5 GB | OOM-killed | completes, 1105 s |
| MBO (83 p.) | 110 s, peak 2.4 GB, server keeps 1.9 GB | 93 s, peak 2.4 GB, server keeps 0.5 GB |
| 8 consecutive documents, one 4.5 GB container | (one process OOM-killed after ~24 documents before) | server RSS flat at 451–474 MB, peak anon 2.56 GB |
| Oversized PDF in a 2 GB container | backend container killed (exit 137), next upload refused | job `failed` with the memory message, next upload completes |
| Live stack, idle backend after rebuild | 1.5 GB (after earlier jobs) | 80 MB; MBO upload peak 2.57 GB, back to 0.6 GB afterwards |

Queue 8 had the lowest memory, but it was 23 % slower: a batch of very dense tables stalled the table model for about 2 minutes, and the layout model had to wait. Queue 24 keeps the time close to develop.

The base working set of a Docling conversion is about 2 GB (models and inference), whatever the document size. `MALLOC_ARENA_MAX=2` did not change it.

## Concurrent extractions (batch processing)

- Every call of `extract_pdf` starts its own child with its own temporary result file, and there is no shared module state. Several extractions can therefore run at the same time, each with its own output directory.
- Each child needs about 2 GB as a base, plus up to 1.5 GB for dense documents (3.65 GB measured with the server). Concurrency should be limited to the memory available: about 4 GB per parallel extraction.
- Under memory pressure the kernel kills the largest child. Only that job fails, with the memory message.
- Each child also uses Docling's own threads (`OMP_NUM_THREADS=4` in the image), so CPU sets a second limit.
- Code that stops a child on purpose must send SIGTERM, not SIGKILL. A SIGKILL is reported as out of memory.
- The batch queue bounds the number of children: `MAX_CONCURRENT_DOCUMENTS` (default 1) documents, so children, at a time. Measured concurrency 1 vs 2 and the combined design: [batch-document-upload.md](batch-document-upload.md) §4–5.

## Not verified (time-boxed)

- Of the seven VV TB documents, only Hamburg (2) and Bremen (2) were rerun at 4.5 GB. Rheinland-Pfalz (2), BayTB (both) and Schleswig-Holstein were not rerun. Neither was **VVTB Hessen (601 pages)**, the only one of the seven that is not `unsupported` on macOS.
- The full 117-document benchmark was not rerun. The parser code is unchanged, and Docling's output is identical apart from the file name in `origin` (8 sampled documents across all categories). The previous results therefore carry over, but they were not recomputed.
- Since the batch upload work, stopping a document terminates its Docling child (SIGTERM, SIGKILL after 10 s), and every Docling run has a time limit (`ODOS_EXTRACTION_TIMEOUT_SECONDS`, default 2 hours, 0 = none): see [batch-document-upload.md](batch-document-upload.md) §4.
- The parent-death guard uses Linux `prctl`. On macOS only the start-up check applies.
