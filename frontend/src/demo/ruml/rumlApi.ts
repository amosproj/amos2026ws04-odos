// Client of the optional, experimental RUML validation API (backend/src/odos/validation/ruml/router.py, /api/ruml).
// Independent of the SHACL preview: nothing here is used unless the RUML engine is selected on the validation step.
import { HttpError, UnreachableError } from "../live";
import type { ValidationFinding, ValidationReport } from "../RuleValidationResults";

const API = "/api/ruml";

/** The approved export's plan (Rule Review): which accepted rules it can export and which it leaves out, and why. */
export interface ExportPlan {
  status: string;
  planSha256: string;
  acceptedCount: number;
  exportableCount: number;
  excluded: { id: string; reasons: { code: string; message?: string }[]; rootCauses: string[] }[];
  message?: string | null;
}

/** An error answer of the RUML API with the backend's reasons (`issues`), e.g. why a mapping does not fit. A partial
 *  approved export (422 `approved_export_partial`) or a changed plan (409 `export_plan_changed`) carries the plan. */
export class RumlHttpError extends HttpError {
  issues: MappingIssue[];
  exportPlan: ExportPlan | null;
  constructor(message: string, status: number, code: string | undefined, issues: MappingIssue[], exportPlan: ExportPlan | null = null) {
    super(message, status, code);
    this.name = "RumlHttpError";
    this.issues = issues;
    this.exportPlan = exportPlan;
  }
}

/** The error of a failed answer, read from its body (shared by the RUML and the twin-mapping API). */
export async function errorOf(res: Response, what: string): Promise<RumlHttpError> {
  const body = await res.json().then((b: { detail?: unknown; code?: unknown; issues?: unknown; exportPlan?: unknown }) => b, () => null);
  const detail = typeof body?.detail === "string" ? body.detail : `The ${what} request failed (HTTP ${res.status}).`;
  const code = res.headers.get("X-ODOS-Error") ?? (typeof body?.code === "string" ? body.code : undefined);
  const plan = body?.exportPlan && typeof body.exportPlan === "object" ? body.exportPlan as ExportPlan : null;
  return new RumlHttpError(detail, res.status, code ?? undefined, Array.isArray(body?.issues) ? body.issues as MappingIssue[] : [], plan);
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new UnreachableError();
  }
  if (!res.ok) throw await errorOf(res, "RUML");
  return res.json() as Promise<T>;
}

export interface EngineProvenance {
  status: "verified" | "unverified";
  reason?: string | null;
  binarySha256: string;
  cliVersion?: string | null;
  cliSourceSha256?: string | null;
  cargoLockSha256?: string | null;
  engineCrate?: string | null;
  engineVersion?: string | null;
  engineChecksum?: string | null;
  rustc?: string | null;
  target?: string | null;
  toolchainImage?: string | null;
  toolchainImageDigest?: string | null;
}

export interface EngineState {
  /** disabled: no engine configured (standard ODOS); unavailable: configured but unusable; available: it can run. */
  state: "available" | "disabled" | "unavailable";
  reason: string | null;
  provenance: EngineProvenance | null;
}

export interface RumlApiStatus {
  experimental: boolean;
  engine: EngineState;
  converterVersion: string;
}

export interface MappingIssue { severity: "error" | "warning"; where: string; message: string }

export interface MappingSummary {
  id: string | null;
  name: string;
  sha256: string;
  confirmedFacts: number;
  /** fact / "evidence k" / "action k" -> why its value is withheld (open assumption, unconfirmed or unmapped) */
  unconfirmed: Record<string, string>;
  /** twin class -> entity whose class mapping is not confirmed */
  unconfirmedTypes: Record<string, string>;
  assumptions: Record<string, { status: string; risk: string; text: string }>;
  issues: MappingIssue[];
  /** entities whose class a person confirmed after an ontology anchor preselected it, with both reviews */
  anchoredEntities?: Record<string, { termId?: string; relation?: string; definitionId?: string; reviewer?: string; confirmedBy?: string; confirmedOn?: string }>;
  /** entities mapped to a narrower class: the objects outside it are not covered */
  partialEntities?: Record<string, string>;
}

