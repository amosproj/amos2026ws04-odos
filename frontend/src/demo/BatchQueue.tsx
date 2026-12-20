import { useState } from "react";
import { Icon } from "../components/Icon";
import { stageLabel } from "./live";
import { canRetry, isActive, type BatchItem, type BatchStatus } from "./useBatchQueue";

const STATUS: Record<BatchStatus, { label: string; tone: "ok" | "busy" | "warn" | "danger" | "idle" }> = {
  waiting: { label: "Waiting", tone: "idle" },
  uploading: { label: "Uploading", tone: "busy" },
  queued: { label: "Queued", tone: "busy" },
  processing: { label: "Processing", tone: "busy" },
  completed: { label: "Completed", tone: "ok" },
  unsupported: { label: "Not recognized", tone: "warn" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "warn" },
  refused: { label: "Not uploaded", tone: "danger" },
};

export const formatSize = (bytes: number) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

/** The line under a file name: what is happening to it, or why it ended without a result. */
function detail(item: BatchItem): string {
  if (item.status === "waiting") return "Waiting for the upload of the files before it.";
  if (item.status === "uploading") return "Uploading…";
  if (item.status === "queued") return item.cancelRequested ? stageLabel("cancelling") : item.queuePosition ? `Waiting for processing · position ${item.queuePosition} in the queue` : stageLabel("queued");
  if (item.status === "processing") return stageLabel(item.cancelRequested ? "cancelling" : (item.stage ?? "processing"));
  if (item.status === "completed") return "Ready to open.";
  return item.message ?? "";
}

/** Counts for the summary line and the progress bar. */
function batchSummary(items: BatchItem[]) {
  const done = items.filter((i) => !isActive(i.status)).length;
  const count = (s: BatchStatus) => items.filter((i) => i.status === s).length;
  return { total: items.length, done, processing: count("processing"), queued: count("queued") + count("waiting") + count("uploading"), completed: count("completed") };
}

interface Props {
  items: BatchItem[];
  onOpen: (item: BatchItem) => void;
  onCancel: (key: string) => void;
  onRetry: (key: string) => void;
  onRemove: (key: string) => void;
  onClearFinished: () => void;
  /** The file being opened right now, if any; opening is not possible while `openDisabled`. */
  openingId?: string | null;
  openDisabled?: boolean;
}

/** The files of the current batch upload with their own status: each is uploaded, queued and processed as an independent
 *  document. A completed one can be opened while the others are still being processed. */
export function BatchQueue({ items, onOpen, onCancel, onRetry, onRemove, onClearFinished, openingId = null, openDisabled = false }: Props) {
  const [confirmKey, setConfirmKey] = useState<string | null>(null); // a processing document the user wants to stop
  if (!items.length) return null;
  const summary = batchSummary(items);
  const parts = [`${summary.done} of ${summary.total} finished`, summary.processing && `${summary.processing} processing`, summary.queued && `${summary.queued} waiting`].filter(Boolean);
  return (
    <section className="batch" aria-labelledby="batch-heading">
      <div className="batch-head">
        <div>
          <h2 id="batch-heading" className="batch-title">Processing queue</h2>
          <p className="muted batch-summary" role="status" aria-live="polite">{parts.join(" · ")}</p>
        </div>
        {summary.done > 0 && <button type="button" className="btn small" onClick={() => { setConfirmKey(null); onClearFinished(); }}>Clear finished</button>}
      </div>
      <div className="batch-progress" role="progressbar" aria-label="Documents finished" aria-valuemin={0} aria-valuemax={summary.total} aria-valuenow={summary.done}>
        <span style={{ width: `${(summary.done / summary.total) * 100}%` }} />
      </div>
      <ul className="batch-list">
        {items.map((item) => {
          const status = STATUS[item.status];
          const busy = item.status === "uploading" || item.status === "processing"; // a waiting document shows no spinner
          const name = item.file.name;
          return (
            <li key={item.key} className={`batch-item ${item.status}`}>
              <div className="batch-row">
                <Icon name="file" size={20} />
                <div className="batch-text">
                  <span className="batch-name" title={name}>{name}</span>
                  <span className="muted batch-detail">{formatSize(item.file.size)}{detail(item) && ` · ${detail(item)}`}</span>
                </div>
                <span className={`demo-status ${status.tone} batch-status`}>
                  {busy && <span className="spinner" aria-hidden="true" />}
                  {openingId !== null && openingId === item.jobId ? "Opening…" : status.label}
                </span>
                <div className="batch-actions">
                  {item.status === "completed" && (
                    <button type="button" className="btn small primary" onClick={() => onOpen(item)} disabled={openDisabled} aria-label={`Open ${name}`}>
                      <Icon name="open" size={15} /> Open
                    </button>
                  )}
                  {(item.status === "waiting" || item.status === "queued") && !item.cancelRequested && (
                    <button type="button" className="btn small" onClick={() => onCancel(item.key)} aria-label={`Cancel ${name}`}>Cancel</button>
                  )}
                  {item.status === "processing" && !item.cancelRequested && (
                    <button type="button" className="btn small" onClick={() => setConfirmKey(item.key)} disabled={confirmKey === item.key} aria-label={`Stop processing ${name}`}>Stop</button>
                  )}
                  {canRetry(item) && (
                    <button type="button" className="btn small" onClick={() => onRetry(item.key)} aria-label={`Retry ${name}`}>
                      <Icon name="refresh" size={15} /> Retry
                    </button>
                  )}
                  {!isActive(item.status) && (
                    <button type="button" className="demo-iconbtn batch-remove" onClick={() => onRemove(item.key)} aria-label={`Remove ${name} from the queue`} title="Remove from the queue">
                      <Icon name="x" size={17} />
                    </button>
                  )}
                </div>
              </div>
              {confirmKey === item.key && item.status === "processing" && (
                <div className="demo-confirm" role="group" aria-label={`Stop processing ${name}?`} onKeyDown={(e) => { if (e.key === "Escape") setConfirmKey(null); }}>
                  <p>Stop processing <strong className="demo-docname-inline">{name}</strong>? The current stage finishes first, then it stops. No result is saved; the other documents are not affected.</p>
                  <div className="demo-confirm-actions">
                    <button type="button" className="btn small danger" onClick={() => { setConfirmKey(null); onCancel(item.key); }}>Stop processing</button>
                    <button type="button" className="btn small" onClick={() => setConfirmKey(null)} autoFocus>Keep running</button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
