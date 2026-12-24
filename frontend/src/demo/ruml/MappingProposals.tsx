// Automatic mapping proposals for users without an ontology (experimental): generate, inspect the evidence, confirm,
// reject or correct each proposal, see which data is missing, export the mapping, and use it for a RUML run. Every
// generated entry starts as `proposed`; only what the user confirms here is ever read by a validation.
import { useEffect, useMemo, useRef, useState } from "react";
import { writeDraft } from "../drafts";
import { useReviewerName } from "../useRuleReviews";
import type { RumlInputs, SavedProposal, SavedState } from "./rumlApi";
import { SavedBadge, changesText, when } from "./SavedValidation";
import {
  applyReview, generateProposals, getSavedProposal, jsonFile, problemOf, schemaClasses, twinMappingStatus,
  type AssistantChoice, type AssistantReport, type Candidate, type Decision, type EntityAnchor, type EntityProposal, type FactProposal, type FactStatus,
  type Generated, type Problem, type Reviewed, type TwinMappingStatus,
} from "./twinMappingApi";

const STATUS_TEXT: Record<FactStatus, string> = {
  proposed: "Suggested", ambiguous: "Several fit", unresolved: "No clear match", unsupported: "Needs a calculation",
  not_in_twin: "Missing data", not_recorded: "Not recorded", entity_unresolved: "Object type open",
};
// what needs the reviewer first is open; the rest is one click away (progressive disclosure)
const GROUPS: { title: string; statuses: FactStatus[]; hint: string; open: boolean }[] = [
  { title: "Suggested readings", statuses: ["proposed"], open: true, hint: "One candidate clearly leads. Check it, then confirm it or choose another." },
  { title: "Several possible readings", statuses: ["ambiguous"], open: true, hint: "Several candidates fit about equally well: choose the right one." },
  { title: "No clear reading", statuses: ["unresolved", "entity_unresolved"], open: true, hint: "Not enough evidence to suggest anything. Choose a candidate, or mark the data as missing." },
  { title: "Needs a calculation", statuses: ["unsupported"], open: false, hint: "The twin seems to hold the data, but the value would need a computation the mapping does not offer (for example a product). Rules that need these facts stay unknown." },
  { title: "Missing data", statuses: ["not_in_twin", "not_recorded"], open: false, hint: "The twin does not record this (decided from types, units and paths, never from a score). Rules that need these facts stay unknown." },
];
const MISSING: FactStatus[] = ["not_in_twin", "not_recorded"];
const LISTED = 12; // search results listed at once

// `^x` (an object whose x refers to this one) and `x[]` (every item of the list x) shown in words
const step = (s: string) => (s.startsWith("^") ? `← ${s.slice(1)}` : s.endsWith("[]") ? `${s.slice(0, -2)} (each)` : s);
const DERIVE_TEXT: Record<string, string> = {
  count: "number of", sum: "total", max: "largest", min: "smallest", any: "some item", every: "every item",
  nonEmpty: "at least one", exists: "is recorded", positive: "more than zero", referencedBy: "is referred to",
};
const pathText = (c: Candidate) => {
  const v = c.value;
  const p = (v.path ?? []).map(step).join(" → ") || v.derive || "?";
  const unit = v.unit ? ` [${v.unit}]` : "";
  const where = v.where?.length ? ` where ${v.where.map((w) => `${w.path.join(".")} = ${JSON.stringify(w.equals)}`).join(" and ")}` : "";
  if (v.item && !Array.isArray(v.item)) {
    // a value computed per item first (the total of each route's segments), then the smallest / largest of these:
    // told apart in words from the total over all lists, which is another number
    const inner = v.item;
    const each = `${DERIVE_TEXT[inner.derive] ?? inner.derive}${inner.item?.length ? ` ${inner.item.join(".")}` : ""} of its ${inner.path.join(" → ")}`;
    return `${p}${unit} (${DERIVE_TEXT[v.derive ?? ""] ?? v.derive} per-item value${where}; per item: ${each})`;
  }
  const item = v.item?.length ? ` ${v.item.join(".")}` : "";
  const across = v.derive && ["sum", "min", "max"].includes(v.derive) && (v.path ?? []).some((s) => s.endsWith("[]"))
    ? (v.derive === "sum" ? ", all lists added together" : ", one single item of all lists") : "";
  const derive = v.derive ? ` (${DERIVE_TEXT[v.derive] ?? v.derive}${item}${where}${across})` : "";
  const truths = v.values && Object.values(v.values).every((x) => typeof x === "boolean") ? Object.entries(v.values).filter(([, x]) => x === true).map(([k]) => k) : null;
  // a negated fact ("without windows") read from a property that is not: the opposite of the reading before it
  const opposite = v.values && Object.keys(v.values).length === 2 && v.values["true"] === false && v.values["false"] === true;
  const table = !v.values ? "" : opposite ? " (the opposite: true when this is not so)"
    : truths && truths.length ? ` (true when ${truths.join(" or ")})` : " (value table)";
  return `${p}${unit}${derive}${table}`;
};
/** Ranking scores are shown as plain numbers, never as percentages: they order candidates, they are not probabilities. */
const rank = (x: number | undefined) => (x === undefined ? "–" : x.toFixed(2));
/** The score the candidates are ordered by (`score`), not the text match it is partly made of (`evidence`). */
const score = (c: Candidate) => (c.source === "assistant" ? "assistant" : rank(c.score));
const usd = (x: number) => `$${x < 0.01 ? x.toFixed(4) : x.toFixed(2)}`;

