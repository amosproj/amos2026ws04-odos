import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { DemoResult } from "./fixtures";
import "./digital-twin-validation.css";
import "./definition-extraction.css";
import {
  HttpError, decideOntologyMapping, downloadOntologyMapping, getOntologyMapping, getOntologyMappingLlmContext, regenerateOntologyMapping,
  removeOntologyMapping, searchOntologyTerms, uploadOntology,
} from "./live";
import {
  LANE_LABELS, LANE_ORDER, PREDICATE_LABELS, evidenceText, notApplicableText, termName, warningText,
  type MappingDecisionRequest, type MappingLlmContext, type MappingRow, type MappingView, type OntologySource, type OntologyTermSummary, type Predicate,
} from "./ontologyMapping";
import { useReviewerName } from "./useRuleReviews";

type OntologyChoice = OntologySource | "skip";
/** What the page remembers between visits of the step; the mapping itself is stored by the backend per document. */
export interface DefinitionSession { choice: OntologyChoice }
export const newDefinitionSession = (): DefinitionSession => ({ choice: "enterprise" });

/** Prefer V2, then V1, then Legal JSON. Never modifies the existing extraction pipeline. */
export function definitionLegalSource(result: DemoResult): unknown {
  if (result.live?.llmInputV2 != null) return result.live.llmInputV2;
  if (result.live?.llmInputV1 != null) return result.live.llmInputV1;
  if (result.live?.legal != null) return result.live.legal;
  try { return JSON.parse(result.json); } catch { return null; }
}

const ONTOLOGY_ACCEPT = ".json,.jsonld,.ttl,.owl,.rdf,.xml,.nt,.n3,.trig,application/json,application/ld+json,text/turtle,application/rdf+xml";
const PREDICATES = Object.keys(PREDICATE_LABELS) as Predicate[];
const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

