import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Icon, type IconName } from "../../components/Icon";
import { LANE_LABELS, PREDICATE_LABELS } from "../ontologyMapping";
import { relationLabel, termKindLabel, type GraphEdge, type GraphNode } from "./graphModel";
import { fit, readableFit, shorten, type Layout2D, type Placed } from "./layout2d";

export type ViewCommand = { kind: "fit" | "in" | "out" | "center"; id?: string; seq: number };
type Transform = { k: number; x: number; y: number };

const KIND_ICON: Record<string, IconName> = { class: "branch", property: "link", enum: "list", enum_value: "check", concept: "book" };
const reducedMotion = () => typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);

/** The accessible name of a node: what it is, its state and how many connections it has. */
function nodeName(n: GraphNode, mappings: number, shared?: number): string {
  if (n.kind === "definition") return `Legal definition ${n.label}, ${LANE_LABELS[n.lane!]}${mappings ? `, ${mappings} mapping${mappings === 1 ? "" : "s"} shown` : ""}`;
  return `Ontology term ${n.label}, ${termKindLabel(n.termKind).toLowerCase()}${shared ? `, ${shared} definitions connect here` : ""}`;
}
/** What an edge says, in words. */
function edgeText(e: GraphEdge, nodes: Map<string, GraphNode>): string {
  if (e.type === "ontology") return relationLabel(e, nodes.get(e.source));
  return `${e.predicate ? PREDICATE_LABELS[e.predicate] : "No relation"}${e.state === "candidate" ? " (suggested)" : e.state === "rejected" ? " (rejected)" : ""}`;
}

/** Where an edge leaves one box and enters the other: the facing sides, as a smooth curve. `at` is where along the
 *  curve its label sits (0: at `a`, 1: at `b`): away from a selected node, so that the labels of its edges fan out. */
function route(a: Placed, b: Placed, at = 0.5): { d: string; mx: number; my: number } {
  const acx = a.x + a.w / 2, acy = a.y + a.h / 2, bcx = b.x + b.w / 2, bcy = b.y + b.h / 2;
  const vertical = Math.abs(bcy - acy) > 60 && Math.abs(bcx - acx) < (a.w + b.w) / 2 + 40;
  let p: number[];
  if (vertical) {
    const [y1, y2] = bcy > acy ? [a.y + a.h, b.y] : [a.y, b.y + b.h];
    const c = (y2 - y1) / 2;
    p = [acx, y1, acx, y1 + c, bcx, y2 - c, bcx, y2];
  } else {
    const [x1, x2] = bcx > acx ? [a.x + a.w, b.x] : [a.x, b.x + b.w];
    const c = (x2 - x1) / 2;
    p = [x1, acy, x1 + c, acy, x2 - c, bcy, x2, bcy];
  }
  const u = 1 - at, w = [u * u * u, 3 * u * u * at, 3 * u * at * at, at * at * at];
  return { d: `M${p[0]},${p[1]} C${p[2]},${p[3]} ${p[4]},${p[5]} ${p[6]},${p[7]}`, mx: w[0] * p[0] + w[1] * p[2] + w[2] * p[4] + w[3] * p[6], my: w[0] * p[1] + w[1] * p[3] + w[2] * p[5] + w[3] * p[7] };
}

