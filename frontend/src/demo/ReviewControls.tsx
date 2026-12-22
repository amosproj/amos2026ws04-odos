import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { readDraft, writeDraft } from "./drafts";
import { HttpError, entryOf, getRuleHistory, postRuleReview, type Rejection, type RuleHistoryEvent, type RuleReviewEntry, type ReviewAction } from "./live";
import { applyFields, editableFields, parseField, pathKey, type EditField, type Path } from "./ruleEdit";
import { invalidIssues, type RuleItem } from "./ruleResults";
import type { ReviewApi } from "./useRuleReviews";

export const REVIEW_UNAVAILABLE = "Review decisions cannot be saved right now.";
export const REVIEW_STALE = "The rules on this page are not the current extraction of this job: another extraction has replaced them since they were loaded. Review actions are disabled until the current results are loaded.";
export const REVIEW_UNIDENTIFIED = "These rules carry no extraction identifier (_generation.generatedAt), so a decision cannot be tied to them. Review actions are disabled; run a new extraction to review rules.";
export const REVIEW_NO_BACKEND = "Review decisions need the ODOS backend, which did not process this document.";
/** A rule must be valid Rule JSON 3.0 and consistent with its rule set before it can be accepted. */
export const NOT_ACCEPTABLE = "This rule is not valid Rule JSON 3.0 within its rule set, so it cannot be accepted. Edit it so that it is valid, or reject it.";
export const NAME_MISSING = "Enter your name next to “Reviewing as” first.";

const ACTION_LABEL: Record<ReviewAction, string> = { accept: "Accepted", reject: "Rejected", edit: "Edited", reset: "Edit reset" };
export const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "");
/** An extraction ID is the generation time of its rules.json: shown as a date when it reads as one. */
const extractionLabel = (id: string) => (Number.isNaN(Date.parse(id)) ? id : new Date(id).toLocaleString());

type Form = null | "reject" | "edit" | "accept";
export type EditMode = "simple" | "json";

/** What a reviewer has typed for one rule and not saved. It belongs to the record it was written for: `record` is that record's
 *  hash, so an edit of one version of a rule is never sent for another. */
interface Work {
  form: Form;
  /** why it is rejected, changed, or (a scope a check cannot decide) accepted: only one of these forms is open at a time */
  reason: string;
  rejection: Rejection;
  edit: { mode: EditMode; json: string; values: Record<string, string | boolean>; /** as the editor was opened */ from: string } | null;
}
const NO_WORK: Work = { form: null, reason: "", rejection: "extraction_error", edit: null };
const contentOf = (edit: { json: string; values: Record<string, string | boolean> }) => JSON.stringify([edit.json, edit.values]);
const typed = (w: Work) => !!(w.reason.trim() || (w.edit && contentOf(w.edit) !== w.edit.from));

/** Where the unsaved work on a document's rules is kept (drafts.ts): with the rule and its content, so it survives an extraction
 *  that leaves the rule as it is, and is never offered for another content. */
export const ruleDrafts = (jobId: string, ruleId?: string, sha?: string) => `rule:${jobId}:${ruleId === undefined ? "" : `${ruleId}:${sha ?? ""}`}`;

interface Options {
  jobId: string;
  rule: RuleItem;
  api: ReviewApi;
  reviewer: string;
  onEntry: (ruleId: string, entry: RuleReviewEntry) => void;
  onReload: () => Promise<void>;
  /** Called after an accepted or rejected decision was saved (the page may move on to the next rule). */
  onDecided?: (ruleId: string) => void;
  /** Called when the backend reported a conflict for this rule: the page keeps the rule in view so the reason stays readable. */
  onConflict?: (ruleId: string) => void;
}

/** The state of Human Review of one rule. Disabled unless the backend stores decisions for exactly the rules on screen; otherwise
 *  Accept, Reject (with a reason) and Adjust (validated by the backend) append events to the audit trail. Nothing is applied before
 *  the backend has answered, and the extracted record is never modified: an edit is stored beside it. */
