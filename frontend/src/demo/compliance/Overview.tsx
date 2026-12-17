// The figures and charts of the Compliance Analysis workspace. Each one is a way into the result list: a tile filters by status,
// a donut segment does the same, a group bar narrows the list to that paragraph or object (a segment to one status in it). They
// count the rows of the report as the engine reported them; none of them is a compliance rate of the building.
import { useState, type KeyboardEvent } from "react";
import { Icon } from "../../components/Icon";
import type { ValidationStatus } from "../RuleValidationResults";
import { GROUP_LABEL, STATUS_META, STATUS_ORDER, fmt, plural, share, thresholdOf, thresholdScale, type Comparison, type Filter, type GroupDim, type GroupRow, type StatusCounts } from "./model";


// ── tiles ───────────────────────────────────────────────────────────────────────────────────────────────────────────

export interface Tile { key: Filter; label: string; value: number; detail: string }

/** The status tiles: the result filter of the workspace (the same `.insight` tiles as the Document View). */
export function ResultTiles({ tiles, active, onPick, compact = false }: { tiles: Tile[]; active: Filter; onPick: (key: Filter) => void; compact?: boolean }) {
  return (
    <section className={`insights cv-tiles${compact ? " compact" : ""}`} aria-label="Result figures">
      {tiles.map((t) => {
        const on = active === t.key;
        const empty = t.value === 0;
        return (
          <div key={t.key} className={`insight cv-tile cv-tile-${t.key}${on ? " active" : ""}${empty ? " empty" : ""}`}>
            <button type="button" className="insight-main" aria-pressed={on} disabled={empty && !on} onClick={() => onPick(t.key)}
                    aria-label={`${fmt(t.value)} ${t.label}. ${t.detail}. ${on ? "Shown" : "Show only these"}`}>
              <strong>{fmt(t.value)}</strong>
              <span className="insight-text"><span>{t.label}</span><small>{t.detail}</small></span>
              {!empty && !on && <span className="insight-go" aria-hidden="true"><Icon name="filter" size={15} /></span>}
            </button>
          </div>
        );
      })}
    </section>
  );
}

// ── donut ───────────────────────────────────────────────────────────────────────────────────────────────────────────

const R = 42, STROKE = 12, C = 2 * Math.PI * R, GAP = 1.6;

const activate = (fn: () => void) => (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(); } };

/** The distribution of the results over the statuses; a segment filters the list (again: shows all). */
export function StatusDonut({ counts, total, unit, active, onPick }: { counts: StatusCounts; total: number; unit: string; active: Filter; onPick: (key: Filter) => void }) {
  const parts = STATUS_ORDER.filter((s) => counts[s] > 0);
  let offset = 0;
  return (
    <figure className="cv-donut" aria-label={`Result distribution of ${fmt(total)} ${unit}`}>
      <svg viewBox="0 0 100 100" role="group" aria-label="Results by status">
        <circle className="cv-donut-ground" cx="50" cy="50" r={R} strokeWidth={STROKE} />
        {parts.map((s) => {
          const len = (counts[s] / total) * C;
          const gap = parts.length > 1 ? Math.min(GAP, len / 2) : 0;
          const seg = (
            <circle key={s} className={`cv-seg cv-${s}${active === s ? " on" : ""}${active !== "all" && active !== s ? " dim" : ""}`}
                    cx="50" cy="50" r={R} strokeWidth={STROKE} strokeDasharray={`${Math.max(len - gap, 0.01)} ${C}`} strokeDashoffset={-offset}
                    transform="rotate(-90 50 50)" role="button" tabIndex={0}
                    aria-label={`${STATUS_META[s].label}: ${plural(counts[s], unit.replace(/s$/, ""), unit)}, ${share(counts[s], total)}. ${active === s ? "Show all" : "Show only these"}`}
                    onClick={() => onPick(active === s ? "all" : s)} onKeyDown={activate(() => onPick(active === s ? "all" : s))}>
              <title>{`${STATUS_META[s].label}: ${fmt(counts[s])} (${share(counts[s], total)})`}</title>
            </circle>
          );
          offset += len;
          return seg;
        })}
      </svg>
      <figcaption className="cv-donut-center" aria-hidden="true"><strong>{fmt(total)}</strong><span>{unit}</span></figcaption>
    </figure>
  );
}

// ── group bars ──────────────────────────────────────────────────────────────────────────────────────────────────────

const SHOWN = 6;

export interface Facet { dim: GroupDim; key: string }

