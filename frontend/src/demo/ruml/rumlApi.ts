// Client of the optional, experimental RUML validation API (backend/src/odos/validation/ruml/router.py, /api/ruml).
// Independent of the SHACL preview: nothing here is used unless the RUML engine is selected on the validation step.
import { HttpError, UnreachableError } from "../live";
import type { ValidationFinding, ValidationReport } from "../RuleValidationResults";

const API = "/api/ruml";

/** An error answer of the RUML API with the backend's reasons (`issues`), e.g. why a mapping does not fit. */
export class RumlHttpError extends HttpError {
  issues: MappingIssue[];
  constructor(message: string, status: number, code: string | undefined, issues: MappingIssue[]) {
    super(message, status, code);
    this.name = "RumlHttpError";
    this.issues = issues;
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new UnreachableError();
  }
  if (!res.ok) {
    const body = await res.json().then((b: { detail?: unknown; code?: unknown; issues?: unknown }) => b, () => null);
    const detail = typeof body?.detail === "string" ? body.detail : `The RUML request failed (HTTP ${res.status}).`;
    const code = res.headers.get("X-ODOS-Error") ?? (typeof body?.code === "string" ? body.code : undefined);
    throw new RumlHttpError(detail, res.status, code ?? undefined, Array.isArray(body?.issues) ? body.issues as MappingIssue[] : []);
  }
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
}

/** Which rules of a document are validated: its approved rules (the default), or, only when chosen, its unreviewed drafts. */
export type RuleSetChoice = "approved" | "draft";

export interface ReviewCounts { approved: number; reviewed: number; draft: number; unrecorded: number }
/** Draft rules of a document: Rule Review's decisions (read only); absent when they could not be read. */
export interface ReviewDecisionCounts { accepted: number; rejected: number; pending: number }

export interface RunInputs {
  ruleSource: { kind: "job" | "upload"; ruleSet: RuleSetChoice | "upload"; review: ReviewCounts; decisions?: ReviewDecisionCounts;
    name: string; sha256: string;
    jobId: string | null; rules: number; document: string | null };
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
}

export interface NodeTrace { path: string; role: string; label: string; status: string; reason?: string | null; src: string[] }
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

export interface RumlRunResult { run: RumlRun; report: BackendReport; records: RumlRecord[]; rules: RuleOutcome[]; gaps?: GapReport | null }

/** The inputs of a check or a run: the rule source is a document's rules (approved or draft) or a Rule JSON file. */
export interface RumlInputs {
  rules: { jobId: string; ruleSet: RuleSetChoice } | { file: File };
  twin: File;
  mapping: File;
  schema?: File | null;
}

function form(inputs: RumlInputs): FormData {
  const data = new FormData();
  if ("jobId" in inputs.rules) { data.append("rulesJobId", inputs.rules.jobId); data.append("ruleSet", inputs.rules.ruleSet); }
  else data.append("rules", inputs.rules.file, inputs.rules.file.name);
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

/** The shared results page's report of a completed run: only what the engine and the pipeline produced. */
export function rumlReport(result: RumlRunResult): ValidationReport {
  return { schemaVersion: "1.0", source: "evaluator", engine: "ruml", twinName: result.report.twinName,
    ruleSourceName: result.report.ruleSourceName, findings: result.report.findings };
}

/** The record behind a finding (`ruml:<rule>:<object>`). */
export function recordOf(result: RumlRunResult, finding: ValidationFinding): RumlRecord | undefined {
  return result.records.find((r) => `ruml:${r.ruleId}:${r.objectId}` === finding.id);
}

/** A user-facing message of an API error, keeping the backend's own wording. */
export function rumlProblem(e: unknown): { message: string; code?: string; issues?: MappingIssue[] } {
  if (e instanceof RumlHttpError) return { message: e.message, code: e.code, issues: e.issues };
  if (e instanceof HttpError) return { message: e.message, code: e.code };
  return { message: e instanceof Error ? e.message : String(e) };
}
