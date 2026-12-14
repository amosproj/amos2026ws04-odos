// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DefinitionExtraction, definitionLegalSource, newDefinitionSession } from "./DefinitionExtraction";
import { decideOntologyMapping, getOntologyMapping, getOntologyMappingLlmContext, removeOntologyMapping, searchOntologyTerms, uploadOntology, HttpError } from "./live";
import type { MappingView, MappingRow, MappingLlmContext } from "./ontologyMapping";
vi.mock("./live", async (original) => ({
  ...await original<typeof import("./live")>(),
  getOntologyMapping: vi.fn(), uploadOntology: vi.fn(), decideOntologyMapping: vi.fn(), getOntologyMappingLlmContext: vi.fn(),
  removeOntologyMapping: vi.fn(), searchOntologyTerms: vi.fn(), regenerateOntologyMapping: vi.fn(), downloadOntologyMapping: vi.fn(),
}));
import type { DemoResult } from "./fixtures";
import { legal, model } from "./ruleTestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const reduced = { ...legal, id: "reduced-source" };
const result = { title: "Test document", filename: "test.pdf", model, json: JSON.stringify(legal), download: { href: "/legal", name: "legal.json" },
  live: { jobId: "j1", persistent: true, legal, llmInputV1: reduced, ruleJson: null, ruleDownload: { href: "/rules", name: "rules.json" } } } as DemoResult;

const term = (id: string, label: string, extra = {}) => ({ id, iri: `https://example.test/#${id}`, curie: `ex:${id}`, kind: "class", label, description: `${label} description`, synonyms: [], parents: [], owner: null, range: null, sourceKey: id, ...extra });
const row = (over: Partial<MappingRow> = {}): MappingRow => ({
  definition: { id: "def-1", term: "Gebäude", citationForm: null, aliases: [], text: "Gebäude sind selbständig benutzbare Anlagen.", citation: "§ 2 Abs. 2", anchorElementId: "p1", pages: [1], scope: { kind: "document" }, uncertainty: [], category: null },
  lane: "review", status: "pending", revision: "r1", suggestionStatus: "candidates", warnings: ["several_candidates_score_alike"],
  candidates: [{ objectId: "Building", rank: 1, score: 0.85, suggestedPredicate: "skos:closeMatch", evidence: [{ stage: "fuzzy", measure: "token_dice", score: 0.85, subjectField: "term", objectField: "label", matched: "gebaeude" }] },
    { objectId: "SchoolBuilding", rank: 2, score: 0.72, suggestedPredicate: "skos:narrowMatch", evidence: [{ stage: "lexical", measure: "compound_head", score: 0.72 }] }],
  decisions: [], terms: { Building: term("Building", "Building"), SchoolBuilding: term("SchoolBuilding", "School building", { parents: [{ id: "Building", label: "Building" }] }) }, ...over,
});
const ontology = { id: "https://example.test/#", title: "school", version: "abc", format: "terminusdb", filename: "school.json", sha256: "f".repeat(64), termCount: 2, termKinds: { class: 2 }, warnings: [] };
const counts = (over = {}) => ({ accepted: 0, rejected: 0, pending: 1, unmappable: 0, noCandidates: 0, applicable: 0, auto: 0, approved: 0, review: 1, unmatched: 0, ...over });
const mapped = (over: Partial<MappingView> = {}): MappingView => ({ ontology, ontologySource: "enterprise", mappingSetId: "urn:x", suggestionsStale: false, counts: counts(), rows: [row()], predicates: [], ...over });
const context = (over: Partial<MappingLlmContext> = {}): MappingLlmContext => ({ ontology, entries: [], applicableMappings: 0, definitionsWithMappings: 0, excluded: {}, definitionsState: "current", ...over });

