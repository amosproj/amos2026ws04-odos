// The right side of the Compliance Analysis workspace: one result, read top-down. What was checked (rule and legal place), on
// what (the twin object), what was required and what the twin has, the engine's verdict with its reason, where it comes from
// (links into the workflow), and the engine's own evidence below. Only what the report and the engine's explanation hold.
import { useState, type ReactNode } from "react";
import { Icon } from "../../components/Icon";
import type { ValidationFinding } from "../RuleValidationResults";
import { ThresholdBar } from "./Overview";
import { STATUS_META, agreesWith, type Comparison, type ResultItem, type RowInfo } from "./model";

/** Text clamped to a few lines, with a toggle when it is long. */
export function Clamped({ text, lines = 4 }: { text: string; lines?: number }) {
  const [open, setOpen] = useState(false);
  const long = text.length > lines * 55;
  return (
    <>
      <div className={`vr-clamp${long && !open ? " vr-clamped" : ""}`} style={long && !open ? { WebkitLineClamp: lines } : undefined}>{text}</div>
      {long && <button type="button" className="vr-clamp-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Show less" : "Show more"}</button>}
    </>
  );
}

export function StatusPill({ status }: { status: ResultItem["status"] }) {
  return <span className={`cv-pill cv-${status}`}><span className="cv-pill-sym" aria-hidden="true">{STATUS_META[status].symbol}</span>{STATUS_META[status].label}</span>;
}

export interface DetailLinks {
  /** Legal JSON elements of the finding that the Document View can show */
  provisions: { id: string; label: string }[];
  /** the rule in Rule Extraction, when it is one of the document's extracted rules */
  rule: string | null;
  /** SHACL: the twin entities the rule matched, in the Digital Twin Explorer */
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
  /** SHACL / samples: their technical details */
  technical?: ReactNode;
  review: ReactNode;
}

const pad = (n: number, width: number) => String(n).padStart(width, "0");

export function ResultDetail({ item, info, position, count, unitSingular, onStep, comparison, links, onOpenProvision, onOpenRule, onOpenTwin, evidence, technical, review }: DetailProps) {
  const f: ValidationFinding | undefined = item.finding;
  const width = String(count).length;
  const title = f?.title ?? item.requirement;
  const place = info?.place?.label ?? item.citation;
  const ruleId = f?.ruleId ?? item.id;
  const objectName = info?.objectName ?? f?.provenance?.focusNodeIri ?? null;
  const targets = f?.provenance?.targetCount ?? null;
  const shacl = !!item.findings; // a SHACL row stands for one rule and all twin entities it checked
  const requirementText = f ? (f.expected && f.expected !== title ? f.expected : null) : item.requirement !== title ? item.requirement : null;
  const observed = !f ? `${item.property}: ${item.value}` : shacl && item.value !== "—" ? item.value : null;
  const hasLinks = links.provisions.length > 0 || links.rule || links.twin;
  const consistent = !comparison || agreesWith(comparison, item.status);
  return (
    <article className="cv-detail" aria-label={`${STATUS_META[item.status].label}: ${title}`}>
      <div className="cv-detail-top">
        <StatusPill status={item.status} />
        <span className="cv-counter" aria-live="polite">{position > 0 ? <>{unitSingular} {pad(position, width)} / {pad(count, width)}</> : "Not in this list"}</span>
        <span className="cv-arrows">
          <button type="button" className="om-icon-btn" disabled={position <= 1} onClick={() => onStep(-1)} aria-label="Previous result" title="Previous result (↑)"><Icon name="chevron-left" size={18} /></button>
          <button type="button" className="om-icon-btn" disabled={position < 1 || position >= count} onClick={() => onStep(1)} aria-label="Next result" title="Next result (↓)"><Icon name="chevron-right" size={18} /></button>
        </span>
      </div>

      {/* the whole title: it is the rule text, the reader should not have to unfold it */}
      <h2 className={`cv-title${title.length > 180 ? " cv-title-long" : ""}`}>{title}</h2>
      <p className="cv-ref">{[place, f ? `rule ${ruleId}` : item.id].filter(Boolean).join(" · ")}</p>

      <dl className="cv-facts">
        <div>
          <dt>Evaluated object</dt>
          <dd>
            {shacl ? <strong>{targets ? `${targets} twin entities checked` : `${item.findings!.length} twin ${item.findings!.length === 1 ? "finding" : "findings"}`}</strong>
              : <strong>{objectName ?? item.property}</strong>}
            {!shacl && info?.objectType && <span className="cv-type">{info.objectType}</span>}
            {!shacl && f?.provenance?.focusNodeIri && f.provenance.focusNodeIri !== objectName && <code>{f.provenance.focusNodeIri}</code>}
          </dd>
        </div>
        {(info?.place?.label || f?.citation) && (
          <div><dt>Provision</dt><dd>{info?.place?.label ?? f?.citation}</dd></div>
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
          {observed && <div className="cv-card cv-card-text"><small>{f ? "Observed" : "Twin value (sample)"}</small><strong>{observed}</strong></div>}
        </div>
      ) : null}

      <div className={`cv-assessment cv-${item.status}`}>
        <span className="cv-assessment-sym" aria-hidden="true">{STATUS_META[item.status].symbol}</span>
        <div><strong>{STATUS_META[item.status].label}</strong><p>{info?.explanation || item.explanation}</p></div>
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
                <Icon name="check-square" size={16} /><span>Extracted rule<small>{links.rule} · in Rule Extraction</small></span><Icon name="chevron-right" size={14} /></button></li>
            )}
            {links.twin && (
              <li><button type="button" className="cv-link" disabled={links.twin.busy} onClick={onOpenTwin}>
                <Icon name="cube" size={16} /><span>{links.twin.busy ? "Loading the twin…" : "Digital twin entities"}<small>{links.twin.count} matched entities · in the Digital Twin Explorer</small></span><Icon name="chevron-right" size={14} /></button></li>
            )}
          </ul>
        </section>
      )}

      {technical}
      {review}
    </article>
  );
}
