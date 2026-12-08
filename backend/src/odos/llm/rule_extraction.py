"""Shared infrastructure of rule extraction: the errors of a request, the token estimate, the provisions a request is
about (`scope_document`, `target_input`), the prepared request of one part and how results and reports are written.

The Rule JSON 3.0 extraction itself is `odos.rule_json.extraction`; the parts and their context are planned by
`odos.llm.document_extraction`."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("odos.llm.rule_extraction")

CHARS_PER_TOKEN = 3  # deliberately low (German legal text and JSON syntax run at about 3 to 4): the check errs towards "too large"


class RuleExtractionError(Exception):
    """Base class of the errors of rule extraction (errors of Bedrock itself are `odos.llm.bedrock.BedrockError`)."""


class InvalidScopeError(RuleExtractionError):
    """An element ID given for `element_ids` is not in the document, or the Legal JSON has no structure."""


class NotApplicableError(InvalidScopeError):
    """The requested part exists, but LLM input reduction and applicability filtering left nothing to extract from it
    (for example procedural provisions or an annex). Not an error of the IDs: nothing is sent for it."""


class DocumentTooLargeError(RuleExtractionError):
    """The request would not fit the model's context window. Nothing was sent."""


class ExtractionCancelled(Exception):
    """The caller asked to stop. An in-flight model request may already have been sent; its answer is not used."""