let root: Root;
let host: HTMLDivElement;
const next = vi.fn();
function Harness() {
  const [session, setSession] = useState(newDefinitionSession);
  return <DefinitionExtraction result={result} session={session} onChange={setSession} header={<header>ODOS workflow</header>} onBack={() => {}} onContinue={next} />;
}
const button = (text: string, within: ParentNode = host) => [...within.querySelectorAll("button")].find(b => b.textContent?.includes(text))!;
const click = async (el: HTMLElement) => { await act(async () => { el.click(); }); };
const setValue = async (input: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
async function render(initial: MappingView) {
  vi.mocked(getOntologyMapping).mockResolvedValue(initial);
  vi.mocked(getOntologyMappingLlmContext).mockResolvedValue(context());
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => { root.render(<Harness />); });
  await vi.waitFor(() => expect(host.textContent).not.toContain("Loading the mapping"));
}
beforeEach(() => { vi.clearAllMocks(); next.mockReset(); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("definition extraction without a stored ontology", () => {
  beforeEach(() => render({ ontology: null, definitionsCount: 1 }));
  it("prefers the reduced legal input", () => {
    expect(definitionLegalSource(result)).toBe(reduced);
    expect(definitionLegalSource({ ...result, live: { ...result.live!, llmInputV1: null } })).toBe(legal);
  });
  it("needs an ontology or an explicit skip before continuing", async () => {
    expect(getOntologyMapping).toHaveBeenCalledWith("j1", expect.anything());
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
    expect(button("Download SSSOM")).toBeUndefined();
    expect(host.textContent).toContain("without an LLM");
    await click(host.querySelector<HTMLInputElement>('input[value="skip"]')!);
    expect(host.querySelector('input[type="file"]')).toBeNull();
    await click(button("Skip and continue"));
    expect(next).toHaveBeenCalledOnce();
    expect(uploadOntology).not.toHaveBeenCalled();
  });
  it("uploads the ontology to the backend with its source and shows the suggestions", async () => {
    vi.mocked(uploadOntology).mockResolvedValue(mapped({ ontologySource: "industry" }));
    await click(host.querySelector<HTMLInputElement>('input[value="industry"]')!);
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.accept).toContain(".ttl");
    const file = new File(["[]"], "school.json");
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await vi.waitFor(() => expect(host.textContent).toContain("Review mappings"));
    expect(uploadOntology).toHaveBeenCalledWith("j1", file, "industry");
    expect(host.textContent).toContain("school.json");
    expect(host.textContent).toContain("similarity 0.85");
    expect(host.textContent).toContain("Several candidates score almost the same");
    expect(button("Continue to Rule Extraction").disabled).toBe(false);
  });
  it("shows the backend's reason when an ontology is refused", async () => {
    vi.mocked(uploadOntology).mockRejectedValue(new HttpError("The JSON-LD document loads a remote @context, which is not allowed.", 422, "remote_context"));
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File(["{}"], "remote.jsonld")], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await vi.waitFor(() => expect(host.querySelector('[role="alert"]')?.textContent).toContain("remote @context"));
    expect(button("Continue to Rule Extraction").disabled).toBe(true);
  });
});

describe("reviewing stored mappings", () => {
  beforeEach(() => render(mapped()));
  it("sends decisions with reviewer, relation and comment, and shows the backend's answer", async () => {
    await setValue(host.querySelector<HTMLInputElement>(".mapping-reviewer input")!, "Reviewer");
    await setValue(host.querySelector("textarea")!, "Same meaning in this regulation.");
    const select = host.querySelector<HTMLSelectElement>(".mapping-candidate select")!;
    expect(select.value).toBe("skos:closeMatch");
    await act(async () => { select.value = "skos:exactMatch"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    const accepted = row({ lane: "approved", status: "accepted", decisions: [{ definitionId: "def-1", objectId: "Building", status: "accepted", predicate: "skos:exactMatch", comment: "Same meaning in this regulation.", reviewer: "Reviewer", decidedAt: "2026-12-11T10:00:00Z", origin: "suggestion", score: 0.85, approval: "human", carriedFrom: null, applies: true, notApplicableReason: null }] });
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped({ counts: counts({ accepted: 1, pending: 0, applicable: 1, approved: 1, review: 0 }), rows: [accepted] }));
    vi.mocked(getOntologyMappingLlmContext).mockResolvedValue(context({ applicableMappings: 1, definitionsWithMappings: 1, excluded: { not_accepted: 2 } }));
    await click(button("Approve"));
    expect(decideOntologyMapping).toHaveBeenCalledWith("j1", { definitionId: "def-1", objectId: "Building", action: "accept", predicate: "skos:exactMatch", comment: "Same meaning in this regulation.", reviewer: "Reviewer", expectedRevision: "r1" });
    await vi.waitFor(() => expect(host.textContent).toContain("1 accepted mapping for 1 definition"));
    expect(host.textContent).toContain("Approved as exact match · Reviewer");
    expect(host.textContent).toContain("Not used: 2 not accepted");
  });
  it("shows a refused decision without changing the state", async () => {
    await setValue(host.querySelector<HTMLInputElement>(".mapping-reviewer input")!, "Reviewer");
    vi.mocked(decideOntologyMapping).mockRejectedValue(new HttpError("Add a reason before rejecting a suggestion.", 422, "comment_required"));
    await click(button("Reject"));
    await vi.waitFor(() => expect(host.querySelector('[role="alert"]')?.textContent).toContain("Add a reason"));
    expect(host.textContent).toContain("0 accepted");
  });
  it("reloads the mapping when another reviewer changed the row meanwhile", async () => {
    await setValue(host.querySelector<HTMLInputElement>(".mapping-reviewer input")!, "Reviewer");
    await setValue(host.querySelector("textarea")!, "Not the same thing.");
    vi.mocked(decideOntologyMapping).mockRejectedValue(new HttpError("The decisions on this definition were changed meanwhile.", 409, "decision_conflict"));
    const changed = row({ lane: "approved", status: "accepted", revision: "r2", decisions: [{ definitionId: "def-1", objectId: "Building", status: "accepted", predicate: "skos:closeMatch", comment: "", reviewer: "Reviewer B", decidedAt: "2026-12-11T10:00:00Z", origin: "suggestion", score: 0.85, approval: "human", carriedFrom: null, applies: true, notApplicableReason: null }] });
    vi.mocked(getOntologyMapping).mockResolvedValue(mapped({ counts: counts({ accepted: 1, pending: 0, applicable: 1, approved: 1, review: 0 }), rows: [changed] }));
    await click(button("Reject"));
    await vi.waitFor(() => expect(host.textContent).toContain("Approved as close match · Reviewer B"));
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("changed meanwhile");
  });
  it("finds another ontology term for a manual choice", async () => {
    vi.mocked(searchOntologyTerms).mockResolvedValue([term("Annex", "Annex building")]);
    await setValue(host.querySelector<HTMLInputElement>(".mapping-search input")!, "annex");
    await click(button("Search"));
    await vi.waitFor(() => expect(host.textContent).toContain("Annex building"));
    expect(searchOntologyTerms).toHaveBeenCalledWith("j1", "annex");
    expect(host.textContent).toContain("chosen manually");
  });
  it("marks accepted mappings that no longer apply", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ lane: "approved", status: "accepted", decisions: [{ definitionId: "def-1", objectId: "Building", status: "accepted", predicate: "skos:closeMatch", comment: "", reviewer: "R", decidedAt: "t", origin: "suggestion", score: 0.85, approval: "human", carriedFrom: "a".repeat(64), applies: false, notApplicableReason: "ontology_term_changed" }] })] }));
    expect(host.textContent).toContain("not used by rule extraction: the ontology term changed");
    expect(host.textContent).toContain("kept from an earlier ontology version");
  });
  it("warns that a stored mapping is still used when skipping, and can remove it", async () => {
    await click(host.querySelector<HTMLInputElement>('input[value="skip"]')!);
    expect(host.textContent).toContain("rule extraction uses its accepted mappings");
    vi.mocked(removeOntologyMapping).mockResolvedValue(undefined);
    await click(button("Remove ontology and decisions"));
    expect(removeOntologyMapping).toHaveBeenCalledWith("j1");
    await vi.waitFor(() => expect(host.textContent).not.toContain("Review mappings"));
  });
});

