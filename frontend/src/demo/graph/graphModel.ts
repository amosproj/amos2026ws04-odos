/** The graph behind the Ontology Graph Explorer, derived only from what the backend states: the review rows of the
 *  mapping (`MappingView`) and, when the backend offers it, every term of the uploaded ontology. Nothing is inferred:
 *  a mapping edge is a decision or a ranked candidate of the matcher, an ontology edge is a parent, owner or range the
 *  ontology itself declares. Pure functions, no React. */
import {
  LANE_LABELS, LANE_ORDER,
  type Candidate, type Lane, type MappingDecision, type MappingRow, type MappingView, type OntologyInfo, type OntologyTermSummary, type Predicate,
} from "../ontologyMapping";

/** Every term of the ontology, as `GET /ontology-mapping/ontology` returns it. */
export interface OntologyTerms { ontology: OntologyInfo | null; terms: OntologyTermSummary[] }

type NodeKind = "definition" | "term";
export interface GraphNode {
  id: string; kind: NodeKind; label: string;
  /** definition: its review row and lane */
  row?: MappingRow; lane?: Lane;
  /** term: its summary (absent for a stub) and kind (class, property, enum, enum_value, concept) */
  term?: OntologyTermSummary; termKind?: string;
  /** a term known only from a reference of another term (parent or owner), when the whole ontology is not available */
  stub?: boolean;
}

/** How an ontology term relates to another, as the ontology declares it (source → target). */
type OntologyRelation = "parent" | "owner" | "range";
/** approved: confirmed by a person · auto: accepted by the matcher · rejected · candidate: suggested, not decided */
export type MappingState = "approved" | "auto" | "rejected" | "candidate";
export interface GraphEdge {
  id: string; source: string; target: string; type: "mapping" | "ontology";
  relation?: OntologyRelation;
  state?: MappingState; predicate?: Predicate;
  /** the predicate is the matcher's suggestion, not a decision */
  suggested?: boolean;
  /** the matcher's similarity (never a probability); null when there is none (a manual choice) */
  score?: number | null; rank?: number | null;
  decision?: MappingDecision; candidate?: Candidate;
}
export interface OntologyGraph {
  nodes: Map<string, GraphNode>; edges: GraphEdge[];
  /** every edge of a node, in both directions */
  adjacent: Map<string, GraphEdge[]>;
  /** true when the whole ontology was loaded, false when only the terms the mapping refers to are known */
  complete: boolean;
  /** definitions in the order of the document */
  definitions: GraphNode[];
}

export const defId = (id: string) => `d:${id}`;
export const termId = (id: string) => `t:${id}`;
export const MAPPING_STATES: MappingState[] = ["approved", "auto", "candidate", "rejected"];
export const STATE_LABELS: Record<MappingState, string> = { approved: "Approved", auto: "Auto-matched", candidate: "Suggested", rejected: "Rejected" };
export const STATE_HINTS: Record<MappingState, string> = {
  approved: "Confirmed by a person", auto: "Accepted by the matcher, not yet confirmed", candidate: "Suggested by the matcher, not decided", rejected: "Rejected by a person",
};

/** The relation in words, read from the source term: “Subclass of”, “Property of”, “Value of”, “Range”. */
export function relationLabel(edge: GraphEdge, source: GraphNode | undefined): string {
  if (edge.relation === "range") return "Range";
  if (edge.relation === "owner") return source?.termKind === "enum_value" ? "Value of" : "Property of";
  const kind = source?.termKind;
  return kind === "property" ? "Subproperty of" : kind === "concept" ? "Narrower than" : "Subclass of";
}
/** The inverse reading, from the target's side: “Superclass of”, “Has property”, “Has value”, “Range of”. */
export function inverseRelationLabel(edge: GraphEdge, source: GraphNode | undefined): string {
  if (edge.relation === "range") return "Range of";
  if (edge.relation === "owner") return source?.termKind === "enum_value" ? "Has value" : "Has property";
  const kind = source?.termKind;
  return kind === "property" ? "Superproperty of" : kind === "concept" ? "Broader than" : "Superclass of";
}
export const termKindLabel = (kind: string | undefined) => {
  if (!kind) return "Ontology term";
  const k = kind.replace(/_/g, " ");
  return k.charAt(0).toUpperCase() + k.slice(1);
};

