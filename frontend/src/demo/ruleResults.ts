// What the Rule Extraction page shows of a job's `rules.json` (written by the backend's Bedrock extraction): the rules and
// scopes of the Rule JSON 3.0 rule set, exactly as stored, plus the facts the page may state about them. Nothing here invents a
// field, a score or a review decision: a value the file does not hold is absent from the result.
import type { DocElement } from "../types";
import { SCOPE_PREFIX, ruleEntries, type HumanState, type ReviewClass, type ReviewReason, type RuleFinding, type RuleReviewEntry } from "./live";
import { ambiguityText, classify3, facets3, isRuleSet3, ruleSet3Context, srcElement, type RuleSet3Context } from "./rule3";

export interface SourceElementRef {
  elementId: string;
  sentenceId?: string;
  role?: string;
}

export interface RuleItem {
  id: string;
  /** The rule set's declarations, scopes and other rules the rule is read with. */
  context: RuleSet3Context | null;
  /** The rule's `title`, else its sentence (`text`), else its id. */
  title: string;
  type: string | null;
  /** The record, unchanged. */
  rule: Record<string, unknown>;
  sources: SourceElementRef[];
  /** `review.status` of the record: "draft", "reviewed" or "approved" (Rule JSON schema). */
  reviewStatus: string;
  /** Findings of the backend's checks that are potential issues. */
  checkFlags: string[];
  /** The other findings of the checks: they ask for a person's judgement, they are not potential issues. */
  checkNotes: string[];
  /** 3.0: the class the backend's checks give the rule in force (absent before the review state is loaded). */
  reviewClass?: ReviewClass | null;
  /** 3.0: the reasons for the class, one per finding, each with what it means (`concern`). */
  reasons?: ReviewReason[];
  /** The other review ambiguities, as the model wrote them. */
  ambiguities: string[];
  notes: string[];
  /** The reviewer's decision when the backend stores decisions; null when it does not (then `reviewStatus` is all there is). */
  human: HumanState | null;
  /** A reviewer edited the content. `rule` stays the extracted record; `effective` is what is in force. */
  edited: boolean;
  effective: Record<string, unknown>;
  entry: RuleReviewEntry | null;
}

/** A candidate the backend's automated checks refused. Not a human decision, and not part of the rule list. */
export interface AutoRejected {
  id: string;
  reasons: string[];
  /** The part of the document whose answer proposed it (3.0). */
  part?: string;
  /** "scope": a scope declaration the schema rejected (where the document applies or does not apply), not a rule. "context": a
   *  rule about text its part was only given as background; the part that holds the text extracts it. */
  kind?: "scope" | "context";
}

/** A passage worded as a rule that no rule cites. A list item is one of its own (`listItem`), named by what it states. */
export interface UncitedPassage {
  id: string;
  text: string;
  /** What a list item states: definition, exclusion, scope (an item of the applicability statement), obligation,
   *  prohibition, permission, recommendation or requirement. */
  kind?: string;
  listItem?: boolean;
  /** "cited_only_by_rejected": a candidate the schema rejected cites it (a list item), so it is not in the rule set either. */
  reason?: string;
  /** Rules do cite the passage, but none of them says this statement of it (`text`). */
  statement?: boolean;
}

export interface RuleResults {
  /** The file is a Rule JSON 2.0 result of an extraction from before 3.0. ODOS no longer reads it: nothing is shown and the
   *  rules must be extracted again (the file and its review history are kept as they are). */
  legacy: boolean;
  /** The rule set's scopes as review items (`scope:<id>`, type "scope"). A scope decides where rules apply, so it is reviewed
   *  like a rule; it is not a rule and not counted as one. */
  scopes: RuleItem[];
  items: RuleItem[];
  /** Entries of the rule set's `rules` that are not rules (no id, sentence and sources) and are therefore not shown. */
  skipped: number;
  autoRejected: AutoRejected[];
  generation: RuleGeneration | null;
}

