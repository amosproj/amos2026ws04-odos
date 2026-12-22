import type { DocElement, DocumentModel } from "../types";
import { findNode, forPresentation, toJsonText } from "./excerpts.mjs";
import type { DefinitionsDocument, DefinitionsStatus } from "./definitions";
import type { MappingDecisionRequest, MappingLlmContext, MappingUpdate, MappingView, OntologySource, OntologyTermSummary } from "./ontologyMapping";
import type { DemoResult } from "./fixtures";
import { isRule3, isRuleSet3, srcElement } from "./rule3";

// Live mode: the uploaded PDF is processed by the ODOS backend (backend/src/odos/api.py, reached under /api through
// the Vite proxy). The result view reads the job's document model and Legal JSON 2.0.

export interface Job {
  id: string;
  filename: string;
  status: "queued" | "processing" | "completed" | "unsupported" | "failed" | "cancelled";
  stage: string | null;
  message: string | null;
  /** True while the backend is stopping an in-progress document processing run. */
  cancelRequested?: boolean;
  /** The backend keeps the job (database persistence, see Documentation/database-poc.md); absent from older backends. */
  persistent?: boolean;
  /** While queued: 1 = the document processed next. Absent from older backends. */
  queuePosition?: number | null;
}

/** What live mode keeps beside the DemoResult: the job (to delete it unless the backend keeps it) and the whole Legal
 *  JSON 2.0 document. */
export interface LiveData {
  jobId: string;
  persistent: boolean;
  legal: { title?: string | null; frontMatter: unknown[]; tableOfContents: unknown[]; structure: unknown[] };
  llmInputV1?: unknown | null;
  llmInputV2?: unknown | null;
  llmInputReport?: { characters?: Record<string, number>; applicability?: { policy?: string | null; removed?: unknown[] } } | null;
  ruleJson: unknown | null;
  ruleDownload: { href: string; name: string };
}

/** A document of the backend's database as listed by GET /api/documents: metadata only. */
export interface StoredDocument {
  id: string;
  filename: string;
  status: Job["status"];
  created_at: string;
  /** The Legal JSON's documentType (e.g. "de_legislation"). Not part of GET /api/documents yet: shown when present. */
  document_type?: string | null;
  /** While processing: the backend's stage; when it ended without a result: why. Absent from older backends. */
  stage?: string | null;
  message?: string | null;
  /** While queued: 1 = the document processed next. */
  queuePosition?: number | null;
}

/** User-facing wording for the stages the backend reports (Job.status / Job.stage) and the two the client adds itself
 *  ("uploading" before the job exists, "completed" once the backend has confirmed it and the results are loaded). */
export const STAGE_LABELS: Record<string, string> = {
  uploading: "Uploading document…",
  queued: "Waiting for processing to start…",
  processing: "Starting analysis…",
  extracting: "Analyzing document structure…",
  normalizing: "Preparing structured legal data…",
  completed: "Document processing complete. Opening results…",
  cancelling: "Stopping document processing…",
};

export const stageLabel = (stage: string) => STAGE_LABELS[stage] ?? "Processing document…";

/** Why a job ended without a result: "unsupported" (the structure was not recognized) or "failed". */
export class ProcessingError extends Error {
  kind: "unsupported" | "failed";
  constructor(message: string, kind: "unsupported" | "failed") {
    super(message);
    this.name = "ProcessingError";
    this.kind = kind;
  }
}

/** The user cancelled document processing before a result was produced. */
export class ProcessingCancelled extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ProcessingCancelled";
  }
}

/** An explanation when the file cannot be a PDF (the backend checks the content again), else null. */
export function pdfProblem(file: File): string | null {
  if (file.type !== "application/pdf" && !/\.pdf$/i.test(file.name)) return "Only PDF files can be processed. Please choose a .pdf file.";
  if (file.size === 0) return "This file is empty. Please choose another PDF.";
  return null;
}

const API = "/api";
const UNREACHABLE = "The ODOS backend is not reachable. Start it (see the README) and try again.";
/** An error answer without an explanation of its own. The proxy in front of the backend answers 502-504 or an empty 500 when
 *  the backend does not run; any other 5xx came from the backend itself, so it must not be called unreachable. */
const statusMessage = (status: number, empty: boolean) => ((status >= 502 && status <= 504) || (status >= 500 && empty) ? UNREACHABLE
  : status >= 500 ? `The ODOS backend reported an internal error (HTTP ${status}). Try again; if it keeps happening, check the backend log.`
    : `The request failed (HTTP ${status}).`);
/** The error of an answer that was not OK: the backend's own explanation and code when it sends them. */
async function errorOf(res: Response): Promise<HttpError> {
  const text = await res.text().catch(() => "");
  let body: { detail?: unknown; code?: unknown } | null = null;
  try { body = JSON.parse(text); } catch { /* not the backend's JSON */ }
  const code = res.headers.get("X-ODOS-Error") ?? (typeof body?.code === "string" ? body.code : undefined);
  return new HttpError(typeof body?.detail === "string" ? body.detail : statusMessage(res.status, !text.trim()), res.status, code);
}
export const pdfUrl = (job: string) => `${API}/jobs/${job}/pdf`;
export const fileUrl = (job: string, name: string, download = false) => `${API}/jobs/${job}/files/${name}${download ? "?download=true" : ""}`;

/** A backend answer that was not OK; `status` lets the caller tell e.g. "already running" (409) from a real failure. */
export class HttpError extends Error {
  status: number;
  /** The backend's stable reason (`X-ODOS-Error`), when it sends one. */
  code?: string;
  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "HttpError";
    this.status = status;
    this.code = code;
  }
}

