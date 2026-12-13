"""Rule JSON 3.0 context shared by mapping, prompting, caching and execution.

Use ODOS's existing dependency resolver rather than translating 3.0 back to
2.0 (which would discard scopes, modalities and derogations).
"""
from __future__ import annotations

from typing import Any

from odos.rule_json import model, review


def rule_context(ruleset: dict, rule: dict, ctx: review.Context) -> dict:
    """Collect the transitive vocabulary and legal dependencies for one rule."""
    payload = review.dependency_payload(ruleset, rule["id"], context=ctx)
    return {
        "schemaVersion": "3.0",
        "document": ruleset["document"],
        **{k: payload[k] for k in ("facts", "entities", "scopes", "missing", "targets")},
        # Unlike the review hash payload, prompts need the actual definition text.
        "rules": {rid: ctx.by_id[rid] for rid in payload["rules"]},
        # Do not silently ignore a derogation whose target could not be resolved.
        "unresolvedDerogations": [
            r.derogation for r in ctx.targets.resolutions
            if r.status in ("ambiguous", "unresolved") and (r.rule is None or r.rule == rule["id"])
        ],
    }


def prompt_rule(rule: dict, context: dict | None) -> dict:
    """One version-aware payload for both SHACL synthesis and AI review."""
    if context is not None:
        return {**context, "rule": rule}
    return {
        "id": rule.get("id"), "citation": (rule.get("source") or {}).get("citation"),
        **{k: rule.get(k) for k in (
            "classification", "applicability", "requirements", "requirementExpression", "exceptions"
        )},
    }


def query_v3(rule: dict, context: dict) -> str:
    """Include fact labels, units, scoped conditions and definitions in RAG search."""
    # The context contains only reachable declarations, not the complete document.
    parts = [rule.get("text", ""), rule.get("title", ""), rule.get("subject", "")]
    for name, decl in context["entities"].items():
        parts += [name, (decl or {}).get("label", "")]
    for name, decl in context["facts"].items():
        parts += [name, (decl or {}).get("label", ""), (decl or {}).get("unit", "")]
    for dependency in context["rules"].values():
        parts += [dependency.get("defines", ""), dependency.get("text", "")]
    for scope in context["scopes"].values():
        if scope:
            parts += [scope.get("text", ""), scope.get("subject", "")]
    return " ".join(p for p in parts if isinstance(p, str))


def automatic_comparison(rule: dict, context: dict) -> tuple[str, str, Any] | None:
    """Return a direct scalar comparison eligible for the conservative executor.

    Advanced shapes may be generated and reviewed, but no automatic verdict is
    issued until their per-object applicability and evidence coverage can be
    established. This avoids treating an empty SPARQL binding as compliance.
    """
    if (rule.get("type") != "requirement" or rule.get("modality") not in ("must", "must_not")
            or not rule.get("subject") or "when" in rule or rule.get("exceptions")
            or context["rules"] or context["missing"] or context["unresolvedDerogations"]
            or context.get("reviewFindings") or (rule.get("review") or {}).get("ambiguities")
            or any(s and model.scope_restricts(s) for s in context["scopes"].values())):
        return None
    expr = rule.get("require")
    if not isinstance(expr, dict):
        return None
    if "fact" in expr:
        op, lhs, rhs = "==", expr, True
    else:
        args = expr.get("args", [])
        if len(args) != 2 or expr.get("op") not in (">=", ">", "<=", "<", "==", "!="):
            return None
        op, (lhs, rhs) = expr["op"], args
    if not isinstance(lhs, dict) or "fact" not in lhs:
        return None
    name = lhs["fact"]
    decl = context["facts"].get(name)
    # Only a direct property of the subject (or its supertype), not a relation path.
    if not decl or name.count(".") != 1 or not model.is_a(context["entities"], rule["subject"], name.split(".")[0]):
        return None
    typ = decl["type"]
    if typ == "quantity":
        if not isinstance(rhs, dict) or rhs.get("unit") != decl.get("unit"):
            return None
        rhs = rhs.get("value")
    elif typ not in ("number", "integer", "boolean", "text", "enum"):
        return None
    if not isinstance(rhs, (str, int, float, bool)):
        return None
    if rule["modality"] == "must_not":
        op = {">=": "<", ">": "<=", "<=": ">", "<": ">=", "==": "!=", "!=": "=="}[op]
    # SHACL Core constraints below support these comparisons without custom code.
    if op == "!=" or (op != "==" and (not isinstance(rhs, (int, float)) or isinstance(rhs, bool))):
        return None
    return name, op, rhs
