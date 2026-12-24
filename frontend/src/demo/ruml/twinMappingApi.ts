// Client of the experimental mapping generator (backend/src/odos/validation/twin_mapping/router.py, /api/twin-mapping).
// Proposals and reviews of a document's rules are saved with the document by the backend; others live only in the browser.
import { HttpError, UnreachableError } from "../live";
import { RumlHttpError, appendRules, errorOf, type ExportPlan, type MappingIssue, type RuleCoverage, type RumlInputs, type SavedState } from "./rumlApi";

const API = "/api/twin-mapping";

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new UnreachableError();
  }
  if (!res.ok) throw await errorOf(res, "mapping");
  return res.json() as Promise<T>;
}

export interface SemanticState { state: "off" | "available" | "unavailable"; reason: string | null; recommended?: string; model: { key: string; repo: string; revision: string; licence: string } | null }
export interface TwinMappingStatus {
  generator: string; semantic: SemanticState;
  /** the optional language-model assistant: off unless the server operator enabled it */
  assistant?: { state: "off" | "available" | "unavailable"; reason: string };
}
export type AssistantChoice = "off" | "dry-run" | "on";

export type FactStatus = "proposed" | "ambiguous" | "unresolved" | "unsupported" | "not_in_twin" | "not_recorded" | "entity_unresolved";
export type EntityStatus = "proposed" | "ambiguous" | "unresolved" | "covered_by_subtypes";

/** an item value that is itself an aggregate over a list of the item (one level): the total of each route's segments */
export interface NestedItem { path: string[]; derive: string; item?: string[]; where?: { path: string[]; equals: unknown }[] }
export interface Candidate {
  id: string;
  kind: "direct" | "relational" | "derived";
  value: { path?: string[]; unit?: string; values?: Record<string, unknown>; derive?: string; item?: string[] | NestedItem;
    where?: { path: string[]; equals: unknown }[] };
  objectIds: string[];
  score: number;
  evidence: number;
  features: Record<string, number>;
  gates: Record<string, string>;
  instances: { filled: number; of: number; examples: unknown[] };
  unit?: { twin: string; source: string };
  byClass?: Record<string, { from: string[] }>;
  partial?: boolean;
  /** a reading the language-model assistant composed and the generator checked; never preselected */
  source?: "assistant";
  note?: string;
}

/** The assistant's advice on one open fact. It never changes the status or the preselection. */
export interface AssistantAdvice {
  answer: "candidate" | "compose" | "missing" | "unsure" | null;
  state: string;
  reason?: string;
  suggestion?: string;
  operation?: string;
  rejected?: string;
  model?: string;
}

export interface AssistantReport {
  model: string;
  sends: boolean;
  mode: "dry-run" | "model";
  settings: { maxUsd: number };
  pricesUsdPerMillionTokens: { input: number; output: number };
  usage: { requests: number; cacheHits: number; inputTokens: number; outputTokens: number; usd: number;
    estimatedInputTokens: number; estimatedOutputTokens: number; estimatedUsd: number; stopped: string | null };
  facts: { open: number; answered: number; suggested: number; invalid: number; missing: number; unsure: number; notAsked: number };
  requests: unknown[];
}

export interface FactProposal {
  status: FactStatus;
  reason: string;
  classes: string[];
  candidates: Candidate[];
  /** further candidates that pass every type, unit and path check, for the reviewer's search (not ranked as proposals) */
  moreCandidates?: Candidate[];
  candidateCount?: number;
  chosen: string | null;
  nearMisses: { path: string[]; evidence: number; gates: Record<string, string> }[];
  assistant?: AssistantAdvice;
}

export interface EntityProposal {
  status: EntityStatus;
  classes: string[];
  score: number | null;
  features: Record<string, number>;
  note: string | null;
  conflicts?: string[];
  alternatives: { classes: string[]; via: string; score: number; features: Record<string, number> }[];
  moreAlternatives?: { classes: string[]; via: string; score: number, features?: Record<string, number> }[];
  sharedWith?: string[];
  /** a reviewed ontology mapping preselected these classes; the entity still needs the user's confirmation */
  anchor?: EntityAnchor;
  partial?: boolean;
}

/** An ontology anchor: a person's review of a definition-to-ontology mapping, from the document's ontology mapping. */
export interface EntityAnchor {
  /** confirmed: verified against this twin schema (the reviewed ontology file); otherwise why it is only a hint */
  state: string;
  reuse?: string;
  relation?: string;
  termId?: string;
  coverage?: "full" | "partial";
  definitionId?: string;
  citation?: string;
  review?: { reviewer: string; decidedAt: string };
}

export interface FactNeed { entity: string; label: string; type: string; unit?: string; items?: string; rules: string[] }

