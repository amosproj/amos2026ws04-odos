// One validation result on its own page, addressed by document, engine and run. It is loaded for the document that is open and
// refused when it was made for another one, so results never appear under a document they do not describe.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import { citations } from "./citation";
import type { DemoResult } from "./fixtures";
import type { TwinSession } from "./DigitalTwinValidation";
import { ENGINE_NAME, documentHash, resultKey, type ResultRef } from "./route";
import { RuleValidationResults, type ResultsPlace } from "./RuleValidationResults";
import { RumlFindingDetails, RumlRunSummary, rumlComparison, rumlDescribe } from "./ruml/RumlResultDetails";
import { savedFile, type RumlRunResult } from "./ruml/rumlApi";
import { TemporaryNote, useSavedResults, when } from "./ruml/SavedValidation";
import { loadRunTwin } from "./ruml/twinSource";
import { OtherDocumentError, jobKey, loadResult, useValidationJobs, type LoadedResult } from "./validationJobs";

// the reader's place and notes on a result, for this browser tab: they survive leaving the page and a reload
const NOTES = "odos.resultNotes.v1:";
function readPlace(key: string): ResultsPlace | null {
  try { const kept = JSON.parse(window.sessionStorage.getItem(NOTES + key) ?? "null"); return kept && typeof kept === "object" && kept.decisions && kept.comments ? kept as ResultsPlace : null; } catch { return null; }
}
function writePlace(key: string, place: ResultsPlace) { try { window.sessionStorage.setItem(NOTES + key, JSON.stringify(place)); } catch { /* kept until the page is left */ } }

type State = { kind: "loading" } | { kind: "failed"; message: string; otherDocument?: string } | { kind: "ready"; loaded: LoadedResult };

