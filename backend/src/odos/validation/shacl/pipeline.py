"""End-to-end 6-stage 08C validation pipeline orchestrator + artifact logger.

Connects:
  1. Stage 0 (S1): Twin Pattern Indexer (`twin_indexer.py`)
  2. Stage 1-2 (S2): Rule JSON 2.0 Triage & Hybrid RAG Scout (`triage_scout.py`)
  3. Stage 3 (S5): Cache & Reuse Judge (`shape_cache.py`)
  4. Stage 4 (S3): Bedrock LLM SHACL Generator + 4-Step Technical Gate (`shacl_generator.py`)
  5. Stage 4b (S6): Semantic verification (`shape_verification`). A shape that is not verified (`CachedShape.verified`) may run
     (`run_unreviewed_shapes`, the default) and report possible violations, but gives no verdict
  6. Stage 5 (S4): Deterministic pySHACL Executor (`shacl_executor.py`)
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rdflib import Graph

from odos.validation.shacl.llm_evaluator import RuleEvaluator, llm_eval_to_finding
from odos.validation.shacl.models import CachedShape, CacheLookupResult, ShapeEvidence
from odos.validation.shacl.shacl_executor import SHAPE_FAILURES, execute_shacl_for_rule
from odos.validation.shacl.shacl_generator import ShaclGenerator, UnconfiguredShaclGenerator, run_technical_gate
from odos.validation.shacl.rule_reading import NotReadable
from odos.validation.shacl.shape_verification import expected_results
from odos.validation.shacl.shape_cache import InMemoryShapeCache, ShapeCacheBackend, judge_cache_reuse, structure_key
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import build_twin_catalog
from odos.validation.shared.models import CacheStatus, RuleScoutBundle, TwinIndex, ValidationFinding, ValidationReport
from odos.validation.shared.report import build_validation_report
from odos.validation.shared.semantic_review import (
    build_needs_review_finding,
    build_qualitative_review_finding,
    build_skipped_finding,
)
from odos.validation.shared.triage_scout import load_rule_json, scout_patterns, triage_rules
from odos.validation.shared.twin_indexer import index_twin

logger = logging.getLogger(__name__)


class ValidationCancelled(Exception):
    """Raised when a user cancels an in-progress validation run."""

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.\-]+")


def _safe_name(name: str) -> str:
    return _SAFE_FILENAME_RE.sub("_", name).strip("_") or "rule"


def _write_run_artifacts(
    output_dir: Path,
    twin_index: TwinIndex,
    report: ValidationReport,
    rule_logs: list[dict[str, Any]],
    generated_shapes: dict[str, str],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "validation_report.json").write_text(
        json.dumps(report.model_dump(by_alias=True), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (output_dir / "twin_index.json").write_text(
        json.dumps(twin_index.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (output_dir / "run_log.json").write_text(
        json.dumps(
            {
                "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "twinName": twin_index.twinName,
                "tripleCount": twin_index.tripleCount,
                "patternCardCount": len(twin_index.patternCards),
                "summary": report.summary.model_dump(by_alias=True),
                "rules": rule_logs,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    if generated_shapes:
        shapes_dir = output_dir / "generated_shapes"
        shapes_dir.mkdir(parents=True, exist_ok=True)
        for rule_id, ttl in generated_shapes.items():
            (shapes_dir / f"{_safe_name(rule_id)}.ttl").write_text(ttl + "\n", encoding="utf-8")


def _discard_failed_shape(cache: ShapeCacheBackend, shape: CachedShape, findings: list[ValidationFinding]) -> str | None:
    """Rejects a shape that could not be used, so that no later run reuses it. Returns why, or None if it is usable.
    It stays in the cache as rejected, with whoever approved it."""
    failed = next((f for f in findings if f.provenance and SHAPE_FAILURES & set(f.provenance.undecidedReasons)), None)
    if failed is None:
        return None
    note = f"Discarded automatically: {failed.explanation}" + (f"\nBefore: {shape.notes}" if shape.notes else "")
    cache.set_review_status(shape.shapeId, "rejected", reviewer=shape.reviewer, notes=note[:2000])
    return failed.explanation


def _checked(shape: CachedShape, bundle: RuleScoutBundle, twin_graph: Graph, cache: ShapeCacheBackend, generator: ShaclGenerator,
             log: dict[str, Any]) -> CachedShape:
    """The shape with the result of its automatic check. The check is done once per shape, and again only if it was not possible before."""
    verify = getattr(generator, "verify", None)
    if shape.approved or verify is None or (shape.evidence is not None and shape.evidence.checked):
        return shape
    evidence, input_tokens, output_tokens = verify(bundle, twin_graph, shape.shaclTurtle, shape.evidence or ShapeEvidence())
    log |= {"verificationInputTokens": input_tokens, "verificationOutputTokens": output_tokens}
    if evidence.checked:
        cache.store_evidence(shape.shapeId, evidence)
    return shape.model_copy(update={"evidence": evidence})


def _run_shape(shape: CachedShape, rule: dict[str, Any], twin_graph: Graph, cache: ShapeCacheBackend, cache_status: CacheStatus,
               log: dict[str, Any]) -> list[ValidationFinding]:
    """Runs a shape. Every result of an automatically verified one is compared with the rule. A shape that contradicts the rule on
    this twin was verified wrongly and is not trusted by later runs either."""
    verified, expected, evidence = shape.verified, None, shape.evidence
    summary = evidence.summary() if evidence and not shape.approved else None
    if verified and not shape.approved and evidence is not None:
        try:
            expected = expected_results(rule, evidence.reading or {}, evidence.prefixes, evidence.classes, twin_graph)
        except NotReadable as exc:
            verified, summary = False, summary and summary.model_copy(update={"verified": False, "reasons": [f"The logic of the rule could not be evaluated on this twin: {exc}."]})
    findings = execute_shacl_for_rule(twin_graph, shape.shaclTurtle, rule, shape_id=shape.shapeId, cache_status=cache_status, shape_verified=verified,
                                      expected=expected, verification=summary, settled_conditions=evidence.conditions if evidence else None)
    found = findings[0].provenance if findings else None
    if evidence is not None and found and found.verification and "shape_contradicts_rule" in found.undecidedReasons:
        evidence = evidence.model_copy(update={"verified": False, "reasons": found.verification.reasons})
        cache.store_evidence(shape.shapeId, evidence)
    if evidence is not None:
        log["verification"] = {"checked": evidence.checked, "verified": evidence.verified, "tests": evidence.tests, "violations": evidence.violations,
                               "reasons": evidence.reasons, "conditions": evidence.conditions, "classes": evidence.classes, "facts": [f.model_dump() for f in evidence.facts]}
    return findings


def run_validation_pipeline(
    twin_source: Graph | Path | str | bytes,
    rules_source: Path | str | dict[str, Any] | list[dict[str, Any]],
    *,
    twin_name: str | None = None,
    rule_source_name: str = "rules.json",
    cache: ShapeCacheBackend | None = None,
    generator: ShaclGenerator | None = None,
    evaluator: RuleEvaluator | None = None,
    run_unreviewed_shapes: bool = True,
    regenerate: bool = False,
    top_k: int = 3,
    output_dir: Path | None = None,
    on_progress: Callable[[str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> ValidationReport:
    """Execute the full 08C validation pipeline and optionally persist logs, shapes, and report.

    `regenerate`: write new shapes instead of using cached unverified ones. An approved shape is still used."""
    active_cache = cache if cache is not None else InMemoryShapeCache()
    active_generator = generator if generator is not None else UnconfiguredShaclGenerator()

    def _emit(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    resolved_twin_name = twin_name or (twin_source.name if isinstance(twin_source, Path) else "twin.ttl")
    _emit("Indexing Digital Twin graph…")
    twin_graph, twin_index = index_twin(twin_source, twin_name=resolved_twin_name)
    twin_graph = with_exact_numbers(twin_graph)
    twin_fingerprint = build_twin_catalog(twin_graph).fingerprint
    generator_version = str(getattr(active_generator, "version", ""))
    raw_rules = load_rule_json(rules_source)
    triaged_list = triage_rules(raw_rules)

    findings: list[ValidationFinding] = []
    rule_logs: list[dict[str, Any]] = []
    generated_shapes: dict[str, str] = {}
    cache_hits = 0
    llm_generated = 0

    total_rules = len(triaged_list)
    for rule_idx, triaged in enumerate(triaged_list, start=1):
        if should_cancel is not None and should_cancel():
            raise ValidationCancelled("Validation cancelled by user.")
        logger.info(
            "validation progress %d/%d rule=%s triage=%s",
            rule_idx,
            total_rules,
            triaged.ruleId,
            triaged.category,
        )
        if triaged.category == "skip":
            _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): skipped")
            findings.append(build_skipped_finding(triaged))
            rule_logs.append({"ruleId": triaged.ruleId, "triage": "skip", "reason": triaged.reason})
            continue

        if triaged.category == "qualitative_review":
            _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): LLM qualitative review…")
            if evaluator is not None:
                q_bundle = scout_patterns(triaged, twin_index, top_k=top_k)
                eval_res = evaluator.evaluate(q_bundle, twin_graph, route="qualitative_review")
                findings.append(llm_eval_to_finding(q_bundle, eval_res))
                rule_logs.append(
                    {
                        "ruleId": triaged.ruleId,
                        "triage": "qualitative_review",
                        "route": "llm_evaluator",
                        "verdict": eval_res.verdict,
                        "confidence": eval_res.confidence,
                        "inputTokens": eval_res.inputTokens,
                        "outputTokens": eval_res.outputTokens,
                        "explanation": eval_res.explanation,
                    }
                )
            else:
                findings.append(build_qualitative_review_finding(triaged))
                rule_logs.append({"ruleId": triaged.ruleId, "triage": "qualitative_review", "reason": triaged.reason})
            continue

        bundle = scout_patterns(triaged, twin_index, top_k=top_k).model_copy(
            update={"combinedPatternHash": structure_key(twin_fingerprint, triaged, generator_version)})
        reuse_unreviewed = run_unreviewed_shapes and not regenerate
        lookup = judge_cache_reuse(bundle, active_cache, allow_unreviewed=reuse_unreviewed)
        discarded: dict[str, str] = {}  # cached shapes of this rule that could not be used, and why
        rule_findings: list[ValidationFinding] = []
        checks: dict[str, Any] = {}  # for the log
        while lookup.status == "exact_hit" and lookup.matchedShape is not None:
            _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): cache hit → pySHACL")
            shape = _checked(lookup.matchedShape, bundle, twin_graph, active_cache, active_generator, checks)
            rule_findings = _run_shape(shape, triaged.rawRule, twin_graph, active_cache, "exact_hit", checks)
            why = _discard_failed_shape(active_cache, shape, rule_findings)
            if why is None:
                break
            logger.warning("cached shape %s of rule %s discarded: %s", shape.shapeId, triaged.ruleId, why)
            repeated = shape.shapeId in discarded  # a cache that kept the rejected shape must not keep the run here
            discarded[shape.shapeId] = why
            lookup = (CacheLookupResult(status="miss", reason="The cache still returns a rejected shape.") if repeated
                      else judge_cache_reuse(bundle, active_cache, allow_unreviewed=reuse_unreviewed))
        if discarded:
            rule_logs.append({"ruleId": triaged.ruleId, "triage": "shacl_candidate", "discardedShapes": discarded})
        # said wherever no new shape takes the place of the discarded one
        cause = f"A cached SHACL shape was discarded: {list(discarded.values())[-1]} " if discarded else ""

        if lookup.status == "exact_hit" and lookup.matchedShape is not None:
            cache_hits += 1
            findings.extend(rule_findings)
            rule_logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "exact_hit",
                    "shapeId": lookup.matchedShape.shapeId,
                    "verdicts": [f.status for f in rule_findings],
                    **checks,
                }
            )
            continue

        refusal = None if regenerate else active_cache.find_refusal(triaged.ruleSha256, bundle.combinedPatternHash)
        if refusal is not None:
            _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): known not to be checkable on this twin")
            findings.append(build_needs_review_finding(triaged, cause + refusal, cache_status="exact_hit"))
            rule_logs.append({"ruleId": triaged.ruleId, "triage": "shacl_candidate", "cacheStatus": "exact_hit",
                              "checkable": False, "generated": False, "error": refusal})
            continue

        # Cache miss → Stage 4 LLM SHACL synthesis + 4-step Technical Gate.
        _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): generating SHACL + 4-Gate check…")
        gen = active_generator.generate(bundle, twin_graph)
        if not gen.success or not gen.shaclTurtle:
            # If SHACL synthesis failed after retries (not because Twin completely lacked data),
            # degrade cleanly to Evidence-Grounded LLM Evaluator when configured.
            if evaluator is not None and gen.checkable and bundle.matches:
                fb_res = evaluator.evaluate(
                    bundle,
                    twin_graph,
                    route="shacl_fallback",
                    fallback_reason=gen.error,
                )
                findings.append(llm_eval_to_finding(bundle, fb_res))
                rule_logs.append(
                    {
                        "ruleId": triaged.ruleId,
                        "triage": "shacl_candidate",
                        "cacheStatus": "miss",
                        "route": "shacl_fallback",
                        "shaclError": gen.error,
                        "verdict": fb_res.verdict,
                        "confidence": fb_res.confidence,
                        "inputTokens": gen.inputTokens + fb_res.inputTokens,
                        "outputTokens": gen.outputTokens + fb_res.outputTokens,
                        "explanation": fb_res.explanation,
                    }
                )
                continue

            if not gen.checkable and gen.error and gen.refusalFinal:
                active_cache.store_refusal(triaged.ruleId, triaged.ruleSha256, bundle.combinedPatternHash, gen.error)
            findings.append(
                build_needs_review_finding(
                    triaged,
                    cause + (gen.error or "No usable SHACL shape available and synthesis did not succeed."),
                    cache_status="miss",
                )
            )
            rule_logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "miss",
                    "checkable": gen.checkable,
                    "generated": False,
                    "attempts": gen.attempts,
                    "inputTokens": gen.inputTokens,
                    "outputTokens": gen.outputTokens,
                    "error": gen.error,
                    "attemptLogs": gen.attemptLogs,
                }
            )
            continue

        gate = gen.gateResult or run_technical_gate(twin_graph, gen.shaclTurtle)
        if not gate.passed:
            findings.append(
                build_needs_review_finding(
                    triaged,
                    f"{cause}Generated SHACL failed Technical Gate: " + "; ".join(gate.errors),
                    cache_status="miss",
                )
            )
            rule_logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "miss",
                    "generated": False,
                    "attempts": gen.attempts,
                    "gateErrors": gate.errors,
                }
            )
            continue

        llm_generated += 1
        generated_shapes[triaged.ruleId] = gen.shaclTurtle
        stored = active_cache.store(
            CachedShape(
                shapeId="",
                ruleId=triaged.ruleId,
                ruleSha256=triaged.ruleSha256,
                requiredPaths=gen.requiredPaths or bundle.candidatePaths,
                patternHash=bundle.combinedPatternHash,
                shaclTurtle=gen.shaclTurtle,
                reviewStatus="pending_review",
                evidence=ShapeEvidence(examples=gen.examples, objections=gen.objections, disputed=gen.disputed),
            )
        )

        if not run_unreviewed_shapes:
            findings.append(
                build_needs_review_finding(
                    triaged,
                    "Generated SHACL passed Technical Gate and is not verified yet, so it was not run.",
                    shape_id=stored.shapeId,
                    cache_status="miss",
                )
            )
            rule_logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "miss",
                    "generated": True,
                    "cachedAs": "pending_review",
                    "shapeId": stored.shapeId,
                    "attempts": gen.attempts,
                    "inputTokens": gen.inputTokens,
                    "outputTokens": gen.outputTokens,
                }
            )
            continue

        _emit(f"Rule {rule_idx}/{total_rules} ({triaged.ruleId}): comparing the shape with the rule…")
        stored = _checked(stored, bundle, twin_graph, active_cache, active_generator, checks)
        rule_findings = _run_shape(stored, triaged.rawRule, twin_graph, active_cache, "miss", checks)
        rejected = _discard_failed_shape(active_cache, stored, rule_findings) is not None
        findings.extend(rule_findings)
        rule_logs.append(
            {
                "ruleId": triaged.ruleId,
                "triage": "shacl_candidate",
                "cacheStatus": "miss",
                "generated": True,
                "cachedAs": "rejected" if rejected else stored.reviewStatus,
                "shapeId": stored.shapeId,
                "attempts": gen.attempts,
                "inputTokens": gen.inputTokens,
                "outputTokens": gen.outputTokens,
                "reasoning": gen.reasoning,
                "unitCheck": gen.unitCheck,
                "targetCount": gate.targetCount,
                "verdicts": [f.status for f in rule_findings],
                **checks,
            }
        )

    report = build_validation_report(
        twin_name=resolved_twin_name,
        rule_source_name=rule_source_name,
        findings=findings,
        total_rules=len(triaged_list),
        cache_hits=cache_hits,
        llm_generated=llm_generated,
    )
    if output_dir is not None:
        _write_run_artifacts(output_dir, twin_index, report, rule_logs, generated_shapes)
    return report
