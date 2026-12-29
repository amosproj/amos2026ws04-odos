// A RUML result explained for people, from what the engine and the twin binding reported: whether the rule applies, which
// twin values were read (and how they became the values the rule used), which requirement or forbidden condition was
// checked, and why the status is what it is. Pure selection and wording: no value is computed here, no status is decided,
// and the node statuses are read with the operators the converter wrote (a forbidden state under NOT_AND / NOT_OR is
// shown as forbidden, never as "met"). The original twin JSON is only walked along the paths the binding recorded.
import type { Comparison } from "../compliance/model";
import { flattenLeaves, inputText, whyTree, type Row, type Summary } from "./explanation";
import { exactDifference } from "./formula";
import type { InputValue, NodeTrace, RumlRecord } from "./rumlApi";

// ── negation: forbidden states ──────────────────────────────────────────────────────────────────────────────────────

const operatorOf = (n: NodeTrace) => n.operator ?? (/^(AND|OR|NOT_AND|NOT_OR):/.exec(n.reason ?? "")?.[1] ?? null);
const isNot = (n: NodeTrace) => { const op = operatorOf(n); return op === "NOT_AND" || op === "NOT_OR"; };
const parentPath = (path: string) => (path.includes(".") ? path.slice(0, path.lastIndexOf(".")) : null);

/** Whether a node is read negated: an odd number of NOT_AND / NOT_OR operators above it (a forbidden state is a requirement
 *  that holds when the state does NOT occur). */
export function negatedAt(record: RumlRecord, path: string): boolean {
  let flips = 0;
  for (const n of record.nodes) if (n.path !== path && path.startsWith(`${n.path}.`) && isNot(n)) flips++;
  return flips % 2 === 1;
}

/** The NOT operators with a single child directly above a node (the ones the conditions table already reads into a yes/no
 *  requirement: `explanation.ts` check()/rowsOf()). Counted the same way, so the two readings never disagree. */
function directNots(record: RumlRecord, path: string): number {
  const byPath = new Map(record.nodes.map((n) => [n.path, n]));
  const childCount = (p: string) => record.nodes.filter((n) => parentPath(n.path) === p).length;
  let count = 0;
  for (let p = parentPath(path); p; p = parentPath(p)) {
    const n = byPath.get(p);
    if (!n || childCount(p) !== 1 || !isNot(n)) break;
    count++;
  }
  return count;
}

const NEGATED_OP: Record<string, string> = { ">": "≤", "≥": "<", "<": "≥", "≤": ">", "=": "≠", "≠": "=", "is one of": "is none of", "is none of": "is one of" };
const OP_PREFIX = /^(is one of|is none of|[≥≤><=≠])\s*/;

/** The allowed side of a forbidden comparison ("> 15 m" is forbidden: "≤ 15 m" is allowed), and how far the actual value is
 *  from it, from the two exact values the engine reported. Logic only: not (a > b) is a ≤ b. */
export function allowedSide(required: string, actual: string, violated: boolean): { required: string; shortfall?: Comparison["shortfall"] } | null {
  const m = OP_PREFIX.exec(required);
  if (!m || !(m[1] in NEGATED_OP)) return null;
  const op = NEGATED_OP[m[1]];
  const rest = required.slice(m[0].length);
  const out: { required: string; shortfall?: Comparison["shortfall"] } = { required: `${op} ${rest}` };
  const lim = /^(-?\d+(?:\.\d+)?)(?:\s+(\S.*))?$/.exec(rest), act = /^(-?\d+(?:\.\d+)?)(?:\s+(\S.*))?$/.exec(actual);
  if (lim && act && (lim[2] ?? "") === (act[2] ?? "") && "≤<≥>".includes(op)) {
    const upper = op === "≤" || op === "<";
    const diff = (upper ? exactDifference(act[1], lim[1]) : exactDifference(lim[1], act[1]))?.replace(/^-/, "");
    const unit = lim[2] ? ` ${lim[2]}` : "";
    if (diff && diff !== "0") out.shortfall = violated
      ? { text: upper ? `exceeds the limit by ${diff}${unit}` : `${diff}${unit} below the requirement`, fails: true }
      : { text: upper ? `${diff}${unit} below the limit` : `${diff}${unit} above the requirement`, fails: false };
  }
  return out;
}

