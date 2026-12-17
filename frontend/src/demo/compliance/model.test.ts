// The Compliance Analysis workspace's arrangement of a report: counts, groups, order, search and the numbers a threshold bar may show.
// Nothing here may decide or change a status: these tests pin that the functions only arrange what the engine reported.
import { describe, expect, it } from "vitest";
import type { ValidationFinding } from "../RuleValidationResults";
import {
  agreesWith, availableDims, citationParagraph, countStatuses, findingItem, groupFindingsByRule, groupRows, matchesQuery, rowInfo, share, sortItems,
  thresholdOf, thresholdScale, type ResultItem, type RowInfo,
} from "./model";

const finding = (id: string, ruleId: string, status: ValidationFinding["status"], extra: Partial<ValidationFinding> = {}): ValidationFinding => ({
  id, ruleId, title: `Rule ${ruleId}`, citation: null, status, explanation: `${status} because`, ...extra,
});

describe("thresholdOf: only exact ordering comparisons in one unit get a bar", () => {
  it("reads an upper and a lower limit with their unit", () => {
    expect(thresholdOf("≤ 15 m", "16 m")).toEqual({ op: "≤", limit: 15, actual: 16, unit: "m", limitText: "15 m", actualText: "16 m" });
    expect(thresholdOf("≥ 4.2 m", "4.19 m")).toMatchObject({ op: "≥", limit: 4.2, actual: 4.19 });
    expect(thresholdOf("> 2", "3")).toMatchObject({ op: ">", limit: 2, actual: 3, unit: "" });
  });
  it.each([
    ["≤ 15 m", "16 cm", "different units"],
    ["≤ 15 m", "≈ 16 m", "an approximate value"],
    ["= 3", "3", "equality is no threshold"],
    ["≠ 3", "4", "inequality is no threshold"],
    ["is one of [\"1\",\"2\"]", "3", "membership"],
    ["yes", "no", "a yes/no requirement"],
    ["≥ 4.2 m", "unknown", "an unknown value"],
    ["≥ -1 m", "2 m", "a negative limit"],
    ["≥ 1 m", "—", "nothing compared"],
  ])("gives no bar for %s vs %s (%s)", (required, actual) => {
    expect(thresholdOf(required, actual)).toBeNull();
  });
  it("places limit and value on a scale from 0 with room above the larger one", () => {
    const { limitPct, actualPct } = thresholdScale(thresholdOf("≤ 15 m", "16 m")!);
    expect(actualPct).toBeCloseTo(100 / 1.2);
    expect(limitPct).toBeCloseTo((15 / 19.2) * 100);
    expect(limitPct).toBeLessThan(actualPct); // the value lies beyond the upper limit, as reported
  });
});

describe("rows and counts", () => {
  it("counts every status, and shares name no figure without a denominator", () => {
    expect(countStatuses([{ status: "pass" }, { status: "fail" }, { status: "fail" }])).toEqual({ pass: 1, fail: 2, needs_data: 0, not_applicable: 0 });
    expect(share(1, 3)).toBe("33.3 %");
    expect(share(1, 0)).toBe("–");
  });

  it("SHACL: one row per rule with the worst status of its findings, the findings kept", () => {
    const rows = groupFindingsByRule([finding("a", "r1", "pass"), finding("b", "r1", "fail", { observed: "2.5 m" }), finding("c", "r2", "not_applicable")]);
    expect(rows.map((r) => [r.id, r.status, r.findings!.length])).toEqual([["r1", "fail", 2], ["r2", "not_applicable", 1]]);
    expect(rows[0].value).toBe("2.5 m");
  });

  it("RUML: one row per finding, its status unchanged", () => {
    const f = finding("ruml:r1:o1", "r1", "needs_data", { provenance: { focusNodeIri: "Room/o1" } });
    expect(findingItem(f)).toMatchObject({ id: "ruml:r1:o1", status: "needs_data", property: "Room/o1", finding: f });
  });
});

