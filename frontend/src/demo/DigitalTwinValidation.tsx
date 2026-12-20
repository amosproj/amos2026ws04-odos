import { useEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { ResultsPlace, ValidationReport } from "./RuleValidationResults";
import "./digital-twin-validation.css";
import { readJsonFile, readTwinFile } from "./jsonFiles";
import { cancelValidationRun, listSavedValidationReports, type SavedValidationReportSummary } from "./live";
import { RumlValidationPanel, newRumlChoice, type RumlChoice } from "./ruml/RumlValidationPanel";
import { getSavedRun, getValidationWorkspace, savedFile, type RumlRunResult, type ValidationWorkspace } from "./ruml/rumlApi";
import { UnifiedSavedRuns } from "./ruml/SavedValidation";
import "./ruml/ruml.css";
import "./compliance/compliance.css";

/** The validation engines. SHACL runs the 08C SHACL + LLM pipeline; RUML (Issue #145) is optional and experimental. Only the
 *  selected one runs; each has its own backend endpoints and implementation. */
export type ValidationEngine = "shacl" | "ruml";

/** What the reviewer chose and saw on the validation step of one document, kept by the app (in memory only) while other
 *  workflow steps are open. */
export interface TwinSession {
  file: File | null;
  ruleFile: File | null;
  engine: ValidationEngine;
  /** the RUML engine's own choices (mapping, twin schema, an unfinished run) */
  ruml: RumlChoice;
  /** The results made from these files (examples, or a RUML run's); `open`: they were on screen when the step was left. */
  results: { report: ValidationReport; place: ResultsPlace | null; open: boolean; ruml?: RumlRunResult } | null;
}

type StepState = "todo" | "busy" | "done" | "error";

/** The number of a configuration step, or its state once known (ready, being checked, a problem). */
function StepMark({ n, state }: { n: number; state: StepState }) {
  const label = { todo: "to do", busy: "being checked", done: "ready", error: "needs attention" }[state];
  return (
    <span className={`cv-step-mark is-${state}`} aria-label={`Step ${n}: ${label}`} role="img">
      {state === "done" ? <Icon name="check" size={14} /> : state === "error" ? <Icon name="alert" size={14} /> : state === "busy" ? <span className="spinner" aria-hidden="true" /> : n}
    </span>
  );
}

export const newTwinSession = (): TwinSession => ({ file: null, ruleFile: null, engine: "shacl", ruml: newRumlChoice(), results: null });

/** Digital Twin upload and validation runner: SHACL (08C pipeline supporting .json, .jsonld, and .ttl) or RUML (experimental). */
export function DigitalTwinValidation({ documentName, ruleSourceName, header, session, onBack, onRunValidation, onCheckResult, onOpenShaclReport, onShowExampleResults, jobId, hasExtractedRules = false, onRumlResult, lastResults }:
  { documentName: string; ruleSourceName?: string; header?: ReactNode; session?: MutableRefObject<TwinSession>; onBack: () => void;
    onRunValidation?: (twinFile: File, ruleFile: File | null, onStatus?: (status: string) => void, onStarted?: (validationId: string) => void) => Promise<void>;
    onCheckResult?: () => Promise<void>;
    onOpenShaclReport?: (validationId: string) => Promise<void>;
    onShowExampleResults?: (
    twinName: string,
    ruleName: string
  ) => void;
    /** the document's job, whose extracted rules RUML can read on the server */
    jobId?: string;
    hasExtractedRules?: boolean;
    onRumlResult?: (result: RumlRunResult) => void;
    /** the results of the last run made from these inputs, still in memory: offered again without running anything */
    lastResults?: { label: string; open: () => void } | null; }) {
  const input = useRef<HTMLInputElement>(null);
  const ruleInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(session?.current.file ?? null);
  const [ruleFile, setRuleFile] = useState<File | null>(session?.current.ruleFile ?? null);
  const [error, setError] = useState<string | null>(null);
  const [ruleError, setRuleError] = useState<string | null>(null);
  const twinRead = useRef(0);
  const ruleRead = useRef(0);
  const [readingTwin, setReadingTwin] = useState(false);
  const [readingRule, setReadingRule] = useState(false);
  const [validating, setValidating] = useState(false);
  const [valStatus, setValStatus] = useState<string | null>(null);
  const [activeValId, setActiveValId] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);
  const [demonstrated, setDemonstrated] = useState(false);
  const [engine, setEngine] = useState<ValidationEngine>(session?.current.engine ?? "shacl");
  const rumlChoice = useRef<RumlChoice>(session?.current.ruml ?? newRumlChoice());
  // what the backend saved with the document: its runs and mapping proposals, and the inputs of the latest one
  const [saved, setSaved] = useState<ValidationWorkspace | null>(null);
  const [shaclSaved, setShaclSaved] = useState<SavedValidationReportSummary[]>([]);
  const [restored, setRestored] = useState<string | null>(null); // when the inputs were restored: the RUML panel starts afresh
  const touched = useRef(false); // the user chose something here: saved inputs never replace it

  useEffect(() => {
    let live = true;
    listSavedValidationReports()
      .then((list) => { if (live && Array.isArray(list)) setShaclSaved(list); })
      .catch(() => undefined);
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (!jobId) return;
    let live = true;
    (async () => {
      const ws = await getValidationWorkspace(jobId);
      if (!live) return;
      setSaved(ws);
      const { twin, mapping, schema } = ws.inputs;
      // restore only into an untouched step of a document whose rules are validated (not an uploaded Rule JSON)
      if (!twin || touched.current || session?.current.file || session?.current.ruleFile || !hasExtractedRules) return;
      const [t, m, sc] = await Promise.all([savedFile(jobId, twin), mapping ? savedFile(jobId, mapping) : null, schema ? savedFile(jobId, schema) : null]);
      if (!live || touched.current) return;
      Object.assign(rumlChoice.current, { mappingFile: m, schemaFile: sc, runId: null });
      setFile(t); setEngine("ruml"); setRestored(twin.savedAt);
    })().catch(() => undefined); // nothing saved, or no backend: the step works as before
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  useEffect(() => {
    const kept = session?.current;
    if (!kept || (kept.file === file && kept.ruleFile === ruleFile && kept.engine === engine)) return;
    Object.assign(kept, { file, ruleFile, engine, results: null }); // results belong to the files and engine they were made with
  }, [session, file, ruleFile, engine]);
  useEffect(() => { if (session) session.current.ruml = rumlChoice.current; }, [session]);

  const choose = async (next: File | undefined) => {
    if (!next) return;
    touched.current = true;
    const read = ++twinRead.current;
    setDemonstrated(false); setError(null); setFile(null); setReadingTwin(true);
    try {
      await readTwinFile(next);
      if (read === twinRead.current) setFile(next);
    } catch (e) {
      if (read === twinRead.current) { setError(e instanceof Error ? e.message : String(e)); if (input.current) input.current.value = ""; }
    } finally { if (read === twinRead.current) setReadingTwin(false); }
  };
  const chooseRules = async (next: File | undefined) => {
    if (!next) return;
    touched.current = true;
    const read = ++ruleRead.current;
    setDemonstrated(false); setRuleError(null); setRuleFile(null); setReadingRule(true);
    try {
      await readJsonFile(next);
      if (read === ruleRead.current) setRuleFile(next);
    } catch (e) {
      if (read === ruleRead.current) { setRuleError(e instanceof Error ? e.message : String(e)); if (ruleInput.current) ruleInput.current.value = ""; }
    } finally { if (read === ruleRead.current) setReadingRule(false); }
  };
  const extractedRules = () => {
    ruleRead.current++; setReadingRule(false);
    setRuleFile(null); setRuleError(null); setDemonstrated(false);
    if (ruleInput.current) ruleInput.current.value = "";
  };
  const clear = () => {
    touched.current = true;
    twinRead.current++; setReadingTwin(false);
    setFile(null); setError(null); setDemonstrated(false);
    if (input.current) input.current.value = "";
  };

  const runShacl = async () => {
    if (!file || !onRunValidation) return;
    setError(null); setValidating(true); setStopping(false); setActiveValId(null); setValStatus("queued");
    try {
      await onRunValidation(file, ruleFile, setValStatus, setActiveValId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setValidating(false); setStopping(false); setActiveValId(null); setValStatus(null);
    }
  };
  const stopShacl = async () => {
    if (!activeValId) return;
    setStopping(true);
    setValStatus("Stopping after current rule…");
    try { await cancelValidationRun(activeValId); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  const checkResult = async () => {
    if (onCheckResult) {
      setError(null);
      try {
        await onCheckResult();
      } catch (e) {
        if (file && onShowExampleResults) onShowExampleResults(file.name, ruleFile?.name ?? ruleSourceName ?? documentName);
        else setError(e instanceof Error ? e.message : String(e));
      }
      return;
    }
    if (!file) return;
    if (onShowExampleResults) onShowExampleResults(file.name, ruleFile?.name ?? ruleSourceName ?? documentName);
    else setDemonstrated(true);
  };
  const ruleState: StepState = ruleError ? "error" : readingRule ? "busy" : "done";
  const twinState: StepState = error && !file ? "error" : readingTwin ? "busy" : file ? "done" : "todo";
  const pickTwin = () => input.current?.click();

  return (
    <main className="workspace twin-validation">
      {header}
      <div className="twin-body cv-config">
        <div className="twin-heading">
          <div>
            <p className="cv-eyebrow">Validation inputs</p>
            <h1>Compliance Validation</h1>
          </div>
          <span className="demo-status">{engine === "ruml" ? "Experimental" : "Preview"}</span>
        </div>
        <p className="muted cv-lead">Choose the rules and the digital twin, pick a validation engine and run it. The results then open for analysis.</p>
        {lastResults && !touched.current && (
          <div className="cv-resume" role="note">
            <Icon name="chart" size={18} />
            <span><strong>Results of your last validation are still available.</strong><small>{lastResults.label}</small></span>
            <button className="btn" type="button" onClick={lastResults.open}>Open results<Icon name="chevron-right" size={16} /></button>
          </div>
        )}

        <section className="twin-card cv-steps" aria-labelledby="twin-upload-heading">
          <ol className="cv-step-list">
            <li className={`cv-step is-${ruleState}`}>
              <StepMark n={1} state={ruleState} />
              <div className="cv-step-body">
                <h2 className="cv-step-title">Regulatory rules</h2>
                <div className="twin-source">
                  <Icon name="file" size={18} />
                  <span>Rule source: <strong>{ruleFile ? ruleFile.name : ruleSourceName ?? documentName}</strong>
                    {!ruleFile && <small>Extracted Rule JSON</small>}
                  </span>
                  <div className="twin-source-actions">
                    <button className="btn small" type="button" aria-describedby="rule-source-help" onClick={() => ruleInput.current?.click()}>Upload Rule JSON</button>
                    {(ruleFile || ruleError) && <button className="btn small" type="button" onClick={extractedRules}>Use extracted rules</button>}
                  </div>
                </div>
                <p className="muted cv-help" id="rule-source-help">Use the extracted rules, or upload Rule JSON from another legal document.</p>
                <input ref={ruleInput} id="rule-source-file" type="file" accept=".json,application/json" hidden
                       aria-label="Upload Rule JSON source" onChange={event => chooseRules(event.target.files?.[0])} />
                {ruleError && <p className="alert error" role="alert">{ruleError}</p>}
              </div>
            </li>

            <li className={`cv-step is-${twinState}`}>
              <StepMark n={2} state={twinState} />
              <div className="cv-step-body">
                <h2 className="cv-step-title" id="twin-upload-heading">Digital twin data</h2>
                {/* once a file is chosen the drop zone steps aside: replacing it is one click on the file row */}
                <div className={`twin-upload${file ? " cv-hidden" : ""}`} role="button" tabIndex={file ? -1 : 0} aria-label="Choose digital twin JSON file" aria-hidden={file ? true : undefined}
                     onClick={pickTwin}
                     onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pickTwin(); } }}
                     onDragOver={event => event.preventDefault()}
                     onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files?.[0]); }}>
                  <Icon name="upload" size={24} />
                  <strong>Drop a JSON file here or click to choose</strong>
                  <span>JSON, JSON-LD or Turtle</span>
                </div>
                <input ref={input} id="digital-twin-file" type="file" accept=".json,.jsonld,.ttl,application/json,text/turtle" hidden
                       aria-label="Digital twin JSON file" onChange={event => choose(event.target.files?.[0])} />
                {file && <div className="twin-file" role="status"
                              onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files?.[0]); }}>
                  <Icon name="cube" size={18} />
                  <span><strong>{file.name}</strong><small>{Math.max(1, Math.round(file.size / 1024)).toLocaleString()} KB · selected locally</small></span>
                  <button className="btn small" type="button" onClick={pickTwin} disabled={validating}>Replace</button>
                  <button className="btn small" type="button" onClick={clear} disabled={validating}>Remove file</button>
                </div>}
                {(readingTwin || readingRule) && <p role="status" className="muted"><span className="spinner" aria-hidden="true" /> Checking JSON syntax…</p>}
                {error && <p className="alert error" role="alert">{error}</p>}
              </div>
            </li>

            <li className="cv-step is-done">
              <StepMark n={3} state="done" />
              <div className="cv-step-body">
                <h2 className="cv-step-title">Validation engine</h2>
                <fieldset className="engine-choice cv-engines">
                  <legend className="sr-only">Validation engine</legend>
                  <label><input type="radio" name="validation-engine" value="shacl" checked={engine === "shacl"} onChange={() => { touched.current = true; setEngine("shacl"); }} />
                    <span><strong>SHACL</strong><small>08C SHACL pipeline: shapes generated per rule, then checked against the twin</small></span></label>
                  <label><input type="radio" name="validation-engine" value="ruml" checked={engine === "ruml"} onChange={() => { touched.current = true; setEngine("ruml"); }} />
                    <span><strong>RUML <span className="ruml-experimental">Experimental</span></strong><small>deterministic RUML engine; needs an external mapping of the twin</small></span></label>
                </fieldset>
              </div>
            </li>
          </ol>
        </section>

        <section className="twin-card cv-run-card" aria-label={engine === "ruml" ? "RUML validation" : "Run the validation"}>
          {engine === "ruml" ? <>
            {restored && <p className="saved-note saved-restored" role="note">Restored the digital twin, mapping and twin schema last used with this document
              {" "}(saved {new Date(restored).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}). Choose other files to change them.</p>}
            <RumlValidationPanel key={restored ?? "chosen"}
              rules={ruleFile ? { file: ruleFile } : jobId && hasExtractedRules ? { jobId } : null}
              twinFile={file} choice={rumlChoice.current} savedProposals={ruleFile ? [] : saved?.proposals}
              onResult={(result) => onRumlResult?.(result)} />
          </> : <>
            <h2 className="cv-step-title">Run the SHACL validation</h2>
            {!file && <p className="muted">Choose a digital twin (step 2) to run the validation.</p>}
            {validating && (
              <div className="ruml-progress" role="status" aria-live="polite">
                <span>Running 08C Digital Twin validation ({valStatus ?? "starting"})…</span>
                <div className="ruml-progress-track cv-indeterminate"><div className="ruml-progress-fill" /></div>
              </div>
            )}
            <div className="twin-actions">
              {onRunValidation && (
                <button className="btn primary" type="button" disabled={!file || !!ruleError || readingTwin || readingRule || validating} onClick={runShacl}>
                  {validating ? "Validating…" : "Run Validation"}
                </button>
              )}
              {validating && activeValId && (
                <button className="btn" type="button" disabled={stopping} onClick={stopShacl}>{stopping ? "Stopping…" : "Stop Validation"}</button>
              )}
              <button className={onRunValidation ? "btn" : "btn primary"} type="button"
                      disabled={onCheckResult ? validating : (!file || !!ruleError || readingTwin || readingRule || validating)} onClick={checkResult}>
                Check Result
              </button>
            </div>
            <p className="twin-note">
              <Icon name="info" size={16} />
              <span>{onRunValidation ? "Completed validation reports are saved automatically. Click Check Result to open the latest report." : "Validation is not connected yet."}</span>
            </p>
            {demonstrated && <div className="twin-demo-result" role="status">
              <strong>Validation preview</strong>
              <p>This is where the results for {file?.name} using {ruleFile ? ruleFile.name : "the extracted rules"} will appear once validation is implemented. No rules or file contents have been checked.</p>
            </div>}
          </>}
        </section>

        {(shaclSaved.length > 0 || (saved?.runs?.length ?? 0) > 0) && (
          <section className="twin-card cv-run-card" aria-label="Saved validation history">
            <UnifiedSavedRuns
              shaclRuns={shaclSaved}
              rumlRuns={saved?.runs ?? []}
              openShacl={onOpenShaclReport}
              openRuml={jobId ? async (id) => onRumlResult?.(await getSavedRun(jobId, id)) : undefined}
            />
          </section>
        )}

        <div className="twin-actions cv-config-foot">
          <button className="btn" type="button" onClick={onBack} disabled={validating}><Icon name="back" size={16} />Back to Rule Review</button>
        </div>
      </div>
    </main>
  );
}
