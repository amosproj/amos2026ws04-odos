// What the shared results page shows beside a RUML finding: the engine's evaluation evidence (RUML status, deciding node,
// node trace, the inputs read from the twin and where, input issues), the rule's source references and the provenance of
// rule, mapping, RUML document and engine build. And, above the findings, the run: what was evaluated and what was not.
import type { FindingInfo, ValidationFinding } from "../RuleValidationResults";
import { MappingSummaryView, RuleSetLabel } from "./RumlValidationPanel";
import { SavedResultNote } from "./SavedValidation";
import { recordOf, type EngineProvenance, type GapCategory, type GapItem, type GapReport, type RumlRunResult } from "./rumlApi";
import { legalPlace, summarize, type Aggregate, type Row } from "./explanation";
import { allowedSide, explainWhy, negatedAt, presentRow, twinValues, type ShownRow } from "./evidence";
import { CopyButton, EvaluationFlow, TwinEvidence, WhyThisResult } from "./ResultEvidence";
import type { TwinLoad } from "./twinSource";
import type { ReactNode } from "react";
import type { Comparison } from "../compliance/model";
import "./ruml.css";

// The Data Gap Report (below): why rules could or could not be evaluated, grouped by what is actually recorded as the cause.
// It sits inside the run summary of the Validation results (no page of its own) and only shows what the run reported:
// an unresolved mapping is never presented as missing twin data, and nothing here is a compliance result.
const MAX_RULES = 6;
const rulesText = (rules: string[]) => rules.slice(0, MAX_RULES).join(", ") + (rules.length > MAX_RULES ? ` +${rules.length - MAX_RULES} more` : "");
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function Item({ item }: { item: GapItem }) {
  return (
    <li>
      <code>{item.key}</code>{" "}
      <span className="muted">
        {item.kind === "rule" ? "" : `${item.kind} · `}
        {item.rules.length > 0 && `rule${item.rules.length === 1 ? "" : "s"} ${rulesText(item.rules)}`}
        {item.objects > 0 && ` · ${plural(item.objects, "twin object")}`}
      </span>
      {item.status && <> <strong>{item.status}</strong></>}
      {item.reason && <div className="gap-reason">{item.reason}</div>}
      {item.examples.length > 0 && <div className="gap-examples muted">e.g. {[...new Set(item.examples)].map((e) => <code key={e}>{e}</code>)}</div>}
    </li>
  );
}

function Category({ category }: { category: GapCategory }) {
  const hidden = category.count - category.items.length;
  const empty = category.count === 0;
  return (
    <details className="gap-category" data-category={category.id} data-empty={empty}>
      <summary>
        <strong>{category.title}</strong> · {empty ? "none" : `${plural(category.count, "item")} · ${plural(category.rules, "rule")}${category.objects ? ` · ${plural(category.objects, "twin object")}` : ""}`}
      </summary>
      <p className="muted gap-description">{category.description}</p>
      {!empty && <ul className="ruml-issues">{category.items.map((i) => <Item key={`${i.kind}:${i.key}`} item={i} />)}</ul>}
      {hidden > 0 && <p className="muted">{hidden} more not listed.</p>}
    </details>
  );
}

export function DataGapReport({ gaps, open = false }: { gaps: GapReport; open?: boolean }) {
  const shown = gaps.categories.filter((c) => c.count > 0);
  const kinds = shown.filter((c) => c.id !== "readable").length;
  return (
    <details className="vr-code ruml-gaps" open={open} aria-label="Data Gap Report">
      <summary>Data Gap Report: why rules could not be evaluated ({kinds} {kinds === 1 ? "kind" : "kinds"} of gap)</summary>
      <p className="muted">{gaps.note}</p>
      {gaps.categories.map((c) => <Category key={c.id} category={c} />)}
    </details>
  );
}

const short = (sha?: string | null) => (sha ? `${sha.slice(0, 12)}…` : "—");
const json = (value: unknown) => JSON.stringify(value, null, 2);

function EngineBuild({ engine }: { engine: EngineProvenance | null }) {
  if (!engine) return <span>no engine build recorded</span>;
  return (
    <span>
      {engine.status === "verified" ? "verified build" : `unverified build${engine.reason ? ` (${engine.reason})` : ""}`}
      {engine.engineCrate && <> · {engine.engineCrate} {engine.engineVersion}</>}
      {engine.cliVersion && <> · ruml-cli {engine.cliVersion}</>}
      {engine.target && <> · {engine.target}</>}
      {" · binary "}<code title={engine.binarySha256}>{short(engine.binarySha256)}</code>
    </span>
  );
}

