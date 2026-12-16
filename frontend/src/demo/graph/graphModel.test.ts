import { describe, expect, it } from "vitest";
import type { MappingView, OntologyTermSummary } from "../ontologyMapping";
import {
  ancestry, buildGraph, counts, defId, defaultFilters, isDefaultFilters, neighborhood, relationLabel, searchGraph, sharedTerms, termId,
  visibleMappings, type OntologyTerms,
} from "./graphModel";
import { fit, neighborhoodLayout, overviewLayout, shorten } from "./layout2d";
import fixture from "./graphTestData.json";

// real backend output: the invented robot law through the real extractor and matcher, against the committed robot ontology
const view = fixture.view as unknown as MappingView;
const ontology = fixture.ontology as unknown as OntologyTerms;
const rowOf = (term: string) => view.rows!.find(r => r.definition.term === term)!;
const termOf = (local: string) => ontology.terms.find(t => t.id.endsWith(`#${local}`))!;

describe("the graph holds only what the backend states", () => {
  const g = buildGraph(view, ontology);
  it("has a node per definition and per ontology term, and nothing else", () => {
    expect(g.complete).toBe(true);
    expect(g.definitions.map(d => d.label)).toEqual(view.rows!.map(r => r.definition.term));
    expect([...g.nodes.values()].filter(n => n.kind === "term")).toHaveLength(ontology.terms.length);
    expect([...g.nodes.values()].some(n => n.stub)).toBe(false);
  });
  it("draws one mapping edge per decision and per open candidate, with the backend's predicate and score", () => {
    for (const r of view.rows!) {
      const edges = g.edges.filter(e => e.source === defId(r.definition.id));
      const objects = new Set([...r.candidates.map(c => c.objectId), ...r.decisions.flatMap(d => (d.objectId ? [d.objectId] : []))]);
      expect(edges.map(e => e.target).sort()).toEqual([...objects].map(termId).sort());
      for (const c of r.candidates) {
        const e = edges.find(x => x.target === termId(c.objectId))!;
        expect(e.score).toBe(c.score);
        if (e.state === "candidate") expect([e.predicate, e.suggested, e.rank]).toEqual([c.suggestedPredicate, true, c.rank]);
      }
      for (const d of r.decisions.filter(x => x.objectId)) {
        const e = edges.find(x => x.target === termId(d.objectId!))!;
        expect(e.predicate).toBe(d.predicate);
        expect(e.state).toBe(d.status === "rejected" ? "rejected" : d.approval === "human" ? "approved" : "auto");
      }
    }
  });
  it("keeps “no fitting term” a state of the definition, not an edge", () => {
    const r = view.rows!.find(x => x.lane === "unmappable")!;
    expect(g.adjacent.get(defId(r.definition.id))).toEqual([]);
  });
  it("takes parents, owners and ranges from the ontology, and ranges only when they are terms", () => {
    const parents = ontology.terms.flatMap(t => t.parents.filter(p => ontology.terms.some(x => x.id === p.id)));
    expect(g.edges.filter(e => e.relation === "parent")).toHaveLength(parents.length);
    expect(g.edges.filter(e => e.relation === "owner")).toHaveLength(ontology.terms.filter(t => t.owner).length);
    const ranges = g.edges.filter(e => e.relation === "range");
    expect(ranges.length).toBeLessThan(ontology.terms.filter(t => t.range).length); // datatypes (xsd:…) are not nodes
    for (const e of ranges) expect(g.nodes.get(e.target)!.term).toBeTruthy();
  });
  it("names ontology relations from the source term", () => {
    const owner = g.edges.find(e => e.relation === "owner" && g.nodes.get(e.source)!.termKind === "property")!;
    expect(relationLabel(owner, g.nodes.get(owner.source))).toBe("Property of");
    const value = g.edges.find(e => e.relation === "owner" && g.nodes.get(e.source)!.termKind === "enum_value")!;
    expect(relationLabel(value, g.nodes.get(value.source))).toBe("Value of");
    const parent = g.edges.find(e => e.relation === "parent")!;
    expect(relationLabel(parent, g.nodes.get(parent.source))).toBe("Subclass of");
  });
  it("counts lanes and mapping states as the review does", () => {
    const c = counts(g);
    for (const lane of ["auto", "approved", "review", "unmatched", "unmappable"] as const) expect(c.lanes[lane]).toBe(view.rows!.filter(r => r.lane === lane).length);
    expect(c.states.rejected).toBe(1);
  });
});

