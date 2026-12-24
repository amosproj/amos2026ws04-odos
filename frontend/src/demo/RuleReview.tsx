// The Rule Review page of the extracted rules, one rule at a time, in three panels: on the left the rule navigation (rule
// types, what the rules contain, review status, export), in the centre the selected rule in a structured, human-readable form
// with Accept / Edit / Reject, and on the right the document context (the original PDF and the Rule JSON record; RuleContext.tsx).
// Everything is read from the Rule JSON 3.0 rule set as stored: a part of a rule or a check result is shown only when the
// rule set (or ODOS's own checks) states it.
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon, type IconName } from "../components/Icon";
import { NAME_MISSING, NOT_ACCEPTABLE, REVIEW_NO_BACKEND, REVIEW_STALE, REVIEW_UNAVAILABLE, REVIEW_UNIDENTIFIED, reviewStateLine, type ReviewState } from "./ReviewControls";
import { PageHead } from "./PageHead";
import { useFormInView } from "./useFormInView";
import { RuleStatus } from "./RuleQueue";
import type { SourceHighlight } from "./sourceMap";
import { NUMERIC_OPERATORS, OPERATOR_LABEL, pathKey } from "./ruleEdit";
import {
  FACETS, isScopeItem, pagesLabel, reviewLabel, ruleFacets, typeCounts,
  type Overview, type ReviewFilter, type RuleCategory, type RuleItem,
} from "./ruleResults";
import type { ReviewApi } from "./useRuleReviews";
import type { CorrectionSuggestion, ExportReadiness, OtherReading } from "./live";
import { Rule3View, ScopeView } from "./Rule3View";
import { kind3 } from "./rule3";

// ── progress ───────────────────────────────────────────────────────────────────────────────────────────────────────────

/** How far the review is: decisions of people only. A rule nobody decided is open, whether or not ODOS's checks flagged it. */
export function reviewProgress(ov: Overview, api: ReviewApi) {
  const decided = api.kind === "ready" ? ov.accepted + ov.rejected : api.kind === "stale" ? 0 : ov.reviewed + ov.approved;
  return { decided, total: ov.total, percent: ov.total ? Math.round((decided / ov.total) * 100) : 0 };
}

// ── page header and footer ─────────────────────────────────────────────────────────────────────────────────────────────

/** The accepted rules and whether they can be exported, in one prominent line. The wording is the backend's export plan, not a
 *  computation of the page; the colour only follows its status. */
export function ExportReadinessLine({ accepted, plan }: { accepted: number; plan?: ExportReadiness }) {
  const status = plan?.status ?? (plan ? (plan.ready ? "complete" : plan.accepted > 0 ? "blocked" : "none") : undefined);
  let tone: "ok" | "partial" | "blocked" | "idle" = "idle";
  let text = "Export available once a rule is accepted";
  if (plan?.outdated) text = "Updating the export plan…";
  else if (accepted > 0 && status === "complete") { tone = "ok"; const n = plan?.exportableCount ?? accepted; text = `Export ready: ${n === 1 ? "the accepted rule" : `all ${n} accepted rules`} can be exported`; }
  else if (accepted > 0 && status === "partial") { tone = "partial"; text = `Export partial: ${plan?.exportableCount} of ${plan?.acceptedCount} accepted rules can be exported`; }
  else if (accepted > 0 && status === "blocked") { tone = "blocked"; text = "Export blocked: see the notes below the download button"; }
  return (
    <p className={`rv-readiness ${tone}`} role="status" title={plan?.message}>
      <span className="rv-readiness-n"><strong>{accepted}</strong> accepted</span>
      <span className="rv-readiness-text"><Icon name={tone === "ok" ? "check" : tone === "idle" ? "clock" : "alert"} size={14} />{text}</span>
    </p>
  );
}

/** The title row of the page: how far the review is, whether the accepted rules can be exported, and the way on. */
export function ReviewHead({ total, loading, progress, tally, exportPlan, onContinue }: {
  total: number; /** The decisions are not known yet: no progress is claimed. */ loading?: boolean; progress: { decided: number; percent: number }; tally: { accepted: number; pending: number; rejected: number } | null; exportPlan?: ExportReadiness; onContinue?: () => void;
}) {
  const share = (n: number) => `${total ? (n / total) * 100 : 0}%`;
  return (
    <PageHead title="Rule Review" lead="Compare each rule with its source in the PDF, then accept, edit or reject it."
              actions={(
                <>
                  {loading ? <p className="rv-progress-block rv-progress-text" role="status">Loading the review decisions…</p> : <div className="rv-progress-block">
                    <div className="rv-progress-line">
                      <span className="rv-progress-text"><strong>{progress.decided} / {total}</strong> rules reviewed</span>
                      <span className="rv-seg" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress.percent} aria-label={`${progress.decided} of ${total} rules reviewed`}>
                        {tally ? <><span className="accepted" style={{ width: share(tally.accepted) }} /><span className="rejected" style={{ width: share(tally.rejected) }} /></> : <span className="accepted" style={{ width: `${progress.percent}%` }} />}
                      </span>
                      {tally && tally.rejected > 0 && <span className="rv-tally-rejected">{tally.rejected} rejected</span>}
                    </div>
                    {tally && <ExportReadinessLine accepted={tally.accepted} plan={exportPlan} />}
                  </div>}
                  {onContinue && <button type="button" className={`btn${total > 0 && progress.decided === total ? " primary" : ""}`} onClick={onContinue}>Continue to Compliance Validation<Icon name="chevron-right" size={16} /></button>}
                </>
              )} />
  );
}

// ── left panel: rule navigation ────────────────────────────────────────────────────────────────────────────────────────

