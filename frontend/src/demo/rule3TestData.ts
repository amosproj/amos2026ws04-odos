// TEST-ONLY: a small, invented Rule JSON 3.0 rule set (backend/schemas/rule-json/3.0/rule.schema.json) for the frontend tests.
// The document, its passages and every value are fictional. Never imported by the application.
import { box, el, modelOf } from "../testing";
import type { DemoResult } from "./fixtures";

export const P1 = "doc/c-1/p-1"; // stairs: clear width
export const P2 = "doc/c-1/p-2"; // riser formula
export const P3 = "doc/c-1/p-3"; // exception for existing stairs
export const P4 = "doc/c-2/p-1"; // derogation
export const P5 = "doc/c-2/p-2"; // test report and notification
export const P6 = "doc/c-2/p-3"; // usage class table

export const model3 = modelOf([
  el("doc", "document", null, ["doc/c-1", "doc/c-2"], { region: "document" }),
  el("doc/c-1", "clause", "doc", [P1, P2, P3], { marker: "1", title: "Treppen", pages: [1] }),
  el(P1, "text", "doc/c-1", [], { original_text: "Treppen müssen eine lichte Breite von mindestens 1000 mm haben.", pages: [1], provenance: [box(1, 60, 680, 500, 668)] }),
  el(P2, "text", "doc/c-1", [], { original_text: "Für Steigung h und Auftritt g gilt 2h + g zwischen 590 mm und 650 mm.", pages: [1], provenance: [box(1, 60, 640, 500, 628)] }),
  el(P3, "text", "doc/c-1", [], { original_text: "Dies gilt nicht für bestehende Treppen, es sei denn, sie werden umgebaut.", pages: [2], provenance: [box(2, 60, 680, 500, 668)] }),
  el("doc/c-2", "clause", "doc", [P4, P5, P6], { marker: "2", title: "Nachweise", pages: [2] }),
  el(P4, "text", "doc/c-2", [], { original_text: "Für Nebentreppen genügen 800 mm.", pages: [2], provenance: [box(2, 60, 640, 500, 628)] }),
  el(P5, "text", "doc/c-2", [], { original_text: "Ein Prüfbericht ist vorzulegen; Mängel sind binnen 14 Tagen zu melden.", pages: [3], provenance: [box(3, 60, 680, 500, 668)] }),
  el(P6, "text", "doc/c-2", [], { original_text: "Die Mindestbreite richtet sich nach der Nutzungsklasse.", pages: [3], provenance: [box(3, 60, 640, 500, 628)] }),
], { source: { num_pages: 3 } });

const q = (value: number, unit = "mm") => ({ value, unit });

export const R_WIDTH = {
  id: "r-1.1", type: "requirement", modality: "must", subject: "stair", title: "Lichte Breite von Treppen",
  text: "Treppen müssen eine lichte Breite von mindestens 1000 mm haben.",
  require: { op: ">=", args: [{ fact: "stair.clear_width" }, q(1000)] },
  exceptions: [{
    id: "existing", when: { fact: "stair.existing" }, effect: "not_applicable", src: P3, text: "Bestehende Treppen",
    exceptions: [{ when: { fact: "stair.rebuilt" }, text: "es sei denn, sie werden umgebaut" }],
  }],
  src: [P1],
  review: { status: "draft", origin: "llm" },
};

export const R_FORMULA = {
  id: "r-1.2", type: "requirement", modality: "must", subject: "stair",
  text: "Für Steigung und Auftritt gilt 2h + g zwischen 590 mm und 650 mm.",
  require: { op: "between", bounds: "[]", args: [q(590), { op: "+", args: [{ op: "*", args: [2, { fact: "stair.riser" }] }, { fact: "stair.tread" }] }, q(650)] },
  src: [P2],
  review: { status: "draft", origin: "llm", ambiguities: [{ about: "cardinality", text: "„zwischen“: einschließlich der Grenzen?" }] },
};

