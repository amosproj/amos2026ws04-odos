"""Stage 5 (S4): Deterministic pySHACL executor & dual PDF/RDF provenance report builder.

Executes SHACL / SHACL-SPARQL shapes against 100% of the unmodified Digital Twin
`rdflib.Graph` (never cached entity values) and emits `ValidationReport` JSON
aligned with `frontend/src/demo/RuleValidationResults.tsx`.

A run without violations is a `pass` only when a person approved the shape, pySHACL
completed, and every target had the data the shape reads (`completeness`). Everything
else is `needs_data` with the reasons in the provenance. Violations are always reported.
"""

from __future__ import annotations

from typing import Any

import pyshacl
from rdflib import Graph, Namespace, RDF, URIRef
from rdflib.query import ResultRow

from odos.validation.shacl.completeness import Completeness, check_completeness
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shared.models import (
    CacheStatus,
    FindingProvenance,
    UndecidedReason,
    ValidationFinding,
    ValidationStatus,
)
from odos.validation.shared.report import extract_rule_provenance

SH = Namespace("http://www.w3.org/ns/shacl#")
MAX_LISTED_ENTITIES = 500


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


def _open_points(completeness: Completeness, target_count: int) -> tuple[list[UndecidedReason], str]:
    """The reasons and one sentence per point that a run without violations leaves open."""
    reasons: list[UndecidedReason] = []
    sentences: list[str] = []
    for reason, what in (("missing_value", "lack a value the shape reads"), ("unusable_value", "have a value that cannot be compared")):
        found = {iri: detail for iri, (r, detail) in completeness.undecided.items() if r == reason}
        if found:
            reasons.append(reason)  # type: ignore[arg-type]
            details = f" ({', '.join(sorted(set(found.values()))[:3])})" if reason == "missing_value" else ""
            sentences.append(f"{len(found)} of {target_count} objects {what}{details}.")
    if completeness.not_evaluated:
        reasons.append("not_evaluated")
        sentences.append("Not everything was evaluated: " + "; ".join(completeness.not_evaluated) + ".")
    return reasons, " ".join(sentences)


def execute_shacl_for_rule(
    data_graph: Graph,
    shacl_turtle: str,
    rule: dict[str, Any],
    *,
    shape_id: str | None = None,
    cache_status: CacheStatus | None = None,
    shape_verified: bool = False,
) -> list[ValidationFinding]:
    """Run `pyshacl.validate` on the full Twin graph for one rule and return dual-provenance findings.

    Never raises for a bad shape: one rule must not end the run of the others. `shape_verified`: a person approved the
    shape (`CachedShape.verified`); without it the best result is `needs_data`."""
    rule_id = str(rule.get("id") or "unknown-rule")
    title = str((rule.get("classification") or {}).get("summary") or rule.get("text") or rule.get("title") or rule_id)
    citation, pdf_pages, element_ids = extract_rule_provenance(rule)
    expected = _expected_summary(rule)

    def finding(suffix: str, status: ValidationStatus, explanation: str, *, observed: str | None = None,
                **provenance: Any) -> ValidationFinding:
        return ValidationFinding(
            id=f"finding-{rule_id}-{suffix}",
            ruleId=rule_id,
            title=title,
            citation=citation,
            status=status,
            explanation=explanation,
            observed=observed,
            expected=expected,
            provenance=FindingProvenance(
                pdfPages=pdf_pages,
                elementIds=element_ids,
                shapeId=shape_id,
                cacheStatus=cache_status,
                **provenance,
            ),
        )

    shape_graph = Graph()
    try:
        shape_graph.parse(data=shacl_turtle, format="turtle")
    except Exception as exc:
        return [finding("parse-error", "needs_data", f"SHACL shape could not be parsed: {exc}", targetCount=0)]

    refused = refused_constructs(shape_graph)
    if refused:
        return [
            finding(
                "refused",
                "needs_data",
                f"The SHACL shape was not run: {'; '.join(refused)}.",
                shaclTurtle=shacl_turtle,
                undecidedReasons=["refused_shape"],
            )
        ]

    target_iris = find_shape_targets(data_graph, shape_graph)
    target_count = len(target_iris)
    if target_count == 0:
        return [
            finding(
                "no-targets",
                "needs_data",
                "Anti-vacuous-pass guard: SHACL shape matched 0 target entities in this Digital Twin.",
                targetCount=0,
            )
        ]

    failure: str | None = None
    conforms, results = False, []
    try:
        conforms, results_graph, results_text = pyshacl.validate(
            data_graph=data_graph,
            shacl_graph=shape_graph,
            inference="none",
            abort_on_first=False,
            meta_shacl=False,
            advanced=True,
        )
        if isinstance(results_graph, Graph):
            results = list(results_graph.subjects(RDF.type, SH.ValidationResult))
            if not conforms and not results:
                failure = "pySHACL reported non-conformance without naming a violation"
        else:  # pySHACL returns some failures instead of raising them
            failure = str(results_text)
    except Exception as exc:
        failure = f"{type(exc).__name__}: {exc}"
    if failure is not None:
        return [
            finding(
                "execution-failed",
                "needs_data",
                f"The SHACL shape could not be executed, so the rule was not checked: {failure}",
                shaclTurtle=shacl_turtle,
                shapeVerified=shape_verified,
                undecidedReasons=["execution_failed"],
            )
        ]

    # With violations and an unreviewed shape nothing depends on the check: no object is reported as compliant.
    completeness = check_completeness(data_graph, shape_graph) if conforms or shape_verified else Completeness()
    reasons, open_points = _open_points(completeness, target_count)
    if not shape_verified:
        reasons.insert(0, "unverified_shape")
    run_provenance: dict[str, Any] = {
        "targetCount": target_count,
        "matchedEntityIris": target_iris[:MAX_LISTED_ENTITIES],
        "shaclTurtle": shacl_turtle,
        "shapeVerified": shape_verified,
        "undecidedReasons": reasons,
        # in the order of the targets, so that every listed target that stayed undecided is listed here too
        "undecidedEntityIris": [iri for iri in target_iris if iri in completeness.undecided][:MAX_LISTED_ENTITIES],
    }

    if conforms and not reasons:
        entities = "entity" if target_count == 1 else "entities"
        return [
            finding(
                "pass",
                "pass",
                f"All {target_count} matched Digital Twin {entities} satisfied the SHACL constraint.",
                **run_provenance,
            )
        ]
    if conforms:
        explanation = "No violation found, but compliance is not confirmed."
        if not shape_verified:
            explanation = "No violation found, but compliance is not confirmed: no person has reviewed the generated SHACL shape."
        return [finding("undecided", "needs_data", f"{explanation} {open_points}".strip(), **run_provenance)]

    findings: list[ValidationFinding] = []
    for idx, res in enumerate(results, start=1):
        focus = results_graph.value(res, SH.focusNode)
        path = results_graph.value(res, SH.resultPath)
        val = results_graph.value(res, SH.value)
        msg = results_graph.value(res, SH.resultMessage)
        focus_str = str(focus) if focus is not None else None
        short_focus = (
            focus_str.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
            if isinstance(focus, URIRef) and focus_str
            else f"entity-{idx}"
        )
        findings.append(
            finding(
                f"{short_focus}-{idx}",
                "fail",
                str(msg) if msg is not None else "Digital Twin entity violated SHACL constraint.",
                observed=str(val) if val is not None else None,
                focusNodeIri=focus_str,
                resultPath=str(path) if path is not None else None,
                **(run_provenance if idx == 1 else {"targetCount": target_count}),
            )
        )
    return findings
