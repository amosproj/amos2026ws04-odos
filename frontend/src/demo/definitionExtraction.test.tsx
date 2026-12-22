// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DefinitionExtraction, definitionLegalSource, newDefinitionSession } from "./DefinitionExtraction";
import { decideOntologyMapping, dismissOntologyMappingUpdate, downloadOntologyMapping, getOntologyMapping, getOntologyMappingLlmContext, removeOntologyMapping, searchOntologyTerms, uploadOntology, HttpError } from "./live";
import type { MappingView, MappingRow, MappingLlmContext } from "./ontologyMapping";
vi.mock("./live", async (original) => ({
  ...await original<typeof import("./live")>(),
  getOntologyMapping: vi.fn(), uploadOntology: vi.fn(), decideOntologyMapping: vi.fn(), getOntologyMappingLlmContext: vi.fn(),
  removeOntologyMapping: vi.fn(), searchOntologyTerms: vi.fn(), dismissOntologyMappingUpdate: vi.fn(), downloadOntologyMapping: vi.fn(),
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
const mapped = (over: Partial<MappingView> = {}): MappingView => ({ ontology, ontologySource: "enterprise", mappingSetId: "urn:x", counts: counts(), rows: [row()], predicates: [], ...over });
const context = (over: Partial<MappingLlmContext> = {}): MappingLlmContext => ({ ontology, entries: [], applicableMappings: 0, definitionsWithMappings: 0, excluded: {}, definitionsState: "current", ...over });

let root: Root;
let host: HTMLDivElement;
const next = vi.fn();
function Harness() {
  const [session, setSession] = useState(newDefinitionSession);
  return <DefinitionExtraction result={result} session={session} onChange={setSession} header={<header>ODOS workflow</header>} onBack={() => {}} onContinue={next} />;
}
const button = (text: string, within: ParentNode = host) => { const all = [...within.querySelectorAll("button")]; return (all.find(b => b.textContent === text) ?? all.find(b => b.textContent?.includes(text)))!; };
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
    await vi.waitFor(() => expect(host.querySelector(".om-review")).not.toBeNull());
    expect(uploadOntology).toHaveBeenCalledWith("j1", file, "industry");
    expect(host.textContent).toContain("school.json");
    expect(host.textContent).toContain("Possible match");
    expect(host.querySelector(".map-advanced")!.textContent).toContain("0.85");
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

const decisionOf = (over = {}) => ({ definitionId: "def-1", objectId: "Building", status: "accepted" as const, predicate: "skos:closeMatch" as const, comment: "", reviewer: "Reviewer", decidedAt: "2026-12-11T10:00:00Z", origin: "suggestion" as const, score: 0.85, approval: "human" as const, carriedFrom: null, applies: true, notApplicableReason: null, ...over });
const rowButton = (term: string) => [...host.querySelectorAll<HTMLButtonElement>(".om-row button")].find(b => b.querySelector(".om-row-term")?.textContent === term)!;
const listTerms = () => [...host.querySelectorAll(".om-row .om-row-term")].map(e => e.textContent);
const tab = (label: string) => [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(b => b.textContent?.startsWith(label))!;
const shownTerm = () => host.querySelector(".om-detail .om-term")!.textContent;
const selectRelation = async (value: string) => { const s = host.querySelector<HTMLSelectElement>(".om-relation select")!; await act(async () => { s.value = value; s.dispatchEvent(new Event("change", { bubbles: true })); }); };
const menuItem = async (title: string, item: string) => {
  await click(host.querySelector<HTMLButtonElement>(`button[title="${title}"]`)!);
  await click([...host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find(b => b.textContent?.startsWith(item))!);
};
const addNote = async (text: string) => { await menuItem("More actions", "Add a note"); await setValue(host.querySelector("textarea")!, text); };

describe("reviewing stored mappings", () => {
  beforeEach(() => render(mapped()));
  it("sends decisions with reviewer, relation and note, and shows the backend's answer", async () => {
    await setValue(host.querySelector<HTMLInputElement>(".mapping-reviewer input")!, "Reviewer");
    await addNote("Same meaning in this regulation.");
    expect(host.querySelector<HTMLSelectElement>(".om-relation select")!.value).toBe("skos:closeMatch");
    await selectRelation("skos:exactMatch");
    const accepted = row({ lane: "approved", status: "accepted", decisions: [decisionOf({ predicate: "skos:exactMatch", comment: "Same meaning in this regulation." })] });
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped({ counts: counts({ accepted: 1, pending: 0, applicable: 1, approved: 1, review: 0 }), rows: [accepted] }));
    vi.mocked(getOntologyMappingLlmContext).mockResolvedValue(context({ applicableMappings: 1, definitionsWithMappings: 1, excluded: { rejected: 2, definition_changed: 1 } }));
    await click(button("Approve & next"));
    expect(decideOntologyMapping).toHaveBeenCalledWith("j1", { definitionId: "def-1", objectId: "Building", action: "accept", predicate: "skos:exactMatch", comment: "Same meaning in this regulation.", reviewer: "Reviewer", expectedRevision: "r1" });
    await vi.waitFor(() => expect(host.textContent).toContain("1 accepted mapping for 1 definition"));
    expect(host.querySelector(".om-status")!.textContent).toContain("Approved as Equivalent meaning.Reviewer");
    expect(host.textContent).toContain("Not used: 2 rejected · 1 to check again (the legal definition changed since the decision).");
    expect(button("Undo approval")).toBeDefined();
  });
  it("shows a refused decision without changing the state", async () => {
    vi.mocked(decideOntologyMapping).mockRejectedValue(new HttpError("The decision was refused.", 422, "refused"));
    await click(button("Reject"));
    await vi.waitFor(() => expect(host.querySelector('.map-detail [role="alert"]')?.textContent).toContain("was refused"));
    expect(host.querySelector(".om-metrics")!.textContent).toContain("0Reviewed");
  });
  it("reloads the mapping when another reviewer changed the row meanwhile", async () => {
    vi.mocked(decideOntologyMapping).mockRejectedValue(new HttpError("The decisions on this definition were changed meanwhile.", 409, "decision_conflict"));
    const changed = row({ lane: "approved", status: "accepted", revision: "r2", decisions: [decisionOf({ reviewer: "Reviewer B" })] });
    vi.mocked(getOntologyMapping).mockResolvedValue(mapped({ counts: counts({ accepted: 1, pending: 0, applicable: 1, approved: 1, review: 0 }), rows: [changed] }));
    await click(button("Reject"));
    await vi.waitFor(() => expect(host.textContent).toContain("Approved as Similar meaning.Reviewer B"));
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("changed meanwhile");
  });
  it("changes the match by searching the ontology, and approves the term found", async () => {
    vi.mocked(searchOntologyTerms).mockResolvedValue([term("Annex", "Annex building")]);
    expect(host.querySelector(".mapping-search")).toBeNull();
    await click(button("Change match"));
    await setValue(host.querySelector<HTMLInputElement>(".mapping-search input")!, "annex");
    await click(button("Search"));
    await vi.waitFor(() => expect(host.querySelector(".om-panel")!.textContent).toContain("Annex building"));
    expect(searchOntologyTerms).toHaveBeenCalledWith("j1", "annex");
    expect(host.querySelector(".om-panel")!.textContent).toContain("Found by search");
    await click(button("Use this", host.querySelector(".om-panel")!));
    expect(host.querySelector(".om-match-card .map-term")!.textContent).toBe("Annex building");
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped());
    await click(button("Approve & next"));
    expect(decideOntologyMapping).toHaveBeenCalledWith("j1", expect.objectContaining({ objectId: "Annex", action: "accept", predicate: "skos:relatedMatch" }));
  });
  it("shows the alternative candidates on request and lets one be chosen", async () => {
    expect(host.querySelector(".om-alts")).toBeNull();
    await click(button("View alternatives (1)"));
    await click(button("Use this", host.querySelector(".om-alts")!));
    expect(host.querySelector(".om-match-card .map-term")!.textContent).toBe("School building");
    expect(host.querySelector<HTMLSelectElement>(".om-relation select")!.value).toBe("skos:narrowMatch");
  });
  it("approves without moving on, and offers a way out when no ontology term fits", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped());
    await menuItem("More actions", "Approve and stay here");
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: "Building", action: "accept" }));
    await menuItem("More actions", "No matching term exists");
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: null, action: "unmappable" }));
  });
  it("marks accepted mappings that no longer apply", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ lane: "approved", status: "accepted", decisions: [decisionOf({ reviewer: "R", decidedAt: "t", carriedFrom: "a".repeat(64), applies: false, notApplicableReason: "ontology_term_changed" })] })] }));
    expect(host.querySelector(".om-status")!.textContent).toMatch(/earlier decision \(approved\) needs a new look.*not used by rule extraction: the ontology term changed/i);
  });
  it("tells that a decision was kept from an earlier ontology version", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ lane: "approved", status: "accepted", decisions: [decisionOf({ carriedFrom: "a".repeat(64) })] })] }));
    expect(host.querySelector(".om-status")!.textContent).toContain("Decision kept from an earlier ontology version.");
  });
  it("lets an outdated approval be approved again, or replaced by “no matching term”", async () => {
    act(() => root.unmount()); host.remove();
    const outdated = mapped({ rows: [row({ returned: "definition_changed", decisions: [decisionOf({ predicate: "skos:broadMatch", applies: false, notApplicableReason: "definition_changed" })] })] });
    await render(outdated);
    expect(button("Undo approval")).toBeUndefined();
    expect(host.querySelector<HTMLSelectElement>(".om-relation select")!.value).toBe("skos:broadMatch"); // the relation chosen then
    vi.mocked(decideOntologyMapping).mockResolvedValue(outdated);
    await click(button("Approve & next"));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: "Building", action: "accept", predicate: "skos:broadMatch" }));
    await menuItem("More actions", "No matching term exists");
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: null, action: "unmappable" }));
  });
  it("reports the mappings an update returned to review until the notice is dismissed", async () => {
    act(() => root.unmount()); host.remove();
    const other = row({ definition: { ...row().definition, id: "def-2", term: "Geschosse" }, revision: "r2", returned: "automatic_match_withdrawn", warnings: ["meaning_not_confirmed"] });
    const lost = { objectId: "Building", objectLabel: "Building", status: "accepted" as const };
    await render(mapped({ rows: [row(), other], update: { at: "2026-12-22T10:00:00Z", causes: ["definition_extractor", "matcher"], attention: [
      { ...lost, definitionId: "def-2", term: "Geschosse", approval: "automatic", reason: "automatic_match_withdrawn" },
      { ...lost, definitionId: "gone", term: "Traufe", approval: "human", reason: "definition_removed" }] } }));
    const notice = host.querySelector('[aria-label="Mapping update"]')!;
    expect(notice.textContent).toContain("2 mappings need a new look and are not used until then. All other decisions were kept.");
    expect(notice.textContent).toContain("Traufe → Building (approved): the definition is no longer in the document");
    expect(notice.querySelectorAll("li button")).toHaveLength(1); // a removed definition cannot be opened
    await click(button("Geschosse → Building", notice));
    expect(shownTerm()).toBe("Geschosse");
    expect(host.querySelector(".map-notes")!.textContent).toContain("This was matched automatically before.");
    vi.mocked(dismissOntologyMappingUpdate).mockResolvedValue(mapped({ rows: [row(), other], update: null }));
    await click(button("Dismiss", notice));
    expect(dismissOntologyMappingUpdate).toHaveBeenCalledWith("j1", "2026-12-22T10:00:00Z");
    expect(host.querySelector('[aria-label="Mapping update"]')).toBeNull();
  });
  it("names the same term in the list and in the detail, also after a rejection or “no matching term”", async () => {
    act(() => root.unmount()); host.remove();
    const rejected = row({ decisions: [decisionOf({ status: "rejected" })] });
    const none = row({ lane: "unmappable", definition: { ...row().definition, id: "def-2", term: "Geschosse" }, decisions: [decisionOf({ definitionId: "def-2", objectId: null, status: "unmappable", predicate: null })] });
    await render(mapped({ rows: [rejected, none] }));
    await click(tab("All definitions"));
    expect([...host.querySelectorAll(".om-row-match")].map(e => e.textContent)).toEqual(["School building", "No matching term"]);
    await click(rowButton("Gebäude"));
    expect(host.querySelector(".map-match .map-term")!.textContent).toBe("School building");
  });
  it("says when the ontology does not speak the language of the document", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ languageGap: { document: "de", ontology: ["en"] } }));
    expect(host.querySelector('[aria-label="Language of the ontology"]')!.textContent).toContain("The document is in German, the ontology only in English.");
  });
  it("says each point once, and shows the doubts about the first candidate only with that candidate", async () => {
    act(() => root.unmount()); host.remove();
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    await render(mapped({ rows: [row({ warnings: ["definition_duplicate_term", "meaning_not_confirmed", "term_defined_more_than_once"], definition: { ...row().definition, uncertainty: ["duplicate_term"] } })] }));
    const notes = () => [...host.querySelectorAll(".map-notes li")].map(li => li.textContent);
    expect(notes()).toEqual(["The document defines this term more than once.", "The names are the same, but nothing else shows that both mean the same: check the meaning."]);
    await click(button("View alternatives"));
    await click(button("Use this"));
    expect(notes()).toEqual(["The document defines this term more than once."]);
    expect(errors).not.toHaveBeenCalled(); // no two list items with the same key
    errors.mockRestore();
  });
  it("keeps the ontology settings in one menu: source, skip warning and removal", async () => {
    expect(host.querySelector('input[value="skip"]')).toBeNull();
    await click(host.querySelector<HTMLButtonElement>('button[title="Ontology settings"]')!);
    expect(host.querySelector('[role="dialog"]')!.textContent).toContain("42 terms".replace("42", "2"));
    await click(host.querySelector<HTMLInputElement>('input[value="skip"]')!);
    expect(host.textContent).toContain("rule extraction uses its accepted mappings");
    expect(button("Skip and continue")).toBeDefined();
    vi.mocked(removeOntologyMapping).mockResolvedValue(undefined);
    await click(button("Remove ontology and decisions"));
    expect(removeOntologyMapping).not.toHaveBeenCalled(); // every decision would be lost: asked first
    await click(button("Keep it"));
    expect(button("Remove for good")).toBeUndefined();
    await click(button("Remove ontology and decisions"));
    await click(button("Remove for good"));
    expect(removeOntologyMapping).toHaveBeenCalledWith("j1");
    await vi.waitFor(() => expect(host.querySelector(".om-review")).toBeNull());
  });
  it("closes a menu with Escape and returns focus to its button", async () => {
    const more = host.querySelector<HTMLButtonElement>('button[title="More actions"]')!;
    await click(more);
    expect(host.querySelector('[role="menu"]')).not.toBeNull();
    await act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
    expect(host.querySelector('[role="menu"]')).toBeNull();
    expect(document.activeElement).toBe(more);
  });
  it("exports from one menu", async () => {
    vi.mocked(downloadOntologyMapping).mockResolvedValue(undefined);
    await click(host.querySelector<HTMLButtonElement>('button[title="Export the mapping"]')!);
    await click(button("Download SSSOM TSV"));
    expect(downloadOntologyMapping).toHaveBeenCalledWith("j1", "test.pdf", "sssom");
  });
  it("speaks plainly and keeps the technical details behind “Advanced details”", async () => {
    const main = host.querySelector(".map-detail")!.cloneNode(true) as HTMLElement;
    main.querySelector(".map-advanced")!.remove();
    main.querySelectorAll("option").forEach(o => o.remove());
    expect(main.textContent).not.toMatch(/skos:|https:\/\/example/);
    expect(main.textContent).toContain("Similar meaning");
    expect(main.textContent).not.toMatch(/\d\.\d\d|%/); // a similarity is never shown as a number or a percentage outside the details
    const details = host.querySelector<HTMLElement>(".map-advanced")!;
    expect(details.hidden).toBe(true);
    await click(button("Advanced details"));
    expect(details.hidden).toBe(false);
    expect(details.textContent).toContain("skos:closeMatch");
    expect(details.textContent).toContain("https://example.test/#Building");
    expect(details.textContent).toContain("a similarity, not a probability");
    expect(details.textContent).toContain("token dice 0.85");
  });
  it("explains an inferred scope in plain language and keeps the raw flag in the details", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ warnings: [], definition: { ...row().definition, uncertainty: ["scope_default"], scope: { kind: "document", status: "inferred" } } })] }));
    expect(host.querySelector(".map-notes")!.textContent).toContain("The scope of this definition was inferred automatically.");
    expect(host.querySelector(".map-notes")!.textContent).not.toContain("scope_default");
    expect(host.querySelector(".map-advanced")!.textContent).toContain("scope_default");
  });
  it("tells that no matching term was found and offers search or “no match”", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ lane: "unmatched", suggestionStatus: "no_match", candidates: [], warnings: [] })] }));
    expect(host.querySelector(".map-match")!.textContent).toContain("No matching term found");
    expect(host.querySelector(".map-advanced")).toBeNull();
    await click(button("Search the ontology"));
    expect(host.querySelector(".mapping-search input")).not.toBeNull();
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped());
    await click(button("No matching term exists"));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: null, action: "unmappable" }));
  });
  it("shortens a long definition until asked for all of it", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [row({ definition: { ...row().definition, text: "Lang. ".repeat(100) } })] }));
    expect(host.querySelector(".om-definition")!.classList.contains("clamped")).toBe(true);
    await click(button("Show the full definition"));
    expect(host.querySelector(".om-definition")!.classList.contains("clamped")).toBe(false);
  });
});

