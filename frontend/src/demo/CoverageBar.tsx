import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import { Popover } from "./Popover";
import { NAV_SINGULAR, buckets, describeCell, summarize, summarizeCell, type Coverage, type Layers, type NavKind, type PageStats } from "./coverage";
import "./definition-extraction.css"; // the popover
import "./coverage.css";

// The Document View's additions, each kept where the reader already looks: a few figures above the workspace that also lead through
// the document, two quiet buttons in the PDF toolbar (page thumbnails, highlight layers) and, once rules were extracted, a slim bar
// under the page that shows where they are. All of it reads stored data only.

// ── figures that lead through the document ──────────────────────────────────────────────────────────────────────────────

export interface Insight {
  kind: NavKind;
  label: string;
  /** The figure; null while it is not known yet. */
  value: number | null;
  /** A short second line (what is still open, or how to get the figure). */
  detail: string;
  tone?: "warn";
  /** How many stops the navigation has (null: not loaded yet) and which one the reader is on (1-based, 0: on none). */
  stops: number | null;
  current: number;
  /** True while the stops are still being loaded (the definitions). */
  loading?: boolean;
}

/** `end`: the next step of the workflow. */
export function DocumentInsights({ items, active, onStep, end }: { items: Insight[]; active: NavKind | null; onStep: (kind: NavKind, direction: 1 | -1) => void; end?: ReactNode }) {
  return (
    <section className="insights" aria-label="Document overview">
      {items.map((it) => {
        const on = active === it.kind && it.current > 0;
        const empty = it.value === 0 || it.stops === 0;
        const what = NAV_SINGULAR[it.kind];
        return (
          <div key={it.kind} className={`insight${on ? " active" : ""}${it.tone && it.value ? ` tone-${it.tone}` : ""}${empty ? " empty" : ""}`}>
            <button type="button" className="insight-main" disabled={empty} onClick={() => onStep(it.kind, 1)}
                    title={empty ? undefined : `Go to the next ${what}`} aria-label={`${it.value ?? ""} ${it.label}. ${it.detail}${empty ? "" : `. Go to the next ${what}`}`}>
              <strong>{it.value ?? "–"}</strong>
              <span className="insight-text"><span>{it.label}</span><small>{it.loading ? "Loading…" : it.detail}</small></span>
              {!empty && !on && <span className="insight-go" aria-hidden="true"><Icon name="chevron-right" size={16} /></span>}
            </button>
            {on && (
              <div className="insight-nav" role="group" aria-label={`Go through the ${it.label.toLowerCase()}`}>
                <button type="button" onClick={() => onStep(it.kind, -1)} aria-label={`Previous ${what}`} title={`Previous ${what}`}><Icon name="chevron-left" size={16} /></button>
                <span aria-live="polite">{it.current} / {it.stops}</span>
                <button type="button" onClick={() => onStep(it.kind, 1)} aria-label={`Next ${what}`} title={`Next ${what}`}><Icon name="chevron-right" size={16} /></button>
              </div>
            )}
          </div>
        );
      })}
      {end && <div className="insights-end">{end}</div>}
    </section>
  );
}

// ── the PDF toolbar's own additions ─────────────────────────────────────────────────────────────────────────────────────

interface ToolsProps {
  minimap: boolean;
  onMinimap: (open: boolean) => void;
  layers: Layers;
  onLayers: (layers: Layers) => void;
  /** Which layers can be offered at all: rules only once they were extracted, definitions only for a processed document. */
  offer: { rules: boolean; definitions: boolean; warnings: number };
}

