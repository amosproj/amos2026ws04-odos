import { legalReference } from "../structure";
import type { DocElement } from "../types";

// Definitions JSON 1.3 (backend/schemas/odos-definitions/1.3/definitions.schema.json) as the frontend reads it, and what
// the Definitions view derives from it. The names of kinds, categories, scopes, context types, validation reasons,
// diagnostics and uncertainty flags are checked against the published schema (definitionsSchema.test.ts). Nothing here
// changes the extracted text. 1.3 is the only version: the backend extracts any other stored file again before serving it.

export type DefinitionKind = "list_item" | "provision" | "sentence" | "parenthetical" | "term_entry" | "symbol" | "module" | "deeming";
export type DefinitionLocation = "dedicated" | "embedded";
export type ScopeKind = "document" | "part" | "annex" | "section" | "clause" | "paragraph" | "sentence";
export type ScopeBasis = "text" | "structure" | "default";
/** Qualifications include the branches of a statement: complementary ("im Übrigen …", "Otherwise …") and supplementary ("Als T gilt auch …"). */
export type QualificationKind = "exception" | "condition" | "inclusion" | "exclusion" | "complementary" | "supplementary";
export type ScopeStatus = "explicit" | "inferred" | "unresolved";
export type ScopeEvidenceType = "phrase" | "structure" | "used_outside" | "forward_reference" | "depends_on_local" | "same_term";
export type Certainty = "explicit" | "structural" | "lexical" | "candidate";
export type ContextType = "exclusion" | "inclusion" | "distinction" | "qualification" | "supplementary_definition" | "uses_definition"
  | "extends" | "local_redefinition" | "denotes" | "formula" | "symbol_usage" | "calculation" | "result_symbol" | "cited_by"
  | "applies_accordingly";
/** What kind of statement it is (independent of its form, `kind`). */
export type Category = "definition" | "designation" | "alias" | "symbol" | "supplementary";
export type DesignationType = "abbreviation" | "symbol" | "synonym" | "short_form" | "full_form";
export type ValidationStatus = "confirmed" | "ambiguous";
export type ValidationReason = "clause_designation" | "tautological_designation" | "elliptical_antecedent" | "missing_definiens" | "amending_text";
export type DiagnosticReason = "negated_antecedent" | "part_of_term" | "variant_qualifier" | "abbreviation_of_name" | "name_of_symbol"
  | "designation_of_other" | "no_antecedent" | "role_assignment" | "stative_passive" | "coordinated_subjects" | "status_rule"
  | "evaluation" | "gloss" | "term_not_used";
export type UncertaintyFlag = "spans_pages" | "scope_default" | "abbreviation" | "duplicate_term" | "deeming" | "extension"
  | "missing_definition_text" | "ambiguous_term" | "external_definition";

export interface DefinitionTextPart { elementId: string; start: number; end: number; row: number | null; text: string }
/** A range of the defining expression; `row`/`column` address a table cell (then start = end = 0). */
export interface DefiniensPart { elementId: string; start: number; end: number; row?: number | null; column?: number | null; text: string }
/** The exact defining expression, verbatim; `normalizedText` without PDF hyphenation artefacts (null: the same). */
export interface Definiens { text: string; parts: DefiniensPart[]; normalizedText?: string | null }
/** Another name given in the same definition, with its type (null: an alternative term without further type). */
export interface Designation { text: string; type?: DesignationType | null; elementId?: string | null; start?: number | null; end?: number | null }
/** Confirmed, or ambiguous with the reasons. Never blocks processing; nothing has to be approved. */
export interface Validation { status: ValidationStatus; reasons: ValidationReason[] }
/** A candidate the rules found and set aside, kept for transparency. Not a definition. */
export interface Diagnostic { term: string; reason: DiagnosticReason; rule: string; elementId: string; start: number; end: number; text: string }
export interface DefinitionReference {
  kind: "internal" | "external";
  text: string;
  target: string | null;
  targetElementId: string | null;
  status: "resolved" | "unresolved" | "ambiguous" | null;
  /** Internal: whether every target the citation names was found (one reference per target). */
  citationStatus: "resolved" | "partially_resolved" | "unresolved" | "ambiguous" | null;
  /** Where the citation is written (no offsets in a table row). */
  elementId: string | null;
  start: number | null;
  end: number | null;
}

/** Why a scope is explicit, inferred or unresolved. */
export interface ScopeEvidence {
  type: ScopeEvidenceType;
  text?: string;
  elementId?: string;
  /** used_outside: the number of sentences outside the defining provision that use the term. */
  count?: number;
  targetDefinitionId?: string;
}

