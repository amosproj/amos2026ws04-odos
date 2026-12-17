// @vitest-environment jsdom
// The five workflow steps across the whole app, clicked through against a fake backend that records every request:
// navigating keeps the document, the rules, the review decisions and the validation step's choices, and never starts work.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DemoApp from "./DemoApp";
import type { RuleExtractionStatus } from "./live";
import { generation, legal, model, STORED, status } from "./ruleTestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });
let backend: { rules: unknown; status: RuleExtractionStatus | null; calls: string[]; ontology: string | null };
const ontologyView = (filename: string | null) => filename === null ? { ontology: null, definitionsCount: 0 } : {
  ontology: { id: "https://example.test/#", title: "example", version: "v1", format: "terminusdb", filename, sha256: "f".repeat(64), termCount: 1, termKinds: { class: 1 }, warnings: [] },
  ontologySource: "enterprise", mappingSetId: "urn:x", suggestionsStale: false,
  counts: { accepted: 0, rejected: 0, pending: 0, unmappable: 0, noCandidates: 0, applicable: 0 }, rows: [], predicates: [],
};

function install(rules: unknown, extraction: RuleExtractionStatus | null = null) {
  backend = { rules, status: extraction, calls: [], ontology: null };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    backend.calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/jobs/j1/ontology-mapping/ontology" && init?.method === "POST") {
      backend.ontology = ((init.body as FormData).get("file") as File).name;
      return json(ontologyView(backend.ontology));
    }
    if (url === "/api/jobs/j1/ontology-mapping") return json(ontologyView(backend.ontology));
    if (url === "/api/jobs/j1/ontology-mapping/llm-context") return json({ ontology: null, entries: [], applicableMappings: 0, definitionsWithMappings: 0, excluded: {} });
    if (url === "/api/documents") return json([{ id: "j1", filename: "Gesetz.pdf", status: "completed", created_at: "2026-11-11T10:00:00Z" }]);
    if (url === "/api/jobs/j1") return json({ id: "j1", filename: "Gesetz.pdf", status: "completed", stage: null, message: null, persistent: true });
    if (url.endsWith("/pdf")) return new Response("%PDF-1.7");
    if (url.endsWith("/files/document_model.json")) return json(model);
    if (url.endsWith("/files/document.json")) return json(legal);
    if (url.endsWith("/files/rules.json")) return backend.rules ? json(backend.rules) : json({ detail: "none" }, 404);
    if (url.endsWith("/rule-extraction")) return backend.status ? json(backend.status) : json({ detail: "none" }, 404);
    if (url.endsWith("/rule-reviews")) {
      return json({ extractionId: generation.generatedAt, criteriaVersion: 1, counts: { pending: 2, accepted: 1, rejected: 0, edited: 0 }, earlierExtractionEvents: 0,
        rules: Object.fromEntries(["tuer-breite", "brandabschnitt", "fremd"].map((id, i) => [id, { ruleSha256: "a".repeat(64), state: i === 0 ? "accepted" : "pending", edited: false, verification: "unverified", lastEventId: i === 0 ? 1 : 0, reviewer: null, reason: null, at: null, effectiveRule: null }])) });
    }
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
const steps = () => [...host.querySelectorAll<HTMLButtonElement>(".rex-step-link")];
const go = (n: 1 | 2 | 3 | 4 | 5) => press(steps()[n - 1]);
const current = () => host.querySelector('.rex-step[aria-current="step"] .rex-step-label')?.textContent;
const disabled = () => steps().map((b) => b.disabled);
const pick = async (label: string, file: File) => {
  const input = host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
  Object.defineProperty(input, "files", { value: [file], configurable: true });
  await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
  await settle();
  await vi.waitFor(() => expect(text()).not.toContain("Uploading and matching"));
};
/** Requests that would create, process, extract or change something. */
const writes = () => backend.calls.filter((c) => !c.startsWith("GET "));

async function openDocument() {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(<DemoApp />); });
  await settle();
  await click("Open Gesetz.pdf");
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

