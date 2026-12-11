// The RUML part of the validation step (experimental, Issue #145): engine state, the explicit external mapping (and an
// optional twin schema to check it against), the backend's check of all inputs with the withheld mapping entries, and a
// run with its progress. The rule source and the twin are chosen above it, on the shared validation step.
import { useEffect, useRef, useState } from "react";
import { MappingProposals } from "./MappingProposals";
import { Icon } from "../../components/Icon";
import { readJsonFile } from "../jsonFiles";
import {
  checkRumlInputs, getRumlResult, getRumlRun, rumlProblem, rumlStatus, startRumlValidation, watchRumlRun,
  type MappingIssue, type RuleSetChoice, type RumlApiStatus, type RumlInputs, type RumlRun, type RumlRunResult, type RunInputs,
} from "./rumlApi";
import "./ruml.css";

export interface RumlChoice {
  mappingFile: File | null;
  schemaFile: File | null;
  /** which rules of the document are validated; approved unless the experimental draft option is chosen */
  ruleSet: RuleSetChoice;
  /** the run started from these choices, while it is unfinished (resumed when the step is opened again) */
  runId: string | null;
}

export const newRumlChoice = (): RumlChoice => ({ mappingFile: null, schemaFile: null, ruleSet: "approved", runId: null });

type Problem = { message: string; code?: string; issues?: MappingIssue[] };

const short = (sha?: string | null) => (sha ? `${sha.slice(0, 12)}…` : "—");

const SHOWN_ISSUES = 8;

function Issues({ issues }: { issues?: MappingIssue[] }) {
  if (!issues?.length) return null;
  const item = (i: MappingIssue, n: number) => <li key={n} className={`ruml-issue-${i.severity}`}><code>{i.where}</code> {i.message}</li>;
  return <>
    <ul className="ruml-issues">{issues.slice(0, SHOWN_ISSUES).map(item)}</ul>
    {issues.length > SHOWN_ISSUES && <details className="ruml-more"><summary>{issues.length - SHOWN_ISSUES} more</summary>
      <ul className="ruml-issues">{issues.slice(SHOWN_ISSUES).map(item)}</ul></details>}
  </>;
}

export function RumlEngineState({ status, problem }: { status: RumlApiStatus | null; problem: Problem | null }) {
  if (problem) return <p className="ruml-engine ruml-engine-off" role="status"><strong>RUML API not available.</strong> {problem.message}</p>;
  if (!status) return <p className="ruml-engine" role="status">Checking the RUML engine…</p>;
  const { engine } = status;
  if (engine.state === "disabled") {
    return <p className="ruml-engine ruml-engine-off" role="status"><strong>RUML engine not enabled.</strong> This ODOS installation runs without the optional RUML engine (see compose.ruml.yml). You can still check rules, twin and mapping; no validation can run.</p>;
  }
  if (engine.state === "unavailable") {
    return <p className="ruml-engine ruml-engine-off" role="alert"><strong>RUML engine unavailable.</strong> {engine.reason}</p>;
  }
  const p = engine.provenance;
  return (
    <p className="ruml-engine ruml-engine-on" role="status">
      <strong>RUML engine available</strong>
      {p && <span> · build {p.status}{p.engineCrate ? ` · ${p.engineCrate} ${p.engineVersion}` : ""} · binary {short(p.binarySha256)}</span>}
      <span> · converter {status.converterVersion}</span>
    </p>
  );
}

/** What the rules of a run are, in words: never "extracted" alone, because that says nothing about their review. */
export function RuleSetLabel({ source }: { source: RunInputs["ruleSource"] }) {
  const r = source.review;
  if (source.ruleSet === "approved") return <>approved rules (accepted in Rule Review)</>;
  if (source.ruleSet === "draft") {
    const d = source.decisions;
    return <><strong className="ruml-draft-tag">DRAFT rules, not approved</strong> (experimental; the extracted rules as they are, Rule Review
      decisions not applied{d ? <>: in Rule Review {d.accepted} accepted, {d.rejected} rejected, {d.pending} undecided</> : <>; Rule Review decisions could not be read</>})</>;
  }
  return <>uploaded file (review state of its rules: {r.approved} approved, {r.reviewed} reviewed, {r.draft} draft, {r.unrecorded} not recorded)</>;
}