/** Which rules of a document are validated: its approved rules (the default), or, only when chosen, its unreviewed drafts. */
export type RuleSetChoice = "approved" | "draft";

export interface ReviewCounts { approved: number; reviewed: number; draft: number; unrecorded: number }
/** Draft rules of a document: Rule Review's decisions (read only); absent when they could not be read. */
export interface ReviewDecisionCounts { accepted: number; rejected: number; pending: number }

/** Whether an approved export holds every accepted rule; a partial one names those it left out (they are not validated). */
export interface RuleCoverage {
  status: "complete" | "partial" | "unknown";
  acceptedRules?: number;
  exportedRules?: number;
  excludedRules?: { id: string; reasons: string[]; rootCauses: string[] }[];
  planSha256?: string;
  acknowledged?: boolean;
}

export interface RunInputs {
  ruleSource: { kind: "job" | "upload"; ruleSet: RuleSetChoice | "upload"; review: ReviewCounts; decisions?: ReviewDecisionCounts;
    name: string; sha256: string;
    jobId: string | null; rules: number; document: string | null;
    /** an approved export: its identity (X-ODOS-Rules-SHA256) and the coverage it declares */
    exportSha256?: string; coverage?: RuleCoverage };
  twin: { kind: string; name: string; sha256: string; objects: number };
  mapping: MappingSummary;
  schema: { name: string; sha256: string } | null;
}

/** The rules of a finished run by what happened to them; `evaluated` is what a conclusion may rest on. */
export interface RuleCounts { total: number; evaluated: number; notEvaluated: number; unmappedSubject: number; unconfirmedMapping: number; noTwinObjects: number; error: number }

export interface RumlRun {
  id: string;
  status: "queued" | "running" | "completed" | "failed";
  experimental: boolean;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  progress: { done: number; total: number; currentRule: string | null };
  inputs: RunInputs;
  clock: string | null;
  engine: EngineProvenance | null;
  converterVersion: string;
  error: { code: string; message: string } | null;
  counts: Record<string, number> | null;
  rules?: RuleCounts | null;
  /** inconclusive: no rule was evaluated, so the run says nothing about compliance */
  conclusion?: "conclusive" | "inconclusive" | null;
  conclusionReason?: string | null;
  /** a partial approved export: the accepted rules it left out were not validated */
  coverageNote?: string | null;
  /** a run of a document's rules: whether its result was saved with the document (absent for uploaded rules) */
  saved?: boolean | null;
  saveError?: string | null;
}

export interface NodeTrace { path: string; role: string; label: string; status: string; reason?: string | null; src: string[];
  expression?: string | null; /** AND / OR / NOT_AND / NOT_OR of an operator node; absent for a leaf */ operator?: string | null }

/** A value a leaf read or computed for this object (backend explain.py). `source` engine: computed by the RUML engine in a
 *  separate explain request (never used for the status); rule: a constant of the rule; none: not available. `value` null
 *  with source engine: the engine could not compute it (missing input). */
export interface TermValue { id: string; label: string; kind: string; source: "engine" | "rule" | "none"; value: string | null;
  approximate?: boolean; unit: string | null }
export interface LeafExplanation { path: string; terms: string[]; comparisons: { op: string; left: string; right: string }[] }
/** An input as the engine received it, with the datapoint's name and, for a quantity, its readable value. */
export interface InputValue { name: string; fact: string | null; kind: string; value?: unknown; approximate?: boolean; unit?: string | null; items?: number }
export interface InputIssue { source: "binding" | "engine"; datapoint?: string | null; fact?: string | null; code?: string | null; message: string }

