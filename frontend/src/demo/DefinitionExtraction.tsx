import { useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { DemoResult } from "./fixtures";
import { readJsonFile } from "./jsonFiles";
import "./digital-twin-validation.css";
import "./definition-extraction.css";
import { getDefinitions, getDefinitionsStatus, fileUrl } from "./live";
import { importOntology, suggestMappings, hashJson, checkDefinitionSources, mappingOutputs, type Mapping, type MappingRun } from "./ontologyMapping";

type OntologyChoice = "enterprise" | "industry" | "skip";
export interface DefinitionSession { choice: OntologyChoice; file: File | null; ontology: unknown | null; run?: MappingRun }
export const newDefinitionSession = (): DefinitionSession => ({ choice: "enterprise", file: null, ontology: null });

/** Prefer V2, then V1, then Legal JSON. Never modifies the existing extraction pipeline. */
export function definitionLegalSource(result: DemoResult): unknown {
  if (result.live?.llmInputV2 != null) return result.live.llmInputV2;
  if (result.live?.llmInputV1 != null) return result.live.llmInputV1;
  if (result.live?.legal != null) return result.live.legal;
  try { return JSON.parse(result.json); } catch { return null; }
}
/** Legacy preview helper retained for callers; the mapping page exports mappingOutputs instead. */
export function definitionPreview(result: DemoResult, session: DefinitionSession) {
  return {
    artifactType: "odos-definition-input-preview",
    status: "demo_not_mapped",
    description: "Preview only: no definitions have been extracted or mapped. Not used by rule extraction.",
    legalJson: definitionLegalSource(result),
    ontology: session.choice === "skip" ? null : { type: session.choice, filename: session.file?.name ?? null, data: session.ontology },
    mappings: [],
  };
}

export function DefinitionExtraction({ result, session, onChange, header, onBack, onContinue }: {
  result: DemoResult; session: DefinitionSession; onChange: (session: DefinitionSession) => void;
  header: ReactNode; onBack: () => void; onContinue: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const request = useRef(0);
  const [busy, setBusy] = useState(false);
  const [reviewer, setReviewer] = useState("");
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => { request.current++; }, []);
  const select = (choice: OntologyChoice) => {
    request.current++; setReading(false); setBusy(false); setError(null);
    if (input.current) input.current.value = "";
    onChange({ choice, file: null, ontology: null });
  };
  const upload = async (file: File | undefined) => {
    if (!file || session.choice === "skip") return;
    const id = ++request.current;
    setBusy(false);
    const choice = session.choice;
    setReading(true); setError(null);
    onChange({ choice, file: null, ontology: null });
    try {
      const ontology = await readJsonFile(file);
      if (request.current === id) onChange({ choice, file, ontology });
    } catch (e) {
      if (request.current === id) setError(e instanceof Error ? e.message : "The file could not be read.");
    } finally {
      if (request.current === id) { setReading(false); if (input.current) input.current.value = ""; }
    }
  };
  const run = session.run;
  const ready = !reading && (session.choice === "skip" || session.ontology !== null);
  const start = async () => {
    if (!ready || !result.live?.jobId || !session.ontology) return;
    const id = ++request.current;
    setBusy(true); setError(null);
    onChange({ ...session, run: undefined });
    try {
      const targets = importOntology(session.ontology);
      const job = result.live.jobId;
      const definitions = await getDefinitions(job);
      const legalResponse = await fetch(fileUrl(job, definitions.legalJsonSource === "reviewed" ? "reviewed_legal.json" : "document.json"));
      if (!legalResponse.ok) throw new Error("Could not load the current Legal JSON.");
      const legal: unknown = await legalResponse.json();
      const base = definitionLegalSource(result);
      if (!base) throw new Error("Legal input is missing. Reopen the document.");
      checkDefinitionSources(definitions, legal, base);
      const status = await getDefinitionsStatus(job);
      if (status.state !== "current" || status.legalJsonSha256 !== definitions.legalJsonSha256) throw new Error("The legal source changed. Reload the document before mapping.");
      const [ontologyHash, legalHash, baseHash] = await Promise.all([hashJson(session.ontology), hashJson(legal), hashJson(base)]);
      if (request.current !== id) return;
      onChange({ ...session, run: { targets, definitions, legal, base, ontology: session.ontology, mappings: suggestMappings(definitions, targets), ontologyHash, legalHash, baseHash, createdAt: new Date().toISOString() } });
    } catch (e) { if (request.current === id) setError(e instanceof Error ? e.message : "Mapping could not be completed."); }
    finally { if (request.current === id) setBusy(false); }
  };
  const edit = (index: number, patch: Partial<Mapping>) => {
    if (!run) return;
    request.current++;
    setError(null);
    onChange({ ...session, run: { ...run, mappings: run.mappings.map((m,i) => i === index ? { ...m, ...patch, status: "pending", reviewer: "", reviewedAt: null } : m) } });
  };
  const decide = (index: number, status: Mapping["status"]) => {
    if (!run) return;
    const m = run.mappings[index];
    if (!reviewer.trim()) { setError("Enter your reviewer name before saving a decision."); return; }
    if (status === "accepted" && (!m.targetId || m.relation === "unmapped")) { setError("Choose a target and mapping relation before accepting."); return; }
    if ((m.uncertainty.length || m.relation !== "exact") && status === "accepted" && !m.comment.trim()) { setError("Add a comment explaining scope or uncertainty before accepting this mapping."); return; }
    if (status === "rejected" && !m.comment.trim()) { setError("Add a reason before rejecting a suggestion."); return; }
    request.current++;
    setError(null);
    onChange({ ...session, run: { ...run, mappings: run.mappings.map((m,i) => i === index ? { ...m, status, reviewer: reviewer.trim(), reviewedAt: new Date().toISOString() } : m) } });
  };
  const download = async (kind: "mappedDefinitions" | "v3") => {
    if (!run) return;
    if (!result.live?.jobId) return;
    const generation = request.current;
    try {
      const status = await getDefinitionsStatus(result.live.jobId);
      if (status.state !== "current" || status.legalJsonSha256 !== run.definitions.legalJsonSha256) {
        onChange({ ...session, run: undefined });
        throw new Error("The definitions changed. Generate and review new mapping suggestions.");
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Could not verify the current definitions."); return; }
    if (generation !== request.current) return;
    const output = mappingOutputs(run)[kind];
    const href = URL.createObjectURL(new Blob([JSON.stringify(output, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = href;
    link.download = `${(result.filename ?? "document").replace(/\.pdf$/i, "")}.${kind === "v3" ? "llm-input-v3" : "mapped-definitions"}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  return <main className="workspace definition-extraction">
    {header}
    <div className="twin-body">
      <div className="twin-heading"><h1>Definition Extraction</h1><span className="demo-status">Mapping review</span></div>
      <p className="muted">Connect terms from the extracted legal document to ontology classes, properties and relationships, so rules and digital twin data can use consistent definitions.</p>
      <section className="twin-card" aria-labelledby="definition-source-heading">
        <div className="twin-source"><Icon name="file" size={18} /><span id="definition-source-heading">Source: <strong>{result.filename ?? result.title}</strong><small>Extracted Legal JSON</small></span></div>
        <h2>Choose an ontology</h2>
        <p className="muted">Use your enterprise ontology, an industry ontology, or skip this step if no ontology is available.</p>
        <fieldset className="definition-choices"><legend className="definition-legend">Ontology source</legend>
          {([
            ["enterprise", "Enterprise ontology", "Company-specific terms and data structures."],
            ["industry", "Industry ontology", "Shared terms and concepts for your industry."],
            ["skip", "No ontology available", "Skip mapping and continue to rule extraction."],
          ] as const).map(([choice, title, description]) => <label key={choice} className={`definition-choice${session.choice === choice ? " selected" : ""}`}>
            <input type="radio" name="ontology-source" value={choice} checked={session.choice === choice} onChange={() => select(choice)} />
            <span><strong>{title}</strong><small>{description}</small></span>
          </label>)}
        </fieldset>
        {session.choice !== "skip" && <>
          <div className="twin-upload" role="button" tabIndex={0} aria-label="Choose ontology JSON file"
            onClick={() => input.current?.click()} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.current?.click(); } }}
            onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); void upload(e.dataTransfer.files?.[0]); }}>
            <Icon name="upload" size={28} /><strong>Drop an ontology JSON file here or click to choose</strong><span>JSON · {session.choice === "enterprise" ? "Enterprise" : "Industry"} ontology</span>
          </div>
          <input ref={input} type="file" accept=".json,application/json" hidden aria-label="Ontology JSON file" onChange={e => void upload(e.target.files?.[0])} />
        </>}
        {session.file && <div className="twin-file" role="status"><Icon name="file" size={18} /><span><strong>{session.file.name}</strong><small>Selected locally · JSON syntax checked</small></span><button type="button" className="btn small" onClick={() => select(session.choice)}>Remove file</button></div>}
        {reading && <p role="status">Checking JSON syntax…</p>}
        {error && <p className="alert error" role="alert">{error}</p>}
        <p className="twin-note">Uses the current Definitions JSON and Legal JSON. Suggestions use local name matching, not an LLM. They are candidates, not verified equivalences. You can manually select classes or properties for unmatched terms.</p>
        {session.choice !== "skip" && <button className="btn primary" disabled={!ready || busy || !result.live?.jobId} onClick={() => void start()}>{busy ? "Loading definitions and matching…" : run ? "Regenerate suggestions" : "Map definitions"}</button>}
        {!result.live?.jobId && <p>Process a real document first to load its extracted definitions.</p>}
      </section>
      {run && <section className="twin-card" aria-label="Review definition mappings">
        <h2>Review mappings</h2>
        <p>{run.mappings.filter(m => m.status === "accepted").length} accepted · {run.mappings.filter(m => m.status === "rejected").length} rejected · {run.mappings.filter(m => m.status === "pending").length} pending</p>
        <label>Reviewer name <input value={reviewer} onChange={e => setReviewer(e.target.value)} /></label>
        <p className="muted">Compare meaning and scope, not only names. Editing resets the decision. Rejection removes a proposed link, not the legal requirement.</p>
        {run.mappings.length === 0 && <p>No definitions were extracted. The legal input remains unchanged.</p>}
        {run.mappings.map((m,i) => {
          const target = run.targets.find(t => t.id === m.targetId);
          return <details className="mapping-row" key={m.id} >
            <summary>{m.term} → {target?.label ?? "Unmapped"} <span>{m.status}</span></summary>
            <div className="mapping-columns"><div><h3>Legal source</h3><p>{m.citation}</p><p>{m.text}</p><small>{m.sourceElementId}</small><details><summary>Show definition JSON</summary><pre>{JSON.stringify(run.definitions.definitions.find(d => d.id === m.definitionId), null, 2)}</pre></details></div>
            <div><h3>Ontology target</h3><label>Target <select value={m.targetId} onChange={e => edit(i, { targetId: e.target.value, relation: e.target.value ? "approximate" : "unmapped" })}><option value="">Unmapped / no target</option>{run.targets.map(t => <option key={t.id} value={t.id}>{t.kind}: {t.label}{t.owner ? ` (${t.owner.split(/[#:]/).pop()})` : ""}</option>)}</select></label>
            {target && <><p>{target.description}</p><small>{target.iri}</small>{target.type && <p>Type: {target.type}</p>}<details><summary>Show source schema JSON</summary><pre>{JSON.stringify(target.source,null,2)}</pre></details></>}
            <label>Relation <select value={m.relation} onChange={e => edit(i, { relation: e.target.value as Mapping["relation"] })}>{["approximate","exact","target_broader","target_narrower","unmapped"].map(r => <option key={r}>{r}</option>)}</select></label>
            <p>{m.reason}</p><label>Review comment / scope explanation<textarea value={m.comment} onChange={e => edit(i, { comment: e.target.value })} /></label>
            <div className="mapping-actions"><button className="btn" onClick={() => decide(i,"accepted")}>Accept mapping</button><button className="btn" onClick={() => decide(i,"rejected")}>Reject suggestion</button><button className="btn" onClick={() => edit(i,{})}>Leave pending</button></div>
            {m.reviewedAt && <small>{m.reviewer} · {m.reviewedAt}</small>}</div></div>
          </details>;
        })}
      </section>}
      {run && <section className="twin-card" aria-labelledby="definition-output-heading"><h2 id="definition-output-heading">Mapping outputs</h2>
        <p>The mapped-definitions document includes every decision and source definition. V3 keeps the existing legal input and includes only accepted mappings and their definitions; pending and rejected entries stay listed as unresolved.</p>
        <div className="mapping-actions"><button className="btn" onClick={() => void download("mappedDefinitions")}>Download mapped definitions JSON</button><button className="btn" onClick={() => void download("v3")}>Download LLM input JSON V3</button></div>
        <p className="twin-note">Reviews stay in this document session; download to keep a copy. V1/V2 and existing rules are unchanged. Rule extraction still uses its existing input, not this V3 download.</p>
      </section>}
      <div className="twin-actions"><button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Back to Document</button>
        <button type="button" className="btn primary" disabled={!ready || busy || (session.choice !== "skip" && !run)} onClick={onContinue}>{session.choice === "skip" ? "Skip and continue to Rule Extraction" : "Continue to Rule Extraction"}<Icon name="chevron-right" size={16} /></button></div>
    </div>
  </main>;
}
