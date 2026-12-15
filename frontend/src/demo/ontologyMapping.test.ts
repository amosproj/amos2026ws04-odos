import { describe, it } from "vitest";
import assert from "node:assert/strict";
import { ontologyMappingsText } from "./RuleExtraction";
import { PREDICATE_LABELS, evidenceText, matchQuality, notApplicableText, scopeText, uncertaintyText, warningText } from "./ontologyMapping";

describe("ontology mapping presentation", () => {
  it("names all five SKOS relations and none other", () => {
    assert.deepEqual(Object.keys(PREDICATE_LABELS).sort(), ["skos:broadMatch", "skos:closeMatch", "skos:exactMatch", "skos:narrowMatch", "skos:relatedMatch"]);
  });
  it("explains backend warnings and keeps unknown codes readable", () => {
    assert.match(warningText("several_candidates_score_alike"), /compare them/);
    assert.match(warningText("definition_open_ended"), /open ended/);
    assert.equal(warningText("something_new"), "something new");
  });
  it("shows evidence with stage, measure, score and what matched", () => {
    assert.equal(evidenceText({ stage: "lexical", measure: "normalized_label_equality", score: 1, subjectField: "term", objectField: "label", matched: "geschoss" }),
      "lexical · normalized label equality 1.00 (term → label): “geschoss”");
  });
  it("explains why an accepted mapping is not used", () => {
    assert.equal(notApplicableText("ontology_term_changed"), "the ontology term changed since the decision");
    assert.equal(notApplicableText(null), "");
  });
  it("names the relations in plain words, with the ontology term as the object", () => {
    assert.equal(PREDICATE_LABELS["skos:broadMatch"], "Ontology term is broader");
    assert.equal(PREDICATE_LABELS["skos:narrowMatch"], "Ontology term is narrower");
    assert.equal(PREDICATE_LABELS["skos:exactMatch"], "Equivalent meaning");
  });
  it("describes a similarity in words and never as a percentage", () => {
    assert.deepEqual([0.95, 0.9, 0.8, 0.7, 0.6].map(s => matchQuality(s).level), ["strong", "strong", "moderate", "moderate", "weak"]);
    for (const s of [0.55, 0.8, 1]) assert.doesNotMatch(matchQuality(s).label, /\d|%/);
  });
  it("explains uncertainty and scope in plain language", () => {
    assert.equal(uncertaintyText("scope_default"), "The scope of this definition was inferred automatically.");
    assert.equal(uncertaintyText("something_new"), "something new");
    assert.equal(scopeText({ kind: "document", status: "inferred" }), "Applies to the whole document (inferred automatically)");
    assert.equal(scopeText({ kind: "sentence", phrase: "im Sinne des Satzes 1" }), "Applies to sentence: “im Sinne des Satzes 1”");
  });
});

describe("ontologyMappingsText", () => {
  const format = (n: number) => String(n);
  const base = { applicableMappings: 3, definitionsWithMappings: 2, excluded: {} };
  it("says how many mappings are used, or why none are", () => {
    assert.equal(ontologyMappingsText(null, format), "None (no ontology)");
    assert.equal(ontologyMappingsText({ ...base, definitionsState: "current" }, format), "3 for 2 definitions");
    assert.match(ontologyMappingsText({ ...base, applicableMappings: 0, definitionsState: "stale" }, format), /definitions are not current/);
    assert.match(ontologyMappingsText({ ...base, applicableMappings: 0, definitionsState: "mapping_unreadable" }, format), /cannot be read/);
  });
});
