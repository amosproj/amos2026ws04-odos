// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MappingRow, MappingView } from "../ontologyMapping";
import type { OntologyTerms } from "./graphModel";
import fixture from "./graphTestData.json";

vi.mock("../live", async (original) => ({
  ...await original<typeof import("../live")>(),
  getOntologyMapping: vi.fn(), getOntologyMappingLlmContext: vi.fn(), getOntologyTerms: vi.fn(), decideOntologyMapping: vi.fn(),
}));

import { DefinitionExtraction, newDefinitionSession } from "../DefinitionExtraction";
import { getOntologyMapping, getOntologyMappingLlmContext, getOntologyTerms } from "../live";
import { OntologyGraphExplorer } from "./OntologyGraphExplorer";
import type { DemoResult } from "../fixtures";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const view = fixture.view as unknown as MappingView;
const ontology = fixture.ontology as unknown as OntologyTerms;
const rowOf = (term: string) => view.rows!.find(r => r.definition.term === term)!;
const result = { title: "Robot law", filename: "robot.pdf", json: "{}", live: { jobId: "j1", persistent: true } } as unknown as DemoResult;

let root: Root;
let host: HTMLDivElement;
const flush = () => act(async () => { await new Promise(r => setTimeout(r, 0)); });
const click = async (el: Element | null | undefined) => { expect(el).toBeTruthy(); await act(async () => { (el as HTMLElement).dispatchEvent(new MouseEvent("click", { bubbles: true })); }); };
const dbl = async (el: Element) => { await act(async () => { el.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })); }); };
const key = async (el: Element, k: string) => { await act(async () => { el.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); }); };
const type = async (input: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => { Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); });
};
const button = (text: string, within: ParentNode = host) => [...within.querySelectorAll("button")].find(b => b.textContent?.trim() === text) ?? [...within.querySelectorAll("button")].find(b => b.textContent?.includes(text));
const node = (name: string) => [...host.querySelectorAll<SVGGElement>(".og-node")].find(n => n.getAttribute("aria-label")?.startsWith(name));
const nodes = (kind: "def" | "term") => [...host.querySelectorAll(`.og-node.is-${kind}`)].map(n => n.querySelector("title")!.textContent);
const inspector = () => host.querySelector(".og-inspector")!;

function Harness() {
  const [session, setSession] = useState(newDefinitionSession);
  return <DefinitionExtraction result={result} session={session} onChange={setSession} header={<header />} onBack={() => {}} onContinue={() => {}} />;
}
async function renderPage(v: MappingView = view, terms: OntologyTerms | null = ontology) {
  vi.mocked(getOntologyMapping).mockResolvedValue(v);
  vi.mocked(getOntologyMappingLlmContext).mockResolvedValue({ ontology: v.ontology, entries: [] });
  vi.mocked(getOntologyTerms).mockResolvedValue(terms);
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => { root.render(<Harness />); });
  await vi.waitFor(() => expect(host.textContent).not.toContain("Loading the mapping"));
}
async function renderExplorer(v: MappingView = view, terms: OntologyTerms | null = ontology, extra: Partial<Parameters<typeof OntologyGraphExplorer>[0]> = {}) {
  vi.mocked(getOntologyTerms).mockResolvedValue(terms);
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  const open = vi.fn();
  await act(async () => { root.render(<OntologyGraphExplorer view={v} job="j1" onOpenInReview={open} {...extra} />); });
  await flush();
  return open;
}
const graphMode = () => [...host.querySelectorAll<HTMLButtonElement>(".om-viewswitch button")];

beforeEach(() => { vi.clearAllMocks(); });
afterEach(() => { act(() => root.unmount()); host.remove(); document.body.replaceChildren(); });

