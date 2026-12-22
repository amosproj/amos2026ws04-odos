// A RUML run as the report the results page shows.
import { describe, expect, it } from "vitest";
import { rumlReport, type RumlRunResult } from "./rumlApi";

const reported = (title: string, expected: string | null) =>
  rumlReport({ report: { twinName: "t.json", ruleSourceName: "r.json", findings: [{ id: "f1", ruleId: "r-1", title, expected, status: "fail", explanation: "" }] } } as unknown as RumlRunResult).findings[0].title;

describe("the title of a RUML finding", () => {
  const text = `Every machine must have ${"one or more emergency stop devices, ".repeat(6)}so that danger can be averted.`;
  it("is the whole rule text where an earlier version saved only its first 160 characters", () => {
    expect(reported(text.slice(0, 160), text)).toBe(text);
  });
  it("stays as it was reported otherwise", () => {
    expect(reported("A short title", "A short title with more behind it")).toBe("A short title");
    expect(reported("x".repeat(160), text)).toBe("x".repeat(160)); // another text of the same length
    expect(reported(text.slice(0, 160), null)).toBe(text.slice(0, 160));
  });
});