export function ValidationResultsPage({ result, documentId, resultRef, header, session, onInputs, onOpenResult, onOpenProvision, onOpenRule }: {
  result: DemoResult;
  documentId: string;
  resultRef: ResultRef;
  header: ReactNode;
  /** the files chosen on the validation step: the twin of a run is recognised among them by its hash */
  session: TwinSession;
  onInputs: () => void;
  onOpenResult: (ref: ResultRef) => void;
  onOpenProvision: (elementId: string) => void;
  onOpenRule: (ruleId: string) => void;
}) {
  const runs = useValidationJobs();
  const key = resultKey(resultRef);
  const [state, setState] = useState<State>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const job = runs?.jobs.find((j) => jobKey(j) === key);
  const startedElsewhere = job && job.document.id !== documentId ? job.document.id : null;

  useEffect(() => {
    const left = new AbortController(), { signal } = left;
    setState({ kind: "loading" });
    (startedElsewhere ? Promise.reject(new OtherDocumentError(startedElsewhere)) : loadResult(resultRef, documentId, signal)).then(
      (loaded) => { if (!signal.aborted) setState({ kind: "ready", loaded }); },
      (e: unknown) => { if (!signal.aborted) setState({ kind: "failed", message: e instanceof Error ? e.message : String(e), ...(e instanceof OtherDocumentError ? { otherDocument: e.documentId } : {}) }); },
    );
    return () => left.abort();
    // the key stands for the reference
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, documentId, startedElsewhere, attempt]);

  const elements = result.model.elements;
  const placeOf = useMemo(() => citations(elements), [elements]);
  const ready = state.kind === "ready";
  const acknowledge = runs?.acknowledge;
  useEffect(() => { if (ready) acknowledge?.(key); }, [ready, key, acknowledge]);

  const saved = useSavedResults(documentId, key);
  const choices = useMemo(() => [
    ...saved.shacl.map((r) => ({ ref: { engine: "shacl" as const, id: r.validationId }, at: r.createdAt, twin: r.twinName })),
    ...saved.ruml.map((r) => ({ ref: { engine: "ruml" as const, id: r.id }, at: r.savedAt, twin: r.summary.twinName ?? "digital twin" })),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)), [saved]);

  if (state.kind !== "ready") {
    return (
      <main className="workspace">
        {header}
        <div className="cv-page">
          {state.kind === "loading" ? <p className="page-loading" role="status"><span className="spinner" aria-hidden="true" />Loading the {ENGINE_NAME[resultRef.engine]} results…</p> : (
            <section className="cv-empty-run" role="alert">
              <Icon name="alert" size={20} />
              <div>
                <strong>{state.otherDocument ? "This result belongs to another document" : "The result could not be opened"}</strong>
                <p className="muted">{state.otherDocument ? `It was not made for ${result.filename ?? result.title}, so it is not shown here.` : state.message}</p>
                <div className="twin-actions">
                  {state.otherDocument ? <a className="btn" href={documentHash(state.otherDocument, "validation", resultRef)}>Open it with its own document</a>
                    : <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}><Icon name="refresh" size={15} />Try again</button>}
                  <button type="button" className="btn" onClick={onInputs}><Icon name="back" size={16} />Validation inputs</button>
                </div>
              </div>
            </section>
          )}
        </div>
      </main>
    );
  }

  const { loaded } = state;
  const { ruml, report } = loaded;
  const known = loaded.linked || job !== undefined;
  const ruleIds = extractedRuleIds(result);
  return (
    <RuleValidationResults
      key={key}
      report={report}
      header={header}
      banner={<>
        {!known && <p className="alert warn" role="note"><strong>The document of this report is not recorded.</strong> It was made with {report.ruleSourceName}{ruml ? ", an uploaded rule file" : ", before ODOS stored which document a run belongs to"}. It may not describe {result.filename ?? result.title}.</p>}
        {ruml ? <RumlRunSummary result={ruml} /> : !loaded.savedReportId && <TemporaryNote why="The report could not be saved on the server." />}
      </>}
      renderDetails={ruml ? (finding) => <RumlFindingDetails result={ruml} finding={finding} loadTwin={() => runTwin(ruml, session.file, documentId)} /> : undefined}
      describe={ruml ? rumlDescribe(ruml) : undefined}
      comparison={ruml ? rumlComparison(ruml) : undefined}
      uncounted={ruml ? { count: ruml.records.filter((r) => r.validationStatus === null).length, what: "recommendation and permission results" } : null}
      ruleOrigin={loaded.rulesUploaded ? "uploaded file" : `from ${result.filename ?? result.title}`}
      placeOf={placeOf}
      onOpenProvision={known ? onOpenProvision : undefined} // a report of an unknown document may cite another text
      // only the document's own extracted rules: the ids of an uploaded Rule JSON may name other rules
      canOpenRule={(ruleId) => known && !loaded.rulesUploaded && ruleIds.has(ruleId)}
      onOpenRule={onOpenRule}
      explorerReportId={loaded.savedReportId}
      switcher={choices.length > 1 && choices.some((c) => resultKey(c.ref) === key) ? (
        <label className="cv-select">
          <span>Result</span>
          <select aria-label="Open another saved result of this document" value={key} onChange={(e) => { const next = choices.find((c) => resultKey(c.ref) === e.target.value); if (next) onOpenResult(next.ref); }}>
            {choices.map((c) => <option key={resultKey(c.ref)} value={resultKey(c.ref)}>{ENGINE_NAME[c.ref.engine]} · {when(c.at)} · {c.twin}</option>)}
          </select>
        </label>
      ) : null}
      initialPlace={readPlace(key)}
      onPlaceChange={(place) => writePlace(key, place)}
      onBack={onInputs}
    />
  );
}

/** The ids of a document's extracted rules (Rule JSON `rules[].id`), for links from validation results back to them. */
const ruleIdCache = new WeakMap<object, Set<string>>();
function extractedRuleIds(result: DemoResult): Set<string> {
  const json = result.live?.ruleJson;
  if (!json || typeof json !== "object") return new Set();
  let ids = ruleIdCache.get(json);
  if (!ids) {
    const rules = (json as { rules?: unknown }).rules;
    ids = new Set(Array.isArray(rules) ? rules.flatMap((r) => (r && typeof r === "object" && typeof (r as { id?: unknown }).id === "string" ? [(r as { id: string }).id] : [])) : []);
    ruleIdCache.set(json, ids);
  }
  return ids;
}

/** The run's own twin file for the evidence view: the file chosen in this session or the document's stored copy, used only
 *  when its SHA-256 is the one the run recorded (twinSource.ts). */
function runTwin(ruml: RumlRunResult, local: File | null, documentId: string) {
  const jobId = ruml.run.inputs?.ruleSource?.jobId ?? documentId;
  return loadRunTwin(ruml, {
    localFile: local,
    fetchStored: (sha256) => savedFile(jobId, { sha256, name: ruml.run.inputs?.twin?.name ?? "twin.json", bytes: 0, savedAt: "", origin: "run" }),
  });
}