describe("the Graph view beside the review", () => {
  it("keeps the review as the default and switches to the graph and back", async () => {
    await renderPage();
    const [review, graph] = graphMode();
    expect(review.getAttribute("aria-checked")).toBe("true");
    expect(host.querySelector(".om-review")).toBeTruthy();
    expect(host.querySelector(".og-explorer")).toBeNull();
    expect(getOntologyTerms).not.toHaveBeenCalled(); // nothing is loaded for the graph until it is opened
    await click(graph);
    expect(host.querySelector(".og-explorer")).toBeTruthy();
    expect(host.querySelector<HTMLElement>(".om-review")!.closest("[hidden]")).toBeTruthy();
    expect(getOntologyTerms).toHaveBeenCalledWith("j1", expect.anything());
    await click(graphMode()[0]);
    expect(host.querySelector(".og-explorer")).toBeNull();
    expect(host.querySelector(".om-review")!.closest("[hidden]")).toBeNull();
  });

  it("keeps the review's tab and note while the graph is open", async () => {
    await renderPage();
    await click(button("All definitions"));
    await click(host.querySelector(".om-detail [aria-label=\"More actions\"]"));
    await click(button("Add a note"));
    await type(host.querySelector("textarea")!, "check the scope");
    await click(graphMode()[1]);
    await click(graphMode()[0]);
    expect(host.querySelector('[role="tab"][aria-selected="true"]')!.textContent).toContain("All definitions");
    expect((host.querySelector("textarea") as HTMLTextAreaElement).value).toBe("check the scope");
  });

  it("opens on the definition being reviewed and returns to the review with the one chosen in the graph", async () => {
    await renderPage();
    const reviewing = host.querySelector(".om-detail h3")!.textContent!;
    await click(graphMode()[1]);
    expect(inspector().querySelector("h3")!.textContent).toBe(reviewing);
    // an auto-matched definition lives in another review tab: it is opened
    await click(node("Legal definition teach pendant"));
    await click(button("Open in review", inspector()));
    expect(graphMode()[0].getAttribute("aria-checked")).toBe("true");
    expect(host.querySelector(".om-detail h3")!.textContent).toBe("teach pendant");
    expect(host.querySelector('[role="tab"][aria-selected="true"]')!.textContent).toContain("Auto-matched");
  });
});