describe("without the whole ontology", () => {
  it("falls back to the terms the mapping refers to, and marks their parents and owners as references", () => {
    const g = buildGraph(view, null);
    expect(g.complete).toBe(false);
    const referred = new Set(view.rows!.flatMap(r => Object.keys(r.terms)));
    const terms = [...g.nodes.values()].filter(n => n.kind === "term");
    expect(terms.filter(n => !n.stub).map(n => n.id).sort()).toEqual([...referred].map(termId).sort());
    for (const s of terms.filter(n => n.stub)) expect(g.edges.some(e => e.target === s.id && e.type === "ontology")).toBe(true);
    expect(g.edges.filter(e => e.type === "mapping")).toHaveLength(buildGraph(view, ontology).edges.filter(e => e.type === "mapping").length);
  });
  it("handles an empty mapping and an empty ontology", () => {
    const g = buildGraph({ ontology: null, rows: [] }, { ontology: null, terms: [] });
    expect(g.nodes.size).toBe(0);
    expect(visibleMappings(g, defaultFilters())).toEqual([]);
    expect(overviewLayout([], [], g.nodes).placed.size).toBe(0);
  });
});

describe("filters, overview and search", () => {
  const g = buildGraph(view, ontology);
  it("shows accepted mappings and each open definition's best suggestion by default", () => {
    const edges = visibleMappings(g, defaultFilters());
    for (const d of g.definitions) {
      const mine = edges.filter(e => e.source === d.id);
      if (d.lane === "auto" || d.lane === "approved") expect(mine.every(e => e.state === "auto" || e.state === "approved")).toBe(true);
      else if (d.lane === "review") expect(mine).toHaveLength(1);
      else expect(mine).toEqual([]);
    }
    expect(edges.some(e => e.state === "rejected")).toBe(false);
    expect(isDefaultFilters(defaultFilters())).toBe(true);
  });
  it("shows every suggestion, rejections and only chosen relations on request", () => {
    const all = visibleMappings(g, { ...defaultFilters(), allCandidates: true, states: ["approved", "auto", "candidate", "rejected"] });
    expect(all).toHaveLength(g.edges.filter(e => e.type === "mapping").length);
    const related = visibleMappings(g, { ...defaultFilters(), allCandidates: true, predicates: ["skos:relatedMatch"] });
    expect(related.every(e => e.predicate === "skos:relatedMatch")).toBe(true);
    expect(visibleMappings(g, { ...defaultFilters(), lanes: ["auto"] }).every(e => g.nodes.get(e.source)!.lane === "auto")).toBe(true);
  });
  it("finds where several definitions meet one term", () => {
    const shared = sharedTerms(visibleMappings(g, { ...defaultFilters(), allCandidates: true }));
    expect(shared.get(termId(termOf("SafeguardingDevice").id))).toBe(2); // “guard” and “protective device”
  });
  it("searches definitions and ontology terms, prefix matches and definitions first", () => {
    expect(searchGraph(g, "guard")[0]).toMatchObject({ kind: "definition", label: "guard" });
    expect(searchGraph(g, "teach")[0]).toMatchObject({ kind: "definition", label: "teach pendant" });
    expect(searchGraph(g, "TeachPendant")[0]).toMatchObject({ kind: "term" });
    expect(searchGraph(g, "  ")).toEqual([]);
    expect(searchGraph(g, "zzzz")).toEqual([]);
  });
});