/** The uncited passages of a coverage report: those that may hold a missing requirement, and the list items only a rejected
 *  candidate cites (they are not in the rule set either; the candidate is shown with its reasons). */
function uncitedOf(coverage: Record<string, unknown> | null): UncitedPassage[] | undefined {
  if (!coverage || !Array.isArray(coverage.uncitedNormative)) return undefined;
  const passage = (u: unknown): UncitedPassage[] => {
    const x = record(u);
    return x && str(x.id) ? [{ id: str(x.id)!, text: str(x.text) ?? "", ...(str(x.kind) ? { kind: str(x.kind) } : {}),
                                ...(x.listItem === true ? { listItem: true } : {}), ...(str(x.reason) ? { reason: str(x.reason) } : {}),
                                ...(x.statement === true ? { statement: true } : {}) }] : [];
  };
  const held = Array.isArray(coverage.uncitedExplained)
    ? coverage.uncitedExplained.flatMap(passage).filter((u) => u.listItem && u.reason === "cited_only_by_rejected") : [];
  return [...coverage.uncitedNormative.flatMap(passage), ...held];
}

/** What `_generation` of the stored file states; every field is optional because older files lack some of them. */
export interface RuleGeneration {
  modelId?: string;
  promptVersion?: string;
  generatedAt?: string;
  /** Candidates the model proposed (accepted ones plus those the checks refused). */
  proposed?: number;
  /** Corrections the backend applied to the model's rules (`counts.repaired`). */
  repaired?: number;
  /** How much of the document's normative text some rule cites as its primary source (counts, not a quality measure). */
  coverage?: { sentences: number; sentencesCited: number; elements: number; elementsCited: number };
  /** Uncited passages worded as a rule (requirement, permission, recommendation, scope, definition, table, formula). */
  uncitedNormative?: UncitedPassage[];
  /** What became of the model's answer for each part of the document (files from before this report lack it). */
  status?: ExtractionStatus;
  /** 3.0: candidates that only restated a requirement they cite and were folded into it (their sources are kept there). */
  consolidated?: Array<{ rule: string; restatement: string; sources: string[] }>;
  /** 3.0: entities the rules use that the model never declared; the system declared them by their name. */
  impliedEntities?: string[];
  /** 3.0, runs with up to three calls: the second reading of the source by a model (claims, never a verdict) and what
   *  became of the corrections asked for. Absent when the run did neither. */
  followUp?: { partsChecked: number; grounded: number; dropped: number; open: number;
               requested: number; applied: number; rejected: number; declined: number;
               /** of the applied corrections: repairs of how a record is written, records that now state something else than in
                *  the first answer (each says so in an open question), and records written beside them for a passage or scope
                *  nothing stated. Null for a file from before they were told apart. */
               kinds: { technical: number; changed: number; added: number } | null;
               /** semantic corrections kept as suggestions for the reviewer (none of them is in force) */
               suggested: number;
               /** parts whose second reading (`failed`) or correction was asked for but could not be used (answer unreadable, request failed) */
               failed: number; correctionFailed: number };
  /** 3.0, an extraction of a document that already had rules: what became of them. */
  merge?: { kept: number; repeated: number; replaced: number; notFound: string[];
            /** what one of the two extractions read differently from a rule of the set (the rule stays; this is kept with it) */
            otherReadings: Array<{ id: string; text: string; record: Record<string, unknown> }>;
            /** new rules that stay beside an earlier one of the same passage: whether they are one requirement is for a person to say */
            beside: Array<{ id: string; other: string }> };
}

/** `_generation.extractionStatus`: the extraction itself, not the advisory checks of single rules. */
export interface ExtractionStatus {
  complete: boolean;
  parts: ExtractionPart[];
  /** 3.0: provisions that say where the document applies and that no scope cites (the export is refused until one does) */
  scopeMissing?: string[];
  /** 3.0, a selection of provisions: the provisions that say where the document applies and were not selected (the rules carry no scope) */
  applicabilityNotSelected?: string[];
}

