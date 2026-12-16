// The page-level coverage is derived from stored data only. These tests pin what it claims and, as important, what it never claims: a
// page without rules is not an issue, an unprocessed page is told apart from a processed one, and no position is ever invented.
import { describe, expect, it } from "vitest";
import { box, el, modelOf } from "../testing";
import type { Definition } from "./definitions";
import {
  MAX_CELLS, buckets, buildCoverage, describeCell, describePage, documentOrder, extractionScope, flaggedElements, itemNumber, layerGroups, navItems, positionOf,
  reviewClass, ruleGroup, stepFrom, stepItem, summarize, summarizeCell, DEFAULT_LAYERS, type Coverage, type Layers,
} from "./coverage";
import { toRuleResults, type RuleItem } from "./ruleResults";
import { rule, rulesFile } from "./ruleTestData";
import type { DocumentModel } from "../types";

// a six-page law: § 1 on pages 2-3, § 2 on pages 4-5, § 3 on page 6, page 1 is the cover
const P1A1 = "doc/par-1/abs-1", P1A2 = "doc/par-1/abs-2", P2A1 = "doc/par-2/abs-1", P2A2 = "doc/par-2/abs-2", P3 = "doc/par-3";
const model = (extra: Partial<DocumentModel> = {}): DocumentModel => modelOf([
  el("doc", "document", null, ["doc/par-1", "doc/par-2", P3], { region: "document", pages: [] }),
  el("doc/par-1", "paragraph", "doc", [P1A1, P1A2], { marker: "§ 1", pages: [2, 3] }),
  el(P1A1, "absatz", "doc/par-1", [], { marker: "(1)", pages: [2], provenance: [box(2, 60, 700, 500, 660)] }),
  el(P1A2, "absatz", "doc/par-1", [], { marker: "(2)", pages: [3], provenance: [box(3, 60, 700, 500, 660)] }),
  el("doc/par-2", "paragraph", "doc", [P2A1, P2A2], { marker: "§ 2", pages: [4, 5] }),
  el(P2A1, "absatz", "doc/par-2", [], { marker: "(1)", pages: [4], provenance: [box(4, 60, 700, 500, 660)], uncertain: true, uncertainty_reasons: ["reading_order_uncertain:ocr"] }),
  el(P2A2, "absatz", "doc/par-2", [], { marker: "(2)", pages: [5], provenance: [box(5, 60, 700, 500, 660)] }),
  el(P3, "paragraph", "doc", [], { marker: "§ 3", pages: [6], provenance: [box(6, 60, 700, 500, 660)] }),
], { source: { num_pages: 6 }, ...extra });

const withState = (r: RuleItem, human: RuleItem["human"], edited = false): RuleItem => ({ ...r, human, edited });
const items = (gen: Record<string, unknown> = {}) => {
  const file = rulesFile([
    rule("r1", "Regel 1", P1A1),
    rule("r2", "Regel 2", P1A2, {}, { src: [{ element: P1A2, sentence: `${P1A2}/satz-1` }, { element: P2A1, role: "context" }] }),
    rule("r3", "Regel 3", P2A2),
  ], { ...({ generatedAt: "2026-11-18T19:19:20+00:00" }), ...gen });
  const results = toRuleResults(file)!;
  return { file, results, rules: [withState(results.items[0], "pending"), withState(results.items[1], "accepted"), withState(results.items[2], "rejected", true)] };
};

const def = (id: string, anchor: string, pages: number[], elementIds = [anchor]): Definition => ({ id, provenance: { anchorElementId: anchor, elementIds, citation: null, pages, pageStart: pages[0] ?? null } } as Definition);

