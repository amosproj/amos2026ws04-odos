"""Stage 5 (S4): Deterministic pySHACL executor & dual PDF/RDF provenance report builder.

Executes verified SHACL / SHACL-SPARQL shapes against 100% of the unmodified
Digital Twin `rdflib.Graph` (never cached entity values), guards against silent
zero-target vacuous passes, and emits `ValidationReport` JSON aligned with
`frontend/src/demo/RuleValidationResults.tsx`.
"""

from __future__ import annotations

from typing import Any

import pyshacl
from rdflib import Graph, Namespace, RDF, URIRef
from rdflib.query import ResultRow

from odos.validation.models import (
    CacheStatus,
    FindingProvenance,
    ValidationFinding,
    ValidationReport,
    ValidationSummary,
)

SH = Namespace("http://www.w3.org/ns/shacl#")


def _extract_rule_provenance(rule: dict[str, Any]) -> tuple[str | None, list[int], list[str]]:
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


def _expected_summary(rule: dict[str, Any]) -> str | None:
    reqs = rule.get("requirements")
    if isinstance(reqs, list) and reqs:
        r0 = reqs[0]
        if isinstance(r0, dict):
            op = r0.get("operator")
            val = r0.get("value")
            unit = r0.get("unit") or ""
            fact = r0.get("fact") or ""
            if op is not None and val is not None:
                return f"{fact} {op} {val} {unit}".strip()
            if val is not None:
                return f"{fact} = {val} {unit}".strip()
    return None


def count_shape_targets(data_graph: Graph, shape_graph: Graph) -> int:
    """Count distinct focus nodes matched by a SHACL shape graph (anti-vacuous-pass guard)."""
    matched: set[Any] = set()

    for _, _, target_cls in shape_graph.triples((None, SH.targetClass, None)):
        for node in data_graph.subjects(RDF.type, target_cls):
            matched.add(node)

    for _, _, target_node in shape_graph.triples((None, SH.targetNode, None)):
        if (target_node, None, None) in data_graph or (None, None, target_node) in data_graph:
            matched.add(target_node)

    for _, _, pred in shape_graph.triples((None, SH.targetSubjectsOf, None)):
        for subj in data_graph.subjects(pred, None):
            matched.add(subj)

    for _, _, pred in shape_graph.triples((None, SH.targetObjectsOf, None)):
        for obj in data_graph.objects(None, pred):
            matched.add(obj)

    # Support SHACL-AF SPARQLTarget (`sh:target [ a sh:SPARQLTarget ; sh:select "..." ]`).
    for _, _, target_bnode in shape_graph.triples((None, SH.target, None)):
        for _, _, select_q in shape_graph.triples((target_bnode, SH.select, None)):
            try:
                for row in data_graph.query(str(select_q)):
                    if isinstance(row, (tuple, ResultRow)) and len(row) > 0:
                        matched.add(row[0])
            except Exception:
                continue

    return len(matched)


def execute_shacl_for_rule(
    data_graph: Graph,
    shacl_turtle: str,
    rule: dict[str, Any],
    *,
    shape_id: str | None = None,
    cache_status: CacheStatus | None = None,
) -> list[ValidationFinding]:
    """Run `pyshacl.validate` on the full Twin graph for one rule and return dual-provenance findings."""
    rule_id = str(rule.get("id") or "unknown-rule")
    title = str((rule.get("classification") or {}).get("summary") or rule_id)
    citation, pdf_pages, element_ids = _extract_rule_provenance(rule)
    expected = _expected_summary(rule)

    shape_graph = Graph()
    try:
        shape_graph.parse(data=shacl_turtle, format="turtle")
    except Exception as exc:
        return [
            ValidationFinding(
                id=f"finding-{rule_id}-parse-error",
                ruleId=rule_id,
                title=title,
                citation=citation,
                status="needs_data",
                explanation=f"SHACL shape could not be parsed: {exc}",
                expected=expected,
                provenance=FindingProvenance(
                    pdfPages=pdf_pages,
                    elementIds=element_ids,
                    shapeId=shape_id,
                    cacheStatus=cache_status,
                    targetCount=0,
                ),
            )
        ]

    target_count = count_shape_targets(data_graph, shape_graph)
    if target_count == 0:
        return [
            ValidationFinding(
                id=f"finding-{rule_id}-no-targets",
                ruleId=rule_id,
                title=title,
                citation=citation,
                status="needs_data",
                explanation="Anti-vacuous-pass guard: SHACL shape matched 0 target entities in this Digital Twin.",
                expected=expected,
                provenance=FindingProvenance(
                    pdfPages=pdf_pages,
                    elementIds=element_ids,
                    shapeId=shape_id,
                    cacheStatus=cache_status,
                    targetCount=0,
                ),
            )
        ]

    conforms, results_graph, _ = pyshacl.validate(
        data_graph=data_graph,
        shacl_graph=shape_graph,
        inference="none",
        abort_on_first=False,
        meta_shacl=False,
    )

    if conforms:
        return [
            ValidationFinding(
                id=f"finding-{rule_id}-pass",
                ruleId=rule_id,
                title=title,
                citation=citation,
                status="pass",
                explanation=f"All {target_count} matched Digital Twin entit{'y' if target_count == 1 else 'ies'} satisfied the SHACL constraint.",
                expected=expected,
                provenance=FindingProvenance(
                    pdfPages=pdf_pages,
                    elementIds=element_ids,
                    shapeId=shape_id,
                    cacheStatus=cache_status,
                    targetCount=target_count,
                ),
            )
        ]

    findings: list[ValidationFinding] = []
    for idx, res in enumerate(results_graph.subjects(RDF.type, SH.ValidationResult), start=1):
        focus = results_graph.value(res, SH.focusNode)
        path = results_graph.value(res, SH.resultPath)
        val = results_graph.value(res, SH.value)
        msg = results_graph.value(res, SH.resultMessage)

        focus_str = str(focus) if focus is not None else None
        path_str = str(path) if path is not None else None
        val_str = str(val) if val is not None else None
        msg_str = str(msg) if msg is not None else "Digital Twin entity violated SHACL constraint."

        short_focus = (
            focus_str.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
            if isinstance(focus, URIRef) and focus_str
            else f"entity-{idx}"
        )
        findings.append(
            ValidationFinding(
                id=f"finding-{rule_id}-{short_focus}-{idx}",
                ruleId=rule_id,
                title=title,
                citation=citation,
                status="fail",
                explanation=msg_str,
                observed=val_str,
                expected=expected,
                provenance=FindingProvenance(
                    pdfPages=pdf_pages,
                    elementIds=element_ids,
                    focusNodeIri=focus_str,
                    resultPath=path_str,
                    shapeId=shape_id,
                    cacheStatus=cache_status,
                    targetCount=target_count,
                ),
            )
        )

    return findings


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
