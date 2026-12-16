// @vitest-environment jsdom
// Coverage and navigation in the Document View, end to end through the result page with a faked backend: the figures above the
// workspace (which also lead through the document), the rule coverage under the page, the page thumbnails, the highlight layers and
// the layout choices kept in the browser. The PDF viewer is a
// stub that renders its slots and records what it is given. Every document and value is fictional.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ResultView } from "./DemoApp";
import type { RuleReviewEntry } from "./live";
import { ELEMENTS, SHA, definitionsDocument, definitionsModel, definitionsResult, definitionsStatus } from "./definitionsTestData";
import { generation, rule, rulesFile } from "./ruleTestData";
import { PREFS_KEY } from "./workspacePrefs";
import type { DemoResult } from "./fixtures";
import type { DocumentModel } from "../types";

type Group = { tone?: string; status?: string; ambient?: boolean; warning?: boolean; boxes: Array<{ page_no: number }> };
type PdfProps = { page: number; groups?: Group[]; highlights: unknown[]; onPageChange: (p: number) => void; toolbarStart?: React.ReactNode; toolbarEnd?: React.ReactNode; footer?: React.ReactNode; sidebar?: (c: { pdf: null; pages: number; page: number }) => React.ReactNode };
const pdf = vi.hoisted(() => ({ last: null as null | PdfProps }));
vi.mock("../components/PdfViewer", () => ({
  PdfViewer: (props: PdfProps) => {
    pdf.last = props;
    return <div className="pdf-stub"><div className="pdf-toolbar">{props.toolbarStart}{props.toolbarEnd}</div>{props.sidebar?.({ pdf: null, pages: 9, page: props.page })}{props.footer}</div>;
  },
}));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const { NR1, ABS3, ENTRY, CTX2 } = ELEMENTS; // pages 2, 3, 4 and 8 of a nine-page law
const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
const entry = (state: RuleReviewEntry["state"]): RuleReviewEntry => ({ ruleSha256: "a".repeat(64), state, edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null, effectiveRule: null });

const FILE = rulesFile([rule("r-abs3", "Regel A", ABS3), rule("r-entry", "Regel B", ENTRY), rule("r-ctx2", "Regel C", CTX2)], { ...generation, scope: "document" });
const withModel = (over: Partial<DocumentModel>, ruleJson: unknown = FILE): DemoResult => {
  const base = definitionsResult();
  return { ...base, model: { ...definitionsModel, ...over }, live: { ...base.live!, ruleJson } };
};
const WARNED = withModel({ warnings: [{ code: "PARAGRAPH_MARKER_MISSING", severity: "warning", message: "x", element_id: ENTRY }, { code: "NUMMER_SEQUENCE", severity: "info", message: "x", element_id: NR1 }] });

let calls: string[];
let reviewsEnabled = true;
const install = (states: Record<string, RuleReviewEntry["state"]> = { "r-abs3": "pending", "r-entry": "accepted", "r-ctx2": "rejected" }) => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);
    if (url.endsWith("/rule-reviews")) {
      if (!reviewsEnabled) return json({ detail: "Review storage is not initialised" }, 503);
      return json({ extractionId: String(generation.generatedAt), criteriaVersion: 1, counts: { pending: 0, accepted: 0, rejected: 0, edited: 0 }, rules: Object.fromEntries(Object.entries(states).map(([id, s]) => [id, entry(s)])), earlierExtractionEvents: 0 });
    }
    if (url.endsWith("/definitions/status")) return json(definitionsStatus());
    if (url.endsWith("/definitions")) return json(definitionsDocument());
    if (url.endsWith("/legal-structure-review")) return json({ sourceSha256: SHA, revision: 0, textRevision: 0, entries: {}, counts: { pending: 0, accepted: 0, rejected: 0 }, total: 0, workingFile: "reviewed_legal.json" });
    return json({ detail: "unexpected" }, 500);
  }));
};