export function Graph2D({ layout, nodes, selected, selectedEdge, highlight, shared, labelAll, command, onSelect, onSelectEdge, onActivate, label }: {
  layout: Layout2D; nodes: Map<string, GraphNode>;
  selected: string | null; selectedEdge: string | null;
  /** nodes to keep bright while something is selected (null: nothing is dimmed) */
  highlight: Set<string> | null;
  shared: Map<string, number>;
  /** show every edge's relation (the neighbourhood view has few edges) */
  labelAll: boolean;
  command: ViewCommand | null;
  onSelect: (id: string | null) => void; onSelectEdge: (id: string) => void; onActivate: (id: string) => void;
  label: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 800, h: 560 });
  const [t, setT] = useState<Transform>({ k: 1, x: 0, y: 0 });
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const tRef = useRef(t); tRef.current = t;
  const anim = useRef(0);
  const drag = useRef<{ x: number; y: number; tx: number; ty: number; moved: boolean } | null>(null);

  const animate = useCallback((to: Transform) => {
    cancelAnimationFrame(anim.current);
    if (reducedMotion()) { setT(to); return; }
    const from = tRef.current, start = performance.now();
    const step = (now: number) => {
      const p = Math.min(1, (now - start) / 260), e = 1 - Math.pow(1 - p, 3);
      setT({ k: from.k + (to.k - from.k) * e, x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e });
      if (p < 1) anim.current = requestAnimationFrame(step);
    };
    anim.current = requestAnimationFrame(step);
  }, []);
  useEffect(() => () => cancelAnimationFrame(anim.current), []);

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const measure = () => { const r = el.getBoundingClientRect(); if (r.width > 0 && r.height > 0) setSize({ w: r.width, h: r.height }); };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // a new picture (another view, other filters) starts fitted, at a readable scale, with the selection in view
  const selectedRef = useRef(selected); selectedRef.current = selected;
  useLayoutEffect(() => {
    const p = selectedRef.current ? layout.placed.get(selectedRef.current) : undefined;
    setT(readableFit(layout.bounds, size.w, size.h, p && { x: p.x + p.w / 2, y: p.y + p.h / 2 }));
  }, [layout, size.w, size.h]);

  const zoomAt = useCallback((factor: number, cx: number, cy: number, smooth = false) => {
    const c = tRef.current, k = Math.max(0.15, Math.min(3, c.k * factor));
    const next = { k, x: cx - ((cx - c.x) * k) / c.k, y: cy - ((cy - c.y) * k) / c.k };
    if (smooth) animate(next); else setT(next);
  }, [animate]);

  useEffect(() => {
    if (!command) return;
    if (command.kind === "fit") animate(fit(layout.bounds, size.w, size.h));
    else if (command.kind === "in" || command.kind === "out") zoomAt(command.kind === "in" ? 1.3 : 1 / 1.3, size.w / 2, size.h / 2, true);
    else if (command.kind === "center" && command.id) {
      const p = layout.placed.get(command.id);
      if (!p) return;
      const k = Math.max(tRef.current.k, 0.9);
      animate({ k, x: size.w / 2 - (p.x + p.w / 2) * k, y: size.h / 2 - (p.y + p.h / 2) * k });
    }
  }, [command]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    // scrolling moves the picture like a page; with Ctrl or ⌘ (and a trackpad pinch, which arrives as Ctrl+wheel) it zooms
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const line = e.deltaMode === 1 ? 16 : 1;
      if (e.ctrlKey || e.metaKey) {
        const r = el.getBoundingClientRect();
        zoomAt(Math.exp(-e.deltaY * line * 0.006), e.clientX - r.left, e.clientY - r.top);
        return;
      }
      cancelAnimationFrame(anim.current);
      const c = tRef.current;
      setT({ ...c, x: c.x - (e.shiftKey ? e.deltaY : e.deltaX) * line, y: c.y - (e.shiftKey ? 0 : e.deltaY) * line });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [zoomAt]);

  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as Element).closest(".og-node, .og-edge-hit")) return;
    drag.current = { x: e.clientX, y: e.clientY, tx: tRef.current.x, ty: tRef.current.y, moved: false };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 4) return;
    d.moved = true;
    cancelAnimationFrame(anim.current);
    setT({ ...tRef.current, x: d.tx + dx, y: d.ty + dy });
  };
  const up = () => {
    const d = drag.current;
    drag.current = null;
    if (d && !d.moved) onSelect(null); // a click on the empty canvas clears the selection
  };
  const keys = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as Element).closest("input")) return;
    const pan = 60;
    if (e.key === "+" || e.key === "=") zoomAt(1.25, size.w / 2, size.h / 2, true);
    else if (e.key === "-") zoomAt(0.8, size.w / 2, size.h / 2, true);
    else if (e.key === "0") animate(fit(layout.bounds, size.w, size.h));
    else if (e.key.startsWith("Arrow") && e.target === e.currentTarget) {
      const c = tRef.current;
      setT({ ...c, x: c.x + (e.key === "ArrowLeft" ? pan : e.key === "ArrowRight" ? -pan : 0), y: c.y + (e.key === "ArrowUp" ? pan : e.key === "ArrowDown" ? -pan : 0) });
    } else return;
    e.preventDefault();
  };

  const placed = [...layout.placed.values()];
  const incident = new Set(selected ? layout.edges.filter(e => e.source === selected || e.target === selected).map(e => e.id) : []);
  const mappingCount = (id: string) => layout.edges.filter(e => e.type === "mapping" && (e.source === id || e.target === id)).length;
  const lit = (id: string) => !highlight || highlight.has(id);
  const edgeLit = (e: GraphEdge) => !highlight || (incident.has(e.id) || e.id === selectedEdge);
  const showLabel = (e: GraphEdge) => labelAll || incident.has(e.id) || e.id === selectedEdge || e.id === hoverEdge;

  return <div ref={host} className="og-canvas" tabIndex={0} role="application" aria-roledescription="graph" aria-label={`${label}. Drag or scroll to move, Ctrl and scroll or plus and minus to zoom, 0 to fit.`}
    onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={() => { drag.current = null; }} onKeyDown={keys}>
    <svg width="100%" height="100%" className="og-svg">
      <defs>
        <marker id="og-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" className="og-arrowhead" /></marker>
      </defs>
      <g transform={`translate(${t.x},${t.y}) scale(${t.k})`}>
        {layout.headings.map(h => <text key={`${h.text}${h.x}${h.y}`} x={h.x} y={h.y + 16} className={`og-heading${h.lane ? ` lane-${h.lane}` : ""}`}>{h.text}</text>)}
        <g className="og-edges">
          {layout.edges.map(e => {
            const a = layout.placed.get(e.source)!, b = layout.placed.get(e.target)!;
            const r = route(a, b, e.target === selected ? 0.3 : e.source === selected ? 0.7 : 0.5);
            const cls = e.type === "mapping" ? `og-edge is-map state-${e.state}` : `og-edge is-onto rel-${e.relation}`;
            return <g key={e.id} className={`${cls}${edgeLit(e) ? "" : " dim"}${e.id === selectedEdge ? " on" : ""}`}>
              <path d={r.d} className="og-edge-line" markerEnd={e.type === "ontology" ? "url(#og-arrow)" : undefined} />
              <path d={r.d} className="og-edge-hit" role="button" tabIndex={-1} aria-label={`${nodes.get(e.source)?.label} – ${edgeText(e, nodes)} – ${nodes.get(e.target)?.label}`}
                onClick={ev => { ev.stopPropagation(); onSelectEdge(e.id); }} onPointerEnter={() => setHoverEdge(e.id)} onPointerLeave={() => setHoverEdge(h => (h === e.id ? null : h))} />
              {showLabel(e) && <EdgeLabel x={r.mx} y={r.my} text={edgeText(e, nodes)} tone={e.type === "mapping" ? e.state! : "onto"} />}
            </g>;
          })}
        </g>
        <g className="og-nodes">
          {placed.map(p => <Node key={p.node.id} p={p} on={p.node.id === selected} dim={!lit(p.node.id)} shared={shared.get(p.node.id)}
            name={nodeName(p.node, mappingCount(p.node.id), shared.get(p.node.id))} onSelect={onSelect} onActivate={onActivate} />)}
        </g>
      </g>
    </svg>
  </div>;
}

