// @vitest-environment jsdom
// The three-panel Rule Validation page: the left panel filters by the rules' own types and structure, the centre shows one Rule
// JSON 3.0 rule with its decision (its rendering is tested in rule3Card.test.tsx), and the right panel keeps one PDF viewer for all
// rules and shows the selected rule as stored. The backend is faked; nothing here is an extraction result.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RuleReviewEntry } from "./live";
import { type RulesNav } from "./RuleExtraction";
import { RulesPage } from "./RulesPage.testing";
import { ruleFacets, typeCounts, toRuleItem } from "./ruleResults";
import { ABS1, ABS2, demoResult, generation, rulesFile, status } from "./ruleTestData";

// one PdfViewer for the whole page: every mount and the props it was last given are recorded
const pdf = vi.hoisted(() => ({ mounts: 0, last: null as null | { url: string; page: number; groups?: Array<{ boxes: unknown[]; tone?: string; status?: string; edited?: boolean; approximate?: boolean }> } }));
vi.mock("../components/PdfViewer", async () => {
  const { useEffect } = await import("react");
  return {
    PdfViewer: (props: { url: string; page: number; groups?: Array<{ boxes: unknown[]; tone?: string; status?: string; edited?: boolean; approximate?: boolean }> }) => {
      useEffect(() => { pdf.mounts += 1; }, []);
      pdf.last = props;
      return <div className="pdf-stub" data-page={props.page} />;
    },
  };
});
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// ── fixtures: Rule JSON 3.0 rules of different shapes (test-only, fictional) ─────────────────────────────────────────────
const base = (id: string, title: string, elementId: string, extra: Record<string, unknown>) => ({
  id, type: "requirement", modality: "must", title, text: title, src: [{ element: elementId }], review: { status: "draft", origin: "llm" }, ...extra,
});
const ge = (fact: string, value: unknown) => ({ op: ">=", args: [{ fact }, value] });
/** A definition: a term and what it means, nothing else. */
const DEFINITION_TEXT = "Ein Raum, der zum nicht nur vorübergehenden Aufenthalt von Personen bestimmt ist.";
const DEF = base("aufenthaltsraum", "Begriff Aufenthaltsraum.", ABS1, {
  type: "definition", modality: undefined, text: DEFINITION_TEXT, defines: "raum.aufenthaltsraum", means: { fact: "raum.dauerhaft_genutzt" },
});
/** A minimal obligation: one yes/no requirement; no conditions, no exceptions, no numbers. */
const SIMPLE = base("brandabschnitt", "Brandabschnitte sind zu begrenzen.", ABS2, { require: { fact: "brandabschnitt.begrenzt" } });
/** A complex rule: two conditions, two numeric requirements (one without a unit) and two exceptions. */
const COMPLEX = base("raumhoehe", "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m haben.", ABS1, {
  subject: "raum",
  when: { op: "and", args: [{ op: ">", args: [{ fact: "gebaeude.geschosse" }, 2] }, { fact: "raum.dauerhaft_genutzt" }] },
  require: { op: "and", args: [ge("raum.hoehe", { value: 2.4, unit: "m" }), ge("raum.anzahl_fenster", 1)] },
  exceptions: [
    { when: { op: "<=", args: [{ fact: "gebaeude.geschosse" }, 2] }, effect: "replace", require: ge("raum.hoehe", { value: 2.3, unit: "m" }), text: "Geringere Höhe bei höchstens zwei Geschossen." },
    { when: { fact: "raum.dachgeschoss" }, effect: "not_applicable", text: "Gilt nicht für Dachgeschosse." },
  ],
});
/** A very large rule: thousands of JSON lines and one extremely long line. */
const HUGE = base("riesig", "Sehr große Regel.", ABS2, {
  require: { op: "and", args: Array.from({ length: 400 }, (_, i) => ge(`parameter_${i}`, { value: i, unit: "m" })) },
  review: { status: "draft", origin: "llm", notes: ["Z".repeat(4000)] },
});
const FILE = rulesFile([DEF, SIMPLE, COMPLEX]);
const LARGE_FILE = rulesFile([HUGE]);
let file: ReturnType<typeof rulesFile> = FILE; // what the fake backend serves and the page opens with
const EXTRACTION = String(generation.generatedAt);
const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
const entry = (over: Partial<RuleReviewEntry> = {}): RuleReviewEntry => ({ ruleSha256: "a".repeat(64), state: "pending", edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null, effectiveRule: null, ...over });

