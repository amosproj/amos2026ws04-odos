// The explanation panels of a RUML result: "Why this result?" in four steps, the digital-twin evidence (values used, what
// was read, along which relations, from which objects, and the original JSON of those objects when the run's own twin file
// is available), and the evaluation flow as a tree of the engine's own nodes. Everything shown comes from the record and,
// for the original JSON, from the run's twin file verified by its SHA-256 (see twinSource.ts).
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { check, opText, termText, whyTree, type WhyNode } from "./explanation";
import { childrenOf, deriveText, nodeState, operatorText, roleText, walkTwin, type StepTone, type TwinValue, type Visit, type WhyStep } from "./evidence";
import type { NodeTrace, RumlRecord } from "./rumlApi";
import type { TwinLoad } from "./twinSource";

// ── small parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** Copies a text (an identifier, a JSON excerpt) to the clipboard; says so for a moment. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState<"copied" | "failed" | null>(null);
  useEffect(() => { if (!done) return; const t = setTimeout(() => setDone(null), 1500); return () => clearTimeout(t); }, [done]);
  return (
    <button type="button" className="cv-copy" aria-label={`Copy ${label}`} title={`Copy ${label}`}
            onClick={() => {
              if (!navigator.clipboard) { setDone("failed"); return; }
              navigator.clipboard.writeText(text).then(() => setDone("copied"), () => setDone("failed"));
            }}>
      {done === "copied" ? "Copied" : done === "failed" ? "Copy failed" : "Copy"}
    </button>
  );
}

const SYMBOL: Record<StepTone, string> = { ok: "✓", bad: "×", unknown: "?", skip: "–", neutral: "•" };
const Mark = ({ tone }: { tone: StepTone }) => <span className={`cv-mark cv-tone-${tone}`} aria-hidden="true">{SYMBOL[tone]}</span>;

// ── "Why this result?" ─────────────────────────────────────────────────────────────────────────────────────────────

const STEP_LABEL: Record<WhyStep["key"], string> = { applies: "Applies?", data: "Data", check: "Checked", shape: "Shape", outcome: "Result" };

