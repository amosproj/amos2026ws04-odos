// @vitest-environment jsdom
// Element details of technical standards: tables with merged cells, formula symbols and internal cross-references.
// All content is invented for the tests.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { referencesOf, tableLayout } from "../structure";
import { el } from "../testing";
import type { CrossReference, DocElement } from "../types";
import { SourceDetail } from "./DemoApp";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ref = (id: string, source: string, extra: Partial<CrossReference>): CrossReference => ({
  id, source_element_id: source, start: 0, end: 4, text: "4.2", kind: "clause", number: "4.2", target_id: null, status: "unresolved", ...extra,
});

const clause = el("c-4_2", "clause", "c-4", [], { number: "4.2", marker: "4.2", title: "Laternen" });
const text = el("c-1/txt-1", "text", "c-1", [], { content_text: "siehe 4.2 und Tabelle 1 und 99.7", original_text: "siehe 4.2 und Tabelle 1 und 99.7" });
const tabA = el("annex-a/tab-1", "table", "annex-a", [], { number: "1", marker: "Tabelle 1" });
const tabB = el("annex-b/tab-1", "table", "annex-b", [], { number: "1", marker: "Tabelle 1" });
const elements = new Map([clause, text, tabA, tabB].map((e) => [e.id, e]));
const refs = [
  ref("xref/1", text.id, { text: "siehe 4.2", target_id: clause.id, status: "resolved" }),
  ref("xref/2", text.id, { text: "Tabelle 1", kind: "table", number: "1", status: "ambiguous", candidate_ids: [tabA.id, tabB.id] }),
  ref("xref/3", text.id, { text: "99.7", number: "99.7" }),
];

describe("table layout", () => {
  it("draws a merged cell once with its span and leaves out the positions it covers", () => {
    const rows = tableLayout({ rows: [["Laterne", "Maße", "Maße"], ["", "Höhe", "Breite"]], spans: [{ row: 0, col: 1, row_span: 1, col_span: 2 }] });
    expect(rows).toEqual([
      [{ text: "Laterne", rowSpan: 1, colSpan: 1 }, { text: "Maße", rowSpan: 1, colSpan: 2 }],
      [{ text: "", rowSpan: 1, colSpan: 1 }, { text: "Höhe", rowSpan: 1, colSpan: 1 }, { text: "Breite", rowSpan: 1, colSpan: 1 }],
    ]);
  });

  it("keeps a table without spans as its grid", () => {
    expect(tableLayout({ rows: [["a", "b"]] }).map((r) => r.map((c) => c.text))).toEqual([["a", "b"]]);
  });
});

describe("cross-references", () => {
  it("separates the references of an element from the resolved ones that point to it", () => {
    expect(referencesOf(refs, text.id).outgoing.map((r) => r.id)).toEqual(["xref/1", "xref/2", "xref/3"]);
    expect(referencesOf(refs, clause.id).incoming.map((r) => r.id)).toEqual(["xref/1"]);
    expect(referencesOf(refs, tabA.id).incoming).toEqual([]); // an ambiguous candidate is no confirmed target
    expect(referencesOf(undefined, text.id)).toEqual({ outgoing: [], incoming: [] }); // older models have none
  });

  it("shows each reference with its status and only offers confirmed targets and candidates as links", () => {
    const html = renderToStaticMarkup(<SourceDetail element={text} elements={elements} page={1} onGoToPage={() => {}} references={refs} onSelect={() => {}} />);
    expect(html).toContain("References in this text");
    expect(html).toMatch(/siehe 4\.2.*Linked/);
    expect(html).toMatch(/Tabelle 1.*Ambiguous.*candidates/);
    expect(html).toContain("the document has no clause 99.7");
  });

  it("shows nothing new for an element of an older model", () => {
    const html = renderToStaticMarkup(<SourceDetail element={clause} elements={elements} page={1} onGoToPage={() => {}} />);
    expect(html).not.toContain("References in this text");
    expect(html).not.toContain("Symbols");
    expect(html).not.toContain("<table");
  });
});

describe("navigation", () => {
  let host: HTMLDivElement;
  let root: Root;
  beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); });

  const render = (element: DocElement, selected: string[]) =>
    act(() => root.render(<SourceDetail element={element} elements={elements} page={1} onGoToPage={() => {}} references={refs} onSelect={(id) => selected.push(id)} />));
  const click = (label: string) => act(() => [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(label))!.click());

  it("opens the target of a resolved reference and the element that refers to it", () => {
    const selected: string[] = [];
    render(text, selected);
    click("Clause 4.2"); // the target, named by its legal reference
    render(clause, selected);
    expect(host.textContent).toContain("Referred to by");
    click("Text");
    expect(selected).toEqual([clause.id, text.id]);
  });

  it("lets the reviewer open each candidate of an ambiguous reference", () => {
    const selected: string[] = [];
    render(text, selected);
    const candidates = [...host.querySelectorAll("button")].filter((b) => b.textContent?.includes("Tabelle 1"));
    act(() => candidates.forEach((b) => b.click()));
    expect(selected).toEqual([tabA.id, tabB.id]);
  });

  it("links each formula symbol to its legend line", () => {
    const selected: string[] = [];
    const formula = el("c-4/f-1", "formula", "c-4", [], { variables: [{ symbol: "v", description: "Laufgeschwindigkeit", element_id: "c-4/txt-2", in_expression: null }] });
    render(formula, selected);
    expect(host.textContent).toContain("printed as an image");
    click("Laufgeschwindigkeit");
    expect(selected).toEqual(["c-4/txt-2"]);
  });

  it("renders a table with its merged cells", () => {
    const table = el("c-4/tab-1", "table", "c-4", [], { table: { rows: [["Laterne", "Maße", "Maße"], ["L1", "3", "2"]], spans: [{ row: 0, col: 1, row_span: 1, col_span: 2 }] } });
    render(table, []);
    const cells = [...host.querySelectorAll("table.dtable td")];
    expect(cells.map((c) => [c.textContent, c.getAttribute("colspan")])).toEqual([["Laterne", null], ["Maße", "2"], ["L1", null], ["3", null], ["2", null]]);
    expect(host.textContent).toContain("1 merged cell");
  });
});
