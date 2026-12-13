// Rule JSON 3.0 in the frontend: the read of rules.json, how a 3.0 rule becomes a review item, the readable labels, the
// structure facets, the derogations and dependencies, and the simple editor. Fixture: rule3TestData.ts (test-only, fictional).
import { describe, expect, it } from "vitest";
import { ruleEntries, rulesForElement, type RuleReviewEntry } from "./live";
import {
  classify3, dependencies3, durationText, facets3, factLabel, incomingDerogations, targetedRules, kind3, literalText, mathTokens3, ruleSet3Context, targetProblem,
} from "./rule3";
import { applyFields, editableFields, pathKey } from "./ruleEdit";
import { applyReview, exceptionSources3, matchesCategory, matchesFilter, ruleFacets, toRuleResults, typeCounts } from "./ruleResults";
import { D_SIDE, P1, P3, P4, R_EVIDENCE, R_FORMULA, R_TABLE, R_WIDTH, RULESET3 } from "./rule3TestData";
import { LEGACY_RULES_FILE } from "./ruleTestData";

const ctx = ruleSet3Context(RULESET3)!;
const entry = (over: Partial<RuleReviewEntry> = {}): RuleReviewEntry => ({
  ruleSha256: "a".repeat(64), state: "pending", edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null,
  effectiveRule: null, schemaVersion: "3.0", dependencySha256: "b".repeat(64), stale: false, staleDecision: null, origin: "llm", findings: [], ...over,
});

describe("reading rules.json", () => {
  it("reads the rules of a 3.0 rule set, which carry no version of their own", () => {
    expect(ruleEntries(RULESET3).map((r) => r.id)).toEqual(["r-1.1", "r-1.2", "d-2.1", "r-2.2", "r-2.3"]);
    expect(rulesForElement(RULESET3, P4).map((r) => r.id)).toEqual(["d-2.1"]);
  });

  it("reads no rules from a Rule JSON 2.0 file and marks it as legacy, never mixing it with 3.0", () => {
    expect(ruleEntries(LEGACY_RULES_FILE)).toEqual([]);
    expect(ruleEntries({ rules: [R_WIDTH] })).toEqual([]); // a 3.0 rule outside a 3.0 rule set is not read
    expect(ruleEntries({ ...RULESET3, schemaVersion: "2.0" })).toEqual([]);
    const legacy = toRuleResults(LEGACY_RULES_FILE)!;
    expect(legacy).toMatchObject({ legacy: true, items: [], scopes: [] });
    expect(toRuleResults({ rules: LEGACY_RULES_FILE })!.legacy).toBe(true);
    expect(toRuleResults(RULESET3)!.legacy).toBe(false);
  });

  it("builds review items with their rule set", () => {
    const results = toRuleResults(RULESET3)!;
    expect(results.skipped).toBe(0);
    expect(results.autoRejected).toEqual([{ id: "r-9", reasons: ["rules/0/require: not valid"] }]);
    const [width, formula, side, evidence, table] = results.items;
    expect(width).toMatchObject({ title: "Lichte Breite von Treppen", type: "obligation", reviewStatus: "draft" });
    expect(formula.title).toBe(R_FORMULA.text); // no title: the sentence
    expect([side.type, evidence.type, table.type]).toEqual(["derogation", "obligation", "recommendation"]);
    expect(width.context).toBe(formula.context);
    expect(width.sources).toEqual([{ elementId: P1, sentenceId: undefined, role: undefined }, { elementId: P3, sentenceId: undefined, role: "primary" }]);
    expect(formula.ambiguities).toEqual(["cardinality: „zwischen“: einschließlich der Grenzen?"]);
  });

  it("takes potential issues from the validator's findings and keeps a person's assessments apart", () => {
    const item = toRuleResults(RULESET3)!.items[3];
    const reviewed = applyReview(item, entry({ findings: [
      { category: "human_review", code: "judgement", message: "a person must assess", path: "/require/args/2" },
      { category: "potential_issue", code: "x", message: "looks odd", path: "/require" },
    ] }));
    expect(reviewed.checkFlags).toEqual(["looks odd"]);
    expect(reviewed.checkNotes).toEqual(["a person must assess"]);
    expect(matchesFilter(reviewed, "flagged")).toBe(true);
    expect(matchesFilter(reviewed, "assess")).toBe(true); // the 29 "flagged" of _generation: potential issues and what needs a person
    expect(matchesFilter(applyReview(item, entry()), "assess")).toBe(false);
    const edited = applyReview(item, entry({ edited: true, effectiveRule: { ...R_EVIDENCE, modality: "should" } }));
    expect(edited.type).toBe("recommendation"); // the modality in force decides where the rule is filed
    expect(edited.rule).toBe(item.rule);
  });
});

