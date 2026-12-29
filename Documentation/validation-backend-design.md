# ODOS Validation Backend Architecture & Implementation Plan (`08C`)

**Branch:** `dev/ValidationV`  
**Scope:** Backend algorithm & API design for the finalized **`08C` (LLM-Generated SHACL + `pySHACL` + Caching + Technical/Semantic Gates)** validation layer.  
**Roadmap Alignment:** Follows the agreed 3-week / `26 SP` implementation plan (`Week 1: 8 SP` → `Week 2: 10 SP` → `Week 3: 8 SP`).

---

## 1. Current Backend Architecture Snapshot (`dev/ValidationV`)

The existing backend (`backend/src/odos/`) is a single-process **FastAPI** application (`src/odos/api.py`) using per-job disk storage (`ODOS_STORAGE_DIR/<job_id>/`), two `ThreadPoolExecutor(max_workers=1)` background pools (`_executor` for Docling PDF processing, `_rule_executor` for AWS Bedrock extraction), and optional **PostgreSQL** persistence (`ODOS_DATABASE_ENABLED=1`).

```mermaid
flowchart LR
    PDF["PDF Upload\nPOST /api/jobs"] --> DOC["Docling + Parser\ndocument.json (Legal JSON 2.0)"]
    DOC --> LSR["Legal Structure Review\n/legal-structure-review"]
    LSR --> RX["Bedrock Rule Extraction\nPOST /rule-extraction\n→ rules.json"]
    RX --> RV["Human Rule Review (PG 002)\n/rule-reviews\n→ approved-export"]
    RV --> VAL["[NEW] Validation Layer (08C)\nodos.validation\n→ validation_report.json"]
    TWIN["Digital Twin Upload\n(.ttl / .jsonld / .json)"] --> VAL
    VAL --> UI["Frontend Results UI\nRuleValidationResults.tsx"]
```

### Key Existing Integration Facts Discovered in Codebase
1. **Database Migrations:** `backend/db/` currently contains `001_documents.sql`, `002_rule_reviews.sql`, and `003_cancelled_status.sql`. Therefore, the Week 2 shape-cache migration MUST be numbered **`004_shape_cache.sql`** (not `003`).
2. **Frontend Validation Shell Already Exists:** `frontend/src/demo/DigitalTwinValidation.tsx` and `RuleValidationResults.tsx` already define the UI preview and a concrete TypeScript `ValidationReport` / `ValidationFinding` contract (`schemaVersion: "1.0"`, statuses `"pass" | "fail" | "needs_data" | "not_applicable"`). Aligning our backend output schema with this contract avoids breaking frontend integration in Week 3.
3. **Dependencies to Add:** `backend/pyproject.toml` does not yet include `rdflib` or `pyshacl` — these are introduced in **Week 1 (S1)**.

---

## 2. Exact Input & Output JSON Contracts

### 2.1 Upstream Input A: Rule JSON 2.0 (`rules.json` / `approved-export`)

Our validation pipeline must accept **three valid Rule JSON 2.0 envelopes** interchangeably:
1. **Human-approved export** (`GET /api/jobs/{id}/rule-reviews/approved-export`):
   ```json
   {
     "_review": { "extractionId": "...", "exportedAt": "...", "source": "human-accepted", "count": 14 },
     "rules": [ /* Rule JSON 2.0 records with review.status == "approved" */ ]
   }
   ```
2. **Extracted job artifact or user-uploaded Rule JSON** (`rules.json`):
   ```json
   {
     "_generation": { "documentId": "mbo", "modelId": "...", "generatedAt": "..." },
     "rules": [ /* Rule JSON 2.0 records */ ]
   }
   ```
3. **Bare JSON array** `[ { "schemaVersion": "2.0", ... } ]` (for CLI / unit test fixtures).