const KIND_TAG: Partial<Record<Row["kind"], string>> = { applicability: "applies if", case: "case", exception: "exception", review: "person decides" };

/** Contributing objects of an aggregate, collapsed. */
function Contributors({ a }: { a: Aggregate }) {
  return (
    <details className="ruml-contrib">
      <summary>{a.items.length} object{a.items.length === 1 ? "" : "s"}{a.sources.length === 1 ? ` of ${a.sources[0]}` : ""}</summary>
      <ul>{a.items.slice(0, 12).map((it, i) => (
        <li key={`${it.ref ?? "item"}:${i}`}><code>{it.ref ?? `item ${i + 1}`}</code>{it.values && Object.keys(it.values).length > 0 &&
          <span> {Object.entries(it.values).map(([k, v]) => `${k} ${String(v)}`).join(", ")}</span>}</li>))}
        {a.items.length > 12 && <li>+{a.items.length - 12} more</li>}
      </ul>
    </details>
  );
}

const Chip = ({ row }: { row: Row }) => row.result
  ? <span className={`ruml-chip ruml-tone-${row.tone}`}><span aria-hidden="true">{row.tone === "ok" ? "✓" : row.tone === "bad" ? "×" : row.tone === "unknown" ? "?" : "–"}</span> {row.result}</span> : null;

/** The conditions as a table: what the rule asks, what the twin has, and how it came out. */
function RowsTable({ rows }: { rows: ShownRow[] }) {
  const vias = new Set(rows.map((r) => r.via));
  const caption = rows.length < 2 ? null : vias.size === 1 && vias.has("OR") ? "Alternatives: any one of these is enough"
    : vias.size === 1 && vias.has("AND") ? "All of these must hold" : null;
  return (
    <table className="ruml-table">
      {caption && <caption>{caption}</caption>}
      <thead><tr><th>Condition</th><th>Required</th><th>Actual</th><th>Result</th></tr></thead>
      <tbody>{rows.map((r, i) => (
        <tr key={`${r.path}:${i}`} className={`ruml-row-${r.tone}`}>
          <td>{r.label}{(r.forbidden || r.part) ? <small className="ruml-kind">{r.part ? "part of a forbidden condition" : "forbidden condition"}</small>
            : KIND_TAG[r.kind] && <small className="ruml-kind">{KIND_TAG[r.kind]}</small>}</td>
          <td>{r.forbidden ? <>{r.required}<small>allowed; forbidden: {r.forbidden}</small></> : r.part ? <>{r.required}<small>as part of the forbidden condition</small></> : r.required}
            {r.calc && <small className="ruml-formula">{r.calc.symbolic}</small>}</td>
          <td>{r.actual}{r.aggregates.map((a) => <Contributors key={a.term.id} a={a} />)}</td>
          <td><Chip row={r} />{r.shortfall && <small className={r.shortfall.fails ? "ruml-gap-bad" : "ruml-gap"}>{r.shortfall.text}</small>}</td>
        </tr>))}
      </tbody>
    </table>
  );
}

const Fold = ({ title, children, open = false, className }: { title: ReactNode; children: ReactNode; open?: boolean; className?: string }) =>
  <details className={`ruml-fold${className ? ` ${className}` : ""}`} open={open}><summary>{title}</summary><div className="ruml-fold-body">{children}</div></details>;

const MAX_ISSUES = 4;

/** A hash or identifier in full, with a copy button (Advanced details: for audits and debugging). */
const Id = ({ value, label }: { value: string | null | undefined; label: string }) => value
  ? <span className="cv-id"><code>{value}</code><CopyButton text={value} label={label} /></span> : <span>—</span>;