const TYPE_ICON: Record<string, IconName> = {
  definition: "book", obligation: "check-square", prohibition: "ban", permission: "check", recommendation: "info",
  derogation: "branch", scope: "cube",
};
const TYPE_PLURAL: Record<string, string> = {
  definition: "Definitions", obligation: "Obligations", prohibition: "Prohibitions", permission: "Permissions",
  recommendation: "Recommendations",
  derogation: "Derogations", scope: "Scopes",
};
const FACET_UI: Record<(typeof FACETS)[number], { label: string; icon: IconName; title: string }> = {
  conditions: { label: "With conditions", icon: "branch", title: "Rules whose applicability states conditions or scope exclusions" },
  exceptions: { label: "With exceptions", icon: "alert", title: "Rules that state at least one exception" },
  thresholds: { label: "Limits / thresholds", icon: "chart", title: "Rules with a numeric requirement (parameter, operator, value)" },
};
export const STATUS_LABEL: Record<ReviewFilter, string> = {
  all: "All statuses", pending: "Pending", accepted: "Accepted", rejected: "Rejected", edited: "Edited", flagged: "Potential issues", assess: "Requires human judgement", clear: "No issues detected", invalid: "Invalid Rule JSON", reviewed: "Reviewed (in file)",
};

interface SidebarProps {
  ov: Overview;
  api: ReviewApi;
  items: RuleItem[];
  category: RuleCategory;
  onCategory: (c: RuleCategory) => void;
  filters: ReviewFilter[];
  filter: ReviewFilter;
  onFilter: (f: ReviewFilter) => void;
  /** Rules of the chosen category with this status. */
  countOf: (f: ReviewFilter) => number;
  search: string;
  onSearch: (q: string) => void;
  /** Rules left in the list by the current filters and search. */
  shown: number;
  exporting: boolean;
  onDownload: () => void;
  /** What stands behind the ⋯ button. */
  menu: ReactNode;
  /** The rule list. */
  children: ReactNode;
}

const STATUS_ICON: Record<ReviewFilter, IconName> = { all: "layers", pending: "clock", accepted: "check", rejected: "x", edited: "edit", flagged: "alert", assess: "user", clear: "check", invalid: "braces", reviewed: "check-square" };
/** The reviewer's own states are always on screen; the checks and the kinds of rule are behind "More filters". */
const CHECK_FILTERS: ReviewFilter[] = ["flagged", "assess", "clear", "invalid"];

export function ReviewSidebar({ ov, api, items, category, onCategory, filters, filter, onFilter, countOf, search, onSearch, shown, exporting, onDownload, menu, children }: SidebarProps) {
  const ready = api.kind === "ready";
  const accepted = ready ? api.data.counts.accepted : 0;
  const exportInfo = ready ? api.data.export : undefined;
  const setProblems = ready ? api.data.setIssues?.length ?? 0 : 0; // a problem of the rule set itself (a declaration, a scope) blocks the export too
  const types = useMemo(() => typeCounts(items), [items]);
  const scopes = useMemo(() => items.filter(isScopeItem).length, [items]); // listed and reviewed like rules, but not counted as rules
  const facets = useMemo(() => {
    const all = items.filter((r) => !isScopeItem(r)).map((r) => ruleFacets(r.effective)); // a scope is not a rule: it has no facets
    return FACETS.map((f) => ({ facet: f, count: all.filter((x) => x[f]).length })).filter((f) => f.count > 0);
  }, [items]);
  const cat = (key: RuleCategory, label: string, icon: IconName, count: number, title?: string) => (
    <li key={key}>
      <button type="button" className="rv-nav-row" aria-pressed={category === key} onClick={() => onCategory(key)} title={title}>
        <Icon name={icon} size={15} /><span className="rv-nav-label">{label}</span><span className="rv-count">{count}</span>
      </button>
    </li>
  );
  const statusRow = (f: ReviewFilter) => (
    <li key={f}>
      <button type="button" className={`rv-nav-row rv-status-row ${f}`} aria-pressed={filter === f} onClick={() => onFilter(f)}>
        <span className={`rm-dot ${f}`} aria-hidden="true"><Icon name={STATUS_ICON[f]} size={11} /></span>
        <span className="rv-nav-label">{STATUS_LABEL[f]}</span>{(f === "all" || api.kind !== "loading") && <span className="rv-count">{countOf(f)}</span>}
      </button>
    </li>
  );
  const checks = CHECK_FILTERS.filter((f) => filters.includes(f));
  const more = [checks.includes(filter) ? STATUS_LABEL[filter] : null, category === "all" ? null : category.startsWith("type:") ? TYPE_PLURAL[category.slice(5)] ?? category.slice(5).replace(/_/g, " ") : FACET_UI[category.slice(4) as (typeof FACETS)[number]]?.label].filter(Boolean);
  return (
    <aside className="rv-side" aria-label="Rule navigation">
      <div className="rv-side-head">
        <h2>Rules ({ov.total})</h2>
        {menu}
      </div>
      <label className="rex-search rv-find">
        <Icon name="search" size={14} />
        <input type="search" placeholder="Find a rule…" value={search} onChange={(e) => onSearch(e.target.value)} aria-label="Find a rule by title or citation" />
      </label>
      <ul className="rv-states" aria-label="Review status">{filters.filter((f) => !CHECK_FILTERS.includes(f)).map(statusRow)}</ul>
      <details className="rv-more">
        <summary>More filters{more.length > 0 && <strong> · {more.join(", ")}</strong>}</summary>
        {checks.length > 0 && <><h3 className="rv-side-h" id="rv-checks-h">Automatic checks</h3><ul className="rv-nav" aria-labelledby="rv-checks-h">{checks.map(statusRow)}</ul></>}
        <h3 className="rv-side-h" id="rv-types-h">Rule types</h3>
        <ul className="rv-nav" aria-labelledby="rv-types-h">
          {cat("all", "All rules", "layers", ov.total)}
          {types.map(({ type, count }) => cat(`type:${type}`, TYPE_PLURAL[type] ?? type.replace(/_/g, " "), TYPE_ICON[type] ?? "file", count, `Rule type: ${type.replace(/_/g, " ")}`))}
        </ul>
        {facets.length > 0 && <>
          <h3 className="rv-side-h" id="rv-facets-h">Contains</h3>
          <ul className="rv-nav" aria-labelledby="rv-facets-h">{facets.map(({ facet, count }) => cat(`has:${facet}`, FACET_UI[facet].label, FACET_UI[facet].icon, count, FACET_UI[facet].title))}</ul>
        </>}
      </details>
      <p className="rv-side-count" role="status">
        <span>{shown < items.length ? `${shown} of ${items.length} match` : scopes > 0 ? `All ${ov.total} rules and ${scopes} scope${scopes === 1 ? "" : "s"}` : `All ${ov.total} rules`}</span>
        {(filter !== "all" || category !== "all" || search.trim()) && <button type="button" className="link" onClick={() => { onFilter("all"); onCategory("all"); onSearch(""); }}>Clear</button>}
      </p>
      {children}
      {ready && (
        <div className="rv-side-foot">
          <button type="button" className="btn" disabled={accepted === 0 || exporting || !!exportInfo?.outdated || exportInfo?.status === "blocked"} onClick={onDownload}
                  title={exportInfo?.message ?? (accepted > 0 ? "The accepted rules as a self-contained Rule JSON 3.0 rule set (status approved); rejected and open rules are not included" : "No rule has been accepted yet")}>
            <Icon name="download" size={16} />Download approved rules{exportInfo?.status === "partial" || exportInfo?.status === "blocked" ? ` (${exportInfo.exportableCount} of ${exportInfo.acceptedCount})` : accepted > 0 ? ` (${accepted})` : ""}
          </button>
          {exportInfo && (exportInfo.accepted > 0 || exportInfo.outdated) && (exportInfo.status
            ? <ExportPlanNote plan={exportInfo} onFilter={onFilter} onCategory={onCategory} />
            : exportInfo.blockedBy.length > 0 // an older backend without the export plan
              ? <p className="rv-exportnote blocked" role="status"><Icon name="braces" size={14} /><span>Export blocked: {exportInfo.blockedBy.length} accepted {exportInfo.blockedBy.length === 1 ? "rule is" : "rules are"} not valid Rule JSON 3.0 within the rule set. <button type="button" className="link" onClick={() => onFilter("invalid")}>Show {exportInfo.blockedBy.length === 1 ? "it" : "them"}</button></span></p>
              : (exportInfo.blockedByScopes?.length ?? 0) > 0
                ? <p className="rv-exportnote blocked" role="status"><Icon name="cube" size={14} /><span>Export blocked: {exportInfo.blockedByScopes!.length} {exportInfo.blockedByScopes!.length === 1 ? "scope decides" : "scopes decide"} where accepted rules apply but {exportInfo.blockedByScopes!.length === 1 ? "is" : "are"} not accepted ({exportInfo.blockedByScopes!.map((k) => k.slice(6)).join(", ")}). <button type="button" className="link" onClick={() => onCategory("type:scope")}>Review the scopes</button></span></p>
                : setProblems > 0 && <p className="rv-exportnote blocked" role="status"><Icon name="braces" size={14} /><span>Export blocked: the rule set itself has {setProblems} problem{setProblems === 1 ? "" : "s"} (a declaration or a scope), listed above the rules.</span></p>
          )}
        </div>
      )}
    </aside>
  );
}

