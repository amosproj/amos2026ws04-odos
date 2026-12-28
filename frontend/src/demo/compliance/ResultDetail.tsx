// The right side of the Compliance Analysis workspace: one result, read top-down. What was checked (rule and legal place), on
// what (the twin object), what was required and what the twin has, the engine's verdict with its reason, where it comes from
// (links into the workflow), and the engine's own evidence below. Only what the report and the engine's explanation hold.
import { useState, type ReactNode } from "react";
import { Icon } from "../../components/Icon";
import { ThresholdBar } from "./Overview";
import { POSSIBLE_VIOLATION, STATUS_META, agreesWith, fmt, plural, statusLabel, twinCounts, type Comparison, type ResultItem, type RowInfo } from "./model";

/** Text clamped to a few lines, with a toggle when it is long. */
export function Clamped({ text, lines = 4 }: { text: string; lines?: number }) {
  const [open, setOpen] = useState(false);
  const long = text.length > lines * 55;
  return (
    <>
      <div className={`cv-clamp${long && !open ? " cv-clamped" : ""}`} style={long && !open ? { WebkitLineClamp: lines } : undefined}>{text}</div>
      {long && <button type="button" className="cv-clamp-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Show less" : "Show more"}</button>}
    </>
  );
}

/** `possible`: undecided, but a shape that is not verified reported a violation. */
export function StatusPill({ status, possible = false }: { status: ResultItem["status"]; possible?: boolean }) {
  return <span className={`cv-pill cv-${status}`}><span className="cv-pill-sym" aria-hidden="true">{(possible ? POSSIBLE_VIOLATION : STATUS_META[status]).symbol}</span>{statusLabel(status, possible)}</span>;
}

export interface DetailLinks {
  /** Legal JSON elements of the finding that the Document View can show */
  provisions: { id: string; label: string }[];
  /** the rule in Rule Review, when it is one of the document's extracted rules */
  rule: string | null;
  /** SHACL: the twin objects the rule checked, in the Digital Twin Explorer */
  twin: { count: number; busy: boolean } | null;
}

export interface DetailProps {
  item: ResultItem;
  info: RowInfo | undefined;
  /** 1-based position in the visible list and its length */
  position: number;
  count: number;
  unitSingular: string;
  onStep: (direction: 1 | -1) => void;
  comparison: Comparison | null;
  links: DetailLinks;
  onOpenProvision: (id: string) => void;
  onOpenRule: (id: string) => void;
  onOpenTwin: () => void;
  /** the engine's evidence (RUML), below the assessment */
  evidence?: ReactNode;
  /** SHACL: its technical details */
  technical?: ReactNode;
  review: ReactNode;
}

