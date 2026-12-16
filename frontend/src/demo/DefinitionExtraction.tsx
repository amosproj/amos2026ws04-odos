import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { DemoResult } from "./fixtures";
import "./definition-extraction.css";
import {
  HttpError, decideOntologyMapping, downloadOntologyMapping, getOntologyMapping, getOntologyMappingLlmContext, regenerateOntologyMapping,
  removeOntologyMapping, uploadOntology,
} from "./live";
import {
  type MappingDecisionRequest, type MappingLlmContext, type MappingView, type OntologySource,
} from "./ontologyMapping";
import { MappingReview } from "./MappingReview";
import { OntologyGraphExplorer } from "./graph/OntologyGraphExplorer";
import { Popover } from "./Popover";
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
  // the review is the default; the graph is an optional second view of the same mapping (the review stays mounted, so
  // its tab, drafts and notes survive a visit to the graph)
  const [mode, setMode] = useState<"review" | "graph">("review");
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ id: string; seq: number } | null>(null);
  const openInReview = (id: string) => { setMode("review"); setFocus(f => ({ id, seq: (f?.seq ?? 0) + 1 })); };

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
  const filename = result.filename ?? result.title;
  const choose = (choice: OntologyChoice) => { setError(null); onChange({ choice }); };
  const fileInput = session.choice !== "skip" && job
    ? <input ref={input} type="file" accept={ONTOLOGY_ACCEPT} hidden aria-label="Ontology file" onChange={e => upload(e.target.files?.[0])} /> : null;
  const sources = (compact: boolean) => <fieldset className={`om-sources${compact ? " compact" : ""}`}><legend className={compact ? "om-label" : "sr-only"}>Ontology source</legend>
    {SOURCES.map(([choice, title, description]) => <label key={choice} className={`om-source${session.choice === choice ? " on" : ""}`}>
      <input type="radio" name="ontology-source" value={choice} checked={session.choice === choice} disabled={busy !== null} onChange={() => choose(choice)} />
      <span><strong>{title}</strong>{!compact && <small>{description}</small>}</span>
    </label>)}
  </fieldset>;

  return <main className="workspace definition-extraction">
    {header}
    <div className="om-body">
      <header className="om-head">
        <div className="om-title">
          <h1>Ontology Mapping</h1>
          <p>Connect the legal definitions of <strong>{filename}</strong> to your ontology.</p>
        </div>
        {stored && job && <div className="om-head-tools">
          {view?.rows && <div className="om-viewswitch" role="radiogroup" aria-label="Show the mapping as">
            <button type="button" role="radio" aria-checked={mode === "review"} onClick={() => setMode("review")}><Icon name="list" size={16} />Review</button>
            <button type="button" role="radio" aria-checked={mode === "graph"} onClick={() => setMode("graph")}><Icon name="network" size={16} />Graph</button>
          </div>}
          <label className="om-reviewer mapping-reviewer" title="Your name is saved with each decision (optional)"><Icon name="user" size={16} />
            <span className="sr-only">Reviewing as</span><input value={reviewer} placeholder="Your name" onChange={e => setReviewer(e.target.value)} /></label>
          <Popover title="Ontology settings" buttonClassName="om-chip" label={<><Icon name="file" size={16} /><span>{ontology.filename}</span><Icon name="chevron-down" size={14} /></>}>
            {() => <div className="om-settings">
              <p className="om-settings-file"><strong>{ontology.title}</strong>
                <span>{ontology.filename} · {ontology.format} · version {ontology.version}</span>
                <span>{ontology.termCount} terms ({Object.entries(ontology.termKinds).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ")})</span></p>
              {ontology.warnings.length > 0 && <ul className="om-settings-warnings">{ontology.warnings.map(w => <li key={w}>{w}</li>)}</ul>}
              {sources(true)}
              {session.choice === "skip" && <p className="om-inline-note warn" role="note">A mapping is stored for this document, and rule extraction uses its accepted mappings. Remove the ontology to extract without it.</p>}
              <div className="om-settings-actions">
                {session.choice !== "skip" && <button type="button" className="btn" disabled={busy !== null} onClick={() => input.current?.click()}><Icon name="upload" size={15} />Upload a new version</button>}
                <button type="button" className="btn om-danger" disabled={busy !== null} onClick={() => void act("Removing…", () => removeOntologyMapping(job))}><Icon name="trash" size={15} />Remove ontology and decisions</button>
              </div>
              <p className="om-settings-note">{HOW}</p>
            </div>}
          </Popover>
        </div>}
      </header>
      {fileInput}
      {(loading || busy) && <p className="om-busy" role="status"><span className="om-spinner" aria-hidden="true" />{loading ? "Loading the mapping…" : busy}</p>}
      {error && <p className="alert error" role="alert">{error}</p>}
      {!job && <p className="om-empty-page">Process a real document first to load its extracted definitions.</p>}

      {job && !stored && !loading && <section className="om-setup" aria-labelledby="om-setup-heading">
        <h2 id="om-setup-heading">Choose an ontology</h2>
        <p className="om-setup-lead">Use your enterprise ontology or an industry ontology. If none is available, skip this step: rule extraction then works from the legal text alone.</p>
        {sources(false)}
        {session.choice !== "skip" && <div className="om-drop" role="button" tabIndex={0} aria-label="Choose ontology file"
          onClick={() => input.current?.click()} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.current?.click(); } }}
          onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); upload(e.dataTransfer.files?.[0]); }}>
          <Icon name="upload" size={26} /><strong>Drop an ontology file here or click to choose</strong>
          <span>TerminusDB schema JSON, JSON-LD, Turtle, RDF/XML (OWL) or N-Triples</span>
        </div>}
        <details className="om-how"><summary>How suggestions are made</summary><p>{HOW}</p></details>
      </section>}

      {view?.rows && ontology && job && <div hidden={mode !== "review"}><MappingReview view={view} job={job} busy={busy !== null} onDecide={decide}
        onRegenerate={() => void act("Matching again…", () => regenerateOntologyMapping(job))} focus={focus} onCurrentChange={setReviewing} /></div>}
      {view?.rows && ontology && job && mode === "graph" && <OntologyGraphExplorer view={view} job={job} initialDefinition={reviewing} onOpenInReview={openInReview} />}

      {ontology && <section className="om-output" aria-labelledby="om-output-heading">
        <div><h2 id="om-output-heading">Used in rule extraction</h2><LlmContextSummary context={context} /></div>
        <Popover menu title="Export the mapping" buttonClassName="btn" label={<><Icon name="download" size={15} />Export<Icon name="chevron-down" size={14} /></>}>
          {close => <>
            <button type="button" role="menuitem" onClick={() => { close(); download("sssom"); }}><strong>Download SSSOM TSV</strong><small>Reviewed mappings with justification and reviewer</small></button>
            <button type="button" role="menuitem" onClick={() => { close(); download("sssom-candidates"); }}><strong>SSSOM TSV with open candidates</strong><small>Also the suggestions nobody has decided yet</small></button>
            <button type="button" role="menuitem" onClick={() => { close(); download("json"); }}><strong>Download mapping JSON</strong><small>Adds legal citation, scope, comments and history</small></button>
          </>}
        </Popover>
      </section>}
      <div className="om-nav"><button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Back to Document</button>
        <button type="button" className="btn primary" disabled={!ready} onClick={onContinue}>{session.choice === "skip" ? "Skip and continue to Rule Extraction" : "Continue to Rule Extraction"}<Icon name="chevron-right" size={16} /></button></div>
    </div>
  </main>;
}