const FACT = /^[a-z_][\w]*(\.[a-z_][\w]*)+$/i; // as in explanation.ts
const PREFIX = /^(dann|sonst|wenn|Bedingung|Fall \d+): /;
const bareFact = (label: string) => label.replace(PREFIX, "").replace(/^nicht \((.*)\)$/, "$1").trim();

/** A condition row as people should read it. Inside a forbidden state: `forbidden` names the forbidden comparison and
 *  `required` its allowed side; `part` marks one part of a forbidden condition with several parts. `result` and `tone`
 *  then say whether the forbidden condition is present (never "Met" in green for a forbidden state that occurs). */
export interface ShownRow extends Row { forbidden?: string; part?: boolean }

export function presentRow(record: RumlRecord, row: Row): ShownRow {
  if (row.kind !== "requirement" || !negatedAt(record, row.path)) return row;
  const node = record.nodes.find((n) => n.path === row.path);
  const unknown = row.status !== "true" && row.status !== "false";
  if (!OP_PREFIX.test(row.required)) {
    // a yes/no condition: the table already reads it as the requirement when a single NOT sits right above a fact
    const flipped = !!node && FACT.test(bareFact(node.label)) && directNots(record, row.path) % 2 === 1;
    if (flipped) return row;
    const raw = node?.status ?? row.status;
    return { ...row, part: true, shortfall: undefined,
      result: raw === "true" ? "Present" : raw === "false" ? "Not present" : "Unknown",
      tone: raw === "true" ? "bad" : raw === "false" ? "ok" : "unknown" };
  }
  const holds = row.status === "true";
  const allowed = allowedSide(row.required, row.actual, holds);
  return { ...row, forbidden: row.required, required: allowed?.required ?? `not ${row.required}`,
    result: unknown ? "Unknown" : holds ? "Present" : "Not present", tone: unknown ? "unknown" : holds ? "bad" : "ok", shortfall: allowed?.shortfall };
}

// ── the twin values: read, derived, converted, used ─────────────────────────────────────────────────────────────────

interface RawEvidence { fact?: string; path?: string[]; derive?: string | null; part?: string | null; value?: unknown;
  items?: { ref?: string; values?: Record<string, unknown> }[]; sources?: string[] }

export interface TwinValue {
  datapoint: string;
  fact: string | null;
  name: string;
  /** the value the rule used (after the mapping's derivation and conversion), as people read it */
  used: string;
  unknown: boolean;
  /** what the binding read from the twin: the value at the end of the path, or the derived value (`derive`), before any
   *  value conversion of the mapping; null when the binding recorded none */
  read: string | null;
  derive: string | null;
  /** the value is one operand of a composite fact (e.g. a subtraction): which one */
  part: string | null;
  /** relationship steps from the first source object; `^name` is the inverse relation (listed in `name` of …) */
  path: string[];
  sources: string[];
  items: { ref?: string; values?: Record<string, unknown> }[] | null;
  /** read and used differ in a way only the mapping's value conversion explains (e.g. a boolean the mapping negates) */
  converted: boolean;
  /** read by a condition that decided the result */
  decisive: boolean;
}

const DERIVE: Record<string, string> = { sum: "sum", min: "smallest value", max: "largest value", count: "number of objects",
  any: "whether any object has it", present: "whether a value is present", positive: "whether the value is positive" };
export const deriveText = (derive: string) => DERIVE[derive] ?? derive;

function readText(v: unknown): string | null {
  if (v === undefined) return null;
  if (v === null) return "nothing (no value)";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number" || typeof v === "string") return String(v);
  return JSON.stringify(v);
}

/** Whether the value the binding read and the value the rule used differ beyond notation ("14.0" and 14 are the same). */
function differs(read: unknown, used: InputValue): boolean {
  if (used.items !== undefined || read === undefined || used.value === undefined || used.value === null) return false;
  if (typeof read === "boolean" || typeof used.value === "boolean") return read !== used.value;
  const a = Number(read), b = Number(used.value);
  if (Number.isFinite(a) && Number.isFinite(b)) return a !== b;
  return String(read) !== String(used.value);
}

