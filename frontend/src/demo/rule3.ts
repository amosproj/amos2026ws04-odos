// Rule JSON 3.0 (backend/schemas/rule-json/3.0/rule.schema.json) for the Rule Extraction and Rule Review pages: a rule set
// (`schemaVersion: "3.0"` at its root) whose rules share declared entities, facts and scopes. Everything here is read from
// the record and its rule set only: a label the set does not declare is written from the name itself, no value is guessed,
// and nothing is evaluated (the pages show what a rule states, they do not decide whether something complies).
type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : null);
const str = (v: unknown): string | undefined => (typeof v === "string" && v.trim() ? v : undefined);

const UNIT_SYMBOL: Record<string, string> = { m2: "m²", m3: "m³", cm2: "cm²", mm2: "mm²", Cel: "°C", deg: "°", "kN/m2": "kN/m²" };
/** The unit as it is printed; a code without a common symbol stays as written. `1` (dimensionless) prints nothing. */
export const unitText = (u: unknown): string => { const x = str(u); return !x || x === "1" ? "" : UNIT_SYMBOL[x] ?? x; };

/** The comparison operators as symbols. `==` on a formula states a calculated value, so it reads "=". */
export const OPERATOR_SYMBOL: Record<string, string> = { "==": "=", "!=": "≠", ">": ">", ">=": "≥", "<": "<", "<=": "≤" };

export type MathToken = { kind: "fact" | "num" | "op" | "punct"; text: string };

export interface Fact3 { label: string; symbol?: string; type?: string; unit?: string; values?: Array<string | number>; items?: string }
export interface Entity3 { label: string; is?: string }
/** A scope. `governs`: "document" or the provisions it is about; `except`: provisions inside them it does not reach;
 *  `for`: the class of objects it restricts (other objects are not restricted by it). */
export interface Scope3 { id: string; governs: string[]; except?: string[]; subject?: string; text?: string; for?: unknown; when?: unknown; unless?: unknown[] }

/** The parts a scope governs, as a list (`governs` is one ID, "document", or a list of IDs). */
export const scopeParts = (governs: unknown): string[] =>
  typeof governs === "string" ? [governs] : Array.isArray(governs) ? governs.filter((g): g is string => typeof g === "string") : [];
export interface RuleRef3 { id: string; title: string; type: string; modality?: string; target?: { rule?: string; node?: string; element?: string }; primary: string[] }

/** What a 3.0 rule needs of its rule set to be read: the declarations, the scopes and the other rules (by ID). */
export interface RuleSet3Context {
  document: { id: string; title?: string; language?: string };
  entities: Record<string, Entity3>;
  facts: Record<string, Fact3>;
  scopes: Record<string, Scope3>;
  rules: Record<string, RuleRef3>;
}

export const isRuleSet3 = (data: unknown): boolean => obj(data)?.schemaVersion === "3.0" && Array.isArray(obj(data)?.rules);

/** A 3.0 rule: an ID, its sentence and at least one source. */
export function isRule3(value: unknown): value is Obj {
  const r = obj(value);
  return !!r && typeof r.id === "string" && typeof r.text === "string" && Array.isArray(r.src) && r.src.length > 0;
}

/** The element ID of a source (`"doc/c-1"` or `{ element, sentence, role }`). */
export const srcElement = (s: unknown): string | undefined => str(s) ?? str(obj(s)?.element);
const srcRole = (s: unknown): string => str(obj(s)?.role) ?? "primary";

/** Whether `element` is `ancestor` or lies inside it, by the path form of Legal JSON IDs (doc/par-1/abs-2): the backend's
 *  default parent function, so the card names the same requirements as the export plan for a parent or child passage. */
export const within = (element: string, ancestor: string): boolean => element === ancestor || element.startsWith(`${ancestor}/`);

/** The requirements (and other non-derogation rules) whose primary wording lies in the element a derogation targets. */
export const targetedRules = (element: string, ctx: RuleSet3Context): RuleRef3[] =>
  Object.values(ctx.rules).filter((r) => r.type !== "derogation" && r.primary.some((p) => within(p, element)));

export function primaryElements(rule: Obj): string[] {
  return (Array.isArray(rule.src) ? rule.src : []).filter((s) => srcRole(s) === "primary").map(srcElement).filter((e): e is string => !!e);
}

