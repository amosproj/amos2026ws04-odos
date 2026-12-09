// TEST-ONLY fixtures for the Definitions view: a Definitions JSON 1.3 and its status as the backend serves them, over a
// small DocumentModel with boxes. Never imported by the application. The law, its terms and every value are fictional.
import { box, el, modelOf } from "../testing";
import type { Definiens, Definition, DefinitionsDocument, DefinitionsStatus, Diagnostic } from "./definitions";
import type { DemoResult } from "./fixtures";

const NR1 = "doc/par-2/abs-1/nr-1";
const ABS3 = "doc/par-3/abs-1";
const ENTRY = "doc/par-4";
export const AGAIN = "doc/par-7/abs-2";
const ABBR = "doc/par-8/abs-1";
const CTX1 = "doc/par-5/abs-1";
const CTX2 = "doc/par-5/abs-2";
const CLAUSE = "doc/par-8/abs-2";
export const ELEMENTS = { NR1, ABS3, ENTRY, AGAIN, ABBR, CTX1, CTX2, CLAUSE };

export const definitionsModel = modelOf([
  el("doc", "document", null, ["doc/par-2", "doc/par-3", ENTRY, "doc/par-5", "doc/par-7", "doc/par-8"], { region: "document" }),
  el("doc/par-2", "paragraph", "doc", ["doc/par-2/abs-1"], { marker: "§ 2", title: "Begriffe" }),
  el("doc/par-2/abs-1", "absatz", "doc/par-2", [NR1], { marker: "(1)", pages: [2], provenance: [box(2, 60, 720, 500, 708)] }),
  el(NR1, "nummer", "doc/par-2/abs-1", [], { marker: "1.", pages: [2], provenance: [box(2, 60, 700, 500, 688)] }),
  el("doc/par-3", "paragraph", "doc", [ABS3], { marker: "§ 3" }),
  el(ABS3, "absatz", "doc/par-3", [], { marker: "(1)", pages: [3], provenance: [box(3, 60, 640, 500, 628)] }),
  el(ENTRY, "paragraph", "doc", [], { marker: "§ 4", title: "Farbstufe", pages: [4], provenance: [box(4, 60, 600, 500, 588)] }),
  el("doc/par-5", "paragraph", "doc", [CTX1, CTX2], { marker: "§ 5", title: "Abgrenzung" }),
  el(CTX1, "absatz", "doc/par-5", [], { marker: "(1)", pages: [4], provenance: [box(4, 60, 400, 500, 388)] }),
  el(CTX2, "absatz", "doc/par-5", [], { marker: "(2)", pages: [8], provenance: [box(8, 60, 400, 500, 388)] }),
  el("doc/par-7", "paragraph", "doc", [AGAIN], { marker: "§ 7" }),
  el(AGAIN, "absatz", "doc/par-7", [], { marker: "(2)", pages: [5, 6], provenance: [box(5, 60, 90, 500, 78), box(6, 60, 780, 500, 768)] }),
  el("doc/par-8", "paragraph", "doc", [ABBR, CLAUSE], { marker: "§ 8" }),
  el(ABBR, "absatz", "doc/par-8", [], { marker: "(1)", pages: [7], provenance: [box(7, 60, 500, 500, 488)] }),
  el(CLAUSE, "absatz", "doc/par-8", [], { marker: "(2)", pages: [7], provenance: [box(7, 60, 460, 500, 448)] }),
], { source: { num_pages: 9 } });

type Over = Partial<Omit<Definition, "term" | "provenance" | "scope" | "definiens">> & {
  term: string; anchor: string; pages: number[]; citation?: string | null; citationForm?: string | null; aliases?: string[]; scope?: Partial<Definition["scope"]>;
  designations?: Definition["term"]["designations"];
  /** The defining expression as a substring of `text` (its offsets are computed), or null. */
  definiens?: string | null;
};

/** A defining expression that is a verbatim range of the definition text in the anchor element. */
function definiensIn(anchor: string, text: string, expression: string | null): Definiens | null {
  if (!expression) return null;
  const start = text.indexOf(expression);
  if (start < 0) throw new Error(`"${expression}" is not part of "${text}"`);
  return { text: expression, parts: [{ elementId: anchor, start, end: start + expression.length, row: null, text: expression }], normalizedText: null };
}

