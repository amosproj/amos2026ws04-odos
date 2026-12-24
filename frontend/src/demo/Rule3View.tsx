// A Rule JSON 3.0 rule as the review page shows it: its sentence, modality and subject, then its conditions, requirement and
// exceptions as a tree that follows the record exactly (AND / OR groups, comparisons with labels and units, formulas, lookup
// tables, cases, evidence and action checklists, judgements and unresolved wording), the derogations and rules it is tied to,
// and the validator's findings next to the node they are about. Facts are named by their declared labels; their identifiers
// are in the JSON view only. Nothing is evaluated here.
import { createContext, useContext, type ReactNode } from "react";
import { Icon, type IconName } from "../components/Icon";
import type { ReviewClass, ReviewConcern, ReviewReason, RuleFinding } from "./live";
import { invalidIssues, type RuleItem } from "./ruleResults";
import {
  COMPARISON, MODALITY_LABEL, dependencies3, durationText, entityLabel, factLabel, factSymbol, factUnit, incomingDerogations, isFormula,
  literalText, mathTokens3, relSymbol, scopeParts, targetProblem, targetedRules, unitText, type MathToken, type RuleSet3Context,
} from "./rule3";
import "./rule3.css";

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : null);
const str = (v: unknown): string | undefined => (typeof v === "string" && v.trim() ? v : undefined);

interface View {
  ctx: RuleSet3Context | null;
  findings: Map<string, RuleFinding[]>;
  onSelectRule?: (id: string) => void;
  onShowInPdf?: (elementId: string) => void;
}
const ViewContext = createContext<View>({ ctx: null, findings: new Map() });

const CATEGORY_LABEL: Record<RuleFinding["category"], string> = {
  human_review: "Needs a person", potential_issue: "Potential issue", source_mismatch: "Source", invalid_logic: "Invalid",
};
const EFFECT_LABEL: Record<string, string> = {
  not_applicable: "The rule does not apply", replace: "Instead, this applies", alternative: "Also met by", review: "A person decides",
};
const REQUIRE_LABEL: Record<string, string> = {
  must: "Must hold", must_not: "Must not hold (forbidden state)", may: "Permitted", should: "Recommended", should_not: "Recommended not to hold",
};
const ORIGIN_LABEL: Record<string, string> = { llm: "Extracted by the model", migrated: "Converted from Rule JSON 2.0", handwritten: "Written by hand" };
const ABOUT_LABEL: Record<string, string> = {
  cardinality: "How many?", reference: "Reference", term: "Term", scope: "Scope", unit: "Unit", condition: "Condition", target: "Target", other: "Unclear",
};

// ── links ────────────────────────────────────────────────────────────────────────────────────────────────────────────

function RuleLink({ id }: { id: string }) {
  const { ctx, onSelectRule } = useContext(ViewContext);
  const target = ctx?.rules[id];
  const label = target ? target.title : id;
  if (!target) return <span className="r3-rulelink missing" title="Not in this rule set">{id}</span>;
  return onSelectRule
    ? <button type="button" className="r3-rulelink" onClick={() => onSelectRule(id)} title={`Open rule ${id}`}><Icon name="link" size={13} />{label}</button>
    : <span className="r3-rulelink">{label}</span>;
}

function PdfLink({ element, children }: { element: string; children?: ReactNode }) {
  const { onShowInPdf } = useContext(ViewContext);
  if (!onShowInPdf) return <>{children}</>;
  return <button type="button" className="r3-pdflink" onClick={() => onShowInPdf(element)} title="Show the passage in the PDF"><Icon name="file" size={13} />{children ?? "Show in PDF"}</button>;
}

// ── findings: shown at the node they are about ───────────────────────────────────────────────────────────────────────

function NodeFindings({ path }: { path: string }) {
  const found = useContext(ViewContext).findings.get(path);
  if (!found?.length) return null;
  return (
    <ul className="r3-node-findings">
      {found.map((f, i) => <li key={i} className={`r3-finding ${f.category}`}><span className="r3-badge">{CATEGORY_LABEL[f.category]}</span>{f.message}</li>)}
    </ul>
  );
}

/** One node of the tree: anchored by its JSON pointer, so a finding in the list can scroll to it. */
function Node({ path, className = "", children }: { path: string; className?: string; children: ReactNode }) {
  return <div className={`r3-node ${className}`} data-r3-path={path}>{children}<NodeFindings path={path} /></div>;
}

// ── expressions ──────────────────────────────────────────────────────────────────────────────────────────────────────

function Fact({ name }: { name: string }) {
  const { ctx } = useContext(ViewContext);
  const unit = factUnit(name, ctx);
  return <span className="r3-fact">{factLabel(name, ctx)}{unit && <span className="r3-unit"> [{unit}]</span>}</span>;
}

function MathLine({ tokens }: { tokens: MathToken[] }) {
  const { ctx } = useContext(ViewContext);
  return <>{tokens.map((t, i) => (t.kind === "fact" ? <span key={i} className="rv-m-fact sym" title={factLabel(t.text, ctx)}>{factSymbol(t.text, ctx)}</span> : <span key={i} className={`rv-m-${t.kind}`}>{t.text}</span>))}</>;
}

