"""Unit and end-to-end offline tests for Rule JSON 3.0 adoption across validation/shared and validation/shacl."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from odos.validation.shacl.llm_evaluator import BedrockRuleEvaluator
from odos.validation.shacl.pipeline import run_validation_pipeline
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, build_shacl_user_prompt
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shared.report import extract_rule_provenance
from odos.validation.shared.triage_scout import (
    canonical_rule_sha256,
    is_rule_v3,
    load_rule_json,
    scout_patterns,
    triage_rules,
)
from odos.validation.shared.twin_indexer import index_twin

REPO_ROOT = Path(__file__).resolve().parents[4]
CONTRACT_V3_RULES = REPO_ROOT / "contracts" / "rule-json-3.0" / "rules.json"


@dataclass
class _FakeBedrockResponse:
    text: str
    input_tokens: int = 120
    output_tokens: int = 80


class _FakeV3BedrockClient:
    """Offline fake Bedrock client supporting both SHACL synthesis and qualitative evaluation."""

    def __init__(self, shacl_turtle: str) -> None:
        self._shacl_turtle = shacl_turtle
        self.calls: int = 0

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
    ) -> _FakeBedrockResponse:
        self.calls += 1
        if "Evaluate the following normative rule" in user:
            return _FakeBedrockResponse(
                text=json.dumps(
                    {
                        "verdict": "likely_fail",
                        "confidence": "high",
                        "explanation": "Qualitative assessment leaf failed based on Twin note.",
                        "citedEntityIris": ["urn:odos:twin:Stair_s1"],
                        "citedEvidence": ["slip_note='Worn smooth steps'"],
                    }
                )
            )
        return _FakeBedrockResponse(
            text=json.dumps(
                {
                    "checkable": True,
                    "reasoning": "Mapped stair.clear_width >= 900 mm to odos:clearWidth_mm on odos:Stair.",
                    "requiredPaths": ["urn:odos:twin:Stair|odos:clearWidth_mm"],
                    "unitCheck": "Both rule and Twin use mm.",
                    "shaclTurtle": self._shacl_turtle,
                }
            )
        )


def test_load_and_triage_contract_rule_json_v3() -> None:
    rules = load_rule_json(CONTRACT_V3_RULES)
    assert len(rules) >= 2
    assert all(is_rule_v3(r) for r in rules)

    by_id = {r["id"]: r for r in rules}
    r2 = by_id["r-2"]
    ctx = r2.get("_v3Context") or {}
    assert "stair" in (ctx.get("entities") or {})
    assert "stair.clear_width" in (ctx.get("facts") or {})
    assert any(s.get("id") == "s-1" for s in (ctx.get("scopes") or []))

    citation, pdf_pages, element_ids = extract_rule_provenance(r2)
    assert citation == "Lichte Breite"
    assert pdf_pages == []
    assert "doc/par-1/abs-2" in element_ids

    triaged = {t.ruleId: t for t in triage_rules(rules)}
    assert triaged["d-1"].category == "skip"
    assert triaged["r-2"].category == "shacl_candidate"
    assert any(d.ruleId == "d-1" for d in triaged["r-2"].attachedDefinitions)
    assert "breite" in triaged["r-2"].queryTerms or "width" in triaged["r-2"].queryTerms


def test_v3_triage_leaf_and_modality_routing() -> None:
    ruleset: dict[str, Any] = {
        "schemaVersion": "3.0",
        "entities": {"stair": {"label": "Treppe"}},
        "facts": {"stair.clear_width": {"label": "Lichte Breite", "type": "quantity", "unit": "mm"}},
        "scopes": [],
        "rules": [
            {
                "id": "r-numeric",
                "type": "requirement",
                "modality": "must",
                "subject": "stair",
                "text": "Mindestbreite 900 mm.",
                "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 900, "unit": "mm"}]},
            },
            {
                "id": "r-judgement",
                "type": "requirement",
                "modality": "must",
                "subject": "stair",
                "text": "Die Treppe muss ausreichend sicher begehbar sein.",
                "require": {"judgement": "adequate slip resistance"},
            },
            {
                "id": "r-may",
                "type": "requirement",
                "modality": "may",
                "subject": "stair",
                "text": "Nebentreppen dürfen schmaler sein.",
                "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 600, "unit": "mm"}]},
            },
            {
                "id": "d-exempt",
                "type": "derogation",
                "subject": "stair",
                "text": "Ausnahme fuer Bestandstreppen.",
                "target": {"rule": "r-numeric"},
                "effect": "not_applicable",
            },
        ],
    }
    loaded = load_rule_json(ruleset)
    triaged = {t.ruleId: t for t in triage_rules(loaded)}
    assert triaged["r-numeric"].category == "shacl_candidate"
    assert triaged["r-judgement"].category == "qualitative_review"
    assert triaged["r-may"].category == "skip"
    assert triaged["d-exempt"].category == "skip"

    # Derogation targeting r-numeric must be attached to r-numeric's _v3Context and influence its hash.
    r_num = next(r for r in loaded if r["id"] == "r-numeric")
    assert len(r_num["_v3Context"]["derogations"]) == 1
    no_derog_ruleset = dict(ruleset, rules=[r for r in ruleset["rules"] if r["id"] != "d-exempt"])
    r_num_plain = next(r for r in load_rule_json(no_derog_ruleset) if r["id"] == "r-numeric")
    assert canonical_rule_sha256(r_num) != canonical_rule_sha256(r_num_plain)


def test_v3_end_to_end_pipeline_cold_and_warm_cache() -> None:
    ruleset: dict[str, Any] = {
        "schemaVersion": "3.0",
        "entities": {"stair": {"label": "Stair"}},
        "facts": {"stair.clear_width": {"label": "clear width", "type": "quantity", "unit": "mm"}},
        "scopes": [],
        "rules": [
            {
                "id": "r-v3-width",
                "type": "requirement",
                "modality": "must",
                "subject": "stair",
                "title": "Stair Clear Width",
                "text": "Stairs must have a clear width of at least 900 mm.",
                "src": [{"element": "doc/par-1/abs-2", "pdfPages": [7]}],
                "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 900, "unit": "mm"}]},
            },
            {
                "id": "r-v3-slip",
                "type": "requirement",
                "modality": "must",
                "subject": "stair",
                "title": "Stair Slip Safety",
                "text": "Stairs must be adequately slip-resistant.",
                "src": ["doc/par-1/abs-3"],
                "require": {"judgement": "adequately slip-resistant"},
            },
        ],
    }

    twin_pass = json.dumps(
        [{"@id": "Stair/s1", "@type": "Stair", "clearWidth_mm": 1000.0, "slip_note": "Anti-slip strips"}]
    )
    twin_fail = json.dumps(
        [{"@id": "Stair/s1", "@type": "Stair", "clearWidth_mm": 750.0, "slip_note": "Anti-slip strips"}]
    )  # only the number differs: a changed short text could be a unit and makes the cached shape stale

    shacl_ttl = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix odos: <urn:odos:twin:> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

odos:StairWidthShape a sh:NodeShape ;
    sh:targetClass odos:Stair ;
    sh:property [
        sh:path odos:clearWidth_mm ;
        sh:minInclusive "900.0"^^xsd:double ;
        sh:message "r-v3-width: Stair clear width must be >= 900 mm." ;
    ] .
"""
    # Verify prompt serialization includes 3.0 fields cleanly.
    _, twin_idx = index_twin(twin_pass, twin_name="stair_pass.json")
    t_rules = triage_rules(load_rule_json(ruleset))
    bundle = scout_patterns(t_rules[0], twin_idx)
    prompt = build_shacl_user_prompt(bundle)
    assert '"require":{"op":">="' in prompt
    assert '"v3Context":{"entities":{"stair"' in prompt

    client = _FakeV3BedrockClient(shacl_ttl)
    cache = InMemoryShapeCache()
    gen = BedrockShaclGenerator(client, use_examples=False)
    ev = BedrockRuleEvaluator(client)

    rep1 = run_validation_pipeline(
        twin_pass, ruleset, twin_name="stair_pass.json", rule_source_name="v3.rules.json",
        cache=cache, generator=gen, evaluator=ev, run_unreviewed_shapes=True,
    )
    assert rep1.summary.totalRules == 2
    assert rep1.summary.passed == 0  # no violation, but the generated shape is not verified
    assert rep1.summary.needsData == 2
    assert rep1.summary.llmGenerated == 1
    assert rep1.summary.cacheHits == 0

    w1 = next(f for f in rep1.findings if f.ruleId == "r-v3-width")
    assert w1.expected == "stair.clear_width >= 900 mm"
    assert w1.provenance is not None and w1.provenance.pdfPages == [7]

    rep2 = run_validation_pipeline(
        twin_fail, ruleset, twin_name="stair_fail.json", rule_source_name="v3.rules.json",
        cache=cache, generator=gen, evaluator=ev, run_unreviewed_shapes=True,
    )
    assert (rep2.summary.failed, rep2.summary.needsData, rep2.summary.unverifiedViolations) == (0, 2, 1)
    assert rep2.summary.cacheHits == 1
    assert rep2.summary.llmGenerated == 0
    w2 = next(f for f in rep2.findings if f.ruleId == "r-v3-width")
    assert w2.status == "needs_data"
    assert w2.provenance is not None and w2.provenance.unverifiedViolation and w2.provenance.cacheStatus == "exact_hit"