export interface ExtractionPart {
  targetId: string;
  label: string;
  /** "completed" (also a repaired or empty answer), "partial" (some records kept), "failed" (none kept), "stopped", or
   *  "superseded" (cut off at a token limit and extracted again in smaller parts, which are listed themselves; not lost). */
  status: string;
  /** complete, repaired, empty, partially_recovered, unreadable, truncated, not_sent or request_failed */
  response: string | null;
  ruleCount: number | null;
  reason: string | null;
  quoteRepairs: number;
  uncitedNormative: number;
  actionRequired?: string;
  notice?: string;
  /** 3.0, three calls: performed, unreadable, not_sent, skipped or not_planned */
  sourceCheck?: string;
}

/** The parts whose answer was lost in whole or in part: their rules may be missing. */
export const lostParts = (s: ExtractionStatus): ExtractionPart[] => s.parts.filter((p) => ["failed", "partial", "stopped"].includes(p.status));

const record = (v: unknown): Record<string, unknown> | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null);
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
const str = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);

/** A 3.0 rule's sources: its own, then those of its exceptions (the wording of an exception is part of the rule). */
function sources3(rule: Record<string, unknown>): SourceElementRef[] {
  const out: SourceElementRef[] = [];
  const seen = new Set<string>();
  const add = (s: unknown, fallbackRole?: string) => {
    const elementId = srcElement(s);
    const r = record(s);
    const role = str(r?.role) ?? fallbackRole;
    const key = `${elementId}#${str(r?.sentence) ?? ""}#${role ?? ""}`;
    if (!elementId || seen.has(key)) return;
    seen.add(key);
    out.push({ elementId, sentenceId: str(r?.sentence), role }); // pages come from the document's own element
  };
  (Array.isArray(rule.src) ? rule.src : []).forEach((s) => add(s));
  for (const e of Array.isArray(rule.exceptions) ? rule.exceptions : []) {
    const x = record(e);
    if (x?.src !== undefined) add(x.src, "primary");
    for (const n of Array.isArray(x?.exceptions) ? x.exceptions : []) if (record(n)?.src !== undefined) add(record(n)!.src, "primary");
  }
  return out;
}

/** The exception elements of a 3.0 rule: passages only its exceptions cite (not its own primary sources). */
export function exceptionSources3(rule: Record<string, unknown>): Set<string> {
  const own = new Set((Array.isArray(rule.src) ? rule.src : []).map(srcElement));
  const out = new Set<string>();
  for (const e of Array.isArray(rule.exceptions) ? rule.exceptions : []) {
    const x = record(e);
    const id = srcElement(x?.src);
    if (id && !own.has(id)) out.add(id);
    for (const n of Array.isArray(x?.exceptions) ? x.exceptions : []) { const nid = srcElement(record(n)?.src); if (nid && !own.has(nid)) out.add(nid); }
  }
  return out;
}

export function toRuleItem(rule: Record<string, unknown>, context: RuleSet3Context | null = null): RuleItem {
  const review = record(rule.review) ?? {};
  const ambiguities = (Array.isArray(review.ambiguities) ? review.ambiguities : []).map(ambiguityText).filter((a): a is string => !!a);
  return {
    id: String(rule.id), context,
    title: str(rule.title) ?? str(rule.text) ?? String(rule.id),
    type: classify3(rule),
    rule,
    sources: sources3(rule),
    reviewStatus: str(review.status) ?? "draft",
    checkFlags: [], checkNotes: [],
    ambiguities,
    notes: strings(review.notes),
    human: null, edited: false, effective: rule, entry: null,
  };
}

/** The type of a scope's review item (a scope is not a rule: the queue files it apart, the rule counts leave it out). */
export const SCOPE_TYPE = "scope";
export const isScopeItem = (r: RuleItem): boolean => r.type === SCOPE_TYPE;

