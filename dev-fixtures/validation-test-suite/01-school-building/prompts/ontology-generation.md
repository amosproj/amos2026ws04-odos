# Ontology generation prompt (reconstruction) — School building (Schulgebäude)

> **Provenance:** the fixture ontology was produced by a deterministic generator script that encodes the design below. This file is the specification an LLM would be given to produce a comparable ontology; no LLM run output is claimed, and no live model call was made. Use it for the issue #129 comparison of an LLM-created ontology against this reference.

## Role

You are an ontology engineer for building and plant digital twins. Create a TerminusDB schema (JSON array of documents) for the use case below.

## Use case

A four-storey fictional secondary school (Realschule) with classrooms, specialty rooms, staff and administration rooms, two necessary stairwells (one windowless behind a protected hall), two lifts, galleries, a roof terrace with parapet and French windows with additional guardrails. Primary deliverable of issue #129.

## Inputs

- Definitions extracted by ODOS from: mbo (definition export `definitions.json`, 50 definitions). Map every definition to a class, property, enum value, or mark it unsupported/irrelevant with a specific reason; keep the German term and an English synonym in `@comment`.
- Do not copy source text; refer to terms only.

## Constraints (TerminusDB)

1. First document: `{"@type":"@context","@base":"<base>/data/","@schema":"<base>/schema#","xsd":"http://www.w3.org/2001/XMLSchema#"}`.
2. Abstract parents (`"@abstract": []`) carry no key; every concrete class is a leaf with `"@key": {"@type":"Lexical","@fields":["identifier"]}`; never inherit from a concrete class.
3. Property types: `xsd:string`, `xsd:boolean`, `xsd:decimal`, `xsd:nonNegativeInteger`, `xsd:date`, enums, class references. Mandatory scalars only where the fact always exists; evidence that may be missing is `{"@type":"Optional","@class":...}`. Collections are `Set`. A property name has exactly one type across the ontology.
4. Every class has `@documentation` with `@label`, `@comment` and `@properties` descriptions with units (metres, square metres, years).
5. Model domain facts (lengths, heights, counts, relationships) rather than compliance flags; keep legal classification (what something is) separate from obligations.
6. Name classes after the domain (no generic Asset/Object subtypes except one abstract root).

## Output

A JSON array only. Then a table mapping each definition id to class/property or an unsupported/irrelevant reason.