describe("rules on pages", () => {
  it("counts each rule once per page, by its persisted decision, and ignores context sources", () => {
    const { rules, file } = items();
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    const at = (p: number) => c.pages[p - 1].rules;
    expect(at(1).total).toBe(0);
    expect(at(2)).toMatchObject({ total: 1, pending: 1 });
    expect(at(3)).toMatchObject({ total: 1, accepted: 1 });
    expect(at(4).total).toBe(0); // r2's context source on page 4 is not its own text
    expect(at(5)).toMatchObject({ total: 1, rejected: 1, edited: 1 });
    expect(c.extractionRun).toBe(true);
    expect(c.pages.map((p) => reviewClass(p))).toEqual([null, "pending", "accepted", null, "rejected", null]);
  });

  it("counts rules as not reviewed when the backend keeps no decisions", () => {
    const { results, file } = items();
    const c = buildCoverage({ model: model(), rules: results.items, ruleJson: file, definitions: null });
    expect(c.pages[1].rules).toMatchObject({ total: 1, unreviewed: 1, pending: 0 });
    expect(reviewClass(c.pages[1])).toBe("unreviewed");
    expect(describePage(c.pages[1])[0]).toBe("1 extracted rule (1 not reviewed)");
  });

  it("indexes the elements to draw per page, with the rules behind each element", () => {
    const { rules, file } = items();
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    expect(c.index.rules.get(2)).toEqual([P1A1]);
    expect(c.index.rules.get(4)).toBeUndefined();
    expect(c.index.ruleSources.get(P1A1)).toEqual([{ ruleId: "r1", type: "obligation", role: "primary", state: "pending", edited: false }]);
  });

  it("never invents a page for a source that is not in the document or has no valid page", () => {
    const { results, file } = items();
    const odd = model();
    odd.elements = odd.elements.map((e) => (e.id === P1A1 ? { ...e, pages: [0, 99, 2.5] } : e));
    const c = buildCoverage({ model: odd, rules: results.items, ruleJson: file, definitions: null });
    expect(c.pages.every((p) => p.rules.total === (p.page === 3 || p.page === 5 ? 1 : 0))).toBe(true);
  });
});

describe("what the extraction covered", () => {
  it("says rules were not extracted when the document has none: not an issue on every page", () => {
    const c = buildCoverage({ model: model(), rules: null, definitions: null });
    expect(c.extractionRun).toBe(false);
    expect(c.pages.every((p) => p.extraction === "not-run")).toBe(true);
    expect(describePage(c.pages[0])[0]).toBe("Rules have not been extracted for this document yet");
    expect(summarize(c)).toBe("Extracted rules on 0 of 6 pages"); // the Document View shows no coverage at all before an extraction
  });

  it("treats every page as processed when the run covered the whole document", () => {
    const { rules, file } = items({ scope: "document" });
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    expect(c.pages.map((p) => p.extraction)).toEqual(Array(6).fill("processed"));
    expect(describePage(c.pages[5])[0]).toContain("many passages state no requirement");
  });

  it("tells pages outside a selection of provisions (not processed) from processed ones", () => {
    const { rules, file } = items({ scope: [P1A1, "doc/par-2"] });
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    expect(c.pages.map((p) => p.extraction)).toEqual(["outside", "processed", "outside", "processed", "processed", "outside"]);
    expect(describePage(c.pages[5])[0]).toContain("Not processed");
    expect(summarize(c)).toContain("3 not processed");
  });

  it("does not claim anything when the file does not say what was processed", () => {
    const { rules, file } = items();
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    expect(c.pages.every((p) => p.extraction === "unknown")).toBe(true);
    expect(describePage(c.pages[0])[0]).toContain("not recorded");
  });

  it("reports a failed or partial part as an issue on its pages, and counts parts it cannot place", () => {
    const parts = [
      { targetId: "doc/par-2", label: "§ 2", status: "failed", response: "unreadable", ruleCount: 0, reason: "bad JSON" },
      { targetId: "part-abc", label: "§ 9, part 1 of 2", status: "partial", ruleCount: 1 },
      { targetId: P3, label: "§ 3", status: "completed", ruleCount: 0 },
    ];
    const { rules, file } = items({ scope: "document", extractionStatus: { complete: false, parts } });
    const c = buildCoverage({ model: model(), rules, ruleJson: file, extraction: toRuleResults(file)!.generation!.status, definitions: null });
    expect(c.pages.map((p) => p.extraction)).toEqual(["processed", "processed", "processed", "incomplete", "incomplete", "processed"]);
    expect(c.pages[3].incomplete).toEqual(["§ 2 (failed)"]);
    expect(c.unplacedLostParts).toBe(1);
    expect(describePage(c.pages[3])).toContain("Extraction incomplete: § 2 (failed); rules may be missing");
    expect(summarize(c)).toBe("Extracted rules on 3 of 6 pages · 2 with an incomplete extraction · 1 incomplete part not shown on a page"); // never hidden
  });

  it("reads the scope of the stored file", () => {
    expect(extractionScope({ _generation: { scope: "document" } })).toEqual({ kind: "document" });
    expect(extractionScope({ _generation: { scope: ["a", 3, "b"] } })).toEqual({ kind: "selection", ids: ["a", "b"] });
    expect(extractionScope({ _generation: { scope: [] } })).toBeNull();
    expect(extractionScope({ _generation: {} })).toBeNull();
    expect(extractionScope(null)).toBeNull();
  });
});

