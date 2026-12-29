"""Saved SHACL reports as they may be shown today.

Reports saved before the safety baseline call a rule compliant or non-compliant although nobody and nothing had verified
the generated shape. The files stay as they were saved; every reader gets them through the functions below, which withhold
each verdict that does not name a verified shape (`provenance.shapeVerified`). Applying them to a newer report changes
nothing.
"""

from __future__ import annotations

from typing import Any

from odos.validation.shared.report import count_rules_by_status
from odos.validation.shared.twin_explorer import object_status

_WITHHELD_PASS = "An earlier version reported this rule as compliant, but its generated SHACL shape was never verified."
_WITHHELD_OUTSIDE = "An earlier version reported that this rule does not apply, but its generated SHACL shape was never verified."
_WITHHELD_OBJECT = "An earlier version reported this object as compliant, but the generated SHACL shape was never verified."
_VERDICTS = ("pass", "fail", "not_applicable")


def _verified(finding: dict[str, Any]) -> bool:
    return (finding.get("provenance") or {}).get("shapeVerified") is True


def _withhold_finding(finding: dict[str, Any]) -> dict[str, Any]:
    skipped = finding.get("status") == "not_applicable" and not (finding.get("provenance") or {}).get("shapeId")  # no rule to check with a shape
    if finding.get("status") not in _VERDICTS or skipped or _verified(finding):
        return finding
    violation = finding["status"] == "fail"
    provenance = dict(finding.get("provenance") or {})
    reasons = list(provenance.get("undecidedReasons") or [])
    provenance.update(shapeVerified=False, unverifiedViolation=violation,
                      undecidedReasons=reasons if "unverified_shape" in reasons else ["unverified_shape", *reasons])
    return {**finding, "status": "needs_data", "provenance": provenance,
            "explanation": finding.get("explanation", "") if violation else _WITHHELD_PASS if finding["status"] == "pass" else _WITHHELD_OUTSIDE}


def withhold_unverified_verdicts(report: dict[str, Any]) -> dict[str, Any]:
    """A copy of a SHACL report without verdicts of unverified shapes; its summary counts what is left, and
    `verdictsWithheld` tells the reader that it was changed."""
    findings = [_withhold_finding(f) for f in report.get("findings") or []]
    if findings == (report.get("findings") or []):
        return report
    counts = count_rules_by_status(
        (str(f.get("ruleId")), f["status"], bool((f.get("provenance") or {}).get("unverifiedViolation"))) for f in findings)
    return {**report, "findings": findings, "summary": {**(report.get("summary") or {}), **counts}, "verdictsWithheld": True}


def withhold_unverified_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    """The same for a saved report file, which repeats the summary beside the report."""
    if (envelope.get("engine") or "shacl") != "shacl" or not isinstance(envelope.get("report"), dict):
        return envelope
    report = withhold_unverified_verdicts(envelope["report"])
    return envelope if report is envelope["report"] else {**envelope, "report": report, "summary": report["summary"]}


def withhold_unverified_objects(explorer: dict[str, Any], report: dict[str, Any] | None) -> dict[str, Any]:
    """The same for the saved Digital Twin Explorer data of `report`, which holds no shape information of its own."""
    verified = {f.get("ruleId") for f in (report or {}).get("findings") or [] if _verified(f)}
    entities = []
    for entity in explorer.get("entities") or []:
        checks = []
        for check in entity.get("ruleChecks") or []:
            status = check.get("status")
            if status in _VERDICTS and check.get("ruleId") not in verified:
                violation = status == "fail"
                check = {**check, "status": "needs_data", "unverifiedViolation": violation,
                         "explanation": check.get("explanation", "") if violation else _WITHHELD_OBJECT}
            checks.append(check)
        entities.append({**entity, "ruleChecks": checks, **object_status(checks)})
    # from the saved counts, not the listed objects: a snapshot lists only so many of them
    rules = [
        rule if rule.get("ruleId") in verified else {
            **rule, "passCount": 0, "failCount": 0, "notApplicableCount": 0,
            "openCount": sum(rule.get(k) or 0 for k in ("passCount", "failCount", "openCount", "notApplicableCount"))}
        for rule in explorer.get("checkedRules") or []
    ]
    return {**explorer, "entities": entities, "checkedRules": rules}