/** The datapoints and facts the deciding conditions read (their expressions name datapoints, their labels and terms facts). */
function decisiveNames(record: RumlRecord): { datapoints: Set<string>; facts: Set<string> } {
  const datapoints = new Set<string>(), facts = new Set<string>();
  const roots = [record.decidingNodePath, record.decidingNodePath?.startsWith("1.1") ? null : "1.1"].filter((p): p is string => !!p);
  for (const root of roots) for (const { leaf } of flattenLeaves(whyTree(record, root))) {
    for (const id of leaf.node.expression?.match(/[a-z_]\w*__\w+/gi) ?? []) datapoints.add(id);
    const labels = [leaf.node.label, ...(leaf.leaf?.comparisons ?? []).flatMap((c) => [c.left, c.right]), ...(leaf.leaf?.terms ?? []).map((t) => record.terms?.[t]?.label ?? "")];
    for (const label of labels) for (const f of label.match(/[a-z_]\w*(?:\.[a-z_]\w*)+/gi) ?? []) facts.add(f);
  }
  return { datapoints, facts };
}

export function twinValues(record: RumlRecord): TwinValue[] {
  const { datapoints, facts } = decisiveNames(record);
  const out = Object.entries(record.inputValues ?? {}).map(([dp, v]): TwinValue => {
    const ev = (record.inputEvidence?.[dp] ?? {}) as RawEvidence;
    const decisive = [...datapoints].some((d) => d === dp || d.startsWith(`${dp}__`)) || (!!v.fact && facts.has(v.fact));
    return {
      datapoint: dp, fact: v.fact ?? ev.fact ?? null, name: v.name, used: inputText(v), unknown: v.items === undefined && (v.value === null || v.value === undefined),
      read: ev.items ? null : readText(ev.value), derive: ev.derive ?? null, part: ev.part ?? null, path: ev.path ?? [], sources: ev.sources ?? [],
      items: ev.items ?? null, converted: differs(ev.value, v), decisive,
    };
  });
  return out.sort((a, b) => Number(b.decisive) - Number(a.decisive));
}

// ── the original twin JSON along a recorded path ───────────────────────────────────────────────────────────────────

export type TwinObject = Record<string, unknown>;
export interface Visit { id: string; object: TwinObject; keys: string[] }
/** The objects visited, and the objects at the end of the path when the twin continues all the way (a collection's
 *  members, which a derived value such as a sum is taken over); null when the path stops early. */
export interface Walk { visits: Visit[]; end: string[] | null }

const refsOf = (v: unknown): string[] => (typeof v === "string" ? [v] : Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** Walks a binding path over the twin's own objects from `start`: a step `name` is a property of the current objects (a
 *  reference continues to the objects it names), `^name` finds the objects whose `name` lists a current object. Returns
 *  the objects visited with the properties the path used on each; it stops where the twin does not continue. */
export function walkTwin(objects: ReadonlyMap<string, TwinObject>, start: string, path: string[]): Walk {
  const visits = new Map<string, Visit>();
  const visit = (id: string) => {
    const object = objects.get(id);
    if (object && !visits.has(id)) visits.set(id, { id, object, keys: [] });
    return visits.get(id);
  };
  if (!visit(start)) return { visits: [], end: null };
  let current = [start];
  for (const [i, step] of path.entries()) {
    const last = i === path.length - 1;
    const next: string[] = [];
    let held = false; // some current object has the property
    let collection = false; // ... and its value is a list (a collection, possibly empty)
    if (step.startsWith("^")) {
      const key = step.slice(1);
      for (const [id, object] of objects) if (refsOf(object[key]).some((r) => current.includes(r))) {
        const v = visit(id)!; if (!v.keys.includes(key)) v.keys.push(key); next.push(id);
      }
      held = next.length > 0;
    } else {
      for (const id of current) {
        const v = visits.get(id);
        if (!v || !(step in v.object)) continue;
        held = true;
        if (Array.isArray(v.object[step])) collection = true;
        if (!v.keys.includes(step)) v.keys.push(step);
        for (const ref of refsOf(v.object[step])) if (objects.has(ref)) { visit(ref); next.push(ref); }
      }
    }
    if (!next.length) {
      // the path ends here: at a plain property of the current objects, or at an empty collection; anywhere else it stopped early
      const end = last && held ? (collection ? [] : current) : null;
      return { visits: [...visits.values()], end };
    }
    current = [...new Set(next)];
  }
  return { visits: [...visits.values()], end: path.length ? current : null };
}

