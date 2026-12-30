"""Offline unit & integration tests for the ODOS 08C Validation Layer (`odos.validation`)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from rdflib import Graph

from odos.validation import (
    BedrockRuleEvaluator,
    BedrockShaclGenerator,
    CachedShape,
    GeneratedShapeResult,
    InMemoryShapeCache,
    RuleScoutBundle,
    execute_shacl_for_rule,
    index_twin,
    judge_cache_reuse,
    run_technical_gate,
    run_validation_pipeline,
    scout_patterns,
    triage_rules,
)
from validation_fixtures import (
    FLAT_WINDOW_FAIL_TTL,
    FLAT_WINDOW_PASS_TTL,
    FLAT_WINDOW_PASS_WITH_SOLAR_TTL,
    SAMPLE_WINDOW_RULE,
)

WINDOW_SHACL_TTL = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:EscapeWindowWidthShape a sh:NodeShape ;
    sh:targetClass ex:EscapeWindow ;
    sh:property [
        sh:path ex:clearWidthM ;
        sh:minInclusive "0.90"^^xsd:decimal ;
        sh:message "Escape window clear width must be at least 0.90 m (MBO § 37 Abs. 5)." ;
    ] .
"""

VACUOUS_SHACL_TTL = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:WrongClassShape a sh:NodeShape ;
    sh:targetClass ex:NonExistentWindowClass ;
    sh:property [
        sh:path ex:clearWidthM ;
        sh:minInclusive "0.90"^^xsd:decimal ;
    ] .
