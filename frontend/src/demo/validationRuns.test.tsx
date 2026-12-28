// @vitest-environment jsdom
// Validation runs and results in the whole app, with two documents: a run belongs to the document it was started from, never moves
// the user, survives leaving the page and a reload, and its results are only ever shown under their own document.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DemoApp from "./DemoApp";
import type { SavedValidationReportSummary, ValidationRunResponse } from "./live";
import { legal, model, STORED } from "./ruleTestData";
import type { ValidationReport } from "./RuleValidationResults";
import { outcomeText } from "./validationJobs";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });
const NAMES: Record<string, string> = { a1: "Bauordnung.pdf", b2: "Druckgeraete.pdf" };

const reportOf = (title: string, twinName = "campus.json", ruleId = "tuer-breite"): ValidationReport => ({
  schemaVersion: "1.0", source: "evaluator", engine: "shacl", twinName, ruleSourceName: "rules.json",
  summary: { totalRules: 1, totalFindings: 1, pass: 0, fail: 1, needs_data: 0, not_applicable: 0, cacheHits: 0, llmGenerated: 1 },
  findings: [{ id: "f1", ruleId, title, citation: "§ 1", status: "fail", explanation: "too small",
    provenance: { elementIds: ["doc/par-1"], focusNodeIri: "https://twin.example/Door/1", shapeId: "s1", targetCount: 1 } }],
});
const running = (id: string, extra: Partial<ValidationRunResponse> = {}): ValidationRunResponse => ({
  validationId: id, status: "processing", progress: "rule 1 of 3", twinName: "campus.json", ruleSourceName: "rules.json", report: null, ...extra } as ValidationRunResponse);

interface Saved extends SavedValidationReportSummary { report: ValidationReport }
let backend: { calls: string[]; runs: Record<string, ValidationRunResponse | "outage">; saved: Saved[]; started: FormData[]; startAnswer: () => Response; /** answers before everything else; undefined: the usual answer */ first?: (method: string, url: string) => Response | Promise<Response> | undefined };

function install(saved: Saved[] = []) {
  backend = { calls: [], runs: {}, saved, started: [], startAnswer: () => { const id = `run-${backend.started.length}`; backend.runs[id] ??= running(id); return json({ ...running(id), status: "queued" }, 202); } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    backend.calls.push(`${init?.method ?? "GET"} ${url}`);
    const answer = backend.first?.(init?.method ?? "GET", url);
    if (answer) return answer;
    if (url === "/api/documents") return json(Object.entries(NAMES).map(([id, filename]) => ({ id, filename, status: "completed", created_at: "2026-11-11T10:00:00Z" })));
    if (url === "/api/validation/run") { backend.started.push(init!.body as FormData); return backend.startAnswer(); }
    if (url === "/api/validation/reports") return json(backend.saved.map(({ report: _, ...summary }) => summary));
    const report = /\/validation\/reports\/([^/]+)$/.exec(url)?.[1];
    if (report) { const found = backend.saved.find((r) => r.validationId === report); return found ? json(found) : json({ detail: "Unknown report." }, 404); }
    const run = /\/api\/validation\/([^/]+)$/.exec(url)?.[1];
    if (run) {
      const now = backend.runs[run];
      if (now === "outage") throw new TypeError("network");
      return now ? json(now) : json({ detail: "Unknown validation." }, 404);
    }
    const job = /\/api\/jobs\/([^/]+)(.*)$/.exec(url);
    if (job && NAMES[job[1]]) {
      if (job[2] === "") return json({ id: job[1], filename: NAMES[job[1]], status: "completed", stage: null, message: null, persistent: true });
      if (job[2] === "/pdf") return new Response("%PDF-1.7");
      if (job[2] === "/files/document_model.json") return json(model);
      if (job[2] === "/files/document.json") return json(legal);
      if (job[2] === "/files/rules.json") return json(STORED);
    }
    return json({ detail: "not found" }, 404);
  }));
}
const saved = (validationId: string, jobId: string | null, title: string, extra: Partial<Saved> = {}): Saved => ({
  validationId, jobId, createdAt: "2026-12-01T10:00:00Z", twinName: "campus.json", ruleSourceName: "rules.json", rulesUploaded: false,
  report: reportOf(title), summary: reportOf(title).summary, ...extra });

