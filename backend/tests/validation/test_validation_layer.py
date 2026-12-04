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
    load_rule_json,
    run_technical_gate,
    run_validation_pipeline,
    scout_patterns,
    triage_rules,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DUPLEX_TTL = REPO_ROOT / "dev-fixtures" / "digital-twins" / "Duplex_LBD.ttl"
GRUNDSCHULE_JSON = REPO_ROOT / "dev-fixtures" / "digital-twins" / "DigitalTwin-grundschule_sachsen-120.json"
MBO_RULES_JSON = (
    REPO_ROOT / "dev-fixtures" / "bedrock-extraction-results" / "mbo_2026-11-24_16-41-41-908546Z.rules.json"
)

FLAT_WINDOW_FAIL_TTL = """
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:w1 a ex:EscapeWindow ;
    ex:clearWidthM "0.89"^^xsd:decimal .
"""

FLAT_WINDOW_PASS_WITH_SOLAR_TTL = """
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:w1 a ex:EscapeWindow ;
    ex:clearWidthM "0.95"^^xsd:decimal .

ex:panel1 a ex:IfcSolarDevice ;
    ex:ratedWatt "420"^^xsd:integer .
"""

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

SAMPLE_WINDOW_RULE = {
    "schemaVersion": "2.0",
    "id": "mbo-par-37-abs-5",
    "source": {
        "documentId": "mbo",
        "documentTitle": "MUSTERBAUORDNUNG",
        "language": "de",
        "citation": "§ 37 Abs. 5",
        "elements": [{"elementId": "doc/teil-3/par-37/abs-5", "role": "primary", "pdfPages": [31]}],
    },
    "classification": {
        "type": "obligation",
        "normativeCategory": "substantive",
        "summary": "Fenster als Rettungswege müssen im Lichten mindestens 0,90 m breit sein.",
    },
    "applicability": {
        "targets": [{"entity": "Fenster", "entityType": "escape_window", "description": "Rettungswegfenster"}]
    },
    "requirements": [
        {"kind": "numeric", "fact": "clear_width", "operator": ">=", "value": 0.90, "unit": "m"}
    ],
    "review": {"status": "approved", "machineCheckable": True},
}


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


def test_s1_pattern_hash_is_invariant_to_entity_values() -> None:
    _, idx1 = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="w_fail.ttl")
    _, idx2 = index_twin(FLAT_WINDOW_PASS_WITH_SOLAR_TTL, twin_name="w_pass.ttl")

    win1 = next(c for c in idx1.patternCards if "EscapeWindow" in c.classLabel)
    win2 = next(c for c in idx2.patternCards if "EscapeWindow" in c.classLabel)

    assert win1.patternHash == win2.patternHash
    assert any("clearWidthM" in p.path for p in win1.paths)
    assert "0.89" in win1.sampleTurtle


def test_s1_plain_json_lifting_without_context() -> None:
    raw = '{"id": "room-101", "type": "Classroom", "areaSqm": 65, "students": 24}'
    graph, idx = index_twin(raw, twin_name="plain_room.json")

    assert idx.sourceFormat == "json"
    assert len(graph) > 0
    assert any("Classroom" in c.classLabel for c in idx.patternCards)


def test_s1_real_workspace_twins_duplex_and_grundschule() -> None:
    if DUPLEX_TTL.is_file():
        _, duplex_idx = index_twin(DUPLEX_TTL)
        assert duplex_idx.tripleCount > 10_000
        assert any("IfcWindow" in c.classLabel for c in duplex_idx.patternCards)

    if GRUNDSCHULE_JSON.is_file():
        _, school_idx = index_twin(GRUNDSCHULE_JSON)
        assert school_idx.tripleCount > 0
        assert len(school_idx.patternCards) >= 1


def test_s2_triage_and_bilingual_scout_on_real_mbo_rules() -> None:
    if MBO_RULES_JSON.is_file():
        rules = load_rule_json(MBO_RULES_JSON)
        triaged = triage_rules(rules)
        categories = {t.category for t in triaged}
        assert "skip" in categories
        assert "shacl_candidate" in categories

    _, twin_idx = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="flat.ttl")
    triaged_win = triage_rules([SAMPLE_WINDOW_RULE])[0]
    assert triaged_win.category == "shacl_candidate"

    bundle = scout_patterns(triaged_win, twin_idx, top_k=2)
    assert bundle.matches
    assert "EscapeWindow" in bundle.matches[0].patternCard.classLabel


