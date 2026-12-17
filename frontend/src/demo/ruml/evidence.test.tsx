// @vitest-environment jsdom
// "Why this result?" of a RUML result, from the record alone: forbidden conditions are never shown as met.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { summarize } from "./explanation";
import { explainWhy, presentRow, twinValues } from "./evidence";
import { RumlFindingDetails } from "./RumlResultDetails";
import type { RumlRecord, RumlRunResult } from "./rumlApi";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const node = (path: string, role: string, label: string, status: string, operator: string | null = null, expression: string | null = null) =>
  ({ path, role, label, status, operator, src: [], reason: null, expression });

/** A fictional prohibition: the total length must not exceed 15 m (a forbidden state under NOT_AND). */
function forbidden(total: string): RumlRecord {
  const present = Number(total) > 15;
  return {
    ruleId: "r-x", objectId: "Building/b1", objectName: "B1", twinType: "Building", entity: "gebaude", status: present ? "NON_COMPLIANT" : "COMPLIANT",
    validationStatus: present ? "fail" : "pass", decidingNodePath: "1.2", explanation: "", src: ["doc/p"],
    ruleSha256: "a", rumlDocumentId: "d", rumlDocumentSha256: "b", evaluationId: "e", engineResponseSha256: "c", converterVersion: "x",
    mappingId: null, mappingSha256: null, engine: null, inputs: { g__len: Number(total) * 1e6 }, inputIssues: [], unsupported: [],
    nodes: [
      node("1", "root", "root", present ? "false" : "true", "AND"),
      node("1.1", "applicability", "A", "true", "AND"), node("1.1.1", "unconditional", "none", "true", null, "true"),
      node("1.2", "requirement", "forbidden state absent", present ? "false" : "true", "NOT_AND"),
      node("1.2.1", "forbidden-state", "The total length must not exceed 15 m.", present ? "true" : "false", null, "(g__len > 15000000)"),
    ],
    leaves: [{ path: "1.2.1", terms: ["t1", "t2"], comparisons: [{ op: ">", left: "g.len", right: "15 m" }] }],
    terms: { t1: { id: "t1", label: "g.len", kind: "number", source: "engine", value: total, unit: "m" }, t2: { id: "t2", label: "15 m", kind: "number", source: "rule", value: "15", unit: "m" } },
    inputValues: { g__len: { name: "Total length", fact: "g.len", kind: "quantity", value: total, unit: "m" } },
    inputEvidence: { g__len: { fact: "g.len", path: ["plot", "sheds"], derive: "sum", value: `${total}.0`, sources: ["Building/b1", "Plot/p1", "Shed/s1", "Shed/s2"] } },
  } as RumlRecord;
}

describe("explanation from the record", () => {
  it("never shows a present forbidden condition as met or green", () => {
    const r = forbidden("16");
    const rows = summarize(r).rows.map((x) => presentRow(r, x));
    expect(rows.every((x) => x.result !== "Met" && x.tone !== "ok")).toBe(true);
    expect(rows[0]).toMatchObject({ forbidden: expect.stringContaining("> 15"), result: "Present", tone: "bad" });
    const why = explainWhy(r, summarize(r), twinValues(r));
    expect(why.map((s) => s.tone)).toEqual(["neutral", "neutral", "bad", "bad"]);
    expect(why[2].title).toBe("Forbidden condition checked");
    expect(why[3].lines.join(" ")).toMatch(/forbidden condition is present/);
  });

  it("explains an absent forbidden condition as compliant without calling the condition met", () => {
    const r = forbidden("12");
    const rows = summarize(r).rows.map((x) => presentRow(r, x));
    expect(rows[0]).toMatchObject({ result: "Not present", tone: "ok" });
    expect(explainWhy(r, summarize(r), twinValues(r))[3]).toMatchObject({ tone: "ok", title: "Compliant" });
  });

  it("separates the value used from the value read and marks the deciding one", () => {
    const [v] = twinValues(forbidden("16"));
    expect(v).toMatchObject({ name: "Total length", used: "16 m", read: "16.0", derive: "sum", decisive: true, path: ["plot", "sheds"] });
  });
});

describe("the result details", () => {
  let host: HTMLDivElement; let root: Root;
  beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); });

  it("opens with why the result is what it is, and never shows a forbidden condition as met", async () => {
    const r = forbidden("16");
    const result = { records: [r], rules: [], run: {} } as unknown as RumlRunResult;
    const finding = { id: "ruml:r-x:Building/b1", ruleId: "r-x", title: "t", status: "fail", explanation: "", expected: "", observed: "", provenance: { elementIds: [], focusNodeIri: "Building/b1" } };
    await act(async () => root.render(<RumlFindingDetails result={result} finding={finding as never} />));
    const why = host.querySelector(".ruml-details > .cv-why")!;
    expect(why.textContent).toContain("Forbidden condition checked");
    expect(why.textContent).toContain("Non-compliant");
    expect(why.textContent).toContain("the forbidden condition is present");
    expect(why.textContent).not.toMatch(/\bmet\b/i);
  });
});
