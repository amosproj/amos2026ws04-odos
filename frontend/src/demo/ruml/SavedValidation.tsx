// What the backend saved with a document: its SHACL reports, and its RUML runs and mapping proposals (odos/validation/workspace.py),
// each of the latter marked by whether the rules, twin, mapping, schema, converter and engine it was made from are still the document's own,
// with what changed when they are not. A result that is not saved is marked as temporary wherever it appears.
import { useEffect, useState } from "react";
import { listSavedValidationReports, type SavedValidationReportSummary } from "../live";
import { ENGINE_NAME, documentHash, resultKey, type ResultRef } from "../route";
import { plural } from "../compliance/model";
import { outcomeText, rumlOutcome, whyTemporary } from "../validationJobs";
import { getValidationWorkspace, rumlProblem, type RumlRunResult, type SavedChange, type SavedRun, type SavedState, type ValidationWorkspace } from "./rumlApi";

export const when = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
};

const ENGINE_PARTS = ["engine", "converter", "generator"];
/** Compares what a saved entry was made from with what the document uses now, and says so: "Current" could also mean the newest one,
 *  or the one that is open. */
export function SavedBadge({ state }: { state: Pick<SavedState, "current" | "changes"> }) {
  if (state.current) return <span className="saved-badge saved-current" title="Its rules, twin, mapping and engine are still the ones this document uses">Inputs unchanged</span>;
  const label = state.changes.length > 0 && state.changes.every((c) => ENGINE_PARTS.includes(c.what)) ? "Engine changed" : "Inputs changed";
  return <span className="saved-badge saved-changed" title={changesText(state.changes)}>{label}</span>;
}
export const changesText = (changes: SavedChange[]) => [...new Set(changes.map((c) => c.text))].join("; ");

/** A result that only the server's memory holds. */
export const TemporaryBadge = () => <span className="saved-badge saved-temporary" title="Not saved with the document">Temporary</span>;
export const TemporaryNote = ({ why }: { why: string }) => (
  <p className="saved-note saved-note-temporary" role="note"><TemporaryBadge /> <strong>This result is not saved.</strong> {why} {TEMPORARY_UNTIL}</p>
);
export const TEMPORARY_UNTIL = "It is lost when the server restarts or after many newer runs.";

/** The note on an opened RUML result: when it was saved and what changed since, or that it is not saved at all. */
export function SavedResultNote({ result }: { result: RumlRunResult }) {
  const s = result.saved, why = whyTemporary(result.run);
  if (s) return (
    <p className={`saved-note${s.current ? "" : " saved-note-changed"}`} role="note"><SavedBadge state={s} /> Saved result of {when(s.savedAt)}: {s.current
      ? "its rules, twin, mapping and engine are still the ones this document uses."
      : <>{changesText(s.changes)}. It describes the inputs of that run, not the document as it is now.</>}</p>
  );
  return why ? <TemporaryNote why={why} /> : null;
}

interface Entry { ref: ResultRef; at: string; twin: string; about: string; outcome: string; state?: Pick<SavedState, "current" | "changes"> }

const shaclEntry = (r: SavedValidationReportSummary, rulesSince: string | null): Entry => ({
  ref: { engine: "shacl", id: r.validationId }, at: r.createdAt, twin: r.twinName || "digital twin",
  about: r.rulesUploaded || !r.jobId ? `Uploaded rules: ${r.ruleSourceName || "Rule JSON"}` : "",
  outcome: outcomeText(r.summary as Record<string, number> | null | undefined, "rule"),
  // a SHACL report records no input fingerprint: only that the rules were extracted again after it can be told
  ...(r.jobId && !r.rulesUploaded && rulesSince && Date.parse(r.createdAt) < Date.parse(rulesSince)
    ? { state: { current: false, changes: [{ what: "rules", text: "the rules were extracted again after it" }] } } : {}),
});
const rumlEntry = (r: SavedRun): Entry => ({
  ref: { engine: "ruml", id: r.id }, at: r.savedAt, twin: r.summary.twinName ?? "digital twin",
  about: r.summary.rules ? `${r.summary.rules.evaluated} of ${plural(r.summary.rules.total, "rule")} evaluated` : plural(r.summary.findings, "result"),
  outcome: rumlOutcome(r.summary.counts), state: r,
});

