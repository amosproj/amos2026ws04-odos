import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { JsonViewer } from "../components/JsonViewer";
import { firstPage } from "../structure";
import type { DocElement } from "../types";
import {
  ambiguityBadges, CATEGORY_INFO, CERTAINTY_INFO, citationOf, CONTEXT_LABEL, CONTEXT_SECTIONS, DESIGNATION_LABEL, DIAGNOSTIC_LABEL, edgeTone, filterDefinitions,
  FLAG_INFO, flagInfo, FLAGS, flagTone, hasOwnDefiniens, isAmbiguous, KIND_LABEL, LOCATION_HINT, LOCATION_LABEL, markedStatement, matchesFlag, matchesType,
  NO_FILTERS, QUALIFICATION_LABEL, reasonStyle, referenceName, SCOPE_LABEL, SCOPE_STATUS_LABEL, statsOf, VALIDATION_REASON_INFO,
  type Category, type ContextItem, type Definition, type DefinitionFilters, type DefinitionKind, type DefinitionsDocument, type Diagnostic, type FlagFilter, type TypeFilter,
} from "./definitions";
import { downloadDefinitions } from "./live";
import type { DefinitionsState, LoadingReason } from "./useDefinitions";
import "./rule-extraction.css"; // the search field, filter chips and the JSON viewer
import "./definitions.css";

/** What the reader has set up in the Definitions view; kept by the document page while another tab is open. */
export interface DefinitionsViewState {
  filters: DefinitionFilters;
  view: "list" | "json";
  /** Expanded cards. */
  open: string[];
  /** The definition whose source was shown last. */
  selected: string | null;
  /** The Legal JSON elements highlighted in the PDF. */
  focus: string[] | null;
}

const FRESH: DefinitionsViewState = { filters: NO_FILTERS, view: "list", open: [], selected: null, focus: null };

/** The view's settings for one document; another document starts fresh. */
export function useDefinitionsView(jobId: string | undefined) {
  const [held, setHeld] = useState<{ jobId: string | undefined; view: DefinitionsViewState }>({ jobId, view: FRESH });
  const view = held.jobId === jobId ? held.view : FRESH;
  const update = useCallback((patch: Partial<DefinitionsViewState>) => setHeld((h) => ({ jobId, view: { ...(h.jobId === jobId ? h.view : FRESH), ...patch } })), [jobId]);
  return [view, update] as const;
}

const WAITING: Record<LoadingReason, string> = {
  check: "Checking the stored definitions…",
  current: "Loading definitions…",
  missing: "No definitions are stored for this document yet. Extracting them from the legal text…",
  stale: "The legal text or the extraction rules changed. Extracting the definitions again…",
  regenerate: "Extracting the definitions again…",
};

const FAILURES: Record<string, { title: string; hint: string }> = {
  extraction_failed: { title: "Definitions could not be extracted", hint: "The document and its other results are not affected, and nothing from an earlier extraction is shown." },
  structure_review_outdated: { title: "Definitions are not available", hint: "The structure review of this document belongs to an earlier version of its text." },
  legal_json_missing: { title: "Definitions are not available", hint: "Without the legal text of the document no definitions can be extracted." },
  legal_json_unreadable: { title: "Definitions are not available", hint: "The stored legal text or its structure review could not be read." },
  unreachable: { title: "ODOS could not be reached", hint: "Check that the backend is running." },
  changed: { title: "Definitions need to be loaded again", hint: "Nothing outdated is shown." },
};
const GENERIC_FAILURE = { title: "Definitions could not be loaded", hint: "The rest of the document is not affected." };

interface Props {
  /** Undefined for a prepared example that no backend job stands behind. */
  jobId: string | undefined;
  filename: string;
  state: DefinitionsState;
  view: DefinitionsViewState;
  onView: (patch: Partial<DefinitionsViewState>) => void;
  elements: Map<string, DocElement>;
  page: number;
  onGoToPage: (page: number) => void;
  onCheck: () => void;
  onRegenerate: () => void;
}