export interface Proposal {
  format: "odos-mapping-proposal";
  mappingId: string;
  generator: string;
  coverage: Record<string, number>;
  entities: Record<string, EntityProposal>;
  facts: Record<string, FactProposal>;
  demand: { entities: Record<string, { label: string }>; facts: Record<string, FactNeed> };
  schemaDocuments: unknown[];
  configuration: { semanticModel: { key: string } | null; semanticNote: string | null;
    anchors?: { source?: "upload" | "document" | null; counts?: Record<string, number> } | null };
  inputs: { schemaInferred: boolean; schemaSource?: "upload" | "document-ontology" | "inferred";
    ruleSource?: { jobId: string | null; ruleSet: string; exportSha256?: string; coverage?: RuleCoverage } };
  checks?: { severity: string; where: string; message: string }[];
  timing: { totalSeconds: number };
  assistant?: AssistantReport;
}

export type TwinMapping = Record<string, unknown> & { id: string; mappingFormat: "odos-twin-mapping" };
/** `saved`: the proposal was saved with the document whose rules it was generated from */
export interface Generated { mapping: TwinMapping; proposal: Proposal; saved?: { proposalId: string } }

export type Decision =
  | { kind: "entity"; name: string; decision: "confirm" | "reject" }
  | { kind: "entity"; name: string; decision: "correct"; classes: string[]; sharedWith?: string[] }
  | { kind: "fact"; name: string; decision: "confirm" | "reject" | "missing" }
  | { kind: "fact"; name: string; decision: "choose"; candidate: string };

export interface Reviewed { mapping: TwinMapping; applied: number; issues: MappingIssue[]; coverage: Record<string, number>; saved?: { reviewId: string } }

/** A saved proposal of a document, exactly as generated, with its saved reviews (newest first). */
export interface SavedReviewRecord { id: string; savedAt: string; decisions: Decision[]; reviewer: string; date: string; reviewed: Reviewed }
export interface SavedGenerated extends Generated { saved: { proposalId: string } & SavedState; reviews: SavedReviewRecord[] }
export const getSavedProposal = (jobId: string, proposalId: string) =>
  call<SavedGenerated>(`/api/jobs/${encodeURIComponent(jobId)}/validation-workspace/proposals/${encodeURIComponent(proposalId)}`);

export interface ProposalInputs {
  rules: RumlInputs["rules"];
  twin: File;
  schema?: File | null;
  entityClasses?: Record<string, string[]>;
  /** the reviewer declared that classes chosen for several entities realise all of them */
  sharedClasses?: boolean;
  /** off (default), dry-run (estimate, send nothing) or on (ask the language-model assistant about the open facts) */
  assistant?: AssistantChoice;
  /** the document's own ontology (a TerminusDB schema) is the twin schema, instead of a schema file */
  useJobOntology?: boolean;
}

export const twinMappingStatus = (signal?: AbortSignal) => call<TwinMappingStatus>(`${API}/status`, { signal });

export function generateProposals(inputs: ProposalInputs): Promise<Generated> {
  const data = new FormData();
  appendRules(data, inputs.rules);
  data.append("twin", inputs.twin, inputs.twin.name);
  if (inputs.schema) data.append("twinSchema", inputs.schema, inputs.schema.name);
  else if (inputs.useJobOntology) data.append("useJobOntology", "true");
  if (inputs.entityClasses && Object.keys(inputs.entityClasses).length) data.append("entityClasses", JSON.stringify(inputs.entityClasses));
  if (inputs.sharedClasses) data.append("sharedClasses", "true");
  if (inputs.assistant && inputs.assistant !== "off") data.append("assistant", inputs.assistant);
  return call<Generated>(`${API}/proposals`, { method: "POST", body: data });
}

/** With `jobId` and `proposalId` (a saved proposal of that document) the review is saved with the document too. */
export const applyReview = (body: { mapping: TwinMapping; proposal: Proposal; decisions: Decision[]; reviewer: string; jobId?: string; proposalId?: string }) =>
  call<Reviewed>(`${API}/review`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

export const jsonFile = (data: unknown, name: string) => new File([JSON.stringify(data, null, 2)], name, { type: "application/json" });

/** Every class of the twin schema the proposal used (given or inferred), for searching beyond the proposed ones. */
export function schemaClasses(p: Proposal): { id: string; abstract: boolean; label: string }[] {
  const docs = (p.schemaDocuments ?? []) as Record<string, unknown>[];
  return docs.filter((d) => d["@type"] === "Class" && typeof d["@id"] === "string")
    .map((d) => {
      const doc = d["@documentation"] as { "@comment"?: string; "@label"?: string } | undefined;
      return { id: d["@id"] as string, abstract: "@abstract" in d, label: doc?.["@label"] ?? "" };
    })
    .sort((a, b) => a.id.localeCompare(b.id));
}

export interface Problem { message: string; code?: string; issues?: MappingIssue[]; exportPlan?: ExportPlan | null }

export function problemOf(e: unknown): Problem {
  if (e instanceof RumlHttpError) return { message: e.message, code: e.code, issues: e.issues, exportPlan: e.exportPlan };
  if (e instanceof HttpError) return { message: e.message };
  return { message: e instanceof Error ? e.message : String(e) };
}