let made = 0;
export function definition({ term, anchor, pages, citation = null, citationForm = null, aliases = [], designations, scope, text = "", definiens = null, ...rest }: Over): Definition {
  return {
    id: `def-${(++made).toString(16).padStart(16, "0")}`,
    term: { original: term, normalized: (citationForm ?? term).toLowerCase(), citationForm, aliases, designations: designations ?? aliases.map((a) => ({ text: a, type: null })) },
    kind: "sentence", location: "embedded", text,
    parts: text ? [{ elementId: anchor, start: 0, end: text.length, row: null, text }] : [],
    notes: [], qualifications: [],
    provenance: { anchorElementId: anchor, elementIds: [anchor], citation, pages, pageStart: pages[0] ?? null },
    scope: { kind: "document", governsElementId: null, basis: "structure", phrase: null, status: "inferred", evidence: [], ...scope },
    references: [], method: ["copula"], uncertainty: [], sameTermIds: [], context: [],
    category: "definition", definiens: definiensIn(anchor, text, definiens), designates: null, validation: { status: "confirmed", reasons: [] }, normalizedText: null,
    ...rest,
  };
}

const FIRST = definition({
  term: "Nebelharfe", anchor: NR1, pages: [2], citation: "§ 2 (1) 1.", kind: "list_item", location: "dedicated",
  text: "„Nebelharfe“ ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas.", definiens: "ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas",
  scope: { basis: "text", phrase: "Im Sinne dieses Gesetzes", status: "explicit", evidence: [{ type: "phrase", text: "Im Sinne dieses Gesetzes", elementId: "doc/par-2/abs-1" }] },
  method: ["quoted-term"], uncertainty: ["duplicate_term"],
  qualifications: [{ kind: "exception", text: "ausgenommen Instrumente aus Glas", elementId: NR1, start: 44, end: 76 }],
  context: [
    { type: "exclusion", certainty: "explicit", text: "Harfen aus Holz gelten nicht als Nebelharfen.", elementId: CTX1, start: 0, end: 45, citation: "§ 5 (1)", page: 4 },
    { type: "cited_by", certainty: "explicit", text: "Für Nebelharfen im Sinne des § 2 Absatz 1 Nummer 1 gilt die Anlage.", elementId: CTX2, start: 0, end: 67,
      citation: "§ 5 (2)", page: 8, targetElementId: NR1 },
  ],
});
const OBLIQUE = definition({
  term: "baulichen Nebelanlagen", citationForm: "bauliche Nebelanlagen", aliases: ["Nebelwerke"], designations: [{ text: "Nebelwerke", type: "synonym" }],
  anchor: ABS3, pages: [3], citation: "§ 3 (1)",
  text: "Unter baulichen Nebelanlagen versteht man Anlagen nach DIN 99071 und § 2.", definiens: "Anlagen nach DIN 99071 und § 2", scope: { basis: "default", status: "unresolved" }, uncertainty: ["scope_default"],
  references: [
    { kind: "external", text: "nach DIN 99071", target: "DIN 99071", targetElementId: null, status: null, citationStatus: null, elementId: ABS3, start: 50, end: 64 },
    { kind: "internal", text: "§ 2", target: null, targetElementId: NR1, status: "resolved", citationStatus: "resolved", elementId: ABS3, start: 69, end: 72 },
    { kind: "internal", text: "Anlage 9", target: null, targetElementId: null, status: "unresolved", citationStatus: "unresolved", elementId: null, start: null, end: null },
  ],
});
const MISSING = definition({
  term: "Farbstufe", anchor: ENTRY, pages: [4], kind: "term_entry", location: "dedicated", uncertainty: ["missing_definition_text"], method: ["definition-element"],
  validation: { status: "ambiguous", reasons: ["missing_definiens"] },
});
const SECOND = definition({
  term: "Nebelharfe", anchor: AGAIN, pages: [5, 6], citation: "§ 7 (2)", text: "Nebelharfen sind Instrumente, die bei Nebel klingen.", definiens: "Instrumente, die bei Nebel klingen",
  scope: { kind: "section", governsElementId: "doc/par-7", basis: "text", phrase: "Im Sinne dieses Abschnitts", status: "explicit",
    evidence: [{ type: "phrase", text: "Im Sinne dieses Abschnitts" }] },
  uncertainty: ["duplicate_term", "spans_pages"],
  notes: [{ elementId: AGAIN, start: 0, end: 7, row: null, text: "Hinweis: Auch leise Nebelharfen zählen." }],
  context: [
    { type: "calculation", certainty: "candidate", text: "Die Klangweite bemisst sich nach der Zahl der Nebelharfen.", elementId: AGAIN, citation: "§ 7 (2)", page: 6 },
    { type: "result_symbol", certainty: "candidate", text: "Der so ermittelte Wert ist K.", elementId: AGAIN, citation: "§ 7 (2)", page: 6, symbol: "K" },
  ],
});
const SHORT = definition({
  term: "NHS", anchor: ABBR, pages: [7], citation: "§ 8 (1)", kind: "parenthetical", text: "Die Nebelharfenstelle (NHS) prüft die Saiten.",
  category: "designation", designates: "phrase", definiens: "Nebelharfenstelle", method: ["klammer"],
  scope: { basis: "default", status: "inferred", evidence: [{ type: "used_outside", elementId: ABS3, count: 2 }] }, uncertainty: ["abbreviation"],
});
/** Not in DEFINITIONS: an ambiguous designation of a whole clause. */
const CLAUSED = definition({
  term: "Klangnachweise", anchor: CLAUSE, pages: [7], citation: "§ 8 (2)", kind: "parenthetical", method: ["klammer"],
  text: "Die Stimmung der Saiten, den Nebelklang und die Lautstärke ist nachzuweisen (Klangnachweise).",
  category: "designation", designates: "clause", definiens: "Die Stimmung der Saiten, den Nebelklang und die Lautstärke ist nachzuweisen",
  validation: { status: "ambiguous", reasons: ["clause_designation"] }, scope: { basis: "default", status: "unresolved" },
});
/** Not in DEFINITIONS: an alias: the term is the full form, without a defining expression. */
const ALIAS = definition({
  term: "Beauftragte für den Nebelklang", aliases: ["Beauftragte"], designations: [{ text: "Beauftragte", type: "short_form" }], anchor: CLAUSE, pages: [7],
  citation: "§ 8 (2)", kind: "parenthetical", method: ["klammer"], category: "alias",
  text: "Die oder der Beauftragte für den Nebelklang (Beauftragte) wird bestellt.",
});
/** A candidate set aside by a validation rule. */
export const DIAGNOSTIC: Diagnostic = {
  term: "Kaltprobe", reason: "negated_antecedent", rule: "klammer", elementId: CLAUSE, start: 0, end: 49, text: "Die Prüfung erfolgt ohne Saitenprobe (Kaltprobe).",
};

