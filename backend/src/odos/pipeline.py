"""End-to-end pipeline (`odos process`): Docling extraction, parsing and Custom Legal JSON.

It produces the files the web API (`odos.api`) serves to the frontend.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from odos.artifact_names import DOCLING_MARKDOWN, DOCLING_RAW, EXTRACTION_META
from odos.docling_extraction import extract_pdf
from odos.parsing.engine import parse
from odos.parsing.profiles import PROFILES, LegalProfile, get
from odos.normalization.reading_order import write_evidence

log = logging.getLogger("odos.pipeline")


class ProcessingMode(StrEnum):
    GERMAN_LAW = "german_law"  # Docling + German legal structure parser
    EU_LEGISLATION = "eu_legislation"  # Docling + EU legal structure parser
    TECHNICAL_STANDARD = "technical_standard"  # Docling + technical-standard parser (DIN, EN, ISO, IEC, VDE)


class Outcome(StrEnum):
    COMPLETED = "completed"
    UNSUPPORTED = "unsupported"  # processed, but no structure/Legal JSON is offered


UNRECOGNIZED = ("The document type could not be recognized: neither German legislation (sections '§ <number> <title>'), "
                "EU legislation (articles 'Artikel <n>') nor a technical standard (numbered clauses like '1 Scope') "
                "was found. ODOS does not produce a legal structure or Legal JSON for it.")  # fmt: skip
AMBIGUOUS = ("The document type is ambiguous: more than one profile (German, EU or technical standard) recognised "
             "a structure. ODOS does not produce a legal structure or Legal JSON for it.")  # fmt: skip


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_or_reuse(pdf: Path, out_dir: Path) -> dict:
    """Run Docling once per PDF: reuse docling_raw.json/extracted.md when they belong to this exact file."""
    raw, md, meta = out_dir / DOCLING_RAW, out_dir / DOCLING_MARKDOWN, out_dir / EXTRACTION_META
    sha = _sha256(pdf)
    if raw.is_file() and md.is_file() and meta.is_file():
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except ValueError:
            m = {}
        if m.get("pdf_sha256") == sha:
            doc = json.loads(raw.read_text(encoding="utf-8"))
            return {"pages": len(doc.get("pages", {})), "docling_items": len(doc.get("texts", [])) + len(doc.get("tables", [])),
                    "docling_status": m.get("docling_status", "success"), "docling_warnings": m.get("docling_warnings", []),
                    "extraction_reused": True}  # fmt: skip
    ex = extract_pdf(pdf, out_dir)  # writes docling_raw.json / extracted.md
    meta.write_text(json.dumps({"pdf_sha256": sha, "docling_status": ex.status, "docling_warnings": ex.warnings}), encoding="utf-8")
    return {"pages": ex.pages, "docling_items": ex.text_items + ex.tables, "docling_status": ex.status,
            "docling_warnings": ex.warnings, "extraction_reused": False}  # fmt: skip


class PipelineResult(BaseModel):
    outcome: Outcome
    message: str | None = None
    summary: dict = Field(default_factory=dict)


def run_pipeline(pdf: Path, out_dir: Path, mode: ProcessingMode | None = None, progress: Callable[[str], None] = lambda stage: None) -> PipelineResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    progress("extracting")
    summary = extract_or_reuse(pdf, out_dir)
    # PDF text-layer evidence for pages where Docling's layout boxes overlap (read by the parsers to verify
    # and, where provable, repair the reading order; see odos.normalization.reading_order)
    write_evidence(pdf, out_dir / DOCLING_RAW)

    return _run_structured([get(mode)] if mode else list(PROFILES.values()), out_dir, summary, progress)


def _run_structured(profiles: list[LegalProfile], out_dir: Path, summary: dict, progress: Callable[[str], None]) -> PipelineResult:
    """One run for every legal profile: the shared parsing lifecycle, the profile's reports and document.json. The
    profile supplies the structure check, the summary and the messages. With several profiles (no explicit mode) the
    document's own structure decides: exactly one profile must find its structure, else the document is refused."""
    progress("normalizing")
    raw = out_dir / DOCLING_RAW
    found, failure = [], None
    for p in profiles:
        try:
            model = parse(raw, p)
            if p.has_structure(model):
                found.append((p, model))
        except Exception as error:
            # on auto-detection a fault of the technical-standard parser must not cost a law its result
            if len(profiles) == 1 or p.mode != ProcessingMode.TECHNICAL_STANDARD:
                raise
            log.exception("the %s parser failed on this document", p.mode)
            failure = error
    if failure and not found:
        raise failure
    if len(found) != 1:
        if len(profiles) == 1:
            return PipelineResult(outcome=Outcome.UNSUPPORTED, summary=summary | profiles[0].unsupported_summary,
                                  message=profiles[0].unsupported_message)  # fmt: skip
        return PipelineResult(outcome=Outcome.UNSUPPORTED, summary=summary, message=AMBIGUOUS if found else UNRECOGNIZED)
    profile, model = found[0]
    profile.write_reports(model, raw, out_dir)
    summary |= _legal_json(model, out_dir)
    summary |= _definitions(out_dir)
    summary |= profile.summary(model, raw)
    return PipelineResult(outcome=Outcome.COMPLETED, summary=summary, message=profile.completed_message)


def _definitions(out_dir: Path) -> dict:
    """definitions.json from the document.json just written; a failure is recorded there and never fails the document."""
    from odos.definitions.artifacts import write_definitions

    return write_definitions(out_dir)


def _legal_json(model, out_dir: Path) -> dict:
    from odos.legal_json.artifacts import build_legal_json_artifacts

    rep = build_legal_json_artifacts(model, out_dir / DOCLING_RAW, out_dir)["report"]
    return {"json_valid": rep["valid"], "json_schema_valid": rep["schema_valid"],
            "json_text_identical": rep["text_preservation"]["identical_to_model"]}  # fmt: skip
