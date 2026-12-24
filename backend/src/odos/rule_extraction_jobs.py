"""Rule extraction as part of an API job (`odos.api`): request validation, the worker step and the status file.

The API's job is the processed document; a rule extraction is a step on it, not a second job system. Its state
(`RuleExtraction`) lives on the job and in a status file in the job directory (`RULE_EXTRACTION_STATUS`), so it is
restored with the job after a restart (an extraction that was running then is reported as interrupted). The database
schema is not changed. The Rule JSON is the job's `rules.json` artifact (`odos.artifact_names.RULE_JSON`).

Nothing here puts document text, model output or credentials into a status, an error message or the log: errors are
reported as a fixed message per error class plus a code. The raw model answers are kept with the run's report in the
job directory (`extraction-runs/<run>`), never in a log.
"""

from __future__ import annotations

import json
import logging
import os
import time
from uuid import uuid4
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, cast

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, PrivateAttr

from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.llm.bedrock import (
    API_KEY_ENV,
    BedrockAuthError,
    BedrockClient,
    BedrockConfig,
    BedrockConfigError,
    BedrockContextLimitError,
    BedrockError,
    BedrockQuotaError,
    BedrockRequestError,
    BedrockResponseError,
    BedrockThrottledError,
    BedrockTimeoutError,
    BedrockUnavailableError,
    load_bedrock_env,
)
from odos.llm.errors import DocumentTooLargeError, ExtractionCancelled, InvalidScopeError, NotApplicableError
from odos.llm.extraction.results import ExtractionResult, write_rules_json
from odos.llm.extraction.request_context import check_document_request, document_terms, prepare_chunk
from odos.llm.chunking.chunk_planner import Budget
from odos.llm.extraction import prompt
from odos.rule_json.schemas import VERSION as RULE_JSON_VERSION, file_version

log = logging.getLogger("odos.rule_extraction_jobs")

RULE_EXTRACTION_STATUS = "rule_extraction.json"  # internal; not one of the served result files
MAX_QUEUED_RULE_EXTRACTIONS = int(os.environ.get("ODOS_RULE_EXTRACTION_MAX_QUEUED", "3"))  # each one is a paid call
MAX_ELEMENT_IDS = 100
INTERRUPTED = "The rule extraction was interrupted by a server restart."
CANCELLED = "Finding rules was cancelled."
CANCELLED_CHARGED = "Finding rules was cancelled. A request that had already started may still be charged."
REVIEW = {"status": "draft", "humanReviewRequired": True,
          "reason": "LLM-generated drafts; no rule is a legal compliance decision until a person has reviewed it."}

