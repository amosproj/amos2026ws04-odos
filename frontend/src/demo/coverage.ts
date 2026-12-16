// Page-level coverage of a document, derived only from what ODOS already stores: the document model (the pages of every element,
// the parser's warnings and uncertain elements), the stored rules with their review decisions and their extraction status, and
// the deterministic Definitions JSON. Nothing is estimated and nothing is called: a page with no extracted rule is just that (many
// passages contain no requirement), it is never reported as a failure; only what the data says went wrong is reported as an issue.
import { firstPage, highlightsOf, legalReference } from "../structure";
import type { HighlightGroup } from "../components/PdfViewer";
import type { DocElement, DocumentModel } from "../types";
import type { Definition } from "./definitions";
import { markOf, type ReviewState } from "./reviewMarks";
import { lostParts, validPages, type ExtractionStatus, type RuleItem } from "./ruleResults";
import { toneOf } from "./sourceMap";

// ── what each page holds ────────────────────────────────────────────────────────────────────────────────────────────────

/** The rules citing a page, by the persisted review decision; `unreviewed` when the backend keeps no decisions (state unknown). */
export interface RuleCounts { total: number; accepted: number; pending: number; rejected: number; unreviewed: number; edited: number; invalid: number }

/** How the rule extraction relates to a page.
 *  not-run: the document has no extracted rules at all · unknown: rules exist, but the data does not say which parts were processed ·
 *  outside: the extraction ran on a selection of provisions and none of them is on this page ("not processed") ·
 *  processed: the page is part of the run · incomplete: a part of the run on this page failed, stopped or was only kept in part. */
export type ExtractionState = "not-run" | "unknown" | "outside" | "processed" | "incomplete";

export interface PageStats {
  page: number;
  /** Elements of the legal structure with text on this page. */
  elements: number;
  rules: RuleCounts;
  /** Definitions with their source on this page; null while the Definitions JSON is not loaded. */
  definitions: number | null;
  /** Elements the parser flagged (a warning, or marked uncertain) on this page, and the reasons. */
  warnings: number;
  warningReasons: string[];
  extraction: ExtractionState;
  /** Labels of the lost extraction parts that are on this page. */
  incomplete: string[];
}

/** The elements to draw on each page for every layer, plus the rules behind each element. */
export interface PageIndex {
  rules: Map<number, string[]>;
  definitions: Map<number, string[]>;
  warnings: Map<number, string[]>;
  ruleSources: Map<string, RuleSource[]>;
  warningReasons: Map<string, string[]>;
}

export interface RuleSource { ruleId: string; type: string | null; role: string; state: ReviewState | null; edited: boolean }

export interface Coverage {
  pages: PageStats[];
  index: PageIndex;
  /** Rules were extracted for the document. */
  extractionRun: boolean;
  /** Parts of the extraction that were lost but cannot be placed on a page. */
  unplacedLostParts: number;
}

const record = (v: unknown): Record<string, unknown> | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null);

/** What the run was asked to process: the whole document, or a selection of provisions; null when the file does not say. */
export type ExtractionScope = { kind: "document" } | { kind: "selection"; ids: string[] } | null;

export function extractionScope(ruleJson: unknown): ExtractionScope {
  const scope = record(record(ruleJson)?._generation)?.scope;
  if (scope === "document") return { kind: "document" };
  if (Array.isArray(scope)) { const ids = scope.filter((x): x is string => typeof x === "string"); return ids.length ? { kind: "selection", ids } : null; }
  return null;
}

/** Document order of the legal structure (depth first, as the tree shows it). */
export function documentOrder(model: DocumentModel): Map<string, number> {
  const byId = new Map(model.elements.map((e) => [e.id, e]));
  const order = new Map<string, number>();
  const visit = (id: string) => {
    const e = byId.get(id);
    if (!e || order.has(id)) return;
    order.set(id, order.size);
    e.children_ids.forEach(visit);
  };
  visit(model.root_id);
  for (const e of model.elements) if (!order.has(e.id)) order.set(e.id, order.size); // anything the tree does not reach follows
  return order;
}

/** An element and everything below it. */
function subtree(id: string, byId: Map<string, DocElement>, into: Set<string> = new Set()): Set<string> {
  const e = byId.get(id);
  if (!e || into.has(id)) return into;
  into.add(id);
  e.children_ids.forEach((c) => subtree(c, byId, into));
  return into;
}

/** The passages of a rule that are its own text: context and reference sources only support it. */
const NOT_OWN_TEXT = new Set(["context", "reference"]);
export const ownSources = (rule: RuleItem) => rule.sources.filter((s) => !NOT_OWN_TEXT.has(s.role ?? "primary"));

