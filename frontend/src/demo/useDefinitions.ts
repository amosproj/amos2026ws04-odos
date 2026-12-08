import { useCallback, useEffect, useRef, useState } from "react";
import type { DefinitionsDocument, DefinitionsStatus } from "./definitions";
import { getDefinitions, getDefinitionsStatus, HttpError, regenerateDefinitions, UnreachableError } from "./live";

/** Why the view is waiting: checking what is stored, loading it, or the backend extracting (missing: never extracted,
 *  stale: another text or extractor, regenerate: asked for). */
export type LoadingReason = "check" | "current" | "missing" | "stale" | "regenerate";

export type DefinitionsState =
  | { kind: "loading"; reason: LoadingReason }
  | { kind: "ready"; data: DefinitionsDocument; status: DefinitionsStatus; notice: "stale" | "regenerated" | null }
  | { kind: "failed"; code: string | null; message: string; retry: "regenerate" | "check" };

type Run = "check" | "regenerate";
type Kept = { jobId: string; data: DefinitionsDocument; status: DefinitionsStatus };

const CHANGED = "The legal text changed while the definitions were loading.";
const CHECKING: DefinitionsState = { kind: "loading", reason: "check" };

const sameExtraction = (a: DefinitionsStatus, b: DefinitionsStatus) =>
  a.legalJsonSha256 === b.legalJsonSha256 && a.legalJsonSource === b.legalJsonSource && a.extractorVersion === b.extractorVersion && a.generatedAt === b.generatedAt;

function failure(error: unknown): DefinitionsState {
  const code = error instanceof HttpError ? error.code ?? null : error instanceof UnreachableError ? "unreachable" : null;
  return { kind: "failed", code, message: error instanceof Error ? error.message : String(error), retry: code === "extraction_failed" ? "regenerate" : "check" };
}

/** The Definitions JSON of one job. Each time the view is shown it asks the backend whether what it holds is still
 *  current (the text may have changed in the structure review) before showing it. The backend extracts on demand, so
 *  nothing has to be started by hand. A result that arrives after another document was opened, or after the view was
 *  left, is dropped. */
export function useDefinitions(jobId: string | undefined, active: boolean) {
  // held with the job it belongs to: another document never shows this one's definitions, not even for one render
  const [held, setHeld] = useState<{ jobId: string; state: DefinitionsState } | null>(null);
  const kept = useRef<Kept | null>(null);
  const running = useRef<AbortController | null>(null);

  const run = useCallback(async (mode: Run) => {
    if (!jobId) return;
    running.current?.abort();
    const abort = new AbortController();
    running.current = abort;
    const { signal } = abort;
    const put = (state: DefinitionsState) => { if (!signal.aborted) setHeld({ jobId, state }); };
    try {
      put({ kind: "loading", reason: mode === "regenerate" ? "regenerate" : "check" });
      if (mode === "regenerate") {
        kept.current = null;
        await regenerateDefinitions(jobId, true, signal);
      }
      const before = await getDefinitionsStatus(jobId, signal);
      if (signal.aborted) return;
      if (before.state === "failed" && mode === "check") {
        kept.current = null;
        put({ kind: "failed", code: before.error?.code ?? null, message: before.error?.message ?? "The last extraction failed.", retry: "regenerate" });
        return;
      }
      const previous = kept.current;
      if (mode === "check" && previous?.jobId === jobId && before.state === "current" && sameExtraction(previous.status, before)) {
        put({ kind: "ready", data: previous.data, status: before, notice: null });
        return;
      }
      kept.current = null;
      put({ kind: "loading", reason: mode === "regenerate" ? "regenerate" : before.state === "failed" ? "regenerate" : before.state });
      const data = await getDefinitions(jobId, signal);
      const status = await getDefinitionsStatus(jobId, signal);
      if (signal.aborted) return;
      if (status.legalJsonSha256 !== data.legalJsonSha256) {
        put({ kind: "failed", code: "changed", message: CHANGED, retry: "check" });
        return;
      }
      kept.current = { jobId, data, status };
      put({ kind: "ready", data, status, notice: mode === "regenerate" ? "regenerated" : before.state === "stale" ? "stale" : null });
    } catch (error) {
      if (signal.aborted) return;
      kept.current = null;
      put(failure(error));
    }
  }, [jobId]);

  useEffect(() => {
    if (!active || !jobId) return;
    void run("check");
    // left: what was shown is forgotten at once, so that coming back never shows it before it has been checked again
    return () => { running.current?.abort(); setHeld(null); };
  }, [active, jobId, run]);

  const state = held && held.jobId === jobId ? held.state : CHECKING;
  return { state, check: useCallback(() => void run("check"), [run]), regenerate: useCallback(() => void run("regenerate"), [run]) };
}
