// The Compliance Analysis workspace's view of a validation report: its rows, the counts per status, groups for the overview and
// the numbers a threshold bar may show. Everything here only arranges what the engine reported: no status is decided, recomputed
// or changed, and a value the report does not hold stays absent.
import type { Citation } from "../citation";
import type { FindingInfo, ValidationFinding, ValidationStatus } from "../RuleValidationResults";

/** One row of the results: a RUML finding (rule × twin object) or a SHACL rule with its findings. */
export interface ResultItem {
  id: string;
  status: ValidationStatus;
  citation: string;
  requirement: string;
  /** what was found in the twin; null when the finding names no value */
  observed: string | null;
  explanation: string;
  sourceLabel?: string;
  provenanceLabel?: string;
  /** SHACL: every finding of the rule (the row's status is the worst of them) */
  findings?: ValidationFinding[];
  /** SHACL: undecided, but the shape reported a violation that is not confirmed */
  possibleViolation?: boolean;
  /** the engine's finding behind the row */
  finding: ValidationFinding;
}

export type Filter = ValidationStatus | "all";
export type StatusCounts = Record<ValidationStatus, number>;

/** Most severe first: the order of the tiles, the donut and the default sort. */
export const STATUS_ORDER: ValidationStatus[] = ["fail", "needs_data", "pass", "not_applicable"];

export const STATUS_META: Record<ValidationStatus, { label: string; symbol: string; hint: string }> = {
  fail: { label: "Non-compliant", symbol: "×", hint: "The engine found the requirement not met" },
  needs_data: { label: "Needs review", symbol: "?", hint: "Undecided: data is missing or unconfirmed, or a person has to check it" },
  pass: { label: "Compliant", symbol: "✓", hint: "The engine found the requirement met" },
  not_applicable: { label: "Not applicable", symbol: "–", hint: "The rule does not apply here" },
};

/** What an undecided result is called when the shape reported a violation that is not confirmed: a hint to check, no non-compliance. */
export const POSSIBLE_VIOLATION = { label: "Possible violation", symbol: "!" };
export const isPossibleViolation = (f: Pick<ValidationFinding, "status" | "provenance">) => f.status === "needs_data" && !!f.provenance?.unverifiedViolation;
/** Why a reported violation is only a possible one. */
export const unconfirmedReason = (f: Pick<ValidationFinding, "provenance"> | null | undefined) =>
  !f?.provenance?.shapeVerified ? "the generated SHACL shape has not been verified against the rule"
    : f.provenance.undecidedReasons?.includes("recommendation") ? "the rule is a recommendation"
    : "the twin does not settle whether the rule applies to the object or an exception excuses it";
export const statusLabel = (status: ValidationStatus, possible = false) => (possible ? POSSIBLE_VIOLATION : STATUS_META[status]).label;

export function countStatuses(items: ReadonlyArray<{ status: ValidationStatus }>): StatusCounts {
  const out: StatusCounts = { fail: 0, needs_data: 0, pass: 0, not_applicable: 0 };
  for (const item of items) out[item.status] = (out[item.status] ?? 0) + 1;
  return out;
}

/** Why nothing was decided, when a whole run ended that way: neither met nor violated anywhere, and most open findings give one and the
 *  same reason (such as an engine without its language model). Said once above the results instead of only inside each of them. */
export function undecidedRun(findings: ReadonlyArray<Pick<ValidationFinding, "status" | "explanation" | "provenance">>): { reason: string; count: number } | null {
  if (!findings.length || findings.some((f) => f.status === "pass" || f.status === "fail" || isPossibleViolation(f))) return null;
  const reasons = new Map<string, number>();
  for (const f of findings) if (f.status === "needs_data" && f.explanation) reasons.set(f.explanation, (reasons.get(f.explanation) ?? 0) + 1);
  const [reason, count] = [...reasons].sort((a, b) => b[1] - a[1])[0] ?? ["", 0];
  return count > 1 && count > findings.length / 2 ? { reason, count } : null;
}

/** A share with its one decimal, or "–" without a denominator. */
export const share = (n: number, of: number) => (of ? `${((n / of) * 100).toFixed(1)} %` : "–");
/** Counts in the workspace's language: "1,515", like the shares beside them ("2.3 %"), whatever the browser locale. */
export const fmt = (n: number) => n.toLocaleString("en");
export const plural = (n: number, one: string, many = `${one}s`) => `${fmt(n)} ${n === 1 ? one : many}`;