// ── "Why this result?" ─────────────────────────────────────────────────────────────────────────────────────────────

export type StepTone = "ok" | "bad" | "unknown" | "neutral" | "skip";
export interface WhyStep { key: "applies" | "data" | "check" | "shape" | "outcome"; tone: StepTone; title: string; lines: string[] }

const MAX_LINES = 3;
const capitalize = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
const nodeAt = (record: RumlRecord, path: string) => record.nodes.find((n) => n.path === path);

function rowLine(row: ShownRow): string {
  // no value to show (an "any of" over a collection, a missing value): say so instead of "the twin has —"
  const r = /^[—–-]?$/.test(row.actual.trim()) ? { ...row, actual: "no single value for this" } : row;
  const state = r.status === "true" || r.status === "false" ? null : "could not be decided";
  if (r.forbidden) return `Forbidden: ${r.label} ${r.forbidden}. The twin has ${r.actual}: ${state ?? (r.status === "true" ? "the forbidden condition is present" : "the forbidden condition is not present")}.`;
  if (r.part) return `Part of the forbidden condition: ${r.label} (the twin has ${r.actual}): ${state ?? (r.status === "true" ? "present" : "not present")}.`;
  const met = state ?? (r.status === "true" ? "met" : "not met");
  if (r.required === "yes" || r.required === "no") {
    // a condition titled with the legal sentence reads as that sentence; a named value reads "… must be yes"
    const sentence = /[.!?]$/.test(r.label.trim()) || r.label.length > 80;
    const ask = sentence ? (r.required === "yes" ? r.label.trim() : `This must not be the case: ${r.label.trim()}`) : `${r.label} must be ${r.required}.`;
    return `Required: ${ask}${/[.!?]$/.test(ask) ? "" : "."} ${r.actual === "no single value for this" ? "The twin has no single value for this" : `The twin says ${r.actual}`}: ${met}.`;
  }
  return `Required: ${r.label} ${r.required}. The twin has ${r.actual}: ${met}${r.shortfall ? ` (${r.shortfall.text})` : ""}.`;
}

const conditionLine = (r: Row) => `${r.label}${r.actual && r.actual !== "—" ? `: ${r.actual}` : ""}${r.required && r.required !== "yes" ? ` (needs ${r.required})` : ""}`;

/** The four steps of a result: does the rule apply, which data, what was checked, and the conclusion. From the node
 *  statuses, the conditions the summary selected, the twin values and the engine's own status code. */