/** One statement of the surrounding text about a definition, quoted verbatim with its location (absent fields: unknown). */
export interface ContextItem {
  type: ContextType;
  certainty: Certainty;
  text: string;
  elementId: string;
  start?: number;
  end?: number;
  sentenceId?: string;
  citation?: string;
  page?: number;
  targetDefinitionId?: string;
  targetElementId?: string;
  symbol?: string;
}

export interface Definition {
  id: string;
  term: { original: string; normalized: string; citationForm: string | null; aliases: string[]; designations: Designation[] };
  kind: DefinitionKind;
  location: DefinitionLocation;
  /** The source statement, verbatim; empty only with the flag `missing_definition_text`. */
  text: string;
  parts: DefinitionTextPart[];
  notes: DefinitionTextPart[];
  qualifications: { kind: QualificationKind; text: string; elementId: string; start: number; end: number }[];
  provenance: { anchorElementId: string; elementIds: string[]; citation: string | null; pages: number[]; pageStart: number | null };
  scope: { kind: ScopeKind; governsElementId: string | null; basis: ScopeBasis; phrase: string | null; status: ScopeStatus; evidence: ScopeEvidence[] };
  references: DefinitionReference[];
  method: string[];
  uncertainty: UncertaintyFlag[];
  /** Other definitions of the same normalized term; they are never merged. */
  sameTermIds: string[];
  /** What the surrounding text says about the definition: never part of the definition text. */
  context: ContextItem[];
  category: Category;
  /** The defining expression inside `text`; null for an alias or when none could be separated. */
  definiens: Definiens | null;
  /** Designations: a noun phrase, or the content of a whole clause (then the validation is ambiguous). */
  designates: "phrase" | "clause" | null;
  validation: Validation;
  normalizedText: string | null;
}

export interface DefinitionsDocument {
  $schema: string;
  version: "1.3";
  language: string;
  legalJsonSha256: string;
  legalJsonSource: "original" | "reviewed";
  extractor: { name: string; version: string; approach: string };
  definitions: Definition[];
  importedDefinitions: { elementId: string; text: string; target: string }[];
  /** Candidates set aside by a validation rule. */
  diagnostics: Diagnostic[];
}

/** GET /api/jobs/{id}/definitions/status (backend/src/odos/definitions/artifacts.py). */
export interface DefinitionsStatus {
  state: "current" | "stale" | "missing" | "failed";
  file: string;
  schema: string;
  extractorVersion: string;
  legalJsonSha256: string;
  legalJsonSource: "original" | "reviewed";
  count: number | null;
  generatedAt: string | null;
  error: { code: string; message: string } | null;
}

// ── wording ──────────────────────────────────────────────────────────────────────────────────────────────────────────

export const LOCATION_LABEL: Record<DefinitionLocation, string> = { dedicated: "Explicit", embedded: "Embedded" };
export const LOCATION_HINT: Record<DefinitionLocation, string> = {
  dedicated: "Explicit: stated in a definitions section",
  embedded: "Embedded: stated within an ordinary provision",
};

export const KIND_LABEL: Record<DefinitionKind, string> = {
  list_item: "List item",
  provision: "Definition provision",
  sentence: "Defining sentence",
  parenthetical: "Term in parentheses",
  term_entry: "Term entry",
  symbol: "Symbol",
  module: "Procedure description",
  deeming: "Deeming clause",
};

export const SCOPE_LABEL: Record<ScopeKind, string> = {
  document: "Whole document",
  part: "Part",
  annex: "Annex",
  section: "Section",
  clause: "Clause",
  paragraph: "Paragraph",
  sentence: "Single sentence",
};

export const CATEGORY_INFO: Record<Category, { label: string; explanation: string; lead: string }> = {
  definition: { label: "Definition", lead: "means", explanation: "States what the term means." },
  designation: { label: "Designation", lead: "names", explanation: "Introduces the term as a name for an expression of the running text." },
  alias: { label: "Alias", lead: "also called", explanation: "Gives another name (abbreviation, synonym or short form) for the term. It adds no further meaning." },
  symbol: { label: "Symbol", lead: "denotes", explanation: "A symbol or quantity and what it stands for." },
  supplementary: { label: "Supplement", lead: "also covers", explanation: "Adds cases to the term or deems something to be it. The full meaning may be defined elsewhere." },
};

export const DESIGNATION_LABEL: Record<DesignationType, string> = {
  abbreviation: "Abbreviation", symbol: "Symbol", synonym: "Synonym", short_form: "Short form", full_form: "Full form",
};