/** Every source of a scope: its own `src` and the source of each `unless` entry (an excluded item of a list). */
function scopeSources(scope: Record<string, unknown>): SourceElementRef[] {
  const out = sources3({ src: scope.src });
  const seen = new Set(out.map((s) => `${s.elementId}#${s.sentenceId ?? ""}`));
  for (const u of Array.isArray(scope.unless) ? scope.unless : []) {
    const src = record(u)?.src;
    for (const x of Array.isArray(src) ? src : src ? [src] : []) {
      const elementId = srcElement(x);
      const sentenceId = str(record(x)?.sentence);
      if (!elementId || seen.has(`${elementId}#${sentenceId ?? ""}`)) continue;
      seen.add(`${elementId}#${sentenceId ?? ""}`);
      out.push({ elementId, sentenceId, role: "exclusion" });
    }
  }
  return out;
}

/** A 3.0 scope as a review item: keyed `scope:<id>` (its review key), the scope itself as the record. */
export function toScopeItem(scope: Record<string, unknown>, context: RuleSet3Context | null): RuleItem {
  const id = String(scope.id);
  return {
    id: `${SCOPE_PREFIX}${id}`, context,
    title: str(scope.text) ?? `Scope ${id}`,
    type: SCOPE_TYPE, rule: scope, sources: scopeSources(scope),
    reviewStatus: "draft", checkFlags: [], checkNotes: [], ambiguities: [], notes: [],
    human: null, edited: false, effective: scope, entry: null,
  };
}

/** A finding of the 3.0 validator that the queue counts as a potential issue (a person's assessment is not one). Used only
 *  when the backend sends no classification; otherwise the reason's `concern` decides. */
const isIssue = (f: RuleFinding) => f.category === "potential_issue" || f.category === "source_mismatch";

/** Potential issues and the other notes of the checks: by the backend's classification when it sends one. */
function checksOf(entry: RuleReviewEntry): { checkFlags: string[]; checkNotes: string[]; reviewClass: ReviewClass | null; reasons: ReviewReason[] } | null {
  if (entry.classification && entry.reasons) {
    const reasons = entry.reasons;
    return { checkFlags: reasons.filter((r) => r.concern === "potential_issue").map((r) => r.message),
             checkNotes: reasons.filter((r) => r.concern !== "potential_issue").map((r) => r.message),
             reviewClass: entry.classification, reasons };
  }
  if (!entry.findings) return null;
  return { checkFlags: entry.findings.filter(isIssue).map((f) => f.message), checkNotes: entry.findings.filter((f) => !isIssue(f)).map((f) => f.message),
           reviewClass: null, reasons: [] };
}

/** The item with the reviewer's state of the backend applied. The extracted record (`rule`) and the source references stay
 *  as extracted; the review notes and flags are those of the record in force (an edit recomputes ODOS's notes). */
export function applyReview(item: RuleItem, entry: RuleReviewEntry | undefined): RuleItem {
  if (!entry) return item;
  if (isScopeItem(item)) {
    const effective = entry.effectiveRule ?? item.rule;
    const checks = checksOf(entry) ?? { checkFlags: [], checkNotes: [], reviewClass: null, reasons: [] };
    return { ...item, title: str(effective.text) ?? item.title, effective, sources: scopeSources(effective), ...checks,
             human: entry.state, edited: entry.edited, entry };
  }
  const effective = entry.effectiveRule ?? item.rule;
  const now = toRuleItem(effective, item.context);
  // the validator's findings for the rule in force come with its review entry
  const checks = checksOf({ ...entry, findings: entry.findings ?? [] });
  const { checkFlags, checkNotes } = checks ?? now;
  return { ...item, title: now.title, type: now.type, checkFlags, checkNotes,
           reviewClass: checks?.reviewClass ?? null, reasons: checks?.reasons ?? [], ambiguities: now.ambiguities,
           notes: now.notes, human: entry.state, edited: entry.edited, effective, entry };
}

/** A stored Rule JSON 2.0 result: a bare list of records, or `{ rules }` whose records declare `schemaVersion: "2.0"`. */
export const isLegacyRules = (data: unknown): boolean => {
  const rules = Array.isArray(data) ? data : record(data)?.rules;
  return !isRuleSet3(data) && Array.isArray(rules) && rules.some((r) => record(r)?.schemaVersion === "2.0");
};