export function ruleSet3Context(data: unknown): RuleSet3Context | null {
  const set = obj(data);
  if (!set || !isRuleSet3(set)) return null;
  const doc = obj(set.document) ?? {};
  const map = <T,>(v: unknown, f: (k: string, x: Obj) => T | null): Record<string, T> =>
    Object.fromEntries(Object.entries(obj(v) ?? {}).flatMap(([k, x]) => { const o = obj(x); const t = o && f(k, o); return t ? [[k, t]] : []; }));
  const entities = map(set.entities, (_, x) => ({ label: str(x.label) ?? "", is: str(x.is) }));
  const facts = map(set.facts, (_, x) => ({
    label: str(x.label) ?? "", symbol: str(x.symbol), type: str(x.type), unit: str(x.unit), items: str(x.items),
    values: Array.isArray(x.values) ? x.values.filter((v): v is string | number => typeof v === "string" || typeof v === "number") : undefined,
  }));
  const scopes: Record<string, Scope3> = {};
  for (const s of Array.isArray(set.scopes) ? set.scopes : []) {
    const x = obj(s);
    if (x && str(x.id)) scopes[x.id as string] = { id: x.id as string, governs: scopeParts(x.governs), except: Array.isArray(x.except) ? scopeParts(x.except) : undefined, subject: str(x.subject), text: str(x.text), for: x.for, when: x.when, unless: Array.isArray(x.unless) ? x.unless : undefined };
  }
  const rules: Record<string, RuleRef3> = {};
  for (const r of set.rules as unknown[]) {
    if (!isRule3(r)) continue;
    const t = obj(r.target);
    rules[r.id as string] = {
      id: r.id as string, title: str(r.title) ?? (r.text as string), type: str(r.type) ?? "requirement", modality: str(r.modality),
      target: t ? { rule: str(t.rule), node: str(t.node), element: str(t.element) } : undefined, primary: primaryElements(r),
    };
  }
  return { document: { id: str(doc.id) ?? "", title: str(doc.title), language: str(doc.language) }, entities, facts, scopes, rules };
}

// ── classification: how the existing review pages group and colour a 3.0 rule ─────────────────────────────────────────

/** The review-queue type a rule is filed under (obligation, prohibition, …); its own fields stay as they are. */
export function classify3(rule: Obj): string {
  if (rule.type === "definition") return "definition";
  if (rule.type === "derogation") return "derogation";
  switch (rule.modality) {
    case "must_not": return "prohibition";
    case "may": return "permission";
    case "should": case "should_not": return "recommendation";
    default: return "obligation";
  }
}

export const MODALITY_LABEL: Record<string, string> = { must: "Must", must_not: "Must not", may: "May", should: "Should", should_not: "Should not" };
export const KIND3_LABEL: Record<string, string> = { definition: "Definition", derogation: "Derogation", requirement: "Requirement" };

/** "Obligation · must", "Derogation", "Definition": the chip text of a 3.0 rule. */
export function kind3(rule: Obj): string {
  if (rule.type === "definition" || rule.type === "derogation") return KIND3_LABEL[rule.type as string];
  const m = str(rule.modality);
  return m ? `Requirement · ${MODALITY_LABEL[m] ?? m}` : "Requirement";
}

/** An ambiguity as one line: `cardinality: „drei Wiederholungen“ …`. */
export const ambiguityText = (a: unknown): string | null => str(a) ?? (obj(a) && str(obj(a)!.text) ? `${str(obj(a)!.about) ?? "other"}: ${obj(a)!.text as string}` : null);

// ── labels: what a person reads instead of an identifier ─────────────────────────────────────────────────────────────

const words = (name: string) => name.replace(/[_]+/g, " ").trim();

/** A fact declared for `*.prop` (for `$item.prop`, where the item's entity is not known here). */
function anyFact(prop: string, ctx: RuleSet3Context | null): Fact3 | undefined {
  if (!ctx) return undefined;
  const hits = Object.entries(ctx.facts).filter(([k]) => k.endsWith(`.${prop}`));
  const labels = new Set(hits.map(([, f]) => f.label));
  return labels.size === 1 ? hits[0][1] : undefined;
}

export function factOf(name: string, ctx: RuleSet3Context | null): Fact3 | undefined {
  if (name.startsWith("$")) return anyFact(name.split(".").slice(1).join("."), ctx);
  return ctx?.facts[name];
}

