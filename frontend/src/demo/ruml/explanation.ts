// Reading a RUML result for people: which conditions decided it, with the values the engine used. Everything here only
// selects and formats what the backend reported (node statuses of the engine, the operators of the converter, the values
// of the explain request, the inputs); it computes no value and decides no status.
import { aggregateText, exactDifference, formula, readableName, readableTerm, withNames } from "./formula";
import type { InputIssue, InputValue, LeafExplanation, NodeTrace, RumlRecord, TermValue } from "./rumlApi";

const SEGMENT: Record<string, string> = { par: "§", art: "Art.", abs: "Abs.", satz: "Satz", nr: "Nr.", buchst: "Buchst.", lit: "Buchst.", anhang: "Anhang", anlage: "Anlage" };

/** The legal place of a source element id such as `doc/teil-2/par-6/abs-5`: "§ 6 Abs. 5" (paragraph key "§ 6"). */
export function legalPlace(src: string | null | undefined): { label: string; paragraph: string } | null {
  if (!src) return null;
  const parts: string[] = [];
  let paragraph = "";
  for (const seg of src.split("/")) {
    const m = /^([a-z]+)-(.+)$/.exec(seg);
    if (!m || !(m[1] in SEGMENT)) continue;
    const text = `${SEGMENT[m[1]]} ${m[2]}`;
    if (!paragraph && (m[1] === "par" || m[1] === "art" || m[1] === "anhang" || m[1] === "anlage")) paragraph = text;
    if (paragraph) parts.push(text);
  }
  return paragraph ? { label: parts.join(" "), paragraph } : null;
}

const OPS: Record<string, string> = { ">=": "≥", "<=": "≤", ">": ">", "<": "<", "==": "=", "!=": "≠", in: "is one of", not_in: "is none of" };
export const opText = (op: string) => OPS[op] ?? op;

export function termText(t: TermValue | undefined): string {
  if (!t || t.value === null || t.value === undefined) return "unknown";
  const unit = t.unit && t.unit !== "date" ? ` ${t.unit}` : "";
  return `${t.approximate ? "≈ " : ""}${t.value}${unit}`;
}

export function inputText(v: InputValue): string {
  if (v.items !== undefined) return `${v.items} item${v.items === 1 ? "" : "s"}`;
  if (typeof v.value === "boolean") return v.value ? "yes" : "no";
  if (v.value === null || v.value === undefined) return "unknown";
  return `${v.approximate ? "≈ " : ""}${String(v.value)}${v.unit && v.unit !== "date" ? ` ${v.unit}` : ""}`;
}

/** fact -> the datapoint's readable name, from the inputs the engine received. */
export function factNames(record: RumlRecord): Map<string, string> {
  const out = new Map<string, string>();
  for (const v of Object.values(record.inputValues ?? {})) if (v.fact && v.name && !out.has(v.fact)) out.set(v.fact, v.name);
  return out;
}

const FACT = /^[a-z_][\w]*(\.[a-z_][\w]*)+$/i;
/** A term that is computed from other values (arithmetic, min / max, aggregate), not a fact or a constant. */
export const isComputed = (t: TermValue) => t.source === "engine" && !FACT.test(t.label);

export interface WhyNode { node: NodeTrace; children: WhyNode[]; leaf?: LeafExplanation }

const operatorOf = (n: NodeTrace) => n.operator ?? (/^(AND|OR|NOT_AND|NOT_OR):/.exec(n.reason ?? "")?.[1] ?? null);

/** The children that justify a node's status under Kleene logic: why an AND is false (its false children), why an OR is
 *  true (its true children), why it is unknown (its unknown children); all children otherwise. */
function justifying(op: string, status: string, children: NodeTrace[]): NodeTrace[] {
  const has = (s: string) => children.filter((c) => c.status === s);
  const negated = op === "NOT_AND" || op === "NOT_OR";
  const inner = negated ? (status === "true" ? "false" : status === "false" ? "true" : "undefined") : status;
  const and = op === "AND" || op === "NOT_AND";
  if (inner === "undefined") return has("undefined");
  if (and) return inner === "false" ? has("false") : children;
  return inner === "true" ? has("true") : children;
}