export function buildGraph(view: MappingView, ontology: OntologyTerms | null): OntologyGraph {
  const nodes = new Map<string, GraphNode>();
  const edges: GraphEdge[] = [];
  const rows = view.rows ?? [];
  const complete = Boolean(ontology?.terms.length);
  const terms = new Map<string, OntologyTermSummary>();
  for (const t of ontology?.terms ?? []) terms.set(t.id, t);
  // the terms a row refers to are always known, also when the whole ontology is not
  for (const r of rows) for (const t of Object.values(r.terms)) if (!terms.has(t.id)) terms.set(t.id, t);
  for (const t of terms.values()) nodes.set(termId(t.id), { id: termId(t.id), kind: "term", label: t.label, term: t, termKind: t.kind });

  // ontology statements: parents and owners always (a stub stands for a term known only by this reference), a range only
  // when it is a term itself (a datatype such as xsd:string is not)
  const stub = (ref: { id: string; label: string }) => {
    const id = termId(ref.id);
    if (!nodes.has(id)) nodes.set(id, { id, kind: "term", label: ref.label, stub: true });
    return id;
  };
  for (const t of terms.values()) {
    const source = termId(t.id);
    for (const p of t.parents) {
      if (complete && !terms.has(p.id)) continue; // outside the ontology (owl:Thing, an imported vocabulary)
      edges.push({ id: `o:parent:${t.id}->${p.id}`, source, target: stub(p), type: "ontology", relation: "parent" });
    }
    if (t.owner && (!complete || terms.has(t.owner.id))) edges.push({ id: `o:owner:${t.id}->${t.owner.id}`, source, target: stub(t.owner), type: "ontology", relation: "owner" });
    if (t.range && terms.has(t.range.id)) edges.push({ id: `o:range:${t.id}->${t.range.id}`, source, target: termId(t.range.id), type: "ontology", relation: "range" });
  }

  const definitions: GraphNode[] = [];
  for (const r of rows) {
    const id = defId(r.definition.id);
    const node: GraphNode = { id, kind: "definition", label: r.definition.term, row: r, lane: r.lane };
    nodes.set(id, node);
    definitions.push(node);
    const decided = new Set<string>();
    for (const d of r.decisions) {
      if (!d.objectId) continue; // “no fitting term”: a state of the definition, not an edge
      decided.add(d.objectId);
      const target = termId(d.objectId);
      if (!nodes.has(target)) continue; // never draw an edge to a term nobody stated
      const candidate = r.candidates.find(c => c.objectId === d.objectId);
      edges.push({
        id: `m:${r.definition.id}->${d.objectId}`, source: id, target, type: "mapping",
        state: d.status === "rejected" ? "rejected" : d.approval === "automatic" ? "auto" : "approved",
        predicate: d.predicate ?? undefined, suggested: false, score: d.score ?? candidate?.score ?? null, rank: candidate?.rank ?? null, decision: d, candidate,
      });
    }
    for (const c of r.candidates) {
      if (decided.has(c.objectId) || !nodes.has(termId(c.objectId))) continue;
      edges.push({ id: `m:${r.definition.id}->${c.objectId}`, source: id, target: termId(c.objectId), type: "mapping", state: "candidate",
        predicate: c.suggestedPredicate, suggested: true, score: c.score, rank: c.rank, candidate: c });
    }
  }

  const adjacent = new Map<string, GraphEdge[]>();
  for (const n of nodes.keys()) adjacent.set(n, []);
  for (const e of edges) { adjacent.get(e.source)!.push(e); adjacent.get(e.target)!.push(e); }
  return { nodes, edges, adjacent, complete, definitions };
}

export const other = (edge: GraphEdge, id: string) => (edge.source === id ? edge.target : edge.source);
export const mappingEdges = (g: OntologyGraph, id: string) => (g.adjacent.get(id) ?? []).filter(e => e.type === "mapping");
export const ontologyEdges = (g: OntologyGraph, id: string) => (g.adjacent.get(id) ?? []).filter(e => e.type === "ontology");

/** What is shown: definitions by review lane, mapping edges by state and relation, and candidates either all or only
 *  each definition's best open one (the one the review list proposes). */