const emptyCounts = (): RuleCounts => ({ total: 0, accepted: 0, pending: 0, rejected: 0, unreviewed: 0, edited: 0, invalid: 0 });

/** "reading_order_uncertain:ocr" → "reading order uncertain": the code without its detail, as words. */
export const reasonText = (code: string) => code.split(":")[0].replace(/_/g, " ");

/** Elements the parser flagged: those named by a warning (information notes are no problem and are left out) and those it marked
 *  uncertain. Value: the reasons. */
export function flaggedElements(model: DocumentModel): Map<string, string[]> {
  const byElement = new Map<string, string[]>();
  const known = new Set(model.elements.map((e) => e.id));
  const add = (id: string, reason: string) => { const r = byElement.get(id) ?? []; if (!r.includes(reason)) r.push(reason); byElement.set(id, r); };
  // a warning on the document as a whole (or on an element it does not have) has no passage to point to
  for (const w of model.warnings ?? []) if (w.severity === "warning" && w.element_id && known.has(w.element_id)) add(w.element_id, reasonText(w.code.toLowerCase()));
  for (const e of model.elements) if (e.uncertain) for (const r of e.uncertainty_reasons.length ? e.uncertainty_reasons : ["uncertain"]) add(e.id, reasonText(r));
  return byElement;
}

export interface CoverageInput {
  model: DocumentModel;
  /** The extracted rules with the review decisions applied; null when the document has none. */
  rules: RuleItem[] | null;
  /** The rule file as stored (for the scope of the run) and the extraction status of its `_generation`. */
  ruleJson?: unknown;
  extraction?: ExtractionStatus | null;
  /** The Definitions JSON's definitions; null when not loaded. */
  definitions: Definition[] | null;
}

export function buildCoverage({ model, rules, ruleJson, extraction, definitions }: CoverageInput): Coverage {
  const total = Math.max(0, model.source.num_pages | 0);
  const byId = new Map(model.elements.map((e) => [e.id, e]));
  const pageOf = (e: DocElement | undefined) => validPages(e?.pages ?? [], total);
  const pages: PageStats[] = Array.from({ length: total }, (_, i) => ({
    page: i + 1, elements: 0, rules: emptyCounts(), definitions: definitions ? 0 : null, warnings: 0, warningReasons: [],
    extraction: rules ? "unknown" : "not-run", incomplete: [],
  }));
  const at = (p: number) => pages[p - 1];
  const index: PageIndex = { rules: new Map(), definitions: new Map(), warnings: new Map(), ruleSources: new Map(), warningReasons: new Map() };
  const push = (m: Map<number, string[]>, page: number, id: string) => { const l = m.get(page) ?? []; if (!l.includes(id)) l.push(id); m.set(page, l); };

  for (const e of model.elements) for (const p of pageOf(e)) at(p).elements += 1;

  // rules: a rule counts once on every page where one of its own passages is
  if (rules) {
    for (const rule of rules) {
      const mark = markOf(rule);
      const seen = new Set<number>();
      for (const s of ownSources(rule)) {
        const e = byId.get(s.elementId);
        if (!e) continue;
        const list = index.ruleSources.get(e.id) ?? [];
        if (!list.some((x) => x.ruleId === rule.id && x.role === (s.role ?? "primary"))) list.push({ ruleId: rule.id, type: rule.type, role: s.role ?? "primary", state: mark?.state ?? null, edited: mark?.edited ?? false });
        index.ruleSources.set(e.id, list);
        for (const p of pageOf(e)) {
          push(index.rules, p, e.id);
          if (seen.has(p)) continue;
          seen.add(p);
          const c = at(p).rules;
          c.total += 1;
          if (mark) { c[mark.state] += 1; if (mark.edited) c.edited += 1; if (mark.invalid) c.invalid += 1; } else c.unreviewed += 1;
        }
      }
    }
  }

  // how far the extraction reached
  let unplacedLostParts = 0;
  if (rules) {
    const scope = extractionScope(ruleJson);
    const processed = new Set<number>();
    let known = false;
    if (scope?.kind === "document") { known = true; for (const s of pages) processed.add(s.page); }
    else {
      const ids = new Set<string>();
      for (const id of scope?.kind === "selection" ? scope.ids : []) subtree(id, byId, ids);
      for (const part of extraction?.parts ?? []) if (byId.has(part.targetId)) subtree(part.targetId, byId, ids);
      if (ids.size) { known = true; for (const id of ids) pageOf(byId.get(id)).forEach((p) => processed.add(p)); }
    }
    if (known) for (const s of pages) s.extraction = processed.has(s.page) ? "processed" : "outside";
    for (const part of lostParts(extraction ?? { complete: true, parts: [] })) {
      const pagesOf = new Set<number>();
      if (byId.has(part.targetId)) for (const id of subtree(part.targetId, byId)) pageOf(byId.get(id)).forEach((p) => pagesOf.add(p));
      if (!pagesOf.size) { unplacedLostParts += 1; continue; }
      for (const p of pagesOf) { const s = at(p); s.extraction = "incomplete"; s.incomplete.push(`${part.label} (${part.status})`); }
    }
  }

  // definitions
  if (definitions) {
    for (const d of definitions) {
      const ids = d.provenance.elementIds.length ? d.provenance.elementIds : [d.provenance.anchorElementId];
      const wanted = validPages(d.provenance.pages.length ? d.provenance.pages : d.provenance.pageStart != null ? [d.provenance.pageStart] : ids.flatMap((id) => pageOf(byId.get(id))), total);
      for (const p of new Set(wanted)) at(p).definitions = (at(p).definitions ?? 0) + 1;
      for (const id of ids) for (const p of pageOf(byId.get(id))) push(index.definitions, p, id);
    }
  }

  // parser warnings and uncertain elements
  const flagged = flaggedElements(model);
  index.warningReasons = flagged;
  for (const [id, reasons] of flagged) {
    for (const p of pageOf(byId.get(id))) {
      const s = at(p);
      s.warnings += 1;
      for (const r of reasons) if (!s.warningReasons.includes(r)) s.warningReasons.push(r);
      push(index.warnings, p, id);
    }
  }
  return { pages, index, extractionRun: rules !== null, unplacedLostParts };
}