describe("the mapping graph", () => {
  it("shows definitions by review lane and the terms they map to, with the backend's states", async () => {
    await renderExplorer();
    expect(host.querySelector(".og-caption")!.textContent).toMatch(/18 legal definitions and the \d+ ontology terms they map to/);
    expect(nodes("def")).toHaveLength(18);
    expect([...host.querySelectorAll(".og-heading")].map(h => h.textContent)).toEqual(expect.arrayContaining(["Needs review · 8", "No match found · 3", "Auto-matched · 5", "Approved · 1", "No fitting term · 1"]));
    expect(node("Legal definition robot cell")!.getAttribute("aria-label")).toContain("Auto-matched, 1 mapping shown");
    expect(host.querySelectorAll(".og-edge.is-map.state-auto")).toHaveLength(5);
    expect(host.querySelectorAll(".og-edge.is-map.state-approved")).toHaveLength(1);
    expect(host.querySelectorAll(".og-edge.is-map.state-candidate")).toHaveLength(8); // the best open suggestion of each definition to review
    expect(host.querySelectorAll(".og-edge.is-map.state-rejected")).toHaveLength(0);
  });

  it("marks a term that several definitions meet at", async () => {
    await renderExplorer();
    const safeguard = node("Ontology term Safeguarding device")!;
    expect(safeguard.getAttribute("aria-label")).toContain("2 definitions connect here");
    expect(safeguard.querySelector(".og-shared")!.textContent).toBe("2");
    await click(safeguard);
    expect(inspector().textContent).toContain("guard");
    expect(inspector().textContent).toContain("protective device");
  });

  it("selects a definition, dims the rest and labels its relations", async () => {
    await renderExplorer();
    await click(node("Legal definition controller"));
    expect(node("Legal definition controller")!.classList).toContain("on");
    expect(node("Legal definition guard")!.classList).toContain("dim");
    expect(host.querySelector(".og-edge-label")!.textContent).toBe("Ontology term is narrower (suggested)");
    const i = inspector();
    expect(i.textContent).toContain("Legal definition · Needs review");
    expect(i.textContent).toContain(rowOf("controller").definition.text!.slice(0, 30));
    expect(i.textContent).toMatch(/Robot controller.*Ontology term is narrower · suggested · Possible match/);
    // a click on the empty canvas clears the selection
    const canvas = host.querySelector(".og-canvas")!;
    await act(async () => {
      canvas.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, clientX: 5, clientY: 5 }));
      canvas.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0, clientX: 5, clientY: 5 }));
    });
    expect(inspector().textContent).toContain("Select a definition or an ontology term");
  });

  it("shows a mapping with its relation, similarity in words, rank and evidence, and never a percentage", async () => {
    await renderExplorer();
    await click(node("Legal definition controller"));
    await click(inspector().querySelector(".og-links button"));
    const i = inspector();
    expect(i.querySelector("h3")!.textContent).toBe("Ontology term is narrower");
    expect(i.textContent).toContain("The matcher suggests this relation");
    expect(i.textContent).toContain("Possible match · similarity 0.74"); // 0.745 from the backend, two decimals
    expect(i.textContent).toContain("1 of the matcher's candidates");
    expect(i.textContent).toContain("skos:narrowMatch");
    expect(i.textContent).not.toMatch(/\d+ ?%/);
    expect(i.querySelector("details.og-evidence")).toBeTruthy();
  });

  it("shows who decided an approved mapping", async () => {
    await renderExplorer();
    await click(node("Legal definition partly completed machinery"));
    await click(inspector().querySelector(".og-links button"));
    expect(inspector().textContent).toContain("Approved by Fixture Reviewer");
  });

  it("filters by lane, by state and by relation, and shows every suggestion on request", async () => {
    await renderExplorer();
    await click(host.querySelector('[title="Filter the graph"]'));
    const box = (text: string) => [...host.querySelectorAll<HTMLLabelElement>(".og-filters label")].find(l => l.textContent?.includes(text))!.querySelector("input")!;
    await click(box("Auto-matched5"));
    expect(nodes("def")).toHaveLength(13);
    await click(box("Rejected"));
    expect(host.querySelectorAll(".og-edge.state-rejected")).toHaveLength(1);
    await click(box("Every suggestion"));
    expect(host.querySelectorAll(".og-edge.state-candidate").length).toBeGreaterThan(8);
    await click(box("Related meaning"));
    expect([...host.querySelectorAll(".og-edge.state-candidate")].length).toBeGreaterThan(0);
    expect(host.querySelector('[title="Filter the graph"]')!.classList).toContain("on");
    await click(button("Reset", host.querySelector(".og-filters")!));
    expect(nodes("def")).toHaveLength(18);
    // every lane off: nothing to show, and a way back
    for (const l of ["Needs review", "No match found", "Auto-matched5", "Approved1", "No fitting term"]) await click(box(l));
    expect(host.textContent).toContain("Nothing matches the filters.");
  });

  it("finds definitions and terms with the keyboard", async () => {
    await renderExplorer();
    await click(host.querySelector('[aria-label="Find a definition or ontology term"]'));
    const input = host.querySelector<HTMLInputElement>('input[role="combobox"]')!;
    await type(input, "end eff");
    const options = [...host.querySelectorAll('[role="option"]')];
    expect(options[0].textContent).toContain("end effector");
    expect(options[0].textContent).toContain("Definition · Auto-matched");
    await key(input, "ArrowDown");
    expect(input.getAttribute("aria-activedescendant")).toBe("og-hit-1");
    await key(input, "ArrowUp");
    await key(input, "Enter");
    expect(inspector().querySelector("h3")!.textContent).toBe("end effector");
    await click(host.querySelector('[aria-label="Find a definition or ontology term"]'));
    await type(host.querySelector<HTMLInputElement>('input[role="combobox"]')!, "zzz");
    expect(host.textContent).toContain("Nothing matches “zzz”.");
  });

  it("explores a neighbourhood step by step and goes back", async () => {
    await renderExplorer();
    await dbl(node("Ontology term Safeguarding device")!);
    expect(host.querySelector('[role="tab"][aria-selected="true"]')!.textContent).toBe("Neighborhood");
    expect(host.querySelector(".og-caption")!.textContent).toContain("Neighborhood of Safeguarding device");
    const headings = [...host.querySelectorAll(".og-heading")].map(h => h.textContent);
    expect(headings).toEqual(expect.arrayContaining(["Legal definitions"]));
    expect(host.querySelectorAll(".og-edge-label").length).toBe(host.querySelectorAll(".og-edge").length); // every relation is named
    // a click on a neighbour moves there; Back returns
    await click(node("Legal definition guard"));
    expect(host.querySelector(".og-caption")!.textContent).toContain("Neighborhood of guard");
    await click(host.querySelector('[aria-label^="Back to"]'));
    expect(host.querySelector(".og-caption")!.textContent).toContain("Neighborhood of Safeguarding device");
    await click(button("Mappings"));
    expect(host.querySelector(".og-caption")!.textContent).toContain("18 legal definitions");
  });

  it("reveals hidden neighbours on request", async () => {
    await renderExplorer();
    const cell = ontology.terms.find(t => t.id.endsWith("#RobotCell"))!;
    await click(node("Ontology term Robot cell"));
    await click(button("Explore neighborhood", inspector()));
    const more = [...host.querySelectorAll(".og-more-bar button")].find(b => b.textContent?.includes("related terms"));
    expect(more).toBeTruthy(); // RobotCell has more properties than fit at first
    const before = host.querySelectorAll(".og-node").length;
    await click(more);
    expect(host.querySelectorAll(".og-node").length).toBeGreaterThan(before);
    expect(cell).toBeTruthy();
  });

  it("explains a term: kind, hierarchy, relations and the definitions mapped to it", async () => {
    await renderExplorer();
    await click(node("Ontology term Robot cell"));
    const i = inspector();
    expect(i.textContent).toContain("Ontology term · Class");
    expect(i.textContent).toContain("Has property");
    expect(i.textContent).toContain("2 definitions are mapped to this term");
    await click([...i.querySelectorAll(".og-go")].find(b => b.getAttribute("aria-label")?.includes("robot cell")));
  });

  it("clears the selection with Escape", async () => {
    await renderExplorer();
    await click(node("Legal definition guard"));
    await key(host.querySelector(".og-canvas")!, "Escape");
    expect(inspector().textContent).toContain("Select a definition or an ontology term");
  });
});

