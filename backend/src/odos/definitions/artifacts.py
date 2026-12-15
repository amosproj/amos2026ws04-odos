"""`definitions.json`: the Definitions JSON of a processed document, kept in its directory next to document.json.

Lifecycle:
1. Processing writes document.json (`odos.pipeline._run_structured`). Right after it, `write_definitions` extracts
   the definitions from it in the same worker: no Docling, no LLM, no network. A failure is recorded in
   definitions_status.json and logged; the document is still completed.
2. Definitions belong to the *effective* Legal JSON: document.json with the text edits of its structure review
   (`legal_structure_reviews.working_document`). `legalJsonSha256` and `extractor.version` say which text and which
   rules produced them.
3. `current_definitions` compares both (and the schema, `$schema`) with the current effective Legal JSON and the installed
   extractor, and extracts again when any differs: a reviewed text edit, another extractor or schema version (only the
   current one is supported; there is no migration), a document processed before definitions existed.
   Definitions of another text are never returned, and a failed extraction leaves no definitions.json behind.
4. A stored file is served only when it is also exactly what the model produces, valid against the published JSON
   Schema, and the file whose digest definitions_status.json recorded when it was written: a damaged but parseable file
   (a field removed, definitions emptied) is never served as current; it is extracted again and replaced atomically.

Writes are atomic (temporary file + rename). In the web API they run under its job lock.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from odos import legal_structure_reviews as lsr
from odos.artifact_names import DEFINITIONS_JSON, DEFINITIONS_STATUS
from odos.definitions.extractor import extract_definitions
from odos.definitions.model import EXTRACTOR_VERSION, SCHEMA_ID, DefinitionsDocument, Source, published_schema
from odos.llm.inputs.artifacts import _write

log = logging.getLogger("odos.definitions")

SOURCE_ERRORS = {404: "legal_json_missing", 409: "structure_review_outdated", 422: "legal_json_unreadable"}
EXTRACTION_FAILED = "The definitions could not be extracted from this document's Legal JSON."


class DefinitionsError(Exception):
    """Definitions cannot be given: `status_code` for the API, `code` for clients, `message` for people."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message


def effective_legal_json(directory: Path) -> tuple[dict, Source, str]:
    """(Legal JSON, "original" or "reviewed", its canonical digest): document.json with its reviewed text edits."""
    try:
        original = lsr.original_document(directory)
        working = lsr.working_document(directory, original)
    except HTTPException as error:
        raise DefinitionsError(error.status_code, SOURCE_ERRORS.get(error.status_code, "legal_json_unavailable"), str(error.detail)) from None
    sha = lsr.digest(working)
    return working, ("original" if sha == lsr.digest(original) else "reviewed"), sha


def current_definitions(directory: Path, force: bool = False) -> dict:
    """The Definitions JSON of the current effective Legal JSON: the stored one while it is current, else extracted
    now (`force`: always extracted now). Raises DefinitionsError."""
    directory = Path(directory)
    legal, source, sha = effective_legal_json(directory)
    stored = None if force else _read(directory / DEFINITIONS_JSON)
    if _servable(stored, sha, source, _read(directory / DEFINITIONS_STATUS)):
        return stored  # type: ignore[return-value]
    try:
        data = extract_definitions(legal, source=source, legal_json_sha256=sha).dump()
        _write(directory / DEFINITIONS_JSON, data)
    except Exception as error:
        log.exception("definition extraction failed in %s", directory.name)
        (directory / DEFINITIONS_JSON).unlink(missing_ok=True)  # never leave definitions of another text behind
        _record(directory, "failed", sha, source, error={"code": "extraction_failed", "message": EXTRACTION_FAILED})
        raise DefinitionsError(500, "extraction_failed", EXTRACTION_FAILED) from error
    _record(directory, "current", sha, source, count=len(data["definitions"]), digest=lsr.digest(data))
    return data


def definitions_status(directory: Path) -> dict:
    """Whether definitions.json is current for the effective Legal JSON, without extracting. Raises DefinitionsError
    when there is no effective Legal JSON."""
    directory = Path(directory)
    _, source, sha = effective_legal_json(directory)
    record = _read(directory / DEFINITIONS_STATUS) or {}
    same = _matches(record.get("legalJsonSha256"), record.get("extractorVersion"), sha) and record.get("legalJsonSource") == source
    exists = (directory / DEFINITIONS_JSON).is_file()
    if same and record.get("state") == "failed":
        state = "failed"
    elif same and record.get("state") == "current" and exists and _servable(_read(directory / DEFINITIONS_JSON), sha, source, record):
        state = "current"
    else:
        state = "stale" if exists or record else "missing"
    current = state == "current"
    return {"state": state, "file": DEFINITIONS_JSON, "schema": SCHEMA_ID, "extractorVersion": EXTRACTOR_VERSION,
            "legalJsonSha256": sha, "legalJsonSource": source,
            "count": record.get("count") if current else None, "generatedAt": record.get("at") if current else None,
            "error": record.get("error") if state == "failed" else None}


def write_definitions(directory: Path) -> dict:
    """After processing: extract the definitions of the new document.json. Never raises; returns summary entries."""
    directory = Path(directory)
    try:
        data = current_definitions(directory)
        return {"definitions_status": "current", "definitions_count": len(data["definitions"])}
    except DefinitionsError as error:
        if error.code != "extraction_failed":  # extraction did not start: still no definitions of an older text
            (directory / DEFINITIONS_JSON).unlink(missing_ok=True)
            _record(directory, "failed", None, None, error={"code": error.code, "message": error.message})
        return {"definitions_status": "failed", "definitions_error": error.code}
    except Exception:  # e.g. the status record could not be written: the document itself is unaffected
        log.exception("definitions of %s could not be written", directory.name)
        (directory / DEFINITIONS_JSON).unlink(missing_ok=True)
        return {"definitions_status": "failed", "definitions_error": "extraction_failed"}


def _matches(sha: object, version: object, current_sha: str) -> bool:
    return sha == current_sha and version == EXTRACTOR_VERSION


def _servable(stored: dict | None, sha: str, source: str, record: dict | None) -> bool:
    """Current for this text, extractor and schema; exactly the model's output, valid against the published JSON Schema
    and the file recorded when it was written."""
    if not stored or not _matches(stored.get("legalJsonSha256"), (stored.get("extractor") or {}).get("version"), sha) \
            or stored.get("legalJsonSource") != source or stored.get("$schema") != SCHEMA_ID:
        return False
    if not record or record.get("definitionsSha256") != lsr.digest(stored):
        return False
    try:
        if DefinitionsDocument.model_validate(stored).dump() != stored:
            return False
    except ValidationError:
        return False
    return _validator().is_valid(stored)


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(published_schema())


def _record(directory: Path, state: str, sha: str | None, source: str | None, count: int | None = None, error: dict | None = None,
            digest: str | None = None) -> None:
    _write(directory / DEFINITIONS_STATUS, {"state": state, "legalJsonSha256": sha, "legalJsonSource": source,
                                            "extractorVersion": EXTRACTOR_VERSION, "count": count, "error": error,
                                            "definitionsSha256": digest, "at": datetime.now(timezone.utc).isoformat()})


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None