export function explainWhy(record: RumlRecord, sum: Summary, values: TwinValue[]): WhyStep[] {
  const status = record.validationStatus;
  const applicability = nodeAt(record, "1.1");
  const unconditional = record.nodes.some((n) => n.path.startsWith("1.1.") && n.role === "unconditional") && !record.nodes.some((n) => n.path.startsWith("1.1.") && n.role !== "unconditional");
  const appRows = sum.context.filter((r) => r.kind === "applicability" || r.kind === "exception");
  const shown = sum.rows.map((r) => presentRow(record, r));
  const forbidden = shown.some((r) => r.forbidden || r.part);
  const unsupported = record.unsupported.length > 0 || record.status === "NEEDS_REVIEW";

  // 1. applies?
  const applies: WhyStep = applicability?.status === "true"
    ? { key: "applies", tone: "neutral", title: "The rule applies to this object",
        lines: unconditional ? ["The rule has no condition of application."] : appRows.filter((r) => r.status === "true" || r.kind === "exception").slice(0, MAX_LINES).map(conditionLine) }
    : applicability?.status === "false"
      ? { key: "applies", tone: "skip", title: "The rule does not apply to this object",
          lines: [...(/exception/.test(record.explanation) ? ["An exception of the rule makes it not applicable here."] : []),
            ...appRows.filter((r) => r.kind === "exception" ? r.status === "true" : r.status === "false").slice(0, MAX_LINES).map(conditionLine)] }
      : { key: "applies", tone: "unknown", title: "Whether the rule applies could not be decided",
          lines: appRows.filter((r) => r.status !== "true" && r.status !== "false").slice(0, MAX_LINES).map((r) => `${r.label}: unknown`) };

  // 2. the data
  const decisive = values.filter((v) => v.decisive);
  const dataLines = decisive.slice(0, MAX_LINES + 1).map((v) =>
    `${v.name}: ${v.unknown ? "not available" : v.used}${v.derive ? ` (${deriveText(v.derive)}; ${v.sources.length} twin object${v.sources.length === 1 ? "" : "s"} read)` : ""}${v.converted ? " (converted by the twin mapping)" : ""}`);
  const calcs = shown.filter((r) => r.calc).map((r) => `Calculated: ${r.calc!.symbolic} = ${r.calc!.value}`);
  const missing = sum.blocking.slice(0, MAX_LINES).map((m) => `Missing: ${m}`);
  const data: WhyStep = { key: "data", tone: missing.length ? "unknown" : "neutral",
    title: decisive.length ? `Data used from the digital twin${decisive.length > MAX_LINES + 1 ? ` (${decisive.length} values)` : ""}` : values.length ? "Data read from the digital twin" : "No values from the digital twin were needed",
    lines: [...dataLines, ...calcs, ...missing,
      ...(!decisive.length && values.length ? [`${values.length} value${values.length === 1 ? "" : "s"} read; none of them decided this result.`] : [])] };

  // 3. what was checked
  const requirement = nodeAt(record, "1.2");
  const check: WhyStep = status === "not_applicable"
    ? { key: "check", tone: "skip", title: "The requirement was not checked", lines: ["Because the rule does not apply here, its requirement was not evaluated."] }
    : unsupported
      ? { key: "check", tone: "skip", title: "The requirement was not evaluated",
          lines: record.unsupported.slice(0, MAX_LINES).map((u) => `The converter does not support ${u.construct} yet (${u.reason}).`) }
      : record.status === "REVIEW"
        ? { key: "check", tone: "unknown", title: "A person must decide", lines: [capitalize(record.explanation.replace(/^Needs review: /, ""))] }
        : status === "needs_data" && applicability?.status !== "true"
          ? { key: "check", tone: "skip", title: "The requirement was not decided", lines: ["Whether the rule applies is not known, so the requirement could not be decided."] }
          : { key: "check", tone: requirement?.status === "true" ? "ok" : requirement?.status === "false" ? "bad" : "unknown",
              title: forbidden ? "Forbidden condition checked" : "Requirement checked",
              lines: [...(shown.length > 1 ? [shown[0].via === "OR" ? "Any one of these is enough:" : "All of these must hold:"] : []),
                ...shown.slice(0, MAX_LINES).map(rowLine), ...(shown.length > MAX_LINES ? [`+${shown.length - MAX_LINES} more conditions below`] : []),
                ...(!shown.length && requirement ? [requirement.label] : [])] };

  // 4. the conclusion
  const outcome: WhyStep = status === "pass"
    ? { key: "outcome", tone: "ok", title: "Compliant", lines: [forbidden ? "The forbidden condition is not present, so the rule is complied with." : "The requirement is met."] }
    : status === "fail"
      ? { key: "outcome", tone: "bad", title: "Non-compliant", lines: [forbidden ? "The forbidden condition is present, so the rule is violated." : "The requirement is not met."] }
      : status === "not_applicable"
        ? { key: "outcome", tone: "skip", title: "Not applicable", lines: ["The rule does not apply to this object, so it can neither be met nor violated here."] }
        : { key: "outcome", tone: "unknown", title: "Needs review", lines: [
            record.status === "UNKNOWN_APPLICABILITY" ? "The twin does not provide the data needed to decide whether the rule applies."
              : record.status === "UNKNOWN" ? "The twin does not provide the data needed to decide the requirement."
                : record.status === "REVIEW" ? "The rule needs a person's judgement; the engine does not decide it."
                  : unsupported ? "The engine could not evaluate this rule; a person has to check it." : "The result could not be decided automatically."] };

  return [applies, data, check, outcome];
}

// ── the evaluation flow: node roles and operators in words ─────────────────────────────────────────────────────────