export function DefinitionExtraction({ result, session, onChange, header, onBack, onContinue }: {
  result: DemoResult; session: DefinitionSession; onChange: (session: DefinitionSession) => void;
  header: ReactNode; onBack: () => void; onContinue: () => void;
}) {
  const job = result.live?.jobId;
  const input = useRef<HTMLInputElement>(null);
  const request = useRef(0);
  const [view, setView] = useState<MappingView | null>(null);
  const [context, setContext] = useState<MappingLlmContext | null>(null);
  const [loading, setLoading] = useState(Boolean(job));
  const [busy, setBusy] = useState<string | null>(null);
  const [reviewer, setReviewer] = useReviewerName(); // the same remembered name as in Rule Review
  const [error, setError] = useState<string | null>(null);

  const refreshContext = useCallback(async (id: number) => {
    if (!job) return;
    try {
      const next = await getOntologyMappingLlmContext(job);
      if (request.current === id) setContext(next);
    } catch { if (request.current === id) setContext(null); }
  }, [job]);
  /** Shows a new backend state (and what rule extraction will receive from it), unless a newer request was made. */
  const show = useCallback((id: number, next: MappingView) => {
    if (request.current !== id) return;
    setView(next);
    if (next.ontologySource && next.ontology) onChange({ choice: next.ontologySource });
    void refreshContext(id);
  }, [onChange, refreshContext]);

  useEffect(() => {
    if (!job) return;
    const id = ++request.current;
    const controller = new AbortController();
    setLoading(true);
    getOntologyMapping(job, controller.signal)
      .then(next => show(id, next), e => { if (request.current === id && !controller.signal.aborted) setError(message(e, "The mapping could not be loaded.")); })
      .finally(() => { if (request.current === id) setLoading(false); });
    return () => { controller.abort(); request.current++; };
  }, [job]);

  /** Runs a backend call and shows its answer. Its error goes to `onError` (shown where the action was taken), else to the
   *  alert of the ontology card; returns the error message, or null on success. */
  const act = async (label: string, call: () => Promise<MappingView | void>, onError?: (text: string, error: unknown) => void): Promise<string | null> => {
    if (!job) return "No document is open.";
    const id = ++request.current;
    setBusy(label); setError(null);
    try {
      const next = await call();
      if (next) show(id, next);
      else if (request.current === id) { setView({ ontology: null }); setContext(null); }
      return null;
    } catch (e) {
      const text = message(e, "The request failed.");
      if (request.current === id) (onError ?? setError)(text, e);
      return text;
    }
    finally { if (request.current === id) { setBusy(null); if (input.current) input.current.value = ""; } }
  };
  const upload = (file: File | undefined) => {
    if (!file || session.choice === "skip" || !job) return;
    const source = session.choice;
    void act("Uploading and matching…", () => uploadOntology(job, file, source));
  };
  /** Records a decision; resolves with the reason it was refused (shown in the row), or null. */
  const decide = async (body: MappingDecisionRequest): Promise<string | null> => {
    if (!job) return "No document is open.";
    // a decision made on an outdated row (another tab or reviewer changed it) is refused: show the current state
    const reload = (text: string, e: unknown) => {
      if (e instanceof HttpError && e.status === 409) setError(text); // the row may move to another group: say it here
      if (e instanceof HttpError && e.status === 409) void getOntologyMapping(job).then(next => show(++request.current, next), () => {});
    };
    return act("Saving decision…", () => decideOntologyMapping(job, { ...body, reviewer: reviewer.trim() }), reload);
  };
  const download = (kind: "json" | "sssom" | "sssom-candidates") => {
    if (!job) return;
    setError(null);
    downloadOntologyMapping(job, result.filename ?? "document", kind).catch(e => setError(message(e, "The download failed.")));
  };

  const ontology = view?.ontology ?? null;
  const stored = ontology !== null;
  const ready = !loading && busy === null && (session.choice === "skip" || stored);
  return <main className="workspace definition-extraction">
    {header}
    <div className="twin-body">
      <div className="twin-heading"><h1>Definition Extraction</h1><span className="demo-status">Mapping review</span></div>
      <p className="muted">Connect terms defined in the legal document to ontology classes, properties and relationships. Accepted mappings are passed to rule extraction as background on what a legal term refers to; the legal wording always prevails.</p>
      <section className="twin-card" aria-labelledby="definition-source-heading">
        <div className="twin-source"><Icon name="file" size={18} /><span id="definition-source-heading">Source: <strong>{result.filename ?? result.title}</strong><small>Definitions of the current Legal JSON</small></span></div>
        <h2>Choose an ontology</h2>
        <p className="muted">Use your enterprise ontology, an industry ontology, or skip this step if no ontology is available.</p>
        <fieldset className="definition-choices"><legend className="definition-legend">Ontology source</legend>
          {([
            ["enterprise", "Enterprise ontology", "Company-specific terms and data structures."],
            ["industry", "Industry ontology", "Shared terms and concepts for your industry."],
            ["skip", "No ontology available", "Skip mapping and continue to rule extraction."],
          ] as const).map(([choice, title, description]) => <label key={choice} className={`definition-choice${session.choice === choice ? " selected" : ""}`}>
            <input type="radio" name="ontology-source" value={choice} checked={session.choice === choice} disabled={busy !== null}
              onChange={() => { setError(null); onChange({ choice }); }} />
            <span><strong>{title}</strong><small>{description}</small></span>
          </label>)}
        </fieldset>
        {session.choice !== "skip" && job && <>
          <div className="twin-upload" role="button" tabIndex={0} aria-label="Choose ontology file"
            onClick={() => input.current?.click()} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.current?.click(); } }}
            onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); upload(e.dataTransfer.files?.[0]); }}>
            <Icon name="upload" size={28} /><strong>{stored ? "Drop a new ontology version here or click to choose" : "Drop an ontology file here or click to choose"}</strong>
            <span>TerminusDB schema JSON, JSON-LD, Turtle, RDF/XML (OWL), N-Triples · {session.choice === "enterprise" ? "Enterprise" : "Industry"} ontology</span>
          </div>
          <input ref={input} type="file" accept={ONTOLOGY_ACCEPT} hidden aria-label="Ontology file" onChange={e => upload(e.target.files?.[0])} />
        </>}
        {ontology && job && <div className="twin-file" role="status"><Icon name="file" size={18} />
          <span><strong>{ontology.filename}</strong><small>{ontology.title} · {ontology.format} · version {ontology.version} · {ontology.termCount} terms ({Object.entries(ontology.termKinds).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ")})</small></span>
          <button type="button" className="btn small" disabled={busy !== null} onClick={() => void act("Removing…", () => removeOntologyMapping(job))}>Remove ontology and decisions</button></div>}
        {ontology?.warnings.length ? <ul className="mapping-warnings">{ontology.warnings.map(w => <li key={w}>{w}</li>)}</ul> : null}
        {session.choice === "skip" && stored && <p className="alert warn" role="note">A mapping is stored for this document, and rule extraction uses its accepted mappings. Remove the ontology to extract without it.</p>}
        {(loading || busy) && <p role="status">{loading ? "Loading the mapping…" : busy}</p>}
        {error && <p className="alert error" role="alert">{error}</p>}
        <p className="twin-note">Suggestions are computed by the backend from names, synonyms, descriptions and the ontology structure, without an LLM. A score measures similarity, not certainty. Only an unambiguous name match is accepted automatically (never as an exact match, and you can undo it); everything else waits for a reviewer.</p>
        {!job && <p>Process a real document first to load its extracted definitions.</p>}
      </section>
      {view?.rows && ontology && job && <ReviewSection view={view} job={job} reviewer={reviewer} onReviewer={setReviewer} busy={busy !== null} onDecide={decide}
        onRegenerate={() => void act("Matching again…", () => regenerateOntologyMapping(job))} />}
      {ontology && <section className="twin-card" aria-labelledby="definition-output-heading"><h2 id="definition-output-heading">Use in rule extraction and exports</h2>
        <LlmContextSummary context={context} />
        <div className="mapping-actions">
          <button className="btn" onClick={() => download("json")}>Download mapping JSON</button>
          <button className="btn" onClick={() => download("sssom")}>Download SSSOM TSV</button>
          <button className="btn" onClick={() => download("sssom-candidates")}>SSSOM TSV with open candidates</button>
        </div>
        <p className="twin-note">The SSSOM file lists reviewed mappings (rejected ones as “Not”), with their justification and reviewer; it describes what terms mean, not how twin data is bound or how rules execute. The JSON file adds the legal citation, scope, review comments and history.</p>
      </section>}
      <div className="twin-actions"><button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Back to Document</button>
        <button type="button" className="btn primary" disabled={!ready} onClick={onContinue}>{session.choice === "skip" ? "Skip and continue to Rule Extraction" : "Continue to Rule Extraction"}<Icon name="chevron-right" size={16} /></button></div>
    </div>
  </main>;
}

function LlmContextSummary({ context }: { context: MappingLlmContext | null }) {
  if (!context) return <p className="muted">Checking what rule extraction will receive…</p>;
  const excluded = Object.entries(context.excluded ?? {}).filter(([, n]) => n > 0);
  const mappings = context.applicableMappings ?? 0, definitions = context.definitionsWithMappings ?? 0;
  return <div role="status" aria-label="Rule extraction context">
    <p><strong>{mappings} accepted mapping{mappings === 1 ? "" : "s"}</strong> for {definitions} definition{definitions === 1 ? "" : "s"} will be given to rule extraction, only in the requests whose legal text uses the term.</p>
    {context.definitionsState && context.definitionsState !== "current" && <p className="alert warn">The definitions are not current ({context.definitionsState}); rule extraction uses no mappings until they are.</p>}
    {excluded.length > 0 && <p className="muted">Not used: {excluded.map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(" · ")}.</p>}
  </div>;
}

function ReviewSection({ view, job, reviewer, onReviewer, busy, onDecide, onRegenerate }: {
  view: MappingView; job: string; reviewer: string; onReviewer: (v: string) => void; busy: boolean;
  onDecide: (body: MappingDecisionRequest) => Promise<string | null>; onRegenerate: () => void;
}) {
  const counts = view.counts;
  const rows = view.rows ?? [];
  const lanes = LANE_ORDER.map(lane => ({ lane, rows: rows.filter(r => r.lane === lane) })).filter(g => g.rows.length > 0);
  return <section className="twin-card" aria-label="Review definition mappings">
    <h2>Review mappings</h2>
    {counts && <ul className="mapping-summary" aria-label="Mapping status">
      <li className="lane-auto"><strong>{counts.auto + counts.approved}</strong> matched{counts.auto ? ` (${counts.auto} automatically)` : ""}</li>
      <li className="lane-review"><strong>{counts.review}</strong> need review</li>
      <li className="lane-unmatched"><strong>{counts.unmatched}</strong> without candidate</li>
      {counts.rejected + counts.unmappable > 0 && <li><strong>{counts.rejected + counts.unmappable}</strong> rejected or without a fitting term</li>}
    </ul>}
    {view.suggestionsStale && <p className="alert warn" role="alert">The legal text changed since these suggestions were made. <button className="btn small" disabled={busy} onClick={onRegenerate}>Match again</button></p>}
    <p className="muted">Clear name matches are accepted automatically and used by rule extraction; you can approve, reject or undo each of them. Uncertain definitions wait for you with ranked suggestions, and nothing uncertain is accepted on its own. Your name and a comment are optional. Decisions are saved for this document.</p>
    <label className="mapping-reviewer">Reviewer name (optional) <input value={reviewer} onChange={e => onReviewer(e.target.value)} /></label>
    {rows.length === 0 && <p>No definitions were extracted. The legal input remains unchanged.</p>}
    {lanes.map(g => <details key={g.lane} className={`mapping-lane lane-${g.lane}`} open={g.lane === "review" || (g.lane === "unmatched" && g.rows.length <= 12)}>
      <summary><h3>{LANE_LABELS[g.lane]} <small>{g.rows.length}</small></h3></summary>
      {g.rows.map(row => <MappingRowView key={row.definition.id} row={row} job={job} busy={busy} onDecide={onDecide} />)}
    </details>)}
  </section>;
}

interface Choice { id: string; term: OntologyTermSummary | undefined; score: number | null; suggested: Predicate; evidence: MappingRow["candidates"][number]["evidence"] | null }

function MappingRowView({ row, job, busy, onDecide }: { row: MappingRow; job: string; busy: boolean; onDecide: (body: MappingDecisionRequest) => Promise<string | null> }) {
  const d = row.definition;
  const [comment, setComment] = useState("");
  const [relations, setRelations] = useState<Record<string, Predicate>>({});
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<OntologyTermSummary[] | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const decisionFor = (objectId: string | null) => row.decisions.find(x => x.objectId === objectId);
  const accepted = row.decisions.filter(x => x.status === "accepted");
  const unmappable = decisionFor(null);
  const best = row.candidates[0];
  const headline = accepted.length ? accepted.map(x => `${PREDICATE_LABELS[x.predicate ?? "skos:relatedMatch"]}: ${termName(row.terms[x.objectId ?? ""], x.objectId ?? "")}`).join("; ")
    : best ? `best candidate ${termName(row.terms[best.objectId], best.objectId)}` : "no candidate";
  const send = async (body: Omit<MappingDecisionRequest, "definitionId" | "comment">) => {
    setRowError(null);
    const refused = await onDecide({ definitionId: d.id, comment, expectedRevision: row.revision, ...body });
    if (refused) setRowError(refused);
    else if (body.action !== "reset") setComment("");
  };
  const search = async () => {
    setSearchError(null);
    try { setFound(await searchOntologyTerms(job, query.trim())); } catch (e) { setSearchError(message(e, "The search failed.")); }
  };
  const known = new Set(row.candidates.map(c => c.objectId));
  const choices: Choice[] = [
    ...row.candidates.map(c => ({ id: c.objectId, term: row.terms[c.objectId], score: c.score, suggested: c.suggestedPredicate, evidence: c.evidence })),
    ...row.decisions.filter(x => x.objectId && !known.has(x.objectId))
      .map(x => ({ id: x.objectId!, term: row.terms[x.objectId!], score: null, suggested: x.predicate ?? "skos:relatedMatch", evidence: null })),
  ];
  for (const c of choices) known.add(c.id);
  const manual = (found ?? []).filter(t => !known.has(t.id));
  choices.push(...manual.map(t => ({ id: t.id, term: t, score: null, suggested: "skos:relatedMatch" as Predicate, evidence: null })));
  return <details className="mapping-row">
    <summary>{d.term} → {headline} <span className={`mapping-lane-badge lane-${row.lane}`}>{LANE_LABELS[row.lane]}</span>{row.lane !== "auto" && row.warnings.length > 0 && <small className="muted" title={row.warnings.map(warningText).join("\n")}> · {warningText(row.warnings[0])}{row.warnings.length > 1 ? ` (+${row.warnings.length - 1})` : ""}</small>}</summary>
    <div className="mapping-columns">
      <div><h3>Legal definition</h3><p><strong>{d.citation ?? d.anchorElementId}</strong>{d.pages.length > 0 && <small> · page {d.pages.join(", ")}</small>}</p>
        <p>{d.text}</p>
        {d.aliases.length > 0 && <p className="muted">Also: {d.aliases.join(", ")}</p>}
        <p className="muted">Scope: {d.scope.kind ?? "document"}{d.scope.governsElementId ? ` (${d.scope.governsElementId})` : ""}{d.scope.phrase ? ` — “${d.scope.phrase}”` : ""}</p>
        {d.uncertainty.length > 0 && <p className="alert warn">Uncertain: {d.uncertainty.join(", ").replace(/_/g, " ")}</p>}
        {row.warnings.length > 0 && <ul className="mapping-warnings">{row.warnings.map(w => <li key={w}>{warningText(w)}</li>)}</ul>}
      </div>
      <div><h3>Your review</h3>
        <details className="mapping-note"><summary>Add a note (optional)</summary>
          <label>Review comment<textarea value={comment} onChange={e => setComment(e.target.value)} /></label></details>
        {rowError && <p className="alert error" role="alert">{rowError}</p>}
        <div className="mapping-actions">
          {unmappable ? <button className="btn" disabled={busy} onClick={() => void send({ objectId: null, action: "reset" })}>Undo “no fitting term”</button>
            : <button className="btn" disabled={busy || accepted.length > 0} onClick={() => void send({ objectId: null, action: "unmappable" })}>No fitting ontology term</button>}
        </div>
        {unmappable && <small>No fitting term · {unmappable.reviewer} · {unmappable.decidedAt}{unmappable.comment && ` · ${unmappable.comment}`}</small>}
        <h3>Ontology candidates</h3>
        {row.candidates.length === 0 && <p className="muted">No candidate scored high enough. Search the ontology below, or confirm that no term fits.</p>}
        <ol className="mapping-candidates">{choices.map(choice => {
          const decision = decisionFor(choice.id);
          const relation = relations[choice.id] ?? decision?.predicate ?? choice.suggested;
          const t = choice.term;
          return <li key={choice.id} className={`mapping-candidate${decision ? ` ${decision.status}` : ""}`}>
            <p><strong>{t?.label ?? choice.id}</strong> <small>{t?.kind?.replace("_", " ")}{t?.owner ? ` of ${t.owner.label}` : ""}{t?.range ? ` → ${t.range.label}` : ""}</small>
              <span className="mapping-score" title="Similarity score: not a probability">{choice.score !== null ? ` similarity ${choice.score.toFixed(2)}` : " chosen manually"}</span></p>
            <small className="mapping-iri">{t?.curie ?? t?.iri ?? choice.id}</small>
            {t?.description && <p className="muted">{t.description}</p>}
            {t?.parents.length ? <p className="muted">Subclass of {t.parents.map(p => p.label).join(", ")}</p> : null}
            {choice.evidence && <details><summary>Evidence</summary><ul className="mapping-evidence">{choice.evidence.map((e, i) => <li key={i}>{evidenceText(e)}</li>)}</ul></details>}
            <label className="mapping-relation">Relation <select value={relation} disabled={busy || (Boolean(decision) && decision?.approval !== "automatic")}
              onChange={e => setRelations({ ...relations, [choice.id]: e.target.value as Predicate })}>
              {PREDICATES.map(p => <option key={p} value={p}>{PREDICATE_LABELS[p]} ({p}){p === choice.suggested && choice.evidence ? " · suggested" : ""}</option>)}
            </select></label>
            {decision ? <p className="mapping-decision">{decision.status === "accepted" ? (decision.approval === "automatic" ? "Matched automatically" : "Approved") : "Rejected"} as {PREDICATE_LABELS[decision.predicate ?? "skos:relatedMatch"]} · {decision.approval === "automatic" ? "not yet confirmed by a person" : decision.reviewer} · {decision.decidedAt}
              {decision.comment && <> · {decision.comment}</>}{decision.carriedFrom && <> · kept from an earlier ontology version</>}
              {decision.status === "accepted" && !decision.applies && <strong> · not used by rule extraction: {notApplicableText(decision.notApplicableReason)}</strong>}
              {" "}{decision.approval === "automatic" && <button className="btn small primary" disabled={busy} onClick={() => void send({ objectId: choice.id, action: "accept", predicate: relation })}>Approve</button>}
              {" "}{decision.approval === "automatic" && <button className="btn small" disabled={busy} onClick={() => void send({ objectId: choice.id, action: "reject", predicate: decision.predicate })}>Reject</button>}
              {" "}<button className="btn small" disabled={busy} onClick={() => void send({ objectId: choice.id, action: "reset" })}>{decision.approval === "automatic" ? "Undo" : "Reset"}</button></p>
              : <div className="mapping-actions">
                <button className="btn" disabled={busy || Boolean(unmappable)} onClick={() => void send({ objectId: choice.id, action: "accept", predicate: relation })}>Approve</button>
                <button className="btn" disabled={busy} onClick={() => void send({ objectId: choice.id, action: "reject", predicate: relation })}>Reject</button>
              </div>}
          </li>;
        })}</ol>
        <div className="mapping-search">
          <label>Find another ontology term <input value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === "Enter") void search(); }} /></label>
          <button className="btn small" onClick={() => void search()}>Search</button>
        </div>
        {searchError && <p className="alert error" role="alert">{searchError}</p>}
        {found && manual.length === 0 && <p className="muted">No other term matches “{query}”.</p>}
      </div>
    </div>
  </details>;
}