describe("definitions and parser warnings", () => {
  it("counts definitions per page only once they are loaded", () => {
    expect(buildCoverage({ model: model(), rules: null, definitions: null }).pages[0].definitions).toBeNull();
    const c = buildCoverage({ model: model(), rules: null, definitions: [def("d1", P1A1, [2]), def("d2", P1A2, [3, 4], [P1A2, P2A1]), def("d3", P1A1, [])] });
    expect(c.pages.map((p) => p.definitions)).toEqual([0, 2, 1, 1, 0, 0]); // d3 has no pages of its own: its element's page is used
    expect(c.index.definitions.get(3)).toEqual([P1A2]);
  });

  it("flags elements with a parser warning or marked uncertain, but not information notes", () => {
    const m = model({ warnings: [
      { code: "NUMMER_SEQUENCE", severity: "info", message: "x", element_id: P1A1 },
      { code: "PARAGRAPH_MARKER_MISSING", severity: "warning", message: "x", element_id: P3 },
      { code: "LIST_ITEM_WITHOUT_RECOGNIZED_MARKER", severity: "warning", message: "x" },
      { code: "SEQUENCE_BREAK", severity: "warning", message: "x", element_id: "doc/unknown" },
    ] });
    // one without an element and one naming an element the document does not have point to no passage
    expect([...flaggedElements(m).entries()]).toEqual([[P3, ["paragraph marker missing"]], [P2A1, ["reading order uncertain"]]]);
    const c = buildCoverage({ model: m, rules: null, definitions: null });
    expect(c.pages.map((p) => p.warnings)).toEqual([0, 0, 0, 1, 0, 1]);
    expect(c.pages[3].warningReasons).toEqual(["reading order uncertain"]);
    expect(describePage(c.pages[5])).toContain("1 parser warning: paragraph marker missing");
  });

  it("works for a model without warnings (prepared examples)", () => {
    expect(buildCoverage({ model: model(), rules: null, definitions: null }).index.warningReasons.size).toBe(1); // only the uncertain element
  });
});

describe("heat map cells", () => {
  it("shares pages between neighbours only when there are more than the cells it can draw", () => {
    expect(buckets(0)).toEqual([]);
    expect(buckets(6)).toHaveLength(6);
    expect(buckets(MAX_CELLS)).toHaveLength(MAX_CELLS);
    const long = buckets(500);
    expect(long.length).toBeLessThanOrEqual(MAX_CELLS);
    expect(long[0]).toEqual({ from: 1, to: 5 });
    expect(long[long.length - 1].to).toBe(500);
    expect(long.every((b, i) => i === 0 || b.from === long[i - 1].to + 1)).toBe(true);
  });

  it("summarizes one page by its rules and a group of pages by their classes", () => {
    const { rules, file } = items({ scope: [P1A1, "doc/par-2"] });
    const c = buildCoverage({ model: model(), rules, ruleJson: file, definitions: null });
    expect(summarizeCell([c.pages[1]]).segments).toEqual({ accepted: 0, pending: 1, rejected: 0, unreviewed: 0 });
    const group = summarizeCell(c.pages.slice(0, 3));
    expect(group).toMatchObject({ pages: 3, withRules: 2, extraction: "mixed" });
    expect(group.segments).toEqual({ accepted: 1, pending: 1, rejected: 0, unreviewed: 0 });
  });

  it("describes a cell in one line, about its rules only", () => {
    const { rules, file } = items({ scope: "document" });
    const c = buildCoverage({ model: model({ warnings: [] }), rules, ruleJson: file, definitions: [def("d1", P1A1, [2])] });
    expect(describeCell([c.pages[1]])).toBe("Page 2 · 1 extracted rule (1 pending)");
    expect(describeCell([c.pages[5]])).toBe("Page 6 · No extracted rule cites this page (many passages state no requirement)");
    expect(describeCell(c.pages.slice(1, 5))).toBe("Pages 2–5 · 3 of 4 with extracted rules · 1 with pending rules");
  });

  it("sums up the document by its rules", () => {
    const { rules, file } = items({ scope: "document" });
    expect(summarize(buildCoverage({ model: model(), rules, ruleJson: file, definitions: null }))).toBe("Extracted rules on 3 of 6 pages");
  });
});

