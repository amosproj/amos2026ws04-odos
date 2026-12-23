# ODOS architecture

ODOS extracts legal PDFs and converts them into Custom Legal JSON 2.0. A Python backend processes uploaded PDFs; a React frontend displays the PDF, recognized legal structure and JSON outputs.

The current prototype does not interpret provisions as executable compliance rules. LLM rule extraction is available as an optional step, started from the frontend's Rule Extraction page, the API or the command line ([bedrock-rule-extraction.md](bedrock-rule-extraction.md)); digital-twin validation is a future step. Akoma Ntoso is not an output of this version.

## Components

| Component | Location | Responsibility |
|---|---|---|
| Web API | `backend/src/odos/api.py` | Uploads, processing jobs, result files and deletion |
| Pipeline | `backend/src/odos/pipeline.py` | Extraction, profile selection, parsing and export |
| Extraction | `backend/src/odos/docling_extraction.py` | Docling JSON and Markdown |
| Normalization | `backend/src/odos/normalization/` | Reading order, text evidence and highlighting |
| Parser | `backend/src/odos/parsing/` | Legal hierarchy, sentences and footnotes |
| Internal model | `backend/src/odos/document_model.py` | Content, hierarchy, provenance and diagnostics |
| Public export | `backend/src/odos/legal_json/` | Custom Legal JSON and validation |
| Persistence | `backend/src/odos/database.py`, `backend/src/odos/document_repository.py` | Optional PostgreSQL storage of jobs and Legal JSON (`psycopg` with plain SQL, no ORM; schema in `backend/db/001_documents.sql`, no migrations tool) |
| Definitions | `backend/src/odos/definitions/` | Definitions JSON 1.3 from the Legal JSON after every processing run: terms, verbatim definition text, the exact defining expression, category, typed designations, validation status, scope with its status, references, provenance and the context of each definition (exclusions, inclusions, related definitions, symbols, citing provisions; each verbatim with its location). Structure and regular expressions, no model call. Rule extraction gives each part the terms its text uses; [definitions-json.md](definitions-json.md) |
| Ontology mapping | `backend/src/odos/ontology_mapping/` | Ranks ontology terms (TerminusDB, RDF/OWL, JSON-LD) for every definition offline, stores the reviewer's decisions per job, exports JSON and SSSOM TSV, and gives the accepted mappings that apply to the rule extraction requests that use the terms; [ontology-mapping.md](ontology-mapping.md) |
| LLM rule extraction | `backend/src/odos/llm/` | Amazon Bedrock client and Legal JSON 2.0 → Rule JSON extraction (CLI `odos extract-rules`, or `POST /api/jobs/{id}/rule-extraction` as a background step of a completed job; not part of live processing) |
| Schemas | `backend/schemas/` | Legal JSON 2.0, Rule JSON and Definitions JSON 1.3 (JSON Schema Draft 2020-12) |
| Frontend | `frontend/src/` | Upload, progress, document library, PDF and result views |

## Live processing

1. The browser sends a PDF to `POST /api/jobs`.
2. The backend creates a job and runs Docling, producing `docling_raw.json` and `extracted.md`.
3. The pipeline records PDF text-layer evidence and attempts the German and EU profiles. Exactly one must recognize a supported structure; otherwise the document is reported as unsupported.
4. The parser creates the canonical `DocumentModel` and validation reports.
5. The exporter creates `document.json` and its validation report. Right after it, the definitions step reads `document.json` and writes `definitions.json`. A failure there is recorded and does not fail the document.
6. The browser loads `document_model.json` and `document.json`. It uses model provenance for PDF highlights.
7. Opening the Docling Raw JSON panel loads the complete `docling_raw.json` on demand.
8. The browser also requests the optional `rules.json` (a Rule JSON 3.0 rule set); it exists only after a rule extraction was run for the job (`odos extract-rules` or `POST /api/jobs/{id}/rule-extraction`), so the Artifacts Rule JSON view is empty until then. The Rule Extraction page reads the extraction status and `rules.json` and shows the stored rules without starting a new extraction. The API keeps the extraction status in `rule_extraction.json` and each run's parts and raw model answers in `extraction-runs/` in the job directory; neither is served. A `rules.json` written as Rule JSON 2.0 (before 3.0) is not read: the page asks for a new extraction.