"""

class _StubShaclGenerator:
    def __init__(self, shacl_ttl: str) -> None:
        self.shacl_ttl = shacl_ttl
        self.calls = 0

    def generate(self, bundle: RuleScoutBundle, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
        self.calls += 1
        gate = run_technical_gate(data_graph, self.shacl_ttl)
        return GeneratedShapeResult(
            success=gate.passed,
            shaclTurtle=self.shacl_ttl,
            requiredPaths=bundle.candidatePaths,
            attempts=1,
            gateResult=gate,
        )


def test_s4_pyshacl_fail_pass_and_anti_vacuous_pass() -> None:
    g_fail, _ = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="fail.ttl")
    fail_findings = execute_shacl_for_rule(g_fail, WINDOW_SHACL_TTL, SAMPLE_WINDOW_RULE, cache_status="miss", shape_verified=True)
    assert len(fail_findings) == 1
    assert fail_findings[0].status == "fail"
    assert fail_findings[0].observed == "0.89"
    assert fail_findings[0].provenance is not None
    assert fail_findings[0].provenance.pdfPages == [31]
    assert fail_findings[0].provenance.focusNodeIri == "http://example.org/twin#w1"

    g_pass, _ = index_twin(FLAT_WINDOW_PASS_WITH_SOLAR_TTL, twin_name="pass.ttl")
    pass_findings = execute_shacl_for_rule(g_pass, WINDOW_SHACL_TTL, SAMPLE_WINDOW_RULE, cache_status="exact_hit", shape_verified=True)
    assert len(pass_findings) == 1
    assert pass_findings[0].status == "pass"
    assert pass_findings[0].provenance is not None
    assert pass_findings[0].provenance.targetCount == 1

    # Anti-vacuous-pass guard: 0 targets MUST produce needs_data, never pass!
    vacuous_findings = execute_shacl_for_rule(g_pass, VACUOUS_SHACL_TTL, SAMPLE_WINDOW_RULE)
    assert vacuous_findings[0].status == "needs_data"
    assert run_technical_gate(g_pass, VACUOUS_SHACL_TTL).passed is False


def test_end_to_end_pipeline_semantic_review_and_subgraph_cache_hit() -> None:
    cache = InMemoryShapeCache()
    gen = _StubShaclGenerator(WINDOW_SHACL_TTL)

    # Run 1: Cache miss → generated shape passes Technical Gate → queued as pending_review (needs_data).
    rep1 = run_validation_pipeline(
        FLAT_WINDOW_FAIL_TTL,
        [SAMPLE_WINDOW_RULE],
        twin_name="building_v1.ttl",
        cache=cache,
        generator=gen,
        run_unreviewed_shapes=False,
    )
    assert gen.calls == 1
    assert rep1.summary.llmGenerated == 1
    assert rep1.summary.cacheHits == 0
    assert rep1.findings[0].status == "needs_data"
    shape_id = rep1.findings[0].provenance.shapeId
    assert shape_id is not None

    # Human approves the shape in Semantic Review.
    cache.set_review_status(shape_id, "approved", reviewer="Linfeng.Li")

    # Run 2: revised building v2 (width fixed 0.89 -> 0.95): the same structure, so the approved shape is used again.
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_TTL,
        [SAMPLE_WINDOW_RULE],
        twin_name="building_v2.ttl",
        cache=cache,
        generator=gen,
    )
    assert gen.calls == 1  # Zero additional LLM calls!
    assert rep2.summary.cacheHits == 1
    assert rep2.summary.passed == 1
    assert rep2.findings[0].status == "pass"
    assert rep2.findings[0].provenance is not None
    assert rep2.findings[0].provenance.cacheStatus == "exact_hit"


def test_a_new_class_in_the_twin_needs_a_new_shape() -> None:
    """The old shape was written without knowing the class. Whether the rule covers it is a question for the model."""
    cache, gen = InMemoryShapeCache(), _StubShaclGenerator(WINDOW_SHACL_TTL)
    for twin, calls in ((FLAT_WINDOW_PASS_TTL, 1), (FLAT_WINDOW_FAIL_TTL, 1), (FLAT_WINDOW_PASS_WITH_SOLAR_TTL, 2), (FLAT_WINDOW_PASS_TTL, 2)):
        run_validation_pipeline(twin, [SAMPLE_WINDOW_RULE], cache=cache, generator=gen)
        assert gen.calls == calls


def test_an_old_shape_of_the_rule_does_not_keep_a_new_one_from_being_written() -> None:
    cache = InMemoryShapeCache()
    triaged = triage_rules([SAMPLE_WINDOW_RULE])[0]
    _, idx = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="flat.ttl")
    bundle = scout_patterns(triaged, idx)
    cache.store(CachedShape(shapeId="old", ruleId=triaged.ruleId, ruleSha256=triaged.ruleSha256, requiredPaths=bundle.candidatePaths,
                            patternHash="another structure", shaclTurtle=WINDOW_SHACL_TTL, reviewStatus="approved", reviewer="A. Person"))
    assert judge_cache_reuse(bundle, cache).status == "miss"
    gen = _StubShaclGenerator(WINDOW_SHACL_TTL)
    report = run_validation_pipeline(FLAT_WINDOW_FAIL_TTL, [SAMPLE_WINDOW_RULE], cache=cache, generator=gen)
    assert gen.calls == 1 and report.findings[0].observed == "0.89"


@dataclass
class _FakeResponse:
    text: str
    input_tokens: int = 1200
    output_tokens: int = 350


class _SequenceConverseClient:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def converse(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        history: list[tuple[str, str]] | None = None,
        cache_until: int | None = None,
        cache_history: bool = False,
    ) -> _FakeResponse:
        self.calls.append({"user": user, "history_len": len(history or [])})
        return _FakeResponse(text=self._responses.pop(0))


def test_bedrock_shacl_generator_self_repairs_and_caches_artifacts(tmp_path: Path) -> None:
    bad_json = json.dumps(
        {
            "checkable": True,
            "reasoning": "First attempt used wrong target class.",
            "requiredPaths": [],
            "unitCheck": "meters",
            "shaclTurtle": VACUOUS_SHACL_TTL,
        }
    )
    good_json = json.dumps(
        {
            "checkable": True,
            "reasoning": "Fixed targetClass to ex:EscapeWindow.",
            "requiredPaths": ["http://example.org/twin#EscapeWindow|ex:clearWidthM"],
            "unitCheck": "xsd:decimal meters matches 0.90 m",
            "shaclTurtle": WINDOW_SHACL_TTL,
        }
    )
    fake_client = _SequenceConverseClient([bad_json, good_json])
    gen = BedrockShaclGenerator(fake_client, use_examples=False)
    cache = InMemoryShapeCache()
    out_dir = tmp_path / "run_01"

    # Run 1 (default run_unreviewed_shapes=True): self-repairs on attempt 2, caches as pending review, executes immediately!
    rep1 = run_validation_pipeline(
        FLAT_WINDOW_FAIL_TTL,
        [SAMPLE_WINDOW_RULE],
        twin_name="building_v1.ttl",
        cache=cache,
        generator=gen,
        output_dir=out_dir,
    )
    assert len(fake_client.calls) == 2
    assert fake_client.calls[1]["history_len"] == 2
    assert rep1.summary.llmGenerated == 1
    assert (rep1.summary.failed, rep1.summary.unverifiedViolations) == (0, 1)  # reported, but the shape is not verified
    assert rep1.findings[0].status == "needs_data" and rep1.findings[0].observed == "0.89"
    assert (out_dir / "validation_report.json").is_file()
    assert (out_dir / "run_log.json").is_file()
    assert (out_dir / "twin_index.json").is_file()
    assert (out_dir / "generated_shapes" / "mbo-par-37-abs-5.ttl").is_file()

    # Run 2 on fixed building v2: hits the cache directly with 0 LLM calls, but the shape is not verified: no pass.
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_TTL,
        [SAMPLE_WINDOW_RULE],
        twin_name="building_v2.ttl",
        cache=cache,
        generator=gen,
    )
    assert len(fake_client.calls) == 2  # Zero extra LLM calls!
    assert rep2.summary.cacheHits == 1
    assert (rep2.summary.passed, rep2.summary.needsData) == (0, 1)
    assert rep2.findings[0].provenance is not None and rep2.findings[0].provenance.undecidedReasons == ["unverified_shape"]


def test_bedrock_shacl_generator_respects_not_checkable_without_caching() -> None:
    fake_client = _SequenceConverseClient(
        [
            json.dumps(
                {
                    "checkable": False,
                    "reasoning": "Twin contains no fire-resistance rating property.",
                    "requiredPaths": [],
                    "unitCheck": "n/a",
                    "shaclTurtle": "",
                }
            )
        ]
    )
    gen = BedrockShaclGenerator(fake_client, use_examples=False)
    cache = InMemoryShapeCache()

    rep = run_validation_pipeline(
        FLAT_WINDOW_FAIL_TTL,
        [SAMPLE_WINDOW_RULE],
        cache=cache,
        generator=gen,
    )
    assert rep.summary.llmGenerated == 0
    assert rep.summary.needsData == 1
    assert rep.findings[0].status == "needs_data"
    assert "fire-resistance" in rep.findings[0].explanation


def test_per_rule_cache_reuses_rule_a_while_generating_rule_b_independently() -> None:
    cache = InMemoryShapeCache()
    rule_b = {
        **SAMPLE_WINDOW_RULE,
        "id": "mbo-par-37-abs-5-max-width",
        "classification": {
            "type": "obligation",
            "normativeCategory": "substantive",
            "summary": "Fensterbreite darf 2,50 m nicht überschreiten.",
        },
        "requirements": [{"kind": "numeric", "fact": "clear_width", "operator": "<=", "value": 2.50, "unit": "m"}],
    }
    shape_b = WINDOW_SHACL_TTL.replace("sh:minInclusive \"0.90\"", "sh:maxInclusive \"2.50\"")
    fake_client = _SequenceConverseClient(
        [
            json.dumps(
                {
                    "checkable": True,
                    "reasoning": "Rule A window min width",
                    "requiredPaths": ["http://example.org/twin#EscapeWindow|ex:clearWidthM"],
                    "unitCheck": "m",
                    "shaclTurtle": WINDOW_SHACL_TTL,
                }
            ),
            json.dumps(
                {
                    "checkable": True,
                    "reasoning": "Rule B window max width",
                    "requiredPaths": ["http://example.org/twin#EscapeWindow|ex:clearWidthM"],
                    "unitCheck": "m",
                    "shaclTurtle": shape_b,
                }
            ),
        ]
    )
    gen = BedrockShaclGenerator(fake_client, use_examples=False)

    # Pass 1: Only Rule A on v1 Twin -> 1 LLM call, cached per-rule.
    rep1 = run_validation_pipeline(FLAT_WINDOW_FAIL_TTL, [SAMPLE_WINDOW_RULE], cache=cache, generator=gen)
    assert rep1.summary.llmGenerated == 1
    assert len(fake_client.calls) == 1

    # Pass 2: Rule A + Rule B on v2 Twin (new values, same structure).
    # Rule A MUST hit per-rule cache (0 LLM calls); ONLY Rule B generates!
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_TTL,
        [SAMPLE_WINDOW_RULE, rule_b],
        cache=cache,
        generator=gen,
    )
    assert len(fake_client.calls) == 2
    assert rep2.summary.cacheHits == 1
    assert rep2.summary.llmGenerated == 1
    assert (rep2.summary.passed, rep2.summary.needsData) == (0, 2)  # both ran without a violation, neither shape is approved
    assert [f.provenance.targetCount for f in rep2.findings if f.provenance] == [1, 1]


def test_triage_qualitative_and_shacl_fallback_route_to_llm_evaluator() -> None:
    qual_rule = {
        "schemaVersion": "2.0",
        "id": "mbo-qual-window-design",
        "source": {
            "documentId": "mbo",
            "citation": "§ 9 Abs. 1",
            "elements": [{"elementId": "doc/par-9/abs-1", "role": "primary", "pdfPages": [14]}],
        },
        "classification": {
            "type": "obligation",
            "normativeCategory": "substantive",
            "summary": "Fenster müssen sich gestalterisch einfügen.",
        },
        "applicability": {"targets": [{"entity": "Fenster", "entityType": "EscapeWindow"}]},
        "review": {"status": "approved", "machineCheckable": False},
    }

    eval_client = _SequenceConverseClient(
        [
            json.dumps(
                {
                    "verdict": "likely_pass",
                    "confidence": "medium",
                    "explanation": "Window w1 has clearWidthM=0.89 and clean structure.",
                    "citedEntities": [{"iri": "http://example.org/twin#w1", "evidence": "clearWidthM=0.89"}],
                }
            ),
            json.dumps(
                {
                    "verdict": "likely_fail",
                    "confidence": "high",
                    "explanation": "Fallback check found w1 clearWidthM=0.89 < 0.90.",
                    "citedEntities": [{"iri": "http://example.org/twin#w1", "evidence": "clearWidthM=0.89"}],
                }
            ),
        ]
    )
    # Generator that always fails Technical Gate -> triggers shacl_fallback to evaluator!
    failing_gen_client = _SequenceConverseClient(
        [
            json.dumps({"checkable": True, "shaclTurtle": VACUOUS_SHACL_TTL}),
            json.dumps({"checkable": True, "shaclTurtle": VACUOUS_SHACL_TTL}),
            json.dumps({"checkable": True, "shaclTurtle": VACUOUS_SHACL_TTL}),
        ]
    )

    rep = run_validation_pipeline(
        FLAT_WINDOW_FAIL_TTL,
        [qual_rule, SAMPLE_WINDOW_RULE],
        generator=BedrockShaclGenerator(failing_gen_client),
        evaluator=BedrockRuleEvaluator(eval_client),
    )
    assert len(eval_client.calls) == 2
    assert rep.findings[0].status == "needs_data"
    assert "[AI qualitative_review: likely_pass" in rep.findings[0].explanation
    assert rep.findings[0].provenance is not None
    assert rep.findings[0].provenance.focusNodeIri == "http://example.org/twin#w1"
    assert rep.findings[1].status == "needs_data"
    assert "[AI shacl_fallback: likely_fail" in rep.findings[1].explanation