/** `badge` names the card indicator instead of "Ambiguous"; `incomplete` reasons are extraction gaps, shown as warnings. */
export const VALIDATION_REASON_INFO: Record<ValidationReason, { label: string; explanation: string; badge?: string; incomplete?: boolean }> = {
  clause_designation: {
    label: "Names a whole clause", badge: "Clause-based designation",
    explanation: "The term in parentheses follows a complete clause. It names what the clause says, not one expression, so the clause is shown as the defining expression.",
  },
  tautological_designation: { label: "Repeats the term", explanation: "The words before the parentheses are the term itself, so they add no meaning." },
  elliptical_antecedent: {
    label: "Head noun left out", badge: "Incomplete expression", incomplete: true,
    explanation: "The expression before the parentheses shares its head noun with an earlier phrase, so the defining expression shown is incomplete.",
  },
  missing_definiens: { label: "No defining expression", badge: "Incomplete expression", incomplete: true, explanation: "The term was found, but no defining expression could be separated from the statement." },
  amending_text: { label: "In amending text", explanation: "Stated in text that this document inserts into another act. It may not apply to this document itself." },
};

export const DIAGNOSTIC_LABEL: Record<DiagnosticReason, string> = {
  negated_antecedent: "Follows “ohne”/“without”: the parentheses do not name what is absent",
  part_of_term: "Part of a longer term found at the same place",
  variant_qualifier: "Qualifier of a variant: the same parentheses follow different words",
  abbreviation_of_name: "Short form of a name, not a term",
  name_of_symbol: "Name of a symbol that is defined itself",
  designation_of_other: "Names another definition's term",
  no_antecedent: "Nothing before the parentheses that they could name",
  role_assignment: "Assigns a role to a person",
  stative_passive: "Describes a state (“sind … beigefügt”)",
  coordinated_subjects: "Statement about several subjects",
  status_rule: "Puts a group into another group of the same kind",
  evaluation: "Says how important something is, not what it is",
  gloss: "Explains a word in brackets; the document defines its terms in its terms clause",
  term_not_used: "States a legal effect or a condition; the document never uses the word as a term",
};

export const QUALIFICATION_LABEL: Record<QualificationKind, string> = {
  exception: "Exception", condition: "Condition", inclusion: "Inclusion", exclusion: "Exclusion", complementary: "Otherwise", supplementary: "Also covers",
};

export const SCOPE_STATUS_LABEL: Record<ScopeStatus, string> = { explicit: "Stated in the text", inferred: "Inferred", unresolved: "Unresolved" };

export const CERTAINTY_INFO: Record<Certainty, { label: string; explanation: string }> = {
  explicit: { label: "Stated", explanation: "The text says this explicitly." },
  structural: { label: "From structure", explanation: "Follows from where the sentence stands, for example right after the definition or in its legend." },
  lexical: { label: "Term occurs", explanation: "The term or symbol occurs in the text. Likely related, but the meaning was not confirmed." },
  candidate: { label: "Check", explanation: "A possible relationship that needs a person's interpretation. ODOS does not calculate or decide anything from it." },
};

export const CONTEXT_LABEL: Record<ContextType, string> = {
  exclusion: "Excludes",
  inclusion: "Includes",
  distinction: "Is not",
  qualification: "Qualifies",
  supplementary_definition: "Completed by",
  uses_definition: "Uses",
  extends: "Extends",
  local_redefinition: "Narrower here",
  denotes: "Denotes",
  formula: "In formula",
  symbol_usage: "Symbol used",
  calculation: "Calculation",
  result_symbol: "Result named",
  cited_by: "Cited in",
  applies_accordingly: "Applied accordingly",
};

/** The sections of an expanded card, in this order; together they hold every context type exactly once. */
export const CONTEXT_SECTIONS: { id: string; title: string; hint: string; types: ContextType[] }[] = [
  { id: "meaning", title: "Definition context", hint: "Sentences that change or complete what the definition means.", types: ["qualification", "supplementary_definition"] },
  { id: "bounds", title: "Exclusions and inclusions", hint: "What the text says does or does not count as the term.", types: ["exclusion", "inclusion", "distinction"] },
  { id: "related", title: "Related definitions", hint: "Other definitions this one uses, extends or is narrowed by.", types: ["uses_definition", "extends", "local_redefinition"] },
  { id: "symbols", title: "Symbols and calculation references", hint: "Symbols, formulas and calculation steps around the defined quantity. The calculation itself belongs to the rules.", types: ["denotes", "formula", "symbol_usage", "calculation", "result_symbol"] },
  { id: "provisions", title: "Related provisions", hint: "Provisions that cite the definition or apply it to something else.", types: ["cited_by", "applies_accordingly"] },
];

