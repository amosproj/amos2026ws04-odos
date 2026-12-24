# Definitions JSON 1.3 and definition extraction

Status: implemented on `feature/definition-extraction` (December 2026). **Definitions JSON 1.3 is the only published and supported version**, produced by extractor 1.4.5 (section 19). Versions 1.0 to 1.2 and the extractor versions before 1.3.1 were development stages that were never released; where sections 12 to 15 or the benchmark name them, they say which stage a measurement or change belongs to. The Phase 1 benchmark and design record are in [definition-extraction-benchmark.md](definition-extraction-benchmark.md) and [definitions-json-proposal.md](definitions-json-proposal.md); section 9 lists where the implementation differs from the proposal. The frontend view is described in section 10, the context of each definition and the status of its scope in section 11, the defining expression, category and validation in section 12, and the audit rounds in sections 13 to 15.

ODOS writes a `definitions.json` for every processed document: the terms the document defines, each with its verbatim definition text, scope, references and provenance. Extraction reads only the Legal JSON. It uses the document structure and regular expressions (Approach A of the benchmark). It never calls Docling again, an LLM or any other external service, and it has no new dependencies. Rule JSON 3.0 and its prompts are unchanged.

## 1. Languages

| Layer | Languages |
|---|---|
| **Extractor** (`odos.definitions`) | German and English patterns. Each sentence is read with the patterns of both languages; the document's `language` decides only the copula form ("X ist/sind …" or "X is/are/means …"). |
| **Upstream parsers** (which documents reach the extractor) | German law profile: German only. EU legislation profile: German only. Technical-standard profile: German and English. |

English legislation therefore cannot reach the extractor today. Its English legal patterns ("‘X’ means", "shall be understood as", "hereinafter") are tested on hand-built Legal JSON and on English technical standards. They will apply to real English acts once an English legislation profile exists.

## 2. Architecture

`backend/src/odos/definitions/`:

| File | Responsibility |
|---|---|
| `text.py` | Term normalisation (`normalize_term`, `clean_term`, `citation_form`) and a legal-text sentence splitter (abbreviations, printed sentence numbers). It only produces keys and spans and never rewrites text. |
| `patterns.py` | The sentence-level pattern catalogue with its guards (modal verbs, obligations, normative adjectives, inverted and prepositional predicates). `copula_subject`, `understood_as`, `unit_sentence`, `embedded`, `parentheticals`, `symbol_line`. |
| `structure.py` | Where definitions are in a Legal JSON document. It finds definition units by heading or introducing sentence (never by number), technical-standard `definition` nodes, symbol tables and formula legends, then the items of each unit, then embedded definitions in all other normative text. Every candidate keeps the exact text ranges it was read from. |
| `extractor.py` | `extract_definitions(legal, source=…) -> DefinitionsDocument`. A pure function: scope, internal and external references, qualifications, citation, pages, uncertainty, stable ids and same-term links. |
| `model.py` | Pydantic models of Definitions JSON 1.3 (`extra="forbid"`), `json_schema()`, `published_schema()`, `write_schema()`. `EXTRACTOR_VERSION` is raised whenever the rules change. |
| `citations.py` | Sentences of the Legal JSON (its `sentences`, otherwise the splitter of `text.py`) and printed citations ("§ 2 Absatz 1 Nummer 1", "Absatz 3 Satz 2", "point (1) of Article 2", "3.2") resolved to Legal JSON elements by their printed markers. A citation followed by another act or standard is external. |
| `context.py` | Context enrichment (section 11): the context items of every definition and the status and evidence of its scope |
| `definiens.py` | The exact defining expression of each candidate inside its source statement (section 12.4) |
| `validation.py` | Category, typed designations, `confirmed`/`ambiguous` validation and the diagnostics of candidates that are set aside (section 12.3) |
| `semantics.py` | Since 1.3: the branch components of a definition statement (exception, condition, inclusion, exclusion, complementary, supplementary) and whether a following sentence continues the statement (section 14.2) |
| `formulas.py` | Since 1.3: one equation representation for formula nodes and equations in running text, with result and operand symbols and their legends (section 14.2) |
| `artifacts.py` | `definitions.json` in the job directory: `write_definitions` (pipeline), `current_definitions` and `definitions_status` (API), with atomic writes and the stale check. |

Also changed:
- `backend/schemas/odos-definitions/1.3/definitions.schema.json`: generated from the models and drift-tested (`odos.definitions.model.write_schema()` regenerates it). It is the only Definitions JSON schema.
- `artifact_names.py`: `DEFINITIONS_JSON`, `DEFINITIONS_STATUS`.
- `pipeline.py`: the processing hook.
- `api.py`: the endpoints.

Every rule is generic. No document title, term, section number or document id appears in the code.

## 3. The format

```json
{
  "$schema": "https://github.com/amosproj/amos2026ws04-odos/schemas/odos-definitions/1.3/definitions.schema.json",
  "version": "1.3",
  "language": "de",
  "legalJsonSha256": "b13893c8b199ebf5…",
  "legalJsonSource": "original",
  "extractor": { "name": "odos.definitions", "version": "1.3.2", "approach": "legal-json-structure+regex" },
  "definitions": [
    {
      "id": "def-2d78041f5ff2c379",
      "term": { "original": "Mischgut", "normalized": "mischgut", "citationForm": null, "aliases": [], "designations": [] },
      "kind": "list_item",
      "location": "dedicated",
      "text": "„Mischgut“ jeder Stoff, der in einem Quirlwerk verarbeitet wird oder zur Verarbeitung bereitgehalten wird.",
      "parts": [
        { "elementId": "par-2/abs-1/nr-3", "start": 0, "end": 27, "row": null, "text": "„Mischgut“ jeder Stoff, der" },
        { "elementId": "par-2/abs-1/nr-3/bst-a", "start": 0, "end": 40, "row": null, "text": "in einem Quirlwerk verarbeitet wird oder" },
        { "elementId": "par-2/abs-1/nr-3/bst-b", "start": 0, "end": 37, "row": null, "text": "zur Verarbeitung bereitgehalten wird." }
      ],
      "notes": [],
      "qualifications": [],
      "provenance": {
        "anchorElementId": "par-2/abs-1/nr-3",
        "elementIds": ["par-2/abs-1/nr-3", "par-2/abs-1/nr-3/bst-a", "par-2/abs-1/nr-3/bst-b"],
        "citation": "§ 2 (1) 3.",
        "pages": [1, 2],
        "pageStart": 1
      },
      "scope": {
        "kind": "document", "governsElementId": null, "basis": "text", "phrase": "Im Sinne dieses Gesetzes",
        "status": "explicit",
        "evidence": [{ "type": "phrase", "text": "Im Sinne dieses Gesetzes", "elementId": "par-2/abs-1" }]
      },
      "references": [],
      "method": ["quoted-term"],
      "uncertainty": ["spans_pages"],
      "sameTermIds": [],
      "context": [
        { "type": "uses_definition", "certainty": "lexical", "text": "Quirlwerk", "elementId": "par-2/abs-1/nr-3/bst-a",
          "start": 9, "end": 18, "citation": "§ 2 (1) 3. a)", "page": 1, "targetDefinitionId": "def-7d6dd3796a7d2ad5" }
      ],
      "category": "definition",
      "definiens": {
        "text": "jeder Stoff, der in einem Quirlwerk verarbeitet wird oder zur Verarbeitung bereitgehalten wird",
        "parts": [
          { "elementId": "par-2/abs-1/nr-3", "start": 11, "end": 27, "row": null, "text": "jeder Stoff, der" },
          { "elementId": "par-2/abs-1/nr-3/bst-a", "start": 0, "end": 40, "row": null, "text": "in einem Quirlwerk verarbeitet wird oder" },
          { "elementId": "par-2/abs-1/nr-3/bst-b", "start": 0, "end": 36, "row": null, "text": "zur Verarbeitung bereitgehalten wird" }
        ],
        "normalizedText": null
      },
      "designates": null,
      "validation": { "status": "confirmed", "reasons": [] },
      "normalizedText": null
    }
  ],
  "importedDefinitions": [],
  "diagnostics": []
}
```

This example follows the output for the invented test act in `backend/tests/definitions/test_definitions_extraction.py`. `text` and `parts` are the source statement; `definiens` is the defining expression inside it (section 12).

| Field | Rule |
|---|---|
| `legalJsonSha256` | Canonical SHA-256 (sorted keys, compact; the digest of `legal_structure_reviews`) of the Legal JSON the definitions were read from. |
| `legalJsonSource` | `original` (`document.json`) or `reviewed` (`document.json` with the text edits of its structure review). |
| `extractor` | Name, version and approach of the rules that produced the file. |
| `id` | **Stable.** `def-` + 16 hex digits of SHA-256 over the anchor element id and the normalised term. It survives regeneration and edits of the definition text, so a later review can attach to it. Ids are unique per document; the content hash changes instead. |
| `term.original` | As written: quotes, soft hyphens and a leading article removed, inflection kept ("baulichen Mischanlagen"). |
| `term.normalized` | Match key: NFC, no quotes or soft hyphens, case-folded, whitespace collapsed. It is computed from the citation form when there is one. |
| `term.citationForm` | The nominative form when the term was read after a preposition ("Unter baulichen Mischanlagen versteht man …" → "bauliche Mischanlagen"); otherwise `null`. Only adjective endings are changed; nouns are kept as written. |
| `term.aliases` | Other designations in the same definition („Betreiberin“ oder „Betreiber“, symbol glosses). |
| `kind` | `list_item`, `provision`, `sentence`, `parenthetical`, `term_entry`, `symbol`, `module`, `deeming` |
| `location` | `dedicated` (inside a definitions unit) or `embedded` (in an ordinary provision) |
| `text`, `parts` | **Verbatim.** `parts` are `[start, end)` ranges in code points of an element's Legal JSON `text`, or a table row (`row`, first two cells). `text` is the parts joined by single spaces; the model refuses anything else. Lettered sub-items, continuation sentences and dash items are parts. Exceptions stay in the text. |
| `notes` | Notes to entry and examples, kept apart from the definition text |
| `qualifications` | `exception` (ausgenommen, mit Ausnahme, außer, es sei denn, except, excluding, other than, unless), `condition` (soweit, sofern, provided that, insofar as), `inclusion` (einschließlich, insbesondere, including, in particular) and `exclusion`: a sentence of the definition text that says what is not the term ("X sind keine T"). Each is a verbatim range: from the cue word to the next semicolon or the end of its sentence (or to the comma before a further cue); an exclusion covers its sentence, cut at a semicolon. Also the branch kinds `complementary` and `supplementary` (section 14.1). A cue inside the range of an earlier one belongs to it ("ausgenommen A einschließlich B"); a cue set off by commas after a conjunction ("sowie, soweit anwendbar, der Umwelt") qualifies that conjunct only and is none; a bare cue is none. A lead that hands over to list items ("T umfasst insbesondere:", "T sind auch 1. … 2. …", "X gelten als T, wenn 1. … 2. …") gives one qualification per item. |
| `provenance` | Anchor element, every element the text or notes came from (document order), the printed markers from the top unit down to the anchor (`citation`), the PDF pages and the anchor's first page |
| `scope` | `kind`: `document`, `part`, `annex`, `section`, `clause`, `paragraph` (§, Artikel, Article, Absatz) or `sentence`. `governsElementId` is `null` for the document. `basis` is `text` (an explicit phrase such as "im Sinne dieses Absatzes" or "for the purposes of this Annex", given in `phrase`), `structure` (from position: annex, a later top-level part, a formula legend) or `default` (an embedded definition without a phrase; uncertain). `status` (`explicit`, `inferred`, `unresolved`) and `evidence` say how certain the scope is and why (section 11.4). |
| `references` | Internal: Legal JSON `crossReferences` inside the text, with their `targetElementId` and `status`, and "im Sinne des § 3"-style references; these are resolved through the printed markers (`targetElementId`, `status: resolved`). External: the cited act or standard in `target` ("im Sinne der Verordnung …", "as defined in", "has the meaning given in …"). |
| `method` | The rules that produced the definition (for example `quoted-term`, `copula-lenient`, `klammer`, `unter-versteht-man`, `formula-legend`) |
| `uncertainty` | `spans_pages`, `scope_default`, `abbreviation`, `duplicate_term`, `deeming`, `extension`, `missing_definition_text`, `ambiguous_term`, `external_definition` |
| `sameTermIds` | Ids of the other definitions with the same normalised term |
| `context` | What the surrounding text says about the definition, each item verbatim with its location (section 11). Optional fields are left out when empty. |
| `importedDefinitions` | Whole definition sets taken over by reference: "the terms and definitions given in ISO 99778 apply", "Begriffe nach DIN 99071", "In addition to the definitions in Regulation (EU) …", "Der Begriff … bestimmt sich nach …" |

