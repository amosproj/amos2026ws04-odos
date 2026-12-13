"""The export plan: the one answer to "what will the approved export contain, what not, and why".

The review state (what the reviewer is told) and the approved export (what is written) both take it from here, so the
page never announces an export the server then refuses, and nothing is left out without being named.

- Candidates are the accepted rules (a stale decision is not an acceptance) that are valid in their rule set, whose
  governing scopes are accepted and valid, and, for a derogation, whose target resolves.
- The plan keeps the largest subset of the candidates in which every rule has what it needs (`review.Needs`,
  `review.consistent_subset`) and which passes the export's own final check (`review.export`). A rule that final check
  names is left out and the subset is computed again; a problem of the rule set as a whole blocks the export.
- `excluded` lists every accepted rule the export leaves out, with each reason (`REASONS`) and the rules or scopes it
  is ultimately waiting for (`rootCauses`).
- `status`:
  - `none`: no rule is accepted (the export is empty, as before);
  - `complete`: every accepted rule is exported (exactly the export ODOS made before the plan existed);
  - `partial`: some accepted rules are left out; the export is made only when the reviewer acknowledges exactly this
    plan (`sha256`), never silently;
  - `blocked`: nothing can be exported, or the rule set itself has a problem.

Derogations (the conservative policy). A requirement is never exported without a derogation that changes it: an
exception the law makes must not disappear from the export, which would make the requirement stricter than the law.
- A derogation rejected as incorrectly extracted (`extraction_error`, the default and what every earlier rejection
  means) states an exception that still applies, only wrongly: the requirements it changes are left out
  (`derogation_rejected`, root cause the derogation) until it is corrected (edited and accepted) or a reviewer decides
  that the exception does not apply.
- A derogation a reviewer decided does not apply (`not_applicable`, with a reason; `waived`) is left out, and the
  requirements it changes are exported without it; `omittedDerogations` names each case with the decision.
- A derogation is exported only with at least one requirement it changes, and only if it changes in the export exactly
  what it changes in the rule set (`review.export`).
Requirements no derogation reaches are not affected. Pending and rejected rules are never exported. Nothing here reads
or writes the database."""

from __future__ import annotations

from dataclasses import dataclass, field

from odos.rule_json import review as review3
from odos.rule_json.model import ParentOf, default_parent

PLAN_VERSION = 2  # 2: a rejected derogation is no longer waived unless it was rejected as not applicable

# Why an accepted rule is not in the export.
REASONS = {
    "invalid": "the rule is not valid Rule JSON 3.0 in its rule set",
    "scope_not_accepted": "a scope that decides where the rule applies is not accepted (or not valid)",
    "derogation_target": "the derogation's target is ambiguous or unresolved",
    "dependency_not_accepted": "it needs a rule that is not accepted (pending)",
    "dependency_stale": "it needs a rule whose decision went stale (the rule or what it depends on changed)",
    "dependency_rejected": "it needs a rule that was rejected",
    "derogation_rejected": ("an exception (derogation) that changes it was rejected as incorrectly extracted: the exception "
                            "still applies, so the requirement is not exported without it"),
    "dependency_missing": "it needs a rule the rule set does not contain",
    "dependency_excluded": "it needs an accepted rule that is itself left out",
    "no_exported_target": "the derogation changes no rule that is exported",
    "export_check": "the final check of the export found a problem with it",
    "rule_set": "the rule set itself has a problem, so nothing is exported",
}


@dataclass
class ExportPlan:
    status: str
    extraction_id: str
    accepted: list[str]
    exportable: list[str]
    excluded: list[dict]
    omitted_derogations: list[dict] = field(default_factory=list)
    projected_derogations: list[dict] = field(default_factory=list)
    set_issues: list[str] = field(default_factory=list)
    export_issues: list[dict] = field(default_factory=list)
    scope_blockers: list[dict] = field(default_factory=list)
    built: dict | None = None
    sha256: str = ""
    message: str = ""

    @property
    def ready(self) -> bool:
        """The export can be made as it is: every accepted rule is in it, without an acknowledgement."""
        return self.status == "complete"

    @property
    def needs_acknowledgement(self) -> bool:
        return self.status == "partial"

    def summary(self) -> dict:
        """What the review state shows (`export`): the plan, not a second computation of it."""
        return {"status": self.status, "ready": self.ready, "needsAcknowledgement": self.needs_acknowledgement,
                "planSha256": self.sha256, "message": self.message,
                "acceptedCount": len(self.accepted), "exportableCount": len(self.exportable),
                "exportable": self.exportable, "excluded": self.excluded,
                "omittedDerogations": self.omitted_derogations, "projectedDerogations": self.projected_derogations,
                "exportIssues": self.export_issues}

    def coverage(self, acknowledged: bool) -> dict:
        """What the export says about itself (`_generation.review.coverage`), so that every consumer can tell a
        partial rule set from a complete one."""
        return {"status": self.status if self.status in ("complete", "partial") else "complete",
                "acceptedRules": len(self.accepted), "exportedRules": len(self.exportable),
                "excludedRules": [{"id": e["id"], "reasons": sorted({r["code"] for r in e["reasons"]}),
                                   "rootCauses": e["rootCauses"]} for e in self.excluded],
                "planSha256": self.sha256, "acknowledged": acknowledged}

    def problems(self) -> list[dict]:
        """The plan as the list of `{id, issues}` the export has always refused with: the excluded rules (a scope that
        is not accepted is named once, as `scope:<id>`), then problems of the rule set and of the final check."""
        out: list[dict] = []
        scopes = {r["scope"] for e in self.excluded for r in e["reasons"] if r["code"] == "scope_not_accepted"}
        for e in self.excluded:
            issues = [i for r in e["reasons"] if r["code"] not in ("scope_not_accepted", "rule_set")
                      for i in r.get("issues") or [r["message"]]]
            if issues:
                out.append({"id": e["id"], "issues": issues})
        out += [b for b in self.scope_blockers if b["id"] in scopes]
        if self.set_issues:
            out.append({"id": "(rule set)", "issues": self.set_issues})
        out += self.export_issues
        return out