describe("navigating passages", () => {
  const setup = () => {
    const { rules, file } = items({ scope: "document" });
    const m = model({ warnings: [{ code: "PARAGRAPH_MARKER_MISSING", severity: "warning", message: "x", element_id: P3 }] });
    const defs = [def("d1", P1A2, [3]), def("d2", P2A2, [5]), def("d3", P2A2, [5])];
    return { m, c: buildCoverage({ model: m, rules, ruleJson: file, definitions: defs }), defs };
  };

  it("lists the passages of each kind in document order, one entry per passage", () => {
    const { m, c, defs } = setup();
    const label = (kind: Parameters<typeof navItems>[0]) => navItems(kind, m, c, defs).map((i) => [i.page, i.label, i.count]);
    expect(label("rule")).toEqual([[2, "§ 1 · Absatz (1)", 1], [3, "§ 1 · Absatz (2)", 1], [5, "§ 2 · Absatz (2)", 1]]);
    expect(label("definition")).toEqual([[3, "§ 1 · Absatz (2)", 1], [5, "§ 2 · Absatz (2)", 1], [5, "§ 2 · Absatz (2)", 1]]); // one stop per definition
    expect(label("warning")).toEqual([[4, "§ 2 · Absatz (1)", 1], [6, "§ 3", 1]]);
    expect(navItems("definition", m, c, null)).toEqual([]);
    expect(navItems("definition", m, c, defs).map((i) => i.definitionId)).toEqual(["d1", "d2", "d3"]);
  });

  it("steps strictly forward and back from the selected passage, and goes round at the ends", () => {
    const { m, c } = setup();
    const list = navItems("rule", m, c, null);
    const order = documentOrder(m);
    const at = (id: string | null, page: number, dir: 1 | -1) => stepItem(list, positionOf(m.elements.find((e) => e.id === id) ?? null, page, order), dir)?.item.elementId;
    expect(at(null, 1, 1)).toBe(P1A1);                 // nothing selected: the first passage on or after the page shown
    expect(at(null, 3, 1)).toBe(P1A2);                 // a passage on the page shown still counts
    expect(at(null, 3, -1)).toBe(P1A1);
    expect(at(P1A1, 2, 1)).toBe(P1A2);
    expect(at(P1A2, 3, 1)).toBe(P2A2);
    expect(at(P2A2, 5, 1)).toBe(P1A1);                 // wraps to the first
    expect(at(P1A1, 2, -1)).toBe(P2A2);                // and back to the last
    expect(at(P1A1, 5, 1)).toBe(P2A2);                 // the selection is not on the page shown: the page decides, not the selection
    expect(stepItem([], { page: 1, order: -1 }, 1)).toBeNull();
  });

  it("numbers the passage the reader is on", () => {
    const { m, c } = setup();
    const list = navItems("rule", m, c, null);
    expect(itemNumber(list, P1A2)).toBe(2);
    expect(itemNumber(list, "doc/par-3")).toBe(0);
    expect(itemNumber(list, null)).toBe(0);
  });

  it("numbers a definition by its own id, since a passage can define several terms", () => {
    const { m, c, defs } = setup();
    const list = navItems("definition", m, c, defs);
    expect(itemNumber(list, P2A2, "d3")).toBe(3);
    expect(itemNumber(list, P2A2)).toBe(2); // without a definition looked at: the first stop on the passage
  });

  it("steps from the stop the reader is on, through stops that share a passage, and goes round", () => {
    const { m, c, defs } = setup();
    const list = navItems("definition", m, c, defs);
    const from = positionOf(null, 1, documentOrder(m));
    expect(stepFrom(list, 2, from, 1)?.definitionId).toBe("d3");   // d2 and d3 share a passage: neither is skipped
    expect(stepFrom(list, 3, from, 1)?.definitionId).toBe("d1");   // round
    expect(stepFrom(list, 1, from, -1)?.definitionId).toBe("d3");
    expect(stepFrom(list, 0, positionOf(null, 4, documentOrder(m)), 1)?.definitionId).toBe("d2"); // on none: the next one after the page
    expect(stepFrom([], 0, from, 1)).toBeNull();
  });

  it("orders the document depth first, and elements the tree does not reach after it", () => {
    const m = model();
    m.elements.push(el("stray", "text", null, [], { pages: [1] }));
    const order = documentOrder(m);
    expect(order.get("doc")).toBe(0);
    expect(order.get(P1A1)! < order.get(P2A1)!).toBe(true);
    expect(order.get("stray")).toBe(m.elements.length - 1);
  });
});