export interface FlagInfo {
  label: string;
  explanation: string;
  /** Counts the definition as "with notes": an assumption, uncertainty or limitation. The other flags only describe it. */
  attention: boolean;
  /** Missing or incomplete extraction: the only notes shown in warning colour. */
  warn?: boolean;
}

export const FLAG_INFO: Record<UncertaintyFlag, FlagInfo> = {
  missing_definition_text: {
    label: "Definition text missing", attention: true, warn: true,
    explanation: "The source lists this term, but no definition text was found for it. Nothing is filled in.",
  },
  ambiguous_term: {
    label: "Ambiguous term", attention: true, warn: true,
    explanation: "The heading appears to name several terms, but their texts could not be separated reliably.",
  },
  scope_default: {
    label: "Assumed scope", attention: true,
    explanation: "No wording that limits where this definition applies was found, so the surrounding document or annex is assumed. It may apply more narrowly.",
  },
  duplicate_term: {
    label: "Term defined more than once", attention: true,
    explanation: "Other definitions of the same term exist in this document. They are listed separately and may differ in scope or meaning.",
  },
  external_definition: {
    label: "Relies on another document", attention: true,
    explanation: "The meaning depends on a definition in another act or standard, which is not included here.",
  },
  abbreviation: { label: "Abbreviation", attention: false, explanation: "The term is an abbreviation." },
  spans_pages: { label: "Spans pages", attention: false, explanation: "The definition continues over a page break." },
  deeming: {
    label: "Deeming provision", attention: false,
    explanation: "The wording treats something as the term (for example “gilt als”): a legal fiction rather than a plain description.",
  },
  extension: {
    label: "Extends a term", attention: false,
    explanation: "The wording adds cases to the term; its full meaning may be defined elsewhere.",
  },
};

export const FLAGS = Object.keys(FLAG_INFO) as UncertaintyFlag[];

// ── derived data ─────────────────────────────────────────────────────────────────────────────────────────────────────

const INFERRED_SCOPE: FlagInfo = {
  label: "Scope inferred", attention: false,
  explanation: "No wording limits where this definition applies. The scope was inferred from where the term is used; it may apply more narrowly.",
};

/** A flag as it applies to this definition: an assumed scope that could be inferred is information, not a warning. */
export const flagInfo = (d: Definition, f: UncertaintyFlag): FlagInfo =>
  f === "scope_default" && d.scope.status === "inferred" ? INFERRED_SCOPE : FLAG_INFO[f] ?? { label: f, explanation: "", attention: true };

export const isAmbiguous = (d: Definition) => d.validation.status === "ambiguous";

/** With notes: an attention flag, or a statement that has to be interpreted. Nothing has to be approved. */
export const needsAttention = (d: Definition) => isAmbiguous(d) || d.uncertainty.some((f) => flagInfo(d, f).attention);

/** Colour and icon of one ambiguity reason: yellow for an extraction gap, else purple; a clause-based designation
 *  is information about the wording, not an alert. */
export const reasonStyle = (r?: ValidationReason) => ({
  tone: r && VALIDATION_REASON_INFO[r]?.incomplete ? "warn" : "purple",
  icon: r === "clause_designation" ? "info" : "alert",
} as const);

/** The card indicators of an ambiguous statement, one per kind of reason, each with the original explanations. */
export function ambiguityBadges(d: Definition) {
  if (!isAmbiguous(d)) return [];
  const reasons = d.validation.reasons;
  const badges = new Map<string, ReturnType<typeof reasonStyle> & { label: string; title: string }>();
  for (const r of reasons.length ? reasons : [undefined]) {
    const info = r && VALIDATION_REASON_INFO[r];
    const label = info?.badge ?? "Ambiguous";
    const title = info?.explanation ?? r ?? "The text has to be interpreted.";
    const known = badges.get(label);
    badges.set(label, { ...reasonStyle(r), label, title: known ? `${known.title} ${title}` : title });
  }
  return [...badges.values()];
}

/** The coloured edge of a card: yellow for missing or incomplete extraction, purple for unresolved ambiguity. A
 *  clause-based designation alone gets neither. */
export function edgeTone(d: Definition): "warn" | "purple" | null {
  const badges = ambiguityBadges(d);
  if (d.uncertainty.some((f) => flagInfo(d, f).warn) || badges.some((b) => b.tone === "warn")) return "warn";
  return badges.some((b) => b.icon === "alert") ? "purple" : null;
}

