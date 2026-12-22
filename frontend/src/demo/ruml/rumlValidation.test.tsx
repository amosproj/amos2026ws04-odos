// @vitest-environment jsdom
// The SHACL / RUML engine selector on the validation step, against a fake backend that records every request: SHACL keeps
// its preview and never calls the RUML API; RUML shows the engine state, the input check with the withheld (unconfirmed)
// mapping entries, the run's progress and failures, and the results page lists exactly the backend's findings.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DemoApp from "../DemoApp";
import { legal, model, STORED } from "../ruleTestData";
import type { RuleCounts, RumlRun, RumlRunResult, RunInputs } from "./rumlApi";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));

const json = (body: unknown, code = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json", ...headers } });

const PROVENANCE = { status: "verified" as const, reason: null, binarySha256: "9f93499c5afdbfc22e6e6e2f51863cca7b3170bcdfd489602261bb534401535a",
  cliVersion: "0.0.1", engineCrate: "ruml-parser", engineVersion: "0.3.0", target: "aarch64-unknown-linux-gnu" };

const INPUTS: RunInputs = {
  ruleSource: { kind: "job", ruleSet: "approved", review: { approved: 3, reviewed: 0, draft: 0, unrecorded: 0 }, name: "Gesetz.approved.rules.json",
    sha256: "a".repeat(64), jobId: "j1", rules: 3, document: "fictional" },
  twin: { kind: "upload", name: "twin03.json", sha256: "b".repeat(64), objects: 12 },
  mapping: { id: "fts1-twin03", name: "fts1-twin03.mapping.json", sha256: "c".repeat(64), confirmedFacts: 28,
    unconfirmed: { "edge.platform_height": "open assumption A-4", "guard.g_min": "unmapped: derived from H_P" },
    unconfirmedTypes: {}, assumptions: { "A-1": { status: "accepted", risk: "wrong_fail", text: "closed world" },
      "A-4": { status: "open", risk: "none", text: "The platform height of an edge is its platform's height." } }, issues: [] },
  schema: null,
};

const run = (status: RumlRun["status"], extra: Partial<RumlRun> = {}): RumlRun => ({
  id: "run1", status, experimental: true, createdAt: "2026-12-10T12:00:00Z", startedAt: null, finishedAt: null,
  progress: { done: 1, total: 3, currentRule: "r-5.2.2" }, inputs: INPUTS, clock: "2026-12-10T12:00:00Z", engine: PROVENANCE,
  converterVersion: "odos-ruml-converter/0.3.1", error: null, counts: null, rules: null, conclusion: null, conclusionReason: null, ...extra });

const COUNTS: RuleCounts = { total: 2, evaluated: 1, notEvaluated: 1, unmappedSubject: 0, unconfirmedMapping: 0, noTwinObjects: 0, error: 0 };

const record = (ruleId: string, objectId: string, status: string, validationStatus: RumlRunResult["records"][0]["validationStatus"], extra = {}) => ({
  ruleId, objectId, twinType: "PlatformEdge", entity: "edge", status, validationStatus, decidingNodePath: "1.2",
  explanation: `${status} explanation`, src: [`doc/${ruleId}`], ruleSha256: "d".repeat(64), rumlDocumentId: `odos-${ruleId}`,
  rumlDocumentSha256: "e".repeat(64), evaluationId: "f".repeat(64), nodes: [{ path: "1", role: "root", label: "rule", status: "true", src: [] },
    { path: "1.2", role: "requirement", label: "height", status: "true", src: [] }], inputs: { "edge.height": 1100 },
  inputEvidence: { "edge.height": ["PlatformEdge/e1.height_mm"] }, inputIssues: [], unsupported: [], engineResponseSha256: "0".repeat(64),
  converterVersion: "odos-ruml-converter/0.3.1", mappingId: "fts1-twin03", mappingSha256: "c".repeat(64), engine: PROVENANCE, ...extra });

const finding = (r: ReturnType<typeof record>, title: string) => ({ id: `ruml:${r.ruleId}:${r.objectId}`, ruleId: r.ruleId, title,
  citation: r.src.join(", "), status: r.validationStatus!, explanation: r.explanation, observed: "applicability (1.1) = true", expected: title,
  provenance: { elementIds: r.src, focusNodeIri: r.objectId, resultPath: r.decidingNodePath, shapeId: r.rumlDocumentId } });

const passed = record("r-5.2.2", "PlatformEdge/e1", "COMPLIANT", "pass");
const failed = record("r-6.1.1", "Guardrail/g1", "NON_COMPLIANT", "fail");
const withheld = record("r-7.2.1", "PlatformEdge/e2", "UNKNOWN", "needs_data", {
  inputIssues: [{ source: "binding", datapoint: "edge", fact: "edge.platform_height", code: "unconfirmed_mapping", message: "edge.platform_height: open assumption A-4" }] });
const advisory = record("r-8.1.3", "Gate/x", "RECOMMENDATION_MET", null);

const RESULT: RumlRunResult = {
  run: run("completed", { progress: { done: 3, total: 3, currentRule: null }, counts: { COMPLIANT: 1, NON_COMPLIANT: 1, UNKNOWN: 1, RECOMMENDATION_MET: 1 },
    rules: COUNTS, conclusion: "conclusive" }),
  report: { twinName: "twin03.json", ruleSourceName: "Gesetz.rules.json", summary: { totalRules: 3, totalFindings: 3, pass: 1, fail: 1, needs_data: 1, not_applicable: 0 },
    findings: [finding(passed, "Height at least 1100 mm"), finding(failed, "Gap at most 500 mm"), finding(withheld, "Guard where H_P > 500 mm")] },
  records: [passed, failed, withheld, advisory] as RumlRunResult["records"],
  rules: [{ ruleId: "r-5.2.2", text: null, src: [], outcome: "evaluated", reviewStatus: "approved", notes: [], records: 1, unsupported: [], error: null },
    { ruleId: "r-7.2.1", text: null, src: [], outcome: "evaluated", reviewStatus: "approved", notes: [], records: 1, unsupported: [], error: null },
    { ruleId: "r-13-2", text: null, src: [], outcome: "not_evaluated", reviewStatus: "approved", notes: [], records: 0, unsupported: [{ pointer: "/require", construct: "/", reason: "division by a measured value" }], error: null }],
};

/** A finished run in which nothing was evaluated: one rule per reason, and the needs-review findings that say why. */
const waiting = record("r-9.9", "Stair/s1", "UNKNOWN_APPLICABILITY", "needs_data", { engineResponseSha256: null, engine: null, nodes: [] });
const NOTHING: RumlRunResult = {
  run: run("completed", { progress: { done: 5, total: 5, currentRule: null }, counts: { UNKNOWN_APPLICABILITY: 1 },
    rules: { total: 5, evaluated: 0, notEvaluated: 1, unmappedSubject: 1, unconfirmedMapping: 1, noTwinObjects: 1, error: 1 }, conclusion: "inconclusive",
    conclusionReason: "No rule was evaluated by the engine (1 use constructs the converter does not support; 1 have a subject the mapping does not cover). This is not a compliance result." }),
  report: { twinName: "twin03.json", ruleSourceName: "Gesetz.approved.rules.json", summary: { totalRules: 1, totalFindings: 1, pass: 0, fail: 0, needs_data: 1, not_applicable: 0 },
    findings: [finding(waiting, "Stairs need a rise")] },
  records: [waiting] as RumlRunResult["records"],
  rules: ["not_evaluated", "unmapped_subject", "unconfirmed_mapping", "no_twin_objects", "error"].map((outcome, n) => ({
    ruleId: `r-${n + 1}`, text: null, src: [], outcome: outcome as RumlRunResult["rules"][0]["outcome"], reviewStatus: "approved", notes: [], records: 0,
    unsupported: outcome === "not_evaluated" ? [{ pointer: "/require", construct: "/", reason: "division" }] : [],
    error: outcome === "error" ? { code: "DocumentRejected", message: "rejected" } : null })),
};

type Backend = { engine: "available" | "disabled" | "unavailable" | "missing"; check: Response | null; runs: RumlRun[]; calls: string[]; forms: FormData[] };
let backend: Backend;

function install(engine: Backend["engine"], opts: { check?: () => Response; runs?: RumlRun[]; result?: RumlRunResult } = {}) {
  backend = { engine, check: null, runs: opts.runs ?? [run("running"), run("completed")], calls: [], forms: [] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    backend.calls.push(`${init?.method ?? "GET"} ${url}`);
    if (init?.body instanceof FormData) backend.forms.push(init.body);
    if (url === "/api/documents") return json([{ id: "j1", filename: "Gesetz.pdf", status: "completed", created_at: "2026-11-11T10:00:00Z" }]);
    if (url === "/api/jobs/j1") return json({ id: "j1", filename: "Gesetz.pdf", status: "completed", stage: null, message: null, persistent: true });
    if (url.endsWith("/pdf")) return new Response("%PDF-1.7");
    if (url.endsWith("/files/document_model.json")) return json(model);
    if (url.endsWith("/files/document.json")) return json(legal);
    if (url.endsWith("/files/rules.json")) return json(STORED);
    if (url === "/api/ruml/status") {
      if (backend.engine === "missing") return json({ detail: "Not Found" }, 404);
      return json({ experimental: true, converterVersion: "odos-ruml-converter/0.3.1",
        engine: { state: backend.engine, reason: backend.engine === "available" ? null : backend.engine === "disabled"
          ? "no RUML engine configured" : "RUML engine /opt/odos-ruml/ruml-cli does not exist or is not a file",
        provenance: backend.engine === "available" ? PROVENANCE : null } });
    }
    if (url === "/api/ruml/check") return opts.check ? opts.check() : json(INPUTS);
    if (url === "/api/ruml/validations") return json(run("queued"), 202);
    if (url === "/api/ruml/validations/run1") return json(backend.runs.length > 1 ? backend.runs.shift() : backend.runs[0]);
    if (url === "/api/ruml/validations/run1/result") return json(opts.result ?? RESULT);
    return json({ detail: "not found" }, 404);
  }));
}