export interface GraphFilters { lanes: Lane[]; states: MappingState[]; predicates: Predicate[]; allCandidates: boolean }
export const PREDICATES = ["skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "skos:relatedMatch"] as Predicate[];
export const defaultFilters = (): GraphFilters => ({ lanes: [...LANE_ORDER], states: ["approved", "auto", "candidate"], predicates: [...PREDICATES], allCandidates: false });
export const isDefaultFilters = (f: GraphFilters) => {
  const d = defaultFilters();
  return f.allCandidates === d.allCandidates && same(f.lanes, d.lanes) && same(f.states, d.states) && same(f.predicates, d.predicates);
};
const same = <T,>(a: T[], b: T[]) => a.length === b.length && a.every(x => b.includes(x));

/** The mapping edges the filters let through. `everyCandidate` keeps all open candidates (the focus view of one definition). */
export function visibleMappings(g: OntologyGraph, f: GraphFilters, everyCandidate = false): GraphEdge[] {
  const lanes = new Set(f.lanes), states = new Set(f.states), predicates = new Set(f.predicates);
  const best = new Map<string, GraphEdge>();
  if (!f.allCandidates && !everyCandidate) {
    for (const e of g.edges) {
      if (e.type !== "mapping" || e.state !== "candidate") continue;
      const b = best.get(e.source);
      if (!b || (e.rank ?? Infinity) < (b.rank ?? Infinity)) best.set(e.source, e);
    }
  }
  return g.edges.filter(e => {
    if (e.type !== "mapping" || !states.has(e.state!) || (e.predicate && !predicates.has(e.predicate))) return false;
    if (!lanes.has(g.nodes.get(e.source)!.lane!)) return false;
    if (e.state === "candidate" && !f.allCandidates && !everyCandidate) {
      // a definition with an accepted mapping shows no further suggestions in the overview
      if (mappingEdges(g, e.source).some(x => x.state === "approved" || x.state === "auto")) return false;
      return best.get(e.source) === e;
    }
    return true;
  });
}

/** Terms that several definitions reach through the given mapping edges (accepted or suggested): where definitions meet. */
export function sharedTerms(edges: GraphEdge[]): Map<string, number> {
  const by = new Map<string, Set<string>>();
  for (const e of edges) if (e.type === "mapping") (by.get(e.target) ?? by.set(e.target, new Set()).get(e.target)!).add(e.source);
  return new Map([...by].filter(([, s]) => s.size > 1).map(([t, s]) => [t, s.size]));
}

/** Search over definitions (term, aliases, citation) and ontology terms (label, synonyms, CURIE). Prefix matches first. */
export function searchGraph(g: OntologyGraph, query: string, limit = 8): GraphNode[] {
  const q = fold(query.trim());
  if (!q) return [];
  const hits: { n: GraphNode; rank: number }[] = [];
  for (const n of g.nodes.values()) {
    const names = n.kind === "definition"
      ? [n.label, ...(n.row?.definition.aliases ?? []), n.row?.definition.citation ?? ""]
      : [n.label, ...(n.term?.synonyms ?? []), n.term?.curie ?? ""];
    const folded = names.map(fold);
    const rank = folded[0].startsWith(q) ? 0 : folded.some(x => x.startsWith(q)) ? 1 : folded.some(x => x.includes(q)) ? 2 : -1;
    if (rank >= 0) hits.push({ n, rank: rank * 2 + (n.kind === "definition" ? 0 : 1) });
  }
  return hits.sort((a, b) => a.rank - b.rank || a.n.label.localeCompare(b.n.label)).slice(0, limit).map(h => h.n);
}
export const fold = (s: string) => s.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();

/** The immediate neighbourhood of one node, grouped by what the relation means; nothing beyond one step. */
export interface NeighborItem { node: GraphNode; edge: GraphEdge; label: string }
export interface Neighborhood { focus: GraphNode; broader: NeighborItem[]; narrower: NeighborItem[]; definitions: NeighborItem[]; related: NeighborItem[] }
export function neighborhood(g: OntologyGraph, id: string, f: GraphFilters): Neighborhood | null {
  const focus = g.nodes.get(id);
  if (!focus) return null;
  const visible = new Set(visibleMappings(g, f, true).map(e => e.id));
  const out: Neighborhood = { focus, broader: [], narrower: [], definitions: [], related: [] };
  for (const e of g.adjacent.get(id) ?? []) {
    const node = g.nodes.get(other(e, id))!;
    if (e.type === "mapping") {
      if (!visible.has(e.id)) continue;
      const item = { node, edge: e, label: STATE_LABELS[e.state!] };
      (focus.kind === "definition" ? out.related : out.definitions).push(item);
    } else if (e.relation === "parent") {
      if (e.source === id) out.broader.push({ node, edge: e, label: relationLabel(e, focus) });
      else out.narrower.push({ node, edge: e, label: inverseRelationLabel(e, node) });
    } else {
      out.related.push({ node, edge: e, label: e.source === id ? relationLabel(e, focus) : inverseRelationLabel(e, node) });
    }
  }
  const byState = (a: NeighborItem, b: NeighborItem) => MAPPING_STATES.indexOf(a.edge.state!) - MAPPING_STATES.indexOf(b.edge.state!) || (a.edge.rank ?? 99) - (b.edge.rank ?? 99);
  const byLabel = (a: NeighborItem, b: NeighborItem) => a.label.localeCompare(b.label) || a.node.label.localeCompare(b.node.label);
  out.definitions.sort(byState);
  if (focus.kind === "definition") out.related.sort(byState); else out.related.sort(byLabel);
  out.broader.sort(byLabel); out.narrower.sort(byLabel);
  return out;
}

/** The chain of superclasses above a term, nearest first (first parent at each step; stops at a cycle). */
export function ancestry(g: OntologyGraph, id: string, max = 8): GraphNode[] {
  const chain: GraphNode[] = [];
  const seen = new Set([id]);
  let at = id;
  while (chain.length < max) {
    const up = (g.adjacent.get(at) ?? []).find(e => e.relation === "parent" && e.source === at && !seen.has(e.target));
    if (!up) break;
    seen.add(up.target); chain.push(g.nodes.get(up.target)!); at = up.target;
  }
  return chain;
}

/** Counts per lane and per mapping state, for the filter menu. */
export function counts(g: OntologyGraph): { lanes: Record<Lane, number>; states: Record<MappingState, number> } {
  const lanes = Object.fromEntries(LANE_ORDER.map(l => [l, 0])) as Record<Lane, number>;
  const states = Object.fromEntries(MAPPING_STATES.map(s => [s, 0])) as Record<MappingState, number>;
  for (const d of g.definitions) lanes[d.lane!]++;
  for (const e of g.edges) if (e.type === "mapping") states[e.state!]++;
  return { lanes, states };
}
export { LANE_LABELS };
