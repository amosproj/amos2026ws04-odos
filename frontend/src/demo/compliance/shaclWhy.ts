// "Why this result?" for a SHACL rule row: the row is the worst status of the rule's twin findings, so the steps say which
// twin entities the shape checked, what it expected, what the most severe finding observed, and how the findings add up.
// Only the fields of the findings the 08C pipeline reported; nothing is computed except counting them.
import type { ValidationFinding } from "../RuleValidationResults";
import type { WhyStep } from "../ruml/evidence";
import { STATUS_META, shortIri, type ResultItem } from "./model";

const SEVERITY: ValidationFinding["status"][] = ["fail", "needs_data", "pass", "not_applicable"];

export function shaclWhy(item: ResultItem): WhyStep[] | null {
  const findings = item.findings;
  if (!findings?.length) return null;
  const worst = [...findings].sort((a, b) => SEVERITY.indexOf(a.status) - SEVERITY.indexOf(b.status))[0];
  const count = (s: ValidationFinding["status"]) => findings.filter((f) => f.status === s).length;
  const targets = worst.provenance?.targetCount ?? null;
  const n = findings.length;
  const entity = (f: ValidationFinding) => shortIri(f.provenance?.focusNodeIri) || "a twin entity";
  const property = worst.provenance?.resultPath ? shortIri(worst.provenance.resultPath) : null;
  const tally = (["fail", "needs_data", "pass", "not_applicable"] as const).filter((s) => count(s) > 0)
    .map((s) => `${count(s)} ${STATUS_META[s].label.toLowerCase()}`).join(", ");
  return [
    { key: "applies", tone: "neutral", title: targets ? `The shape checked ${targets} twin entit${targets === 1 ? "y" : "ies"}` : `The shape reported ${n} twin finding${n === 1 ? "" : "s"}`,
      lines: [`Findings: ${tally}.`] },
    { key: "data", tone: worst.observed ? "neutral" : "unknown", title: "Data found in the digital twin",
      lines: [`${entity(worst)}${property ? ` · ${property}` : ""}: ${worst.observed ?? "no value reported"}`] },
    { key: "check", tone: worst.status === "fail" ? "bad" : worst.status === "pass" ? "ok" : worst.status === "needs_data" ? "unknown" : "skip",
      title: "Requirement checked", lines: [worst.expected ? `Expected: ${worst.expected}` : "The finding names no expected value.", ...(worst.explanation ? [worst.explanation] : [])] },
    { key: "outcome", tone: item.status === "fail" ? "bad" : item.status === "pass" ? "ok" : item.status === "needs_data" ? "unknown" : "skip",
      title: STATUS_META[item.status].label,
      lines: [item.status === "fail" ? `${count("fail")} of ${n} twin findings do not conform; the rule shows its most severe finding.`
        : item.status === "pass" ? (count("pass") === n ? `All ${n} twin finding${n === 1 ? "" : "s"} conform.` : `${count("pass")} of ${n} twin findings conform; the rest do not apply.`)
          : item.status === "needs_data" ? `${count("needs_data")} of ${n} twin findings could not be decided.`
            : "The shape found nothing this rule applies to."] },
  ];
}
