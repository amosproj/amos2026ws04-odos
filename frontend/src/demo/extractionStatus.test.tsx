// The state of an extraction (lost, repaired and uncited parts) as the result page shows it, apart from the advisory flags
// of single rules. All content is invented for the tests.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ExtractionStatusPanel } from "./ExtractionStatus";
import { lostParts, toRuleResults } from "./ruleResults";

const part = (targetId: string, label: string, status: string, response: string, extra: Record<string, unknown> = {}) =>
  ({ targetId, label, status, response, ruleCount: 0, reason: null, quoteRepairs: 0, uncitedNormative: 0, ...extra });

const file = (parts: unknown[], uncitedNormative: unknown[] = []) => ({
  _generation: { modelId: "m", coverage: { sentences: 4, sentencesCited: 2, elements: 4, elementsCited: 2, uncitedNormative },
                 extractionStatus: { complete: !parts.some((p) => ["failed", "partial"].includes((p as { status: string }).status)), parts } },
  rules: [],
});

const render = (data: unknown) => renderToStaticMarkup(<ExtractionStatusPanel generation={toRuleResults(data)!.generation} />);

describe("extraction status", () => {
  it("reads the status of every part and the uncited normative passages", () => {
    const g = toRuleResults(file([part("doc/c-2", "2 Prüfmaße", "failed", "unreadable", { actionRequired: "Run this part again." })],
                                 [{ id: "doc/c-2/c-2_1", text: "Die Stufe muss 990 mm breit sein.", category: "provision" }]))!.generation!;
    expect(g.status!.complete).toBe(false);
    expect(lostParts(g.status!).map((p) => p.targetId)).toEqual(["doc/c-2"]);
    expect(g.uncitedNormative).toEqual([{ id: "doc/c-2/c-2_1", text: "Die Stufe muss 990 mm breit sein." }]);
  });

  it("names lost parts with their reason and the action, as an extraction failure", () => {
    const html = render(file([
      part("doc/c-2", "2 Prüfmaße", "failed", "unreadable", { actionRequired: "Run this part again; the raw answer is kept in the report." }),
      part("doc/c-3", "3 Geländer", "partial", "partially_recovered", { ruleCount: 2 }),
      part("doc/c-4", "4 Leitern", "completed", "complete", { ruleCount: 5 }),
    ]));
    expect(html).toContain("The extraction is incomplete.");
    expect(html).toContain("2 Prüfmaße</strong> — answer unreadable, no rules kept");
    expect(html).toContain("3 Geländer</strong> — answer partly unreadable, 2 rules kept");
    expect(html).toContain("Run this part again; the raw answer is kept in the report.");
    expect(html).not.toContain("4 Leitern");
    expect(html).toContain("never started automatically");
  });

  it("reports repaired answers as information, not as a failure", () => {
    const html = render(file([part("doc/c-5", "5 Podeste", "completed", "repaired", { ruleCount: 3, quoteRepairs: 2 })]));
    expect(html).not.toContain("incomplete");
    expect(html).toContain("answer were repaired automatically");
    expect(html).toContain("5 Podeste</strong>: 2 quotation marks");
  });

  it("shows nothing for a complete extraction, and an empty informative part is no failure", () => {
    expect(render(file([part("doc/c-1", "1 Prüfmaße", "completed", "complete", { ruleCount: 4 })]))).toBe("");
    const html = render(file([part("doc/annex-x", "X Beispiele", "completed", "empty"), part("doc/c-1", "1 Prüfmaße", "completed", "repaired", { quoteRepairs: 1 })]));
    expect(html).not.toContain("incomplete");
    expect(html).toContain("No rules in X Beispiele");
  });

  it("lists uncited passages worded as a rule, and says that citation is no proof of completeness", () => {
    const html = render(file([part("doc/c-1", "1 Prüfmaße", "completed", "complete", { ruleCount: 1 })],
                             [{ id: "doc/c-1/c-1_2", text: "Der Handlauf sollte 990 mm hoch sein." }]));
    expect(html).toContain("1 passage is worded as a rule but cited by no rule");
    expect(html).toContain("doc/c-1/c-1_2");
    expect(html).toContain("no proof either");
  });

  it("is absent for files written before the status existed", () => {
    expect(render({ _generation: { modelId: "m" }, rules: [] })).toBe("");
  });
});