describe("classification and structure", () => {
  it("files modalities under the existing types and names them", () => {
    expect([R_WIDTH, { ...R_WIDTH, modality: "must_not" }, { ...R_WIDTH, modality: "may" }, { ...R_WIDTH, modality: "should_not" }, D_SIDE, { ...R_WIDTH, type: "definition" }].map(classify3))
      .toEqual(["obligation", "prohibition", "permission", "recommendation", "derogation", "definition"]);
    expect(kind3(R_WIDTH)).toBe("Requirement · Must");
    expect(kind3(D_SIDE)).toBe("Derogation");
    expect(typeCounts(toRuleResults(RULESET3)!.items).map((t) => t.type)).toEqual(["obligation", "recommendation", "derogation"]);
  });

  it("finds conditions, exceptions and limits in the 3.0 structure", () => {
    expect(facets3(R_WIDTH)).toEqual({ exceptions: true, conditions: false, thresholds: true });
    expect(facets3(R_FORMULA)).toEqual({ exceptions: false, conditions: false, thresholds: true });
    expect(facets3(R_TABLE).conditions).toBe(true);
    expect(facets3(R_EVIDENCE)).toEqual({ exceptions: false, conditions: false, thresholds: false });
    expect(ruleFacets(R_WIDTH)).toEqual(facets3(R_WIDTH));
    const width = toRuleResults(RULESET3)!.items[0];
    expect(matchesCategory(width, "has:exceptions")).toBe(true);
  });

  it("knows which derogations change a rule and which rules it depends on", () => {
    expect(incomingDerogations("r-1.1", ctx).map((d) => d.id)).toEqual(["d-2.1"]);
    expect(incomingDerogations("r-1.2", ctx)).toEqual([]);
    const byElement = ruleSet3Context({ ...RULESET3, rules: [R_WIDTH, { ...D_SIDE, target: { element: P1 } }] })!;
    expect(incomingDerogations("r-1.1", byElement).map((d) => d.id)).toEqual(["d-2.1"]);
    expect(dependencies3(R_EVIDENCE)).toEqual(["r-1.1"]);
    expect(dependencies3(R_TABLE)).toEqual(["r-1.1"]);
    expect(dependencies3(D_SIDE)).toEqual(["r-1.1"]);
    expect(targetProblem(D_SIDE, ctx)).toBeNull();
    expect(targetProblem({ ...D_SIDE, target: { rule: "r-404" } }, ctx)).toContain("not in this rule set");
    expect(targetProblem({ ...D_SIDE, target: { element: "doc/none" } }, ctx)).toContain("No rule of this set");
  });

  it("resolves an element target to rules whose wording lies inside it, as the export plan does", () => {
    const parent = P1.split("/").slice(0, -1).join("/");
    const set = ruleSet3Context({ ...RULESET3, rules: [R_WIDTH, { ...D_SIDE, target: { element: parent } }] })!;
    expect(targetProblem({ ...D_SIDE, target: { element: parent } }, set)).toBeNull();
    expect(targetedRules(parent, set).map((r) => r.id)).toContain("r-1.1");
    expect(incomingDerogations("r-1.1", set).map((d) => d.id)).toEqual(["d-2.1"]);
    expect(targetedRules(`${P1}-other`, set)).toEqual([]); // a sibling with a common prefix is not inside it
  });

  it("collects the passages only exceptions cite", () => {
    expect([...exceptionSources3(R_WIDTH)]).toEqual([P3]);
    expect([...exceptionSources3(R_FORMULA)]).toEqual([]);
  });
});

