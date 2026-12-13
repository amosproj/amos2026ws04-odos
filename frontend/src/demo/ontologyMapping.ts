/** Types of the backend ontology mapping API (`/api/jobs/{id}/ontology-mapping`). The matching, the decisions and the
 *  exports all live in the backend (`odos.ontology_mapping`); the page only shows them and records decisions. */

export type OntologySource = "enterprise" | "industry";
export type Predicate = "skos:exactMatch" | "skos:closeMatch" | "skos:broadMatch" | "skos:narrowMatch" | "skos:relatedMatch";

export interface Evidence { stage: string; measure: string; score: number; subjectField?: string | null; objectField?: string | null; matched?: string | null; detail?: string | null }
export interface Candidate { objectId: string; rank: number; score: number; suggestedPredicate: Predicate; evidence: Evidence[] }
export interface TermRef { id: string; label: string }
export interface OntologyTermSummary {
  id: string; iri: string; curie: string | null; kind: string; label: string; description: string | null; synonyms: string[];
  parents: TermRef[]; owner: TermRef | null; range: TermRef | null; sourceKey: string | null;
}
export interface MappingDecision {
  definitionId: string; objectId: string | null; status: "accepted" | "rejected" | "unmappable"; predicate: Predicate | null;
  comment: string; reviewer: string; decidedAt: string; origin: "suggestion" | "manual"; score: number | null; carriedFrom: string | null;
  /** automatic: accepted by the matcher (unambiguous name match), not yet confirmed by a person */
  approval: "human" | "automatic";
  applies: boolean; notApplicableReason: string | null;
}
export interface DefinitionSummary {
  id: string; term: string; citationForm: string | null; aliases: string[]; text: string | null; citation: string | null;
  anchorElementId: string; pages: number[]; scope: { kind?: string; governsElementId?: string | null; status?: string; phrase?: string | null };
  uncertainty: string[]; category: string | null;
}
/** auto: accepted by the matcher · approved: confirmed by a person · review: candidates wait for a decision · unmatched: no candidate */
export type Lane = "auto" | "approved" | "review" | "unmatched" | "rejected" | "unmappable";
export interface MappingRow {
  definition: DefinitionSummary; lane: Lane; status: "accepted" | "rejected" | "pending" | "unmappable"; suggestionStatus: "candidates" | "no_match";
  /** Revision of this row's decisions; sent back with a decision so a concurrent change is refused, not overwritten. */
  revision: string;
  warnings: string[]; candidates: Candidate[]; decisions: MappingDecision[]; terms: Record<string, OntologyTermSummary>;
}
export interface OntologyInfo { id: string; title: string; version: string; format: string; filename: string; sha256: string; termCount: number; termKinds: Record<string, number>; warnings: string[] }
export interface MappingView {
  ontology: OntologyInfo | null; ontologySource?: OntologySource; definitionsCount?: number; mappingSetId?: string;
  matcher?: { version: string; semantic?: string | null } | null; generatedAt?: string; suggestionsStale?: boolean;
  counts?: Record<"accepted" | "rejected" | "pending" | "unmappable" | "noCandidates" | "applicable" | "auto" | "approved" | "review" | "unmatched", number>;
  rows?: MappingRow[]; predicates?: { id: Predicate; meaning: string }[];
}
export interface MappingDecisionRequest {
  definitionId: string; objectId: string | null; action: "accept" | "reject" | "unmappable" | "reset";
  predicate?: Predicate | null; comment?: string; reviewer?: string; expectedRevision?: string;
}
export interface MappingLlmContext {
  ontology: OntologyInfo | null; entries: unknown[]; applicableMappings?: number; definitionsWithMappings?: number;
  excluded?: Record<string, number>; definitionsState?: string;
}

export const PREDICATE_LABELS: Record<Predicate, string> = {
  "skos:exactMatch": "exact match",
  "skos:closeMatch": "close match",
  "skos:broadMatch": "broader ontology term",
  "skos:narrowMatch": "narrower ontology term",
  "skos:relatedMatch": "related",
};

export const LANE_LABELS: Record<Lane, string> = {
  auto: "Matched automatically", approved: "Approved", review: "Needs review", unmatched: "No candidate", rejected: "Rejected", unmappable: "No fitting term",
};
/** Where a lane is listed; review and unmatched first, because they are the ones that need a person. */
export const LANE_ORDER: Lane[] = ["review", "unmatched", "auto", "approved", "rejected", "unmappable"];

const WARNINGS: Record<string, string> = {
  several_candidates_score_alike: "Several candidates score almost the same: compare them before choosing.",
  several_candidates_score_alike_in_one_hierarchy: "Several candidates of one class hierarchy score almost the same: choose the level that fits the legal meaning.",
  property_name_shared_by_several_classes: "The same property name exists on several classes: check the owning class.",
  definition_ambiguous: "The extracted definition is marked ambiguous.",
  term_defined_more_than_once: "The document defines this term more than once.",
  definition_scope_limited: "The definition applies only within a limited scope of the document.",
  term_too_short_for_matching: "The term is too short for reliable name matching.",
};
/** A reviewer-facing sentence for a backend warning code (unknown codes are shown as they are). */
export function warningText(code: string): string {
  if (WARNINGS[code]) return WARNINGS[code];
  if (code.startsWith("definition_")) return `The extracted definition is marked: ${code.slice("definition_".length).replace(/_/g, " ")}.`;
  return code.replace(/_/g, " ");
}

const REASONS: Record<string, string> = {
  other_ontology_version: "made on another ontology version",
  ontology_term_changed: "the ontology term changed since the decision",
  definition_removed: "the definition is no longer in the document",
  definition_changed: "the legal definition changed since the decision",
};
export const notApplicableText = (reason: string | null) => (reason ? REASONS[reason] ?? reason.replace(/_/g, " ") : "");

/** One evidence item as a short line: stage, measure and score, and what matched. */
export function evidenceText(e: Evidence): string {
  const fields = e.subjectField || e.objectField ? ` (${e.subjectField ?? "definition"} → ${e.objectField ?? "term"})` : "";
  return `${e.stage} · ${e.measure.replace(/_/g, " ")} ${e.score.toFixed(2)}${fields}${e.matched ? `: “${e.matched}”` : ""}${e.detail ? ` — ${e.detail}` : ""}`;
}

export const termName = (t: OntologyTermSummary | undefined, id: string) =>
  t ? `${t.label}${t.owner ? ` (${t.owner.label})` : ""}` : id;