/** The backend's export plan in the sidebar: its own summary, the accepted rules it leaves out and why, and what an exported
 *  requirement is exported without. Nothing here is computed by the page. */
function ExportPlanNote({ plan, onFilter, onCategory }: { plan: ExportReadiness; onFilter: (f: ReviewFilter) => void; onCategory: (c: RuleCategory) => void }) {
  if (plan.outdated) return <p className="rv-exportnote" role="status"><Icon name="clock" size={14} /><span>Updating the export plan…</span></p>;
  const excluded = plan.excluded ?? [];
  const kind = plan.status === "complete" ? "ok" : plan.status === "partial" ? "partial" : "blocked";
  return (
    <div className={`rv-exportnote ${kind}`} role="status">
      <p><Icon name={kind === "ok" ? "check" : kind === "partial" ? "alert" : "braces"} size={14} /><span>{plan.message}</span></p>
      {plan.status === "partial" && <p className="rex-muted">The download asks you to confirm that these rules are left out; a validation with it covers only the exported rules.</p>}
      {excluded.length > 0 && (
        <details className="rv-excluded">
          <summary>{excluded.length} accepted {excluded.length === 1 ? "rule is" : "rules are"} not exported</summary>
          <ul>{excluded.map((e) => <li key={e.id}><code>{e.id}</code>: {e.reasons[0]?.issues?.[0] ?? e.reasons[0]?.message}{e.reasons.length > 1 ? ` (+${e.reasons.length - 1})` : ""}</li>)}</ul>
          {plan.blockedBy.length > 0 && <button type="button" className="link" onClick={() => onFilter("invalid")}>Show the invalid rules</button>}
          {(plan.blockedByScopes?.length ?? 0) > 0 && <button type="button" className="link" onClick={() => onCategory("type:scope")}>Review the scopes</button>}
        </details>
      )}
      {(plan.omittedDerogations?.length ?? 0) > 0 && (
        <p className="rex-muted"><Icon name="info" size={14} />{plan.omittedDerogations!.map((o) => `${o.rule} is exported without derogation ${o.derogation}: ${o.reviewer ?? "a reviewer"} decided that the exception does not apply${o.justification ? ` (“${o.justification}”)` : ""}`).join("; ")}.</p>
      )}
    </div>
  );
}

/** Asks before an export that leaves out accepted rules: it names them and why, and the reviewer confirms exactly this plan
 *  (its `planSha256` goes with the request, so the backend refuses it once the plan has changed). */