describe("highlight layers", () => {
  const all: Layers = { rules: true, definitions: true, warnings: true };
  const setup = (m = model({ warnings: [{ code: "PARAGRAPH_MARKER_MISSING", severity: "warning", message: "x", element_id: P3 }] })) => {
    const { rules, file } = items({ scope: "document" });
    const c: Coverage = buildCoverage({ model: m, rules, ruleJson: file, definitions: [def("d1", P1A1, [2])] });
    return { m, c, byId: new Map(m.elements.map((e) => [e.id, e])) };
  };

  it("draws nothing for a layer that is off", () => {
    const { c, byId } = setup();
    expect(layerGroups(2, DEFAULT_LAYERS, c, byId, null)).toEqual([]);
  });

  it("draws rules with their meaning and review state, definitions in the definition tone, warnings as their own mark; all ambient", () => {
    const { c, byId } = setup();
    const g = layerGroups(2, all, c, byId, null);
    expect(g).toHaveLength(2); // the definition source and the rule source of the same element are two layers
    expect(g.map((x) => [x.tone, x.status, x.warning ?? false, x.ambient])).toEqual([["definition", undefined, false, true], ["obligation", "pending", false, true]]);
    const w = layerGroups(6, { ...all, rules: false, definitions: false }, c, byId, null);
    expect(w).toHaveLength(1);
    expect(w[0]).toMatchObject({ warning: true, ambient: true, title: "Parser warning: paragraph marker missing" });
  });

  it("leaves out the elements asked to skip (the selected passage is drawn by its own layer)", () => {
    const { c, byId } = setup();
    expect(layerGroups(2, all, c, byId, new Set([P1A1]))).toEqual([]);
  });

  it("draws only elements whose document data holds a box on that page", () => {
    const m = model();
    m.elements = m.elements.map((e) => (e.id === P1A1 ? { ...e, provenance: [box(9, 0, 10, 10, 0)] } : e)); // a box on another page
    const { c, byId } = setup(m);
    expect(layerGroups(2, all, c, byId, null)).toEqual([]);
    const noBox = model();
    noBox.elements = noBox.elements.map((e) => (e.id === P1A1 ? { ...e, provenance: [] } : e));
    const s = setup(noBox);
    expect(layerGroups(2, all, s.c, s.byId, null)).toEqual([]);
  });

  it("gives several rules on one passage the plain highlight and one rule its meaning", () => {
    const boxes = [box(2, 0, 10, 10, 0)];
    expect(ruleGroup(boxes, false, [{ type: "prohibition", role: "primary", state: "accepted", edited: true }])).toEqual({ boxes, approximate: false, tone: "prohibition", status: "accepted", edited: true });
    expect(ruleGroup(boxes, false, [{ type: "obligation", role: "context", state: "accepted", edited: false }]).status).toBeUndefined();
    const several = ruleGroup(boxes, true, [{ type: null, role: "primary", state: null, edited: false }, { type: null, role: "primary", state: null, edited: false }]);
    expect(several.tone).toBeUndefined();
    expect(several.title).toBe("2 extracted rules cite this passage");
    expect(several.approximate).toBe(true);
  });
});