export interface RumlRecord {
  ruleId: string;
  objectId: string;
  twinType: string | null;
  entity: string | null;
  status: string;
  validationStatus: ValidationFinding["status"] | null;
  decidingNodePath: string | null;
  explanation: string;
  src: string[];
  ruleSha256: string;
  rumlDocumentId: string | null;
  rumlDocumentSha256: string | null;
  evaluationId: string | null;
  nodes: NodeTrace[];
  inputs: Record<string, unknown>;
  inputEvidence: Record<string, unknown>;
  inputIssues: InputIssue[];
  unsupported: { pointer: string; construct: string; reason: string }[];
  engineResponseSha256: string | null;
  converterVersion: string;
  mappingId: string | null;
  mappingSha256: string | null;
  engine: EngineProvenance | null;
  // explanation (absent in results of older runs)
  objectName?: string | null;
  inputValues?: Record<string, InputValue>;
  terms?: Record<string, TermValue>;
  leaves?: LeafExplanation[];
  explainResponseSha256?: string | null;
  explainNote?: string | null;
}

export interface RuleOutcome {
  ruleId: string;
  text: string | null;
  src: string[];
  outcome: "evaluated" | "not_evaluated" | "unmapped_subject" | "unconfirmed_mapping" | "no_twin_objects" | "error";
  reviewStatus?: string | null;
  reviewDecision?: "accepted" | "rejected" | "pending" | null;
  notes?: string[];
  records: number;
  unsupported: { pointer: string; construct: string; reason: string }[];
  error: { code: string; message: string } | null;
}

/** The backend's shared report (odos.validation.shared.models.ValidationReport). */
interface BackendReport {
  twinName: string;
  ruleSourceName: string;
  summary: Record<string, number>;
  findings: ValidationFinding[];
}

/** One fact, entity, rule or construct of the Data Gap Report with the rules and twin objects it affects. */
export interface GapItem { key: string; kind: string; reason: string | null; status: string | null; rules: string[]; objects: number; examples: string[] }
export interface GapCategory { id: string; title: string; description: string; items: GapItem[]; count: number; rules: number; objects: number }
export interface GapReport { note: string; categories: GapCategory[] }

export interface RumlRunResult { run: RumlRun; report: BackendReport; records: RumlRecord[]; rules: RuleOutcome[]; gaps?: GapReport | null;
  /** set when the result was opened from the document's saved results: when it was saved and whether it is still current */
  saved?: SavedState }

// ── the document's saved validation workspace (backend odos/validation/workspace.py) ──

/** Why a saved result no longer matches what the document would use now (`what`: rules, twin, mapping, schema, …). */
export interface SavedChange { what: string; text: string; was?: unknown; now?: unknown }
export interface SavedState { savedAt: string; current: boolean; changes: SavedChange[]; fingerprint?: Record<string, unknown> }
export interface SavedInput { sha256: string; name: string; bytes: number; savedAt: string; origin: string }
export interface SavedRun extends SavedState {
  id: string;
  summary: { counts: Record<string, number> | null; rules: RuleCounts | null; conclusion: string | null; findings: number; finishedAt: string | null;
    twinName: string | null; mappingName: string | null; mappingId: string | null; schemaName: string | null; ruleSource: string | null };
}
export interface SavedProposal extends SavedState {
  id: string; reviews: string[];
  summary: { coverage: Record<string, number> | null; entities: number; facts: number; step: string; twinName: string | null; assistantUsd?: number | null };
}
export interface SavedReview { id: string; proposalId: string; savedAt: string;
  summary: { reviewer: string; date: string; decisions: number; byDecision: Record<string, number>; coverage: Record<string, number> | null; errors: number } }
export interface ValidationWorkspace {
  jobId: string;
  inputs: Partial<Record<"twin" | "schema" | "mapping", SavedInput | null>>;
  runs: SavedRun[]; proposals: SavedProposal[]; reviews: SavedReview[];
}

const workspace = (jobId: string) => `/api/jobs/${encodeURIComponent(jobId)}/validation-workspace`;
export const getValidationWorkspace = (jobId: string) => call<ValidationWorkspace>(workspace(jobId));
export const getSavedRun = (jobId: string, runId: string) => call<RumlRunResult>(`${workspace(jobId)}/runs/${encodeURIComponent(runId)}`);
/** A saved input file (twin, schema, mapping), byte for byte as it was received, as a File again. */
export async function savedFile(jobId: string, input: SavedInput): Promise<File> {
  let res: Response;
  try { res = await fetch(`${workspace(jobId)}/files/${input.sha256}`); } catch { throw new UnreachableError(); }
  if (!res.ok) throw await errorOf(res, "saved file");
  return new File([await res.blob()], input.name, { type: "application/json" });
}