Rules the model and the tests enforce:
- **No invented or completed text.** A term entry without definition text is written with `text: ""`, no parts and `missing_definition_text`. It is never filled in.
- **No merging.** Definitions with the same normalised term are kept separately, with their own scope and text. They are linked through `sameTermIds` and flagged `duplicate_term`. Two singular definitions of "Quirlwerk" in § 2 and in Teil 2 stay two entries with different scopes. Only an exact repetition of the same Klammerdefinition in the same division is dropped, because it uses the term rather than defining it.
- **Unknown fields are refused** by both the model and the schema.

## 4. Lifecycle

1. **When it runs.** `pipeline._run_structured` calls `_definitions(out_dir)` directly after `_legal_json(model, out_dir)`, which writes `document.json`. This runs in the same processing worker, before the job is marked completed. It reads the written `document.json` (the public contract), not the internal model, and does not touch Docling output. It takes less than 0.35 s for the largest benchmark document.
2. **Where it is stored.** `definitions.json` and `definitions_status.json` go in the job directory next to `document.json`, under `ODOS_STORAGE_DIR` with database persistence. The job summary in PostgreSQL gets `definitions_status` (`current` or `failed`), `definitions_count` and, on failure, `definitions_error`. The database schema is unchanged, as with rule extraction. The summary records the state at processing time; the status endpoint gives the current one.
3. **Which Legal JSON.** The *effective* Legal JSON is `document.json` with the text edits of its structure review (`legal_structure_reviews.working_document`). Recording a review decision writes no other file. Definitions follow lazily: they are extracted again on the next request.
4. **How stale definitions are prevented.** Every read compares the stored `legalJsonSha256`, `legalJsonSource`, `extractor.version` and `$schema` with the current effective Legal JSON, the installed extractor and the published schema. If any differs, extraction runs again from the Legal JSON before the API answers. Only the current schema and extractor are supported; a stored file is never migrated or read as an older version. The same applies to the file route `GET /api/jobs/{id}/files/definitions.json`. A damaged or foreign `definitions.json` is never served. Documents processed before this feature get their definitions on the first request.
5. **Failures.** An extraction error is logged and recorded in `definitions_status.json` (`state: failed`, error code and message). `definitions.json` is removed, so no definitions of an older text remain. The document stays `completed`. A later request tries again. If `document.json` was produced again while a structure review of the previous text exists, definitions are refused with `structure_review_outdated` (409), exactly as the structure review itself is.
6. **Atomic writes.** Both files are written to a temporary file and renamed (`llm.inputs.artifacts._write`). In the API, extraction runs under the job lock, like the reviewed Legal JSON.
7. **Status states.** `current` (stored file matches), `stale` (a file or record exists for another text or extractor), `missing` (never extracted) and `failed` (the last extraction for this text failed).

## 5. API

Only for `completed` jobs (otherwise `409`); `404` for unknown jobs. These endpoints use no database tables of their own, so they also work without persistence.

| Method and route | Purpose |
|---|---|
| `GET /api/jobs/{id}/definitions` | The Definitions JSON of the current effective Legal JSON; extracted first when it is not current |
| `GET /api/jobs/{id}/definitions/status` | `state`, `file`, `schema`, `extractorVersion`, `legalJsonSha256`, `legalJsonSource`, `count`, `generatedAt` and `error`, without extracting |
| `POST /api/jobs/{id}/definitions/regenerate[?force=true]` | Extract again if not current (`force`: in any case); returns the new status |
| `GET /api/jobs/{id}/files/definitions.json[?download=true]` | The same document as a result file; the download is named `<pdf name>.definitions.json` |

Errors carry `detail` (a sentence) and `code`:
- `legal_json_missing` (404)
- `legal_json_unreadable` (422, also for a damaged structure-review state)
- `structure_review_outdated` (409)
- `extraction_failed` (500)

## 6. What is recognised

| Where | Forms |
|---|---|
| Definition units | A heading such as "Begriffsbestimmungen", "Begriffe", "Definitionen", "Terms and definitions", "Symbole", "Formelzeichen" or "Abbreviated terms". An introducing sentence such as "Im Sinne dieses Gesetzes ist/sind/bezeichnet:", "gelten folgende Begriffsbestimmungen" or "the following definitions apply". Technical-standard `definition` nodes. |
| Unit items | „X“ bezeichnet/ist … and ‘X’ means …; „X“ oder „Y“ as aliases; "Ein „X“ ist …"; "bezeichnet der Ausdruck „X“"; labels "X: …"; provisions made of definition sentences ("X sind …", "X ist, wer …", "X umfasst …", "Zur X gehören …", "… gelten als X"); "Unter X versteht man / ist … zu verstehen"; lists deemed by "gelten als X:"; symbol lines and dash items; symbol tables (first column headed Symbol, Formelzeichen, Abkürzung, …); formula legends (the `variables` of a formula node) |
| Embedded, anywhere else | Copula sentences with guards; "X im Sinne dieses Gesetzes ist/sind"; "Im Sinne dieses Absatzes ist X …"; "Für die Zwecke dieser Verordnung ist X auch, wer …"; "Unter X versteht man …"; "Bei der X handelt es sich um …"; „X“ bezeichnet …; "… als „X“ bezeichnet"; "gilt als „X“"; "a ‘X’ is a …"; ‘X’ means / shall mean / has the meaning …; "the expression ‘X’ shall be understood as …"; "In this clause, a X is a …" |
| Parenthetical | Klammerdefinitionen "… (Aufsichtsstelle)" (abbreviations, identifiers, citations and enumerations are excluded); "(im Folgenden „X“)"; "(hereinafter ‘X’)"; quoted designations "(‘the Registry’)" |
| Further families (section 13.2) | Symbol legends in running text ("Dabei ist …", "Hierin bedeuten …", "wobei …", "where W is …"); scoped and inverted forms ("Im Sinne dieser Vorschrift sind Klangräume Räume, die …"); "Als X wird Y bezeichnet" and "Y wird als X bezeichnet" without quotes; deemings "Als X gilt …", "… gilt als X" as supplements; adjective definitions ("… ist dicht, wenn …", "… is considered sealed when …"); "bedeutet"; English "X, as used in this Y, means", "The term X denotes", "In this Annex, ‘X’ means", "… includes …"; the generic English copula "A glow meter is an …"; lowercase and German-quoted designations; unquoted "im Folgenden X" and "nachfolgend X genannt"; definitions tables with a term column; labels with a bracketed short form "X (XY): …"; admitted-term and symbol lines of terminology entries. Cue forms such as "Als X gilt" are also read inside definitions units. |

## 7. Quality

- **Tests** (all content invented):
  - `backend/tests/definitions/test_definitions_extraction.py`: German law, EU English and technical standards. It covers numbered, lettered and nested items; separate term and definition elements; embedded, multi-sentence and parenthetical definitions; scope, exceptions, conditions and inclusions; cross-references; external definitions and imports; duplicate terms; missing and ambiguous entries; soft hyphens; verbatim ranges; stable ids; empty documents; and schema drift and validation.
  - `test_definitions_patterns.py`: one invented sentence per pattern, plus look-alikes that must not match.
  - `test_definitions_lifecycle.py`: automatic extraction after processing; stale results after reviewed edits and extractor changes; regeneration of an artifact of another schema or extractor version; failure handling; the API; and persistence across an API restart with PostgreSQL.
  - `test_definitions_context.py`: the context layer and citation resolution (section 11) on an invented German act and an invented ISO-style standard (both through the real parser) and an English EU-style act.
  - `test_definitions_quality.py`: the behaviour of section 12 on invented acts: antecedents of designations, clause and elliptical designations, negated antecedents, short forms inside quoted terms, statements in definition form, the end of the defining expression, categories, local scope and split words.
  - `test_definitions_families.py`: the construct families of section 13.2, one invented provision per family, with the look-alikes that must not become definitions.
