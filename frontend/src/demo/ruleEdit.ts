// The simple editor of the review page: the values of a Rule JSON 3.0 rule that a person can change in a form without
// touching its structure (its title and sentence, limits and operators of comparisons, texts, yes/no values, judgements).
// Each field writes back to exactly the place it was read from, with the same JSON type, so the edited record is the same
// record with other values. Structure (adding a condition, changing a kind, a formula) is changed in the JSON editor. The
// backend validates every edit against the schema either way.
import { COMPARISON, factLabel, factSymbol, isFormula, mathTokens3, unitText, type RuleSet3Context } from "./rule3";

export type FieldKind = "number" | "integer" | "operator" | "boolean" | "text" | "longtext";
export type Path = Array<string | number>;

export interface EditField {
  path: Path;
  label: string;
  kind: FieldKind;
  value: string | number | boolean;
  unit?: string;
}

export const NUMERIC_OPERATORS = ["==", "!=", ">", ">=", "<", "<="] as const;
export const OPERATOR_LABEL: Record<string, string> = { "==": "exactly", "!=": "not", ">": "more than", ">=": "at least", "<": "less than", "<=": "at most" };

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : null);

/** The simple editor for a Rule JSON 3.0 rule: its title and sentence, the limits of its comparisons (operator, number or
 *  quantity value, text or yes/no value), the bounds of a `between`, a judgement's wording and an exception's text, each written
 *  back to the place it was read from. Facts are named by their labels; structure is changed in the JSON editor. */
export function editableFields(rule: Record<string, unknown>, ctx: RuleSet3Context | null): EditField[] {
  const out: EditField[] = [];
  if (typeof rule.title === "string") out.push({ path: ["title"], label: "Title", kind: "text", value: rule.title });
  if (typeof rule.text === "string") out.push({ path: ["text"], label: "Rule (sentence)", kind: "longtext", value: rule.text });
  const nameOf = (args: unknown[]) => {
    const f = args.map(obj).find((a) => typeof a?.fact === "string");
    if (f) return factLabel(f.fact as string, ctx);
    const formula = args.find(isFormula);
    const tokens = formula ? mathTokens3(formula) : null; // a bound of a formula is named by the formula, written with symbols
    return tokens ? tokens.map((t) => (t.kind === "fact" ? factSymbol(t.text, ctx) : t.text)).join("") : "value";
  };
  const value = (v: unknown, path: Path, label: string) => {
    if (typeof v === "number") out.push({ path, label, kind: "number", value: v });
    else if (typeof v === "string") out.push({ path, label, kind: "text", value: v });
    else if (typeof v === "boolean") out.push({ path, label, kind: "boolean", value: v });
    else {
      const q = obj(v);
      if (q && typeof q.value === "number" && typeof q.unit === "string") out.push({ path: [...path, "value"], label, kind: "number", value: q.value, unit: unitText(q.unit) || undefined });
    }
  };
  const numeric = (v: unknown) => typeof v === "number" || (obj(v) !== null && typeof obj(v)!.value === "number");
  const walk = (e: unknown, path: Path, where: string) => {
    if (Array.isArray(e)) return;
    const x = obj(e);
    if (!x) return;
    if (typeof x.judgement === "string") { out.push({ path: [...path, "judgement"], label: `${where}: assessed by a person`, kind: "longtext", value: x.judgement }); return; }
    const op = typeof x.op === "string" ? x.op : null;
    const args = Array.isArray(x.args) ? x.args : [];
    if (op && COMPARISON.has(op) && args.length === 2) {
      const lit = args.findIndex((a) => !obj(a) || (obj(a) && typeof obj(a)!.value === "number" && typeof obj(a)!.unit === "string"));
      if (lit >= 0 && !Array.isArray(args[lit]) && obj(args[1 - lit])?.fact !== undefined) {
        const name = `${where}: ${nameOf(args)}`;
        if (numeric(args[lit])) out.push({ path: [...path, "op"], label: `${name} (bound)`, kind: "operator", value: op });
        value(args[lit], [...path, "args", lit], name);
        return;
      }
    }
    if (op === "between" && args.length === 3) {
      const name = `${where}: ${nameOf(args)}`;
      value(args[0], [...path, "args", 0], `${name} (lower bound)`);
      value(args[2], [...path, "args", 2], `${name} (upper bound)`);
      return;
    }
    if (Array.isArray(x.args)) x.args.forEach((a, i) => walk(a, [...path, "args", i], where));
    if (Array.isArray(x.cases)) x.cases.forEach((c, i) => { walk(obj(c)?.when, [...path, "cases", i, "when"], `${where}, case ${i + 1}`); walk(obj(c)?.then, [...path, "cases", i, "then"], `${where}, case ${i + 1}`); });
  };
  walk(rule.when, ["when"], "Applies when");
  walk(rule.means, ["means"], "Definition");
  walk(rule.require, ["require"], "Requirement");
  if (Array.isArray(rule.exceptions)) {
    rule.exceptions.forEach((e, i) => {
      const x = obj(e);
      if (!x) return;
      const where = `Exception ${i + 1}`;
      if (typeof x.text === "string") out.push({ path: ["exceptions", i, "text"], label: `${where} (wording)`, kind: "longtext", value: x.text });
      walk(x.when, ["exceptions", i, "when"], `${where}, when`);
      walk(x.require, ["exceptions", i, "require"], `${where}, then`);
      if (Array.isArray(x.exceptions)) x.exceptions.forEach((n, j) => walk(obj(n)?.when, ["exceptions", i, "exceptions", j, "when"], `${where}, cancelled when`));
    });
  }
  return out;
}

export const pathKey = (p: Path) => p.join("/");

/** A value typed into a field as the JSON value it stands for, or an error message. */
export function parseField(field: EditField, input: string | boolean): { ok: true; value: string | number | boolean } | { ok: false; error: string } {
  if (field.kind === "boolean") return typeof input === "boolean" ? { ok: true, value: input } : { ok: false, error: `${field.label}: choose yes or no.` };
  const text = String(input);
  if (field.kind === "number" || field.kind === "integer") {
    const n = Number(text.trim().replace(",", "."));
    if (!text.trim() || !Number.isFinite(n)) return { ok: false, error: `${field.label}: enter a number.` };
    if (field.kind === "integer" && !Number.isInteger(n)) return { ok: false, error: `${field.label}: enter a whole number.` };
    return { ok: true, value: n };
  }
  if (field.kind === "operator") return (NUMERIC_OPERATORS as readonly string[]).includes(text) ? { ok: true, value: text } : { ok: false, error: `${field.label}: choose a bound.` };
  if (!text.trim()) return { ok: false, error: `${field.label}: cannot be empty.` };
  return { ok: true, value: text };
}

/** A copy of the record with the given values written to their places; the record itself is not changed. */
export function applyFields(rule: Record<string, unknown>, values: Map<string, { path: Path; value: string | number | boolean }>): Record<string, unknown> {
  const copy = JSON.parse(JSON.stringify(rule)) as Record<string, unknown>; // a JSON record: a JSON copy is exact
  for (const { path, value } of values.values()) {
    let at: unknown = copy;
    for (const step of path.slice(0, -1)) at = (at as Record<string | number, unknown>)[step];
    (at as Record<string | number, unknown>)[path[path.length - 1]] = value;
  }
  return copy;
}