/** One stacked bar per group (paragraph, object type, object); the label narrows the list to the group, a segment to one status. */
export function GroupBars({ dims, dim, onDim, rows, unit, facet, onFacet }: {
  dims: GroupDim[]; dim: GroupDim; onDim: (dim: GroupDim) => void; rows: GroupRow[]; unit: string;
  facet: Facet | null; onFacet: (facet: Facet | null, status?: ValidationStatus) => void;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, SHOWN);
  return (
    <div className="cv-groups">
      <div className="cv-groups-head">
        <h3 className="cv-eyebrow" id="cv-groups-title">By {GROUP_LABEL[dim].toLowerCase()}</h3>
        {dims.length > 1 && (
          <div className="cv-seg-ctl" role="group" aria-label="Group the results by">
            {dims.map((d) => <button key={d} type="button" aria-pressed={d === dim} className={d === dim ? "on" : undefined} onClick={() => { setAll(false); onDim(d); }}>{GROUP_LABEL[d]}</button>)}
          </div>
        )}
      </div>
      <ul className="cv-bars" aria-labelledby="cv-groups-title">
        {shown.map((g) => {
          const on = facet?.dim === dim && facet.key === g.key;
          return (
            <li key={g.key} className={on ? "on" : undefined}>
              <div className="cv-bar-head">
                <button type="button" className="cv-bar-label" aria-pressed={on} title={on ? "Show all groups again" : `Show only ${g.key}`}
                        onClick={() => onFacet(on ? null : { dim, key: g.key })}>{g.key}</button>
                <span className="cv-bar-figures">
                  {g.counts.fail > 0 && <span className="cv-fig cv-fail" title="Non-compliant">{fmt(g.counts.fail)} ×</span>}
                  {g.counts.needs_data > 0 && <span className="cv-fig cv-needs_data" title="Needs review">{fmt(g.counts.needs_data)} ?</span>}
                  <span className="cv-fig-total">{plural(g.total, unit.replace(/s$/, ""), unit)}</span>
                </span>
              </div>
              <div className="cv-bar" role="group" aria-label={`${g.key}: ${STATUS_ORDER.filter((s) => g.counts[s]).map((s) => `${g.counts[s]} ${STATUS_META[s].label.toLowerCase()}`).join(", ")}`}>
                {STATUS_ORDER.filter((s) => g.counts[s] > 0).map((s) => (
                  <button key={s} type="button" className={`cv-bar-seg cv-${s}`} style={{ flexGrow: g.counts[s] }}
                          aria-label={`${g.key}: show the ${g.counts[s]} ${STATUS_META[s].label.toLowerCase()}`}
                          title={`${STATUS_META[s].label}: ${g.counts[s]} of ${g.total}`} onClick={() => onFacet({ dim, key: g.key }, s)} />
                ))}
              </div>
            </li>
          );
        })}
      </ul>
      {rows.length > SHOWN && (
        <button type="button" className="cv-more" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${fmt(rows.length)} groups`}<span className={all ? "cv-flip" : undefined} aria-hidden="true"><Icon name="chevron-down" size={14} /></span>
        </button>
      )}
    </div>
  );
}

// ── threshold ───────────────────────────────────────────────────────────────────────────────────────────────────────

const OP_WORD: Record<string, string> = { "≤": "at most", "<": "below", "≥": "at least", ">": "above" };

/** The actual value against the required limit, for an ordering comparison of exact numbers in one unit only. The colour is the
 *  engine's outcome of the comparison; the bar never decides or recolours a result. */
export function ThresholdBar({ comparison }: { comparison: Comparison }) {
  const t = thresholdOf(comparison.required, comparison.actual);
  if (!t || (comparison.tone !== "ok" && comparison.tone !== "bad")) return null;
  const { limitPct, actualPct } = thresholdScale(t);
  const upper = t.op === "≤" || t.op === "<";
  return (
    <figure className={`cv-threshold tone-${comparison.tone}`} aria-label={`Threshold comparison: required ${OP_WORD[t.op]} ${t.limitText}, actual ${t.actualText}`}>
      <div className="cv-threshold-track">
        {/* the allowed side of the limit, lightly shaded */}
        <span className="cv-threshold-allowed" style={upper ? { left: 0, width: `${limitPct}%` } : { left: `${limitPct}%`, right: 0 }} />
        <span className="cv-threshold-fill" style={{ width: `${actualPct}%` }} />
        <span className="cv-threshold-limit" style={{ left: `${limitPct}%` }} />
      </div>
      <figcaption className="cv-threshold-legend">
        <span>Limit <strong>{t.op} {t.limitText}</strong></span>
        <span>Actual <strong className="cv-threshold-actual">{t.actualText}</strong></span>
        {comparison.shortfall && <span className={comparison.shortfall.fails ? "cv-gap-bad" : "cv-gap"}>{comparison.shortfall.text.charAt(0).toUpperCase() + comparison.shortfall.text.slice(1)}</span>}
      </figcaption>
    </figure>
  );
}