def test_s4_pyshacl_fail_pass_and_anti_vacuous_pass() -> None:
    g_fail, _ = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="fail.ttl")
    fail_findings = execute_shacl_for_rule(g_fail, WINDOW_SHACL_TTL, SAMPLE_WINDOW_RULE, cache_status="miss")
    assert len(fail_findings) == 1
    assert fail_findings[0].status == "fail"
    assert fail_findings[0].observed == "0.89"
    assert fail_findings[0].provenance is not None
    assert fail_findings[0].provenance.pdfPages == [31]
    assert fail_findings[0].provenance.focusNodeIri == "http://example.org/twin#w1"

    g_pass, _ = index_twin(FLAT_WINDOW_PASS_WITH_SOLAR_TTL, twin_name="pass.ttl")
    pass_findings = execute_shacl_for_rule(g_pass, WINDOW_SHACL_TTL, SAMPLE_WINDOW_RULE, cache_status="exact_hit")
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
        auto_approve_generated=False,
    )
    assert gen.calls == 1
    assert rep1.summary.llmGenerated == 1
    assert rep1.summary.cacheHits == 0
    assert rep1.findings[0].status == "needs_data"
    shape_id = rep1.findings[0].provenance.shapeId
    assert shape_id is not None

    # Human approves the shape in Semantic Review.
    cache.set_review_status(shape_id, "approved", reviewer="Linfeng.Li")

    # Run 2: Revised building v2 (width fixed 0.89 -> 0.95 AND new IfcSolarDevice class added).
    # S_required ⊆ S_incoming MUST produce EXACT HIT (0 generator calls) and live PASS verdict!
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_WITH_SOLAR_TTL,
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


def test_cache_judge_near_match_when_only_partial_paths_present() -> None:
    cache = InMemoryShapeCache()
    triaged = triage_rules([SAMPLE_WINDOW_RULE])[0]
    _, idx = index_twin(FLAT_WINDOW_FAIL_TTL, twin_name="flat.ttl")
    bundle = scout_patterns(triaged, idx)
    cache.store(
        CachedShape(
            shapeId="shape-partial",
            ruleId=triaged.ruleId,
            ruleSha256=triaged.ruleSha256,
            requiredPaths=[*bundle.candidatePaths, "http://example.org/twin#EscapeWindow|ex:missingExtraProp"],
            patternHash="different-hash",
            shaclTurtle=WINDOW_SHACL_TTL,
            reviewStatus="approved",
        )
    )
    res = judge_cache_reuse(bundle, idx, cache)
    assert res.status == "near_match"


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
    ) -> _FakeResponse:
        self.calls.append({"user": user, "history_len": len(history or [])})
        return _FakeResponse(text=self._responses.pop(0))


def test_bedrock_shacl_generator_self_repairs_and_auto_caches_artifacts(tmp_path: Path) -> None:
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
    gen = BedrockShaclGenerator(fake_client)
    cache = InMemoryShapeCache()
    out_dir = tmp_path / "run_01"

    # Run 1 (default auto_approve_generated=True): self-repairs on attempt 2, caches as approved, executes immediately!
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
    assert rep1.summary.failed == 1
    assert rep1.findings[0].status == "fail"
    assert (out_dir / "validation_report.json").is_file()
    assert (out_dir / "run_log.json").is_file()
    assert (out_dir / "twin_index.json").is_file()
    assert (out_dir / "generated_shapes" / "mbo-par-37-abs-5.ttl").is_file()

    # Run 2 on fixed building v2: hits approved cache directly with 0 LLM calls!
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_WITH_SOLAR_TTL,
        [SAMPLE_WINDOW_RULE],
        twin_name="building_v2.ttl",
        cache=cache,
        generator=gen,
    )
    assert len(fake_client.calls) == 2  # Zero extra LLM calls!
    assert rep2.summary.cacheHits == 1
    assert rep2.summary.passed == 1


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
    gen = BedrockShaclGenerator(fake_client)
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
    gen = BedrockShaclGenerator(fake_client)

    # Pass 1: Only Rule A on v1 Twin -> 1 LLM call, cached per-rule.
    rep1 = run_validation_pipeline(FLAT_WINDOW_FAIL_TTL, [SAMPLE_WINDOW_RULE], cache=cache, generator=gen)
    assert rep1.summary.llmGenerated == 1
    assert len(fake_client.calls) == 1

    # Pass 2: Rule A + Rule B on v2 Twin (new values + extra IfcSolarDevice class).
    # Rule A MUST hit per-rule cache (0 LLM calls); ONLY Rule B generates!
    rep2 = run_validation_pipeline(
        FLAT_WINDOW_PASS_WITH_SOLAR_TTL,
        [SAMPLE_WINDOW_RULE, rule_b],
        cache=cache,
        generator=gen,
    )
    assert len(fake_client.calls) == 2
    assert rep2.summary.cacheHits == 1
    assert rep2.summary.llmGenerated == 1
    assert rep2.summary.passed == 2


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


