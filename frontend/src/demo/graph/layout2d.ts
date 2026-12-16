/** Deterministic 2D layouts for the explorer: the same data always gives the same picture, so a reviewer finds a term
 *  where they left it. No physics: columns for the mapping overview, a cross for one node's neighbourhood. */
import { LANE_LABELS, LANE_ORDER, type Lane } from "../ontologyMapping";
import type { GraphEdge, GraphNode, Neighborhood, NeighborItem } from "./graphModel";

export interface Placed { node: GraphNode; x: number; y: number; w: number; h: number }
interface Heading { text: string; x: number; y: number; lane?: Lane }
export interface Layout2D {
  placed: Map<string, Placed>; edges: GraphEdge[]; headings: Heading[];
  bounds: { x: number; y: number; w: number; h: number };
  /** neighbourhood view: how many items of a group are not shown */
  hidden?: Partial<Record<keyof Omit<Neighborhood, "focus">, number>>;
}

const NODE_W = 292, NODE_H = 34, ROW = 44, GAP = 240, HEAD = 40;

/** Mapping overview: legal definitions on the left, grouped by review lane in the review list's order and in document
 *  order inside a lane; the ontology terms they map to on the right, each placed at the mean height of its definitions
 *  (barycentre) so that edges cross as little as possible. */
export function overviewLayout(definitions: GraphNode[], edges: GraphEdge[], nodes: Map<string, GraphNode>): Layout2D {
  const placed = new Map<string, Placed>();
  const headings: Heading[] = [];
  let y = 0;
  const xTerm = NODE_W + GAP;
  for (const lane of LANE_ORDER) {
    const group = definitions.filter(d => d.lane === lane);
    if (!group.length) continue;
    headings.push({ text: `${LANE_LABELS[lane]} · ${group.length}`, x: 0, y, lane });
    y += HEAD;
    for (const d of group) { placed.set(d.id, { node: d, x: 0, y, w: NODE_W, h: NODE_H }); y += ROW; }
    y += ROW / 2;
  }
  const leftHeight = y;
  // terms: barycentre of their visible definitions, then spread so that none overlap
  const sum = new Map<string, { s: number; n: number }>();
  for (const e of edges) {
    const from = placed.get(e.source);
    if (!from) continue;
    const a = sum.get(e.target) ?? { s: 0, n: 0 };
    sum.set(e.target, { s: a.s + from.y + (e.state === "candidate" ? 0.001 : 0), n: a.n + 1 });
  }
  const terms = [...sum.entries()].map(([id, a]) => ({ id, want: a.s / a.n }))
    .sort((a, b) => a.want - b.want || nodes.get(a.id)!.label.localeCompare(nodes.get(b.id)!.label));
  if (terms.length) headings.push({ text: `Ontology terms · ${terms.length}`, x: xTerm, y: 0 });
  let next = HEAD;
  const positions = terms.map(t => { const at = Math.max(t.want, next); next = at + ROW; return at; });
  terms.forEach((t, i) => placed.set(t.id, { node: nodes.get(t.id)!, x: xTerm, y: positions[i], w: NODE_W, h: NODE_H }));
  const height = Math.max(leftHeight, next);
  return { placed, edges: edges.filter(e => placed.has(e.source) && placed.has(e.target)), headings, bounds: { x: -20, y: -12, w: xTerm + NODE_W + 40, h: height + 24 } };
}

/** One node in the middle; broader terms above, narrower below, legal definitions on the left, everything else (the
 *  terms a definition maps to, properties, owners, ranges) on the right. Each group shows at most `limit` items. */