export function RumlFindingDetails({ result, finding, loadTwin }: { result: RumlRunResult; finding: ValidationFinding; loadTwin?: (() => Promise<TwinLoad>) | null }) {
  const record = recordOf(result, finding);
  if (!record) return null;
  const sum = summarize(record);
  const values = twinValues(record);
  const steps = explainWhy(record, sum, values);
  const shownRows = sum.rows.map((r) => presentRow(record, r));
  const contextRows = sum.context.map((r) => presentRow(record, r));
  const withheld = record.inputIssues.filter((i) => i.code === "unconfirmed_mapping");
  const otherIssues = record.inputIssues.filter((i) => i.code !== "unconfirmed_mapping");
  const rule = result.rules.find((r) => r.ruleId === record.ruleId);
  const unapproved = rule && rule.reviewStatus !== "approved";
  const sources = [...new Set(record.src)];
  const hasTrace = record.nodes.length > 0;
  const calcSteps = sum.rows.find((r) => r.steps.length > 0)?.steps ?? [];
  const calc = sum.single?.calc;
  const table = shownRows.length > 0 && !(sum.single && !sum.single.aggregates.length);
  const ruleNote = rule && (unapproved || rule.reviewDecision === "rejected");
  const engine = record.engine;
  return (
    <div className="ruml-details" aria-label="RUML evaluation evidence">
      <WhyThisResult steps={steps} />
      {calc && (
        <div className="ruml-calc-line" aria-label="Calculation">
          <small className="cv-calc-kicker">Calculated by the engine</small>
          <code>{calc.symbolic}</code> = <code>{calc.numeric}</code> = <strong>{calc.value}</strong>
          {calcSteps.length > 1 && <details className="ruml-steps"><summary>steps</summary>
            <ol className="ruml-calc">{calcSteps.map((t, i) => <li key={i}><span>{t.label}</span> = <strong>{t.value}</strong></li>)}</ol></details>}
        </div>
      )}
      {sum.blocking.length > 0 && (
        <div className="ruml-missing ruml-blocking" role="note" aria-label="Missing data">
          <strong>Missing data prevents a decision:</strong>
          <ul>{sum.blocking.slice(0, MAX_ISSUES).map((m) => <li key={m}>{m}</li>)}</ul>
          {sum.blocking.length > MAX_ISSUES && <details><summary>+{sum.blocking.length - MAX_ISSUES} more</summary>
            <ul>{sum.blocking.slice(MAX_ISSUES).map((m) => <li key={m}>{m}</li>)}</ul></details>}
        </div>
      )}
      {withheld.length > 0 && (
        <p className="ruml-unconfirmed" role="note"><strong>Unconfirmed mapping:</strong> {withheld.map((i) => i.message).join("; ")}</p>
      )}
      {record.unsupported.length > 0 && (
        <div className="ruml-missing ruml-blocking" role="note" aria-label="Not supported">
          <strong>Not evaluated, not supported by the converter:</strong>
          <ul>{record.unsupported.map((u, n) => <li key={`${u.pointer}:${n}`}>{u.reason} <code>{u.construct}</code></li>)}</ul>
        </div>
      )}
      {table && <RowsTable rows={shownRows} />}
      {ruleNote && <p className="ruml-draft-tag ruml-rule-note">{rule.reviewDecision === "rejected"
        ? "This finding comes from a rule a reviewer rejected in Rule Review."
        : `Rule review: ${rule.reviewDecision === "pending" ? "not yet decided (draft)" : rule.reviewDecision === "accepted" ? "accepted (this run read the draft, not the approved export)" : `${rule.reviewStatus ?? "no review state"} (not approved)`}`}</p>}
      {record.explainNote && <p className="muted">{record.explainNote}</p>}
      {!record.terms && <p className="muted">This result was produced before values were recorded; run the validation again to see them.</p>}
      <div className="ruml-folds">
        {values.length > 0 && (
          <Fold className="cv-fold-evidence" title={<>Digital twin evidence <small>{values.filter((v) => v.decisive).length || values.length} of {values.length} value{values.length === 1 ? "" : "s"}{values.some((v) => v.decisive) ? " decided the result" : ""}</small></>}>
            <TwinEvidence values={values} loadTwin={loadTwin} />
          </Fold>
        )}
        {contextRows.length > 0 && (
          <Fold title={`Applicability, case selection and exceptions (${contextRows.length})`}>
            <RowsTable rows={contextRows} />
          </Fold>
        )}
        {hasTrace && (
          <Fold title="Evaluation flow">
            <EvaluationFlow record={record} />
          </Fold>
        )}
        {sum.nonDecisive.length > 0 && (
          <Fold title={`Other data the twin does not provide (${sum.nonDecisive.length}), not needed for this result`}>
            <ul className="ruml-issues">{sum.nonDecisive.map((m) => <li key={m}>{m}</li>)}</ul>
          </Fold>
        )}
        <Fold className="cv-fold-advanced" title={<>Advanced details <small>engine status, node trace, inputs, provenance, hashes</small></>}>
          <dl className="ruml-facts">
            <dt>RUML status</dt><dd><code>{record.status}</code>{record.decidingNodePath && <> · decided by node <code>{record.decidingNodePath}</code></>}</dd>
            <dt>Twin object</dt><dd><Id value={record.objectId} label="the twin object id" />{record.twinType && <> ({record.twinType}{record.entity ? ` as ${record.entity}` : ""})</>}</dd>
            <dt>Rule</dt><dd><Id value={record.ruleId} label="the rule id" /></dd>
            <dt>Source</dt><dd>{sources.length ? sources.map((s) => <code key={s}>{s}</code>) : "—"}</dd>
            <dt>Engine</dt><dd>{record.engineResponseSha256 ? <EngineBuild engine={engine} /> : "not evaluated by the engine"}</dd>
            {rule && <><dt>Rule review</dt><dd>{rule.reviewDecision
              ? { accepted: "accepted in Rule Review", rejected: "rejected in Rule Review", pending: "not yet decided in Rule Review" }[rule.reviewDecision]
              : rule.reviewStatus === "approved" ? "approved" : rule.reviewStatus ? `${rule.reviewStatus} (not approved)` : "no review state recorded"}</dd></>}
          </dl>
          {otherIssues.length > 0 && (
            <ul className="ruml-issues">{otherIssues.map((i, n) =>
              <li key={`${i.code}:${i.datapoint}:${n}`} className="ruml-issue-warning"><code>{i.code ?? i.source}</code> {i.message}</li>)}</ul>
          )}
          {record.unsupported.length > 0 && (
            <ul className="ruml-issues">{record.unsupported.map((u, n) =>
              <li key={`${u.pointer}:${n}`} className="ruml-issue-warning">Not supported: <code>{u.construct}</code> at <code>{u.pointer}</code>: {u.reason}</li>)}</ul>
          )}
          {rule?.notes?.length ? <><small>Extraction diagnostics of the rule:</small><ul className="ruml-issues">{rule.notes.map((n, i) => <li key={i} className="ruml-issue-warning">{n}</li>)}</ul></> : null}
          {hasTrace && (
            <details className="ruml-fold ruml-fold-inner">
              <summary>Node trace ({record.nodes.length} nodes, complete)</summary>
              <table className="ruml-nodes">
                <thead><tr><th>Node</th><th>Role</th><th>Status</th><th>Label</th><th>Engine reason</th></tr></thead>
                <tbody>{record.nodes.map((n) => (
                  <tr key={n.path} className={n.path === record.decidingNodePath ? "ruml-deciding" : undefined}>
                    <td><code>{n.path}</code></td><td>{n.role}{n.operator && <small> {n.operator}</small>}</td><td><code>{n.status}</code></td><td>{n.label}</td>
                    <td>{n.reason && <small>{n.reason}</small>}</td>
                  </tr>))}
                </tbody>
              </table>
            </details>
          )}
          {Object.keys(record.inputs).length > 0 && (
            <details className="ruml-fold ruml-fold-inner"><summary>Engine inputs (raw, in resolution steps)</summary>
              <div className="cv-copy-row"><CopyButton text={json(record.inputs)} label="the engine inputs" /></div><pre>{json(record.inputs)}</pre>
              <small>Where each value was read (twin objects and properties):</small>
              <div className="cv-copy-row"><CopyButton text={json(record.inputEvidence)} label="the input evidence" /></div><pre>{json(record.inputEvidence)}</pre></details>
          )}
          <details className="ruml-fold ruml-fold-inner">
            <summary>Provenance and hashes</summary>
            <dl className="ruml-facts">
              <dt>Rule</dt><dd><Id value={record.ruleSha256} label="the rule SHA-256" /></dd>
              <dt>RUML document</dt><dd>{record.rumlDocumentId ?? "—"} <Id value={record.rumlDocumentSha256} label="the RUML document SHA-256" /></dd>
              <dt>Converter</dt><dd>{record.converterVersion}</dd>
              <dt>Mapping</dt><dd>{record.mappingId ?? "—"} <Id value={record.mappingSha256} label="the mapping SHA-256" /></dd>
              <dt>Evaluation</dt><dd><Id value={record.evaluationId} label="the evaluation id" /></dd>
              <dt>Engine response</dt><dd><Id value={record.engineResponseSha256} label="the engine response SHA-256" /></dd>
              <dt>Values</dt><dd>{record.explainResponseSha256
                ? <>explain request (same engine and inputs, not used for the status) · <Id value={record.explainResponseSha256} label="the explain response SHA-256" /></>
                : "no explain request"}</dd>
              {engine && <>
                <dt>Engine build</dt><dd>{engine.status}{engine.reason ? ` (${engine.reason})` : ""}{engine.engineCrate && ` · ${engine.engineCrate} ${engine.engineVersion ?? ""}`}{engine.cliVersion && ` · ruml-cli ${engine.cliVersion}`}{engine.rustc && ` · ${engine.rustc}`}{engine.target && ` · ${engine.target}`}</dd>
                <dt>Engine binary</dt><dd><Id value={engine.binarySha256} label="the engine binary SHA-256" /></dd>
                {engine.engineChecksum && <><dt>Engine crate</dt><dd><Id value={engine.engineChecksum} label="the engine crate checksum" /></dd></>}
                {engine.cliSourceSha256 && <><dt>CLI source</dt><dd><Id value={engine.cliSourceSha256} label="the CLI source SHA-256" /></dd></>}
                {engine.cargoLockSha256 && <><dt>Cargo.lock</dt><dd><Id value={engine.cargoLockSha256} label="the Cargo.lock SHA-256" /></dd></>}
                {engine.toolchainImageDigest && <><dt>Toolchain image</dt><dd>{engine.toolchainImage} <Id value={engine.toolchainImageDigest} label="the toolchain image digest" /></dd></>}
              </>}
            </dl>
          </details>
        </Fold>
      </div>
    </div>
  );
}

