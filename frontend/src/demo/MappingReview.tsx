import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon, type IconName } from "../components/Icon";
import { searchOntologyTerms } from "./live";
import {
  LANE_LABELS, LANE_ORDER, MATCH_QUALITY_HINT, PREDICATE_HINTS, PREDICATE_LABELS, attentionText, evidenceText, languageName, matchQuality, meaningInDoubt,
  notApplicableText, pointsToCheck, scopeText, updateCauses,
  type Lane, type MappingDecisionRequest, type MappingRow, type MappingView, type OntologyTermSummary, type Predicate,
} from "./ontologyMapping";
import { Popover } from "./Popover";

/** The tabs group the lanes by what they ask of the reviewer; the filter menu narrows a tab to one lane. */
type Tab = "awaiting" | "auto" | "completed" | "all";
const TABS: { id: Tab; label: string; lanes: Lane[] }[] = [
  { id: "awaiting", label: "Awaiting review", lanes: ["review", "unmatched"] },
  { id: "auto", label: "Auto-matched", lanes: ["auto"] },
  { id: "completed", label: "Completed", lanes: ["approved", "rejected", "unmappable"] },
  { id: "all", label: "All definitions", lanes: LANE_ORDER },
];
/** Lanes that still wait for a person: what "Approve & next" moves on to. */
const WAITING: Lane[] = ["review", "unmatched"];
const PREDICATES = Object.keys(PREDICATE_LABELS) as Predicate[];
const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);
const kindLabel = (kind: string) => { const k = kind.replace(/_/g, " "); return k.charAt(0).toUpperCase() + k.slice(1); };
const when = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(); };
const pad = (n: number) => String(n).padStart(2, "0");
/** On a narrow screen the detail sits below the list: bring it into view once a definition is chosen. */
const revealDetail = () => requestAnimationFrame(() => {
  if (window.matchMedia?.("(max-width: 860px)").matches) document.querySelector(".om-detail")?.scrollIntoView?.({ block: "start", behavior: "smooth" });
});

/** What a reviewer builds up per definition; kept while moving between definitions and tabs. */
interface Draft { comment: string; relations: Record<string, Predicate>; focus: string | null; query: string; found: OntologyTermSummary[] | null; open: Section | null; noting: boolean }
type Section = "change" | "alternatives" | "advanced";
const emptyDraft: Draft = { comment: "", relations: {}, focus: null, query: "", found: null, open: null, noting: false };

/** One selectable match of a definition: a ranked candidate, a term decided earlier or one found by search. */
interface Choice { id: string; term: OntologyTermSummary | undefined; score: number | null; suggested: Predicate; evidence: MappingRow["candidates"][number]["evidence"] | null }

function choicesOf(row: MappingRow, found: OntologyTermSummary[] | null): Choice[] {
  const known = new Set(row.candidates.map(c => c.objectId));
  const choices: Choice[] = row.candidates.map(c => ({ id: c.objectId, term: row.terms[c.objectId], score: c.score, suggested: c.suggestedPredicate, evidence: c.evidence }));
  for (const x of row.decisions) {
    if (x.objectId && !known.has(x.objectId)) { known.add(x.objectId); choices.push({ id: x.objectId, term: row.terms[x.objectId], score: x.score, suggested: x.predicate ?? "skos:relatedMatch", evidence: null }); }
  }
  for (const t of found ?? []) if (!known.has(t.id)) { known.add(t.id); choices.push({ id: t.id, term: t, score: null, suggested: "skos:relatedMatch", evidence: null }); }
  return choices;
}

/** The term a definition is shown with, in the list and in the detail: the accepted one, else an approval that needs a new
 *  look, else the best candidate that nobody rejected, else the first. */
function leadOf(row: MappingRow): string | null {
  const accepted = row.decisions.filter(x => x.status === "accepted" && x.objectId);
  const rejected = new Set(row.decisions.filter(x => x.status === "rejected" && !x.notApplicableReason).map(x => x.objectId));
  return (accepted.find(x => !x.notApplicableReason) ?? accepted[0] ?? row.candidates.find(c => !rejected.has(c.objectId)) ?? row.candidates[0])?.objectId ?? null;
}
const headlineOf = (row: MappingRow) => {
  const id = row.lane === "unmappable" ? null : leadOf(row);
  return id ? row.terms[id]?.label ?? id : null;
};

const searchText = (row: MappingRow) => [row.definition.term, ...row.definition.aliases, row.definition.citation ?? "", row.definition.text ?? "",
  ...Object.values(row.terms).flatMap(t => [t.label, ...t.synonyms])].join("\n").toLowerCase();

