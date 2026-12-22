// @vitest-environment jsdom
// The Definitions tab of Document Review against a faked backend: what it shows, searching and filtering, uncertainty,
// the PDF source, the download, extraction states, and that nothing outdated or from another document is ever shown.
// Every document and term is fictional.
import { act, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ResultView } from "./DemoApp";
import { ambiguityBadges, edgeTone, filterDefinitions, markedStatement, matchesQuery, needsAttention, NO_FILTERS, searchKey, statsOf, type DefinitionsDocument, type DefinitionsStatus, type ValidationReason } from "./definitions";
import { BY, DEFINITIONS, definition, definitionsDocument, definitionsResult, definitionsStatus, DIAGNOSTIC, ELEMENTS, SHA } from "./definitionsTestData";

type PdfProps = { page: number; groups?: Array<{ tone?: string; boxes: Array<{ page_no: number }> }>; highlights: unknown[]; onPageChange: (p: number) => void };
const pdf = vi.hoisted(() => ({ last: null as null | PdfProps }));
vi.mock("../components/PdfViewer", () => ({ PdfViewer: (props: PdfProps) => { pdf.last = props; return <div className="pdf-stub" />; } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const json = (body: unknown, code = 200, headers: Record<string, string> = {}) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json", ...headers } });

// ── the faked backend: one stored document per job ────────────────────────────────────────────────────────────────────
interface Stored { doc: DefinitionsDocument; status: DefinitionsStatus }
let jobs: Record<string, Stored>;
let calls: string[];
/** Answers a request instead of the stored documents; `undefined` falls through. */
let intercept: (url: string, method: string) => Response | Promise<Response> | undefined;

const stored = (over: Partial<Stored> = {}): Stored => ({ doc: definitionsDocument(), status: definitionsStatus(), ...over });

function install(initial: Record<string, Stored> = { j1: stored() }) {
  jobs = initial;
  calls = [];
  intercept = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push(`${method} ${url}`);
    const answered = intercept(url, method);
    if (answered) return answered;
    const [, id, rest] = /^\/api\/jobs\/([^/]+)\/(.*)$/.exec(url) ?? [];
    const job = jobs[id];
    if (!job) return json({ detail: "Unknown job." }, 404);
    if (rest === "definitions/status") return json(job.status);
    if (rest === "definitions") {
      if (job.status.state !== "current") job.status = definitionsStatus("current", { legalJsonSha256: job.doc.legalJsonSha256, legalJsonSource: job.doc.legalJsonSource, count: job.doc.definitions.length });
      return json(job.doc);
    }
    if (rest.startsWith("definitions/regenerate") && method === "POST") {
      job.status = definitionsStatus("current", { legalJsonSha256: job.doc.legalJsonSha256, generatedAt: `2061-01-02T10:00:0${calls.length % 10}+00:00` });
      return json(job.status);
    }
    if (rest === "files/definitions.json?download=true") return json(job.doc, 200, { "Content-Disposition": 'attachment; filename="Nebelharfengesetz.definitions.json"' });
    if (rest === "legal-structure-review") return json({ sourceSha256: SHA, revision: 0, textRevision: 0, entries: {}, counts: { pending: 0, accepted: 0, rejected: 0 }, total: 0, workingFile: "reviewed_legal.json" });
    return json({ detail: "unexpected" }, 500);
  }));
}
const definitionCalls = () => calls.filter((c) => c.includes("/definitions"));