export function shortIri(iri: string | null | undefined): string {
  if (!iri) return "";
  const hashIdx = iri.lastIndexOf("#");
  if (hashIdx >= 0 && hashIdx < iri.length - 1) return iri.slice(hashIdx + 1);
  const slashIdx = iri.lastIndexOf("/");
  return slashIdx >= 0 && slashIdx < iri.length - 1 ? iri.slice(slashIdx + 1) : iri;
}

/** The value a finding reports, or null. A SHACL constraint on the object itself reports the object as its own value: that is no
 *  measured value, and the object is already named beside it. */
export const observedOf = ({ observed, provenance }: Pick<ValidationFinding, "observed" | "provenance">): string | null =>
  observed && observed !== provenance?.focusNodeIri ? observed : null;

// ── rows of an engine report ────────────────────────────────────────────────────────────────────────────────────────

/** RUML: one row per finding (one rule and one twin object), exactly as reported. */
export function findingItem(finding: ValidationFinding): ResultItem {
  return { id: finding.id, status: finding.status, citation: finding.citation ?? finding.ruleId,
    requirement: finding.expected ?? finding.title, observed: observedOf(finding), explanation: finding.explanation, finding };
}

const RANK: Record<ValidationStatus, number> = { fail: 3, needs_data: 2, pass: 1, not_applicable: 0 };
/** A possible violation goes before the other undecided results. */
const severity = (status: ValidationStatus, possible = false) => RANK[status] + (possible ? 0.5 : 0);

/** What a SHACL rule row counts. A finding is one violation the shape reported, and one twin object can violate a rule several
 *  times, so the objects are counted by their identifier and never taken from the number of findings. */
interface TwinCounts {
  /** reported by a verified shape, or else possible ones (`confirmed` tells which) */
  violations: number;
  confirmed: boolean;
  /** the different twin objects with a violation; 0 when the findings name none */
  failing: number;
  /** the twin objects the shape was run on; null when no shape was run for the rule */
  checked: number | null;
}
export function twinCounts(findings: ValidationFinding[]): TwinCounts {
  const confirmed = findings.some((f) => f.status === "fail");
  const failed = findings.filter(confirmed ? (f) => f.status === "fail" : isPossibleViolation);
  return {
    violations: failed.length,
    confirmed,
    failing: new Set(failed.map((f) => f.provenance?.focusNodeIri).filter(Boolean)).size,
    checked: findings.find((f) => typeof f.provenance?.targetCount === "number")?.provenance?.targetCount ?? null,
  };
}
/** "12 of 139 checked objects do not conform"; null when the findings name no object. */
export function failingText({ failing, checked, confirmed }: TwinCounts): string | null {
  if (!failing) return null;
  const verb = confirmed ? (failing === 1 ? "does not conform" : "do not conform") : "may not conform";
  return checked && failing <= checked ? `${fmt(failing)} of ${plural(checked, "checked object")} ${verb}` : `${plural(failing, "twin object")} ${verb}`;
}
/** "47 findings on 33 objects": the violations of a rule and where they are. */
export const violationText = ({ violations, failing, confirmed }: TwinCounts) => `${plural(violations, confirmed ? "finding" : "possible violation")}${failing ? ` on ${plural(failing, "object")}` : ""}`;

/** SHACL: one row per rule; its status is the worst status of its findings (as the SHACL report has always been shown). */
export function groupFindingsByRule(findings: ValidationFinding[]): ResultItem[] {
  const grouped = new Map<string, ValidationFinding[]>();
  for (const f of findings) {
    const key = f.ruleId || f.id;
    const list = grouped.get(key);
    if (list) list.push(f);
    else grouped.set(key, [f]);
  }
  return Array.from(grouped.entries()).map(([ruleId, list]) => {
    const sorted = [...list].sort((a, b) => severity(b.status, isPossibleViolation(b)) - severity(a.status, isPossibleViolation(a)));
    const primary = sorted[0];
    const counts = twinCounts(list);
    const prov = primary.provenance;
    const pages = prov?.pdfPages?.length ? `PDF p. ${prov.pdfPages.join(", ")}` : "";
    const elems = prov?.elementIds?.length ? prov.elementIds.join(", ") : "";
    const legalParts = [primary.citation, pages, elems].filter(Boolean);
    const engineParts: string[] = [];
    if (prov?.shapeId) engineParts.push(`SHACL (${prov.cacheStatus ?? "generated"})`);
    else if (prov?.cacheStatus) engineParts.push(prov.cacheStatus);
    if (counts.checked) engineParts.push(`${plural(counts.checked, "twin object")} checked`);
    return {
      id: ruleId,
      status: primary.status,
      citation: primary.citation || ruleId,
      requirement: primary.title,
      observed: counts.violations > 1 ? null : observedOf(primary), // each finding has its own value: they are listed in the evidence
      explanation: counts.violations > 1 ? `${violationText(counts)}. Example: ${primary.explanation}` : primary.explanation,
      sourceLabel: legalParts.join(" · ") || ruleId,
      provenanceLabel: engineParts.join(" · ") || (primary.status === "not_applicable" ? "Triage skip" : "LLM / Evaluator"),
      findings: list,
      possibleViolation: isPossibleViolation(primary),
      finding: primary,
    };
  });
}