- **Benchmark:** see [definition-extraction-benchmark.md, section 11](definition-extraction-benchmark.md#11-phase-2-the-production-module). On the frozen Phase 1 reference the production module equals tuned Approach A (334 of 336 strict). On a new held-out set written before it ran, strict F1 is 0.957 (precision 1.0, recall 0.917). The context layer has its own benchmark ([section 12](definition-extraction-benchmark.md#12-context-enrichment-definitions-json-11)); it leaves these figures unchanged.

## 8. Limitations

- **Wordings without a rule** (checked on invented sentences):
  - „X“ followed directly by a definition without an article ("bezeichnet „Referenzluft“ Luft mit …", also with "bedeutet");
  - an import worded "Für den Begriff … gilt § …";
  - "X sind auch Y" as an item of a definitions unit;
  - a unit item without a colon or connector ("Klangstunde jede Stunde, in der …");
  - a table whose second column is a description ("Bauart | Beschreibung") rather than a definition column;
  - a second definition after a semicolon in the same sentence ("…; a fine grid is any other grid").

  These stay in the text but are not found as definitions. Lowercase quoted designations, English copula definitions of lowercase terms and "bedeutet" with an article have rules (section 13).
- **Statements in definition form.** Status rules ("Die Beamten … sind Beamte des Bundes"), role assignments, stative passives and statements about several subjects are set aside as `diagnostics` (section 12.3). Wordings outside these patterns can still be read as definitions; `method` shows which rule produced them.
- **Inflection:** `citationForm` changes adjective endings only; a dative plural noun stays inflected.
- **Scope is a reading of the structure.** Nested definition units inside annexes, and the first top-level part being the general part, are structural assumptions (`basis: structure`). Embedded definitions without a scope phrase default to the document and are flagged. `scope.status` says whether the scope is stated, inferred or unresolved (section 11.4).
- **Granularity:** qualifications end at the next semicolon or the end of their sentence; a qualification spanning several sentences is cut there. Provenance goes down to Legal JSON elements and pages; there are no bounding boxes, because `document.json` has none.
- **Language reach** (section 1): there is no English legislation profile, so English legal patterns are tested on simulated Legal JSON only.
- **Benchmark size:** the real-document benchmark is small (14 documents, 4 technical-standard samples with few definitions) and annotated by one person. See the benchmark limitations.

## 9. Differences from the proposal

| Proposal | Implementation | Why |
|---|---|---|
| `documentId` in the file and in the id hash | Neither | A job id differs between uploads of the same PDF and is unknown to the CLI. Ids are unique per document and stable across regeneration. |
| `term.original` overwritten by the citation form | Both kept | As written vs nominative |
| `signals` | `method` | The rules that produced the entry |
| `reviewStatus`, a definitions review state | Not implemented | No definitions review yet; ids are stable for it |
| Separate `patterns_de.py` / `patterns_en.py`, `units.py`, `extract.py` | `patterns.py`, `structure.py`, `extractor.py` | Both languages share most rules |
| Database columns (migration `004`) | Job directory plus summary keys | Same as rule extraction; no migration; the file lives with `document.json` |
| Served later | Served now (`/definitions`, status, regenerate, file route) | Requested for Phase 2; the frontend followed (section 10) |
| — | `parts`, `qualifications`, `citation`, `scope.phrase`, `sameTermIds`, formula legends, `missing_definition_text`, `ambiguous_term` | Verbatim ranges, qualifications and same-term links were part of the Phase 2 requirements |

The ontology mapping in the proposal (section 5) still applies. Separate concepts with the same label stay separate: `sameTermIds` says where to look, and `scope` says why they differ.

## 10. Frontend: the Definitions tab

Document Review has a **Definitions** tab between *Legal structure* and *Artifacts*. The original PDF stays on the left. Nothing has to be started or approved, and *Continue to Rule Extraction* does not depend on it. There is no editing, approval or rejection of definitions and no ontology mapping. The rule extraction reads the same document: each part of the text is given the terms it uses, with what they mean ([bedrock-rule-extraction.md](bedrock-rule-extraction.md#context-of-a-chunk)).

| File in `frontend/src/demo/` | Responsibility |
|---|---|
| `definitions.ts` | Types of Definitions JSON 1.3, labels and explanations, the context sections, search and filters. `definitionsSchema.test.ts` keeps the labels and sections equal to the schema's enums. |
| `useDefinitions.ts` | Loading, regeneration and stale protection for one job |
| `DefinitionsPanel.tsx`, `definitions.css` | The view |
| `live.ts` | The four requests; error bodies are read for their `code` |

### What it shows

- **Summary:** total, explicit (`location: dedicated`), embedded and *with notes*. Each number is also a filter.
- **With notes** (assumptions, uncertainties or extraction limitations, not necessarily wrong definitions) is a grouping of the frontend, not part of the format: `missing_definition_text`, `ambiguous_term`, `scope_default`, `duplicate_term` and `external_definition`. `abbreviation`, `spans_pages`, `deeming` and `extension` only describe a definition. `scope_default` counts only while the scope is `unresolved`; with `scope.status: inferred` it is shown as *Scope inferred*, with its reasons, and not as a problem. Colours: explicit teal, embedded blue, designations and open interpretation (ambiguity, *Check* context items) purple, the other notes blue-grey. Yellow is reserved for missing or incomplete extraction (`ambiguous_term`, `missing_definition_text`, the reasons `missing_definiens` and `elliptical_antecedent`).
- **Search** over term, citation form, aliases and definition text; **filters** by definition type (location or kind) and by uncertainty.
- **Cards** in the order of the document. Collapsed: term, citation form, citation, pages, category, indicators, the number of context items and the defining expression (section 12.8) instead of the start of the source statement. Expanded: the verbatim text, an explanation of each indicator, scope with its status and evidence, qualifications, references, other definitions of the same term, the context sections (section 11.6), notes and technical details.
- A missing definition text and an assumed scope are said in words. Same terms are listed separately and linked.
- The view states that the definitions are not verified or approved and may be missing or incomplete.
- **PDF:** expanding a card or choosing a page or *Show in PDF* goes to the page and highlights the source elements, using the boxes of the DocumentModel (element ids are the Legal JSON ids).
- **JSON:** the complete document in the shared JSON viewer, and *Download JSON* (`<pdf name>.definitions.json`). An error response is shown, never saved as a file.
- *Definitions taken over from other documents* lists `importedDefinitions`; they are not counted.

### States and stale protection

Each time the tab is shown, the frontend asks for the status before it shows anything, so a text correction made in the structure review appears without a manual step. While it waits it says why (checking, extracting for the first time, extracting again after a change). A loaded document is accepted only if its `legalJsonSha256` equals the status read after it. A response that arrives after another document was opened, or after the tab was left, is aborted and dropped.

| Situation | View |
|---|---|
| No definitions in the document | "No definitions were found in this document." |
| Last extraction failed | The recorded message and *Try extracting again* (forced regeneration). Nothing older is shown. |
| `structure_review_outdated`, `legal_json_missing`, `legal_json_unreadable` | The reason and *Check again* |
| Backend unreachable | *ODOS could not be reached* and *Check again* |
| A result without a backend job | Definitions are available only for processed documents |

*Extract again* in the ready view forces a regeneration.

### Tests

`definitions.test.tsx` and `definitionsSchema.test.ts` (Vitest, fictional fixtures in `definitionsTestData.ts`), and `frontend/e2e/definitions.spec.ts`: an invented law processed by the real API, parser, extractor and PostgreSQL, with PDF navigation, search, filters, download, regeneration, a structure-review correction, a second document and a reload.

### Limitations of the view

- PDF highlights cover whole elements, not the exact characters of the definition. After a text correction the highlighted PDF text is the uncorrected original.
- Staleness is checked when the tab is shown. A change made elsewhere while the tab stays open appears after leaving and returning, or after *Extract again*.
- Citations are shown as the backend joins the printed markers; for numbered term entries of a technical standard this repeats the clause number ("3 3.1").
- The list and the JSON viewer render the whole document at once; very large definition sets were not measured.
- Search term, filters and expanded cards survive switching tabs, but not leaving Document Review.


## 11. Context enrichment

A defining sentence alone can lose meaning:
- a later sentence may say what does *not* count as the term;
- a quantity defined in one sentence may be measured, added to or renamed by a symbol in the next;
- a provision may cite the definition or apply it to something else.

Context enrichment records these statements next to each definition. The definition text is unchanged and none of these statements is interpreted. `odos.definitions.context` reads only the Legal JSON: its hierarchy, sentences, printed markers and wording. It contains no document names, section numbers, terms, formulas or variables, and it adds no dependency. Obligations and calculations stay with Rule JSON; context items only point to them.

### 11.1 What is context and what is not

- **The definition stays the definition.** `text` and `parts` stay the verbatim statement. Context is a separate list, and a neighbouring sentence is not context just because it is near.
- **Requirements are usage, not meaning.** "Glimmtürme müssen jährlich geprüft werden" is not context; it belongs to Rule JSON.
- **Applicability is not meaning.** "Dieses Gesetz gilt nicht für …", "findet keine Anwendung auf …" and "shall not apply to …" are never exclusions. "Gilt auch für …" (a normative extension) is never an inclusion. An exception to a requirement ("Die Sätze 1 bis 3 gelten nicht für …") is not an exception to a definition.
- **An exclusion needs the term as the negated predicate.** "X sind keine T", "X gelten nicht als T" and "X shall not be considered as T" are exclusions. A negated adjective or verb ("… ist nicht erforderlich") is not one.
- **An inclusion needs a membership verb** ("Hierzu zählen", "Zu diesen gehören", "T umfasst auch", "a non-exhaustive list of T"). "Auch" next to the term is not enough.
- **A deeming extends the term.** "Als T gelten auch …", "X gelten auch als T" and "X also count as T" are `supplementary_definition`: they add cases beyond the definition, they do not list members of it.
- **An occurring term is not a semantic relation.**
  - A link that rests only on a term or symbol occurring is marked `lexical`.
  - It is made only inside the scope of the target definition: a term defined "im Sinne dieses Absatzes" is not linked from other paragraphs.
  - An explicit citation ("Höhe nach Absatz 3 Satz 2", "as defined in point (1) of Article 2", "(3.1)") crosses scope boundaries and is `explicit`.
- **An exclusion inside the definition text** becomes a qualification of kind `exclusion`, not a context item.
- **Calculations are pointers.**
  - A sentence that measures, adds to or derives from the defined quantity is a `calculation` of certainty `candidate`.
  - A symbol declared for the result ("Das sich ergebende Maß ist G") is a `result_symbol`, also a `candidate`. It is related to the term, not identical with it.
  - Nothing is computed.
- **Citations are resolved through printed markers.**
  - Relative citations resolve inside the citing provision ("Absatz 3 Satz 2" in § 35 means § 35 (3) S. 2).
  - A citation followed by another act or standard ("§ 2 Absatz 1 des … Gesetzes", "Article 3 of Directive …") is external and never linked to this document.
  - A citation of a unit with several definitions links only to the definitions whose term the citing sentence names.

### 11.2 Context types

| Section in the view | `type` | Meaning | Typical wording | Certainty |
|---|---|---|---|---|
| Definition context | `qualification` | A statement that conditions the definition without being part of its text: the notes after a formula legend | position in the legend | structural |
| | `supplementary_definition` | The meaning is completed or extended from elsewhere | "Der Begriff der T bestimmt sich im Übrigen nach …", "Als T gelten auch …", "X also count as T" | explicit |
| Exclusions and inclusions | `exclusion` | Something is said not to be the term | "X sind keine T", "X gelten nicht als T", "is not a T", "T does not include" | explicit |
| | `inclusion` | Something is said to belong to the term, outside its text | "Hierzu zählen" (structural: an anaphor), "Zu den T gehören insbesondere", "zählt auch mit" | explicit, structural |
| | `distinction` | The term is said not to be something else | "T ist kein …", "T is not a …" | explicit |
| Related definitions | `uses_definition` | The definition text uses another defined term within that term's scope | a resolved citation ("(3.1)", "im Sinne des § 2") or the term itself | explicit, lexical |
| | `extends` | A definition of the same term adds to another one | "auch", "also", deeming | explicit |
| | `local_redefinition` | A definition of the same term for a narrower stated scope | "Im Sinne dieses Anhangs ist T …" without "auch" | structural |
| Symbols and calculation references | `denotes` | A symbol names a defined term | "z is the datum offset", "SYM (Term)" | explicit |
| | `formula` | The symbol occurs in a formula | the formula's `variables` (explicit), a token of the expression (lexical) | explicit, lexical |
| | `symbol_usage` | A symbol is used in a provision | "0,5 G", "2/3 von R e/t", "the corrected count N" | lexical |
| | `calculation` | A sentence measures, adds to or derives from the defined quantity | "bemisst sich nach", "hinzugerechnet", "is calculated from", a following "Andernfalls"/"Otherwise" | candidate |
| | `result_symbol` | A symbol is declared for a result derived from the defined quantity | "Das sich ergebende Maß ist G", "The resulting value is denoted X" | candidate |
| Related provisions | `cited_by` | A provision cites the definition's location (sentence, unit or numbered item) | "im Sinne des § 2 Absatz 1 Nummer 1", "nach § 3 Absatz 1 Satz 2", "Siehe 3.3", "as defined in point (1) of Article 2" | explicit |
| | `applies_accordingly` | A provision applies a range containing the definition to something else | "Die Sätze 1 bis 4 gelten für … entsprechend", "apply mutatis mutandis" | explicit |

| Certainty | Meaning | Shown as |
|---|---|---|
| `explicit` | The text says it. | *Stated* |
| `structural` | Follows from position: right after the definition, in its legend, a narrower scope phrase. | *From structure* |
| `lexical` | The term or symbol occurs. Likely related, not semantically confirmed. | *Term occurs* |
| `candidate` | A possible relationship that needs a person's interpretation. | *Check* |

### 11.3 The item format

| Field | Rule |
|---|---|
| `type`, `certainty` | Section 11.2 |
| `text` | **Verbatim** evidence: the sentence, words or formula at `elementId` `[start, end)`, code points of the element's Legal JSON `text` (`null` range for a table row). A sentence keeps its printed number ("2 Als Turmwarte gelten auch …"). |
| `elementId`, `sentenceId` | The evidence's Legal JSON element, and its sentence where the document has `sentences` |
| `citation`, `page` | Printed markers and first PDF page of the evidence's element, so the view can name it and go there |
| `targetDefinitionId` | The related definition (`uses_definition`, `extends`, `local_redefinition`, `denotes`) |
| `targetElementId` | The formula, or the cited element (`cited_by`, `applies_accordingly`) |
| `symbol` | The symbol (`formula`, `symbol_usage`, `result_symbol`) |

Optional fields are left out when empty. The Legal JSON is not copied into the definitions: an item holds its evidence range and ids, nothing more. Items are ordered by type, in the schema's order (which follows the sections of the view), then by document order. Repeated runs give identical output.

### 11.4 Scope status and evidence

Each definition has a scope (`kind`, `governsElementId`, `basis`). `status` and `evidence` say how certain that scope is, without changing it:

| `status` | When | `evidence` |
|---|---|---|
| `explicit` | A scope phrase ("Im Sinne dieses Gesetzes", "for the purposes of this Annex") | `phrase`: the phrase and the element it stands in |
| `inferred` | A definitions unit, annex, division or formula legend by position; or an embedded definition without a phrase whose term is used outside the provision that defines it, or that carries a forward phrase ("hereinafter", "im Folgenden") | `structure` (the unit and its title), `used_outside` (where, and in how many sentences), `forward_reference` |
| `unresolved` | An embedded definition without a phrase that nothing settles: its term is not used outside its provision, or its text uses a term defined only for a narrower scope | `depends_on_local` (the narrower definition), possibly `used_outside` |

`same_term` evidence names other definitions of the term when the scope rests on no phrase or structure. **Inferred is not an error.** Scope is never silently widened to the document: an embedded definition keeps `basis: default` and its `scope_default` flag, and `status` says whether its use supports the reading. The view shows an inferred scope as information with its reasons. Only an unresolved one counts as a note.

### 11.5 Regeneration

Context and scope status are part of every definition. A stored file of another schema or extractor version is extracted again from the Legal JSON (section 4). Definition ids do not depend on context.

### 11.6 The view

The expanded card keeps the definition text at the top, set apart. Below scope, qualifications and references it shows up to five collapsible sections, each with a hint and the number of its items. A section without items is not shown.

| Section | Types | Open at first |
|---|---|---|
| Definition context | `qualification`, `supplementary_definition` | yes |
| Exclusions and inclusions | `exclusion`, `inclusion`, `distinction` | yes |
| Related definitions | `uses_definition`, `extends`, `local_redefinition` | no |
| Symbols and calculation references | `denotes`, `formula`, `symbol_usage`, `calculation`, `result_symbol` (hint: the calculation itself belongs to the rules) | no |
| Related provisions | `cited_by`, `applies_accordingly` | no |

Each row shows:
- the relation ("Excludes", "Uses", "Calculation", "Cited in", …);
- the certainty badge with its explanation;
- the related definition as a link, where there is one;
- the symbol;
- the verbatim quote;
- the citation;
- *Show in PDF*, which goes to the page of the evidence and highlights its element.

The collapsed card says only how many context items there are. Scope shows its status:
- an explicit scope can show its wording in the PDF;
- an inferred scope lists its reasons;
- an unresolved scope says why and links the narrower definition it depends on.

Search, filters, JSON view and download, PDF navigation and stale protection work as in section 10.

### 11.7 Example

An invented act (`backend/tests/definitions/test_definitions_context.py`) contains these provisions:
- § 2 (1) 1.: "Glimmtürme: erdachte Türme, die nachts schwach leuchten;"
- § 2 (2) S. 1: "Leuchtsäulen aus Papier gelten nicht als Glimmtürme."
- § 3 (1): "1 Der Schutzabstand bemisst sich nach der Glimmhöhe. 2 Glimmhöhe ist das Maß vom Boden bis zur Spitze des Glimmturms. 3 Antennen werden der Glimmhöhe hinzugerechnet. 4 Die Sätze 1 bis 3 gelten für Glimmmasten entsprechend. 5 Das sich ergebende Maß ist G."
- § 3 (2): "Der Schutzabstand beträgt 0,5 G, mindestens 3 m."

The statement of "Glimmhöhe" is one sentence: § 3 (1) S. 2, with `scope_default`. Its context is (abridged; every item also has `elementId`, `start`, `end`, `citation` and `page`):

```json
"scope": { "kind": "document", "governsElementId": null, "basis": "default", "phrase": null,
           "status": "inferred", "evidence": [{ "type": "used_outside", "elementId": "doc/par-4/abs-2", "count": 1 }] },
"context": [
  { "type": "uses_definition", "certainty": "lexical", "text": "Glimmturms", "targetDefinitionId": "def-75fab653e7b9d32c" },
  { "type": "symbol_usage", "certainty": "lexical", "symbol": "G", "text": "Der Schutzabstand beträgt 0,5 G, mindestens 3 m." },
  { "type": "calculation", "certainty": "candidate", "text": "1 Der Schutzabstand bemisst sich nach der Glimmhöhe." },
  { "type": "calculation", "certainty": "candidate", "text": "3 Antennen werden der Glimmhöhe hinzugerechnet." },
  { "type": "result_symbol", "certainty": "candidate", "symbol": "G", "text": "5 Das sich ergebende Maß ist G." },
  { "type": "cited_by", "certainty": "explicit", "text": "Die Glimmhöhe nach § 3 Absatz 1 Satz 2 darf 40 m nicht überschreiten.", "targetElementId": "doc/par-3/abs-1" },
  { "type": "applies_accordingly", "certainty": "explicit", "text": "4 Die Sätze 1 bis 3 gelten für Glimmmasten entsprechend." }
]
```

"Glimmtürme" gets `{ "type": "exclusion", "certainty": "explicit", "text": "1 Leuchtsäulen aus Papier gelten nicht als Glimmtürme." }`, and its scope is `explicit` with the phrase "Im Sinne dieses Gesetzes". "Es gilt nicht für Glimmtürme auf Schiffen" (applicability) and "Glimmtürme müssen jährlich geprüft werden" (an obligation) are not context. An extractor without this check would also read "gelten nicht als Glimmtürme" as a second, deeming definition of the term. 1.1 rejects a negated deeming.

### 11.8 Cost

On the 11 PDF-derived documents of the benchmark corpus, extraction with context takes 1.55 s in total instead of 0.51 s (best of three runs). The slowest is the largest EU regulation, at 0.45 s. The files grow by 46 % in total (21–82 % per document). Details are in the [benchmark, section 12](definition-extraction-benchmark.md#12-context-enrichment-definitions-json-11).

### 11.9 Limitations

- **Cue-dependent types use a closed lexicon.** `calculation`, `result_symbol`, `applies_accordingly`, `supplementary_definition` and some inclusions are found only through known wordings. On a blind held-out set their recall dropped clearly; explicit structural relations held (benchmark, section 12). Missed wordings include "sinngemäß" without "gelten", "richtet sich nach", "wird … bestimmt", "Das Ergebnis wird als h bezeichnet", "Ergänzend zu … gelten für den Begriff" and "the term … also covers".
- **Continuation sentences that do not name the term** ("Ist der Sockel begehbar, …") are not linked, except after "Andernfalls/Sonst/Otherwise".
- **A meaning-changing sentence without a cue** (for example a date that "verschiebt sich" on a holiday) is not recognised.
- **An exclusion whose subject contains the term itself** ("A reading taken by hand is not a reading within the meaning of 3.3") is not recognised.
- **Article-level application of an embedded definition** ("Artikel 4 gilt … entsprechend") is not linked when the citing sentence does not name the term, so that a citation of a large unit is not taken for a citation of each definition in it.
- **Scope phrases of terms clauses differ by language.** "For the purposes of this document, the following terms and definitions apply" is read as a scope phrase (`explicit`), while "Für die Anwendung dieses Dokuments gelten die folgenden Begriffe" gives `inferred` (structure).
- **Citations depend on the parser's markers.** A list item whose number the parser kept outside its text cannot be cited. A citation of a unit with several definitions links only where the term is named.
- **Lexical links are not semantic.** Inflection is matched loosely (suffix stripping), so a compound or a homonym can link wrongly. Such links are always `lexical`.
- **Only provisions are read.** Tables are read for symbols, not for exclusions or calculations.
- **The view highlights whole elements**, not the quoted characters.

## 12. The defining expression and deterministic validation

Definition extraction runs automatically, like Legal JSON extraction. Nothing is reviewed, approved, edited or rejected by a person, and nothing waits for one. Validation results and diagnostics are recorded for transparency and never block processing. The Definitions tab stays a read-only inspection view.

### 12.1 Why

An audit of an earlier development stage on all benchmark documents (344 definitions) found the following:
- **The definition text was a source statement, not a definition.**
  - For 38 of 61 parenthetical designations, `text` was a whole requirement sentence. Example: for "(Brandausbreitung)", it was "Bauliche Anlagen sind so … zu errichten, dass … vorgebeugt wird …".
  - 7 provisions kept later requirement sentences inside the definition.
- **8 aliases and abbreviations were separate definitions.**
- **7 terms carried their abbreviation or symbol.** Example: „maximal zulässiger Druck (PS)“ as one term.
- **9 candidates were no definitions at all.** Examples: status rules, role assignments, "sind … beigefügt".
- **60 texts contained PDF soft-hyphen splits.**

ODOS keeps `text` and `parts` as the verbatim source statement and adds the exact defining expression inside it.

### 12.2 Fields

| Field | Content |
|---|---|
| `category` | `definition` (says what the term means), `designation` (introduces the term as a name for an expression of the running text, "… der Ausbreitung von Glut und Asche (Glutausbreitung)"), `alias` (another name for a full form, adding no meaning), `symbol`, `supplementary` (adds cases or deems something to be the term: "auch", "gilt als", "insbesondere auch") |
| `definiens` | The defining expression: `text` and verbatim `parts` (element, offsets) inside the source statement, and `normalizedText`. A table cell is addressed by `row` and `column` (then `start = end = 0`). `null` for an alias (its term is the full form) and when none could be separated (then `validation.reasons` has `missing_definiens`). |
| `designates` | Designations only. `phrase`: a noun phrase. `clause`: the content of a whole clause; always `ambiguous`. |
| `term.designations` | The aliases with their type: `abbreviation`, `symbol` (used with operators or after its quantity in the document, "PS · V"), `synonym`, `short_form`, `full_form` or `null`, and their offsets when written in the source. Case is kept. |
| `validation` | `status` `confirmed` or `ambiguous`, with `reasons` (section 12.3) |
| `normalizedText` | Of `text` (and of `definiens`): soft hyphens removed, and a word split by a stray space joined where the joined word occurs unsplit in the same document and the first piece occurs nowhere on its own ("Nutzungseinhei ten" → "Nutzungseinheiten"). `null` when nothing changes. The verbatim text and its offsets stay authoritative. |
| `diagnostics` (top level) | Candidates the rules found and set aside, each with `term`, `reason`, `rule` and its verbatim source range. They are not definitions and are not counted. |

### 12.3 Validation and diagnostics

All checks are deterministic and give a reason, never a score.

| `validation.reasons` (kept, `ambiguous`) | Meaning |
|---|---|
| `clause_designation` | The parenthesis closes a main clause: the finite verb is not last and nothing introduces a subordinate or relative clause ("Die Einhaltung … ist nachzuweisen (glimmtechnische Nachweise)"). The clause is the definiens. |
| `elliptical_antecedent` | The words before the parenthesis share their head noun with an earlier conjunct ("… als Bauteile zum Abschluss … oder zur Unterteilung … (innere Glimmwand)"), so the expression is incomplete |
| `tautological_designation` | The antecedent is the term itself |
| `missing_definiens` | Term found, no defining expression separated |
| `amending_text` | Stated in text that the document inserts into another act |

| `diagnostics[].reason` (set aside) | Example (invented) |
|---|---|
| `negated_antecedent` | "ohne Entnahme einer Glimmprobe (Kaltprüfung)": what is absent is not what the parenthesis names |
| `part_of_term` | the parenthesis is part of a longer term found at the same place |
| `variant_qualifier` | the same parenthesis follows different words in the document, or it carries a footnote reference of its own ("(Ämter³)" with the note "nach Landesrecht"): it names a variant, not what precedes it |
| `abbreviation_of_name` | a short form of a proper name |
| `name_of_symbol`, `designation_of_other` | the parenthesis names a symbol or another definition's term |
| `no_antecedent` | nothing before the parenthesis that it could name |
| `role_assignment` | "Gemeinsamer Vertreter … ist die oder der Landesbeauftragte" |
| `stative_passive` | "Prüfberichte sind dem Antrag beigefügt" |
| `coordinated_subjects` | "Die Prüfanleitung und die Konformitätserklärung sind … beigefügt und sind …" |
| `status_rule` | "Beamtinnen und Beamte der Glimmaufsicht sind Beamtinnen und Beamte des Landes" |
| `evaluation` | "Die Sichtprüfung ist der wichtigste Schritt …": says how important the subject is, not what it is |
| `gloss` | in a document with terminology entries, a parenthesis that only explains a word once ("Quetschen (Klemmen)") and is not used as a term afterwards |
| `term_not_used` | "Zulässig ist ein Verfahren, wenn …", "Anträge, die verspätet eingehen, gelten als Verzicht": states a condition or an effect; the document never uses the word as a term |

### 12.4 How the defining expression is found

All rules are generic: no document, section number, term, abbreviation, formula or variable appears in the code.

- **Designations.** The antecedent is the noun phrase before the parenthesis. It includes the following:
  - its attributive and coordinated adjectives;
  - genitive and prepositional attributes;
  - an article or determiner after a list comma;
  - a relative clause, also extraposed or coordinated with another noun phrase and its relative clause.
  
  A list item that is a single noun phrase and ends with the parenthesis designates the whole item.
- **Term and definition statements.** The defining expression starts after the connector (quoted term, "bezeichnet", "means", "ist", "versteht man", a label colon). It ends with the defining sentence, at a semicolon that opens a new statement (finite verb or pronoun subject), before focus particles ("insbesondere auch"), or (since extractor 1.3.1, section 15) before a closing exception or inclusion ("…, ausgenommen Behälter aus Glas", "…, including A but excluding B"), which stays in `text` and is a qualification. It continues into child list items and closing text of the same sentence. For a symbol table row, it is the meaning cell.
- **Short forms inside quoted terms.** „maximal zulässiger Glimmdruck (PG)“ gives the term "maximal zulässiger Glimmdruck" and the designation "PG". The type is `symbol` when the document uses it with operators or after its quantity, otherwise `abbreviation`. A parenthesis between a quoted term and its connector is a designation too ("‘maximum glow rate’ (Gmax) means").
- **Scope.** Explicit local wording wins: "hier", "in diesem Abschnitt", "for the purposes of this Annex" scope to that unit. A definitions unit inside an annex section scopes to that section. Use of the term elsewhere is recorded as evidence but no longer turns `unresolved` into `inferred`.

### 12.5 Example (invented)

"Glutausbreitung" (abridged):

```json
{
  "term": { "original": "Glutausbreitung", "aliases": [], "designations": [] },
  "kind": "parenthetical",
  "text": "Glimmtürme sind so zu errichten, dass der Entstehung eines Funkens und der Ausbreitung von Glut und Asche (Glutausbreitung) vorgebeugt wird.",
  "category": "designation",
  "definiens": { "text": "Ausbreitung von Glut und Asche",
                 "parts": [{ "elementId": "par-1/abs-1", "start": 75, "end": 105, "row": null, "text": "Ausbreitung von Glut und Asche" }] },
  "designates": "phrase",
  "validation": { "status": "confirmed", "reasons": [] },
  "scope": { "kind": "document", "basis": "default", "status": "unresolved" }
}
```

„maximal zulässiger Glimmdruck (PG)“ der vom Hersteller angegebene höchste Glimmdruck; gives the following:
- term "maximal zulässiger Glimmdruck";
- `designations` `[{ "text": "PG", "type": "symbol", … }]`;
- definiens "der vom Hersteller angegebene höchste Glimmdruck".

### 12.6 Related behaviour

- **An alias is listed under its full form.** "Die oder der Beauftragte für den Funkenschutz (Beauftragte)" gives the term "Beauftragte für den Funkenschutz" with the alias "Beauftragte". A short form inside a quoted term is not part of the term. The id hashes the normalised term.
- **Candidates set aside by validation are not definitions.** They are listed in `diagnostics`.
- **`scope.status` is not `inferred` from use elsewhere alone** (section 12.4).

### 12.7 Quality

See [definition-extraction-benchmark.md, section 13](definition-extraction-benchmark.md#13-quality-audit-and-definitions-json-12).
- **Main corpus:**
  - precision of confirmed definitions 0.997;
  - recall 1.0;
  - defining-expression boundary 0.994;
  - category and designation boundary 1.0;
  - provenance 1.0.
- **Blind held-out set, first run:**
  - precision 1.0;
  - recall 0.701;
  - boundary 0.904;
  - provenance 1.0.
  
  Recall on unseen wordings is the open gap.

### 12.8 The view

The Definitions tab shows these fields without any review step:
- **Collapsed card:** the category and the defining expression ("names Ausbreitung von Glut und Asche"), not the whole statement.
- **Expanded card:** the *defining expression*, then the *source statement* with the expression marked in it. It also shows:
  - the typed designations ("PG Symbol");
  - the category with its explanation;
  - scope status and evidence;
  - related definitions and context (section 11.6).
- **Ambiguous definitions** carry a tag by reason: *Clause-based designation* (`clause_designation`), *Incomplete expression* (`missing_definiens`, `elliptical_antecedent`), else *Ambiguous*. The status is unchanged, the reason is explained, and they count towards *With notes*.
- **Filters:** by category and by *Ambiguous*.
- **Not taken as definitions** is a collapsed, read-only list of `diagnostics` with their source in the PDF. They are not counted.
- **Unchanged:** PDF navigation, JSON view and download.

### 12.9 Limitations

- **Recall depends on known wordings.** On the blind set, 23 of 77 definitions were missed (extractor 1.2.1 adds rules for these families; section 13):
  - symbol legends inside running text ("where W is …"), also outside definition units;
  - lowercase quoted terms;
  - an inverted copula;
  - deeming without a cue;
  - single phrasings such as "is any", "ist hier" and "In this Annex, ‘X’ means".
- **The clause/phrase decision is syntactic.** A V2 clause is designated as a clause and marked `ambiguous`. Its meaning is not interpreted.
- **Category is decided by wording.** A designation that is in fact a synonym of an earlier term can stay a `designation`.
- **`normalizedText` joins only split words whose unsplit form occurs in the same document.** Other PDF artefacts stay.
- **The diagnostics are rules too.** A real definition that looks like a status rule or a negated antecedent is set aside: it stays visible in `diagnostics`, but it is not a definition.

## 13. Construct families and real-document verification (extractor 1.2.1)

As of 6 December 2026. Extraction stays fully automatic: there is no review, approval or editing step.

### 13.1 Why

The first blind run of 1.2 missed 23 of 77 held-out definitions (section 12.9). They were families of wording, not single sentences. Extractor 1.2.1 adds a generic rule per family and was then checked document by document on every benchmark PDF through the real pipeline. No rule names a document, section number, term, formula or variable, and no held-out sentence was copied into a rule or a test.

### 13.2 New construct families

All examples are invented; each family has a test in `test_definitions_families.py`. Six rows were extended after the first run on the blind held-out set 4 (disclosed in the benchmark, section 14.4): cue forms inside definitions units, legend lines after a cue line, terminology-entry lines, the designation after a quoted term, labels with a short form, and "includes" as a connector.

| Family | Example | Result |
|---|---|---|
| Symbol legend in running text | "Dabei ist W die Wärmemenge …", "Hierin bedeuten …", "…, wobei …", "where W is …"; also legend lines after a cue that stands on its own line | `symbol`. A symbol counts only if it occurs in the nearby formula or in the formula's `variables`. A legend line without "=" skips its symbol and connector. A formula whose legend the parser has already read (`variables`) is left to the parser. |
| Scoped and inverted | "Im Sinne dieser Vorschrift sind Klangräume Räume, die …" | `definition`; the term stands before its genus. "Vorschrift" and "provision" scope to the paragraph. |
| Reversed naming, unquoted | "Als Glimmwand wird eine Wand aus Glimmstein bezeichnet", "Eine Wand aus Funkenstein wird als Funkenwand bezeichnet", also as an item of a definitions unit | `definition`. The article stays part of the defining expression. |
| Deeming | "Als Glockenturm gilt auch …", "… gilt als Glockenstuhl", also as an item of a definitions unit | `supplementary`, flagged `deeming`. "gilt nicht als" is an exclusion and a legal fiction about a single thing is no definition; both are left out. After a fronted adverb ("Andernfalls gelten …") the subject after the verb is taken; a pronoun subject gives no defining expression. After a scope lead, the expression starts after the term. |
| Adjective definition | "Im Sinne dieses Abschnitts ist ein Klangspeicher dicht, wenn …", "a container is considered sealed when …" | The adjective is the term; the condition is its defining expression. A scope lead is required. |
| English forms | "X, as used in this Annex, means …", "The term X denotes …", "In this Annex, ‘X’ means …", "‘X’ includes …", "A glow meter is an instrument …" | `definition`; with "includes" or "also" it is `supplementary`, flagged `extension` |
| Deictic "hier/here" | "Glutausbreitung ist hier …" | The adverb is not part of the defining expression |
| Other verbs | "bedeutet", "bedeuten" | Read like "bezeichnet" |
| Designations | "„X“ (im Folgenden „Y“) eine Stelle, die …" (the parenthesis is not part of the meaning); a label "Läutanlage (LA): …"; "(‘netze’)", "(„Netze“)", "the ‘X’", "im Folgenden Prüfstelle", "nachfolgend Prüfstelle genannt", "(the Registry)" when its head repeats the preceding noun | `designation`. The antecedent starts at the noun the designation repeats; after a coordination it names all conjuncts; a designation that nominalises the clause verb designates the clause. |
| Abbreviations, synonyms, aliases | "KS Klangspeicher" in a symbol list; a term entry with an abbreviation line; a designation of a term defined elsewhere | An abbreviation is an alias with an `abbreviation` designation, not a definition; a quantity stays a symbol. A designation of a defined single-word term is its synonym. A compound of the phrase nouns is a short form. |
| Multi-sentence and enumerations | A defining sentence that ends unfinished ("… sind Anlagen, die" or "…, und") before list items | The list items join the defining expression. A parenthetical designation does not take them. |
| Tables | A table whose first column is headed "Begriff", "Benennung" or "Term" | `definition` per row; symbol tables stay symbols |
| Terminology entries | A line with an admitted term or a symbol between the entry's title and its definition ("Zusetzen", "r") | A designation (`synonym`, `symbol`), not the definition. A line followed by a note stays the definition. |
| Amending text | A definition inside a quoted insertion that spans several elements under "… wird wie folgt geändert:" | `ambiguous`, reason `amending_text`: it defines a term of the amended act |
| Sentence ends | A full stop inside an editorial bracket followed by footnote and sentence numbers (".] 3 3 Die …") | The sentence ends there. A statement after a semicolon ends the defining expression, also after a relative clause. |

Context (section 11): a supplementary definition never replaces the definition it supplements as the meaning of a term; a definition that names the narrower term only as an alternative still uses its genus; a lowercase English term inside a Title Case name is not a mention.

The technical-standard parser also changed, because the extractor can only read legends that reach the Legal JSON:
- **Spaced legend lines.** "L0 Anfangsschallpegel" is a legend line if L0 occurs in the formula. Superscript exponents no longer hide a symbol.
- **Legend read before its formula.** A legend that is printed below a formula but read before it gives the formula its `variables`. The position comes from the bounding boxes; lines printed above are never a legend.

### 13.3 Verification on real documents

- **Pipeline.** Each of the 11 benchmark PDFs went through an isolated Compose stack: upload → Docling → Legal JSON → definitions → context. Nothing was mocked, and no paid model was called. The three other benchmark documents are hand-built Legal JSON without a PDF.
- **Legal JSON.** It equals the cached benchmark corpus, except for the formula `variables` the parser fix adds and an equation number that predates this round.
- **Definitions tab.** Each document was opened next to its PDF and checked for:
  - genuine and missing definitions;
  - the isolated defining expression and the preserved source;
  - requirements read as definitions;
  - abbreviations, aliases and symbols; supplements and exclusions;
  - context and scope; multi-page and nested definitions;
  - PDF navigation and highlighting;
  - search, filters, statistics, JSON view and download.

  This is a development check, not a step for users.
- **Issues found, all fixed generically with a test:**

| Document | Issue | Root cause | Fix |
|---|---|---|---|
| Musterbauordnung | "Bauliche Anlagen" was said to use "Anlagen", which is itself defined through "bauliche Anlagen" | The genus word of a definition was read as the term of the other definition of a circular pair | A circular-genus guard in the context layer |
| Musterbauordnung | "Typenprüfung" took the following provisions | No sentence end at ".] 3 3" | Sentence splitter: a full stop inside a bracket, then footnote and sentence numbers |
| Musterbauordnung | A long enumerated defining expression was one block | Display | The expanded card lists the parts (section 13.4) |
| BDSG | "Scoring" took a requirement's list | An open sentence end attached list items to a parenthetical designation | Parentheticals never take list items |
| BDSG | "Andernfalls" became the defining expression of a deeming | A fronted adverb was read as the subject | Subject after the verb; a pronoun gives none |
| Machinery Directive 2006/42/EC | "Aufzug": the scope lead was the defining expression | Deeming after a scope lead | The expression starts after the term |
| Machinery Directive 2006/42/EC | "Lastträger" had no defining expression and was confirmed | A case-sensitive "als" gate and missing quote characters; the quoted amendment spans several elements | Gate fixed, relative clause added as a second part; amendment detection follows the quote across siblings, so it is `ambiguous: amending_text` like its neighbours |
| Machinery Regulation (EU) 2023/1230 | "unvollständige Maschine" lost its link to "Maschine" | The circular-genus guard above was too broad | It now applies only when the term stands in the genus position |
| DIN sample 1 | A formula's legend was not found | Docling read the legend before the formula | Parser: legends printed below a formula, by bounding box |

The other documents showed no new issue. The remaining ones are in section 13.5.

### 13.4 The view

- **Enumerations.** An expanded card lists a defining expression made of three or more parts from different elements, such as an enumeration, as a list of its verbatim parts. An introducing part stays in front of the list, and a closing part of another element type follows it.
- **Previews and search** use `normalizedText`, without PDF hyphenation. The expanded card stays verbatim and shows the joined reading as "Read as".
- Nothing else changed: no review step, no new interaction.

### 13.5 Limitations

- **Recall still depends on known wordings.** On the new blind set, the first run found 91 of 109 definitions (precision 1.0, defining expression exact in 93 %), and 102 of 109 after six disclosed fixes ([definition-extraction-benchmark.md, section 14](definition-extraction-benchmark.md#14-construct-families-and-real-document-verification-extractor-121)). Section 8 lists the wordings still without a rule.
- **An antecedent through a coordinated object.** In "regelt die Errichtung und den Betrieb von Anlagen, die … (Sammler)", the designation's antecedent starts at "Errichtung" instead of "Anlagen".
- **A short form of a compound's last part** ("Prüfstelle" for "Glockenprüfstelle") is found but left untyped.
- **A supplement whose defining expression is a restrictive relative clause** ("Bauteile, die …, gelten als …") is `confirmed`, although the reference expects `ambiguous`. Telling it apart needs a new validation reason, which is a schema change.
- **"With notes" counts are high** on real documents, mostly from the *Assumed scope* flag of embedded definitions.
- **Soft-hyphen artefacts** stay in the verbatim text; previews and search use `normalizedText`.
- The limitations of section 12.9 still apply.

## 14. Audit remediation (Definitions JSON 1.3, extractor 1.3.0)

An external four-phase audit (December 2026; reports, probes, reference annotations and scorers are kept unchanged as untracked `audit_*` files in the working tree) found that terms were detected far more reliably than their full meaning: on its Phase 3 benchmark the extractor detected 63 % of the reference definitions and got 41 % completely right. 1.3 implements the confirmed findings. The Phase 1 report itself was not in the working tree; its probes and results were.

### 14.1 Citations and qualification branches

| Field | Meaning |
|---|---|
| `references[]` (internal) | One reference per cited target instead of one per citation: "Artikel 1 Absatz 1 und 2" gives two references, never the parent article. `citationStatus` says whether every target the citation names was found: `resolved`, `partially_resolved` (some parts found), `unresolved` or `ambiguous`; `status` stays the status of this one target. |
| `references[]` (both kinds) | `elementId`, `start`, `end`: where the citation is written (offsets into that element's text; a citation in a table row has an `elementId` but no offsets). |
| `references[].target` (external) | Canonical: the instrument first, without inflection ("Verordnung (EU) Nr. 9999/2099 Artikel 3 Nummer 2 Buchstabe b" for "im Sinne des Artikels 3 Nummer 2 Buchstabe b der Verordnung …"). `text` stays verbatim. A definition inserted by an amendment refers to the amended provision ("§ 7 der Dunstverordnung"). |
| `qualifications[].kind` | Adds `complementary` (the other branch of a classification: "Andernfalls …", "im Übrigen sind sie …") and `supplementary` (a further branch: "Als X gilt auch …", "… are also deemed …"). |

The view labels the branches "Otherwise" and "Also covers" and marks a `partially_resolved` citation ("some cited parts were not found").

### 14.2 What changed in the extraction

- **Statements, not sentences.** A sentence right after a definition continues its statement when it types as a component of it (`semantics.role`): an exclusion ("… gehören nicht dazu", "… are excluded"), an inclusion ("Hierzu zählen …"), a supplement or the complementary branch. An anaphoric sentence after a definition or after its inclusion/exclusion becomes context of that definition.
- **Formulas.** `formulas.py` gives formula nodes and equations in running text one representation (result symbol, operand symbols, the provision). The result's name in the lead sentence designates it; legends with and without a cue ("Hierin bedeuten …", "where …", "Hierbei stehen E für …") define the operands. A symbol defined for an equation governs that provision only.
- **Citations.** Citation sets with ranges, enumerations and parts of annexes ("Anhang IV Teil A und Teil B"), equation numbers whether the equation is a formula node or a numbered text, citations in term tables, and units no longer read as clause numbers ("in 2.5 h").
- **Scope.** Explicit scope phrases decide; without one, an embedded definition gets the document scope with `scopeStatus: inferred`.
- **Validation** stays read-only metadata. There is no review step.

### 14.3 Upstream repairs

The audit traced several end-to-end failures to the PDF route, not to the extractor. Six parser repairs are described in [parsing.md](parsing.md): interleaved layout boxes ordered by the PDF text layer, lettered items in plain text, merged terminological notes, and three repairs for what the Docker (Linux) Docling extraction merges differently from the macOS one (list items inside one text item, EU preamble formulas in one item, a paragraph split into two boxes on one page). Without the last three, the EU test regulation of the benchmark was refused in Docker ("document type could not be recognized") and four definitions of the German test act were lost.

### 14.4 Quality

The Phase 3 benchmark (106 reference definitions in four PDFs and four synthetic Legal JSON documents) was inspected during the work, so its numbers are development and regression data, not an independent measurement. Scored with the unchanged frozen scorer:

| Metric | Audit baseline | 1.3, frozen Legal JSON | 1.3, PDFs reprocessed (Docker API) |
|---|---|---|---|
| Term precision | 100 % | 100 % | 99.0 % |
| Term recall | 63.2 % | 94.3 % | 98.1 % |
| Complete semantic | 40.6 % | 90.6 % | 95.3 % |
| Exact defining expression | 56.6 % | 90.6 % | 96.2 % |
| Scope | 49.1 % | 89.6 % | 93.4 % |
| Symbol and formula roles | 14.0 % | 95.3 % | 95.3 % |
| Citation sets | 7.7 % | 100 % | 92.3 % |
| Context precision / recall | 66.7 % / 36.4 % | 66.7 % / 36.4 % | 66.7 % / 36.4 % |

The audit's errata scorer (also unchanged) corrects known scoring artefacts (symbol case, alias detection, row-local relations, branch forms, contiguous cells); with it, context precision is 100 % and provenance 94.3 %. A separate versioned harness (`audit_phase3_eval_v2/`, untracked like the audit files) runs both scorers on reprocessed PDFs, reports reference-anchor drift separately (identical, relocated, restructured, unmapped) instead of silently accepting it, and has self-tests for the scorer corrections.

The frozen Legal JSON of the German test act still contains the § 1/§ 2 fusion that the parser repair removes, so the frozen scorer's anchors (and one expected citation) refer to element ids that no longer exist after reprocessing. This reference drift accounts for most of the remaining provenance failures and for the one citation set counted as wrong; it is not an extraction error. The historical Phase 1, context and quality suites did not regress.

### 14.5 Limitations

- **Conventions the audit left open** are implemented one way and documented: a parenthetical designation inside a definition is a separate alias record ("Nebelamt"), an embedded definition without a scope phrase has document scope, and list markers are not part of the defining expression. The frozen reference sometimes expects the other choice.
- **Context recall** remains 36 % on the benchmark. The seven missing relations are all defined terms used in requirements ("Betreiber sind verpflichtet, die Sammelleitungen …"), which the reference counts as `uses_definition`. In this format `uses_definition` is a dependency between definitions; a requirement is usage, not meaning (section 11.1), so these are not emitted.
- **Docling differs by platform.** The same PDF can give different item boundaries on macOS and in Docker. The repairs cover the merges seen on the benchmark PDFs; other merges can still cost structure.
- **No live LLM check.** The rule extraction (Rule JSON 3.0) was not run against a model; its offline tests pass.

### 14.6 Real-document findings (final round)

The audit's Phase 2 compared the original PDFs, Legal JSON and Definitions JSON of its corpus (the eleven benchmark PDFs, four further PDFs and 21 Legal JSON documents). All eleven PDFs and the four further ones were processed again through the PDF pipeline and every confirmed finding was checked against the new Legal JSON and Definitions JSON. Shared mechanisms added for them:

- **Branches over list items.** A lead clause that ends unfinished or with a colon hands its role to each item: "T umfasst insbesondere:" (inclusions), "T sind auch 1. … 2. …" (supplementary), "X gelten als T, wenn 1. … 2. …" (conditions of a deeming). A defining sentence that breaks off unended is continued by the dash items after it.
- **More components.** "T sind auch …", "X gelten als T", "X are deemed to be T" (supplementary); "Ein T ist erst dann …, wenn …", "only if" (condition); "T umfasst …", "Zu diesen gehören …" (inclusion); "… auch dann, wenn …" in a clause of the statement (supplementary); "ist nicht T" (exclusion, when the term follows "nicht"). A conditional clause after the definiens of a deeming is its condition; for a parenthetical designation it belongs to the surrounding rule and is not read.
- **Cue attachment.** Nested and conjunct-local cues (section 3) no longer produce overlapping or global qualifications.
- **Boundaries.** A parenthetical designation of a thing does not take the action nouns before it ("die Errichtung und den Betrieb von Anlagen, die … (Sammler)" designates the Anlagen; a designation of an action, "(Scoring)", keeps them). The relative clause after "zu verstehen," belongs to the definiens. English "is" and an inserted "for the purposes of this Annex," are not part of it. A label without its colon in a list whose other items are labelled is a definition. A fronted condition and an "im Sinne von …" phrase no longer hide an adjective deeming ("Sofern …, gilt ein N als ADJ im Sinne von …, wenn …").
- **Formulas and context.** The subject of the equation's sentence names the result ("Die Verlustrate ergibt sich aus V = …"); an inline equation ends before the sentence goes on ("… zu ermitteln"); the operands of a shared legend use only the terms of their own explanation; "im Sinne dieses Paragrafen" scopes the paragraph; a wording reference inside a longer citation is absorbed by it.

Of the confirmed findings, most are resolved. Still open or partial after this round (section 15 closes the BDSG branches, the re-classification, the footnote marker, the EMC exclusion and the clause designations): the BDSG pronoun branch ("Andernfalls gelten sie als …" stays a supplementary record with `missing_definiens`), the § 2(4) re-classification ("ist sie insoweit öffentliche Stelle"), the footnote marker inside an MBO list item (upstream), the EMC exclusion attached to the head noun "Betriebsmittel" rather than to "Bereitstellung auf dem Markt", two designations of clauses that are now `ambiguous` instead of wrong, distinction and non-application sentences inside a technical-standard entry (no qualification kind exists for them in 1.3), and diagram designations ("der erste Pfeil bezeichnet …"), which are deliberately not read. The Phase 3 benchmark and the historical suites did not change through this round, apart from the deeming relations now typed `supplementary_definition`.

## 15. Final corrections and simplification (extractor 1.3.1)

An independent final acceptance audit (December 2026; report, maintainability review, a fresh blind benchmark and six simplification proposals are kept unchanged as untracked `audit_final/` files) confirmed the deterministic architecture and named remaining semantic defects. This round fixes them and simplifies the code where that was safe. The format is Definitions JSON 1.3: no field and no enum value was added. `extractor.version` is `1.3.1`.

### 15.1 What changed in the extraction

- **What a formula result means.** A result symbol whose quantity the source names takes that quantity as its defining expression ("Die Leuchtgüte ζ wird … berechnet: ζ = H / A" gives ζ the definiens "Die Leuchtgüte"). The equation is not its meaning: it stays linked as `formula` and `result_symbol` context, and the name is the `full_form` designation. When the name is itself a defined term, the symbol `denotes` that definition and a later use of the name links to the term, once. A left side the text does not name is no definition.
- **Closing exceptions and inclusions.** A defining expression ends before a closing clause that is nothing but exceptions and inclusions, after a comma as well as after a semicolon, also when an adversative joins them ("…, einschließlich der Zugänge, aber ausgenommen die Wartungsgänge"). Each clause is a qualification of its own; the statement text keeps all of it. A predicate that only says who is not meant ("Zuverlässig … ist insbesondere nicht, wer …") is an exclusion and no defining expression: the record is `ambiguous` with `missing_definiens`.
- **Statement ownership.** A definition in an ordinary provision owns the further branch and the exclusion that follow it and name it; another term defined nearby does not inherit them. Labelled items after an open sentence ("… ist eine Lampe, die" a) … b) …) complete its defining expression, the next sentence does not. A closing sentence with a role of its own ("Andernfalls …") is not a further item of the condition list before it.
- **Deemings.** A further class that is deemed to be the term, subject first, is a `supplementary` record that `extends` the definition ("X gelten ebenfalls als T", "X also count as T"; method `also-deemed`). What a fronted condition describes and the sentence then classifies under the term is one too ("Nimmt … wahr, ist sie insoweit T im Sinne dieses Gesetzes"; `classified-as`). A deeming whose subject is a pronoun takes the class of the deeming before it as its defining expression ("Andernfalls gelten sie als T"), and that sentence is the `complementary` branch of both records. A fiction about one definite thing ("Die Anzeige gilt auch als Antrag") and a pronoun without such an antecedent are no definitions. One record per term and anchor element remains: a second branch of the same term in the same element stays a qualification of that record.
- **Designations.** A parenthetical designation of a span of time designates the stated duration ("… zehn Jahre auf (Aufbewahrungsfrist)" gives "zehn Jahre"). A designation of an action designates what is done, not who does it; it stays `ambiguous` with `clause_designation`. A second name of the entity a definition defines is that record's designation and no record of its own (diagnostic `designation_of_other`).
- **Scopes.** A scope phrase that names a division which is no element around the definition gives that kind without a governed element and `unresolved` ("Für die Zwecke dieses Anhangs" in a text the structure places in an article); it never falls back to the text element. "Dieses Abschnitts" inside an annex is the annex's numbered section. A term defined for a cited provision governs that provision ("… im Sinne von Nummer 4.1 Buchstabe a").
- **Context.** An exclusion stated with the participle of an action term's verb reaches that term as well as the class it is said of ("… gelten nicht als auf dem Markt bereitgestellte Geräte" belongs to "Bereitstellung auf dem Markt" too). The evidence of an `extends` relation is the sentence that extends. The name of a term uses the definition of its head ("Ortsfeste Kältespeicher" uses "Kältespeicher"), but not a record that only deems something to be that head: "Öffentliche Stellen des Bundes" does not use the deeming "Nimmt eine nichtöffentliche Stelle … wahr, ist sie insoweit öffentliche Stelle …" (production round, below).
- **Components.** A printed sentence number ("2 Hierzu zählen …") is no part of a qualification: like the defining expression, a component starts after it.
- **Annotated parentheses.** A parenthesis that carries a footnote reference of its own names a variant, not a designation of the words before it: "kreisangehörige Gemeinden (Ämter³)" with the note "nach Landesrecht" yields no record (diagnostic `variant_qualifier`). While the mark stood in the text, the digit had kept the parenthesis from being read at all; once the mark leaves the text (parsing.md), its recorded place (`footnotes[].references[].offset`) decides. A footnote at the end of the sentence does not.

Requirements that use a defined term are still not context of its definition (section 11.1). A separate `used_in_requirement` relation was considered as a possible input for ontology mapping; it is not part of this format.

### 15.2 Upstream

Four repairs of source identity and structure are described in [parsing.md](parsing.md): Greek letters a PDF sets in a symbol font, titled EU annexes, nested list levels that Docling flattens, and footnote reference marks inside sentences. Without them a symbol was extracted under a Latin letter, a scope "dieses Anhangs" had no annex to govern, sub-item labels stood inside defining expressions and a footnote number stood inside an exception. Two more repairs cover a merge of the Docker extraction, where a paragraph and its lettered items follow two paragraphs delivered in one item; without them that paragraph's definition was lost there. A last repair recognises page footnotes that Docling reads as body text, from the PDF's type sizes and reference marks (parsing.md); without it the Docker extraction of a German law kept footnote numbers inside its sentences ("Tageseinrichtungen 1 einschließlich …") and footnote texts inside its provisions. Three smaller repairs remove the other structural differences between the Docker and the macOS extraction that the production round found (parsing.md): interleaved boxes are matched to the text layer with line-end hyphens ignored and a cut line that the PDF prints as the next line of a number continues that number; a formula of which only the equation number was read keeps the number as its marker, not as its text; and a German "section header" that starts in lowercase is running text (a closing clause after a numbered list), not an unrecognised heading inside the last number.

### 15.3 Simplifications

The audit proposed six simplifications. Each was applied only as far as the 36 corpus documents stayed byte-identical.

| Proposal | Status |
|---|---|
| 1. Remove the match-group adapter | Done: `_explained` takes the match and the group name. |
| 2. One grammatical analysis for detection and defining expression | Partly: a pattern can hand over where the meaning starts (`Hit.after`); the two families whose connector was searched a second time use it. The other families still locate their connector in `definiens._connector_end`. Technical debt (below). |
| 3. One citation path | Not migrated. Dropping the regular-expression seed of scope citations changed three real documents (the lead "im Sinne des …" and sentence-only citations are not owned by `Citations` yet). Technical debt (below). |
| 4. Sibling navigation | Done: `Document.following_siblings`, `preceding_siblings`, `following_items`. |
| 5. Shared text primitives | Done: one letter folding (`text.folded_letters`), one token-sequence comparison in the context pass. |
| 6. Shared rule vocabularies | Done for the atoms that were duplicated (`NEGATION_WORD`, `COPULA_RULES`); the two unrelated "connector" expressions have distinct names. Semantic policies stay separate. |

**Technical debt.** Two proposals remain open because no safe implementation could be established; the production round did not start either migration.

- *One grammatical analysis* (proposal 2). Every remaining pattern family would hand its exact defining-expression span to `definiens.compute` (`Hit.after` or an explicit span), after which `definiens._connector_end` and the second connector recogniser can go. Precondition: golden offsets for every German and English rule, alias, deeming, list lead and negative copula, so that each family can be migrated on its own and checked byte for byte on the 36 corpus documents and the 15 real PDFs. Expected saving: 50–90 lines.
- *One citation path* (proposal 3). `Citations` must first own the two forms only the scope seed finds today: the lead "im Sinne des …" with its trailing levels, and citations that name a sentence only ("Satz 2"). Then the regular-expression seed of `extractor.py` can go, checked on the corpus and on the three real documents whose scopes changed in the trial.

### 15.4 Quality

Every benchmark below was inspected during the work, so all numbers are regression data, not an independent measurement. Scorers and references are unchanged.

**Final blind benchmark** (99 reference definitions in four PDFs and four Legal JSON documents), errata scorer:

| Metric | Audit | 1.3.1, audited Legal JSON | 1.3.1, PDFs processed again |
|---|---|---|---|
| Term precision / recall | 95/101, 95/99 | 96/101, 96/99 | 99/101, 99/99 |
| Complete semantic | 73/99 | 81/99 | 77/99 |
| Exact defining expression | 83/99 | 87/99 | 85/99 |
| Inclusions and exclusions found | 9/12 | 12/12 | 12/12 |
| Scope | 87/99 | 89/99 | 90/99 |
| Symbol surface, formula identity | 37/40, 9/12 | 37/40, 9/12 | 40/40, 12/12 |
| Context precision / recall | 100 % / 95.5 % | 100 % / 100 % | 100 % / 90.9 % |

Three differences between reference and output are representation, not content; the harness (`audit_final_eval/`, untracked) reports each as a separate sensitivity layer and never instead of a strict number. The reference lower-cases a sentence-initial article of a verbatim defining expression (12 items). It calls an EU article a "section" where the output calls the same element a "paragraph" (6 items). Its element ids are those of the audited Legal JSON, which the corrected parser renames (an annex is now an element). With the three neutralised, 94/99 are complete on the audited Legal JSON and 95/99 on the reprocessed PDFs, with context 44/44. What is left on the audited Legal JSON comes from that Legal JSON (three symbols it holds as Latin letters, one citation into an annex it has no element for). What is left on the reprocessed PDFs comes from the reference: two expected defining expressions contain the sub-item labels the parser now keeps as markers, and one annex scope was measured against the old structure. One item is annotation policy in both (a copula sentence in an ordinary provision that the reference classes as a designation scoped to its paragraph), as is a designation of a duration that the reference lists as a negative example.

The same four PDFs processed in the Docker image (Linux Docling, isolated stack) give the strict numbers of the last column, and 95/99 with the three layers. Context is 42/44 there after the id mapping: the Linux layout model delivers two paragraphs of an EU annex, which the PDF prints with a paragraph gap, as one element, so the id mapping finds no element for the reference id of the second and its two relations stay unmatched (production round, 15.5).

**Phase 3 benchmark** (section 14.4). Its reference expects the equation as the defining expression of a named result symbol; the final audit asked for the named quantity. Strict complete semantic therefore falls from 96/106 to 85/106 on its frozen Legal JSON: the eleven records are exactly the named results, and each still links its equation. Counted with the equation as linked context, the result is 96/106 as before; nothing else changed. With its four PDFs processed again in the Docker image, term precision and recall are 106/106 and complete semantic is 91/106 strict (101/106 before this round), 102/106 with the equation as linked context.

**Earlier suites** (own references, written before the audits; scorers and references unchanged). Every difference from the pre-audit baseline was traced to its source sentence. None is a lost definition; detection recall did not change. All are representations the audits asked for, except the defects named at the end of this paragraph, which are fixed.

- *Definitions (Phase 1, main).* Strict precision 0.952 → 0.935, strict recall 336/336 → 333/336. The three further false positives are deemings the reference does not list (it marks every deeming it lists as uncertain): "Nimmt eine nichtöffentliche Stelle … wahr, ist sie insoweit öffentliche Stelle …" (asked for by the final audit), "… gelten ebenfalls als Aufzüge im Sinne dieser Richtlinie" and "… gilt ein Stahl als ausreichend duktil im Sinne von …". Two record texts now include the sentence after the definition, which is a typed inclusion or exclusion of it ("Hierzu zählen insbesondere …", "… sind keine Fliegenden Bauten"); one no longer includes a closing obligation ("Die Fachkenntnisse sind … auf aktuellem Stand zu halten"). The two hold-out sets are unchanged.
- *Quality suites.* Boundary accuracy 0.994 → 0.971 (main), 1.0 → 0.959 (ho3): nine closing exceptions or inclusions are now qualifications outside the defining expression ("…, mit Ausnahme des Herstellers oder des Einführers"), three designations name the duration or the action. Scope kind 0.919 → 0.811 (main), 1.0 → 0.912 (ho3), 0.976 → 0.814 (ho4): all 23 differences are legend symbols of an equation, which now govern the provision that holds it (`clause`, as in both audit references) instead of the equation (`formula`). Unannotated output: the three deemings above and one named formula result ("Die Klangleistung P ist wie folgt zu berechnen: …"). Hold-out recall rose (ho3 0.948 → 0.961, ho4 0.936 → 0.963).
- *Context.* Main: required relations 191/198 → 187/198, false 25 → 30. Holdout: 43/43 → 40/43, false 1 → 6. Holdout2: 39/57 → 37/57, false 4 → 6. The differences: "Als T gelten auch …" and "X also count as T" are `supplementary_definition` and `extends` instead of `inclusion` (four statements); an inclusion or exclusion in the sentence right after a definition is a qualification of that definition instead of an `inclusion` or `exclusion` relation (four statements); an equation's result symbol carries `result_symbol` (three); an equation inside an annex that declares the symbol again is linked to that local declaration only (one); a qualification that names the quantity of its symbol is `explicit` rather than `structural` (one); three relations come from the BDSG records the audit asked for and are stated in their text. One own-name link remains debatable: the deeming "Networks operated across a border also count as beacon networks" uses "beacon" through the name of the term it extends.
- *Defects found and fixed in this comparison.* Four relations from the name of a BDSG term to the deeming "öffentliche Stelle" (main false 34 → 30), and the printed sentence number at the start of four qualifications ("2 Hierzu zählen …").

### 15.5 Limitations

- **Page footnotes need text-layer evidence.** A footnote that Docling reads as body text is recognised only from the PDF's type sizes and a raised reference mark above it (parsing.md). A footnote set in body size, one without a mark in the text, or a PDF without a text layer is not recognised; it stays body text, as before.
- **A parenthesis that names an alternative** without a footnote of its own still reads like one that names a designation: the rules cannot tell the two apart without knowing the subject matter.
- **One record per term and anchor element.** A second deeming of the same term in the same element (BDSG § 2 (5) Satz 2: "Als nichtöffentliche Stellen … gelten auch öffentliche Stellen der Länder, soweit …") is a typed `supplementary` qualification of the record of Satz 1, with its three conditions inside its verbatim text. The audit's branch rule (branch in the record's source text or typed supplementary context) is met; a record of its own, with its own defining expression and conditions, is not. It would need two records with the same term and anchor, which the record identity does not provide: the id is derived from anchor and term (`id`, section 3), and one record per term and anchor is kept. Changing that identity for one construct was judged riskier than the gain, so it is left as it is.
- **Own-name links of a deeming.** The name of the term a deeming extends links to the definition of its head ("Networks operated across a border also count as beacon networks" uses "beacon"); a reference written before the audits counts this as false. Without a definition of the extended term ("Als Betrieb eines Mondlichtsammlers gilt auch …") that link is the only one to the head, so it is kept.
- **Docling still differs by platform.** The production round processed the 15 permitted original and H4 PDFs and the 8 benchmark PDFs in the final Docker image and compared them with the macOS pipeline (Legal JSON structure and footnotes, definition ids, terms, defining expressions, formula symbols, scopes, citation targets, context). 14 of the 15 and five of the 8 are identical. What remains comes from the layout model, not from ODOS, and no definition id, term, defining expression, symbol, scope or citation target differs:
  - Building code: four sentences numbered "2" or "3" after a list are list items to the macOS layout model and text to the Linux one (same text and place; only the element type differs, and with it the type a scope evidence names). In one provision the Linux extraction puts the word "oder" that ends Nummer 1 into the box of Nummer 2 and the marker "2." into a box of its own; Nummer 2 then arrives as an unnumbered item and a text. A text-layer line that holds text of two boxes is outside the interleaved repair, which needs every line to belong to exactly one box.
  - Blind German test act: the Linux extraction puts the second and third sentence of a paragraph, printed at the usual line spacing right under the first, into a text element of their own; the deeming they hold keeps its record, with its parts in that element.
  - Blind EU test regulation: the macOS extraction puts the closing exclusion of an article paragraph (printed at the usual line spacing) into an element of its own, where it is an `exclusion` context relation; on Linux it stays in the paragraph and is a qualification of the record. The Linux extraction merges two annex paragraphs that the PDF separates by a paragraph gap (the two unmatched relations above).
  - Phase 3 German test act: in the interleaved boxes the macOS extraction keeps Docling's ASCII quotation marks around four defined terms; the typographic marks are restored from the text layer only where an item's box holds its own text alone, as it does on Linux.
  A paragraph split or merged without a marker is not repaired from line spacing; that would have to hold for every profile and is left for a later round.
- **Uses of a second name.** A later use of a second name that is recorded as a designation of a definition ("Leuchtamt") is not linked as `uses_definition`.
- **Distinction and non-application sentences** inside a technical-standard entry, and diagram designations, remain as in section 14.6.
- **No live LLM check**, as in section 14.5.

## 16. Printed sentence numbers (extractor 1.3.2)

Found in a benchmark of German building regulations (Bavarian and Saxon acts print Satz numbers, "1 Bauliche Anlagen
sind …"). A definition part that starts at a printed Satz number (the `marker` of a Legal JSON sentence) now starts
after it, so `parts[].text` and `text` hold the sentence without its number ("Bauliche Anlagen sind …"). The number
stays in the Legal JSON text; offsets still point into it. No field changed; `extractor.version` is `1.3.2`, so stored
1.3.1 results count as stale and are extracted again.

## 17. Classifications, graded designations and sentence scope (12 December 2026)

Found by comparing three documents with expectations written from their text. No field and no version changed, so
stored results stay as they are until a document is processed again or `EXTRACTOR_VERSION` is raised.

- **Classification.** "Kammern sind helle Kammern, wenn …; im Übrigen sind sie Dunkelkammern" sorts its subject. The
  record is the class the predicate names (the same noun with an attributive adjective; method `classified-if`), its
  defining expression the condition, as for an adjective definition. The subject is no longer recorded as defined by
  "helle Kammern, wenn …". The other branch (after a semicolon, a comma or in the next sentence; method
  `classified-otherwise`) is a record of its own: its statement is the classification with that clause, its defining
  expression the kind and the words for the rest of it ("Kammern im Übrigen"). German only.
- **Graded designation.** A parenthesis whose adjective follows an uninflected adverb of degree or manner is a
  designation: "(dreifach gelagerte Glocke)", "(ständig bewachter Turm)". The word after it must be a participle;
  "(einschließlich …)" and "(beispielsweise …)" add or list things and stay excluded.
- **Sentence scope.** "im Sinne des Satzes N": `scope.governsElementId` is the element in which sentence N of the unit
  starts (Legal JSON sentence index), not the element of the defining sentence; without the index it is the anchor
  element as before.

## 18. Hierarchies, abbreviations, deemings and sentence forms (extractor 1.4.4)

Found by the end-to-end quality audit of 21 December 2026: 17 of the definitions of a technical standard were missing
without a diagnostic. No field changed except three new `diagnostics[].reason` values (section 12.3). `extractor.version` is
`1.4.4`, so stored results count as stale and are extracted again; an ontology mapping made on them is updated with them
([ontology-mapping.md](ontology-mapping.md), section 6).

- **Nested entries.** A terminology entry with entries below it (3.1 → 3.1.1 → 3.1.1.1) and every entry below it are
  definitions of their own, at any depth. A parent's text never contains its children's. A heading that only groups entries
  ("Terms relating to …") and a sentence about the group are none.
- **Notes.** A list that continues a note belongs to the note, not to the definition.
- **Designations of an entry.** Abbreviations, admitted terms and foreign-language names printed as lines of an entry are
  designations and aliases of its term, not part of its text.
- **Abbreviations in running text.** "Güte der photometrischen Verträglichkeit (GPV)" is an alias with its long form when the
  letters are the initials of the words before it. An abbreviation of a term the document defines becomes a designation of
  that definition. Each abbreviation is recorded once.
- **Deemings.** "Für die Zwecke dieser R gelten als T: …" and "X gilt als T für die Zwecke dieser R" are `supplementary`
  definitions of T. A negative deeming ("… gelten nicht als T") stays context (`exclusion`) of T: it does not say what T is.
- **Introduction with the verb.** "Im Sinne dieses Gesetzes ist:" and the item "Nebelhändler, wer Nebel verkauft" are read as
  one sentence. "Als X gilt, wer …", "(hereinafter: ‘X’)" and two names in one bracket ("(im Folgenden „X“ oder „Y“)": Y is an
  alias) are read like their neighbouring forms.
- **Names of individual things.** An abbreviation in brackets is a definition when the document uses it for a kind of thing or
  for its own concept. It is none when it only shortens the proper name of one system, programme or organisation that exists
  outside the document. General signs decide (a noun for a system or an institution, the capitals of a proper name, the article);
  there is no list of names.
- **One sentence, one reading.** A sentence of a definitions section that is no item of it ("Im Sinne dieser Verordnung ist ein Steg
  eine Anlage, …" before the numbered items) is read like a sentence of any other provision.
- **Further sentence forms** are a table (`forms.py`), one general form of legal or technical drafting per entry: "X liegt vor,
  wenn …", "Unter den Begriff X fallen …", "Mit X ist … gemeint", "Als X wird … bezeichnet, das …", "Als X gelten …, die …",
  "Räume, in denen …, sind X im Sinne dieser Verordnung", "X, das heißt …", "a berth means …", "… is referred to as a berth",
  "References in this Act to X are references to …", "“X”, in relation to Y, means …". A form that also serves other purposes counts
  only when the document uses the term elsewhere (`term_not_used`).
- **Quoted terms.** An apostrophe does not end a term ("“ship’s agent” means …"), and a second quoted term in the same sentence has its
  own meaning and the same scope ("“hull” means …, and “deck” means …"). "(referred to in this Act as the “X”)" names what precedes it;
  when the words do not say which part that is, the definition stays `ambiguous` (`clause_designation`).
- **Definitions that end in a list** ("X gilt als frei, wenn: a) … b) …") include the list in their defining expression.
- **Known false positives:** a condition for a single case that uses a word of the document ("Eine Ausnahme liegt vor, wenn die Behörde
  sie zugelassen hat") has the form of a definition ("Eine Störung liegt vor, wenn …"), and an abbreviation of an ordinary phrase in
  brackets is recorded like a term.
- **Known gaps:** "… bildet den X" (the meaning before the term without any defining word), a name in brackets at the end of an
  instruction, and a term whose explanation is spread over several sentences.
- **Not definitions by design:** recitals, forewords, introductions, notes, examples and headings. A term that is explained
  only there is not extracted.

## 19. Later sentences, local scopes and abbreviations in headings (extractor 1.4.5)

What a term means in a rule extraction request was checked against the text it stands in. Some limits of a term were read as
ordinary sentences, and some definitions for one part of a document counted for all of it. No field changed. Stored results count
as stale and are extracted again.

- **What a later sentence says of the term.** "Dies gilt nicht/nur/auch …", "… bleiben außer Betracht", "Ausgenommen sind …",
  "Voraussetzung ist …", "Der Begriff X gilt auch für …", "X umfasst nicht …" and their English forms are an exclusion, exception,
  condition or inclusion of the term they follow. A sentence that names a term counts only for that term. "X umfasst nicht …" is
  no definition of X.
- **Scope of the smallest units.** "im Sinne dieser Nummer", "dieses Buchstabens", "dieses Unterabsatzes", "dieser Ziffer" and "des
  vorliegenden Absatzes" limit a definition to that unit. "die in dieser Nummer genannten …" names a place and limits nothing.
- **Scope of a list of definitions.** "Für dieses Kapitel gelten folgende Begriffsbestimmungen:", "Für die Anwendung dieses Abschnitts
  …" and a title "Begriffsbestimmungen für dieses Kapitel" limit the definitions they introduce.
- **Abbreviations in the heading of an entry.** "Windenergieanlage (WEA)" is the term with its abbreviation, "Nennspannung (U)"
  the term with its symbol. Such an entry gets another ID, so a mapping decided on it is reported for review instead of being
  applied. "Windenergieanlage, WEA" is not divided.
- **Symbols.** A symbol is found at the end of a sentence too ("das 1,4-fache von P. Der Hersteller …"); the letter of an
  abbreviation ("i. P.") or of a division of the text or a class ("Teil P", "Anhänge IV und V", "Klassen A und B") is none.
- **Duties beside a definition.** A sentence of the defining provision that demands something of the object ("Sie sind jährlich zu
  prüfen.") is no part of what the term means. The request leaves it out; the rules of that provision state it.
- **Known gap:** a sentence in the next paragraph that only says "Dies gilt nicht für …" is not linked to the definition before it.
  None of the five audited documents holds one.