function EntryList({ documentId, entries, label }: { documentId: string; entries: Entry[]; label: string }) {
  return (
    <ul aria-label={label}>
      {entries.map((e) => (
        <li key={resultKey(e.ref)}>
          <div>
            <p className="saved-run-head"><span className="run-engine">{ENGINE_NAME[e.ref.engine]}</span><strong>{when(e.at)}</strong>{e.state && <SavedBadge state={e.state} />}</p>
            <p className="saved-run-outcome">{e.outcome}</p>
            <small className="saved-run-twin" title={e.twin}>{e.twin}</small>
            {e.about && <small>{e.about}</small>}
            {e.state && !e.state.current && <small>Changed: {changesText(e.state.changes)}.</small>}
          </div>
          <a className="btn small" href={documentHash(documentId, "validation", e.ref)} aria-label={`Open the ${ENGINE_NAME[e.ref.engine]} results of ${when(e.at)}`}>Open</a>
        </li>
      ))}
    </ul>
  );
}

/** The saved results of one document, both engines together and newest first. Reports that do not record their document (saved
 *  by an earlier version for an uploaded Rule JSON) are kept apart: nothing says that they belong to it. */
export function SavedResults({ documentId, saved, rulesSince = null }: { documentId: string; saved: SavedOfDocument; rulesSince?: string | null }) {
  const own = [...saved.shacl.map((r) => shaclEntry(r, rulesSince)), ...saved.ruml.map(rumlEntry)].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  return (
    <section className="saved-runs" aria-labelledby="saved-runs-heading">
      <h2 id="saved-runs-heading">Saved results{own.length > 0 && <span className="saved-runs-count">{own.length}</span>}</h2>
      {saved.problem && <p className="alert error" role="alert">{saved.problem}</p>}
      {!own.length && !saved.problem && <p className="muted">{saved.loading ? "Loading…" : "No validation of this document has finished yet. Results appear here and stay available."}</p>}
      {own.some((e) => e.state) && <p className="muted">“Inputs unchanged”: the rules, twin, mapping and engine are still the same as in that run.{saved.shacl.length > 0 && " SHACL results do not record this."}</p>}
      {own.length > 0 && <EntryList documentId={documentId} entries={own} label="Saved results of this document" />}
      {saved.unlinked.length > 0 && (
        <details className="saved-unlinked">
          <summary>{plural(saved.unlinked.length, "report")} without a recorded document</summary>
          <p className="muted">Made with an uploaded Rule JSON before ODOS recorded the document of a run. They may describe another document.</p>
          <EntryList documentId={documentId} entries={saved.unlinked.map((r) => shaclEntry(r, null))} label="Reports without a recorded document" />
        </details>
      )}
    </section>
  );
}

export interface SavedOfDocument {
  loading: boolean;
  shacl: SavedValidationReportSummary[];
  unlinked: SavedValidationReportSummary[];
  ruml: SavedRun[];
  /** the RUML inputs and proposals saved with the document; null while loading or when there are none */
  workspace: ValidationWorkspace | null;
  problem: string | null;
}
const NOTHING: SavedOfDocument = { loading: true, shacl: [], unlinked: [], ruml: [], workspace: null, problem: null };

/** Which results are missing from the list and why; a document without a validation workspace (404) simply has none. */
function problemOf(engine: string, answer: PromiseSettledResult<unknown>): string | null {
  if (answer.status === "fulfilled" || (answer.reason as { status?: number } | null)?.status === 404) return null;
  return `The saved ${engine} results could not be loaded. ${rumlProblem(answer.reason).message}`;
}

/** The saved results of a document, read again whenever `version` changes (a run finished). Reports of other documents are left out. */
export function useSavedResults(documentId: string | undefined, version: unknown): SavedOfDocument {
  const [saved, setSaved] = useState<{ of: string | undefined; data: SavedOfDocument }>({ of: documentId, data: NOTHING });
  useEffect(() => {
    if (!documentId) return;
    const left = new AbortController(), { signal } = left;
    void Promise.allSettled([listSavedValidationReports(signal), getValidationWorkspace(documentId, signal)]).then(([reports, workspace]) => {
      if (signal.aborted) return;
      const all = reports.status === "fulfilled" && Array.isArray(reports.value) ? reports.value : [];
      const ws = workspace.status === "fulfilled" ? workspace.value : null;
      setSaved({ of: documentId, data: { loading: false, shacl: all.filter((r) => r.jobId === documentId), unlinked: all.filter((r) => !r.jobId), ruml: ws?.runs ?? [], workspace: ws,
        problem: problemOf("SHACL", reports) ?? problemOf("RUML", workspace) } });
    });
    return () => left.abort();
  }, [documentId, version]);
  return !documentId ? { ...NOTHING, loading: false } : saved.of === documentId ? saved.data : NOTHING; // never the results of the document before
}