let host: HTMLElement;
let root: Root;
const settle = async () => { for (let i = 0; i < 20; i++) await act(async () => { await Promise.resolve(); }); };
const text = () => host.textContent ?? "";
const button = (name: string) => [...host.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim() === name);
const click = async (name: string) => { const b = button(name); if (!b) throw new Error(`no button "${name}" in: ${text()}`); await act(async () => { b.click(); }); await settle(); };
const mount = async (hash = "") => {
  window.history.replaceState(null, "", hash || "/");
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(<DemoApp />); });
  await settle();
};
const unmount = () => { act(() => root.unmount()); host.remove(); };
/** What following a link, or Back, does in a browser. */
const goTo = async (hash: string) => { window.history.pushState(null, "", hash); await act(async () => { window.dispatchEvent(new HashChangeEvent("hashchange")); }); await settle(); };
const startRun = async () => {
  const input = host.querySelector<HTMLInputElement>('input[aria-label="Digital twin JSON file"]')!;
  Object.defineProperty(input, "files", { value: [new File(["{}"], "campus.json")], configurable: true });
  await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
  await settle();
  await click("Run validation");
};
const finish = (id: string, jobId: string, title: string) => {
  backend.saved = [saved(id, jobId, title), ...backend.saved];
  backend.runs[id] = running(id, { status: "completed", report: reportOf(title) } as Partial<ValidationRunResponse>);
};
const openDocument = () => host.querySelector(".crumb-doc")?.textContent;
const SLOW = { timeout: 4000 };

beforeEach(() => { URL.createObjectURL = vi.fn(() => "blob:test"); URL.revokeObjectURL = vi.fn(); window.scrollTo = vi.fn() as never; });
afterEach(() => { unmount(); vi.unstubAllGlobals(); });

it("ends the open requests of the validation step when the page is left, so that the next page does not wait for them", async () => {
  install();
  await mount("#/documents/a1/review");
  const answer = globalThis.fetch;
  const open: { url: string; signal?: AbortSignal | null }[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => { // a backend that is still working on them
    if (!/validation|rule-reviews/.test(url)) return answer(url, init);
    open.push({ url, signal: init?.signal });
    return new Promise<Response>(() => undefined);
  }));
  await goTo("#/documents/a1/validation");
  expect(open.map((r) => r.url)).toEqual(expect.arrayContaining(["/api/validation/reports", "/api/jobs/a1/validation-workspace", "/api/jobs/a1/rule-reviews"]));
  expect(open.filter((r) => r.signal?.aborted)).toEqual([]);
  await goTo("#/");
  expect(open.filter((r) => !r.signal?.aborted).map((r) => r.url)).toEqual([]);
});

