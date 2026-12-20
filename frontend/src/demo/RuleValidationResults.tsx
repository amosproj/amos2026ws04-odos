// The Compliance Analysis workspace: the results of one validation run (SHACL, RUML or the illustrative samples). The run's
// context on top, a few figures that filter, a compact overview, then the results as a searchable list beside the selected
// result. It shows the report as the engine produced it: statuses, counts and values are never recomputed here.
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import { SplitDivider, splitVars } from "../components/SplitDivider";
import "./rule-validation-results.css";
import "./coverage.css"; // the .insight tiles shared with the Document View
import "./definition-extraction.css"; // .om-icon-btn and .om-search of the Ontology Mapping workspace
import "./compliance/compliance.css";
import { DigitalTwinExplorer } from "./DigitalTwinExplorer";
import { getSavedValidationExplorer, type TwinExplorerSnapshot } from "./live";
import {
  availableDims, countStatuses, findingItem, fmt, groupFindingsByRule, groupKey, groupRows, matchesQuery, plural, rowInfo, share, sortItems,
  GROUP_LABEL, SORT_LABEL, STATUS_META, STATUS_ORDER,
  type Comparison, type Filter, type GroupDim, type ResultItem, type RowInfo, type SortOrder,
} from "./compliance/model";
import { GroupBars, ResultTiles, StatusDonut, type Facet, type Tile } from "./compliance/Overview";
import { ResultDetail, StatusPill } from "./compliance/ResultDetail";
import { shaclWhy } from "./compliance/shaclWhy";
import { WhyThisResult } from "./ruml/ResultEvidence";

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
  source: "demo" | "evaluator";
  /** The validation engine of an evaluator report ("shacl" or "ruml"). */
  engine?: "ruml" | "shacl";
  twinName: string;
  ruleSourceName: string;
  summary?: ValidationSummary;
  findings: ValidationFinding[];
};

export function exampleValidationReport(
  twinName: string,
  ruleSourceName: string
): ValidationReport {
  return {
    schemaVersion: "1.0",
    source: "demo",
    twinName,
    ruleSourceName,
    findings: [],
  };
}

type DemoDecision = "accepted" | "rejected";

/** Where the reviewer was on the results, with the local decisions and comments made there (kept while other steps are open). */
export type ResultsPlace = {
  filter: Filter;
  selectedId: string;
  decisions: Record<string, DemoDecision>;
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

type DemoItem = Omit<ResultItem, "finding" | "findings">;

const examples: DemoItem[] = [
  { id: "R-024", status: "needs_data", citation: "§ 7, Abs. (1)", requirement: "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m aufweisen.",
    property: "Raumhöhe (A101)", value: "2,65 m", explanation: "The parameter was found. Please confirm the mapping and interpretation." },
  { id: "R-025", status: "needs_data", citation: "§ 6, Abs. (5)", requirement: "Die erforderliche Abstandsfläche muss mindestens 3,00 m betragen.",
    property: "Abstandsfläche (B102)", value: "3,20 m", explanation: "Example property matched. A reviewer must confirm applicability." },
  { id: "R-026", status: "fail", citation: "§ 6, Abs. (5)", requirement: "Die Abstandsfläche muss mindestens 3,00 m betragen.",
    property: "Abstandsfläche (C103)", value: "2,50 m", explanation: "Example detected value is below the illustrative minimum." },
  { id: "R-027", status: "pass", citation: "§ 7, Abs. (1)", requirement: "Die lichte Raumhöhe muss mindestens 2,40 m betragen.",
    property: "Raumhöhe (D104)", value: "2,75 m", explanation: "Example value satisfies the illustrative threshold." },
];

const reviewTemplates = examples.filter((item) => item.status === "needs_data");

export const demoItems: DemoItem[] = [
  ...Array.from({ length: 20 }, (_, i) => ({ ...reviewTemplates[i % reviewTemplates.length], id: `R-${String(i + 100).padStart(3, "0")}` })),
  ...examples.filter((item) => item.status !== "needs_data"),
];

export function demoRuleJson(item: DemoItem) {
  const room = item.property.startsWith("Raumhöhe");
  return { id: item.id, type: "requirement", modality: "must", subject: room ? "room" : "setback_area",
    title: item.requirement, text: item.citation,
    require: { op: ">=", args: [{ fact: room ? "room.clear_height" : "setback_area.depth" }, { value: room ? 2.4 : 3, unit: "m" }] },
    review: { status: "draft", origin: "handwritten", notes: ["Synthetic UI example; no legal compliance assessment"] } };
}
export function demoTwinJson(item: DemoItem) {
  const room = item.property.startsWith("Raumhöhe");
  return { id: item.property.match(/\(([^)]+)\)/)?.[1] ?? item.id,
    type: room ? "room" : "setback_area", properties: {
      [room ? "clear_height" : "depth"]: { value: Number.parseFloat(item.value.replace(",", ".")), unit: "m" } } };
}