/** The stored `rules.json` (a Rule JSON 3.0 rule set with `_generation`) as the page shows it. Null when there is no such
 *  file; a Rule JSON 2.0 file is `legacy` and shows nothing. */
export function toRuleResults(data: unknown): RuleResults | null {
  if (data === null || data === undefined) return null;
  const context = ruleSet3Context(data);
  const items = ruleEntries(data).map((r) => toRuleItem(r, context));
  const file = record(data);
  const raw = context && Array.isArray(file?.rules) ? file.rules.length : items.length;
  const gen = record(file?._generation);
  const counts = record(gen?.counts);
  const rejected = Array.isArray(gen?.rulesRejected) ? gen.rulesRejected : [];
  const proposed = typeof counts?.proposed === "number" ? counts.proposed : undefined;
  const scopes = context && Array.isArray(file?.scopes)
    ? file.scopes.flatMap((x) => { const sc = record(x); return sc && str(sc.id) ? [toScopeItem(sc, context)] : []; }) : [];
  return {
    legacy: isLegacyRules(data),
    items,
    scopes,
    skipped: Math.max(0, raw - items.length),
    autoRejected: rejected.flatMap((r) => { const x = record(r); return x ? [{ id: str(x.id) ?? "(no id)", reasons: strings(x.reasons), ...(str(x.part) ? { part: str(x.part) } : {}),
      ...(x.kind === "scope" || x.kind === "context" ? { kind: x.kind } : {}) }] : []; }),
    generation: gen ? {
      modelId: str(gen.modelId), promptVersion: str(gen.promptVersion), generatedAt: str(gen.generatedAt), proposed,
      repaired: typeof counts?.repaired === "number" ? counts.repaired : undefined,
      coverage: coverageOf(gen.coverage),
      uncitedNormative: uncitedOf(record(gen.coverage)),
      status: statusOf(gen.extractionStatus),
      consolidated: Array.isArray(gen.consolidated)
        ? gen.consolidated.flatMap((c) => { const x = record(c); return x && str(x.rule) && str(x.restatement) ? [{ rule: str(x.rule)!, restatement: str(x.restatement)!, sources: strings(x.sources) }] : []; })
        : undefined,
      impliedEntities: Array.isArray(gen.entitiesDeclaredBySystem) ? strings(gen.entitiesDeclaredBySystem) : undefined,
      followUp: followUpOf(gen.workflow),
      merge: mergeOf(gen.incremental),
    } : null,
  };
}

function followUpOf(value: unknown): RuleGeneration["followUp"] {
  const workflow = record(value);
  const check = record(workflow?.sourceCheck);
  const corrections = record(workflow?.corrections);
  const n = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
  const result = { partsChecked: n(check?.partsChecked), grounded: n(check?.grounded), dropped: n(check?.dropped), open: n(check?.open),
                   requested: n(corrections?.requested), applied: n(corrections?.applied), rejected: n(corrections?.rejected),
                   declined: n(corrections?.declined), suggested: n(corrections?.suggested), failed: n(check?.failed),
                   correctionFailed: n(corrections?.failed),
                   kinds: typeof corrections?.technical === "number"
                     ? { technical: corrections.technical, changed: n(corrections.changed), added: n(corrections.added) } : null };
  return result.partsChecked || result.requested || result.failed ? result : undefined;
}