export function whyTree(record: RumlRecord, root: string): WhyNode | null {
  const byPath = new Map(record.nodes.map((n) => [n.path, n]));
  const leaves = new Map((record.leaves ?? []).map((l) => [l.path, l]));
  const kids = new Map<string, NodeTrace[]>();
  for (const n of record.nodes) {
    const parent = n.path.includes(".") ? n.path.slice(0, n.path.lastIndexOf(".")) : null;
    if (parent) kids.set(parent, [...(kids.get(parent) ?? []), n]);
  }
  const build = (n: NodeTrace, depth: number): WhyNode => {
    const op = operatorOf(n);
    const children = kids.get(n.path) ?? [];
    if (!op || !children.length || depth > 40) return { node: n, children: [], leaf: leaves.get(n.path) };
    return { node: n, children: justifying(op, n.status, children).map((c) => build(c, depth + 1)) };
  };
  const start = byPath.get(root);
  return start ? build(start, 0) : null;
}

export function flattenLeaves(t: WhyNode | null, out: { leaf: WhyNode; ancestors: NodeTrace[] }[] = [], ancestors: NodeTrace[] = []) {
  if (!t) return out;
  if (!t.children.length) out.push({ leaf: t, ancestors });
  for (const c of t.children) flattenLeaves(c, out, [...ancestors, t.node]);
  return out;
}

const isCondition = (n: NodeTrace) => n.role.endsWith("-when") || n.role === "when";

export type Kind = "requirement" | "applicability" | "case" | "exception" | "review";
export type Tone = "ok" | "bad" | "neutral" | "unknown";

/** Which part of the rule a condition belongs to: the requirement itself, whether the rule applies, which case of the
 *  requirement is selected, an exception, or the part that asks a person to decide. */
export function kindOf(node: NodeTrace, ancestors: NodeTrace[]): Kind {
  const all = [...ancestors, node];
  if (all.some((n) => n.role.startsWith("change-"))) return "exception";
  if (all.some((n) => n.role === "cases-when")) return "case";
  if (node.path === "1.3" || node.path.startsWith("1.3.")) return "review";
  if (node.path.startsWith("1.1")) return "applicability";
  return "requirement";
}

/** The objects an aggregate (count, sum, min, max over a collection) read, with the item values the binding read. */
export interface Aggregate { term: TermValue; fact: string; items: { ref?: string; values?: Record<string, unknown> }[]; sources: string[] }

const AGGREGATE = /^(count|sum|min|max) \S+ in ([\w.]+):/;
function aggregatesOf(record: RumlRecord, terms: TermValue[]): Aggregate[] {
  const out: Aggregate[] = [];
  for (const term of terms) {
    const m = AGGREGATE.exec(term.label);
    if (!m) continue;
    const ev = Object.values(record.inputEvidence ?? {}).find((e) => (e as { fact?: string })?.fact === m[2]) as
      { items?: { ref?: string; values?: Record<string, unknown> }[]; sources?: string[] } | undefined;
    out.push({ term, fact: m[2], items: ev?.items ?? [], sources: ev?.sources ?? [] });
  }
  return out;
}

export interface Check { node: NodeTrace; kind: Kind; op?: string; left?: TermValue; right?: TermValue; leftLabel?: string; rightLabel?: string;
  comparisons: { op: string; left: string; right: string }[]; terms: TermValue[]; /** the operator node this condition is a child of */ via?: string; ancestorNegated?: boolean;
  calc: TermValue[]; unknown: TermValue[]; facts: TermValue[]; input?: InputValue; aggregates: Aggregate[] }