/** The page's facts as short lines, for tooltips. */
export function describePage(s: PageStats): string[] {
  const out: string[] = [];
  const r = s.rules;
  if (r.total > 0) {
    const parts = [r.accepted && `${r.accepted} accepted`, r.pending && `${r.pending} pending`, r.rejected && `${r.rejected} rejected`, r.unreviewed && `${r.unreviewed} not reviewed`].filter(Boolean);
    out.push(`${r.total} extracted rule${r.total === 1 ? "" : "s"}${parts.length ? ` (${parts.join(" · ")})` : ""}`);
    if (r.invalid) out.push(`${r.invalid} not valid Rule JSON`);
  } else if (s.extraction === "not-run") out.push("Rules have not been extracted for this document yet");
  else if (s.extraction === "outside") out.push("Not processed: outside the provisions selected for extraction");
  else if (s.extraction === "unknown") out.push("No extracted rule cites this page (which parts were processed is not recorded)");
  else out.push("No extracted rule cites this page (many passages state no requirement)");
  for (const part of s.incomplete) out.push(`Extraction incomplete: ${part}; rules may be missing`);
  if (s.definitions !== null) out.push(s.definitions ? `${s.definitions} definition${s.definitions === 1 ? "" : "s"}` : "No definitions");
  if (s.warnings) out.push(`${s.warnings} parser warning${s.warnings === 1 ? "" : "s"}: ${s.warningReasons.slice(0, 3).join(", ")}${s.warningReasons.length > 3 ? ", …" : ""}`);
  return out;
}

// ── coverage bar ────────────────────────────────────────────────────────────────────────────────────────────────────────

/** The most cells the coverage bar draws; longer documents share a cell between neighbouring pages. */
export const MAX_CELLS = 120;

export interface Bucket { from: number; to: number }
export function buckets(pages: number, max = MAX_CELLS): Bucket[] {
  if (pages <= 0) return [];
  const size = Math.ceil(pages / max);
  return Array.from({ length: Math.ceil(pages / size) }, (_, i) => ({ from: i * size + 1, to: Math.min(pages, (i + 1) * size) }));
}

/** The review class of one page: what is still open wins over what is decided. */
export function reviewClass(s: PageStats): "pending" | "rejected" | "accepted" | "unreviewed" | null {
  const r = s.rules;
  return r.pending ? "pending" : r.rejected ? "rejected" : r.accepted ? "accepted" : r.unreviewed ? "unreviewed" : null;
}

export interface CellSummary {
  pages: number;
  /** Proportions to draw: a single page shows its rules, a group of pages the pages of each class. */
  segments: { accepted: number; pending: number; rejected: number; unreviewed: number };
  withRules: number;
  extraction: ExtractionState | "mixed";
  incomplete: boolean;
}