/** The backend could not be reached at all (as opposed to answering with an error). */
export class UnreachableError extends Error {
  constructor() {
    super(UNREACHABLE);
    this.name = "UnreachableError";
  }
}

/** The backend did not answer, or answered with a server error: worth asking again, unlike a refusal (4xx). */
export const isOutage = (e: unknown) => e instanceof UnreachableError || (e instanceof HttpError && e.status >= 500);

async function request(url: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new UnreachableError();
  }
  if (!res.ok) throw await errorOf(res);
  return res;
}

const call = <T>(url: string, init?: RequestInit): Promise<T> => request(url, init).then((res) => res.json() as Promise<T>);

/** Like `call`, but an optional artifact the backend does not have (404) resolves to null. */
async function callOptional<T>(url: string): Promise<T | null> {
  let res: Response;
  try {
    res = await fetch(url);
  } catch {
    throw new UnreachableError();
  }
  if (res.status === 404) return null;
  if (!res.ok) throw await errorOf(res);
  return res.json() as Promise<T>;
}

export const deleteJob = (id: string) => fetch(`${API}/jobs/${id}`, { method: "DELETE" }).catch(() => undefined);

/** Asks the backend to stop document processing for this job. Returns the updated job. */
export const cancelJob = (id: string) => call<Job>(`${API}/jobs/${id}/cancel`, { method: "POST" });

/** The job's current state (status, stage, place in the queue). */
export const getJob = (id: string) => call<Job>(`${API}/jobs/${id}`);

/** Queues a failed or cancelled document again from the PDF the backend stored, under the same id. Throws an HttpError
 *  409 when the backend no longer has the PDF (without database persistence): the file must be uploaded again. */
export const retryJob = (id: string) => call<Job>(`${API}/jobs/${id}/retry`, { method: "POST" });

/** Uploads one PDF and returns its job as queued; processing runs on the backend, one document after another. Throws
 *  the backend's explanation when it refuses the file (not a PDF, too large, too many documents waiting). */
export function uploadPdf(file: File, signal?: AbortSignal): Promise<Job> {
  const form = new FormData();
  form.append("file", file);
  return call<Job>(`${API}/jobs`, { method: "POST", body: form, signal });
}

/** Frees a job the frontend is done with; a job the backend keeps (database persistence) stays stored. */
export function releaseJob(id: string, persistent = false): void {
  if (!persistent) void deleteJob(id);
}

/** Deletes one stored document with its files. Resolves only when the backend confirms; throws the backend's
 *  explanation otherwise (e.g. while the document is still being processed). */
export async function deleteStoredDocument(id: string): Promise<void> {
  await request(`${API}/jobs/${id}`, { method: "DELETE" });
}

/** Loads a completed, stored document for the result view without processing anything: its job (which must be
 *  completed), the document model and Legal JSON, and the original PDF. `localPdf`, the browser's own copy of an
 *  upload, stands in when the backend does not keep the PDF (no database). Throws an Error that says what is missing. */
export async function openStoredDocument(id: string, localPdf?: Blob): Promise<{ result: DemoResult; pdf: Blob }> {
  const job = await call<Job>(`${API}/jobs/${id}`);
  if (job.status === "queued" || job.status === "processing") throw new Error("This document is still being processed.");
  if (job.status !== "completed") throw new Error(job.message ?? "This document has no result to open.");
  const pdf = request(pdfUrl(id)).then((res) => res.blob(), (e: unknown) => {
    if (localPdf && e instanceof HttpError && e.status === 404) return localPdf;
    throw e;
  });
  const [result, blob] = await Promise.all([loadLiveResult(job), pdf]);
  return { result, pdf: blob };
}

/** The most recently stored documents, newest first; empty when the backend does not keep documents in its database. */
export const listDocuments = () => call<StoredDocument[]>(`${API}/documents`);

const JOB_POLL_FAILURES = 10; // consecutive failed polls (one a second) before processing is reported as lost

/** Uploads the PDF, polls its job until it ends and loads the results; `onStage` gets the current stage. The backend
 *  recognizes German or EU legislation itself. Throws an Error with the backend's explanation when the PDF is refused
 *  or the backend is unreachable, a ProcessingError when its type is not recognised or processing fails, and a
 *  ProcessingCancelled when the user aborted via `signal`. */
export async function processPdf(file: File, onStage: (stage: string) => void, signal?: AbortSignal): Promise<DemoResult> {
  onStage("uploading");
  let job = await uploadPdf(file);
  let cancellationRequested = false;
  let failures = 0;
  const requestCancel = async () => {
    if (!signal?.aborted || cancellationRequested) return;
    cancellationRequested = true;
    onStage("cancelling");
    await cancelJob(job.id).catch(() => undefined);
  };
  await requestCancel(); // aborted while the upload was still running: the job exists now, stop it at once
  while (job.status === "queued" || job.status === "processing") {
    onStage(cancellationRequested ? "cancelling" : (job.stage ?? job.status));
    await new Promise<void>((resolve) => {
      const timer = setTimeout(done, 1000);
      function done() { clearTimeout(timer); signal?.removeEventListener("abort", done); resolve(); }
      signal?.addEventListener("abort", done, { once: true }); // an abort sends the cancel request without waiting for the poll
    });
    await requestCancel();
    try {
      job = await getJob(job.id);
      failures = 0;
    } catch (e) {
      // the document goes on being processed on the server: a short interruption is no reason to give it up
      if (!isOutage(e) || ++failures > JOB_POLL_FAILURES) throw e;
    }
  }
  if (job.status === "cancelled") {
    releaseJob(job.id, job.persistent);
    throw new ProcessingCancelled(job.message ?? "Processing was cancelled.");
  }
  if (job.status !== "completed") {
    releaseJob(job.id, job.persistent);
    throw new ProcessingError(job.message ?? "The PDF could not be processed.", job.status === "unsupported" ? "unsupported" : "failed");
  }
  onStage("completed"); // the backend has confirmed completion; only the result files are still being loaded
  return loadLiveResult(job);
}