// ── legal places, groups and order ──────────────────────────────────────────────────────────────────────────────────

/** "§ 6 Abs. 5" or "Art. 5" in a citation: its paragraph key ("§ 6"), for reports whose engine names no legal place. */
export function citationParagraph(text: string | null | undefined): string | null {
  const m = /(§|Art\.?)\s*(\d+[a-z]?)/i.exec(text ?? "");
  return m ? `${m[1] === "§" ? "§" : "Art."} ${m[2]}` : null;
}

export const paragraphOrder = (p: string) => {
  const m = /(\d+)([a-z]?)/.exec(p);
  return m ? Number(m[1]) * 100 + (m[2] ? m[2].charCodeAt(0) - 96 : 0) : 1e9;
};

/** What the engine knows about a row (name, place, type of its object), with the text the search looks in. */
export type RowInfo = FindingInfo & { search: string; paragraph: string | null };

/** `placeOf`: how the open document cites a source element; it goes before what the engine makes of the element's id. */
export function rowInfo(item: ResultItem, describe?: (finding: ValidationFinding) => FindingInfo, placeOf?: (elementId: string) => Citation | null): RowInfo {
  const f = item.finding;
  const engine = describe ? describe(f) : {};
  const cited = f.provenance?.elementIds?.[0] ?? f.citation;
  const d = { ...engine, place: (cited && placeOf?.(cited)) || engine.place };
  const paragraph = d.place?.paragraph ?? citationParagraph(item.citation);
  const search = [f.ruleId, d.place?.label, f.provenance?.focusNodeIri, d.objectName, d.objectType, f.title, item.citation, item.requirement]
    .filter(Boolean).join(" ").toLowerCase();
  return { ...d, search, paragraph };
}

/** Whether a row matches the search: "§ 6" or "Art. 5" means that paragraph exactly; every other word must occur. */
export function matchesQuery(info: RowInfo | undefined, query: string): boolean {
  let rest = query.trim().toLowerCase();
  if (!rest) return true;
  const legal = /(§|art\.?)\s*(\d+[a-z]?)/.exec(rest);
  if (legal) {
    const wanted = `${legal[1] === "§" ? "§" : "art."} ${legal[2]}`;
    if (info?.paragraph?.toLowerCase() !== wanted) return false;
    rest = rest.replace(legal[0], " ");
  }
  return rest.split(/\s+/).filter(Boolean).every((w) => info?.search.includes(w));
}

export type GroupDim = "paragraph" | "objectType" | "object";
export const GROUP_LABEL: Record<GroupDim, string> = { paragraph: "Legal paragraph", objectType: "Object type", object: "Evaluated object" };

export function groupKey(dim: GroupDim, info: RowInfo | undefined): string | null {
  if (!info) return null;
  if (dim === "paragraph") return info.paragraph ?? null;
  if (dim === "objectType") return info.objectType ?? null;
  return info.objectName ?? null;
}

export interface GroupRow { key: string; counts: StatusCounts; total: number }

/** The rows per group, the groups with the most non-compliant (then undecided) results first; paragraphs in legal order on a tie. */
export function groupRows(items: ResultItem[], dim: GroupDim, infoOf: (id: string) => RowInfo | undefined): GroupRow[] {
  const groups = new Map<string, ResultItem[]>();
  for (const item of items) {
    const key = groupKey(dim, infoOf(item.id));
    if (!key) continue;
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.entries()].map(([key, list]) => ({ key, counts: countStatuses(list), total: list.length }))
    .sort((a, b) => b.counts.fail - a.counts.fail || b.counts.needs_data - a.counts.needs_data
      || (dim === "paragraph" ? paragraphOrder(a.key) - paragraphOrder(b.key) : b.total - a.total) || a.key.localeCompare(b.key));
}