describe("workflow navigation", () => {
  it("opens each of the five steps from the others, with the same header, and starts nothing", async () => {
    install(STORED);
    await openDocument();
    const marker: Record<string, string> = { Document: "Back to documents", "Ontology Mapping": "Choose an ontology", "Rule Extraction": "Open Rule Review", "Rule Review": "rules reviewed", "Compliance Validation": "Digital twin data" };
    const labels = Object.keys(marker);
    expect(current()).toBe("Document");
    for (const from of [1, 2, 3, 4, 5] as const) {
      for (const to of [1, 2, 3, 4, 5] as const) {
        await go(from);
        await go(to);
        expect(current(), `${from} → ${to}`).toBe(labels[to - 1]);
        expect(text()).toContain(marker[labels[to - 1]]);
        expect(host.querySelectorAll(".rex-top")).toHaveLength(1);
        expect(disabled()).toEqual([false, false, false, false, false]);
      }
    }
    expect(writes()).toEqual([]);
    expect(URL.revokeObjectURL).not.toHaveBeenCalled(); // the same document stays open
  });

  it("opens definitions from Document, keeps the stored ontology across navigation and can skip without model calls", async () => {
    install(STORED);
    await openDocument();
    await click("Continue to Ontology Mapping");
    expect(current()).toBe("Ontology Mapping");
    await pick("Ontology file", new File(['[{"@type":"@context","@schema":"https://example.test/#"}]'], "enterprise.json"));
    await go(1);
    await go(2);
    expect(text()).toContain("enterprise.json"); // loaded again from the backend
    await press(host.querySelector<HTMLButtonElement>('button[title="Ontology settings"]')!); // a stored ontology keeps its source in the settings menu
    const skip = host.querySelector<HTMLInputElement>('input[value="skip"]')!;
    await press(skip);
    expect(text()).toContain("rule extraction uses its accepted mappings");
    await click("Skip and continue to Rule Extraction");
    expect(current()).toBe("Rule Extraction");
    expect(writes()).toEqual(["POST /api/jobs/j1/ontology-mapping/ontology"]); // the upload only: nothing extracted
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  });

  it("keeps visited later steps coloured when returning to the document without claiming the review is complete", async () => {
    install(STORED);
    await openDocument();
    await go(4);
    await go(5);
    await go(1);
    const nodes = [...host.querySelectorAll(".rex-step")];
    expect(nodes[3].classList.contains("visited")).toBe(true);
    expect(nodes[4].classList.contains("visited")).toBe(true);
    expect(nodes[3].classList.contains("done")).toBe(false); // two rules still pending
    expect(disabled()).toEqual([false, false, false, false, false]);
    expect(writes()).toEqual([]);
  });

  it("keeps the review decisions between steps", async () => {
    install(STORED);
    await openDocument();
    await go(4);
    expect(text()).toContain("1 / 3 rules reviewed");
    await go(5);
    await go(1);
    await go(4);
    expect(text()).toContain("1 / 3 rules reviewed");
  });

  it("keeps the validation files, the example results and the demo decisions, and drops results made from other files", async () => {
    install(STORED);
    await openDocument();
    await go(5);
    await pick("Digital twin JSON file", new File(["{}"], "school.json"));
    await pick("Upload Rule JSON source", new File(["{}"], "other.rules.json"));
    await go(1);
    await go(5);
    expect(text()).toContain("school.json");
    expect(text()).toContain("other.rules.json");

    await click("Check Result");
    expect(current()).toBe("Compliance Validation");
    expect(host.querySelector("h1")?.textContent).toBe("Compliance Analysis");
    expect(text()).toContain("DEMO / PLACEHOLDER");
    expect(text()).not.toContain("LH");
    const tile = (label: string) => [...host.querySelectorAll<HTMLButtonElement>(".cv-tile .insight-main")].find((b) => b.textContent!.includes(label))!;
    await press(tile("Non-compliant"));
    await press(host.querySelector<HTMLElement>(".cv-accept")!);
    for (const step of [1, 2, 3, 4] as const) {
      await go(step);
      await go(5);
      expect(text()).toContain("Demo decision: accepted");
      expect(host.querySelector(".cv-tile.active")?.textContent).toContain("Non-compliant"); // the filter is kept
    }

    await click("Validation inputs");
    await go(1);
    await go(5); // left on the upload: back to the upload, files still chosen
    expect(host.querySelector("h1")?.textContent).toBe("Compliance Validation");
    expect(text()).toContain("school.json");
    expect(text()).toContain("Results of your last validation are still available."); // offered again, nothing re-run
    await click("Check Result"); // same files: the same results
    expect(text()).toContain("Demo decision: accepted");

    await click("Validation inputs");
    await pick("Digital twin JSON file", new File(["{}"], "other-school.json"));
    expect(text()).not.toContain("Results of your last validation"); // other files: the old results are not offered
    await click("Check Result");
    expect(text()).toContain("other-school.json");
    expect(text()).not.toContain("Demo decision");
    expect(writes()).toEqual([]);
  });

  it("forgets the validation choices when the document is closed", async () => {
    install(STORED);
    await openDocument();
    await go(5);
    await pick("Digital twin JSON file", new File(["{}"], "school.json"));
    await click("ODOS home");
    await click("Open Gesetz.pdf");
    await go(5);
    expect(text()).not.toContain("school.json");
  });

  it("without rules, Rule Review and Compliance Validation are disabled and nothing is started", async () => {
    install(null);
    await openDocument();
    expect(disabled()).toEqual([false, false, false, true, true]);
    expect(steps()[3].title).toBe("Available once rules have been extracted");
    await go(4);
    await go(5);
    expect(current()).toBe("Document");
    await go(3);
    expect(current()).toBe("Rule Extraction");
    expect(disabled()).toEqual([false, false, false, true, true]);
    expect(writes()).toEqual([]);
  });

  it("enables the later steps once the extraction step has loaded rules that finished meanwhile", async () => {
    install(null);
    await openDocument();
    backend.rules = STORED;
    backend.status = status("completed");
    await go(3);
    expect(disabled()).toEqual([false, false, false, false, false]);
    await go(1);
    expect(disabled()).toEqual([false, false, false, false, false]);
    expect(writes()).toEqual([]);
  });

  it("with stored rules, a new extraction from the extraction step still asks for confirmation first", async () => {
    install(STORED);
    await openDocument();
    await go(3);
    await click("Preview Rule Extraction");
    expect(text()).toContain("Start a new extraction?");
    await go(4); // leaving drops the question
    await go(3);
    expect(text()).not.toContain("Start a new extraction?");
    expect(writes()).toEqual([]);
  });
});
