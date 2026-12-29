// "Why this result?" for a SHACL rule row: built only from the findings the pipeline reported, the outcome follows the row.
import { describe, expect, it } from "vitest";
import type { ValidationFinding } from "../RuleValidationResults";
import type { ResultItem } from "./model";
import { shaclWhy } from "./shaclWhy";

const finding = (id: string, status: ValidationFinding["status"], extra: Partial<ValidationFinding> = {}): ValidationFinding => ({
  id, ruleId: "R1", title: "Rule R1", citation: null, status, explanation: `${status} because`, ...extra,
});
const item = (status: ResultItem["status"], findings: ValidationFinding[]): ResultItem =>
  ({ id: "R1", status, citation: "", requirement: "", observed: null, explanation: "", findings, finding: findings[0] });

describe("shaclWhy", () => {
  it("explains a failing rule from its most severe finding and counts the findings", () => {
    const steps = shaclWhy(item("fail", [
      finding("a", "pass", { observed: "2", expected: "≥ 2" }),
      finding("b", "fail", { observed: "1", expected: "≥ 2", provenance: { focusNodeIri: "http://x#Stair1", resultPath: "http://x#steps", targetCount: 2 } }),
    ]))!;
    expect(steps.map((s) => s.tone)).toEqual(["neutral", "neutral", "bad", "bad"]);
    expect(steps[0].title).toBe("The shape checked 2 twin objects");
    expect(steps[1].lines).toEqual(["Stair1 · steps: 1"]);
    expect(steps[2].lines[0]).toBe("Expected: ≥ 2");
    expect(steps[3].lines[0]).toBe("1 of 2 checked objects does not conform; the rule shows its most severe finding.");
  });

  it("counts the twin objects a rule is violated on, not its findings: one object can have several", () => {
    const at = (id: string, node: string) => finding(id, "fail", { provenance: { focusNodeIri: `http://x#${node}`, targetCount: 12 } });
    const steps = shaclWhy(item("fail", [at("a", "Flight1"), at("b", "Flight1"), at("c", "Flight1"), at("d", "Flight2")]))!;
    expect(steps[0]).toMatchObject({ title: "The shape checked 12 twin objects", lines: ["It reported 4 findings on 2 objects."] });
    expect(steps[3].lines[0]).toContain("2 of 12 checked objects do not conform");
  });

  it("says how many objects met the rule, which the shape reports as one finding, and when no shape was run", () => {
    const met = shaclWhy(item("pass", [finding("a", "pass", { provenance: { targetCount: 4 } })]))!;
    expect(met[3].lines).toEqual(["All 4 checked objects conform."]);
    expect(met[0].lines).toEqual([]);
    const open = shaclWhy(item("needs_data", [finding("a", "needs_data")]))!;
    expect(open[0]).toMatchObject({ tone: "unknown", title: "No SHACL shape was run for this rule" });
    expect(open[3].lines).toEqual(["The rule could not be decided."]);
  });

  it("does not claim that every finding conforms when some do not apply, and says nothing without findings", () => {
    const steps = shaclWhy(item("pass", [finding("a", "pass"), finding("b", "not_applicable")]))!;
    expect(steps[3]).toMatchObject({ tone: "ok", lines: ["1 of 2 findings conform; the rest do not apply."] });
    expect(steps[1]).toMatchObject({ tone: "unknown", lines: ["no single object named: no value reported"] });
    expect(shaclWhy(item("pass", []))).toBeNull();
  });

  it("does not call a violation non-compliance when the shape is not verified", () => {
    const possible = finding("b", "needs_data", { observed: "1", provenance: { focusNodeIri: "http://x#Stair1", targetCount: 2, unverifiedViolation: true } });
    const steps = shaclWhy({ ...item("needs_data", [finding("a", "needs_data"), possible]), possibleViolation: true })!;
    expect(steps[0].lines).toEqual(["It reported 1 possible violation on 1 object."]);
    expect(steps[1].lines[0]).toContain("Stair1"); // the violation, not the other open finding
    expect(steps[3]).toMatchObject({ tone: "unknown", title: "Possible violation" });
    expect(steps.at(-1)!.lines[0]).toBe("1 of 2 checked objects may not conform, but this is not confirmed: the generated SHACL shape has not been verified against the rule.");
  });

  it("shows how the shape was compared with its rule and which facts the twin does not record", () => {
    const verification = { verified: true, tests: 40, violations: 9, reasons: [], facts: [
      { fact: "door.width", records: "clear width", recorded: true, difference: "" },
      { fact: "door.temporary", records: "planned removal date", recorded: false, difference: "a planned removal does not make it temporary" }] };
    const provenance = { shapeId: "s", shapeVerified: true, targetCount: 3, verification };
    const met = shaclWhy(item("pass", [finding("a", "pass", { provenance: { ...provenance, notApplicableEntityIris: ["http://x#Door2"] } })]))!;
    expect(met[3]).toMatchObject({ key: "shape", tone: "ok", title: "The shape agrees with the rule" });
    expect(met[3].lines).toEqual(["It gave the result of the rule in all 40 test cases, 9 of them violations.",
      "Not recorded in the twin: door.temporary (planned removal date; but a planned removal does not make it temporary)."]);
    expect(met[4].lines).toEqual(["Every object the rule applies to conforms."]);

    const open = finding("b", "needs_data", { provenance: { ...provenance, focusNodeIri: "http://x#Door1", unverifiedViolation: true, undecidedReasons: ["rule_open"] } });
    const possible = shaclWhy({ ...item("needs_data", [open]), possibleViolation: true })!;
    expect(possible[4].lines[0]).toContain("the twin does not settle whether the rule applies");

    const refused = { ...verification, verified: false, reasons: ["The shape reports nothing for width = 899."] };
    const unverified = shaclWhy(item("needs_data", [finding("c", "needs_data", { provenance: { ...provenance, shapeVerified: false, verification: refused } })]))!;
    expect(unverified[3]).toMatchObject({ tone: "unknown", title: "The shape is not verified, so it gives no verdict" });
    expect(unverified[3].lines[0]).toBe("The shape reports nothing for width = 899.");
  });
});
