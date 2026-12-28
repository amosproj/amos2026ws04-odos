// The validation runs started in this browser tab, whichever page is open: which document, twin and engine each belongs to, how
// far it is and how it ended. A run is followed here and not by the page that started it, so leaving the page never loses it, a
// finished run never moves the user anywhere, and its result can only be opened together with its own document. The list is kept
// for the tab (sessionStorage): after a reload the runs are followed again.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { HttpError, cancelValidationRun, getSavedValidationReport, getShaclValidation, isOutage, startShaclValidation, type ValidationRunResponse } from "./live";
import { fmt, plural } from "./compliance/model";
import { resultKey, type ResultRef, type ValidationEngine } from "./route";
import type { ValidationReport } from "./RuleValidationResults";
import { getRumlResult, getRumlRun, getSavedRun, rumlReport, type RumlRun, type RumlRunResult } from "./ruml/rumlApi";

/** The document a run is started from. */
export interface RunDocument { id: string; name: string }

export interface ValidationJob {
  engine: ValidationEngine;
  runId: string;
  document: RunDocument;
  twinName: string;
  ruleSourceName: string;
  /** the rules came from an uploaded Rule JSON file, not from the document's extraction */
  rulesUploaded: boolean;
  startedAt: string;
  status: "running" | "completed" | "failed" | "cancelled";
  /** what the engine reports about its progress; `done` of `total` only when it counts */
  progress: { text: string; done?: number; total?: number };
  /** the server does not answer at the moment; the run may well go on there */
  offline: boolean;
  stopping: boolean;
  error: string | null;
  /** completed: how many results of each status, in words */
  outcome: string | null;
  /** completed, but the server keeps the result only in its memory and not with the document: why (null for a saved one) */
  temporary: string | null;
  /** the user opened the result or put the message away */
  seen: boolean;
}

const KEPT = "odos.validationJobs.v1";
type Kept = Pick<ValidationJob, "engine" | "runId" | "document" | "twinName" | "ruleSourceName" | "rulesUploaded" | "startedAt" | "seen">;

/** Why a finished RUML run is not among the document's saved results, or null when it is: only runs of the document's own rules are
 *  saved with it. A temporary run stays on the document's validation page until the user removes it, for nothing else lists it. */
export function whyTemporary(run: RumlRun): string | null {
  if (run.inputs?.ruleSource?.kind === "upload") return "It was made with an uploaded rule file, so it is not saved with the document.";
  return run.saved === false ? `It could not be saved with the document${run.saveError ? ` (${run.saveError})` : ""}.` : null;
}

function readKept(): Kept[] {
  try {
    const list: unknown = JSON.parse(window.sessionStorage.getItem(KEPT) ?? "[]");
    return Array.isArray(list) ? list.filter((j): j is Kept => (j?.engine === "shacl" || j?.engine === "ruml") && typeof j.runId === "string" && typeof j.document?.id === "string") : [];
  } catch { return []; }
}
function writeKept(jobs: ValidationJob[]) {
  const list: Kept[] = jobs.filter((j) => !j.seen || j.temporary || j.status === "running").map(({ engine, runId, document, twinName, ruleSourceName, rulesUploaded, startedAt, seen }) => ({ engine, runId, document, twinName, ruleSourceName, rulesUploaded, startedAt, seen }));
  try { window.sessionStorage.setItem(KEPT, JSON.stringify(list)); } catch { /* the runs are then only followed until the page is reloaded */ }
}

export const jobKey = (ref: { engine: ValidationEngine; runId: string }) => resultKey({ engine: ref.engine, id: ref.runId });
const restored = (kept: Omit<Kept, "seen"> & { seen?: boolean }): ValidationJob => ({ ...kept, status: "running", progress: { text: "Checking the run…" }, offline: false, stopping: false, error: null, outcome: null, temporary: null, seen: kept.seen === true });

const WORDS: [keyof NonNullable<ValidationReport["summary"]>, string][] = [["fail", "non-compliant"], ["needs_data", "needs review"], ["pass", "compliant"], ["not_applicable", "not applicable"]];
/** "109 rules: 12 non-compliant · 97 compliant": always with what is counted, which is rules for SHACL and results (a rule on one object) for RUML. */
export function outcomeText(summary: Partial<Record<string, number>> | null | undefined, unit: "rule" | "result"): string {
  const parts = WORDS.flatMap(([key, word]) => (summary?.[key] ? [{ n: summary[key]!, word }] : []));
  if (!parts.length) return "No results";
  const possible = summary?.unverifiedViolations ? ` (${fmt(summary.unverifiedViolations)} with a possible violation)` : ""; // part of "needs review"
  return `${plural(parts.reduce((sum, p) => sum + p.n, 0), unit)}: ${parts.map((p) => `${fmt(p.n)} ${p.word}${p.word === "needs review" ? possible : ""}`).join(" · ")}`;
}
const RUML_WORDS: Record<string, string> = { NON_COMPLIANT: "fail", COMPLIANT: "pass", NOT_APPLICABLE: "not_applicable", NEEDS_REVIEW: "needs_data", REVIEW: "needs_data", UNKNOWN: "needs_data", UNKNOWN_APPLICABILITY: "needs_data" };
/** The engine's statuses in the four words every result list uses; recommendations and permissions are no compliance results. */
export function rumlOutcome(counts: Record<string, number> | null | undefined): string {
  const sums: Record<string, number> = {};
  for (const [status, n] of Object.entries(counts ?? {})) if (RUML_WORDS[status]) sums[RUML_WORDS[status]] = (sums[RUML_WORDS[status]] ?? 0) + n;
  return outcomeText(sums, "result");
}

