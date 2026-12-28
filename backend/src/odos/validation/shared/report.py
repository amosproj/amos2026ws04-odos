"""Engine-independent finding/report helpers of the ODOS 08C validation layer.

`extract_rule_provenance` reads the source citation, PDF pages and element ids of a Rule JSON record;
`build_validation_report` aggregates findings into the frontend-compatible `ValidationReport`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from odos.validation.shared.models import ValidationFinding, ValidationReport, ValidationSummary


def extract_rule_provenance(rule: dict[str, Any]) -> tuple[str | None, list[int], list[str]]:
    """Extract `(citation, pdfPages, elementIds)` from either a Rule JSON 2.0 or 3.0 record."""
    source = rule.get("source") or {}
    citation: str | None = source.get("citation") if isinstance(source, dict) else None
    pages: set[int] = set()
    element_ids: list[str] = []
    seen_elements: set[str] = set()

    if isinstance(source, dict):
        for elem in source.get("elements") or []:
            if not isinstance(elem, dict):
                continue
            eid = elem.get("elementId")
            if isinstance(eid, str) and eid not in seen_elements:
                seen_elements.add(eid)
                element_ids.append(eid)
            for pg in elem.get("pdfPages") or []:
                if isinstance(pg, int):
                    pages.add(pg)

    # Rule JSON 3.0 provenance (`src`: list of element IDs or `{element, sentence, pdfPages}` dicts).
    raw_src = rule.get("src")
    if isinstance(raw_src, list):
        for item in raw_src:
            if isinstance(item, str) and item.strip():
                eid = item.strip()
                if eid not in seen_elements:
                    seen_elements.add(eid)
                    element_ids.append(eid)
            elif isinstance(item, dict):
                eid = item.get("element") or item.get("elementId")
                if isinstance(eid, str) and eid.strip() and eid.strip() not in seen_elements:
                    seen_elements.add(eid.strip())
                    element_ids.append(eid.strip())
                for pg in item.get("pdfPages") or []:
                    if isinstance(pg, int):
                        pages.add(pg)

    if citation is None:
        title = rule.get("title")
        if isinstance(title, str) and title.strip():
            citation = title.strip()
        elif element_ids:
            citation = element_ids[0]

    return citation, sorted(pages), element_ids


def count_rules_by_status(verdicts: Iterable[tuple[str, str, bool]]) -> dict[str, int]:
    """Rules per status from `(rule id, status, unverified violation)` of every finding: one rule can have several findings
    (e.g. 3 failing nodes) and counts once, with its worst status, so that the four statuses add up to the number of rules.
    `unverifiedViolations` says how many of the undecided rules have such a violation."""
    priority = {"fail": 3, "needs_data": 2, "pass": 1, "not_applicable": 0}
    per_rule: dict[str, str] = {}
    violated: set[str] = set()
    for rule_id, status, unverified_violation in verdicts:
        if unverified_violation:
            violated.add(rule_id)
        prev = per_rule.get(rule_id)
        if prev is None or priority[status] > priority[prev]:
            per_rule[rule_id] = status
    counts = {"pass": 0, "fail": 0, "needs_data": 0, "not_applicable": 0}
    for status in per_rule.values():
        counts[status] += 1
    counts["unverifiedViolations"] = sum(per_rule[rule_id] == "needs_data" for rule_id in violated)
    return counts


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
    counts = count_rules_by_status((f.ruleId, f.status, bool(f.provenance and f.provenance.unverifiedViolation)) for f in findings)

    summary = ValidationSummary(
        totalRules=total_rules if total_rules is not None else len({f.ruleId for f in findings}),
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
