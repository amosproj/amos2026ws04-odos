import { describe, expect, it } from "vitest";
import { readJsonFile } from "./jsonFiles";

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
