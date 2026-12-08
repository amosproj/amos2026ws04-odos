import { describe, expect, it } from "vitest";
import { demoItems, demoRuleJson, demoTwinJson } from "./RuleValidationResults";
import { readJsonFile } from "./jsonFiles";

describe("validation preview examples", () => {
  it("uses unique IDs so one decision cannot attach to two sample findings", () => {
    expect(new Set(demoItems.map(item => item.id)).size).toBe(demoItems.length);
    expect(demoItems.filter(item => item.status === "needs_data")).toHaveLength(20);
    expect(demoItems).toHaveLength(22);
  });
  it("shows matching facts and units in the rule and twin snippets", () => {
    for (const item of demoItems) {
      const [fact, limit] = demoRuleJson(item).require.args as [{ fact: string }, { value: number; unit: string }];
      const twin = demoTwinJson(item);
      const property = (twin.properties as Record<string, { value: number; unit: string }>)[fact.fact.split(".")[1]!]!;
      expect(property.unit).toBe(limit.unit);
      if (item.status === "pass") expect(property.value).toBeGreaterThanOrEqual(limit.value);
      if (item.status === "fail") expect(property.value).toBeLessThan(limit.value);
    }
  });
});

describe("local JSON syntax checks", () => {
  const file = (text: string, name = "twin.json") => ({ name, size: text.length, text: async () => text }) as File;
  it("reads JSON including UTF-8 BOM without evaluating it", async () => {
    expect(await readJsonFile(file('\uFEFF{"rooms":[]}'))).toEqual({ rooms: [] });
  });
  it("rejects malformed, empty and primitive files", async () => {
    for (const text of ['{"rooms":', '', 'null', 'true']) await expect(readJsonFile(file(text))).rejects.toThrow();
  });
  it("requires a JSON filename", async () => {
    await expect(readJsonFile(file('{}', 'data.txt'))).rejects.toThrow("Choose a JSON file");
  });
});