/** How a flag is styled: warning, note (assumption or limitation) or plain information. */
export const flagTone = (info: FlagInfo) => info.warn ? "warn" : info.attention ? "note" : "info";

/** The defining expression and the source statement are different texts: worth showing both. */
export const hasOwnDefiniens = (d: Definition) => !!d.definiens && d.definiens.text.trim() !== d.text.trim();

export interface DefinitionStats { total: number; explicit: number; embedded: number; attention: number }

export function statsOf(list: Definition[]): DefinitionStats {
  const explicit = list.filter((d) => d.location === "dedicated").length;
  return { total: list.length, explicit, embedded: list.length - explicit, attention: list.filter(needsAttention).length };
}

/** `all`, one location ("location:dedicated"), one category ("category:alias") or one kind ("kind:symbol"). */
export type TypeFilter = "all" | `location:${DefinitionLocation}` | `category:${Category}` | `kind:${DefinitionKind}`;
/** `all`, every definition with notes, the ambiguous ones, those without any indicator, or one indicator. */
export type FlagFilter = "all" | "attention" | "ambiguous" | "none" | UncertaintyFlag;

export interface DefinitionFilters { query: string; type: TypeFilter; flag: FlagFilter }
export const NO_FILTERS: DefinitionFilters = { query: "", type: "all", flag: "all" };

/** For comparing search input with text: soft hyphens removed, NFC, lower case, whitespace collapsed. */
export const searchKey = (s: string) => s.replace(/­/g, "").normalize("NFC").toLocaleLowerCase("de").replace(/\s+/g, " ").trim();

export function matchesType(d: Definition, filter: TypeFilter): boolean {
  if (filter === "all") return true;
  const [group, value] = filter.split(":");
  if (group === "location") return d.location === value;
  if (group === "category") return d.category === value;
  return d.kind === value;
}

export function matchesFlag(d: Definition, filter: FlagFilter): boolean {
  if (filter === "all") return true;
  if (filter === "attention") return needsAttention(d);
  if (filter === "ambiguous") return isAmbiguous(d);
  if (filter === "none") return d.uncertainty.length === 0 && !isAmbiguous(d);
  return d.uncertainty.includes(filter);
}

export function matchesQuery(d: Definition, query: string): boolean {
  const q = searchKey(query);
  if (!q) return true;
  // the readings without PDF hyphenation too: "Anwendungsbereich" finds "Anwen- dungsbereich"
  return [d.term.original, d.term.citationForm ?? "", ...d.term.aliases, ...d.term.designations.map((g) => g.text), d.definiens?.text ?? "",
    d.definiens?.normalizedText ?? "", d.text, d.normalizedText ?? ""]
    .some((s) => searchKey(s).includes(q));
}

/** The matching definitions in the order given: the backend lists them in the order of the document's structure. */
export const filterDefinitions = (list: Definition[], f: DefinitionFilters) =>
  list.filter((d) => matchesType(d, f.type) && matchesFlag(d, f.flag) && matchesQuery(d, f.query));

/** Where the definition is cited: the printed markers, else the element's reference as the structure view names it. */
export function citationOf(d: Definition, elements: Map<string, DocElement>): string {
  if (d.provenance.citation) return d.provenance.citation;
  const anchor = elements.get(d.provenance.anchorElementId);
  return anchor ? legalReference(anchor, elements) : "Citation not available";
}

/** The source statement in pieces, with the defining expression marked where it lies inside it (same element, offsets
 *  within the statement's part). Table cells and expressions outside the statement are not marked. */
export function markedStatement(d: Definition): { text: string; mark: boolean }[][] {
  const ranges = (d.definiens?.parts ?? []).filter((p) => p.row == null && p.end > p.start);
  return d.parts.map((part) => {
    const inside = ranges.filter((r) => r.elementId === part.elementId && r.start >= part.start && r.end <= part.end)
      .map((r) => [r.start - part.start, r.end - part.start] as const).sort((a, b) => a[0] - b[0]);
    const out: { text: string; mark: boolean }[] = [];
    let at = 0;
    for (const [a, b] of inside) {
      if (a < at) continue;
      if (a > at) out.push({ text: part.text.slice(at, a), mark: false });
      out.push({ text: part.text.slice(a, b), mark: true });
      at = b;
    }
    if (at < part.text.length) out.push({ text: part.text.slice(at), mark: false });
    return out;
  });
}

export const referenceName = (elementId: string, elements: Map<string, DocElement>) => {
  const e = elements.get(elementId);
  return e ? legalReference(e, elements) : null;
};