# error class -> (code, message for the client); checked in order, the first match wins
ERRORS: tuple[tuple[type[Exception], str, str], ...] = (
    (BedrockConfigError, "not_configured", "Amazon Bedrock is not configured on the server."),
    (BedrockAuthError, "bedrock_auth", "Amazon Bedrock rejected the credentials or the model access."),
    (BedrockQuotaError, "bedrock_quota", "The daily token quota of Amazon Bedrock is used up. Try again later or tomorrow."),
    (BedrockThrottledError, "bedrock_throttled", "Amazon Bedrock is busy. Try again later."),
    (BedrockTimeoutError, "bedrock_timeout", "Amazon Bedrock did not answer in time."),
    (BedrockUnavailableError, "bedrock_unavailable", "Amazon Bedrock is not available."),
    (BedrockContextLimitError, "too_large", "The selected text is too large for the model. Select fewer provisions."),
    (BedrockRequestError, "bedrock_request", "Amazon Bedrock rejected the request (model or region)."),
    (BedrockResponseError, "model_response", "Amazon Bedrock returned no usable answer."),
    (DocumentTooLargeError, "too_large", "The selected text is too large for the model. Select fewer provisions."),
    (NotApplicableError, "nothing_to_extract", "This document has no provisions left to find rules in after filtering."),
    (InvalidScopeError, "invalid_scope", "The requested parts are not part of this document."),
    (BedrockError, "bedrock_error", "The Amazon Bedrock request failed."),
)
FAILED = ("internal", "The rule extraction failed.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RuleExtractionRequest(BaseModel):
    """Body of `POST /api/jobs/{id}/rule-extraction`; without `elementIds` the whole document is sent."""

    model_config = {"extra": "forbid"}
    elementIds: list[str] | None = Field(default=None, min_length=1, max_length=MAX_ELEMENT_IDS)
    maxModelCalls: Literal[1, 2, 3] = 1
    articleIds: list[str] | None = Field(default=None, max_length=MAX_ELEMENT_IDS)
    sampleChunks: Literal[1, 3] | None = None
    sampleSeed: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    sampleArticleIds: list[str] | None = Field(default=None, min_length=1, max_length=12)
    preserveReviewed: Literal[True] = True
    _context: object = PrivateAttr(default=None)

    @field_validator("maxModelCalls", "sampleChunks", mode="before")
    @classmethod
    def valid_call_limit(cls, value, info):
        allowed = (1, 3) if info.field_name == "sampleChunks" else (1, 2, 3)
        if value is not None and (type(value) is not int or value not in allowed):
            raise ValueError(f"{info.field_name} must be one of the integers {', '.join(map(str, allowed))}")
        return value


class RuleExtraction(BaseModel):
    """What the client sees of a rule extraction. Counts, coverage and review hints come from `_generation` of the
    job's `rules.json`, which holds the full detail (rejected candidates, repairs, flags on each rule)."""

    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    scope: list[str] | Literal["document"] = "document"
    maxModelCalls: Literal[1, 2, 3] | None = None  # unknown for status files from earlier versions
    stopRequested: bool = False
    sampleChunks: Literal[1, 3] | None = None
    requestedAt: str
    startedAt: str | None = None
    finishedAt: str | None = None
    runId: str = ""  # identifies this run; a late result cannot overwrite a newer one
    stage: Literal["preparing", "finding", "checking"] | None = None
    cancelRequested: bool = False
    externalRequestStarted: bool = False  # true only after a model request has actually been sent
    message: str | None = None
    errorCode: str | None = None
    errorDetail: dict = Field(default_factory=dict)  # failed only: awsCode, httpStatus, cause, retryAttempts, elapsedSeconds
    modelId: str | None = None
    promptVersion: str | None = None
    counts: dict = Field(default_factory=dict)  # proposed, accepted, rejected, repaired, flagged
    coverage: dict = Field(default_factory=dict)  # counts and the IDs of uncited sentences/elements
    modelOutput: dict = Field(default_factory=dict)  # requests, parse mode, partial
    review: dict = Field(default_factory=lambda: dict(REVIEW))
    rulesFile: str | None = None  # RULE_JSON once completed
    ruleJsonVersion: str | None = None  # None for status files of Rule JSON 2.0 extractions, which are no longer supported
    reportFile: str | None = None
    workflow: dict = Field(default_factory=dict)

    @classmethod
    def queued(cls, request: RuleExtractionRequest) -> RuleExtraction:
        scope = request.elementIds or "document"
        if request._context is not None and (request.articleIds is not None or request.sampleChunks is not None or request._context["skipped"]):
            # the subtrees the targets own (a part of a divided provision names its provision's elements)
            scope = list(dict.fromkeys(root for chunk in request._context["chunks"] for root in chunk.roots()))
        return cls(status="queued", scope=scope, maxModelCalls=request.maxModelCalls,
                   sampleChunks=request.sampleChunks, requestedAt=_now(), runId=uuid4().hex, stage="preparing",
                   ruleJsonVersion=RULE_JSON_VERSION)

    def mark_running(self) -> None:
        self.status, self.startedAt = "running", self.startedAt or _now()

    def mark_cancelled(self) -> None:
        """Terminal cancelled state. Does not touch `rules.json` or any other job's files."""
        self.status, self.stage, self.finishedAt = "cancelled", None, _now()
        self.rulesFile = None
        self.errorCode = "cancelled"
        self.message = CANCELLED_CHARGED if self.externalRequestStarted else CANCELLED


def active(extraction: RuleExtraction | None) -> bool:
    return extraction is not None and extraction.status in ("queued", "running")


# ── status file ───────────────────────────────────────────────────────────────────────────────────────────────────────


def save(directory: Path, extraction: RuleExtraction) -> None:
    """Write the status file atomically."""
    path = directory / RULE_EXTRACTION_STATUS
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(extraction.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def restore(directory: Path) -> RuleExtraction | None:
    """The stored status of a job's rule extraction; one that was queued or running is marked as interrupted."""
    path = directory / RULE_EXTRACTION_STATUS
    if not path.is_file():
        return None
    try:
        extraction = RuleExtraction.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("unreadable rule extraction status in %s", path.parent.name)
        return None
    if active(extraction):
        if extraction.cancelRequested:
            extraction.mark_cancelled()  # a restart finished the cancellation; nothing new is written
        else:
            extraction.status, extraction.finishedAt = "failed", _now()
            extraction.errorCode, extraction.message = "interrupted", INTERRUPTED
        try:
            save(directory, extraction)
        except OSError:
            log.exception("could not store the interrupted rule extraction of %s", path.parent.name)
    return extraction


# ── request validation (in the HTTP request, before anything is queued or paid for) ─────────────────────────────────


def load_legal_json(directory: Path) -> dict:
    path = directory / LEGAL_JSON
    if not path.is_file():
        raise HTTPException(404, "The Legal JSON of this job is no longer available.")
    try:
        legal = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(422, "The Legal JSON of this job cannot be read.") from None
    if not isinstance(legal, dict) or not legal.get("structure"):
        raise HTTPException(422, "The Legal JSON of this job has no structure to extract rules from.")
    from odos.llm.inputs.artifacts import write_input_artifacts
    write_input_artifacts(legal, directory)
    return legal


def bedrock_settings() -> BedrockConfig:
    """The Bedrock configuration (from the environment and the Bedrock lines of .env); 503 if it is incomplete."""
    load_bedrock_env()
    try:
        config = BedrockConfig.from_env()
    except BedrockConfigError as e:
        log.warning("Bedrock configuration rejected: %s", e)
        raise HTTPException(503, "Amazon Bedrock is not configured correctly on the server.", headers=_code("not_configured")) from None
    if not (os.environ.get(API_KEY_ENV) or "").strip():
        raise HTTPException(503, "Rule extraction is not available: Amazon Bedrock is not configured on the server.",
                            headers=_code("not_configured"))
    return config


STOP_FILE = "rule-extraction.stop"
VOCABULARY_ENV = "ODOS_RULE_JSON_VOCABULARY"  # optional: a 3.0 rule set whose entities and facts every part is given


def plan_request(legal, request, directory=None, budget=None):
    """The targets of a request: the selection (checked provisions, a sample, elements or the whole document) planned
    by `odos.llm.chunking.chunk_planner` within `budget` (default: from the configured answer limit)."""
    from odos.llm.chunking.chunk_planner import Budget, planned_input
    from odos.llm.chunking.selection import document_targets
    if request._context is not None:
        return request._context
    if budget is None:  # derived from the configured answer limit (`ODOS_BEDROCK_MAX_TOKENS`, also from .env)
        load_bedrock_env()
        try:
            budget = Budget.of()
        except BedrockConfigError as error:
            log.warning("Rule extraction planning budget rejected: %s", error)
            raise HTTPException(503, "Amazon Bedrock is not configured correctly on the server.",
                                headers=_code("not_configured")) from None
    try:
        scoped, selected = planned_input(legal, request.elementIds)
    except NotApplicableError as error:
        log.warning("rule extraction refused, nothing to extract: %s", error)
        raise HTTPException(422, "This document has no provisions left to find rules in after filtering.", headers=_code("nothing_to_extract")) from None
    except InvalidScopeError as error:
        log.warning("rule extraction refused, invalid scope: %s", error)
        raise HTTPException(422, "The requested parts are not part of this document.", headers=_code("invalid_scope")) from None
    previous, reviews, skipped, replaced = {}, {}, [], None
    if directory is not None and (directory / RULE_JSON).is_file():
        from odos import rule_reviews
        try:
            previous = json.loads((directory / RULE_JSON).read_text(encoding="utf-8"))
            if not isinstance(previous, (dict, list)) or isinstance(previous, dict) and not isinstance(previous.get("rules"), list):
                raise ValueError("Invalid rules")  # a list is a bare list of 2.0 records
        except (ValueError, OSError):
            raise HTTPException(422, "Saved rules cannot be read. They were left unchanged.") from None
        if file_version(previous) == RULE_JSON_VERSION:
            reviews = rule_reviews.review_state(directory.name, directory)
        else:
            # Rules of an earlier format (Rule JSON 2.0) are not merged: the new extraction replaces them, and a copy is
            # kept with the run (`_snapshot_replaced`). Their review decisions stay in the database, bound to the old
            # extraction; none is carried to the new rules.
            replaced, previous = previous, {}
    sample_articles, available_articles = [], []
    if request.articleIds is not None:
        if request.sampleChunks is not None or request.sampleArticleIds is not None:
            raise HTTPException(422, "Choose either explicit articles or the legacy sample scope.")
        from odos.llm.chunking.selection import selected_groups
        chunks, skipped, eligible, sample_articles, available_articles = selected_groups(
            scoped, previous, reviews, request.articleIds, budget)
    elif request.sampleChunks is not None:
        from odos.llm.chunking.selection import sample_groups
        chunks, skipped, eligible, sample_articles = sample_groups(
            scoped, previous, reviews, request.sampleChunks, request.sampleSeed, request.sampleArticleIds, budget)
    else:
        if request.sampleArticleIds is not None:
            raise HTTPException(422, "Article sample IDs require a sample scope.")
        chunks, skipped, eligible = document_targets(scoped, selected, previous, reviews, budget)
        if not chunks and not skipped:
            raise HTTPException(422, "The requested parts are not part of this document.", headers=_code("invalid_scope"))
    from odos.ontology_mapping.llm_context import load as load_mappings, stored_definitions
    definitions = stored_definitions(directory)[0] if directory is not None else None
    if definitions and definitions.get("legalJsonSource") != "original":
        definitions = None  # they come from the text a reviewer corrected; rules are extracted from the original (`legal`)
    return {"chunks": chunks, "previous": previous, "reviews": reviews, "skipped": skipped, "replaced": replaced,
            "eligible": eligible, "sampleArticles": sample_articles, "availableArticles": available_articles,
            "budget": budget, "scoped": scoped,
            # reviewer-approved ontology mappings that still apply (None without an uploaded ontology)
            "ontology": load_mappings(directory),
            # the terms the document defines (its current Definitions JSON), for the definitions each part is given
            "terms": document_terms(legal, definitions)}


def preview_request(legal: dict, request: RuleExtractionRequest, directory=None) -> dict:
    """Local prompt preparation only: no client, credentials, inference or result writes."""
    from odos.llm.chunking.scope import estimate_tokens
    load_bedrock_env()
    try:
        config = BedrockConfig.from_env()
        context = plan_request(legal, request, directory, Budget.of(config))
        chunks = context["chunks"]
        ontology = context.get("ontology")
        system = prompt.system_prompt(legal, _vocabulary(context).prompt_text(), ontology_note=bool(ontology))  # the same for every part
        details = []
        for chunk in chunks:
            planned = {"kind": chunk.kind, "estimatedOutputTokens": chunk.estimate.get("outputTokens"),
                       **({"overBudget": chunk.over_budget} if chunk.over_budget else {})}
            try:
                prepared, found = prepare_chunk(legal, chunk, config, system, ontology=ontology, terms=context["terms"])
                sent = [f["context"] for f in found if f.get("context") in ("ontology", "definition") and f["status"] in ("included", "shortened")]
                planned["ontologyMappings"], planned["definitions"] = sent.count("ontology"), sent.count("definition")
                estimate = estimate_tokens(system) + estimate_tokens(prompt.user_message(prepared.user))
                details.append({"elementId": chunk.id, "estimatedInputTokens": estimate, "ready": True, **planned})
            except DocumentTooLargeError:
                details.append({"elementId": chunk.id, "estimatedInputTokens": None, "ready": False, **planned})
    except InvalidScopeError:
        raise HTTPException(422, "The selected element IDs are not part of the reduced V2 input.") from None
    except BedrockConfigError:
        raise HTTPException(503, "Amazon Bedrock model settings are not configured correctly.") from None
    from odos.llm.extraction.incremental import outlook
    from odos.llm.extraction.runner import MAX_RECOVERY_TARGETS
    ready = sum(d["ready"] for d in details)
    before = outlook(context["previous"], context["reviews"], lambda element: any(c.owns(element) for c in chunks))
    # worst case: the bounded recovery divides cut-off parts into at most MAX_RECOVERY_TARGETS more targets per run
    recovery_calls = (MAX_RECOVERY_TARGETS if chunks else 0) * request.maxModelCalls
    replaced = context.get("replaced")
    if replaced is not None:  # saved rules of an earlier format: not merged; a copy is kept when the run writes its result
        replaced = {"ruleJsonVersion": file_version(replaced) or "unknown", "rules": _rule_count(replaced)}
    return {"promptVersion": prompt.PROMPT_VERSION, "replacedRules": replaced, "inputView": "llm_applicability_input_v2.json",
            "modelId": config.model_id, "ruleJsonVersion": RULE_JSON_VERSION,
            "scope": request.articleIds if request.articleIds is not None else request.elementIds or "document", "chunks": len(chunks),
            "sampleChunks": request.sampleChunks, "sampleSeed": request.sampleSeed,
            "sampleArticles": context.get("sampleArticles", []),
            "availableArticles": context.get("availableArticles", []),
            "articleIds": request.articleIds,
            "selectedArticleIds": [a["id"] for a in context.get("sampleArticles", [])],
            "protectedChunksSkipped": len(context["skipped"]),
            "eligibleChunks": context["eligible"], "preservedRules": len(context["previous"].get("rules", [])), "readyChunks": ready,
            "decidedRules": before["decided"], "replaceableDrafts": before["drafts"],
            "blockedChunks": len(chunks) - ready, "canStart": ready > 0,
            "maxModelCalls": request.maxModelCalls, "maximumModelCalls": ready * request.maxModelCalls,
            "estimatedInitialInputTokens": sum(d["estimatedInputTokens"] or 0 for d in details),
            "maximumOutputTokens": ready * request.maxModelCalls * config.max_tokens,
            "outputTokensPerCall": config.max_tokens, "details": details,
            "plan": {"budget": context["budget"].to_json(), "targets": len(chunks),
                     "overBudget": [d["elementId"] for d in details if d.get("overBudget")],
                     "largestEstimatedAnswer": max((d["estimatedOutputTokens"] or 0 for d in details), default=0)},
            "recovery": {"maximumTargets": MAX_RECOVERY_TARGETS if chunks else 0, "maximumModelCalls": recovery_calls,
                         "maximumOutputTokens": recovery_calls * config.max_tokens},
            "worstCaseModelCalls": ready * request.maxModelCalls + recovery_calls,
            "ontologyContext": context["ontology"].summary() if context.get("ontology") is not None else None,
            "worstCaseOutputTokens": (ready * request.maxModelCalls + recovery_calls) * config.max_tokens,
            "estimateNote": "Input is an estimate for initial requests, including repeated prompts and reference context. "
                            "Correction input and generated output are unknown. The worst case adds the bounded recovery "
                            "of parts whose answer is cut off."}


def check_request(legal: dict, request: RuleExtractionRequest) -> None:
    """Scope, size and configuration, so that a request that cannot succeed is refused before it is queued."""
    if request.elementIds and any(not isinstance(i, str) or not i or len(i) > 300 for i in request.elementIds):
        raise HTTPException(422, "Element IDs must be non-empty strings.", headers=_code("invalid_scope"))
    config = bedrock_settings()
    try:
        if request._context is None:
            check_document_request(legal, config, request.elementIds, prompt.system_prompt(legal, _vocabulary(None).prompt_text()))
        else:
            chunks = request._context["chunks"]
            ontology, terms = (cast(dict, request._context).get(k) for k in ("ontology", "terms"))
            system = prompt.system_prompt(legal, _vocabulary(request._context).prompt_text(), ontology_note=bool(ontology))
            ready = 0
            oversized = []
            for chunk in chunks:
                try:
                    prepare_chunk(legal, chunk, config, system, ontology=ontology, terms=terms)
                    ready += 1
                except DocumentTooLargeError as error:
                    oversized.append(error)
            if not ready and oversized:
                raise oversized[0]
            if not ready:
                raise HTTPException(422, "No eligible targets remain in this selection. Accepted/edited provisions are protected; choose another sample or keep the saved results.")
    except NotApplicableError as e:
        log.warning("rule extraction refused, nothing to extract: %s", e)
        raise HTTPException(422, "This document has no provisions left to find rules in after filtering.",
                            headers=_code("nothing_to_extract")) from None
    except InvalidScopeError as e:  # the technical reason (e.g. the unknown IDs) stays in the server log
        log.warning("rule extraction refused, invalid scope: %s", e)
        raise HTTPException(422, "The requested parts are not part of this document.", headers=_code("invalid_scope")) from None
    except DocumentTooLargeError as e:
        log.warning("rule extraction refused, too large: %s", e)
        raise HTTPException(413, "The selected text is too large for the model. Select fewer provisions.",
                            headers=_code("too_large")) from None


def _code(code: str) -> dict[str, str]:
    """A stable machine-readable reason for the client (the JSON `detail` stays a plain message)."""
    return {"X-ODOS-Error": code}


# ── the worker step ───────────────────────────────────────────────────────────────────────────────────────────────────


def save_rules(result: ExtractionResult, directory: Path) -> None:
    """Write `rules.json` atomically. Callers do this only for a run they have just accepted."""
    write_rules_json(result, directory / RULE_JSON)


def bedrock_client() -> BedrockClient:
    """The client of one extraction (replaced in tests)."""
    load_bedrock_env()
    return BedrockClient()


def _snapshot_replaced(directory: Path, result: ExtractionResult, context: dict) -> None:
    """Rules of an earlier format (Rule JSON 2.0) are replaced, never merged: keep a copy with the run first."""
    if context.get("replaced") is not None:
        from odos.llm.extraction.results import write_report
        write_report(context["replaced"], directory / "extraction-runs" / result.generation["runId"] / "replaced-rules.json")
        result.generation["replacedRules"] = result.report["replacedRules"] = {
            "ruleJsonVersion": file_version(context["replaced"]) or "unknown",
            "snapshot": f"extraction-runs/{result.generation['runId']}/replaced-rules.json",
            "rules": _rule_count(context["replaced"])}


def _rule_count(data: dict | list) -> int:
    rules = data.get("rules") if isinstance(data, dict) else data
    return len(rules) if isinstance(rules, list) else 0


def _vocabulary(context: dict | None):
    """The shared vocabulary of a run: that of the rule set being revised, then the optional seed file."""
    from odos.llm.extraction.vocabulary import Vocabulary
    seed = None
    if path := os.environ.get(VOCABULARY_ENV, "").strip():
        try:
            seed = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("the Rule JSON vocabulary file of %s cannot be read; extracting without it", VOCABULARY_ENV)
    return Vocabulary.from_rulesets(("previous", (context or {}).get("previous") or None), ("seed", seed))


def _extract(directory: Path, legal: dict, request: RuleExtractionRequest, context: dict, client, stopped, on_stage,
             on_request) -> ExtractionResult:
    """Extract with the shared vocabulary, then merge additively with the previous rule set of the job."""
    from odos.llm.extraction.results import write_report
    from odos.llm.extraction.runner import extract_document as extract_rule_set
    from odos.llm.extraction.incremental import merge_previous
    vocabulary = _vocabulary(context)
    ontology = context.get("ontology")
    result = extract_rule_set(legal, client=client, element_ids=request.elementIds, vocabulary=vocabulary,
                              planned_chunks=context["chunks"], should_stop=stopped, budget=context.get("budget"),
                              runs_dir=directory / "extraction-runs", max_model_calls=request.maxModelCalls,
                              accept_partial=os.environ.get("ODOS_RULE_EXTRACTION_ACCEPT_PARTIAL") == "1",
                              on_stage=on_stage, on_request=on_request, ontology=ontology, terms=context.get("terms"))
    if context["previous"]:
        snapshot = directory / "extraction-runs" / result.generation["runId"]
        write_report(context["previous"], snapshot / "previous-rules.json")
        write_report(context["reviews"], snapshot / "previous-reviews.json")
        result = merge_previous(result, context["previous"], context["reviews"], legal)
    _snapshot_replaced(directory, result, context)
    from odos.ontology_mapping.llm_context import annotate, load as load_mappings
    # what the reviewer has decided by now: a mapping may have been withdrawn while the requests ran
    record = annotate(result.header, result.rules, load_mappings(directory) if ontology is not None else None)
    if ontology is not None:
        record["requests"] = _mapping_usage(result.report or {})
    if record:  # without an ontology: empty, rules.json exactly as before
        for target in (result.generation, result.report):
            if target is not None:
                target["ontologyMapping"] = record
    return result


def _mapping_usage(report: dict) -> list[dict]:
    """Per part: which approved mappings its request carried (from the context findings of the run report)."""
    usage = []
    for entry in report.get("parts") or report.get("chunks") or []:
        findings = (entry.get("report") or {}).get("contextFindings") or entry.get("contextFindings") or []
        sent = [f for f in findings if f.get("context") == "ontology" and f.get("status") == "included"]
        if sent:
            usage.append({"targetId": entry.get("targetId"), "definitionIds": [f["definitionId"] for f in sent],
                          "objectIds": sorted({o for f in sent for o in f["objectIds"]})})
    return usage


def run(directory: Path, request: RuleExtractionRequest, extraction: RuleExtraction, *,
        client: BedrockClient | None = None, should_stop: Callable[[], bool] | None = None,
        on_stage: Callable[[str], None] | None = None, on_request: Callable[[], None] | None = None) -> ExtractionResult | None:
    """Extract and return the records to write, or None when the run failed or was cancelled.

    Does not write `rules.json`: the caller writes it only after it has checked, under its own lock, that the run was
    not cancelled. Never raises. An existing `rules.json` is therefore replaced only by a successful extraction the
    caller still accepts."""
    began = time.monotonic()
    try:
        if should_stop is not None and should_stop():
            raise ExtractionCancelled()
        legal = json.loads((directory / LEGAL_JSON).read_text(encoding="utf-8"))
        context = plan_request(legal, request, directory)
        stopped = lambda: (directory / STOP_FILE).exists() or (should_stop is not None and should_stop())
        if stopped():
            extraction.stopRequested = (directory / STOP_FILE).exists()
            extraction.mark_cancelled()
            return None
        client = client or bedrock_client()
        result = _extract(directory, legal, request, context, client, stopped, on_stage, on_request)
        selection = {"articleIds": request.articleIds, "sampleChunks": request.sampleChunks, "sampleSeed": request.sampleSeed,
                     "sampleArticles": context.get("sampleArticles", []), "selectedChunkIds": [c.id for c in context["chunks"]],
                     "protectedChunkIds": context["skipped"]}
        result.generation["selection"] = result.report["selection"] = selection
        result.generation["workflow"]["sampleChunks"] = request.sampleChunks
        result.generation["workflow"]["protectedChunksSkipped"] = context["skipped"]
        result.generation["modelOutput"]["partial"] |= bool(stopped() or request.sampleChunks is not None or request.articleIds is not None)
        result.report["partial"] = result.generation["modelOutput"]["partial"]
        if result.report["partial"] and result.report["outcome"] == "completed":
            result.report["outcome"] = result.generation["workflow"]["outcome"] = "completed_with_issues"
        extraction.stopRequested = (directory / STOP_FILE).exists()
        if should_stop is not None and should_stop():
            raise ExtractionCancelled()
    except ExtractionCancelled:
        extraction.mark_cancelled()
        return None
    except Exception as e:  # noqa: BLE001 - every failure becomes a reported status
        code, message = next(((c, m) for cls, c, m in ERRORS if isinstance(e, cls)), FAILED)
        detail = {**(e.diagnostics() if isinstance(e, BedrockError) else {}), "elapsedSeconds": round(time.monotonic() - began)}
        if code == "internal":
            log.exception("rule extraction in %s failed", directory.name)
        else:  # class, code and the AWS facts only: messages of model or document errors stay out of the log
            log.warning("rule extraction in %s failed: %s (%s) %s", directory.name, type(e).__name__, code,
                        " ".join(f"{k}={v}" for k, v in detail.items()))
        extraction.status, extraction.errorCode, extraction.message = "failed", code, message
        extraction.errorDetail = detail
        extraction.stage, extraction.finishedAt = None, _now()
        return None

    g = result.generation
    cov = g["coverage"]
    extraction.status, extraction.stage, extraction.finishedAt = "completed", None, _now()
    extraction.rulesFile = RULE_JSON
    extraction.workflow = dict(g.get("workflow", {}))
    extraction.reportFile = extraction.workflow.get("reportFile")
    extraction.modelId, extraction.promptVersion = g["modelId"], g["promptVersion"]
    extraction.counts = dict(g["counts"])
    extraction.coverage = {
        "sentences": cov["sentences"], "sentencesCited": cov["sentencesCited"],
        "elements": cov["elements"], "elementsCited": cov["elementsCited"],
        "uncitedSentenceIds": [u["id"] for u in cov["uncitedSentences"]],
        "uncitedElementIds": [u["id"] for u in cov["uncitedElements"]],
        "citedOnlyByRejected": cov["citedOnlyByRejected"],
    }
    out = g["modelOutput"]
    extraction.modelOutput = {"requests": out["requests"], "parse": out["parse"], "partial": out["partial"]}
    extraction.review = {**REVIEW, "rulesFlagged": g["counts"]["flagged"], "rulesRejected": g["counts"]["rejected"],
                         "rulesWithIssues": g["counts"].get("invalid", 0),
                         "partialModelOutput": out["partial"]}
    extraction.message = (f"{extraction.counts.get('retained', extraction.counts['accepted'])} candidate rules retained as drafts, "
                          f"{extraction.counts.get('invalid', 0)} with validation issues, "
                          f"{extraction.counts['flagged']} flagged for review"
                          + (f", {extraction.counts['rejected']} rejected as not valid Rule JSON" if extraction.counts.get("rejected") else "")
                          + ".")
    status = g.get("extractionStatus") or {}
    if lost := status.get("failed", 0) + status.get("partial", 0):
        extraction.message += (f" The model's answer for {lost} part{'s' if lost > 1 else ''} was lost in whole or in part:"
                               " the extraction is incomplete.")
    if extraction.stopRequested:
        extraction.message = "Stopped. Completed responses and previous rules were saved; this extraction is partial."
    return result