let entries: Record<string, RuleReviewEntry>;
let calls: string[];
function install(over: Record<string, Partial<RuleReviewEntry>> = {}) {
  entries = Object.fromEntries((file.rules as Array<{ id: string }>).map((r) => [r.id, entry(over[r.id])]));
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url.endsWith("/rule-extraction")) return json(status("completed"));
    if (url.endsWith("/files/rules.json")) return json(file);
    if (url.includes("/rule-reviews/history")) return json([]);
    if (url.endsWith("/rule-reviews")) {
      const counts = { pending: 0, accepted: 0, rejected: 0, edited: 0 };
      for (const e of Object.values(entries)) { counts[e.state]++; counts.edited += e.edited ? 1 : 0; }
      const acc = Object.entries(entries).filter(([, e]) => e.state === "accepted");
      const blockedBy = acc.filter(([, e]) => e.validity && !e.validity.valid).map(([id]) => id);
      return json({ extractionId: EXTRACTION, criteriaVersion: 1, counts, rules: entries, export: { accepted: acc.length, invalid: Object.values(entries).filter((e) => e.validity && !e.validity.valid).length, blockedBy, ready: acc.length > 0 && !blockedBy.length }, earlierExtractionEvents: 0 });
    }
    return json({ detail: "unexpected request" }, 500);
  }));
}

let host: HTMLElement;
let root: Root;
const flush = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(0); }); };
const open = async (nav?: { current: RulesNav | null }, pdfUrl = "blob:odos-test-pdf") => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(<RulesPage result={demoResult(file)} pdfUrl={pdfUrl || undefined} onBack={() => {}} onShowInPdf={() => {}} nav={nav} />); });
  await flush();
  await flush();
};
const close = () => { if (!root) return; act(() => root.unmount()); host.remove(); };
const q = <T extends Element = HTMLElement>(sel: string) => document.body.querySelector<T>(sel);
const qa = <T extends Element = HTMLElement>(sel: string, within: ParentNode = document.body) => [...within.querySelectorAll<T>(sel)];
const click = async (el: Element | null | undefined) => { if (!el) throw new Error("nothing to click"); await act(async () => { (el as HTMLElement).click(); }); await flush(); };
const key = async (target: Element, k: string) => { await act(async () => { target.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true })); }); await flush(); };
const navRow = (label: string) => qa<HTMLButtonElement>(".rv-nav-row").find((b) => b.querySelector(".rv-nav-label")?.textContent === label);
const countOf = (label: string) => Number(navRow(label)?.querySelector(".rv-count")?.textContent);
const ruleId = () => q(".rv-id")?.textContent;
const goTo = async (id: string) => { for (let i = 0; i < 5 && ruleId() !== id; i++) await click(q('button[aria-label="Next rule"]')); expect(ruleId()).toBe(id); };

