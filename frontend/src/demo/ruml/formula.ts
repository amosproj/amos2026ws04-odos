// Presenting an arithmetic term of a rule for people. A term arrives as Rule JSON text such as
// `max((0.4 * (gebaeude.wandhoehe + (gebaeude.dachhoehe / 3))), 3 m)`; this shows it with the properties' names, the
// usual notation and only the parentheses that are needed, and (a second time) with the values the engine reported for
// the properties. Nothing is evaluated here: the value of a term is always the engine's, and a text that cannot be
// read as arithmetic is shown as it is (with the names put in).

const FACT = /\$item\.[a-z_][a-z0-9_]*|[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+/gi;
const UNIT: Record<string, string> = { m2: "m²", mm2: "mm²", cm2: "cm²", km2: "km²", deg: "°" };
const UNITS = new Set(["m", "mm", "cm", "km", "ha", "s", "d", ...Object.keys(UNIT)]);

export const humanize = (key: string) => { const t = key.replace(/_/g, " ").trim(); return t.charAt(0).toUpperCase() + t.slice(1); };

/** The readable name of a fact: the datapoint's own name when the inputs carry it, else its last segment. */
export function readableName(fact: string, names: ReadonlyMap<string, string>): string {
  return names.get(fact) ?? names.get(fact.replace(/^\$item\./, "")) ?? humanize(fact.split(".").pop() ?? fact);
}

/** `text` with every fact replaced by its readable name (not inside quotes). */
export function withNames(text: string, names: ReadonlyMap<string, string>): string {
  return text.split(/("(?:[^"\\]|\\.)*")/).map((part, i) => (i % 2 ? part : part.replace(FACT, (f) => readableName(f, names)))).join("");
}

type Node =
  | { t: "num"; v: string; unit?: string }
  | { t: "id"; fact: string }
  | { t: "bin"; op: string; l: Node; r: Node }
  | { t: "call"; f: string; args: Node[] };

const TOKEN = /\s*(\$item\.[a-z_]\w*|[a-z_]\w*(?:\.[a-z_]\w*)+|\d+(?:\.\d+)?|[a-z_]\w*|[()+\-*/,])/iy;

function parse(text: string): Node {
  const tokens: string[] = [];
  TOKEN.lastIndex = 0;
  let m: RegExpExecArray | null;
  let end = 0;
  while ((m = TOKEN.exec(text))) { tokens.push(m[1]); end = TOKEN.lastIndex; }
  if (text.slice(end).trim()) throw new Error("not arithmetic");
  let i = 0;
  const peek = () => tokens[i];
  const next = () => tokens[i++];
  const isFact = (s: string) => /^\$item\./.test(s) || /^[a-z_]\w*\.[a-z_]/i.test(s);
  function expr(): Node {
    let l = term();
    while (peek() === "+" || peek() === "-") { const op = next(); l = { t: "bin", op, l, r: term() }; }
    return l;
  }
  function term(): Node {
    let l = factor();
    while (peek() === "*" || peek() === "/") { const op = next(); l = { t: "bin", op, l, r: factor() }; }
    return l;
  }
  function factor(): Node {
    const tok = next();
    if (tok === undefined) throw new Error("unexpected end");
    if (tok === "(") { const e = expr(); if (next() !== ")") throw new Error("missing )"); return e; }
    if (/^\d/.test(tok)) {
      const unit = UNITS.has(peek() ?? "") ? next() : undefined;
      return { t: "num", v: tok, unit };
    }
    if (isFact(tok)) return { t: "id", fact: tok };
    if (/^[a-z_]\w*$/i.test(tok) && peek() === "(") {
      next();
      const args: Node[] = [];
      while (peek() !== ")") { args.push(expr()); if (peek() === ",") next(); else if (peek() !== ")") throw new Error("bad call"); }
      next();
      return { t: "call", f: tok, args };
    }
    throw new Error(`unexpected ${tok}`);
  }
  const root = expr();
  if (i !== tokens.length) throw new Error("trailing input");
  return root;
}

const PREC: Record<string, number> = { "+": 1, "-": 1, "*": 2, "/": 2 };
const SIGN: Record<string, string> = { "*": " · ", "/": " / ", "+": " + ", "-": " − " };

function print(n: Node, id: (fact: string) => string, parent = 0, right = false, parentOp = ""): string {
  switch (n.t) {
    case "num": return n.unit ? `${n.v} ${UNIT[n.unit] ?? n.unit}` : n.v;
    case "id": return id(n.fact);
    case "call": return `${n.f}(${n.args.map((a) => print(a, id)).join(", ")})`;
    case "bin": {
      const p = PREC[n.op];
      const text = print(n.l, id, p, false, n.op) + SIGN[n.op] + print(n.r, id, p, true, n.op);
      const needs = p < parent || (p === parent && right && (parentOp === "-" || parentOp === "/"));
      return needs ? `(${text})` : text;
    }
  }
}

/** A term in conventional notation with the properties' names, and with the engine's values in place of the names
 *  (`values`: fact -> text of its value; a fact without a value shows "?"). Null when the text is not arithmetic. */
export function formula(text: string, names: ReadonlyMap<string, string>, values: ReadonlyMap<string, string>): { symbolic: string; numeric: string } | null {
  try {
    const tree = parse(text);
    if (tree.t === "id" || tree.t === "num") return null;
    return { symbolic: print(tree, (f) => readableName(f, names)), numeric: print(tree, (f) => values.get(f) ?? "?") };
  } catch {
    return null;
  }
}

/** An aggregate `count|sum|min|max $<var> in <fact>: <expr>` in words ("Sum of Brutto-Grundfläche over Nutzungseinheiten";
 * a count's expression filters the items: "Count of Rettungswege with Ist zweiter"). The rule names the item variable. */
export function aggregateText(label: string, names: ReadonlyMap<string, string>): string | null {
  const m = /^(count|sum|min|max) \$([a-z_]\w*) in ([\w.]+):\s*(.*)$/i.exec(label);
  if (!m) return null;
  const [, kind, item, fact, expr] = m;
  const over = readableName(fact, names);
  const field = [...expr.matchAll(/\$(\w+)\.([a-z_]\w*)/gi)].find((r) => r[1] === item)?.[2];
  if (kind === "count") return field ? `Count of ${over} with ${humanize(field)}` : `Count of ${over}`;
  const what = { sum: "Sum", min: "Smallest", max: "Largest" }[kind as "sum"];
  return field ? `${what} of ${humanize(field)} over ${over}` : `${what} of ${over}`;
}

/** The readable form of any term label: an aggregate in words, arithmetic in notation, a fact as its name. */
export function readableTerm(label: string, names: ReadonlyMap<string, string>): string {
  const agg = aggregateText(label, names);
  if (agg) return agg;
  const f = formula(label, names, new Map());
  if (f) return f.symbolic;
  return withNames(label, names).replace(/\*/g, "·").replace(/>=/g, "≥").replace(/<=/g, "≤").replace(/\bm2\b/g, "m²");
}

// ── differences of two values the engine reported (exact decimal text, never floating point) ─────────────────────────

function scaled(text: string): { n: bigint; scale: number } | null {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text);
  if (!m) return null;
  const frac = m[3] ?? "";
  return { n: BigInt(`${m[1]}${m[2]}${frac}`), scale: frac.length };
}

/** `a - b` of two decimal texts, exactly (as text); null when either is not a plain decimal. */
export function exactDifference(a: string, b: string): string | null {
  const x = scaled(a), y = scaled(b);
  if (!x || !y) return null;
  const s = Math.max(x.scale, y.scale);
  const d = x.n * 10n ** BigInt(s - x.scale) - y.n * 10n ** BigInt(s - y.scale);
  const neg = d < 0n;
  const digits = (neg ? -d : d).toString().padStart(s + 1, "0");
  let text = s ? `${digits.slice(0, -s)}.${digits.slice(-s)}` : digits;
  if (s) text = text.replace(/0+$/, "").replace(/\.$/, "");
  return `${neg ? "-" : ""}${text}`;
}
