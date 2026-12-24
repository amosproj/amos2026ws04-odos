// What the validation runs of this tab are doing, wherever the user is: an indicator in the header with the list of runs, and a
// notice when one ends elsewhere. Neither ever changes the page: the user opens a result when they want to.
import type { ReactNode } from "react";
import { Icon } from "../components/Icon";
import { Popover } from "./Popover";
import { plural } from "./compliance/model";
import { ENGINE_NAME, documentHash } from "./route";
import { TEMPORARY_UNTIL, TemporaryBadge } from "./ruml/SavedValidation";
import { jobKey, useValidationJobs, type ValidationJob } from "./validationJobs";
import "./validation-activity.css";

const inputsHash = (job: ValidationJob) => documentHash(job.document.id, "validation");
const resultHash = (job: ValidationJob) => documentHash(job.document.id, "validation", { engine: job.engine, id: job.runId });

const HEADLINE: Record<ValidationJob["status"], string> = { running: "Running", completed: "Finished", failed: "Failed", cancelled: "Stopped" };

/** How far a run is: a counted share when the engine counts, else a moving bar that claims nothing. */
function RunProgress({ job }: { job: ValidationJob }) {
  const { done, total } = job.progress;
  const counted = typeof done === "number" && !!total;
  return (
    <div className="run-progress">
      <p className="run-progress-text" role="status">{job.stopping ? "Stopping after the current rule…" : job.progress.text}</p>
      <div className={`run-bar${counted ? "" : " indeterminate"}`} role="progressbar" aria-label={`Progress of the ${ENGINE_NAME[job.engine]} validation`}
           aria-valuemin={counted ? 0 : undefined} aria-valuemax={counted ? total : undefined} aria-valuenow={counted ? done : undefined}>
        <span style={counted ? { width: `${(done / total) * 100}%` } : undefined} />
      </div>
      {job.offline && <p className="run-offline" role="status"><Icon name="alert" size={14} />The server does not answer at the moment. The run is checked again automatically.</p>}
    </div>
  );
}

function RunState({ job }: { job: ValidationJob }) {
  return <span className={`run-state is-${job.status}`}>{job.status === "running" ? <span className="spinner" aria-hidden="true" /> : <Icon name={job.status === "completed" ? "check" : job.status === "failed" ? "alert" : "ban"} size={13} />}{HEADLINE[job.status]}</span>;
}