export function PartialExportConfirm({ plan, onConfirm, onCancel }: { plan: ExportReadiness; onConfirm: (planSha256: string) => void; onCancel: () => void }) {
  const [understood, setUnderstood] = useState(false);
  const excluded = plan.excluded ?? [];
  return (
    <Dialog title="Export only part of the accepted rules?" onClose={onCancel}>
      <p>{plan.message}</p>
      <ul className="rv-confirm-list">
        {excluded.map((e) => <li key={e.id}><code>{e.id}</code>: {e.reasons.map((r) => r.issues?.[0] ?? r.message).join("; ")}</li>)}
      </ul>
      <p className="rex-muted">The file says that it is partial. A validation with it covers only the {plan.exportableCount} exported rules: the requirements above are not checked, and their absence is not a finding of compliance.</p>
      <label className="rex-check"><input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />I understand that these {excluded.length} accepted {excluded.length === 1 ? "rule is" : "rules are"} not in the export</label>
      <div className="rex-actions">
        <button type="button" className="btn primary" disabled={!understood || !plan.planSha256} onClick={() => plan.planSha256 && onConfirm(plan.planSha256)}>
          <Icon name="download" size={16} />Download {plan.exportableCount} of {plan.acceptedCount} rules
        </button>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
      </div>
    </Dialog>
  );
}

// ── centre panel: the selected rule ────────────────────────────────────────────────────────────────────────────────────

interface CardProps {
  rule: RuleItem;
  position: number;
  count: number;
  scope: string | null;
  onPrevious: () => void;
  onNext: () => void;
  onShowInPdf?: (elementId: string) => void;
  /** Shows a source passage in the PDF panel on this page. */
  onGoToSource?: (elementId: string) => void;
  /** The rule's cited passages, verified (sourceMap.ts). */
  highlights: SourceHighlight[];
  /** Opens another rule of the set (Rule JSON 3.0: a derogation, a dependency, a reference). */
  onSelectRule?: (id: string) => void;
  unsaved?: boolean;
  review: ReviewState;
  reviewer: string;
  onReviewer: (name: string) => void;
  /** Go on to the next pending rule after a decision (the same option as in the rule list). */
  advance?: boolean;
  onAdvance?: (on: boolean) => void;
}

export function ReviewMain({ rule, position, count, scope, onPrevious, onNext, onShowInPdf, onGoToSource, highlights, review, reviewer, onReviewer, advance, onAdvance, onSelectRule, unsaved }: CardProps) {
  const isScope = isScopeItem(rule);
  const kind = isScope ? "Scope" : kind3(rule.effective);
  const takeOver = review.api.kind === "ready" && review.form === null ? (record: Record<string, unknown>) => review.openEdit(record) : undefined;
  return (
    <section className="rv-center" aria-label="Review rule">
      <header className="rv-center-head">
        <nav className="rex-pager" aria-label="Rule navigation">
          <button type="button" className="rv-iconbtn" onClick={onPrevious} disabled={position <= 1} aria-label="Previous rule" title="Previous rule (←)"><Icon name="chevron-left" size={16} /></button>
          <button type="button" className="rv-iconbtn" onClick={onNext} disabled={position >= count} aria-label="Next rule" title="Next rule (→)"><Icon name="chevron-right" size={16} /></button>
          <span className="rex-pager-pos" aria-live="polite">{isScope ? "Scope · item" : "Rule"} {position} of {count}{scope ? <small> · {scope}</small> : null}</span>
        </nav>
        <div className="rv-chips">
          <span className={`rex-kind${rule.type === "definition" ? " definition" : ""}`}>{kind}</span>
          <SourceButtons highlights={highlights} onShowInPdf={onShowInPdf} onGoToSource={onGoToSource} />
        </div>
      </header>
      <article className="rv-card" aria-label={rule.title}>
        <h2 className="rv-title">{rule.title}</h2>
        <div className="rv-meta">
          <RuleStatus rule={rule} unsaved={unsaved} />
          <span className="rv-meta-id">{isScope ? "Scope ID" : "Rule ID"} <code className="rv-id">{isScope ? String(rule.effective.id ?? rule.id) : rule.id}</code></span>
        </div>
        {isScope ? <ScopeView scope={rule} onSelectRule={onSelectRule} onShowInPdf={onGoToSource ?? onShowInPdf} />
          : <><GoverningScopes ruleId={rule.id} api={review.api} onSelectRule={onSelectRule} /><Rule3View rule={rule} onSelectRule={onSelectRule} onShowInPdf={onGoToSource ?? onShowInPdf} /></>}
        {review.entry?.suggestion && <SuggestionPanel suggestion={review.entry.suggestion} noun={isScope ? "scope" : "rule"} onUse={takeOver} />}
        {(review.entry?.otherReadings ?? []).map((reading, i) => <OtherReadingPanel key={i} reading={reading} noun={isScope ? "scope" : "rule"} onUse={takeOver} />)}
        <Decision review={review} reviewer={reviewer} onReviewer={onReviewer} advance={advance} onAdvance={onAdvance} />
      </article>
    </section>
  );
}

/** 3.0: scopes that are not reviewed, were rejected, changed since their decision, or hold exclusions not expressed as logic.
 *  Until a scope is accepted, whether the rules it governs apply has not been checked by a person, and they are not exported. */