function EdgeLabel({ x, y, text, tone }: { x: number; y: number; text: string; tone: string }) {
  const w = Math.max(40, text.length * 6.4 + 16);
  return <g className={`og-edge-label tone-${tone}`} transform={`translate(${x - w / 2},${y - 11})`} aria-hidden="true">
    <rect width={w} height={22} rx={11} /><text x={w / 2} y={15} textAnchor="middle">{text}</text></g>;
}

function Node({ p, on, dim, shared, name, onSelect, onActivate }: {
  p: Placed; on: boolean; dim: boolean; shared?: number; name: string; onSelect: (id: string) => void; onActivate: (id: string) => void;
}) {
  const n = p.node;
  const def = n.kind === "definition";
  const cls = def ? `og-node is-def lane-${n.lane}` : `og-node is-term kind-${n.termKind ?? "stub"}${n.stub ? " is-stub" : ""}`;
  const text = shorten(n.label, Math.floor((p.w - (shared ? 70 : 42)) / 7.1));
  return <g className={`${cls}${on ? " on" : ""}${dim ? " dim" : ""}`} transform={`translate(${p.x},${p.y})`} role="button" tabIndex={0} aria-pressed={on} aria-label={name}
    onClick={e => { e.stopPropagation(); onSelect(n.id); }} onDoubleClick={e => { e.stopPropagation(); onActivate(n.id); }}
    onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); if (on || e.key === " ") onActivate(n.id); else onSelect(n.id); } }}>
    <title>{n.label}</title>
    <rect className="og-box" width={p.w} height={p.h} rx={def ? p.h / 2 : 9} />
    {def ? <circle className="og-lane-dot" cx={17} cy={p.h / 2} r={4.5} />
      : <g transform={`translate(10,${p.h / 2 - 7})`} className="og-kind"><Icon name={KIND_ICON[n.termKind ?? ""] ?? "info"} size={14} /></g>}
    <text className="og-label" x={30} y={p.h / 2 + 4.5}>{text}</text>
    {shared && <g className="og-shared" transform={`translate(${p.w - 30},${p.h / 2 - 10})`}><rect width={22} height={20} rx={10} /><text x={11} y={14} textAnchor="middle">{shared}</text></g>}
  </g>;
}