export function DefinitionsPanel({ jobId, filename, state, onCheck, onRegenerate, ...rest }: Props) {
  if (!jobId) return <p className="demo-artifact-empty" role="status">Definitions are available for documents processed by the ODOS backend.</p>;
  if (state.kind === "loading") return <div className="defs-wait" role="status"><span className="spinner" aria-hidden="true" />{WAITING[state.reason]}</div>;
  if (state.kind === "failed") {
    const known = FAILURES[state.code ?? ""] ?? GENERIC_FAILURE;
    return (
      <div className="defs">
        <div className="alert error" role="alert">
          <strong>{known.title}</strong>
          <p>{state.message}</p>
          <p>{known.hint}</p>
          <button type="button" className="btn small" onClick={state.retry === "regenerate" ? onRegenerate : onCheck}>
            <Icon name="refresh" size={14} />{state.retry === "regenerate" ? "Try extracting again" : "Check again"}
          </button>
        </div>
      </div>
    );
  }
  return <DefinitionsReady jobId={jobId} filename={filename} data={state.data} notice={state.notice} onRegenerate={onRegenerate} {...rest} />;
}

function DefinitionsReady({ jobId, filename, data, notice, view, onView, elements, page, onGoToPage, onRegenerate }:
  Omit<Props, "jobId" | "state" | "onCheck"> & { jobId: string; data: DefinitionsDocument; notice: "stale" | "regenerated" | null }) {
  const { definitions } = data;
  const { filters } = view;
  const stats = useMemo(() => statsOf(definitions), [definitions]);
  const shown = useMemo(() => filterDefinitions(definitions, filters), [definitions, filters]);
  const byId = useMemo(() => new Map(definitions.map((d) => [d.id, d])), [definitions]);
  const setFilters = (patch: Partial<DefinitionFilters>) => onView({ filters: { ...filters, ...patch } });
  const filtered = filters.query.trim() !== "" || filters.type !== "all" || filters.flag !== "all";
  const list = useRef<HTMLUListElement>(null);
  const [jump, setJump] = useState<string | null>(view.selected); // the card to bring into view

  useEffect(() => {
    if (!jump) return;
    const card = [...(list.current?.querySelectorAll<HTMLElement>("[data-definition]") ?? [])].find((c) => c.dataset.definition === jump);
    if (card) { card.scrollIntoView?.({ block: "nearest" }); setJump(null); }
  }, [jump, shown]);
  // a selection of an extraction that has been replaced highlights nothing
  useEffect(() => { if (view.selected && !byId.has(view.selected)) onView({ selected: null, focus: null }); }, [view.selected, byId, onView]);

  /** Goes to the definition's source in the PDF and highlights it. */
  const showSource = (d: Definition, to?: number, extra: Partial<DefinitionsViewState> = {}) => {
    onView({ selected: d.id, focus: d.provenance.elementIds, ...extra });
    const target = to ?? d.provenance.pageStart ?? d.provenance.pages[0];
    if (target != null) onGoToPage(target);
  };
  const toggle = (d: Definition) => {
    if (!view.open.includes(d.id)) return showSource(d, undefined, { open: [...view.open, d.id] });
    onView({ open: view.open.filter((id) => id !== d.id), ...(view.selected === d.id ? { selected: null, focus: null } : {}) });
  };
  /** Another definition (of the same term): shown even if the current filters would hide it. */
  const goToDefinition = (d: Definition) => {
    const visible = shown.some((x) => x.id === d.id);
    showSource(d, undefined, { open: view.open.includes(d.id) ? view.open : [...view.open, d.id], ...(visible ? {} : { filters: NO_FILTERS }) });
    setJump(d.id);
  };
  const showElement = (elementId: string) => {
    onView({ focus: [elementId] });
    const target = firstPage(elements.get(elementId));
    if (target !== null) onGoToPage(target);
  };

  const typeCount = (f: TypeFilter) => definitions.filter((d) => matchesType(d, f)).length;
  const flagCount = (f: FlagFilter) => definitions.filter((d) => matchesFlag(d, f)).length;
  const kinds = (Object.keys(KIND_LABEL) as DefinitionKind[]).filter((k) => typeCount(`kind:${k}`) || filters.type === `kind:${k}`);
  const categories = (Object.keys(CATEGORY_INFO) as Category[]).filter((c) => typeCount(`category:${c}`) || filters.type === `category:${c}`);
  const ambiguous = flagCount("ambiguous");
  const diagnostics = data.diagnostics;
  const flags = FLAGS.filter((f) => flagCount(f) || filters.flag === f);

  return (
    <div className="defs">
      <div className="defs-stats" role="group" aria-label="Definition summary">
        <Stat label="Definitions" value={stats.total} pressed={!filtered} onClick={() => onView({ filters: NO_FILTERS })} />
        <Stat label="Explicit" tone="teal" value={stats.explicit} title={LOCATION_HINT.dedicated} pressed={filters.type === "location:dedicated"}
              onClick={() => setFilters({ type: filters.type === "location:dedicated" ? "all" : "location:dedicated" })} />
        <Stat label="Embedded" tone="blue" value={stats.embedded} title={LOCATION_HINT.embedded} pressed={filters.type === "location:embedded"}
              onClick={() => setFilters({ type: filters.type === "location:embedded" ? "all" : "location:embedded" })} />
        <Stat label="With notes" value={stats.attention} title="Assumptions, uncertainties or extraction limitations: ambiguous statements, missing text, assumed scope, repeated terms, or reliance on another document"
              pressed={filters.flag === "attention"} onClick={() => setFilters({ flag: filters.flag === "attention" ? "all" : "attention" })} />
      </div>
      <p className="defs-note"><Icon name="info" size={14} />Extracted automatically from the legal text by fixed wording rules. Definitions may be missing or incomplete. Notes mark assumptions, uncertainties or extraction limitations; they do not necessarily mean a definition is incorrect.</p>
      {notice === "stale" && <p className="alert" role="status">The legal text or the extraction rules had changed, so the definitions were extracted again.</p>}
      {notice === "regenerated" && <p className="alert" role="status">The definitions were extracted again.</p>}
      {data.legalJsonSource === "reviewed" && <p className="alert">Text corrections from the structure review are applied, so the wording can differ from the PDF.</p>}

      <div className="defs-actions">
        <div className="rex-jsonview" role="group" aria-label="Definitions display">
          <button type="button" className="btn small" aria-pressed={view.view === "list"} onClick={() => onView({ view: "list" })}><Icon name="list" size={14} />List</button>
          <button type="button" className="btn small" aria-pressed={view.view === "json"} onClick={() => onView({ view: "json" })}><Icon name="braces" size={14} />JSON</button>
        </div>
        <Download jobId={jobId} filename={filename} />
        <button type="button" className="btn small" onClick={onRegenerate} title="Extract the definitions again from the current legal text. ODOS already does this by itself when the text changes.">
          <Icon name="refresh" size={14} />Extract again
        </button>
      </div>
      {view.view === "list" && definitions.length > 0 && (
        <div className="defs-tools">
          <label className="rex-search">
            <Icon name="search" size={14} />
            <input type="search" placeholder="Search term or definition text…" value={filters.query} onChange={(e) => setFilters({ query: e.target.value })} aria-label="Search definitions" />
          </label>
          <select value={filters.type} onChange={(e) => setFilters({ type: e.target.value as TypeFilter })} aria-label="Filter by definition type">
            <option value="all">All types</option>
            <optgroup label="Where it is stated">
              {(["dedicated", "embedded"] as const).map((l) => <option key={l} value={`location:${l}`}>{LOCATION_LABEL[l]} ({typeCount(`location:${l}`)})</option>)}
            </optgroup>
            {categories.length > 0 && (
              <optgroup label="Category">
                {categories.map((c) => <option key={c} value={`category:${c}`}>{CATEGORY_INFO[c].label} ({typeCount(`category:${c}`)})</option>)}
              </optgroup>
            )}
            <optgroup label="Form">
              {kinds.map((k) => <option key={k} value={`kind:${k}`}>{KIND_LABEL[k]} ({typeCount(`kind:${k}`)})</option>)}
            </optgroup>
          </select>
          <select value={filters.flag} onChange={(e) => setFilters({ flag: e.target.value as FlagFilter })} aria-label="Filter by uncertainty">
            <option value="all">Any uncertainty</option>
            <option value="attention">With notes ({flagCount("attention")})</option>
            {(ambiguous > 0 || filters.flag === "ambiguous") && <option value="ambiguous">Ambiguous ({ambiguous})</option>}
            <option value="none">No indicators ({flagCount("none")})</option>
            <optgroup label="Indicator">
              {flags.map((f) => <option key={f} value={f}>{FLAG_INFO[f].label} ({flagCount(f)})</option>)}
            </optgroup>
          </select>
        </div>
      )}

      {view.view === "json" ? <div className="defs-json"><JsonViewer value={data} label="Definitions JSON" /></div> : (
        <>
          {definitions.length === 0 && (
            <div className="defs-empty" role="status">
              <strong>No definitions were found in this document.</strong>
              <p>This does not prove that it defines no terms: only particular wordings and structures are recognized.</p>
            </div>
          )}
          {definitions.length > 0 && (
            <p className="defs-count" role="status">
              {shown.length === definitions.length ? `${definitions.length} definition${definitions.length === 1 ? "" : "s"}` : `${shown.length} of ${definitions.length} definitions`} · in document order
              {filtered && <button type="button" className="link" onClick={() => onView({ filters: NO_FILTERS })}>Clear filters</button>}
            </p>
          )}
          {definitions.length > 0 && shown.length === 0 && <p className="rex-empty">No definitions match these filters.</p>}
          <ul className="defs-list" ref={list} aria-label="Definitions">
            {shown.map((d) => (
              <DefinitionCard key={d.id} d={d} open={view.open.includes(d.id)} selected={view.selected === d.id} page={page} elements={elements} byId={byId}
                              others={d.sameTermIds.map((id) => byId.get(id)).filter((x): x is Definition => !!x)}
                              onToggle={() => toggle(d)} onShowSource={(to) => showSource(d, to)} onShowElement={showElement} onGoToDefinition={goToDefinition} />
            ))}
          </ul>
          {diagnostics.length > 0 && <SetAside items={diagnostics} elements={elements} onShowElement={showElement} />}
          {data.importedDefinitions.length > 0 && (
            <section className="defs-imports" aria-label="Definitions taken over from other documents">
              <p className="detail-label">Definitions taken over from other documents</p>
              <p className="defs-hint">The document adopts these definitions as a whole. They are not part of this list or of the counts.</p>
              <ul>
                {data.importedDefinitions.map((i, n) => (
                  <li key={`${i.elementId}-${n}`}>
                    <q>{i.text}</q><span>{i.target}</span>
                    {elements.has(i.elementId) && <button type="button" className="link" onClick={() => showElement(i.elementId)}>Show in PDF</button>}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function Stat({ label, value, pressed, onClick, title, tone }: { label: string; value: number; pressed: boolean; onClick: () => void; title?: string; tone?: "teal" | "blue" }) {
  return (
    <button type="button" className={`defs-stat${tone ? ` ${tone}` : ""}`} aria-pressed={pressed} onClick={onClick} title={title}>
      <span className="rex-stat-value">{value}</span>
      <span className="rex-stat-label">{label}</span>
    </button>
  );
}

/** The complete Definitions JSON as a file. A failed request saves nothing and says why. */
function Download({ jobId, filename }: { jobId: string; filename: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await downloadDefinitions(jobId, filename);
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  return (
    <>
      <button type="button" className="btn small" disabled={busy} aria-busy={busy || undefined} onClick={() => void save()}><Icon name="download" size={14} />Download JSON</button>
      {error && <p className="alert error defs-download-error" role="alert">The download failed. {error}</p>}
    </>
  );
}

function Pages({ d, page, onShow }: { d: Definition; page: number; onShow: (page: number) => void }) {
  if (!d.provenance.pages.length) return <span className="defs-nopage">No page recorded</span>;
  return (
    <span className="detail-pages">
      {d.provenance.pages.map((p) => (
        <button key={p} type="button" className="link" aria-current={p === page ? "page" : undefined} onClick={() => onShow(p)}
                aria-label={`Show page ${p} of ${d.term.original} in the PDF`} title={`Show page ${p} with the highlighted source text`}>
          <Icon name="file" size={13} />Page {p}
        </button>
      ))}
    </span>
  );
}

interface CardProps {
  d: Definition; open: boolean; selected: boolean; page: number; elements: Map<string, DocElement>; others: Definition[]; byId: Map<string, Definition>;
  onToggle: () => void; onShowSource: (page?: number) => void; onShowElement: (elementId: string) => void; onGoToDefinition: (d: Definition) => void;
}

function DefinitionCard({ d, open, selected, page, elements, others, byId, onToggle, onShowSource, onShowElement, onGoToDefinition }: CardProps) {
  const citation = citationOf(d, elements);
  const related = d.context.length;
  const body = `${d.id}-details`;
  const citationForm = d.term.citationForm && d.term.citationForm !== d.term.original ? d.term.citationForm : null;
  const edge = edgeTone(d);
  return (
    <li className={`def${selected ? " selected" : ""}${edge ? ` ${edge}` : ""}${open ? " open" : ""}`} data-definition={d.id}>
      <div className="def-head">
        <button type="button" className="def-toggle" aria-expanded={open} aria-controls={open ? body : undefined} onClick={onToggle}>
          <Icon name={open ? "chevron-down" : "chevron-right"} size={16} />
          <span className="def-term">{d.term.original}</span>
          {citationForm && <span className="def-cform" title="Citation form: the term in its base form">{citationForm}</span>}
        </button>
        <span className="def-where"><span className="def-citation">{citation}</span><Pages d={d} page={page} onShow={onShowSource} /></span>
      </div>
      <ul className="def-tags" aria-label={`Type and indicators of ${d.term.original}`}>
        <li className={`def-tag ${d.location === "dedicated" ? "type" : "blue"}`} title={LOCATION_HINT[d.location]}>{LOCATION_LABEL[d.location]}</li>
        <li className={`def-tag category${d.category === "designation" ? " purple" : ""}`} title={CATEGORY_INFO[d.category]?.explanation}>{CATEGORY_INFO[d.category]?.label ?? d.category}</li>
        <li className="def-tag">{KIND_LABEL[d.kind] ?? d.kind}</li>
        {ambiguityBadges(d).map((b) => <li key={b.label} className={`def-tag ${b.tone}`} title={b.title}><Icon name={b.icon} size={12} />{b.label}</li>)}
        {d.uncertainty.map((f) => {
          const info = flagInfo(d, f);
          return <li key={f} className={`def-tag ${flagTone(info)}`} title={info.explanation}>{info.attention && <Icon name={info.warn ? "alert" : "info"} size={12} />}{info.label}</li>;
        })}
        {related > 0 && <li className="def-tag info" title="What the surrounding text says about this definition: open the card to see it">{related} context {related === 1 ? "item" : "items"}</li>}
      </ul>
      {!open && <Preview d={d} />}
      {open && <DefinitionDetails id={body} d={d} citation={citation} page={page} elements={elements} others={others} byId={byId} onShowSource={onShowSource}
                                  onShowElement={onShowElement} onGoToDefinition={onGoToDefinition} />}
    </li>
  );
}

function DefinitionDetails({ id, d, citation, page, elements, others, byId, onShowSource, onShowElement, onGoToDefinition }:
  Pick<CardProps, "d" | "page" | "elements" | "others" | "byId" | "onShowSource" | "onShowElement" | "onGoToDefinition"> & { id: string; citation: string }) {
  const citationForm = d.term.citationForm && d.term.citationForm !== d.term.original ? d.term.citationForm : null;
  const governs = d.scope.governsElementId ? referenceName(d.scope.governsElementId, elements) : null;
  // a missing text is explained where the text would be, not a second time among the indicators
  const flags = d.uncertainty.filter((f) => d.text || f !== "missing_definition_text");
  const designations = d.term.designations;
  const reasons = isAmbiguous(d) ? d.validation.reasons : [];
  return (
    <div className="def-body" id={id}>
      {d.definiens && (
        <>
          <div className="def-text-head">
            <p className="detail-label">Defining expression</p>
            <CopyDefinition text={d.definiens.text} />
          </div>
          <Definiens d={d} definiens={d.definiens} elements={elements} />
          {d.definiens.normalizedText && <p className="def-reading"><span>Read as:</span> {d.definiens.normalizedText}</p>}
        </>
      )}
      {!d.definiens && d.category === "alias" && (
        <p className="def-reading" role="note">{CATEGORY_INFO.alias.explanation} The term is the full form; its other names are listed below.</p>
      )}
      {reasons.length > 0 && (
        <ul className="def-flags" aria-label="Why this is ambiguous">
          {reasons.map((r) => (
            <li key={r} className={reasonStyle(r).tone}><Icon name={reasonStyle(r).icon} size={14} /><span><strong>Ambiguous: {VALIDATION_REASON_INFO[r]?.label ?? r}.</strong> {VALIDATION_REASON_INFO[r]?.explanation}</span></li>
          ))}
        </ul>
      )}
      {(hasOwnDefiniens(d) || !d.definiens) && (
        <>
          <div className="def-text-head">
            <p className="detail-label">Source statement</p>
            {d.text && !d.definiens && <CopyDefinition text={d.text} />}
          </div>
          {d.text ? <Statement d={d} quiet={!!d.definiens} /> : (
            <p className="alert warn" role="note"><Icon name="alert" size={14} />No definition text was found for this term in the source. ODOS does not fill it in.</p>
          )}
          {d.normalizedText && !d.definiens && <p className="def-reading"><span>Read as:</span> {d.normalizedText}</p>}
        </>
      )}
      {flags.length > 0 && (
        <ul className="def-flags" aria-label="Uncertainty indicators">
          {flags.map((f) => {
            const info = flagInfo(d, f);
            return <li key={f} className={flagTone(info)}><Icon name={info.warn ? "alert" : "info"} size={14} /><span><strong>{info.label}.</strong> {info.explanation}</span></li>;
          })}
        </ul>
      )}
      <dl className="kv def-facts">
        <dt>Original term</dt><dd>{d.term.original}</dd>
        {citationForm && <><dt>Citation form</dt><dd>{citationForm}</dd></>}
        {designations.length > 0 && (
          <>
            <dt>Also called</dt>
            <dd className="def-designations">
              {designations.map((g, i) => <span key={`${g.text}-${i}`}><span className="def-designation">{g.text}</span>{g.type && <span className="def-rownote"> {DESIGNATION_LABEL[g.type] ?? g.type}</span>}</span>)}
            </dd>
          </>
        )}
        <dt>Category</dt><dd>{CATEGORY_INFO[d.category]?.label ?? d.category}<span className="def-catnote">{CATEGORY_INFO[d.category]?.explanation}</span></dd>
        <dt>Type</dt><dd>{LOCATION_HINT[d.location]} · {KIND_LABEL[d.kind] ?? d.kind}</dd>
        <dt>Scope</dt>
        <dd>
          <span>{SCOPE_LABEL[d.scope.kind] ?? d.scope.kind}</span>
          {governs && d.scope.governsElementId && <> · <button type="button" className="link" onClick={() => onShowElement(d.scope.governsElementId!)} title="Show this passage in the PDF">{governs}</button></>}
          <ScopeBasis d={d} byId={byId} elements={elements} onShowElement={onShowElement} onGoToDefinition={onGoToDefinition} />
        </dd>
        <dt>Source</dt>
        <dd className="def-sourceline">
          <span>{citation}</span><Pages d={d} page={page} onShow={onShowSource} />
          <button type="button" className="link" onClick={() => onShowSource()}>Show in PDF</button>
        </dd>
      </dl>
      {d.qualifications.length > 0 && (
        <section aria-label="Qualifications">
          <p className="detail-label">Qualifications</p>
          <ul className="def-rows">{d.qualifications.map((x, i) => <li key={i}><span className="def-rowkind">{QUALIFICATION_LABEL[x.kind] ?? x.kind}</span><q>{x.text}</q></li>)}</ul>
        </section>
      )}
      {d.references.length > 0 && (
        <section aria-label="References">
          <p className="detail-label">References</p>
          <ul className="def-rows">
            {d.references.map((r, i) => (
              <li key={i}>
                <span className="def-rowkind">{r.kind === "internal" ? "Internal" : "External"}</span>
                <q>{r.text}</q>
                {r.kind === "external" && <span className="def-rownote">{r.target ? `${r.target}: ` : ""}another document, not included here</span>}
                {r.kind === "internal" && r.targetElementId && elements.has(r.targetElementId)
                  ? <button type="button" className="link" onClick={() => onShowElement(r.targetElementId!)}>{referenceName(r.targetElementId, elements)}</button>
                  : r.kind === "internal" && <span className="def-rownote">{r.status === "ambiguous" ? "target ambiguous" : "target not linked"}</span>}
                {r.citationStatus === "partially_resolved" && <span className="def-rownote">some cited parts were not found</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {others.length > 0 && (
        <section aria-label="Other definitions of this term">
          <p className="detail-label">Other definitions of this term</p>
          <p className="defs-hint">Kept separately: scope or meaning may differ.</p>
          <ul className="def-rows">
            {others.map((o) => (
              <li key={o.id}><button type="button" className="link" onClick={() => onGoToDefinition(o)}>{o.term.original} · {citationOf(o, elements)}</button><span className="def-rownote">{SCOPE_LABEL[o.scope.kind]}</span></li>
            ))}
          </ul>
        </section>
      )}
      <ContextSections d={d} byId={byId} elements={elements} onShowElement={onShowElement} onGoToDefinition={onGoToDefinition} />
      {d.notes.length > 0 && (
        <section aria-label="Notes and examples">
          <p className="detail-label">Notes and examples (not part of the definition)</p>
          {d.notes.map((n, i) => <blockquote key={i} className="origtext def-notetext">{n.text}</blockquote>)}
        </section>
      )}
      <details className="techref">
        <summary>Technical details</summary>
        <dl className="kv">
          <dt>Definition id</dt><dd><code>{d.id}</code></dd>
          <dt>Lookup key</dt><dd><code>{d.term.normalized}</code></dd>
          <dt>Rules</dt><dd><code>{d.method.join(", ")}</code></dd>
          <dt>Elements</dt><dd><code>{d.provenance.elementIds.join(", ")}</code></dd>
        </dl>
      </details>
    </div>
  );
}

type Links = Pick<CardProps, "d" | "byId" | "elements" | "onShowElement" | "onGoToDefinition">;

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Where the scope comes from: stated, inferred or unresolved (assumed: a note, not an error). */
function ScopeBasis({ d, byId, elements, onShowElement, onGoToDefinition }: Links) {
  const { status, phrase } = d.scope;
  const evidence = d.scope.evidence;
  if (status === "explicit") {
    const where = evidence.find((e) => e.type === "phrase")?.elementId;
    return (
      <span className="def-basis">{SCOPE_STATUS_LABEL.explicit}{phrase ? <>: <q>{phrase}</q></> : null}
        {where && elements.has(where) && <> · <button type="button" className="link" onClick={() => onShowElement(where)}>Show wording</button></>}
      </span>
    );
  }
  const reasons = evidence.flatMap((e) => {
    if (e.type === "structure") return [e.text ? <>from its position under <q>{e.text}</q></> : <>from its position in the document</>];
    if (e.type === "used_outside") return [<>the term is used in {plural(e.count ?? 1, "sentence", "sentences")} outside the provision that defines it</>];
    if (e.type === "forward_reference") return [<>introduced for later use (<q>{e.text}</q>)</>];
    if (e.type === "depends_on_local" && e.targetDefinitionId) {
      const y = byId.get(e.targetDefinitionId);
      return [y ? <>it uses <button type="button" className="link" onClick={() => onGoToDefinition(y)}>{y.term.original}</button>, which is defined only for a narrower part</> : <>it uses a term defined only for a narrower part</>];
    }
    return [];
  });
  if (status === "inferred") {
    return <span className="def-basis">{SCOPE_STATUS_LABEL.inferred}{reasons.length > 0 && <>: {reasons.map((r, i) => <span key={i}>{i > 0 && "; "}{r}</span>)}</>}</span>;
  }
  return (
    <span className="def-basis note"><Icon name="info" size={13} />
      <span>{SCOPE_STATUS_LABEL.unresolved}: {reasons.length > 0 ? reasons.map((r, i) => <span key={i}>{i > 0 && "; "}{r}</span>) : "no scope wording, and the term is not used outside the provision that defines it"}</span>
    </span>
  );
}

/** What the surrounding text says about the definition, in collapsible groups. Never part of the definition text. */
function ContextSections({ d, byId, elements, onShowElement, onGoToDefinition }: Links) {
  const items = d.context;
  if (!items.length) return null;
  return (
    <section className="def-context" aria-label="Context from the surrounding text">
      <p className="detail-label">From the surrounding text (not part of the definition)</p>
      <p className="defs-hint">Found automatically by fixed rules. Items marked “Check” are open to interpretation.</p>
      {CONTEXT_SECTIONS.map((section) => {
        const rows = items.filter((c) => section.types.includes(c.type));
        if (!rows.length) return null;
        return (
          <details key={section.id} className="def-ctx" open={section.id === "meaning" || section.id === "bounds"}>
            <summary><span>{section.title}</span><span className="def-ctx-count">{rows.length}</span></summary>
            <p className="defs-hint">{section.hint}</p>
            <ul className="def-rows" aria-label={section.title}>
              {rows.map((c, i) => <ContextRow key={`${c.type}-${c.elementId}-${c.start ?? i}-${c.targetDefinitionId ?? ""}`} c={c} d={d} byId={byId}
                                              elements={elements} onShowElement={onShowElement} onGoToDefinition={onGoToDefinition} />)}
            </ul>
          </details>
        );
      })}
    </section>
  );
}

function ContextRow({ c, byId, elements, onShowElement, onGoToDefinition }: Links & { c: ContextItem }) {
  const target = c.targetDefinitionId ? byId.get(c.targetDefinitionId) : undefined;
  const certainty = CERTAINTY_INFO[c.certainty];
  const where = c.citation ?? referenceName(c.elementId, elements);
  return (
    <li className="def-ctx-row">
      <span className="def-rowkind">{CONTEXT_LABEL[c.type] ?? c.type}</span>
      <span className={`def-cert ${c.certainty}`} title={certainty?.explanation}>{certainty?.label ?? c.certainty}</span>
      {target && <button type="button" className="link" onClick={() => onGoToDefinition(target)} title="Go to this definition">{target.term.original} · {citationOf(target, elements)}</button>}
      {c.symbol && c.type !== "formula" && <code className="def-symbol">{c.symbol}</code>}
      <q>{c.text}</q>
      <span className="def-rownote">{where}</span>
      {elements.has(c.elementId) && <button type="button" className="link" onClick={() => onShowElement(c.elementId)} aria-label={`Show “${c.text.slice(0, 60)}” in the PDF`}>Show in PDF</button>}
    </li>
  );
}

/** A collapsed card: the defining expression where one is separated, else the source statement. A short summary, it
 *  reads without PDF hyphenation ("Anwen- dungsbereich"); the expanded card shows the verbatim text. */
function Preview({ d }: { d: Definition }) {
  if (d.definiens) {
    const lead = CATEGORY_INFO[d.category]?.lead ?? "means";
    return <p className="def-preview"><span className="def-lead">{lead}</span> {d.definiens.normalizedText ?? d.definiens.text}</p>;
  }
  if (d.category === "alias") {
    const names = d.term.designations;
    return <p className="def-preview"><span className="def-lead">{CATEGORY_INFO.alias.lead}</span> {names.map((g) => g.text).join(", ")}</p>;
  }
  return d.text ? <p className="def-preview">{d.normalizedText ?? d.text}</p> : <p className="def-preview missing">No definition text found in the source.</p>;
}

/** The source statement, verbatim, with the defining expression marked where it lies inside it. */
/** The defining expression after its lead ("X means"). An expression gathered from three or more elements
 *  (an enumeration: numbered items, indents, lettered points) is laid out as a list of those parts, each verbatim.
 *  A first part that introduces the others (their parent element) stays in the running text before the list; a last
 *  part of another element type than the items (a closing condition after them) follows the list. */
function Definiens({ d, definiens, elements }: { d: Definition; definiens: NonNullable<Definition["definiens"]>; elements: Map<string, DocElement> }) {
  const lead = <span className="def-lead">{d.term.original} {CATEGORY_INFO[d.category]?.lead ?? "means"}</span>;
  const parts = definiens.parts;
  if (parts.length < 3 || new Set(parts.map((p) => p.elementId)).size !== parts.length) {
    return <blockquote className="origtext def-definiens">{lead} {definiens.text}</blockquote>;
  }
  const typeOf = (k: number) => elements.get(parts[k].elementId)?.type;
  const introduces = elements.get(parts[1].elementId)?.parent_id === parts[0].elementId || parts[1].elementId.startsWith(`${parts[0].elementId}/`);
  const first = introduces ? 1 : 0;
  const last = parts.length - 1;
  const closes = last - first >= 2 && !!typeOf(last) && typeOf(last) !== typeOf(last - 1) && typeOf(first) === typeOf(last - 1);
  const items = parts.slice(first, closes ? last : undefined);
  return (
    <blockquote className="origtext def-definiens enumerated">
      {lead} {introduces && parts[0].text}
      <ul className="def-items">{items.map((p, i) => <li key={`${p.elementId}-${i}`}>{p.text}</li>)}</ul>
      {closes && <span className="def-items-close">{parts[last].text}</span>}
    </blockquote>
  );
}

function Statement({ d, quiet }: { d: Definition; quiet: boolean }) {
  const pieces = markedStatement(d);
  return (
    <blockquote className={`origtext${quiet ? " def-statement" : ""}`}>
      {pieces.map((part, i) => (
        <span key={i}>{i > 0 && " "}{part.map((x, k) => x.mark ? <mark key={k} className="def-mark">{x.text}</mark> : <span key={k}>{x.text}</span>)}</span>
      ))}
    </blockquote>
  );
}

/** Candidates that validation rules set aside: listed for transparency, read-only, not definitions. */
function SetAside({ items, elements, onShowElement }: { items: Diagnostic[]; elements: Map<string, DocElement>; onShowElement: (elementId: string) => void }) {
  return (
    <details className="def-ctx defs-setaside">
      <summary><span>Not taken as definitions</span><span className="def-ctx-count">{items.length}</span></summary>
      <p className="defs-hint">Wording that looks like a definition but was set aside by a fixed rule. Listed only for transparency: not part of the list, the counts or the definitions in the JSON.</p>
      <ul className="def-rows" aria-label="Not taken as definitions">
        {items.map((g, i) => (
          <li key={`${g.elementId}-${g.start}-${i}`} className="def-ctx-row">
            <span className="def-designation">{g.term}</span>
            <span className="def-rownote">{DIAGNOSTIC_LABEL[g.reason] ?? g.reason}</span>
            <q>{g.text}</q>
            {elements.has(g.elementId) && (
              <><span className="def-rownote">{referenceName(g.elementId, elements)}</span>
                <button type="button" className="link" onClick={() => onShowElement(g.elementId)} aria-label={`Show “${g.term}” in the PDF`}>Show in PDF</button></>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function CopyDefinition({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return <button type="button" className="srctext-copy" onClick={() => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => {}); }}>{copied ? "Copied" : "Copy text"}</button>;
}