/** "Clear width", "each item: riser height": the declared label, else the property name in words. */
export function factLabel(name: string, ctx: RuleSet3Context | null): string {
  const f = factOf(name, ctx);
  if (name.startsWith("$")) {
    const [, ...rest] = name.split(".");
    return f?.label ?? words(rest.join(" "));
  }
  if (f?.label) return f.label;
  const parts = name.split(".");
  return words(parts[parts.length - 1]);
}

export const entityLabel = (name: string | undefined, ctx: RuleSet3Context | null): string =>
  !name ? "" : ctx?.entities[name]?.label || words(name);

export const factUnit = (name: string, ctx: RuleSet3Context | null): string => unitText(factOf(name, ctx)?.unit);

const DURATION_UNIT: Record<string, [string, string]> = { Y: ["year", "years"], M: ["month", "months"], W: ["week", "weeks"], D: ["day", "days"], H: ["hour", "hours"], m: ["minute", "minutes"], S: ["second", "seconds"] };

/** "P14D" → "14 days", "P1Y6M" → "1 year 6 months", "PT2H" → "2 hours"; a value that is not an ISO duration stays as written. */
export function durationText(d: unknown): string {
  const s = str(d);
  const m = s?.match(/^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$/);
  if (!s || !m) return s ?? "";
  const keys = ["Y", "M", "W", "D", "H", "m", "S"];
  const out = keys.flatMap((k, i) => {
    const v = m[i + 1];
    if (!v) return [];
    const [one, many] = DURATION_UNIT[k];
    return [`${v} ${Number(v) === 1 ? one : many}`];
  });
  return out.join(" ") || s;
}

/** A literal value as it is read: numbers and texts as written, a list joined, a quantity with its unit symbol. */
export function literalText(v: unknown): string | null {
  if (typeof v === "number" || typeof v === "boolean") return typeof v === "boolean" ? (v ? "yes" : "no") : String(v);
  if (typeof v === "string") return v;
  if (Array.isArray(v) && v.every((x) => ["string", "number", "boolean"].includes(typeof x))) return v.map((x) => String(x)).join(", ");
  const q = obj(v);
  if (q && typeof q.value === "number" && str(q.unit) && Object.keys(q).every((k) => ["value", "unit", "src"].includes(k))) {
    const u = unitText(q.unit);
    return u ? `${q.value} ${u}` : String(q.value);
  }
  if (q && str(q.date)) return q.date as string;
  if (q && str(q.duration)) return durationText(q.duration);
  return null;
}

// ── formulas ─────────────────────────────────────────────────────────────────────────────────────────────────────────

const ARITH: Record<string, { sign: string; prec: number }> = { "+": { sign: "+", prec: 1 }, "-": { sign: "−", prec: 1 }, "*": { sign: "×", prec: 2 }, "/": { sign: "÷", prec: 2 } };
export const COMPARISON = new Set(["==", "!=", "<", "<=", ">", ">="]);
export const ARITHMETIC = new Set(["+", "-", "*", "/", "min", "max", "abs"]);

/** The symbol of a fact in a formula: its declared symbol, else its label. */
export const factSymbol = (name: string, ctx: RuleSet3Context | null): string => factOf(name, ctx)?.symbol ?? factLabel(name, ctx);

/** An arithmetic expression (facts, numbers, quantities, + − × ÷ min max abs) as mathematical tokens, or null when it is not one. */
export function mathTokens3(e: unknown): MathToken[] | null {
  const walk = (node: unknown, parentPrec: number, right: boolean): MathToken[] | null => {
    if (typeof node === "number") return [{ kind: "num", text: String(node) }];
    const x = obj(node);
    if (!x) return null;
    if (typeof x.value === "number" && str(x.unit)) { const u = unitText(x.unit); return [{ kind: "num", text: String(x.value) }, ...(u ? [{ kind: "punct" as const, text: ` ${u}` }] : [])]; }
    if (str(x.fact)) return [{ kind: "fact", text: x.fact as string }];
    const op = str(x.op);
    const args = Array.isArray(x.args) ? x.args : null;
    if (!op || !args || x.over !== undefined) return null;
    if (op === "min" || op === "max" || op === "abs") {
      const parts = args.map((a) => walk(a, 0, false));
      if (parts.some((p) => !p) || !parts.length) return null;
      if (op === "abs") return [{ kind: "punct", text: "|" }, ...parts[0]!, { kind: "punct", text: "|" }];
      return [{ kind: "op", text: op }, { kind: "punct", text: "(" }, ...parts.flatMap((p, i) => (i ? [{ kind: "punct" as const, text: ", " }, ...p!] : p!)), { kind: "punct", text: ")" }];
    }
    const spec = ARITH[op];
    if (!spec || args.length < 2) return null;
    const out: MathToken[] = [];
    for (let i = 0; i < args.length; i++) {
      const part = walk(args[i], spec.prec, (op === "-" || op === "/") && i > 0);
      if (!part) return null;
      if (i) out.push({ kind: "op", text: ` ${spec.sign} ` });
      out.push(...part);
    }
    const wrap = spec.prec < parentPrec || (spec.prec === parentPrec && right);
    return wrap ? [{ kind: "punct", text: "(" }, ...out, { kind: "punct", text: ")" }] : out;
  };
  return walk(e, 0, false);
}

