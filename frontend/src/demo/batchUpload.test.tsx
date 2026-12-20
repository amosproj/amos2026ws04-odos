// @vitest-environment jsdom
// Batch upload on the workspace page: several PDFs are chosen, uploaded one after another and processed by the
// backend's queue, each as its own document with its own status, cancel, retry and open.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DemoApp from "./DemoApp";
import type { Job } from "./live";

vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PDF = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]); // %PDF-
const pdf = (name: string, size = 1) => new File([PDF, new Uint8Array(size)], name, { type: "application/pdf" });

/** A fake backend with a real queue order: jobs are created by POST /api/jobs, the test moves them on with `set`. */
function fakeBackend({ persistent = true } = {}) {
  const jobs = new Map<string, Job>();
  const uploads: string[] = []; // file names in the order the backend received them
  const calls: string[] = [];
  let holdUpload: (() => void) | null = null;
  let held = false;
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const set = (id: string, patch: Partial<Job>) => jobs.set(id, { ...jobs.get(id)!, ...patch });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push(`${method} ${url}`);
    if (method === "POST" && url.endsWith("/api/jobs")) {
      const file = (init!.body as FormData).get("file") as File;
      if (held) await new Promise<void>((resolve) => { holdUpload = resolve; });
      uploads.push(file.name);
      if (file.name.startsWith("not-a-pdf")) return json({ detail: "The file is not a PDF." }, 415);
      const job: Job = { id: `j${uploads.length}`, filename: file.name, status: "queued", stage: null, message: null, persistent, queuePosition: [...jobs.values()].filter((j) => j.status === "queued").length + 1 };
      jobs.set(job.id, job);
      return json(job, 202);
    }
    const m = url.match(/\/api\/jobs\/([^/?]+)(\/[^?]*)?/);
    if (m) {
      const [, id, rest = ""] = m;
      const job = jobs.get(id);
      if (!job) return json({ detail: "Unknown job." }, 404);
      if (method === "POST" && rest === "/cancel") { set(id, job.status === "queued" ? { status: "cancelled", message: "Processing was cancelled." } : { cancelRequested: true, stage: "cancelling" }); return json(jobs.get(id)); }
      if (method === "POST" && rest === "/retry") {
        if (!persistent) return json({ detail: "The uploaded PDF is no longer stored on the server. Upload it again." }, 409);
        set(id, { status: "queued", message: null }); return json(jobs.get(id), 202);
      }
      if (method === "DELETE") { jobs.delete(id); return new Response(null, { status: 204 }); }
      // bytes, not a jsdom Blob: on Node 22 undici cannot read a jsdom Blob as a Response body (it has no stream())
      if (rest === "/pdf") return persistent ? new Response(PDF, { headers: { "Content-Type": "application/pdf" } }) : json({ detail: "The original PDF is no longer available." }, 404);
      if (rest === "/files/document_model.json") return json({ elements: [], root_id: "root", source: { num_pages: 1 }, metadata: { title: job.filename } });
      if (rest === "/files/document.json") return json({ title: job.filename, frontMatter: [], tableOfContents: [], structure: [] });
      if (rest.startsWith("/files/")) return json({ detail: "missing" }, 404);
      if (rest === "/definitions/status") return json({ state: "missing" });
      return json(job);
    }
    if (url.endsWith("/api/documents")) return json(persistent ? [...jobs.values()].map((j) => ({ id: j.id, filename: j.filename, status: j.status, created_at: "2026-12-20T10:00:00Z" })) : []);
    return json([], 200);
  }));
  return {
    jobs, uploads, calls, set,
    hold: () => { held = true; },
    release: () => { held = false; const r = holdUpload; holdUpload = null; r?.(); },
  };
}

let host: HTMLElement;
let root: Root;
const flush = async (ms = 0) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const text = () => host.textContent ?? "";
const button = (re: RegExp) => [...host.querySelectorAll("button")].find((b) => re.test(b.getAttribute("aria-label") ?? b.textContent ?? ""));
const batchRow = (name: string) => [...host.querySelectorAll(".batch-item")].find((li) => li.querySelector(".batch-name")?.textContent === name) as HTMLElement | undefined;
const statusOf = (name: string) => batchRow(name)?.querySelector(".batch-status")?.textContent;