let host: HTMLElement;
let root: Root;
const settle = async () => { for (let i = 0; i < 20; i++) await act(async () => { await Promise.resolve(); }); };
const text = () => host.textContent ?? "";
const button = (name: string) => [...host.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim() === name);
const press = async (el: HTMLElement) => { await act(async () => { el.click(); }); await settle(); };
const click = async (name: string) => { const b = button(name); if (!b) throw new Error(`no button "${name}" in: ${text()}`); await press(b); };
const engine = async (value: "shacl" | "ruml") => press(host.querySelector<HTMLInputElement>(`input[name="validation-engine"][value="${value}"]`)!);
const pick = async (label: string, file: File) => {
  const input = host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
  Object.defineProperty(input, "files", { value: [file], configurable: true });
  await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
  await settle();
  await vi.waitFor(() => expect(text()).not.toContain("Checking JSON syntax"));
};
const ruml = () => backend.calls.filter((c) => c.includes("/api/ruml"));
/** A finished run opens nothing by itself: it is announced, and the user opens its results. */
const openResults = async () => {
  await vi.waitFor(() => expect(text()).toContain("RUML validation finished"), { timeout: 4000 });
  expect(text()).not.toContain("Compliance Analysis");
  expect(ruml()).not.toContain("GET /api/ruml/validations/run1/result");
  await click("Open results");
  await vi.waitFor(() => expect(text()).toContain("Compliance Analysis"));
};
/** the status tiles of the results: label and figure */
const tiles = () => [...host.querySelectorAll(".cv-tile")].map((t) => `${t.querySelector(".insight-text > span")!.textContent} ${t.querySelector("strong")!.textContent}`);
const tile = (label: string) => [...host.querySelectorAll<HTMLButtonElement>(".cv-tile .insight-main")].find((b) => b.textContent!.includes(label))!;

