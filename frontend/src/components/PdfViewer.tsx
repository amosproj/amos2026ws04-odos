import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { rectsOnPage, type Rect } from "../structure";
import { Icon } from "./Icon";
import type { Provenance } from "../types";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/** A set of boxes drawn together. `tone` is what the passage means (a semantic colour), `status` the review state of its rule (the
 *  outline): two separate layers. `edited` adds a blue secondary mark; `approximate` draws a dashed box. */
export interface HighlightGroup {
  boxes: Provenance[];
  tone?: string;
  status?: "accepted" | "pending" | "rejected";
  edited?: boolean;
  approximate?: boolean;
  /** The passage the reviewer just navigated to (a part of the rule): drawn with a focus ring. */
  focus?: boolean;
  /** A parser warning: drawn as a dotted, hatched box so that it is never mistaken for a rule or the selected passage. */
  warning?: boolean;
  /** Part of a highlight layer rather than of what the reader navigated to: drawn, but never scrolled to. */
  ambient?: boolean;
  title?: string;
}

/** What the page sidebar is given: the opened document, its page count and the page on screen. */
export interface SidebarContext { pdf: pdfjs.PDFDocumentProxy | null; pages: number; page: number }

interface Props {
  url: string;
  page: number;
  onPageChange: (page: number) => void;
  highlights: Provenance[]; // only those on `page` are drawn
  approximate?: boolean; // the box covers a whole Docling item that holds more than this element
  /** Several differently styled highlights; when given, `highlights` is not drawn. */
  groups?: HighlightGroup[];
  /** Optional page sidebar (the minimap) beside the page; it shares this viewer's opened document. Return null to leave it closed. */
  sidebar?: (ctx: SidebarContext) => ReactNode;
  /** Optional controls in the toolbar: after the page controls (`toolbarStart`) and at its end, after the zoom (`toolbarEnd`). */
  toolbarStart?: ReactNode;
  toolbarEnd?: ReactNode;
  /** Optional strip below the page (the document's coverage). */
  footer?: ReactNode;
}