export function useReviewActions({ jobId, rule, api, reviewer, onEntry, onReload, onDecided, onConflict }: Options) {
  const entry = api.kind === "ready" ? entryOf(api.data, rule.id) ?? null : null;
  const extractionId = api.kind === "ready" ? api.data.extractionId : null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false); // set synchronously: a second click must not send a second event
  const name = reviewer.trim();
  const fields = useMemo(() => editableFields(rule.effective, rule.context), [rule.effective, rule.context]);
  /** Why the rule is not valid Rule JSON 3.0 within its rule set (null when it is): such a rule can be edited into shape or rejected, never newly accepted. */
  const issues = invalidIssues(rule);

  // unsaved work is kept while another rule, step or document is open, and comes back with the rule. A changed record starts with
  // a clean form: what was typed for one record is never sent for another (RuleExtraction says when that dropped something)
  const ruleHash = entry?.ruleSha256 ?? null;
  const key = ruleHash ? ruleDrafts(jobId, rule.id, ruleHash) : null;
  const [kept, setKept] = useState<{ key: string | null; work: Work }>({ key: null, work: NO_WORK });
  const work = kept.key === key ? kept.work : (key && readDraft<Work>(key)) || NO_WORK;
  const current = useRef({ key, work });
  current.current = { key, work };
  const change = useCallback((patch: Partial<Work> | ((w: Work) => Partial<Work>)) => {
    const at = current.current;
    if (!at.key) return;
    const next = { ...at.work, ...(typeof patch === "function" ? patch(at.work) : patch) };
    current.current = { key: at.key, work: next };
    setKept(current.current);
    writeDraft(at.key, typed(next) ? next : null);
  }, []);
  useEffect(() => setError(null), [rule.id]);
  const { form, reason, rejection, edit } = work;
  const openForm = (next: "reject" | "accept") => { setError(null); change({ ...NO_WORK, form: next }); };
  /** Closes the open form without saving it. */
  const cancel = () => { setError(null); change(NO_WORK); };

  const send = async (action: ReviewAction, extra: { reason?: string; editedRule?: Record<string, unknown>; rejection?: Rejection } = {}) => {
    if (!entry || !extractionId || sending.current) return;
    if (!name) { setError(NAME_MISSING); return; }
    if (action === "accept" && issues && !extra.editedRule) { setError(`${NOT_ACCEPTABLE} ${issues[0] ?? ""}`.trim()); return; }
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const next = await postRuleReview(jobId, { ruleId: rule.id, extractionId, expectedRuleSha256: entry.ruleSha256, expectedLastEventId: entry.lastEventId, action, reviewer: name, ...extra });
      if (key) writeDraft(key, null);
      setKept({ key: null, work: NO_WORK });
      onEntry(rule.id, next);
      if (action === "accept" || action === "reject") onDecided?.(rule.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      if (e instanceof HttpError && e.status === 409) { onConflict?.(rule.id); await onReload(); } // the rules or this rule's review changed: show the current state
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  /** Opens the editor: the simple form when the record has values it can change, else the JSON editor. `from`: a correction
   *  suggestion to start from (in the JSON editor), with what the system owns (id, type, sources, review) kept from the record. */
  const openEdit = (from?: Record<string, unknown>) => {
    const record = rule.effective;
    const start = from ? { ...from, id: record.id, ...(record.type !== undefined ? { type: record.type } : {}), ...(record.src !== undefined ? { src: record.src } : {}),
                           ...(record.review !== undefined ? { review: record.review } : {}) } : record;
    const mode: EditMode = from || !fields.length || issues ? "json" : "simple"; // a rule that is not valid usually needs the structure changed, not a value
    const opened = { json: JSON.stringify(start, null, 2), values: Object.fromEntries(fields.map((f) => [pathKey(f.path), f.kind === "boolean" ? (f.value as boolean) : String(f.value)])) };
    setError(null);
    change({ ...NO_WORK, form: "edit", edit: { mode, ...opened, from: from ? "" : contentOf(opened) } }); // a suggestion taken over is itself an unsaved change
  };
  /** Switches between the simple form and the JSON editor. What was changed in one is carried into the other where it can be. */
  const switchEditor = (mode: EditMode) => {
    if (!edit) return;
    setError(null);
    if (mode === "json") {
      const { changed, error: problem } = changedFields();
      if (problem) { setError(problem); return; }
      // written anew even when nothing differs from the record: the JSON may still hold a value that was set back in the form
      change({ edit: { ...edit, mode, json: JSON.stringify(applyFields(rule.effective, changed), null, 2) } });
      return;
    }
    let record: unknown = null;
    try { record = JSON.parse(edit.json); } catch { /* handled below */ }
    const same = record && typeof record === "object" && !Array.isArray(record) ? editableFields(record as Record<string, unknown>, rule.context) : null;
    const values = same && Object.fromEntries(same.map((f) => [pathKey(f.path), f.kind === "boolean" ? (f.value as boolean) : String(f.value)]));
    const onlyValues = values && fields.every((f) => pathKey(f.path) in values) && same!.length === fields.length
      && JSON.stringify(applyFields(record as Record<string, unknown>, new Map(fields.map((f) => [pathKey(f.path), { path: f.path, value: f.value }])))) === JSON.stringify(rule.effective);
    if (!onlyValues) { setError("The Rule JSON has changes the simple form cannot show. Save them here, or cancel them first."); return; }
    change({ edit: { ...edit, mode, values } });
  };

  /** The values changed in the simple form, each with the JSON type of its own place. */
  const changedFields = (): { changed: Map<string, { path: Path; value: string | number | boolean }>; error?: string } => {
    const changed = new Map<string, { path: Path; value: string | number | boolean }>();
    for (const f of fields) {
      const at = pathKey(f.path);
      const parsed = parseField(f, edit?.values[at] ?? (f.kind === "boolean" ? (f.value as boolean) : String(f.value)));
      if (!parsed.ok) return { changed, error: parsed.error };
      if (parsed.value !== f.value) changed.set(at, { path: f.path, value: parsed.value });
    }
    return { changed };
  };

  const saveEdit = (accept = false) => {
    if (!edit) return;
    const why = reason.trim() || undefined;
    if (edit.mode === "json") {
      let parsed: unknown;
      try { parsed = JSON.parse(edit.json); } catch (e) { setError(`This is not valid JSON: ${e instanceof Error ? e.message : String(e)}`); return; }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) { setError("The rule must be a JSON object."); return; }
      void send(accept ? "accept" : "edit", { editedRule: parsed as Record<string, unknown>, reason: why });
      return;
    }
    // the simple form: each changed value is written back to its own place with its own JSON type; nothing else of the record changes
    const { changed, error: problem } = changedFields();
    if (problem) { setError(problem); return; }
    if (changed.size === 0) { setError("Nothing was changed."); return; }
    void send(accept ? "accept" : "edit", { editedRule: applyFields(rule.effective, changed), reason: why });
  };

  const setValue = (f: EditField, v: string | boolean) => change((w) => (w.edit ? { edit: { ...w.edit, values: { ...w.edit.values, [pathKey(f.path)]: v } } } : {}));

  /** 3.0 scope: everything a check cannot decide about it (as the backend counts it): accepting it needs a reason. */
  const scopeUncertainty = entry?.kind === "scope" ? scopeUncertaintyOf(entry) : [];

  return { api, rule, jobId, entry, issues, scopeUncertainty, form, reason, rejection, edit, fields, change, setValue, switchEditor, openForm, openEdit, cancel, saveEdit, send, busy, error, setError };
}

