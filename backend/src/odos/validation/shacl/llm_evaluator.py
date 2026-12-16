"""Evidence-Grounded LLM Fallback Evaluator for non-SHACL / qualitative rules.

Handles two routes in the 08C validation architecture:
  1. Direct Triage (`qualitative_review`): subjective or textual rules that cannot
     be expressed as deterministic W3C SHACL constraints.
  2. SHACL Degradation (`shacl_fallback`): rules that attempted SHACL synthesis
     but exceeded Technical Gate retries while relevant Twin evidence still exists.

Accuracy-first design:
  - Never feeds the entire 20k-line Twin graph to the LLM.
  - Deterministically extracts a compact entity-attribute evidence table from the
    Top-k Pattern Cards matched by Stage 2 Hybrid RAG Scout.
  - Forces structured JSON output with explicit entity IRI citations and marks
    verdicts as `needs_data` with `[AI Assessment: ...]` so qualitative AI judgment
    never masquerades as deterministic `pySHACL` mathematical proof.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field
from rdflib import BNode, Graph, Literal as RdfLiteral, RDF, URIRef

from odos.validation.shacl.shacl_generator import ConverseClient
from odos.validation.shared.models import (
    FindingProvenance,
    RuleScoutBundle,
    ValidationFinding,
)
from odos.validation.shared.report import extract_rule_provenance
from odos.validation.shared.triage_scout import is_rule_v3

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)

LlmVerdict = Literal["likely_pass", "likely_fail", "insufficient_evidence"]
LlmConfidence = Literal["high", "medium", "low"]

LLM_EVAL_SYSTEM_PROMPT = """\
You are a senior building/engineering compliance reviewer evaluating ONE normative rule (ODOS Rule JSON 2.0)
that cannot be checked by deterministic W3C SHACL alone.

You are given:
1. The normative rule + attached legal definitions.
2. A deterministic evidence table extracted from the matching entities of the customer's Digital Twin.

STRICT ACCURACY RULES:
1. Return ONLY a single JSON object with keys:
   {
     "verdict": "likely_pass" | "likely_fail" | "insufficient_evidence",
     "confidence": "high" | "medium" | "low",
     "explanation": "Concise, evidence-grounded engineering explanation citing exact values/labels.",
     "citedEntities": [{"iri": "<exact entity IRI>", "evidence": "<exact property=value>"}]
   }
2. NEVER invent properties, dimensions, or compliance facts not present in the evidence table.
3. If the evidence table lacks the attributes needed to judge compliance, you MUST return
   `"verdict": "insufficient_evidence"` and list exactly which facts are missing.