export function PdfViewer({ url, page, onPageChange, highlights, approximate = false, groups, sidebar, toolbarStart, toolbarEnd, footer }: Props) {
  const [pdf, setPdf] = useState<pdfjs.PDFDocumentProxy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [size, setSize] = useState<{ w: number; h: number; scale: number } | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(600);
  const [rendered, setRendered] = useState(0); // page whose pixels are currently on the canvas

  useEffect(() => {
    let dead = false;
    const task = pdfjs.getDocument({ url });
    task.promise.then((d) => { if (!dead) setPdf(d); }, (e: Error) => { if (!dead) setError(e.message); });
    return () => { dead = true; void task.destroy(); };
  }, [url]);

  useEffect(() => {
    if (!wrap.current) return;
    // the first measurement at once; later ones (a panel being dragged wider or narrower) once they settle, so that the
    // page is not rendered again for every pixel
    let timer: number | undefined;
    let first = true;
    let measuredWidth = 0;
    const ro = new ResizeObserver((entries) => {
      // Height-only notifications and fractional layout jitter must not clear and repaint the canvas.
      // Ignore a hidden panel's zero width until it becomes measurable again.
      const w = Math.floor(entries[0].contentRect.width);
      if (w <= 0 || w === measuredWidth) return;
      measuredWidth = w;
      if (first) { first = false; setWidth(w); return; }
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setWidth(w), 90);
    });
    ro.observe(wrap.current);
    return () => { window.clearTimeout(timer); ro.disconnect(); };
  }, []);

  const pages = pdf?.numPages ?? 0;
  const pageNo = Math.min(Math.max(page, 1), Math.max(pages, 1));

  useEffect(() => {
    if (!pdf || !canvas.current) return;
    let cancelled = false;
    let task: pdfjs.RenderTask | undefined;
    void pdf.getPage(pageNo).then((p) => {
      if (cancelled || !canvas.current) return;
      const base = p.getViewport({ scale: 1 });
      const scale = Math.max(0.3, ((width - 24) / base.width) * zoom);
      const dpr = window.devicePixelRatio || 1;
      const vp = p.getViewport({ scale: scale * dpr });
      const c = canvas.current;
      c.width = Math.floor(vp.width);
      c.height = Math.floor(vp.height);
      c.style.width = `${base.width * scale}px`;
      c.style.height = `${base.height * scale}px`;
      setSize({ w: base.width * scale, h: base.height * scale, scale });
      task = p.render({ canvas: c, viewport: vp });
      task.promise.then(() => { if (!cancelled) setRendered(pageNo); }, () => undefined); // cancelled renders reject
      // keep the base page height in points for bbox conversion
      pageHeight.current = base.height;
    });
    return () => { cancelled = true; task?.cancel(); };
  }, [pdf, pageNo, width, zoom]);

  const pageHeight = useRef(0);
  const drawn: Array<{ rect: Rect; group: HighlightGroup }> = useMemo(() => {
    if (!size || rendered !== pageNo) return []; // never draw boxes over a stale page image
    const all: HighlightGroup[] = groups ?? [{ boxes: highlights, approximate }];
    return all.flatMap((group) => rectsOnPage(group.boxes, pageNo, pageHeight.current, size.scale).map((rect) => ({ rect, group })));
  }, [groups, highlights, approximate, pageNo, size, rendered]);
  const focused = drawn.filter((d) => !d.group.ambient); // layers never move the page; only what was navigated to does
  const highlightTop = focused.length ? Math.min(...focused.map((d) => d.rect.top)) : null;

  // another page starts at its top (a highlight on it then scrolls into view, below)
  useEffect(() => { wrap.current?.scrollTo?.({ top: 0 }); }, [pageNo]);
  useEffect(() => {
    if (highlightTop !== null && wrap.current) {
      wrap.current.scrollTo({ top: Math.max(0, highlightTop - 120), behavior: "smooth" });
    }
    // Review/polling updates may recreate identical highlight arrays. Only navigation or changed geometry should scroll.
  }, [pageNo, highlightTop]);

  if (error) return <div className="alert error">Could not display the PDF: {error}</div>;

  return (
    <div className="pdf">
      {/* groups that wrap as a whole when the panel is narrow: page controls and the start slot, then zoom with the end slot */}
      <div className="pdf-toolbar">
        <div className="pdf-tb-group" role="group" aria-label="Pages">
          <button onClick={() => onPageChange(pageNo - 1)} disabled={pageNo <= 1} aria-label="Previous page"><Icon name="chevron-left" size={20} /></button>
          <label className="pageinput">
            Page
            <input type="number" min={1} max={pages || 1} value={pageNo} onChange={(e) => onPageChange(Number(e.target.value) || 1)} />
            <span>/ {pages || "…"}</span>
          </label>
          <button onClick={() => onPageChange(pageNo + 1)} disabled={pageNo >= pages} aria-label="Next page"><Icon name="chevron-right" size={20} /></button>
        </div>
        {toolbarStart}
        <div className="pdf-tb-trail">{/* zoom and the end slot stay together at the right, also on a row of their own */}
          <div className="pdf-tb-group" role="group" aria-label="Zoom">
            <button onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))} aria-label="Zoom out"><Icon name="minus" size={20} /></button>
            <span className="muted pdf-zoom">{Math.round(zoom * 100)}%</span>
            <button onClick={() => setZoom((z) => Math.min(3, z + 0.25))} aria-label="Zoom in"><Icon name="plus" size={20} /></button>
            <button onClick={() => setZoom(1)} disabled={zoom === 1} aria-label="Reset zoom to 100%" title="Fit the page to the panel width"><Icon name="fit" size={18} /></button>
          </div>
          {toolbarEnd && <div className="pdf-tb-group pdf-tb-end">{toolbarEnd}</div>}
        </div>
      </div>
      <div className="pdf-body">
        {sidebar?.({ pdf, pages, page: pageNo })}
        <div className="pdf-scroll" ref={wrap}>
          {!pdf && <p className="muted pad">Loading PDF…</p>}
          <div className="pdf-page" style={size ? { width: size.w, height: size.h } : undefined}>
            <canvas ref={canvas} />
            {drawn.map(({ rect: r, group: g }, i) => (
              <div key={i} className={`hl${g.approximate ? " approx" : ""}${g.tone ? ` tone-${g.tone}` : ""}${g.status ? ` st-${g.status}` : ""}${g.edited ? " edited" : ""}${g.focus ? " focus" : ""}${g.warning ? " lay-warning" : ""}`}
                   title={g.title ?? (g.approximate ? "Box of the whole source item; this element is only part of its text" : undefined)}
                   style={{ left: r.left - 2, top: r.top - 2, width: r.width + 4, height: r.height + 4 }} />
            ))}
          </div>
        </div>
      </div>
      {footer}
    </div>
  );
}