describe("neighbourhoods", () => {
  const g = buildGraph(view, ontology);
  it("groups a term's neighbours by meaning", () => {
    const cell = termId(termOf("RobotCell").id);
    const n = neighborhood(g, cell, defaultFilters())!;
    expect(n.definitions.map(i => i.node.label)).toEqual(expect.arrayContaining(["robot cell", "partly completed machinery"]));
    expect(n.related.some(i => i.label === "Has property")).toBe(true);
    expect(neighborhood(g, "t:nothing", defaultFilters())).toBeNull();
  });
  it("lists every candidate of a focused definition, best first", () => {
    const r = rowOf("manufacturer");
    const n = neighborhood(g, defId(r.definition.id), { ...defaultFilters(), states: ["approved", "auto", "candidate", "rejected"] })!;
    expect(n.related).toHaveLength(r.candidates.length);
    expect(n.related.at(-1)!.edge.state).toBe("rejected"); // open suggestions by rank, a rejection last
    expect(n.related.slice(0, -1).map(i => i.edge.rank)).toEqual([...n.related.slice(0, -1).map(i => i.edge.rank)].sort());
  });
  it("follows superclasses", () => {
    const child = ontology.terms.find(t => t.kind === "class" && t.parents.length)!;
    expect(ancestry(g, termId(child.id))[0].term!.id).toBe(child.parents[0].id);
  });
});

describe("2D layouts", () => {
  const g = buildGraph(view, ontology);
  it("puts definitions left by lane and terms right without overlaps", () => {
    const edges = visibleMappings(g, defaultFilters());
    const l = overviewLayout(g.definitions, edges, g.nodes);
    const left = [...l.placed.values()].filter(p => p.node.kind === "definition"), right = [...l.placed.values()].filter(p => p.node.kind === "term");
    expect(left).toHaveLength(g.definitions.length);
    expect(new Set(right.map(p => p.node.id))).toEqual(new Set(edges.map(e => e.target)));
    for (const col of [left, right]) {
      const ys = col.map(p => p.y).sort((a, b) => a - b);
      for (let i = 1; i < ys.length; i++) expect(ys[i] - ys[i - 1]).toBeGreaterThanOrEqual(col[0].h);
    }
    expect(l.headings[0].text).toMatch(/^Needs review · \d+$/);
    // the same data gives the same picture
    expect([...overviewLayout(g.definitions, edges, g.nodes).placed.values()].map(p => [p.node.id, p.y])).toEqual([...l.placed.values()].map(p => [p.node.id, p.y]));
  });
  it("lays out a neighbourhood around its focus and says what it leaves out", () => {
    const cell = termId(termOf("RobotCell").id);
    const n = neighborhood(g, cell, defaultFilters())!;
    const l = neighborhoodLayout(n, { related: 3 });
    expect(l.placed.get(cell)).toMatchObject({ x: expect.any(Number) });
    expect(l.hidden!.related).toBe(n.related.length - 3);
    const boxes = [...l.placed.values()];
    for (const a of boxes) for (const b of boxes) if (a !== b) expect(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y).toBe(true);
  });
  it("fits and shortens", () => {
    const t = fit({ x: 0, y: 0, w: 1000, h: 500 }, 500, 500, 0);
    expect(t.k).toBe(0.5);
    expect(shorten("short")).toBe("short");
    expect(shorten("a fairly long legal definition term that goes on", 20)).toBe("a fairly long legal…");
  });
});

describe("a large ontology", () => {
  it("builds, filters and lays out 5,000 terms quickly", () => {
    const terms: OntologyTermSummary[] = Array.from({ length: 5000 }, (_, i) => ({
      id: `x:T${i}`, iri: `https://example.invalid/T${i}`, curie: `x:T${i}`, kind: i % 3 ? "property" : "class", label: `Term ${i}`, description: null, synonyms: [],
      parents: i % 3 === 0 && i > 2 ? [{ id: `x:T${i - 3}`, label: `Term ${i - 3}` }] : [], owner: i % 3 ? { id: `x:T${i - (i % 3)}`, label: "" } : null, range: null, sourceKey: null,
    }));
    const rows = Array.from({ length: 300 }, (_, i) => ({
      ...view.rows![2], definition: { ...view.rows![2].definition, id: `def-${i}`, term: `Definition ${i}` }, decisions: [], lane: "review" as const,
      candidates: [{ objectId: `x:T${(i * 7) % 5000}`, rank: 1, score: 0.8, suggestedPredicate: "skos:closeMatch" as const, evidence: [] }], terms: {},
    }));
    const started = performance.now();
    const g = buildGraph({ ...view, rows }, { ontology: null, terms });
    const edges = visibleMappings(g, defaultFilters());
    overviewLayout(g.definitions, edges, g.nodes);
    searchGraph(g, "term 49");
    expect(edges).toHaveLength(300);
    expect(performance.now() - started).toBeLessThan(1500);
  });
});
