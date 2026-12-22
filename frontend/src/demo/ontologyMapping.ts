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
  /** Why the last update returned this definition to the reviewer (a reason code), else null. */
  returned?: string | null;
}
/** A mapping that the last update of the document, of the ontology or of ODOS made unusable until somebody looks at it. */
export interface MappingAttention {
  definitionId: string; term: string | null; objectId: string | null; objectLabel: string | null;
  status: MappingDecision["status"]; approval: MappingDecision["approval"]; reason: string;
}
export interface MappingUpdate { at: string; causes: string[]; attention: MappingAttention[] }
export interface OntologyInfo { id: string; title: string; version: string; format: string; filename: string; sha256: string; termCount: number; termKinds: Record<string, number>; warnings: string[] }
export interface MappingView {
  ontology: OntologyInfo | null; ontologySource?: OntologySource; definitionsCount?: number; mappingSetId?: string;
  matcher?: { version: string; semantic?: string | null } | null; generatedAt?: string;
  counts?: Record<"accepted" | "rejected" | "pending" | "unmappable" | "noCandidates" | "applicable" | "auto" | "approved" | "review" | "unmatched", number>;
  update?: MappingUpdate | null;
  /** Set when the ontology says nothing in the language of the document, so that names can hardly be found. */
  languageGap?: { document: string; ontology: string[] } | null;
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
export function matchQuality(score: number, doubted = false): { level: MatchQuality; label: string } {
  if (score >= 0.9 && !doubted) return { level: "strong", label: "Strong match" };
  if (score >= 0.7) return { level: "moderate", label: "Possible match" };
  return { level: "weak", label: "Weak match" };
}
export const MATCH_QUALITY_HINT = "Based on how similar the names and descriptions are. It is a similarity, not a probability or a confidence.";

const WARNINGS: Record<string, string> = {
  several_candidates_score_alike: "Several candidates score almost the same: compare them before choosing.",
  several_candidates_score_alike_in_one_hierarchy: "Several candidates of one class hierarchy score almost the same: choose the level that fits the legal meaning.",
  property_name_shared_by_several_classes: "The same property name exists on several classes: check the owning class.",
  another_term_fits_the_definition_better: "Another ontology term fits the text of the definition better: the same name may mean something else here.",
  same_name_has_another_meaning: "An ontology term with the same name is listed lower: its description does not fit this definition.",
  description_contradicts_definition: "The ontology description contradicts the definition: the same name may mean something else here.",
  description_does_not_support_the_name: "Same name, but the ontology description shares no word with the definition: check that both mean the same.",
  names_differ_in_their_ending: "The names differ in their ending and may be different words, like “Verbrauch” and “Verbraucher”: check the meaning.",
  meaning_not_confirmed: "The names are the same, but nothing else shows that both mean the same: check the meaning.",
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

const MEANING_IN_DOUBT = ["another_term_fits_the_definition_better", "description_contradicts_definition", "description_does_not_support_the_name",
  "names_differ_in_their_ending", "meaning_not_confirmed"];
/** Warnings that compare the first candidate with the definition: they say nothing about another term the reviewer looks at. */
const ABOUT_FIRST_CANDIDATE = new Set(["several_candidates_score_alike", "several_candidates_score_alike_in_one_hierarchy", "property_name_shared_by_several_classes",
  "same_name_has_another_meaning", ...MEANING_IN_DOUBT]);
/** Equal names are no strong match while a warning says that the meaning may differ. */
export const meaningInDoubt = (row: Pick<MappingRow, "warnings" | "candidates">, objectId: string) =>
  objectId === row.candidates[0]?.objectId && row.warnings.some(w => MEANING_IN_DOUBT.includes(w));
/** The points to check for a definition and the term the reviewer looks at, each said once: different codes can mean the same. */
export function pointsToCheck(row: Pick<MappingRow, "warnings" | "candidates"> & { definition: Pick<DefinitionSummary, "uncertainty"> }, objectId: string | null): string[] {
  const first = objectId === null || objectId === row.candidates[0]?.objectId;
  const warnings = row.warnings.filter(w => first || !ABOUT_FIRST_CANDIDATE.has(w));
  const flags = row.definition.uncertainty.filter(u => !row.warnings.includes(`definition_${u}`)); // a warning already says what its flag says
  return [...new Set([...warnings.map(warningText), ...flags.map(uncertaintyText)])];
}

const REASONS: Record<string, string> = {
  automatic_match_withdrawn: "the automatic match does not meet the current criteria",
  other_ontology_version: "made on another ontology version",
  ontology_term_changed: "the ontology term changed since the decision",
  definition_removed: "the definition is no longer in the document",
  definition_changed: "the legal definition changed since the decision",
};
export const notApplicableText = (reason: string | null) => (reason ? REASONS[reason] ?? reason.replace(/_/g, " ") : "");

const DECISION_WORDS: Record<MappingDecision["status"], string> = { accepted: "approved", rejected: "rejected", unmappable: "no matching term" };
/** One mapping of an update notice: "Gebäude → Building (approved): the legal definition changed since the decision". */
export const attentionText = (a: MappingAttention) => `${a.term ?? "A removed definition"}${a.status === "unmappable" ? "" : ` → ${a.objectLabel ?? "a removed ontology term"}`} `
  + `(${a.approval === "automatic" ? "matched automatically" : DECISION_WORDS[a.status]}): ${notApplicableText(a.reason)}`;

const CAUSES: Record<string, string> = {
  legal_text: "The legal text changed", definition_extractor: "ODOS now reads definitions more precisely", matcher: "ODOS now checks matches more strictly",
  ontology: "A new version of the ontology was uploaded",
};
export const updateCauses = (causes: string[]) => causes.map(c => CAUSES[c]).filter(Boolean)
  .map((text, i, all) => (i ? (all[i - 1].startsWith("ODOS now ") ? text.replace(/^ODOS now /, "") : text).replace(/^The /, "the ").replace(/^A /, "a ") : text)).join(" and ");

const LANGUAGES: Record<string, string> = { de: "German", en: "English", fr: "French", it: "Italian", es: "Spanish", nl: "Dutch", pl: "Polish" };
export const languageName = (code: string) => LANGUAGES[code] ?? code;

const EXCLUDED: Record<string, string> = {
  rejected: "rejected", unmappable: "without a matching term", definitions_not_current: "not usable while the definitions are not up to date",
};
/** Why decisions do not reach rule extraction, with how many: "2 rejected · 1 to check again (the legal definition changed since the decision)". */
export const excludedText = (excluded: Record<string, number>) => Object.entries(excluded).filter(([, n]) => n > 0)
  .map(([code, n]) => `${n} ${EXCLUDED[code] ?? `to check again (${notApplicableText(code)})`}`).join(" · ");

/** One evidence item as a short line: stage, measure and score, and what matched. */
export function evidenceText(e: Evidence): string {
  const fields = e.subjectField || e.objectField ? ` (${e.subjectField ?? "definition"} → ${e.objectField ?? "term"})` : "";
  return `${e.stage} · ${e.measure.replace(/_/g, " ")}${e.score ? ` ${e.score.toFixed(2)}` : ""}${fields}${e.matched ? `: “${e.matched}”` : ""}${e.detail ? ` — ${e.detail}` : ""}`;
}