/** `_generation.incremental`; undefined for a first extraction and for files from before drafts were replaced. */
function mergeOf(value: unknown): RuleGeneration["merge"] {
  const x = record(value);
  if (!x || !Array.isArray(x.draftsReplaced)) return undefined;
  const count = (v: unknown) => (Array.isArray(v) ? v.length : 0);
  return {
    kept: typeof x.previousRulesRetained === "number" ? x.previousRulesRetained : 0, repeated: count(x.alreadyStated), replaced: x.draftsReplaced.length,
    notFound: strings(x.draftsNotFoundAgain),
    otherReadings: (Array.isArray(x.otherReadings) ? x.otherReadings : []).flatMap((o) => {
      const reading = record(o), read = record(reading?.record);
      return reading && read && str(reading.id) ? [{ id: str(reading.id)!, text: str(read.text) ?? "", record: read }] : [];
    }),
    beside: (Array.isArray(x.besideOthers) ? x.besideOthers : []).flatMap((b) => {
      const pair = record(b), id = str(pair?.id), other = str(pair?.other);
      return id && other ? [{ id, other }] : [];
    }),
  };
}

function statusOf(value: unknown): ExtractionStatus | undefined {
  const s = record(value);
  if (!s || !Array.isArray(s.parts)) return undefined;
  const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const parts = s.parts.flatMap((p): ExtractionPart[] => {
    const x = record(p);
    const targetId = str(x?.targetId);
    if (!x || !targetId) return [];
    return [{ targetId, label: str(x.label) ?? targetId, status: str(x.status) ?? "completed", response: str(x.response) ?? null,
              ruleCount: num(x.ruleCount), reason: str(x.reason) ?? null, quoteRepairs: num(x.quoteRepairs) ?? 0,
              uncitedNormative: num(x.uncitedNormative) ?? 0, actionRequired: str(x.actionRequired), notice: str(x.notice),
              sourceCheck: str(x.sourceCheck) }];
  });
  const missing = strings(s.scopeMissing);
  const unselected = strings(s.applicabilityNotSelected);
  return { complete: s.complete === true, parts, ...(missing.length ? { scopeMissing: missing } : {}),
           ...(unselected.length ? { applicabilityNotSelected: unselected } : {}) };
}

function coverageOf(value: unknown): RuleGeneration["coverage"] {
  const c = record(value);
  const n = (k: string) => (typeof c?.[k] === "number" && Number.isFinite(c[k]) ? (c[k] as number) : null);
  const [sentences, sentencesCited, elements, elementsCited] = [n("sentences"), n("sentencesCited"), n("elements"), n("elementsCited")];
  if (sentences === null || sentencesCited === null || elements === null || elementsCited === null) return undefined;
  return { sentences, sentencesCited, elements, elementsCited };
}

/** The pages of a source reference that can be real pages of a document with `numPages` pages (whole numbers from 1);
 *  anything else is dropped, never repaired or guessed. */
export const validPages = (pages: number[], numPages: number): number[] => pages.filter((p) => Number.isInteger(p) && p >= 1 && p <= numPages);

/** "p. 9", "p. 9–10", "pp. 3, 7": the page numbers as a person reads them; empty when there are none. */
export function pagesLabel(pages: number[]): string {
  const p = [...new Set(pages)].sort((a, b) => a - b);
  if (!p.length) return "";
  if (p.length === 1) return `p. ${p[0]}`;
  return p.every((x, i) => i === 0 || x === p[i - 1] + 1) ? `p. ${p[0]}–${p[p.length - 1]}` : `pp. ${p.join(", ")}`;
}

/** `_generation.generatedAt` of a stored `rules.json`: tells two extractions apart. */
export const generatedAt = (data: unknown): string | null => str(record(record(data)?._generation)?.generatedAt) ?? null;

/** "edited" is an attribute, not a state: an edited rule keeps its decision (accepted, rejected or pending). */
/** `assess` (3.0): rules with a finding that asks for a person's judgement (an ambiguity, a judgement, wording not written as logic). */
/** `clear` (3.0): rules the checks found nothing in ("No issues detected"; the human review stays mandatory). */
export type ReviewFilter = "all" | "pending" | "accepted" | "rejected" | "flagged" | "assess" | "clear" | "invalid" | "reviewed" | "edited";

/** Why the rule in force is not valid Rule JSON 3.0 within its rule set (from the backend's validation); null when it is valid or nothing is known. A fact of its
 *  own: not the decision, not an automatic check, not machine-checkability. */