"""


class CitedEntity(BaseModel):
    iri: str
    evidence: str


class LlmEvaluationResult(BaseModel):
    verdict: LlmVerdict = "insufficient_evidence"
    confidence: LlmConfidence = "low"
    explanation: str
    citedEntities: list[CitedEntity] = Field(default_factory=list)
    inputTokens: int = 0
    outputTokens: int = 0
    route: Literal["qualitative_review", "shacl_fallback"] = "qualitative_review"


class RuleEvaluator(Protocol):
    """Fallback evaluator interface for qualitative or SHACL-failed rules."""

    def evaluate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        route: Literal["qualitative_review", "shacl_fallback"] = "qualitative_review",
        fallback_reason: str | None = None,
    ) -> LlmEvaluationResult: ...


def extract_entity_evidence(
    data_graph: Graph,
    bundle: RuleScoutBundle,
    *,
    max_entities_per_card: int = 8,
    max_literal_chars: int = 160,
) -> list[dict[str, Any]]:
    """Deterministically pull compact literal/label evidence for Top-k scouted Twin classes."""
    evidence_rows: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()

    for match in bundle.matches:
        raw_iri = match.patternCard.classIri
        if raw_iri.count("#") >= 2:
            base_class_iri, ifc_hint = raw_iri.rsplit("#", 1)
        else:
            base_class_iri, ifc_hint = raw_iri, None
        cls_ref = URIRef(base_class_iri)

        count = 0
        for subj in sorted(data_graph.subjects(RDF.type, cls_ref), key=str):
            if count >= max_entities_per_card:
                break
            subj_str = str(subj)
            if subj_str in seen_nodes:
                continue
            if ifc_hint:
                same_as_hit = any(ifc_hint in str(o) for o in data_graph.objects(subj, None))
                if not same_as_hit and ifc_hint not in subj_str:
                    continue

            props: dict[str, list[str]] = {}
            for pred, obj in data_graph.predicate_objects(subj):
                if pred == RDF.type:
                    continue
                p_name = str(pred).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                if isinstance(obj, RdfLiteral):
                    val = str(obj)
                    if len(val) > max_literal_chars:
                        continue  # Skip giant WKT wireframe blobs
                    props.setdefault(p_name, []).append(val)
                elif isinstance(obj, (URIRef, BNode)):
                    # Pull 1-hop short literals from linked property/state nodes.
                    for p2, o2 in data_graph.predicate_objects(obj):
                        if isinstance(o2, RdfLiteral) and len(str(o2)) <= max_literal_chars:
                            p2_name = str(p2).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                            props.setdefault(f"{p_name}.{p2_name}", []).append(str(o2))

            if props:
                seen_nodes.add(subj_str)
                evidence_rows.append(
                    {
                        "classLabel": match.patternCard.classLabel,
                        "iri": subj_str,
                        "properties": {k: v[:3] for k, v in sorted(props.items())[:15]},
                    }
                )
                count += 1

    return evidence_rows


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("LLM evaluator response must be a JSON object.")
    return obj


class BedrockRuleEvaluator:
    """Evidence-grounded Bedrock evaluator for qualitative and SHACL-fallback rules."""

    def __init__(
        self,
        client: ConverseClient,
        *,
        max_tokens: int = 2048,
        temperature: float = 0.0,
    ) -> None:
        self._client = client
        self._max_tokens = max_tokens
        self._temperature = temperature

    def evaluate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        route: Literal["qualitative_review", "shacl_fallback"] = "qualitative_review",
        fallback_reason: str | None = None,
    ) -> LlmEvaluationResult:
        evidence = extract_entity_evidence(data_graph, bundle)
        if not evidence:
            return LlmEvaluationResult(
                verdict="insufficient_evidence",
                confidence="high",
                explanation=(
                    "No matching entity properties were found in the Digital Twin for this rule "
                    f"(route={route})."
                ),
                route=route,
            )

        rule = bundle.triagedRule.rawRule
        if is_rule_v3(rule):
            rule_block: dict[str, Any] = {
                "id": rule.get("id"),
                "schemaVersion": "3.0",
                "title": rule.get("title"),
                "text": rule.get("text"),
                "type": rule.get("type"),
                "modality": rule.get("modality"),
                "subject": rule.get("subject"),
                "when": rule.get("when"),
                "require": rule.get("require"),
                "exceptions": rule.get("exceptions"),
                "src": rule.get("src"),
                "v3Context": rule.get("_v3Context"),
            }
        else:
            rule_block = {
                "id": rule.get("id"),
                "citation": (rule.get("source") or {}).get("citation"),
                "classification": rule.get("classification"),
                "applicability": rule.get("applicability"),
                "requirements": rule.get("requirements"),
                "requirementExpression": rule.get("requirementExpression"),
                "exceptions": rule.get("exceptions"),
            }
        user_payload = {
            "route": route,
            "fallbackReason": fallback_reason,
            "rule": rule_block,
            "attachedDefinitions": [d.model_dump() for d in bundle.triagedRule.attachedDefinitions],
            "twinEvidence": evidence,
        }
        prompt = (
            "Evaluate the following normative rule strictly against the extracted Digital Twin evidence:\n\n"
            + json.dumps(user_payload, indent=2, ensure_ascii=False)
        )

        try:
            resp = self._client.converse(
                LLM_EVAL_SYSTEM_PROMPT,
                prompt,
                max_tokens=self._max_tokens,
                temperature=self._temperature,
            )
            parsed = _parse_json_object(str(getattr(resp, "text", "")))
        except Exception as exc:
            return LlmEvaluationResult(
                verdict="insufficient_evidence",
                confidence="low",
                explanation=f"LLM qualitative evaluation failed safely: {exc}",
                route=route,
            )

        raw_verdict = str(parsed.get("verdict") or "insufficient_evidence")
        if raw_verdict == "likely_pass":
            verdict: LlmVerdict = "likely_pass"
        elif raw_verdict == "likely_fail":
            verdict = "likely_fail"
        else:
            verdict = "insufficient_evidence"

        raw_conf = str(parsed.get("confidence") or "low")
        if raw_conf == "high":
            conf: LlmConfidence = "high"
        elif raw_conf == "medium":
            conf = "medium"
        else:
            conf = "low"

        cited = [
            CitedEntity(iri=str(c.get("iri") or ""), evidence=str(c.get("evidence") or ""))
            for c in (parsed.get("citedEntities") or [])
            if isinstance(c, dict) and c.get("iri")
        ]

        return LlmEvaluationResult(
            verdict=verdict,
            confidence=conf,
            explanation=str(parsed.get("explanation") or "No explanation provided."),
            citedEntities=cited,
            inputTokens=int(getattr(resp, "input_tokens", 0) or 0),
            outputTokens=int(getattr(resp, "output_tokens", 0) or 0),
            route=route,
        )


def llm_eval_to_finding(bundle: RuleScoutBundle, result: LlmEvaluationResult) -> ValidationFinding:
    """Convert an `LlmEvaluationResult` into a frontend-compatible `ValidationFinding`."""
    triaged = bundle.triagedRule
    citation, pdf_pages, element_ids = extract_rule_provenance(triaged.rawRule)
    first_iri = result.citedEntities[0].iri if result.citedEntities else None
    observed = "; ".join(f"{c.iri.rsplit('#', 1)[-1]}: {c.evidence}" for c in result.citedEntities[:3]) or None

    return ValidationFinding(
        id=f"finding-{triaged.ruleId}-llm-{result.route}",
        ruleId=triaged.ruleId,
        title=triaged.summary,
        citation=citation,
        status="needs_data",
        explanation=f"[AI {result.route}: {result.verdict} · confidence={result.confidence}] {result.explanation}",
        observed=observed,
        provenance=FindingProvenance(
            pdfPages=pdf_pages,
            elementIds=element_ids,
            focusNodeIri=first_iri,
        ),
    )