const SOURCES = [
  ["enterprise", "Enterprise ontology", "Company-specific terms and data structures."],
  ["industry", "Industry ontology", "Shared terms and concepts for your industry."],
  ["skip", "No ontology available", "Skip mapping and continue to rule extraction."],
] as const;
const HOW = "Suggestions are computed from names, synonyms, descriptions and the ontology structure, without an LLM. Only an unambiguous name match is accepted automatically (never as an equivalent meaning, and you can undo it); everything else waits for you. The legal wording always prevails over the ontology.";

function LlmContextSummary({ context }: { context: MappingLlmContext | null }) {
  if (!context) return <p className="muted">Checking what rule extraction will receive…</p>;
  const excluded = Object.entries(context.excluded ?? {}).filter(([, n]) => n > 0);
  const mappings = context.applicableMappings ?? 0, definitions = context.definitionsWithMappings ?? 0;
  return <div role="status" aria-label="Rule extraction context">
    <p><strong>{mappings} accepted mapping{mappings === 1 ? "" : "s"}</strong> for {definitions} definition{definitions === 1 ? "" : "s"} will be given to rule extraction, only in the requests whose legal text uses the term.</p>
    {context.definitionsState && context.definitionsState !== "current" && <p className="om-inline-note warn">The definitions are not current ({context.definitionsState}); rule extraction uses no mappings until they are.</p>}
    {excluded.length > 0 && <p className="muted">Not used: {excluded.map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(" · ")}.</p>}
  </div>;
}
