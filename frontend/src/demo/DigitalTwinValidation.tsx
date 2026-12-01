import { useEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import type { ResultsPlace, ValidationReport } from "./RuleValidationResults";
import "./digital-twin-validation.css";
import { readJsonFile } from "./jsonFiles";

/** What the reviewer chose and saw on the validation step of one document, kept by the app (in memory only) while other
 *  workflow steps are open. */
export interface TwinSession {
  file: File | null;
  ruleFile: File | null;
  /** The example results made from these files; `open`: they were on screen when the step was left. */
  results: { report: ValidationReport; place: ResultsPlace | null; open: boolean } | null;
}

export const newTwinSession = (): TwinSession => ({ file: null, ruleFile: null, results: null });

/** UI preview with local JSON syntax checks. No model or compliance validation calls. */
export function DigitalTwinValidation({ documentName, ruleSourceName, header, session, onBack, onShowExampleResults }: 
  { documentName: string; ruleSourceName?: string; header?: ReactNode; session?: MutableRefObject<TwinSession>; onBack: () => void; onShowExampleResults?: (
    twinName: string,
    ruleName: string
  ) => void; }) {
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
  const [demonstrated, setDemonstrated] = useState(false);

  useEffect(() => {
    const kept = session?.current;
    if (!kept || (kept.file === file && kept.ruleFile === ruleFile)) return;
    Object.assign(kept, { file, ruleFile, results: null }); // results belong to the files they were made from
  }, [session, file, ruleFile]);

  const choose = async (next: File | undefined) => {
    if (!next) return;
    const read = ++twinRead.current;
    setDemonstrated(false); setError(null); setFile(null); setReadingTwin(true);
    try {
      await readJsonFile(next);
      if (read === twinRead.current) setFile(next);
    } catch (e) {
      if (read === twinRead.current) { setError(e instanceof Error ? e.message : String(e)); if (input.current) input.current.value = ""; }
    } finally { if (read === twinRead.current) setReadingTwin(false); }
  };
  const chooseRules = async (next: File | undefined) => {
    if (!next) return;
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
    twinRead.current++; setReadingTwin(false);
    setFile(null); setError(null); setDemonstrated(false);
    if (input.current) input.current.value = "";
  };

  return (
    <main className="workspace twin-validation">
      {header}
      <div className="twin-body">
        <div className="twin-heading">
          <h1>Compliance Validation</h1>
          <span className="demo-status">Preview</span>
        </div>
        <p className="muted">Choose your digital twin data and Rule JSON source.</p>
        <section className="twin-card" aria-labelledby="twin-upload-heading">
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
          <p className="muted" id="rule-source-help">Use the extracted rules, or upload Rule JSON from another legal document.</p>
          <input ref={ruleInput} id="rule-source-file" type="file" accept=".json,application/json" hidden
                 aria-label="Upload Rule JSON source" onChange={event => chooseRules(event.target.files?.[0])} />
          {ruleError && <p className="alert error" role="alert">{ruleError}</p>}
          <h2 id="twin-upload-heading">Digital twin data</h2>
          <div className="twin-upload" role="button" tabIndex={0} aria-label="Choose digital twin JSON file"
               onClick={() => input.current?.click()}
               onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.current?.click(); } }}
               onDragOver={event => event.preventDefault()}
               onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files?.[0]); }}>
            <Icon name="upload" size={28} />
            <strong>Drop a JSON file here or click to choose</strong>
            <span>JSON</span>
          </div>
          <input ref={input} id="digital-twin-file" type="file" accept=".json,application/json" hidden
                 aria-label="Digital twin JSON file" onChange={event => choose(event.target.files?.[0])} />
          {file && <div className="twin-file" role="status">
            <Icon name="file" size={18} />
            <span><strong>{file.name}</strong><small>{Math.max(1, Math.round(file.size / 1024)).toLocaleString()} KB · selected locally</small></span>
            <button className="btn small" type="button" onClick={clear}>Remove file</button>
          </div>}
          {(readingTwin || readingRule) && <p role="status">Checking JSON syntax…</p>}
          {error && <p className="alert error" role="alert">{error}</p>}
          <div className="twin-actions">
            {/* <button className="btn primary" type="button" disabled={!file || !!ruleError || readingTwin || readingRule} onClick={() => setDemonstrated(true)}>Validate</button> */}

        <button className="btn primary" type="button" disabled={!file || !!ruleError || readingTwin || readingRule} onClick={() => { if (!file) return; if (onShowExampleResults) {
          onShowExampleResults(
            file.name,
            ruleFile?.name ?? ruleSourceName ?? documentName
          );
        } else {
          setDemonstrated(true);
        }
      }}
    >
      Preview Validation Results
    </button>
            <button className="btn" type="button" onClick={onBack}><Icon name="back" size={16} />Back to Rule Review</button>
          </div>
          <p className="twin-note"><Icon name="info" size={16} /><span>Validation is not connected yet.</span></p>
          {demonstrated && <div className="twin-demo-result" role="status">
            <strong>Validation preview</strong>
            <p>This is where the results for {file?.name} using {ruleFile ? ruleFile.name : "the extracted rules"} will appear once validation is implemented. No rules or file contents have been checked.</p>
          </div>}
        </section>
      </div>
    </main>
  );
}