const comparers = new WeakMap<RumlRunResult, (finding: ValidationFinding) => Comparison | null>();

/** The one comparison a RUML finding rests on, as the explanation reads it from the engine's values (null when it rests on
 *  several conditions: the conditions table shows them). A comparison inside a forbidden state is shown from its allowed side,
 *  with the forbidden condition named, so that "holds" never reads as "met". One stable function per run. */
export function rumlComparison(result: RumlRunResult): (finding: ValidationFinding) => Comparison | null {
  let fn = comparers.get(result);
  if (!fn) {
    fn = (finding) => {
      const record = recordOf(result, finding);
      const row = record ? summarize(record).single : null;
      if (!record || !row) return null;
      const base: Comparison = { kind: row.kind === "requirement" ? "requirement" : "applicability", label: row.label, required: row.required, actual: row.actual,
        tone: row.tone, shortfall: row.shortfall };
      if (row.kind !== "requirement" || !negatedAt(record, row.path)) return base;
      const holds = row.status === "true", unknown = row.status !== "true" && row.status !== "false";
      const allowed = allowedSide(row.required, row.actual, holds);
      return { ...base, forbidden: row.required, required: allowed?.required ?? `not ${row.required}`,
        tone: unknown ? "unknown" : holds ? "bad" : "ok", shortfall: allowed?.shortfall };
    };
    comparers.set(result, fn);
  }
  return fn;
}

