# LLM input reduction and applicability views

The raw Docling JSON and original `document.json` stay unchanged. After Legal JSON creation, two deterministic parsers create separate, downloadable views. Neither parser calls an LLM or rewrites retained legal text. Rule extraction (CLI and API) sends V2; selecting `--element-id` applies **after** these filters. Selecting an excluded element fails before a model call.

| File | Purpose |
| --- | --- |
| `document.json` | Original, full Custom Legal JSON; source of truth |
| `llm_input_v1.json` | Reduced LLM input JSON V1 |
| `llm_applicability_input_v2.json` | LLM applicability input JSON V2; actual rule-extraction input |
| `llm_input_report.json` | Separate audit: removed root nodes/reasons, policy, original hash and size estimates |

## V1: reduction parser

Empties the top-level front matter and table of contents/entries. Drops typed preamble, preamble formula, recitals, recital introduction, preamble citations and enacting formula nodes. Metadata (title, document identity, version/dates), signatures/conclusions, definitions, annexes, tables, cross-reference wording, stable IDs, page numbers and retained text remain unchanged. On retained structure nodes, V1 now omits `germanType`/`nativeType` and a printed string `marker` when `type` and `number` are available. Sentence-marker objects and footnote markers stay. Null values, empty fields and `pageCount` are preserved. These are derived LLM views, not replacements for the full Legal JSON contract. It does not guess relevance from keywords or summarize technical annexes. Signatures are deliberately retained as requested.

For a technical standard (`documentType: technical_standard`) V1 also drops forewords, introductions, bibliographies and indexes, which state no requirements by the drafting rules of standards. Clauses (including the normative-references clause), terms, tables, notes, examples and all annexes remain; an annex keeps its `classification`.

Sentences wholly referring to retained elements remain with their original IDs and offsets. A sentence spanning a removed element is omitted from the sentence index, not shortened; retained node text stays. Footnotes exclusively anchored to removed nodes are omitted; mixed anchors/references are filtered. Unanchored footnotes are retained conservatively. Empty structural containers left by exclusions are pruned, without renumbering anything.

`crossReferences` (today produced for technical standards) stay with the text that prints them: a reference whose source element is removed is removed with it; one whose target is removed keeps its `targetElementId`, which then points into the original `document.json`. A reference printed in a footnote stays with that footnote. Rule extraction gives each target the references printed in the text it actually receives (not those of a parent clause sent only as a path, whose text is supplied as context when it is referred to) and adds their resolved targets as context, once each and not recursively, within the same token budget as cited German provisions and EU articles and annexes (`CONTEXT_TOKEN_BUDGET`); unresolved, ambiguous, omitted and over-budget references are listed in the chunk's `contextFindings`. Before them (since 2026-12-04), the same budget takes, for every document type, the provisions elsewhere that make an exception to the target, the scope provisions that govern the target (document-wide or only its part) and the definitions of the terms the target uses; references get what is left, as outlines when too long ([bedrock-rule-extraction.md](bedrock-rule-extraction.md), "Context of a chunk").

## V2: optional applicability parser (keep all by default)

**V2 currently keeps every provision from V1.** All EU articles, all MBO sections and all annexes, including MBO Anlage 1, remain after V1 reduction. The previous fixed Excel exclusions are disabled. No role-based sorting or filtering is implemented, and no Excel file is read automatically.

V2 remains a separate saved/downloadable JSON and the actual input to rule extraction. With empty exclusion lists it is an independent copy of V1 with identical content and character count. V1 still removes the document material described above; V2 does not restore anything V1 removed. The report records `applicability.mode: "keep_all"` and an empty `removed` list.

### Configure exclusions later

Edit the clearly marked configuration at the top of `backend/src/odos/llm/inputs/applicability.py`:

```python
EU_ARTICLES: set[str] = set()
MBO_SECTIONS: set[str] = set()
MBO_ANNEXES: set[str] = set()
```

Keep these sets empty for the current behaviour. To deliberately exclude a reviewed provision later, use its number as a string, for example `MBO_SECTIONS = {"24"}` or `MBO_ANNEXES = {"1"}`. These are configuration examples, not recommendations to exclude those provisions. Rebuild the backend after changes. There is no new frontend configuration control.

Configured exclusions apply only to identified documents (MBO ID plus title, or EU Regulation type plus ID/document number 2023/1230). They remove entire matching provisions and their children. They also clean sentence and footnote references to removed nodes and prune empty structural containers without renumbering. An unrelated document receives no document-specific exclusions. The report then records `mode: "configured_exclusions"` and lists actual removals with reasons.

These are project-scope choices, not legal determinations. For future applicability roles, keeping definitions, procedures, responsibilities and cross-references is useful; do not infer irrelevance merely because a provision concerns people or authorities. Any role-based selection needs its own reviewed mapping and is outside this change.

## Frontend and persistence

Under Custom Legal JSON, the V1 and V2 sections continue to show their JSON and separate download buttons. The original Legal JSON and raw Docling output remain available. No frontend change is required. The reduction report remains a separate saved artifact with removal details and character counts; estimates exclude prompts and responses and are not model-tokenizer measurements.

Newly processed documents save all views in the existing job directory/volume, alongside `document.json`. Existing stored documents generate the derived views from their saved original when loaded; no PDF reprocessing is required. All views follow the original job's retention/deletion lifecycle. The database still stores the original Legal JSON; derived views are files, not replacement database records. No database migration or new Python dependency is needed.

## Run in Docker / Windows PowerShell

From the updated project root, with Docker Desktop running and your existing `.env` configured:

```powershell
docker compose up --build -d
```

Open http://localhost:5173, upload a document (or reopen a stored one), and select Custom Legal JSON. V1 and V2 appear underneath. No Bedrock key or model call is needed to generate or download these views. LLM extraction remains an explicitly triggered, paid operation.

## Run just the parsers on an existing Legal JSON

The module requires only Python's standard library when `backend/src` is on the Python path. From the project root in PowerShell:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) "backend/src"
python -m odos.llm.inputs "C:/path/document.legal.json" --output-dir "C:/path/reduced-inputs"
```

The input file is never overwritten; the output folder receives V1, V2 and the report. There is no need to reprocess the PDF to regenerate derived views from an existing original Legal JSON.

## Verification

Dependency-free parser regressions (from the project root):

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) "backend/src"
python -m unittest discover -s backend/tests -p test_llm_inputs.py -v
```

With the usual project dependencies installed, also run the backend suite and frontend checks:

```powershell
cd backend
python -m pytest -m "not slow" tests
cd ../frontend
npm ci
npm run typecheck
npm test
npm run build
```

No test should use a real AWS key. Parser tests check default preservation of all provisions and MBO Anlage 1, V1/V2 equality, original immutability, optional explicit exclusions, metadata and sentence/footnote integrity. Model-payload, checklist, preview and API regressions verify that formerly excluded provisions can be selected and sent through V2. Tests that cover filtering explicitly enable a temporary exclusion; production defaults remain empty.

Verification for this change: 14 dependency-free parser tests passed. A total of 68 focused offline tests passed, including those 14, with canned model responses and temporary stand-ins for unavailable boto3/botocore, psycopg and Docling imports. They exercised V2 request preparation, Rule JSON schema/provenance handling, article selection, previews, stored-artifact downloads and extraction controls. No model or database connection was made. Full pytest and Docker application checks could not run here because those dependencies are unavailable; run the project checks in your normal environment before merging.
