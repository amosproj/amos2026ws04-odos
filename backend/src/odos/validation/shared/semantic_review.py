"""Stage 4b (S6): Semantic Review & Qualitative Fallback finding builders.

Ensures that unverified shapes, near-match cache entries awaiting confirmation,
and non-SHACL qualitative prose rules NEVER produce a false `pass` — they
surface cleanly as `needs_data` (or `not_applicable` for skipped procedural rules).
"""

from __future__ import annotations

from odos.validation.shared.models import (
    CacheStatus,
    FindingProvenance,
    TriagedRule,
    ValidationFinding,
)
from odos.validation.shared.report import extract_rule_provenance


def build_skipped_finding(triaged: TriagedRule) -> ValidationFinding:
    citation, pdf_pages, element_ids = extract_rule_provenance(triaged.rawRule)
    return ValidationFinding(
        id=f"finding-{triaged.ruleId}-skipped",
        ruleId=triaged.ruleId,
        title=triaged.summary,
        citation=citation,
        status="not_applicable",
        explanation=triaged.reason,
        provenance=FindingProvenance(pdfPages=pdf_pages, elementIds=element_ids),
    )


def build_qualitative_review_finding(triaged: TriagedRule) -> ValidationFinding:
    citation, pdf_pages, element_ids = extract_rule_provenance(triaged.rawRule)
    return ValidationFinding(
        id=f"finding-{triaged.ruleId}-qualitative",
        ruleId=triaged.ruleId,
        title=triaged.summary,
        citation=citation,
        status="needs_data",
        explanation=f"Qualitative / non-SHACL rule requires human or LLM-assisted review: {triaged.reason}",
        provenance=FindingProvenance(pdfPages=pdf_pages, elementIds=element_ids),
    )


def build_needs_review_finding(
    triaged: TriagedRule,
    explanation: str,
    *,
    shape_id: str | None = None,
    cache_status: CacheStatus | None = None,
) -> ValidationFinding:
    citation, pdf_pages, element_ids = extract_rule_provenance(triaged.rawRule)
    return ValidationFinding(
        id=f"finding-{triaged.ruleId}-review",
        ruleId=triaged.ruleId,
        title=triaged.summary,
        citation=citation,
        status="needs_data",
        explanation=explanation,
        provenance=FindingProvenance(
            pdfPages=pdf_pages,
            elementIds=element_ids,
            shapeId=shape_id,
            cacheStatus=cache_status,
        ),
    )