export function check(record: RumlRecord, w: WhyNode, ancestors: NodeTrace[] = []): Check {
  const terms = (w.leaf?.terms ?? []).map((id) => record.terms?.[id]).filter((t): t is TermValue => !!t);
  const byLabel = new Map(terms.map((t) => [t.label, t]));
  const cmp = w.leaf?.comparisons[0];
  const parent = ancestors[ancestors.length - 1];
  let negationCount = 0;

  for (let i = ancestors.length - 1; i >= 0; i--) {
    const ancestor = ancestors[i];
    const operator = operatorOf(ancestor);

    const childCount = record.nodes.filter(
      (n) => n.path.slice(
        0,
        n.path.lastIndexOf(".")
      ) === ancestor.path
    ).length;

    if (
      childCount !== 1 ||
      (operator !== "NOT_AND" && operator !== "NOT_OR")
    ) {
      break;
    }

    negationCount++;
  }

  const ancestorNegated = negationCount % 2 === 1;

  return { node: w.node, ancestorNegated, kind: kindOf(w.node, ancestors), via: parent ? operatorOf(parent) ?? undefined : undefined, op: cmp?.op, leftLabel: cmp?.left, rightLabel: cmp?.right,
    left: cmp ? byLabel.get(cmp.left) : undefined, right: cmp ? byLabel.get(cmp.right) : undefined,
    comparisons: w.leaf?.comparisons ?? [], terms,
    calc: terms.filter((t) => isComputed(t) && !(AGGREGATE.test(t.label) && aggregatesOf(record, [t])[0]?.items.length)),
    unknown: terms.filter((t) => t.source === "engine" && t.value === null),
    facts: terms.filter((t) => t.source === "engine" && !isComputed(t) && t.value !== null && t.label !== cmp?.left && t.label !== cmp?.right),
    input: cmp ? undefined : inputOfLeaf(record, w.node), aggregates: aggregatesOf(record, terms) };
}

/** The twin value a leaf that tests one boolean fact reads: its label is the fact (e.g. `treppe.hat_handlauf`), or,
 * when the leaf is titled with the legal sentence, the one input its expression tests (`treppe__hat_handlauf = true`). */
function inputOfLeaf(record: RumlRecord, node: NodeTrace): InputValue | undefined {
  const values = record.inputValues ?? {};
  const fact = bareFact(node.label);
  if (FACT.test(fact)) return Object.values(values).find((v) => v.fact === fact || (v.fact && fact.endsWith(v.fact)));
  const used = new Set(node.expression?.match(/[a-z_]\w*__\w+/gi) ?? []);
  const read = Object.keys(values).filter((k) => used.has(k));
  return used.size === 1 && read.length === 1 ? values[read[0]] : undefined;
}

const PREFIX = /^(dann|sonst|wenn|Bedingung|Fall \d+): /;
const bareFact = (label: string) => label.replace(PREFIX, "").replace(/^nicht \((.*)\)$/, "$1").trim();

const dedupe = (items: { leaf: WhyNode; ancestors: NodeTrace[] }[]) => {
  const seen = new Set<string>();
  return items.filter((l) => !seen.has(l.leaf.node.label) && !!seen.add(l.leaf.node.label));
};

/** The conditions that decided the result, with their values: the justifying leaves below the deciding node. Below the
 *  requirement, the conditions that only select a case are left out when a leaf of the requirement itself is there. */
export function decisiveChecks(record: RumlRecord, limit = 8): Check[] {
  const deciding = record.decidingNodePath;
  if (!deciding) return [];
  const all = flattenLeaves(whyTree(record, deciding));
  const own = all.filter((l) => !l.ancestors.some(isCondition) && !isCondition(l.leaf.node));
  return dedupe(own.length && !deciding.startsWith("1.1") ? own : all).slice(0, limit).map(({ leaf, ancestors }) => check(record, leaf, ancestors));
}

/** The conditions around the decision: whether the rule applies, which case of the requirement was selected, exceptions. */
export function contextChecks(record: RumlRecord, limit = 16): Check[] {
  const deciding = record.decidingNodePath;
  const fromCases = deciding && !deciding.startsWith("1.1")
    ? flattenLeaves(whyTree(record, deciding)).filter((l) => l.ancestors.some(isCondition) || isCondition(l.leaf.node)) : [];
  const fromApplicability = flattenLeaves(whyTree(record, "1.1"));
  return dedupe([...fromApplicability, ...fromCases]).slice(0, limit).map(({ leaf, ancestors }) => check(record, leaf, ancestors));
}

// ── what the page shows ──────────────────────────────────────────────────────────────────────────────────────────

const FLIP: Record<string, string> = { ">=": "<=", "<=": ">=", ">": "<", "<": ">" };
const RESULT: Record<Kind, [string, string]> = {
  requirement: ["Met", "Fails"], applicability: ["Met", "Not met"], case: ["Selected", "Not selected"], exception: ["Applies", "Does not apply"], review: ["Met", "Not met"],
};