The files form different views of one processing run. Raw Docling JSON describes extraction and layout. The internal model adds legal structure and diagnostics. Public Legal JSON contains legal content without technical source coordinates.

## API

| Method and route | Purpose |
|---|---|
| `POST /api/jobs` | Submit a multipart PDF in field `file`; it joins the processing queue (`429` while `MAX_QUEUED_DOCUMENTS` are waiting). A batch upload sends one request per file, one after another |
| `GET /api/jobs/{id}` | Read status, stage, message, summary and, while queued, `queuePosition` |
| `POST /api/jobs/{id}/cancel` | Cancel a queued document at once, or stop a processing one: a running Docling extraction is terminated within seconds, a later stage stops when it ends |
| `POST /api/jobs/{id}/retry` | Queue a failed or cancelled document again from its stored PDF, under the same id (database persistence; `409` when the PDF is not kept) |
| `GET /api/documents` | Metadata of the newest stored documents (`id`, `filename`, `status`, `stage`, `message`, `queuePosition`, `created_at`); `[]` without database persistence |
| `GET /api/jobs/{id}/files/{name}` | Read an allowed result file |
| `GET /api/jobs/{id}/pdf` | The original PDF of a completed, stored document (database persistence only; looked up through the document's stored key inside `ODOS_STORAGE_DIR`) |
| `GET /api/jobs/{id}/definitions` | The Definitions JSON of the current (structure-reviewed) Legal JSON, extracted again first when it is not current; `.../definitions/status` and `POST .../definitions/regenerate` ([definitions-json.md](definitions-json.md)) |
| `GET/POST/DELETE /api/jobs/{id}/ontology-mapping[...]` | Ontology upload, ranked candidates, review decisions, term search, history, JSON and SSSOM TSV exports, and the context rule extraction receives ([ontology-mapping.md](ontology-mapping.md#5-api)) |
| `DELETE /api/jobs/{id}` | Remove a job and its files (with database persistence, a queued or processing job cannot be deleted: `409`) |

Statuses are `queued`, `processing`, `completed`, `unsupported` and `failed`. Result files are served only for completed jobs. The allowed result files are `document_model.json`, `document.json`, `docling_raw.json`, `definitions.json` (always current, see above) and the optional `rules.json`.

The backend processes documents from a queue, one at a time by default (`MAX_CONCURRENT_DOCUMENTS`, see [batch-document-upload.md](batch-document-upload.md)); each processing document runs Docling in its own child process ([large-document-processing.md](large-document-processing.md)). It keeps an in-memory job registry. Without database persistence, default storage is temporary and removed at shutdown, `ODOS_STORAGE_DIR` retains files at another location but does not restore the job registry, old completed jobs are removed as the job limit is reached, and the uploaded PDF is deleted after processing (the browser displays its local copy). With `ODOS_DATABASE_ENABLED=1` (as in Docker Compose), every job is also recorded in PostgreSQL, the jobs are restored at startup, and the uploaded PDF stays in `ODOS_STORAGE_DIR` for `GET /api/jobs/{id}/pdf`; see [database-poc.md](database-poc.md).

## Frontend

`DemoApp.tsx` contains upload and result views despite its historical name. `live.ts` handles API requests and polling.

The result view shows the PDF next to the tabs *Legal structure*, *Definitions* and *Artifacts*. The Definitions tab (`DefinitionsPanel.tsx`, `useDefinitions.ts`) reads the definitions API only while it is shown and checks the status before showing anything ([definitions-json.md, section 10](definitions-json.md#10-frontend-the-definitions-tab)). Expanded cards show what the surrounding text says about each definition in collapsible sections, each item with its quote and a link to the PDF ([section 11.6](definitions-json.md#116-the-view)). It is read-only and no step of the workflow depends on it.

The simplified `fixtures.ts` contains only the shared `DemoResult` type; it does not fetch examples. Keep its type imports until they have been moved to another file.

Artifacts show Custom Legal JSON for the selected element or full document, plus a collapsible full-document Docling preview. The normal live view requires a running backend. A frontend production build alone does not deploy that backend.