export function ScopeWarning({ api, onReview }: { api: ReviewApi; onReview: () => void }) {
  if (api.kind !== "ready" || !api.data.scopes) return null;
  const scopes = Object.values(api.data.scopes);
  const open = scopes.filter((e) => e.state !== "accepted");
  const unresolved = scopes.filter((e) => (e.unresolvedExclusions?.length ?? 0) > 0 || e.unresolvedCondition);
  if (!open.length && !unresolved.length) return null;
  const governed = new Set(open.flatMap((e) => e.affectedRules ?? []));
  const exclusions = scopes.reduce((n, e) => n + (e.unresolvedExclusions?.length ?? 0), 0);
  return (
    <div className="alert warn rv-scope-warning" role="status" aria-label="Scope review">
      <Icon name="cube" size={14} />
      <span>
        {open.length > 0 && <>{open.length} of {scopes.length} {scopes.length === 1 ? "scope" : "scopes"} {open.length === 1 ? "is" : "are"} not accepted{open.some((e) => e.stale) ? " (or changed since the decision)" : ""}
          {governed.size > 0
            ? <>: {open.length === 1 ? "it decides" : "they decide"} where {governed.size} {governed.size === 1 ? "rule applies, which cannot be evaluated reliably and is" : "rules apply, which cannot be evaluated reliably and are"} not exported until {open.length === 1 ? "it is" : "they are"} accepted. </>
            : <> ({open.length === 1 ? "it governs" : "they govern"} no rule of this set). </>}</>}
        {exclusions > 0 && <>{exclusions} {exclusions === 1 ? "exclusion is" : "exclusions are"} not expressed as logic (unresolved){unresolved.some((e) => e.unresolvedCondition) ? ", and a scope condition is partly unresolved" : ""}: a person decides those cases. </>}
        {!exclusions && unresolved.some((e) => e.unresolvedCondition) && <>A scope condition is partly not expressed as logic: a person decides those cases. </>}
        <button type="button" className="link" onClick={onReview}>Review the scopes</button>
      </span>
    </div>
  );
}

const SCOPE_STATE: Record<string, string> = { accepted: "accepted", rejected: "rejected", pending: "not reviewed" };

/** 3.0: the scopes that decide where this rule applies, with their review state. A rule whose scope is not accepted cannot be
 *  exported: whether it applies has not been reviewed. */
function GoverningScopes({ ruleId, api, onSelectRule }: { ruleId: string; api: ReviewApi; onSelectRule?: (id: string) => void }) {
  if (api.kind !== "ready" || !api.data.scopes) return null;
  const governing = Object.entries(api.data.scopes).filter(([, e]) => e.affectedRules?.includes(ruleId));
  if (!governing.length) {
    // the rule set states where the document applies, but none of its scopes reaches this rule: it would apply everywhere
    if (!Object.keys(api.data.scopes).length) return null;
    return (
      <div className="r3-governing open" role="note" aria-label="Scopes that govern this rule">
        <Icon name="alert" size={14} /><span>No scope of this rule set governs this rule: the applicability the document states (and its exclusions)
          does not reach it, so it would apply to every object of its kind. Check whether that is right; the scope findings name the kinds of
          objects a scope cannot reach.</span>
      </div>
    );
  }
  const open = governing.filter(([, e]) => e.state !== "accepted");
  return (
    <div className={`r3-governing${open.length ? " open" : ""}`} role="note" aria-label="Scopes that govern this rule">
      <Icon name="cube" size={14} /><span>Where it applies is decided by</span>
      {governing.map(([key, e]) => (
        <span key={key}>
          {onSelectRule ? <button type="button" className="r3-rulelink" onClick={() => onSelectRule(key)} title={`Open scope ${key.slice(6)}`}>{key.slice(6)}</button> : key.slice(6)}
          {" "}<span className={`r3-scope-state ${e.state}`}>{e.stale ? "changed since its decision" : SCOPE_STATE[e.state] ?? e.state}{e.unresolvedExclusions?.length ? ` · ${e.unresolvedExclusions.length} unresolved exclusion${e.unresolvedExclusions.length === 1 ? "" : "s"}` : ""}</span>
        </span>
      ))}
      {open.length > 0 && <span className="r3-muted">This rule is not exported until {open.length === 1 ? "that scope is" : "those scopes are"} accepted.</span>}
    </div>
  );
}

/** The rule's source as compact controls beside the citation: show the passage in the PDF panel, or open it in Document Review.
 *  How precisely the PDF highlight can show it is in the button's tooltip and the PDF legend; a cited passage that is not in the
 *  opened document is never hidden: it gets a visible warning chip. */
function SourceButtons({ highlights, onShowInPdf, onGoToSource }: { highlights: SourceHighlight[]; onShowInPdf?: (elementId: string) => void; onGoToSource?: (elementId: string) => void }) {
  const primary = highlights.filter((h) => h.role === "primary");
  const main = primary.length ? primary : highlights.slice(0, 1);
  const target = main.find((h) => h.element) ?? null;
  const missing = highlights.filter((h) => !h.element);
  const precision = main.filter((h) => h.element).map((h) => `${h.label}${h.sentenceLabel ? ` · ${h.sentenceLabel}` : ""}: ${h.precision === "element" ? "exact" : `whole element, not sentence-precise${h.reason ? ` (${h.reason})` : ""}`}`).join("\n");
  const pages = pagesLabel(main.flatMap((h) => h.pages));
  return (
    <>
      {onGoToSource && (
        <button type="button" className="rv-iconbtn rv-goto" disabled={!target} onClick={() => target && onGoToSource(target.elementId)}
                aria-label="Go to source" title={target ? `Go to source${pages ? ` (${pages})` : ""}\n${precision}` : "This passage is not part of the opened document"}>
          <Icon name="fit" size={16} />
        </button>
      )}
      <button type="button" className="rv-iconbtn rex-view-btn" disabled={!target || !onShowInPdf} onClick={() => target && onShowInPdf?.(target.elementId)}
              aria-label="View in document" title={target ? "View in document: opens Document Review with this passage highlighted" : "This passage is not part of the opened document"}>
        <Icon name="open" size={16} />
      </button>
      {(main.length === 0 || missing.length > 0) && (
        <span className="rv-srcwarn" role="note" title={main.length === 0 ? "This rule names no passage of the document." : missing.map((h) => `${h.label}: ${h.reason ?? "not part of the opened document"}`).join("\n")}>
          <Icon name="alert" size={14} />{main.length === 0 ? "No source" : `${missing.length} source${missing.length > 1 ? "s" : ""} not found`}
        </span>
      )}
    </>
  );
}
// ── a correction suggestion ────────────────────────────────────────────────────────────────────────────────────────────