def plan(ruleset: dict, entries: dict[str, dict], records: dict[str, dict], *, extraction_id: str,
         scope_blocks: dict[str, list[tuple[str, str]]] | None = None, scope_blockers: list[dict] | None = None,
         set_issues: list[str] | None = None, parent_of: ParentOf = default_parent, legal: dict | None = None,
         waived: set[str] | frozenset[str] = frozenset(), graph: dict | None = None, hashes: dict[str, str] | None = None) -> ExportPlan:
    """The export plan of the effective `ruleset`.

    `entries`: the review entry of each rule (`state`, `stale`, `staleDecision`, `validity`, `dependencySha256`).
    `records`: the record to export for each accepted, valid rule (with `review.status: approved`).
    `scope_blocks`: rule ID -> (scope key, why) for each scope that governs it and is not accepted and valid.
    `scope_blockers`: those scopes in the export's refusal format. `set_issues`: invalid-logic findings of the rule set.
    `waived`: the derogations a reviewer decided do not apply (rejected as `not_applicable`, decision in force); any
    other rule in it is ignored. `graph` (`review.needs_graph`) and `hashes` (`review.dependency_hashes`) of the same
    rule set, when the caller has them already."""
    scope_blocks = scope_blocks or {}
    set_issues = list(set_issues or [])
    ctx = review3.Context(ruleset, parent_of)
    order = [r["id"] for r in ruleset.get("rules", []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
    order = list(dict.fromkeys(order))
    state = {rid: (entries.get(rid) or {}).get("state", "pending") for rid in order}
    accepted = [rid for rid in order if state[rid] == "accepted"]
    rejected = {rid for rid in order if state[rid] == "rejected"}
    waived = {rid for rid in waived if rid in rejected and (ctx.by_id.get(rid) or {}).get("type") == "derogation"}

    own: dict[str, list[dict]] = {}
    for rid in accepted:
        issues = ((entries[rid].get("validity") or {}).get("issues")) or []
        if issues or rid not in records:
            own.setdefault(rid, []).append({"code": "invalid", "message": REASONS["invalid"], "issues": issues or [REASONS["invalid"]]})
        for key, why in scope_blocks.get(rid, []):
            own.setdefault(rid, []).append({"code": "scope_not_accepted", "scope": key, "message": why})
        if (ctx.by_id.get(rid) or {}).get("type") == "derogation":
            bad = [r for r in ctx.targets.of(rid) if r.status in ("ambiguous", "unresolved")]
            if bad:
                own.setdefault(rid, []).append({"code": "derogation_target", "message": REASONS["derogation_target"],
                                                "issues": [f"its target is {r.status}: {r.reason}" for r in bad]})

    graph = graph if graph is not None else review3.needs_graph(ruleset, parent_of, ctx)
    reverse = review3.dependents(graph)
    checked: dict[str, list[dict]] = {}
    export_issues: list[dict] = []
    built = None
    while True:
        keep, unmet = review3.consistent_subset(set(accepted) - set(own) - set(checked), graph, waived, reverse)
        if set_issues or (accepted and not keep):
            break
        try:
            built = review3.export(ruleset, {rid: records[rid] for rid in keep}, waived, parent_of, legal, hashes=hashes, context=ctx)
            break
        except review3.Incomplete as incomplete:
            named = [p for p in incomplete.problems if p["id"] in keep]
            if not named:
                export_issues = incomplete.problems
                break
            for p in named:
                checked.setdefault(p["id"], []).append({"code": "export_check", "message": REASONS["export_check"], "issues": p["issues"]})

    if set_issues or export_issues or (accepted and not keep):
        exportable: list[str] = []
        built = None
    else:
        exportable = [rid for rid in order if rid in keep]
    excluded = _excluded(accepted, exportable, keep, own, checked, unmet, graph, state, entries, ctx)
    status = ("blocked" if set_issues or export_issues or (accepted and not exportable) else
              "none" if not accepted else "complete" if len(exportable) == len(accepted) else "partial")
    omitted = [{**o, "reviewer": (entries.get(o["derogation"]) or {}).get("reviewer"),
                "justification": (entries.get(o["derogation"]) or {}).get("reason"),
                "decidedAt": (entries.get(o["derogation"]) or {}).get("at")} for o in (built or {}).get("omittedDerogations", [])]
    out = ExportPlan(status=status, extraction_id=extraction_id, accepted=accepted, exportable=exportable, excluded=excluded,
                     omitted_derogations=omitted,
                     projected_derogations=(built or {}).get("projectedDerogations", []),
                     set_issues=set_issues, export_issues=export_issues, scope_blockers=list(scope_blockers or []), built=built)
    out.sha256 = review3.sha256({"v": PLAN_VERSION, "extractionId": extraction_id, "status": status,
                                 "exportable": {rid: (entries.get(rid) or {}).get("dependencySha256") for rid in exportable},
                                 "excluded": [[e["id"], sorted({r["code"] for r in e["reasons"]}), e["rootCauses"]] for e in excluded],
                                 "omitted": out.omitted_derogations})
    out.message = _message(out)
    return out


def _excluded(accepted, exportable, consistent, own, checked, unmet, graph, state, entries, ctx) -> list[dict]:
    kept = set(exportable)
    reasons: dict[str, list[dict]] = {}
    for rid in accepted:
        if rid in kept:
            continue
        if rid in consistent:  # it has all it needs, but the rule set as a whole cannot be exported
            reasons[rid] = [{"code": "rule_set", "message": REASONS["rule_set"], "issues": [REASONS["rule_set"]]}]
            continue
        out = list(own.get(rid, [])) + list(checked.get(rid, []))
        needs = graph.get(rid) or review3.Needs(missing={rid})
        lacking = unmet.get(rid, set()) if rid not in own and rid not in checked else set()
        if lacking and needs.targets and not (needs.targets & kept) and lacking >= needs.targets:
            out.append({"code": "no_exported_target", "message": REASONS["no_exported_target"], "rules": sorted(needs.targets),
                        "issues": [f"changes only rule(s) {', '.join(sorted(needs.targets))}, none of which is exported"]})
            lacking = lacking - needs.targets
        for dep in sorted(lacking):
            code, issue = _dependency(dep, state, entries, ctx, kept, dep in needs.derogations)
            out.append({"code": code, "rule": dep, "message": REASONS[code], "issues": [issue]})
        reasons[rid] = out or [{"code": "export_check", "message": REASONS["export_check"], "issues": [REASONS["export_check"]]}]
    roots: dict[str, list[str]] = {}

    def root(rid: str, seen: frozenset = frozenset()) -> list[str]:
        if rid in roots:
            return roots[rid]
        found: set[str] = set()
        for r in reasons.get(rid, []):
            if r["code"] == "scope_not_accepted":
                found.add(r["scope"])
            elif r["code"] == "rule_set":
                found.add("(rule set)")
            elif r["code"] == "dependency_excluded" and r["rule"] not in seen:
                found |= set(root(r["rule"], seen | {rid}))
            elif r["code"] == "no_exported_target":
                for t in r["rules"]:
                    found |= set(root(t, seen | {rid})) if t in reasons and t not in seen else {t}
            elif "rule" in r:
                found.add(r["rule"])
            else:
                found.add(rid)
        roots[rid] = sorted(found)
        return roots[rid]

    return [{"id": rid, "reasons": reasons[rid], "rootCauses": root(rid)} for rid in accepted if rid in reasons]


def _dependency(dep: str, state: dict, entries: dict, ctx, kept: set[str], derogation: bool = False) -> tuple[str, str]:
    if dep not in ctx.by_id:
        return "dependency_missing", f"depends on rule {dep}, which does not exist"
    entry = entries.get(dep) or {}
    if state.get(dep) == "rejected" and derogation:
        return "derogation_rejected", (f"derogation {dep} changes it and was rejected as incorrectly extracted: the exception "
                                       "still applies. Correct the derogation (edit and accept it), or reject it as not "
                                       "applicable with a justification if the exception does not apply")
    if state.get(dep) == "rejected":
        return "dependency_rejected", f"depends on rule {dep}, which was rejected"
    if state.get(dep) == "accepted":
        return "dependency_excluded", f"depends on rule {dep}, which is accepted but cannot be exported"
    if entry.get("stale"):
        return "dependency_stale", (f"depends on rule {dep}, whose {entry.get('staleDecision') or 'earlier'} decision went stale "
                                    "(it or what it depends on changed): review it again")
    return "dependency_not_accepted", f"depends on rule {dep}, which is not accepted"


def _message(p: ExportPlan) -> str:
    n, m = len(p.exportable), len(p.accepted)
    rules = lambda k: f"{k} accepted rule{'' if k == 1 else 's'}"  # noqa: E731
    if p.status == "none":
        return "No rule has been accepted yet."
    if p.set_issues:
        return f"Nothing can be exported: the rule set itself has {len(p.set_issues)} problem(s) (a declaration or a scope)."
    if p.export_issues:
        return "Nothing can be exported: the final check of the export found a problem of the rule set: " + p.export_issues[0]["issues"][0]
    if p.status == "complete":
        return f"All {rules(m)} will be exported." if m > 1 else "The accepted rule will be exported."
    causes: dict[str, int] = {}
    for e in p.excluded:
        for c in e["rootCauses"]:
            causes[c] = causes.get(c, 0) + 1
    shown = "; ".join(f"{'it' if m == 1 else k} {'is' if k == 1 else 'are'} waiting for {_cause(c, p)}"
                      for c, k in sorted(causes.items(), key=lambda x: (-x[1], x[0]))[:3])
    more = f" (and {len(causes) - 3} more causes)" if len(causes) > 3 else ""
    if p.status == "blocked":
        lead = "The accepted rule cannot be exported" if m == 1 else f"None of the {m} accepted rules can be exported"
        return f"{lead}: {shown}{more}."
    return f"{n} of {rules(m)} will be exported; {m - n} will not: {shown}{more}."


def _cause(cause: str, p: ExportPlan) -> str:
    if cause.startswith(review3.SCOPE_PREFIX):
        return f"scope {cause[len(review3.SCOPE_PREFIX):]}, which is not accepted"
    codes = {r["code"] for e in p.excluded for r in e["reasons"] if r.get("rule") == cause}
    for code, text in (("derogation_rejected", "rejected derogation (exception unresolved)"),
                       ("dependency_rejected", "rejected rule"), ("dependency_stale", "rule (stale decision)"),
                       ("dependency_not_accepted", "pending rule"), ("dependency_missing", "missing rule")):
        if code in codes:
            return f"{text} {cause}"
    own = next((e for e in p.excluded if e["id"] == cause), None)
    if own and any(r["code"] == "invalid" for r in own["reasons"]):
        return f"invalid rule {cause}"
    if own and any(r["code"] == "derogation_target" for r in own["reasons"]):
        return f"derogation {cause}, whose target is unresolved"
    if own and any(r["code"] == "export_check" for r in own["reasons"]):
        return f"rule {cause}, which the export check refuses"
    return f"rule {cause}"


def blocked_by_dependency(ruleset: dict, invalid: set[str], waived: set[str] | frozenset[str] = frozenset(),
                          parent_of: ParentOf = default_parent, graph: dict | None = None) -> dict[str, list[str]]:
    """Rule ID -> the invalid rules its meaning depends on, for every valid rule that needs (transitively) a rule that
    is not valid in the rule set: a definition of a derived fact it reads, a rule it refers to, a derogation that changes
    it (unless `waived`: a reviewer decided that the exception does not apply). A derogation is blocked only when none of the requirements it changes is free of them. This is
    a review state, not a finding of the rule: the rule itself may be correct."""
    graph = graph if graph is not None else review3.needs_graph(ruleset, parent_of)
    valid = set(graph) - set(invalid)
    keep, unmet = review3.consistent_subset(valid, graph, set(waived))
    memo: dict[str, set[str]] = {}

    def roots(rid: str, seen: frozenset) -> set[str]:
        if rid in memo:
            return memo[rid]
        found: set[str] = set()
        for dep in unmet.get(rid, set()):
            if dep in invalid or dep not in graph:
                found.add(dep)
            elif dep in unmet and dep not in seen:
                found |= roots(dep, seen | {rid})
        memo[rid] = found
        return found

    return {rid: sorted(roots(rid, frozenset())) for rid in sorted(set(valid) - keep)}


def coverage(exported: dict) -> dict:
    """The rule coverage an approved export declares (`complete` or `partial`, with the excluded rules), for a consumer
    such as a validation engine. An export without the declaration (made before the export plan) is `unknown`."""
    review = ((exported.get("_generation") or {}).get("review") or {}) if isinstance(exported, dict) else {}
    found = review.get("coverage")
    return found if isinstance(found, dict) and found.get("status") in ("complete", "partial") else {"status": "unknown"}


__all__ = ["REASONS", "ExportPlan", "blocked_by_dependency", "coverage", "plan"]