export function RumlRunSummary({ result }: { result: RumlRunResult }) {
  const { run, rules, records } = result;
  const by = (o: string) => rules.filter((r) => r.outcome === o);
  const advisory = records.filter((r) => r.validationStatus === null);
  const counts = run.rules;
  const undecided = rules.filter((r) => r.outcome !== "evaluated");
  const inconclusive = run.conclusion === "inconclusive" || (run.conclusion == null && by("evaluated").length === 0);
  return (
    <section className="ruml-run" aria-label="RUML run">
      <SavedResultNote result={result} />
      {inconclusive && (
        <div className="alert error ruml-inconclusive" role="alert">
          <strong>Inconclusive: no rule was evaluated.</strong>{" "}
          {run.conclusionReason ?? "No rule was evaluated by the engine. This is not a compliance result."}{" "}
          The absence of violations says nothing here: the findings below, if any, only state why a rule could not be checked.
        </div>
      )}
      {run.coverageNote && <p className="alert warn" role="note"><strong>Partial rule set.</strong> {run.coverageNote}</p>}
      {run.inputs.ruleSource.ruleSet === "draft" && (
        <p className="alert warn" role="note"><strong>Draft rules.</strong> This run validated unreviewed draft rules (experimental), not approved rules.</p>
      )}
      <details className="vr-code ruml-dark ruml-run-details" open={inconclusive}>
      <summary>
        <strong>RUML engine (experimental)</strong> · {counts?.evaluated ?? by("evaluated").length} of {counts?.total ?? rules.length} rules evaluated
        · run details, mapping and data gaps
      </summary>
      <p className="ruml-run-head">Results of the real engine for these files; not a legal compliance assessment.</p>
      <dl className="ruml-facts">
        <dt>Engine</dt><dd><EngineBuild engine={run.engine} /></dd>
        <dt>Reference time</dt><dd>{run.clock ?? "—"} · converter {run.converterVersion}</dd>
        <dt>Rule set</dt><dd><RuleSetLabel source={run.inputs.ruleSource} /></dd>
        <dt>Rules</dt><dd>{counts?.evaluated ?? by("evaluated").length} evaluated · {counts?.notEvaluated ?? by("not_evaluated").length} not evaluated (unsupported) · {counts?.unmappedSubject ?? by("unmapped_subject").length} subject not covered by the mapping · {counts?.unconfirmedMapping ?? by("unconfirmed_mapping").length} subject mapping unconfirmed · {counts?.noTwinObjects ?? by("no_twin_objects").length} no twin object of the subject · {counts?.error ?? by("error").length} errors</dd>
        <dt>Results</dt><dd>{Object.entries(run.counts ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}</dd>
        <dt>Per rule</dt><dd>worst status of each rule's findings: {result.report.summary.fail ?? 0} non-compliant · {result.report.summary.needs_data ?? 0} need review · {result.report.summary.pass ?? 0} compliant · {result.report.summary.not_applicable ?? 0} not applicable ({result.report.summary.totalRules ?? 0} rules with findings)</dd>
      </dl>
      <MappingSummaryView inputs={run.inputs} />
      {result.gaps && <DataGapReport gaps={result.gaps} open={inconclusive} />}
      {undecided.length > 0 && (
        <details className="vr-code" open={inconclusive}>
          <summary>Rules without a decided result ({undecided.length})</summary>
          <ul className="ruml-issues">
            {undecided.map((r) => (
              <li key={r.ruleId} className={r.outcome === "error" ? "ruml-issue-error" : "ruml-issue-warning"}>
                <code>{r.ruleId}</code>{" "}
                {r.outcome === "not_evaluated" ? `not evaluated, the converter does not support: ${r.unsupported.map((u) => `${u.construct} at ${u.pointer}`).join("; ")}`
                  : r.outcome === "error" ? `execution error (${r.error?.code}): ${r.error?.message}`
                    : r.outcome === "unmapped_subject" ? "not evaluated: the mapping does not cover the subject of this rule"
                      : r.outcome === "unconfirmed_mapping" ? "not evaluated: the mapping of its subject is unconfirmed or too coarse (needs data)"
                        : "not evaluated: the twin has no object of its subject"}
              </li>))}
          </ul>
        </details>
      )}
      {advisory.length > 0 && (
        <details className="vr-code">
          <summary>{advisory.length} recommendation and permission results (not part of the compliance counts)</summary>
          <ul className="ruml-issues">{advisory.map((r) => <li key={`${r.ruleId}:${r.objectId}`}><code>{r.ruleId}</code> · <code>{r.objectId}</code>: {r.status}. {r.explanation}</li>)}</ul>
        </details>
      )}
      </details>
    </section>
  );
}

const describers = new WeakMap<RumlRunResult, (finding: ValidationFinding) => FindingInfo>();
/** The name and legal place of a run's findings for the results page (one stable function per run). */
export function rumlDescribe(result: RumlRunResult): (finding: ValidationFinding) => FindingInfo {
  let fn = describers.get(result);
  if (!fn) {
    const byId = new Map(result.records.map((r) => [`ruml:${r.ruleId}:${r.objectId}`, r]));
    fn = (finding) => {
      const r = byId.get(finding.id);
      return { objectName: r?.objectName ?? null, objectType: r?.twinType ?? r?.entity ?? null, explanation: finding.explanation.split(" Input issues:")[0], place: legalPlace(finding.provenance?.elementIds?.[0] ?? r?.src[0] ?? finding.citation) };
    };
    describers.set(result, fn);
  }
  return fn;
}