/** The facts of a formula, with their labels and units (not their identifiers). */
function Legend({ tokens }: { tokens: MathToken[] }) {
  const { ctx } = useContext(ViewContext);
  const facts = [...new Set(tokens.filter((t) => t.kind === "fact").map((t) => t.text))];
  const shown = facts.filter((f) => factSymbol(f, ctx) !== factLabel(f, ctx) || factUnit(f, ctx));
  if (!shown.length) return null;
  return (
    <dl className="rv-params" aria-label="Variables">
      {shown.map((f) => <div key={f}><dt><span className="rv-m-fact sym">{factSymbol(f, ctx)}</span></dt><dd>{factLabel(f, ctx)}{factUnit(f, ctx) ? ` · in ${factUnit(f, ctx)}` : ""}</dd></div>)}
    </dl>
  );
}

/** A value inside a sentence: a literal, a fact, or a formula. */
function Value({ e, path }: { e: unknown; path: string }) {
  const lit = literalText(e);
  if (lit !== null) return <span className="r3-lit">{lit}</span>;
  const x = obj(e);
  if (x && str(x.fact)) return <Fact name={x.fact as string} />;
  const tokens = isFormula(e) ? mathTokens3(e) : null;
  if (tokens) return <span className="r3-math"><MathLine tokens={tokens} /></span>;
  return <Expr e={e} path={path} inline />;
}

const isSimple = (e: unknown) => literalText(e) !== null || !!str(obj(e)?.fact) || isFormula(e);

function Comparison({ x, path }: { x: Obj; path: string }) {
  const { ctx } = useContext(ViewContext);
  const [a, b] = x.args as unknown[];
  const op = x.op as string;
  if (!isSimple(a) || !isSimple(b)) {
    return <Node path={path} className="r3-cmp"><Expr e={a} path={`${path}/args/0`} inline /> <span className="r3-rel">{relSymbol(op)}</span> <Expr e={b} path={`${path}/args/1`} inline /></Node>;
  }
  const math = [a, b].some(isFormula) || [a, b].some((v) => str(obj(v)?.fact) && factSymbol(obj(v)!.fact as string, ctx) !== factLabel(obj(v)!.fact as string, ctx));
  if (math) {
    const ta = mathTokens3(a) ?? [{ kind: "num" as const, text: literalText(a) ?? "" }];
    const tb = mathTokens3(b) ?? [{ kind: "num" as const, text: literalText(b) ?? "" }];
    return (
      <Node path={path} className="rv-formula r3-formula">
        <p className="rv-eq"><MathLine tokens={ta} /><span className="rv-m-rel">{relSymbol(op)}</span><MathLine tokens={tb} /></p>
        <Legend tokens={[...ta, ...tb]} />
      </Node>
    );
  }
  return <Node path={path} className="r3-limit"><Value e={a} path={`${path}/args/0`} /><span className="r3-rel">{relSymbol(op)}</span><Value e={b} path={`${path}/args/1`} /></Node>;
}

const GROUP: Record<string, { label: string; icon: IconName }> = {
  and: { label: "All of these", icon: "check-square" }, or: { label: "At least one of these", icon: "branch" }, not: { label: "Not the case", icon: "ban" },
};
const QUANT: Record<string, string> = { all: "For every", any: "For at least one", none: "For none of the" };

/** A condition that reads on one line: a fact, a limit between plain values (no symbol legend), options, "is stated". */
function isLeaf(e: unknown, ctx: RuleItem["context"]): boolean {
  const x = obj(e);
  const plain = (v: unknown) => literalText(v) !== null || (!!str(obj(v)?.fact) && factSymbol(obj(v)!.fact as string, ctx) === factLabel(obj(v)!.fact as string, ctx));
  if (literalText(e) !== null || (x && str(x.fact))) return true;
  const op = str(x?.op);
  const args = Array.isArray(x?.args) ? (x!.args as unknown[]) : [];
  if (!op || str(x?.over)) return false;
  if (COMPARISON.has(op) && args.length === 2) return args.every(plain);
  if ((op === "in" || op === "not_in") && args.length === 2) return plain(args[0]);
  return op === "known" && args.length === 1 && plain(args[0]);
}

const MAX_INLINE = 4;

function Group({ x, path }: { x: Obj; path: string }) {
  const { ctx } = useContext(ViewContext);
  const g = GROUP[x.op as string];
  const args = x.args as unknown[];
  if (args.length <= MAX_INLINE && args.every((a) => isLeaf(a, ctx))) {
    // a few plain conditions: one line, joined by the group's word
    return (
      <Node path={path} className={`r3-group ${x.op as string} compact`}>
        <p className="r3-group-head"><Icon name={g.icon} size={14} />{g.label}</p>
        <ul className="r3-inline">
          {args.map((a, i) => <li key={i}>{i > 0 && <span className="r3-joiner">{x.op === "or" ? "or" : "and"}</span>}<Expr e={a} path={`${path}/args/${i}`} /></li>)}
        </ul>
      </Node>
    );
  }
  return (
    <Node path={path} className={`r3-group ${x.op as string}`}>
      <p className="r3-group-head"><Icon name={g.icon} size={14} />{g.label}</p>
      <ol className="r3-children">{args.map((a, i) => <li key={i}><Expr e={a} path={`${path}/args/${i}`} /></li>)}</ol>
    </Node>
  );
}