#### Key Fields Consumed per Rule Record (`backend/schemas/rule-json/rule.schema.json`)
| Rule JSON 2.0 Field | Used By | Purpose |
| :--- | :--- | :--- |
| `id`, `source.documentId`, `source.citation`, `source.elements[].{elementId, sentenceId, pdfPages}` | **S2, S4** | Stable rule key, PDF page provenance, and human-readable citation (`§ 6 Abs. 1 Satz 2`). |
| `classification.{type, normativeCategory, summary}` | **S2** | Triage routing (`definition` vs `procedural_requirement` vs `obligation`/`prohibition`/`conditional_requirement`). |
| `definition.{term, text}` | **S2** | Extracted into a document-level `§ 2` definition lookup map and attached to referencing rules. |
| `applicability.targets[].{entity, entityType, description}` & `applicability.condition` | **S2, S3** | Primary query terms for Hybrid RAG Pattern Scout & SHACL `sh:targetClass` / SPARQL filtering. |
| `requirements` / `requirementExpression` (`fact`, `operator`, `value`, `unit`) & `exceptions` | **S2, S3** | Quantitative thresholds, units (`m`, `m2`), boolean conditions, and exception clauses. |
| `review.{status, machineCheckable, checkMethods}` | **S2, S6** | Fast signal for distinguishing `SHACL_CANDIDATE` vs `QUALITATIVE_REVIEW`. |

### 2.2 Upstream Input B: Digital Twin File (`.ttl` / `.jsonld` / `.json`)

- **RDF Turtle (`.ttl`):** e.g., flat custom RDF (`too_narrow.ttl`) or 22k-line `IFCtoLBD` BIM exports (`Duplex_LBD.ttl`) with multi-hop geometry (`lbd:hasBoundingBox → lbd:y-max / y-min`).
- **JSON-LD (`.json` / `.jsonld` with `@context`):** e.g., partner TerminusDB exports (`DigitalTwin-grundschule_sachsen-120.json`).
- **Plain JSON (`.json` without `@context`):** Auto-lifted deterministically into an `rdflib.Graph` using a local `urn:odos:twin:` namespace so the frontend's JSON-only picker works out of the box without failing on plain JSON twins. A string value that is exactly the `@id` / `id` of another object of the twin (a TerminusDB-style reference, also inside a list) becomes an edge to that object's node, so property paths and SPARQL joins follow relationships; every other value stays a literal, and an object's own id stays a literal.

### 2.3 Downstream Output: `ValidationReport` JSON (Aligned with `RuleValidationResults.tsx`)

```json
{
  "schemaVersion": "1.0",
  "source": "evaluator",
  "twinName": "Duplex_LBD.ttl",
  "ruleSourceName": "mbo.rules.json",
  "summary": {
    "totalRules": 37,
    "pass": 10,
    "fail": 2,
    "needs_data": 19,
    "not_applicable": 6,
    "cacheHits": 8,
    "llmGenerated": 4
  },
  "findings": [
    {
      "id": "finding-mbo-par-37-abs-5-IfcWindow_22344",
      "ruleId": "mbo-par-37-abs-5",
      "title": "Escape window minimum clear width >= 0.90 m",
      "citation": "§ 37 Abs. 5",
      "status": "fail",
      "explanation": "Derived window width 0.819 m is below required 0.90 m.",
      "observed": "0.819 m",
      "expected": ">= 0.90 m",
      "provenance": {
        "pdfPages": [31],
        "elementIds": ["doc/teil-3/par-37/abs-5"],
        "focusNodeIri": "http://example.org/inst#IfcWindow_22344",
        "resultPath": "lbd:hasBoundingBox",
        "cacheStatus": "exact_hit"
      }
    }
  ]
}
```

> **Status Mapping Note:** Frontend `RuleValidationResults.tsx` uses `"pass" | "fail" | "needs_data" | "not_applicable"`. Any rule that fails Technical Gate retries, awaits Semantic Review, is a non-SHACL qualitative clause, or lacks required Twin properties maps cleanly to **`"needs_data"`** (never a silent `"pass"`), while procedural/skipped rules map to **`"not_applicable"`**.