export function ResultDetail({ item, info, position, count, unitSingular, onStep, comparison, links, onOpenProvision, onOpenRule, onOpenTwin, evidence, technical, review }: DetailProps) {
  const f = item.finding;
  const title = f.title;
  const place = info?.place?.label ?? item.citation;
  const ruleId = f.ruleId;
  const objectName = info?.objectName ?? f.provenance?.focusNodeIri ?? null;
  const counts = item.findings ? twinCounts(item.findings) : null; // a SHACL row stands for one rule and all twin objects it checked
  const shacl = counts !== null;
  const requirementText = f.expected && f.expected !== title ? f.expected : null;
  const observed = shacl ? item.observed : null;
  const hasLinks = links.provisions.length > 0 || links.rule || links.twin;
  const consistent = !comparison || agreesWith(comparison, item.status);
  return (
    <article className="cv-detail" aria-label={`${statusLabel(item.status, item.possibleViolation)}: ${title}`}>
      <div className="cv-detail-top">
        <StatusPill status={item.status} possible={item.possibleViolation} />
        <span className="cv-counter" aria-live="polite">{position > 0 ? <>{unitSingular} {fmt(position)} of {fmt(count)}</> : "Not in this list"}</span>
        <span className="cv-arrows">
          <button type="button" className="om-icon-btn" disabled={position <= 1} onClick={() => onStep(-1)} aria-label="Previous result" title="Previous result (↑)"><Icon name="chevron-left" size={18} /></button>
          <button type="button" className="om-icon-btn" disabled={position < 1 || position >= count} onClick={() => onStep(1)} aria-label="Next result" title="Next result (↓)"><Icon name="chevron-right" size={18} /></button>
        </span>
      </div>

      {/* the whole title: it is the rule text, the reader should not have to unfold it */}
      <h2 className={`cv-title${title.length > 180 ? " cv-title-long" : ""}`}>{title}</h2>
      <p className="cv-ref">{[place, `rule ${ruleId}`].filter(Boolean).join(" · ")}</p>

      <dl className="cv-facts">
        <div>
          <dt>{shacl ? "Twin objects" : "Evaluated object"}</dt>
          <dd>
            {counts ? <strong>{counts.checked === null ? "None: no shape was run" : counts.checked ? `${fmt(counts.checked)} checked${counts.failing ? ` · ${fmt(counts.failing)} ${counts.confirmed ? "non-compliant" : "possibly non-compliant"}` : ""}` : "None matched the shape"}</strong>
              : <strong>{objectName ?? "Not named by the engine"}</strong>}
            {!shacl && info?.objectType && <span className="cv-type">{info.objectType}</span>}
            {!shacl && f.provenance?.focusNodeIri && f.provenance.focusNodeIri !== objectName && <code>{f.provenance.focusNodeIri}</code>}
          </dd>
        </div>
        {(info?.place?.label || f.citation) && (
          <div><dt>Provision</dt><dd>{info?.place?.label ?? f.citation}</dd></div>
        )}
      </dl>

      {comparison ? (
        <>
          <div className="cv-cards">
            <div className="cv-card cv-required"><small>{comparison.kind === "requirement" ? (comparison.forbidden ? "Allowed" : "Required") : "Applies if"}</small><strong>{comparison.required}</strong>
              {comparison.forbidden && <span className="cv-forbidden">The rule forbids {comparison.forbidden}</span>}</div>
            <div className={`cv-card cv-actual tone-${consistent ? comparison.tone : "neutral"}`}><small>Actual · {comparison.label}</small><strong>{comparison.actual}</strong></div>
          </div>
          {comparison.kind === "requirement" && consistent && <ThresholdBar comparison={comparison} />}
        </>
      ) : (requirementText || observed) ? (
        <div className="cv-cards">
          {requirementText && <div className="cv-card cv-card-text"><small>Requirement</small><Clamped key={`r:${item.id}`} text={requirementText} /></div>}
          {observed && <div className="cv-card cv-card-text"><small>Observed</small><strong>{observed}</strong></div>}
        </div>
      ) : null}

      <div className={`cv-assessment cv-${item.status}`}>
        <span className="cv-assessment-sym" aria-hidden="true">{(item.possibleViolation ? POSSIBLE_VIOLATION : STATUS_META[item.status]).symbol}</span>
        <div><strong>{statusLabel(item.status, item.possibleViolation)}</strong><p>{info?.explanation || item.explanation}</p>
          {item.possibleViolation && <p>Not confirmed: the generated SHACL shape has not been verified against the rule text.</p>}</div>
      </div>

      {evidence}

      {hasLinks && (
        <section className="cv-links" aria-label="Source and evidence">
          <h3 className="cv-eyebrow">Source &amp; evidence</h3>
          <ul>
            {links.provisions.map((p) => (
              <li key={p.id}><button type="button" className="cv-link" onClick={() => onOpenProvision(p.id)}>
                <Icon name="file" size={16} /><span>Original provision<small>{p.label} · in the Document View</small></span><Icon name="chevron-right" size={14} /></button></li>
            ))}
            {links.rule && (
              <li><button type="button" className="cv-link" onClick={() => onOpenRule(links.rule!)}>
                <Icon name="check-square" size={16} /><span>Extracted rule<small>{links.rule} · in Rule Review</small></span><Icon name="chevron-right" size={14} /></button></li>
            )}
            {links.twin && (
              <li><button type="button" className="cv-link" disabled={links.twin.busy} onClick={onOpenTwin}>
                <Icon name="cube" size={16} /><span>{links.twin.busy ? "Loading the twin…" : "Digital twin objects"}<small>{plural(links.twin.count, "checked object")} · in the Digital Twin Explorer</small></span><Icon name="chevron-right" size={14} /></button></li>
            )}
          </ul>
        </section>
      )}

      {technical}
      {review}
    </article>
  );
}