async function openValidation() {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(<DemoApp />); });
  await settle();
  await click("Open Gesetz.pdf");
  await press([...host.querySelectorAll<HTMLButtonElement>(".rex-step-link")][4]);
}

async function chooseRumlFiles() {
  await engine("ruml");
  await pick("Digital twin JSON file", new File(['[{"@id":"PlatformEdge/e1","@type":"PlatformEdge"}]'], "twin03.json"));
  await pick("RUML mapping JSON file", new File(['{"mappingFormat":"odos-twin-mapping"}'], "fts1-twin03.mapping.json"));
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:test");
  URL.revokeObjectURL = vi.fn();
  window.scrollTo = vi.fn() as never;
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe("validation engine selector", () => {
  it("keeps SHACL as the default and never calls the RUML API for it", async () => {
    install("available");
    await openValidation();
    expect(host.querySelector<HTMLInputElement>('input[value="shacl"]')!.checked).toBe(true);
    expect(button("Run validation")!.disabled).toBe(true);
    expect(text()).toContain("Choose a digital twin.");
    await pick("Digital twin JSON file", new File(["{}"], "school.json"));
    expect(button("Run validation")!.disabled).toBe(false);
    expect(ruml()).toEqual([]);
  });

  it("RUML without an engine: says so, still checks the inputs, and cannot run", async () => {
    install("disabled");
    await openValidation();
    await engine("ruml");
    expect(text()).toContain("RUML engine not enabled");
    expect(text()).toContain("Choose a digital twin (step 2).");
    await chooseRumlFiles();
    expect(text()).toContain("A-4 open"); // A-4 open: its values are withheld
    expect(text()).toContain("Unconfirmed mapping: these values are withheld and stay unknown.");
    expect(button("Run RUML validation")!.disabled).toBe(true);
    expect(ruml()).toEqual(["GET /api/ruml/status", "POST /api/ruml/check"]);
    // the document's extracted rules are read on the server; the files go as they are
    const sent = backend.forms[0];
    expect(sent.get("rulesJobId")).toBe("j1");
    expect(sent.get("ruleSet")).toBe("approved"); // approved rules unless the draft option is chosen
    expect(sent.get("rules")).toBeNull();
    expect((sent.get("mapping") as File).name).toBe("fts1-twin03.mapping.json");
  });

  it("RUML: an unavailable engine and an unreachable RUML API are reported", async () => {
    install("unavailable");
    await openValidation();
    await engine("ruml");
    expect(text()).toContain("RUML engine unavailable. RUML engine /opt/odos-ruml/ruml-cli does not exist");
    act(() => root.unmount());
    host.remove();
    window.history.replaceState(null, "", "/");
    install("missing");
    await openValidation();
    await engine("ruml");
    expect(text()).toContain("RUML API not available.");
  });

  it("RUML: a mapping the backend refuses shows its reasons and cannot run", async () => {
    install("available", { check: () => json({ detail: "The mapping does not fit the twin schema or the rule set.", code: "invalid_mapping",
      issues: [{ severity: "error", where: "entities.guard", message: "class NoSuchClass is not in the twin schema" }] }, 422, { "X-ODOS-Error": "invalid_mapping" }) });
    await openValidation();
    await chooseRumlFiles();
    expect(text()).toContain("The mapping does not fit the twin schema or the rule set.");
    expect(text()).toContain("class NoSuchClass is not in the twin schema");
    expect(button("Run RUML validation")!.disabled).toBe(true);
  });

  it("RUML: runs with progress and shows exactly the engine's findings with their evidence", async () => {
    install("available");
    await openValidation();
    await chooseRumlFiles();
    expect(text()).toContain("RUML engine available · build verified · ruml-parser 0.3.0");
    await click("Run RUML validation");
    await openResults();
    expect(ruml()).toContain("POST /api/ruml/validations");
    expect(ruml()).toContain("GET /api/ruml/validations/run1/result");

    expect(text()).toContain("RUML engine (experimental)");
    expect(text()).toContain("1 evaluated · 1 not evaluated (unsupported)");
    expect(text()).toContain("approved rules (accepted in Rule Review)");
    expect(text()).not.toContain("Inconclusive");
    expect(text()).toContain("worst status of each rule's findings: 1 non-compliant · 1 need review · 1 compliant · 0 not applicable (3 rules with findings)");
    expect(text()).toContain("r-13-2 not evaluated, the converter does not support: / at /require");
    expect(text()).toContain("1 recommendation and permission results (not part of the compliance counts)");
    expect(tiles()).toEqual(["All results 3", "Non-compliant 1", "Needs review 1", "Compliant 1"]);
    await click("Show chart");
    expect(text()).toContain("not a legal compliance rate"); // shares of results are never a compliance rate
    // the withheld finding, with its evidence
    await press(tile("Needs review"));
    expect(text()).toContain("Guard where H_P > 500 mm");
    expect(text()).toContain("Rule reviewapproved"); // each finding says whether its rule is approved
    expect(text()).toContain("Unconfirmed mapping: edge.platform_height: open assumption A-4");
    expect(text()).toContain("UNKNOWN");
    expect(text()).toContain("doc/r-7.2.1");
    expect(text()).toContain("verified build · ruml-parser 0.3.0");
    await press(tile("Non-compliant"));
    expect(text()).toContain("Gap at most 500 mm");
    expect(text()).toContain("NON_COMPLIANT");
    await press(host.querySelector<HTMLElement>(".cv-accept")!);
    expect(host.querySelector(".cv-accept")!.getAttribute("aria-pressed")).toBe("true");

    // back on the inputs the run is no longer announced: its results were opened
    await click("Validation inputs");
    expect(text()).not.toContain("RUML validation finished");
    expect(text()).toContain("twin03.json");
  });

  it("RUML: a failed run shows the engine's failure and no results", async () => {
    install("available", { runs: [run("failed", { error: { code: "engine_EngineTimeout", message: "RUML engine did not answer within 60 s" } })] });
    await openValidation();
    await chooseRumlFiles();
    await click("Run RUML validation");
    await vi.waitFor(() => expect(text()).toContain("The RUML validation failed: RUML engine did not answer within 60 s"));
    expect(text()).not.toContain("Compliance Analysis");
    expect(ruml()).not.toContain("GET /api/ruml/validations/run1/result");
  });

  it("RUML: a document's rules are the approved ones; drafts only through the labelled experimental option", async () => {
    install("available");
    await openValidation();
    await chooseRumlFiles();
    const choice = (value: string) => host.querySelector<HTMLInputElement>(`input[name="ruml-rule-set"][value="${value}"]`)!;
    expect(choice("approved").checked).toBe(true);
    expect(text()).toContain("approved rules (accepted in Rule Review)");
    expect(text()).not.toContain("DRAFT rules");
    expect(backend.forms.map((f) => f.get("ruleSet"))).toEqual(["approved"]);

    await press(choice("draft"));
    expect(text()).toContain("Draft rules Experimental");
    expect(text()).toContain("These rules have not been reviewed or approved.");
    expect(backend.forms.map((f) => f.get("ruleSet"))).toEqual(["approved", "draft"]); // the inputs were checked again, as drafts
    install("available");
  });

  it("RUML: when no rule is approved the check says so and nothing falls back to the drafts", async () => {
    install("available", { check: () => json({ detail: "No rule of this document is approved yet, so there is nothing to validate. Accept rules in Rule Review, or choose the draft rules (experimental, unreviewed).",
      code: "no_approved_rules", issues: [] }, 422, { "X-ODOS-Error": "no_approved_rules" }) });
    await openValidation();
    await chooseRumlFiles();
    expect(text()).toContain("No rule of this document is approved yet");
    expect(button("Run RUML validation")!.disabled).toBe(true);
    expect(host.querySelector<HTMLInputElement>('input[name="ruml-rule-set"][value="approved"]')!.checked).toBe(true); // still approved: it did not switch by itself
    expect(backend.forms.map((f) => f.get("ruleSet"))).toEqual(["approved"]);
    expect(ruml()).not.toContain("POST /api/ruml/validations");
  });

  it("RUML: a run that evaluated no rule is shown as inconclusive, never as compliance, and says why", async () => {
    install("available", { result: NOTHING });
    await openValidation();
    await chooseRumlFiles();
    await click("Run RUML validation");
    await openResults();
    const alert = host.querySelector(".ruml-inconclusive")!;
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("Inconclusive: no rule was evaluated.");
    expect(alert.textContent).toContain("This is not a compliance result.");
    expect(alert.textContent).toContain("The absence of violations says nothing here");
    expect(text()).toContain("0 evaluated · 1 not evaluated (unsupported) · 1 subject not covered by the mapping · 1 subject mapping unconfirmed · 1 no twin object of the subject · 1 errors");
    expect(tiles()).toEqual(["All results 1", "Non-compliant 0", "Needs review 1", "Compliant 0"]); // nothing compliant or non-compliant
    expect(host.querySelector(".cv-tile-pass .insight-main")!.hasAttribute("disabled")).toBe(true); // an empty tile filters nothing
    // every reason is its own line
    for (const reason of ["the converter does not support", "the mapping does not cover the subject", "mapping of its subject is unconfirmed",
      "the twin has no object of its subject", "execution error (DocumentRejected)"]) expect(text()).toContain(reason);
  });
});

describe("partial approved export", () => {
  const PLAN = { status: "partial", planSha256: "a1".repeat(32), acceptedCount: 3, exportableCount: 1, message: null,
    excluded: [{ id: "r-2-1", reasons: [{ code: "dependency_rejected" }], rootCauses: ["def-1"] },
               { id: "r-2-2", reasons: [{ code: "dependency_rejected" }], rootCauses: ["def-1"] }] };
  const partial = () => json({ detail: "Only 1 of 3 accepted rules can be exported.", code: "approved_export_partial", issues: [],
    exportPlan: PLAN, needsAcknowledgement: true }, 422, { "X-ODOS-Error": "approved_export_partial" });
  const COVERED: RunInputs = { ...INPUTS, ruleSource: { ...INPUTS.ruleSource, rules: 1, exportSha256: "e".repeat(64),
    coverage: { status: "partial", acceptedRules: 3, exportedRules: 1, planSha256: PLAN.planSha256, acknowledged: true,
      excludedRules: [{ id: "r-2-1", reasons: ["dependency_rejected"], rootCauses: ["def-1"] }, { id: "r-2-2", reasons: ["dependency_rejected"], rootCauses: ["def-1"] }] } } };

  it("is never confirmed automatically: the user sees what is left out and confirms it, and the plan travels with each request", async () => {
    let answers = [partial, () => json(COVERED)];
    install("available", { check: () => (answers.length > 1 ? answers.shift()! : answers[0])(),
      result: { ...RESULT, run: { ...RESULT.run, inputs: COVERED, coverageNote: "Partial approved export: 2 accepted rule(s) were left out and not validated (r-2-1, r-2-2)." } } });
    await openValidation();
    await chooseRumlFiles();
    expect(text()).toContain("Partial approved export.");
    expect(text()).toContain("Only 1 of 3 accepted rules can be exported.");
    expect(text()).toContain("r-2-1 depends on a rejected rule (because of def-1)");
    expect(text()).toContain("not be validated");
    expect(button("Run RUML validation")!.disabled).toBe(true);
    expect(backend.forms[0].get("acknowledgeExclusions")).toBeNull(); // nothing was acknowledged for the user

    await click("Validate the 1 exportable rules only");
    expect(backend.forms[1].get("acknowledgeExclusions")).toBe(PLAN.planSha256);
    expect(text()).toContain("Partial rule set: 1 of 3 accepted rules are validated. Not validated: r-2-1, r-2-2.");
    expect(text()).toContain("Partial export confirmed");
    await click("Run RUML validation");
    await openResults();
    expect(backend.forms.at(-1)!.get("acknowledgeExclusions")).toBe(PLAN.planSha256);
    expect(text()).toContain("Partial rule set. Partial approved export: 2 accepted rule(s) were left out and not validated (r-2-1, r-2-2).");
    answers = [];
  });

  it("a changed plan withdraws the confirmation and asks again", async () => {
    const changed = () => json({ detail: "The export plan changed since the partial export was confirmed.", code: "export_plan_changed",
      exportPlan: { ...PLAN, planSha256: "b2".repeat(32) }, needsAcknowledgement: true }, 409, { "X-ODOS-Error": "export_plan_changed" });
    // the backend: without a confirmation the (new) partial plan, with the old one 409, with the new one the inputs
    const plan2 = { ...PLAN, planSha256: "b2".repeat(32) };
    install("available", { check: () => {
      const ack = backend.forms.at(-1)!.get("acknowledgeExclusions");
      if (ack === plan2.planSha256) return json(INPUTS);
      if (ack) return changed();
      const first = backend.forms.length === 1;
      return json({ detail: "partial", code: "approved_export_partial", exportPlan: first ? PLAN : plan2, needsAcknowledgement: true }, 422);
    } });
    await openValidation();
    await chooseRumlFiles();
    await click("Validate the 1 exportable rules only");
    expect(text()).toContain("The export plan changed since you confirmed it.");
    expect(text()).not.toContain("Partial export confirmed");
    expect(button("Run RUML validation")!.disabled).toBe(true);
    await click("Validate the 1 exportable rules only");
    expect(backend.forms.at(-1)!.get("acknowledgeExclusions")).toBe("b2".repeat(32)); // only the plan the user saw last
    expect(text()).not.toContain("The export plan changed");
    expect(button("Run RUML validation")!.disabled).toBe(false);
  });
});