/** The inputs of a check or a run: the rule source is a document's rules (approved or draft) or a Rule JSON file. */
export interface RumlInputs {
  /** acknowledge: the planSha256 of a partial approved export the user confirmed (never set without the user) */
  rules: { jobId: string; ruleSet: RuleSetChoice; acknowledge?: string | null } | { file: File };
  twin: File;
  mapping: File;
  schema?: File | null;
}

/** The rule source as form fields (shared with the twin-mapping API). */
export function appendRules(data: FormData, rules: RumlInputs["rules"]) {
  if ("jobId" in rules) {
    data.append("rulesJobId", rules.jobId); data.append("ruleSet", rules.ruleSet);
    if (rules.ruleSet === "approved" && rules.acknowledge) data.append("acknowledgeExclusions", rules.acknowledge);
  } else data.append("rules", rules.file, rules.file.name);
}

function form(inputs: RumlInputs): FormData {
  const data = new FormData();
  appendRules(data, inputs.rules);
  data.append("twin", inputs.twin, inputs.twin.name);
  data.append("mapping", inputs.mapping, inputs.mapping.name);
  if (inputs.schema) data.append("twinSchema", inputs.schema, inputs.schema.name);
  return data;
}

export const rumlStatus = () => call<RumlApiStatus>(`${API}/status`);
export const checkRumlInputs = (inputs: RumlInputs) => call<RunInputs>(`${API}/check`, { method: "POST", body: form(inputs) });
export const startRumlValidation = (inputs: RumlInputs) => call<RumlRun>(`${API}/validations`, { method: "POST", body: form(inputs) });
export const getRumlRun = (id: string) => call<RumlRun>(`${API}/validations/${id}`);
export const getRumlResult = (id: string) => call<RumlRunResult>(`${API}/validations/${id}/result`);

export const RUML_POLL_MS = 1000;

/** Polls a run until it has finished; `onRun` sees every state. Resolves with the finished run. */
export async function watchRumlRun(id: string, onRun: (run: RumlRun) => void, opts: { signal?: AbortSignal; intervalMs?: number } = {}): Promise<RumlRun> {
  for (;;) {
    if (opts.signal?.aborted) throw new DOMException("aborted", "AbortError");
    const run = await getRumlRun(id);
    onRun(run);
    if (run.status === "completed" || run.status === "failed") return run;
    await new Promise((resolve) => setTimeout(resolve, opts.intervalMs ?? RUML_POLL_MS));
  }
}

/** Results saved by earlier versions cut a finding's title after 160 characters, in the middle of the rule text; the whole text is
 *  in `expected`. */
const wholeTitle = (f: ValidationFinding): ValidationFinding => (f.title.length === 160 && f.expected && f.expected.length > 160 && f.expected.startsWith(f.title) ? { ...f, title: f.expected } : f);

/** The shared results page's report of a completed run: only what the engine and the pipeline produced. */
export function rumlReport(result: RumlRunResult): ValidationReport {
  return { schemaVersion: "1.0", source: "evaluator", engine: "ruml", twinName: result.report.twinName,
    ruleSourceName: result.report.ruleSourceName, findings: result.report.findings.map(wholeTitle) };
}

/** The record behind a finding (`ruml:<rule>:<object>`). */
export function recordOf(result: RumlRunResult, finding: ValidationFinding): RumlRecord | undefined {
  return result.records.find((r) => `ruml:${r.ruleId}:${r.objectId}` === finding.id);
}

/** A user-facing message of an API error, keeping the backend's own wording. */
export function rumlProblem(e: unknown): { message: string; code?: string; issues?: MappingIssue[]; exportPlan?: ExportPlan | null } {
  if (e instanceof RumlHttpError) return { message: e.message, code: e.code, issues: e.issues, exportPlan: e.exportPlan };
  if (e instanceof HttpError) return { message: e.message, code: e.code };
  return { message: e instanceof Error ? e.message : String(e) };
}
