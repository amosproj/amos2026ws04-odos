// @vitest-environment jsdom
// The popover's panel stays wholly visible wherever its button stands: a panel aligned to the button's right edge, opened
// from a button that wrapped to the left of a narrow PDF panel (which clips its overflow), is shifted back inside it; a
// panel without room below opens above its button, and one that fits on neither side scrolls inside. Layout is faked
// with fixed boxes, since jsdom lays nothing out.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Popover, placePanel } from "./Popover";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Box = { left: number; top: number; width: number; height: number };
const rect = ({ left, top, width, height }: Box) =>
  ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect;
const boxed = (el: HTMLElement, box: () => Box) => { el.getBoundingClientRect = () => rect(box()); };

/** A clipping pane (`overflow: hidden`) holding a button and its panel. The panel's box follows the classes and inline
 *  style placePanel sets: it opens below the button (or above with `flip-up`), its right edge at the button's, and moves
 *  by the `translate` it gets. */
function scene(pane: Box, button: Box, panel: { width: number; height: number }) {
  const paneEl = document.createElement("div"); paneEl.style.overflow = "hidden";
  const buttonEl = document.createElement("button"), panelEl = document.createElement("div");
  paneEl.append(buttonEl, panelEl); document.body.append(paneEl);
  boxed(paneEl, () => pane); boxed(buttonEl, () => button);
  boxed(panelEl, () => {
    const dx = Number.parseFloat(panelEl.style.translate || "0") || 0;
    const height = panelEl.style.maxHeight ? Math.min(panel.height, Number.parseFloat(panelEl.style.maxHeight)) : panel.height;
    const top = panelEl.classList.contains("flip-up") ? button.top - 8 - height : button.top + button.height + 8;
    return { left: button.left + button.width - panel.width + dx, top, width: panel.width, height };
  });
  return { paneEl, buttonEl, panelEl };
}

describe("placePanel", () => {
  beforeEach(() => { vi.stubGlobal("innerWidth", 1400); vi.stubGlobal("innerHeight", 900); });
  afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

  it("shifts a right-aligned panel back inside a narrow clipping pane when its button wrapped to the pane's left", () => {
    const { buttonEl, panelEl } = scene({ left: 100, top: 0, width: 420, height: 800 }, { left: 112, top: 80, width: 36, height: 36 }, { width: 300, height: 260 });
    placePanel(panelEl, buttonEl);
    const r = panelEl.getBoundingClientRect();
    expect(r.left).toBeGreaterThanOrEqual(108); // the pane's left edge plus the margin: nothing cut off
    expect(r.right).toBeLessThanOrEqual(512);
    expect(panelEl.classList.contains("flip-up")).toBe(false);
  });
  it("leaves a panel that fits where the stylesheet puts it", () => {
    const { buttonEl, panelEl } = scene({ left: 0, top: 0, width: 1200, height: 800 }, { left: 900, top: 20, width: 44, height: 44 }, { width: 300, height: 260 });
    placePanel(panelEl, buttonEl);
    expect(panelEl.style.translate).toBe("");
    expect(panelEl.classList.contains("flip-up")).toBe(false);
    expect(panelEl.style.maxHeight).toBe("");
  });
  it("opens above its button when there is no room below but enough above", () => {
    const { buttonEl, panelEl } = scene({ left: 0, top: 0, width: 1200, height: 600 }, { left: 900, top: 500, width: 44, height: 44 }, { width: 300, height: 260 });
    placePanel(panelEl, buttonEl);
    expect(panelEl.classList.contains("flip-up")).toBe(true);
    expect(panelEl.getBoundingClientRect().top).toBeGreaterThanOrEqual(8);
  });
  it("scrolls inside a panel that fits on neither side, so every option stays reachable", () => {
    const { buttonEl, panelEl } = scene({ left: 0, top: 0, width: 1200, height: 300 }, { left: 900, top: 20, width: 44, height: 44 }, { width: 300, height: 400 });
    placePanel(panelEl, buttonEl);
    const r = panelEl.getBoundingClientRect();
    expect(panelEl.style.overflowY).toBe("auto");
    expect(r.bottom).toBeLessThanOrEqual(292);
  });
  it("places a panel again from scratch: a former shift or flip does not stick", () => {
    const pane = { left: 100, top: 0, width: 420, height: 800 }, button = { left: 112, top: 80, width: 36, height: 36 };
    const { buttonEl, panelEl } = scene(pane, button, { width: 300, height: 260 });
    placePanel(panelEl, buttonEl);
    expect(panelEl.style.translate).not.toBe("");
    Object.assign(pane, { left: 0, width: 1200 }); Object.assign(button, { left: 900 }); // the splitter made the pane wide
    placePanel(panelEl, buttonEl);
    expect(panelEl.style.translate).toBe("");
  });
});

describe("Popover", () => {
  let host: HTMLDivElement; let root: Root;
  beforeEach(() => { vi.stubGlobal("innerWidth", 1400); vi.stubGlobal("innerHeight", 900); host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  it("places its panel on opening and keeps every option of the panel in it", async () => {
    // every element measures as the narrow pane, except the panel, which overflows its left edge until it is shifted
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.classList.contains("om-pop-panel")) {
        const dx = Number.parseFloat(this.style.translate || "0") || 0;
        return rect({ left: -150 + dx, top: 130, width: 300, height: 200 });
      }
      if (this.tagName === "BUTTON") return rect({ left: 12, top: 80, width: 36, height: 36 });
      return rect({ left: 0, top: 0, width: 420, height: 800 });
    });
    await act(async () => { root.render(<div style={{ overflow: "hidden" }}><Popover title="Highlight in the PDF" label="Layers">{() => <ul><li>A</li><li>B</li><li>C</li></ul>}</Popover></div>); });
    await act(async () => { host.querySelector("button")!.click(); });
    const panel = host.querySelector<HTMLElement>(".om-pop-panel")!;
    expect(panel.getBoundingClientRect().left).toBeGreaterThanOrEqual(8);
    expect(panel.querySelectorAll("li")).toHaveLength(3);
    expect(host.querySelector("button")!.getAttribute("aria-expanded")).toBe("true");
  });
});