async function loadLiveResult(job: Job): Promise<DemoResult> {
  const [model, legal, ruleJson, llmInputV1, llmInputV2, llmInputReport] = await Promise.all([
    call<DocumentModel>(fileUrl(job.id, "document_model.json")),
    call<LiveData["legal"]>(fileUrl(job.id, "document.json")),
    callOptional<unknown>(fileUrl(job.id, "rules.json")),
    callOptional<unknown>(fileUrl(job.id, "llm_input_v1.json")),
    callOptional<unknown>(fileUrl(job.id, "llm_applicability_input_v2.json")),
    callOptional<LiveData["llmInputReport"]>(fileUrl(job.id, "llm_input_report.json")),
  ]);
  const stem = job.filename.replace(/\.pdf$/i, "");
  return {
    title: legal.title || model.metadata?.title || job.filename,
    filename: job.filename,
    model,
    json: toJsonText(forPresentation(legal)),
    download: { href: fileUrl(job.id, "document.json", true), name: `${stem}.legal.json` },
    live: {
      jobId: job.id,
      persistent: job.persistent ?? false,
      legal,
      ruleJson, llmInputV1, llmInputV2, llmInputReport,
      ruleDownload: { href: fileUrl(job.id, "rules.json", true), name: `${stem}.rules.json` },
    },
  };
}

// ── LLM rule extraction (Amazon Bedrock; POST/GET /api/jobs/{id}/rule-extraction, result = the job's rules.json) ──────

/** The backend's RuleExtraction (backend/src/odos/rule_extraction_jobs.py). Only `status` is guaranteed; the rest is
 *  what the backend reports for the run and is shown as given. */
export interface RuleExtractionStatus {
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  scope?: string[] | "document";
  maxModelCalls?: 1 | 3 | null;
  /** The Rule JSON version of the extraction ("3.0"); null in the status of an extraction from before 3.0. */
  ruleJsonVersion?: string | null;
  stopRequested?: boolean;
  requestedAt?: string;
  startedAt?: string | null;
  finishedAt?: string | null;
  /** preparing, then finding (the model request), then checking. Absent on older backends. */
  stage?: "preparing" | "finding" | "checking" | null;
  cancelRequested?: boolean;
  /** True once a model request was sent. Cancelling after that may still cost money. */
  externalRequestStarted?: boolean;
  message?: string | null;
  errorCode?: string | null;
  errorDetail?: Record<string, unknown>;
  modelId?: string | null;
  promptVersion?: string | null;
  counts?: Record<string, number>;
  rulesFile?: string | null;
}

export const RULE_STEPS = ["Preparing document", "Finding rules", "Checking results", "Ready for review"] as const;

/** Which rule step is current. -1 means stopping: no step is claimed as finished or in progress. */
export function ruleStep(status: RuleExtractionStatus): number {
  if (status.cancelRequested && (status.status === "queued" || status.status === "running")) return -1;
  if (status.stage === "checking") return 2;
  if (status.stage === "finding" || (status.status === "running" && status.stage !== "preparing")) return 1;
  if (status.status === "completed") return 3;
  return 0;
}

/** A real section count, or null. Never invents one. */
export function sectionProgress(status: RuleExtractionStatus): string | null {
  const raw = status as unknown as Record<string, unknown>;
  const completed = raw.progress && typeof raw.progress === "object"
    ? (raw.progress as Record<string, number>).completed : undefined;
  const total = raw.progress && typeof raw.progress === "object"
    ? (raw.progress as Record<string, number>).total : undefined;
  if (!Number.isInteger(completed) || !Number.isInteger(total) || total == null || completed == null) return null;
  if (total < 1 || completed < 0 || completed > total) return null;
  return `${completed} of ${total} sections`;
}

export const EXTRACTION_ERRORS: Record<string, string> = {
  not_configured: "Finding rules is not available right now.",
  bedrock_auth: "Finding rules could not sign in. Try again later.",
  bedrock_throttled: "The language service is busy. Try again later.",
  bedrock_timeout: "The language service did not answer in time.",
  bedrock_unavailable: "The language service is not available.",
  too_large: "This document is too long to process in one pass.",
  bedrock_request: "The language service rejected the request.",
  model_response: "No usable answer came back. Nothing was saved.",
  output_truncated: "The answer was too long to use. Nothing was saved.",
  malformed_output: "The answer could not be read. Nothing was saved.",
  invalid_scope: "The selected part of the document could not be used.",
  interrupted: "Finding rules was interrupted. You can try again.",
  internal: "Finding rules failed.",
  bedrock_error: "Finding rules failed.",
};

/** Plain wording for a failed extraction. The code stays available separately for the advanced details. */
export function friendlyExtractionMessage(message?: string | null, code?: string | null): string {
  if (code && code !== "cancelled" && EXTRACTION_ERRORS[code]) return EXTRACTION_ERRORS[code];
  const text = message?.trim() || "Finding rules failed.";
  return text.replace(/Amazon Bedrock/g, "the language service");
}

