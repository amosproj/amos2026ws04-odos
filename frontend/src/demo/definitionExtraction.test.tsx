// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DefinitionExtraction, definitionLegalSource, definitionPreview, newDefinitionSession } from "./DefinitionExtraction";
import { getDefinitions, getDefinitionsStatus } from "./live";
import { definitionsDocument, definitionsStatus, definition } from "./definitionsTestData";
vi.mock("./live", async (original) => ({ ...await original<typeof import("./live")>(), getDefinitions: vi.fn(), getDefinitionsStatus: vi.fn() }));
import type { DemoResult } from "./fixtures";
import { legal, model } from "./ruleTestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const reduced = { ...legal, id: "reduced-source" };
const result = { title: "Test document", filename: "test.pdf", model, json: JSON.stringify(legal), download: { href: "/legal", name: "legal.json" },
  live: { jobId: "j1", persistent: true, legal, llmInputV1: reduced, ruleJson: null, ruleDownload: { href: "/rules", name: "rules.json" } } } as DemoResult;
let root: Root;
let host: HTMLDivElement;
const next = vi.fn();
function Harness() {
  const [session, setSession] = useState(newDefinitionSession);
  return <DefinitionExtraction result={result} session={session} onChange={setSession} header={<header>ODOS workflow</header>} onBack={() => {}} onContinue={next} />;
}
const button = (text: string) => [...host.querySelectorAll("button")].find(b => b.textContent?.includes(text))!;
const click = async (el: HTMLElement) => { await act(async () => { el.click(); }); };
beforeEach(async () => {
  next.mockReset(); host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => { root.render(<Harness />); });
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("definition extraction preview", () => {
  it("prefers the reduced legal input and leaves it unchanged", () => {
    const before = JSON.stringify(result);
    expect(definitionLegalSource(result)).toBe(reduced);
    const file = new File(['{"classes":[]}'], "enterprise.json");
    const preview = definitionPreview(result, { choice: "enterprise", file, ontology: { classes: [] } });
    expect(preview.legalJson).toBe(reduced);
    expect(preview.status).toBe("demo_not_mapped");
    expect(preview.mappings).toEqual([]);
    expect(preview.ontology?.type).toBe("enterprise");
    expect(JSON.stringify(result)).toBe(before);
  });
  it("falls back to the original legal input when no reduced artifact is available", () => {
    expect(definitionLegalSource({ ...result, live: { ...result.live!, llmInputV1: null } })).toBe(legal);
    expect(definitionLegalSource({ ...result, live: undefined })).toEqual(legal);
  });
  it("does not invent mappings or an ontology when skipped", () => {
    const output = definitionPreview(result, { choice: "skip", file: null, ontology: null });
    expect(output.ontology).toBeNull();
    expect(output.mappings).toEqual([]);
    expect(output.status).toBe("demo_not_mapped");
  });
  it("requires a file or explicit skip and explains the demo output", () => {
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
    expect(button("Download mapped definitions")).toBeUndefined();
    expect(button("Map definitions").disabled).toBe(true);
    expect(host.textContent).toContain("local name matching");
    expect(host.querySelector('input[type="file"]')?.hasAttribute("hidden")).toBe(true);
  });
  it("allows explicit skip without model calls", async () => {
    await click(host.querySelector<HTMLInputElement>('input[value="skip"]')!);
    expect(host.querySelector('input[type="file"]')).toBeNull();
    expect(button("Download mapped definitions")).toBeUndefined();
    await click(button("Skip and continue"));
    expect(next).toHaveBeenCalledOnce();
  });
  it("accepts JSON and clears the file when switching ontology type", async () => {
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    const file = new File(['{"classes":["Building"]}'], "enterprise.json");
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await vi.waitFor(() => expect(host.textContent).toContain("enterprise.json"));
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
    expect(button("Map definitions").disabled).toBe(false);
    await click(host.querySelector<HTMLInputElement>('input[value="industry"]')!);
    expect(host.textContent).not.toContain("enterprise.json");
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
  });
  it("rejects malformed JSON without enabling continue", async () => {
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File(['broken'], "bad.json")], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await vi.waitFor(() => expect(host.querySelector('[role="alert"]')).not.toBeNull());
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
  });
});

const setValue = async (input: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value")!.set!.call(input,value);
    input.dispatchEvent(new Event("input", {bubbles:true}));
  });
};
async function uploadSchema() {
 const input=host.querySelector<HTMLInputElement>('input[type="file"]')!;
 Object.defineProperty(input,"files",{value:[new File([JSON.stringify([{ "@type":"@context","@schema":"https://example.test/#" },{"@id":"Gebaeude","@type":"Class"}])],"school.json")],configurable:true});
 await act(async()=>input.dispatchEvent(new Event("change",{bubbles:true})));
 await vi.waitFor(()=>expect(host.textContent).toContain("school.json"));
}
function mappingBackend() {
 const d=definition({term:"Gebäude",anchor:"p1",pages:[1],text:"Gebäude sind Anlagen."});
 vi.mocked(getDefinitions).mockResolvedValue(definitionsDocument({definitions:[d]}));
 vi.mocked(getDefinitionsStatus).mockResolvedValue(definitionsStatus());
 vi.stubGlobal("fetch",vi.fn().mockResolvedValue({ok:true,json:async()=>({structure:[{id:"p1",text:d.text}]})}));
}
describe("real mapping review",()=>{
 afterEach(()=>vi.unstubAllGlobals());
 it("loads backend definitions, requires a reviewer and scope comment, and resets approval after edits",async()=>{
  mappingBackend();await uploadSchema();await click(button("Map definitions"));
  await vi.waitFor(()=>expect(host.textContent).toContain("Review mappings"));
  expect(getDefinitions).toHaveBeenCalledWith("j1");
  expect(button("Download mapped definitions")).toBeDefined();
  await click(button("Accept mapping"));expect(host.textContent).toContain("Enter your reviewer name");
  await setValue(host.querySelector<HTMLInputElement>('section[aria-label="Review definition mappings"] input')!,"Reviewer");
  await click(button("Accept mapping"));expect(host.textContent).toContain("Add a comment");
  await setValue(host.querySelector("textarea")!,"Legal criteria remain applicable.");
  await click(button("Accept mapping"));expect(host.textContent).toContain("1 accepted");
  await setValue(host.querySelector("textarea")!,"Changed scope");expect(host.textContent).toContain("0 accepted");
 });
 it("shows a loading failure without exposing output downloads",async()=>{
  mappingBackend();vi.mocked(getDefinitions).mockRejectedValueOnce(new Error("Definitions unavailable"));await uploadSchema();await click(button("Map definitions"));
  await vi.waitFor(()=>expect(host.textContent).toContain("Definitions unavailable"));expect(button("Download mapped definitions")).toBeUndefined();
 });
});