const ROLE: Record<string, string> = {
  root: "Result", applicability: "Does the rule apply?", requirement: "Requirement", "forbidden-state": "Forbidden condition", unconditional: "No condition",
  condition: "Condition", "no-exemption": "No exemption applies", "change-applies": "Exception applies", "change-when": "Exception condition",
  "change-cancels": "Exception cancelled", "change-cancel": "Cancelling condition", "cases-branch": "Case", "cases-when": "Case condition",
  "cases-then": "Then required", "cases-next": "Otherwise", "cases-next-case": "Next case", "cases-undecided": "Undecided case", "cases-none": "No case applies",
  "cases-else": "Otherwise required", part: "Part", require: "Requirement", replacement: "Replacement", replaced: "Replaced", kept: "Kept",
  alternative: "Alternative", "alternative-option": "Option", "with-alternatives": "With alternatives", "in-force": "In force", consensus: "Agreed reading",
};
export const roleText = (role: string) => ROLE[role] ?? role;

const OPERATOR: Record<string, string> = { AND: "all of", OR: "any of", NOT_AND: "not all of", NOT_OR: "none of" };
export const operatorText = (n: NodeTrace) => { const op = operatorOf(n); return op ? OPERATOR[op] ?? op : null; };

const ROOT_STATE: Record<NonNullable<RumlRecord["validationStatus"]>, { text: string; tone: StepTone }> = {
  pass: { text: "compliant", tone: "ok" }, fail: { text: "non-compliant", tone: "bad" }, needs_data: { text: "needs review", tone: "unknown" }, not_applicable: { text: "not applicable", tone: "skip" },
};
const CONDITION_ROLES = /^(cases-when|change-|condition$|no-exemption$|unconditional$)/;

const justifying = new WeakMap<RumlRecord, Set<string>>();
/** The nodes that justify the result (the `whyTree` of the root): only these are coloured. An unselected case, an unused
 *  alternative or an exception that did not apply keeps its status in words but no colour, so it never reads as the verdict. */
function justifies(record: RumlRecord, path: string): boolean {
  let set = justifying.get(record);
  if (!set) {
    set = new Set<string>();
    const add = (w: ReturnType<typeof whyTree>) => { if (!w) return; set!.add(w.node.path); w.children.forEach(add); };
    add(whyTree(record, "1"));
    justifying.set(record, set);
  }
  return set.has(path);
}

/** A node's status in words, read in its own context. Only the result and the requirement nodes that justify it get a
 *  good / bad colour: a forbidden state that holds is "present" (bad), one that does not hold "not present" (good).
 *  Conditions of application, case selections, exceptions and anything read under a NOT without being a forbidden state
 *  stay neutral, so that a check mark never stands for something that counts against compliance. */
export function nodeState(record: RumlRecord, n: NodeTrace): { text: string; tone: StepTone } {
  // the root is "applies, is met and needs no person": it shows the engine's result, so a rule that does not apply is not a red cross
  if (n.path === "1" && record.validationStatus) return ROOT_STATE[record.validationStatus];
  const lineage = record.nodes.filter((a) => n.path === a.path || n.path.startsWith(`${a.path}.`));
  // inside a forbidden state (and not under a further NOT within it): it holds = that part of the forbidden state is present
  const state = lineage.find((a) => a.role === "forbidden-state");
  const forbiddenScope = !!state && negatedAt(record, state.path) === negatedAt(record, n.path);
  const graded = (n.path === "1.2" || n.path.startsWith("1.2.")) && justifies(record, n.path) && !lineage.some((a) => CONDITION_ROLES.test(a.role));
  if (n.status === "ignored") return { text: "not used", tone: "skip" };
  if (n.status !== "true" && n.status !== "false") return { text: "unknown", tone: "unknown" };
  const holds = n.status === "true";
  if (forbiddenScope) return { text: holds ? "present" : "not present", tone: graded ? (holds ? "bad" : "ok") : "neutral" };
  const negated = negatedAt(record, n.path);
  return { text: holds ? "holds" : "does not hold", tone: graded && !negated ? (holds ? "ok" : "bad") : "neutral" };
}

export const childrenOf = (record: RumlRecord): Map<string, NodeTrace[]> => {
  const kids = new Map<string, NodeTrace[]>();
  for (const n of record.nodes) { const p = parentPath(n.path); if (p) kids.set(p, [...(kids.get(p) ?? []), n]); }
  return kids;
};
