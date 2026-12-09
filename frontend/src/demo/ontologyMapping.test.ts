import { describe, it } from "vitest";
import assert from "node:assert/strict";
import { importOntology, suggestMappings, mappingOutputs, checkDefinitionSources, hashJson } from "./ontologyMapping";
import type { DefinitionsDocument } from "./definitions";
const legal = { id: "doc", structure: [{ id: "p1", text: "Gebäude sind Anlagen." }] };
const defs = { legalJsonSha256: "source", definitions: [{ id: "d1", term: { original: "Gebäude", aliases: [] }, text: "Gebäude sind Anlagen.", provenance: { anchorElementId: "p1", citation: "§2" }, parts: [{ elementId: "p1", row: null, start: 0, end: 21, text: "Gebäude sind Anlagen." }], scope: { kind: "document" }, uncertainty: [], validation: { reasons: [] } }] } as unknown as DefinitionsDocument;
const schema = [{ "@type": "@context", "@schema": "https://example.test/#" }, { "@type": "Class", "@id": "Gebaeude", width: "xsd:decimal" }];
describe("ontology mapping", () => {
 it("imports classes and properties with separate owner and property IRI", () => { const t=importOntology(schema);assert.equal(t.length,2);assert.equal(t[1].iri,"https://example.test/#width");assert.equal(t[1].owner,t[0].id); });
 it("does not assume parentId means inheritance", () => {const t=importOntology({ id:"plant", classes:[{id:"Cell",parentId:"Line",properties:[]}]});assert.equal(t[0].kind,"class");assert.equal(t[0].owner,undefined);});
 it("rejects unsupported, empty and duplicate schemas", () => {for(const bad of [{}, {id:"x",classes:[]},[...schema,schema[1]]])assert.throws(()=>importOntology(bad));});
 it("handles German transliteration but never auto-accepts", () => {const m=suggestMappings(defs,importOntology(schema))[0];assert.equal(m.targetId,"https://example.test/#Gebaeude");assert.equal(m.status,"pending");assert.equal(m.relation,"approximate");});
 it("leaves unrelated domains unmapped", () => {const m=suggestMappings(defs,importOntology({id:"plant",classes:[{id:"Robot"}]}))[0];assert.equal(m.targetId,"");});
 it("does not arbitrarily choose equally named properties", () => {const d=structuredClone(defs);d.definitions[0].term.original="width";const t=importOntology([...schema,{"@id":"Room","@type":"Class",width:"xsd:decimal"}]);assert.equal(suggestMappings(d,t)[0].targetId,"");});
 it("checks definitions against source spans", () => {checkDefinitionSources(defs,legal,legal);assert.throws(()=>checkDefinitionSources(defs,{structure:[]},legal));assert.throws(()=>checkDefinitionSources(defs,legal,{structure:[{id:"p1",text:"changed"}]}));});
 it("exports only accepted links into V3 without mutating legal input", () => {const before=JSON.stringify(legal);const targets=importOntology(schema),mappings=suggestMappings(defs,targets);const run={targets,mappings,definitions:defs,legal,base:legal,ontology:schema,ontologyHash:"o",legalHash:"l",baseHash:"b",createdAt:"now"};assert.equal(mappingOutputs(run).v3.ontologyContext.approvedMappings.length,0);const accepted=mappings.map(m=>({...m,status:"accepted" as const,comment:"Reviewed"}));assert.equal(mappingOutputs(run,accepted).v3.ontologyContext.approvedMappings.length,1);assert.equal(mappingOutputs(run).mappedDefinitions.mappings.length,1);assert.equal(JSON.stringify(legal),before);});
 it("hashes object keys canonically and detects changes",async()=>{assert.equal(await hashJson({a:1,b:2}),await hashJson({b:2,a:1}));assert.notEqual(await hashJson({a:1}),await hashJson({a:2}));});
});