export const extractionActive = (s: RuleExtractionStatus | null | undefined) => s?.status === "queued" || s?.status === "running";

const ruleExtractionUrl = (job: string) => `${API}/jobs/${job}/rule-extraction`;

/** Starts a rule extraction of the whole document (a paid Amazon Bedrock call; the backend refuses a second one while one
 *  is queued or running with 409). Resolves with the queued status at once; the extraction runs on the server. */
export interface RuleExtractionPreview {
  inputView: string; modelId: string; chunks: number; readyChunks: number; blockedChunks: number;
  canStart: boolean; maxModelCalls: 1 | 3; maximumModelCalls: number;
  estimatedInitialInputTokens: number; maximumOutputTokens: number; outputTokensPerCall: number;
  estimateNote: string;
  articleIds?: string[] | null;
  availableArticles?: Array<{ id: string; type: string; number: string; title: string; eligible: boolean }>;
  sampleSeed?: number | null; selectedArticleIds?: string[];
  sampleArticles?: Array<{ id: string; type: string; number: string; title: string; group: number }>;
  sampleChunks?: 1 | 3 | null; protectedChunksSkipped?: number; preservedRules?: number; eligibleChunks?: number;
  ruleJsonVersion?: string;
  promptVersion?: string;
  /** Saved Rule JSON 2.0 rules (from before 3.0) that this run replaces: a copy is kept, their decisions stay with the old extraction. */
  replacedRules?: { ruleJsonVersion: string; rules: number } | null;
  /** The reviewed ontology mappings this run gives the model (null: no ontology for this document). */
  ontologyContext?: { applicableMappings: number; definitionsWithMappings: number; excluded: Record<string, number>; definitionsState?: string } | null;
  /** Mappings that an update made unusable until somebody checks them (null: none). */
  ontologyUpdate?: MappingUpdate | null;
}
const extractionBody = (maxModelCalls: 1 | 3, articleIds: string[] | null) => JSON.stringify({ maxModelCalls, articleIds });
export const previewRuleExtraction = (jobId: string, maxModelCalls: 1 | 3, articleIds: string[] | null = null) =>
  call<RuleExtractionPreview>(`${ruleExtractionUrl(jobId)}/preview`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: extractionBody(maxModelCalls, articleIds),
  });
export const startRuleExtraction = (jobId: string, maxModelCalls: 1 | 3 = 1, articleIds: string[] | null = null) =>
  call<RuleExtractionStatus>(ruleExtractionUrl(jobId), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: extractionBody(maxModelCalls, articleIds),
  });

export const stopRuleExtraction = (jobId: string) =>
  call<RuleExtractionStatus>(`${ruleExtractionUrl(jobId)}/stop`, { method: "POST" });

/** Asks the backend to stop this job's rule extraction. Does not affect any other job. */
export const cancelRuleExtraction = (jobId: string) => call<RuleExtractionStatus>(`${ruleExtractionUrl(jobId)}/cancel`, { method: "POST" });

/** The latest extraction of the job; null when none was ever started. */
export const getRuleExtraction = (jobId: string) => callOptional<RuleExtractionStatus>(ruleExtractionUrl(jobId));

/** The job's stored `rules.json`; null when it has none. Reading it never starts an extraction. */
export const loadRules = (jobId: string) => callOptional<unknown>(fileUrl(jobId, "rules.json"));

/** Why waiting for an extraction stopped without a final status. The extraction itself keeps running on the server. */
export class ExtractionWaitError extends Error {
  kind: "timeout" | "connection";
  constructor(kind: "timeout" | "connection", message: string) {
    super(message);
    this.name = "ExtractionWaitError";
    this.kind = kind;
  }
}

export const EXTRACTION_POLL_MS = 2000;
/** Longest wait of one watch: the backend allows up to 10 minutes per Bedrock attempt (and retries), so a long run is normal. */
export const EXTRACTION_TIMEOUT_MS = 30 * 60 * 1000;
const POLL_FAILURES = 3; // consecutive unreachable answers before the watch gives up (the extraction goes on)

/** Polls the extraction until it is completed or failed and returns that final status. `onStatus` gets every status seen.
 *  Throws ExtractionWaitError when `timeoutMs` passes or the backend stays unreachable; resolves with the last status
 *  and never throws when `signal` is aborted (the caller left the page). */