/** Whether an expression is arithmetic at its root (a formula, not just one fact or value). */
export const isFormula = (e: unknown): boolean => { const op = str(obj(e)?.op); return !!op && ARITHMETIC.has(op) && obj(e)?.over === undefined; };

export const relSymbol = (op: string): string => OPERATOR_SYMBOL[op] ?? op;

// ── structure: what the review queue filters on ──────────────────────────────────────────────────────────────────────

function some(e: unknown, test: (x: Obj) => boolean): boolean {
  if (Array.isArray(e)) return e.some((x) => some(x, test));
  const x = obj(e);
  if (!x) return false;
  if (test(x)) return true;
  return Object.values(x).some((v) => typeof v === "object" && some(v, test));
}

/** A comparison of something with a number or quantity: a limit. */
const isLimit = (x: Obj): boolean => {
  if (!(COMPARISON.has(str(x.op) ?? "") || x.op === "between") || !Array.isArray(x.args)) return false;
  return x.args.some((a) => typeof a === "number" || (obj(a) && typeof obj(a)!.value === "number"));
};

export function facets3(rule: Obj): { exceptions: boolean; conditions: boolean; thresholds: boolean } {
  return {
    exceptions: Array.isArray(rule.exceptions) && rule.exceptions.length > 0,
    conditions: rule.when !== undefined || (Array.isArray(rule.scopes) && rule.scopes.length > 0),
    thresholds: some([rule.require, rule.means, rule.exceptions], isLimit),
  };
}

/** Rules this one names: in `references`, in expressions (`{ rule, is }`) and as a derogation's target. */
export function dependencies3(rule: Obj): string[] {
  const out = new Set<string>();
  for (const r of Array.isArray(rule.references) ? rule.references : []) { const id = str(obj(r)?.rule); if (id) out.add(id); }
  const t = str(obj(rule.target)?.rule);
  if (t) out.add(t);
  const walk = (e: unknown) => {
    if (Array.isArray(e)) { e.forEach(walk); return; }
    const x = obj(e);
    if (!x) return;
    if (str(x.rule) && (x.is === "applicable" || x.is === "met")) out.add(x.rule as string);
    Object.values(x).forEach((v) => { if (typeof v === "object") walk(v); });
  };
  walk([rule.when, rule.require, rule.means, rule.exceptions]);
  out.delete(String(rule.id));
  return [...out];
}

/** Derogations in the set that change this rule: by naming it, or by an element target that is one of its primary sources. */
export function incomingDerogations(ruleId: string, ctx: RuleSet3Context | null): RuleRef3[] {
  const me = ctx?.rules[ruleId];
  if (!ctx || !me) return [];
  return Object.values(ctx.rules).filter((r) => r.type === "derogation" && r.id !== ruleId
    && (r.target?.rule === ruleId || (!!r.target?.element && me.primary.some((p) => within(p, r.target!.element!)))));
}

/** Rules whose element target, or rule target, is ambiguous or missing in the set. */
export function targetProblem(rule: Obj, ctx: RuleSet3Context | null): string | null {
  if (rule.type !== "derogation") return null;
  const t = obj(rule.target);
  if (!t) return "This derogation names no target.";
  if (str(t.rule) && ctx && !ctx.rules[t.rule as string]) return `The rule it changes (${t.rule as string}) is not in this rule set.`;
  if (str(t.element) && ctx) {
    if (targetedRules(t.element as string, ctx).length === 0) return "No rule of this set states the passage it changes.";
  }
  return null;
}