describe("states and fallbacks", () => {
  it("works without the whole ontology and says so", async () => {
    await renderExplorer(view, null);
    expect(host.querySelector(".og-partial-tag")!.textContent).toBe("Mapped terms only");
    await click(node("Ontology term Robot cell"));
    expect(inspector().textContent).toContain("Only the terms the mapping refers to are loaded");
  });

  it("shows an empty mapping calmly", async () => {
    await renderExplorer({ ...view, rows: [] });
    expect(host.textContent).toContain("No definitions to show.");
  });

  it("shows an unmatched-only mapping: definitions, no edges", async () => {
    const rows = view.rows!.filter(r => r.lane === "unmatched");
    await renderExplorer({ ...view, rows });
    expect(nodes("def")).toHaveLength(rows.length);
    expect(nodes("term")).toHaveLength(0);
    await click(node(`Legal definition ${rows[0].definition.term}`));
    expect(inspector().textContent).toContain("The matcher found no ontology term");
  });

  it("shows a fully reviewed mapping without suggestions", async () => {
    const rows: MappingRow[] = view.rows!.filter(r => r.lane === "auto" || r.lane === "approved").map(r => ({
      ...r, lane: "approved", decisions: r.decisions.map(d => ({ ...d, approval: "human" as const })),
    }));
    await renderExplorer({ ...view, rows });
    expect(host.querySelectorAll(".og-edge.state-approved")).toHaveLength(rows.length);
    expect(host.querySelectorAll(".og-edge.state-candidate, .og-edge.state-auto")).toHaveLength(0);
    expect([...host.querySelectorAll(".og-heading")].map(h => h.textContent)[0]).toBe(`Approved · ${rows.length}`);
  });
});

describe("full screen", () => {
  it("expands within the page where the Fullscreen API is missing, and leaves with Escape", async () => {
    await renderExplorer();
    const toggle = host.querySelector<HTMLButtonElement>('[aria-label="Full screen"]')!;
    await click(toggle);
    expect(host.querySelector(".og-explorer")!.classList).toContain("full");
    await key(host.querySelector(".og-canvas")!, "Escape");
    expect(host.querySelector(".og-explorer")!.classList).not.toContain("full");
  });
});