// the reader's layout (panel width, distribution shown or hidden), kept in this browser only
const VIEW_KEY = "odos.complianceView.v1";
const DEFAULT_LIST_SHARE = 0.4;
interface ViewPrefs { split: number; overview: boolean }
function readView(): ViewPrefs {
  let v: { split?: unknown; overview?: unknown } = {};
  try { v = JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? "null") ?? {}; } catch { /* defaults */ }
  return { split: typeof v.split === "number" && v.split > 0.15 && v.split < 0.85 ? v.split : DEFAULT_LIST_SHARE, overview: v.overview !== false };
}
function writeView(patch: Partial<ViewPrefs>) { try { window.localStorage.setItem(VIEW_KEY, JSON.stringify({ ...readView(), ...patch })); } catch { /* this visit only */ } }

/** A file name that wraps at its separators (_ . - /) rather than inside a word. */
function Breakable({ text }: { text: string }) {
  return <>{text.split(/(?<=[._\-/])/).map((part, i) => <Fragment key={i}>{i > 0 && <wbr />}{part}</Fragment>)}</>;
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const when = (iso: string) => iso.replace("T", " ").slice(0, 16);

export function RuleValidationResults({
  report, header, initialPlace, onPlaceChange, onBack, savedReports, activeReportId, onSelectReport, banner, renderDetails, describe,
  comparison, documentName, provisionLabel, onOpenProvision, onOpenRule, canOpenRule, uncounted,
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  /** back to the validation inputs (the configuration of the step) */
  onBack: () => void;
  savedReports?: { validationId: string; createdAt: string; twinName: string; ruleSourceName: string }[];
  activeReportId?: string | null;
  onSelectReport?: (validationId: string) => void | Promise<void>;
  /** Engine-specific information about the run, shown above the figures (evaluator reports). */
  banner?: ReactNode;
  /** Engine-specific evidence of one finding, shown below its assessment (evaluator reports). */
  renderDetails?: (finding: ValidationFinding) => ReactNode;
  /** Engine-specific name, type and legal place of a finding, for its title, the search and the grouping. */
  describe?: (finding: ValidationFinding) => FindingInfo;
  /** Engine-specific: the one comparison a finding rests on (required and actual value), when there is exactly one. */
  comparison?: (finding: ValidationFinding) => Comparison | null;
  /** the regulatory document the rules come from */
  documentName?: string;
  /** The label of a Legal JSON element the Document View can show, else null (then no link is offered). */
  provisionLabel?: (elementId: string) => string | null;
  onOpenProvision?: (elementId: string) => void;
  /** Opens one of the document's extracted rules in Rule Extraction; absent or false for a rule that is not one of them. */
  onOpenRule?: ((ruleId: string) => void) | null;
  /** Whether a rule id is one `onOpenRule` can open (default: every one). */
  canOpenRule?: (ruleId: string) => boolean;
  /** Results of the run that are deliberately not part of the counts (RUML: recommendations and permissions), and what they are. */
  uncounted?: { count: number; what: string } | null;
}) {
  const evaluator = report.source === "evaluator";
  const isRuml = evaluator && report.engine === "ruml";
  const isShacl = evaluator && !isRuml;
  // Samples; RUML: one row per finding; SHACL: findings grouped by rule (1 row = 1 rule).
  const items: ResultItem[] = useMemo(
    () => (!evaluator ? demoItems : isRuml ? report.findings.map(findingItem) : groupFindingsByRule(report.findings)),
    [evaluator, isRuml, report],
  );
  const unit = isShacl ? "rules" : "results";
  const unitSingular = isShacl ? "Rule" : "Result";

  const info = useMemo(() => new Map<string, RowInfo>(items.map((item) => [item.id, rowInfo(item, describe)])), [items, describe]);
  const infoOf = useCallback((id: string) => info.get(id), [info]);
  const counts = useMemo(() => countStatuses(items), [items]);
  const total = items.length;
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
  const [decisions, setDecisions] = useState<Record<string, DemoDecision>>(initialPlace?.decisions ?? {});
  const [comments, setComments] = useState<Record<string, string>>(initialPlace?.comments ?? {});
  const [editing, setEditing] = useState(false);
  const [draftComment, setDraftComment] = useState("");

  const [explorerOpen, setExplorerOpen] = useState(false);
  const [explorerRuleId, setExplorerRuleId] = useState<string | null>(null);
  const [explorerData, setExplorerData] = useState<TwinExplorerSnapshot | null>(null);
  const [explorerLoading, setExplorerLoading] = useState(false);
  const [explorerError, setExplorerError] = useState<string | null>(null);
  const savedReportId = activeReportId ?? savedReports?.[0]?.validationId ?? null;

  useEffect(() => { setExplorerData(null); setExplorerOpen(false); setExplorerError(null); }, [activeReportId, report]);

  async function openExplorer(ruleId: string | null = null) {
    if (!savedReportId) { setExplorerError("No saved report ID available for Digital Twin Explorer."); return; }
    setExplorerRuleId(ruleId); setExplorerError(null);
    if (explorerData) { setExplorerOpen(true); return; }
    setExplorerLoading(true);
    try { setExplorerData(await getSavedValidationExplorer(savedReportId)); setExplorerOpen(true); }
    catch (e) { setExplorerError(e instanceof Error ? e.message : String(e)); }
    finally { setExplorerLoading(false); }
  }

  useEffect(() => {
    onPlaceChange?.({ filter, selectedId, decisions, comments, query, facet, dim: dimChoice, sort, focus });
    // the callback only stores the place; it is not a reason to run again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, selectedId, decisions, comments, query, facet, dimChoice, sort, focus]);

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

  const listRef = useRef<HTMLUListElement | null>(null);
  const detailRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>("[aria-selected='true']")?.scrollIntoView?.({ block: "nearest" });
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

  const select = (id: string) => { setSelectedId(id); setEditing(false); setDraftComment(""); };
  const step = (direction: 1 | -1) => { const next = visible[index + direction]; if (next) select(next.id); };
  const pickFilter = (next: Filter) => { setFilter(next); setEditing(false); };
  const pickFacet = (next: Facet | null, status?: ValidationStatus) => { setFacet(next); if (status) setFilter(status); else if (next) setFilter("all"); };
  const onListKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); step(e.key === "ArrowDown" ? 1 : -1); }
    if (e.key === "Home" && visible[0]) { e.preventDefault(); select(visible[0].id); }
    if (e.key === "End" && visible.length) { e.preventDefault(); select(visible[visible.length - 1].id); }
  };
  const reviewed = items.filter((item) => decisions[item.id] !== undefined).length;

  // ── the run's context ────────────────────────────────────────────────────────────────────────────────────────────
  const ruleCount = new Set(items.map((i) => i.finding?.ruleId ?? i.id)).size;
  const objectCount = new Set(report.findings.map((f) => f.provenance?.focusNodeIri).filter(Boolean)).size;
  const tiles: Tile[] = [
    { key: "all", label: `All ${unit}`, value: total,
      detail: isShacl ? `from ${plural(report.findings.length, "twin finding")}` : isRuml ? `${plural(ruleCount, "rule")} with results · ${plural(objectCount, "twin object")}` : "Illustrative samples" },
    ...STATUS_ORDER.filter((s) => s !== "not_applicable" || counts.not_applicable > 0)
      .map((s) => ({ key: s, label: STATUS_META[s].label, value: counts[s], detail: total ? `${share(counts[s], total)} of ${unit}` : "—" })),
  ];
  const engineName = isRuml ? "RUML" : isShacl ? "SHACL" : "Samples";
  const statusLine = !evaluator ? { tone: "warn", text: "Sample results: nothing was evaluated" }
    : isShacl ? { tone: "ok", text: report.summary ? `${plural(report.summary.totalRules, "rule")} evaluated · ${fmt(report.summary.cacheHits)} SHACL cache hits · ${fmt(report.summary.llmGenerated)} newly synthesized` : `${plural(total, "rule")} evaluated` }
      : { tone: "ok", text: `${plural(total, "result")} reported by the engine` };

  const groups = dim ? groupRows(items, dim, infoOf) : [];
  const facetChip = facet && (
    <button type="button" className="om-filter-chip" onClick={() => setFacet(null)} aria-label={`Remove the filter ${facet.key}`}>
      <small>{GROUP_LABEL[facet.dim]}:</small> {facet.key}<Icon name="x" size={13} />
    </button>
  );

  const detail = selected && (() => {
    const f = selected.finding;
    const elementIds = [...new Set(f?.provenance?.elementIds ?? [])];
    const provisions = provisionLabel && onOpenProvision
      ? elementIds.flatMap((id) => { const label = provisionLabel(id); return label ? [{ id, label }] : []; }).slice(0, 3) : [];
    const twinCount = selected.findings?.[0]?.provenance?.targetCount ?? 0;
    const decision = decisions[selected.id];
    const comment = comments[selected.id];
    const shaclSteps = isShacl ? shaclWhy(selected) : null;
    return (
      <ResultDetail
        item={selected} info={info.get(selected.id)} position={found >= 0 ? index + 1 : visible.length ? index + 1 : 0} count={visible.length}
        unitSingular={unitSingular} onStep={step}
        comparison={f && comparison ? comparison(f) : null}
        links={{ provisions, rule: f && onOpenRule && (canOpenRule?.(f.ruleId) ?? true) ? f.ruleId : null,
          twin: isShacl && savedReportId && twinCount > 0 ? { count: twinCount, busy: explorerLoading } : null }}
        onOpenProvision={(id) => onOpenProvision?.(id)} onOpenRule={(id) => onOpenRule?.(id)} onOpenTwin={() => void openExplorer(selected.id)}
        evidence={f && renderDetails?.(f)}
        technical={isShacl ? (
          <>
            {shaclSteps && <WhyThisResult steps={shaclSteps} />}
            {(selected.findings?.length ?? 0) > 0 && <ShaclEvidence findings={selected.findings!} />}
            {(() => {
              const shapeTtl = selected.findings?.find((x) => x.provenance?.shaclTurtle)?.provenance?.shaclTurtle;
              if (!shapeTtl) return null;
              return (
                <details className="vr-code cv-advanced">
                  <summary>Generated SHACL shape <small>W3C SHACL / SHACL-SPARQL{selected.provenanceLabel ? ` · ${selected.provenanceLabel}` : ""}</small></summary>
                  <pre>{shapeTtl}</pre>
                </details>
              );
            })()}
            <details className="vr-code cv-advanced">
              <summary>Advanced details <small>rule, shapes, focus nodes, result paths, cache</small></summary>
              <pre>{JSON.stringify({ ruleId: selected.id, source: selected.sourceLabel, engine: selected.provenanceLabel, findingsCount: selected.findings?.length ?? 1,
                findings: (selected.findings ?? []).map((x) => ({ id: x.id, status: x.status, focusNode: x.provenance?.focusNodeIri ?? null, resultPath: x.provenance?.resultPath ?? null,
                  shape: x.provenance?.shapeId ?? null, cache: x.provenance?.cacheStatus ?? null, targets: x.provenance?.targetCount ?? null, elements: x.provenance?.elementIds ?? [] })) }, null, 2)}</pre>
            </details>
          </>
        ) : !f ? (
          <div className="cv-demo-json">
            <details className="vr-code"><summary>Rule JSON (demo)</summary><pre>{JSON.stringify(demoRuleJson(selected), null, 2)}</pre><small>Synthetic example; not the extracted Rule JSON.</small></details>
            <details className="vr-code"><summary>Digital Twin JSON (demo)</summary><pre>{JSON.stringify(demoTwinJson(selected), null, 2)}</pre><small>Synthetic example; the uploaded file has not been evaluated.</small></details>
          </div>
        ) : null}
        review={(
          <section className="cv-review" aria-label="Local review note">
            <div className="cv-review-bar">
              <span className="cv-eyebrow">Your review <small>(this browser session only)</small></span>
              <div className="cv-review-actions">
                <button type="button" className={`btn small cv-accept${decision === "accepted" ? " on" : ""}`} aria-pressed={decision === "accepted"}
                        onClick={() => setDecisions((d) => ({ ...d, [selected.id]: "accepted" }))}><Icon name="check" size={14} />Accept</button>
                <button type="button" className={`btn small cv-reject${decision === "rejected" ? " on" : ""}`} aria-pressed={decision === "rejected"}
                        onClick={() => setDecisions((d) => ({ ...d, [selected.id]: "rejected" }))}><Icon name="x" size={14} />Reject</button>
                <button type="button" className="btn small cv-edit" aria-expanded={editing}
                        onClick={() => { setDraftComment(comments[selected.id] ?? ""); setEditing((v) => !v); }}><Icon name="edit" size={14} />Comment</button>
              </div>
            </div>
            {decision && <p className="vr-local-message" role="status">{evaluator ? "Review decision" : "Demo decision"}: {decision}. This change exists only in this browser session.</p>}
            {comment && !editing && <p className="vr-local-message">{evaluator ? "Review comment" : "Demo comment"}: {comment}</p>}
            {editing && (
              <div className="cv-comment">
                <label htmlFor="vr-comment" className="sr-only">Review comment</label>
                <textarea id="vr-comment" rows={3} value={draftComment} onChange={(e) => setDraftComment(e.target.value)} placeholder="A note on this result (kept in this browser session)…" />
                <div className="cv-review-actions">
                  <button type="button" className="btn small primary" onClick={() => { setComments((c) => ({ ...c, [selected.id]: draftComment })); setEditing(false); }}>Keep comment locally</button>
                  <button type="button" className="btn small" onClick={() => setEditing(false)}>Cancel</button>
                </div>
              </div>
            )}
          </section>
        )}
      />
    );
  })();

  return (
    <main className="workspace vr-shell cv-shell">
      {header}
      <div className={`vr-page cv-page${focus ? " cv-focusing" : ""}`} ref={pageRef}>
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
            <div>
              <p className="cv-eyebrow">Compliance Validation</p>
              <h1>Compliance Analysis</h1>
            </div>
            <div className="cv-context-actions">
              {isShacl && savedReports && savedReports.length > 0 && onSelectReport && (
                <label className="cv-select">
                  <span>Saved report</span>
                  <select aria-label="Select saved validation report" value={activeReportId ?? savedReports[0].validationId} onChange={(e) => onSelectReport(e.target.value)}>
                    {savedReports.map((r) => <option key={r.validationId} value={r.validationId}>{r.twinName} · {r.ruleSourceName} ({when(r.createdAt)})</option>)}
                  </select>
                </label>
              )}
              {isShacl && savedReportId && (
                <button type="button" className="btn" disabled={explorerLoading} onClick={() => (explorerOpen ? setExplorerOpen(false) : void openExplorer(null))}>
                  <Icon name="cube" size={16} />{explorerLoading ? "Loading Twin…" : explorerOpen ? "Back to the results" : "Explore Digital Twin"}
                </button>
              )}
              <button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Validation inputs</button>
            </div>
          </div>
          <dl className="cv-run">
            <div><dt>{evaluator ? "Rule source" : "Demo legal document"}</dt><dd title={report.ruleSourceName}><Breakable text={report.ruleSourceName} />{documentName && documentName !== report.ruleSourceName && <small>from <Breakable text={documentName} /></small>}</dd></div>
            <div><dt>Digital twin</dt><dd title={report.twinName}><Breakable text={report.twinName} /></dd></div>
            <div><dt>Engine</dt><dd className="cv-engine">{engineName}{isRuml && <span className="ruml-experimental">Experimental</span>}</dd></div>
            <div className="cv-run-status"><dt className="sr-only">Run status</dt>
              <dd className={`tone-${statusLine.tone}`} role="status"><Icon name={statusLine.tone === "ok" ? "check" : "alert"} size={15} />{isShacl ? `LIVE 08C EVALUATION — ${statusLine.text}` : statusLine.text}</dd></div>
          </dl>
        </section>
        )}

        {!evaluator && <p className="alert warn cv-demo-label" role="status">DEMO / PLACEHOLDER — All counts and findings below are illustrative. No files have been evaluated.</p>}
        {isRuml && banner}
        {explorerError && <p className="alert error" role="alert">{explorerError}</p>}

        {explorerOpen && explorerData ? (
          <DigitalTwinExplorer snapshot={explorerData} initialRuleId={explorerRuleId} onBackToRules={() => setExplorerOpen(false)}
            onJumpToRule={(rid) => { setFilter("all"); setFacet(null); setQuery(""); setSelectedId(rid); setExplorerOpen(false); }} />
        ) : total === 0 ? (
          <section className="cv-empty-run" role="status">
            <Icon name="info" size={20} />
            <div><strong>No results to analyse.</strong>
              <p className="muted">{evaluator ? "The engine reported no result for these inputs. The run details above say which rules could not be evaluated and why." : "There are no sample results."}</p></div>
          </section>
        ) : (
          <>
            <ResultTiles tiles={tiles} active={filter} onPick={pickFilter} compact={focus} />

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
              <StatusDonut counts={counts} total={total} unit={unit} active={filter} onPick={pickFilter} />
              <div className="cv-overview-main">
                {dim ? <GroupBars dims={dims} dim={dim} onDim={setDim} rows={groups} unit={unit} facet={facet} onFacet={pickFacet} />
                  : <div className="cv-legend">{STATUS_ORDER.filter((s) => counts[s]).map((s) => (
                      <span key={s}><i className={`cv-sw cv-${s}`} aria-hidden="true" />{STATUS_META[s].label} <strong>{counts[s]}</strong> <small>{share(counts[s], total)}</small></span>))}</div>}
                <p className="cv-note">
                  <Icon name="info" size={14} />
                  <span>
                    {isShacl ? `Counts of rules: each rule shows the worst status of its twin findings (${plural(report.findings.length, "finding")} in all).`
                      : isRuml ? "Counts of results: one rule applied to one twin object. Shares are shares of these results, not a legal compliance rate."
                        : "Counts of the illustrative samples; nothing was evaluated."}
                    {uncounted && uncounted.count > 0 && ` ${plural(uncounted.count, uncounted.what.replace(/s$/, ""), uncounted.what)} of the run are not counted here (listed in the run details).`}
                  </span>
                </p>
                {evaluator && counts.not_applicable > 0 && <ResultShares total={total} count={(s) => counts[s]} unit={unit} />}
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
                      const title = item.finding?.title ?? item.requirement;
                      const meta = [d?.place?.label ?? item.citation, isShacl ? plural(item.findings?.length ?? 0, "finding") : d?.objectName ?? (item.finding ? null : item.property)]
                        .filter(Boolean).join(" · ");
                      return (
                        <li key={item.id} id={`cv-row-${n}`} role="option" aria-selected={on} className={`cv-row cv-${item.status}${on ? " on" : ""}`}
                            onClick={() => select(item.id)}>
                          <StatusPill status={item.status} />
                          {decisions[item.id] && <span className={`cv-row-mark ${decisions[item.id]}`} title={`Locally ${decisions[item.id]}`}>{decisions[item.id] === "accepted" ? "✓" : "×"}</span>}
                          <span className="cv-row-title" title={title}>{title}</span>
                          <span className="cv-row-meta">{meta}{item.finding && <code>{item.finding.ruleId}</code>}</span>
                        </li>
                      );
                    })}
                  </ul>
                )}
                <p className="cv-list-foot">{reviewed > 0 ? `${fmt(reviewed)} of ${fmt(total)} reviewed in this browser session` : "↑ ↓ move through the list"}</p>
              </section>
              <SplitDivider containerRef={benchRef} value={split} minPx={300} label="Resize the result list and the details"
                            onCommit={(f) => { setSplit(f); writeView({ split: f }); }} />
              <div className="cv-detail-pane" ref={detailRef}>
                {detail ?? <div className="cv-detail cv-detail-empty">{evaluator ? "No findings in this category." : "No sample findings in this category."}</div>}
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );
}