function Aggregate({ x, path }: { x: Obj; path: string }) {
  const { ctx } = useContext(ViewContext);
  const over = x.over as string;
  const items = ctx?.facts[over]?.items;
  const what = items ? entityLabel(items, ctx) : factLabel(over, ctx);
  const op = x.op as string;
  const arg = (x.args as unknown[])[0];
  if (op in QUANT) {
    return (
      <Node path={path} className="r3-group quant">
        <p className="r3-group-head"><Icon name="layers" size={14} />{QUANT[op]} {what} of “{factLabel(over, ctx)}”</p>
        {arg !== undefined && <ol className="r3-children"><li><Expr e={arg} path={`${path}/args/0`} /></li></ol>}
      </Node>
    );
  }
  const verb: Record<string, string> = { count: "Number of", sum: "Sum over", min: "Smallest over", max: "Largest over" };
  return <span className="r3-agg" data-r3-path={path}>{verb[op] ?? op} {what} of “{factLabel(over, ctx)}”{arg !== undefined && <> ({op === "count" ? "where " : ""}<Expr e={arg} path={`${path}/args/0`} inline />)</>}</span>;
}

function TableView({ table, keys, unit }: { table: Obj; keys: string[]; unit?: string }) {
  const rows = Object.entries(table);
  const nested = rows.some(([, v]) => obj(v));
  if (!nested) {
    return (
      <table className="r3-table">
        <thead><tr><th>{keys[0] ?? "Key"}</th><th>Value{unit ? ` [${unit}]` : ""}</th></tr></thead>
        <tbody>{rows.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{String(v)}</td></tr>)}</tbody>
      </table>
    );
  }
  const cols = [...new Set(rows.flatMap(([, v]) => Object.keys(obj(v) ?? {})))];
  return (
    <table className="r3-table">
      <thead><tr><th>{keys[0] ?? "Key"} \ {keys[1] ?? "Key"}</th>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{rows.map(([k, v]) => (
        <tr key={k}><th scope="row">{k}</th>{cols.map((c) => { const cell = obj(v)?.[c]; return <td key={c}>{cell === undefined ? "—" : obj(cell) ? "…" : String(cell)}</td>; })}</tr>
      ))}</tbody>
    </table>
  );
}

function Lookup({ x, path }: { x: Obj; path: string }) {
  const { ctx } = useContext(ViewContext);
  const keys = (Array.isArray(x.lookup) ? x.lookup : [x.lookup]).map((k) => (str(obj(k)?.fact) ? factLabel(obj(k)!.fact as string, ctx) : literalText(k) ?? "key"));
  const unit = unitText(x.unit) || undefined;
  return (
    <Node path={path} className="r3-lookup">
      <p className="r3-group-head"><Icon name="list" size={14} />Value from the table, by {keys.join(" and ")}</p>
      {obj(x.table) && <TableView table={obj(x.table)!} keys={keys} unit={unit} />}
    </Node>
  );
}

function Cases({ x, path }: { x: Obj; path: string }) {
  const cases = x.cases as unknown[];
  return (
    <Node path={path} className="r3-cases">
      <ol className="r3-children">
        {cases.map((c, i) => (
          <li key={i} className="r3-case">
            <span className="r3-kw">If</span> <Expr e={obj(c)?.when} path={`${path}/cases/${i}/when`} inline />
            <span className="r3-kw"> then</span> <Value e={obj(c)?.then} path={`${path}/cases/${i}/then`} />
          </li>
        ))}
        {x.else !== undefined && <li className="r3-case"><span className="r3-kw">Otherwise</span> <Value e={x.else} path={`${path}/else`} /></li>}
      </ol>
    </Node>
  );
}

function Evidence({ x, path }: { x: Obj; path: string }) {
  const states = Array.isArray(x.states) ? x.states.filter((s): s is string => typeof s === "string") : [];
  return (
    <Node path={path} className="r3-card evidence">
      <p className="r3-card-head"><Icon name="file" size={15} /><strong>Evidence:</strong> {x.evidence as string}{str(x.by) && <span className="r3-muted"> · issued by {x.by as string}</span>}</p>
      {states.length > 0 && <ul className="r3-checklist" aria-label="It must state">{states.map((s, i) => <li key={i}><span className="r3-box" aria-hidden="true" />{s}</li>)}</ul>}
      {x.assess === true && <p className="r3-note"><Icon name="user" size={13} />Its content must also be assessed by a qualified person.</p>}
    </Node>
  );
}

function Action({ x, path }: { x: Obj; path: string }) {
  const when = [
    str(x.within) && `within ${durationText(x.within)}${str(x.from) ? ` after ${x.from as string}` : ""}`,
    str(x.for) && `for ${durationText(x.for)}${str(x.from) ? ` from ${x.from as string}` : ""}`,
    str(x.before) && `before ${x.before as string}`,
  ].filter(Boolean) as string[];
  return (
    <Node path={path} className="r3-card action">
      <p className="r3-card-head"><Icon name="check-square" size={15} /><strong>Action:</strong> {x.action as string}</p>
      <ul className="r3-facts">
        {str(x.by) && <li><span>Who</span>{x.by as string}</li>}
        {str(x.to) && <li><span>To</span>{x.to as string}</li>}
        {when.map((w, i) => <li key={i} className="r3-deadline"><span><Icon name="clock" size={12} /> Deadline</span>{w}</li>)}
      </ul>
    </Node>
  );
}

