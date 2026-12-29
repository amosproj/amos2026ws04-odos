// The Compliance Analysis workspace: the results of one validation run (SHACL or RUML). The run's
// context on top, a few figures that filter, a compact overview, then the results as a searchable list beside the selected
// result. It shows the report as the engine produced it: statuses, counts and values are never recomputed here.
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import { SplitDivider, splitVars } from "../components/SplitDivider";
import "./coverage.css"; // the .insight tiles shared with the Document View
import "./definition-extraction.css"; // .om-icon-btn and .om-search of the Ontology Mapping workspace
import "./compliance/compliance.css";
import { DigitalTwinExplorer } from "./DigitalTwinExplorer";
import { getSavedValidationExplorer, type TwinExplorerSnapshot } from "./live";
import {
  availableDims, countStatuses, findingItem, fmt, groupFindingsByRule, groupKey, groupRows, matchesQuery, plural, rowInfo, share, sortItems,
  GROUP_LABEL, SORT_LABEL, STATUS_META, STATUS_ORDER,
  type Comparison, type Filter, type GroupDim, type ResultItem, type RowInfo, type SortOrder,
  isPossibleViolation, observedOf, statusLabel, twinCounts, undecidedRun, violationText,
} from "./compliance/model";
import { GroupBars, ResultTiles, StatusDonut, type Facet, type Tile } from "./compliance/Overview";
import { ResultDetail, StatusPill } from "./compliance/ResultDetail";
import { shaclWhy } from "./compliance/shaclWhy";
import { WhyThisResult } from "./ruml/ResultEvidence";
import type { Citation } from "./citation";

export type ValidationStatus =
  | "pass"
  | "fail"
  | "needs_data"
  | "not_applicable";

export type FindingProvenance = {
  pdfPages?: number[];
  elementIds?: string[];
  focusNodeIri?: string | null;
  resultPath?: string | null;
  shapeId?: string | null;
  cacheStatus?: string | null;
  targetCount?: number | null;
  shaclTurtle?: string | null;
  /** SHACL: the shape was verified, so its result is a verdict */
  shapeVerified?: boolean | null;
  /** SHACL: the shape reported a violation that is not confirmed (the status is then `needs_data`) */
  unverifiedViolation?: boolean;
  undecidedReasons?: string[];
  /** SHACL: objects the rule certainly does not apply to */
  notApplicableEntityIris?: string[];
  /** SHACL: how the generated shape was compared with the logic of its rule; missing when a person approved it or nothing was compared */
  verification?: {
    verified: boolean; tests: number; violations: number; reasons: string[];
    facts: { fact: string; records: string; recorded: boolean; difference: string }[];
  } | null;
};

export type ValidationSummary = {
  totalRules: number;
  totalFindings: number;
  pass: number;
  fail: number;
  needs_data: number;
  not_applicable: number;
  cacheHits: number;
  llmGenerated: number;
  /** of `needs_data`: rules for which a shape that is not verified reported a violation */
  unverifiedViolations?: number;
};

export type ValidationFinding = {
  id: string;
  ruleId: string;
  title: string;
  citation?: string | null;
  status: ValidationStatus;
  explanation: string;
  observed?: string | null;
  expected?: string | null;
  /** Where the finding comes from (backend `FindingProvenance`): legal source elements and the twin object. */
  provenance?: FindingProvenance | null;
};

export type ValidationReport = {
  schemaVersion: "1.0";
  source: "evaluator";
  /** The validation engine of an evaluator report ("shacl" or "ruml"). */
  engine?: "ruml" | "shacl";
  twinName: string;
  ruleSourceName: string;
  summary?: ValidationSummary;
  /** Saved by an earlier version, which gave verdicts without a verified shape: the server shows them as undecided. */
  verdictsWithheld?: boolean;
  findings: ValidationFinding[];
};

type LocalDecision = "accepted" | "rejected";

/** Where the reviewer was on the results, with the local decisions and comments made there (kept while other steps are open). */
export type ResultsPlace = {
  filter: Filter;
  selectedId: string;
  decisions: Record<string, LocalDecision>;
  comments: Record<string, string>;
  query?: string;
  facet?: Facet | null;
  dim?: GroupDim | null;
  sort?: SortOrder;
  /** focus mode: only the figures, the list and the selected result */
  focus?: boolean;
};