---

## 3. Recommended Code Placement & Package Structure

Keep all validation algorithms isolated inside a dedicated package **`backend/src/odos/validation/`** so development on `dev/ValidationV` has zero merge conflicts with teammates working on Docling, Rule Extraction, or Frontend UI:

```text
backend/
├── db/
│   ├── 001_documents.sql
│   ├── 002_rule_reviews.sql
│   ├── 003_cancelled_status.sql
│   └── 004_shape_cache.sql              # [Week 2 · S5] Approved SHACL shape cache + review events
├── src/odos/
│   ├── api.py                           # [Week 3 · S7] Thin FastAPI route hooks only
│   ├── artifact_names.py                # Register VALIDATION_REPORT = "validation_report.json"
│   └── validation/                      # [NEW] Dedicated 08C validation package
│       ├── __init__.py                  # Public facade exports
│       ├── models.py                    # [Week 1] Pydantic models (PatternCard, TwinIndex, TriagedRule, ValidationReport)
│       ├── twin_indexer.py              # [Week 1 · S1] RDFLib ingestion (.ttl/.jsonld/.json) + Pattern Cards + hashes
│       ├── triage_scout.py              # [Week 1 · S2] Rule JSON 2.0 loader, § 2 def linker, triage & Hybrid RAG Scout
│       ├── shacl_executor.py            # [Week 1 · S4] pySHACL deterministic runner + dual provenance report builder
│       ├── shacl_generator.py           # [Week 2 · S3] Bedrock SHACL/SHACL-SPARQL synthesis + 3-step Technical Gate
│       ├── shape_cache.py               # [Week 2 · S5] Cache of shapes + decision on their reuse
│       ├── semantic_review.py           # [Week 3 · S6] Human semantic approval state + qualitative fallback
│       └── validation_jobs.py           # [Week 3 · S7] Async background job runner & disk status persistence
└── tests/
    └── validation/                      # Offline-safe pytest suite (no live Bedrock/PG required)
        ├── fixtures/                    # Minimal .ttl, multi-hop IFCtoLBD slice, JSON-LD & Rule JSON fixtures
        ├── test_twin_indexer.py         # [Week 1 · S1]
        ├── test_triage_scout.py         # [Week 1 · S2]
        └── test_shacl_executor.py       # [Week 1 · S4]
```