/** One expression of the rule, recursively. `inline` keeps a simple value in the sentence it belongs to. */
function Expr({ e, path, inline = false }: { e: unknown; path: string; inline?: boolean }): ReactNode {
  const { ctx } = useContext(ViewContext);
  const lit = literalText(e);
  if (lit !== null) return inline ? <span className="r3-lit">{lit}</span> : <Node path={path}><span className="r3-lit">{lit}</span></Node>;
  const x = obj(e);
  if (!x) return <span className="r3-muted">(nothing stated)</span>;
  if (str(x.fact)) {
    const f = <Fact name={x.fact as string} />;
    return inline ? f : <Node path={path}>{f} <span className="r3-muted">is true</span></Node>;
  }
  if (str(x.judgement)) {
    return <Node path={path} className="r3-judgement"><span className="r3-badge judgement"><Icon name="user" size={12} />Assessed by a person</span>{x.judgement as string}{str(x.by) && <span className="r3-muted"> · by {x.by as string}</span>}</Node>;
  }
  if (str(x.unresolved)) {
    return (
      <Node path={path} className="r3-unresolved">
        <span className="r3-badge unresolved"><Icon name="alert" size={12} />Not expressed as logic</span>
        <q>{x.unresolved as string}</q><span className="r3-muted"> — {x.reason as string}</span>
      </Node>
    );
  }
  if (str(x.rule) && (x.is === "applicable" || x.is === "met")) {
    return <Node path={path} className="r3-ruleref"><RuleLink id={x.rule as string} /> {x.is === "met" ? "is met" : "applies"}{str(x.for) && <span className="r3-muted"> (for {factLabel(x.for as string, ctx)})</span>}</Node>;
  }
  if (str(x.evidence)) return <Evidence x={x} path={path} />;
  if (str(x.action)) return <Action x={x} path={path} />;
  if (x.lookup !== undefined && obj(x.table)) return <Lookup x={x} path={path} />;
  if (Array.isArray(x.cases)) return <Cases x={x} path={path} />;
  const op = str(x.op);
  const args = Array.isArray(x.args) ? x.args : [];
  if (!op) return <code className="r3-raw">{JSON.stringify(e)}</code>;
  if (str(x.over)) return <Aggregate x={x} path={path} />;
  if (op === "and" || op === "or" || op === "not") return <Group x={x} path={path} />;
  if (COMPARISON.has(op) && args.length === 2) return <Comparison x={x} path={path} />;
  if (op === "between" && args.length === 3) {
    const b = str(x.bounds) ?? "[]";
    return (
      <Node path={path} className="r3-limit">
        <Value e={args[0]} path={`${path}/args/0`} /><span className="r3-rel">{b[0] === "[" ? "≤" : "<"}</span>
        <Value e={args[1]} path={`${path}/args/1`} /><span className="r3-rel">{b[1] === "]" ? "≤" : "<"}</span>
        <Value e={args[2]} path={`${path}/args/2`} />
      </Node>
    );
  }
  if ((op === "in" || op === "not_in") && args.length === 2) {
    const options = Array.isArray(args[1]) ? (args[1] as unknown[]).map(String) : null;
    return (
      <Node path={path} className="r3-in">
        <Value e={args[0]} path={`${path}/args/0`} /> <span className="r3-kw">{op === "in" ? "is one of" : "is none of"}</span>{" "}
        {options ? options.map((o) => <span key={o} className="r3-chip">{o}</span>) : <Value e={args[1]} path={`${path}/args/1`} />}
      </Node>
    );
  }
  if (op === "known" && args.length === 1) return <Node path={path}><Value e={args[0]} path={`${path}/args/0`} /> <span className="r3-kw">is stated</span></Node>;
  if (isFormula(e)) {
    const tokens = mathTokens3(e);
    if (tokens) return inline ? <span className="r3-math"><MathLine tokens={tokens} /></span> : <Node path={path} className="rv-formula r3-formula"><p className="rv-eq"><MathLine tokens={tokens} /></p><Legend tokens={tokens} /></Node>;
  }
  return <Node path={path}><span className="r3-kw">{op}</span>({args.map((a, i) => <span key={i}>{i ? ", " : ""}<Expr e={a} path={`${path}/args/${i}`} inline /></span>)})</Node>;
}

// ── the rule ─────────────────────────────────────────────────────────────────────────────────────────────────────────

function Part({ icon, label, tone, children, count }: { icon: IconName; label: string; tone: string; children: ReactNode; count?: number }) {
  return (
    <details className={`rv-sec ${tone}`} open>
      <summary>
        <Icon name={icon} size={18} /><span className="rv-sec-label">{label}</span>
        {count !== undefined && count > 1 && <span className="rv-count">{count}</span>}
        <span className="rv-sec-chev" aria-hidden="true"><Icon name="chevron-down" size={16} /></span>
      </summary>
      <div className="rex-block rv-sec-body r3-body">{children}</div>
    </details>
  );
}

