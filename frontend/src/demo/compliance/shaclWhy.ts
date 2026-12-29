// "Why this result?" for a SHACL rule row: the row is the worst status of the rule's twin findings, so the steps say which
// twin objects the shape checked, what it expected, what the most severe finding observed, and how the findings add up.
// Only the fields of the findings the 08C pipeline reported; nothing is computed except counting them.
import type { ValidationFinding } from "../RuleValidationResults";
import type { WhyStep } from "../ruml/evidence";
import { STATUS_META, failingText, fmt, isPossibleViolation, observedOf, plural, shortIri, statusLabel, twinCounts, unconfirmedReason, violationText, type ResultItem } from "./model";

const SEVERITY: ValidationFinding["status"][] = ["fail", "needs_data", "pass", "not_applicable"];

const MAX_FACTS = 4;

/** Whether the generated shape was found to say the same as its rule, and what of the rule the twin does not record. */
function shapeStep(finding: ValidationFinding): WhyStep | null {
  const { verification: v, shapeId, shapeVerified } = finding.provenance ?? {};
  if (!shapeId || shapeVerified == null) return null;
  const open = (v?.facts ?? []).filter((f) => !f.recorded).slice(0, MAX_FACTS)
    .map((f) => `Not recorded in the twin: ${f.fact}${f.difference ? ` (${f.records}; but ${f.difference})` : ""}.`);
  if (shapeVerified) return { key: "shape", tone: "ok", title: "The shape agrees with the rule",
    lines: [v ? `It gave the result of the rule in all ${plural(v.tests, "test case")}, ${fmt(v.violations)} of them violations.` : "A person approved it.", ...open] };
  return { key: "shape", tone: "unknown", title: "The shape is not verified, so it gives no verdict", lines: [...(v?.reasons.slice(0, 1) ?? []), ...open] };
}

export function shaclWhy(item: ResultItem): WhyStep[] | null {
  const findings = item.findings;
  if (!findings?.length) return null;
  const worst = [...findings].sort((a, b) => SEVERITY.indexOf(a.status) - SEVERITY.indexOf(b.status) || Number(isPossibleViolation(b)) - Number(isPossibleViolation(a)))[0];
  const count = (s: ValidationFinding["status"]) => findings.filter((f) => f.status === s).length;
  const counts = twinCounts(findings);
  const { checked, violations } = counts;
  const n = findings.length;
  const property = worst.provenance?.resultPath ? shortIri(worst.provenance.resultPath) : null;
  const statuses = SEVERITY.filter((s) => count(s) > 0);
  const outside = findings.some((f) => f.provenance?.notApplicableEntityIris?.length);
  const shape = shapeStep(worst);
  return [
    { key: "applies", tone: checked ? "neutral" : "unknown",
      title: checked === null ? "No SHACL shape was run for this rule" : checked ? `The shape checked ${plural(checked, "twin object")}` : "The shape matched no twin object",
      lines: violations ? [`It reported ${violationText(counts)}.`]
        : statuses.length > 1 ? [`Findings: ${statuses.map((s) => `${fmt(count(s))} ${STATUS_META[s].label.toLowerCase()}`).join(", ")}.`] : [] },
    { key: "data", tone: observedOf(worst) ? "neutral" : "unknown", title: "Data found in the digital twin",
      lines: [`${shortIri(worst.provenance?.focusNodeIri) || "no single object named"}${property ? ` · ${property}` : ""}: ${observedOf(worst) ?? "no value reported"}`] },
    { key: "check", tone: worst.status === "fail" ? "bad" : worst.status === "pass" ? "ok" : worst.status === "needs_data" ? "unknown" : "skip",
      title: "Requirement checked", lines: [worst.expected ? `Expected: ${worst.expected}` : "The finding names no expected value.", ...(worst.explanation ? [worst.explanation] : [])] },
    ...(shape ? [shape] : []),
    { key: "outcome", tone: item.status === "fail" ? "bad" : item.status === "pass" ? "ok" : item.status === "needs_data" ? "unknown" : "skip",
      title: statusLabel(item.status, item.possibleViolation),
      lines: [item.status === "fail" ? `${failingText(counts) ?? `${fmt(violations)} of ${plural(n, "finding")} ${violations === 1 ? "does" : "do"} not conform`}; the rule shows its most severe finding.`
        : item.status === "pass" ? (count("pass") < n ? `${fmt(count("pass"))} of ${plural(n, "finding")} conform; the rest do not apply.`
          : outside ? "Every object the rule applies to conforms."
          : checked ? (checked === 1 ? "The checked object conforms." : `All ${fmt(checked)} checked objects conform.`) : "The rule is met.")
          : item.possibleViolation ? `${failingText(counts) ?? violationText(counts)}, but this is not confirmed: ${unconfirmedReason(worst)}.`
          : item.status === "needs_data" ? (n === 1 ? "The rule could not be decided." : `${fmt(count("needs_data"))} of ${plural(n, "finding")} could not be decided.`)
            : "The rule does not apply to this twin."] },
  ];
}