let host: HTMLElement;
let root: Root;
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); };
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const qa = <T extends Element = HTMLElement>(sel: string) => [...host.querySelectorAll<T>(sel)];
const click = async (el: Element | null | undefined) => { if (!el) throw new Error("nothing to click"); await act(async () => { (el as HTMLElement).click(); }); await flush(); };
const mount = async (result: DemoResult = withModel({})) => {
  await act(async () => { root.render(<ResultView result={result} pdfUrl="blob:pdf" onReset={() => {}} />); });
  await flush();
};
const cell = (page: number) => qa(".hm-cell")[page - 1];
const tile = (label: string) => qa(".insight").find((t) => t.querySelector(".insight-text > span")!.textContent === label);
const figure = (label: string) => tile(label)?.querySelector("strong")!.textContent;
const go = (label: string) => click(tile(label)!.querySelector(".insight-main"));                 // the figure leads to the next stop
const next = (label = "Extracted rules") => click(tile(label)!.querySelector('.insight-nav button[aria-label^="Next "]') ?? tile(label)!.querySelector(".insight-main"));
const prev = (label = "Extracted rules") => click(tile(label)!.querySelector('.insight-nav button[aria-label^="Previous "]'));
const position = (label = "Extracted rules") => tile(label)!.querySelector(".insight-nav span")?.textContent ?? null;
const selectedRow = () => q(".node.selected")?.id;
const openLayers = () => click(q('button[aria-label="Highlight in the PDF"]'));
const layer = (name: string) => qa<HTMLInputElement>(".cov-layers input").find((i) => i.closest("label")!.textContent!.startsWith(name));
const toggleLayer = async (name: string) => { if (!q(".cov-layers")) await openLayers(); await click(layer(name)); };
const thumbnails = () => q<HTMLButtonElement>('button[aria-label="Page thumbnails"]')!;
const definitionCalls = () => calls.filter((c) => c.includes("/definitions"));

beforeEach(() => {
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 2000 }); // jsdom has no layout: the page strip sees a tall viewport
  install();
  reviewsEnabled = true;
  pdf.last = null;
  window.localStorage.clear();
  window.scrollTo = () => {};
  Element.prototype.scrollIntoView = vi.fn();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); Reflect.deleteProperty(HTMLElement.prototype, "clientHeight"); });

describe("the figures above the workspace", () => {
  it("count the extracted rules, the definitions and the flagged passages, reading only the definitions' status", async () => {
    await mount(WARNED);
    expect(qa(".insight .insight-text > span").map((t) => t.textContent)).toEqual(["Extracted rules", "Definitions", "Flagged passages"]);
    expect(figure("Extracted rules")).toBe("3");
    expect(tile("Extracted rules")!.textContent).toContain("In 3 passages · 1 awaiting review");
    expect(figure("Definitions")).toBe(String(definitionsStatus().count));
    expect(figure("Flagged passages")).toBe("1");
    expect(tile("Flagged passages")!.classList.contains("tone-warn")).toBe(true);
    expect(definitionCalls()).toEqual([expect.stringMatching(/\/definitions\/status$/)]); // nothing is extracted or downloaded for the count
  });

  it("say nothing about rules or their review before rules were extracted", async () => {
    await mount(withModel({}, null));
    expect(tile("Extracted rules")).toBeUndefined();
    expect(q(".covbar")).toBeNull();
    expect(calls.some((c) => c.endsWith("/rule-reviews"))).toBe(false);
    await openLayers();
    expect(layer("Extracted rules")).toBeUndefined();
  });

  it("show a figure of nothing as such, and do not lead anywhere", async () => {
    await mount();
    expect(figure("Flagged passages")).toBe("0");
    expect(tile("Flagged passages")!.classList.contains("empty")).toBe(true);
    expect(tile("Flagged passages")!.querySelector<HTMLButtonElement>(".insight-main")!.disabled).toBe(true);
    expect(tile("Flagged passages")!.textContent).toContain("The parser flagged nothing");
  });

  it("leave out pending review when no review is stored", async () => {
    reviewsEnabled = false;
    await mount();
    expect(tile("Extracted rules")!.textContent).toContain("In 3 passages");
    expect(tile("Extracted rules")!.textContent).not.toContain("awaiting review");
  });
});

