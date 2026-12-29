// The digital twin of a saved SHACL run: its objects with the rules that checked them and their properties.
import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import type { Citation } from "./citation";
import { StatusPill } from "./compliance/ResultDetail";
import { STATUS_META, fmt, plural, shortIri } from "./compliance/model";
import type { TwinExplorerEntity, TwinExplorerSnapshot } from "./live";
import "./twin-explorer.css";

type StatusFilter = "all" | TwinExplorerEntity["status"];
const UNCHECKED = "Not checked";

/** The last part of an IRI, also of a URN ("urn:odos:twin:Storey_og1"). */
const localName = (iri: string) => { const short = shortIri(iri); return short === iri && /^urn:/i.test(iri) ? iri.slice(iri.lastIndexOf(":") + 1) : short; };
/** An object without a label of its own is called by the last part of its IRI; the whole IRI stands in its details. */
const nameOf = (e: TwinExplorerEntity) => (e.label === e.iri || e.label === e.shortId ? localName(e.iri) : e.label);
const className = (label: string) => label.replace(/^[\w-]+:/, "");

/** The properties a rule check read, by the names in its result path and requirement. */
function readKeys(entity: TwinExplorerEntity | undefined): Set<string> {
  const keys = new Set<string>();
  for (const c of entity?.ruleChecks ?? []) {
    if (c.resultPath) keys.add(c.resultPath.toLowerCase());
    for (const word of c.expected?.toLowerCase().split(/[^a-z0-9_]+/) ?? []) if (word.length >= 4) keys.add(word);
  }
  return keys;
}