export function summarizeCell(stats: PageStats[]): CellSummary {
  const segments = { accepted: 0, pending: 0, rejected: 0, unreviewed: 0 };
  const states = new Set<ExtractionState>();
  let withRules = 0;
  for (const s of stats) {
    states.add(s.extraction);
    if (s.rules.total) withRules += 1;
    if (stats.length === 1) { segments.accepted = s.rules.accepted; segments.pending = s.rules.pending; segments.rejected = s.rules.rejected; segments.unreviewed = s.rules.unreviewed; }
    else { const c = reviewClass(s); if (c) segments[c] += 1; }
  }
  return { pages: stats.length, segments, withRules, extraction: states.size === 1 ? [...states][0] : "mixed", incomplete: states.has("incomplete") };
}

/** One line on a cell of the coverage bar (shown in the bar's status line while it is pointed at): its rules and extraction. */
export function describeCell(stats: PageStats[]): string {
  if (stats.length === 1) {
    const s = stats[0];
    const lines = describePage(s).filter((l) => !/definition|parser warning/i.test(l));
    return [`Page ${s.page}`, ...lines].join(" · ");
  }
  const c = summarizeCell(stats);
  const n = (f: (s: PageStats) => boolean) => stats.filter(f).length;
  const parts = [`Pages ${stats[0].page}–${stats[stats.length - 1].page}`, `${c.withRules} of ${c.pages} with extracted rules`];
  const open = n((s) => s.rules.pending > 0);
  if (open) parts.push(`${open} with pending rules`);
  const outside = n((s) => s.extraction === "outside");
  if (outside) parts.push(`${outside} not processed (outside the selected provisions)`);
  const inc = n((s) => s.extraction === "incomplete");
  if (inc) parts.push(`${inc} with an incomplete extraction`);
  return parts.join(" · ");
}

/** The coverage bar's resting line: on how many pages extracted rules are found, and what was not (fully) processed. Worded as where
 *  rules were found, never as how complete the regulation was captured: that is for the review to judge. */
export function summarize(cov: Coverage): string {
  const pages = cov.pages;
  const withRules = pages.filter((p) => p.rules.total > 0).length;
  const parts = [`Extracted rules on ${withRules} of ${pages.length} page${pages.length === 1 ? "" : "s"}`];
  const outside = pages.filter((p) => p.extraction === "outside").length;
  if (outside) parts.push(`${outside} not processed`);
  const incomplete = pages.filter((p) => p.extraction === "incomplete").length;
  if (incomplete) parts.push(`${incomplete} with an incomplete extraction`);
  if (cov.unplacedLostParts) parts.push(`${cov.unplacedLostParts} incomplete part${cov.unplacedLostParts === 1 ? "" : "s"} not shown on a page`);
  return parts.join(" · ");
}

// ── navigation ──────────────────────────────────────────────────────────────────────────────────────────────────────────

export type NavKind = "rule" | "definition" | "warning";
export const NAV_SINGULAR: Record<NavKind, string> = { rule: "passage with rules", definition: "definition", warning: "flagged passage" };

export interface NavItem {
  elementId: string;
  page: number;
  order: number;
  label: string;
  /** How many rules, definitions or warnings are on this passage. */
  count: number;
  /** A definition with its source here (for the Definitions view). */
  definitionId?: string;
}

/** The passages to go through for a kind, in document order (pages first). One entry per passage, however many rules it holds. */
export function navItems(kind: NavKind, model: DocumentModel, cov: Coverage, definitions: Definition[] | null): NavItem[] {
  const byId = new Map(model.elements.map((e) => [e.id, e]));
  const order = documentOrder(model);
  const entries = new Map<string, { count: number }>();
  const bump = (id: string) => { const e = entries.get(id); if (e) e.count += 1; else entries.set(id, { count: 1 }); };
  if (kind === "rule") {
    for (const [id, list] of cov.index.ruleSources) {
      const n = new Set(list.map((r) => r.ruleId)).size;
      if (n) entries.set(id, { count: n });
    }
  } else if (kind === "warning") for (const id of cov.index.warningReasons.keys()) bump(id);
  const items: NavItem[] = [];
  const add = (id: string, count: number, definitionId?: string) => {
    const e = byId.get(id);
    const page = firstPage(e);
    if (!e || page === null || page < 1 || page > model.source.num_pages) return;
    items.push({ elementId: id, page, order: order.get(id) ?? 0, label: legalReference(e, byId), count, definitionId });
  };
  if (kind === "definition") {
    // one stop per definition (a passage can define several terms), at the passage that states it
    for (const d of definitions ?? []) {
      const id = byId.has(d.provenance.anchorElementId) ? d.provenance.anchorElementId : d.provenance.elementIds.find((x) => byId.has(x));
      if (id) add(id, 1, d.id);
    }
  } else for (const [id, v] of entries) add(id, v.count);
  return items.sort((a, b) => a.page - b.page || a.order - b.order);
}

