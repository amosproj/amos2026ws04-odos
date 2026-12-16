import { useState, type ReactNode } from "react";
import { Icon } from "../../components/Icon";
import {
  LANE_LABELS, MATCH_QUALITY_HINT, PREDICATE_HINTS, PREDICATE_LABELS, evidenceText, matchQuality, notApplicableText, scopeText,
} from "../ontologyMapping";
import {
  STATE_HINTS, STATE_LABELS, ancestry, inverseRelationLabel, mappingEdges, ontologyEdges, other, relationLabel, termKindLabel,
  type GraphEdge, type GraphNode, type OntologyGraph,
} from "./graphModel";

const when = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(); };
const MAX = 8;

/** The details of what is selected in the graph: a legal definition, an ontology term or one relation. Read-only:
 *  decisions are made in the review, which “Open in review” leads to. */
export function GraphInspector({ graph, selected, edge, onSelect, onSelectEdge, onExplore, onOpenInReview, exploring }: {
  graph: OntologyGraph; selected: GraphNode | null; edge: GraphEdge | null;
  onSelect: (id: string) => void; onSelectEdge: (id: string) => void; onExplore: (id: string) => void; onOpenInReview: (definitionId: string) => void;
  /** the node whose neighbourhood is shown (no “Explore” button for it) */
  exploring: string | null;
}) {
  if (edge) return <EdgeDetails graph={graph} edge={edge} onSelect={onSelect} onOpenInReview={onOpenInReview} />;
  if (!selected) return <aside className="og-inspector og-empty" aria-label="Details">
    <span className="og-empty-icon" aria-hidden="true"><Icon name="network" size={22} /></span>
    <p><strong>Select a definition or an ontology term</strong></p>
    <p className="muted">Its mappings, its place in the ontology and the review state appear here. Double-click to explore its neighborhood.</p>
  </aside>;
  return selected.kind === "definition"
    ? <DefinitionDetails graph={graph} node={selected} onSelect={onSelect} onSelectEdge={onSelectEdge} onExplore={onExplore} onOpenInReview={onOpenInReview} exploring={exploring} />
    : <TermDetails graph={graph} node={selected} onSelect={onSelect} onSelectEdge={onSelectEdge} onExplore={onExplore} onOpenInReview={onOpenInReview} exploring={exploring} />;
}

