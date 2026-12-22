// What the backend saved with a document (odos/validation/workspace.py): its RUML runs and mapping proposals, each marked by
// whether the rules, twin, mapping, schema, converter and engine it was made from are still the document's own, with what changed
// when they are not. A result that is not saved is marked as temporary.
import { useState } from "react";
import type { SavedValidationReportSummary } from "../live";
import { rumlProblem, type RumlRun, type RumlRunResult, type SavedChange, type SavedRun, type SavedState } from "./rumlApi";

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

/** Why a finished RUML run is not among the document's saved results, or null when it is: only runs of the document's own rules are saved with it. */
function whyTemporary(run: RumlRun): string | null {
  if (run.inputs?.ruleSource?.kind === "upload") return "It was made with an uploaded rule file, so it is not saved with the document.";
  return run.saved === false ? `It could not be saved with the document${run.saveError ? ` (${run.saveError})` : ""}.` : null;
}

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

const COUNT_ORDER = ["COMPLIANT", "NON_COMPLIANT", "NEEDS_REVIEW", "REVIEW", "UNKNOWN", "UNKNOWN_APPLICABILITY", "NOT_APPLICABLE"];
const countText = (counts: Record<string, number> | null) => Object.entries(counts ?? {})
  .sort(([a], [b]) => (COUNT_ORDER.indexOf(a) + 99) % 99 - (COUNT_ORDER.indexOf(b) + 99) % 99)
  .map(([k, v]) => `${v} ${k.toLowerCase().replace(/_/g, " ")}`).join(" · ");

type UnifiedRunEntry =
  | { kind: "shacl"; id: string; timestamp: string; item: SavedValidationReportSummary }
  | { kind: "ruml"; id: string; timestamp: string; item: SavedRun };

const shaclCountText = (s: SavedValidationReportSummary["summary"]) => {
  if (!s) return "saved report";
  const parts: string[] = [];
  if (s.pass) parts.push(`${s.pass} compliant`);
  if (s.fail) parts.push(`${s.fail} non-compliant`);
  if (s.needs_data) parts.push(`${s.needs_data} needs review`);
  if (s.not_applicable) parts.push(`${s.not_applicable} not applicable`);
  return parts.join(" · ") || `${s.totalRules} rules`;
};

/** Unified validation history combining saved SHACL and RUML runs, newest first. */
export function UnifiedSavedRuns({
  shaclRuns,
  rumlRuns,
  openShacl,
  openRuml,
}: {
  shaclRuns: SavedValidationReportSummary[];
  rumlRuns: SavedRun[];
  openShacl?: (validationId: string) => Promise<void>;
  openRuml?: (runId: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const combined: UnifiedRunEntry[] = [
    ...shaclRuns.map((item) => ({ kind: "shacl" as const, id: `shacl:${item.validationId}`, timestamp: item.createdAt, item })),
    ...rumlRuns.map((item) => ({ kind: "ruml" as const, id: `ruml:${item.id}`, timestamp: item.savedAt, item })),
  ].sort((a, b) => (b.timestamp || "").localeCompare(a.timestamp || ""));

  if (!combined.length) return null;

  const handleOpen = async (entry: UnifiedRunEntry) => {
    setBusy(entry.id);
    setProblem(null);
    try {
      if (entry.kind === "shacl" && openShacl) await openShacl(entry.item.validationId);
      else if (entry.kind === "ruml" && openRuml) await openRuml(entry.item.id);
    } catch (e) {
      setProblem(entry.kind === "ruml" ? rumlProblem(e).message : (e instanceof Error ? e.message : String(e)));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="saved-runs" aria-labelledby="saved-runs-heading">
      <h3 id="saved-runs-heading">Saved validation results ({combined.length})</h3>
      <ul>
        {combined.map((entry) =>
          entry.kind === "shacl" ? (
            <li key={entry.id}>
              <div>
                <span className="saved-badge">SHACL</span>{" "}
                <strong>{when(entry.item.createdAt)}</strong>
                <small>
                  {entry.item.twinName || "twin"} · {entry.item.ruleSourceName || "rules"}
                  {entry.item.summary ? ` · ${entry.item.summary.totalRules} rules` : ""}
                </small>
                <small>{shaclCountText(entry.item.summary)}</small>
              </div>
              <button className="btn small" type="button" disabled={busy !== null || !openShacl} onClick={() => void handleOpen(entry)}>
                {busy === entry.id ? "Opening…" : "Open results"}
              </button>
            </li>
          ) : (
            <li key={entry.id}>
              <div>
                <span className="saved-badge">RUML</span>{" "}
                <SavedBadge state={entry.item} />{" "}
                <strong>{when(entry.item.savedAt)}</strong>
                <small>
                  {entry.item.summary.twinName ?? "twin"} · mapping {entry.item.summary.mappingId ?? entry.item.summary.mappingName ?? "—"}
                  {entry.item.summary.rules ? ` · ${entry.item.summary.rules.evaluated} of ${entry.item.summary.rules.total} rules evaluated` : ""} · {entry.item.summary.findings} findings
                </small>
                <small>{countText(entry.item.summary.counts) || "no findings"}</small>
                {!entry.item.current && <small className="muted">Changed: {changesText(entry.item.changes)}.</small>}
              </div>
              <button className="btn small" type="button" disabled={busy !== null || !openRuml} onClick={() => void handleOpen(entry)}>
                {busy === entry.id ? "Opening…" : "Open results"}
              </button>
            </li>
          )
        )}
      </ul>
      {problem && <p className="alert error" role="alert">{problem}</p>}
    </section>
  );
}
