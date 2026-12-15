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

/** Reviewer-facing names of the SKOS relations. Direction: the legal term is the subject, the ontology term the object
 *  (`skos:broadMatch` = the ontology term is broader than the legal term). The raw predicate stays in the advanced details. */
export const PREDICATE_LABELS: Record<Predicate, string> = {
  "skos:exactMatch": "Equivalent meaning",
  "skos:closeMatch": "Similar meaning",
  "skos:broadMatch": "Ontology term is broader",
  "skos:narrowMatch": "Ontology term is narrower",
  "skos:relatedMatch": "Related meaning",
};
export const PREDICATE_HINTS: Record<Predicate, string> = {
  "skos:exactMatch": "The legal term and the ontology term are interchangeable.",
  "skos:closeMatch": "Similar meaning, but not interchangeable in every context.",
  "skos:broadMatch": "The ontology term covers more than the legal term.",
  "skos:narrowMatch": "The ontology term covers less than the legal term.",
  "skos:relatedMatch": "Associated, but neither the same nor broader or narrower.",
};

export const LANE_LABELS: Record<Lane, string> = {
  auto: "Auto-matched", approved: "Approved", review: "Needs review", unmatched: "No match found", rejected: "Rejected", unmappable: "No fitting term",
};
/** Where a lane is listed; review and unmatched first, because they are the ones that need a person. */
export const LANE_ORDER: Lane[] = ["review", "unmatched", "auto", "approved", "rejected", "unmappable"];

/** How close a suggestion is, in words. The score is a similarity, never a probability, so no percentage is shown. */
export type MatchQuality = "strong" | "moderate" | "weak";
export function matchQuality(score: number): { level: MatchQuality; label: string } {
  if (score >= 0.9) return { level: "strong", label: "Strong match" };
  if (score >= 0.7) return { level: "moderate", label: "Possible match" };
  return { level: "weak", label: "Weak match" };
}
export const MATCH_QUALITY_HINT = "Based on how similar the names and descriptions are. It is a similarity, not a probability or a confidence.";

const WARNINGS: Record<string, string> = {
  several_candidates_score_alike: "Several candidates score almost the same: compare them before choosing.",
  several_candidates_score_alike_in_one_hierarchy: "Several candidates of one class hierarchy score almost the same: choose the level that fits the legal meaning.",
  property_name_shared_by_several_classes: "The same property name exists on several classes: check the owning class.",
  definition_ambiguous: "The extracted definition is marked ambiguous.",
  term_defined_more_than_once: "The document defines this term more than once.",
  definition_scope_limited: "The definition applies only within a limited scope of the document.",
  term_too_short_for_matching: "The term is too short for reliable name matching.",
  definition_scope_default: "The scope of this definition was inferred automatically.",
  definition_deeming: "The text deems something to be this term rather than defining it.",
  definition_extension: "The text extends or amends a definition given elsewhere.",
  definition_external_definition: "The definition is given in another document.",
  definition_duplicate_term: "The document defines this term more than once.",
  definition_ambiguous_term: "The term can be read in more than one way.",
  definition_missing_definition_text: "No definition text was found for this term.",
};

/** Plain-language form of a definition uncertainty flag (the raw flag stays in the advanced details). */
const UNCERTAINTY: Record<string, string> = {
  scope_default: "The scope of this definition was inferred automatically.",
  spans_pages: "The definition continues over several pages.",
  abbreviation: "The term is an abbreviation.",
  duplicate_term: "The document defines this term more than once.",
  deeming: "The text deems something to be this term rather than defining it.",
  extension: "The text extends or amends a definition given elsewhere.",
  missing_definition_text: "No definition text was found.",
  ambiguous_term: "The term can be read in more than one way.",
  external_definition: "The definition is given in another document.",
};
export const uncertaintyText = (code: string) => UNCERTAINTY[code] ?? code.replace(/_/g, " ");

/** Where a definition applies, in a sentence. */
export function scopeText(scope: DefinitionSummary["scope"]): string {
  const where = !scope.kind || scope.kind === "document" ? "the whole document" : scope.kind.replace(/_/g, " ");
  const how = scope.status === "inferred" ? " (inferred automatically)" : scope.status === "unresolved" ? " (not clearly stated)" : "";
  return `Applies to ${where}${how}${scope.phrase ? `: “${scope.phrase}”` : ""}`;
}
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