describe("automatic matches, tabs and the review flow", () => {
  const auto = row({ lane: "auto", status: "accepted", warnings: [], decisions: [decisionOf({ reviewer: "automatic matching", score: 1, approval: "automatic", decidedAt: "2026-12-13T10:00:00Z" })] });
  const open = row({ definition: { ...row().definition, id: "def-3", term: "Fluchtweg" } });
  const unmatched = row({ lane: "unmatched", suggestionStatus: "no_match", candidates: [], warnings: [], terms: {}, definition: { ...row().definition, id: "def-2", term: "Sonderbau" } });
  const view = () => mapped({ counts: counts({ accepted: 1, applicable: 1, auto: 1, review: 1, unmatched: 1, pending: 2 }), rows: [auto, open, unmatched] });
  beforeEach(() => render(view()));
  it("opens on what waits for a person, with metrics from the real state", () => {
    expect(listTerms()).toEqual(["Fluchtweg", "Sonderbau"]);
    expect(host.querySelector(".om-metrics")!.textContent).toBe("3Definitions1Auto-matched2Awaiting review0Reviewed");
    expect(["Awaiting review", "Auto-matched", "Completed", "All definitions"].map(l => tab(l).textContent)).toEqual(["Awaiting review2", "Auto-matched1", "Completed0", "All definitions3"]);
    expect(tab("Awaiting review").getAttribute("aria-selected")).toBe("true");
    expect(shownTerm()).toBe("Fluchtweg");
    expect(host.querySelector(".om-counter")!.textContent).toBe("Definition 01 / 02");
  });
  it("narrows a tab to one status with the filter menu", async () => {
    await menuItem("Filter by status", "No match found");
    expect(listTerms()).toEqual(["Sonderbau"]);
    await click(host.querySelector<HTMLButtonElement>(".om-filter-chip")!);
    expect(listTerms()).toEqual(["Fluchtweg", "Sonderbau"]);
  });
  it("keeps the chosen definition and its note while switching tabs and definitions", async () => {
    await click(rowButton("Sonderbau"));
    await click(tab("Auto-matched"));
    expect(listTerms()).toEqual(["Gebäude"]);
    expect(shownTerm()).toBe("Sonderbau"); // still the one being reviewed
    await click(tab("All definitions"));
    await click(rowButton("Fluchtweg"));
    await addNote("check the annex");
    await click(rowButton("Gebäude")); await click(rowButton("Fluchtweg"));
    expect(host.querySelector("textarea")!.value).toBe("check the annex");
  });
  it("searches definitions and ontology terms", async () => {
    await click(tab("All definitions"));
    await click(host.querySelector<HTMLButtonElement>('button[aria-label="Search definitions and ontology terms"]')!);
    await setValue(host.querySelector<HTMLInputElement>(".om-search input")!, "school");
    expect(listTerms()).toEqual(["Fluchtweg", "Gebäude"]); // by the ontology term "School building" among their suggestions
    await setValue(host.querySelector<HTMLInputElement>(".om-search input")!, "sonder");
    expect(listTerms()).toEqual(["Sonderbau"]);
    await setValue(host.querySelector<HTMLInputElement>(".om-search input")!, "zzz");
    expect(host.querySelector(".om-list-empty")!.textContent).toContain("No definition or ontology term matches");
    await click(button("Show all definitions"));
    expect(listTerms()).toHaveLength(3);
  });
  it("moves through the list with the arrow keys", async () => {
    const list = host.querySelector<HTMLElement>(".om-list")!;
    await act(async () => { list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })); });
    expect(host.querySelector(".om-row.on .om-row-term")!.textContent).toBe("Sonderbau");
    await act(async () => { list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true })); });
    expect(host.querySelector(".om-row.on .om-row-term")!.textContent).toBe("Fluchtweg");
  });
  it("shows the next open definition after “Approve & next”, and stays on Reject", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(view());
    await click(button("Approve & next"));
    expect(shownTerm()).toBe("Sonderbau");
    expect(host.querySelector(".om-toast")!.textContent).toContain("Here is the next definition");
    await click(rowButton("Fluchtweg"));
    await click(button("Reject"));
    expect(shownTerm()).toBe("Fluchtweg");
  });
  it("tells when nothing waits any more", async () => {
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [auto] }));
    expect(tab("All definitions").getAttribute("aria-selected")).toBe("true");
    await click(tab("Awaiting review"));
    expect(host.querySelector(".om-list-empty")!.textContent).toContain("Nothing is waiting for you.");
  });
  it("lets a person upgrade an automatic close match to an equivalent meaning with the approval", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(view());
    await click(tab("Auto-matched"));
    expect(host.querySelector<HTMLSelectElement>(".om-relation select")!.disabled).toBe(false);
    expect(host.querySelector(".om-status")!.textContent).toContain("Matched automatically as Similar meaning.Not yet confirmed by a person");
    await selectRelation("skos:exactMatch");
    await click(button("Approve & next"));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ action: "accept", predicate: "skos:exactMatch" }));
  });
  it("approves or undoes an automatic match with one click and without a name or note", async () => {
    vi.mocked(decideOntologyMapping).mockResolvedValue(view());
    await click(tab("Auto-matched"));
    await click(button("Approve & next"));
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ objectId: "Building", action: "accept", predicate: "skos:closeMatch", comment: "", reviewer: expect.any(String) }));
    await menuItem("More actions", "Undo the automatic match");
    expect(decideOntologyMapping).toHaveBeenLastCalledWith("j1", expect.objectContaining({ action: "reset", objectId: "Building" }));
  });
  it("approves only the explicitly selected automatic matches, one decision each", async () => {
    const second = row({ lane: "auto", status: "accepted", warnings: [], definition: { ...row().definition, id: "def-4", term: "Dach" }, decisions: [decisionOf({ definitionId: "def-4", approval: "automatic", reviewer: "automatic matching" })] });
    const third = row({ lane: "auto", status: "accepted", warnings: [], definition: { ...row().definition, id: "def-5", term: "Keller" }, decisions: [decisionOf({ definitionId: "def-5", approval: "automatic", reviewer: "automatic matching" })] });
    act(() => root.unmount()); host.remove();
    await render(mapped({ rows: [auto, second, third] }));
    expect(host.querySelector(".om-bulk")).toBeNull(); // only in the auto-matched tab
    await click(tab("Auto-matched"));
    expect(button("Approve", host.querySelector(".om-bulk")!).disabled).toBe(true);
    const approved = (r: typeof auto) => ({ ...r, lane: "approved" as const, decisions: r.decisions.map(d => ({ ...d, approval: "human" as const })) });
    vi.mocked(decideOntologyMapping).mockResolvedValue(mapped({ rows: [approved(auto), approved(second), approved(third)] }));
    await click(host.querySelector<HTMLInputElement>('input[aria-label="Select Gebäude"]')!);
    await click(host.querySelector<HTMLInputElement>('input[aria-label="Select Keller"]')!);
    await click(button("Approve 2 selected"));
    await vi.waitFor(() => expect(decideOntologyMapping).toHaveBeenCalledTimes(2));
    expect(vi.mocked(decideOntologyMapping).mock.calls.map(c => [c[1].definitionId, c[1].action, c[1].expectedRevision])).toEqual([["def-1", "accept", "r1"], ["def-5", "accept", "r1"]]);
    await vi.waitFor(() => expect(host.querySelector(".om-toast")!.textContent).toContain("Approved 2 automatic matches")); // shown although the list is empty now
    expect(host.querySelector(".om-list-empty")).not.toBeNull();
  });
});
