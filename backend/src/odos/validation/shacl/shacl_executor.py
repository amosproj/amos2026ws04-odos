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

from odos.validation.shared.models import (
    CacheStatus,
    FindingProvenance,
    ValidationFinding,
)
from odos.validation.shared.report import extract_rule_provenance

SH = Namespace("http://www.w3.org/ns/shacl#")


def _format_v3_arg(arg: Any) -> str:
    if isinstance(arg, dict):
        if "fact" in arg:
            return str(arg["fact"])
        if "value" in arg:
            unit = arg.get("unit") or ""
            return f"{arg['value']} {unit}".strip()
        if "op" in arg:
            return _format_v3_expr(arg) or str(arg["op"])
    return str(arg)


def _format_v3_expr(expr: Any) -> str | None:
    if not isinstance(expr, dict):
        return None
    op = expr.get("op")
    args = expr.get("args")
    if isinstance(op, str) and isinstance(args, list):
        if op in ("==", "!=", "<", "<=", ">", ">=") and len(args) == 2:
            return f"{_format_v3_arg(args[0])} {op} {_format_v3_arg(args[1])}"
        if op == "between" and len(args) == 3:
            return f"{_format_v3_arg(args[0])} <= {_format_v3_arg(args[1])} <= {_format_v3_arg(args[2])}"
        if op in ("all", "any", "none") and "over" in expr and args:
            inner = _format_v3_expr(args[0])
            return f"{op}({expr['over']}): {inner}" if inner else f"{op}({expr['over']})"
    if "fact" in expr:
        return str(expr["fact"])
    return None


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
    require = rule.get("require")
    if isinstance(require, dict):
        formatted = _format_v3_expr(require)
        if formatted:
            modality = rule.get("modality")
            return f"NOT ({formatted})" if modality == "must_not" else formatted
    return None


def find_shape_targets(data_graph: Graph, shape_graph: Graph) -> list[str]:
    """Return sorted distinct focus-node IRIs matched by a SHACL shape graph."""
    matched: set[str] = set()

    for _, _, target_cls in shape_graph.triples((None, SH.targetClass, None)):
        for node in data_graph.subjects(RDF.type, target_cls):
            matched.add(str(node))

    for _, _, target_node in shape_graph.triples((None, SH.targetNode, None)):
        if (target_node, None, None) in data_graph or (None, None, target_node) in data_graph:
            matched.add(str(target_node))

    for _, _, pred in shape_graph.triples((None, SH.targetSubjectsOf, None)):
        for subj in data_graph.subjects(pred, None):
            matched.add(str(subj))

    for _, _, pred in shape_graph.triples((None, SH.targetObjectsOf, None)):
        for obj in data_graph.objects(None, pred):
            matched.add(str(obj))

    # Support SHACL-AF SPARQLTarget (`sh:target [ a sh:SPARQLTarget ; sh:select "..." ]`).
    for _, _, target_bnode in shape_graph.triples((None, SH.target, None)):
        for _, _, select_q in shape_graph.triples((target_bnode, SH.select, None)):
            try:
                for row in data_graph.query(str(select_q)):
                    if isinstance(row, (tuple, ResultRow)) and len(row) > 0:
                        matched.add(str(row[0]))
            except Exception:
                continue

    return sorted(matched)


def count_shape_targets(data_graph: Graph, shape_graph: Graph) -> int:
    """Count distinct focus nodes matched by a SHACL shape graph (anti-vacuous-pass guard)."""
    return len(find_shape_targets(data_graph, shape_graph))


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
    title = str((rule.get("classification") or {}).get("summary") or rule.get("text") or rule.get("title") or rule_id)
    citation, pdf_pages, element_ids = extract_rule_provenance(rule)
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

    target_iris = find_shape_targets(data_graph, shape_graph)
    target_count = len(target_iris)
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
        advanced=True,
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
                    matchedEntityIris=target_iris[:500],
                    shaclTurtle=shacl_turtle,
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
                    matchedEntityIris=target_iris[:500] if idx == 1 else [],
                    shaclTurtle=shacl_turtle if idx == 1 else None,
                ),
            )
        )

    return findings