### Planned FastAPI Endpoints (Wired in Week 3 · S7)
Following the exact `api.py` conventions (`_jobs`, `_storage / job_id`, background worker):
- `POST /api/jobs/{job_id}/validations` (`202 Accepted`): Multipart upload of Digital Twin (`.ttl` / `.json`) + optional override `rules.json` (defaults to `approved-export` when DB is on, else job's `rules.json`).
- `GET /api/jobs/{job_id}/validations/{validation_id}`: Poll job status (`queued | running | completed | failed`) and fetch `ValidationReport`.
- `GET /api/validations/shape-reviews` / `POST /api/validations/shape-reviews`: Inspect and approve/reject `pending_review` shapes before promoting them to the reusable PostgreSQL cache.

---

## 4. Detailed Algorithm Logic — Week 1 Execution (`8 SP`)

Week 1 builds the entire **zero-LLM deterministic backbone** (`S1 + S2 + S4`). Every module is pure Python + `RDFLib` + `pySHACL` and fully testable offline.

```mermaid
flowchart TD
    TWIN["Twin File\n(.ttl / .jsonld / .json)"] --> S1["S1 · twin_indexer.py (3 SP)\nLoad rdflib.Graph → Extract ~30–60 PatternCards\n(Class, 1–3 hop paths, XSD types, 1 sample node, pattern_hash)"]
    RULES["Rule JSON 2.0\n(approved-export / rules.json)"] --> S2A["S2 · triage_scout.py (3 SP)\n1. Collect § 2 definitions\n2. Triage: SKIP / QUALITATIVE / SHACL_CANDIDATE"]
    S1 --> S2B["S2 · Hybrid RAG Scout\nRank Top-k PatternCards per rule\n(DE/EN token + path/class lexical & semantic score)"]
    S2A --> S2B
    S2B --> OUT2["ScoutResult\n(Rule + Attached Defs + Top-k Cards + ~25 Sample Triples)"]
    S1 -.->|"Full unmodified rdflib.Graph"| S4["S4 · shacl_executor.py (2 SP)\npySHACL validate(full_graph, shacl_ttl)\n→ Map sh:ValidationResult + PDF/IRI Provenance"]
    SHACL["Verified SHACL Shapes\n(Week 1: fixtures · Week 2: Cache/LLM)"] --> S4
    S4 --> REP["ValidationReport JSON\n(RuleValidationResults.tsx compatible)"]
```

### S1 · Twin Ingestion & Pattern Card Indexer (`twin_indexer.py`, `3 SP`)
1. **Format Detection & Graph Loading:**
   - `.ttl` → `g.parse(source, format="turtle")`.
   - `.json` / `.jsonld`: if `"@context"` is present, parse via `format="json-ld"` (with fallback local `@base` / `@vocab` if external context URLs are offline); if plain JSON without `@context`, deterministically lift JSON dicts/lists into RDF triples under `urn:odos:twin:`.
2. **Class Grouping & 1–3 Hop Path Discovery:**
   - Group subject nodes by `rdf:type` (plus IFC/LBD type hints such as `owl:sameAs` local names like `IfcWindow_*` when nodes share a generic `bot:Element` class).
   - For each class group, perform bounded BFS (depth 1–3) over outgoing predicates to collect:
     - distinct predicate paths (e.g., `lbd:hasBoundingBox / lbd:y-max`),
     - observed XSD datatypes (`xsd:double`, `xsd:decimal`, `xsd:string`),
     - entity count (`instanceCount`),
     - **1 representative sample entity** serialized as a compact Turtle snippet (~20–30 triples).
3. **Deterministic Subgraph Signature (`pattern_signature`):**
   - Canonicalize `(class_iri, sorted_paths_with_datatypes)` and hash via SHA-256 (`patternHash`) so Week 2's Cache Judge can check `S_required ⊆ S_incoming` deterministically without hashing entity values.

### S2 · Rule Triage & Hybrid RAG Pattern Scout (`triage_scout.py`, `3 SP`)
1. **Flexible Loader & Definition Index:**
   - Parse `approved-export`, `rules.json`, or bare list into validated `Rule` dicts.
   - Index all `classification.type == "definition"` records (`term → definition.text + citation`) and attach relevant definitions to rules that reference those terms.
2. **Deterministic 3-Way Triage:**
   - **`SKIP` (`not_applicable`):** `classification.type == "definition"` or `normativeCategory in {"procedural", "organizational", "informational", "transitional"}`.
   - **`QUALITATIVE_REVIEW` (`needs_data`):** `review.machineCheckable == False` or all requirements/conditions are `unresolved` prose without measurable facts.
   - **`SHACL_CANDIDATE`:** Substantive `obligation` / `prohibition` / `conditional_requirement` rules with structured `requirements` / `requirementExpression` or `applicability.targets`.
3. **Hybrid Pattern Scout (Zero-Instance-Leakage Retrieval):**
   - Build searchable text tokens for each rule from `targets[].entity`, `targets[].entityType`, `requirements[].fact`, `classification.summary`, and bilingual DE↔EN domain synonyms (e.g., `Fenster ↔ Window`, `Breite ↔ width`, `Höhe ↔ height`, `Raum ↔ Space/Room`, `Abstand ↔ setback/distance`).
   - Score only the **~30–60 `PatternCard`s** (never raw instances) using weighted lexical overlap (BM25/TF-IDF + exact class/property boost, with an injectable embedding scorer hook for future Bedrock embeddings).
   - Return Top-$k$ (`k=3`) `PatternCard`s + sample Turtle snippets (~1k tokens total) ready for Week 2 Cache Lookup / LLM SHACL Generation.

### S4 · `pySHACL` Deterministic Executor & Provenance Mapper (`shacl_executor.py`, `2 SP`)
1. **Full-Graph Execution:**
   - Call `pyshacl.validate(data_graph=twin_graph, shacl_graph=shape_graph, inference="none", abort_on_first=False, meta_shacl=False)` on the **complete unmodified `rdflib.Graph`** (never on sample slices or cached values).
   - Also run a lightweight pre-check counting matched target focus nodes (`target_count`) so zero-target shapes are flagged as `needs_data` instead of a false `pass` (anti-vacuous-pass protection built right into the executor!).
2. **Result Parsing & Dual Provenance:**
   - Query `results_graph` for every `sh:ValidationResult` (`sh:focusNode`, `sh:resultPath`, `sh:value`, `sh:resultMessage`, `sh:sourceShape`).
   - Emit `ValidationFinding` records linking:
     - **Legal provenance:** `rule.id`, `rule.source.citation`, `pdfPages`, `elementIds`,
     - **BIM/Twin provenance:** `focusNodeIri`, `observed` literal value, `expected` threshold.
   - If `conforms == True` AND `target_count > 0` → emit `"pass"` only when the shape is verified (`CachedShape.verified`, see [shacl-safety-baseline.md](shacl-safety-baseline.md)) and `completeness.py` found nothing left open: every target had the values the shape reads, no comparison ended in an error, and every constraint was evaluated. Otherwise emit `"needs_data"` with the reasons in `provenance.undecidedReasons`, the undecided objects and the number of evaluated targets. A failed execution is `"needs_data"` for that rule only; if `conforms == False` → emit `"fail"` findings per violating entity when the shape is verified, else `"needs_data"` findings marked `unverifiedViolation`; an object whose violation rests only on a value that is not recorded is undecided instead (`missing_values.py`), and violations of a shape with a condition the twin does not record stay `"needs_data"` with `condition_not_recorded`; if the target query fails → emit `"needs_data"` with `target_query_failed`; if `target_count == 0` → emit `"needs_data"` explaining no matching Twin entities were found.

---

## 5. Handoff to Week 2 (`10 SP`) & Week 3 (`8 SP`)

- **Week 2 (`S3: 5 SP` + `S5: 5 SP`):** Plug `shacl_generator.py` (Bedrock `SHACL / SHACL-SPARQL` synthesis + `meta_shacl=True` / `target_count > 0` / live dry-run + Gate 4b Technical Gate with max 2 retries), `llm_evaluator.py` (Evidence-Grounded LLM fallback for `qualitative_review` and `shacl_fallback` rules), and `shape_cache.py` (`db/004_shape_cache.sql` + per-rule `required_paths <@ incoming_paths` GIN index lookup).
- **Week 3 (`S6: 3 SP` + `S7: 5 SP`):** Add `semantic_review.py` (human approval events before cache promotion) and wire `validation_jobs.py` into `src/odos/api.py` + `frontend/src/demo/DigitalTwinValidation.tsx`.
- **Future TODO (Post-MVP):** Add a normalized `logic_fingerprint` index to `shape_cache` (hashing target + requirement semantics independent of document ID/citation) to enable **cross-regulation shape reuse** across different German state building codes (LBOs).


---

## 6. Architecture Evolution & Problems Solved (Current Implemented State on `dev/ValidationV`)

### 6.1 How the Architecture Evolved (v1 → v2 → Current Live v3)

```mermaid
flowchart LR
    subgraph V1["v1 · Static SHACL / RUML (Rejected)"]
        direction TB
        V1A["Pre-author SHACL / RUML\nbefore upload"] --> V1B["Blocked by N×M schemas,\n0-target false PASS &\nno ruml-python runtime"]
    end

    subgraph V2["v2 · Agreed 08C Blueprint"]
        direction TB
        V2A["Pattern Index + Hybrid RAG\n+ Cache Judge + LLM SHACL\n+ pySHACL Executor"] --> V2B["Eliminated pre-authoring\nbut needed live SPARQL safety,\nWKT compaction & fallback"]
    end

    subgraph V3["v3 · Current Implemented Engine (Live Verified)"]
        direction TB
        V3A["S1: WKT-Truncated Pattern Index\n(69% token cut: 38.4k → 12.0k)"]
        V3B["S3: Twin catalogue + analysis\n+ gate + independent examples"]
        V3C["S5: Per-rule cache\n(same rule, structure, generator)"]
        V3D["LLM Fallback Evaluator\n(qualitative + shacl_fallback)"]
        V3A --> V3B --> V3C --> V3D
    end

    V1 ==>|"Solved N×M &\nPre-Authoring"| V2
    V2 ==>|"Hardened via\nLive Bedrock Runs"| V3
```

### 6.2 Current Implemented Architecture (`backend/src/odos/validation/`)

Package layout (structural split, behavior unchanged): `shared/` holds the engine-independent parts (`models.py`, `twin_indexer.py`, `triage_scout.py`, `semantic_review.py`, `report.py`), `shacl/` holds the SHACL engine (`shacl_executor.py`, `shacl_generator.py`, `shape_cache.py`, `llm_evaluator.py`, `pipeline.py`, `run_live_eval.py` and the shape-specific `models.py`), and `ruml/` is a placeholder for the RUML prototype (Issue #145). `shared/` never imports from `shacl/` or `ruml/`. The package root `odos.validation` keeps its public exports, and the former flat module paths (for example `odos.validation.shacl_executor`) remain as thin re-export shims. The module names in the diagram below refer to the files above; the CLI is `python -m odos.validation.shacl.run_live_eval` (the old `odos.validation.run_live_eval` still works).

```mermaid
flowchart TD
    TWIN["Digital Twin\n(.ttl / .jsonld / .json)"] --> S1["twin_indexer.py (S1)\nParse RDFLib Graph → ~26–60 PatternCards\n(1–3 hop paths, WKT truncated, patternHash)"]
    RULES["Rule JSON 2.0\n(approved-export / rules.json)"] --> S2A["triage_scout.py (S2 · Triage)\nAttach § 2 defs → 3-way split"]

    S2A -->|"SKIP (~51%)\nDefinitions / Procedural"| SKIP["not_applicable\n(0 LLM tokens)"]
    S2A -->|"QUALITATIVE (~32%)\nNon-SHACL Prose"| EVAL["llm_evaluator.py\nExtract compact entity evidence table\n→ Bedrock verdict (0-token short-circuit if empty)"]
    S2A -->|"SHACL_CANDIDATE (~17%)"| S2B["triage_scout.py (S2 · Hybrid RAG Scout)\nDE/EN lexical+IDF rank over PatternCards"]
    S1 --> S2B

    S2B --> S5{"shape_cache.py (S5 · Per-Rule Cache)\nsame rule, twin structure,\ndefinitions and generator"}

    S5 -->|"EXACT HIT\n(0 LLM tokens)"| S4["shacl_executor.py (S4)\npySHACL over 100% full Twin graph\n+ PDF pages & BIM IRI provenance"]
    S5 -->|"MISS"| S3["shacl_generator.py (S3)\nBedrock Claude → JSON + SHACL-SPARQL\n(checkable=false → clean needs_data)"]

    S3 --> GATE{"4-Step Technical Gate\n1. Turtle Syntax  2. Meta-SHACL\n3. target_count > 0\n4. Dry run in a process of its own"}
    GATE -->|"Fail & retries < 2"| S3
    GATE -->|"Exhausted retries\n& Twin has evidence"| EVAL
    GATE -->|"Passes"| EX["shape_examples.py\nIndependent examples, max 2 corrections"]
    EX --> STORE[("Shape Cache\n004_shape_cache.sql\n(Shapes only, never values)")]
    STORE --> S4

    S1 -.->|"Full unmodified rdflib.Graph"| S4
    S4 --> OUT["validation_report.json\n(Aligned with RuleValidationResults.tsx)"]
    EVAL --> OUT
    SKIP --> OUT
```

How a shape is written today, and what that was measured to achieve: [shacl-generation-quality.md](shacl-generation-quality.md).
Sections 1 to 5 are the original plan. Its subset cache (`required_paths <@ incoming_paths`), near matches and Gate 4b no longer exist.

### 6.3 Core Problems Solved by the Current Architecture

| Problem / Bottleneck | How Current `dev/ValidationV` Solves It | Verified Evidence |
| :--- | :--- | :--- |
| **Pre-authoring SHACL before upload ($N \times M$ bottleneck)** | Late binding: S1 inspects any uploaded `.ttl` / `JSON-LD` / `.json` Twin at runtime; S3 synthesizes tailored `SHACL / SHACL-SPARQL` on demand. | Generated 3-hop `MAX(xWidth, yWidth)` window-width SHACL on `Duplex_LBD.ttl` on Attempt 1. |
| **Silent false `PASS` on mismatched classes or empty SPARQL paths** | Dual guard: Gate 3 enforces `target_count > 0`; `completeness.py` reports targets without the values a shape reads, and `query_checks.py` refuses filters on variables that are not bound. | Caught and verified all 24 `IfcWindow` targets + real bounding-box bindings on `Duplex_LBD.ttl`. |
| **Reuse of shapes that no longer fit** | A shape is used again only for the same rule, twin structure, definitions, prompts and model: [shacl-generation-quality.md](shacl-generation-quality.md#stale-shapes). | `test_shape_generation.py` |
| **Prompt bloat from 3D BIM WKT polygon strings** | `_extract_sample_turtle` truncates giant literals (`> 120` chars) and prioritizes structural/numeric predicates first. | Slashed `Duplex_LBD.ttl` prompt input tokens by **69%** (`38,417 → 11,982` tokens). |
| **Non-SHACL qualitative clauses & SHACL retry failures** | Automatic two-route `BedrockRuleEvaluator` (`qualitative_review` + `shacl_fallback`) grounded in extracted entity evidence tables + 0-token short-circuit when Twin has no matching properties. | `MBO § 3` short-circuited cleanly at `0` tokens (`insufficient_evidence`); `MBO § 6` honestly returned `checkable=false`. |
| **Caching stale building values** | Strict separation: `shape_cache` stores only SHACL logic + path signatures; `pySHACL` always executes against 100% of the live uploaded Twin graph. | Same cached shape flips verdict from `fail` (`0.89 m`) to `pass` (`0.95 m`) on Twin v2. |
| **Unverified shape read as a verdict** | The Technical Gate cannot see whether a shape means what the rule means. Shapes that are not verified run, are reused and report possible violations, but give neither `pass` nor `fail`. A shape is verified by comparing it with the logic of the Rule JSON, evaluated without a model: [shacl-semantic-verification.md](shacl-semantic-verification.md). | `test_safety_baseline.py`, `test_shape_verification.py` |
| **Unusable shape stays in the cache** | A shape that is refused or fails is marked `rejected` with the reason and replaced in the same run. | `test_safety_baseline.py` |
| **Generated shape sends network requests** | `shape_safety.py` refuses `SERVICE`, `FROM` and every SHACL term outside an allow list before anything of the shape runs (gate and executor); rdflib's `SERVICE` and graph loading are also switched off in the process. | A local HTTP server receives no request. |
