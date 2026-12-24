import { useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import "./digital-twin-validation.css";
import { readJsonFile, readTwinFile } from "./jsonFiles";
import { getRuleReviews } from "./live";
import { PageHead } from "./PageHead";
import type { ResultRef, ValidationEngine } from "./route";
import { RunCard } from "./ValidationActivity";
import { RumlValidationPanel, newRumlChoice, type RumlChoice } from "./ruml/RumlValidationPanel";
import { savedFile } from "./ruml/rumlApi";
import { SavedResults, useSavedResults, when } from "./ruml/SavedValidation";
import { jobKey, useValidationJobs } from "./validationJobs";
import "./ruml/ruml.css";
import "./compliance/compliance.css";

/** What the reviewer chose on the validation step of one document, kept by the app (in memory only) while other steps or
 *  documents are open. Runs and results are not kept here: they belong to `validationJobs` and to the saved results. */
export interface TwinSession {
  file: File | null;
  ruleFile: File | null;
  engine: ValidationEngine;
  /** the RUML engine's own choices (mapping, twin schema, which rules) */
  ruml: RumlChoice;
  /** when the files are the ones saved with the document's last RUML run: when that was */
  restoredAt: string | null;
  /** the user chose a file here: saved inputs never replace it */
  touched: boolean;
  /** the user chose the engine: restoring the saved inputs leaves that choice */
  engineChosen: boolean;
  /** the result that was on screen when the step was left */
  openResult: ResultRef | null;
}

export const newTwinSession = (): TwinSession => ({ file: null, ruleFile: null, engine: "shacl", ruml: newRumlChoice(), restoredAt: null, touched: false, engineChosen: false, openResult: null });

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

/** How the document's rules stand in Rule Review; null while unknown or without review storage. */
function useReviewCounts(jobId: string | undefined, hasRules: boolean) {
  const [counts, setCounts] = useState<{ of: string; pending: number; accepted: number; rejected: number } | null>(null);
  useEffect(() => {
    if (!jobId || !hasRules) return;
    const left = new AbortController();
    getRuleReviews(jobId, left.signal).then((r) => { if (!left.signal.aborted && r?.counts) setCounts({ of: jobId, ...r.counts }); }, () => undefined);
    return () => left.abort();
  }, [jobId, hasRules]);
  return counts?.of === jobId ? counts : null;
}

/** The validation step of a document: its rules, a digital twin and an engine, the run started from them, and the document's
 *  saved results. A finished run is announced here and in the header; its results open when the user asks for them. */
export function DigitalTwinValidation({ documentName, ruleSourceName, ruleCount = null, rulesSince = null, header, session, jobId, hasExtractedRules = false, onBack, onOpenResult }: {
  documentName: string;
  ruleSourceName?: string;
  ruleCount?: number | null;
  /** when the document's rules were extracted (ISO), to tell older results apart */
  rulesSince?: string | null;
  header?: ReactNode;
  /** kept between visits; changed in place */
  session: TwinSession;
  /** the document; without one (no backend job) nothing can be validated */
  jobId?: string;
  hasExtractedRules?: boolean;
  onBack: () => void;
  onOpenResult: (ref: ResultRef) => void;
}) {
  const runs = useValidationJobs();
  const input = useRef<HTMLInputElement>(null);
  const ruleInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(session.file);
  const [ruleFile, setRuleFile] = useState<File | null>(session.ruleFile);
  const [engine, setEngine] = useState<ValidationEngine>(session.engine);
  const [restored, setRestored] = useState<string | null>(session.restoredAt);
  const [panel, setPanel] = useState(0); // the RUML panel starts afresh once its files were restored
  const [twinError, setTwinError] = useState<string | null>(null);
  const [ruleError, setRuleError] = useState<string | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [stopError, setStopError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const twinRead = useRef(0);
  const ruleRead = useRef(0);
  const [readingTwin, setReadingTwin] = useState(false);
  const [readingRule, setReadingRule] = useState(false);
  const reviews = useReviewCounts(jobId, hasExtractedRules);

  const own = runs?.jobs.filter((j) => j.document.id === jobId) ?? [];
  const finished = own.filter((j) => j.status !== "running").map(jobKey).join(" ");
  const saved = useSavedResults(jobId, finished); // read again when a run of this document has ended
  const shownRuns = own.filter((j) => !j.seen || j.temporary);
  const running = own.some((j) => j.engine === "shacl" && j.status === "running");

  // the inputs of the document's last RUML run come back into an untouched step
  const { workspace } = saved;
  useEffect(() => {
    if (!jobId || !workspace) return;
    const { twin, mapping, schema } = workspace.inputs;
    if (!twin || session.touched || session.file || session.ruleFile || !hasExtractedRules) return;
    const left = new AbortController(), { signal } = left;
    (async () => {
      const [t, m, sc] = await Promise.all([savedFile(jobId, twin, signal), mapping ? savedFile(jobId, mapping, signal) : null, schema ? savedFile(jobId, schema, signal) : null]);
      if (signal.aborted || session.touched) return;
      Object.assign(session.ruml, { mappingFile: m, schemaFile: sc });
      setFile(t); setRestored(twin.savedAt);
      if (!session.engineChosen) setEngine("ruml"); setPanel((n) => n + 1);
    })().catch(() => undefined); // the files are gone: the step starts empty
    return () => left.abort();
  }, [jobId, workspace, hasExtractedRules, session]);

  useEffect(() => { Object.assign(session, { file, ruleFile, engine, restoredAt: restored }); }, [session, file, ruleFile, engine, restored]);

  // choosing an engine is not an input: the files of the last run still come back
  const pickEngine = (next: ValidationEngine) => { session.engineChosen = true; setEngine(next); };
  const touch = () => { session.touched = true; setRestored(null); setRunError(null); };
  const choose = async (next: File | undefined) => {
    if (!next) return;
    touch();
    const read = ++twinRead.current;
    setTwinError(null); setFile(null); setReadingTwin(true);
    try {
      await readTwinFile(next);
      if (read === twinRead.current) setFile(next);
    } catch (e) {
      if (read === twinRead.current) { setTwinError(e instanceof Error ? e.message : String(e)); if (input.current) input.current.value = ""; }
    } finally { if (read === twinRead.current) setReadingTwin(false); }
  };
  const chooseRules = async (next: File | undefined) => {
    if (!next) return;
    touch();
    const read = ++ruleRead.current;
    setRuleError(null); setRuleFile(null); setReadingRule(true);
    try {
      await readJsonFile(next);
      if (read === ruleRead.current) setRuleFile(next);
    } catch (e) {
      if (read === ruleRead.current) { setRuleError(e instanceof Error ? e.message : String(e)); if (ruleInput.current) ruleInput.current.value = ""; }
    } finally { if (read === ruleRead.current) setReadingRule(false); }
  };
  const extractedRules = () => {
    touch();
    ruleRead.current++; setReadingRule(false);
    setRuleFile(null); setRuleError(null);
    if (ruleInput.current) ruleInput.current.value = "";
  };
  const clear = () => {
    touch();
    twinRead.current++; setReadingTwin(false);
    setFile(null); setTwinError(null);
    if (input.current) input.current.value = "";
  };

  const runShacl = async () => {
    if (!file || !runs || !jobId || starting) return;
    setRunError(null); setStopError(null); setStarting(true);
    try { await runs.startShacl({ id: jobId, name: documentName }, file, ruleFile); }
    catch (e) { setRunError(e instanceof Error ? e.message : String(e)); }
    finally { setStarting(false); }
  };

  const hasRules = ruleFile !== null || hasExtractedRules;
  const ruleState: StepState = ruleError ? "error" : readingRule ? "busy" : hasRules ? "done" : "todo";
  const twinState: StepState = twinError ? "error" : readingTwin ? "busy" : file ? "done" : "todo";
  const pickTwin = () => input.current?.click();
  const missing = !jobId ? "This document is not stored on the server, so it cannot be validated."
    : !hasRules ? "Extract the rules of this document first, or upload a Rule JSON file." : ruleError ? "Choose a readable Rule JSON file, or use the extracted rules." : !file ? "Choose a digital twin." : null;

  return (
    <main className="workspace">
      {header}
      <div className="page-body">
        <PageHead title="Compliance Validation" lead={`Check a digital twin against the rules of this document. ${engine === "ruml" && ruleFile ? "A RUML result of an uploaded rule file is temporary: it is not saved with the document." : "Results are saved with the document."}`} />
        <div className="cv-config-grid">
          <div className="cv-config-main">
            {shownRuns.map((job) => (
              <RunCard key={jobKey(job)} job={job} onOpen={() => onOpenResult({ engine: job.engine, id: job.runId })} stopError={job.engine === "shacl" ? stopError : null}
                       onStop={job.engine === "shacl" && runs ? () => { setStopError(null); runs.stop(job).catch((e) => setStopError(`The run could not be stopped. ${e instanceof Error ? e.message : String(e)}`)); } : undefined} />
            ))}

            <section className="twin-card" aria-label="Validation inputs">
              <ol className="cv-step-list">
                <li className={`cv-step is-${ruleState}`}>
                  <StepMark n={1} state={ruleState} />
                  <div className="cv-step-body">
                    <h2 className="cv-step-title">Rules</h2>
                    <div className="twin-source">
                      <Icon name="file" size={18} />
                      <span><strong>{ruleFile ? ruleFile.name : hasExtractedRules ? `${ruleCount !== null ? `${ruleCount} ` : ""}extracted rules of this document` : "No rules extracted yet"}</strong>
                        <small>{ruleFile ? "Uploaded Rule JSON" : !hasExtractedRules ? "Extract them in Rule Extraction, or upload a Rule JSON file" : reviews ? `Rule Review: ${reviews.accepted} accepted, ${reviews.rejected} rejected, ${reviews.pending} pending` : ruleSourceName}</small>
                      </span>
                      <div className="twin-source-actions">
                        <button className="btn small" type="button" onClick={() => ruleInput.current?.click()}>Upload Rule JSON</button>
                        {(ruleFile || ruleError) && hasExtractedRules && <button className="btn small" type="button" onClick={extractedRules}>Use extracted rules</button>}
                      </div>
                    </div>
                    <input ref={ruleInput} id="rule-source-file" type="file" accept=".json,application/json" hidden
                           aria-label="Upload Rule JSON source" onChange={event => chooseRules(event.target.files?.[0])} />
                    {readingRule && <p role="status" className="muted"><span className="spinner" aria-hidden="true" /> Checking the file…</p>}
                    {ruleError && <p className="alert error" role="alert">{ruleError}</p>}
                  </div>
                </li>

                <li className={`cv-step is-${twinState}`}>
                  <StepMark n={2} state={twinState} />
                  <div className="cv-step-body">
                    <h2 className="cv-step-title">Digital twin</h2>
                    {/* once a file is chosen the drop zone steps aside: replacing it is one click on the file row */}
                    {!file && <div className="twin-upload" role="button" tabIndex={0} aria-label="Choose digital twin JSON file"
                         onClick={pickTwin}
                         onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pickTwin(); } }}
                         onDragOver={event => event.preventDefault()}
                         onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files?.[0]); }}>
                      <Icon name="upload" size={22} />
                      <strong>Drop the twin file here or click to choose</strong>
                      <span>JSON, JSON-LD or Turtle{engine === "ruml" ? " (RUML reads TerminusDB documents as JSON)" : ""}</span>
                    </div>}
                    <input ref={input} id="digital-twin-file" type="file" accept=".json,.jsonld,.ttl,application/json,text/turtle" hidden
                           aria-label="Digital twin JSON file" onChange={event => choose(event.target.files?.[0])} />
                    {file && <div className="twin-file" role="status"
                                  onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files?.[0]); }}>
                      <Icon name="cube" size={18} />
                      <span><strong>{file.name}</strong><small>{Math.max(1, Math.round(file.size / 1024)).toLocaleString()} KB{restored ? ` · from the last RUML run of this document (${when(restored)})` : ""}</small></span>
                      <div className="twin-source-actions">
                        <button className="btn small" type="button" onClick={pickTwin}>Replace</button>
                        <button className="btn small" type="button" onClick={clear}>Remove file</button>
                      </div>
                    </div>}
                    {readingTwin && <p role="status" className="muted"><span className="spinner" aria-hidden="true" /> Checking the file…</p>}
                    {twinError && <p className="alert error" role="alert">{twinError}</p>}
                  </div>
                </li>

                <li className="cv-step is-done">
                  <StepMark n={3} state="done" />
                  <div className="cv-step-body">
                    <h2 className="cv-step-title">Engine</h2>
                    <fieldset className="cv-engines">
                      <legend className="sr-only">Validation engine</legend>
                      <label className={engine === "shacl" ? "on" : undefined}><input type="radio" name="validation-engine" value="shacl" checked={engine === "shacl"} onChange={() => pickEngine("shacl")} />
                        <span><strong>SHACL</strong><small>A language model writes a SHACL shape for each rule; the shapes are then checked against the twin. No mapping needed.</small></span></label>
                      <label className={engine === "ruml" ? "on" : undefined}><input type="radio" name="validation-engine" value="ruml" checked={engine === "ruml"} onChange={() => pickEngine("ruml")} />
                        <span><strong>RUML <span className="ruml-experimental">Experimental</span></strong><small>Evaluates the rules deterministically and explains each result. Needs a mapping from the rules to the twin.</small></span></label>
                    </fieldset>
                  </div>
                </li>
              </ol>
            </section>

            <section className="twin-card cv-run-card" aria-label={engine === "ruml" ? "RUML validation" : "Run the validation"}>
              {engine === "ruml" ? (
                <RumlValidationPanel key={panel} document={jobId ? { id: jobId, name: documentName } : null}
                  rules={ruleFile ? { file: ruleFile } : jobId && hasExtractedRules ? { jobId } : null}
                  twinFile={file} choice={session.ruml} savedProposals={ruleFile ? [] : workspace?.proposals} />
              ) : <>
                <h2 className="cv-step-title">Run SHACL validation</h2>
                {!ruleFile && hasExtractedRules && (
                  <p className="muted cv-help">All {ruleCount !== null ? `${ruleCount} ` : ""}extracted rules are checked as they were extracted. Decisions and edits from Rule Review are not applied by this engine{reviews && reviews.rejected > 0 ? `, so the ${reviews.rejected} rejected ${reviews.rejected === 1 ? "rule is" : "rules are"} checked too` : ""}.</p>
                )}
                <div className="cv-run-row">
                  <button className="btn primary" type="button" disabled={missing !== null || readingTwin || readingRule || running || starting} onClick={() => void runShacl()} aria-describedby={missing ? "shacl-missing" : undefined}>
                    {running ? "Validation is running…" : starting ? "Starting…" : "Run validation"}
                  </button>
                  {missing && <p className="cv-missing" id="shacl-missing"><Icon name="info" size={15} />{missing}</p>}
                </div>
                {runError && <p className="alert error" role="alert">The validation could not be started. {runError}</p>}
              </>}
            </section>
          </div>

          <aside className="cv-config-side">
            {jobId && <SavedResults documentId={jobId} saved={saved} rulesSince={rulesSince} />}
          </aside>
        </div>
        <div className="page-foot">
          <button className="btn" type="button" onClick={onBack}><Icon name="back" size={16} />Rule Review</button>
        </div>
      </div>
    </main>
  );
}