/** Where the reader is: the selected passage when the page shown is one of its pages, else the start of the shown page. */
export interface Position { page: number; order: number }
export function positionOf(selected: DocElement | null, page: number, order: Map<string, number>): Position {
  if (selected && selected.pages.includes(page)) return { page, order: order.get(selected.id) ?? -1 };
  return { page, order: -1 };
}

const after = (a: Position, b: Position) => a.page > b.page || (a.page === b.page && a.order > b.order);

/** The next (or previous) passage after `from`, going round at the ends; null when there is none. */
export function stepItem(items: NavItem[], from: Position, direction: 1 | -1): { item: NavItem; index: number } | null {
  if (!items.length) return null;
  let index = -1;
  if (direction === 1) index = items.findIndex((i) => after(i, from));
  else for (let k = items.length - 1; k >= 0; k--) if (after(from, items[k])) { index = k; break; }
  if (index < 0) index = direction === 1 ? 0 : items.length - 1;
  return { item: items[index], index };
}

/** Which of the stops the reader is on (1-based), or 0 when on none of them. A definition is matched by its id, a passage by its element. */
export const itemNumber = (items: NavItem[], selectedId: string | null, definitionId: string | null = null) =>
  definitionId && items.some((i) => i.definitionId) ? items.findIndex((i) => i.definitionId === definitionId) + 1 : selectedId ? items.findIndex((i) => i.elementId === selectedId) + 1 : 0;

/** The stop after (or before) the one the reader is on, going round; from anywhere else the next one in document order. */
export function stepFrom(items: NavItem[], current: number, from: Position, direction: 1 | -1): NavItem | null {
  if (!items.length) return null;
  if (current > 0) return items[(current - 1 + direction + items.length) % items.length];
  return stepItem(items, from, direction)?.item ?? null;
}

// ── highlight layers ────────────────────────────────────────────────────────────────────────────────────────────────────

/** The optional highlight layers; the selected passage is always highlighted. */
export interface Layers { rules: boolean; definitions: boolean; warnings: boolean }
export const DEFAULT_LAYERS: Layers = { rules: false, definitions: false, warnings: false };

/** The highlight of an element for the rules citing it: one rule gives its meaning (fill) and its review state (outline), several rules
 *  the plain highlight. The same meaning the selected element's highlight has. */
export function ruleGroup(boxes: HighlightGroup["boxes"], approximate: boolean, rules: Array<{ type: string | null; role: string; state: ReviewState | null; edited: boolean }>): HighlightGroup {
  const one = rules.length === 1 ? rules[0] : null;
  if (!one) return { boxes, approximate, title: rules.length > 1 ? `${rules.length} extracted rules cite this passage` : undefined };
  return { boxes, approximate, tone: toneOf(one.type, one.role), status: one.state && (one.role === "primary" || one.role === "definition") ? one.state : undefined, edited: one.edited };
}

/** The highlights of the enabled layers on one page. Only elements with boxes in the document data are drawn (never a guessed
 *  position); an element is drawn once, and the selected one is left to its own layer. */
export function layerGroups(page: number, layers: Layers, cov: Coverage, elements: Map<string, DocElement>, skip: ReadonlySet<string> | null): HighlightGroup[] {
  const out: HighlightGroup[] = [];
  const draw = (ids: string[] | undefined, make: (id: string, g: { boxes: HighlightGroup["boxes"]; approximate: boolean }) => HighlightGroup) => {
    for (const id of ids ?? []) {
      if (skip?.has(id)) continue;
      const g = highlightsOf(elements.get(id));
      if (g.boxes.some((b) => b.page_no === page && b.bbox)) out.push(make(id, g));
    }
  };
  if (layers.warnings) draw(cov.index.warnings.get(page), (id, g) => ({ ...g, warning: true, ambient: true, title: `Parser warning: ${(cov.index.warningReasons.get(id) ?? []).join(", ")}` }));
  if (layers.definitions) draw(cov.index.definitions.get(page), (_id, g) => ({ ...g, tone: "definition", ambient: true, title: "Source of a definition" }));
  if (layers.rules) draw(cov.index.rules.get(page), (id, g) => ({ ...ruleGroup(g.boxes, g.approximate, cov.index.ruleSources.get(id) ?? []), ambient: true }));
  return out;
}