interface OfferProps { noun: string; onUse?: (record: Record<string, unknown>) => void }

/** A semantic correction the extraction kept for the reviewer: what it would change and why. It is not in force: the record
 *  above is as extracted, with its findings. "Edit with suggestion" opens the JSON editor with the suggested record. */
function SuggestionPanel({ suggestion, noun, onUse }: OfferProps & { suggestion: CorrectionSuggestion }) {
  return (
    <Offer label="Correction suggestion" title={`Correction suggestion (not applied): it would change the ${suggestion.changes.join(", ") || "record"} of this ${noun}.`}
      offer={suggestion} action="Edit with suggestion" onUse={onUse}>
      A model proposed this correction for {suggestion.problems.join(", ") || "a problem of the checks"}{suggestion.resolves.length ? `; the suggested ${noun} no longer has ${suggestion.resolves.join(", ")}` : ""}.
      It changes what the {noun} states, so it is applied only if you take it over. The {noun} above is as extracted, with its findings.
    </Offer>
  );
}

/** What another extraction of the same passage read there. The record above stays in force until the reviewer takes it over. */
function OtherReadingPanel({ reading, noun, onUse }: OfferProps & { reading: OtherReading }) {
  return (
    <Offer label="Another reading" title={`Another extraction read this ${noun} with a different ${reading.changes.join(", ") || "record"} (not applied).`}
      offer={reading} action="Edit with this reading" onUse={onUse}>
      Both versions state the same passage. The {noun} above stays in force: compare both with the text, and take this one over if it is the right one.
    </Offer>
  );
}

/** A record that is not in force, which an edit can take over. */
function Offer({ label, title, offer, action, onUse, children }: { label: string; title: string; offer: OtherReading; action: string; onUse?: OfferProps["onUse"]; children: ReactNode }) {
  const declared = [...Object.keys(offer.declarations?.entities ?? {}), ...Object.keys(offer.declarations?.facts ?? {})];
  return (
    <details className="alert rv-suggestion" aria-label={label}>
      <summary><Icon name="info" size={14} />{title}</summary>
      <p>{children}</p>
      {declared.length > 0 && <p className="rex-muted">It declares {declared.map((d, i) => <span key={d}>{i ? ", " : ""}<code>{d}</code></span>)}; they are declared with your edit when it uses them.</p>}
      <pre className="rv-suggestion-json">{JSON.stringify(offer.record, null, 2)}</pre>
      {onUse && <div className="rex-actions"><button type="button" className="btn small" onClick={() => onUse(offer.record)}><Icon name="edit" size={14} />{action}</button></div>}
    </details>
  );
}

// ── decision ───────────────────────────────────────────────────────────────────────────────────────────────────────────

/** The decision: a bar that stays at the bottom of the card. A form (why it is rejected, the editor) opens above it, in view
 *  and with the focus in it, and the bar then holds that form's own buttons. */