// ── the page ─────────────────────────────────────────────────────────────────────────────────────────────────────────
let host: HTMLElement;
let root: Root;
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); };
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const qa = <T extends Element = HTMLElement>(sel: string) => [...host.querySelectorAll<T>(sel)];
const text = () => host.textContent ?? "";
const click = async (target: Element | null | undefined) => { if (!target) throw new Error("nothing to click"); await act(async () => { (target as HTMLElement).click(); }); await flush(); };
const button = (name: string, within: Element = host) => [...within.querySelectorAll("button")].find((b) => b.textContent?.trim() === name || b.getAttribute("aria-label") === name);
const tab = (name: string) => qa('[role="tab"]').find((t) => t.textContent === name)!;
const cards = () => qa(".defs-list > li");
const terms = () => cards().map((c) => c.querySelector(".def-term")!.textContent);
const card = (n: number) => cards()[n];
const expand = (n: number) => click(card(n).querySelector(".def-toggle"));
const stats = () => qa(".defs-stat").map((s) => [s.querySelector(".rex-stat-label")!.textContent, s.querySelector(".rex-stat-value")!.textContent]);
const type = async (value: string) => {
  const input = q<HTMLInputElement>('input[aria-label="Search definitions"]')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const choose = async (label: string, value: string) => {
  const select = q<HTMLSelectElement>(`select[aria-label="${label}"]`)!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")!.set!.call(select, value);
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
};

const view = (result = definitionsResult(), extra: Partial<Parameters<typeof ResultView>[0]> = {}) => <ResultView result={result} pdfUrl="blob:pdf" onReset={() => {}} {...extra} />;
const render = async (node: ReactElement) => { await act(async () => { root.render(node); }); await flush(); };
const open = async (node: ReactElement = view()) => { await render(node); await click(tab("Definitions")); };

beforeEach(() => {
  install();
  pdf.last = null;
  window.localStorage.clear();
  window.scrollTo = () => {};
  Element.prototype.scrollIntoView = vi.fn();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

// ── what the view derives ────────────────────────────────────────────────────────────────────────────────────────────
describe("definitions: counts, search and filters", () => {
  it("counts explicit, embedded and the definitions worth a look", () => {
    expect(statsOf(DEFINITIONS)).toEqual({ total: 5, explicit: 2, embedded: 3, attention: 4 });
    expect(needsAttention(BY.SHORT)).toBe(false); // an abbreviation only describes the definition
    expect(needsAttention(definition({ term: "X", anchor: ELEMENTS.NR1, pages: [], text: "x", uncertainty: ["external_definition"] }))).toBe(true);
  });

  it("searches the term, the citation form, aliases and the text, ignoring case and soft hyphens", () => {
    expect(searchKey("Nebel­harfe  ")).toBe("nebelharfe");
    expect(matchesQuery(BY.OBLIQUE, "BAULICHE nebelanlagen")).toBe(true);
    expect(matchesQuery(BY.OBLIQUE, "nebelwerke")).toBe(true);
    expect(matchesQuery(BY.OBLIQUE, "din 99071")).toBe(true);
    expect(matchesQuery(BY.MISSING, "saiten")).toBe(false);
  });

  it("filters by place, form and uncertainty without reordering", () => {
    const by = (f: Partial<typeof NO_FILTERS>) => filterDefinitions(DEFINITIONS, { ...NO_FILTERS, ...f });
    expect(by({ type: "location:dedicated" })).toEqual([BY.FIRST, BY.MISSING]);
    expect(by({ type: "kind:parenthetical" })).toEqual([BY.SHORT]);
    expect(by({ flag: "attention" })).toEqual([BY.FIRST, BY.OBLIQUE, BY.MISSING, BY.SECOND]);
    expect(by({ flag: "none" })).toEqual([]);
    expect(by({ flag: "duplicate_term", query: "nebel" })).toEqual([BY.FIRST, BY.SECOND]);
  });
});

// ── the tab ──────────────────────────────────────────────────────────────────────────────────────────────────────────
describe("Definitions tab", () => {
  it("asks for nothing until it is opened, then shows the counts and the definitions in document order", async () => {
    await render(view());
    // only the stored file's status (for the count above the workspace): nothing is extracted or downloaded before the tab is opened
    expect(definitionCalls()).toEqual(["GET /api/jobs/j1/definitions/status"]);
    expect(qa('[role="tab"]').map((t) => t.textContent)).toEqual(["Legal structure", "Definitions", "Artifacts"]);

    await click(tab("Definitions"));
    expect(stats()).toEqual([["Definitions", "5"], ["Explicit", "2"], ["Embedded", "3"], ["With notes", "4"]]);
    expect(terms()).toEqual(["Nebelharfe", "baulichen Nebelanlagen", "Farbstufe", "Nebelharfe", "NHS"]);
    expect(card(0).textContent).toContain("§ 2 (1) 1.");
    expect(card(1).querySelector(".def-cform")!.textContent).toBe("bauliche Nebelanlagen");
    expect(card(2).textContent).toContain("§ 4"); // no printed citation: the element's reference
    expect(button("Show page 5 of Nebelharfe in the PDF", card(3))).toBeTruthy();
    expect(button("Show page 6 of Nebelharfe in the PDF", card(3))).toBeTruthy();
    expect(text()).toContain("Extracted automatically");
    expect(qa(".def-tag").map((t) => t.textContent).join(" ")).not.toMatch(/verified|approved|accepted/i);
    expect(definitionCalls()).toEqual(["GET /api/jobs/j1/definitions/status", "GET /api/jobs/j1/definitions/status", "GET /api/jobs/j1/definitions", "GET /api/jobs/j1/definitions/status"]);
  });

  it("searches and filters, says when nothing matches, and clears the filters again", async () => {
    await open();
    await type("saiten");
    expect(terms()).toEqual(["Nebelharfe", "NHS"]);
    expect(text()).toContain("2 of 5 definitions");
    await choose("Filter by definition type", "location:embedded");
    expect(terms()).toEqual(["NHS"]);
    await choose("Filter by uncertainty", "scope_default");
    expect(terms()).toEqual([]);
    expect(text()).toContain("No definitions match these filters.");
    await click(button("Clear filters"));
    expect(terms()).toHaveLength(5);

    await choose("Filter by definition type", "kind:term_entry");
    expect(terms()).toEqual(["Farbstufe"]);
    await choose("Filter by definition type", "all");
    await click(qa(".defs-stat")[3]); // "With notes"
    expect(terms()).toEqual(["Nebelharfe", "baulichen Nebelanlagen", "Farbstufe", "Nebelharfe"]);
    expect(qa(".defs-stat")[3].getAttribute("aria-pressed")).toBe("true");
    await click(qa(".defs-stat")[3]);
    expect(terms()).toHaveLength(5);
    await click(qa(".defs-stat")[1]); // "Explicit"
    expect(terms()).toEqual(["Nebelharfe", "Farbstufe"]);
    await click(qa(".defs-stat")[0]); // the total: everything
    expect(terms()).toHaveLength(5);
  });

  it("shows every part of a definition when it is expanded", async () => {
    await open();
    await expand(0);
    expect(card(0).querySelector(".def-toggle")!.getAttribute("aria-expanded")).toBe("true");
    expect(card(0).querySelector(".def-definiens")!.textContent).toBe("Nebelharfe means ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas");
    expect(card(0).querySelector(".def-statement")!.textContent).toBe(BY.FIRST.text); // the source statement, verbatim
    expect(card(0).querySelector(".def-statement mark")!.textContent).toBe(BY.FIRST.definiens!.text); // the expression marked inside it
    expect(card(0).textContent).toContain("Explicit: stated in a definitions section · List item");
    expect(card(0).querySelector(".def-facts")!.textContent).toContain("CategoryDefinitionStates what the term means.");
    expect(card(0).textContent).toContain("Whole document");
    expect(card(0).textContent).toContain("Stated in the text: Im Sinne dieses Gesetzes");
    expect(card(0).querySelector('[aria-label="Qualifications"]')!.textContent).toContain("Exception");
    expect(card(0).querySelector('[aria-label="Qualifications"] q')!.textContent).toBe("ausgenommen Instrumente aus Glas");

    await expand(1);
    const facts = card(1).querySelector(".def-facts")!.textContent!;
    for (const part of ["Original term", "baulichen Nebelanlagen", "Citation form", "bauliche Nebelanlagen", "Also called", "Nebelwerke Synonym", "§ 3 (1)"]) expect(facts).toContain(part);
    const references = card(1).querySelector('[aria-label="References"]')!;
    expect(references.textContent).toContain("External");
    expect(references.textContent).toContain("DIN 99071: another document, not included here");
    expect(references.textContent).toContain("target not linked");
    await click(card(1).querySelector(".def-toggle"));
    expect(card(1).querySelector(".def-body")).toBeNull();
  });

  it("makes assumed scope and missing text clearly visible and explains every indicator", async () => {
    await open();
    expect(card(2).querySelector(".def-preview.missing")!.textContent).toBe("No definition text found in the source."); // visible without expanding
    expect(card(1).querySelector(".def-tag.note")!.textContent).toBe("Assumed scope");
    expect(card(1).querySelector(".def-tag.warn")).toBeNull();
    expect(card(1).classList.contains("warn")).toBe(false); // an assumed scope alone is no warning
    expect([...card(2).querySelectorAll(".def-tag.warn")].map((t) => t.textContent)).toContain("Definition text missing");
    expect(card(2).classList.contains("warn")).toBe(true);
    expect(q(".defs-note")!.textContent).toContain("do not necessarily mean a definition is incorrect");
    expect(card(4).querySelector(".def-tag.info")!.textContent).toBe("Abbreviation");
    expect(card(0).querySelector(".def-tag.type")!.textContent).toBe("Explicit");
    expect(card(1).querySelector(".def-tag.blue")!.textContent).toBe("Embedded");
    expect(card(4).querySelector(".def-tag.category.purple")!.textContent).toBe("Designation");
    expect(card(1).querySelector(".def-tag.category.purple")).toBeNull();
    expect(card(4).classList.contains("warn")).toBe(false);
    await expand(1);
    expect(card(1).querySelector(".def-basis.note")!.textContent).toContain("Unresolved: no scope wording, and the term is not used outside the provision that defines it");
    expect(card(1).querySelector('[aria-label="Uncertainty indicators"]')!.textContent).toContain("It may apply more narrowly.");
    await expand(2);
    expect(card(2).querySelector("blockquote")).toBeNull(); // nothing is filled in
    expect(card(2).querySelector('.alert[role="note"]')!.textContent).toContain("ODOS does not fill it in");
    expect(card(2).querySelector('[aria-label="Uncertainty indicators"]')).toBeNull(); // said once, where the text would be
    await expand(3);
    expect(card(3).querySelector('[aria-label="Notes and examples"]')!.textContent).toContain("Hinweis: Auch leise Nebelharfen zählen.");
    expect(card(3).querySelector('[aria-label="Uncertainty indicators"]')!.textContent).toContain("continues over a page break");
  });

  it("lists definitions of the same term separately and leads from one to the other", async () => {
    await open();
    expect(terms().filter((t) => t === "Nebelharfe")).toHaveLength(2);
    expect(card(0).textContent).not.toContain("Nebelharfen sind Instrumente");
    await expand(0);
    const others = card(0).querySelector('[aria-label="Other definitions of this term"]')!;
    expect(others.textContent).toContain("Kept separately");
    await type("saiten"); // hides the other one
    expect(terms()).toEqual(["Nebelharfe", "NHS"]);
    await click(card(0).querySelector('[aria-label="Other definitions of this term"] button'));
    expect(terms()).toHaveLength(5); // the filters gave way
    expect(card(3).querySelector(".def-toggle")!.getAttribute("aria-expanded")).toBe("true");
    expect(card(3).classList.contains("selected")).toBe(true);
    expect(pdf.last!.page).toBe(5);
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("goes to the PDF source of a definition, its pages and a linked reference", async () => {
    await open();
    expect(pdf.last!.groups).toEqual([]); // nothing chosen yet, and no highlight left over from the structure tab
    await expand(1);
    expect(pdf.last!.page).toBe(3);
    expect(pdf.last!.groups).toEqual([expect.objectContaining({ tone: "definition", boxes: [expect.objectContaining({ page_no: 3 })] })]);
    await expand(3);
    expect(pdf.last!.page).toBe(5);
    await click(button("Show page 6 of Nebelharfe in the PDF", card(3)));
    expect(pdf.last!.page).toBe(6);
    expect(card(3).querySelector('button[aria-current="page"]')!.textContent).toBe("Page 6");
    await click(card(1).querySelector('[aria-label="References"] button')); // § 2, linked by the legal text
    expect(pdf.last!.page).toBe(2);
    expect(pdf.last!.groups![0].boxes[0].page_no).toBe(2);
    await click(button("Show in PDF", card(1)));
    expect(pdf.last!.page).toBe(3);
    await click(card(1).querySelector(".def-toggle")); // closing the shown definition removes its highlight
    expect(pdf.last!.groups).toEqual([]);

    await click(tab("Legal structure"));
    expect(pdf.last!.groups).toBeUndefined(); // the structure tab highlights as before
    await click(tab("Definitions"));
    expect(card(3).querySelector(".def-toggle")!.getAttribute("aria-expanded")).toBe("true"); // the reader's place is kept
  });

  it("keeps the definition apart from its context and groups the context in collapsible sections", async () => {
    await open();
    expect(card(0).querySelector(".def-tags")!.textContent).toContain("2 context items"); // visible without expanding
    expect(card(2).querySelector(".def-tags")!.textContent).not.toContain("context");
    await expand(0);
    expect(card(0).querySelector(".def-statement")!.textContent).toBe(BY.FIRST.text); // the definition alone, unchanged
    const context = card(0).querySelector('[aria-label="Context from the surrounding text"]')!;
    expect(context.textContent).toContain("not part of the definition");
    const sections = [...context.querySelectorAll<HTMLDetailsElement>("details")];
    expect(sections.map((d) => [d.querySelector("summary")!.textContent, d.open])).toEqual([["Exclusions and inclusions1", true], ["Related provisions1", false]]);
    const exclusion = sections[0].querySelector("li")!;
    expect(exclusion.querySelector(".def-rowkind")!.textContent).toBe("Excludes");
    expect(exclusion.querySelector(".def-cert.explicit")!.textContent).toBe("Stated");
    expect(exclusion.querySelector("q")!.textContent).toBe("Harfen aus Holz gelten nicht als Nebelharfen.");
    expect(exclusion.textContent).toContain("§ 5 (1)");
    expect(sections[1].querySelector(".def-rowkind")!.textContent).toBe("Cited in");
    await expand(2);
    expect(card(2).querySelector('[aria-label="Context from the surrounding text"]')).toBeNull(); // nothing to show, no empty sections
  });

  it("goes to the PDF passage of every context item and from a related definition to that definition", async () => {
    await open();
    await expand(0);
    const provisions = card(0).querySelector('[aria-label="Related provisions"]')!;
    await click(provisions.querySelector('button[aria-label^="Show “Für Nebelharfen'));
    expect(pdf.last!.page).toBe(8);
    expect(pdf.last!.groups![0].boxes[0].page_no).toBe(8);

    await expand(1);
    const related = card(1).querySelector('[aria-label="Related definitions"]')!;
    expect(related.querySelector(".def-rowkind")!.textContent).toBe("Uses");
    await click(related.querySelector("button")); // Nebelharfe · § 2 (1) 1.
    expect(card(0).classList.contains("selected")).toBe(true);
    expect(pdf.last!.page).toBe(2);
  });

  it("marks calculation and result-symbol candidates for review and names the symbol", async () => {
    await open();
    await expand(3);
    const symbols = card(3).querySelector<HTMLDetailsElement>('[aria-label="Context from the surrounding text"] details:last-of-type')!;
    expect(symbols.querySelector("summary")!.textContent).toBe("Symbols and calculation references2");
    expect(symbols.open).toBe(false); // collapsed: not part of the meaning
    expect([...symbols.querySelectorAll(".def-cert.candidate")].map((c) => c.textContent)).toEqual(["Check", "Check"]);
    expect(symbols.querySelector(".def-symbol")!.textContent).toBe("K");
    expect(symbols.textContent).toContain("The calculation itself belongs to the rules.");
    expect(card(3).querySelector('[aria-label="Related definitions"]')!.textContent).toContain("Narrower here");
  });

  it("explains an explicit, inferred and unresolved scope, and an inferred scope is not a warning", async () => {
    await open();
    await expand(0);
    expect(card(0).querySelector(".def-basis")!.textContent).toBe("Stated in the text: Im Sinne dieses Gesetzes · Show wording");
    await click(button("Show wording", card(0)));
    expect(pdf.last!.page).toBe(2);
    await expand(4);
    const inferred = card(4).querySelector(".def-basis")!;
    expect(inferred.classList.contains("note")).toBe(false);
    expect(inferred.textContent).toBe("Inferred: the term is used in 2 sentences outside the provision that defines it");
    const assumed = definition({ term: "Klangweite", anchor: ELEMENTS.ABS3, pages: [3], text: "x", uncertainty: ["scope_default"],
                                 scope: { basis: "default", status: "inferred", evidence: [{ type: "forward_reference", text: "im Folgenden" }] } });
    expect(needsAttention(assumed)).toBe(false);
    expect(needsAttention({ ...assumed, scope: { ...assumed.scope, status: "unresolved" } })).toBe(true);
  });

  it("shows the defining expression, not the whole statement, in a collapsed card", async () => {
    await open();
    expect(card(0).querySelector(".def-preview")!.textContent).toBe("means ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas");
    expect(card(4).querySelector(".def-preview")!.textContent).toBe("names Nebelharfenstelle");
    expect(card(4).querySelector(".def-tags")!.textContent).toContain("Designation");
    expect(card(2).querySelector(".def-preview.missing")).not.toBeNull(); // nothing separated: the statement or its absence
  });

  it("shows the branches of a statement and a citation of which only some parts were found (1.3)", async () => {
    const branched = {
      ...BY.FIRST,
      qualifications: [
        { kind: "supplementary" as const, text: "Als Nebelharfe gilt auch eine Harfe mit vier Saiten", elementId: BY.FIRST.provenance.anchorElementId, start: 0, end: 51 },
        { kind: "complementary" as const, text: "im Übrigen sind es Zithern", elementId: BY.FIRST.provenance.anchorElementId, start: 0, end: 26 },
      ],
      references: [{ kind: "internal" as const, text: "§ 2 Absatz 1 und 4", target: null, targetElementId: null, status: "unresolved" as const,
                     citationStatus: "partially_resolved" as const, elementId: BY.FIRST.provenance.anchorElementId, start: 0, end: 18 }],
    };
    jobs.j1.doc = definitionsDocument({ definitions: [branched] });
    await open();
    await expand(0);
    const rows = [...card(0).querySelectorAll('[aria-label="Qualifications"] li')].map((li) => li.textContent);
    expect(rows).toEqual(["Also coversAls Nebelharfe gilt auch eine Harfe mit vier Saiten", "Otherwiseim Übrigen sind es Zithern"]);
    expect(card(0).querySelector('[aria-label="References"]')!.textContent).toContain("some cited parts were not found");
  });

  it("marks an ambiguous statement with its reason, read-only and without blocking anything", async () => {
    jobs.j1.doc = definitionsDocument({ definitions: [BY.CLAUSED, BY.SHORT] });
    await open();
    const [category, tag] = card(0).querySelectorAll(".def-tag.purple");
    expect([category.textContent, tag.textContent]).toEqual(["Designation", "Clause-based designation"]);
    expect(tag.getAttribute("title")).toContain("names what the clause says");
    expect(card(0).querySelector(".def-tags")!.textContent).not.toContain("Ambiguous");
    expect(card(0).querySelector(".def-tag.warn")).toBeNull();
    expect(card(0).matches(".warn, .purple")).toBe(false); // naming a whole clause alone colours no edge
    await expand(0);
    expect(card(0).querySelector('[aria-label="Why this is ambiguous"] li.purple')!.textContent).toContain("Ambiguous: Names a whole clause.");
    expect(card(0).querySelector(".def-definiens")!.textContent).toContain("ist nachzuweisen");
    expect(card(0).querySelector(".def-statement mark")!.textContent).toBe(BY.CLAUSED.definiens!.text); // the named clause, inside its statement
    for (const word of ["Accept", "Reject", "Approve", "Edit"]) expect(q(".defs")!.textContent).not.toContain(word); // an inspection view only
    await click(qa(".defs-stat")[3]); // "With notes"
    expect(terms()).toEqual(["Klangnachweise"]);
  });

  it("colours by classification: purple for open ambiguity, yellow only for what extraction left incomplete", async () => {
    const reasoned = (...reasons: ValidationReason[]) => ({ ...BY.CLAUSED, validation: { status: "ambiguous" as const, reasons } });
    const tags = () => [...card(0).querySelectorAll(".def-tag.purple, .def-tag.warn")].map((t) => [t.textContent, t.classList.contains("warn")]);
    const cases: [ValidationReason[], unknown[], string | null][] = [
      [["tautological_designation"], [["Designation", false], ["Ambiguous", false]], "purple"],
      [["clause_designation", "amending_text"], [["Designation", false], ["Clause-based designation", false], ["Ambiguous", false]], "purple"],
      [["elliptical_antecedent"], [["Designation", false], ["Incomplete expression", true]], "warn"],
      [["clause_designation", "missing_definiens"], [["Designation", false], ["Clause-based designation", false], ["Incomplete expression", true]], "warn"],
    ];
    for (const [reasons, expected, edge] of cases) {
      const d = reasoned(...reasons);
      expect(ambiguityBadges(d).map((b) => b.label)).toEqual(expected.slice(1).map((t) => (t as unknown[])[0]));
      expect(edgeTone(d)).toBe(edge);
    }
    jobs.j1.doc = definitionsDocument({ definitions: [reasoned("clause_designation", "missing_definiens")] });
    await open();
    expect(tags()).toEqual(cases[3][1]);
    expect(card(0).classList.contains("warn")).toBe(true);
    await expand(0);
    expect([...card(0).querySelectorAll('[aria-label="Why this is ambiguous"] li')].map((li) => li.className)).toEqual(["purple", "warn"]);
  });

  it("shows an alias by its full form and its other names, without a defining expression", async () => {
    jobs.j1.doc = definitionsDocument({ definitions: [BY.ALIAS] });
    await open();
    expect(card(0).querySelector(".def-preview")!.textContent).toBe("also called Beauftragte");
    await expand(0);
    expect(card(0).querySelector(".def-definiens")).toBeNull();
    expect(card(0).querySelector(".def-facts")!.textContent).toContain("Also calledBeauftragte Short form");
    expect(card(0).querySelector(".def-statement, blockquote")!.textContent).toBe(BY.ALIAS.text);
  });

  it("lays out an enumerated defining expression as a list of its verbatim parts", async () => {
    const intro = "Klanganlagen, die eines der folgenden Merkmale haben:";
    const items = ["Saiten aus Nebelglas,", "mehr als zwölf Pfeifen,", "eine Höhe von mehr als 3 m."];
    const anchor = "doc/par-9/abs-1";
    const parts = [{ elementId: anchor, start: 0, end: intro.length, row: null, text: intro },
      ...items.map((text, i) => ({ elementId: `${anchor}/nr-${i + 1}`, start: 0, end: text.length, row: null, text }))];
    const listed = { ...definition({ term: "Großnebelanlagen", anchor, pages: [9], citation: "§ 9 (1)", text: `Großnebelanlagen sind ${intro}` }),
      definiens: { text: parts.map((x) => x.text).join(" "), parts, normalizedText: null } };
    const flat = { ...listed, id: "def-flat", term: { ...listed.term, original: "Kleinnebelanlagen" }, definiens: { ...listed.definiens, parts: parts.slice(0, 2) } };
    jobs.j1.doc = definitionsDocument({ definitions: [listed, flat] });
    await open();
    await expand(0);
    const quote = card(0).querySelector(".def-definiens")!;
    expect(quote.classList.contains("enumerated")).toBe(true);
    expect(quote.querySelector(".def-lead")!.textContent).toBe("Großnebelanlagen means");
    expect([...quote.querySelectorAll(".def-items li")].map((li) => li.textContent)).toEqual(items); // each part verbatim, the introduction in the running text
    expect(quote.textContent).toContain(intro);
    await expand(1);
    expect(card(1).querySelector(".def-definiens .def-items")).toBeNull(); // two parts read as one expression
    expect(card(1).querySelector(".def-definiens")!.textContent).toBe(`Kleinnebelanlagen means ${parts.map((x) => x.text).join(" ")}`);
  });

  it("previews a defining expression without PDF hyphenation and keeps it verbatim when expanded", async () => {
    const verbatim = "ein Instrument im Anwen\u00ad dungsbereich dieses Gesetzes";
    const text = `„Nebelgeige“ ${verbatim}.`;
    const base = definition({ term: "Nebelgeige", anchor: ELEMENTS.NR1, pages: [2], text, definiens: verbatim });
    const hyphenated = { ...base, definiens: { ...base.definiens!, normalizedText: "ein Instrument im Anwendungsbereich dieses Gesetzes" } };
    jobs.j1.doc = definitionsDocument({ definitions: [hyphenated] });
    await open();
    expect(card(0).querySelector(".def-preview")!.textContent).toBe("means ein Instrument im Anwendungsbereich dieses Gesetzes");
    await expand(0);
    expect(card(0).querySelector(".def-definiens")!.textContent).toBe(`Nebelgeige means ${verbatim}`); // the source, as written
    expect(card(0).querySelector(".def-reading")!.textContent).toBe("Read as: ein Instrument im Anwendungsbereich dieses Gesetzes");
    expect(matchesQuery(hyphenated, "Anwendungsbereich")).toBe(true); // found through the reading without hyphenation
    expect(matchesQuery(base, "Anwendungsbereich")).toBe(false);
  });

  it("puts a closing part of another element type after the list, not among its items", async () => {
    // three paragraphs of the fixture model as the items, a numbered item after them as the closing condition
    const { CTX1, CTX2, CLAUSE, NR1 } = ELEMENTS;
    const texts = ["Nebelhörner,", "Nebelglocken,", "Nebelpfeifen,", "sofern sie fest eingebaut sind"];
    const parts = [CTX1, CTX2, CLAUSE, NR1].map((elementId, i) => ({ elementId, start: 0, end: texts[i].length, row: null, text: texts[i] }));
    const closed = { ...definition({ term: "Nebelsignale", anchor: CTX1, pages: [4], text: texts[0] }), definiens: { text: texts.join(" "), parts, normalizedText: null } };
    jobs.j1.doc = definitionsDocument({ definitions: [closed] });
    await open();
    await expand(0);
    const quote = card(0).querySelector(".def-definiens")!;
    expect([...quote.querySelectorAll(".def-items li")].map((li) => li.textContent)).toEqual(texts.slice(0, 3));
    expect(quote.querySelector(".def-items-close")!.textContent).toBe("sofern sie fest eingebaut sind");
  });

  it("filters by category and by ambiguity", async () => {
    jobs.j1.doc = definitionsDocument({ definitions: [...DEFINITIONS, BY.CLAUSED, BY.ALIAS] });
    await open();
    const type = q<HTMLSelectElement>('select[aria-label="Filter by definition type"]')!;
    expect([...type.querySelectorAll('optgroup[label="Category"] option')].map((o) => o.textContent)).toEqual(["Definition (4)", "Designation (2)", "Alias (1)"]);
    await act(async () => { type.value = "category:designation"; type.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(terms()).toEqual(["NHS", "Klangnachweise"]);
    const flag = q<HTMLSelectElement>('select[aria-label="Filter by uncertainty"]')!;
    await act(async () => { type.value = "all"; type.dispatchEvent(new Event("change", { bubbles: true })); });
    await act(async () => { flag.value = "ambiguous"; flag.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(terms()).toEqual(["Farbstufe", "Klangnachweise"]);
  });

  it("lists candidates set aside by validation apart from the definitions, with their source", async () => {
    jobs.j1.doc = definitionsDocument({ diagnostics: [DIAGNOSTIC] });
    await open();
    expect(cards()).toHaveLength(5); // not a definition, not counted
    const aside = q<HTMLDetailsElement>(".defs-setaside")!;
    expect(aside.open).toBe(false);
    expect(aside.querySelector("summary")!.textContent).toBe("Not taken as definitions1");
    expect(aside.textContent).toContain("Kaltprobe");
    expect(aside.textContent).toContain("Follows “ohne”/“without”");
    await click(button("Show “Kaltprobe” in the PDF", aside));
    expect(pdf.last!.page).toBe(7);
  });

  it("marks the defining expression inside the statement only where it lies there", () => {
    expect(markedStatement(BY.SECOND)).toEqual([[{ text: "Nebelharfen sind ", mark: false }, { text: "Instrumente, die bei Nebel klingen", mark: true }, { text: ".", mark: false }]]);
    expect(markedStatement(BY.MISSING)).toEqual([]);
    const cell = { ...BY.SECOND, definiens: { text: "x", parts: [{ elementId: ELEMENTS.AGAIN, start: 0, end: 0, row: 1, column: 1, text: "x" }] } };
    expect(markedStatement(cell)).toEqual([[{ text: BY.SECOND.text, mark: false }]]); // a table cell is not a range of the text
  });

  it("shows the complete Definitions JSON in the JSON viewer", async () => {
    await open();
    await click(button("JSON", q(".defs-actions")!));
    expect(q(".defs-list")).toBeNull();
    const shown = qa(".jsonv-line").map((l) => l.textContent).join("");
    expect(JSON.parse(shown)).toEqual(definitionsDocument());
    await click(button("List", q(".defs-actions")!));
    expect(cards()).toHaveLength(5);
  });

  it("downloads the complete Definitions JSON under the backend's file name", async () => {
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { saved.push(this.download); });
    URL.createObjectURL = vi.fn(() => "blob:definitions");
    URL.revokeObjectURL = vi.fn();
    await open();
    await click(button("Download JSON"));
    expect(calls).toContain("GET /api/jobs/j1/files/definitions.json?download=true");
    expect(saved).toEqual(["Nebelharfengesetz.definitions.json"]);

    intercept = (url) => (url.includes("/files/definitions.json") ? json({ detail: "The definitions could not be extracted from this document's Legal JSON.", code: "extraction_failed" }, 500) : undefined);
    await click(button("Download JSON"));
    expect(saved).toHaveLength(1); // an error is never saved as if it were the file
    expect(q('.defs-download-error[role="alert"]')!.textContent).toContain("could not be extracted");
  });

  it("extracts again on request", async () => {
    await open();
    jobs.j1.doc = definitionsDocument({ definitions: [BY.SHORT] });
    await click(button("Extract again"));
    expect(calls).toContain("POST /api/jobs/j1/definitions/regenerate?force=true");
    expect(terms()).toEqual(["NHS"]);
    expect(text()).toContain("The definitions were extracted again.");
  });
});

// ── states ───────────────────────────────────────────────────────────────────────────────────────────────────────────
describe("Definitions tab: states", () => {
  const pending = () => { let release!: (r: Response) => void; return { promise: new Promise<Response>((resolve) => { release = resolve; }), release: (r: Response) => release(r) }; };

  it("says what it is waiting for: a first extraction for a document processed earlier, or an outdated one", async () => {
    for (const [state, waiting] of [["missing", "No definitions are stored for this document yet"], ["stale", "The legal text or the extraction rules changed"]] as const) {
      act(() => root.unmount());
      root = createRoot(host);
      install({ j1: stored({ status: definitionsStatus(state) }) });
      const answer = pending();
      intercept = (url) => (url.endsWith("/definitions") ? answer.promise : undefined);
      await open();
      expect(q('.defs-wait[role="status"]')!.textContent).toContain(waiting);
      expect(cards()).toHaveLength(0);
      jobs.j1.status = definitionsStatus();
      answer.release(json(jobs.j1.doc));
      await flush();
      expect(cards()).toHaveLength(5);
      expect(text().includes("had changed, so the definitions were extracted again")).toBe(state === "stale");
    }
  });

  it("shows an empty set as a result, with the definitions taken over from other documents", async () => {
    install({ j1: stored({ doc: definitionsDocument({ definitions: [], importedDefinitions: [{ elementId: ELEMENTS.NR1, text: "Es gelten die Begriffe nach DIN 99071", target: "DIN 99071" }] }) }) });
    await open();
    expect(stats().map((s) => s[1])).toEqual(["0", "0", "0", "0"]);
    expect(q(".defs-empty")!.textContent).toContain("No definitions were found in this document.");
    expect(q(".defs-empty")!.textContent).toContain("does not prove");
    const imports = q('[aria-label="Definitions taken over from other documents"]')!;
    expect(imports.textContent).toContain("DIN 99071");
    await click(button("Show in PDF", imports));
    expect(pdf.last!.page).toBe(2);
  });

  it("reports a recorded extraction failure and recovers when extracting again works", async () => {
    install({ j1: stored({ status: definitionsStatus("failed", { error: { code: "extraction_failed", message: "The definitions could not be extracted from this document's Legal JSON." } }) }) });
    await open();
    expect(q('[role="alert"]')!.textContent).toContain("Definitions could not be extracted");
    expect(q('[role="alert"]')!.textContent).toContain("The document and its other results are not affected");
    // the count above the workspace and the tab each read the status once; the failed extraction is not retried unasked
    expect(definitionCalls()).toEqual(["GET /api/jobs/j1/definitions/status", "GET /api/jobs/j1/definitions/status"]);

    intercept = (url) => (url.includes("/regenerate") ? json({ detail: "The definitions could not be extracted from this document's Legal JSON.", code: "extraction_failed" }, 500) : undefined);
    await click(button("Try extracting again"));
    expect(q('[role="alert"]')!.textContent).toContain("Definitions could not be extracted");
    expect(cards()).toHaveLength(0);

    intercept = () => undefined;
    await click(button("Try extracting again"));
    expect(cards()).toHaveLength(5);
  });

  it("explains an outdated structure review, a missing legal text and an unreachable backend, and checks again", async () => {
    intercept = (url) => (url.endsWith("/definitions/status") ? json({ detail: "The structure review belongs to an earlier legal text.", code: "structure_review_outdated" }, 409) : undefined);
    await open();
    expect(q('[role="alert"]')!.textContent).toContain("belongs to an earlier version of its text");
    intercept = (url) => (url.endsWith("/definitions/status") ? json({ detail: "The Legal JSON is missing.", code: "legal_json_missing" }, 404) : undefined);
    await click(button("Check again"));
    expect(q('[role="alert"]')!.textContent).toContain("Without the legal text");
    intercept = (url) => (url.includes("/definitions") ? Promise.reject(new TypeError("offline")) : undefined);
    await click(button("Check again"));
    expect(q('[role="alert"]')!.textContent).toContain("ODOS could not be reached");
    intercept = () => undefined;
    await click(button("Check again"));
    expect(cards()).toHaveLength(5);
  });

  it("checks again every time the tab is opened and loads anew only when the text changed", async () => {
    await open();
    await click(tab("Legal structure"));
    calls = [];
    await click(tab("Definitions"));
    expect(definitionCalls()).toEqual(["GET /api/jobs/j1/definitions/status"]); // still current: nothing loaded twice
    expect(cards()).toHaveLength(5);

    // meanwhile the legal text was corrected: the old list is not shown while the new one is on its way
    await click(tab("Legal structure"));
    const changed = "b".repeat(64);
    jobs.j1 = { doc: definitionsDocument({ legalJsonSha256: changed, legalJsonSource: "reviewed", definitions: [BY.OBLIQUE] }), status: definitionsStatus("stale", { legalJsonSha256: changed, legalJsonSource: "reviewed" }) };
    const answer = pending();
    intercept = (url) => (url.endsWith("/definitions") ? answer.promise : undefined);
    await click(tab("Definitions"));
    expect(cards()).toHaveLength(0);
    expect(q(".defs-wait")!.textContent).toContain("changed");
    jobs.j1.status = definitionsStatus("current", { legalJsonSha256: changed, legalJsonSource: "reviewed" });
    answer.release(json(jobs.j1.doc));
    await flush();
    expect(terms()).toEqual(["baulichen Nebelanlagen"]);
    expect(text()).toContain("Text corrections from the structure review are applied");
  });

  it("checks again after the structure review and drops the highlight of a replaced definition", async () => {
    await open();
    await expand(0);
    await click(button("Review legal structure"));
    expect(text()).toContain("Review legal structure");
    const changed = "c".repeat(64);
    jobs.j1 = { doc: definitionsDocument({ legalJsonSha256: changed, legalJsonSource: "reviewed", definitions: [BY.SHORT] }), status: definitionsStatus("stale", { legalJsonSha256: changed, legalJsonSource: "reviewed" }) };
    calls = [];
    await click(button("Back to Document"));
    expect(definitionCalls()[0]).toBe("GET /api/jobs/j1/definitions/status");
    expect(terms()).toEqual(["NHS"]);
    expect(pdf.last!.groups).toEqual([]);
  });

  it("never shows a result that arrives after another document was opened", async () => {
    const other = definitionsDocument({ definitions: [definition({ term: "Wolkenschleuse", anchor: ELEMENTS.NR1, pages: [2], text: "Wolkenschleuse ist ein erfundenes Tor." })] });
    install({ j1: stored(), j2: stored({ doc: other }) });
    const late = pending();
    intercept = (url) => (url === "/api/jobs/j1/definitions" ? late.promise : undefined);
    await open();
    expect(cards()).toHaveLength(0);
    await render(view(definitionsResult("j2", "Wolkengesetz.pdf")));
    expect(terms()).toEqual(["Wolkenschleuse"]);
    late.release(json(definitionsDocument()));
    await flush();
    expect(terms()).toEqual(["Wolkenschleuse"]);
    expect(text()).not.toContain("baulichen Nebelanlagen");
  });

  it("does not carry one document's list, search or highlight into the next", async () => {
    const other = definitionsDocument({ definitions: [BY.SHORT] });
    install({ j1: stored(), j2: stored({ doc: other }) });
    await open();
    await type("nebel");
    await expand(0);
    const hold = pending();
    intercept = (url) => (url === "/api/jobs/j2/definitions/status" ? hold.promise : undefined);
    await render(view(definitionsResult("j2", "Wolkengesetz.pdf")));
    expect(cards()).toHaveLength(0); // not even for a moment
    expect(pdf.last!.groups).toEqual([]);
    intercept = () => undefined;
    hold.release(json(definitionsStatus()));
    await flush();
    expect(terms()).toEqual(["NHS"]);
    expect(q<HTMLInputElement>('input[aria-label="Search definitions"]')!.value).toBe("");
    expect(q(".def-body")).toBeNull();
  });

  it("drops an answer that arrives after the tab was left", async () => {
    const late = pending();
    intercept = (url) => (url.endsWith("/definitions/status") ? late.promise : undefined);
    await open();
    await click(tab("Legal structure"));
    intercept = () => undefined;
    late.release(json(definitionsStatus("failed")));
    await flush();
    await click(tab("Definitions"));
    expect(q('[role="alert"]')).toBeNull();
    expect(cards()).toHaveLength(5);
  });
});

// ── the rest of the page ─────────────────────────────────────────────────────────────────────────────────────────────
describe("Definitions tab and the rest of Document Review", () => {
  it("does not stand in the way of the workflow, even when definitions fail", async () => {
    const onward = vi.fn();
    intercept = (url) => (url.includes("/definitions") ? json({ detail: "boom", code: "extraction_failed" }, 500) : undefined);
    await open(view(definitionsResult(), { onStep: onward }));
    expect(q('[role="alert"]')).not.toBeNull();
    expect(qa(".pdf-stub")).toHaveLength(1); // the original PDF stays beside it
    await click(button("Continue to Ontology Mapping"));
    expect(onward).toHaveBeenCalledTimes(1);
    expect(onward).toHaveBeenCalledWith("definitions");
    await click(tab("Legal structure"));
    expect(q(".structure")).not.toBeNull();
    await click(tab("Artifacts"));
    expect(text()).toContain("Custom Legal JSON");
  });

  it("explains a result no backend job stands behind and asks for nothing", async () => {
    const preview = { ...definitionsResult(), live: undefined };
    await open(view(preview));
    expect(text()).toContain("Definitions are available for documents processed by the ODOS backend.");
    expect(calls).toEqual([]);
  });
});