describe("a run in the background", () => {
  it("is recorded with its document, and its end never moves a user who works on another one", async () => {
    install();
    await mount("#/documents/a1/validation");
    await startRun();
    expect(backend.started[0].get("job_id")).toBe("a1");
    expect(text()).toContain("SHACL validation is running");

    await goTo("#/documents/b2/review"); // on to the other document while it runs
    expect(openDocument()).toBe("Druckgeraete.pdf");
    expect(button("1 validation running")).toBeDefined(); // the header still says so
    finish("run-1", "a1", "Doors of the building code");
    await vi.waitFor(() => expect(text()).toContain("SHACL validation finished"), SLOW);
    expect(window.location.hash).toBe("#/documents/b2/review"); // nothing moved
    expect(openDocument()).toBe("Druckgeraete.pdf");
    expect(text()).not.toContain("Doors of the building code");
    const notice = host.querySelector(".run-notice")!;
    expect(notice.textContent).toContain("Bauordnung.pdf"); // whose run it was
    expect(notice.querySelector("a")!.getAttribute("href")).toBe("#/documents/a1/validation/shacl/run-1");

    // the validation step of the open document offers nothing of the other one's
    await goTo("#/documents/b2/validation");
    expect(host.querySelector(".run-card")).toBeNull();
    expect(text()).toContain("No validation of this document has finished yet.");

    await goTo("#/documents/a1/validation/shacl/run-1");
    expect(openDocument()).toBe("Bauordnung.pdf");
    expect(text()).toContain("Doors of the building code");
    expect(host.querySelector(".run-notice")).toBeNull(); // seen
  });

  it("goes on when two documents are validated at once, each announced under its own name", async () => {
    install();
    await mount("#/documents/a1/validation");
    await startRun();
    await goTo("#/documents/b2/validation");
    await startRun();
    expect(backend.started.map((f) => f.get("job_id"))).toEqual(["a1", "b2"]);
    expect(button("2 validations running")).toBeDefined();
    finish("run-2", "b2", "Vessels");
    await vi.waitFor(() => expect(host.querySelector(".run-card.is-completed")).not.toBeNull(), SLOW);
    expect(button("1 validation running")).toBeDefined(); // the first one still runs
    await click("Open results");
    expect(window.location.hash).toBe("#/documents/b2/validation/shacl/run-2");
    expect(text()).toContain("Vessels");
  });

  it("is followed again after a reload, and a server that does not answer is a pause, not a failure", async () => {
    install();
    await mount("#/documents/a1/validation");
    await startRun();
    unmount(); // the tab is reloaded
    backend.runs["run-1"] = "outage";
    await mount("#/documents/a1/validation");
    await vi.waitFor(() => expect(text()).toContain("The server does not answer at the moment."), SLOW);
    expect(text()).toContain("SHACL validation is running");
    backend.runs["run-1"] = running("run-1", { status: "failed", error: "The shape could not be built." } as Partial<ValidationRunResponse>);
    await vi.waitFor(() => expect(text()).toContain("The shape could not be built."), { timeout: 6000 });
    expect(text()).toContain("SHACL validation failed");
  }, 12_000);

  it("that the server does not know any more is said to be lost, not finished", async () => {
    install();
    await mount("#/documents/a1/validation");
    await startRun();
    delete backend.runs["run-1"];
    await vi.waitFor(() => expect(text()).toContain("The server no longer knows this run"), SLOW);
  });

  it("that cannot be started says why and leaves the inputs as they are", async () => {
    install();
    backend.startAnswer = () => json({ detail: "The twin holds no objects." }, 422);
    await mount("#/documents/a1/validation");
    await startRun();
    expect(host.querySelector(".cv-run-card .alert.error")!.textContent).toBe("The validation could not be started. The twin holds no objects.");
    expect(text()).toContain("campus.json");
    expect(button("Run validation")!.disabled).toBe(false);
  });
});

describe("a run that only the server's memory holds", () => {
  const RUN = { id: "r-1", status: "completed", createdAt: "2026-12-01T10:00:00Z", progress: { done: 3, total: 3, currentRule: null }, counts: { NON_COMPLIANT: 2 },
    inputs: { twin: { name: "campus.json", sha256: "b", objects: 1 }, schema: null,
      mapping: { id: "m", name: "m.json", sha256: "c", confirmedFacts: 1, unconfirmed: {}, unconfirmedTypes: {}, assumptions: {}, issues: [] },
      ruleSource: { kind: "upload", name: "own.rules.json", sha256: "a", rules: 1, review: { approved: 0, reviewed: 0, draft: 0, unrecorded: 1 } } } };
  const remember = (seen: boolean) => window.sessionStorage.setItem("odos.validationJobs.v1", JSON.stringify([{ engine: "ruml", runId: "r-1", document: { id: "a1", name: "Bauordnung.pdf" },
    twinName: "campus.json", ruleSourceName: "own.rules.json", rulesUploaded: true, startedAt: RUN.createdAt, seen }]));
  const card = () => host.querySelector(".run-card.is-completed");

  it("stays on the document's validation page after its result was opened, also after a reload, until it is dismissed there", async () => {
    install();
    backend.first = (_, url) => (url === "/api/ruml/validations/r-1" ? json(RUN) : undefined);
    remember(true); // opened before the reload
    await mount("#/documents/a1/validation");
    expect(card()!.textContent).toContain("2 results: 2 non-compliant");
    expect(card()!.querySelector(".saved-temporary")!.textContent).toBe("Temporary");
    expect(card()!.textContent).toContain("It was made with an uploaded rule file, so it is not saved with the document. It is lost when the server restarts");
    expect(host.querySelector(".run-activity")).toBeNull(); // it is no news any more
    expect(JSON.parse(window.sessionStorage.getItem("odos.validationJobs.v1")!)).toMatchObject([{ runId: "r-1", seen: true }]); // for the next reload
    const result = { run: RUN, records: [], rules: [], report: { twinName: "campus.json", ruleSourceName: "own.rules.json", summary: {}, findings: [] } };
    backend.first = (_, url) => (url === "/api/ruml/validations/r-1" ? json(RUN) : url === "/api/ruml/validations/r-1/result" ? json(result) : undefined);
    await goTo("#/documents/a1/validation/ruml/r-1");
    expect(host.querySelector(".saved-note-temporary")!.textContent).toContain("This result is not saved.");
    expect(host.querySelector(".cv-run")!.textContent).toContain("own.rules.jsonuploaded file"); // not "from" the open document
    await goTo("#/documents/b2/validation/ruml/r-1"); // and it still belongs to its document
    expect(text()).toContain("This result belongs to another document");
    await goTo("#/documents/a1/validation");
    await click("Dismiss");
    expect(card()).toBeNull();
    expect(JSON.parse(window.sessionStorage.getItem("odos.validationJobs.v1")!)).toEqual([]);
  });

  it("does not promise a saved result when the server has forgotten it", async () => {
    install();
    remember(false);
    await mount("#/documents/a1/validation");
    expect(text()).toContain("The server no longer knows this run");
    expect(text()).not.toContain("its result is in the document's saved results");
  });
});