export type ReviewState = ReturnType<typeof useReviewActions>;

const OPEN_FINDING = new Set(["human_review", "potential_issue", "source_mismatch"]);

/** What a check cannot decide about a scope: unresolved exclusions or conditions and open findings. The backend refuses to
 *  accept such a scope without a reason, so uncertainty is never approved as if it were compliance. */
export function scopeUncertaintyOf(entry: RuleReviewEntry): string[] {
  const out: string[] = [];
  const unresolved = entry.unresolvedExclusions ?? [];
  if (unresolved.length) out.push(`exclusion${unresolved.length === 1 ? "" : "s"} ${unresolved.join(", ")} not expressed as logic`);
  if (entry.unresolvedCondition) out.push("its applicability condition partly not expressed as logic");
  const codes = [...new Set((entry.findings ?? []).filter((f) => OPEN_FINDING.has(f.category)).map((f) => f.code))].sort();
  if (codes.length) out.push(`open finding${codes.length === 1 ? "" : "s"}: ${codes.join(", ")}`);
  return out;
}

/** One line about the rule's current decision; null while nothing is known. */
export function reviewStateLine(entry: RuleReviewEntry | null): string | null {
  // Rule JSON 3.0: a decision made on content that changed since (the rule, or what it depends on) is not in force
  if (entry?.stale && entry.staleDecision && entry.staleDecision !== "pending") {
    return `Was ${entry.staleDecision} by ${entry.reviewer ?? "a reviewer"}${entry.at ? ` · ${when(entry.at)}` : ""} · the rule or what it depends on changed since: please review again`;
  }
  if (!entry || entry.state === "pending") return entry?.edited ? "Edited · not reviewed yet" : null;
  const verdict = entry.state === "accepted" ? "Accepted" : entry.rejection === "not_applicable" ? "Rejected: the exception does not apply" : "Rejected";
  const base = `${verdict} by ${entry.reviewer} · ${when(entry.at)}`;
  return entry.edited ? `${base} · edited` : base;
}

