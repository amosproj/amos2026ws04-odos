// @vitest-environment jsdom
// The explanation panels of a RUML result: "Why this result?" from the record alone, forbidden conditions never shown as
// met, the twin evidence (used vs read vs original JSON, which is shown only from the run's own file), and the flow.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { summarize } from "./explanation";
import { explainWhy, nodeState, presentRow, twinValues, walkTwin } from "./evidence";
import { RumlFindingDetails } from "./RumlResultDetails";
import { indexTwin, loadRunTwin } from "./twinSource";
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

const TWIN = [
  { "@id": "Building/b1", "@type": "Building", plot: "Plot/p1", height_m: 9 },
  { "@id": "Plot/p1", "@type": "Plot", sheds: ["Shed/s1", "Shed/s2"], area: 500 },
  { "@id": "Shed/s1", length_m: 9 }, { "@id": "Shed/s2", length_m: 7 },
  { "@id": "Wall/w1", building: "Building/b1" },
];

describe("explanation from the record", () => {
  it("never shows a present forbidden condition as met or green", () => {
    const r = forbidden("16");
    const rows = summarize(r).rows.map((x) => presentRow(r, x));
    expect(rows.every((x) => x.result !== "Met" && x.tone !== "ok")).toBe(true);
    expect(rows[0]).toMatchObject({ forbidden: expect.stringContaining("> 15"), result: "Present", tone: "bad" });
    expect(nodeState(r, r.nodes[4])).toEqual({ text: "present", tone: "bad" });
    const why = explainWhy(r, summarize(r), twinValues(r));
    expect(why.map((s) => s.tone)).toEqual(["neutral", "neutral", "bad", "bad"]);
    expect(why[2].title).toBe("Forbidden condition checked");
    expect(why[3].lines.join(" ")).toMatch(/forbidden condition is present/);
  });

  it("explains an absent forbidden condition as compliant without calling the condition met", () => {
    const r = forbidden("12");
    const rows = summarize(r).rows.map((x) => presentRow(r, x));
    expect(rows[0]).toMatchObject({ result: "Not present", tone: "ok" });
    expect(nodeState(r, r.nodes[4]).text).toBe("not present");
    expect(explainWhy(r, summarize(r), twinValues(r))[3]).toMatchObject({ tone: "ok", title: "Compliant" });
  });

  it("colours only the nodes that justify the result: an unselected case of a compliant result is not a red cross", () => {
    const r = forbidden("12");
    const cases = { ...r, nodes: [node("1", "root", "root", "true", "AND"), node("1.1", "applicability", "A", "true"),
      node("1.2", "requirement", "R", "true", "OR"), node("1.2.1", "cases-branch", "Fall 1", "false", "AND"), node("1.2.2", "part", "sonst", "true")], leaves: [] } as RumlRecord;
    expect(nodeState(cases, cases.nodes[3])).toEqual({ text: "does not hold", tone: "neutral" });
    expect(nodeState(cases, cases.nodes[4])).toEqual({ text: "holds", tone: "ok" });
    expect(nodeState(cases, cases.nodes[0])).toEqual({ text: "compliant", tone: "ok" });
  });

  it("separates the value used from the value read and marks the deciding one", () => {
    const [v] = twinValues(forbidden("16"));
    expect(v).toMatchObject({ name: "Total length", used: "16 m", read: "16.0", derive: "sum", decisive: true, path: ["plot", "sheds"] });
  });
});

describe("the original twin", () => {
  const objects = indexTwin(TWIN)!;
  it("follows the recorded path, also inverse steps, and lists the keys it used", () => {
    const w = walkTwin(objects, "Building/b1", ["plot", "sheds"]);
    expect(w.visits.map((v) => [v.id, v.keys])).toEqual([["Building/b1", ["plot"]], ["Plot/p1", ["sheds"]], ["Shed/s1", []], ["Shed/s2", []]]);
    expect(w.end).toEqual(["Shed/s1", "Shed/s2"]);
    const inv = walkTwin(objects, "Wall/w1", ["building", "^plot"]);
    expect(inv.visits.map((v) => v.id)).toEqual(["Wall/w1", "Building/b1"]); // nothing lists b1 in "plot": the path stops
    expect(inv.end).toBeNull();
    expect(walkTwin(objects, "Shed/s1", ["^sheds"]).visits.map((v) => [v.id, v.keys])).toEqual([["Shed/s1", []], ["Plot/p1", ["sheds"]]]);
    expect(walkTwin(objects, "Nope/x", ["a"])).toEqual({ visits: [], end: null });
  });

  const resultWith = (sha256: string | undefined) => ({ run: { inputs: { twin: sha256 ? { sha256, name: "t.json" } : undefined } } }) as unknown as RumlRunResult;
  const bytes = JSON.stringify(TWIN);
  const hash = async (t: string) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t)))].map((b) => b.toString(16).padStart(2, "0")).join("");

  it("uses a file only when its SHA-256 is the one the run recorded", async () => {
    const sha = await hash(bytes);
    const ok = await loadRunTwin(resultWith(sha), { localFile: new File([bytes], "mine.json") });
    expect(ok.ok && ok.twin.objects.size).toBe(5);
    const other = await loadRunTwin(resultWith(sha), { fetchStored: async () => new Blob([bytes + " "]) });
    expect(other).toEqual({ ok: false, reason: expect.stringMatching(/different SHA-256/) });
    expect((await loadRunTwin(resultWith(undefined), {})).ok).toBe(false);
    expect((await loadRunTwin(resultWith(sha), {})).ok).toBe(false);
  });
});

describe("the result details", () => {
  let host: HTMLDivElement; let root: Root;
  beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); });

  it("shows why, the evidence, the flow and collapsed advanced details, and loads the original JSON on request", async () => {
    const r = forbidden("16");
    const result = { records: [r], rules: [], run: {} } as unknown as RumlRunResult;
    const finding = { id: "ruml:r-x:Building/b1", ruleId: "r-x", title: "t", status: "fail", explanation: "", expected: "", observed: "", provenance: { elementIds: [], focusNodeIri: "Building/b1" } };
    const loadTwin = async () => ({ ok: true as const, twin: { name: "t.json", sha256: "x", objects: indexTwin(TWIN)! } });
    await act(async () => root.render(<RumlFindingDetails result={result} finding={finding as never} loadTwin={loadTwin} />));
    expect(host.querySelector(".cv-why")!.textContent).toContain("Forbidden condition checked");
    expect(host.textContent).not.toMatch(/\bMet\b/);
    const advanced = host.querySelector<HTMLDetailsElement>(".cv-fold-advanced")!;
    expect(advanced.open).toBe(false);
    expect(advanced.textContent).toContain("Node trace (5 nodes, complete)");
    expect(advanced.textContent).toContain("16000000"); // the raw (scaled) engine input is kept
    expect(host.querySelector(".cv-flow .ruml-why-values")!.textContent!.trim()).toBe("· 16 m > 15 m");
    const show = [...host.querySelectorAll("button")].find((b) => b.textContent === "Show original JSON")!;
    await act(async () => { show.click(); });
    await act(async () => { await Promise.resolve(); });
    expect([...host.querySelectorAll(".cv-raw-used")].map((e) => e.textContent!.trim())).toEqual(['"plot": "Plot/p1",', '"sheds": ["Shed/s1","Shed/s2"],']);
    expect(host.querySelector(".cv-raw")!.textContent).toContain("Shed/s1");
  });
});