function ExceptionBranch({ x, path }: { x: Obj; path: string }) {
  const effect = str(x.effect) ?? "not_applicable";
  const nested = Array.isArray(x.exceptions) ? x.exceptions : [];
  return (
    <Node path={path} className={`r3-branch ${effect}`}>
      <p className="r3-branch-head"><span className="r3-kw">{effect === "alternative" ? "Alternatively, when" : "Except when"}</span>{str(obj(x.src)?.element ?? x.src) && <PdfLink element={(str(x.src) ?? obj(x.src)!.element) as string} />}</p>
      {str(x.text) && <p className="r3-text-small">{x.text as string}</p>}
      <Expr e={x.when} path={`${path}/when`} />
      <p className="r3-effect"><Icon name={effect === "review" ? "user" : effect === "not_applicable" ? "ban" : "branch"} size={14} />{EFFECT_LABEL[effect] ?? effect}</p>
      {x.require !== undefined && <Expr e={x.require} path={`${path}/require`} />}
      {nested.length > 0 && (
        <div className="r3-nested">
          {nested.map((n, i) => (
            <Node key={i} path={`${path}/exceptions/${i}`} className="r3-branch cancel">
              <p className="r3-branch-head"><span className="r3-kw">But this exception does not hold when</span></p>
              {str(obj(n)?.text) && <p className="r3-text-small">{obj(n)!.text as string}</p>}
              <Expr e={obj(n)?.when} path={`${path}/exceptions/${i}/when`} />
            </Node>
          ))}
        </div>
      )}
    </Node>
  );
}

function Target({ rule }: { rule: Obj }) {
  const { ctx } = useContext(ViewContext);
  const t = obj(rule.target);
  const problem = targetProblem(rule, ctx);
  const effect = str(rule.effect) ?? "not_applicable";
  const affected = t && str(t.element) && ctx ? targetedRules(t.element as string, ctx) : [];
  return (
    <Node path="/target" className="r3-target">
      {t && str(t.rule) && <p><span className="r3-kw">Changes</span> <RuleLink id={t.rule as string} />{str(t.node) && <span className="r3-muted"> (its part “{t.node as string}”)</span>}</p>}
      {t && str(t.element) && (
        <p><span className="r3-kw">Changes the requirement stated in</span> <PdfLink element={t.element as string}>this passage</PdfLink>
          {affected.length > 0 && <>: {affected.map((r, i) => <span key={r.id}>{i ? ", " : ""}<RuleLink id={r.id} /></span>)}</>}</p>
      )}
      <p className="r3-effect"><Icon name="branch" size={14} />{EFFECT_LABEL[effect] ?? effect}</p>
      {problem && <p className="r3-warning"><Icon name="alert" size={14} />{problem}</p>}
    </Node>
  );
}

/** The class of a rule as the checks of the effective rule set give it: what it means for the reviewer. None of them is a
 *  decision: every rule is reviewed by a person. */
export const CLASS_UI: Record<ReviewClass, { label: string; icon: IconName; text: string }> = {
  no_issues: { label: "No issues detected", icon: "check",
    text: "The checks of form, logic, units, references and sources found nothing, and nothing in the text is left to a person. This is no compliance decision: review the rule against its source." },
  potential_issues: { label: "Potential issues", icon: "alert",
    text: "A check found something that may be a defect of the extraction. Each reason below says what; the rule may still be right." },
  requires_judgement: { label: "Requires human judgement", icon: "user",
    text: "The checks found no defect, but something is left to a person: a judgement, wording without logic, an assumption, content outside the extraction, or a correction to confirm. Each reason below says what." },
  invalid: { label: "Not valid Rule JSON 3.0", icon: "braces", text: "It cannot be accepted yet. Correct it with Edit, or reject it if the passage is not an operative rule." },
};
/** What one finding means: a possible defect, a person's judgement, an assumption, missing context, a provision outside the selection. */
export const CONCERN_LABEL: Record<ReviewConcern, string> = {
  potential_issue: "Potential issue", judgement: "Human judgement", assumption: "Assumption to confirm",
  missing_context: "Context missing in extraction", not_selected: "Provision not selected", external: "Needs data outside the document",
};
const CONCERN_ORDER: ReviewConcern[] = ["potential_issue", "missing_context", "not_selected", "assumption", "external", "judgement"];