/** The events of the rule. Those of the extraction on screen decide its state; events of earlier extractions (a rule keeps its ID
 *  when it is extracted again) are history only and are listed apart, labelled as not applying to these rules. */
export function AuditTrail({ jobId, ruleId, extractionId, version }: { jobId: string; ruleId: string; extractionId: string | null; version: number }) {
  const key = `${jobId}\u001f${ruleId}`;
  const [loaded, setLoaded] = useState<{ key: string; events: RuleHistoryEvent[] } | null>(null);
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  useEffect(() => {
    let stale = false; // another rule was selected before the answer came: it is dropped
    getRuleHistory(jobId, ruleId).then(
      (events) => { if (!stale) { setLoaded({ key, events }); setError(null); } },
      (e) => { if (!stale) setError({ key, message: e instanceof Error ? e.message : String(e) }); },
    );
    return () => { stale = true; };
  }, [jobId, ruleId, key, version]);
  const events = loaded?.key === key ? loaded.events : null; // never the previous rule's events
  const failure = error?.key === key ? error.message : null;
  const current = events?.filter((ev) => ev.extractionId === extractionId) ?? [];
  const earlier = events?.filter((ev) => ev.extractionId !== extractionId) ?? [];
  return (
    <div className="rex-audit" aria-label="Audit trail">
      {!events && !failure && <p className="rex-note" role="status"><span className="spinner" aria-hidden="true" /> Loading the history…</p>}
      {failure && <p className="rex-note">{failure}</p>}
      {!failure && events && current.length === 0 && <p className="rex-note">No review events yet for these rules.</p>}
      {current.length > 0 && (
        <ol className="rex-audit-list" aria-label="Events of this extraction">
          {current.map((ev) => <AuditEvent key={ev.id} ev={ev} />)}
        </ol>
      )}
      {earlier.length > 0 && (
        <>
          <p className="rex-audit-earlier-h"><Icon name="info" size={14} />Earlier extractions: history only, not applied to these rules</p>
          <ol className="rex-audit-list rex-audit-earlier" aria-label="Events of earlier extractions (history only)">
            {earlier.map((ev) => <AuditEvent key={ev.id} ev={ev} earlier />)}
          </ol>
        </>
      )}
    </div>
  );
}

function AuditEvent({ ev, earlier = false }: { ev: RuleHistoryEvent; earlier?: boolean }) {
  return (
    <li className={earlier ? "earlier" : undefined}>
      <span className="rex-audit-when">{when(ev.at)}</span>
      <span>
        <strong>{ACTION_LABEL[ev.action]}</strong> by {ev.reviewer}{ev.reason ? ` — ${ev.reason}` : ""}
        {earlier && <span className="rex-audit-tag" title={`Extraction of ${extractionLabel(ev.extractionId)}`}>earlier extraction · {extractionLabel(ev.extractionId)}</span>}
      </span>
    </li>
  );
}