export function MappingSummaryView({ inputs }: { inputs: RunInputs }) {
  const m = inputs.mapping;
  const open = Object.entries(m.assumptions).filter(([, a]) => a.status !== "accepted");
  const withheld = Object.entries(m.unconfirmed);
  const types = Object.entries(m.unconfirmedTypes);
  return (
    <div className="ruml-check" aria-label="RUML input check">
      <p><Icon name="check" size={14} /> {inputs.ruleSource.rules} rules from <strong>{inputs.ruleSource.name}</strong>
        {" ("}<RuleSetLabel source={inputs.ruleSource} />{")"} · {inputs.twin.objects} twin objects ·
        mapping <strong>{m.id ?? m.name}</strong> with {m.confirmedFacts} confirmed facts
        {inputs.schema ? <> · checked against <strong>{inputs.schema.name}</strong></> : null}</p>
      {(open.length > 0 || withheld.length > 0 || types.length > 0) && (
        <div className="ruml-unconfirmed">
          <strong>Unconfirmed mapping: these values are withheld and stay unknown. They never decide a result.</strong>
          {open.length > 0 && <ul>{open.map(([k, a]) => <li key={k}><span className="ruml-tag">{k} {a.status}</span> {a.text}</li>)}</ul>}
          {types.length > 0 && <ul>{types.map(([k, v]) => <li key={k}><span className="ruml-tag">class</span> {k} → {v}</li>)}</ul>}
          {withheld.length > 0 && <details><summary>{withheld.length} withheld facts, evidence records and actions (unconfirmed or unmapped)</summary>
            <ul>{withheld.map(([k, why]) => <li key={k}><code>{k}</code>: {why}</li>)}</ul></details>}
        </div>
      )}
      <Issues issues={m.issues} />
    </div>
  );
}