it("marks a SHACL result whose report could not be saved as temporary", async () => {
  install();
  backend.runs["run-9"] = running("run-9", { status: "completed", jobId: "a1", report: reportOf("Doors of the building code") } as Partial<ValidationRunResponse>);
  await mount("#/documents/a1/validation/shacl/run-9");
  expect(host.querySelector(".saved-note-temporary")!.textContent).toContain("This result is not saved. The report could not be saved on the server.");
  backend.saved = [saved("rep-a", "a1", "Doors of the building code")];
  await goTo("#/documents/a1/validation/shacl/rep-a");
  expect(host.querySelector(".saved-note-temporary")).toBeNull();
});

describe("a backend without a database", () => {
  it("keeps the document while a validation of it runs: the end of the run leads back to it", async () => {
    install();
    backend.first = (method, url) => (method === "GET" && url === "/api/jobs/a1" ? json({ id: "a1", filename: "Bauordnung.pdf", status: "completed", stage: null, message: null, persistent: false }) : undefined);
    await mount("#/documents/a1/validation");
    await startRun();
    await goTo("#/");
    expect(backend.calls.filter((c) => c.startsWith("DELETE"))).toEqual([]);
    finish("run-1", "a1", "Doors of the building code");
    await vi.waitFor(() => expect(text()).toContain("SHACL validation finished"), SLOW);
    await goTo("#/documents/a1/validation/shacl/run-1");
    expect(text()).toContain("Doors of the building code");
    await goTo("#/"); // nothing leads back to it any more
    expect(backend.calls).toContain("DELETE /api/jobs/a1");
  });
});

