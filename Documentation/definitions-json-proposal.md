# Definitions JSON 1.0 and pipeline integration (proposal, design record)

Design record. The version 1.0 it proposes, with its paths and `$schema`, was a development stage that was never released: the only Definitions JSON schema is 1.3. This proposal (5 December 2026) was accepted with the Phase 1 benchmark and implemented with changes: the current format, lifecycle and API are in [definitions-json.md](definitions-json.md), whose section 9 lists the differences. The evidence is in [definition-extraction-benchmark.md](definition-extraction-benchmark.md). A Pydantic prototype of the model (outside the repository) validated the benchmark output: 358 definitions in 14 documents, 0 errors.

## 1. Module

A new package `backend/src/odos/definitions/` that reads Legal JSON 2.0 and writes `definitions.json`. It has no new dependencies (standard library and Pydantic). Parsers, Legal JSON and Rule JSON 3.0 are unchanged.

| File | Contents |
|---|---|
| `model.py` | Pydantic models below, `SCHEMA_ID`, `VERSION = "1.0"` |
| `units.py` | Definition units: by heading, by introducing sentence, `definition` nodes, symbol tables (shared structural layer) |
| `patterns_de.py`, `patterns_en.py` | The pattern catalogue (Approach A). One documented pattern per form, each with an invented unit test. |
| `extract.py` | `extract(legal: dict) -> DefinitionsDocument`: a pure function with no I/O |
| `artifacts.py` | `write_definitions(legal_path, out_dir, source="original")`, `current(out_dir)` (regenerate if stale) |
| `backend/schemas/odos-definitions/1.0/definitions.schema.json` | Generated from the models and drift-tested, like the Legal JSON schema |

## 2. Structure

```json
{
  "$schema": "https://github.com/amosproj/amos2026ws04-odos/schemas/odos-definitions/1.0/definitions.schema.json",
  "version": "1.0",
  "documentId": "doc-e4ebd4f76e2a",
  "language": "de",
  "legalJsonSha256": "315ffa12…",
  "legalJsonSource": "original",
  "extractor": "odos-definitions 1.0 (patterns 2026-12)",
  "definitions": [
    {
      "id": "def-e0c2d22b8109ae2e",
      "term": { "original": "Gärtner", "normalized": "gärtner", "citationForm": "Gärtner", "aliases": [] },
      "kind": "sentence",
      "location": "embedded",
      "text": "Im Sinne dieses Paragraphen ist Gärtner auch, wer ein Klangbeet nur gießt.",
      "notes": [],
      "provenance": { "anchorElementId": "doc/par-4/abs-2", "elementIds": ["doc/par-4/abs-2"], "pages": [3], "pageStart": 3 },
      "scope": { "kind": "paragraph", "governsElementId": "doc/par-4", "basis": "text" },
      "references": [],
      "signals": ["im-sinne-pre"],
      "uncertainty": ["duplicate_term"],
      "reviewStatus": "extracted"
    }
  ],
  "importedDefinitions": [
    { "elementId": "doc/par-6/txt-1", "text": "bestimmt sich im Übrigen nach § 2 Nummer 4 des erfundenen Pflanzengesetzes.", "target": "§ 2 Nummer 4 des erfundenen Pflanzengesetzes" }
  ]
}
```

| Field | Rule |
|---|---|
| `id` | **Stable.** `def-` + the first 16 hex characters of SHA-256 over document id, anchor element id and normalised term. It survives re-extraction while the Legal JSON element ids stay the same, so review decisions can attach to it. |
| `term.original` | The term as written in the source: quotes removed, inflection kept. |
| `term.normalized` | NFC, soft hyphens and quotes removed, case-folded, whitespace collapsed. This is the match and lookup key. |
| `term.citationForm` | Optional nominative form when the source inflects the term ("Bei der internen Fertigungskontrolle" → "interne Fertigungskontrolle"). The prototype still overwrites `original` with it; the implementation keeps both. |
| `term.aliases` | Alternative designations in the same definition („Bauteile“ oder „Baugruppen“, symbol glosses). |
| `kind` | `list_item`, `provision`, `sentence`, `parenthetical`, `term_entry`, `symbol`, `module`, `classification`, `deeming` |
| `location` | `dedicated` (inside a definitions unit) or `embedded` (ordinary provision) |
| `text` | **Verbatim.** The original wording with exceptions and qualifications ("ausgenommen …", "except …"); lettered sub-items and continuation sentences are joined in document order. Sentence numbers stay as in Legal JSON. |
| `notes` | Notes to entry and examples, kept apart from the definition text |
| `provenance` | Anchor element, every element the text came from, pages and start page. Bounding boxes can be added later from `document_model.json`, behind an optional field. |
| `scope` | `document`, `part`, `annex`, `section`, `clause`, `paragraph` or `sentence`; plus `governsElementId`. `basis` is `text` (an explicit phrase such as "im Sinne dieses Paragraphen" or "for the purposes of this Annex"), `structure` (from position) or `default` (embedded definition without a phrase, so uncertain). |
| `references` | Internal (with `targetElementId` from `crossReferences` where resolved) and external (`target`: the cited act or standard) |
| `uncertainty` | `spans_pages`, `scope_default`, `abbreviation`, `duplicate_term`, `deeming`, `extension`, `no_definition_text`, `external_definition` |
| `reviewStatus` | `extracted` in the generated file; reviewer decisions live in a separate review state (section 4) |
| `importedDefinitions` | Whole definition sets taken over by reference ("the terms and definitions given in ISO 99778 apply") |