function Decision({ review, reviewer, onReviewer, advance, onAdvance }: { review: ReviewState; reviewer: string; onReviewer: (name: string) => void; advance?: boolean; onAdvance?: (on: boolean) => void }) {
  const { api, entry, busy, form, reason, rejection, change, cancel, openForm, send, openEdit, saveEdit, setError, error, rule, jobId, scopeUncertainty } = review;
  const isScope = isScopeItem(rule);
  const noun = isScope ? "scope" : "rule";
  const ready = api.kind === "ready" && !!entry;
  const off = !ready || busy;
  const offTitle = api.kind === "stale" ? "The extraction has changed; reload the results" : api.kind === "loading" ? "Loading the review state" : !ready ? REVIEW_UNAVAILABLE : undefined;
  const state = reviewStateLine(entry);
  const nameMissing = error === NAME_MISSING;
  const derogation = !isScope && rule.type === "derogation";
  const notApplicable = derogation && rejection === "not_applicable";
  const { ref: formRef, ask } = useFormInView(form);
  return (
    <section className="rex-decide" aria-label="Your decision">
      {ready && form && (
        <div className="rex-form" ref={formRef}>
          {form === "edit" ? <EditForm review={review} /> : form === "reject" ? <>
            {/* a derogation is rejected either as wrongly extracted (the exception still applies) or as an exception that does not apply */}
            {derogation && (
              <fieldset className="rv-rejectkind">
                <legend>What does the rejection say about the exception?</legend>
                <label className="rex-check"><input type="radio" name="rejection" checked={rejection === "extraction_error"} onChange={() => change({ rejection: "extraction_error" })} />
                  <span><strong>Incorrectly extracted.</strong> The text makes this exception, but the record is wrong. The requirements it changes stay out of the export until the derogation is corrected (edit it and accept it).</span></label>
                <label className="rex-check"><input type="radio" name="rejection" checked={rejection === "not_applicable"} onChange={() => change({ rejection: "not_applicable" })} />
                  <span><strong>The exception does not apply.</strong> The requirements it changes are exported without it; your reason is recorded as the justification and named in the export.</span></label>
              </fieldset>
            )}
            {!notApplicable && (entry.requiredBy?.length ?? 0) > 0 && <p className="rex-muted rv-depnote"><Icon name="alert" size={14} />Rejecting it leaves {entry.requiredBy!.length} accepted {entry.requiredBy!.length === 1 ? "rule" : "rules"} out of the export, because {entry.requiredBy!.length === 1 ? "it needs" : "they need"} this {noun}{derogation ? " (the exception still applies)" : ""}: {entry.requiredBy!.join(", ")}.</p>}
            {notApplicable && (entry.exportedWithoutIt?.length ?? 0) > 0 && <p className="rex-muted rv-depnote"><Icon name="alert" size={14} />{entry.exportedWithoutIt!.join(", ")} will be exported without this exception, as stricter requirements. Choose this only if the exception does not apply.</p>}
            <label className="rex-field"><span>{notApplicable ? "Why does the exception not apply? (required, recorded in the export)" : `Why is this ${noun} incorrect? (required)`}</span>
              <textarea rows={3} value={reason} maxLength={2000} onChange={(e) => change({ reason: e.target.value })} /></label>
          </> : <>
            <p className="rex-muted rv-depnote"><Icon name="alert" size={14} />A check cannot decide all of this scope ({scopeUncertainty.join("; ")}), so whether the rules it governs apply is uncertain for some cases. Accept only if that is acceptable for the export, and say why; otherwise edit the scope.</p>
            <label className="rex-field"><span>Why can this scope be accepted as it is? (required)</span>
              <textarea rows={3} value={reason} maxLength={2000} onChange={(e) => change({ reason: e.target.value })} /></label>
          </>}
        </div>
      )}
      {ready && !isScope && (entry.blockedByDependency?.length ?? 0) > 0 && (
        <p className="alert warn rv-depnote" role="note"><Icon name="alert" size={14} />This rule depends on {entry.blockedByDependency!.length === 1 ? "a rule that is" : "rules that are"} not valid Rule JSON 3.0 ({entry.blockedByDependency!.join(", ")}). It is not exported until {entry.blockedByDependency!.length === 1 ? "that rule is" : "they are"} fixed, even when accepted.</p>
      )}

      <div className="rv-actionbar">
        {error && <div className="alert error" role="alert">{error}</div>}
        {!form && state && <p className={`rex-decided ${entry?.state ?? ""}`} role="status"><Icon name={entry?.state === "accepted" ? "check" : entry?.state === "rejected" ? "x" : "edit"} size={16} />{state}</p>}
        {!form && entry && entry.state !== "pending" && entry.reason && <p className="rex-muted rex-decided-reason">Reason: {entry.reason}</p>}
        <h2 className="sr-only">Is this {noun} correct?</h2>
        {ready && form ? (
          <div className="rex-actions">
            {form === "edit" && <>
              <button type="button" className="btn primary" disabled={busy} onClick={() => saveEdit()}>Save edit</button>
              <button type="button" className="btn" disabled={busy} onClick={() => saveEdit(true)}>Save and accept</button>
            </>}
            {form === "reject" && <button type="button" className="btn danger" disabled={busy || !reason.trim()} onClick={() => void send("reject", { reason: reason.trim(), ...(derogation ? { rejection } : {}) })}>{notApplicable ? "Record: exception does not apply" : `Reject ${noun}`}</button>}
            {form === "accept" && <button type="button" className="btn primary" disabled={busy || !reason.trim()} onClick={() => void send("accept", { reason: reason.trim() })}>Accept scope</button>}
            <button type="button" className="btn" disabled={busy} onClick={cancel}>Cancel</button>
          </div>
        ) : (
          <div className="rex-choices" role="group" aria-label="Review actions">
            <button type="button" className="rex-choice yes" disabled={off || entry?.state === "accepted" || !!review.issues} title={review.issues ? NOT_ACCEPTABLE : offTitle ?? (scopeUncertainty.length ? "The scope is correct as far as it is expressed (asks for a reason: a check cannot decide all of it)" : `The ${noun} is correct`)}
                    onClick={() => (scopeUncertainty.length ? ask(() => openForm("accept")) : void send("accept"))}><Icon name="check" size={17} />Accept</button>
            <button type="button" className="rex-choice" disabled={off} title={offTitle ?? `Change the ${noun}`} onClick={() => ask(() => openEdit())}><Icon name="edit" size={16} />Edit</button>
            <button type="button" className="rex-choice no" disabled={off || entry?.state === "rejected"} title={offTitle ?? `The ${noun} is incorrect (asks for a reason)`} onClick={() => ask(() => openForm("reject"))}><Icon name="x" size={17} />Reject</button>
          </div>
        )}
        {ready ? (
          <div className="rex-decide-foot">
            <label className={`rex-name${nameMissing ? " missing" : ""}`}>
              <span>Reviewing as</span>
              <input type="text" value={reviewer} maxLength={100} onChange={(e) => { onReviewer(e.target.value); if (nameMissing) setError(null); }} placeholder="Your name" autoComplete="name"
                     aria-invalid={nameMissing || undefined} title="Your name is saved with each decision. It is not checked by a login." aria-label="Reviewing as (your name, saved with each decision)" />
            </label>
            {!form && entry.edited && <button type="button" className="btn small" disabled={busy} onClick={() => void send("reset")} title="Back to the extracted rule; the edit stays in the history"><Icon name="refresh" size={14} />Reset edit</button>}
            {!form && onAdvance && <label className="rex-check rv-auto"><input type="checkbox" checked={!!advance} onChange={(e) => onAdvance(e.target.checked)} />Then open the next pending rule</label>}
          </div>
        ) : (
          <ReviewUnavailable api={api} rule={rule} hasJob={!!jobId} />
        )}
      </div>
    </section>
  );
}

function ReviewUnavailable({ api, rule, hasJob }: { api: ReviewApi; rule: RuleItem; hasJob: boolean }) {
  if (api.kind === "loading") return <p className="rex-muted rex-center" role="status">Loading the review state…</p>;
  if (api.kind === "stale") return <div className="alert warn rex-stale" role="status"><Icon name="info" size={14} /><p>{api.unidentified ? REVIEW_UNIDENTIFIED : REVIEW_STALE}</p></div>;
  return (
    <p className="rex-muted rex-center"><Icon name="lock" size={14} />{hasJob ? REVIEW_UNAVAILABLE : REVIEW_NO_BACKEND} This rule stays “{reviewLabel(rule.reviewStatus)}”.{api.kind === "unavailable" && api.reason ? ` ${api.reason}` : ""}</p>
  );
}