export function RumlValidationPanel({ rules, twinFile, choice, onResult }: {
  /** the rule source: a document's rules (the panel adds which: approved or draft), an uploaded Rule JSON file, or none */
  rules: { jobId: string } | { file: File } | null;
  twinFile: File | null;
  choice: RumlChoice;
  onResult: (result: RumlRunResult) => void;
}) {
  const mappingInput = useRef<HTMLInputElement>(null);
  const schemaInput = useRef<HTMLInputElement>(null);
  const [status, setStatus] = useState<RumlApiStatus | null>(null);
  const [statusProblem, setStatusProblem] = useState<Problem | null>(null);
  const [ruleSet, setRuleSet] = useState<RuleSetChoice>(choice.ruleSet);
  const [mappingFile, setMappingFile] = useState<File | null>(choice.mappingFile);
  const [schemaFile, setSchemaFile] = useState<File | null>(choice.schemaFile);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [checked, setChecked] = useState<RunInputs | null>(null);
  const [checkProblem, setCheckProblem] = useState<Problem | null>(null);
  const [checking, setChecking] = useState(false);
  const [run, setRun] = useState<RumlRun | null>(null);
  const [runProblem, setRunProblem] = useState<Problem | null>(null);
  const watching = useRef<AbortController | null>(null);

  useEffect(() => {
    let live = true;
    rumlStatus().then((s) => { if (live) setStatus(s); }, (e) => { if (live) setStatusProblem(rumlProblem(e)); });
    return () => { live = false; watching.current?.abort(); };
  }, []);

  useEffect(() => { Object.assign(choice, { mappingFile, schemaFile, ruleSet }); }, [choice, mappingFile, schemaFile, ruleSet]);

  // a document's rules are validated as approved unless the draft option was chosen; there is no silent fallback
  const source: RumlInputs["rules"] | null = rules && ("jobId" in rules ? { jobId: rules.jobId, ruleSet } : rules);
  const ruleKey = source ? ("jobId" in source ? `job:${source.jobId}:${source.ruleSet}` : `file:${source.file.name}:${source.file.size}:${source.file.lastModified}`) : null;
  // the backend checks every input whenever one changes: before a run, and even without an engine
  useEffect(() => {
    setChecked(null); setCheckProblem(null);
    if (!source || !twinFile || !mappingFile) return;
    let live = true;
    setChecking(true);
    checkRumlInputs({ rules: source, twin: twinFile, mapping: mappingFile, schema: schemaFile })
      .then((c) => { if (live) setChecked(c); }, (e) => { if (live) setCheckProblem(rumlProblem(e)); })
      .finally(() => { if (live) setChecking(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ruleKey, twinFile, mappingFile, schemaFile]);

  const follow = async (id: string) => {
    watching.current?.abort();
    const controller = new AbortController();
    watching.current = controller;
    choice.runId = id;
    try {
      const done = await watchRumlRun(id, setRun, { signal: controller.signal });
      choice.runId = null;
      if (done.status === "failed") { setRunProblem({ message: `The RUML validation failed: ${done.error?.message ?? "unknown error"}`, code: done.error?.code }); return; }
      onResult(await getRumlResult(id));
    } catch (e) {
      if (!controller.signal.aborted) { choice.runId = null; setRunProblem(rumlProblem(e)); }
    }
  };

  // a run started earlier from the same choices: follow it again
  useEffect(() => {
    if (choice.runId) getRumlRun(choice.runId).then(() => follow(choice.runId!), () => { choice.runId = null; });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    if (!source || !twinFile || !mappingFile) return;
    setRunProblem(null);
    try {
      const started = await startRumlValidation({ rules: source, twin: twinFile, mapping: mappingFile, schema: schemaFile });
      setRun(started);
      await follow(started.id);
    } catch (e) {
      setRunProblem(rumlProblem(e));
    }
  };

  const pick = async (next: File | undefined, set: (f: File | null) => void, input: HTMLInputElement | null) => {
    if (!next) return;
    setFileProblem(null);
    try { await readJsonFile(next); set(next); choice.runId = null; setRun(null); setRunProblem(null); }
    catch (e) { setFileProblem(e instanceof Error ? e.message : String(e)); if (input) input.value = ""; }
  };

  const running = run !== null && (run.status === "queued" || run.status === "running");
  const ready = status?.engine.state === "available" && !!checked && !running;
  const missing = !rules ? "a Rule JSON 3.0 source" : !twinFile ? "a digital twin" : !mappingFile ? "an external mapping" : null;

  return (
    <section className="ruml-panel" aria-labelledby="ruml-heading">
      <h2 id="ruml-heading">RUML validation <span className="ruml-experimental">Experimental</span></h2>
      <RumlEngineState status={status} problem={statusProblem} />
      {!rules && <p className="alert error" role="alert">This document has no extracted rules. Upload a Rule JSON 3.0 file as the rule source.</p>}
      {rules && "jobId" in rules && (
        <fieldset className="ruml-ruleset">
          <legend>Rules to validate</legend>
          <label><input type="radio" name="ruml-rule-set" value="approved" checked={ruleSet === "approved"} onChange={() => { setRuleSet("approved"); choice.runId = null; setRun(null); }} />
            {" "}Approved rules <small>accepted in Rule Review, accepted edits included; pending and rejected rules are not validated</small></label>
          <label><input type="radio" name="ruml-rule-set" value="draft" checked={ruleSet === "draft"} onChange={() => { setRuleSet("draft"); choice.runId = null; setRun(null); }} />
            {" "}Draft rules <span className="ruml-experimental">Experimental</span> <small>the extraction as it is, not reviewed</small></label>
          {ruleSet === "draft" && <p className="alert warn" role="status"><strong>Draft rules.</strong> These rules have not been reviewed or approved. The results do not describe approved rules and are not a compliance assessment.</p>}
        </fieldset>
      )}

      <div className="ruml-files">
        <div className="ruml-file">
          <span><strong>External mapping</strong><small>odos-twin-mapping (required): choose a file, or generate and review proposals (below)</small></span>
          {mappingFile ? <><code>{mappingFile.name}</code><button className="btn small" type="button" onClick={() => { setMappingFile(null); if (mappingInput.current) mappingInput.current.value = ""; }}>Remove</button></>
            : <button className="btn small" type="button" onClick={() => mappingInput.current?.click()}>Choose mapping</button>}
          <input ref={mappingInput} type="file" accept=".json,application/json" hidden aria-label="RUML mapping JSON file"
                 onChange={(e) => pick(e.target.files?.[0], setMappingFile, mappingInput.current)} />
        </div>
        <div className="ruml-file">
          <span><strong>Twin schema</strong><small>TerminusDB schema (optional; the mapping is checked against it)</small></span>
          {schemaFile ? <><code>{schemaFile.name}</code><button className="btn small" type="button" onClick={() => { setSchemaFile(null); if (schemaInput.current) schemaInput.current.value = ""; }}>Remove</button></>
            : <button className="btn small" type="button" onClick={() => schemaInput.current?.click()}>Choose schema</button>}
          <input ref={schemaInput} type="file" accept=".json,application/json" hidden aria-label="RUML twin schema JSON file"
                 onChange={(e) => pick(e.target.files?.[0], setSchemaFile, schemaInput.current)} />
        </div>
      </div>
      {fileProblem && <p className="alert error" role="alert">{fileProblem}</p>}
      {!mappingFile && (
        <MappingProposals rules={source} twinFile={twinFile} schemaFile={schemaFile}
                          onUse={(mapping, inferred) => {
                            setMappingFile(mapping); if (inferred && !schemaFile) setSchemaFile(inferred);
                            choice.runId = null; setRun(null); setRunProblem(null);
                          }} />
      )}

      {checking && <p role="status">Checking rules, twin and mapping…</p>}
      {checkProblem && <div className="alert error" role="alert"><p>{checkProblem.message}</p><Issues issues={checkProblem.issues} /></div>}
      {checked && <MappingSummaryView inputs={checked} />}

      {run && running && (
        <div className="ruml-progress" role="status" aria-live="polite">
          <span>{run.status === "queued" ? "Waiting for the RUML engine…" : `Validating rule ${Math.min(run.progress.done + 1, run.progress.total)} of ${run.progress.total}${run.progress.currentRule ? ` (${run.progress.currentRule})` : ""}…`}</span>
          <div className="ruml-progress-track"><div className="ruml-progress-fill" style={{ width: `${run.progress.total ? (run.progress.done / run.progress.total) * 100 : 0}%` }} /></div>
        </div>
      )}
      {runProblem && <div className="alert error" role="alert"><p>{runProblem.message}</p><Issues issues={runProblem.issues} /></div>}

      <div className="twin-actions">
        <button className="btn primary" type="button" disabled={!ready} onClick={start}
                title={missing ? `Choose ${missing} first` : status?.engine.state !== "available" ? "The RUML engine is not available" : undefined}>
          {running ? "Validating…" : "Run RUML validation"}
        </button>
      </div>
      {missing && <p className="muted">Choose {missing} to check the inputs.</p>}
    </section>
  );
}