describe("a saved result", () => {
  it("opens from its address after a reload, and Back leads to where the user was", async () => {
    install([saved("rep-a", "a1", "Doors of the building code")]);
    await mount("#/documents/a1/validation/shacl/rep-a");
    expect(openDocument()).toBe("Bauordnung.pdf");
    expect(text()).toContain("Doors of the building code");
    await click("Validation inputs");
    expect(window.location.hash).toBe("#/documents/a1/validation");
    expect(text()).not.toContain("Doors of the building code");
  });

  it("is refused under another document, with the way to its own", async () => {
    install([saved("rep-a", "a1", "Doors of the building code")]);
    await mount("#/documents/b2/validation/shacl/rep-a");
    expect(openDocument()).toBe("Druckgeraete.pdf");
    expect(text()).toContain("This result belongs to another document");
    expect(text()).not.toContain("Doors of the building code");
    expect([...host.querySelectorAll("a")].find((a) => a.textContent === "Open it with its own document")!.getAttribute("href")).toBe("#/documents/a1/validation/shacl/rep-a");
  });

  it("is listed only with its own document; one without a recorded document is kept apart", async () => {
    install([saved("rep-a", "a1", "A"), saved("rep-b", "b2", "B"), saved("rep-x", null, "X", { ruleSourceName: "old.rules.json", rulesUploaded: undefined })]);
    await mount("#/documents/a1/validation");
    const links = (label: string) => [...host.querySelectorAll(`ul[aria-label="${label}"] a`)].map((a) => a.getAttribute("href"));
    expect(links("Saved results of this document")).toEqual(["#/documents/a1/validation/shacl/rep-a"]);
    expect(links("Reports without a recorded document")).toEqual(["#/documents/a1/validation/shacl/rep-x"]);
    await goTo("#/documents/a1/validation/shacl/rep-x");
    expect(text()).toContain("The document of this report is not recorded.");
    expect([...host.querySelectorAll(".cv-link")].map((l) => l.textContent)).toEqual(["Digital twin objects1 checked object · in the Digital Twin Explorer"]); // its rules and passages may be another text's
  });

  it("links to the rule only when it was made with the document's own rules", async () => {
    install([saved("own", "a1", "Own"), saved("up", "a1", "Uploaded", { rulesUploaded: true })]);
    await mount("#/documents/a1/validation/shacl/own");
    const ruleLink = () => [...host.querySelectorAll(".cv-link")].find((l) => l.textContent!.startsWith("Extracted rule"));
    expect(ruleLink()).toBeDefined();
    await goTo("#/documents/a1/validation/shacl/up"); // the same rule id, but from a file
    expect(text()).toContain("Uploaded");
    expect(ruleLink()).toBeUndefined();
  });

  it("that cannot be loaded says so and can be tried again", async () => {
    install();
    await mount("#/documents/a1/validation/shacl/rep-late");
    expect(text()).toContain("The result could not be opened");
    backend.saved = [saved("rep-late", "a1", "Late result")];
    await click("Try again");
    expect(text()).toContain("Late result");
  });
});

it("says that the saved RUML results could not be loaded instead of that there are none", async () => {
  install([]);
  backend.first = (_, url) => (url.endsWith("/validation-workspace") ? json({ detail: "The workspace cannot be read." }, 500) : undefined);
  await mount("#/documents/a1/validation");
  expect(host.querySelector(".saved-runs")!.textContent).toContain("The saved RUML results could not be loaded. The workspace cannot be read.");
  expect(text()).not.toContain("No validation of this document has finished yet");
});

describe("addresses", () => {
  it("a document that is still loading does not open behind the Legal Notices", async () => {
    install();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    backend.first = (_, url) => (url === "/api/jobs/a1/pdf" ? gate.then(() => new Response("%PDF-1.7")) : undefined);
    await mount();
    await act(async () => { button("Open Bauordnung.pdf")!.click(); });
    await goTo("#/legal");
    release();
    await settle();
    expect(window.location.hash).toBe("#/legal"); // the address still names what is on screen
    await goTo("#/");
    expect(openDocument()).toBeUndefined();
    await click("Open Bauordnung.pdf");
    expect(openDocument()).toBe("Bauordnung.pdf");
  });

  it("of a document that cannot be opened explain it and lead on", async () => {
    install();
    await mount("#/documents/gone");
    expect(host.querySelector("h1")?.textContent).toBe("This document could not be opened");
    await click("All documents");
    expect(text()).toContain("Bauordnung.pdf");
  });

  it("follow the user through the steps, and an older answer never replaces a newer choice", async () => {
    install();
    await mount();
    await click("Open Bauordnung.pdf");
    expect(window.location.hash).toBe("#/documents/a1");
    expect(document.title).toBe("Bauordnung.pdf · ODOS");
    window.history.pushState(null, "", "#/documents/b2/rules");
    window.dispatchEvent(new HashChangeEvent("hashchange")); // not answered yet …
    await goTo("#/documents/a1/ontology"); // … when the user is somewhere else again
    expect(openDocument()).toBe("Bauordnung.pdf");
    expect(host.querySelector('.rex-step[aria-current="step"] .rex-step-label')?.textContent).toBe("Ontology Mapping");
    await goTo("#/");
    expect(document.title).toBe("ODOS");
    expect(text()).toContain("Document library");
  });
});

it("sums a run up without calling the violation of an unverified shape non-compliant", () => {
  expect(outcomeText({ pass: 0, fail: 0, needs_data: 4, unverifiedViolations: 1 }, "rule")).toBe("4 rules: 4 needs review (1 with a possible violation)");
  expect(outcomeText({ pass: 1, fail: 2, needs_data: 1 }, "rule")).toBe("4 rules: 2 non-compliant · 1 needs review · 1 compliant");
});