/** What one poll of a run means for its job. */
function fromShacl(run: ValidationRunResponse): Partial<ValidationJob> {
  if (run.status === "completed" && run.report) return { status: "completed", outcome: outcomeText(run.report.summary, "rule"), stopping: false };
  if (run.status === "cancelled") return { status: "cancelled", stopping: false };
  if (run.status === "failed" || run.status === "completed") return { status: "failed", stopping: false, error: run.error ?? "The validation ended without a report." };
  return { status: "running", progress: { text: run.status === "queued" ? "Waiting for the runs before it…" : run.progress || "Validating…" }, ...(run.cancelRequested ? { stopping: true } : {}) };
}
function fromRuml(run: RumlRun): Partial<ValidationJob> {
  if (run.status === "completed") return { status: "completed", outcome: rumlOutcome(run.counts), temporary: whyTemporary(run) };
  if (run.status === "failed") return { status: "failed", error: `The RUML validation failed: ${run.error?.message ?? "unknown error"}` };
  const { done, total, currentRule } = run.progress;
  return { status: "running", progress: run.status === "queued" || !total ? { text: "Waiting for the RUML engine…" }
    : { text: `Validating rule ${Math.min(done + 1, total)} of ${total}${currentRule ? ` (${currentRule})` : ""}…`, done, total } };
}

const POLL_MS = 1200;
const SLOWEST_POLL_MS = 10_000;
const LOST = "The server no longer knows this run, most likely because it was restarted.";
const LOST_SAVED = `${LOST} If the run had finished, its result is in the document's saved results.`;

/** Follows a run until it ends. An unanswered poll is a pause, never the end of the run: it is tried again, more slowly. */
async function follow(job: Pick<ValidationJob, "engine" | "runId" | "rulesUploaded">, update: (change: Partial<ValidationJob>) => void, signal: AbortSignal, intervalMs: number) {
  let failures = 0;
  while (!signal.aborted) {
    try {
      const change = job.engine === "shacl" ? fromShacl(await getShaclValidation(job.runId, signal)) : fromRuml(await getRumlRun(job.runId));
      if (signal.aborted) return;
      failures = 0;
      update({ ...change, offline: false });
      if (change.status !== "running") return;
    } catch (e) {
      if (signal.aborted) return;
      if (!isOutage(e)) return update({ status: "failed", offline: false, stopping: false, error: e instanceof HttpError && e.status === 404 ? (job.engine === "ruml" && job.rulesUploaded ? LOST : LOST_SAVED) : e instanceof Error ? e.message : String(e) });
      failures += 1;
      update({ offline: true });
    }
    await new Promise((resolve) => setTimeout(resolve, Math.min(intervalMs * 2 ** Math.min(failures, 4), Math.max(SLOWEST_POLL_MS, intervalMs))));
  }
}

interface ValidationJobs {
  jobs: ValidationJob[];
  /** Starts a SHACL run for the document and follows it; rejects when the server refuses it. */
  startShacl: (document: RunDocument, twin: File, ruleFile: File | null) => Promise<ValidationJob>;
  /** Follows a RUML run that the RUML panel started for the document. */
  trackRuml: (document: RunDocument, run: RumlRun) => ValidationJob;
  /** Asks the server to stop a SHACL run (the RUML engine cannot be stopped). */
  stop: (job: ValidationJob) => Promise<void>;
  /** The user has seen how the run ended. */
  acknowledge: (key: string) => void;
  /** Takes an ended run off the document's validation page. */
  remove: (key: string) => void;
}

const Context = createContext<ValidationJobs | null>(null);
/** The runs of this tab; null outside the workspace (the Legal Notices page). */
export const useValidationJobs = () => useContext(Context);

