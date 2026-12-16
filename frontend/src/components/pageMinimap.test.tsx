// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as pdfjs from "pdfjs-dist";
import { PageMinimap, THUMB_W, visibleRows } from "./PageMinimap";
import type { PageStats } from "../demo/coverage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("visible rows", () => {
  it("covers the viewport and a few rows around it", () => {
    expect(visibleRows(0, 300, 100, 500)).toEqual([0, 6]);
    expect(visibleRows(5000, 300, 100, 500)).toEqual([47, 56]);
    expect(visibleRows(0, 300, 100, 2)).toEqual([0, 1]);   // never beyond the document
    expect(visibleRows(0, 300, 100, 0)).toEqual([0, -1]);
  });
});

let root: Root;
let host: HTMLDivElement;
const render = vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() }));
const getPage = vi.fn(async () => ({ getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale }), render }));
const fake = { getPage } as unknown as pdfjs.PDFDocumentProxy;
const rowsShown = () => [...host.querySelectorAll<HTMLElement>(".mm-item")].map((b) => Number(b.getAttribute("aria-label")!.replace("Page ", "")));
const stats = (n: number): PageStats[] => Array.from({ length: n }, (_, i) => ({
  page: i + 1, elements: 1, rules: { total: i === 1 ? 2 : 0, accepted: 0, pending: i === 1 ? 2 : 0, rejected: 0, unreviewed: 0, edited: 0, invalid: 0 },
  definitions: i === 2 ? 1 : 0, warnings: i === 3 ? 1 : 0, warningReasons: [], extraction: i === 4 ? "incomplete" : i === 5 ? "outside" : "processed", incomplete: [],
}));

beforeEach(() => {
  vi.useFakeTimers(); vi.clearAllMocks();
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 500 });
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.useRealTimers(); Reflect.deleteProperty(HTMLElement.prototype, "clientHeight"); });

describe("the page strip", () => {
  it("renders only the rows in view, however long the document is", async () => {
    await act(async () => { root.render(<PageMinimap pdf={fake} pages={800} page={1} onPage={() => {}} />); });
    const shown = rowsShown();
    expect(shown[0]).toBe(1);
    expect(shown.length).toBeLessThan(12);
    expect(host.querySelector<HTMLElement>(".mm-list")!.style.height).toMatch(/^\d+px$/); // but it is as tall as all of them
  });

  it("draws a thumbnail when a row appears, after a short pause, and none for rows scrolled past", async () => {
    await act(async () => { root.render(<PageMinimap pdf={fake} pages={800} page={1} onPage={() => {}} />); });
    expect(getPage).not.toHaveBeenCalledWith(5); // nothing is drawn before the pause
    await act(async () => { await vi.advanceTimersByTimeAsync(80); });
    expect(getPage).toHaveBeenCalledWith(5);
    expect(getPage).not.toHaveBeenCalledWith(400);
    expect(host.querySelector<HTMLCanvasElement>(".mm-thumb canvas")!.style.width).toBe(`${THUMB_W}px`);
    // a row that is scrolled past before its pause is over is never drawn
    getPage.mockClear();
    const box = host.querySelector<HTMLElement>(".mm-scroll")!;
    await act(async () => { box.scrollTop = 100000; box.dispatchEvent(new Event("scroll")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(80); });
    expect(getPage.mock.calls.every((c: unknown[]) => (c[0] as number) > 100)).toBe(true);
  });

  it("marks the page on screen and leads to a page", async () => {
    const onPage = vi.fn();
    await act(async () => { root.render(<PageMinimap pdf={fake} pages={10} page={3} onPage={onPage} stats={stats(10)} />); });
    expect(host.querySelector('[aria-current="page"]')!.getAttribute("aria-label")).toBe("Page 3");
    await act(async () => { host.querySelector<HTMLButtonElement>('[aria-label="Page 7"]')!.click(); });
    expect(onPage).toHaveBeenCalledWith(7);
  });

  it("shows what each page holds, and nothing where there is nothing to say", async () => {
    await act(async () => { root.render(<PageMinimap pdf={fake} pages={10} page={1} onPage={() => {}} stats={stats(10)} />); });
    const chips = (n: number) => [...host.querySelectorAll(`[aria-label="Page ${n}"] .mm-chip`)].map((c) => c.className.replace("mm-chip ", ""));
    expect(chips(1)).toEqual([]);
    expect(chips(2)).toEqual(["rules pending"]);
    expect(chips(3)).toEqual(["def"]);
    expect(chips(4)).toEqual(["warn"]);
    expect(chips(5)).toEqual(["incomplete"]);
    expect(host.querySelector('[aria-label="Page 6"]')!.classList.contains("outside")).toBe(true);
    expect(host.querySelector('[aria-label="Page 2"]')!.getAttribute("title")).toContain("2 extracted rules (2 pending)");
  });

  it("works while the document is still loading", async () => {
    await act(async () => { root.render(<PageMinimap pdf={null} pages={3} page={1} onPage={() => {}} />); });
    expect(rowsShown()).toEqual([1, 2, 3]);
    expect(host.querySelector(".mm-thumb canvas")).toBeNull();
  });

  it("keeps the page on screen in view by scrolling only the strip", async () => {
    const scrollTo = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, writable: true, value: scrollTo });
    await act(async () => { root.render(<PageMinimap pdf={fake} pages={200} page={150} onPage={() => {}} />); });
    expect(scrollTo).toHaveBeenCalledWith({ top: expect.any(Number) });
    Reflect.deleteProperty(HTMLElement.prototype, "scrollTo");
  });
});
