import { useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { DemoResult } from "./fixtures";
import { readJsonFile } from "./jsonFiles";
import "./digital-twin-validation.css";
import "./definition-extraction.css";

type OntologyChoice = "enterprise" | "industry" | "skip";
export interface DefinitionSession { choice: OntologyChoice; file: File | null; ontology: unknown | null }
export const newDefinitionSession = (): DefinitionSession => ({ choice: "enterprise", file: null, ontology: null });

/** Preview only. Uses the reduced legal input when available; never writes to the extraction pipeline. */
export function definitionLegalSource(result: DemoResult): unknown {
  if (result.live?.llmInputV1 != null) return result.live.llmInputV1;
  if (result.live?.legal != null) return result.live.legal;
  try { return JSON.parse(result.json); } catch { return null; }
}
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
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => { request.current++; }, []);
  const select = (choice: OntologyChoice) => {
    request.current++; setReading(false); setError(null);
    if (input.current) input.current.value = "";
    onChange({ choice, file: null, ontology: null });
  };
  const upload = async (file: File | undefined) => {
    if (!file || session.choice === "skip") return;
    const id = ++request.current;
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
  const ready = !reading && (session.choice === "skip" || session.ontology !== null);
  const download = () => {
    if (!ready) return;
    const href = URL.createObjectURL(new Blob([JSON.stringify(definitionPreview(result, session), null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = href;
    link.download = `${(result.filename ?? "document").replace(/\.pdf$/i, "")}.definition-input-preview.json`;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  return <main className="workspace definition-extraction">
    {header}
    <div className="twin-body">
      <div className="twin-heading"><h1>Definition Extraction</h1><span className="demo-status">Preview</span></div>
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
        <p className="twin-note"><Icon name="info" size={16} /><span>Ontology mapping is not connected yet. Existing legal definitions remain available in the Document page’s Definitions tab. This preview makes no model calls; you can continue without mapping.</span></p>
      </section>
      <section className="twin-card" aria-labelledby="definition-output-heading">
        <h2 id="definition-output-heading">LLM input with definitions</h2>
        <p className="muted">Once implemented, this output will combine the legal input with reviewed definition mappings. Unmatched or ambiguous terms will remain visible for review.</p>
        <button type="button" className="btn" disabled={!ready} onClick={download}>Download demo LLM input JSON</button>
        <p className="twin-note">The demo download contains the legal input, your selected ontology and an empty mapping list. It is not a mapped result and is not used for rule extraction.</p>
      </section>
      <div className="twin-actions"><button type="button" className="btn" onClick={onBack}><Icon name="back" size={16} />Back to Document</button>
        <button type="button" className="btn primary" disabled={!ready} onClick={onContinue}>{session.choice === "skip" ? "Skip and continue to Rule Extraction" : "Continue to Rule Extraction"}<Icon name="chevron-right" size={16} /></button></div>
    </div>
  </main>;
}