beforeEach(() => { file = FILE; vi.useFakeTimers(); window.localStorage.clear(); window.scrollTo = () => {}; pdf.mounts = 0; pdf.last = null; });
afterEach(() => { close(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("types and facets", () => {
  it("derives the left panel's types and facets from the rules only", () => {
    const items = [DEF, SIMPLE, COMPLEX].map((r) => toRuleItem(r));
    expect(typeCounts(items)).toEqual([{ type: "definition", count: 1 }, { type: "obligation", count: 2 }]);
    // a recommendation is its own type, listed after the binding ones, never counted as an obligation
    const advice = toRuleItem({ ...SIMPLE, id: "advice", modality: "should" });
    expect(typeCounts([advice, ...items])).toEqual([{ type: "definition", count: 1 }, { type: "obligation", count: 2 }, { type: "recommendation", count: 1 }]);
    expect(ruleFacets(DEF)).toEqual({ exceptions: false, conditions: false, thresholds: false });
    expect(ruleFacets(SIMPLE)).toEqual({ exceptions: false, conditions: false, thresholds: false });
    expect(ruleFacets(COMPLEX)).toEqual({ exceptions: true, conditions: true, thresholds: true });
  });
});

describe("structural validity of the Rule JSON", () => {
  const BAD = { valid: false, issues: ["means: 'means' is a required property"] };
  it("names the problem, keeps Accept off, and still allows Edit and Reject", async () => {
    install({ [DEF.id]: { validity: BAD } });
    await open();
    await goTo(DEF.id);
    expect(q(".r3-class.invalid")?.textContent).toContain("'means' is a required property");
    expect(q(".r3-class.invalid")?.textContent).toContain("cannot be accepted yet");
    const buttons = qa<HTMLButtonElement>(".rex-choice");
    expect(buttons.map((b) => [b.textContent, b.disabled])).toEqual([["Accept", true], ["Edit", false], ["Reject", false]]);
    await click(buttons[0]);
    expect(calls.filter((c) => c.startsWith("POST"))).toHaveLength(0); // nothing is sent for a rule the backend would refuse
    expect(q(".rv-meta .rex-tag.invalid")?.textContent).toBe("Invalid Rule JSON");
  });

  it("keeps validity apart from the decision and the automatic checks: it has its own filter", async () => {
    install({ [DEF.id]: { validity: BAD } });
    await open();
    expect(countOf("Invalid Rule JSON")).toBe(1);
    expect(q(".rv-status-row.invalid .rm-dot.invalid")).not.toBeNull();
    await click(navRow("Invalid Rule JSON"));
    expect(ruleId()).toBe(DEF.id);
  });

  it("says when the export is blocked by an accepted rule that is not valid, and what to do", async () => {
    install({ [DEF.id]: { state: "accepted", validity: BAD }, [SIMPLE.id]: { state: "accepted" } });
    await open();
    expect(q(".rv-exportnote.blocked")?.textContent).toContain("Export blocked: 1 accepted rule is not valid Rule JSON 3.0 within the rule set");
    await click(q(".rv-exportnote .link"));
    expect(ruleId()).toBe(DEF.id);
    expect(q(".rv-meta .rex-state")?.textContent).toBe("Accepted"); // the decision is untouched
  });

  it("says the export is ready when every accepted rule is valid", async () => {
    install({ [SIMPLE.id]: { state: "accepted" } });
    await open();
    const download = qa<HTMLButtonElement>("button").find((b) => b.textContent === "Download approved rules (1)");
    expect(download?.disabled).toBe(false);
    expect(q(".rv-exportnote")).toBeNull();
  });
});

describe("review workspace refinements", () => {
  it("shows the review states in the sidebar with the icons of the Legal Structure, apart from the automatic checks", async () => {
    install({ tuer: { state: "accepted" } });
    await open();
    const rows = qa(".rv-status-row");
    expect(rows.length).toBeGreaterThan(2);
    expect(rows.every((r) => r.querySelector(".rm-dot svg"))).toBe(true);
    expect(q(".rv-status-row.accepted .rm-dot")?.classList.contains("accepted")).toBe(true);
    expect(q(".rv-status-row.pending .rm-dot")?.classList.contains("pending")).toBe(true);
    expect(qa('ul[aria-label="Review status"] .rv-nav-label').map((l) => l.textContent)).toEqual(["All statuses", "Pending", "Accepted", "Rejected", "Edited"]);
    expect(q("#rv-checks-h")?.textContent).toBe("Automatic checks"); // potential issues are a different thing than a decision
    expect(q("ul[aria-labelledby=rv-checks-h] .rv-status-row.flagged")).not.toBeNull();
  });

  it("tallies accepted, pending and rejected in the page header", async () => {
    install({ [SIMPLE.id]: { state: "accepted" }, [DEF.id]: { state: "rejected" } });
    await open();
    expect(q(".rv-progress-text")?.textContent).toBe("2 / 3 rules reviewed");
    expect(q(".rv-seg")?.getAttribute("aria-valuenow")).toBe("67");
    expect(qa(".rv-seg > span").map((part) => part.className)).toEqual(["accepted", "rejected"]);
    expect(q(".rv-tally-rejected")?.textContent).toBe("1 rejected");
    expect(q(".crumb-doc")?.getAttribute("title")).toBeTruthy(); // the full name stays available when it is cut
  });

  it("finds a rule from the sidebar and says how many rules match", async () => {
    install();
    await open();
    const input = q<HTMLInputElement>('input[aria-label="Find a rule by title or citation"]')!;
    await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "zzz-no-such-rule"); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await flush();
    expect(q(".rv-side-count span")?.textContent).toMatch(/^0 of \d+ match$/);
  });

  it("offers the next-pending-rule option beside the decision buttons", async () => {
    install();
    const nav: { current: RulesNav | null } = { current: null };
    await open(nav);
    const box = q<HTMLInputElement>(".rv-auto input")!;
    expect(box.checked).toBe(true);
    await click(box);
    expect(nav.current?.advance).toBe(false);
  });
});

describe("left panel: rule navigation", () => {
  it("offers the types and facets that occur, with counts, and filters Previous / Next by them", async () => {
    install();
    await open();
    expect(q(".rv-side-head")?.textContent).toContain("Rules (3)");
    expect(qa(".rv-more ul[aria-labelledby=rv-types-h] .rv-nav-label").map((l) => l.textContent)).toEqual(["All rules", "Definitions", "Obligations"]);
    expect(qa(".rv-more ul[aria-labelledby=rv-facets-h] .rv-nav-label").map((l) => l.textContent)).toEqual(["With conditions", "With exceptions", "Limits / thresholds"]);
    expect(navRow("Prohibitions")).toBeUndefined(); // a type with no rule is not offered
    expect(countOf("Obligations")).toBe(2);
    await click(navRow("With exceptions"));
    expect(q(".rex-pager-pos")?.textContent).toBe("Rule 1 of 1 · exceptions");
    expect(ruleId()).toBe("raumhoehe");
    expect(countOf("Pending")).toBe(1); // status counts follow the chosen category
    await click(navRow("All rules"));
    expect(q(".rex-pager-pos")?.textContent).toBe("Rule 3 of 3");
  });

  it("keeps an accepted rule accepted when it was edited: Edited is an attribute, not a state", async () => {
    install({ brandabschnitt: { state: "accepted", edited: true, reviewer: "Alex", at: "2026-11-21T10:00:00+00:00", lastEventId: 2,
      effectiveRule: { ...SIMPLE, require: { op: "not", args: [{ fact: "brandabschnitt.begrenzt" }] } } } });
    await open();
    expect(countOf("Accepted")).toBe(1);
    expect(countOf("Edited")).toBe(1);
    expect(countOf("Pending")).toBe(2);
    await click(navRow("Edited"));
    expect(ruleId()).toBe("brandabschnitt");
    expect(q(".rv-meta .rex-state")?.textContent).toBe("Accepted");
    expect(q(".rv-meta .rex-tag.edited")?.textContent).toBe("Edited");
    expect(q(".rex-decided")?.textContent).toContain("Accepted by Alex");
    expect(q(".rex-decided")?.textContent).toContain("edited");
    await click(q("#rv-tab-json"));
    expect(JSON.parse(q(".jsonv-code")!.textContent!).require.op).toBe("not"); // the edited rule is the one in force
  });
});

describe("right panel: document context", () => {
  it("keeps one PDF viewer for all rules and moves it to the selected rule's source page and passage", async () => {
    install();
    await open();
    expect(pdf.mounts).toBe(1);
    expect(pdf.last?.url).toBe("blob:odos-test-pdf");
    expect(pdf.last?.page).toBe(3);
    expect(pdf.last?.groups).toHaveLength(1); // the cited element's geometry, with the tone of the rule's classification
    expect(pdf.last?.groups?.[0]).toMatchObject({ tone: "definition", status: "pending" });
    expect(q(".rv-legend-precision")?.textContent).toContain("exactly the cited text");
    await goTo("brandabschnitt");
    expect(pdf.last?.page).toBe(4);
    expect(q(".rv-legend-precision")?.textContent).toContain("exactly the cited text");
    await click(q("#rv-tab-json"));
    await click(q("#rv-tab-pdf"));
    expect(pdf.mounts).toBe(1); // neither another rule nor the other tab loads the PDF again
  });

  it("Go to source brings the PDF tab and the rule's page back", async () => {
    install();
    await open();
    await click(q("#rv-tab-json"));
    expect(q("#rv-panel-pdf")?.className).toContain("rv-panel-off");
    await click(q(".rv-goto"));
    expect(q("#rv-tab-pdf")?.getAttribute("aria-selected")).toBe("true");
    expect(q("#rv-panel-pdf")?.className).not.toContain("rv-panel-off");
    expect(pdf.last?.page).toBe(3);
  });

  it("shows the selected record exactly as stored in the Rule JSON tab, and the tabs work with the keyboard", async () => {
    install();
    await open();
    expect(q(".jsonv-code")).toBeNull();
    const tablist = q('[role="tablist"]')!;
    q<HTMLButtonElement>("#rv-tab-pdf")!.focus();
    await key(tablist, "ArrowRight");
    expect(q("#rv-tab-json")?.getAttribute("aria-selected")).toBe("true");
    expect(ruleId()).toBe("aufenthaltsraum"); // the arrow key switched the tab, not the rule
    expect(JSON.parse(q(".jsonv-code")!.textContent!)).toEqual(DEF);
    await goTo("raumhoehe");
    expect(JSON.parse(q(".jsonv-code")!.textContent!)).toEqual(COMPLEX);
    await key(tablist, "ArrowLeft");
    expect(q("#rv-tab-pdf")?.getAttribute("aria-selected")).toBe("true");
  });

  it("says so when the PDF is not available, instead of showing an empty viewer", async () => {
    install();
    await open(undefined, "");
    expect(pdf.mounts).toBe(0);
    expect(q("#rv-panel-pdf")?.textContent).toContain("The original PDF is not available");
  });
});

describe("state preservation", () => {
  it("restores the category and the open tab when the page is opened again", async () => {
    install();
    const nav = { current: null as RulesNav | null };
    await open(nav);
    await click(navRow("Definitions"));
    await click(q("#rv-tab-json"));
    expect(nav.current).toMatchObject({ category: "type:definition", tab: "json", selectedId: "aufenthaltsraum" });
    close();
    await open(nav);
    expect(navRow("Definitions")?.getAttribute("aria-pressed")).toBe("true");
    expect(q("#rv-tab-json")?.getAttribute("aria-selected")).toBe("true");
    expect(ruleId()).toBe("aufenthaltsraum");
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
  });
});

describe("source navigation", () => {
  it("keeps the source navigation and names the cited passage", async () => {
    install();
    await open();
    expect(q(".rv-goto")?.getAttribute("aria-label")).toBe("Go to source");
    expect(q(".rex-view-btn")?.getAttribute("aria-label")).toBe("View in document");
    expect(q(".rv-title")?.textContent).toBe("Begriff Aufenthaltsraum.");
    expect(q(".rv-goto")?.getAttribute("title")).toContain("Absatz (1)");
    expect(q(".rex-source")).toBeNull(); // no separate Source card
  });
});

describe("Rule JSON tab with large records", () => {
  it("renders every line of a very large record, including the last, in its own scroll area", async () => {
    file = LARGE_FILE; install();
    await open();
    await goTo("riesig");
    await click(q("#rv-tab-json"));
    const code = q(".jsonv-code")!.textContent!;
    expect(JSON.parse(code)).toEqual(HUGE);
    expect(code.trimEnd().endsWith("}")).toBe(true);
    expect(q(".jsonv-gutter")!.textContent!.trim().split("\n").length).toBe(code.split("\n").length);
    expect(q(".rv-json .jsonv-scroll")).not.toBeNull(); // the scroll area is inside the JSON tab, which is not itself scrolled
    expect(q(".jsonv-bar")?.textContent).toContain("Copy");
  });

  it("is laid out so the viewer owns the scrolling: every flex link down to the scroll area may shrink and none is height-capped", () => {
    const css = readFileSync(resolve(process.cwd(), "src/demo/rule-extraction.css"), "utf8");
    const rule = (selector: string) => css.split("\n").filter((l) => l.startsWith(`${selector} {`)).join(" ");
    for (const sel of [".rv-json-body", ".rv-json .jsonv", ".rv-json .jsonv-scroll"]) expect(rule(sel), sel).toContain("min-height: 0");
    expect(rule(".rv-json .jsonv-scroll")).toContain("max-height: none");
    expect(rule(".rv-json .jsonv-scroll")).toContain("flex: 1 1 auto");
    expect(rule(".jsonv-scroll")).toContain("overflow: auto"); // scrolls vertically and, for very long lines, horizontally
    expect(rule(".jsonv-code")).toContain("white-space: pre"); // a long line scrolls sideways instead of widening the panel
    expect(rule(".rv-json")).toContain("overflow: hidden"); // the panel does not scroll as a whole
  });

  it("keeps the edited / extracted toggle above the viewer", async () => {
    install({ brandabschnitt: { state: "pending", edited: true, lastEventId: 1, effectiveRule: { ...SIMPLE, require: { op: "not", args: [{ fact: "brandabschnitt.begrenzt" }] } } } });
    await open();
    await goTo("brandabschnitt");
    await click(q("#rv-tab-json"));
    const toggle = q(".rv-json .rex-jsonview")!;
    expect(toggle.compareDocumentPosition(q(".rv-json .jsonv")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(JSON.parse(q(".jsonv-code")!.textContent!).require.op).toBe("not");
    await click(qa("button", toggle).find((b) => b.textContent === "Extracted (original)"));
    expect(JSON.parse(q(".jsonv-code")!.textContent!).require).toEqual({ fact: "brandabschnitt.begrenzt" });
  });
});