describe("going through the document", () => {
  it("goes from passage to passage with rules, selecting each in the structure, PDF and coverage, and goes round", async () => {
    await mount();
    expect(position()).toBeNull(); // the stepper shows only once the reader uses it
    await go("Extracted rules");
    expect([position(), selectedRow(), pdf.last!.page]).toEqual(["1 / 3", `node-${ABS3}`, 3]);
    expect(tile("Extracted rules")!.classList.contains("active")).toBe(true);
    expect(q(".detail-head h3")!.textContent).toContain("§ 3");
    expect(cell(3).classList.contains("current")).toBe(true);
    await next();
    expect([position(), selectedRow(), pdf.last!.page]).toEqual(["2 / 3", `node-${ENTRY}`, 4]);
    await next(); await next();
    expect([position(), selectedRow(), pdf.last!.page]).toEqual(["1 / 3", `node-${ABS3}`, 3]); // round the end
    await prev();
    expect([position(), selectedRow(), pdf.last!.page]).toEqual(["3 / 3", `node-${CTX2}`, 8]); // and back
  });

  it("starts from the page shown when the reader moved on without selecting", async () => {
    await mount();
    await click(cell(5));
    await go("Extracted rules");
    expect(selectedRow()).toBe(`node-${CTX2}`);
  });

  it("goes to flagged passages", async () => {
    await mount(WARNED);
    await go("Flagged passages");
    expect([selectedRow(), pdf.last!.page, position("Flagged passages")]).toEqual([`node-${ENTRY}`, 4, "1 / 1"]);
  });

  it("goes to definitions: loads them, opens the Definitions view at the definition and highlights its source", async () => {
    await mount();
    expect(definitionCalls().filter((c) => c.endsWith("/definitions"))).toEqual([]);
    await go("Definitions");
    expect(definitionCalls().some((c) => c.endsWith("/definitions"))).toBe(true);
    expect(qa('[role="tab"]').find((t) => t.getAttribute("aria-selected") === "true")!.textContent).toBe("Definitions");
    expect(pdf.last!.groups!.some((g) => g.tone === "definition" && !g.ambient)).toBe(true);
    expect(pdf.last!.page).toBe(2);
    expect(position("Definitions")).toMatch(/^1 \/ \d+$/);
    const total = Number(position("Definitions")!.split(" / ")[1]);
    await next("Definitions");
    expect(position("Definitions")).toBe(`2 / ${total}`); // one stop per definition, also where a passage defines several terms
  });

  it("keeps the structure's search and expand/collapse", async () => {
    await mount();
    await go("Extracted rules");
    await click(qa("button").find((b) => b.textContent === "Collapse all"));
    expect(qa("[role=treeitem] [role=treeitem]")).toHaveLength(0);
    await click(qa("button").find((b) => b.textContent === "Expand all"));
    expect(qa("[role=treeitem]").length).toBeGreaterThan(5);
  });

  it("offers a way back when the page on screen no longer shows the selected passage", async () => {
    await mount();
    await go("Extracted rules");
    expect(q(".pdf-back")).toBeNull();
    await act(async () => pdf.last!.onPageChange(6));
    await flush();
    expect(q(".pdf-back")!.textContent).toBe("Selection on p. 3");
    expect(selectedRow()).toBe(`node-${ABS3}`); // paging on keeps the selection
    await click(q(".pdf-back"));
    expect(pdf.last!.page).toBe(3);
    expect(q(".pdf-back")).toBeNull();
  });
});

describe("the rule coverage under the page", () => {
  it("shows what is known of every page", async () => {
    await mount();
    expect(qa(".hm-cell")).toHaveLength(9);
    expect(cell(3).getAttribute("aria-label")).toBe("Page 3 · 1 extracted rule (1 pending)");
    expect(cell(4).getAttribute("aria-label")).toBe("Page 4 · 1 extracted rule (1 accepted)");
    expect(cell(8).getAttribute("aria-label")).toContain("1 rejected");
    expect(cell(1).getAttribute("aria-label")).toContain("No extracted rule cites this page");
    expect(q(".covbar-line")!.textContent).toBe("Extracted rules on 3 of 9 pages");
  });

  it("says in its own line what the pointer is on, instead of covering the page with a tooltip", async () => {
    await mount();
    await act(async () => { cell(3).focus(); });
    expect(q(".covbar-line")!.textContent).toBe("Page 3 · 1 extracted rule (1 pending)");
    expect(q('[role="tooltip"]')).toBeNull();
    await act(async () => { cell(3).blur(); });
    expect(q(".covbar-line")!.textContent).toBe("Extracted rules on 3 of 9 pages");
  });

  it("goes to a page when its cell is clicked, keeps the selected passage and marks the page on screen", async () => {
    await mount();
    await go("Extracted rules");
    await click(cell(8));
    expect(pdf.last!.page).toBe(8);
    expect(cell(8).classList.contains("current")).toBe(true);
    expect(parseFloat(q<HTMLElement>(".hm-now")!.style.left)).toBeCloseTo((7.5 / 9) * 100, 2);
    expect(selectedRow()).toBe(`node-${ABS3}`); // still the selection of the structure: only the page changed
  });

  it("tells a page outside the selected provisions (not processed) from a processed page without rules", async () => {
    await mount(withModel({}, rulesFile([rule("r-abs3", "Regel A", ABS3)], { ...generation, scope: [ABS3] })));
    expect(cell(3).querySelector(".hm-fill")!.className).toContain("has-rules");
    expect(cell(5).querySelector(".hm-fill")!.className).toContain("ex-outside");
    expect(cell(5).getAttribute("aria-label")).toContain("Not processed");
    expect(q(".covbar-line")!.textContent).toContain("not processed");
  });

  it("explains itself on request", async () => {
    await mount();
    await click(qa("button").find((b) => b.textContent === "Legend"));
    expect(q(".cov-legend")!.textContent).toContain("A page without rules is not a gap");
  });

  it("is read without review storage: extracted, nothing decided", async () => {
    reviewsEnabled = false;
    await mount();
    expect(cell(3).getAttribute("aria-label")).toBe("Page 3 · 1 extracted rule (1 not reviewed)");
  });
});