/** What the assistant said about a fact: advice only, shown with its reason; the reviewer decides. */
function Advice({ fact, all, onSelect }: { fact: FactProposal; all: Candidate[]; onSelect: (id: string) => void }) {
  const a = fact.assistant;
  if (!a || a.answer === null) return a && a.state !== "no suggestion" ? <small className="tm-assist muted">Assistant: {a.state}</small> : null;
  if (a.state === "rejected")
    return <small className="tm-assist muted">The assistant's suggestion failed the checks and is not shown ({a.rejected}).</small>;
  const suggested = all.find((c) => c.id === a.suggestion);
  return (
    <div className="tm-assist" role="note">
      <strong>Assistant</strong>{" "}
      {a.answer === "missing" && <>suggests the twin may not record this. This is advice, not a finding: only you can confirm missing data.</>}
      {a.answer === "unsure" && <>cannot tell.</>}
      {suggested && <>suggests <code>{pathText(suggested)}</code>{" "}
        <button type="button" className="btn small" onClick={() => onSelect(suggested.id)}>Select it</button></>}
      {a.reason && <small>"{a.reason}"</small>}
    </div>
  );
}

function Evidence({ c }: { c: Candidate }) {
  return (
    <details className="tm-evidence">
      <summary>{c.source === "assistant" ? "composed by the assistant" : `ranking score ${rank(c.score)}`}</summary>
      <ul>
        <li className="muted">A ranking score from 0 to 1. It orders the candidates; it is not a probability that the mapping is right. It combines how well names and
          documentation match with how the value is reached (directly, through references, or computed).</li>
        <li>text match {rank(c.evidence)} · lexical {rank(c.features.lexical)}{c.features.semantic !== undefined && <> · semantic {rank(c.features.semantic)}</>}
          {c.features.structure !== undefined && <> · type/unit {rank(c.features.structure)}</>} · recorded on {c.instances.filled} of {c.instances.of} objects</li>
        {Object.entries(c.gates).map(([k, v]) => <li key={k} className={v.startsWith("fail") ? "tm-fail" : v.startsWith("warning") ? "tm-warn" : undefined}><code>{k}</code> {v}</li>)}
        {c.instances.examples.length > 0 && <li>examples: {c.instances.examples.map((x) => JSON.stringify(x)).join(", ")}</li>}
      </ul>
    </details>
  );
}

function FactRow({ name, fact, label, decision, onDecide }: {
  name: string; fact: FactProposal; label: string; decision: Decision | undefined; onDecide: (d: Decision | null) => void;
}) {
  // picking a candidate only selects it; the Confirm button is the one way to confirm a reading
  const [pick, setPick] = useState<string | null>(decision?.decision === "choose" ? decision.candidate : fact.chosen);
  const [query, setQuery] = useState("");
  const more = fact.moreCandidates ?? [];
  const all = [...fact.candidates, ...more];
  const chosen = all.find((c) => c.id === pick);
  const q = query.trim().toLowerCase();
  const found = q ? more.filter((c) => pathText(c).toLowerCase().includes(q)) : more;
  const state = decision ? (decision.decision === "choose" || decision.decision === "confirm" ? "confirmed" : decision.decision === "missing" ? "missing" : "rejected") : null;
  return (
    <tr className={state ? `tm-${state}` : undefined}>
      <td><code>{name}</code><small>{label}</small></td>
      <td><span className={`tm-status tm-${fact.status}`}>{STATUS_TEXT[fact.status]}</span><small>{fact.reason}</small></td>
      <td>
        {fact.candidates.length > 0 ? (
          <select aria-label={`Candidate for ${name}`} value={pick ?? ""}
                  onChange={(e) => { setPick(e.target.value || null); if (state === "confirmed") onDecide(null); }}>
            {!fact.chosen && <option value="">– choose a candidate –</option>}
            <optgroup label="Ranked candidates">
              {fact.candidates.filter((c) => c.source !== "assistant").map((c) => <option key={c.id} value={c.id}>{pathText(c)} ({score(c)})</option>)}
            </optgroup>
            {fact.candidates.some((c) => c.source === "assistant") && <optgroup label="Composed by the assistant (checked)">
              {fact.candidates.filter((c) => c.source === "assistant").map((c) => <option key={c.id} value={c.id}>{pathText(c)}</option>)}
            </optgroup>}
            {more.length > 0 && <optgroup label={q ? `Further candidates matching "${query}" (${found.length})` : `Further candidates (${more.length})`}>
              {/* the picked one stays selectable while the search narrows the list */}
              {found.concat(chosen && more.includes(chosen) && !found.includes(chosen) ? [chosen] : [])
                .map((c) => <option key={c.id} value={c.id}>{pathText(c)} ({score(c)})</option>)}
            </optgroup>}
          </select>
        ) : <span className="muted">no candidate passes the type, unit and path checks</span>}
        {more.length > 5 && <input className="tm-search" type="search" value={query} placeholder="Search further candidates"
                                   aria-label={`Search candidates for ${name}`} onChange={(e) => setQuery(e.target.value)} />}
        {chosen && <Evidence c={chosen} />}
        <Advice fact={fact} all={all} onSelect={(id) => { setPick(id); if (state === "confirmed") onDecide(null); }} />
      </td>
      <td className="tm-actions">
        {chosen && <button type="button" className="btn small" aria-pressed={state === "confirmed"}
                           onClick={() => onDecide(state === "confirmed" ? null : chosen.id === fact.chosen ? { kind: "fact", name, decision: "confirm" } : { kind: "fact", name, decision: "choose", candidate: chosen.id })}>Confirm</button>}
        {fact.chosen && <button type="button" className="btn small" aria-pressed={state === "rejected"}
                                onClick={() => onDecide(state === "rejected" ? null : { kind: "fact", name, decision: "reject" })}>Reject</button>}
        <button type="button" className="btn small" aria-pressed={state === "missing"}
                onClick={() => onDecide(state === "missing" ? null : { kind: "fact", name, decision: "missing" })}>Data missing</button>
      </td>
    </tr>
  );
}

