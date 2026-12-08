// The frontend's picture of Definitions JSON must follow the published schema: every kind, scope, context type, certainty
// and uncertainty flag has a label, and the test data has exactly the schema's fields.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  CATEGORY_INFO, CERTAINTY_INFO, CONTEXT_LABEL, CONTEXT_SECTIONS, DESIGNATION_LABEL, DIAGNOSTIC_LABEL, FLAG_INFO, KIND_LABEL, LOCATION_LABEL, QUALIFICATION_LABEL,
  SCOPE_LABEL, SCOPE_STATUS_LABEL, VALIDATION_REASON_INFO,
} from "./definitions";
import { BY, DEFINITIONS, definitionsDocument, definitionsStatus, DIAGNOSTIC } from "./definitionsTestData";

const schema = JSON.parse(readFileSync(fileURLToPath(new URL("../../../backend/schemas/odos-definitions/1.3/definitions.schema.json", import.meta.url)), "utf-8"));
const { Definition, Qualification, Scope, ScopeEvidence, ContextItem, Term, TextPart, Provenance, Reference, Definiens, DefiniensPart, Designation, Validation, Diagnostic } = schema.$defs;
const nullable = (prop: { enum?: string[]; anyOf?: { enum?: string[] }[] }) => [...(prop.enum ?? prop.anyOf?.find((a) => a.enum)?.enum ?? [])].sort();
const keys = (o: object) => Object.keys(o).sort();
const fields = (node: { properties: object }) => keys(node.properties);

describe("Definitions JSON 1.3, as the frontend reads it", () => {
  it("labels exactly the schema's kinds, places, scopes, qualifications, context types, certainties and uncertainty flags", () => {
    expect(keys(KIND_LABEL)).toEqual([...Definition.properties.kind.enum].sort());
    expect(keys(LOCATION_LABEL)).toEqual([...Definition.properties.location.enum].sort());
    expect(keys(SCOPE_LABEL)).toEqual([...Scope.properties.kind.enum].sort());
    expect(keys(SCOPE_STATUS_LABEL)).toEqual([...Scope.properties.status.enum].sort());
    expect(keys(QUALIFICATION_LABEL)).toEqual([...Qualification.properties.kind.enum].sort());
    expect(keys(FLAG_INFO)).toEqual([...Definition.properties.uncertainty.items.enum].sort());
    expect(keys(CONTEXT_LABEL)).toEqual([...ContextItem.properties.type.enum].sort());
    expect(keys(CERTAINTY_INFO)).toEqual([...ContextItem.properties.certainty.enum].sort());
  });

  it("labels exactly the schema's categories, designation types, validation reasons and diagnostic reasons", () => {
    expect(keys(CATEGORY_INFO)).toEqual([...Definition.properties.category.enum].sort());
    expect(keys(DESIGNATION_LABEL)).toEqual(nullable(Designation.properties.type));
    expect(keys(VALIDATION_REASON_INFO)).toEqual([...Validation.properties.reasons.items.enum].sort());
    expect(keys(DIAGNOSTIC_LABEL)).toEqual([...Diagnostic.properties.reason.enum].sort());
  });

  it("is tested with the one published version", () => {
    expect(definitionsDocument().version).toBe(schema.properties.version.const);
    expect([definitionsDocument().$schema, definitionsStatus().schema]).toEqual([schema.$id, schema.$id]);
  });

  it("shows every context type in exactly one section", () => {
    const placed = CONTEXT_SECTIONS.flatMap((s) => s.types);
    expect([...placed].sort()).toEqual([...ContextItem.properties.type.enum].sort());
    expect(new Set(placed).size).toBe(placed.length);
  });

  it("is tested with data of the schema's shape", () => {
    expect(keys(definitionsDocument())).toEqual(fields(schema));
    expect(keys(BY.FIRST)).toEqual(fields(Definition));
    expect(keys(BY.FIRST.term)).toEqual(fields(Term));
    expect(keys(BY.FIRST.parts[0])).toEqual(fields(TextPart));
    expect(keys(BY.FIRST.provenance)).toEqual(fields(Provenance));
    expect(keys(BY.SECOND.scope)).toEqual(fields(Scope));
    expect(keys(BY.FIRST.qualifications[0])).toEqual(fields(Qualification));
    expect(keys(BY.OBLIQUE.references[0])).toEqual(fields(Reference));
    expect(BY.FIRST.id).toMatch(new RegExp(Definition.properties.id.pattern));
    expect(keys(BY.FIRST.definiens!)).toEqual(fields(Definiens));
    expect(fields(DefiniensPart)).toEqual(expect.arrayContaining(keys(BY.FIRST.definiens!.parts[0])));
    expect(keys(BY.OBLIQUE.term.designations[0])).toEqual(expect.arrayContaining([...Designation.required]));
    expect(keys(BY.CLAUSED.validation)).toEqual(fields(Validation));
    expect(keys(DIAGNOSTIC)).toEqual(fields(Diagnostic));
    for (const d of [...DEFINITIONS, BY.CLAUSED, BY.ALIAS]) {
      for (const p of d.definiens?.parts ?? []) expect(d.text.slice(p.start, p.end)).toBe(p.text); // verbatim, as the backend guarantees
    }
    const items = DEFINITIONS.flatMap((d) => d.context);
    const evidence = DEFINITIONS.flatMap((d) => d.scope.evidence);
    expect(items.length).toBeGreaterThan(0);
    for (const item of items) {
      expect(fields(ContextItem)).toEqual(expect.arrayContaining(keys(item)));
      expect(keys(item)).toEqual(expect.arrayContaining([...ContextItem.required].sort()));
    }
    for (const e of evidence) expect(fields(ScopeEvidence)).toEqual(expect.arrayContaining(keys(e)));
  });
});