/** What an engine knows about a finding beyond the shared report: the twin object's name and type, and the legal place. */
export type FindingInfo = { objectName?: string | null; objectType?: string | null; place?: { label: string; paragraph: string } | null; explanation?: string };

// the reader's layout (panel width, distribution shown or hidden), kept in this browser only
const VIEW_KEY = "odos.complianceView.v1";
const DEFAULT_LIST_SHARE = 0.4;
interface ViewPrefs { split: number; overview: boolean }
function readView(): ViewPrefs {
  let v: { split?: unknown; overview?: unknown } = {};
  try { v = JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? "null") ?? {}; } catch { /* defaults */ }
  return { split: typeof v.split === "number" && v.split > 0.15 && v.split < 0.85 ? v.split : DEFAULT_LIST_SHARE, overview: v.overview === true }; // folded to one line until asked for, so the results themselves are in view
}
function writeView(patch: Partial<ViewPrefs>) { try { window.localStorage.setItem(VIEW_KEY, JSON.stringify({ ...readView(), ...patch })); } catch { /* this visit only */ } }

/** A file name that wraps at its separators (_ . - /) rather than inside a word. */
function Breakable({ text }: { text: string }) {
  return <>{text.split(/(?<=[._\-/])/).map((part, i) => <Fragment key={i}>{i > 0 && <wbr />}{part}</Fragment>)}</>;
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function RuleValidationResults({
  report, header, initialPlace, onPlaceChange, onBack, switcher, explorerReportId = null, banner, renderDetails, describe,
  comparison, ruleOrigin, placeOf, onOpenProvision, onOpenRule, canOpenRule, uncounted,
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  /** back to the validation inputs (the configuration of the step) */
  onBack: () => void;
  /** Leads to the document's other results. */
  switcher?: ReactNode;
  /** The saved SHACL report whose digital twin can be explored. */
  explorerReportId?: string | null;
  /** Information about the run, shown above the figures. */
  banner?: ReactNode;
  /** Engine-specific evidence of one finding, shown below its assessment. */
  renderDetails?: (finding: ValidationFinding) => ReactNode;
  /** Engine-specific name, type and legal place of a finding, for its title, the search and the grouping. */
  describe?: (finding: ValidationFinding) => FindingInfo;
  /** Engine-specific: the one comparison a finding rests on (required and actual value), when there is exactly one. */
  comparison?: (finding: ValidationFinding) => Comparison | null;
  /** where the rules come from: "from Regulation.pdf", or that they were an uploaded file */
  ruleOrigin?: string;
  /** The citation of a source element of the open document; null for an element it does not have (then no link is offered). */
  placeOf?: (elementId: string) => Citation | null;
  onOpenProvision?: (elementId: string) => void;
  /** Opens one of the document's extracted rules in Rule Review; absent or false for a rule that is not one of them. */
  onOpenRule?: ((ruleId: string) => void) | null;
  /** Whether a rule id is one `onOpenRule` can open (default: every one). */
  canOpenRule?: (ruleId: string) => boolean;
  /** Results of the run that are deliberately not part of the counts (RUML: recommendations and permissions), and what they are. */
  uncounted?: { count: number; what: string } | null;
}) {
  const isRuml = report.engine === "ruml";
  const isShacl = !isRuml;
  // RUML: one row per finding; SHACL: findings grouped by rule (1 row = 1 rule).
  const items: ResultItem[] = useMemo(() => (isRuml ? report.findings.map(findingItem) : groupFindingsByRule(report.findings)), [isRuml, report]);
  const unit = isShacl ? "rules" : "results";
  const unitSingular = isShacl ? "Rule" : "Result";

  const info = useMemo(() => new Map<string, RowInfo>(items.map((item) => [item.id, rowInfo(item, describe, placeOf)])), [items, describe, placeOf]);
  const infoOf = useCallback((id: string) => info.get(id), [info]);
  const counts = useMemo(() => countStatuses(items), [items]);
  const possible = useMemo(() => items.filter((i) => i.possibleViolation).length, [items]);
  const total = items.length;
  const undecided = useMemo(() => undecidedRun(report.findings), [report]);
  const dims = useMemo(() => availableDims(items, infoOf), [items, infoOf]);

  const [filter, setFilter] = useState<Filter>(initialPlace?.filter ?? "all");
  const [selectedId, setSelectedId] = useState(initialPlace?.selectedId ?? "");
  const [query, setQuery] = useState(initialPlace?.query ?? "");
  const [facet, setFacet] = useState<Facet | null>(initialPlace?.facet ?? null);
  const [dimChoice, setDim] = useState<GroupDim | null>(initialPlace?.dim ?? null);
  const dim: GroupDim | null = dimChoice && dims.includes(dimChoice) ? dimChoice : dims[0] ?? null;
  const [sort, setSort] = useState<SortOrder>(initialPlace?.sort ?? "severity");
  const [focus, setFocus] = useState(initialPlace?.focus ?? false);
  // local review notes: nothing is sent to the backend
  const [decisions, setDecisions] = useState<Record<string, LocalDecision>>(initialPlace?.decisions ?? {});
  const [comments, setComments] = useState<Record<string, string>>(initialPlace?.comments ?? {});
  const [draft, setDraft] = useState<{ id: string; text: string } | null>(null); // the comment being written, with the result it is about

  const [explorerOpen, setExplorerOpen] = useState(false);
  const [explorerRuleId, setExplorerRuleId] = useState<string | null>(null);
  const [explorerData, setExplorerData] = useState<TwinExplorerSnapshot | null>(null);
  const [explorerLoading, setExplorerLoading] = useState(false);
  const [explorerError, setExplorerError] = useState<string | null>(null);

  async function openExplorer(ruleId: string | null = null) {
    if (!explorerReportId) return;
    setExplorerRuleId(ruleId); setExplorerError(null);
    if (explorerData) { setExplorerOpen(true); return; }
    setExplorerLoading(true);
    try { setExplorerData(await getSavedValidationExplorer(explorerReportId)); setExplorerOpen(true); }
    catch (e) { setExplorerError(e instanceof Error ? e.message : String(e)); }
    finally { setExplorerLoading(false); }
  }

  // an open comment belongs to its result: it is kept there when another result is selected (by a click, a filter or a search) or the page is left
  const kept = draft && draft.text !== (comments[draft.id] ?? "") ? { ...comments, [draft.id]: draft.text } : comments;
  useEffect(() => {
    onPlaceChange?.({ filter, selectedId, decisions, comments: kept, query, facet, dim: dimChoice, sort, focus });
    // the callback only stores the place; it is not a reason to run again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, selectedId, decisions, comments, draft, query, facet, dimChoice, sort, focus]);

  const inFacet = (item: ResultItem) => !facet || groupKey(facet.dim, info.get(item.id)) === facet.key;
  const visible = useMemo(
    () => sortItems(items.filter((item) => (filter === "all" || item.status === filter) && inFacet(item) && matchesQuery(info.get(item.id), query)), sort, infoOf),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, filter, facet, query, sort, info],
  );

  // the selected result is always one of the visible ones: the detail shows this one result
  const found = visible.findIndex((item) => item.id === selectedId);
  const index = Math.max(0, found);
  const selected = visible[index];
  useEffect(() => { if (selected && selected.id !== selectedId) setSelectedId(selected.id); }, [selected, selectedId]);
  const editing = !!draft && draft.id === selected?.id;
  const keepComment = () => { setComments(kept); setDraft(null); };
  if (draft && selected && !editing) keepComment();

  const listRef = useRef<HTMLUListElement | null>(null);
  const detailRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    // only the list scrolls to its selected row: scrollIntoView would also move the page away from its head
    const list = listRef.current, row = list?.querySelector<HTMLElement>("[aria-selected='true']");
    if (list && row) {
      const at = row.getBoundingClientRect(), box = list.getBoundingClientRect();
      if (at.top < box.top) list.scrollTop -= box.top - at.top;
      else if (at.bottom > box.bottom) list.scrollTop += at.bottom - box.bottom;
    }
    const top = detailRef.current?.getBoundingClientRect().top;
    if (top !== undefined && top < 0) detailRef.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [selected?.id]);

  const benchRef = useRef<HTMLDivElement | null>(null);
  const pageRef = useRef<HTMLDivElement | null>(null);
  const [split, setSplit] = useState(() => readView().split);
  const [overviewOpen, setOverviewOpen] = useState(() => readView().overview);
  const toggleOverview = () => setOverviewOpen((open) => { writeView({ overview: !open }); return !open; });

  // focus mode: Escape leaves it (not while typing); entering it brings the focus bar, the figures and the list into view
  useEffect(() => {
    if (!focus) return;
    pageRef.current?.scrollIntoView?.({ block: "start" });
    const onKey = (e: globalThis.KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "Escape" && !(t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) setFocus(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focus]);

  const step = (direction: 1 | -1) => { const next = visible[index + direction]; if (next) setSelectedId(next.id); };
  const pickFacet = (next: Facet | null, status?: ValidationStatus) => { setFacet(next); if (status) setFilter(status); else if (next) setFilter("all"); };
  const onListKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); step(e.key === "ArrowDown" ? 1 : -1); }
    if (e.key === "Home" && visible[0]) { e.preventDefault(); setSelectedId(visible[0].id); }
    if (e.key === "End" && visible.length) { e.preventDefault(); setSelectedId(visible[visible.length - 1].id); }
  };
  const reviewed = items.filter((item) => decisions[item.id] !== undefined).length;

  // ── the run's context ────────────────────────────────────────────────────────────────────────────────────────────
  const ruleCount = new Set(items.map((i) => i.finding.ruleId)).size;
  const objectCount = new Set(report.findings.map((f) => f.provenance?.focusNodeIri).filter(Boolean)).size;
  const tiles: Tile[] = [
    { key: "all", label: `All ${unit}`, value: total,
      detail: isShacl ? `from ${plural(report.findings.length, "finding")}` : `${plural(ruleCount, "rule")} · ${plural(objectCount, "object")}` },
    ...STATUS_ORDER.filter((s) => s !== "not_applicable" || counts.not_applicable > 0)
      .map((s) => ({ key: s, label: STATUS_META[s].label, value: counts[s], detail: s === "needs_data" && possible ? `${fmt(possible)} with a possible violation` : total ? `${share(counts[s], total)} of ${unit}` : "—" })),
  ];
  const engineName = isRuml ? "RUML" : "SHACL";
  const runLine = !isShacl ? `${plural(total, "result")} reported by the engine`
    : report.summary ? `${plural(report.summary.totalRules, "rule")} evaluated · ${plural(report.summary.cacheHits, "shape")} reused · ${fmt(report.summary.llmGenerated)} newly generated` : `${plural(total, "rule")} evaluated`;

  const groups = dim ? groupRows(items, dim, infoOf) : [];
  const facetChip = facet && (
    <button type="button" className="om-filter-chip" onClick={() => setFacet(null)} aria-label={`Remove the filter ${facet.key}`}>
      <small>{GROUP_LABEL[facet.dim]}:</small> {facet.key}<Icon name="x" size={13} />
    </button>
  );

  const detail = selected && (() => {
    const f = selected.finding;
    const elementIds = [...new Set(f.provenance?.elementIds ?? [])];
    const provisions = placeOf && onOpenProvision
      ? elementIds.flatMap((id) => { const place = placeOf(id); return place ? [{ id, label: place.label }] : []; })
        .filter((p, i, all) => all.findIndex((q) => q.label === p.label) === i).slice(0, 3) : []; // the parts of one provision lead to the same place
    const twinCount = selected.findings ? twinCounts(selected.findings).checked ?? 0 : 0;
    const decision = decisions[selected.id];
    const comment = comments[selected.id];
    const shaclSteps = isShacl ? shaclWhy(selected) : null;
    return (
      <ResultDetail
        item={selected} info={info.get(selected.id)} position={found >= 0 ? index + 1 : visible.length ? index + 1 : 0} count={visible.length}
        unitSingular={unitSingular} onStep={step}
        comparison={comparison?.(f) ?? null}
        links={{ provisions, rule: onOpenRule && (canOpenRule?.(f.ruleId) ?? true) ? f.ruleId : null,
          twin: isShacl && explorerReportId && twinCount > 0 ? { count: twinCount, busy: explorerLoading } : null }}
        onOpenProvision={(id) => onOpenProvision?.(id)} onOpenRule={(id) => onOpenRule?.(id)} onOpenTwin={() => void openExplorer(selected.id)}
        evidence={isShacl ? shaclSteps && <WhyThisResult steps={shaclSteps} /> : renderDetails?.(f)}
        technical={isShacl ? (
          <>
            {(selected.findings?.length ?? 0) > 0 && <ShaclEvidence findings={selected.findings!} />}
            {(() => {
              const shapeTtl = selected.findings?.find((x) => x.provenance?.shaclTurtle)?.provenance?.shaclTurtle;
              if (!shapeTtl) return null;
              return (
                <details className="cv-code">
                  <summary>Generated SHACL shape <small>W3C SHACL / SHACL-SPARQL{selected.provenanceLabel ? ` · ${selected.provenanceLabel}` : ""}</small></summary>
                  <pre>{shapeTtl}</pre>
                </details>
              );
            })()}
            <details className="cv-code">
              <summary>Advanced details <small>rule, shapes, focus nodes, result paths, cache</small></summary>
              <pre>{JSON.stringify({ ruleId: selected.id, source: selected.sourceLabel, engine: selected.provenanceLabel, findingsCount: selected.findings?.length ?? 1,
                findings: (selected.findings ?? []).map((x) => ({ id: x.id, status: x.status, focusNode: x.provenance?.focusNodeIri ?? null, resultPath: x.provenance?.resultPath ?? null,
                  shape: x.provenance?.shapeId ?? null, cache: x.provenance?.cacheStatus ?? null, targets: x.provenance?.targetCount ?? null, elements: x.provenance?.elementIds ?? [] })) }, null, 2)}</pre>
            </details>
          </>
        ) : null}
        review={(
          <section className="cv-review" aria-label="Local review note">
            <div className="cv-review-bar">
              <span className="cv-eyebrow">Your review <small>(kept in this browser tab only)</small></span>
              <div className="cv-review-actions">
                <button type="button" className={`btn small cv-accept${decision === "accepted" ? " on" : ""}`} aria-pressed={decision === "accepted"}
                        onClick={() => setDecisions((d) => ({ ...d, [selected.id]: "accepted" }))}><Icon name="check" size={14} />Accept</button>
                <button type="button" className={`btn small cv-reject${decision === "rejected" ? " on" : ""}`} aria-pressed={decision === "rejected"}
                        onClick={() => setDecisions((d) => ({ ...d, [selected.id]: "rejected" }))}><Icon name="x" size={14} />Reject</button>
                <button type="button" className="btn small cv-edit" aria-expanded={editing}
                        onClick={() => setDraft(editing ? null : { id: selected.id, text: comments[selected.id] ?? "" })}><Icon name="edit" size={14} />Comment</button>
              </div>
            </div>
            {decision && <p className="cv-note-local" role="status">Your note: {decision}. It is kept in this browser tab only and changes neither the result nor the rule.</p>}
            {comment && !editing && <p className="cv-note-local">Comment: {comment}</p>}
            {editing && (
              <div className="cv-comment">
                <label htmlFor="vr-comment" className="sr-only">Review comment</label>
                <textarea id="vr-comment" rows={3} value={draft.text} onChange={(e) => setDraft({ id: selected.id, text: e.target.value })} placeholder="A note on this result (kept in this browser tab)…" />
                <div className="cv-review-actions">
                  <button type="button" className="btn small primary" onClick={keepComment}>Keep comment</button>
                  <button type="button" className="btn small" onClick={() => setDraft(null)}>Cancel</button>
                </div>
              </div>
            )}
          </section>
        )}
      />
    );
  })();

  return (
    <main className="workspace">
      {header}
      <div className={`cv-page${focus ? " cv-focusing" : ""}`} ref={pageRef}>
        {/* the run: what was validated against what, and how (in focus mode: one line) */}
        {focus ? (
          <div className="cv-focus-bar" role="region" aria-label="Focus mode">
            <span className="cv-eyebrow">Focus mode</span>
            <span className="cv-focus-run" title={`${engineName} · ${report.twinName} · ${report.ruleSourceName}`}><strong>{engineName}</strong> · {report.twinName} · {report.ruleSourceName}</span>
            <button type="button" className="btn small" onClick={() => setFocus(false)}><Icon name="x" size={14} />Exit focus mode <kbd>Esc</kbd></button>
          </div>
        ) : (
        <section className="cv-context" aria-label="Validation run">
          <div className="cv-context-head">
            <h1>Compliance Analysis</h1>
            <div className="cv-context-actions">
              {switcher}
              {isShacl && explorerReportId && !explorerOpen && (
                <button type="button" className="btn" disabled={explorerLoading} onClick={() => void openExplorer(null)}>
                  <Icon name="cube" size={16} />{explorerLoading ? "Loading Twin…" : "Explore Digital Twin"}
                </button>
              )}
              <button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Validation inputs</button>
            </div>
          </div>
          <dl className="cv-run">
            <div><dt>Rule source</dt><dd><span className="cv-name" title={report.ruleSourceName}><Breakable text={report.ruleSourceName} /></span>{ruleOrigin && <small className="cv-name" title={ruleOrigin}><Breakable text={ruleOrigin} /></small>}</dd></div>
            <div><dt>Digital twin</dt><dd><span className="cv-name" title={report.twinName}><Breakable text={report.twinName} /></span></dd></div>
            <div><dt>Engine</dt><dd className="cv-engine">{engineName}{isRuml && <span className="ruml-experimental">Experimental</span>}</dd></div>
            <div className="cv-run-status"><dt className="sr-only">Run status</dt>
              {undecided ? <dd className="tone-warn"><Icon name="alert" size={15} />{isRuml ? plural(total, "result") : plural(report.summary?.totalRules ?? total, "rule")}, none decided</dd>
                : <dd className="tone-ok"><Icon name="check" size={15} />{runLine}</dd>}</div>
          </dl>
        </section>
        )}

        {banner}
        {undecided && <p className="alert warn" role="note"><strong>No rule could be decided in this run.</strong> {undecided.count === report.findings.length ? `Every ${isRuml ? "result" : "finding"} gives` : `${fmt(undecided.count)} of ${plural(report.findings.length, isRuml ? "result" : "finding")} give`} the
          same reason: {undecided.reason}</p>}
        {report.verdictsWithheld && <p className="alert warn" role="note"><strong>Verdicts of this saved report are withheld.</strong> It was saved before results
          needed a verified SHACL shape, so its rules are shown as undecided. Run the validation again for a current result.</p>}
        {possible > 0 && <p className="alert warn" role="note"><strong>{plural(possible, "rule")} with a possible violation, not confirmed.</strong> "Why this result?" says
          for each rule what is missing. Check it before treating this as non-compliance.</p>}
        {explorerError && <p className="alert error" role="alert">{explorerError}</p>}

        {explorerOpen && explorerData ? (
          <DigitalTwinExplorer snapshot={explorerData} initialRuleId={explorerRuleId} onBackToRules={() => setExplorerOpen(false)}
            placeOf={placeOf} onJumpToRule={(rid) => { setFilter("all"); setFacet(null); setQuery(""); setSelectedId(rid); setExplorerOpen(false); }} />
        ) : total === 0 ? (
          <section className="cv-empty-run" role="status">
            <Icon name="info" size={20} />
            <div><strong>No results to analyse.</strong>
              <p className="muted">The engine reported no result for these inputs.{isRuml ? " The run details above say which rules could not be evaluated and why." : ""}</p></div>
          </section>
        ) : (
          <>
            <ResultTiles tiles={tiles} active={filter} onPick={setFilter} compact={focus} />

            {!focus && (
            <section className={`cv-distribution${overviewOpen ? "" : " collapsed"}`} aria-labelledby="cv-distribution-title">
              <div className="cv-distribution-bar">
                <h2 className="cv-eyebrow" id="cv-distribution-title">Result distribution</h2>
                {!overviewOpen && (
                  <span className="cv-mini-bar" aria-hidden="true">
                    {STATUS_ORDER.filter((st) => counts[st] > 0).map((st) => <span key={st} className={`cv-${st}`} style={{ flexGrow: counts[st] }} />)}
                  </span>
                )}
                <button type="button" className="cv-toggle" aria-expanded={overviewOpen} aria-controls="cv-overview" onClick={toggleOverview}>
                  {overviewOpen ? "Hide chart" : "Show chart"}<span className={overviewOpen ? "cv-flip" : undefined} aria-hidden="true"><Icon name="chevron-down" size={14} /></span>
                </button>
              </div>
              {overviewOpen && (
            <div className="cv-overview" id="cv-overview" role="group" aria-label="Validation overview">
              <StatusDonut counts={counts} total={total} unit={unit} active={filter} onPick={setFilter} />
              <div className="cv-overview-main">
                {dim ? <GroupBars dims={dims} dim={dim} onDim={setDim} rows={groups} unit={unit} facet={facet} onFacet={pickFacet} />
                  : <div className="cv-legend">{STATUS_ORDER.filter((s) => counts[s]).map((s) => (
                      <span key={s}><i className={`cv-sw cv-${s}`} aria-hidden="true" />{STATUS_META[s].label} <strong>{counts[s]}</strong> <small>{share(counts[s], total)}</small></span>))}</div>}
                <p className="cv-note">
                  <Icon name="info" size={14} />
                  <span>
                    {isShacl ? `Counts of rules: each rule shows the worst status of its findings (${plural(report.findings.length, "finding")} in all).`
                      : "Counts of results: one rule applied to one twin object. Shares are shares of these results, not a legal compliance rate."}
                    {uncounted && uncounted.count > 0 && ` ${plural(uncounted.count, uncounted.what.replace(/s$/, ""), uncounted.what)} of the run are not counted here (listed in the run details).`}
                  </span>
                </p>
                {counts.not_applicable > 0 && <ResultShares total={total} count={(s) => counts[s]} unit={unit} />}
              </div>
            </div>
              )}
            </section>
            )}

            <div className="cv-bench" ref={benchRef} style={splitVars(split)}>
              <section className="cv-list-pane" aria-label={`${capital(unit)} list`}>
                <div className="cv-list-tools">
                  <div className="cv-search-row">
                    <label className="om-search cv-search">
                      <Icon name="search" size={16} /><span className="sr-only">Search {unit}</span>
                      <input type="search" value={query} placeholder="Search rules, objects or provisions (§ 6)…" onChange={(e) => setQuery(e.target.value)} />
                      {query && <button type="button" className="om-icon-btn" aria-label="Clear the search" onClick={() => setQuery("")}><Icon name="x" size={14} /></button>}
                    </label>
                    <button type="button" className={`om-icon-btn cv-focus-btn${focus ? " on" : ""}`} aria-pressed={focus} onClick={() => setFocus((v) => !v)}
                            aria-label={focus ? "Exit focus mode" : "Focus mode: only the list and the result"} title={focus ? "Exit focus mode (Esc)" : "Focus mode: only the list and the result"}>
                      <Icon name="fit" size={15} />
                    </button>
                  </div>
                  <div className="cv-list-meta">
                    <span role="status">{fmt(visible.length)} of {fmt(total)} {unit}</span>
                    {filter !== "all" && <button type="button" className="om-filter-chip" onClick={() => setFilter("all")} aria-label={`Remove the filter ${STATUS_META[filter].label}`}>{STATUS_META[filter].label}<Icon name="x" size={13} /></button>}
                    {facetChip}
                    <label className="cv-sort"><span className="sr-only">Sort</span>
                      <select value={sort} onChange={(e) => setSort(e.target.value as SortOrder)} aria-label="Sort the results">
                        {(Object.keys(SORT_LABEL) as SortOrder[]).map((o) => <option key={o} value={o}>{SORT_LABEL[o]}</option>)}
                      </select>
                    </label>
                  </div>
                </div>
                {visible.length === 0 ? (
                  <div className="cv-list-empty">
                    <p><strong>No {unit} match.</strong></p>
                    <button type="button" className="btn small" onClick={() => { setFilter("all"); setFacet(null); setQuery(""); }}>Show all {unit}</button>
                  </div>
                ) : (
                  <ul className="cv-list" ref={listRef} role="listbox" aria-label={capital(unit)} tabIndex={0} onKeyDown={onListKey}
                      aria-activedescendant={selected ? `cv-row-${index}` : undefined}>
                    {visible.map((item, n) => {
                      const d = info.get(item.id);
                      const on = item.id === selected?.id;
                      const title = item.finding.title;
                      const meta = [d?.place?.label ?? item.citation, item.findings ? rowCounts(item.findings) : d?.objectName]
                        .filter(Boolean).join(" · ");
                      return (
                        <li key={item.id} id={`cv-row-${n}`} role="option" aria-selected={on} className={`cv-row cv-${item.status}${on ? " on" : ""}`}
                            onClick={() => setSelectedId(item.id)}>
                          <StatusPill status={item.status} possible={item.possibleViolation} />
                          {decisions[item.id] && <span className={`cv-row-mark ${decisions[item.id]}`} title={`Locally ${decisions[item.id]}`}>{decisions[item.id] === "accepted" ? "✓" : "×"}</span>}
                          <span className="cv-row-title" title={title}>{title}</span>
                          <span className="cv-row-meta">{meta}<code>{item.finding.ruleId}</code></span>
                        </li>
                      );
                    })}
                  </ul>
                )}
                <p className="cv-list-foot">{reviewed > 0 ? `${fmt(reviewed)} of ${fmt(total)} marked in this browser tab` : "↑ ↓ move through the list"}</p>
              </section>
              <SplitDivider containerRef={benchRef} value={split} minPx={300} label="Resize the result list and the details"
                            onCommit={(f) => { setSplit(f); writeView({ split: f }); }} />
              <div className="cv-detail-pane" ref={detailRef}>
                {detail ?? <div className="cv-detail cv-detail-empty">No result is selected.</div>}
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );
}

/** SHACL, in the list: where a rule is violated, or how many twin objects met it; nothing when no object was checked. */
function rowCounts(findings: ValidationFinding[]): string | null {
  const counts = twinCounts(findings);
  return counts.violations ? violationText(counts) : counts.checked ? `${plural(counts.checked, "object")} checked` : null;
}

/** SHACL: every finding of the rule, in a readable table (the JSON is under the advanced details). */
function ShaclEvidence({ findings }: { findings: ValidationFinding[] }) {
  const shown = findings.slice(0, 50);
  const counts = twinCounts(findings);
  return (
    <details className="cv-code cv-shacl-evidence" open={findings.length <= 5}>
      <summary>Twin evidence ({counts.violations ? violationText(counts) : plural(findings.length, "finding")})</summary>
      <table className="cv-table">
        <thead><tr><th>Status</th><th>Twin object</th><th>Observed</th><th>Expected</th><th>Explanation</th></tr></thead>
        <tbody>{shown.map((f) => (
          <tr key={f.id}>
            <td><span className={`cv-dot cv-${f.status}`} aria-hidden="true" />{statusLabel(f.status, isPossibleViolation(f))}</td>
            <td><code title={f.provenance?.focusNodeIri ?? undefined}>{f.provenance?.focusNodeIri ? f.provenance.focusNodeIri.split(/[#/]/).pop() : "—"}</code></td>
            <td>{observedOf(f) ?? "—"}</td>
            <td>{f.expected ?? "—"}</td>
            <td className="cv-table-why">{f.explanation || "—"}</td>
          </tr>))}
        </tbody>
      </table>
      {findings.length > shown.length && <small>{fmt(findings.length - shown.length)} more findings not listed.</small>}
    </details>
  );
}

/** The result distribution twice, each with its denominator named: over all findings, and over the findings whose rule
 *  applies (not applicable left out). A not-applicable finding is a decided result, not a pass, so a compliance share is
 *  never shown without saying what it is a share of; the counts themselves are the ones above, unchanged. */
export function ResultShares({ total, count, unit = "findings" }: { total: number; count: (status: ValidationStatus) => number; unit?: string }) {
  const notApplicable = count("not_applicable");
  const applies = total - notApplicable;
  const pct = (n: number, of: number) => (of ? `${(n / of * 100).toFixed(1)} %` : "–");
  const parts = (of: number) => [
    `${pct(count("pass"), of)} compliant`, `${pct(count("fail"), of)} non-compliant`, `${pct(count("needs_data"), of)} needs review`,
  ];
  return (
    <section className="cv-shares" aria-label="Shares of the results">
      <p><span className="cv-shares-base">Of all {fmt(total)} {unit}</span>
        <span>{[...parts(total), `${pct(notApplicable, total)} not applicable`].join(" · ")}</span></p>
      <p><span className="cv-shares-base">Of the {fmt(applies)} {unit} {unit === "rules" ? "that apply" : "whose rule applies"}</span>
        <span>{parts(applies).join(" · ")}</span>
        <small>not applicable ({fmt(notApplicable)}) left out</small></p>
    </section>
  );
}
