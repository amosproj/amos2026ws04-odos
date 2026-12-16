import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "../../components/Icon";
import { getOntologyTerms } from "../live";
import { LANE_LABELS, LANE_ORDER, PREDICATE_LABELS, type Lane, type MappingView, type Predicate } from "../ontologyMapping";
import { Popover } from "../Popover";
import { Graph2D, type ViewCommand } from "./Graph2D";
import { GraphInspector } from "./GraphInspector";
import {
  MAPPING_STATES, PREDICATES, STATE_HINTS, STATE_LABELS, buildGraph, counts, defId, defaultFilters, isDefaultFilters, mappingEdges, neighborhood, other,
  searchGraph, sharedTerms, termKindLabel, visibleMappings, type GraphFilters, type MappingState, type OntologyTerms,
} from "./graphModel";
import { neighborhoodLayout, overviewLayout } from "./layout2d";
import "./graph.css";

type Scope = "mappings" | "neighborhood";

/** The Graph view of the Ontology Mapping step: an optional, read-only way to see the mapping and the ontology as a
 *  graph. It never changes a decision; “Open in review” returns to the review with the definition selected. */
export function OntologyGraphExplorer({ view, job, initialDefinition, onOpenInReview }: {
  view: MappingView; job: string;
  /** the definition selected in the review when the graph was opened */
  initialDefinition?: string | null;
  onOpenInReview: (definitionId: string) => void;
}) {
  const [ontology, setOntology] = useState<OntologyTerms | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setLoadError(null);
    getOntologyTerms(job, controller.signal)
      .then(o => setOntology(o), e => { if (!controller.signal.aborted) setLoadError(e instanceof Error ? e.message : "The ontology could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [job, view.ontology?.sha256]);

  const graph = useMemo(() => buildGraph(view, ontology), [view, ontology]);
  const tally = useMemo(() => counts(graph), [graph]);

  const [scope, setScope] = useState<Scope>("mappings");
  const [filters, setFilters] = useState<GraphFilters>(defaultFilters);
  const [selected, setSelected] = useState<string | null>(() => (initialDefinition ? defId(initialDefinition) : null));
  const [selectedEdge, setSelectedEdge] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [trail, setTrail] = useState<string[]>([]);
  const [command, setCommand] = useState<ViewCommand | null>(null);
  const [limits, setLimits] = useState<Record<string, number>>({});
  const [full, setFull] = useState(false);
  const root = useRef<HTMLElement>(null);
  const seq = useRef(0);
  const send = useCallback((kind: ViewCommand["kind"], id?: string) => setCommand({ kind, id, seq: ++seq.current }), []);

  // a selection that no longer exists (another ontology version) is dropped
  const selectedNode = selected ? graph.nodes.get(selected) ?? null : null;
  const edge = selectedEdge ? graph.edges.find(e => e.id === selectedEdge) ?? null : null;
  const focusId = scope === "neighborhood" ? (focus && graph.nodes.has(focus) ? focus : selectedNode?.id ?? defaultFocus(graph)) : null;

  const select = useCallback((id: string | null) => { setSelected(id); setSelectedEdge(null); }, []);
  const selectEdge = useCallback((id: string) => setSelectedEdge(id), []);
  /** Shows a node's neighbourhood (the explorer's progressive expansion); the previous focus is kept for “Back”. */
  const explore = useCallback((id: string) => {
    if (focusId && focusId !== id) setTrail(t => [...t.slice(-11), focusId]);
    setScope("neighborhood"); setFocus(id); setSelected(id); setSelectedEdge(null); setLimits({});
  }, [focusId]);
  const back = () => { const prev = trail.at(-1); if (!prev) return; setTrail(t => t.slice(0, -1)); setFocus(prev); setSelected(prev); setLimits({}); };
  const switchScope = (next: Scope) => {
    setScope(next);
    if (next === "neighborhood") { setFocus(selectedNode?.id ?? focusId ?? defaultFocus(graph)); setTrail([]); setLimits({}); }
    else if (selected) send("center", selected);
  };

  // ── what the graph shows ──
  const mappings = useMemo(() => visibleMappings(graph, filters), [graph, filters]);
  const shared = useMemo(() => sharedTerms(visibleMappings(graph, { ...filters, allCandidates: true })), [graph, filters]);
  const hood = useMemo(() => (focusId ? neighborhood(graph, focusId, filters) : null), [graph, focusId, filters]);
  const layout = useMemo(() => {
    if (scope === "neighborhood" && hood) return neighborhoodLayout(hood, limits);
    const lanes = new Set(filters.lanes);
    return overviewLayout(graph.definitions.filter(d => lanes.has(d.lane!)), mappings, graph.nodes);
  }, [scope, hood, limits, graph, mappings, filters.lanes]);
  const highlight = useMemo(() => {
    if (edge) return new Set([edge.source, edge.target]);
    if (!selected) return null;
    const ids = new Set([selected]);
    for (const e of graph.adjacent.get(selected) ?? []) ids.add(other(e, selected));
    return ids;
  }, [selected, edge, graph]);

  // ── full screen ──
  useEffect(() => {
    const change = () => setFull(Boolean(document.fullscreenElement && document.fullscreenElement === root.current));
    document.addEventListener("fullscreenchange", change);
    return () => document.removeEventListener("fullscreenchange", change);
  }, []);
  const toggleFull = async () => {
    const el = root.current;
    if (!el) return;
    if (full) {
      if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
      setFull(false);
      return;
    }
    if (el.requestFullscreen) { try { await el.requestFullscreen(); return; } catch { /* fall back to an expanded layout */ } }
    setFull(true);
  };
  const keys = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key !== "Escape" || (e.target as Element).closest("input, [role=menu], [role=dialog]")) return;
    if (full && !document.fullscreenElement) { setFull(false); return; }
    if (selected || selectedEdge) { select(null); }
  };

  const filtered = !isDefaultFilters(filters);
  const caption = scope === "neighborhood" && hood
    ? `Neighborhood of ${hood.focus.label}`
    : `${layout.placed.size - [...layout.placed.values()].filter(p => p.node.kind === "term").length} legal definitions and the ${[...layout.placed.values()].filter(p => p.node.kind === "term").length} ontology terms they map to`;

  return <section ref={root} className={`og-explorer${full ? " full" : ""}`} aria-label="Ontology graph" onKeyDown={keys}>
    <div className="og-toolbar">
      <div className="om-tabs og-scope" role="tablist" aria-label="Graph view">
        {([["mappings", "Mappings"], ["neighborhood", "Neighborhood"]] as const).map(([id, text]) =>
          <button key={id} type="button" role="tab" aria-selected={scope === id} className={scope === id ? "on" : ""} onClick={() => switchScope(id)}>{text}</button>)}
      </div>
      <div className="og-tools">
        <GraphSearch graph={graph} onPick={id => { select(id); if (scope === "neighborhood") explore(id); else send("center", id); }} />
        <Popover title="Filter the graph" buttonClassName={`om-icon-btn${filtered ? " on" : ""}`} label={<Icon name="filter" size={18} />}>
          {() => <FilterPanel filters={filters} onChange={setFilters} tally={tally} onReset={() => setFilters(defaultFilters())} />}
        </Popover>
        <button type="button" className="om-icon-btn" onClick={() => void toggleFull()} aria-pressed={full} aria-label={full ? "Leave full screen" : "Full screen"} title={full ? "Leave full screen" : "Full screen"}>
          <Icon name={full ? "minimize" : "fit"} size={18} /></button>
      </div>
    </div>

    <div className="og-bench">
      <div className="og-stage">
        <div className="og-caption">
          {scope === "neighborhood" && trail.length > 0 && <button type="button" className="om-icon-btn og-back" onClick={back} aria-label={`Back to ${graph.nodes.get(trail.at(-1)!)?.label ?? "the previous term"}`} title="Back"><Icon name="back" size={16} /></button>}
          <span>{caption}</span>
          {loading && <span className="og-loading"><span className="om-spinner" aria-hidden="true" />Loading the ontology…</span>}
          {!loading && !graph.complete && <span className="og-partial-tag" title={loadError ?? "The backend did not provide the whole ontology"}>Mapped terms only</span>}
        </div>
        {graph.definitions.length === 0 ? <div className="og-blank"><p><strong>No definitions to show.</strong> No definitions were extracted from this document.</p></div>
          : layout.placed.size === 0 ? <div className="og-blank"><p><strong>Nothing matches the filters.</strong></p><button type="button" className="btn" onClick={() => setFilters(defaultFilters())}>Reset the filters</button></div>
            : <Graph2D layout={layout} nodes={graph.nodes} selected={selected} selectedEdge={selectedEdge} highlight={scope === "neighborhood" ? null : highlight} shared={shared}
                labelAll={scope === "neighborhood"} command={command} label={caption}
                onSelect={id => (scope === "neighborhood" && id && id !== focusId ? explore(id) : select(id))} onSelectEdge={selectEdge} onActivate={explore} />}
        {layout.hidden && Object.values(layout.hidden).some(Boolean) && <div className="og-more-bar">
          {Object.entries(layout.hidden).filter(([, n]) => n).map(([group, n]) => <button key={group} type="button" className="btn small"
            onClick={() => setLimits(l => ({ ...l, [group]: (l[group] ?? (group === "broader" ? 4 : group === "narrower" ? 6 : 10)) + n! }))}>
            Show {n} more {GROUP_NAMES[group] ?? "terms"}</button>)}
        </div>}
        <div className="og-zoom" role="group" aria-label="Zoom">
          <button type="button" className="om-icon-btn" onClick={() => send("in")} aria-label="Zoom in" title="Zoom in"><Icon name="plus" size={17} /></button>
          <button type="button" className="om-icon-btn" onClick={() => send("out")} aria-label="Zoom out" title="Zoom out"><Icon name="minus" size={17} /></button>
          <button type="button" className="om-icon-btn" onClick={() => send("fit")} aria-label="Fit to view" title="Fit to view"><Icon name="scan" size={17} /></button>
        </div>
        <Legend />
      </div>
      <GraphInspector graph={graph} selected={selectedNode} edge={edge} onSelect={id => { select(id); if (scope === "mappings") send("center", id); else explore(id); }}
        onSelectEdge={selectEdge} onExplore={explore} onOpenInReview={onOpenInReview} exploring={focusId} />
    </div>
  </section>;
}

const GROUP_NAMES: Record<string, string> = { broader: "broader terms", narrower: "narrower terms", definitions: "definitions", related: "related terms" };

/** A start for the neighbourhood view without a selection: the term most definitions map to, else the first definition. */
function defaultFocus(g: ReturnType<typeof buildGraph>): string | null {
  let best: string | null = null, most = 0;
  for (const n of g.nodes.values()) {
    if (n.kind !== "term") continue;
    const m = mappingEdges(g, n.id).length;
    if (m > most) { most = m; best = n.id; }
  }
  return best ?? g.definitions[0]?.id ?? null;
}

function GraphSearch({ graph, onPick }: { graph: ReturnType<typeof buildGraph>; onPick: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const results = useMemo(() => searchGraph(graph, q), [graph, q]);
  const pick = (id: string) => { onPick(id); setQ(""); setOpen(false); };
  if (!open) return <button type="button" className="om-icon-btn" aria-label="Find a definition or ontology term" title="Find" onClick={() => setOpen(true)}><Icon name="search" size={18} /></button>;
  return <div className="og-search">
    <label className="om-search"><Icon name="search" size={16} /><span className="sr-only">Find a definition or ontology term</span>
      <input type="search" role="combobox" aria-expanded={results.length > 0} aria-controls="og-search-results" aria-autocomplete="list"
        aria-activedescendant={results[active] ? `og-hit-${active}` : undefined} value={q} autoFocus placeholder="Find a definition or term"
        onChange={e => { setQ(e.target.value); setActive(0); }} onBlur={() => setTimeout(() => { if (!q) setOpen(false); }, 120)}
        onKeyDown={e => {
          if (e.key === "Escape") { e.stopPropagation(); setQ(""); setOpen(false); }
          else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setActive(a => (a + (e.key === "ArrowDown" ? 1 : -1) + results.length) % Math.max(1, results.length)); }
          else if (e.key === "Enter" && results[active]) { e.preventDefault(); pick(results[active].id); }
        }} /></label>
    {q.trim() && <ul id="og-search-results" role="listbox" className="og-results" aria-label="Matches">
      {results.length === 0 && <li className="og-noresult">Nothing matches “{q.trim()}”.</li>}
      {results.map((n, i) => <li key={n.id} id={`og-hit-${i}`} role="option" aria-selected={i === active} className={i === active ? "on" : ""}
        onMouseDown={e => { e.preventDefault(); pick(n.id); }} onMouseEnter={() => setActive(i)}>
        {n.kind === "definition" ? <span className={`om-dot lane-${n.lane}`} aria-hidden="true" /> : <Icon name={n.termKind === "class" ? "branch" : "link"} size={14} />}
        <strong>{n.label}</strong><small>{n.kind === "definition" ? `Definition · ${LANE_LABELS[n.lane!]}` : termKindLabel(n.termKind)}</small></li>)}
    </ul>}
  </div>;
}

function FilterPanel({ filters, onChange, tally, onReset }: {
  filters: GraphFilters; onChange: (f: GraphFilters) => void; tally: ReturnType<typeof counts>; onReset: () => void;
}) {
  const flip = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter(x => x !== v) : [...list, v]);
  return <div className="og-filters">
    <fieldset><legend>Definitions</legend>
      {LANE_ORDER.filter(l => tally.lanes[l] > 0).map((l: Lane) => <label key={l}><input type="checkbox" checked={filters.lanes.includes(l)} onChange={() => onChange({ ...filters, lanes: flip(filters.lanes, l) })} />
        <span className={`om-dot lane-${l}`} aria-hidden="true" />{LANE_LABELS[l]}<small>{tally.lanes[l]}</small></label>)}
    </fieldset>
    <fieldset><legend>Mappings</legend>
      {MAPPING_STATES.map((s: MappingState) => <label key={s} title={STATE_HINTS[s]}><input type="checkbox" checked={filters.states.includes(s)} disabled={tally.states[s] === 0}
        onChange={() => onChange({ ...filters, states: flip(filters.states, s) })} /><span className={`og-swatch state-${s}`} aria-hidden="true" />{STATE_LABELS[s]}<small>{tally.states[s]}</small></label>)}
      <label><input type="checkbox" checked={filters.allCandidates} onChange={() => onChange({ ...filters, allCandidates: !filters.allCandidates })} />Every suggestion, not only the best</label>
    </fieldset>
    <fieldset><legend>Relationship</legend>
      {PREDICATES.map((p: Predicate) => <label key={p}><input type="checkbox" checked={filters.predicates.includes(p)} onChange={() => onChange({ ...filters, predicates: flip(filters.predicates, p) })} />{PREDICATE_LABELS[p]}</label>)}
    </fieldset>
    <div className="og-filter-foot"><button type="button" className="btn small" onClick={onReset}>Reset</button></div>
  </div>;
}

function Legend() {
  const [open, setOpen] = useState(true);
  return <div className={`og-legend${open ? "" : " closed"}`}>
    <button type="button" className="og-legend-toggle" aria-expanded={open} onClick={() => setOpen(o => !o)} title={open ? "Hide the legend" : "Show the legend"}>
      <Icon name="info" size={14} />{open ? <span className="sr-only">Legend</span> : "Legend"}</button>
    {open && <ul aria-label="Legend">
      <li><span className="og-key is-def" aria-hidden="true" />Legal definition</li>
      <li><span className="og-key is-term" aria-hidden="true" />Ontology term</li>
      {MAPPING_STATES.map(s => <li key={s}><span className={`og-swatch state-${s}`} aria-hidden="true" />{STATE_LABELS[s]}</li>)}
      <li><span className="og-swatch is-onto" aria-hidden="true" />Ontology relation (→ superclass or owner)</li>
    </ul>}
  </div>;
}