describe("legal places, search, groups and order", () => {
  const items: ResultItem[] = [
    findingItem(finding("f1", "r-6-5", "pass", { citation: "§ 6 Abs. 5" })),
    findingItem(finding("f2", "r-6-5", "fail", { citation: "§ 6 Abs. 5" })),
    findingItem(finding("f3", "r-33-1", "needs_data", { citation: "§ 33 Abs. 1" })),
    findingItem(finding("f4", "r-7-1", "pass", { citation: "§ 7" })),
  ];
  const objects: Record<string, { objectName: string; objectType: string }> = {
    f1: { objectName: "Wall north", objectType: "Wall" }, f2: { objectName: "Wall south", objectType: "Wall" },
    f3: { objectName: "Main stair", objectType: "Stair" }, f4: { objectName: "Room 1", objectType: "Room" },
  };
  const info = new Map<string, RowInfo>(items.map((i) => [i.id, rowInfo(i, (f) => objects[f.id])]));
  const infoOf = (id: string) => info.get(id);

  it("finds the paragraph of a citation when the engine names no legal place", () => {
    expect(citationParagraph("§ 6 Abs. 5")).toBe("§ 6");
    expect(citationParagraph("Art. 12a Satz 1")).toBe("Art. 12a");
    expect(citationParagraph("doc/r-9.9")).toBeNull();
  });

  it("searches words anywhere, and a paragraph exactly", () => {
    expect(items.filter((i) => matchesQuery(info.get(i.id), "§ 6")).map((i) => i.id)).toEqual(["f1", "f2"]);
    expect(items.filter((i) => matchesQuery(info.get(i.id), "§ 3")).map((i) => i.id)).toEqual([]); // not § 33
    expect(items.filter((i) => matchesQuery(info.get(i.id), "stair")).map((i) => i.id)).toEqual(["f3"]);
    expect(items.filter((i) => matchesQuery(info.get(i.id), "§ 6 south")).map((i) => i.id)).toEqual(["f2"]);
    expect(items.every((i) => matchesQuery(info.get(i.id), "  "))).toBe(true);
  });

  it("groups the most non-compliant first, then undecided, paragraphs in legal order on a tie", () => {
    expect(groupRows(items, "paragraph", infoOf).map((g) => [g.key, g.total, g.counts.fail])).toEqual([["§ 6", 2, 1], ["§ 33", 1, 0], ["§ 7", 1, 0]]);
    expect(groupRows(items, "objectType", infoOf).map((g) => g.key)).toEqual(["Wall", "Stair", "Room"]);
  });

  it("offers a grouping only when it splits the results", () => {
    expect(availableDims(items, infoOf)).toEqual(["paragraph", "objectType", "object"]);
    const one = items.slice(0, 2); // one paragraph, one type: only the objects differ
    expect(availableDims(one, infoOf)).toEqual(["object"]);
  });

  it("sorts by severity (stable), legal order or rule id without changing a row", () => {
    expect(sortItems(items, "severity", infoOf).map((i) => i.id)).toEqual(["f2", "f3", "f1", "f4"]);
    expect(sortItems(items, "legal", infoOf).map((i) => i.id)).toEqual(["f1", "f2", "f4", "f3"]);
    expect(sortItems(items, "rule", infoOf).map((i) => i.finding!.ruleId)).toEqual(["r-6-5", "r-6-5", "r-7-1", "r-33-1"]);
    expect(items.map((i) => i.id)).toEqual(["f1", "f2", "f3", "f4"]); // the input is untouched
  });
});

describe("agreesWith: a comparison is only drawn in a tone the engine status confirms", () => {
  const req = (tone: "ok" | "bad" | "neutral" | "unknown") => ({ kind: "requirement" as const, label: "x", required: "≤ 15 m", actual: "16 m", tone });
  it.each([
    ["fail", "bad", true], ["fail", "ok", false], ["pass", "ok", true], ["pass", "bad", false],
    ["needs_data", "unknown", true], ["needs_data", "ok", false], ["not_applicable", "bad", false],
  ] as const)("%s with tone %s → %s", (status, tone, expected) => {
    expect(agreesWith(req(tone), status)).toBe(expected);
  });
  it("never questions an applicability condition", () => {
    expect(agreesWith({ ...req("bad"), kind: "applicability" }, "pass")).toBe(true);
  });
});