describe("readable values", () => {
  it("names facts by their labels, never by their identifiers", () => {
    expect(factLabel("stair.clear_width", ctx)).toBe("Lichte Breite");
    expect(factLabel("stair.undeclared_thing", ctx)).toBe("undeclared thing");
    expect(factLabel("$s.riser", ctx)).toBe("Steigung");
  });

  it("writes literals, quantities and durations as a person reads them", () => {
    expect(literalText({ value: 1000, unit: "mm" })).toBe("1000 mm");
    expect(literalText({ value: 12, unit: "m2" })).toBe("12 m²");
    expect(literalText(["T1", "T2"])).toBe("T1, T2");
    expect(literalText(true)).toBe("yes");
    expect(literalText({ fact: "stair.riser" })).toBeNull();
    expect(durationText("P14D")).toBe("14 days");
    expect(durationText("P1Y6M")).toBe("1 year 6 months");
    expect(durationText("PT2H30M")).toBe("2 hours 30 minutes");
    expect(durationText("soon")).toBe("soon");
  });

  it("writes formulas mathematically, with brackets only where they are needed", () => {
    const text = (e: unknown) => mathTokens3(e)?.map((t) => t.text).join("");
    expect(text(R_FORMULA.require.args[1])).toBe("2 × stair.riser + stair.tread");
    expect(text({ op: "-", args: [{ fact: "a.x" }, { op: "-", args: [{ fact: "a.y" }, 1] }] })).toBe("a.x − (a.y − 1)");
    expect(text({ op: "*", args: [{ op: "+", args: [1, 2] }, { value: 3, unit: "m" }] })).toBe("(1 + 2) × 3 m");
    expect(text({ op: "max", args: [{ fact: "a.x" }, 5] })).toBe("max(a.x, 5)");
    expect(text({ op: ">=", args: [1, 2] })).toBeUndefined(); // a comparison is not a formula
  });
});

describe("the simple editor for 3.0", () => {
  it("offers the sentence, the limits and the wording, labelled by the facts' labels", () => {
    const fields = editableFields(R_WIDTH, ctx);
    expect(fields.map((f) => [pathKey(f.path), f.label, f.kind, f.value])).toEqual([
      ["title", "Title", "text", "Lichte Breite von Treppen"],
      ["text", "Rule (sentence)", "longtext", R_WIDTH.text],
      ["require/op", "Requirement: Lichte Breite (bound)", "operator", ">="],
      ["require/args/1/value", "Requirement: Lichte Breite", "number", 1000],
      ["exceptions/0/text", "Exception 1 (wording)", "longtext", "Bestehende Treppen"],
    ]);
    expect(fields[3].unit).toBe("mm");
    expect(editableFields(R_FORMULA, ctx).map((f) => f.label)).toEqual(["Rule (sentence)", "Requirement: 2 × h + g (lower bound)", "Requirement: 2 × h + g (upper bound)"]);
    expect(editableFields(R_EVIDENCE, ctx).map((f) => pathKey(f.path))).toContain("require/args/2/judgement");
    expect(editableFields(D_SIDE, ctx).map((f) => [pathKey(f.path), f.value])).toContainEqual(["when/args/1", "Nebentreppe"]);
  });

  it("writes a changed value back to its own place and leaves the rest of the record as it was", () => {
    const fields = editableFields(R_WIDTH, ctx);
    const value = fields.find((f) => pathKey(f.path) === "require/args/1/value")!;
    const edited = applyFields(R_WIDTH, new Map([[pathKey(value.path), { path: value.path, value: 1100 }]]));
    expect((edited.require as { args: Array<{ value: number; unit: string }> }).args[1]).toEqual({ value: 1100, unit: "mm" });
    expect({ ...edited, require: R_WIDTH.require }).toEqual(R_WIDTH);
    expect(R_WIDTH.require.args[1]).toEqual({ value: 1000, unit: "mm" }); // the original is untouched
  });
});
