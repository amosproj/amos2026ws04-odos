// "Why this result?" for a SHACL rule row: built only from the findings the pipeline reported, the outcome follows the row.
import { describe, expect, it } from "vitest";
import type { ValidationFinding } from "../RuleValidationResults";
import type { ResultItem } from "./model";
import { shaclWhy } from "./shaclWhy";

const finding = (id: string, status: ValidationFinding["status"], extra: Partial<ValidationFinding> = {}): ValidationFinding => ({
  id, ruleId: "R1", title: "Rule R1", citation: null, status, explanation: `${status} because`, ...extra,
});
const item = (status: ResultItem["status"], findings: ValidationFinding[]): ResultItem =>
  ({ id: "R1", status, citation: "", requirement: "", property: "", value: "", explanation: "", findings });

describe("shaclWhy", () => {
  it("explains a failing rule from its most severe finding and counts the findings", () => {
    const steps = shaclWhy(item("fail", [
      finding("a", "pass", { observed: "2", expected: "≥ 2" }),
      finding("b", "fail", { observed: "1", expected: "≥ 2", provenance: { focusNodeIri: "http://x#Stair1", resultPath: "http://x#steps", targetCount: 2 } }),
    ]))!;
    expect(steps.map((s) => s.tone)).toEqual(["neutral", "neutral", "bad", "bad"]);
    expect(steps[0].title).toBe("The shape checked 2 twin entities");
    expect(steps[1].lines).toEqual(["Stair1 · steps: 1"]);
    expect(steps[2].lines[0]).toBe("Expected: ≥ 2");
    expect(steps[3].lines[0]).toBe("1 of 2 twin findings do not conform; the rule shows its most severe finding.");
  });

  it("does not claim that every finding conforms when some do not apply, and says nothing without findings", () => {
    const steps = shaclWhy(item("pass", [finding("a", "pass"), finding("b", "not_applicable")]))!;
    expect(steps[3]).toMatchObject({ tone: "ok", lines: ["1 of 2 twin findings conform; the rest do not apply."] });
    expect(steps[1]).toMatchObject({ tone: "unknown", lines: ["a twin entity: no value reported"] });
    expect(shaclWhy(item("pass", []))).toBeNull();
  });
});