export function PdfTools({ minimap, onMinimap, layers, onLayers, offer }: ToolsProps) {
  const rows: Array<{ key: keyof Layers; name: string; hint: string; off: string | null }> = [
    ...(offer.rules ? [{ key: "rules" as const, name: "Extracted rules", hint: "Every passage an extracted rule cites, in its review colour", off: null }] : []),
    ...(offer.definitions ? [{ key: "definitions" as const, name: "Definitions", hint: "Passages that define a term", off: null }] : []),
    { key: "warnings", name: "Flagged passages", hint: "Passages the parser was unsure about: worth a check, not confirmed errors", off: offer.warnings ? null : "The parser flagged no passage in this document" },
  ];
  const on = rows.filter((r) => layers[r.key] && !r.off).length;
  return (
    <>
      <span className="pdf-tools-sep" aria-hidden="true" />
      <button type="button" aria-pressed={minimap} aria-label="Page thumbnails" title={minimap ? "Hide the page thumbnails" : "Show the page thumbnails"} onClick={() => onMinimap(!minimap)}>
        <Icon name="sidebar" size={18} />
      </button>
      <Popover className="pdf-layers" buttonClassName={on ? "on" : ""} align="end" title="Highlight in the PDF"
               label={<><Icon name="layers" size={18} />{on > 0 && <span className="tb-badge" aria-hidden="true">{on}</span>}</>}>
        {() => (
          <div className="cov-layers">
            <p className="cov-layers-title">Highlight in the PDF</p>
            <p className="cov-layers-lead">The selected passage is always highlighted. Add more:</p>
            <ul aria-label="Highlight layers">
              {rows.map((r) => (
                <li key={r.key}>
                  <label className={r.off ? "off" : undefined}>
                    <input type="checkbox" checked={layers[r.key] && !r.off} disabled={!!r.off} onChange={(e) => onLayers({ ...layers, [r.key]: e.target.checked })} />
                    <span><strong>{r.name}</strong><small>{r.off ?? r.hint}</small></span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
        )}
      </Popover>
    </>
  );
}

// ── where the extracted rules are: a slim bar under the page ────────────────────────────────────────────────────────────

/** The page of a cell worth going to: the first one with rules or an incomplete extraction, else its first page. */
function target(stats: PageStats[]): number {
  return (stats.find((s) => s.rules.total > 0 || s.extraction === "incomplete") ?? stats[0]).page;
}

function Cell({ stats }: { stats: PageStats[] }) {
  const c = summarizeCell(stats);
  const total = c.segments.accepted + c.segments.pending + c.segments.rejected + c.segments.unreviewed;
  return (
    <span className={`hm-fill ${total > 0 ? "has-rules" : `ex-${c.extraction}`}${c.incomplete ? " incomplete" : ""}`}>
      {total > 0 && (["accepted", "unreviewed", "rejected", "pending"] as const).map((k) => c.segments[k] > 0 && <i key={k} className={`seg ${k}`} style={{ flexGrow: c.segments[k] }} />)}
    </span>
  );
}

function Legend({ coverage }: { coverage: Coverage }) {
  return (
    <div className="cov-legend">
      <p className="cov-summary">{summarize(coverage)}</p>
      <ul>
        <li><i className="sw seg accepted" />Accepted</li>
        <li><i className="sw seg pending" />Pending review</li>
        <li><i className="sw seg rejected" />Rejected</li>
        <li><i className="sw seg unreviewed" />Extracted, no decision stored</li>
        <li><i className="sw ex-processed" />Processed, no rule on the page</li>
        {coverage.pages.some((p) => p.extraction === "outside") && <li><i className="sw ex-outside" />Not processed (outside the selected provisions)</li>}
        {coverage.pages.some((p) => p.extraction === "unknown") && <li><i className="sw ex-unknown" />No rule on the page (which parts were processed is not recorded)</li>}
        <li><i className="sw incomplete" />Extraction incomplete: rules may be missing</li>
      </ul>
      <p className="cov-note">The bar shows where extracted rules cite the text. It does not confirm that every requirement was found or that a rule is correct: that is what the review decides.</p>
      <p className="cov-note">A page without rules is not a gap: many passages state no requirement. Only a failed or partial extraction is marked as an issue.</p>
    </div>
  );
}

export function CoverageBar({ coverage, page, onPage }: { coverage: Coverage; page: number; onPage: (page: number) => void }) {
  const total = coverage.pages.length;
  const cells = buckets(total);
  const [hover, setHover] = useState<number | null>(null);
  const [focus, setFocus] = useState<number | null>(null);
  const row = useRef<HTMLDivElement>(null);
  const current = Math.max(0, cells.findIndex((b) => page >= b.from && page <= b.to));
  const active = focus ?? current;
  if (!total) return null;
  const move = (e: KeyboardEvent<HTMLDivElement>) => {
    const next = e.key === "ArrowRight" ? active + 1 : e.key === "ArrowLeft" ? active - 1 : e.key === "Home" ? 0 : e.key === "End" ? cells.length - 1 : null;
    if (next === null) return;
    e.preventDefault();
    const i = Math.min(cells.length - 1, Math.max(0, next));
    setFocus(i);
    row.current?.querySelectorAll<HTMLElement>(".hm-cell")[i]?.focus();
  };
  const statsOf = (i: number) => coverage.pages.slice(cells[i].from - 1, cells[i].to);
  // the line above the bar says what the pointer is on; at rest, the whole document. Nothing floats over the page.
  const line = hover !== null ? describeCell(statsOf(hover)) : summarize(coverage);
  return (
    <div className="covbar">
      <div className="covbar-head">
        <span className="covbar-label">Rule coverage</span>
        <span className={`covbar-line${hover !== null ? " pointed" : ""}`} title={line}>{line}</span>
        <Popover className="covbar-legend" buttonClassName="covbar-link" align="end" title="How to read the rule coverage" label="Legend">{() => <Legend coverage={coverage} />}</Popover>
      </div>
      <div className="hm-bar" onMouseLeave={() => setHover(null)}>
        <div className="hm-row" role="group" aria-label={`Rule coverage by page. ${summarize(coverage)}`} ref={row} onKeyDown={move}>
          {cells.map((b, i) => {
            const here = i === current;
            return (
              <button key={b.from} type="button" className={`hm-cell${here ? " current" : ""}`} tabIndex={i === active ? 0 : -1}
                      aria-label={describeCell(statsOf(i))} aria-current={here ? "page" : undefined}
                      onClick={() => onPage(target(statsOf(i)))} onMouseEnter={() => setHover(i)} onFocus={() => { setHover(i); setFocus(i); }} onBlur={() => setHover(null)}>
                <Cell stats={statsOf(i)} />
              </button>
            );
          })}
        </div>
        <i className="hm-now" style={{ left: `${((page - 0.5) / total) * 100}%` }} aria-hidden="true" />
      </div>
    </div>
  );
}
