# Digital twin generation prompt (reconstruction) — School building (Schulgebäude)

> **Provenance:** the fixture twins were produced by a deterministic generator; this file reconstructs the instruction an LLM would be given. No LLM output is claimed.

## Task

Create instance documents for `ontology.json` (this folder) describing: A four-storey fictional secondary school (Realschule) with classrooms, specialty rooms, staff and administration rooms, two necessary stairwells (one windowless behind a protected hall), two lifts, galleries, a roof terrace with parapet and French windows with additional guardrails. Primary deliverable of issue #129.

## Rules

1. Output a JSON array of TerminusDB documents; `@id` = `Class/identifier`; `identifier` equals the id suffix.
2. All references resolve; sets contain references; no nulls; units as documented in the property descriptions.
3. Realistic variation: values differ between objects of the same class; do not repeat one object N times.
4. Aggregates (counts, totals, derived heights) must equal what the objects say.
5. Missing evidence is represented by omitting the optional property — never by 0, false or placeholder text.
6. Produce one representative twin that mixes compliant objects with non-compliant ones (violations spread over several objects and floors, including late members of a collection) and, where useful, omits optional evidence instead of using 0/false.
