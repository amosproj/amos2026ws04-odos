"""Digital Twin Explorer snapshot builder for entity-level compliance inspection.

Builds a compact JSON index of Digital Twin entities, their RDF properties, and
every rule check (pass/fail/needs_data/not_applicable) that evaluated each entity — enabling bidirectional
navigation between Rule Validation Results and individual Digital Twin nodes.
"""

from __future__ import annotations

from typing import Any

from rdflib import Graph, Literal, RDF, RDFS, URIRef


def _short_iri(val: str) -> str:
    if "#" in val:
        return val.rsplit("#", 1)[-1]
    if "/" in val:
        return val.rsplit("/", 1)[-1]
    return val


def _compact_pred(graph: Graph, pred: Any) -> str:
    try:
        return graph.namespace_manager.qname(pred)
    except Exception:
        return _short_iri(str(pred))


def _format_obj(graph: Graph, obj: Any) -> str:
    if isinstance(obj, Literal):
        text = str(obj)
        if len(text) > 140:
            return text[:137] + "..."
        return text
    return _short_iri(str(obj))


def object_status(checks: list[dict[str, Any]]) -> dict[str, Any]:
    """The status of a twin object: the most severe of its checks, and whether an unverified shape reported a violation."""
    found = {c["status"] for c in checks}
    return {
        "status": next((s for s in ("fail", "needs_data", "pass", "not_applicable") if s in found), "unchecked"),
        "unverifiedViolation": any(c.get("unverifiedViolation") for c in checks),
    }


