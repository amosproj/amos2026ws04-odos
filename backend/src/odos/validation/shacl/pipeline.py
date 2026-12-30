"""End-to-end 6-stage 08C validation pipeline orchestrator + artifact logger.

Connects:
  1. Stage 0 (S1): Twin Pattern Indexer (`twin_indexer.py`)
  2. Stage 1-2 (S2): Rule JSON 2.0 Triage & Hybrid RAG Scout (`triage_scout.py`)
  3. Stage 3 (S5): Cache & Reuse Judge (`shape_cache.py`)
  4. Stage 4 (S3): Bedrock LLM SHACL Generator + 4-Step Technical Gate (`shacl_generator.py`)
  5. Stage 4b (S6): Semantic verification (`shape_verification`). A shape that is not verified (`CachedShape.verified`) may run
     (`run_unreviewed_shapes`, the default) and report possible violations, but gives no verdict
  6. Stage 5 (S4): Deterministic pySHACL Executor (`shacl_executor.py`), in a process of its own (`shape_run.py`)

The rules of a run do not depend on each other, so several are checked at the same time (`workers`). Most of that time is spent waiting for the
language model. The report has them in the order of the Rule JSON. An error that nobody expected concerns its rule only.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rdflib import Graph

from odos.validation.shacl.cancellation import RunStopped, check_stopped, stop_when
from odos.validation.shacl.isolated import close_idle_workers
from odos.validation.shacl.llm_evaluator import RuleEvaluator, llm_eval_to_finding
from odos.validation.shacl.models import CachedShape, CacheLookupResult, ShapeEvidence
from odos.validation.shacl.shacl_executor import SHAPE_FAILURES
from odos.validation.shacl.shacl_generator import ShaclGenerator, UnconfiguredShaclGenerator, run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache, ShapeCacheBackend, judge_cache_reuse, structure_key
from odos.validation.shacl.shape_run import run_shape
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import build_twin_catalog
from odos.validation.shared.models import CacheStatus, RuleScoutBundle, TriagedRule, TwinIndex, ValidationFinding, ValidationReport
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


_POLL_S = 0.2  # how soon a cancelled run is noticed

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
    findings, evidence = run_shape(shape, rule, twin_graph, cache_status), shape.evidence
    found = findings[0].provenance if findings else None
    if evidence is not None and found and found.verification and "shape_contradicts_rule" in found.undecidedReasons:
        # the finding names the object; what is stored outlives this twin and names none
        cache.store_evidence(shape.shapeId, evidence.model_copy(update={
            "verified": False, "reasons": ["The shape contradicted the rule on a twin it was run on, so it is not used for verdicts."]}))
        evidence = evidence.model_copy(update={"verified": False, "reasons": found.verification.reasons})
    if evidence is not None:
        log["verification"] = {"checked": evidence.checked, "verified": evidence.verified, "tests": evidence.tests, "violations": evidence.violations,
                               "reasons": evidence.reasons, "conditions": evidence.conditions, "classes": evidence.classes, "facts": [f.model_dump() for f in evidence.facts]}
    return findings


@dataclass
class _Checked:
    """What came out for one rule."""

    findings: list[ValidationFinding] = field(default_factory=list)
    logs: list[dict[str, Any]] = field(default_factory=list)
    shape: str | None = None  # Turtle, if one was generated
    cache_hit: bool = False


@dataclass
class _RuleChecker:
    """Everything the rules of one run have in common. `check` is called from several threads."""

    twin: Graph
    twin_index: TwinIndex
    cache: ShapeCacheBackend
    generator: ShaclGenerator
    evaluator: RuleEvaluator | None
    run_unreviewed_shapes: bool
    regenerate: bool
    top_k: int
    total: int
    report_progress: Callable[[str], None]

    def __post_init__(self) -> None:
        self.fingerprint = build_twin_catalog(self.twin).fingerprint
        self.generator_version = str(getattr(self.generator, "version", ""))
        self._lock = threading.Lock()
        self._same_rule: dict[str, threading.Lock] = {}
        self._finished = 0

    def check(self, triaged: TriagedRule) -> _Checked:
        def say(what: str) -> None:
            with self._lock:
                if not self._stopping():
                    self.report_progress(f"{self._finished} of {self.total} rules checked · {triaged.ruleId}: {what}")

        try:
            check_stopped()
            with self._one_at_a_time(triaged.ruleSha256):
                done = self._check(triaged, say)
        except Exception as exc:
            logger.exception("the check of rule %s failed", triaged.ruleId)
            why = f"The check of this rule ended unexpectedly ({type(exc).__name__}), so it was not checked. Start the validation again."
            done = _Checked(findings=[build_needs_review_finding(triaged, why, cache_status="miss")],
                            logs=[{"ruleId": triaged.ruleId, "triage": triaged.category, "error": f"{type(exc).__name__}: {exc}"}])
        with self._lock:
            self._finished += 1
            logger.info("validation progress %d/%d rule=%s triage=%s", self._finished, self.total, triaged.ruleId, triaged.category)
            if not self._stopping():
                self.report_progress(f"{self._finished} of {self.total} rules checked")
        return done

    @staticmethod
    def _stopping() -> bool:
        try:
            check_stopped()
        except RunStopped:
            return True
        return False

    @contextmanager
    def _one_at_a_time(self, rule_sha256: str) -> Iterator[None]:
        """Rules with the same content use the same shape: the second waits until the first has stored it, instead of paying for another."""
        with self._lock:
            lock = self._same_rule.setdefault(rule_sha256, threading.Lock())
        while not lock.acquire(timeout=_POLL_S):
            check_stopped()
        try:
            yield
        finally:
            lock.release()

    def _check(self, triaged: TriagedRule, say: Callable[[str], None]) -> _Checked:
        done = _Checked()
        if triaged.category == "skip":
            say("skipped")
            done.findings.append(build_skipped_finding(triaged))
            done.logs.append({"ruleId": triaged.ruleId, "triage": "skip", "reason": triaged.reason})
            return done

        if triaged.category == "qualitative_review":
            say("the model reads the evidence…")
            if self.evaluator is not None:
                q_bundle = scout_patterns(triaged, self.twin_index, top_k=self.top_k)
                eval_res = self.evaluator.evaluate(q_bundle, self.twin, route="qualitative_review")
                done.findings.append(llm_eval_to_finding(q_bundle, eval_res))
                done.logs.append(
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
                done.findings.append(build_qualitative_review_finding(triaged))
                done.logs.append({"ruleId": triaged.ruleId, "triage": "qualitative_review", "reason": triaged.reason})
            return done

        bundle = scout_patterns(triaged, self.twin_index, top_k=self.top_k).model_copy(
            update={"combinedPatternHash": structure_key(self.fingerprint, triaged, self.generator_version)})
        reuse_unreviewed = self.run_unreviewed_shapes and not self.regenerate
        lookup = judge_cache_reuse(bundle, self.cache, allow_unreviewed=reuse_unreviewed)
        discarded: dict[str, str] = {}  # cached shapes of this rule that could not be used, and why
        rule_findings: list[ValidationFinding] = []
        checks: dict[str, Any] = {}  # for the log
        while lookup.status == "exact_hit" and lookup.matchedShape is not None:
            say("checking with a stored shape…")
            shape = _checked(lookup.matchedShape, bundle, self.twin, self.cache, self.generator, checks)
            rule_findings = _run_shape(shape, triaged.rawRule, self.twin, self.cache, "exact_hit", checks)
            why = _discard_failed_shape(self.cache, shape, rule_findings)
            if why is None:
                break
            logger.warning("cached shape %s of rule %s discarded: %s", shape.shapeId, triaged.ruleId, why)
            repeated = shape.shapeId in discarded  # a cache that kept the rejected shape must not keep the run here
            discarded[shape.shapeId] = why
            lookup = (CacheLookupResult(status="miss", reason="The cache still returns a rejected shape.") if repeated
                      else judge_cache_reuse(bundle, self.cache, allow_unreviewed=reuse_unreviewed))
        if discarded:
            done.logs.append({"ruleId": triaged.ruleId, "triage": "shacl_candidate", "discardedShapes": discarded})
        # said wherever no new shape takes the place of the discarded one
        cause = f"A cached SHACL shape was discarded: {list(discarded.values())[-1]} " if discarded else ""

        if lookup.status == "exact_hit" and lookup.matchedShape is not None:
            done.cache_hit = True
            done.findings.extend(rule_findings)
            done.logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "exact_hit",
                    "shapeId": lookup.matchedShape.shapeId,
                    "verdicts": [f.status for f in rule_findings],
                    **checks,
                }
            )
            return done

        refusal = None if self.regenerate else self.cache.find_refusal(triaged.ruleSha256, bundle.combinedPatternHash)
        if refusal is not None:
            say("known not to be checkable on this twin")
            done.findings.append(build_needs_review_finding(triaged, cause + refusal, cache_status="exact_hit"))
            done.logs.append({"ruleId": triaged.ruleId, "triage": "shacl_candidate", "cacheStatus": "exact_hit",
                              "checkable": False, "generated": False, "error": refusal})
            return done

        # Cache miss → Stage 4 LLM SHACL synthesis + 4-step Technical Gate.
        say("writing the shape…")
        gen = self.generator.generate(bundle, self.twin)
        if not gen.success or not gen.shaclTurtle:
            # If SHACL synthesis failed after retries (not because Twin completely lacked data),
            # degrade cleanly to Evidence-Grounded LLM Evaluator when configured.
            if self.evaluator is not None and gen.checkable and bundle.matches:
                fb_res = self.evaluator.evaluate(
                    bundle,
                    self.twin,
                    route="shacl_fallback",
                    fallback_reason=gen.error,
                )
                done.findings.append(llm_eval_to_finding(bundle, fb_res))
                done.logs.append(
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
                return done

            if not gen.checkable and gen.error and gen.refusalFinal:
                self.cache.store_refusal(triaged.ruleId, triaged.ruleSha256, bundle.combinedPatternHash, gen.error)
            done.findings.append(
                build_needs_review_finding(
                    triaged,
                    cause + (gen.error or "No usable SHACL shape available and synthesis did not succeed."),
                    cache_status="miss",
                )
            )
            done.logs.append(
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
            return done

        gate = gen.gateResult or run_technical_gate(self.twin, gen.shaclTurtle)
        if not gate.passed:
            done.findings.append(
                build_needs_review_finding(
                    triaged,
                    f"{cause}Generated SHACL failed Technical Gate: " + "; ".join(gate.errors),
                    cache_status="miss",
                )
            )
            done.logs.append(
                {
                    "ruleId": triaged.ruleId,
                    "triage": "shacl_candidate",
                    "cacheStatus": "miss",
                    "generated": False,
                    "attempts": gen.attempts,
                    "gateErrors": gate.errors,
                }
            )
            return done

        done.shape = gen.shaclTurtle
        stored = self.cache.store(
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

        if not self.run_unreviewed_shapes:
            done.findings.append(
                build_needs_review_finding(
                    triaged,
                    "Generated SHACL passed Technical Gate and is not verified yet, so it was not run.",
                    shape_id=stored.shapeId,
                    cache_status="miss",
                )
            )
            done.logs.append(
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
            return done

        say("comparing the shape with the rule…")
        stored = _checked(stored, bundle, self.twin, self.cache, self.generator, checks)
        rule_findings = _run_shape(stored, triaged.rawRule, self.twin, self.cache, "miss", checks)
        rejected = _discard_failed_shape(self.cache, stored, rule_findings) is not None
        done.findings.extend(rule_findings)
        done.logs.append(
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
        return done


def _check_all(checker: _RuleChecker, rules: list[TriagedRule], workers: int, should_cancel: Callable[[], bool] | None) -> list[_Checked]:
    """The results in the order of the rules. Raises `ValidationCancelled` as soon as the user stops the run: the threads end by themselves, and nobody waits
    for the answer to a request that is already on its way."""
    stop = threading.Event()
    pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="shacl-rule")
    try:
        with stop_when(stop.is_set):
            futures: list[Future[_Checked]] = [pool.submit(copy_context().run, checker.check, rule) for rule in rules]
        waiting: set[Future[_Checked]] = set(futures)
        while waiting:
            if should_cancel is not None and should_cancel():
                raise ValidationCancelled("Validation cancelled by user.")
            finished, waiting = wait(waiting, timeout=_POLL_S, return_when=FIRST_COMPLETED)
        return [f.result() for f in futures]
    finally:
        stop.set()
        pool.shutdown(wait=False, cancel_futures=True)
        close_idle_workers()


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
    workers: int = 1,
    output_dir: Path | None = None,
    on_progress: Callable[[str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> ValidationReport:
    """Execute the full 08C validation pipeline and optionally persist logs, shapes, and report.

    `regenerate`: write new shapes instead of using cached unverified ones. An approved shape is still used.
    `workers`: how many rules are checked at the same time. The `generator`, the `evaluator` and the `cache` are then used by several threads."""
    active_cache = cache if cache is not None else InMemoryShapeCache()
    active_generator = generator if generator is not None else UnconfiguredShaclGenerator()

    def _emit(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    resolved_twin_name = twin_name or (twin_source.name if isinstance(twin_source, Path) else "twin.ttl")
    _emit("Reading the Digital Twin…")
    twin_graph, twin_index = index_twin(twin_source, twin_name=resolved_twin_name)
    twin_graph = with_exact_numbers(twin_graph)
    raw_rules = load_rule_json(rules_source)
    triaged_list = triage_rules(raw_rules)

    checker = _RuleChecker(twin=twin_graph, twin_index=twin_index, cache=active_cache, generator=active_generator, evaluator=evaluator,
                           run_unreviewed_shapes=run_unreviewed_shapes, regenerate=regenerate, top_k=top_k, total=len(triaged_list), report_progress=_emit)
    if should_cancel is not None and should_cancel():
        raise ValidationCancelled("Validation cancelled by user.")
    checked = _check_all(checker, triaged_list, workers, should_cancel)

    report = build_validation_report(
        twin_name=resolved_twin_name,
        rule_source_name=rule_source_name,
        findings=[f for done in checked for f in done.findings],
        total_rules=len(triaged_list),
        cache_hits=sum(done.cache_hit for done in checked),
        llm_generated=sum(done.shape is not None for done in checked),
    )
    if output_dir is not None:
        shapes = {rule.ruleId: done.shape for rule, done in zip(triaged_list, checked) if done.shape is not None}
        _write_run_artifacts(output_dir, twin_index, report, [entry for done in checked for entry in done.logs], shapes)
    return report