export function neighborhoodLayout(n: Neighborhood, limit: Partial<Record<keyof Omit<Neighborhood, "focus">, number>> = {}): Layout2D {
  const placed = new Map<string, Placed>();
  const edges: GraphEdge[] = [];
  const headings: Heading[] = [];
  const hidden: Layout2D["hidden"] = {};
  const W = NODE_W, H = NODE_H;
  placed.set(n.focus.id, { node: n.focus, x: -W / 2, y: -H / 2, w: W, h: H });
  const take = (key: keyof Omit<Neighborhood, "focus">, fallback: number): NeighborItem[] => {
    const max = limit[key] ?? fallback;
    const items = n[key].filter(i => !placed.has(i.node.id));
    if (items.length > max) hidden[key] = items.length - max;
    return items.slice(0, max);
  };
  const row = (items: NeighborItem[], y: number, title: string) => {
    if (!items.length) return;
    const span = items.length * (W + 24) - 24;
    headings.push({ text: title, x: -span / 2, y: y < 0 ? y - 30 : y + H + 10 });
    items.forEach((it, i) => { placed.set(it.node.id, { node: it.node, x: -span / 2 + i * (W + 24), y, w: W, h: H }); edges.push(it.edge); });
  };
  const column = (items: NeighborItem[], x: number, title: string) => {
    if (!items.length) return;
    const span = items.length * ROW - (ROW - H);
    headings.push({ text: title, x, y: -span / 2 - 30 });
    items.forEach((it, i) => { placed.set(it.node.id, { node: it.node, x, y: -span / 2 + i * ROW, w: W, h: H }); edges.push(it.edge); });
  };
  const broader = take("broader", 4), narrower = take("narrower", 6);
  row(broader, -150, n.focus.termKind === "concept" ? "Broader" : "Superclasses");
  row(narrower, 150, n.focus.termKind === "concept" ? "Narrower" : "Subclasses");
  const side = Math.max(W / 2 + 200, (Math.max(broader.length, narrower.length) * (W + 24)) / 2 - W / 2 + 40);
  column(take("definitions", 10), -side - W, "Legal definitions");
  column(take("related", 10), side, n.focus.kind === "definition" ? "Ontology terms" : "Related terms");
  const xs = [...placed.values()], minX = Math.min(...xs.map(p => p.x)), maxX = Math.max(...xs.map(p => p.x + p.w));
  const minY = Math.min(...xs.map(p => p.y), ...headings.map(h => h.y)) - 20, maxY = Math.max(...xs.map(p => p.y + p.h), ...headings.map(h => h.y + 16)) + 20;
  return { placed, edges, headings, hidden, bounds: { x: minX - 40, y: minY, w: maxX - minX + 80, h: maxY - minY } };
}

/** The transform that fits `bounds` into a viewport of `w` × `h` (never zooming in past 1.25). */
export function fit(bounds: Layout2D["bounds"], w: number, h: number, pad = 24): { k: number; x: number; y: number } {
  const k = Math.max(0.15, Math.min(1.25, (w - pad * 2) / Math.max(1, bounds.w), (h - pad * 2) / Math.max(1, bounds.h)));
  return { k, x: (w - bounds.w * k) / 2 - bounds.x * k, y: Math.max(pad, (h - bounds.h * k) / 2) - bounds.y * k };
}

/** Like `fit`, but never below a readable scale: a picture taller than the viewport starts at its top (or centred on
 *  `at`, a point of the picture) at a scale where labels can be read, and is scrolled from there. */
export function readableFit(bounds: Layout2D["bounds"], w: number, h: number, at?: { x: number; y: number }, min = 0.8, pad = 24): { k: number; x: number; y: number } {
  const whole = fit(bounds, w, h, pad);
  if (whole.k >= min) return whole;
  const k = Math.max(min, Math.min(1.1, (w - pad * 2) / Math.max(1, bounds.w)));
  const x = (w - bounds.w * k) / 2 - bounds.x * k;
  const top = pad - bounds.y * k, bottom = h - pad - (bounds.y + bounds.h) * k;
  const y = at ? Math.min(top, Math.max(bottom, h / 2 - at.y * k)) : top;
  return { k, x, y };
}

/** A label shortened to about `max` characters, at a word boundary when one is near. */
export function shorten(text: string, max = 30): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max - 1);
  const space = text[max - 1] === " " ? cut.length : cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).trimEnd()}…`;
}