export interface Row {
  path: string; kind: Kind; via?: string; label: string; required: string; actual: string; status: string; tone: Tone; result: string;
  /** the calculation behind a computed value: the term in notation, with the values, and the engine's result */
  calc?: { symbolic: string; numeric: string; value: string; side: "required" | "actual" };
  steps: { label: string; value: string }[];
  aggregates: Aggregate[]; unknown: string[]; shortfall?: { text: string; fails: boolean };
}

const valueOf = (t: TermValue | undefined) => (t && t.value !== null ? termText(t) : "unknown");

/** One row (or, for a leaf with several comparisons, several) of the conditions table. */
export function rowsOf(c: Check, names: ReadonlyMap<string, string>, values: ReadonlyMap<string, string>): Row[] {
  const labelNegated = /^nicht \(/.test(
    c.node.label.replace(PREFIX, "")
  );

  const parentNegated =
    c.comparisons.length === 0 &&
    FACT.test(bareFact(c.node.label)) &&
    c.ancestorNegated === true;

  const negated = labelNegated !== parentNegated;

  const status = parentNegated
    ? c.node.status === "true"
      ? "false"
      : c.node.status === "false"
        ? "true"
        : c.node.status
    : c.node.status;

  const [okWord, badWord] = RESULT[c.kind];
  const result = status === "true" ? okWord : status === "false" ? badWord : "Unknown";
  const tone: Tone = status === "true" ? "ok" : status === "false" ? (c.kind === "requirement" ? "bad" : "neutral") : "unknown";
  const steps = c.calc.map((t) => ({ label: readableTerm(t.label, names), value: termText(t) }));
  const aggregates = c.aggregates.filter((a) => a.items.length > 0);
  const base = { path: c.node.path, kind: c.kind, via: c.via, status, tone, result, steps, aggregates, unknown: c.unknown.map((t) => readableTerm(t.label, names)) };
  const byLabel = new Map(c.terms.map((t) => [t.label, t]));
  if (c.comparisons.length === 0) {
    const fact = bareFact(c.node.label);
    const label = FACT.test(fact) ? readableName(fact, names) : readableTerm(c.node.label.replace(PREFIX, ""), names);
    return [{ ...base, label, required: negated ? "no" : "yes", actual: c.input ? inputText(c.input) : "—" }];
  }
  return c.comparisons.map((cmp, i) => {
    let [a, b, op] = [cmp.left, cmp.right, cmp.op];
    const ta = byLabel.get(a), tb = byLabel.get(b);
    // the twin's value is the actual one; a rule constant on the left is the required one
    if (ta?.source === "rule" && tb?.source !== "rule" && op in FLIP) [a, b, op] = [b, a, FLIP[op]];
    const actual = byLabel.get(a), required = byLabel.get(b);
    const comp = [actual, required].find((t) => t && isComputed(t) && formula(t.label, names, values));
    const f = comp ? formula(comp.label, names, values) : null;
    const requiredText = op === "in" || op === "not_in" ? `${opText(op)} ${readableTerm(b, names)}` : `${opText(op)} ${required ? valueOf(required) : readableTerm(b, names)}`;
    const row: Row = { ...base, steps: i === 0 ? steps : [], aggregates: i === 0 ? aggregates : [], unknown: i === 0 ? base.unknown : [],
      label: aggregateText(a, names) ?? (FACT.test(a) ? readableName(a, names) : readableTerm(a, names)),
      required: requiredText, actual: actual ? valueOf(actual) : readableTerm(a, names), result: i === 0 ? result : "" };
    if (comp && f && comp.value !== null) row.calc = { ...f, value: termText(comp), side: comp === required ? "required" : "actual" };
    const gap = actual && required && actual.value !== null && required.value !== null && actual.unit === required.unit && !actual.approximate && !required.approximate && status !== "undefined"
      ? shortfall(op, actual, required, status === "true") : undefined;
    if (gap && c.kind === "requirement") row.shortfall = gap;
    return row;
  });
}

/** How far an actual value is from the required one (exact decimal difference of the two values the engine reported). */
function shortfall(op: string, actual: TermValue, required: TermValue, holds: boolean): { text: string; fails: boolean } | undefined {
  if (!(op in FLIP)) return undefined;
  const upper = op === "<=" || op === "<"; // the actual value must not be larger
  const diff = upper ? exactDifference(actual.value!, required.value!) : exactDifference(required.value!, actual.value!);
  if (diff === null) return undefined;
  const unit = actual.unit && actual.unit !== "date" ? ` ${actual.unit}` : "";
  const gap = diff.replace(/^-/, "");
  if (gap === "0") return undefined;
  if (!holds) return { text: upper ? `exceeds the limit by ${gap}${unit}` : `${gap}${unit} below the requirement`, fails: true };
  return { text: upper ? `${gap}${unit} below the limit` : `${gap}${unit} above the requirement`, fails: false };
}

/** fact -> text of the value the engine reported for it (from the explain request), for showing a term with its values. */
export function factValues(record: RumlRecord): Map<string, string> {
  const out = new Map<string, string>();
  for (const t of Object.values(record.terms ?? {})) if (t.source === "engine" && t.value !== null && FACT.test(t.label)) out.set(t.label, termText(t));
  return out;
}

export interface Summary {
  /** the conditions that decided the result */
  rows: Row[];
  /** rows that belong to the applicability, the selected case and the exceptions, without those already in `rows` */
  context: Row[];
  /** the one numeric comparison the two cards show, when the result rests on exactly one */
  single: Row | null;
  /** missing data that prevents a decision, and values that are unknown but did not decide anything */
  blocking: string[];
  nonDecisive: string[];
}

export function summarize(record: RumlRecord): Summary {
  const names = factNames(record);
  const values = factValues(record);
  const rows = decisiveChecks(record).flatMap((c) => rowsOf(c, names, values));
  const have = new Set(rows.map((r) => r.label + r.required));
  const context = contextChecks(record).flatMap((c) => rowsOf(c, names, values)).filter((r) => !have.has(r.label + r.required));
  const single = rows.length === 1 && rows[0].required.match(/^[≥≤><=≠]/) && rows[0].actual !== "—" ? rows[0] : null;
  // Missing data blocks the result when an unknown condition reads it: every unknown leaf below an unknown node, from the
  // root down (an unknown applicability does not make an unknown requirement's data unnecessary: both are still to be
  // decided). A leaf below a decided node did not matter. Leaves name their data by fact (labels) and by datapoint
  // (the converter's expressions: `fact__datapoint`, `…__recorded`).
  const issues = record.inputIssues.filter((i) => i.code !== "unconfirmed_mapping");
  const unknownLeaves = ["1", "1.1", record.decidingNodePath ?? ""]
    .flatMap((root) => flattenLeaves(whyTree(record, root)))
    .filter(({ leaf }) => leaf.node.status === "undefined");
  const facts = new Set<string>();
  const datapoints = new Set<string>();
  for (const { leaf } of unknownLeaves) {
    const labels = [leaf.node.label, ...(leaf.leaf?.comparisons ?? []).flatMap((c) => [c.left, c.right]),
      ...(leaf.leaf?.terms ?? []).map((id) => record.terms?.[id]?.label ?? "")];
    for (const label of labels) for (const fact of label.match(/[a-z_]\w*(?:\.[a-z_]\w*)+/gi) ?? []) facts.add(fact);
    for (const id of leaf.node.expression?.match(/[a-z_]\w*__\w+/gi) ?? []) datapoints.add(id);
  }
  const reads = (i: InputIssue) => (!!i.fact && facts.has(i.fact))
    || (!!i.datapoint && [...datapoints].some((d) => d === i.datapoint || d.startsWith(`${i.datapoint}__`)));
  const traced = facts.size > 0 || datapoints.size > 0;
  const blocking = record.validationStatus !== "needs_data" ? []
    : [...new Set(issues.filter((i) => !traced || !i.fact || reads(i)).map((i) => i.message))];
  const nonDecisive = [...new Set(issues.map((i) => i.message).filter((m) => !blocking.includes(m)))];
  return { rows, context, single, blocking, nonDecisive };
}

export { withNames };

/** A finding's place in the result list: for search and the paragraph filter. */
export function findingPlace(record: RumlRecord | undefined, src: string[] | undefined) {
  const place = legalPlace(src?.[0] ?? record?.src?.[0]);
  return { place, objectName: record?.objectName ?? null };
}
