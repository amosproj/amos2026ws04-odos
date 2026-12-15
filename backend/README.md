# ODOS Backend

The Python package `odos` converts legal PDFs into structured data: Docling extracts layout and text, the backend
parses German and EU legal structure, and the result is exported as **Custom Legal JSON 2.0**. An optional second
step sends the Legal JSON to **Amazon Bedrock** (Claude Sonnet 4.6) and stores machine-readable compliance rules
as a **Rule JSON 3.0** rule set, ready for human review.

This README is the main entry point for backend setup, the Bedrock rule extraction feature, and troubleshooting.
For the Docker + build workflow, see [../DOCKER.md](../DOCKER.md). For detailed technical internals, see
[Documentation/bedrock-rule-extraction.md](../Documentation/bedrock-rule-extraction.md).

---

## Table of Contents

1. [Overview](#1-overview)
2. [Architecture](#2-architecture)
3. [Prerequisites](#3-prerequisites)
4. [Quick Start with Docker Compose](#4-quick-start-with-docker-compose)
5. [API Reference](#5-api-reference)
6. [CLI Reference](#6-cli-reference)
7. [Output Files and Rule JSON](#7-output-files-and-rule-json)
8. [Configuration](#8-configuration)
9. [Troubleshooting](#9-troubleshooting)
10. [Security and Costs](#10-security-and-costs)
11. [Current Limitations](#11-current-limitations)
12. [For Reviewers](#12-for-reviewers)
13. [Source Layout](#13-source-layout)
14. [Further Reading](#14-further-reading)

---

## 1. Overview

ODOS converts legal PDFs into structured legal data for downstream compliance tooling.

**PDF processing pipeline** (always available):

| Stage | What it does |
|---|---|
| Extraction | Docling converts the PDF to raw JSON and Markdown |
| Normalization | Reading order is corrected; text evidence is built for source highlighting |
| Parsing | German and EU legislative structure is recognized; sentences and footnotes are identified |
| Export | Custom Legal JSON 2.0 is written with full provenance back to source pages |

**LLM rule extraction** (optional, requires an Amazon Bedrock API key):

| Stage | What it does |
|---|---|
| Parts and context | The selection is divided into parts (§ provisions, articles, annex sections, clauses); each carries its LLM input V2 and the provisions it references, its exceptions, scope and definitions |
| Bedrock calls | Each part is sent to Claude Sonnet 4.6 with the compact Rule JSON 3.0 prompt (one call, or up to three with a source check and one correction) |
| Validation | The answer is read, names are written in ASCII, every rule is checked against the Rule JSON 3.0 schema within its rule set |
| Deterministic checks | Logic, units, sources, source fidelity and coverage are checked; findings flag, they never change what a rule states |
| Output | One Rule JSON 3.0 rule set of `draft` rules in `rules.json`, ready for human review |

Both steps run independently. The PDF pipeline is not changed by the Bedrock integration.

---

## 2. Architecture

### Full workflow

```
                    ┌─────────────────────────────────────────────┐
                    │                 ODOS Backend                 │
  PDF ──► POST /api/jobs ──► Docling ──► Parser ──► document.json  │
                    │                                              │
  document.json ──► POST /api/jobs/{id}/rule-extraction            │
                    │       │                                      │
                    │       ▼                                      │
                    │  Parts + LLM input V2 + context              │
                    │  (selection, size check, 3.0 system prompt)  │
                    │       │                                      │
                    │       ▼                                      │
                    │  Amazon Bedrock (Claude Sonnet 4.6)          │
                    │  eu-central-1 / eu.anthropic.claude-sonnet-4-6│
                    │       │                                      │
                    │       ▼                                      │
                    │  Answer reading, schema, deterministic       │
                    │  checks, optional source check + correction  │
                    │       │                                      │
                    │       ▼                                      │
                    │   rules.json (Rule JSON 3.0 rule set, draft) │
                    └─────────────────────────────────────────────┘
```

### Key design decisions

- **Rule JSON 3.0 only.** One rule set per document (entities, facts, scopes, rules); the 2.0 schema is kept as a historical artifact, and a job extracted as 2.0 must be extracted again ([Documentation/rule-json-3.md](../Documentation/rule-json-3.md#6-historical-rule-json-20-jobs)).
- **Parts, not one request.** Large documents are extracted part by part; parts share requests in groups and run on up to four workers.
- **Checks flag, they do not rewrite.** A rule that fails the schema is rejected and kept as a candidate; deterministic findings and correction suggestions go to the reviewer.
- **Draft-only output.** Every rule has `review.status: "draft"`. Human review is required before any rule is used for compliance decisions.
- **Separation from live processing.** The PDF pipeline runs in its own worker. The Bedrock call runs in a separate single-worker executor, so a long extraction never blocks a PDF upload.

For module-level details, see [Documentation/bedrock-rule-extraction.md](../Documentation/bedrock-rule-extraction.md).

---

## 3. Prerequisites

### Docker Compose (recommended)

- Docker Desktop with Linux containers (WSL 2 backend on Windows)
- A root `.env` file (copy from `.env.example`, fill in Postgres password)
- For rule extraction: an Amazon Bedrock API key — see [Getting a Bedrock API key](#getting-a-bedrock-api-key)

### Local (Windows / macOS / Linux)

- Python 3.12
- Node.js 22 (frontend only)
- Network access for the first Docling model download

### Getting a Bedrock API key

1. Open the AWS Console → **Amazon Bedrock → API keys**.
2. Create a key and copy it immediately (shown only once).
3. Paste it into `.env` as `AWS_BEARER_TOKEN_BEDROCK=<your-key>`.
4. The key must have access to `eu.anthropic.claude-sonnet-4-6` in `eu-central-1`.
5. Never commit the key to Git. `.env` is git-ignored by default.

---

## 4. Quick Start with Docker Compose

This is the recommended path for running all components together.

### 4.1 Configure the environment

```bash
cp .env.example .env
# Edit .env: set POSTGRES_PASSWORD (any local password)
# Optional: paste your Bedrock API key into AWS_BEARER_TOKEN_BEDROCK
```

### 4.2 Build and start

```bash
docker compose build
docker compose up -d
```

Wait until all services are healthy:

```bash
docker compose ps
```

### 4.3 Open the application

| URL | Purpose |
|---|---|
| http://localhost:5173 | Frontend (upload PDFs, browse results) |
| http://localhost:8000/docs | Interactive API documentation |

### 4.4 Verify Bedrock connectivity (if key is configured)

```bash
docker compose exec backend odos bedrock-check
```

Expected output:

```
env file:   /path/to/.env (2 Bedrock setting(s) applied)
region:     eu-central-1
model:      eu.anthropic.claude-sonnet-4-6
answer:     'ok'
stop:       end_turn
tokens:     14 in, 5 out (1234 ms)
```

### 4.5 Stop and restart

```bash
docker compose down          # stop, keep volumes
docker compose up -d         # start again
```

After source changes, rebuild only the backend (preserves volumes):

```bash
docker compose build backend
docker compose up -d --no-deps backend
```

---

## 5. API Reference

The backend exposes a REST API at `http://localhost:8000`. Full interactive documentation is available at `/docs`.

### Core processing endpoints

| Method | Route | Description |
|---|---|---|
| `POST` | `/api/jobs` | Upload a PDF (multipart field `file`); returns a queued job |
| `GET` | `/api/jobs/{id}` | Job status, stage, message and result summary |
| `GET` | `/api/jobs/{id}/files/{name}` | Download a result file (see [Output Files](#7-output-files-and-rule-json)) |
| `GET` | `/api/documents` | Metadata of stored documents; `[]` without database persistence |
| `GET` | `/api/jobs/{id}/pdf` | Original PDF (database persistence only) |
| `DELETE` | `/api/jobs/{id}` | Delete a job and its files |

Job status values: `queued` · `processing` · `completed` · `unsupported` · `failed`

### Rule extraction endpoints

Both endpoints require the job to be in `completed` status. Each `POST` is a paid Bedrock call.

#### Start an extraction

```bash
# Whole document (use --element-id or the body below for large documents)
curl -X POST http://localhost:8000/api/jobs/{id}/rule-extraction

# Specific section only (recommended; reduces cost and response time)
curl -X POST http://localhost:8000/api/jobs/{id}/rule-extraction \
  -H "Content-Type: application/json" \
  -d '{"elementIds": ["doc/teil-2/par-6"], "maxModelCalls": 1}'
```

`maxModelCalls: 3` adds a source check and one correction per part. `POST .../rule-extraction/preview` with the same body is free and shows the parts and estimated tokens first.

Returns `202 Accepted` immediately with the initial status:

```json
{
  "status": "queued",
  "scope": ["doc/teil-2/par-6"],
  "startedAt": null,
  "completedAt": null
}
```

**Error responses** (no Bedrock call is made in these cases):

| HTTP | Meaning |
|---|---|
| `404` | Job not found, or `document.json` missing |
| `409` | Job not completed, or an extraction is already queued/running for this job |
| `413` | Document too large for the context window; use `elementIds` to narrow scope |
| `422` | Unknown element IDs, unreadable `document.json`, or invalid request body |
| `429` | Queue full (`ODOS_RULE_EXTRACTION_MAX_QUEUED` reached) |
| `503` | Bedrock not configured (missing key or invalid setting) |

#### Poll status

```bash
curl http://localhost:8000/api/jobs/{id}/rule-extraction
```

Returns the current extraction status. Example of a completed extraction:

```json
{
  "status": "completed",
  "scope": ["doc/teil-2/par-6"],
  "startedAt": "2026-11-18T20:00:00Z",
  "completedAt": "2026-11-18T20:01:35Z",
  "counts": {
    "proposed": 19,
    "accepted": 19,
    "rejected": 0,
    "repaired": 0,
    "flagged": 1
  },
  "coverage": {
    "sentences": 23,
    "sentencesCited": 21,
    "uncitedSentences": [...],
    "elements": 26,
    "elementsCited": 26
  },
  "modelOutput": {
    "requests": 1,
    "parse": "workflow",
    "partial": false
  },
  "review": {
    "status": "draft",
    "humanReviewRequired": true
  },
  "modelId": "eu.anthropic.claude-sonnet-4-6",
  "promptVersion": "15",
  "rulesFile": "rules.json"
}
```

On failure, `status` is `"failed"` and the response includes `errorCode` (e.g. `bedrock_auth`, `bedrock_timeout`, `too_large`) with a fixed message. See [Troubleshooting](#9-troubleshooting) for a full list.

#### Retrieve the result

```bash
curl http://localhost:8000/api/jobs/{id}/files/rules.json
```

Returns the Rule JSON 3.0 rule set including `_generation` metadata (token counts, rejected candidates, coverage, per-part extraction status). A failed extraction never overwrites an existing `rules.json`.

---

## 6. CLI Reference

### Local installation (macOS / Linux)

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
pip install --no-deps -e .
```

### Local installation (Windows PowerShell)

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

Start the API (leave this terminal running):

```powershell
.\.venv\Scripts\python.exe -m uvicorn odos.api:app --port 8000
```

### Core processing commands

```bash
# Full pipeline: PDF → Legal JSON
odos process path/to/law.pdf -o output/law --mode german_law
odos process path/to/eu.pdf  -o output/eu  --mode eu_legislation

# Individual steps
odos extract   path/to/law.pdf -o output/raw
odos normalize output/raw/docling_raw.json --pdf path/to/law.pdf --mode german_law
odos legal-json output/raw/document_model.json
```

Available modes: `german_law`, `eu_legislation`. The web API detects the mode automatically; the CLI requires it explicitly.

### Bedrock commands

The CLI reads the Bedrock API key from `.env` (searched in the working directory, its parents, and the repository root). The key is never echoed; only the file name and setting count are shown.

#### Connectivity check (a few tokens, low cost)

```bash
odos bedrock-check
```

#### Dry run (no API call, no cost)

```bash
odos extract-rules storage/{job-id}/document.json --dry-run
# Shows scope, model, estimated token count; sends nothing
```

#### Extract rules for a specific section

```bash
odos extract-rules storage/{job-id}/document.json \
  --element-id doc/teil-2/par-6
# Writes rules.json next to document.json; use -o to change the output path
```

#### Extract rules for multiple sections

```bash
odos extract-rules storage/{job-id}/document.json \
  --element-id doc/teil-2/par-6 \
  --element-id doc/teil-2/par-7
```

#### Extract the whole document (use with care)

```bash
odos extract-rules storage/{job-id}/document.json
# MBO ≈ 200 000 estimated input tokens; EU Machinery Regulation ≈ 230 000.
# If the answer reaches ODOS_BEDROCK_MAX_TOKENS it stops with an error and uses nothing.
# Prefer --element-id while exploring.
```

### In Docker

```bash
docker compose exec backend odos bedrock-check
docker compose exec backend odos extract-rules \
  /data/odos-storage/{job-id}/document.json \
  --element-id doc/teil-2/par-6
```

The job ID appears in the web UI and is the directory name inside the `backend_storage` volume. After extraction, the Rule JSON view of that job in the frontend shows the result.

---

## 7. Output Files and Rule JSON

### Result files per job

| File | Served by API | Contents |
|---|---|---|
| `document.json` | Yes | Custom Legal JSON 2.0: legal structure, sentences, provenance |
| `document_model.json` | Yes | Internal model: source coordinates, diagnostics |
| `docling_raw.json` | Yes | Raw Docling output |
| `validation_report.json` / `.md` | No | Parser diagnostics (not served) |
| `rules.json` | Yes | Rule JSON 3.0 rule set + `_generation` metadata |
| `rule_extraction.json` | No | Live extraction status (not served) |
| `rule_extraction_report.json` | Yes | Workflow report of the last extraction |
| `extraction-runs/` | No | Private: each run's parts and raw model answers (deleted with the job) |

### Understanding rules.json

```
rules.json
├── schemaVersion        "3.0"
├── document             id, title, version, language of the Legal JSON
├── entities, facts      the declared vocabulary the rules use
├── scopes[]             where the document (or a part of it) applies
├── rules[]              requirements, definitions, derogations (all with review.status: "draft")
│   ├── id, type, modality, subject, title, text
│   ├── when / require / defines / means / target   the machine-readable logic
│   ├── exceptions[]     with their own condition and effect
│   ├── src[]            cited elements and sentences, with role (primary, context, definition, reference)
│   └── review           status: "draft", origin, ambiguities[], notes[]
└── _generation          model, prompt version, tokens, counts, coverage, extraction status, rejected candidates
```

**What "draft" means.** A rule is kept because it is valid Rule JSON 3.0 within its rule set and cites elements of the document. It has *not* been verified for legal correctness: the deterministic findings shown in the review flag what they can recognise, and a reviewer must check whether the logic faithfully represents the text.

**Coverage reporting.** `_generation.coverage` lists every sentence that no rule or scope cites as primary wording (`uncitedSentences`), and among them the text most likely to hold a missing rule (`uncitedNormative`, also shown as findings) and the uncited text with an explanation (`uncitedExplained`).

For the checks and the review, see [Documentation/rule-json-3.md](../Documentation/rule-json-3.md); for the pipeline, [Documentation/bedrock-rule-extraction.md](../Documentation/bedrock-rule-extraction.md).

---

## 8. Configuration

### Core backend variables

| Variable | Default | Purpose |
|---|---|---|
| `ODOS_STORAGE_DIR` | temporary | Job-file directory; temporary storage is removed at shutdown |
| `ODOS_MAX_UPLOAD_MB` | `50` | PDF upload size limit |
| `ODOS_DATABASE_ENABLED` | off | `1` enables PostgreSQL persistence (jobs, Legal JSON, startup restore) |

### Database variables (required when `ODOS_DATABASE_ENABLED=1` or when using Docker Compose)

| Variable | Example |
|---|---|
| `POSTGRES_USER` | `odos` |
| `POSTGRES_PASSWORD` | *your local password* |
| `POSTGRES_DB` | `odos` |

### Bedrock variables (optional — rule extraction only)

Copy the Bedrock block from `.env.example` into `.env`, fill in the key, and save.

| Variable | Default | Purpose |
|---|---|---|
| `AWS_BEARER_TOKEN_BEDROCK` | *required* | Bedrock API key; read by boto3, never logged |
| `ODOS_BEDROCK_REGION` | `eu-central-1` | AWS region (not `AWS_REGION`, to avoid shell pollution) |
| `ODOS_BEDROCK_MODEL_ID` | `eu.anthropic.claude-sonnet-4-6` | Model or inference profile ID |
| `ODOS_BEDROCK_MAX_TOKENS` | `32000` | Output token limit per request |
| `ODOS_BEDROCK_MAX_ATTEMPTS` | `3` | Transport-level retries (throttling, 5xx, timeouts) |
| `ODOS_RULE_EXTRACTION_MAX_QUEUED` | `3` | Maximum concurrent or waiting extractions before a 429 |

For the full variable list (timeouts, context window, run directory of the CLI), see the [configuration table](../Documentation/bedrock-rule-extraction.md#configuration) in the technical reference.

---

## 9. Troubleshooting

### Startup and Docker

| Problem | What to check |
|---|---|
| `POSTGRES_*` variable errors | Create `.env` from `.env.example` and fill in `POSTGRES_PASSWORD` |
| Backend unhealthy | `docker compose logs --tail 100 backend` |
| Port already in use | Stop a previous ODOS stack or conflicting local server |
| Database authentication fails | Credentials must match those used when the volume was initialized |
| Frontend does not open | `docker compose ps` and `docker compose logs --tail 100 frontend` |

### Bedrock API errors

| `errorCode` | Meaning and fix |
|---|---|
| `not_configured` | `AWS_BEARER_TOKEN_BEDROCK` is missing or empty; check `.env` and restart the backend |
| `bedrock_auth` | Key rejected (401/403): expired, wrong key, or no access to `eu.anthropic.claude-sonnet-4-6` in `eu-central-1` |
| `bedrock_throttled` | Bedrock rate limit; wait and retry (the client retries automatically up to `ODOS_BEDROCK_MAX_ATTEMPTS`) |
| `bedrock_timeout` | The request timed out; increase `ODOS_BEDROCK_READ_TIMEOUT_SECONDS` (default 600 s) or use a narrower `--element-id` scope |
| `bedrock_unavailable` | Network or Bedrock endpoint unreachable; check connectivity |
| `bedrock_request` | Wrong model ID, invalid request, or other Bedrock error; check `ODOS_BEDROCK_MODEL_ID` |
| `model_response` | Malformed or empty Bedrock response |
| `too_large` | Input exceeds the context window; use `elementIds` to reduce scope |
| `nothing_to_extract` / `invalid_scope` | The selection holds no text to extract, or names unknown elements |
| `internal` | Unexpected backend error; check the backend log |

### Key file not found by CLI

`odos extract-rules` and `odos bedrock-check` search for `.env` in the working directory and its parents. If the
key is not picked up, run from the repository root, or set `ODOS_ENV_FILE=/absolute/path/to/.env`.

### Extraction quality issues

If rules are unexpectedly rejected or uncited sentences appear:

1. Read the rejected candidates in the extraction status (also `_generation.rulesRejected`): each entry includes the reason and the rule as proposed.
2. Read the per-part extraction status: a part whose answer was unreadable or truncated says what to do (`actionRequired`).
3. Check the `uncited_normative` findings (`_generation.coverage.uncitedNormative`) for missed provisions.
4. Run the extraction tests to confirm the pipeline (no test calls Bedrock):
   ```bash
   cd backend
   python -m pytest tests/llm/test_bedrock_client.py tests/llm/test_model_output.py tests/llm/extraction/test_rule_extraction.py \
     tests/api/test_rule_extraction_api.py tests/rule_json_v3 -v
   ```

---

## 10. Security and Costs

### Credentials

- The Bedrock API key lives only in `.env` (git-ignored) and in the backend container's environment.
- boto3 reads the key automatically; it is never logged, never included in error messages, never sent to any service other than `bedrock-runtime.eu-central-1.amazonaws.com`.
- Raw model answers are kept only in the job's `extraction-runs/` directory (never served) and are deleted with the job; credentials in them are masked.

### Cost

Each `POST /api/jobs/{id}/rule-extraction` is a paid AWS Bedrock call. Charges are based on input and output tokens.

| Scenario | Approximate token count |
|---|---|
| `odos bedrock-check` | ~15 tokens (negligible) |
| MBO § 6 (one section, ~23 sentences) | ~16 000 input / ~17 000 output |
| MBO whole document | ~200 000 estimated input |
| EU Machinery Regulation whole document | ~230 000 estimated input |

With `maxModelCalls: 3` (CLI `--max-model-calls 3`) a part can cost up to three calls: the extraction, a source check and one correction. The preview in the frontend and `--dry-run` estimate the size before anything is sent.

### Endpoint access

The rule extraction endpoint (`POST /api/jobs/{id}/rule-extraction`) has **no authentication**. It is intended for internal use in a trusted environment. Do not expose it to the public internet without adding authentication.

---

## 11. Current Limitations

### Implemented and validated

- Rule extraction pipeline: Legal JSON 2.0 → parts with context → Bedrock → one Rule JSON 3.0 rule set (prompt 15)
- Schema validation within the rule set, deterministic findings, source-fidelity checks, coverage
- Optional source check and one correction per part; corrections that change a rule become suggestions for the reviewer
- Human review with dependency-aware invalidation, scope review and a self-contained approved export
- Offline reprocessing of stored answers (`odos reprocess-rules`) and validation (`odos validate-rules`)
- API endpoints with background execution, preview, stop and status polling; CLI `bedrock-check`, `extract-rules`

### Known limitations

| Area | Current state | Planned |
|---|---|---|
| Endpoint authentication | None; internal use only | Add token-based auth before exposing externally |
| Multi-process deployment | Extraction state is stored in a file, not the database; single process only | Migrate state to the `documents` table |
| Semantic correctness | Deterministic checks flag what they recognise; legal correctness requires human review | No planned automation |
| Model limitations | Omissions inside a rule and missing relations of a scope are not always found ([rule-json-3.md §10](../Documentation/rule-json-3.md#10-limitations-and-decisions)) | Further measurement |
| Historical Rule JSON 2.0 jobs | Not read; the rules must be extracted again | – |

---

## 12. For Reviewers

This section is for project members and industry partners evaluating the current state of the Bedrock integration.

### What can be evaluated now

| Item | How to evaluate |
|---|---|
| **End-to-end extraction** | Process an MBO or EU document via the frontend, then call `POST /api/jobs/{id}/rule-extraction` with an element ID; poll until `completed` and open `rules.json` in the Rule JSON view |
| **Result quality** | Review the rules on the Rule Review page: check that they match the text, that their sources (`src`) cite the right sentences, and that the findings reflect genuine problems |
| **Coverage** | `_generation.coverage.uncitedSentences` lists provisions no rule cites; `uncitedNormative` the ones most likely to hold a missing rule |
| **Rejected candidates** | `_generation.rulesRejected` shows every candidate the pipeline rejected, with the schema error as reason and the rule as proposed |
| **Test suite** | No test calls Bedrock (the test guard blocks every request): `python -m pytest tests/llm/test_bedrock_client.py tests/llm/test_model_output.py tests/llm/extraction/test_rule_extraction.py tests/api/test_rule_extraction_api.py tests/rule_json_v3 -v` |
| **Example results** | `dev-fixtures/bedrock-extraction-results/` holds real extractions saved by Docker; those from before 3.0 are Rule JSON 2.0 and historical |

### What is not ready for external use

- **No endpoint authentication** on `POST /api/jobs/{id}/rule-extraction`.
- **Legal correctness** of extracted rules has not been verified against a reference; every rule must be reviewed before use.

---

## 13. Source Layout

| Path | Contents |
|---|---|
| `src/odos/api.py` | Web API, job handling, rule-extraction endpoints |
| `src/odos/pipeline.py` | PDF processing pipeline |
| `src/odos/docling_extraction.py` | Docling extraction |
| `src/odos/normalization/` | Reading order and source highlighting |
| `src/odos/parsing/` | Legal hierarchy, sentences, footnotes |
| `src/odos/document_model.py` | Internal data model |
| `src/odos/legal_json/` | Custom Legal JSON 2.0 export and validation |
| `src/odos/definitions/` | Definitions JSON 1.3: definition extraction from Legal JSON |
| `src/odos/llm/` | Everything that prepares for or talks to the model: Bedrock client (`bedrock.py`), answer reading (`model_output.py`), the errors of an extraction (`errors.py`) |
| `src/odos/llm/inputs/` | LLM input views V1/V2 of a Legal JSON (reduction, applicability) |
| `src/odos/llm/chunking/` | Which text each request owns (`chunk_planner.py`, `output_budget.py`), request scope and token estimate (`scope.py`), checked provisions and samples (`selection.py`) |
| `src/odos/llm/extraction/` | The Rule JSON 3.0 run (`runner.py`): request context, prompt, answer names, vocabulary, correction, verification, additive merge, results, offline replay |
| `src/odos/rule_json/` | Rule JSON 3.0 format and deterministic checks: schema, model, validator, source text and units, source fidelity, completeness, review classification and hashing |
| `src/odos/validation/` | Digital Twin validation layer (08C): `shared/` (engine-independent contracts, twin and rule ingestion, report building), `shacl/` (SHACL engine), `ruml/` (placeholder for RUML, Issue #145) |
| `src/odos/rule_reviews.py` | Human review state and approved export |
| `src/odos/rule_extraction_jobs.py` | Background execution and status management for API rule extraction |
| `src/odos/cli.py` | CLI entry point (`odos` command) |
| `schemas/odos-legal-json/2.0/` | Legal JSON 2.0 schema |
| `schemas/rule-json/3.0/` | Rule JSON 3.0 schema (`2.0/`: historical, not read) |
| `pyproject.toml` | Package metadata, direct dependencies, CLI entry point |
| `requirements.lock` | Pinned dependency set |
| `tests/` | Automated tests (pytest); no test calls Bedrock. One directory per area, mirroring `src/odos/`: `parsing/`, `normalization/`, `legal_json/`, `definitions/`, `llm/` (`inputs/`, `chunking/`, `extraction/`), `rule_json/`, `rule_json_v3/` (the Rule JSON 3.0 suite with its oracle and fixtures), `api/`, `integration/` (database, pipeline, partner PDFs), `validation/`; shared helpers and `conftest.py` at the top |
| `scripts/typecheck.py` | mypy check against `mypy-baseline.txt` ([ci.md](../Documentation/ci.md#static-type-checking)) |

---

## 14. Further Reading

| Document | Purpose |
|---|---|
| [Documentation/bedrock-rule-extraction.md](../Documentation/bedrock-rule-extraction.md) | Extraction pipeline: configuration, parts and context, answer reading, API, errors |
| [Documentation/rule-json-3.md](../Documentation/rule-json-3.md) | Rule JSON 3.0: model, semantics, validation, extraction, review, historical 2.0 jobs |
| [Documentation/architecture.md](../Documentation/architecture.md) | Component overview and live-processing data flow |
| [Documentation/rule-json.md](../Documentation/rule-json.md) | The retired Rule JSON 2.0 design (historical) |
| [Documentation/legal-json.md](../Documentation/legal-json.md) | Custom Legal JSON 2.0 schema and traceability |
| [Documentation/database-poc.md](../Documentation/database-poc.md) | Optional PostgreSQL 17 persistence: setup, tests |
| [DOCKER.md](../DOCKER.md) | Docker Compose build, test and startup workflow |
| [Documentation/development.md](../Documentation/development.md) | Local development setup (Windows/macOS/Linux) |