const QUALITY_ICON: Record<string, IconName> = { strong: "check", moderate: "info", weak: "alert", manual: "user" };
function Quality({ score, doubted }: { score: number | null; doubted: boolean }) {
  const q = score === null ? { level: "manual", label: "Found by search" } : matchQuality(score, doubted);
  return <span className="om-quality" data-level={q.level} title={score === null ? "Found with the ontology search" : MATCH_QUALITY_HINT}>
    <span className="om-quality-icon"><Icon name={QUALITY_ICON[q.level]} size={12} /></span>{q.label}</span>;
}

export function MappingReview({ view, job, busy, onDecide, onDismissUpdate }: {
  view: MappingView; job: string; busy: boolean;
  onDecide: (body: MappingDecisionRequest) => Promise<string | null>; onDismissUpdate: (at: string) => void;
}) {
  const rows = view.rows ?? [];
  const lanesOf = (lanes: Lane[]) => rows.filter(r => lanes.includes(r.lane)).length;
  const [tab, setTab] = useState<Tab>(() => (lanesOf(WAITING) > 0 ? "awaiting" : "all"));
  const [lane, setLane] = useState<Lane | null>(null);
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const patch = (id: string, change: Partial<Draft>) => setDrafts(d => ({ ...d, [id]: { ...emptyDraft, ...d[id], ...change } }));
  const needle = query.trim().toLowerCase();
  const tabLanes = TABS.find(t => t.id === tab)!.lanes;
  const list = useMemo(() => rows.filter(r => tabLanes.includes(r.lane) && (!lane || r.lane === lane) && (!needle || searchText(r).includes(needle)))
    .map((r, i) => ({ r, i })).sort((a, b) => LANE_ORDER.indexOf(a.r.lane) - LANE_ORDER.indexOf(b.r.lane) || a.i - b.i).map(x => x.r), [rows, tabLanes, lane, needle]);
  const current = rows.find(r => r.definition.id === selectedId) ?? list[0] ?? null;
  const position = current ? list.findIndex(r => r.definition.id === current.definition.id) : -1;

  const total = rows.length, auto = lanesOf(["auto"]), awaiting = lanesOf(WAITING), reviewed = lanesOf(["approved", "rejected", "unmappable"]);
  const switchTab = (next: Tab) => { setTab(next); setLane(null); setChecked(new Set()); };

  /** The definition to show after a decision: the next one in this list that still waits for a person. */
  const nextAfter = (id: string): string | null => {
    const at = list.findIndex(r => r.definition.id === id);
    const waiting: Lane[] = tab === "auto" ? ["auto"] : WAITING;
    const after = list.slice(at + 1).find(r => waiting.includes(r.lane)) ?? list.slice(0, Math.max(at, 0)).find(r => waiting.includes(r.lane));
    return (after ?? list[at + 1])?.definition.id ?? null;
  };
  const decide = async (row: MappingRow, body: Omit<MappingDecisionRequest, "definitionId" | "comment">, what: string, advance: boolean): Promise<string | null> => {
    const id = row.definition.id;
    const following = advance ? nextAfter(id) : null;
    setSelectedId(id); // keep showing it, even when the decision moves it out of the current tab
    const refused = await onDecide({ definitionId: id, comment: drafts[id]?.comment ?? "", expectedRevision: row.revision, ...body });
    if (refused) return refused;
    if (body.action !== "reset") patch(id, { comment: "", noting: false });
    if (following && following !== id) setSelectedId(following);
    setNotice({ kind: "ok", text: `${what} “${row.definition.term}”.${following && following !== id ? " Here is the next definition." : ""}` });
    return null;
  };
  const goNext = (id: string) => { const next = nextAfter(id); if (next) { setSelectedId(next); setNotice(null); } };

  const bulk = tab === "auto";
  const shown = list.filter(r => checked.has(r.definition.id) && r.lane === "auto");
  const autoShown = list.filter(r => r.lane === "auto");
  const approveChecked = async () => {
    let done = 0;
    for (const row of shown) {
      for (const d of row.decisions.filter(x => x.approval === "automatic" && x.status === "accepted" && x.objectId)) {
        const refused = await onDecide({ definitionId: row.definition.id, objectId: d.objectId, action: "accept", predicate: d.predicate, comment: "", expectedRevision: row.revision });
        if (refused) { setNotice({ kind: "error", text: `Stopped at “${row.definition.term}” after ${done} approved: ${refused}` }); return; }
      }
      done++;
    }
    setChecked(new Set());
    setNotice({ kind: "ok", text: `Approved ${done} automatic match${done === 1 ? "" : "es"}.` });
  };
  const toggle = (id: string) => setChecked(c => { const n = new Set(c); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const move = (e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const target = list[Math.min(list.length - 1, Math.max(0, position + (e.key === "ArrowDown" ? 1 : -1)))];
    if (!target) return;
    setSelectedId(target.definition.id);
    requestAnimationFrame(() => [...(listRef.current?.querySelectorAll<HTMLElement>("button[data-id]") ?? [])].find(b => b.dataset.id === target.definition.id)?.focus());
  };

  if (rows.length === 0) return <section className="om-review om-nothing" aria-label="Review definition mappings">
    <h2>No definitions to map</h2><p>No definitions were extracted from this document. The legal input remains unchanged.</p></section>;

  const laneCounts = LANE_ORDER.filter(l => tabLanes.includes(l)).map(l => [l, lanesOf([l])] as const);
  return <section className="om-review" aria-label="Review definition mappings">
    <div className="om-metrics">
      <div className="om-metric" title="Definitions extracted from the legal document"><strong>{total}</strong><span>Definitions</span></div>
      <div className="om-metric tone-auto" title="Matched automatically because the names are the same and the context supports the meaning, not yet confirmed by a person"><strong>{auto}</strong><span>Auto-matched</span></div>
      <div className="om-metric tone-wait" title="Suggestions and unmatched definitions that wait for a person"><strong>{awaiting}</strong><span>Awaiting review</span></div>
      <div className="om-metric" title="Approved, rejected or marked as having no matching term by a person"><strong>{reviewed}</strong><span>Reviewed</span></div>
    </div>
    <div className="om-progress" role="img" aria-label={`${reviewed} reviewed, ${auto} auto-matched, ${awaiting} awaiting review of ${total} definitions`}>
      <i className="done" style={{ flexGrow: reviewed }} /><i className="auto" style={{ flexGrow: auto }} /><i className="wait" style={{ flexGrow: awaiting }} />
    </div>
    {view.update && view.update.attention.length > 0 && <div className="om-banner" role="status" aria-label="Mapping update"><Icon name="alert" size={16} />
      <div><p>{updateCauses(view.update.causes)}. {view.update.attention.length === 1 ? "One mapping needs" : `${view.update.attention.length} mappings need`} a new look and {view.update.attention.length === 1 ? "is" : "are"} not used until then. All other decisions were kept.</p>
        <ul>{view.update.attention.map(a => <li key={`${a.definitionId}${a.objectId}`}>{rows.some(r => r.definition.id === a.definitionId)
          ? <button type="button" className="link" onClick={() => { switchTab("all"); setQuery(""); setSelectedId(a.definitionId); setNotice(null); revealDetail(); }}>{attentionText(a)}</button> : attentionText(a)}</li>)}</ul></div>
      <button type="button" className="btn" disabled={busy} onClick={() => onDismissUpdate(view.update!.at)}>Dismiss</button></div>}
    {view.languageGap && <p className="om-banner" role="status" aria-label="Language of the ontology"><Icon name="info" size={16} />
      <span>The document is in {languageName(view.languageGap.document)}, the ontology only in {view.languageGap.ontology.map(languageName).join(" and ")}. Terms are matched by their words, so few or none are found. Search the ontology for each term, or upload a version with {languageName(view.languageGap.document)} labels.</span></p>}

    <div className="om-bar">
      <div className="om-tabs" role="tablist" aria-label="Show definitions">
        {TABS.map(t => <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={tab === t.id ? "on" : ""} onClick={() => switchTab(t.id)}>
          {t.label}<span className="om-count">{lanesOf(t.lanes)}</span></button>)}
      </div>
      <div className="om-bar-tools">
        {lane && <button type="button" className="om-filter-chip" onClick={() => setLane(null)} aria-label={`Remove the filter ${LANE_LABELS[lane]}`}>{LANE_LABELS[lane]}<Icon name="x" size={13} /></button>}
        {(searching || query) ? <label className="om-search"><Icon name="search" size={16} /><span className="sr-only">Search definitions and ontology terms</span>
          <input type="search" value={query} autoFocus placeholder="Search definitions and ontology terms" onChange={e => setQuery(e.target.value)}
            onKeyDown={e => { if (e.key === "Escape") { setQuery(""); setSearching(false); } }} onBlur={() => { if (!query) setSearching(false); }} /></label>
          : <button type="button" className="om-icon-btn" aria-label="Search definitions and ontology terms" title="Search" onClick={() => setSearching(true)}><Icon name="search" size={18} /></button>}
        {laneCounts.length > 1 && <Popover menu title="Filter by status" buttonClassName={`om-icon-btn${lane ? " on" : ""}`} label={<Icon name="filter" size={18} />}>
          {close => <>
            <button type="button" role="menuitem" aria-checked={lane === null} onClick={() => { setLane(null); close(); }}><strong>Any status</strong></button>
            {laneCounts.map(([l, n]) => <button key={l} type="button" role="menuitem" aria-checked={lane === l} disabled={n === 0} onClick={() => { setLane(l); close(); }}>
              <span className={`om-dot lane-${l}`} aria-hidden="true" /><strong>{LANE_LABELS[l]}</strong><small>{n}</small></button>)}
          </>}
        </Popover>}
      </div>
    </div>

    {notice && <p className={`om-toast${notice.kind === "error" ? " error" : ""}`} role={notice.kind === "error" ? "alert" : "status"}>
      <Icon name={notice.kind === "error" ? "alert" : "check"} size={15} />{notice.text}</p>}
    <div className="om-bench">
      <div className="om-list-pane">
        {bulk && autoShown.length > 0 && <div className="om-bulk">
          <label><input type="checkbox" checked={shown.length > 0 && shown.length === autoShown.length}
            onChange={e => setChecked(e.target.checked ? new Set(autoShown.map(r => r.definition.id)) : new Set())} />Select all</label>
          <button type="button" className="btn primary" disabled={busy || shown.length === 0} onClick={() => void approveChecked()}>
            <Icon name="check" size={15} />Approve {shown.length || ""} selected</button>
        </div>}
        {list.length === 0 ? <div className="om-list-empty">
          {needle ? <p>No definition or ontology term matches “{query.trim()}”.</p>
            : tab === "awaiting" ? <><span className="om-done-icon"><Icon name="check" size={20} /></span><p><strong>Nothing is waiting for you.</strong> Every definition is reviewed or matched automatically.</p></>
              : <p>No definitions here.</p>}
          <button type="button" className="btn" onClick={() => { switchTab("all"); setQuery(""); setSearching(false); }}>Show all definitions</button></div>
          : <ul className="om-list" ref={listRef} onKeyDown={move} aria-label="Definitions">
            {list.map(row => {
              const id = row.definition.id, head = headlineOf(row), on = current?.definition.id === id;
              return <li key={id} className={`om-row${on ? " on" : ""}`}>
                {bulk && row.lane === "auto" && <input type="checkbox" className="om-check" aria-label={`Select ${row.definition.term}`} checked={checked.has(id)} onChange={() => toggle(id)} />}
                <button type="button" data-id={id} aria-current={on ? "true" : undefined} tabIndex={on ? 0 : -1} onClick={() => { setSelectedId(id); setNotice(null); revealDetail(); }}>
                  <span className="om-row-term">{row.definition.term}</span>
                  <span className={`om-row-match${head ? "" : " none"}`}>{head ?? (row.lane === "unmappable" ? "No matching term" : "No match found")}</span>
                  <span className={`om-dot lane-${row.lane}`} title={LANE_LABELS[row.lane]}><span className="sr-only">{LANE_LABELS[row.lane]}</span></span>
                </button>
              </li>;
            })}
          </ul>}
      </div>
      {current && <Detail key={current.definition.id} row={current} view={view} job={job} busy={busy} draft={drafts[current.definition.id] ?? emptyDraft}
        onDraft={c => patch(current.definition.id, c)} onDecide={(b, w, advance) => decide(current, b, w, advance)}
        position={position} total={list.length} onStep={d => { const t = list[position + d]; if (t) { setSelectedId(t.definition.id); setNotice(null); } }}
        hasNext={nextAfter(current.definition.id) !== null && nextAfter(current.definition.id) !== current.definition.id}
        onNext={() => goNext(current.definition.id)} />}
    </div>
  </section>;
}

function Detail({ row, view, job, busy, draft, onDraft, onDecide, position, total, onStep, hasNext, onNext }: {
  row: MappingRow; view: MappingView; job: string; busy: boolean; draft: Draft; onDraft: (c: Partial<Draft>) => void;
  onDecide: (body: Omit<MappingDecisionRequest, "definitionId" | "comment">, what: string, advance: boolean) => Promise<string | null>;
  position: number; total: number; onStep: (delta: number) => void; hasNext: boolean; onNext: () => void;
}) {
  const d = row.definition;
  const [searchError, setSearchError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [looking, setLooking] = useState(false);
  const [fullText, setFullText] = useState(false);
  const long = (d.text?.length ?? 0) > 480;
  const choices = choicesOf(row, draft.found);
  // a decision on another version of the definition or the term is shown, but it is open again
  const current = row.decisions.filter(x => !x.notApplicableReason);
  const decisionFor = (objectId: string | null) => current.find(x => x.objectId === objectId);
  const unmappable = decisionFor(null);
  const accepted = current.filter(x => x.status === "accepted");
  // a rejected candidate gives way to the next one that is still open
  const focusId = (draft.focus && choices.some(c => c.id === draft.focus) ? draft.focus : null) ?? leadOf(row) ?? choices[0]?.id ?? null;
  const focus = choices.find(c => c.id === focusId) ?? null;
  const decision = focus ? decisionFor(focus.id) : undefined;
  const earlier = row.decisions.find(x => x.notApplicableReason && (x.objectId === null || x.objectId === focus?.id));
  const relation = focus ? draft.relations[focus.id] ?? decision?.predicate ?? earlier?.predicate ?? focus.suggested : "skos:relatedMatch";
  const others = choices.filter(c => c.id !== focusId);
  const t = focus?.term;
  const decided = Boolean(decision && decision.approval === "human") || Boolean(unmappable);
  const reasons = pointsToCheck(row, focusId);

  const send = async (body: Omit<MappingDecisionRequest, "definitionId" | "comment">, what: string, advance = false) => {
    setRowError(null);
    const refused = await onDecide(body, what, advance);
    if (refused) setRowError(refused);
  };
  const search = async () => {
    setSearchError(null); setLooking(true);
    try { onDraft({ found: await searchOntologyTerms(job, draft.query.trim()) }); } catch (e) { setSearchError(message(e, "The search failed.")); }
    finally { setLooking(false); }
  };
  const foundNew = draft.found?.filter(x => !row.candidates.some(c => c.objectId === x.id) && !row.decisions.some(y => y.objectId === x.id)) ?? [];
  const toggleSection = (s: Section) => onDraft({ open: draft.open === s ? null : s });
  const approve = (advance: boolean) => focus && send({ objectId: focus.id, action: "accept", predicate: relation }, "Approved", advance);

  // why the definition is shown the way it is, in one calm sentence and its reasons
  let status: { tone: "warn" | "info" | "ok" | "muted"; icon: IconName; title: string; body: ReactNode } | null = null;
  if (unmappable) status = { tone: "muted", icon: "ban", title: "Marked: no matching term exists.", body: <>{unmappable.reviewer || "Reviewer not named"} · {when(unmappable.decidedAt)}{unmappable.comment && ` · ${unmappable.comment}`}</> };
  else if (decision?.status === "accepted" && decision.approval === "human") status = { tone: "ok", icon: "check", title: `Approved as ${PREDICATE_LABELS[decision.predicate ?? "skos:relatedMatch"]}.`, body: <>{decision.reviewer || "Reviewer not named"} · {when(decision.decidedAt)}{decision.comment && <> · {decision.comment}</>}</> };
  else if (decision?.status === "rejected") status = { tone: "muted", icon: "x", title: `Rejected as ${PREDICATE_LABELS[decision.predicate ?? "skos:relatedMatch"]}.`, body: <>{decision.reviewer || "Reviewer not named"} · {when(decision.decidedAt)}{decision.comment && <> · {decision.comment}</>}{others.length > 0 ? ". Look at the alternatives, or mark that no term fits." : ""}</> };
  else if (decision?.approval === "automatic") status = { tone: "info", icon: "sparkle", title: `Matched automatically as ${PREDICATE_LABELS[decision.predicate ?? "skos:relatedMatch"]}.`, body: "Not yet confirmed by a person. The names are the same and nothing speaks against the meaning, so rule extraction already uses it: approve it or reject it." };
  else if (earlier) status = { tone: "warn", icon: "info", title: `Your earlier decision (${earlier.status === "accepted" ? "approved" : earlier.status === "rejected" ? "rejected" : "no matching term"}) needs a new look.`,
    body: <>Not used by rule extraction: {notApplicableText(earlier.notApplicableReason)}. {earlier.reviewer || "Reviewer not named"} · {when(earlier.decidedAt)}{earlier.comment && ` · ${earlier.comment}`}</> };
  else if (!focus) status = { tone: "warn", icon: "info", title: "This definition needs your attention.", body: "Search the ontology yourself, or confirm that no term fits." };
  else status = { tone: "warn", icon: "info", title: "This definition needs your attention.", body: reasons.length ? null : "Nobody has confirmed this suggestion yet. Check that it means the same as the legal definition." };
  const withdrawn = row.returned === "automatic_match_withdrawn" && !decision && row.lane === "review";
  const notes = [...(withdrawn ? ["This was matched automatically before. It does not meet the current criteria, so please decide."] : []),
    ...(status.tone === "warn" || status.tone === "info" ? reasons : []), ...(decision?.carriedFrom ? ["Decision kept from an earlier ontology version."] : [])];

  return <article className="om-detail map-detail" aria-label={`Definition ${d.term}`}>
    <div className="om-detail-top">
      <span className="om-counter" aria-live="polite">{position >= 0 ? <>Definition {pad(position + 1)} / {pad(total)}</> : "Not in this list"}</span>
      <span className={`om-state lane-${row.lane}`}><span className={`om-dot lane-${row.lane}`} aria-hidden="true" />{LANE_LABELS[row.lane]}</span>
      <span className="om-arrows">
        <button type="button" className="om-icon-btn" disabled={position <= 0} onClick={() => onStep(-1)} aria-label="Previous definition" title="Previous definition"><Icon name="chevron-left" size={18} /></button>
        <button type="button" className="om-icon-btn" disabled={position < 0 || position >= total - 1} onClick={() => onStep(1)} aria-label="Next definition" title="Next definition"><Icon name="chevron-right" size={18} /></button>
      </span>
    </div>

    <h3 className="om-term">{d.term}</h3>
    <p className="om-ref">{d.citation ?? d.anchorElementId}{d.pages.length > 0 && <> · Page {d.pages.join(", ")}</>}</p>
    <blockquote className={`om-definition${long && !fullText ? " clamped" : ""}`}>{d.text ?? <span className="muted">No definition text was found.</span>}</blockquote>
    {long && <button type="button" className="om-more-text" aria-expanded={fullText} onClick={() => setFullText(v => !v)}>{fullText ? "Show less" : "Show the full definition"}</button>}
    <p className="om-scope">{scopeText(d.scope)}{d.aliases.length > 0 && <> · Also called {d.aliases.join(", ")}</>}</p>

    <section className="om-match map-match" aria-label="Suggested match">
      <h4 className="om-eyebrow">{decision?.status === "accepted" && decision.approval === "human" ? "Approved match" : decision?.status === "rejected" ? "Rejected match" : focus ? (unmappable ? "Suggested match" : "Recommended match") : "Ontology match"}</h4>
      {focus ? <div className={`om-match-card${decision ? ` ${decision.status}` : ""}`}>
        <div className="om-match-head">
          <span className="om-match-icon" aria-hidden="true"><Icon name={t?.kind === "class" ? "branch" : "link"} size={20} /></span>
          <div className="om-match-name">
            <p className="map-term">{t?.label ?? focus.id}</p>
            <p className="om-match-meta">{t ? <>{kindLabel(t.kind)}{t.owner ? ` of ${t.owner.label}` : ""}{t.range ? ` → ${t.range.label}` : ""}{t.parents.length ? ` · Subclass of ${t.parents.map(p => p.label).join(", ")}` : ""}</> : "Ontology term"}</p>
            <Quality score={focus.score} doubted={meaningInDoubt(row, focus.id)} />
          </div>
        </div>
        {t?.description && <p className="om-match-desc">{t.description}</p>}
        <label className="om-relation">
          <span className="om-label">Relationship</span>
          <span className="om-select"><select value={relation} disabled={busy || (Boolean(decision) && decision?.approval !== "automatic")}
            onChange={e => onDraft({ relations: { ...draft.relations, [focus.id]: e.target.value as Predicate } })}>
            {PREDICATES.map(p => <option key={p} value={p}>{PREDICATE_LABELS[p]}{p === focus.suggested && focus.evidence && (!decision || decision.approval === "automatic") ? " (suggested)" : ""}</option>)}
          </select><Icon name="chevron-down" size={16} /></span>
          <small>{PREDICATE_HINTS[relation]}</small>
        </label>
      </div>
        : <div className="om-match-card empty"><span className="om-match-icon" aria-hidden="true"><Icon name="search" size={20} /></span>
          <div><p className="map-term">No matching term found</p><p className="om-match-meta">The ontology has no term with a similar name or description.</p></div></div>}

      {status && <div className={`om-status tone-${status.tone}`}>
        <Icon name={status.icon} size={17} />
        <div><p className="om-status-title">{status.title}</p>
          {status.body && <p>{status.body}</p>}
          {notes.length > 0 && <ul className="om-reasons map-notes" aria-label="Points to check">{notes.map(n => <li key={n}>{n}</li>)}</ul>}
        </div>
      </div>}
      {rowError && <p className="alert error" role="alert">{rowError}</p>}

      <div className="om-actions">
        {focus && !decided && decision?.status !== "rejected" && <>
          <button type="button" className="btn primary om-primary" disabled={busy || Boolean(unmappable)} onClick={() => void approve(true)}><Icon name="check" size={18} />Approve &amp; next</button>
          <button type="button" className="btn om-secondary" disabled={busy} onClick={() => void send({ objectId: focus.id, action: "reject", predicate: relation }, "Rejected")}>Reject</button></>}
        {!focus && !unmappable && <>
          <button type="button" className="btn primary om-primary" onClick={() => onDraft({ open: "change" })}><Icon name="search" size={18} />Search the ontology</button>
          <button type="button" className="btn om-secondary" disabled={busy} onClick={() => void send({ objectId: null, action: "unmappable" }, "Marked as having no matching term:", true)}>No matching term exists</button></>}
        {(decided || decision?.status === "rejected") && <>
          <button type="button" className="btn primary om-primary" disabled={!hasNext} onClick={onNext}>{hasNext ? <>Next definition<Icon name="chevron-right" size={18} /></> : "No more definitions waiting"}</button>
          <button type="button" className="btn om-secondary" disabled={busy} onClick={() => void send(unmappable ? { objectId: null, action: "reset" } : { objectId: focus!.id, action: "reset" }, "Undone:")}>
            {unmappable ? "Undo “no matching term”" : decision?.status === "rejected" ? "Undo rejection" : "Undo approval"}</button></>}
        <Popover menu title="More actions" buttonClassName="btn om-more" label={<Icon name="more" size={20} />}>
          {close => <>
            {focus && !decided && decision?.status !== "rejected" && <button type="button" role="menuitem" disabled={busy || Boolean(unmappable)} onClick={() => { close(); void approve(false); }}>
              <strong>Approve and stay here</strong><small>Approve without moving to the next definition</small></button>}
            {decision?.approval === "automatic" && <button type="button" role="menuitem" disabled={busy} onClick={() => { close(); void send({ objectId: focus!.id, action: "reset" }, "Undone:"); }}>
              <strong>Undo the automatic match</strong><small>The definition then waits for a review</small></button>}
            {focus && !unmappable && <button type="button" role="menuitem" disabled={busy || accepted.length > 0} onClick={() => { close(); void send({ objectId: null, action: "unmappable" }, "Marked as having no matching term:", true); }}>
              <strong>No matching term exists</strong><small>{accepted.length > 0 ? "Undo the accepted match first" : "None of the ontology terms fits this definition"}</small></button>}
            <button type="button" role="menuitem" onClick={() => { close(); onDraft({ noting: !draft.noting }); }}>
              <strong>{draft.noting ? "Hide the note" : "Add a note"}</strong><small>Saved with your next decision</small></button>
          </>}
        </Popover>
      </div>

      {draft.noting && <label className="om-note mapping-note">Note for this decision (optional)
        <textarea value={draft.comment} autoFocus onChange={e => onDraft({ comment: e.target.value })} placeholder="Why you decided this way" /></label>}

      {(focus || others.length > 0) && <nav className="om-links" aria-label="More about this match">
        {focus && <button type="button" aria-expanded={draft.open === "change"} onClick={() => toggleSection("change")}>Change match</button>}
        {others.length > 0 && <button type="button" aria-expanded={draft.open === "alternatives"} onClick={() => toggleSection("alternatives")}>View alternatives ({others.length})</button>}
        {focus && <button type="button" aria-expanded={draft.open === "advanced"} onClick={() => toggleSection("advanced")}>Advanced details</button>}
      </nav>}

      {draft.open === "change" && <div className="om-panel">
        <p className="om-panel-lead">Search the ontology for a better term. A term you pick is offered with your other matches.</p>
        <div className="om-search-row mapping-search">
          <label><span className="sr-only">Search the ontology</span><input value={draft.query} autoFocus placeholder="Name or description of an ontology term"
            onChange={e => onDraft({ query: e.target.value })} onKeyDown={e => { if (e.key === "Enter") void search(); }} /></label>
          <button type="button" className="btn" disabled={looking || !draft.query.trim()} onClick={() => void search()}>Search</button>
        </div>
        {searchError && <p className="alert error" role="alert">{searchError}</p>}
        {draft.found && foundNew.length === 0 && <p className="muted">No other term matches “{draft.query}”.</p>}
        {foundNew.length > 0 && <Alternatives doubted={id => meaningInDoubt(row, id)} items={choices.filter(c => foundNew.some(f => f.id === c.id))} decisionFor={decisionFor} onUse={id => onDraft({ focus: id, open: null })} />}
      </div>}
      {draft.open === "alternatives" && others.length > 0 && <div className="om-panel map-others">
        <Alternatives doubted={id => meaningInDoubt(row, id)} items={others} decisionFor={decisionFor} onUse={id => onDraft({ focus: id, open: null })} /></div>}
      {focus && <div className="om-panel om-advanced map-advanced" hidden={draft.open !== "advanced"} aria-label="Advanced mapping details" role="region">
        <p className="om-panel-lead">Advanced mapping details for traceability: identifiers, the SKOS relation, the raw similarity and how it was found.</p>
        <dl>
          <dt>Ontology term</dt><dd><code>{t?.curie ?? t?.iri ?? focus.id}</code>{t?.iri && t.curie ? <> <code>{t.iri}</code></> : null}</dd>
          <dt>Relation (SKOS)</dt><dd><code>{relation}</code> <span className="muted">legal term → ontology term</span></dd>
          <dt>Similarity score</dt><dd>{focus.score !== null ? focus.score.toFixed(2) : "none (chosen manually)"} <span className="muted">a similarity, not a probability</span></dd>
          {view.matcher && <><dt>Matching method</dt><dd>{view.matcher.version}{view.matcher.semantic ? ` · semantic: ${view.matcher.semantic}` : ""}</dd></>}
          {focus.evidence && focus.evidence.length > 0 && <><dt>Evidence</dt><dd><ul className="mapping-evidence">{focus.evidence.map((e, i) => <li key={i}>{evidenceText(e)}</li>)}</ul></dd></>}
          {t && t.synonyms.length > 0 && <><dt>Ontology synonyms</dt><dd>{t.synonyms.join(", ")}</dd></>}
          <dt>Definition</dt><dd><code>{d.id}</code> · anchor <code>{d.anchorElementId}</code>{d.category ? ` · ${d.category}` : ""}</dd>
          <dt>Scope</dt><dd><code>{JSON.stringify(d.scope)}</code></dd>
          {d.uncertainty.length > 0 && <><dt>Uncertainty flags</dt><dd><code>{d.uncertainty.join(", ")}</code></dd></>}
          {row.warnings.length > 0 && <><dt>Warning codes</dt><dd><code>{row.warnings.join(", ")}</code></dd></>}
          <dt>Audit</dt><dd>{decision ? <>{decision.approval === "automatic" ? "accepted by the matcher" : `decided by ${decision.reviewer || "an unnamed reviewer"}`} · {decision.origin} · {when(decision.decidedAt)}{decision.carriedFrom ? ` · carried from ontology version ${decision.carriedFrom.slice(0, 12)}` : ""} · </> : "no decision yet · "}row revision <code>{row.revision}</code></dd>
        </dl>
      </div>}
    </section>
  </article>;
}

function Alternatives({ items, doubted, decisionFor, onUse }: { items: Choice[]; doubted: (id: string) => boolean; decisionFor: (id: string) => { status: string; approval: string } | undefined; onUse: (id: string) => void }) {
  return <ul className="om-alts">{items.map(c => {
    const x = decisionFor(c.id);
    return <li key={c.id}>
      <div><strong>{c.term?.label ?? c.id}</strong>
        <small>{c.term ? kindLabel(c.term.kind) : "Ontology term"}{c.term?.owner ? ` of ${c.term.owner.label}` : ""}{x ? ` · ${x.status === "accepted" ? (x.approval === "automatic" ? "auto-matched" : "approved") : "rejected"}` : ""}</small></div>
      <Quality score={c.score} doubted={doubted(c.id)} />
      <button type="button" className="btn" onClick={() => onUse(c.id)}>Use this</button>
    </li>;
  })}</ul>;
}