async function choose(...files: File[]) {
  const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
  await act(async () => {
    Object.defineProperty(input, "files", { configurable: true, get: () => Object.assign([...files], { item: (i: number) => files[i] }) });
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}
const click = async (el: HTMLElement | undefined) => { expect(el).toBeDefined(); await act(async () => { el!.click(); }); };

beforeEach(async () => {
  vi.useFakeTimers();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
const render = async () => { await act(async () => { root.render(<DemoApp />); }); };

describe("batch upload: selection", () => {
  it("lists several chosen PDFs, removes one before submitting and leaves out files that are not PDFs", async () => {
    fakeBackend();
    await render();
    await choose(pdf("MBO.pdf"), new File(["x"], "notes.txt", { type: "text/plain" }), pdf("Hamburg.pdf"), pdf("ISO.pdf"));
    expect(text()).toContain("3 PDFs selected");
    expect(text()).toContain("notes.txt was not added");
    const names = () => [...host.querySelectorAll(".batch-selection .batch-name")].map((e) => e.textContent);
    expect(names()).toEqual(["MBO.pdf", "Hamburg.pdf", "ISO.pdf"]);
    await choose(pdf("MBO.pdf")); // the same file again is not added twice
    expect(names()).toHaveLength(3);
    await click(button(/^Remove Hamburg\.pdf$/));
    expect(names()).toEqual(["MBO.pdf", "ISO.pdf"]);
    expect(button(/Process 2 documents/)?.hasAttribute("disabled")).toBe(false);
  });

  it("keeps the single-file flow: one PDF is processed with Process document", async () => {
    fakeBackend();
    await render();
    await choose(pdf("MBO.pdf"));
    expect(text()).toContain("MBO.pdf");
    expect(button(/^Process document$/)).toBeDefined();
    expect(host.querySelector(".batch-selection")).toBeNull();
  });
});

describe("batch upload: queue", () => {
  it("uploads one file at a time in the chosen order, then shows each document's own status", async () => {
    const backend = fakeBackend();
    backend.hold();
    await render();
    await choose(pdf("MBO.pdf"), pdf("Hamburg.pdf"), pdf("EU.pdf"));
    await click(button(/Process 3 documents/));
    await flush();
    expect(statusOf("MBO.pdf")).toBe("Uploading");
    expect(statusOf("Hamburg.pdf")).toBe("Waiting");
    expect(backend.calls.filter((c) => c === "POST /api/jobs")).toHaveLength(1); // never two uploads at once
    backend.release();
    await flush();
    backend.release();
    await flush();
    backend.release();
    await flush();
    expect(backend.uploads).toEqual(["MBO.pdf", "Hamburg.pdf", "EU.pdf"]);
    expect(statusOf("MBO.pdf")).toBe("Queued");
    expect(batchRow("EU.pdf")?.textContent).toContain("position 3 in the queue");
    // the library is read again after uploads, without a manual refresh
    expect(backend.calls.filter((c) => c === "GET /api/documents").length).toBeGreaterThan(1);

    backend.set("j1", { status: "processing", stage: "extracting", queuePosition: null });
    backend.set("j2", { queuePosition: 1 });
    await flush(1600);
    expect(statusOf("MBO.pdf")).toBe("Processing");
    expect(batchRow("MBO.pdf")?.textContent).toContain("Analyzing document structure");
    expect(text()).toContain("0 of 3 finished · 1 processing · 2 waiting");
  });

  it("a failed document does not stop the others; a completed one opens while the rest is still processing", async () => {
    const backend = fakeBackend();
    await render();
    await choose(pdf("broken.pdf"), pdf("MBO.pdf"), pdf("Hamburg.pdf"));
    await click(button(/Process 3 documents/));
    await flush();
    await flush();
    backend.set("j1", { status: "failed", message: "The PDF could not be processed." });
    backend.set("j2", { status: "completed" });
    backend.set("j3", { status: "processing", stage: "normalizing" });
    await flush(1600);
    expect(statusOf("broken.pdf")).toBe("Failed");
    expect(batchRow("broken.pdf")?.textContent).toContain("could not be processed");
    expect(statusOf("MBO.pdf")).toBe("Completed");
    expect(statusOf("Hamburg.pdf")).toBe("Processing");

    await click(button(/^Open MBO\.pdf$/));
    await flush();
    expect(host.querySelector(".home")).toBeNull(); // the result view of MBO.pdf
    expect(backend.calls).toContain("GET /api/jobs/j2/files/document_model.json");

    // the queue keeps being followed while the document is open
    backend.set("j3", { status: "completed" });
    const before = backend.calls.filter((c) => c === "GET /api/jobs/j3").length;
    await flush(1600);
    expect(backend.calls.filter((c) => c === "GET /api/jobs/j3").length).toBeGreaterThan(before);
  });

  it("an upload the backend refuses is shown as not uploaded and the next file is still sent", async () => {
    const backend = fakeBackend();
    await render();
    await choose(pdf("not-a-pdf.pdf"), pdf("MBO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    await flush();
    expect(statusOf("not-a-pdf.pdf")).toBe("Not uploaded");
    expect(batchRow("not-a-pdf.pdf")?.textContent).toContain("The file is not a PDF.");
    expect(statusOf("MBO.pdf")).toBe("Queued");
    expect(backend.uploads).toEqual(["not-a-pdf.pdf", "MBO.pdf"]);
  });

  it("cancels a queued document and processes a failed one again under the same id", async () => {
    const backend = fakeBackend();
    await render();
    await choose(pdf("MBO.pdf"), pdf("ISO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    await flush();
    await click(button(/^Cancel ISO\.pdf$/));
    expect(statusOf("ISO.pdf")).toBe("Cancelled");
    expect(backend.calls).toContain("POST /api/jobs/j2/cancel");

    backend.set("j1", { status: "failed", message: "Processing was interrupted by a server restart." });
    await flush(1600);
    await click(button(/^Retry MBO\.pdf$/));
    expect(backend.calls).toContain("POST /api/jobs/j1/retry");
    expect(statusOf("MBO.pdf")).toBe("Queued");
    expect(backend.uploads).toEqual(["MBO.pdf", "ISO.pdf"]); // nothing uploaded again
  });

  it("asks before stopping a document that is being processed", async () => {
    const backend = fakeBackend();
    await render();
    await choose(pdf("MBO.pdf"), pdf("ISO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    await flush();
    backend.set("j1", { status: "processing", stage: "extracting" });
    await flush(1600);
    await click(button(/^Stop processing MBO\.pdf$/));
    expect(text()).toContain("the other documents are not affected");
    await click([...host.querySelectorAll<HTMLButtonElement>(".batch .demo-confirm button")].find((b) => b.textContent === "Stop processing"));
    expect(backend.calls).toContain("POST /api/jobs/j1/cancel");
    expect(batchRow("MBO.pdf")?.textContent).toContain("Stopping document processing");
  });

  it("without database persistence, retry uploads the browser's copy again and open uses it as the PDF", async () => {
    const backend = fakeBackend({ persistent: false });
    await render();
    await choose(pdf("MBO.pdf"), pdf("ISO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    await flush();
    backend.set("j1", { status: "failed", message: "The PDF could not be processed." });
    backend.set("j2", { status: "completed" });
    await flush(1600);
    await click(button(/^Retry MBO\.pdf$/));
    await flush();
    await flush();
    expect(backend.uploads).toEqual(["MBO.pdf", "ISO.pdf", "MBO.pdf"]);
    expect(backend.calls).toContain("DELETE /api/jobs/j1"); // the replaced upload is released
    expect(statusOf("MBO.pdf")).toBe("Queued");

    await click(button(/^Open ISO\.pdf$/));
    await flush();
    expect(host.querySelector(".home")).toBeNull(); // opened with the local PDF although the backend has none
  });

  it("clears finished documents from the queue, while the library keeps them", async () => {
    const backend = fakeBackend();
    await render();
    await choose(pdf("MBO.pdf"), pdf("ISO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    await flush();
    backend.set("j1", { status: "completed" });
    await flush(1600);
    await click(button(/^Clear finished$/));
    expect(batchRow("MBO.pdf")).toBeUndefined();
    expect(batchRow("ISO.pdf")).toBeDefined();
    expect(backend.calls).not.toContain("DELETE /api/jobs/j1");
  });

  it("warns before leaving the page while files are not uploaded yet", async () => {
    const backend = fakeBackend();
    backend.hold();
    await render();
    await choose(pdf("MBO.pdf"), pdf("ISO.pdf"));
    await click(button(/Process 2 documents/));
    await flush();
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    backend.release();
    await flush();
    backend.release();
    await flush();
    const later = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(later);
    expect(later.defaultPrevented).toBe(false); // uploaded: the backend keeps processing them after a reload
  });
});
