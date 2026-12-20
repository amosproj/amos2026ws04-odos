// What the backend saved with a document (odos/validation/workspace.py): its RUML runs and mapping proposals, each marked
// current (made from the rules, twin, mapping, schema, converter and engine the document uses now) or historical, with
// the reason. A historical result is never shown as current.
import { useState } from "react";
import type { SavedValidationReportSummary } from "../live";
import { rumlProblem, type RumlRunResult, type SavedChange, type SavedRun, type SavedState } from "./rumlApi";

const when = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
};

/** current: teal; historical: neutral, with what changed since. */
export function SavedBadge({ state }: { state: Pick<SavedState, "current" | "changes"> }) {
  return state.current
    ? <span className="saved-badge saved-current" title="Made from the inputs this document uses now">Current</span>
    : <span className="saved-badge saved-historical" title={reasons(state.changes)}>Historical</span>;
}

const reasons = (changes: SavedChange[]) => [...new Set(changes.map((c) => c.text))].join("; ");

/** The note on a result opened from the saved results, or on a fresh run that was (or could not be) saved. */
export function SavedResultNote({ result }: { result: RumlRunResult }) {
  const s = result.saved;
  if (s) {
    return s.current
      ? <p className="saved-note" role="note"><SavedBadge state={s} /> Saved result of {when(s.savedAt)}, made from the rules, twin, mapping and engine this document uses now.</p>
      : <p className="saved-note saved-note-historical" role="note"><SavedBadge state={s} /> <strong>Historical result</strong> of {when(s.savedAt)}: {reasons(s.changes)}.
          {" "}It describes the inputs of that run, not the document as it is now.</p>;
  }
  if (result.run.saved === false) return <p className="alert warn" role="note">This result could not be saved with the document: {result.run.saveError}. It is lost when the page is reloaded.</p>;
  if (result.run.saved) return <p className="saved-note" role="note">Saved with the document: it can be reopened later on the validation step.</p>;
  return null;
}

const COUNT_ORDER = ["COMPLIANT", "NON_COMPLIANT", "NEEDS_REVIEW", "REVIEW", "UNKNOWN", "UNKNOWN_APPLICABILITY", "NOT_APPLICABLE"];
const countText = (counts: Record<string, number> | null) => Object.entries(counts ?? {})
  .sort(([a], [b]) => (COUNT_ORDER.indexOf(a) + 99) % 99 - (COUNT_ORDER.indexOf(b) + 99) % 99)
  .map(([k, v]) => `${v} ${k.toLowerCase().replace(/_/g, " ")}`).join(" · ");

/** The saved runs of a document, newest first; opening one shows its result exactly as it was produced. */
export function SavedRuns({ runs, open }: { runs: SavedRun[]; open: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  if (!runs.length) return null;
  const show = async (id: string) => {
    setBusy(id); setProblem(null);
    try { await open(id); } catch (e) { setProblem(rumlProblem(e).message); } finally { setBusy(null); }
  };
  return (
    <section className="saved-runs" aria-labelledby="saved-runs-heading">
      <h3 id="saved-runs-heading">Saved validation results ({runs.length})</h3>
      <ul>
        {runs.map((r) => (
          <li key={r.id}>
            <div>
              <SavedBadge state={r} /> <strong>{when(r.savedAt)}</strong>
              <small>{r.summary.twinName ?? "twin"} · mapping {r.summary.mappingId ?? r.summary.mappingName ?? "—"}
                {r.summary.rules ? ` · ${r.summary.rules.evaluated} of ${r.summary.rules.total} rules evaluated` : ""} · {r.summary.findings} findings</small>
              <small>{countText(r.summary.counts) || "no findings"}</small>
              {!r.current && <small className="muted">Historical: {reasons(r.changes)}.</small>}
            </div>
            <button className="btn small" type="button" disabled={busy !== null} onClick={() => show(r.id)}>
              {busy === r.id ? "Opening…" : "Open results"}</button>
          </li>
        ))}
      </ul>
      {problem && <p className="alert error" role="alert">{problem}</p>}
    </section>
  );
}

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
                <span className="saved-badge saved-current">SHACL</span>{" "}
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
                <span className="saved-badge saved-historical">RUML</span>{" "}
                <SavedBadge state={entry.item} />{" "}
                <strong>{when(entry.item.savedAt)}</strong>
                <small>
                  {entry.item.summary.twinName ?? "twin"} · mapping {entry.item.summary.mappingId ?? entry.item.summary.mappingName ?? "—"}
                  {entry.item.summary.rules ? ` · ${entry.item.summary.rules.evaluated} of ${entry.item.summary.rules.total} rules evaluated` : ""} · {entry.item.summary.findings} findings
                </small>
                <small>{countText(entry.item.summary.counts) || "no findings"}</small>
                {!entry.item.current && <small className="muted">Historical: {reasons(entry.item.changes)}.</small>}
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
