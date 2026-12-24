// @vitest-environment jsdom
// The library also follows queued documents (after a page reload the batch panel is gone): their place in the queue,
// the stage, why one failed, and cancel / retry for each document on its own.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RecentDocuments, statusNote } from "./RecentDocuments";
import type { StoredDocument } from "../demo/live";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const created_at = "2026-12-20T10:00:00Z";
let docs: StoredDocument[];
let calls: string[];
let host: HTMLElement;
let root: Root;

beforeEach(() => {
  calls = [];
  docs = [
    { id: "p", filename: "MBO.pdf", status: "processing", stage: "extracting", created_at },
    { id: "q", filename: "Hamburg.pdf", status: "queued", queuePosition: 1, created_at },
    { id: "f", filename: "ISO.pdf", status: "failed", message: "Processing was interrupted by a server restart.", created_at },
    { id: "c", filename: "EU.pdf", status: "completed", created_at },
  ];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${(init?.method ?? "GET").toUpperCase()} ${url}`);
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    const id = url.match(/\/api\/jobs\/([^/]+)\//)?.[1];
    if (url.endsWith("/cancel")) { docs = docs.map((d) => (d.id === id ? { ...d, status: "cancelled", message: "Processing was cancelled." } : d)); return json({}); }
    if (url.endsWith("/retry")) {
      if (id === "c") return json({ detail: "Only a failed or cancelled document can be processed again." }, 409);
      docs = docs.map((d) => (d.id === id ? { ...d, status: "queued", message: null, queuePosition: 2 } : d)); return json({}, 202);
    }
    return json(docs);
  }));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  vi.unstubAllGlobals();
});

const button = (label: string) => [...host.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === label);
const row = (name: string) => [...host.querySelectorAll(".demo-docitem")].find((li) => li.textContent?.includes(name))!;

describe("document library: queue status and actions", () => {
  it("shows the place in the queue, the stage and the reason of a failure", async () => {
    await act(async () => { root.render(<RecentDocuments onOpen={() => {}} />); });
    expect(row("Hamburg.pdf").textContent).toContain("position 1 in the queue");
    expect(row("MBO.pdf").textContent).toContain("Analyzing document structure");
    expect(row("ISO.pdf").textContent).toContain("interrupted by a server restart");
    expect(statusNote(docs[3])).toBeNull();
  });

  it("cancels a queued document at once and processes a failed one again", async () => {
    await act(async () => { root.render(<RecentDocuments onOpen={() => {}} />); });
    expect(button("Cancel processing of EU.pdf")).toBeUndefined(); // completed: nothing to cancel
    expect(button("Process EU.pdf again")).toBeUndefined();
    await act(async () => { button("Cancel processing of Hamburg.pdf")!.click(); });
    expect(calls).toContain("POST /api/jobs/q/cancel");
    expect(row("Hamburg.pdf").textContent).toContain("Cancelled");

    await act(async () => { button("Process ISO.pdf again")!.click(); });
    expect(calls).toContain("POST /api/jobs/f/retry");
    expect(row("ISO.pdf").textContent).toContain("position 2 in the queue");
  });

  it("asks before stopping a document that is being processed", async () => {
    await act(async () => { root.render(<RecentDocuments onOpen={() => {}} />); });
    await act(async () => { button("Cancel processing of MBO.pdf")!.click(); });
    expect(calls).not.toContain("POST /api/jobs/p/cancel");
    expect(row("MBO.pdf").textContent).toContain("No result is saved");
    const stop = [...row("MBO.pdf").querySelectorAll("button")].find((b) => b.textContent === "Stop processing")!;
    await act(async () => { stop.click(); });
    expect(calls).toContain("POST /api/jobs/p/cancel");
  });
});