/** SHACL: every finding of the rule, one twin entity each, in a readable table (the JSON stays under the provenance). */
function ShaclEvidence({ findings }: { findings: ValidationFinding[] }) {
  const shown = findings.slice(0, 50);
  return (
    <details className="vr-code cv-shacl-evidence" open={findings.length <= 5}>
      <summary>Twin evidence ({plural(findings.length, "finding")})</summary>
      <table className="cv-table">
        <thead><tr><th>Status</th><th>Twin element</th><th>Observed</th><th>Expected</th><th>Explanation</th></tr></thead>
        <tbody>{shown.map((f) => (
          <tr key={f.id}>
            <td><span className={`cv-dot cv-${f.status}`} aria-hidden="true" />{STATUS_META[f.status].label}</td>
            <td><code title={f.provenance?.focusNodeIri ?? undefined}>{f.provenance?.focusNodeIri ? f.provenance.focusNodeIri.split(/[#/]/).pop() : "—"}</code></td>
            <td>{f.observed ?? "—"}</td>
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
    <section className="vr-shares" aria-label="Shares of the results">
      <p><span className="vr-shares-base">Of all {fmt(total)} {unit}</span>
        <span>{[...parts(total), `${pct(notApplicable, total)} not applicable`].join(" · ")}</span></p>
      <p><span className="vr-shares-base">Of the {fmt(applies)} {unit} {unit === "rules" ? "that apply" : "whose rule applies"}</span>
        <span>{parts(applies).join(" · ")}</span>
        <small>not applicable ({fmt(notApplicable)}) left out</small></p>
    </section>
  );
}
