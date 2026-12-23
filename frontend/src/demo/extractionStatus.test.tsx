// The state of an extraction (lost, repaired and uncited parts) as the result page shows it, apart from the advisory flags
// of single rules. All content is invented for the tests.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ExtractionStatusPanel } from "./ExtractionStatus";
import { lostParts, overviewOf, toRuleResults } from "./ruleResults";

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
    expect(html).toContain("1 passage is worded as a rule but stated by no rule");
    expect(html).toContain("doc/c-1/c-1_2");
    expect(html).toContain("no proof either");
  });

  it("is absent for files written before the status existed", () => {
    expect(render({ _generation: { modelId: "m" }, rules: [] })).toBe("");
  });

  it("lists missing list items one by one, by what each states, and keeps definitions apart from duties", () => {
    const items = [
      ...[2, 3, 4].map((n) => ({ id: `doc/art-2/pt-${n}`, text: `„Begriff ${n}“ eine erfundene Bestimmung;`, kind: "definition", listItem: true, reason: "possibly_missing" })),
      { id: "doc/art-5/para-1/pt-b", text: "b) den Wasserstand prüfen;", kind: "obligation", listItem: true },
      { id: "doc/art-6/para-1", text: "Der Betreiber muss Rettungsmittel bereithalten." },
    ];
    const data = file([part("doc/art-2", "Art. 2", "completed", "complete", { ruleCount: 1 })], items);
    (data._generation.coverage as Record<string, unknown>).uncitedExplained = [
      { id: "doc/art-3/para-2/pt-a", text: "a) Zierbrunnen;", kind: "exclusion", listItem: true, reason: "cited_only_by_rejected" },
      { id: "doc/art-3/para-3", text: "Tabelle", reason: "referenced" },
    ];
    const g = toRuleResults(data)!.generation!;
    expect(g.uncitedNormative!.map((u) => u.id)).toEqual([...items.map((u) => u.id), "doc/art-3/para-2/pt-a"]);
    const html = render(data);
    expect(html).toContain("6 passages are worded as a rule but stated by no rule (3 definitions, 1 obligation, 1 other passage, 1 held only by a rejected candidate)");
    expect(html).toContain("detected here, they are not extracted");
    expect(html).toContain("Possibly missing definitions");
    expect(html).toContain("Possibly missing obligations");
    for (const n of [2, 3, 4]) expect(html).toContain(`doc/art-2/pt-${n}`);
    expect(html).toContain("Held only by a rejected candidate");
    expect(html).toContain("doc/art-3/para-2/pt-a</code> exclusion: a) Zierbrunnen;");
    expect(html).not.toContain("doc/art-3/para-3");
    expect(html).toContain("a rule that cites one item does not cover the others");
  });

  it("lists every missing definition of a long list, not only the first eight", () => {
    const items = Array.from({ length: 24 }, (_, i) => ({ id: `doc/chp-1/art-2/pt-${i + 7}`, text: `„Begriff ${i + 7}“ …`, kind: "definition", listItem: true }));
    const html = render(file([part("doc/chp-1/art-2", "Art. 2", "completed", "complete", { ruleCount: 8 })], items));
    expect(html).toContain("24 passages are worded as a rule but stated by no rule (24 definitions)");
    expect(html).toContain("doc/chp-1/art-2/pt-30");
    expect(html).not.toContain("more (see the extraction report)");
  });

  it("shows rejected scope declarations apart from rejected rules, with their reasons", () => {
    const data = { ...file([part("doc/par-1", "§ 1", "completed", "complete")]), rules: [] };
    (data._generation as Record<string, unknown>).rulesRejected = [
      { id: "s-1.3", kind: "scope", part: "doc/par-1", reasons: ["(record): unexpected property 'review'"] },
      { index: 2, id: "r-4", part: "doc/par-1", reasons: ["require: not valid"] },
    ];
    const results = toRuleResults(data)!;
    expect(results.autoRejected.map((r) => [r.id, r.kind])).toEqual([["s-1.3", "scope"], ["r-4", undefined]]);
    expect(overviewOf(results).autoRejected).toBe(1);  // a scope declaration is no rejected rule
    const html = renderToStaticMarkup(<ExtractionStatusPanel generation={results.generation} rejected={results.autoRejected} />);
    expect(html).toContain("1 scope declaration was rejected as not valid Rule JSON 3.0");
    expect(html).toContain("where the document applies or does not apply, as stated there, is missing");
    expect(html).toContain("<code>s-1.3</code> in <strong>§ 1</strong>: (record): unexpected property &#x27;review&#x27;");
    expect(html).toContain("1 candidate rule was rejected as not valid Rule JSON 3.0");
    expect(html).not.toContain("set aside");
    expect(html.match(/s-1\.3/g)!.length).toBe(1);  // not listed as a rejected rule as well
  });

  it("lists a rule about text given only as background as information, not as a missing requirement", () => {
    const data = { ...file([part("doc/par-5", "§ 5", "completed", "complete")]), rules: [] };
    (data._generation as Record<string, unknown>).rulesRejected = [
      { index: 1, id: "r-2", kind: "context", part: "doc/par-5", reasons: ["it states doc/par-2/abs-1, which this part was only given as background"] },
    ];
    const results = toRuleResults(data)!;
    expect(overviewOf(results).autoRejected).toBe(0);
    const html = renderToStaticMarkup(<ExtractionStatusPanel generation={results.generation} rejected={results.autoRejected} />);
    expect(html).toContain("1 rule of other passages set aside");
    expect(html).toContain("<code>r-2</code> in <strong>§ 5</strong>: it states doc/par-2/abs-1");
    expect(html).not.toContain("rejected as not valid");
  });
});
