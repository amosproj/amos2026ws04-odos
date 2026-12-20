import { useCallback, useEffect, useRef, useState } from "react";
import { cancelJob, getJob, HttpError, releaseJob, retryJob, uploadPdf, type Job } from "./live";

/** Where one file of a batch upload stands. "waiting": selected for the batch, not sent yet (files are sent one at a time,
 *  so that only one upload is in flight); "refused": the backend did not accept the upload (not a PDF, too large, queue
 *  full, unreachable). The rest are the backend's own job states. */
export type BatchStatus = "waiting" | "uploading" | "refused" | Job["status"];

export interface BatchItem {
  key: string;
  file: File;
  status: BatchStatus;
  jobId: string | null;
  stage: string | null;
  message: string | null;
  queuePosition: number | null;
  /** The backend keeps the document (database persistence): it is also in the Document Library. */
  persistent: boolean;
  /** A stop was requested while it was processing; the backend ends the current stage first. */
  cancelRequested: boolean;
}

/** Still to be uploaded or processed. */
export const isActive = (s: BatchStatus) => s === "waiting" || s === "uploading" || s === "queued" || s === "processing";
/** Can be processed again: it failed, was cancelled, or its upload was refused. "unsupported" is final (same result again). */
export const canRetry = (item: BatchItem) => item.status === "failed" || item.status === "cancelled" || item.status === "refused";

const POLL_MS = 1500;
const QUEUED_EVERY = 3; // documents still waiting are read every third round only: their state changes rarely
const messageOf = (e: unknown) => (e instanceof Error ? e.message : String(e));
let counter = 0;

/** The same file chosen twice (same name, size and modification time). */
export const sameFile = (a: File, b: File) => a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;

function fromJob(job: Job): Partial<BatchItem> {
  return {
    jobId: job.id, status: job.status, stage: job.stage, message: job.message, queuePosition: job.queuePosition ?? null,
    persistent: job.persistent ?? false, cancelRequested: job.cancelRequested ?? false,
  };
}

/** The batch upload: files are uploaded one after another and then processed by the backend's queue (one document at a
 *  time by default), each as an independent document. Lives with the workspace, so uploads and status updates go on while
 *  a completed document is open. `onChange` runs when a document was added or finished (to reload the library). */
export function useBatchQueue(onChange: () => void) {
  const [items, setItems] = useState<BatchItem[]>([]);
  const latest = useRef(items);
  latest.current = items;
  const uploading = useRef<string | null>(null); // the key being uploaded; set synchronously, so one upload at a time
  const polling = useRef(false);
  const round = useRef(0);
  const changed = useRef(onChange);
  changed.current = onChange;

  const patch = useCallback((key: string, update: Partial<BatchItem>) => {
    setItems((list) => list.map((item) => (item.key === key ? { ...item, ...update } : item)));
  }, []);

  /** Adds files to the batch in the given order; a file that is already waiting or being processed is not added twice. */
  const add = useCallback((files: File[]) => {
    setItems((list) => {
      const fresh = files.filter((f) => !list.some((i) => isActive(i.status) && sameFile(i.file, f)));
      return [...list, ...fresh.map((file): BatchItem => ({
        key: `b${++counter}`, file, status: "waiting", jobId: null, stage: null, message: null, queuePosition: null, persistent: false, cancelRequested: false,
      }))];
    });
  }, []);

  // uploads: the first waiting file, once the previous upload has finished
  useEffect(() => {
    if (uploading.current) return;
    const next = items.find((i) => i.status === "waiting");
    if (!next) return;
    uploading.current = next.key;
    patch(next.key, { status: "uploading", message: null });
    uploadPdf(next.file).then(
      (job) => { patch(next.key, fromJob(job)); changed.current(); },
      (e: unknown) => patch(next.key, { status: "refused", message: messageOf(e) }),
    ).finally(() => {
      uploading.current = null;
      setItems((list) => [...list]); // look for the next waiting file
    });
  }, [items, patch]);

  // status: the uploaded documents that are not finished are read again until they are
  const watching = items.some((i) => i.jobId && (i.status === "queued" || i.status === "processing"));
  useEffect(() => {
    if (!watching) return;
    const timer = window.setInterval(async () => {
      if (polling.current) return;
      polling.current = true;
      try {
        const all = round.current++ % QUEUED_EVERY === 0;
        const open = latest.current.filter((i) => i.jobId && (i.status === "processing" || (all && i.status === "queued")));
        let finished = false;
        await Promise.all(open.map(async (item) => {
          try {
            const job = await getJob(item.jobId!);
            if (!isActive(job.status)) finished = true;
            patch(item.key, fromJob(job));
          } catch (e) {
            if (e instanceof HttpError && e.status === 404) {
              finished = true;
              patch(item.key, { status: "failed", message: "This document no longer exists on the server.", jobId: null });
            } // anything else (backend restarting, network): the next round tries again
          }
        }));
        if (finished) changed.current();
      } finally {
        polling.current = false;
      }
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [watching, patch]);

  // a reload or closing the tab would lose the files that are not uploaded yet (the backend keeps the uploaded ones)
  const unsent = items.some((i) => i.status === "waiting" || i.status === "uploading");
  useEffect(() => {
    if (!unsent) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsent]);

  const find = (key: string) => latest.current.find((i) => i.key === key);

  /** Stops a file: one not uploaded yet is simply not sent; a queued or processing document is cancelled by the backend. */
  const cancel = useCallback(async (key: string) => {
    const item = find(key);
    if (!item) return;
    if (item.status === "waiting") return patch(key, { status: "cancelled", message: "Not uploaded." });
    if (!item.jobId || (item.status !== "queued" && item.status !== "processing")) return;
    try {
      patch(key, fromJob(await cancelJob(item.jobId)));
    } catch (e) {
      patch(key, { message: messageOf(e) });
    }
    changed.current();
  }, [patch]);

  /** Processes a failed, cancelled or refused file again: from the PDF the backend kept (same document), else by
   *  uploading the browser's copy again (a new document). */
  const retry = useCallback(async (key: string) => {
    const item = find(key);
    if (!item || !canRetry(item)) return;
    if (item.jobId) {
      try {
        patch(key, fromJob(await retryJob(item.jobId)));
        changed.current();
        return;
      } catch (e) {
        if (!(e instanceof HttpError && (e.status === 404 || e.status === 409))) return patch(key, { message: messageOf(e) });
        releaseJob(item.jobId, item.persistent); // the backend has no PDF to retry from: this upload is replaced
      }
    }
    patch(key, { status: "waiting", jobId: null, stage: null, message: null, queuePosition: null, cancelRequested: false });
  }, [patch]);

  /** Removes a finished file from the batch list; a document the backend keeps stays in the library. */
  const remove = useCallback((key: string) => {
    const item = find(key);
    if (!item || isActive(item.status)) return;
    if (item.jobId) releaseJob(item.jobId, item.persistent);
    setItems((list) => list.filter((i) => i.key !== key));
  }, []);

  const clearFinished = useCallback(() => {
    for (const item of latest.current) if (!isActive(item.status) && item.jobId) releaseJob(item.jobId, item.persistent);
    setItems((list) => list.filter((i) => isActive(i.status)));
  }, []);

  /** The batch still holds this job (so leaving its result view must not delete it). */
  const holds = useCallback((jobId: string) => latest.current.some((i) => i.jobId === jobId), []);

  return { items, add, cancel, retry, remove, clearFinished, holds, active: items.some((i) => isActive(i.status)) };
}
