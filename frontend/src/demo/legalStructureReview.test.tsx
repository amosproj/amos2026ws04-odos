// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LegalStructureReview } from "./LegalStructureReview";
import { el, modelOf } from "../testing";
import { demoResult, ABS1 } from "./ruleTestData";
import type { StructureReviewState } from "./live";

vi.mock("../components/PdfViewer", () => ({ PdfViewer: ({ page }: { page: number }) => <div data-testid="pdf" data-page={page} /> }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let root: Root;
let host: HTMLDivElement;
let state: StructureReviewState;
let sent: Array<Record<string, unknown>>;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const settle = async () => { for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); }); };
const click = async (label: string) => {
  const button = [...host.querySelectorAll<HTMLButtonElement>("button")].find(b => (b.getAttribute("aria-label") ?? b.textContent)?.trim() === label);
  expect(button).toBeDefined();
  await act(async () => button!.click()); await settle();
};
const fill = async (element: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  await act(async () => {
    const proto = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(element, value);
    element.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
beforeEach(async () => {
  localStorage.clear(); sent = [];
  state = { sourceSha256: "a".repeat(64), revision: 0, textRevision: 0, entries: {}, counts: { pending: 1, accepted: 0, rejected: 0 }, total: 1, workingFile: "reviewed_legal.json" };
  vi.stubGlobal("fetch", vi.fn(async (_url: unknown, init?: RequestInit) => {
    if (!init?.method) return json(state);
    const body = JSON.parse(String(init.body)) as Record<string, unknown>; sent.push(body);
    const id = String(body.elementId);
    state = { ...state, revision: state.revision + 1, entries: { ...state.entries, [id]: {
      status: body.action === "accept" ? "accepted" : body.action === "reject" ? "rejected" : "pending",
      editedText: body.action === "edit" ? String(body.text) : state.entries[id]?.editedText ?? null,
      comment: String(body.comment ?? ""), reviewer: String(body.reviewer), at: "2026-12-01T22:00:00Z",
    } } };
    return json(state);
  }));
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  const result = demoResult();
  result.live = { ...result.live!, legal: { title: "Example", frontMatter: [], tableOfContents: [], structure: [{ id: ABS1, type: "subsection", marker: "(1)", text: "Original legal text", pages: [3] }] } };
  await act(async () => root.render(<LegalStructureReview result={result} pdfUrl="blob:pdf" onBack={() => {}} />));
  await settle();
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); });

it("expands a legal element's complete text and selects its PDF page", async () => {
  expect(host.querySelector(".lsr-text")).toBeNull();
  await act(async () => host.querySelector<HTMLButtonElement>(".lsr-expand")!.click());
  expect(host.querySelector(".lsr-text")?.textContent).toBe("Original legal text");
  expect(host.querySelector('[data-testid="pdf"]')?.getAttribute("data-page")).toBe("3");
});
it("saves an own-text correction with a comment and optimistic revision", async () => {
  await fill(host.querySelector<HTMLInputElement>(".rex-name input")!, "Reviewer");
  await click("Edit");
  const fields = host.querySelectorAll<HTMLTextAreaElement>(".lsr-editor textarea");
  await fill(fields[0], "Corrected legal text"); await fill(fields[1], "OCR correction");
  await click("Save text correction");
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ action: "edit", text: "Corrected legal text", comment: "OCR correction", expectedRevision: 0, sourceSha256: "a".repeat(64) });
  expect(host.querySelector(".lsr-text")?.textContent).toBe("Corrected legal text");
});
it("keeps an unsaved text correction when a comment on the same element is saved", async () => {
  await fill(host.querySelector<HTMLInputElement>(".rex-name input")!, "Reviewer");
  await click("Edit");
  await fill(host.querySelectorAll<HTMLTextAreaElement>(".lsr-editor textarea")[0], "Corrected legal text");
  await click("Comment");
  await fill(host.querySelector<HTMLTextAreaElement>(".lsr-editor textarea")!, "Check the scan");
  await click("Save comment");
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ action: "comment", comment: "Check the scan" });
  expect(host.querySelectorAll<HTMLTextAreaElement>(".lsr-editor textarea")[0].value).toBe("Corrected legal text"); // still open, still unsaved
  await click("Save text correction");
  expect(sent[1]).toMatchObject({ action: "edit", text: "Corrected legal text", comment: "Check the scan" });
  expect(host.querySelector(".lsr-editor")).toBeNull();
});
it("requires an explanation for a rejection and keeps the element visible", async () => {
  await fill(host.querySelector<HTMLInputElement>(".rex-name input")!, "Reviewer");
  await click("Reject (1)");
  const save = [...host.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent === "Save rejection")!;
  expect(save.disabled).toBe(true);
  await fill(host.querySelector<HTMLTextAreaElement>(".lsr-editor textarea")!, "Wrong hierarchy");
  await click("Save rejection");
  expect(sent[0]).toMatchObject({ action: "reject", comment: "Wrong hierarchy" });
  expect(host.querySelector(".lsr-row.rejected")).not.toBeNull();
  expect(host.querySelector(".lsr-text")?.textContent).toBe("Original legal text");
});