export function WhyThisResult({ steps }: { steps: WhyStep[] }) {
  return (
    <section className="cv-why" aria-label="Why this result?">
      <h4 className="cv-why-title">Why this result?</h4>
      <ol className="cv-why-steps">
        {steps.map((s) => (
          <li key={s.key} className={`cv-why-step cv-tone-${s.tone}`}>
            <Mark tone={s.tone} />
            <div>
              <small className="cv-why-kicker">{STEP_LABEL[s.key]}</small>
              <strong>{s.title}</strong>
              {s.lines.length > 0 && <ul>{s.lines.map((l, i) => <li key={i}>{l}</li>)}</ul>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

// ── digital twin evidence ──────────────────────────────────────────────────────────────────────────────────────────

const stepText = (step: string) => (step.startsWith("^") ? `listed in “${step.slice(1)}” of` : step);

/** One twin object of the original file, its relevant properties marked. */
function RawObject({ visit }: { visit: Visit }) {
  const entries = Object.entries(visit.object);
  return (
    <div className="cv-raw-object">
      <div className="cv-raw-head"><code>{visit.id}</code><CopyButton text={JSON.stringify(visit.object, null, 2)} label={`the JSON of ${visit.id}`} /></div>
      <pre className="cv-raw-json" aria-label={`Original JSON of ${visit.id}`}>
        {"{\n"}
        {entries.map(([k, v], i) => (
          <span key={k} className={visit.keys.includes(k) ? "cv-raw-used" : undefined}>
            {`  ${JSON.stringify(k)}: ${JSON.stringify(v)}${i < entries.length - 1 ? "," : ""}\n`}
          </span>
        ))}
        {"}"}
      </pre>
    </div>
  );
}

function OriginalJson({ value, twin }: { value: TwinValue; twin: TwinLoad | "loading" }) {
  if (twin === "loading") return <p className="muted" role="status">Loading the run’s twin file…</p>;
  if (!twin.ok) return <p className="muted" role="note">{twin.reason}</p>;
  const start = value.sources[0];
  const walk = start ? walkTwin(twin.twin.objects, start, value.path) : { visits: [], end: null };
  const visits = walk.visits;
  // a derived value over a collection: the objects at the end of the path are the ones it was taken over
  const over = value.derive && walk.end && walk.end.length && walk.end[0] !== start && walk.end.every((id) => twin.twin.objects.has(id)) ? walk.end : null;
  const itemRefs = (value.items ?? []).map((it) => it.ref).filter((r): r is string => !!r && !visits.some((v) => v.id === r));
  const items = itemRefs.map((id) => twin.twin.objects.get(id)).filter(Boolean).map((object, i) => ({ id: itemRefs[i], object: object!, keys: [] as string[] }));
  const all = [...visits, ...items];
  if (!all.length) return <p className="muted" role="note">The objects this value was read from are not in the run’s twin file.</p>;
  const used = new Set(visits.flatMap((v) => v.keys));
  const absent = value.path.map((step) => step.replace(/^\^/, "")).filter((step) => !used.has(step));
  return (
    <div className="cv-raw">
      <p className="cv-raw-note">Raw source data from <code>{twin.twin.name}</code> (the file this run used, SHA-256 verified). Highlighted: the properties the path {value.path.length ? <code>{value.path.join(" → ")}</code> : null} used.</p>
      {over && <p className="cv-raw-note">The {deriveText(value.derive!)} was taken over the objects at the end of the path: {over.map((id) => <code key={id}>{id}</code>)}.</p>}
      {absent.length > 0 && <p className="cv-raw-note" role="note">Not found in these objects: {absent.map((a) => <code key={a}>{a}</code>)} (the twin does not contain {absent.length === 1 ? "this property" : "these properties"} there).</p>}
      {all.map((v) => <RawObject key={v.id} visit={v} />)}
    </div>
  );
}

function ValueCard({ value, twin, onLoad }: { value: TwinValue; twin: TwinLoad | "loading" | null; onLoad: () => void }) {
  const [raw, setRaw] = useState(false);
  const start = value.sources[0];
  const reached = value.sources.slice(1);
  return (
    <li className={`cv-ev${value.decisive ? " cv-ev-decisive" : ""}`}>
      <div className="cv-ev-head">
        <strong>{value.name}</strong>
        {value.decisive && <span className="cv-ev-tag">decided the result</span>}
      </div>
      <dl className="cv-ev-facts">
        <div><dt>Value used by the rule</dt><dd className={value.unknown ? "cv-ev-missing" : undefined}>{value.unknown ? "not available" : value.used}
          {value.converted && <small> converted by the twin mapping from the value read</small>}</dd></div>
        {value.read !== null && (
          <div><dt>{value.derive ? "Derived from the twin" : "Read from the twin"}</dt>
            <dd>{value.read}{value.derive && <small> ({deriveText(value.derive)}, computed by the twin mapping)</small>}
              {value.part && <small> operand {value.part} of the value</small>}</dd></div>
        )}
        {start && (
          <div><dt>Where</dt>
            <dd className="cv-ev-path"><code>{start}</code>{value.path.map((s, i) => <span key={i}><span className="cv-ev-arrow" aria-hidden="true">→</span>{stepText(s)}</span>)}
              {reached.length > 0 && <small>related objects read: {reached.slice(0, 6).map((r) => <code key={r}>{r}</code>)}{reached.length > 6 && ` +${reached.length - 6} more`}</small>}</dd></div>
        )}
      </dl>
      {value.items && (
        <details className="cv-ev-items">
          <summary>{value.items.length} item{value.items.length === 1 ? "" : "s"} of the collection</summary>
          {value.items.length === 0 ? <p className="muted">The collection is empty in the twin.</p> : (
            <table className="ruml-table">
              <thead><tr><th>Object</th><th>Values read (before any conversion by the mapping)</th></tr></thead>
              <tbody>{value.items.map((it, i) => (
                <tr key={`${it.ref ?? i}`}><td><code>{it.ref ?? `item ${i + 1}`}</code></td>
                  <td>{it.values ? Object.entries(it.values).map(([k, v]) => <span key={k} className="cv-ev-kv"><code>{k}</code> {String(v)}</span>) : "—"}</td></tr>))}
              </tbody>
            </table>
          )}
        </details>
      )}
      <div className="cv-ev-tools">
        {value.fact && <span className="cv-ev-id"><small>fact</small> <code>{value.fact}</code><CopyButton text={value.fact} label="the fact id" /></span>}
        <span className="cv-ev-id"><small>datapoint</small> <code>{value.datapoint}</code><CopyButton text={value.datapoint} label="the datapoint id" /></span>
        {start && (
          <button type="button" className="cv-link-btn" aria-expanded={raw} onClick={() => { if (!raw && !twin) onLoad(); setRaw(!raw); }}>
            {raw ? "Hide original JSON" : "Show original JSON"}
          </button>
        )}
      </div>
      {raw && twin && <OriginalJson value={value} twin={twin} />}
    </li>
  );
}

export function TwinEvidence({ values, loadTwin }: { values: TwinValue[]; loadTwin?: (() => Promise<TwinLoad>) | null }) {
  const [twin, setTwin] = useState<TwinLoad | "loading" | null>(null);
  const [others, setOthers] = useState(false);
  const load = () => {
    if (!loadTwin) { setTwin({ ok: false, reason: "The original twin file is not available for this result." }); return; }
    setTwin("loading");
    void loadTwin().then(setTwin, () => setTwin({ ok: false, reason: "The run’s twin file could not be loaded." }));
  };
  const decisive = values.filter((v) => v.decisive);
  const rest = values.filter((v) => !v.decisive);
  const shown = decisive.length ? [...decisive, ...(others ? rest : [])] : values;
  return (
    <div className="cv-evidence">
      <p className="cv-ev-legend"><strong>Value used by the rule</strong>: what the rule compared, after the twin mapping. <strong>Read from the twin</strong>: what the mapping read (or derived) from the twin.
        <strong> Original JSON</strong>: the twin’s own objects, unchanged.</p>
      <ul className="cv-ev-list">{shown.map((v) => <ValueCard key={v.datapoint} value={v} twin={twin} onLoad={load} />)}</ul>
      {decisive.length > 0 && rest.length > 0 && (
        <button type="button" className="cv-link-btn" aria-expanded={others} onClick={() => setOthers(!others)}>
          {others ? "Hide the other values" : `Show ${rest.length} other value${rest.length === 1 ? "" : "s"} read (not deciding)`}
        </button>
      )}
    </div>
  );
}

// ── the evaluation flow ────────────────────────────────────────────────────────────────────────────────────────────

/** The values a leaf compared, as the engine reported them ("16 m > 15 m"); a membership test shows its list. */
function leafValues(record: RumlRecord, w: WhyNode): string | null {
  if (!w.leaf) return null;
  const c = check(record, w);
  const membership = c.op === "in" || c.op === "not_in";
  let rightText = termText(c.right);
  if (membership && rightText === "unknown" && c.rightLabel) {
    try { if (Array.isArray(JSON.parse(c.rightLabel))) rightText = c.rightLabel; } catch { /* no explicit list: stays unknown */ }
  }
  return c.op && (c.left || c.right || (membership && rightText !== "unknown")) ? `${termText(c.left)} ${opText(c.op)} ${rightText}` : null;
}

function FlowNode({ record, w, kids, leaves, all, depth }: {
  record: RumlRecord; w: WhyNode; kids: Map<string, NodeTrace[]>; leaves: Map<string, WhyNode["leaf"]>; all: boolean; depth: number;
}) {
  const children: WhyNode[] = all ? (kids.get(w.node.path) ?? []).map((n) => ({ node: n, children: [], leaf: leaves.get(n.path) })) : w.children;
  const [open, setOpen] = useState(!all || depth < 2);
  const state = nodeState(record, w.node);
  const op = children.length ? operatorText(w.node) : null;
  const values = !children.length ? leafValues(record, w) : null;
  const deciding = w.node.path === record.decidingNodePath;
  const line: ReactNode = (
    <span className="cv-flow-line">
      <span className={`cv-flow-state cv-tone-${state.tone}`}><Mark tone={state.tone} /> {state.text}</span>
      <span className="cv-flow-role">{roleText(w.node.role)}{op && <small> ({op})</small>}</span>
      <span className="cv-flow-label">{w.node.label}</span>
      {values && <small className="ruml-why-values">{" · "}{values}</small>}
      {deciding && <span className="cv-ev-tag">decided the result</span>}
      <code className="cv-flow-path">{w.node.path}</code>
    </span>
  );
  if (!children.length) return <li className="cv-flow-node">{line}</li>;
  return (
    <li className="cv-flow-node">
      <button type="button" className="cv-flow-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className={open ? "cv-flow-caret open" : "cv-flow-caret"} aria-hidden="true">▸</span>{line}
      </button>
      {open && (
        <ul className="cv-flow">
          {children.map((c) => <FlowNode key={c.node.path} record={record} w={c} kids={kids} leaves={leaves} all={all} depth={depth + 1} />)}
        </ul>
      )}
    </li>
  );
}

/** The engine's nodes as a tree: by default only the conditions that justify each status (an unmet one of an "all of",
 *  the met one of an "any of"); on request every node, opened step by step. */
export function EvaluationFlow({ record }: { record: RumlRecord }) {
  const [all, setAll] = useState(false);
  const deciding = useMemo(() => whyTree(record, "1"), [record]);
  const kids = useMemo(() => childrenOf(record), [record]);
  const leaves = useMemo(() => new Map((record.leaves ?? []).map((l) => [l.path, l])), [record]);
  if (!deciding) return null;
  const root: WhyNode = all ? { node: deciding.node, children: [], leaf: leaves.get(deciding.node.path) } : deciding;
  return (
    <div className="cv-flow-wrap">
      <div className="cv-flow-bar">
        <div className="cv-seg-ctl" role="group" aria-label="Which nodes">
          <button type="button" aria-pressed={!all} className={!all ? "on" : undefined} onClick={() => setAll(false)}>Deciding conditions</button>
          <button type="button" aria-pressed={all} className={all ? "on" : undefined} onClick={() => setAll(true)}>All {record.nodes.length} nodes</button>
        </div>
        <small className="muted">{all ? "Every node of the engine’s trace; open a node to see its parts." : "Only the conditions that justify each status: the unmet one of an “all of”, the met one of an “any of”."}</small>
      </div>
      <ul className="cv-flow cv-flow-root" key={all ? "all" : "deciding"}>
        <FlowNode record={record} w={root} kids={kids} leaves={leaves} all={all} depth={0} />
      </ul>
    </div>
  );
}
