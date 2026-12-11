// What the shared results page shows beside a RUML finding: the engine's evaluation evidence (RUML status, deciding node,
// node trace, the inputs read from the twin and where, input issues), the rule's source references and the provenance of
// rule, mapping, RUML document and engine build. And, above the findings, the run: what was evaluated and what was not.
import type { ValidationFinding } from "../RuleValidationResults";
import { MappingSummaryView, RuleSetLabel } from "./RumlValidationPanel";
import { recordOf, type EngineProvenance, type GapCategory, type GapItem, type GapReport, type RumlRunResult } from "./rumlApi";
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
      {item.examples.length > 0 && <div className="gap-examples muted">e.g. {item.examples.map((e) => <code key={e}>{e}</code>)}</div>}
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
  return (
    <details className="vr-code ruml-gaps" open={open} aria-label="Data Gap Report">
      <summary>Data Gap Report: why rules could not be evaluated ({shown.filter((c) => c.id !== "readable").length} kinds of gap)</summary>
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

export function RumlFindingDetails({ result, finding }: { result: RumlRunResult; finding: ValidationFinding }) {
  const record = recordOf(result, finding);
  if (!record) return null;
  const withheld = record.inputIssues.filter((i) => i.code === "unconfirmed_mapping");
  const rule = result.rules.find((r) => r.ruleId === record.ruleId);
  const unapproved = rule && rule.reviewStatus !== "approved";
  return (
    <div className="ruml-details" aria-label="RUML evaluation evidence">
      <dl className="ruml-facts">
        <dt>RUML status</dt><dd><code>{record.status}</code>{record.decidingNodePath && <> · decided by node <code>{record.decidingNodePath}</code></>}</dd>
        <dt>Twin object</dt><dd><code>{record.objectId}</code>{record.twinType && <> ({record.twinType}{record.entity ? ` as ${record.entity}` : ""})</>}</dd>
        <dt>Source</dt><dd>{record.src.length ? record.src.map((s) => <code key={s}>{s}</code>) : "—"}</dd>
        {rule && <><dt>Rule review</dt><dd className={unapproved ? "ruml-draft-tag" : undefined}>{rule.reviewDecision
          ? { accepted: "accepted in Rule Review (this run read the draft, not the approved export)",
              rejected: "REJECTED in Rule Review: this finding comes from a rule a reviewer rejected",
              pending: "not yet decided in Rule Review (draft)" }[rule.reviewDecision]
          : rule.reviewStatus === "approved" ? "approved"
          : rule.reviewStatus ? `${rule.reviewStatus} (not approved)` : "no review state recorded (not approved)"}</dd></>}
        <dt>Engine</dt><dd>{record.engineResponseSha256 ? <EngineBuild engine={record.engine} /> : "not evaluated by the engine"}</dd>
      </dl>
      {rule?.notes?.length ? <ul className="ruml-issues">{rule.notes.map((n, i) => <li key={i} className="ruml-issue-warning">{n}</li>)}</ul> : null}
      {withheld.length > 0 && (
        <p className="ruml-unconfirmed" role="note"><strong>Unconfirmed mapping:</strong> {withheld.map((i) => i.message).join("; ")}</p>
      )}
      {record.inputIssues.length > withheld.length && (
        <ul className="ruml-issues">{record.inputIssues.filter((i) => i.code !== "unconfirmed_mapping").map((i, n) =>
          <li key={n} className="ruml-issue-warning"><code>{i.code ?? i.source}</code> {i.message}</li>)}</ul>
      )}
      {record.unsupported.length > 0 && (
        <ul className="ruml-issues">{record.unsupported.map((u, n) =>
          <li key={n} className="ruml-issue-warning">Not supported: <code>{u.construct}</code> at <code>{u.pointer}</code>: {u.reason}</li>)}</ul>
      )}
      {record.nodes.length > 0 && (
        <details className="vr-code">
          <summary>Node trace ({record.nodes.length} nodes)</summary>
          <table className="ruml-nodes">
            <thead><tr><th>Node</th><th>Role</th><th>Status</th><th>Label</th></tr></thead>
            <tbody>{record.nodes.map((n) => (
              <tr key={n.path} className={n.path === record.decidingNodePath ? "ruml-deciding" : undefined}>
                <td><code>{n.path}</code></td><td>{n.role}</td><td><code>{n.status}</code></td><td>{n.label}</td>
              </tr>))}
            </tbody>
          </table>
        </details>
      )}
      {Object.keys(record.inputs).length > 0 && (
        <details className="vr-code"><summary>Inputs read from the twin</summary><pre>{json(record.inputs)}</pre>
          <small>Where each value was read (twin objects and properties):</small><pre>{json(record.inputEvidence)}</pre></details>
      )}
      <details className="vr-code">
        <summary>Provenance</summary>
        <dl className="ruml-facts">
          <dt>Rule</dt><dd><code title={record.ruleSha256}>{short(record.ruleSha256)}</code></dd>
          <dt>RUML document</dt><dd>{record.rumlDocumentId ?? "—"} <code title={record.rumlDocumentSha256 ?? ""}>{short(record.rumlDocumentSha256)}</code></dd>
          <dt>Converter</dt><dd>{record.converterVersion}</dd>
          <dt>Mapping</dt><dd>{record.mappingId ?? "—"} <code title={record.mappingSha256 ?? ""}>{short(record.mappingSha256)}</code></dd>
          <dt>Evaluation</dt><dd><code title={record.evaluationId ?? ""}>{short(record.evaluationId)}</code> · response <code title={record.engineResponseSha256 ?? ""}>{short(record.engineResponseSha256)}</code></dd>
        </dl>
      </details>
    </div>
  );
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
      {inconclusive && (
        <div className="alert error ruml-inconclusive" role="alert">
          <strong>Inconclusive: no rule was evaluated.</strong>{" "}
          {run.conclusionReason ?? "No rule was evaluated by the engine. This is not a compliance result."}{" "}
          The absence of violations says nothing here: the findings below, if any, only state why a rule could not be checked.
        </div>
      )}
      {run.inputs.ruleSource.ruleSet === "draft" && (
        <p className="alert warn" role="note"><strong>Draft rules.</strong> This run validated unreviewed draft rules (experimental), not approved rules.</p>
      )}
      <p className="ruml-run-head">
        <strong>RUML engine (experimental)</strong> · results of the real engine for these files; not a legal compliance assessment.
      </p>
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
    </section>
  );
}