/** The groupings worth offering: at least two groups, and most rows have a key. */
export function availableDims(items: ResultItem[], infoOf: (id: string) => RowInfo | undefined): GroupDim[] {
  return (["paragraph", "objectType", "object"] as GroupDim[]).filter((dim) => {
    const keys = items.map((i) => groupKey(dim, infoOf(i.id)));
    const known = keys.filter(Boolean);
    return new Set(known).size >= 2 && known.length >= items.length / 2;
  });
}

export type SortOrder = "severity" | "legal" | "rule";
export const SORT_LABEL: Record<SortOrder, string> = { severity: "Most severe first", legal: "Legal order", rule: "Rule ID" };

export function sortItems(items: ResultItem[], order: SortOrder, infoOf: (id: string) => RowInfo | undefined): ResultItem[] {
  const legal = (a: ResultItem, b: ResultItem) => {
    const pa = infoOf(a.id)?.paragraph, pb = infoOf(b.id)?.paragraph;
    return (pa ? paragraphOrder(pa) : 1e9) - (pb ? paragraphOrder(pb) : 1e9)
      || (infoOf(a.id)?.place?.label ?? a.citation).localeCompare(infoOf(b.id)?.place?.label ?? b.citation, undefined, { numeric: true });
  };
  const rule = (a: ResultItem, b: ResultItem) => a.finding.ruleId.localeCompare(b.finding.ruleId, undefined, { numeric: true });
  const list = [...items];
  // a stable sort: within the same key the engine's own order stays
  if (order === "severity") return list.sort((a, b) => severity(b.status, b.possibleViolation) - severity(a.status, a.possibleViolation));
  if (order === "legal") return list.sort((a, b) => legal(a, b) || rule(a, b));
  return list.sort(rule);
}

// ── a numeric comparison the engine reported ───────────────────────────────────────────────────────────────────────

/** The one comparison a result rests on, as the engine's explanation reported it (RUML), already in words and units. */
export interface Comparison {
  /** "requirement", or the condition under which the rule applies */
  kind: "requirement" | "applicability";
  label: string;
  required: string;
  actual: string;
  /** the engine's outcome of this comparison: ok (holds), bad (fails), neutral, unknown */
  tone: "ok" | "bad" | "neutral" | "unknown";
  /** how far the actual value is from the limit, as the explanation computed it from the engine's values */
  shortfall?: { text: string; fails: boolean };
  /** the rule forbids this condition (a prohibition): `required` is then its allowed side */
  forbidden?: string;
}

/** Whether a comparison's outcome agrees with the engine's status of the result. Only an agreeing one is coloured or drawn as a
 *  threshold: the presentation never shows a result differently from how the engine decided it. */
export function agreesWith(comparison: Comparison, status: ValidationStatus): boolean {
  if (comparison.kind !== "requirement") return true;
  if (status === "fail") return comparison.tone === "bad";
  if (status === "pass") return comparison.tone === "ok";
  return comparison.tone === "unknown";
}

export interface Threshold { op: "≤" | "<" | "≥" | ">"; limit: number; actual: number; unit: string; limitText: string; actualText: string }

const NUMBER = String.raw`(-?\d+(?:\.\d+)?)`;
const REQUIRED = new RegExp(String.raw`^([≤<≥>])\s*${NUMBER}(?:\s+(\S.*))?$`);
const ACTUAL = new RegExp(String.raw`^${NUMBER}(?:\s+(\S.*))?$`);

/** A required limit and an actual value that a bar can show: an ordering comparison of two exact numbers in the same unit. Anything
 *  else (approximate values, lists, yes/no, different units, text) gives null: the bar is never forced onto it. */
export function thresholdOf(required: string, actual: string): Threshold | null {
  const r = REQUIRED.exec(required.trim());
  const a = ACTUAL.exec(actual.trim());
  if (!r || !a) return null;
  const unit = r[3] ?? "", actualUnit = a[2] ?? "";
  if (unit !== actualUnit) return null;
  const limit = Number(r[2]), value = Number(a[1]);
  if (!Number.isFinite(limit) || !Number.isFinite(value) || limit < 0 || value < 0) return null;
  return { op: r[1] as Threshold["op"], limit, actual: value, unit, limitText: `${r[2]}${unit ? ` ${unit}` : ""}`, actualText: `${a[1]}${unit ? ` ${unit}` : ""}` };
}

/** Positions on a scale from 0 with a little room above the larger value (percent of the track). */
export function thresholdScale(t: Threshold): { limitPct: number; actualPct: number } {
  const max = Math.max(t.limit, t.actual) * 1.2 || 1;
  return { limitPct: (t.limit / max) * 100, actualPct: (t.actual / max) * 100 };
}