it("offers only a reviewer-name input at the top, without an article field", () => {
  const inputs = host.querySelectorAll<HTMLInputElement>(".page-head input");
  expect(inputs).toHaveLength(1);
  expect(inputs[0].placeholder).toBe("Your name");
  expect(host.textContent).not.toContain("Find an element");
});

it("shows the workflow header it is given and no guidance paragraphs", async () => {
  await act(async () => root.render(<LegalStructureReview result={demoResult()} pdfUrl="blob:pdf" header={<header>Workflow steps</header>} onBack={() => {}} />));
  await settle();
  expect(host.querySelector("header")?.textContent).toBe("Workflow steps");
  expect(host.textContent).not.toContain("Optional source review.");
  expect(host.textContent).not.toContain("Edit each element's own text;");
});

it("uses the document hierarchy and folds front matter, TOC, parts and annexes without saving a review", async () => {
  const result = demoResult();
  result.model = modelOf([
    el("root", "document", null, ["front", "toc", "part", "annex"], { region: "document" }),
    el("front", "front_matter", "root", ["front-text"], { region: "front", title: "Cover" }),
    el("front-text", "text", "front", [], { region: "front" }),
    el("toc", "toc", "root", ["toc-text"], { region: "toc", title: "Contents" }),
    el("toc-text", "toc_entry", "toc", [], { region: "toc" }),
    el("part", "teil", "root", [ABS1], { title: "First part" }),
    el(ABS1, "absatz", "part", [], { marker: "(1)" }),
    el("annex", "anlage", "root", ["annex-text"], { region: "annex", title: "Annex A" }),
    el("annex-text", "text", "annex", [], { region: "annex" }),
  ]);
  result.live = { ...result.live!, legal: { title: "Example", frontMatter: [], tableOfContents: [], structure: [
    { id: "part", type: "part", title: "First part", children: [{ id: ABS1, type: "subsection", marker: "(1)", text: "Original legal text" }] },
    { id: "annex", type: "annex", title: "Annex A", children: [{ id: "annex-text", type: "text", text: "Annex contents" }] },
  ] } };
  await act(async () => root.render(<LegalStructureReview result={result} pdfUrl="blob:pdf" onBack={() => {}} />));
  await settle();
  for (const id of ["group:front", "toc", "part", "annex"]) {
    const branch = host.querySelector<HTMLElement>(`[data-branch="${id}"]`)!;
    const toggle = branch.querySelector<HTMLButtonElement>(".lsr-group-toggle, .lsr-branch-toggle")!;
    const children = [...branch.children].find(child => child.classList.contains("lsr-branches")) as HTMLElement;
    const before = children.hidden;
    await act(async () => toggle.click());
    expect(children.hidden).toBe(!before);
    await act(async () => toggle.click());
    expect(children.hidden).toBe(before);
  }
  expect(sent).toHaveLength(0);
});

it("opens individual child rows from a chapter heading, never their combined text", async () => {
  const result = demoResult();
  result.model = modelOf([
    el("root", "document", null, ["chapter"], { region: "document" }),
    el("chapter", "chapter", "root", [ABS1], { marker: "KAPITEL I", title: "General provisions" }),
    el(ABS1, "article", "chapter", [], { marker: "Artikel 1", title: "Scope" }),
  ]);
  result.live = { ...result.live!, legal: { title: "Example", frontMatter: [], tableOfContents: [], structure: [
    { id: "chapter", type: "chapter", marker: "KAPITEL I", text: "Chapter introduction.", children: [
      { id: ABS1, type: "article", marker: "Artikel 1", text: "Individual article text." },
    ] },
  ] } };
  await act(async () => root.render(<LegalStructureReview result={result} pdfUrl="blob:pdf" onBack={() => {}} />));
  await settle();
  const branch = host.querySelector<HTMLElement>('[data-branch="chapter"]')!;
  const row = branch.querySelector<HTMLElement>('[data-element="chapter"]')!;
  const heading = row.querySelector<HTMLButtonElement>(".lsr-expand")!;
  const children = [...branch.children].find(child => child.classList.contains("lsr-branches")) as HTMLElement;
  await act(async () => heading.click());
  expect(children.hidden).toBe(true);
  await act(async () => heading.click());
  expect(children.hidden).toBe(false);
  expect(host.querySelector(".lsr-text")).toBeNull();
  expect(children.querySelector(`[data-element="${ABS1}"]`)).not.toBeNull();
  await act(async () => row.querySelector<HTMLButtonElement>(".lsr-text-toggle")!.click());
  expect(row.querySelector(".lsr-text")?.textContent).toBe("Chapter introduction.");
  expect(row.querySelector(".lsr-text")?.textContent).not.toContain("Individual article text.");
  const child = children.querySelector<HTMLElement>(`[data-element="${ABS1}"]`)!;
  await act(async () => child.querySelector<HTMLButtonElement>(".lsr-expand")!.click());
  expect(child.querySelector(".lsr-text")?.textContent).toBe("Individual article text.");
  expect(sent).toHaveLength(0);
});