function AssistSummary({ r }: { r: AssistantReport }) {
  const u = r.usage;
  if (!r.sends)
    return <p className="tm-summary muted" role="status">Assistant dry run ({r.model}): {r.facts.open} open facts in {r.requests.length} request{r.requests.length === 1 ? "" : "s"},
      about {u.estimatedInputTokens.toLocaleString()} input and {u.estimatedOutputTokens.toLocaleString()} output tokens, an estimated {usd(u.estimatedUsd)}. Nothing was sent.</p>;
  return (
    <p className="tm-summary" role="status">Assistant ({r.model}): {r.facts.suggested} suggestion{r.facts.suggested === 1 ? "" : "s"} passed the checks,
      {" "}{r.facts.invalid} rejected, {r.facts.missing} advised "missing" (advice only), {r.facts.unsure} unsure{r.facts.notAsked ? `, ${r.facts.notAsked} not asked` : ""};
      {" "}{u.requests} request{u.requests === 1 ? "" : "s"}{u.cacheHits ? ` (+${u.cacheHits} from the cache)` : ""}, {usd(u.usd)} of {usd(r.settings.maxUsd)}.
      {u.stopped && <> Stopped: {u.stopped}.</>}</p>
  );
}

/** Where a preselection came from: a person's review of the document's ontology mapping. It is never a confirmation. */
function AnchorBadge({ anchor }: { anchor: EntityAnchor }) {
  const verified = anchor.state === "confirmed";
  return (
    <small className={`tm-anchor ${verified ? "tm-anchor-verified" : "tm-anchor-hint"}`}>
      <span className="ruml-tag">{verified ? "ontology anchor" : `ontology hint: ${anchor.state.replace(/_/g, " ")}`}</span>{" "}
      {anchor.relation} <code>{anchor.termId?.split(/[#/]/).pop()}</code>
      {anchor.review && <> · definition {anchor.citation ?? anchor.definitionId}, reviewed by {anchor.review.reviewer} on {anchor.review.decidedAt.slice(0, 10)}</>}
      {anchor.coverage === "partial" && <> · narrower class: covers part of the entity</>}
      {" "}· preselected, your confirmation is required
    </small>
  );
}

/** Every class of the twin, searchable, several at once: the proposal's alternatives come first, the rest on search. */
function ClassPicker({ name, entity, all, value, onChange }: {
  name: string; entity: EntityProposal; all: { id: string; abstract: boolean; label: string }[];
  value: string[]; onChange: (classes: string[]) => void;
}) {
  const [query, setQuery] = useState("");
  const options = [...entity.alternatives, ...(entity.moreAlternatives ?? [])];
  const selected = options.find(
    (candidate) => candidate.classes.join(",") === value.join(",")
  );
  const directSupport = selected?.features?.directFactSupport;
  const reachableSupport = selected?.features?.reachableFactSupport;
  const q = query.trim().toLowerCase();
  const matches = q ? all.filter((c) => c.id.toLowerCase().includes(q) || c.label.toLowerCase().includes(q)) : [];
  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);
  return (
    <div className="tm-classes">
      <select aria-label={`Classes for ${name}`} value={value.join(",")}
              onChange={(ev) => onChange(ev.target.value ? ev.target.value.split(",") : [])}>
        {!value.length && <option value="">– choose –</option>}
        {value.length > 0 && !options.some((a) => a.classes.join(",") === value.join(",")) && <option value={value.join(",")}>{value.join(", ")}</option>}
        {options.map((a) => <option key={a.via + a.classes.join(",")} value={a.classes.join(",")}>{a.via}{a.classes.length > 1 ? ` (${a.classes.length} classes)` : ""} – {rank(a.score)}</option>)}
      </select>
        {directSupport !== undefined && reachableSupport !== undefined && (
          <small className="muted">
            Direct fact support: {rank(directSupport)}
            {" · "}
            Reachable fact support: {rank(reachableSupport)}
          </small>
        )}
        <details className="tm-class-search">
        <summary>Search all {all.length} classes{value.length > 1 ? ` · ${value.length} chosen` : ""}</summary>
        <input type="search" value={query} placeholder="Class name" aria-label={`Search classes for ${name}`} onChange={(e) => setQuery(e.target.value)} />
        {value.length > 0 && <p className="muted">Chosen: {value.map((c) => <button key={c} type="button" className="btn small" onClick={() => toggle(c)}
                                                                                aria-label={`Remove ${c}`}>{c} ✕</button>)}</p>}
        <ul className="tm-class-list">
          {matches.slice(0, LISTED).map((c) => (
            <li key={c.id}><label><input type="checkbox" checked={value.includes(c.id)} onChange={() => toggle(c.id)} />
              <code>{c.id}</code>{c.abstract ? " (abstract: its subclasses)" : ""}{c.label && c.label !== c.id ? ` – ${c.label}` : ""}</label></li>
          ))}
          {matches.length > LISTED && <li className="muted">{matches.length - LISTED} more: refine the search</li>}
          {q && !matches.length && <li className="muted">No class matches.</li>}
        </ul>
      </details>
    </div>
  );
}

/** Classes chosen for more than one entity (the server refuses these unless the reviewer declares the share). */
function overlaps(chosen: Record<string, string[]>): { cls: string; entities: string[] }[] {
  const by: Record<string, string[]> = {};
  for (const [n, cs] of Object.entries(chosen)) for (const c of cs) (by[c] ??= []).push(n);
  return Object.entries(by).filter(([, ns]) => ns.length > 1).map(([cls, entities]) => ({ cls, entities: entities.sort() }));
}

/** The proposals saved with the document, newest first: each reopens exactly as generated, with its latest review. */
function SavedProposals({ saved, busy, onOpen }: { saved: SavedProposal[]; busy: boolean; onOpen: (id: string) => void }) {
  if (!saved.length) return null;
  return (
    <section className="tm-saved" aria-label="Saved mapping proposals">
      <h4>Saved with this document ({saved.length})</h4>
      <ul>{saved.map((p) => (
        <li key={p.id}>
          <div><SavedBadge state={p} /> <strong>{when(p.savedAt)}</strong>
            <small>{p.summary.twinName ?? "twin"} · {p.summary.entities} entities, {p.summary.facts} facts · {p.summary.step === "facts" ? "facts proposed on confirmed classes" : "first proposal"}
              {" "}· {p.reviews.length ? `${p.reviews.length} saved review${p.reviews.length === 1 ? "" : "s"}` : "not reviewed"}</small>
            {!p.current && <small>Changed: {changesText(p.changes)}.</small>}</div>
          <button className="btn small" type="button" disabled={busy} onClick={() => onOpen(p.id)}>Open</button>
        </li>))}
      </ul>
    </section>
  );
}

const decisionKey = (d: Decision) => `${d.kind}:${d.name}`;

/** The proposals on screen and what the reviewer decided about them, kept with the document's other choices while another step or
 *  document is open. `inputs` is what they were generated from: with other inputs they are not shown again. */
export interface ProposalWork {
  inputs: unknown[];
  generated: Generated | null;
  decisions: Record<string, Decision>;
  entityChoice: Record<string, string[]>;
  shared: boolean;
  reviewed: Reviewed | null;
  opened: Opened | null;
}
type Opened = SavedState & { reviewer: string | null; reviewedAt: string | null };

export function MappingProposals({ rules, twinFile, schemaFile, jobOntology = null, saved = [], kept, draftKey, onExportRefused, onUse }: {
  rules: RumlInputs["rules"] | null;
  twinFile: File | null;
  schemaFile: File | null;
  /** the document's ontology, if it has one: a TerminusDB schema can be the twin schema without a second upload */
  jobOntology?: { filename: string; format: string } | null;
  /** the proposals saved with the document (only for a document's rules) */
  saved?: SavedProposal[];
  /** holds the proposals and decisions while this panel is not on screen; changed in place */
  kept?: { current: ProposalWork | null };
  /** marks decisions that were not applied yet as unsaved work (drafts.ts) */
  draftKey?: string;
  /** a partial approved export or a changed plan: the user decides (above), never this component; true when handled */
  onExportRefused?: (problem: Problem) => boolean;
  /** hands the reviewed mapping (and, when the user gave no schema, the schema the proposals used) to the RUML run */
  onUse: (mapping: File, schemaUsed: File | null) => void;
}) {
  const [status, setStatus] = useState<TwinMappingStatus | null>(null);
  const ruleKey = rules && ("jobId" in rules ? `${rules.jobId}:${rules.ruleSet}:${rules.acknowledge ?? ""}` : rules.file);
  const [useOntology, setUseOntology] = useState((kept?.current?.inputs[3] as boolean | undefined) ?? true); // the document's ontology is the twin schema unless the user unticks it
  const inputs = [ruleKey, twinFile, schemaFile, useOntology];
  const same = (then: unknown[]) => then.every((x, i) => x === inputs[i]);
  const start = useRef(kept?.current && same(kept.current.inputs) ? kept.current : null).current; // back on this step with the same inputs
  const [generated, setGenerated] = useState<Generated | null>(start?.generated ?? null);
  const [decisions, setDecisions] = useState<Record<string, Decision>>(start?.decisions ?? {});
  const [entityChoice, setEntityChoice] = useState<Record<string, string[]>>(start?.entityChoice ?? {});
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [shared, setShared] = useState(start?.shared ?? false); // the reviewer declared the overlapping classes shared
  const [reviewer, setReviewer] = useReviewerName();
  const [reviewed, setReviewed] = useState<Reviewed | null>(start?.reviewed ?? null);
  const [generation, setGeneration] = useState(0); // fact rows start afresh on new proposals
  const [assistant, setAssistant] = useState<AssistantChoice>("off");
  // a proposal reopened from the saved ones: when it was saved and whether it still fits the document's inputs
  const [opened, setOpened] = useState<Opened | null>(start?.opened ?? null);
  const [replacing, setReplacing] = useState<{ classes?: Record<string, string[]> } | null>(null); // asks before decisions are dropped
  const usableOntology = !!jobOntology && jobOntology.format === "terminusdb" && !!rules && "jobId" in rules && !schemaFile;
  const withOntology = usableOntology && useOntology;

  useEffect(() => {
    const left = new AbortController();
    twinMappingStatus(left.signal).then(setStatus, () => { if (!left.signal.aborted) setStatus(null); });
    return () => left.abort();
  }, []);
  // new inputs make earlier proposals stale
  const used = useRef(inputs);
  useEffect(() => {
    if (same(used.current)) return;
    used.current = inputs;
    setGenerated(null); setDecisions({}); setEntityChoice({}); setReviewed(null); setShared(false); setOpened(null); setReplacing(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, inputs);
  const decided = Object.keys(decisions).length;
  const unapplied = decided > 0 && !reviewed;
  useEffect(() => {
    if (kept) kept.current = { inputs: used.current, generated, decisions, entityChoice, shared, reviewed, opened };
    if (draftKey) writeDraft(draftKey, unapplied || null);
  }, [kept, draftKey, unapplied, generated, decisions, entityChoice, shared, reviewed, opened]);

  const factDecisions = Object.values(decisions).filter((d) => d.kind === "fact").length, decidedEntities = decided - factDecisions;
  /** New proposals replace the candidates that fact decisions refer to, so those decisions are only dropped on a second click. */
  const ask = (classes?: Record<string, string[]>) => { if (factDecisions && !reviewed) setReplacing({ classes }); else void generate(classes); };
  const generate = async (entityClasses?: Record<string, string[]>) => {
    if (!rules || !twinFile) return;
    setReplacing(null);
    setBusy(entityClasses ? "Regenerating the fact proposals on the chosen classes…" : "Generating mapping proposals…");
    setProblem(null); setReviewed(null);
    try {
      const g = await generateProposals({ rules, twin: twinFile, schema: schemaFile, entityClasses, sharedClasses: !!entityClasses && shared, assistant,
                                         useJobOntology: withOntology });
      setGenerated(g); setGeneration((n) => n + 1); setOpened(null);
      // entity decisions survive a regeneration; fact decisions refer to the old candidates and are dropped
      setDecisions((d) => Object.fromEntries(Object.entries(d).filter(([, x]) => x.kind === "entity")));
    } catch (e) { const p = problemOf(e); if (!onExportRefused?.(p)) setProblem(p); }
    finally { setBusy(null); }
  };

  const jobId = rules && "jobId" in rules ? rules.jobId : null;
  /** reopens a saved proposal with the decisions, reviewer and reviewed mapping of its latest review */
  const open = async (id: string) => {
    if (!jobId) return;
    setBusy("Opening the saved proposal…"); setProblem(null);
    try {
      const s = await getSavedProposal(jobId, id);
      const last = s.reviews[0] ?? null;
      setGenerated({ mapping: s.mapping, proposal: s.proposal, saved: { proposalId: s.saved.proposalId } }); setGeneration((n) => n + 1);
      setDecisions(Object.fromEntries((last?.decisions ?? []).map((d) => [decisionKey(d), d])));
      setEntityChoice({}); setReviewed(last?.reviewed ?? null);
      setShared((last?.decisions ?? []).some((d) => d.kind === "entity" && d.decision === "correct" && !!d.sharedWith?.length));
      setOpened({ ...s.saved, reviewer: last?.reviewer ?? null, reviewedAt: last?.savedAt ?? null });
    } catch (e) { setProblem(problemOf(e)); }
    finally { setBusy(null); }
  };

  const decide = (key: string, d: Decision | null) => {
    setReviewed(null);
    setDecisions((all) => { const next = { ...all }; if (d) next[key] = d; else delete next[key]; return next; });
  };

  const chosenEntities = useMemo(() => {
    if (!generated) return {};
    const out: Record<string, string[]> = {};
    for (const [n, e] of Object.entries(generated.proposal.entities)) {
      const d = decisions[`entity:${n}`];
      if (d?.decision === "confirm" && e.classes.length) out[n] = e.classes;
      if (d?.decision === "correct") out[n] = d.classes;
    }
    return out;
  }, [generated, decisions]);

  const overlap = useMemo(() => overlaps(chosenEntities), [chosenEntities]);
  const classes = useMemo(() => (generated ? schemaClasses(generated.proposal) : []), [generated]);

  const review = async () => {
    if (!generated) return;
    setBusy("Applying your decisions…"); setProblem(null);
    // a declared share is recorded on the corrected entities (the reviewed mapping must carry it on both sides)
    const partners = (n: string) => [...new Set(overlap.filter((o) => o.entities.includes(n)).flatMap((o) => o.entities).filter((x) => x !== n))];
    const list = Object.values(decisions).map((d): Decision => {
      if (d.kind !== "entity" || !shared || !partners(d.name).length) return d;
      if (d.decision === "correct") return { ...d, sharedWith: partners(d.name) };
      if (d.decision === "confirm") return { kind: "entity", name: d.name, decision: "correct", classes: chosenEntities[d.name], sharedWith: partners(d.name) };
      return d;
    });
    try {
      // a proposal saved with the document keeps its reviews with it
      const where = jobId && generated.saved ? { jobId, proposalId: generated.saved.proposalId } : {};
      const r = await applyReview({ mapping: generated.mapping, proposal: generated.proposal, decisions: list, reviewer, ...where });
      setReviewed(r);
    } catch (e) { setProblem(problemOf(e)); }
    finally { setBusy(null); }
  };

  const exportMapping = () => {
    if (!reviewed) return;
    const url = URL.createObjectURL(jsonFile(reviewed.mapping, `${reviewed.mapping.id}.reviewed.mapping.json`));
    const a = document.createElement("a");
    a.href = url; a.download = `${reviewed.mapping.id}.reviewed.mapping.json`; a.click();
    URL.revokeObjectURL(url);
  };

  const use = () => {
    if (!reviewed || !generated) return;
    const name = generated.proposal.inputs.schemaSource === "document-ontology" && jobOntology ? jobOntology.filename : "schema-inferred-from-twin.json";
    const schema = schemaFile ? null : jsonFile(generated.proposal.schemaDocuments, name);
    onUse(jsonFile(reviewed.mapping, `${reviewed.mapping.id}.reviewed.mapping.json`), schema);
  };

  const sem = status?.semantic;
  const p = generated?.proposal;
  const facts = p ? Object.entries(p.facts) : [];
  const confirmedFacts = Object.values(decisions).filter((d) => d.kind === "fact" && (d.decision === "confirm" || d.decision === "choose")).length;
  const missingFacts = Object.values(decisions).filter((d) => d.kind === "fact" && d.decision === "missing").length;
  const rejectedFacts = Object.values(decisions).filter((d) => d.kind === "fact" && d.decision === "reject").length;
  const errors = reviewed?.issues.filter((i) => i.severity === "error") ?? [];
  const undecidedMissing = facts.filter(([n, f]) => MISSING.includes(f.status) && !decisions[`fact:${n}`]).map(([n]) => n);
  const markMissing = (names: string[]) => {
    setReviewed(null);
    setDecisions((all) => ({ ...all, ...Object.fromEntries(names.map((n) => [`fact:${n}`, { kind: "fact", name: n, decision: "missing" } as Decision])) }));
  };

  return (
    <div className="tm-panel" aria-label="Mapping proposals">
      <h3>Mapping proposals <span className="ruml-experimental">Experimental</span></h3>
      <p className="muted">Proposals are generated from the rules and the twin: names, documentation, types, units and
        references{sem?.state === "available" ? `, with the multilingual model ${sem.model?.key}` : ""}. Nothing is confirmed
        automatically and a proposal never decides compliance: only the readings you confirm are used.</p>
      {sem && sem.state !== "available" && <p className="muted" role="status">Semantic matching: {sem.state} ({sem.reason}).</p>}
      {jobOntology && rules && "jobId" in rules && (
        <p className="muted" role="status">This document has an ontology (<strong>{jobOntology.filename}</strong>): its reviewed mappings preselect
          entity classes; you still confirm each one.{" "}
          {usableOntology ? <label><input type="checkbox" checked={useOntology} onChange={(e) => setUseOntology(e.target.checked)} /> Use it as the twin schema</label>
            : schemaFile ? "The twin schema file chosen above is used instead."
              : jobOntology.format !== "terminusdb" ? `It is not a TerminusDB schema (${jobOntology.format}), so it cannot be the twin schema.` : null}</p>
      )}
      <div className="twin-actions">
        <button className="btn" type="button" disabled={!rules || !twinFile || !!busy} onClick={() => ask()}
                title={!rules || !twinFile ? "Choose the rules and a digital twin first" : undefined}>
          {generated ? "Generate again" : "Generate mapping proposals"}</button>
        <label className="tm-assist-choice">Language-model assistant{" "}
          <select value={assistant} onChange={(e) => setAssistant(e.target.value as AssistantChoice)} aria-label="Language-model assistant">
            <option value="off">Off</option>
            <option value="dry-run">Estimate the cost only (sends nothing)</option>
            <option value="on" disabled={status?.assistant?.state !== "available"}>On: ask about the open facts</option>
          </select>
        </label>
      </div>
      {assistant === "on" && <p className="muted">The assistant receives the open facts' declarations, the rule texts that read them and
        the twin schema's names and declared values (Amazon Bedrock); never the twin's objects. It only suggests: every suggestion
        is checked, nothing is preselected, and it never decides compliance.</p>}
      {status?.assistant && status.assistant.state !== "available" && assistant !== "off" &&
        <p className="muted" role="status">Assistant: {status.assistant.state} ({status.assistant.reason}).</p>}
      {replacing && (
        <div className="alert warn" role="alertdialog" aria-label="Replace the proposals?">
          <p>New proposals drop your {factDecisions} fact decision{factDecisions === 1 ? "" : "s"}, which {factDecisions === 1 ? "is" : "are"} not applied yet. Entity decisions are kept.</p>
          <div className="twin-actions"><button type="button" className="btn small" onClick={() => void generate(replacing.classes)}>Replace the proposals</button>
            <button type="button" className="btn small" onClick={() => setReplacing(null)}>Keep my decisions</button></div>
        </div>
      )}
      {busy && <p role="status">{busy}</p>}
      {problem && <div className="alert error" role="alert"><p>{problem.message}{problem.code && <> <small>(<code>{problem.code}</code>)</small></>}</p>
        {problem.issues && problem.issues.length > 0 && <ul>{problem.issues.slice(0, 8).map((i, k) => <li key={k}><code>{i.where}</code> {i.message}</li>)}</ul>}
        {problem.code === "approved_export_blocked" && <p className="muted">The rules above block the approved export. Fix them in Rule Review, or
          generate proposals from the draft rules (experimental).</p>}
        {problem.code === "entity_class_conflict" && <p className="muted">Withdraw one of the confirmations in step 1, or tick
          "these objects realise both entities" there if that is what the twin records.</p>}</div>}

      {!generated && <SavedProposals saved={saved} busy={!!busy} onOpen={open} />}
      {p && generated && (
        <>
          {opened && (
            <p className={`saved-note${opened.current ? "" : " saved-note-changed"}`} role="note"><SavedBadge state={opened} /> Saved proposal of{" "}
              {when(opened.savedAt)}, as generated
              {opened.reviewer ? <>, with the review by <strong>{opened.reviewer}</strong> ({decided} decisions)</> : ", not reviewed yet"}.
              {!opened.current && <> Changed: {changesText(opened.changes)}. Generate again for the current inputs.</>}</p>
          )}
          <p className="tm-summary" role="status">
            {p.coverage.facts} facts needed by {Object.keys(p.demand.facts).length ? "the rules" : "no rule"}. Generated proposals: {p.coverage.proposed} proposed,{" "}
            {p.coverage.ambiguous} ambiguous, {p.coverage.unresolved + p.coverage.entity_unresolved} unresolved,{" "}
            {p.coverage.unsupported ? `${p.coverage.unsupported} unsupported derivation${p.coverage.unsupported === 1 ? "" : "s"}, ` : ""}
            {p.coverage.not_in_twin + p.coverage.not_recorded} missing data. {p.inputs.schemaInferred ? "The twin schema was inferred from the objects."
              : p.inputs.schemaSource === "document-ontology" ? "The twin schema is the document's ontology." : null}
          </p>
          {/* the line above is the generator's state and never changes with a decision; this one follows the review */}
          <p className="tm-summary tm-progress" role="status" aria-label="Review progress">
            {reviewed
              ? <>Applied review: {reviewed.coverage.factsReadable} of {reviewed.coverage.factsNeeded} needed facts can be read,{" "}
                  {reviewed.coverage.factsUnmapped ?? 0} confirmed as missing data,{" "}
                  {Math.max(0, reviewed.coverage.factsNeeded - reviewed.coverage.factsReadable - (reviewed.coverage.factsUnmapped ?? 0))} still open.</>
              : <>Your decisions (not applied yet): {decidedEntities > 0 && `${decidedEntities} entit${decidedEntities === 1 ? "y" : "ies"} decided, `}{confirmedFacts} fact reading{confirmedFacts === 1 ? "" : "s"} confirmed, {missingFacts} marked as missing data,{" "}
                  {rejectedFacts} rejected, {Math.max(0, facts.length - confirmedFacts - missingFacts - rejectedFacts)} undecided.</>}
          </p>
          {p.inputs.ruleSource?.coverage?.status === "partial" && <p className="alert warn" role="note"><strong>Partial rule set.</strong>{" "}
            {p.inputs.ruleSource.coverage.exportedRules} of {p.inputs.ruleSource.coverage.acceptedRules} accepted rules; facts needed only by the
            {" "}left-out rules are not proposed, and those rules are not validated.</p>}
          {(p.checks ?? []).filter((c) => c.where === "anchors").map((c, k) => <p key={k} className="muted" role="note">Ontology anchors: {c.message}</p>)}
          {p.assistant && <AssistSummary r={p.assistant} />}

          <h4>1. Entities</h4>
          <table className="tm-table">
            <thead><tr><th>Entity</th><th>Proposal</th><th>Twin classes</th><th></th></tr></thead>
            <tbody>
              {Object.entries(p.entities).map(([n, e]) => {
                const d = decisions[`entity:${n}`];
                const current = d?.decision === "correct" ? d.classes : e.classes;
                const value = entityChoice[n]?.join(",") ?? current.join(",");
                return (
                  <tr key={n} className={d ? (d.decision === "reject" ? "tm-rejected" : "tm-confirmed") : undefined}>
                    <td><code>{n}</code><small>{p.demand.entities[n]?.label}</small></td>
                    <td><span className={`tm-status tm-${e.status}`}>{e.status.replace(/_/g, " ")}</span>
                      {e.anchor ? <AnchorBadge anchor={e.anchor} /> : e.note && <small>{e.note}</small>}
                      {e.partial && <small>Narrower class: objects outside it are not covered.</small>}
                      {e.conflicts?.map((c) => <small key={c}>{c}</small>)}</td>
                    <td>
                      <ClassPicker name={n} entity={e} all={classes} value={value ? value.split(",") : []}
                                   onChange={(cs) => { setEntityChoice((x) => ({ ...x, [n]: cs })); if (d && d.decision !== "reject") decide(`entity:${n}`, null); }} />
                    </td>
                    <td className="tm-actions">
                      <button type="button" className="btn small" aria-pressed={!!d && d.decision !== "reject"} disabled={!value}
                              onClick={() => {
                                const classes = value.split(",").filter(Boolean);
                                decide(`entity:${n}`, d && d.decision !== "reject" ? null : classes.join(",") === e.classes.join(",")
                                  ? { kind: "entity", name: n, decision: "confirm" } : { kind: "entity", name: n, decision: "correct", classes });
                              }}>Confirm</button>
                      {e.classes.length > 0 && <button type="button" className="btn small" aria-pressed={d?.decision === "reject"}
                              onClick={() => decide(`entity:${n}`, d?.decision === "reject" ? null : { kind: "entity", name: n, decision: "reject" })}>Reject</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {overlap.length > 0 && (
            <div className="alert warn" role="note">
              <p>{overlap.map((o) => `${o.cls} is chosen for ${o.entities.join(" and ")}`).join("; ")}. A twin class is mapped to one entity,
                unless its objects really are both (a lift object that also records its car's size).</p>
              <label><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> These objects realise
                both entities: map the class to each of them (recorded in the mapping as a shared class)</label>
            </div>
          )}
          <div className="twin-actions">
            <button className="btn" type="button" disabled={!Object.keys(chosenEntities).length || !!busy || (overlap.length > 0 && !shared)}
                    title={overlap.length > 0 && !shared ? "Resolve the class chosen for several entities first" : undefined}
                    onClick={() => ask(chosenEntities)}>
              Propose facts for the confirmed classes</button>
            <span className="muted">Confirm the entities first: fact proposals are searched on their classes.</span>
          </div>

          <h4>2. Facts</h4>
          <p className="muted tm-legend">How to read a path: → follows a reference, ← goes back to the object that refers to this one, (each) reads every item of a list.</p>
          {GROUPS.map((g) => {
            const rows = facts.filter(([, f]) => g.statuses.includes(f.status));
            if (!rows.length) return null;
            return (
              <details key={g.title} className="tm-group" aria-label={g.title} open={g.open || undefined}>
                <summary><h5>{g.title} ({rows.length})</h5>{(() => {
                  const open = rows.filter(([n]) => !decisions[`fact:${n}`]).length;
                  return <span className={`tm-group-state${open ? "" : " tm-group-done"}`}>{open ? `${open} to decide` : "all decided"}</span>;
                })()}</summary>
                <p className="muted">{g.hint}</p>
                {g.statuses.some((s) => MISSING.includes(s)) && undecidedMissing.length > 0 && (
                  <div className="twin-actions"><button type="button" className="btn small" onClick={() => markMissing(undecidedMissing)}>
                    Confirm the {undecidedMissing.length} undecided as missing</button>
                    <span className="muted">One decision per fact is still recorded; you can undo any of them in the table.</span></div>
                )}
                <table className="tm-table">
                  <thead><tr><th>Fact</th><th>Status</th><th>Reading</th><th></th></tr></thead>
                  <tbody>{rows.map(([n, f]) => <FactRow key={`${generation}:${n}`} name={n} fact={f} label={p.demand.facts[n]?.label ?? ""}
                                                       decision={decisions[`fact:${n}`]} onDecide={(d) => decide(`fact:${n}`, d)} />)}</tbody>
                </table>
              </details>
            );
          })}

          <h4>3. Review, export and use</h4>
          <div className="twin-actions tm-review">
            <label>Reviewer <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name" aria-label="Reviewer name" /></label>
            <button className="btn primary" type="button" disabled={!reviewer.trim() || !decided || !!busy} onClick={review}>
              Apply {decided} decision{decided === 1 ? "" : "s"}</button>
            <span className="muted">{confirmedFacts} fact reading{confirmedFacts === 1 ? "" : "s"} confirmed so far.</span>
            {!reviewer.trim() && decided > 0 && (
              <span className="muted" role="note">Enter your name to apply: a reviewed mapping records its reviewer.</span>
            )}
          </div>
          {reviewed && (
            <div className={errors.length ? "alert error" : "tm-reviewed"} role="status">
              <p>Reviewed mapping: {reviewed.coverage.entitiesConfirmed} entities and {reviewed.coverage.factsConfirmed} facts confirmed;
                {" "}{reviewed.coverage.factsReadable} of {reviewed.coverage.factsNeeded} needed facts can be read. Everything else stays
                {" "}withheld, so rules that need it are not evaluated.</p>
              {reviewed.issues.length > 0 && <ul>{reviewed.issues.slice(0, 8).map((i, k) => <li key={k} className={i.severity === "error" ? "tm-fail" : "tm-warn"}><code>{i.where}</code> {i.message}</li>)}</ul>}
              <div className="twin-actions">
                <button className="btn" type="button" onClick={exportMapping}>Export mapping</button>
                <button className="btn primary" type="button" disabled={errors.length > 0} onClick={use}
                        title={errors.length ? "Fix the errors first" : undefined}>Use for RUML validation</button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