function EditForm({ review }: { review: ReviewState }) {
  const { fields, edit, setValue, change, switchEditor, reason } = review;
  if (!edit) return null;
  const simple = edit.mode === "simple";
  return (
    <>
      <div className="rex-edit-head">
        <p className="rex-form-title">{simple ? "Edit the values of this rule" : "Advanced editor (Rule JSON)"}</p>
        {fields.length > 0 && <button type="button" className="btn small" onClick={() => switchEditor(simple ? "json" : "simple")}>{simple ? "Advanced editor" : "Simple editor"}</button>}
      </div>
      {simple ? (
        <div className="rex-fields">
          {fields.map((f) => {
            const key = pathKey(f.path);
            const v = edit.values[key];
            return (
              <label key={key} className={`rex-field${f.kind === "text" || f.kind === "longtext" ? " wide" : ""}`}>
                <span>{f.label}{f.unit ? ` (${f.unit})` : ""}</span>
                {f.kind === "boolean" ? (
                  <select value={v === true ? "yes" : "no"} onChange={(e) => setValue(f, e.target.value === "yes")}><option value="yes">yes</option><option value="no">no</option></select>
                ) : f.kind === "operator" ? (
                  <select value={String(v)} onChange={(e) => setValue(f, e.target.value)}>{NUMERIC_OPERATORS.map((o) => <option key={o} value={o}>{OPERATOR_LABEL[o]}</option>)}</select>
                ) : f.kind === "longtext" || String(v ?? "").length > 80 ? (
                  <textarea rows={3} value={String(v ?? "")} onChange={(e) => setValue(f, e.target.value)} />
                ) : (
                  <input type="text" inputMode={f.kind === "text" ? undefined : "decimal"} value={String(v ?? "")} onChange={(e) => setValue(f, e.target.value)} />
                )}
              </label>
            );
          })}
          <p className="rex-muted rex-small">Conditions, exceptions and the structure of the rule are changed in the advanced editor.</p>
        </div>
      ) : (
        <>
          {fields.length === 0 && <p className="rex-muted rex-small">This rule has no values that can be changed in a simple form, so it is edited as Rule JSON.</p>}
          <label className="rex-field"><span>Rule JSON</span>
            <textarea className="rex-editor" rows={14} spellCheck={false} value={edit.json} onChange={(e) => change({ edit: { ...edit, json: e.target.value } })} aria-label="Edited Rule JSON" /></label>
        </>
      )}
      <label className="rex-field"><span>Reason for the change (optional)</span>
        <input type="text" value={reason} maxLength={2000} onChange={(e) => change({ reason: e.target.value })} /></label>
      <p className="rex-muted rex-small"><Icon name="info" size={14} />The extracted rule is kept beside your edit. “Save edit” leaves the rule pending; “Save and accept” also approves the edited version, which is then exported.</p>
    </>
  );
}

// ── small parts ────────────────────────────────────────────────────────────────────────────────────────────────────────

/** A modal panel (the rule list, the help): closes on Escape and on the close button; focus moves into it and back. */
export function Dialog({ title, onClose, children, className = "" }: { title: string; onClose: () => void; children: ReactNode; className?: string }) {
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    panel.current?.querySelector<HTMLElement>("button, input, select, [tabindex]")?.focus();
    return () => before?.focus?.();
  }, []);
  return createPortal(
    <div className="rex-overlay" onPointerDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`rex-dialog ${className}`} role="dialog" aria-modal="true" aria-labelledby={id} ref={panel}
           onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
        <div className="rex-dialog-head">
          <h2 id={id}>{title}</h2>
          <button type="button" className="rex-icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        {children}
      </div>
    </div>,
    document.body, // outside the page's animated container, so the overlay covers the whole window
  );
}

export function HelpContent() {
  return (
    <div className="rex-help">
      <ol>
        <li><strong>Choose rules.</strong> The left panel lists the rules; filter them by review status, automatic checks, rule type and content, or search by title and citation.</li>
        <li><strong>Check the rule against its source.</strong> “Go to source” shows the passage highlighted in the PDF on the right; the Rule JSON tab shows the complete record.</li>
        <li><strong>Decide.</strong> “Accept” accepts the rule, “Edit” changes it, “Reject” rejects it with a reason.</li>
      </ol>
      <p>Rules marked with a <strong>potential issue</strong> were noticed by ODOS's automatic checks and are shown first. Rules without that mark are not verified: every rule is a draft until a person has reviewed it.</p>
      <p>Your name is saved with each decision, and every decision is kept in the rule's history. Previous and next: the arrow buttons or the ← and → keys.</p>
    </div>
  );
}

/** The ⋯ menu: a button that opens a menu; closes on a click outside, on Escape (focus returns to the button) and after an item is
 *  used. Arrow keys move between the items. */
export function MoreMenu({ children }: { children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const items = () => [...(root.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [])];
  const close = (refocus = false) => { setOpen(false); if (refocus) trigger.current?.focus(); };

  useEffect(() => {
    if (!open) return;
    items()[0]?.focus();
    const away = (e: Event) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  return (
    <div className="rex-menu" ref={root}
         onKeyDown={(e) => {
           if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); close(true); }
           else if (open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
             e.preventDefault();
             const all = items();
             const at = all.indexOf(document.activeElement as HTMLButtonElement);
             all[(at + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length]?.focus();
           } else if (open && e.key === "Tab") setOpen(false);
         }}>
      <button type="button" ref={trigger} className="btn rex-menu-btn" aria-haspopup="menu" aria-expanded={open} aria-controls={id} aria-label="More actions" title="More actions" onClick={() => setOpen((o) => !o)}>⋯</button>
      {open && <div className="rex-menu-list" id={id} role="menu" aria-label="More actions">{children(() => close(true))}</div>}
    </div>
  );
}