describe("automatic matches and review lanes", () => {
  const auto = row({ lane: "auto", status: "accepted", warnings: [], decisions: [{ definitionId: "def-1", objectId: "Building", status: "accepted", predicate: "skos:closeMatch", comment: "", reviewer: "automatic matching", decidedAt: "2026-12-13T10:00:00Z", origin: "suggestion", score: 1, approval: "automatic", carriedFrom: null, applies: true, notApplicableReason: null }] });
  const unmatched = row({ lane: "unmatched", suggestionStatus: "no_match", candidates: [], warnings: [], definition: { ...row().definition, id: "def-2", term: "Sonderbau" } });
  const view = () => mapped({ counts: counts({ accepted: 1, applicable: 1, auto: 1, review: 1, unmatched: 1, pending: 2 }), rows: [auto, row({ definition: { ...row().definition, id: "def-3", term: "Fluchtweg" } }), unmatched] });
  beforeEach(() => render(view()));
  it("groups rows by what they need and keeps automatic matches visible but collapsed", () => {
    expect(host.textContent).toContain("1 matched (1 automatically)");
    expect(host.textContent).toContain("1 need review");
    const lanes = [...host.querySelectorAll<HTMLDetailsElement>(".mapping-lane")];
    expect(lanes.map(l => [l.className.match(/lane-(\w+)/)![1], l.open])).toEqual([["review", true], ["unmatched", true], ["auto", false]]);
    expect(host.textContent).toContain("Matched automatically as close match · not yet confirmed by a person");
    expect(host.querySelectorAll(".mapping-flag").length).toBe(0);
  });
  it("lets a person upgrade an automatic close match to an exact match with the approval", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(view());
    const lane = host.querySelector(".mapping-lane.lane-auto")!;
    const select = lane.querySelector<HTMLSelectElement>(".mapping-relation select")!;
    expect(select.disabled).toBe(false);
    await act(async () => { select.value = "skos:exactMatch"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    await click(button("Approve", lane));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ action: "accept", predicate: "skos:exactMatch" }));
  });
  it("approves, rejects or undoes an automatic match with one click and without a name or comment", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(view());
    const lane = () => host.querySelector(".mapping-lane.lane-auto")!;
    await click(button("Approve", lane()));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: "Building", action: "accept", predicate: "skos:closeMatch", comment: "", reviewer: expect.any(String) }));
    await click(button("Undo", lane()));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ action: "reset", objectId: "Building" }));
  });
});