export function DigitalTwinExplorer({ snapshot, initialRuleId, placeOf, onBackToRules, onJumpToRule }: {
  snapshot: TwinExplorerSnapshot;
  initialRuleId?: string | null;
  /** how the open document cites a source element */
  placeOf?: (elementId: string) => Citation | null;
  onBackToRules: () => void;
  onJumpToRule?: (ruleId: string) => void;
}) {
  const [ruleFilter, setRuleFilter] = useState<string>(initialRuleId ?? "all");
  const [classFilter, setClassFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");
  const [selectedIri, setSelectedIri] = useState<string>("");

  /** the objects each rule checked: the snapshot's own fail count is one of findings, and an object can have several of one rule */
  const objectsOf = useMemo(() => {
    const by = new Map(snapshot.checkedRules.map((r) => [r.ruleId, { pass: new Set<string>(), fail: new Set<string>(), needs_data: new Set<string>(), not_applicable: new Set<string>() }]));
    for (const e of snapshot.entities) for (const c of e.ruleChecks) by.get(c.ruleId)?.[c.status].add(e.iri);
    return by;
  }, [snapshot]);
  const statusOf = (e: TwinExplorerEntity) => (ruleFilter === "all" ? e.status : e.ruleChecks.find((c) => c.ruleId === ruleFilter)?.status ?? "unchecked");
  const possibleOf = (e: TwinExplorerEntity) => statusOf(e) === "needs_data" && e.ruleChecks.some((c) => c.unverifiedViolation && (ruleFilter === "all" || c.ruleId === ruleFilter));
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return snapshot.entities.filter((e) => {
      if (classFilter !== "all" && e.classLabel !== classFilter) return false;
      if (ruleFilter !== "all" && !e.ruleChecks.some((c) => c.ruleId === ruleFilter)) return false;
      if (statusFilter !== "all" && statusOf(e) !== statusFilter) return false;
      return !q || [e.label, e.shortId, e.classLabel, ...e.properties.flatMap((p) => [p.key, p.value])].some((text) => text.toLowerCase().includes(q));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [snapshot.entities, classFilter, ruleFilter, statusFilter, search]);
  const selected = filtered.find((e) => e.iri === selectedIri) ?? filtered[0];
  const checkedBy = new Set(selected?.ruleChecks.map((c) => c.ruleId)).size;
  const read = useMemo(() => readKeys(selected), [selected]);
  const wasRead = (key: string) => {
    const local = key.toLowerCase().split(":").pop() ?? "";
    return [...read].some((k) => local.includes(k) || k.includes(local));
  };
  const filters = ruleFilter !== "all" || classFilter !== "all" || statusFilter !== "all" || search !== "";
  const clear = () => { setRuleFilter("all"); setClassFilter("all"); setStatusFilter("all"); setSearch(""); };

  return (
    <section className="tx" aria-label="Digital Twin Explorer">
      <div className="tx-head">
        <div>
          <h2>Digital Twin Explorer</h2>
          <p role="status">{fmt(filtered.length)} of {plural(snapshot.totalEntities, "listed object")} of {snapshot.twinName}</p>
        </div>
        <div className="tx-tools">
          <label className="om-search cv-search"><Icon name="search" size={16} /><span className="sr-only">Search the twin</span>
            <input type="search" placeholder="Search objects and properties…" value={search} onChange={(e) => setSearch(e.target.value)} /></label>
          <select aria-label="Filter by rule" value={ruleFilter} onChange={(e) => setRuleFilter(e.target.value)}>
            <option value="all">All {snapshot.checkedRules.length} rules with checks</option>
            {snapshot.checkedRules.map((r) => <option key={r.ruleId} value={r.ruleId}>{r.ruleId} (✓{objectsOf.get(r.ruleId)?.pass.size} / ×{objectsOf.get(r.ruleId)?.fail.size} / ?{objectsOf.get(r.ruleId)?.needs_data.size}{objectsOf.get(r.ruleId)?.not_applicable.size ? ` / –${objectsOf.get(r.ruleId)!.not_applicable.size}` : ""} objects)</option>)}
          </select>
          <select aria-label="Filter by class" value={classFilter} onChange={(e) => setClassFilter(e.target.value)}>
            <option value="all">All classes ({snapshot.classes.length})</option>
            {snapshot.classes.map((c) => <option key={c.classLabel} value={c.classLabel}>{className(c.classLabel)} ({c.count})</option>)}
          </select>
          <select aria-label="Filter by status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}>
            <option value="all">All statuses</option>
            <option value="fail">{STATUS_META.fail.label}</option>
            <option value="needs_data">{STATUS_META.needs_data.label}</option>
            <option value="pass">{STATUS_META.pass.label}</option>
            <option value="not_applicable">{STATUS_META.not_applicable.label}</option>
            <option value="unchecked">{UNCHECKED}</option>
          </select>
          {filters && <button type="button" className="btn small" onClick={clear}>Clear filters</button>}
          <button type="button" className="btn" onClick={onBackToRules}><Icon name="back" size={16} />Back to the results</button>
        </div>
      </div>

      <div className="tx-bench">
        <div className="tx-list" role="group" aria-label="Twin objects">
          {filtered.length === 0 && <p className="cv-list-empty">No object of the twin matches these filters.</p>}
          {filtered.map((e) => {
            const status = statusOf(e);
            return (
              <button key={e.iri} type="button" className={`tx-row${selected?.iri === e.iri ? " on" : ""}`} aria-pressed={selected?.iri === e.iri} title={e.iri} onClick={() => setSelectedIri(e.iri)}>
                <span><strong>{nameOf(e)}</strong><small>{className(e.classLabel)}</small></span>
                {status === "unchecked" ? <span className="tx-unchecked">{UNCHECKED}</span> : <StatusPill status={status} possible={possibleOf(e)} />}
              </button>
            );
          })}
        </div>

        {selected && (
          <article className="tx-detail" aria-label={nameOf(selected)}>
            <h3>{nameOf(selected)}</h3>
            <p className="cv-ref">{className(selected.classLabel)} · <code>{selected.iri}</code></p>

            <h4>Checked by {plural(checkedBy, "rule")}{selected.ruleChecks.length > checkedBy && <small> · {plural(selected.ruleChecks.length, "finding")}</small>}</h4>
            {selected.ruleChecks.length === 0 && <p className="muted">No SHACL shape of this run targeted this object.</p>}
            {selected.ruleChecks.map((c, i) => {
              const observed = c.observed !== selected.iri ? c.observed : null; // the object itself is no measured value
              return (
                <div key={`${c.ruleId}-${i}`} className={`tx-check cv-${c.status}`}>
                  <div className="tx-check-head">
                    <StatusPill status={c.status} possible={c.unverifiedViolation} />
                    <span className="tx-check-place">{(c.citation && placeOf?.(c.citation)?.label) || c.citation} <code>{c.ruleId}</code></span>
                    {onJumpToRule && <button type="button" className="btn small" onClick={() => onJumpToRule(c.ruleId)}>Show rule result<Icon name="chevron-right" size={14} /></button>}
                  </div>
                  <p>{c.title}</p>
                  {(c.expected || observed) && <dl>{c.expected && <div><dt>Expected</dt><dd>{c.expected}</dd></div>}{observed && <div><dt>Observed</dt><dd>{observed}</dd></div>}</dl>}
                  {c.explanation && <p className="muted">{c.explanation}</p>}
                </div>
              );
            })}

            <h4>{plural(selected.properties.length, "property", "properties")}</h4>
            <table className="cv-table">
              <thead><tr><th scope="col">Property</th><th scope="col">Value</th></tr></thead>
              <tbody>
                {selected.properties.map((p, i) => (
                  <tr key={`${p.key}-${i}`} className={wasRead(p.key) ? "tx-read" : undefined} title={wasRead(p.key) ? "Read by a rule check above" : undefined}>
                    <td><code>{p.key}</code></td><td>{p.value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </article>
        )}
      </div>
    </section>
  );
}
