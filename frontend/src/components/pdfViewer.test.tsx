// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PdfViewer } from "./PdfViewer";
import { box } from "../testing";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const fake = vi.hoisted(() => ({
  render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
  getPage: vi.fn(), destroy: vi.fn(),
}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({ promise: Promise.resolve({ numPages: 2, getPage: fake.getPage }), destroy: fake.destroy }),
}));
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "worker.js" }));
let resize: ResizeObserverCallback;
let root: Root;
let host: HTMLDivElement;
let scroll: ReturnType<typeof vi.fn>;
let scrollDescriptor: PropertyDescriptor | undefined;
const onPageChange = vi.fn();
const show = async (highlights = [box(1, 10, 500, 60, 450)], page = 1) => {
  await act(async () => { root.render(<PdfViewer url="test.pdf" page={page} onPageChange={onPageChange} highlights={highlights} />); });
};
const measure = async (width: number, height = 400) => {
  await act(async () => {
    resize([{ contentRect: { width, height } } as ResizeObserverEntry], {} as ResizeObserver);
    await vi.advanceTimersByTimeAsync(100);
  });
};
describe("PDF viewport stability", () => {
  beforeEach(() => {
    vi.useFakeTimers(); vi.clearAllMocks();
    fake.getPage.mockImplementation(async () => ({
      getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale }),
      render: fake.render,
    }));
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: ResizeObserverCallback) { resize = callback; }
      observe() {} disconnect() {}
    });
    scrollDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollTo");
    scroll = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, writable: true, value: scroll });
    host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  });
  afterEach(async () => {
    await act(async () => root.unmount()); host.remove();
    if (scrollDescriptor) Object.defineProperty(HTMLElement.prototype, "scrollTo", scrollDescriptor);
    else Reflect.deleteProperty(HTMLElement.prototype, "scrollTo");
    vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks();
  });
  it("does not repaint for height changes or subpixel changes within the same pixel", async () => {
    await show(); await measure(600.1);
    const count = fake.render.mock.calls.length;
    await measure(600.9, 250); await measure(600.2, 600);
    expect(fake.render).toHaveBeenCalledTimes(count);
  });
  it("ignores hidden zero-width measurements", async () => {
    await show(); await measure(600);
    const count = fake.render.mock.calls.length;
    await measure(0); await measure(600);
    expect(fake.render).toHaveBeenCalledTimes(count);
  });
  it("still renders once for a settled real panel resize", async () => {
    await show(); await measure(600);
    const count = fake.render.mock.calls.length;
    await measure(700);
    expect(fake.render).toHaveBeenCalledTimes(count + 1);
    expect(host.querySelector("canvas")!.style.width).toBe("676px");
  });
  it("does not restart scrolling when identical highlights are recreated", async () => {
    await show(); await measure(600);
    const count = scroll.mock.calls.length;
    expect(count).toBeGreaterThan(0);
    await show(); await show();
    expect(scroll).toHaveBeenCalledTimes(count);
  });
  it("still scrolls when the source passage moves", async () => {
    await show(); await measure(600);
    const count = scroll.mock.calls.length;
    await show([box(1, 10, 300, 60, 250)]);
    expect(scroll).toHaveBeenCalledTimes(count + 1);
  });
  it("keeps zoom and page navigation working", async () => {
    await show(); await measure(600);
    const count = fake.render.mock.calls.length;
    await act(async () => { host.querySelector<HTMLButtonElement>('[aria-label="Zoom in"]')!.click(); });
    expect(fake.render).toHaveBeenCalledTimes(count + 1);
    expect(host.textContent).toContain("125%");
    await show([], 2);
    expect(fake.getPage).toHaveBeenLastCalledWith(2);
  });
});