export function ValidationJobsProvider({ children, pollMs = POLL_MS }: { children: ReactNode; pollMs?: number }) {
  const [jobs, setJobs] = useState<ValidationJob[]>(() => readKept().map(restored));
  const followed = useRef(new Map<string, AbortController>());
  const alive = useRef(true);

  const watch = useCallback((job: ValidationJob) => {
    const key = jobKey(job);
    if (followed.current.has(key)) return;
    const controller = new AbortController();
    followed.current.set(key, controller);
    void follow(job, (change) => { if (alive.current) setJobs((all) => all.map((j) => (jobKey(j) === key ? { ...j, ...change } : j))); }, controller.signal, pollMs)
      .finally(() => { if (followed.current.get(key) === controller) followed.current.delete(key); });
  }, [pollMs]);

  useEffect(() => {
    alive.current = true;
    const running = followed.current;
    for (const kept of readKept()) watch(restored(kept));
    return () => { alive.current = false; for (const controller of running.values()) controller.abort(); running.clear(); };
  }, [watch]);
  useEffect(() => writeKept(jobs), [jobs]);

  const add = useCallback((job: ValidationJob) => {
    setJobs((all) => [job, ...all.filter((j) => jobKey(j) !== jobKey(job))]);
    watch(job);
    return job;
  }, [watch]);

  const value = useMemo<ValidationJobs>(() => ({
    jobs,
    startShacl: async (document, twin, ruleFile) => {
      const run = await startShaclValidation(twin, { ruleFile, jobId: document.id });
      return add({ ...restored({ engine: "shacl", runId: run.validationId, document, twinName: run.twinName ?? twin.name, ruleSourceName: run.ruleSourceName, rulesUploaded: ruleFile !== null, startedAt: new Date().toISOString() }), progress: { text: "Waiting to start…" } });
    },
    trackRuml: (document, run) => add({
      ...restored({ engine: "ruml", runId: run.id, document, twinName: run.inputs?.twin?.name ?? "digital twin", ruleSourceName: run.inputs?.ruleSource?.name ?? "rules",
                    rulesUploaded: run.inputs?.ruleSource?.kind === "upload", startedAt: run.createdAt ?? new Date().toISOString() }), ...fromRuml(run) }),
    stop: async (job) => {
      const key = jobKey(job);
      const set = (change: Partial<ValidationJob>) => setJobs((all) => all.map((j) => (jobKey(j) === key && j.status === "running" ? { ...j, ...change } : j)));
      set({ stopping: true });
      try { await cancelValidationRun(job.runId); } catch (e) { set({ stopping: false }); throw e; }
    },
    acknowledge: (key) => setJobs((all) => (all.some((j) => jobKey(j) === key && !j.seen && j.status !== "running") ? all.map((j) => (jobKey(j) === key ? { ...j, seen: true } : j)) : all)),
    remove: (key) => setJobs((all) => all.filter((j) => jobKey(j) !== key || j.status === "running")),
  }), [jobs, add]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

// ── one result, with the document it belongs to ──────────────────────────────────────────────────────────────────────────

export interface LoadedResult {
  report: ValidationReport;
  ruml?: RumlRunResult;
  /** the rules were an uploaded file: their ids are not those of the document's extracted rules */
  rulesUploaded: boolean;
  /** the saved SHACL report, whose twin snapshot can be explored; null when only the run itself is still in memory */
  savedReportId: string | null;
  /** false: the report was saved before the document of a run was recorded, so nothing says which document it belongs to */
  linked: boolean;
}

/** The result exists, but it was made for another document: it is never shown under this one. */
export class OtherDocumentError extends Error {
  documentId: string;
  constructor(documentId: string) {
    super("This validation result belongs to another document.");
    this.name = "OtherDocumentError";
    this.documentId = documentId;
  }
}

const isMissing = (e: unknown) => e instanceof HttpError && e.status === 404;
const own = (jobId: string | null | undefined, documentId: string) => {
  if (jobId && jobId !== documentId) throw new OtherDocumentError(jobId);
  return jobId === documentId;
};

/** Loads a result for the document `documentId` and checks that it was made for it. */
export async function loadResult(ref: ResultRef, documentId: string, signal?: AbortSignal): Promise<LoadedResult> {
  if (ref.engine === "shacl") {
    try {
      const saved = await getSavedValidationReport(ref.id, signal);
      return { linked: own(saved.jobId, documentId), report: saved.report, rulesUploaded: saved.rulesUploaded ?? !saved.jobId, savedReportId: saved.validationId };
    } catch (e) {
      if (!isMissing(e)) throw e;
      const run = await getShaclValidation(ref.id, signal).catch((other) => { throw isMissing(other) ? e : other; }); // the report could not be saved, but the run is still in memory
      if (!run.report) throw e;
      return { linked: own(run.jobId, documentId), report: run.report, rulesUploaded: run.rulesUploaded ?? !run.jobId, savedReportId: null };
    }
  }
  const from = (ruml: RumlRunResult, linked: boolean): LoadedResult => ({ linked, report: rumlReport(ruml), ruml, rulesUploaded: ruml.run.inputs?.ruleSource?.kind === "upload", savedReportId: null });
  try {
    return from(await getSavedRun(documentId, ref.id, signal), true); // the document's own workspace: it holds no other document's runs
  } catch (e) {
    if (!isMissing(e)) throw e;
    const ruml = await getRumlResult(ref.id).catch((other) => { throw isMissing(other) ? e : other; }); // not saved: uploaded rules, or saving failed
    return from(ruml, own(ruml.run.inputs?.ruleSource?.jobId, documentId));
  }
}