Validation uses Pydantic with `extra="forbid"`, unique ids and a non-empty `text` and `elementIds`. The JSON Schema is generated from the models.

## 3. Pipeline integration point

`backend/src/odos/pipeline.py`, in `_run_structured`, directly after the Legal JSON is written:

```python
    profile, model = found[0]
    profile.write_reports(model, raw, out_dir)
    summary |= _legal_json(model, out_dir)
    summary |= _definitions(out_dir)          # new
    summary |= profile.summary(model, raw)
```

```python
def _definitions(out_dir: Path) -> dict:
    from odos.definitions.artifacts import write_definitions
    try:
        doc = write_definitions(out_dir / LEGAL_JSON, out_dir)
        return {"definitions_count": len(doc.definitions), "definitions_uncertain": sum(bool(d.uncertainty) for d in doc.definitions)}
    except Exception:  # definitions are derived data: a fault must never cost the document its result
        log.exception("definition extraction failed")
        return {"definitions_count": None}
```

- It runs only after successful structured processing, for all three profiles.
- It reads the written `document.json`, not the internal model, so it depends only on the public contract.
- Cost is below 0.15 s for the largest benchmark document.
- `artifact_names.py` gets `DEFINITIONS_JSON = "definitions.json"`.
- The artifact is added to `api.RESULT_FILES` only when a frontend or API consumer needs it. That is not part of Phase 2.

## 4. Persistence, invalidation and review

- **Job directory:** `definitions.json` next to `document.json`, like the other derived artifacts.
- **Database** (when persistence is enabled):
  - Migration `backend/db/004_definitions.sql` adds `definitions_json JSONB` and `definitions_legal_sha256 TEXT` to `documents`.
  - `finish_document` stores them with the Legal JSON.
  - The `documents` table remains the single record.
- **Invalidation:**
  - `legalJsonSha256` is the canonical digest of the Legal JSON the definitions were derived from (same digest function as `legal_structure_reviews.digest`).
  - `artifacts.current(out_dir)` compares it with the effective Legal JSON: `reviewed_legal.json` when a structure review exists, otherwise `document.json`. On a mismatch it regenerates.
  - This is the same lazy pattern the API already uses for the LLM inputs.
  - `legalJsonSource` records which of the two was used.
  - A new extractor version also triggers regeneration.
- **Review:**
  - Reviewer decisions (confirm, reject, edit) are kept in a separate state file keyed by definition `id`, as structure and rule reviews are today.
  - The generated file is never edited.
  - Decisions on ids that no longer exist after regeneration are reported, not silently dropped.

## 5. Ontology compatibility (no ontology work now)

The structure maps directly onto SKOS / OntoLex later:

| Definitions JSON | SKOS / OntoLex |
|---|---|
| `id`, with the document id | concept IRI |
| `term.original`, `term.citationForm`, `term.aliases` | `skos:prefLabel` / `skos:altLabel` (language from `language`) |
| `text` | `skos:definition` |
| `notes` | `skos:scopeNote` / `skos:example` |
| `scope` | context of validity (a `skos:ConceptScheme` per governing element) |
| `references.external`, `importedDefinitions` | `skos:exactMatch` / `skos:closeMatch` candidates, resolved by the ontology step |
| `duplicate_term` | separate concepts with the same label but different scope, never merged automatically |

## 6. Tests (for the implementation)

- Unit tests with invented fixtures only (identifiers 99xxx, years 2060+), one per pattern and per hard case:
  - list with intro;
  - nested lettered items;
  - page-spanning definitions;
  - notes and examples;
  - duplicate terms with different scope;
  - Klammerdefinition and its repetition;
  - deeming;
  - external reference and import;
  - each negative guard (modal verbs, obligations, inverted predicates, prepositional predicates).
- A schema drift test and a stable-id test (same input gives the same ids).
- A pipeline test: a failing extractor does not change the outcome.
- The real-document benchmark stays local, outside the repository, as a regression check.

## 7. Open decisions

1. Whether `definitions.json` is served by the API and shown in the frontend now or later. This proposal: later.
2. Database column (section 4) or job directory only.
3. Whether uncertain items (`basis: default`, disputed parentheticals) are written with flags or held back until review. This proposal: written with flags.
4. Whether Rule JSON extraction should later consume the definitions. That requires a separate change; Rule JSON 3.0 stays unchanged here.
