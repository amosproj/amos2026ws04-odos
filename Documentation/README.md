# ODOS documentation

Documentation for the simplified live PDF-processing prototype. Start with the architecture overview.

| Document | Contents |
|---|---|
| [architecture.md](architecture.md) | Components, live data flow, API and frontend |
| [development.md](development.md) | Windows setup, startup, CLI and manual verification |
| [document-model.md](document-model.md) | Internal structure, text, source references and diagnostics |
| [legal-json.md](legal-json.md) | Custom Legal JSON 2.0, schema and traceability |
| [rule-json.md](rule-json.md) | The retired Rule JSON 2.0 design; its schema is kept as a historical artifact |
| [rule-json-3.md](rule-json-3.md) | Rule JSON 3.0, the only active format: rule sets, semantics, validator, extraction, review hashing, historical 2.0 jobs, frontend, measurements |
| [rule-json-3-proposal.md](rule-json-3-proposal.md) | Design record of Rule JSON 3.0: limits of 2.0, the model, examples, decisions |
| [rule-json-3-root-causes.md](rule-json-3-root-causes.md) | Why Rule JSON 3.0 extraction produced invalid or wrong rules: per-rule trace, correct forms, fixes, prompt-12 results, the prompt-13 source-fidelity pipeline and the plan for the final benchmark, its results and the post-benchmark fixes |
| [rule-json-3-retest-plan.md](rule-json-3-retest-plan.md) | Rule JSON 3.0: the targeted retest of the remaining benchmark failures (7 runs) and the reserved unseen document (plan, not run) |
| [definitions-json.md](definitions-json.md) | Definitions JSON 1.3: definition extraction from Legal JSON (structure and regular expressions, no model call), format, lifecycle, stale protection, API, the Definitions tab of Document Review, context enrichment (exclusions, related definitions, symbols, citing provisions, scope status), the exact defining expression, categories, typed designations and deterministic validation, the audit rounds, limitations |
| [ontology-mapping.md](ontology-mapping.md) | Ontology mapping: matching definitions to an uploaded ontology, review, SSSOM and JSON exports, accepted mappings in rule extraction, the `odos-rule-alignment` 0.2 contract for the twin-mapping generator, integration requirements, limitations and key results |
| [definition-extraction-benchmark.md](definition-extraction-benchmark.md) | Definition extraction: audit, offline benchmark (regular expressions vs spaCy), Phase 2 results on the frozen reference and a new held-out set, the context-enrichment benchmark and the quality audit and benchmark of the defining expression |
| [definitions-json-proposal.md](definitions-json-proposal.md) | Design record of the definitions proposal before implementation (historical; the published format is Definitions JSON 1.3) |
| [bedrock-rule-extraction.md](bedrock-rule-extraction.md) | LLM rule extraction: Legal JSON 2.0 → Amazon Bedrock (Claude Sonnet 4.6) → Rule JSON 3.0; configuration, parts and context, answer reading, API, CLI, Docker |
| [validation-backend-design.md](validation-backend-design.md) | The SHACL validation backend and its design |
| [shacl-semantic-verification.md](shacl-semantic-verification.md) | When a SHACL result is a verdict: how a generated shape is compared with the logic of its rule, measurements, limitations |
| [shacl-performance.md](shacl-performance.md) | How long a SHACL validation takes and what it costs: parallel rules, processes and time limits, cancellation, stored shapes, errors, measurements |
| [shacl-generation-quality.md](shacl-generation-quality.md) | How SHACL shapes are generated, and how good they are |
| [shacl-safety-baseline.md](shacl-safety-baseline.md) | What a SHACL result may claim, saved reports, refused shapes |
| [ci.md](ci.md) | CI jobs and quality gates: PostgreSQL integration tests, Rule JSON contract, browser tests, secret scan, type check, coverage thresholds, no paid Bedrock requests |
| [parsing.md](parsing.md) | Parsing stages and German/EU profiles |
| [batch-document-upload.md](batch-document-upload.md) | Batch PDF upload and the document processing queue: frontend, API, restart and retry, `MAX_CONCURRENT_DOCUMENTS`, Docling memory and thread safety, the concurrency benchmark, limitations |
| [database-poc.md](database-poc.md) | Optional PostgreSQL 17 + JSONB persistence (proof of concept, macOS setup, tests) |
| [docker-postgresql-guide.md](docker-postgresql-guide.md) | Docker Compose workflow, `psql` inspection of persisted Legal JSON, JSONPath queries, volumes and troubleshooting |

## Scope of this documentation

These files describe the simplified target version: live processing only and no prepared-example mode. Runtime schema and structural validation remain part of PDF processing. Automated tests live in `backend/tests/`, next to the frontend sources and in `frontend/e2e/`; [development.md](development.md), [database-poc.md](database-poc.md) and [ci.md](ci.md) describe how to run them.

This README is the documentation index, not a replacement for the repository's root README. Sprint submissions belong in `Deliverables/`.
