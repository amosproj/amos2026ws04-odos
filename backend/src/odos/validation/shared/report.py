"""Engine-independent finding/report helpers of the ODOS 08C validation layer.

`extract_rule_provenance` reads the source citation, PDF pages and element ids of a Rule JSON record;
`build_validation_report` aggregates findings into the frontend-compatible `ValidationReport`.
"""

from __future__ import annotations

from typing import Any

from odos.validation.shared.models import ValidationFinding, ValidationReport, ValidationSummary


def extract_rule_provenance(rule: dict[str, Any]) -> tuple[str | None, list[int], list[str]]:
    source = rule.get("source") or {}
    citation = source.get("citation")
    pages: set[int] = set()
    element_ids: list[str] = []
    for elem in source.get("elements") or []:
        if not isinstance(elem, dict):
            continue
        eid = elem.get("elementId")
        if isinstance(eid, str):
            element_ids.append(eid)
        for pg in elem.get("pdfPages") or []:
            if isinstance(pg, int):
                pages.add(pg)
    return citation, sorted(pages), element_ids


def build_validation_report(
    twin_name: str,
    rule_source_name: str,
    findings: list[ValidationFinding],
    *,
    total_rules: int | None = None,
    cache_hits: int = 0,
    llm_generated: int = 0,
) -> ValidationReport:
    """Aggregate findings into a frontend-compatible `ValidationReport` (rule-level counts)."""
    # One rule can emit multiple entity-level findings (e.g. 3 failing nodes).
    # Roll up per-rule worst status (fail > needs_data > pass > not_applicable) so
    # pass + fail + needs_data + not_applicable == totalRules always holds.
    priority = {"fail": 3, "needs_data": 2, "pass": 1, "not_applicable": 0}
    per_rule: dict[str, str] = {}
    for f in findings:
        prev = per_rule.get(f.ruleId)
        if prev is None or priority[f.status] > priority[prev]:
            per_rule[f.ruleId] = f.status

    counts = {"pass": 0, "fail": 0, "needs_data": 0, "not_applicable": 0}
    for st in per_rule.values():
        counts[st] = counts.get(st, 0) + 1

    summary = ValidationSummary(
        totalRules=total_rules if total_rules is not None else len(per_rule),
        totalFindings=len(findings),
        **counts,
        cacheHits=cache_hits,
        llmGenerated=llm_generated,
    )
    return ValidationReport(
        twinName=twin_name,
        ruleSourceName=rule_source_name,
        summary=summary,
        findings=findings,
    )