def estimate_tokens(text: str) -> int:
    """A cautious upper estimate; the real count is `usage.inputTokens` of the response."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


# ── scope ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

# the document-level fields kept when only selected provisions are sent (front matter and table of contents are left out)
METADATA_KEYS = ("schemaVersion", "id", "title", "shortTitle", "documentType", "nativeDocumentType", "legalSystem", "language",
                 "version", "publicationDate", "adoptionDate", "subject", "identifiers", "pageCount")


def _walk(nodes: list[dict]):
    for node in nodes:
        yield node
        yield from _walk(node.get("children", []))


def _prune(node: dict, selected: set[str], inside: bool = False) -> dict | None:
    """The selected subtrees with their ancestors; ancestors keep their own fields but only the children on the path."""
    inside = inside or node["id"] in selected
    kept = [k for child in node.get("children", []) if (k := _prune(child, selected, inside))]
    if not inside and not kept:
        return None
    out = {k: v for k, v in node.items() if k != "children"}
    if kept:
        out["children"] = kept
    return out


def scope_document(legal_json: dict, element_ids: list[str]) -> dict:
    """The Legal JSON reduced to the given elements (each with its whole subtree) and their ancestors. Structure, IDs and
    page numbers of the kept nodes are unchanged; sentences and footnotes are kept where they belong to kept nodes."""
    structure = legal_json.get("structure") or []
    known = {n["id"] for n in _walk(structure)}
    unknown = [i for i in element_ids if i not in known]
    if unknown:
        raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    pruned = [p for top in structure if (p := _prune(top, set(element_ids)))]
    kept = {n["id"] for n in _walk(pruned)}
    scoped = {k: legal_json[k] for k in METADATA_KEYS if k in legal_json}
    scoped["structure"] = pruned
    scoped["sentences"] = [s for s in legal_json.get("sentences", []) if s.get("ranges") and all(r["elementId"] in kept for r in s["ranges"])]
    scoped["footnotes"] = [f for f in legal_json.get("footnotes", []) if any(a in kept for a in f.get("anchorElementIds", []))]
    return scoped


def target_input(legal_json: dict, element_ids: list[str] | None = None) -> tuple[dict, str | list[str]]:
    """What the model is given of the document (the LLM input after reduction and applicability filtering, reduced to the
    selected provisions with their ancestors) and the scope ("document" or the remaining IDs). Raises `InvalidScopeError`
    for an ID that is not in the document and `NotApplicableError` when the filtering leaves nothing."""
    if not legal_json.get("structure"):
        raise InvalidScopeError("The Legal JSON has no structure to extract rules from.")
    from odos.llm_input.artifacts import build_inputs
    if element_ids:  # strict: an ID that is not in the document is refused before anything is filtered
        known = {n["id"] for n in _walk(legal_json["structure"])}
        unknown = [i for i in element_ids if i not in known]
        if unknown:
            raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    _, effective, _ = build_inputs(legal_json)
    if not effective.get("structure"):
        raise NotApplicableError("No provisions remain after LLM input reduction and applicability filtering.")
    if element_ids:
        # known IDs that the applicability filter removed are not applicable, not unknown
        remaining = {n["id"] for n in _walk(effective["structure"])}
        element_ids = [i for i in element_ids if i in remaining]
        if not element_ids:
            raise NotApplicableError("The selected provisions were removed by applicability filtering.")
    return (scope_document(effective, element_ids), list(element_ids)) if element_ids else (effective, "document")


@dataclass
class PreparedRequest:
    system: str
    user: str
    scope: str | list[str]  # "document" or the requested element IDs
    document: dict  # what the model is given
    estimated_input_tokens: int
    max_output_tokens: int
    context_tokens: int
    target_document: dict | None = None  # Context may support citations, but is not an extraction target.

    @property
    def fits(self) -> bool:
        return self.estimated_input_tokens + self.max_output_tokens <= self.context_tokens



# ── result ────────────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class ExtractionResult:
    rules: list[dict]
    rejected: list[dict] = field(default_factory=list)  # {"index", "id", "reasons", "candidate": the record as proposed}
    generation: dict = field(default_factory=dict)
    report: dict | None = None  # workflow report, written separately from the rule set
    header: dict = field(default_factory=dict)  # the declarations the rules need: schemaVersion, document, entities, facts, scopes

    def to_json_dict(self) -> dict:
        """The content of `rules.json`: a complete Rule JSON 3.0 rule set plus `_generation`."""
        return {**self.header, "rules": self.rules, "_generation": {**self.generation, "rulesRejected": self.rejected}}

    def ruleset(self) -> dict:
        return {**self.header, "rules": self.rules}


def write_rules_json(result: ExtractionResult, path: Path) -> Path:
    """Write `rules.json` atomically (a failed write leaves an existing file untouched)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(result.to_json_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if result.report is not None:
        result.report["jobId"] = path.parent.name if re.fullmatch(r"[0-9a-f]{32}", path.parent.name) else None
        result.report["resultFile"] = path.name
        result.report["reportFile"] = "rule_extraction_report.json"
        _write_report(result.report, path.with_name("rule_extraction_report.json"))
    _archive_rules_json(path, result.generation.get("documentId", "document"), result.report)
    return path


def _write_report(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _archive_rules_json(source: Path, document_id: str, report: dict | None = None) -> Path | None:
    """Optionally keep a timestamped copy without changing the job artifact or overwriting earlier runs."""
    configured = os.environ.get("ODOS_RULE_EXTRACTION_ARCHIVE_DIR", "").strip()
    if not configured:
        return None
    document_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(document_id)).strip("-_")[:80] or "document"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S-%fZ")
    destination = Path(configured) / f"{document_name}_{stamp}.rules.json"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as archive:
            archive.write(source.read_bytes())
        if report is not None:
            report_root = Path(os.environ.get("ODOS_RULE_EXTRACTION_REPORT_DIR") or
                               destination.parent.parent / "Reports_for_results")
            report_name = destination.name.removesuffix(".rules.json") + ".report.json"
            archive_report = {**report, "resultFile": destination.name, "reportFile": report_name,
                              "resultDirectory": str(destination.parent)}
            report_root.mkdir(parents=True, exist_ok=True)
            with (report_root / report_name).open("x", encoding="utf-8") as output:
                json.dump(archive_report, output, ensure_ascii=False, indent=2)
                output.write("\n")
    except OSError as error:
        # An optional archive failure must not discard a successful, already stored model result.
        log.warning("Could not archive Rule JSON (%s).", type(error).__name__)
        return None
    return destination