/** The runs of this tab in the header; absent while there are none. */
export function ValidationActivity() {
  const runs = useValidationJobs();
  const shown = runs?.jobs.filter((j) => !j.seen) ?? [];
  if (!runs || !shown.length) return null;
  const running = shown.filter((j) => j.status === "running").length;
  const count = running || shown.length;
  const state = running ? "running" : shown.every((j) => j.status === "completed") ? "finished" : "ended"; // the header has little room: the title says it in full
  return (
    <Popover title={`${plural(count, "validation")} ${state}`} className="run-activity" buttonClassName={`run-activity-btn${running ? " busy" : ""}`}
             label={<>{running ? <span className="spinner" aria-hidden="true" /> : <Icon name="chart" size={15} />}<span className="run-activity-label">{count} {state}</span></>}>
      {(close) => (
        <ul className="run-list" aria-label="Validation runs">
          {shown.map((job) => (
            <li key={jobKey(job)}>
              <div className="run-list-head"><RunState job={job} /><span className="run-engine">{ENGINE_NAME[job.engine]}</span>{job.temporary && <TemporaryBadge />}</div>
              <strong className="run-doc" title={job.document.name}>{job.document.name}</strong>
              <small className="run-twin" title={job.twinName}>Twin: {job.twinName}</small>
              {job.status === "running" ? <RunProgress job={job} /> : <p className="run-outcome">{job.status === "completed" ? job.outcome : job.status === "failed" ? job.error : "Stopped before it was finished. No result was saved."}</p>}
              <div className="run-actions">
                {job.status === "completed" ? <a className="btn small primary" href={resultHash(job)} onClick={close}>Open results</a>
                  : <a className="btn small" href={inputsHash(job)} onClick={close}>Go to the validation</a>}
                {job.status !== "running" && <button type="button" className="btn small" onClick={() => runs.acknowledge(jobKey(job))}>Dismiss</button>}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Popover>
  );
}

/** Something ended while the user was elsewhere: what, for which document, and the way to it. It waits for the user, and never takes
 *  the focus or opens anything. */
export function Notice({ failed, label, title, name, text, action, onDismiss }: { failed: boolean; label: string; title: ReactNode; /** the document */ name: string; text?: string | null; action?: ReactNode; onDismiss: () => void }) {
  return (
    <section className={`run-notice is-${failed ? "failed" : "completed"}`} aria-label={label}>
      <Icon name={failed ? "alert" : "check"} size={18} />
      <div>
        {title}
        <p className="run-doc" title={name}>{name}</p>
        {text && <p className="run-outcome">{text}</p>}
        {action && <div className="run-actions">{action}</div>}
      </div>
      <button type="button" className="run-dismiss" onClick={onDismiss} aria-label={`Dismiss the message about ${name}`}><Icon name="x" size={16} /></button>
    </section>
  );
}

/** Says that a run ended while the user is somewhere else. `hiddenFor`: the document whose validation page is open and already
 *  shows it. */
export function ValidationNotices({ hiddenFor }: { hiddenFor: string | null }) {
  const runs = useValidationJobs();
  const ended = runs?.jobs.filter((j) => j.status !== "running" && j.status !== "cancelled" && !j.seen && j.document.id !== hiddenFor) ?? [];
  return (
    <div className="run-notices" role="status" aria-live="polite">
      {ended.slice(0, 3).map((job) => (
        <Notice key={jobKey(job)} failed={job.status !== "completed"} label={`Validation of ${job.document.name}`} name={job.document.name} text={job.status === "completed" ? job.outcome : job.error}
          title={<><strong>{ENGINE_NAME[job.engine]} validation {job.status === "completed" ? "finished" : "failed"}</strong>{job.temporary && <> <TemporaryBadge /></>}</>}
          action={job.status === "completed" ? <a className="btn small primary" href={resultHash(job)}>Open results</a> : <a className="btn small" href={inputsHash(job)}>Go to the validation</a>}
          onDismiss={() => runs!.acknowledge(jobKey(job))} />
      ))}
    </div>
  );
}

/** The latest run of the document with the chosen engine, on its validation page: its progress, or how it ended. */
export function RunCard({ job, onStop, onOpen, stopError }: { job: ValidationJob; onStop?: () => void; onOpen: () => void; stopError?: string | null }) {
  const runs = useValidationJobs();
  const name = ENGINE_NAME[job.engine];
  const against = <>{job.ruleSourceName} · {job.twinName}</>;
  if (job.status === "running") {
    return (
      <section className="run-card is-running" aria-label={`Running ${name} validation`}>
        <div className="run-card-head"><strong>{name} validation is running</strong><small>{against}</small></div>
        <RunProgress job={job} />
        <div className="run-card-foot">
          <p className="muted">You can leave this page: the run continues, and its state stays visible in the header.</p>
          {onStop && <button type="button" className="btn small" disabled={job.stopping} onClick={onStop}>{job.stopping ? "Stopping…" : "Stop validation"}</button>}
        </div>
        {stopError && <p className="alert error" role="alert">{stopError}</p>}
      </section>
    );
  }
  return (
    <section className={`run-card is-${job.status}`} role={job.status === "failed" ? "alert" : "status"} aria-label={`Last ${name} validation`}>
      <div className="run-card-head">
        <strong><Icon name={job.status === "completed" ? "check" : job.status === "failed" ? "alert" : "ban"} size={16} />
          {name} validation {job.status === "completed" ? "finished" : job.status === "failed" ? "failed" : "stopped"}{job.temporary && <TemporaryBadge />}</strong>
        <small>{against}</small>
      </div>
      <p className="run-outcome">{job.status === "completed" ? job.outcome : job.status === "failed" ? job.error : "The run was stopped before it was finished. No result was saved."}</p>
      {job.temporary && <p className="muted">{job.temporary} {TEMPORARY_UNTIL}</p>}
      <div className="run-card-foot">
        {job.status === "completed" && <button type="button" className="btn primary" onClick={onOpen}>Open results<Icon name="chevron-right" size={16} /></button>}
        <button type="button" className="btn small" onClick={() => runs?.remove(jobKey(job))}>Dismiss</button>
      </div>
    </section>
  );
}