export const invalidIssues = (r: RuleItem): string[] | null => (r.entry?.validity && !r.entry.validity.valid ? r.entry.validity.issues : null);

/** Pending / reviewed as stored: the reviewer's decision when the backend keeps decisions, else the status in the file. */
export const isPending = (r: RuleItem) => (r.human ? r.human === "pending" : r.reviewStatus === "draft");
export const isReviewed = (r: RuleItem) => !r.human && (r.reviewStatus === "reviewed" || r.reviewStatus === "approved");

export const REVIEW_LABEL: Record<string, string> = { draft: "Pending Review", reviewed: "Reviewed", approved: "Approved" };
export const reviewLabel = (status: string) => REVIEW_LABEL[status] ?? status;

/** The automatic-check groups. A 3.0 rule is in exactly one, by its class (a rule with a potential issue and a judgement
 *  note is a potential issue, an invalid rule is in neither: it is invalid); without a class, by its findings. */
export const hasPotentialIssue = (r: RuleItem) => (r.reviewClass ? r.reviewClass === "potential_issues" : r.checkFlags.length > 0);
export const needsJudgement = (r: RuleItem) => (r.reviewClass ? r.reviewClass === "requires_judgement" : r.checkNotes.length > 0);

export function matchesFilter(r: RuleItem, f: ReviewFilter): boolean {
  return f === "all" || (f === "pending" && isPending(r)) || (f === "accepted" && r.human === "accepted") || (f === "rejected" && r.human === "rejected")
    || (f === "flagged" && hasPotentialIssue(r)) || (f === "assess" && needsJudgement(r)) || (f === "invalid" && invalidIssues(r) !== null)
    || (f === "clear" && r.reviewClass === "no_issues") || (f === "reviewed" && isReviewed(r)) || (f === "edited" && r.edited);
}

// ── rule categories: the record's own type, and what its structure contains ──────────────────────────────────────────

/** What the rule in force contains (`facets3`); a rule has a part only when the rule states it. */
export interface RuleFacets { exceptions: boolean; conditions: boolean; thresholds: boolean }

export const ruleFacets = (rule: Record<string, unknown>): RuleFacets => facets3(rule);

/** "all", a classification type ("type:obligation") or a structural facet ("has:exceptions"). */
export type RuleCategory = string;
export const FACETS = ["conditions", "exceptions", "thresholds"] as const;

export function matchesCategory(r: RuleItem, c: RuleCategory): boolean {
  if (c === "all") return true;
  if (c.startsWith("type:")) return (r.type ?? "") === c.slice(5);
  if (c.startsWith("has:")) return !isScopeItem(r) && ruleFacets(r.effective)[c.slice(4) as keyof RuleFacets] === true;
  return true;
}

/** The classification types that occur in `items`, in the schema's order, with their counts. Types that do not occur are left out. */
export const TYPE_ORDER = ["definition", "obligation", "prohibition", "permission", "recommendation", "derogation"];
export function typeCounts(items: RuleItem[]): Array<{ type: string; count: number }> {
  const counts = new Map<string, number>();
  for (const r of items) if (r.type) counts.set(r.type, (counts.get(r.type) ?? 0) + 1);
  const rank = (t: string) => { const i = TYPE_ORDER.indexOf(t); return i < 0 ? TYPE_ORDER.length : i; };
  return [...counts].sort((a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0])).map(([type, count]) => ({ type, count }));
}

/** Search over what a person reads of a rule: id, title and type. */
export function matchesSearch(r: RuleItem, query: string): boolean {
  const q = query.trim().toLowerCase();
  return !q || [r.id, r.title, r.type ?? ""].some((t) => t.toLowerCase().includes(q));
}

export interface Overview {
  total: number;
  pending: number;
  reviewed: number;
  approved: number;
  /** Decisions of reviewers (zero while the backend keeps none). */
  accepted: number;
  rejected: number;
  edited: number;
  flagged: number;
  /** 3.0: rules whose findings all ask for a person (judgement, open wording, an assumption, missing or unselected context). */
  judgement: number;
  /** 3.0: rules the checks found nothing in. */
  clear: number;
  invalid: number;
  autoRejected: number;
}