/** What the checks found. `issues`: why the record is not valid Rule JSON 3.0 within its rule set, which outweighs its class. */
function Findings({ findings, reasons = [], cls, issues }: { findings: RuleFinding[]; reasons?: ReviewReason[]; cls?: ReviewClass | null; issues: string[] | null }) {
  const { onShowInPdf } = useContext(ViewContext);
  const go = (path: string) => {
    const at = document.querySelector(`[data-r3-path="${CSS.escape(path)}"]`);
    if (at) { at.scrollIntoView({ block: "center", behavior: "smooth" }); at.classList.add("r3-flash"); window.setTimeout(() => at.classList.remove("r3-flash"), 1200); }
  };
  const links = (f: RuleFinding) => (
    <span className="r3-finding-links">
      {f.path && <button type="button" className="r3-pdflink" onClick={() => go(f.path)} title={`Show the part of the rule (${f.path})`}><Icon name="target" size={13} />Show part</button>}
      {f.element && onShowInPdf && <PdfLink element={f.element} />}
    </span>
  );
  const shown = issues ? "invalid" : cls;
  if (shown) {
    const ui = CLASS_UI[shown];
    const invalid = findings.filter((f) => f.category === "invalid_logic" && !issues?.includes(f.message)); // a scope's own invalid findings (a rule's are its `issues`)
    const sorted = [...reasons].sort((a, b) => CONCERN_ORDER.indexOf(a.concern) - CONCERN_ORDER.indexOf(b.concern));
    return (
      <div className={`r3-findings r3-class ${shown}`} aria-label="Review classification">
        <p className="r3-class-head"><Icon name={ui.icon} size={16} /><strong>{ui.label}</strong>{reasons.length > 0 && <span className="r3-muted"> · {reasons.length} reason{reasons.length === 1 ? "" : "s"}</span>}</p>
        <p className="r3-class-text">{ui.text}</p>
        {(sorted.length > 0 || invalid.length > 0 || issues) && (
          <ul>
            {issues?.map((i) => <li key={i} className="r3-finding invalid_logic"><span className="r3-badge">Invalid</span><code>{i}</code></li>)}
            {invalid.map((f, i) => <li key={`i${i}`} className="r3-finding invalid_logic"><span className="r3-badge">Invalid</span><span>{f.message}</span>{links(f)}</li>)}
            {sorted.map((f, i) => (
              <li key={i} className={`r3-finding ${f.category} concern-${f.concern}`}>
                <span className="r3-badge">{CONCERN_LABEL[f.concern] ?? f.concern}</span>
                <span>{f.message}</span>
                {links(f)}
                {f.extractedBy && f.extractedBy.length > 0 && (
                  <span className="r3-extracted">The referenced provision is extracted in this rule set: {f.extractedBy.map((id, j) => <span key={id}>{j ? ", " : ""}<RuleLink id={id} /></span>)}</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  if (!findings.length) {
    return <p className="rv-check" role="note"><Icon name="check" size={16} />No issues flagged by the validator. It checks form, units, references and sources, not whether the rule states its source correctly.</p>;
  }
  return (
    <div className="r3-findings" aria-label="Validator findings">
      <p className="rex-block-title">Validator findings ({findings.length})</p>
      <ul>
        {findings.map((f, i) => (
          <li key={i} className={`r3-finding ${f.category}`}>
            <span className="r3-badge">{CATEGORY_LABEL[f.category] ?? f.category}</span>
            <span>{f.message}</span>
            {links(f)}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Rule3View({ rule, onSelectRule, onShowInPdf }: { rule: RuleItem; onSelectRule?: (id: string) => void; onShowInPdf?: (elementId: string) => void }) {
  const r = rule.effective;
  const ctx = rule.context;
  const findings = rule.entry?.findings ?? [];
  const byPath = new Map<string, RuleFinding[]>();
  for (const f of findings) byPath.set(f.path, [...(byPath.get(f.path) ?? []), f]);
  const modality = str(r.modality);
  const review = obj(r.review) ?? {};
  const ambiguities = Array.isArray(review.ambiguities) ? review.ambiguities : [];
  const notes = Array.isArray(review.notes) ? review.notes.filter((n): n is string => typeof n === "string" && n.trim() !== "") : [];
  const exceptions = Array.isArray(r.exceptions) ? r.exceptions.map(obj).filter((x): x is Obj => !!x) : [];
  const scopes = (Array.isArray(r.scopes) ? r.scopes : []).filter((s): s is string => typeof s === "string");
  const incoming = incomingDerogations(rule.id, ctx);
  const references = Array.isArray(r.references) ? r.references.map(obj).filter((x): x is Obj => !!x) : [];
  // rules its conditions or requirement name; those it only cites are under References, its target under Derogation
  const cited = new Set(references.map((x) => str(x.rule)));
  const deps = dependencies3(r).filter((d) => d !== str(obj(r.target)?.rule) && !cited.has(d));
  const origin = str(review.origin);
  return (
    <ViewContext.Provider value={{ ctx, findings: byPath, onSelectRule, onShowInPdf }}>
      <div className="r3" data-rule-json="3.0">
        {/* the card's heading is the title, or the sentence when there is none: the sentence is not written twice */}
        {str(r.title) && r.title !== r.text && <p className="r3-text">{r.text as string}</p>}
        <ul className="r3-facts">
          {modality && <li><span>Modality</span><strong className={`r3-modality ${modality}`}>{MODALITY_LABEL[modality] ?? modality}</strong></li>}
          {str(r.subject) && <li><span>Applies to</span>{entityLabel(r.subject as string, ctx)}</li>}
          {str(r.actor) && <li><span>Who</span>{r.actor as string}</li>}
          {origin && <li><span>Origin</span>{ORIGIN_LABEL[origin] ?? origin}</li>}
        </ul>

        {scopes.length > 0 && (
          <Part icon="cube" label="Scope" tone="plain" count={scopes.length}>
            {scopes.map((id) => { const s = ctx?.scopes[id]; return <p key={id}>{s?.text ?? (s?.governs.join(", ") || id)}{s?.subject && <span className="r3-muted"> · for {entityLabel(s.subject, ctx)}</span>}</p>; })}
          </Part>
        )}
        {r.when !== undefined && <Part icon="branch" label="Applies when" tone="cond"><Expr e={r.when} path="/when" /></Part>}
        {r.type === "definition" && (
          <Part icon="book" label="Definition" tone="def">
            {str(r.defines) && <p><span className="r3-kw">Defines</span> <Fact name={r.defines as string} /></p>}
            {r.means !== undefined && <Expr e={r.means} path="/means" />}
          </Part>
        )}
        {r.type === "derogation" && <Part icon="branch" label="Derogation" tone="exc"><Target rule={r} /></Part>}
        {r.require !== undefined && <Part icon="target" label={REQUIRE_LABEL[modality ?? "must"] ?? "Requirement"} tone="main"><Expr e={r.require} path="/require" /></Part>}
        {exceptions.length > 0 && (
          <Part icon="alert" label={exceptions.length === 1 ? "Exception" : "Exceptions and alternatives"} tone="exc" count={exceptions.length}>
            {exceptions.map((x, i) => <ExceptionBranch key={i} x={x} path={`/exceptions/${i}`} />)}
          </Part>
        )}
        {(incoming.length > 0 || deps.length > 0) && (
          <Part icon="link" label="Related rules" tone="plain">
            {incoming.length > 0 && <p><span className="r3-kw">Changed by</span> {incoming.map((d, i) => <span key={d.id}>{i ? ", " : ""}<RuleLink id={d.id} /></span>)}</p>}
            {deps.length > 0 && <p><span className="r3-kw">Depends on</span> {deps.map((d, i) => <span key={d}>{i ? ", " : ""}<RuleLink id={d} /></span>)}</p>}
          </Part>
        )}
        {references.length > 0 && (
          <Part icon="link" label="References" tone="plain" count={references.length}>
            <ul className="r3-refs">{references.map((x, i) => (
              <li key={i}>{x.citation as string}{str(x.relationship) && <span className="r3-muted"> · {(x.relationship as string).replace(/_/g, " ")}</span>}
                {str(x.rule) && <> · <RuleLink id={x.rule as string} /></>}{str(x.element) && <> · <PdfLink element={x.element as string} /></>}</li>
            ))}</ul>
          </Part>
        )}
        {ambiguities.length > 0 && (
          <div className="r3-ambiguities" role="note" aria-label="Ambiguities">
            <p className="rex-block-title">Needs a person: ambiguous wording</p>
            <ul>{ambiguities.map((a, i) => {
              const x = obj(a);
              const about = str(x?.about) ?? "other";
              return <li key={i} className={about}><span className="r3-badge">{ABOUT_LABEL[about] ?? about}</span>{str(a) ?? (x?.text as string)}</li>;
            })}</ul>
          </div>
        )}
        {notes.length > 0 && (
          <div className="r3-notes" role="note" aria-label="Notes of the extraction">
            <p className="rex-block-title">Notes of the extraction</p>
            <ul>{notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
          </div>
        )}
        <Findings findings={findings} reasons={rule.reasons} cls={rule.reviewClass} issues={invalidIssues(rule)} />
      </div>
    </ViewContext.Provider>
  );
}

// ── a scope (where the document or a part of it applies), reviewed like a rule ──────────────────────────────────────────

/** A scope's finding path relative to the scope (`/scopes/2/unless/0` → `/unless/0`), so it is shown at its node. */
const scopeRelative = (path: string): string => path.replace(/^\/scopes\/\d+/, "") || "";

/** One Rule JSON 3.0 scope: what it governs, the subject it restricts, its applicability condition, every exclusion with its
 *  source (unresolved ones marked: their content is not in the rule set, so whether they apply cannot be evaluated), its
 *  sources, the rules whose applicability it decides, and the validator's findings on it. Nothing is evaluated here. */
export function ScopeView({ scope, onSelectRule, onShowInPdf }: { scope: RuleItem; onSelectRule?: (id: string) => void; onShowInPdf?: (elementId: string) => void }) {
  const s = scope.effective;
  const ctx = scope.context;
  const entry = scope.entry;
  const findings = (entry?.findings ?? []).map((f) => ({ ...f, path: scopeRelative(f.path) }));
  const byPath = new Map<string, RuleFinding[]>();
  for (const f of findings) byPath.set(f.path, [...(byPath.get(f.path) ?? []), f]);
  const unless = Array.isArray(s.unless) ? s.unless : [];
  const unresolved = new Set(entry?.unresolvedExclusions ?? []);
  const quoted = Array.isArray(obj(s.reading)?.exclusions) ? (obj(s.reading)!.exclusions as unknown[]).filter((q): q is string => typeof q === "string") : [];
  const perEntry = quoted.length === unless.length; // the quoted wording is shown beside each entry only when it lines up one to one
  const sources = (Array.isArray(s.src) ? s.src : []).map(srcOf).filter((x): x is { element: string; sentence?: string } => !!x);
  const affected = entry?.affectedRules ?? [];
  const governs = scopeParts(s.governs);
  const excepted = scopeParts(s.except);
  const whole = governs.includes("document");
  const allowListMissing = findings.some((f) => f.code === "scope_allow_list_missing");
  const parts = (ids: string[]) => ids.map((id, i) => <span key={id}>{i ? ", " : ""}<PdfLink element={id}>{id}</PdfLink></span>);
  return (
    <ViewContext.Provider value={{ ctx, findings: byPath, onSelectRule, onShowInPdf }}>
      <div className="r3 r3-scope" data-rule-json="3.0" data-scope={String(s.id)}>
        {str(s.text) && <p className="r3-text">{s.text as string}</p>}
        <ul className="r3-facts">
          <li><span>Governs</span>{whole ? "the whole document" : parts(governs)}</li>
          {excepted.length > 0 && <li className="r3-scope-except"><span>Except</span>{parts(excepted)}</li>}
          {str(s.subject) && <li><span>Restricts</span>{entityLabel(s.subject as string, ctx)}</li>}
          <li><span>Exclusions</span>{unless.length}{unresolved.size > 0 && <strong className="r3-unresolved-count"> · {unresolved.size} unresolved</strong>}</li>
        </ul>
        {(unresolved.size > 0 || entry?.unresolvedCondition) && (
          <p className="r3-warning r3-scope-warning" role="note"><Icon name="alert" size={14} />
            {entry?.unresolvedCondition ? "Its applicability condition is partly not expressed as logic" : ""}
            {entry?.unresolvedCondition && unresolved.size > 0 ? "; " : ""}
            {unresolved.size > 0 ? `${unresolved.size} exclusion${unresolved.size === 1 ? " is" : "s are"} not expressed as logic` : ""}
            . Whether the {affected.length === 1 ? "rule it governs applies" : `${affected.length} rules it governs apply`} cannot be evaluated reliably for those cases: check the wording, and edit the scope or give a reason when you accept it.
          </p>
        )}
        {excepted.length > 0 && (whole && unless.length > 0
          ? <p className="r3-scope-selective" role="note"><strong>Selective applicability:</strong> where {unless.length === 1 ? "the exclusion" : "an exclusion"} below
              holds, only {parts(excepted)} {excepted.length === 1 ? "applies" : "apply"}; the rest of the document does not apply there.
              Elsewhere the whole document applies{s.when !== undefined ? " when its condition holds" : ""}.</p>
          : <p className="r3-muted r3-scope-note" role="note">The excepted provisions are not restricted by this scope: they also apply where the rest of what it governs does not.</p>
        )}
        {allowListMissing && (
          <p className="r3-warning r3-scope-warning" role="note"><Icon name="alert" size={14} />The wording lets only certain provisions apply to a class of
            objects, but this scope does not say so: as extracted, {whole ? "the whole document" : parts(governs)} {s.for !== undefined ? "is restricted only for that class and " : ""}every
            other provision still applies to those objects. The form that states it: governs the whole document, the allowed provisions as
            “Except”, the class of objects as an exclusion. Edit the scope, or give a reason when you accept it.</p>
        )}
        {s.for !== undefined && (
          <Part icon="cube" label="Restricts only (class of objects)" tone="cond">
            <Expr e={s.for} path="/for" />
            <p className="r3-muted">{s.when === undefined && unless.length === 0
              ? "No condition and no exclusion is stated for this class, so the scope restricts nothing."
              : "Objects outside this class are not restricted by this scope."}</p>
          </Part>
        )}
        <Part icon="branch" label={s.for !== undefined ? "For that class, applies only when" : "Applies when"} tone="cond">
          {s.when !== undefined ? <Expr e={s.when} path="/when" /> : <p className="r3-muted">No condition stated: it applies to every {str(s.subject) ? entityLabel(s.subject as string, ctx) : "case"} within what it governs.</p>}
        </Part>
        <Part icon="ban" label="Does not apply when (exclusions)" tone="exc" count={unless.length}>
          {unless.length === 0 ? <p className="r3-muted">No exclusion stated.</p> : (
            <ol className="r3-exclusions">
              {unless.map((u, i) => {
                const src = srcOf(obj(u)?.src);
                const open = unresolved.has(i + 1);
                return (
                  <li key={i} className={open ? "unresolved" : undefined}>
                    <div className="r3-node r3-branch not_applicable">
                      <p className="r3-branch-head">
                        <span className="r3-kw">Exclusion {i + 1}</span>
                        {open && <span className="r3-badge unresolved"><Icon name="alert" size={12} />Unresolved</span>}
                        {src && <PdfLink element={src.element} />}
                      </p>
                      {perEntry && <p className="r3-text-small"><q>{quoted[i]}</q></p>}
                      <Expr e={u} path={`/unless/${i}`} />
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
          {!perEntry && quoted.length > 0 && (
            <details className="r3-quoted"><summary>Quoted wording of the exclusions ({quoted.length})</summary><ol>{quoted.map((q, i) => <li key={i}><q>{q}</q></li>)}</ol></details>
          )}
        </Part>
        <Part icon="file" label="Sources" tone="plain" count={sources.length}>
          {sources.length === 0 ? <p className="r3-warning"><Icon name="alert" size={14} />The scope cites no source.</p> : (
            <ul className="r3-refs">{sources.map((x, i) => <li key={`${x.element}#${i}`}><PdfLink element={x.element}>{x.element}</PdfLink>{x.sentence && <span className="r3-muted"> · {x.sentence}</span>}</li>)}</ul>
          )}
        </Part>
        <Part icon="link" label="Rules it governs" tone="plain" count={affected.length}>
          {affected.length === 0
            ? <p className="r3-muted">{entry ? "No rule of this set is governed by this scope." : "Which rules it governs is known once the review state is loaded."}</p>
            : <p className="r3-affected">{affected.map((id, i) => <span key={id}>{i ? ", " : ""}<RuleLink id={id} /></span>)}</p>}
        </Part>
        <Findings findings={findings} reasons={scope.reasons?.map((f) => ({ ...f, path: scopeRelative(f.path) }))} cls={scope.reviewClass} issues={invalidIssues(scope)} />
      </div>
    </ViewContext.Provider>
  );
}

function srcOf(v: unknown): { element: string; sentence?: string } | null {
  const x = Array.isArray(v) ? v[0] : v;
  const element = str(x) ?? str(obj(x)?.element);
  return element ? { element, sentence: str(obj(x)?.sentence) } : null;
}