FIRST.sameTermIds = [SECOND.id];
SECOND.sameTermIds = [FIRST.id];
OBLIQUE.context = [{ type: "uses_definition", certainty: "explicit", text: "§ 2", elementId: ABS3, start: 69, end: 72, citation: "§ 3 (1)", page: 3,
  targetDefinitionId: FIRST.id }];
SECOND.context.push({ type: "local_redefinition", certainty: "structural", text: "Nebelharfen", elementId: AGAIN, start: 0, end: 11, citation: "§ 7 (2)", page: 5,
  targetDefinitionId: FIRST.id });

/** In the order of the document: the backend's order. */
export const DEFINITIONS: Definition[] = [FIRST, OBLIQUE, MISSING, SECOND, SHORT];
export const BY = { FIRST, OBLIQUE, MISSING, SECOND, SHORT, CLAUSED, ALIAS };

export const SHA = "a".repeat(64);

export function definitionsDocument(over: Partial<DefinitionsDocument> = {}): DefinitionsDocument {
  return {
    $schema: "https://github.com/amosproj/amos2026ws04-odos/schemas/odos-definitions/1.3/definitions.schema.json",
    version: "1.3", language: "de", legalJsonSha256: SHA, legalJsonSource: "original",
    extractor: { name: "odos.definitions", version: "1.3.1", approach: "legal-json-structure+regex" },
    definitions: DEFINITIONS, importedDefinitions: [], diagnostics: [],
    ...over,
  };
}

export function definitionsStatus(state: DefinitionsStatus["state"] = "current", over: Partial<DefinitionsStatus> = {}): DefinitionsStatus {
  return {
    state, file: "definitions.json", schema: "https://github.com/amosproj/amos2026ws04-odos/schemas/odos-definitions/1.3/definitions.schema.json",
    extractorVersion: "1.3.1", legalJsonSha256: SHA, legalJsonSource: "original", count: state === "current" ? DEFINITIONS.length : null,
    generatedAt: state === "current" ? "2061-01-01T10:00:00+00:00" : null, error: null,
    ...over,
  };
}

export const definitionsResult = (jobId = "j1", filename = "Nebelharfengesetz.pdf"): DemoResult => ({
  title: "Nebelharfengesetz",
  filename,
  model: definitionsModel,
  json: "{}\n",
  download: { href: `/api/jobs/${jobId}/files/document.json?download=true`, name: "x.legal.json" },
  live: {
    jobId, persistent: true, ruleJson: null, ruleDownload: { href: `/api/jobs/${jobId}/files/rules.json?download=true`, name: "x.rules.json" },
    legal: { title: "Nebelharfengesetz", frontMatter: [], tableOfContents: [], structure: [] },
  },
});
