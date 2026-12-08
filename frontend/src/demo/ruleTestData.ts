// TEST-ONLY fixtures for the Rule Extraction tests: a Rule JSON 3.0 rule set (backend/schemas/rule-json/3.0/rule.schema.json) as
// the backend's `rules.json`, and RuleExtraction statuses. Never imported by the application: the page shows only what the
// backend returns, and these values must not be mistaken for an extraction result. The law and every value are fictional.
import { box, el, modelOf } from "../testing";
import type { DemoResult } from "./fixtures";
import type { RuleExtractionStatus } from "./live";

export const ABS1 = "doc/par-1/abs-1";
export const ABS2 = "doc/par-1/abs-2";

export const model = modelOf([
  el("doc", "document", null, ["doc/par-1"], { region: "document" }),
  el("doc/par-1", "paragraph", "doc", [ABS1, ABS2], { marker: "§ 1", title: "Türen", pages: [1] }),
  el(ABS1, "absatz", "doc/par-1", [], { marker: "(1)", original_text: "(1) Türen müssen mindestens 0,90 m breit sein.", pages: [3], provenance: [box(3, 60, 680, 500, 668)] }),
  el(ABS2, "absatz", "doc/par-1", [], { marker: "(2)", original_text: "(2) Brandabschnitte sind zu begrenzen.", pages: [4], provenance: [box(4, 60, 680, 500, 668)] }),
], { source: { num_pages: 83 } });

export const legal = { title: "Beispielgesetz", frontMatter: [], tableOfContents: [], structure: [{ id: "doc/par-1", children: [] }] };

/** A requirement of the rule set: its title and sentence are `summary`, its source the first sentence of `elementId`. */
export const rule = (id: string, summary: string, elementId: string, review: Record<string, unknown> = {}, extra: Record<string, unknown> = {}) => ({
  id, type: "requirement", modality: "must", subject: "tuer", title: summary, text: summary,
  require: { op: ">=", args: [{ fact: "tuer.lichte_breite" }, { value: 0.9, unit: "m" }] },
  src: [{ element: elementId, sentence: `${elementId}/satz-1` }],
  review: { status: "draft", origin: "llm", ...review },
  ...extra,
});

/** A condition: buildings higher than 7 m. */
export const NESTED = { op: ">", args: [{ fact: "gebaeude.hoehe" }, { value: 7, unit: "m" }] };

export const RULE_DOOR = rule("tuer-breite", "Türen müssen eine lichte Breite von mindestens 0,90 m haben.", ABS1,
  { ambiguities: [{ about: "term", text: "Der Begriff 'Tür' ist nicht definiert." }] }, { when: NESTED });
export const RULE_FIRE = rule("brandabschnitt", "Brandabschnitte sind zu begrenzen.", ABS2);
export const RULE_FOREIGN = rule("fremd", "Regel mit Quelle außerhalb des Dokuments.", "doc/unknown/abs-9", { status: "reviewed" });

export const generation = {
  provider: "aws-bedrock", modelId: "eu.anthropic.claude-sonnet-4-6", generatedAt: "2026-11-18T19:19:20+00:00", ruleJsonVersion: "3.0", promptVersion: "15",
  counts: { proposed: 4, accepted: 3, rejected: 1, repaired: 0, flagged: 1 },
  coverage: { sentences: 10, sentencesCited: 8, elements: 5, elementsCited: 5, uncitedSentences: [], uncitedElements: [], citedOnlyByRejected: [] },
  rulesRejected: [{ index: 3, id: "abgelehnt-1", reasons: ["rules/3/when: unknown operator"] }],
};

/** The rule set of `rules` as `rules.json` stores it: declarations, rules and `_generation`. */
export const rulesFile = (rules: unknown[], gen: Record<string, unknown> = generation) => ({
  schemaVersion: "3.0",
  document: { id: "beispielgesetz", title: "Beispielgesetz", language: "de", type: "german_law" },
  entities: { tuer: { label: "Tür" }, gebaeude: { label: "Gebäude" } },
  facts: { "tuer.lichte_breite": { label: "Lichte Breite", type: "quantity", unit: "m" }, "gebaeude.hoehe": { label: "Höhe", type: "quantity", unit: "m" } },
  rules,
  _generation: gen,
});
export const STORED = rulesFile([RULE_DOOR, RULE_FIRE, RULE_FOREIGN]);

/** A stored Rule JSON 2.0 result from before 3.0 (a bare list of records): ODOS no longer reads it. */
export const LEGACY_RULES_FILE = [{ schemaVersion: "2.0", id: "tuer-breite", source: { elements: [{ elementId: ABS1 }] }, classification: { type: "obligation", summary: "Türen" } }];

export const status = (s: RuleExtractionStatus["status"], extra: Partial<RuleExtractionStatus> = {}): RuleExtractionStatus => ({
  status: s, scope: "document", requestedAt: "2026-11-20T10:00:00+00:00", ...extra,
});

export const demoResult = (ruleJson: unknown | null = null, withLive = true): DemoResult => ({
  title: "Beispielgesetz",
  filename: "MusterBauVerordnung.pdf",
  model,
  json: "{}\n",
  download: { href: "/api/jobs/j1/files/document.json?download=true", name: "x.legal.json" },
  live: withLive ? { jobId: "j1", persistent: true, legal: legal as never, ruleJson, ruleDownload: { href: "/api/jobs/j1/files/rules.json?download=true", name: "x.rules.json" } } : undefined,
});