export async function watchRuleExtraction(jobId: string, onStatus: (s: RuleExtractionStatus) => void, opts: { signal?: AbortSignal; intervalMs?: number; timeoutMs?: number } = {}): Promise<RuleExtractionStatus | null> {
  const { signal, intervalMs = EXTRACTION_POLL_MS, timeoutMs = EXTRACTION_TIMEOUT_MS } = opts;
  const deadline = Date.now() + timeoutMs;
  let failures = 0;
  let last: RuleExtractionStatus | null = null;
  for (;;) {
    if (signal?.aborted) return last;
    try {
      const status = await getRuleExtraction(jobId);
      failures = 0;
      if (!status) throw new HttpError("No rule extraction was started for this job.", 404);
      if (signal?.aborted) return last;
      last = status;
      onStatus(status);
      if (!extractionActive(status)) return status;
    } catch (e) {
      if (!isOutage(e)) throw e; // a restarting backend is a pause, not an answer
      if (++failures >= POLL_FAILURES) throw new ExtractionWaitError("connection", "The connection to the ODOS backend was lost. The extraction may still be running on the server.");
    }
    if (Date.now() >= deadline) throw new ExtractionWaitError("timeout", "The extraction is taking longer than expected. It may still be running on the server.");
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}

// ── human review of the extracted rules (GET/POST /api/jobs/{id}/rule-reviews; decisions are events in PostgreSQL) ───────

export type HumanState = "pending" | "accepted" | "rejected";
export type ReviewAction = "accept" | "reject" | "edit" | "reset";

/** The review key of a Rule JSON 3.0 scope: scopes are reviewed through the same events as rules. */
export const SCOPE_PREFIX = "scope:";

/** The review entry of a rule or (3.0) a scope (`scope:<id>`). */
export function entryOf(data: RuleReviews, id: string): RuleReviewEntry | undefined {
  return id.startsWith(SCOPE_PREFIX) ? data.scopes?.[id] : data.rules[id];
}

/** The review state of one rule: the decision, whether its content was edited, and the edited record. The extracted
 *  record in `rules.json` never changes; `effectiveRule` is the reviewer's edit (null = the original is in force). */
export interface RuleReviewEntry {
  ruleSha256: string;
  state: HumanState;
  edited: boolean;
  /** Advisory result of ODOS's automated checks, not a decision. Only "flagged" and "unverified" exist so far. */
  verification: "flagged" | "unverified";
  lastEventId: number;
  reviewer: string | null;
  reason: string | null;
  at: string | null;
  effectiveRule: Record<string, unknown> | null;
  /** Whether the record in force is valid Rule JSON 3.0 within its rule set, and if not, why (`path: what is wrong`).
   *  Not a decision and not a check. */
  validity?: { valid: boolean; issues: string[] };
  /** The Rule JSON version of the rule set ("3.0"). */
  schemaVersion?: "3.0";
  /** 3.0: hash of the rule and everything its meaning depends on (facts, scopes, rules it names, derogations of it). */
  dependencySha256?: string;
  /** 3.0: the last decision was made on content that has changed since (its own, or what it depends on). It is kept in the
   *  history but not in force: `state` is then "pending" and `staleDecision` says what it was. */
  stale?: boolean;
  staleDecision?: HumanState | null;
  /** 3.0: who wrote the rule (`review.origin`). */
  origin?: "llm" | "migrated" | "handwritten" | null;
  /** 3.0: the validator's findings that ask for a person (never invalid_logic, which is in `validity`). `path` is a JSON
   *  pointer into the rule. */
  findings?: RuleFinding[];
  /** 3.0: the class of the rule from the checks of the effective rule set (after correction, merge and edits). Neither the
   *  review decision nor the model's confidence decides it, and "no_issues" is no compliance decision. */
  classification?: ReviewClass;
  /** 3.0: one reason per finding, with what it means for the reviewer (`concern`). */
  reasons?: ReviewReason[];
  /** 3.0 scopes only (review key `scope:<id>`): an entry for a scope of the rule set, reviewed like a rule. */
  kind?: "scope";
  /** 3.0 scopes: the 1-based numbers of the `unless` entries whose condition is `unresolved` (their content is not in the
   *  rule set, so the scope cannot say whether they apply). */
  unresolvedExclusions?: number[];
  /** 3.0 scopes: the scope's applicability (`when`) contains an `unresolved` condition. */
  unresolvedCondition?: boolean;
  /** 3.0 scopes: the rules this scope governs (whose applicability it decides). */
  affectedRules?: string[];
  /** 3.0: a semantic correction the extraction kept for the reviewer. It is not in force: the record stays as extracted with
   *  its findings until a person takes the suggestion over by an edit. */
  suggestion?: CorrectionSuggestion | null;
  /** 3.0: the rule is valid itself, but its meaning depends on these rules, which are not valid in the rule set (a
   *  definition of a fact it reads, a rule it refers to, a derogation that changes it). It cannot be exported until they
   *  are fixed. A review state, not a finding of this rule. */
  blockedByDependency?: string[];
  /** 3.0 (review state only): exported rules the export would lose if this rule were rejected as incorrectly extracted (for a
   *  derogation: the requirements it changes, since the exception still applies). */
  requiredBy?: string[];
  /** 3.0 (review state only, derogations): exported requirements that would be exported without this derogation if a reviewer
   *  decided that the exception does not apply. */
  exportedWithoutIt?: string[];
  /** What a rejection says (null unless rejected). `extraction_error`: the record is wrong (for a derogation, the exception still
   *  applies, so the requirements it changes are not exported without it). `not_applicable` (derogations only): a reviewer
   *  decided, with a reason, that the exception does not apply. */
  rejection?: Rejection | null;
}

export type Rejection = "extraction_error" | "not_applicable";

export interface CorrectionSuggestion {
  /** what the suggestion changes, in reviewer terms ("conditions", "subject", "requirement", …) */
  changes: string[];
  /** the problems the record was sent back for, and those the suggested record no longer has */
  problems: string[];
  resolves: string[];
  reason: string | null;
  /** the suggested record (its id is the record's own) */
  record: Record<string, unknown>;
  /** facts and entities only the suggestion declares; they are declared when an edit uses them */
  declarations: { entities?: Record<string, unknown>; facts?: Record<string, unknown> };
}

export interface RuleFinding {
  category: "human_review" | "potential_issue" | "source_mismatch" | "invalid_logic";
  code: string;
  message: string;
  path: string;
  element?: string | null;
}

export type ReviewClass = "no_issues" | "potential_issues" | "requires_judgement" | "invalid";
/** What a finding means: a possible defect of the extraction, something the text leaves to a person, an assumption of the
 *  model to confirm, content the extraction lacked, a provision outside the selection, or data outside the document. */
export type ReviewConcern = "potential_issue" | "judgement" | "assumption" | "missing_context" | "not_selected" | "external";
export interface ReviewReason extends RuleFinding {
  concern: ReviewConcern;
  /** Wording left open for want of a provision that another part of this extraction states: the rules of that part. */
  extractedBy?: string[];
}
/** Rules per class and findings per concern of the effective rule set. */
export interface ClassCounts { rules: Record<ReviewClass, number>; concerns: Record<ReviewConcern, number> }

/** The export plan, computed by the backend: the same computation the approved export makes, so what the page says will be
 *  exported is what is exported. The page never computes readiness itself. */
export interface ExportReadiness {
  accepted: number; invalid: number; blockedBy: string[];
  /** Every accepted rule can be exported as it is (no acknowledgement needed). */
  ready: boolean;
  /** 3.0: scopes (`scope:<id>`) that govern an accepted rule but are not accepted themselves. */
  blockedByScopes?: string[];
  /** none: nothing accepted; complete: every accepted rule is exported; partial: some are left out (the export needs the
   *  reviewer's confirmation of exactly this plan); blocked: nothing can be exported. Missing from an older backend. */
  status?: "none" | "complete" | "partial" | "blocked";
  needsAcknowledgement?: boolean;
  /** Identifies this plan: a partial export is made only with it, and refused (409) once the plan has changed. */
  planSha256?: string;
  /** The backend's summary ("50 of 52 accepted rules will be exported; 2 will not: …"). */
  message?: string;
  acceptedCount?: number;
  exportableCount?: number;
  exportable?: string[];
  excluded?: ExcludedRule[];
  /** Exported requirements whose derogation a reviewer decided does not apply: they are exported without it, and the export
   *  names the decision. A derogation rejected as incorrectly extracted is never left out this way. */
  omittedDerogations?: Array<{ rule: string; derogation: string; reason: string; reviewer?: string | null; justification?: string | null; decidedAt?: string | null }>;
  /** Exported derogations some of whose targets are not exported: they apply to the exported ones only. */
  projectedDerogations?: Array<{ derogation: string; exportedTargets: string[]; notExported: string[] }>;
  /** The identity the approved export will have (SHA-256 of its canonical JSON, the `X-ODOS-Rules-SHA256` of the download);
   *  null when nothing can be exported. Equal for every export of the same rules and review state. */
  exportSha256?: string | null;
  /** Set by the page after a decision until the backend's new plan is in: the plan shown may be out of date. */
  outdated?: boolean;
}

export interface ExcludedRule {
  id: string;
  reasons: Array<{ code: string; message: string; rule?: string; scope?: string; issues?: string[] }>;
  /** The rules or scopes (`scope:<id>`) it is ultimately waiting for. */
  rootCauses: string[];
}

export interface RuleReviews {
  extractionId: string;
  criteriaVersion: number;
  counts: { pending: number; accepted: number; rejected: number; edited: number; stale?: number };
  rules: Record<string, RuleReviewEntry>;
  /** The Rule JSON version of the rule set ("3.0"). */
  schemaVersion?: "3.0";
  /** 3.0: problems of the rule set as a whole (a declaration, a scope), not of one rule. */
  setIssues?: string[];
  /** 3.0: the review entries of the rule set's scopes, keyed `scope:<id>`. A scope decides where rules apply, so it is
   *  reviewed like a rule; the rules it governs are not exported while it is not accepted. */
  scopes?: Record<string, RuleReviewEntry>;
  scopeCounts?: { pending: number; accepted: number; rejected: number; stale: number; unresolvedExclusions: number };
  /** 3.0: rules per class and findings per concern, of the rule set in force (corrected, merged, edited). */
  classCounts?: ClassCounts;
  export?: ExportReadiness;
  /** Decisions of other extractions of this document: kept as history, never applied to these rules. */
  earlierExtractionEvents: number;
}

export interface RuleHistoryEvent {
  id: number;
  extractionId: string;
  action: ReviewAction;
  decision: HumanState;
  reviewer: string;
  reason: string | null;
  at: string;
  edited: boolean;
  ruleSha256: string;
  rejection?: Rejection | null;
}

export interface ReviewRequest {
  ruleId: string;
  extractionId: string;
  expectedRuleSha256: string;
  expectedLastEventId: number;
  action: ReviewAction;
  reviewer: string;
  reason?: string;
  editedRule?: Record<string, unknown>;
  /** Only with "reject"; the backend's default is extraction_error. */
  rejection?: Rejection;
}

const reviewsUrl = (job: string) => `${API}/jobs/${job}/rule-reviews`;

export const getRuleReviews = (jobId: string) => call<RuleReviews>(reviewsUrl(jobId));

/** Appends one review event; resolves with the rule's new entry. Throws an HttpError whose message is the backend's
 *  explanation (409: the rule or the rules changed meanwhile, 422: invalid edit or request, 503: storage unavailable). */
export const postRuleReview = (jobId: string, body: ReviewRequest) =>
  call<RuleReviewEntry>(reviewsUrl(jobId), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const getRuleHistory = (jobId: string, ruleId: string) => call<RuleHistoryEvent[]>(`${reviewsUrl(jobId)}/history?ruleId=${encodeURIComponent(ruleId)}`);

/** The accepted rules (`review.status: approved`) as a self-contained Rule JSON 3.0 rule set; rejected and pending rules are
 *  not in it. `acknowledge`: the `planSha256` of the export plan the reviewer confirmed, for an export that leaves out
 *  accepted rules (without it the backend refuses such an export). */
export const approvedExportUrl = (jobId: string, acknowledge?: string) =>
  `${reviewsUrl(jobId)}/approved-export?download=true${acknowledge ? `&acknowledgeExclusions=${encodeURIComponent(acknowledge)}` : ""}`;

/** The file name the backend proposes (`Content-Disposition`), or null. */
function dispositionName(header: string | null): string | null {
  const star = header?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (star) { try { return decodeURIComponent(star); } catch { /* fall through to the plain form */ } }
  return header?.match(/filename="?([^";]+)"?/i)?.[1] ?? null;
}

/** Fetches `url` and saves the answer as a file. A failed request (409, 503, backend down) throws with the backend's
 *  explanation and saves nothing: an error answer is never written to disk as if it were the file. */
async function saveFile(url: string, fallbackName: string): Promise<void> {
  const res = await request(url);
  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = dispositionName(res.headers.get("Content-Disposition")) ?? fallbackName;
  document.body.append(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(href), 1000);
}

export const downloadApprovedRules = (jobId: string, acknowledge?: string) =>
  saveFile(approvedExportUrl(jobId, acknowledge), acknowledge ? "approved.partial.rules.json" : "approved.rules.json");

// ── definitions (extracted by the backend from the current Legal JSON; Documentation/definitions-json.md) ─────────────

const definitionsUrl = (job: string) => `${API}/jobs/${job}/definitions`;

export const getDefinitionsStatus = (job: string, signal?: AbortSignal) => call<DefinitionsStatus>(`${definitionsUrl(job)}/status`, { signal });
/** The Definitions JSON of the current Legal JSON; the backend extracts it first when the stored one is not current. */
export const getDefinitions = (job: string, signal?: AbortSignal) => call<DefinitionsDocument>(definitionsUrl(job), { signal });
/** Extracts the definitions again (`force`: even when the stored ones are current). */
export const regenerateDefinitions = (job: string, force = false, signal?: AbortSignal) =>
  call<DefinitionsStatus>(`${definitionsUrl(job)}/regenerate${force ? "?force=true" : ""}`, { method: "POST", signal });
export const downloadDefinitions = (job: string, filename: string) =>
  saveFile(fileUrl(job, "definitions.json", true), `${filename.replace(/\.pdf$/i, "")}.definitions.json`);

// ── ontology mapping (deterministic backend suggestions + human review; Documentation/ontology-mapping.md) ──────────────

const mappingUrl = (job: string) => `${API}/jobs/${job}/ontology-mapping`;

/** Every definition of the document with its ranked ontology candidates and decisions (`ontology: null` without one). */
export const getOntologyMapping = (job: string, signal?: AbortSignal) => call<MappingView>(mappingUrl(job), { signal });
/** Uploads (or replaces with a new version) the document's ontology; decisions on unchanged terms are kept. */
export function uploadOntology(job: string, file: File, source: OntologySource, signal?: AbortSignal): Promise<MappingView> {
  const body = new FormData();
  body.append("file", file);
  body.append("source", source);
  return call<MappingView>(`${mappingUrl(job)}/ontology`, { method: "POST", body, signal });
}
/** The reviewer has read which mappings the update made `at` returned to review (a later notice stays); no decision changes. */
export const dismissOntologyMappingUpdate = (job: string, at: string) =>
  call<MappingView>(`${mappingUrl(job)}/dismiss-update?at=${encodeURIComponent(at)}`, { method: "POST" });
export const decideOntologyMapping = (job: string, decision: MappingDecisionRequest) =>
  call<MappingView>(`${mappingUrl(job)}/decisions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(decision) });
export const removeOntologyMapping = (job: string) => request(mappingUrl(job), { method: "DELETE" }).then(() => undefined);
export const searchOntologyTerms = (job: string, query: string, signal?: AbortSignal) =>
  call<OntologyTermSummary[]>(`${mappingUrl(job)}/terms?q=${encodeURIComponent(query)}&limit=25`, { signal });
/** What rule extraction will receive: the accepted mappings that apply, and why others are left out. */
export const getOntologyMappingLlmContext = (job: string, signal?: AbortSignal) => call<MappingLlmContext>(`${mappingUrl(job)}/llm-context`, { signal });
export const downloadOntologyMapping = (job: string, filename: string, kind: "json" | "sssom" | "sssom-candidates") => {
  const stem = filename.replace(/\.pdf$/i, "");
  if (kind === "json") return saveFile(`${mappingUrl(job)}/export.json?download=true`, `${stem}.ontology-mapping.json`);
  return saveFile(`${mappingUrl(job)}/export.sssom.tsv?download=true${kind === "sssom-candidates" ? "&candidates=true" : ""}`, `${stem}.sssom.tsv`);
};

/** The rules of a Rule JSON 3.0 rule set (`schemaVersion: "3.0"` at its root; its rules carry no version of their own).
 *  Anything else, a Rule JSON 2.0 file from before 3.0 included, has none. */
export function ruleEntries(data: unknown): Record<string, unknown>[] {
  return isRuleSet3(data) ? ((data as Record<string, unknown>).rules as unknown[]).filter(isRule3) : [];
}

/** The element IDs a rule cites (`src`). */
const citedElements = (rule: Record<string, unknown>): string[] =>
  (Array.isArray(rule.src) ? rule.src : [rule.src]).map(srcElement).filter((e): e is string => !!e);

/** Rule records map to any Legal JSON element through the stable element IDs of their sources. */
export function rulesForElement(data: unknown, elementId: string | null): Record<string, unknown>[] {
  if (!elementId) return [];
  return ruleEntries(data).filter((rule) => citedElements(rule).includes(elementId));
}

/** The selected element's Legal JSON node with `nativeType` shown as `germanType`; null when the element is not a node
 *  of the document (the caller then shows the whole document). */
export function nodeJson(live: LiveData, element: DocElement | null): string | null {
  const node = element && findNode([live.legal.structure, live.legal.frontMatter, live.legal.tableOfContents], element.id);
  return node ? toJsonText(forPresentation(node)) : null;
}


export interface StructureReviewEntry {
  status: "pending" | "accepted" | "rejected";
  editedText: string | null;
  comment: string;
  reviewer: string;
  at: string;
}
export interface StructureReviewState {
  sourceSha256: string;
  revision: number;
  textRevision: number;
  entries: Record<string, StructureReviewEntry>;
  counts: { pending: number; accepted: number; rejected: number };
  total: number;
  workingFile: string;
}
export type StructureAction = "accept" | "reject" | "edit" | "comment" | "reset";
export const getStructureReview = (job: string) => call<StructureReviewState>(`${API}/jobs/${job}/legal-structure-review`);
export const postStructureReview = (job: string, state: StructureReviewState, body: {
  elementId: string; action: StructureAction; reviewer: string; comment: string; text?: string;
}) => call<StructureReviewState>(`${API}/jobs/${job}/legal-structure-review`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ ...body, expectedRevision: state.revision, sourceSha256: state.sourceSha256 }),
});

// ── Digital Twin Compliance Validation (08C SHACL + LLM Advisory; POST /api/validation/run) ──────────────────────────

export interface ValidationRunResponse {
  validationId: string;
  status: "queued" | "processing" | "completed" | "failed" | "cancelled";
  progress?: string | null;
  cancelRequested?: boolean;
  twinName: string;
  ruleSourceName: string;
  error?: string | null;
  report?: import("./RuleValidationResults").ValidationReport | null;
}

export async function cancelValidationRun(validationId: string): Promise<ValidationRunResponse> {
  return call<ValidationRunResponse>(`${API}/validation/${encodeURIComponent(validationId)}/cancel`, {
    method: "POST",
  });
}

export async function runDigitalTwinValidation(
  twinFile: File,
  opts: {
    ruleFile?: File | null;
    jobId?: string | null;
    onStatus?: (status: string) => void;
    onStarted?: (validationId: string) => void;
  } = {},
): Promise<import("./RuleValidationResults").ValidationReport> {
  const form = new FormData();
  form.append("twin_file", twinFile);
  if (opts.ruleFile) form.append("rule_file", opts.ruleFile);
  if (opts.jobId) form.append("job_id", opts.jobId);

  let run = await call<ValidationRunResponse>(`${API}/validation/run`, { method: "POST", body: form });
  opts.onStarted?.(run.validationId);
  while (run.status === "queued" || run.status === "processing") {
    opts.onStatus?.(run.progress || run.status);
    await new Promise<void>((resolve) => setTimeout(resolve, 1200));
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 15000);
    try {
      run = await call<ValidationRunResponse>(`${API}/validation/${run.validationId}`, { signal: ctrl.signal });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") {
        throw new Error("Validation backend did not respond to status poll within 15s.");
      }
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }
  if (run.status === "cancelled") {
    throw new Error(run.error || "Validation cancelled by user.");
  }
  if (run.status === "failed" || !run.report) {
    throw new Error(run.error || "Digital Twin validation failed.");
  }
  return run.report;
}

export interface SavedValidationReportSummary {
  validationId: string;
  engine?: "shacl" | "ruml";
  jobId?: string | null;
  createdAt: string;
  twinName: string;
  ruleSourceName: string;
  summary?: import("./RuleValidationResults").ValidationSummary | null;
}

export interface SavedValidationReportEnvelope extends SavedValidationReportSummary {
  report: import("./RuleValidationResults").ValidationReport;
}

export async function listSavedValidationReports(): Promise<SavedValidationReportSummary[]> {
  return call<SavedValidationReportSummary[]>(`${API}/validation/reports`);
}

export async function getSavedValidationReport(
  validationId: string = "latest",
): Promise<SavedValidationReportEnvelope> {
  return call<SavedValidationReportEnvelope>(`${API}/validation/reports/${encodeURIComponent(validationId)}`);
}

export interface TwinExplorerRuleCheck {
  ruleId: string;
  title: string;
  citation?: string | null;
  status: "pass" | "fail";
  observed?: string | null;
  expected?: string | null;
  resultPath?: string | null;
  explanation: string;
}

export interface TwinExplorerEntity {
  iri: string;
  shortId: string;
  label: string;
  classLabel: string;
  status: "pass" | "fail" | "unchecked";
  properties: { key: string; value: string }[];
  ruleChecks: TwinExplorerRuleCheck[];
}

export interface TwinExplorerSnapshot {
  twinName: string;
  ruleSourceName: string;
  totalEntities: number;
  classes: { classLabel: string; count: number }[];
  checkedRules: { ruleId: string; title: string; citation?: string | null; passCount: number; failCount: number }[];
  entities: TwinExplorerEntity[];
}

export async function getSavedValidationExplorer(validationId: string): Promise<TwinExplorerSnapshot> {
  return call<TwinExplorerSnapshot>(`${API}/validation/reports/${encodeURIComponent(validationId)}/explorer`);
}

