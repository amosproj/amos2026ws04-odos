"""Names of the files ODOS writes for a document: one source for the pipeline and the CLI.

The web API (`odos.api`) serves them and the frontend (frontend/src/demo/live.ts) requests them by these names:
never rename one.
"""

from __future__ import annotations

DOCLING_RAW = "docling_raw.json"  # Docling's lossless JSON
DOCLING_MARKDOWN = "extracted.md"  # Docling's Markdown, for people
EXTRACTION_META = "extraction.json"  # kept next to the Docling output; not a downloadable artifact
READING_ORDER_EVIDENCE = "pdf_text_lines.json"  # PDF text layer (normalization.reading_order)
DOCUMENT_MODEL = "document_model.json"  # canonical model incl. internal diagnostics
VALIDATION_REPORT = "validation_report.json"
VALIDATION_REPORT_MD = "validation_report.md"
LEGAL_JSON = "document.json"  # public JSON serialization of the canonical model
RULE_JSON = "rules.json"  # optional extracted Rule JSON collection; written by `odos extract-rules` (odos.llm), not by live processing
LEGAL_JSON_REPORT = "legal_json_validation_report.json"
DEFINITIONS_JSON = "definitions.json"  # Definitions JSON of the effective (structure-reviewed) Legal JSON; odos.definitions
DEFINITIONS_STATUS = "definitions_status.json"  # the last extraction's outcome; not a downloadable artifact

LLM_INPUT_V1 = "llm_input_v1.json"
LLM_INPUT_V2 = "llm_applicability_input_v2.json"
LLM_INPUT_REPORT = "llm_input_report.json"
