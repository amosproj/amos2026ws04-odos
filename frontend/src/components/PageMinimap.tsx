import type * as pdfjs from "pdfjs-dist";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { describePage, reviewClass, type PageStats } from "../demo/coverage";

// The page strip beside the PDF: a thumbnail of every page, the page on screen marked, and what ODOS knows about each page as small
// chips. It is virtualized: only the rows in view (and a few around them) exist, and a thumbnail is drawn when its row appears and
// dropped when it leaves, so a document of hundreds of pages costs no more than one of ten. The opened document is the PDF viewer's own.

export const THUMB_W = 96;          // CSS px
const FOOT = 24;                    // the row's label line
const GAP = 8;
const OVERSCAN = 3;                 // rows rendered beyond the visible ones
const DEFAULT_RATIO = Math.SQRT2;   // A4 until the first page says otherwise

/** First and last row (0-based, inclusive) to render for a scroll position. */
export function visibleRows(scrollTop: number, viewport: number, rowHeight: number, rows: number, overscan = OVERSCAN): [number, number] {
  if (rows <= 0 || rowHeight <= 0) return [0, -1];
  const first = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
  const last = Math.min(rows - 1, Math.ceil((scrollTop + Math.max(viewport, rowHeight)) / rowHeight) + overscan);
  return [first, last];
}

/** One page's thumbnail, drawn once its row exists. A short pause first, so that scrolling quickly past rows draws nothing. */
function Thumb({ pdf, page, ratio }: { pdf: pdfjs.PDFDocumentProxy; page: number; ratio: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    let cancelled = false;
    let task: pdfjs.RenderTask | undefined;
    const timer = window.setTimeout(() => {
      void pdf.getPage(page).then((p) => {
        const c = canvas.current;
        if (cancelled || !c) return;
        const base = p.getViewport({ scale: 1 });
        const scale = THUMB_W / base.width;
        const dpr = window.devicePixelRatio || 1;
        const vp = p.getViewport({ scale: scale * dpr });
        c.width = Math.floor(vp.width);
        c.height = Math.floor(vp.height);
        c.style.width = `${THUMB_W}px`;
        c.style.height = `${base.height * scale}px`;
        task = p.render({ canvas: c, viewport: vp });
        task.promise.then(() => { if (!cancelled) setDrawn(true); }, () => undefined); // a cancelled render rejects
      }, () => undefined);
    }, 60);
    return () => { cancelled = true; window.clearTimeout(timer); task?.cancel(); };
  }, [pdf, page]);
  return <span className={`mm-thumb${drawn ? " drawn" : ""}`} style={{ width: THUMB_W, height: Math.round(THUMB_W * ratio) }}><canvas ref={canvas} aria-hidden="true" /></span>;
}

interface Props {
  pdf: pdfjs.PDFDocumentProxy | null;
  pages: number;
  page: number;
  onPage: (page: number) => void;
  /** Per page facts; absent while they are not known. */
  stats?: PageStats[] | null;
}

const CLASS_ICON = { pending: "clock", rejected: "x", accepted: "check", unreviewed: "file" } as const;

/** What a row shows besides the thumbnail: the page number and, where there is something to say, rule / definition / warning chips. */
function Chips({ s }: { s: PageStats }) {
  const cls = reviewClass(s);
  return (
    <span className="mm-chips">
      {s.extraction === "incomplete" && <span className="mm-chip incomplete" aria-label="Extraction incomplete"><Icon name="alert" size={11} /></span>}
      {cls && <span className={`mm-chip rules ${cls}`} aria-label={`${s.rules.total} extracted rule${s.rules.total === 1 ? "" : "s"}`}><Icon name={CLASS_ICON[cls]} size={11} />{s.rules.total}</span>}
      {s.definitions ? <span className="mm-chip def" aria-label={`${s.definitions} definition${s.definitions === 1 ? "" : "s"}`}><Icon name="book" size={11} />{s.definitions}</span> : null}
      {s.warnings > 0 && <span className="mm-chip warn" aria-label={`${s.warnings} parser warning${s.warnings === 1 ? "" : "s"}`}><Icon name="alert" size={11} />{s.warnings}</span>}
    </span>
  );
}

export function PageMinimap({ pdf, pages, page, onPage, stats }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [scroll, setScroll] = useState({ top: 0, height: 600 });
  const [ratio, setRatio] = useState(DEFAULT_RATIO);
  const rowHeight = Math.round(THUMB_W * ratio) + FOOT + GAP;

  // the shape of the pages comes from the first one; pages of another size are drawn at their own height inside the same row
  useEffect(() => {
    if (!pdf) return;
    let dead = false;
    void pdf.getPage(1).then((p) => { const v = p.getViewport({ scale: 1 }); if (!dead && v.width > 0) setRatio(v.height / v.width); }, () => undefined);
    return () => { dead = true; };
  }, [pdf]);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const read = () => setScroll({ top: el.scrollTop, height: el.clientHeight });
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // the page on screen stays in view: only this strip scrolls (never the window or the PDF)
  useEffect(() => {
    const el = box.current;
    if (!el || page < 1 || page > pages) return;
    const top = (page - 1) * rowHeight, bottom = top + rowHeight;
    if (top >= el.scrollTop && bottom <= el.scrollTop + el.clientHeight) return;
    const target = Math.max(0, top - Math.max(0, (el.clientHeight - rowHeight) / 2));
    if (typeof el.scrollTo === "function") el.scrollTo({ top: target }); else el.scrollTop = target;
  }, [page, pages, rowHeight]);

  const [first, last] = visibleRows(scroll.top, scroll.height, rowHeight, pages);
  const rows: number[] = [];
  for (let i = first; i <= last; i++) rows.push(i + 1);

  return (
    <nav className="mm" aria-label="Page overview">
      <div className="mm-scroll" ref={box} onScroll={(e) => setScroll({ top: e.currentTarget.scrollTop, height: e.currentTarget.clientHeight })}>
        <ol className="mm-list" style={{ height: pages * rowHeight }}>
          {rows.map((n) => {
            const s = stats?.[n - 1];
            return (
              <li key={n} className="mm-row" style={{ top: (n - 1) * rowHeight, height: rowHeight - GAP }}>
                <button type="button" className={`mm-item${n === page ? " current" : ""}${s?.extraction === "outside" ? " outside" : ""}`} aria-label={`Page ${n}`} aria-current={n === page ? "page" : undefined}
                        title={s ? [`Page ${n}`, ...describePage(s)].join("\n") : `Page ${n}`} onClick={() => onPage(n)}>
                  {pdf ? <Thumb pdf={pdf} page={n} ratio={ratio} /> : <span className="mm-thumb" style={{ width: THUMB_W, height: Math.round(THUMB_W * ratio) }} />}
                  <span className="mm-foot"><span className="mm-no">{n}</span>{s && <Chips s={s} />}</span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>
    </nav>
  );
}