function Shell({ eyebrow, title, sub, children, actions }: { eyebrow: ReactNode; title: string; sub?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return <aside className="og-inspector" aria-label={`Details: ${title}`}>
    <p className="og-eyebrow">{eyebrow}</p>
    <h3 className="og-title">{title}</h3>
    {sub && <p className="og-sub">{sub}</p>}
    {actions && <div className="og-actions">{actions}</div>}
    {children}
  </aside>;
}

function StateTag({ e }: { e: GraphEdge }) {
  return <span className={`og-state state-${e.state}`} title={STATE_HINTS[e.state!]}><i aria-hidden="true" />{STATE_LABELS[e.state!]}</span>;
}

function DefinitionDetails({ graph, node, onSelect, onSelectEdge, onExplore, onOpenInReview, exploring }: {
  graph: OntologyGraph; node: GraphNode; onSelect: (id: string) => void; onSelectEdge: (id: string) => void; onExplore: (id: string) => void;
  onOpenInReview: (definitionId: string) => void; exploring: string | null;
}) {
  const [full, setFull] = useState(false);
  const d = node.row!.definition;
  const edges = mappingEdges(graph, node.id).sort((a, b) => ["approved", "auto", "candidate", "rejected"].indexOf(a.state!) - ["approved", "auto", "candidate", "rejected"].indexOf(b.state!) || (a.rank ?? 99) - (b.rank ?? 99));
  const unmappable = node.row!.decisions.find(x => x.status === "unmappable");
  const long = (d.text?.length ?? 0) > 280;
  return <Shell eyebrow={<><span className={`om-dot lane-${node.lane}`} aria-hidden="true" />Legal definition · {LANE_LABELS[node.lane!]}</>} title={d.term}
    sub={<>{d.citation ?? d.anchorElementId}{d.pages.length > 0 && <> · Page {d.pages.join(", ")}</>}</>}
    actions={<>
      <button type="button" className="btn primary" onClick={() => onOpenInReview(d.id)}><Icon name="check-square" size={15} />Open in review</button>
      {exploring !== node.id && <button type="button" className="btn" onClick={() => onExplore(node.id)}><Icon name="target" size={15} />Explore neighborhood</button>}
    </>}>
    {d.text && <blockquote className={`og-quote${long && !full ? " clamped" : ""}`}>{d.text}</blockquote>}
    {long && <button type="button" className="og-more" aria-expanded={full} onClick={() => setFull(v => !v)}>{full ? "Show less" : "Show the full definition"}</button>}
    <p className="og-note">{scopeText(d.scope)}</p>
    <h4 className="og-section">Mappings{edges.length > 0 && <span className="om-count">{edges.length}</span>}</h4>
    {unmappable && <p className="og-note"><Icon name="ban" size={14} /> Marked: no matching term exists ({unmappable.reviewer || "reviewer not named"}).</p>}
    {!edges.length && !unmappable && <p className="og-note">The matcher found no ontology term with a similar name or description.</p>}
    {edges.length > 0 && <ul className="og-links">{edges.slice(0, MAX).map(e => {
      const t = graph.nodes.get(e.target)!;
      return <li key={e.id}><button type="button" onClick={() => onSelectEdge(e.id)}>
        <span className="og-link-main"><strong>{t.label}</strong><small>{e.predicate ? PREDICATE_LABELS[e.predicate] : "No relation"}{e.suggested ? " · suggested" : ""}{e.score != null ? ` · ${matchQuality(e.score).label}` : ""}</small></span>
        <StateTag e={e} /></button>
        <button type="button" className="om-icon-btn og-go" aria-label={`Select ${t.label}`} title="Select this term" onClick={() => onSelect(t.id)}><Icon name="chevron-right" size={16} /></button></li>;
    })}</ul>}
    {edges.length > MAX && <p className="og-note">{edges.length - MAX} more in the review.</p>}
  </Shell>;
}

function TermDetails({ graph, node, onSelect, onSelectEdge, onExplore, onOpenInReview, exploring }: {
  graph: OntologyGraph; node: GraphNode; onSelect: (id: string) => void; onSelectEdge: (id: string) => void; onExplore: (id: string) => void;
  onOpenInReview: (definitionId: string) => void; exploring: string | null;
}) {
  const t = node.term;
  const maps = mappingEdges(graph, node.id);
  const accepted = maps.filter(e => e.state === "approved" || e.state === "auto");
  const path = ancestry(graph, node.id);
  const onto = ontologyEdges(graph, node.id).filter(e => e.relation !== "parent" || e.target === node.id);
  const groups = new Map<string, GraphEdge[]>();
  for (const e of onto) {
    const label = e.source === node.id ? relationLabel(e, node) : inverseRelationLabel(e, graph.nodes.get(e.source));
    (groups.get(label) ?? groups.set(label, []).get(label)!).push(e);
  }
  const meta = t ? <>{termKindLabel(t.kind)}{t.owner ? ` of ${t.owner.label}` : ""}{t.range ? ` → ${t.range.label}` : ""}</> : "Known only by reference";
  return <Shell eyebrow={<><Icon name={node.termKind === "class" ? "branch" : "link"} size={13} />Ontology term · {meta}</>} title={node.label}
    sub={t?.curie ?? t?.iri}
    actions={exploring !== node.id ? <button type="button" className="btn" onClick={() => onExplore(node.id)}><Icon name="target" size={15} />Explore neighborhood</button> : undefined}>
    {node.stub && <p className="og-note">The ontology refers to this term, but the full ontology is not loaded, so its details are unknown.</p>}
    {t?.description && <p className="og-desc">{t.description}</p>}
    {t && t.synonyms.length > 0 && <p className="og-note">Also called {t.synonyms.join(", ")}</p>}
    {path.length > 0 && <nav className="og-path" aria-label="Superclasses">{[...path].reverse().map(p => <button key={p.id} type="button" onClick={() => onSelect(p.id)}>{p.label}</button>)}<span aria-current="true">{node.label}</span></nav>}

    <h4 className="og-section">Legal definitions{maps.length > 0 && <span className="om-count">{maps.length}</span>}</h4>
    {accepted.length > 1 && <p className="og-callout"><Icon name="users" size={15} />{accepted.length} definitions are mapped to this term. Check that they mean the same thing.</p>}
    {!maps.length && <p className="og-note">No legal definition is mapped or suggested for this term.</p>}
    {maps.length > 0 && <ul className="og-links">{maps.slice(0, MAX).map(e => {
      const d = graph.nodes.get(e.source)!;
      return <li key={e.id}><button type="button" onClick={() => onSelectEdge(e.id)}>
        <span className="og-link-main"><strong>{d.label}</strong><small>{e.predicate ? PREDICATE_LABELS[e.predicate] : "No relation"}{e.suggested ? " · suggested" : ""}</small></span>
        <StateTag e={e} /></button>
        <button type="button" className="om-icon-btn og-go" aria-label={`Open ${d.label} in review`} title="Open in review" onClick={() => onOpenInReview(d.row!.definition.id)}><Icon name="check-square" size={16} /></button></li>;
    })}</ul>}

    {groups.size > 0 && <h4 className="og-section">In the ontology</h4>}
    {[...groups].map(([label, es]) => <div key={label} className="og-group"><p className="og-group-label">{label}<span className="om-count">{es.length}</span></p>
      <div className="og-chips">{es.slice(0, 12).map(e => { const n = graph.nodes.get(other(e, node.id))!; return <button key={e.id} type="button" className="og-chip" onClick={() => onSelect(n.id)}>{n.label}</button>; })}
        {es.length > 12 && <span className="og-note">+{es.length - 12} more</span>}</div></div>)}
    {!graph.complete && <p className="og-note og-partial">Only the terms the mapping refers to are loaded, so the ontology relations shown here may be incomplete.</p>}
  </Shell>;
}

function EdgeDetails({ graph, edge, onSelect, onOpenInReview }: { graph: OntologyGraph; edge: GraphEdge; onSelect: (id: string) => void; onOpenInReview: (definitionId: string) => void }) {
  const s = graph.nodes.get(edge.source)!, t = graph.nodes.get(edge.target)!;
  const ends = <p className="og-ends"><button type="button" onClick={() => onSelect(s.id)}>{s.label}</button><Icon name="chevron-right" size={14} /><button type="button" onClick={() => onSelect(t.id)}>{t.label}</button></p>;
  if (edge.type === "ontology") return <Shell eyebrow="Ontology relation" title={relationLabel(edge, s)}>
    {ends}<p className="og-note">Stated by the ontology: {s.label} {relationLabel(edge, s).toLowerCase()} {t.label}. It is part of the ontology, not a mapping decision.</p></Shell>;
  const d = edge.decision;
  return <Shell eyebrow={<><StateTag e={edge} /> Mapping</>} title={edge.predicate ? PREDICATE_LABELS[edge.predicate] : "No relation"}
    actions={<button type="button" className="btn primary" onClick={() => onOpenInReview(s.row!.definition.id)}><Icon name="check-square" size={15} />Open in review</button>}>
    {ends}
    {edge.predicate && <p className="og-note">{PREDICATE_HINTS[edge.predicate]}{edge.suggested ? " The matcher suggests this relation; nobody has decided it yet." : ""}</p>}
    <dl className="og-facts">
      {edge.score != null && <><dt>Match</dt><dd title={MATCH_QUALITY_HINT}>{matchQuality(edge.score).label} <span className="muted">· similarity {edge.score.toFixed(2)}</span></dd></>}
      {edge.rank != null && <><dt>Rank</dt><dd>{edge.rank} of the matcher's candidates</dd></>}
      {d && <><dt>Decision</dt><dd>{d.approval === "automatic" ? "Accepted by the matcher" : `${d.status === "rejected" ? "Rejected" : "Approved"} by ${d.reviewer || "an unnamed reviewer"}`} · {when(d.decidedAt)}</dd></>}
      {d?.comment && <><dt>Note</dt><dd>{d.comment}</dd></>}
      {d && d.status === "accepted" && !d.applies && <><dt>Not used</dt><dd>{notApplicableText(d.notApplicableReason)}</dd></>}
      {edge.predicate && <><dt>SKOS</dt><dd><code>{edge.predicate}</code></dd></>}
    </dl>
    {edge.candidate && edge.candidate.evidence.length > 0 && <details className="og-evidence"><summary>How it was found</summary>
      <ul>{edge.candidate.evidence.map((e, i) => <li key={i}>{evidenceText(e)}</li>)}</ul></details>}
  </Shell>;
}