export function overviewOf(results: RuleResults): Overview {
  const items = results.items.filter((r) => !isScopeItem(r)); // scopes are reviewed in the same queue but are not rules
  return {
    total: items.length,
    pending: items.filter(isPending).length,
    reviewed: items.filter((r) => !r.human && r.reviewStatus === "reviewed").length,
    approved: items.filter((r) => !r.human && r.reviewStatus === "approved").length,
    accepted: items.filter((r) => r.human === "accepted").length,
    rejected: items.filter((r) => r.human === "rejected").length,
    edited: items.filter((r) => r.edited).length,
    flagged: items.filter(hasPotentialIssue).length,
    judgement: items.filter(needsJudgement).length,
    clear: items.filter((r) => r.reviewClass === "no_issues").length,
    invalid: items.filter((r) => invalidIssues(r) !== null).length,
    autoRejected: results.autoRejected.filter((r) => !r.kind).length,
  };
}

// ── provisions: how the review queue groups and names rules, for any document type ─────────────────────────────────────

/** Element types that are a *provision* of a document: the unit a reader cites (a section sign in German law, an article in EU
 *  law, a clause, term or annex of a technical standard). The queue groups rules by the nearest of these around their source.
 *  Another document type is supported by adding its element type here; a rule whose sources lie in none of them is listed under
 *  "Other provisions". */
export const PROVISION_TYPES: ReadonlySet<string> = new Set(["paragraph", "article", "clause", "definition", "standard_annex", "annex"]);

export interface Provision {
  id: string;
  /** "§ 6 · Abstandsflächen, Abstände", "Artikel 4 · Verfügbarkeit …": marker and title as the document prints them. */
  label: string;
}

export const provisionLabel = (e: DocElement): string => [e.marker, e.title].filter(Boolean).join(" · ") || e.id;

/** The provision a rule belongs to: that of its primary source element (else of any source element); null when its sources lie in
 *  none or are not part of the opened document. */
export function provisionOf(item: RuleItem, elements: Map<string, DocElement>): Provision | null {
  const sources = [...item.sources].sort((a, b) => Number((b.role ?? "primary") === "primary") - Number((a.role ?? "primary") === "primary"));
  for (const s of sources) {
    for (let e = elements.get(s.elementId); e; e = e.parent_id ? elements.get(e.parent_id) : undefined) {
      if (PROVISION_TYPES.has(e.type)) return { id: e.id, label: provisionLabel(e) };
    }
  }
  return null;
}

export type QueueOrder = "flagged" | "document";

/** The queue in the order the reviewer works it. "flagged": rules with a check flag first (they ask for a closer look), the
 *  rest in document order. "document": as extracted, which follows the document. Both are stable and drop nothing. A rule
 *  without a flag is not thereby verified; the order only says where attention goes first. */
export function queueOrder<T extends RuleItem>(items: T[], order: QueueOrder): T[] {
  // scopes first: where the rules apply is decided before the rules themselves
  const scopes = items.filter(isScopeItem);
  const rules = items.filter((r) => !isScopeItem(r));
  return [...scopes, ...(order === "document" ? rules : [...rules.filter((r) => r.checkFlags.length > 0), ...rules.filter((r) => r.checkFlags.length === 0)])];
}

/** How many of the document's provisions have at least one rule, or null when the opened document has no provisions of a known
 *  type. A count of where rules exist, not a measure of completeness: many provisions need no rule. */
export function provisionCoverage(elements: Map<string, DocElement>, items: RuleItem[]): { total: number; withRules: number } | null {
  const all = [...elements.values()].filter((e) => PROVISION_TYPES.has(e.type));
  if (all.length === 0) return null;
  const used = new Set(items.map((r) => provisionOf(r, elements)?.id).filter((id): id is string => !!id));
  return { total: all.length, withRules: used.size };
}