def build_twin_explorer_snapshot(
    twin_graph: Graph,
    report_dict: dict[str, Any],
    *,
    max_entities: int = 600,
) -> dict[str, Any]:
    """Extract an entity-indexed Digital Twin explorer snapshot linked to `report_dict`."""
    findings: list[dict[str, Any]] = report_dict.get("findings") or []

    # Map: entity_iri -> list of rule check dicts
    checks_by_entity: dict[str, list[dict[str, Any]]] = {}
    # Track rule-level metadata & failed entities per rule
    rule_failed_iris: dict[str, set[str]] = {}
    rule_meta: dict[str, dict[str, Any]] = {}
    rule_targets: dict[str, list[str]] = {}
    rule_open: dict[str, tuple[bool, set[str], str]] = {}  # nothing confirmed at all, undecided objects, explanation
    rule_outside: dict[str, set[str]] = {}  # objects the rule does not apply to

    for f in findings:
        rid = str(f.get("ruleId") or f.get("id") or "")
        if not rid:
            continue
        status = str(f.get("status") or "")
        prov = f.get("provenance") or {}
        if rid not in rule_meta:
            rule_meta[rid] = {
                "ruleId": rid,
                "title": str(f.get("title") or ""),
                "citation": f.get("citation"),
                "expected": f.get("expected"),
                "passCount": 0,
                "failCount": 0,
                "openCount": 0,
                "notApplicableCount": 0,
            }

        matched_iris = prov.get("matchedEntityIris") or []
        if matched_iris and rid not in rule_targets:
            rule_targets[rid] = [str(x) for x in matched_iris]
            rule_outside[rid] = {str(x) for x in prov.get("notApplicableEntityIris") or []}
            reasons = set(prov.get("undecidedReasons") or [])
            rule_open[rid] = (
                (status == "needs_data" and not prov.get("undecidedEntityIris") and not prov.get("unverifiedViolation"))
                or bool(reasons & {"unverified_shape", "not_evaluated", "execution_failed", "refused_shape"}),
                {str(x) for x in prov.get("undecidedEntityIris") or []},
                "The generated SHACL shape reported no violation here, but it has not been verified."
                if "unverified_shape" in reasons else "The data of this object did not allow a decision.",
            )

        focus_iri = prov.get("focusNodeIri")
        unverified = status == "needs_data" and bool(prov.get("unverifiedViolation"))
        if (status == "fail" or unverified) and focus_iri:
            iri = str(focus_iri)
            rule_failed_iris.setdefault(rid, set()).add(iri)
            checks_by_entity.setdefault(iri, []).append(
                {
                    "ruleId": rid,
                    "title": str(f.get("title") or ""),
                    "citation": f.get("citation"),
                    "status": status,
                    "unverifiedViolation": unverified,
                    "observed": f.get("observed"),
                    "expected": f.get("expected"),
                    "resultPath": _short_iri(str(prov.get("resultPath"))) if prov.get("resultPath") else None,
                    "explanation": str(f.get("explanation") or ""),
                }
            )
            rule_meta[rid]["openCount" if unverified else "failCount"] += 1

    # Every matched target entity that did not fail: "pass" only where the run confirmed it, else "needs_data"
    for rid, target_iris in rule_targets.items():
        failed_set = rule_failed_iris.get(rid, set())
        meta = rule_meta[rid]
        all_open, open_iris, open_text = rule_open[rid]
        for iri in target_iris:
            if iri in failed_set:
                continue
            if not all_open and iri in rule_outside[rid]:
                checks_by_entity.setdefault(iri, []).append(
                    {"ruleId": rid, "title": meta["title"], "citation": meta["citation"], "status": "not_applicable", "observed": None,
                     "expected": meta["expected"], "resultPath": None, "explanation": "The rule does not apply to this object."})
                meta["notApplicableCount"] += 1
                continue
            confirmed = not all_open and iri not in open_iris
            checks_by_entity.setdefault(iri, []).append(
                {
                    "ruleId": rid,
                    "title": meta["title"],
                    "citation": meta["citation"],
                    "status": "pass" if confirmed else "needs_data",
                    "observed": None,
                    "expected": meta["expected"],
                    "resultPath": None,
                    "explanation": "Satisfied the SHACL compliance constraint." if confirmed else open_text,
                }
            )
            meta["passCount" if confirmed else "openCount"] += 1

    # Prioritize all checked entities first, then fill remaining slots with core building entities
    selected_iris: list[str] = list(checks_by_entity.keys())
    selected_set = set(selected_iris)

    if len(selected_iris) < max_entities:
        for subj, _, cls in twin_graph.triples((None, RDF.type, None)):
            if not isinstance(subj, URIRef):
                continue
            cls_short = _short_iri(str(cls)).lower()
            if any(
                skip in cls_short
                for skip in ("sensor", "observation", "observable", "property", "ontology", "mullion", "panel")
            ):
                continue
            s_iri = str(subj)
            if s_iri not in selected_set:
                selected_set.add(s_iri)
                selected_iris.append(s_iri)
                if len(selected_iris) >= max_entities:
                    break

    entities: list[dict[str, Any]] = []
    class_counts: dict[str, int] = {}

    for iri in selected_iris[:max_entities]:
        node = URIRef(iri)
        types = [_compact_pred(twin_graph, o) for _, _, o in twin_graph.triples((node, RDF.type, None))]
        # Prefer the most specific non-Element class
        primary_class = next(
            (t for t in types if not t.endswith(":Element") and t != "Element" and "NamedIndividual" not in t),
            types[0] if types else "Entity",
        )
        class_counts[primary_class] = class_counts.get(primary_class, 0) + 1

        props_list: list[dict[str, str]] = []
        label: str | None = None
        for _, p, o in twin_graph.triples((node, None, None)):
            if p == RDF.type:
                continue
            pkey = _compact_pred(twin_graph, p)
            pval = _format_obj(twin_graph, o)
            if p == RDFS.label or pkey.endswith(":name") or pkey.endswith(":longName") or pkey.endswith(":reference"):
                if label is None and pval:
                    label = pval
            props_list.append({"key": pkey, "value": pval})

        props_list.sort(key=lambda x: x["key"])
        checks = checks_by_entity.get(iri, [])

        entities.append(
            {
                "iri": iri,
                "shortId": _short_iri(iri),
                "label": label or _short_iri(iri),
                "classLabel": primary_class,
                **object_status(checks),
                "properties": props_list[:80],
                "ruleChecks": checks,
            }
        )

    # Sort: failed entities first, then undecided (possible violations before the others), passed, not applicable, unchecked
    status_order = {"fail": 0, "needs_data": 1, "pass": 2, "not_applicable": 3, "unchecked": 4}
    entities.sort(key=lambda e: (status_order.get(e["status"], 9), not e["unverifiedViolation"], e["classLabel"], e["label"]))

    checked_rules = [
        m for m in rule_meta.values() if m["passCount"] or m["failCount"] or m["openCount"] or m["notApplicableCount"]
    ]

    return {
        "twinName": report_dict.get("twinName", ""),
        "ruleSourceName": report_dict.get("ruleSourceName", ""),
        "totalEntities": len(entities),
        "classes": [
            {"classLabel": k, "count": v}
            for k, v in sorted(class_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "checkedRules": checked_rules,
        "entities": entities,
    }