describe("the page thumbnails", () => {
  it("are closed at first, list the pages with what each holds once opened, and lead to a page", async () => {
    await mount();
    expect(q(".mm")).toBeNull();
    expect(thumbnails().getAttribute("aria-pressed")).toBe("false");
    await click(thumbnails());
    expect(qa(".mm-item")).toHaveLength(9);
    expect(q('.mm-item[aria-label="Page 3"] .mm-chip.rules.pending')!.textContent).toBe("1");
    expect(q('.mm-item[aria-label="Page 4"] .mm-chip.rules.accepted')).not.toBeNull();
    expect(q('.mm-item[aria-label="Page 1"] .mm-chip')).toBeNull();
    await click(q('.mm-item[aria-label="Page 6"]'));
    expect(pdf.last!.page).toBe(6);
    expect(q('.mm-item[aria-current="page"]')!.getAttribute("aria-label")).toBe("Page 6");
  });

  it("stay open or closed as the reader left them", async () => {
    await mount();
    await click(thumbnails());
    expect(JSON.parse(window.localStorage.getItem(PREFS_KEY)!).minimap).toBe(true);
    await act(async () => root.unmount());
    root = createRoot(host);
    await mount();
    expect(q(".mm")).not.toBeNull();
    expect(thumbnails().getAttribute("aria-pressed")).toBe("true");
  });
});

describe("highlight layers", () => {
  it("draws only the selected passage by default, exactly as before", async () => {
    await mount();
    await go("Extracted rules");
    expect(pdf.last!.groups).toEqual([expect.objectContaining({ tone: "obligation", status: "pending" })]);
    expect(pdf.last!.groups!.some((g) => g.ambient)).toBe(false);
  });

  it("adds the extracted rules of the page when asked, with their meaning and review state, and takes them away again", async () => {
    await mount();
    await click(cell(4));
    expect(pdf.last!.groups ?? []).toEqual([]);
    await toggleLayer("Extracted rules");
    expect(pdf.last!.groups).toEqual([expect.objectContaining({ ambient: true, tone: "obligation", status: "accepted" })]);
    await click(cell(5));
    expect(pdf.last!.groups ?? []).toEqual([]); // nothing on that page: nothing drawn
    await click(cell(4));
    await toggleLayer("Extracted rules");
    expect(pdf.last!.groups ?? []).toEqual([]);
  });

  it("does not draw the selected passage twice when its layer is on too", async () => {
    await mount();
    await toggleLayer("Extracted rules");
    await go("Extracted rules");
    expect(pdf.last!.groups).toHaveLength(1);
    expect(pdf.last!.groups![0].ambient).toBeUndefined();
  });

  it("draws flagged passages as their own mark", async () => {
    await mount(WARNED);
    await click(cell(4));
    await toggleLayer("Flagged passages");
    expect(pdf.last!.groups).toEqual([expect.objectContaining({ warning: true, ambient: true })]);
  });

  it("offers no layer the data cannot back", async () => {
    await mount(withModel({}, null));
    await openLayers();
    expect(qa(".cov-layers label strong").map((s) => s.textContent)).toEqual(["Definitions", "Flagged passages"]);
    expect(layer("Flagged passages")!.disabled).toBe(true);
    expect(q(".cov-layers")!.textContent).toContain("The selected passage is always highlighted");
  });

  it("keeps the layers chosen and shows how many are on", async () => {
    await mount();
    await toggleLayer("Extracted rules");
    await act(async () => root.unmount());
    root = createRoot(host);
    await mount();
    expect(q(".tb-badge")!.textContent).toBe("1");
    await openLayers();
    expect(layer("Extracted rules")!.checked).toBe(true);
  });
});

describe("the workspace panels", () => {
  it("keeps the width of the PDF panel", async () => {
    await mount();
    const split = q(".split")!;
    split.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1400, bottom: 600, width: 1400, height: 600, x: 0, y: 0, toJSON: () => ({}) });
    const divider = q('[role="separator"][aria-orientation="vertical"]')!;
    await act(async () => { divider.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })); });
    expect(JSON.parse(window.localStorage.getItem(PREFS_KEY)!).split).toBeCloseTo(0.52);
    await act(async () => root.unmount());
    root = createRoot(host);
    await mount();
    expect(q(".split")!.getAttribute("style")).toContain("--left: 520.0fr");
    expect(q(".split")!.getAttribute("style")).toContain("--min-panel: 420px");
  });
});