export const D_SIDE = {
  id: "d-2.1", type: "derogation", subject: "stair", text: "Für Nebentreppen genügen 800 mm.",
  target: { rule: "r-1.1" }, effect: "replace",
  when: { op: "==", args: [{ fact: "stair.kind" }, "Nebentreppe"] },
  require: { op: ">=", args: [{ fact: "stair.clear_width" }, q(800)] },
  src: [P4],
  review: { status: "draft", origin: "llm" },
};

export const R_EVIDENCE = {
  id: "r-2.2", type: "requirement", modality: "must", subject: "stair", actor: "Bauherr",
  text: "Ein Prüfbericht ist vorzulegen; Mängel sind binnen 14 Tagen zu melden.",
  require: { op: "and", args: [
    { evidence: "Prüfbericht", id: "report", states: ["Lichte Breite", "Steigungsverhältnis"], by: "Prüfstelle", assess: true },
    { action: "Mängel melden", id: "notify", by: "Bauherr", to: "Bauaufsicht", within: "P14D", from: "Feststellung des Mangels" },
    { judgement: "Ist die Treppe sicher begehbar?", id: "safe" },
    { unresolved: "in angemessener Form", reason: "kein messbares Kriterium", id: "form" },
  ] },
  references: [{ citation: "Abschnitt 1.1", rule: "r-1.1", relationship: "depends_on" }],
  src: [P5],
  review: { status: "draft", origin: "migrated" },
};

export const R_TABLE = {
  id: "r-2.3", type: "requirement", modality: "should", subject: "stair",
  text: "Die Mindestbreite richtet sich nach der Nutzungsklasse.",
  when: { op: "or", args: [{ op: "in", args: [{ fact: "stair.usage_class" }, ["T1", "T2"]] }, { rule: "r-1.1", is: "applicable" }] },
  require: { op: ">=", args: [{ fact: "stair.clear_width" }, { lookup: { fact: "stair.usage_class" }, table: { T1: 1000, T2: 1200 }, unit: "mm" }] },
  src: [P6],
  review: { status: "draft", origin: "handwritten" },
};

export const RULESET3 = {
  schemaVersion: "3.0",
  document: { id: "treppen-spec", title: "Fiktive Treppenspezifikation", language: "de", type: "technical_standard" },
  entities: { stair: { label: "Treppe" } },
  facts: {
    "stair.clear_width": { label: "Lichte Breite", type: "quantity", unit: "mm" },
    "stair.riser": { label: "Steigung", symbol: "h", type: "quantity", unit: "mm" },
    "stair.tread": { label: "Auftritt", symbol: "g", type: "quantity", unit: "mm" },
    "stair.existing": { label: "Bestehende Treppe", type: "boolean" },
    "stair.rebuilt": { label: "Umgebaut", type: "boolean" },
    "stair.kind": { label: "Treppenart", type: "text" },
    "stair.usage_class": { label: "Nutzungsklasse", type: "enum", values: ["T1", "T2"] },
  },
  rules: [R_WIDTH, R_FORMULA, D_SIDE, R_EVIDENCE, R_TABLE],
  _generation: { generatedAt: "2026-12-01T10:00:00+00:00", ruleJsonVersion: "3.0", promptVersion: "9", counts: { proposed: 6, accepted: 5 },
                 rulesRejected: [{ id: "r-9", reasons: ["rules/0/require: not valid"] }] },
};

export const demoResult3 = (ruleJson: unknown = RULESET3): DemoResult => ({
  title: "Fiktive Treppenspezifikation",
  filename: "treppen.pdf",
  model: model3,
  json: "{}\n",
  download: { href: "/api/jobs/j3/files/document.json?download=true", name: "x.legal.json" },
  live: { jobId: "j3", persistent: true, legal: { title: "Fiktive Treppenspezifikation", frontMatter: [], tableOfContents: [], structure: [] } as never, ruleJson,
          ruleDownload: { href: "/api/jobs/j3/files/rules.json?download=true", name: "x.rules.json" } },
});
