# RUML validation and twin mapping (experimental)

Developer documentation of the optional RUML validation engine integration and of the engine-independent twin mapping component (Issue #145). It describes the implementation as it is. Test data is fictional: the technical standard FTS-1
(`backend/tests/rule_json_v3/fixtures/spec.rules-3.0.json`), its twins in `dev-fixtures/validation-test-suite/` and synthetic rule sets under `backend/tests/validation/`. Not legal advice.

Related: [ci.md](ci.md) (workflows), [architecture.md](architecture.md), [rule-json-3.md](rule-json-3.md) (the input format), [validation-backend-design.md](validation-backend-design.md) (the SHACL side), [../DOCKER.md](../DOCKER.md),
[../frontend/notices/README.md](../frontend/notices/README.md) (SBOM and notices), [ruml-law-as-code-assessment.md](ruml-law-as-code-assessment.md) (the earlier assessment of RUML itself).

## 1. Purpose and status

RUML validation checks the requirements of a Rule JSON 3.0 rule set against a digital twin (TerminusDB documents) and reports a status per rule and twin object. Rules are converted to RUML 1.0 rulemaps, an external engine evaluates every
expression and Kleene operator, ODOS derives the status from the engine's node results and reports through the shared `ValidationReport`. A reviewed external mapping (`odos-twin-mapping` 0.1) connects the rule vocabulary to the twin.

* **Experimental and optional, off by default.** With no engine configured the application behaves as before: `GET /api/ruml/status` reports `disabled`, a run answers 503 `engine_disabled`, the default Docker target contains no RUML file
  and no `ODOS_RUML_*` variable and never pulls the Rust image.
* **SHACL stays the default engine** of the Validation step; RUML is a second choice of the engine selector. **RUML is independent of SHACL:** they share only `odos.validation.shared`, neither imports the other (2.4), and SHACL code is not
  modified.
* **The mapping component is engine-independent** (`twin_mapping`): it proposes mappings without an engine and can be used without one.
* **What a result means.** It is as good as the rules (LLM drafts unless approved) and the mapping (a person confirms every entry). What cannot be decided is reported as needing data or review; nothing is approximated into a pass. It is not
  a legal compliance assessment.

## 2. Architecture

### 2.1 Package layout

```
backend/src/odos/validation/
  shared/        engine-independent: models, report builder, twin indexer, triage, twin_schema.py, anchors.py
  shacl/         the SHACL path (generator, executor, cache, evaluator, pipeline); untouched by this work
  ruml/          Rule JSON 3.0 -> RUML, binding, engine adapter, status assembly, run service, /api/ruml
  twin_mapping/  mapping proposals, review, optional assistant, /api/twin-mapping
  *.py           top-level re-export shims for the old import paths (no logic)
backend/ruml-cli/        Rust wrapper around the third-party engine, build provenance, reproducible-build check
backend/tests/validation/{ruml,twin_mapping,shared,shacl}/    backend/tests/rule_json_v3/oracle.py (the Rule JSON 3.0 oracle)
frontend/src/demo/ruml/  panel, result details, Data Gap Report, mapping proposals
```

### 2.2 Modules

| Module | Responsibility |
|---|---|
| `ruml/convert.py` | One Rule JSON 3.0 requirement to a RUML document (`CONVERTER_VERSION` `odos-ruml-converter/0.4.0`), driven by the rule structure only. What it cannot express exactly goes to `Conversion.unsupported` (pointer, construct, reason) and no document is produced. `Conversion.plan` names the nodes the status assembly reads; `Limits` caps size. |
| `ruml/expressions.py` | Closed JSONata model, renderer and `check_leaf`: every datapoint use is guarded, only `$exists $count $not $max $min $sum`, restricted identifiers, integer numbers. An unsafe leaf raises `UnsafeExpression` before a document exists. |
| `ruml/numeric.py` | Exact-or-refuse scaled integers (4.2). |
| `ruml/mapping.py` | The contract `odos-twin-mapping` 0.1: `parse_mapping` (strict), `check_mapping` (against twin schema and rule set), `compile_mapping` (to `TwinBinding`, `Realisation`s, canonical hash). |
| `ruml/binding.py` | Twin to datapoint inputs: reader and limits (`check_twin`, `load_twin`), values, units, value tables, relations, aggregates, evidence, `validate_inputs`; the older binding formats 1.0/1.1 (`parse_binding`). |
| `ruml/engine.py` | `RumlCliEngine`: CLI adapter, JSON lines, build provenance, timeouts, strict response validation. |
| `ruml/report.py`, `pipeline.py` | `derive_status`, `RumlEvaluationRecord`, `to_finding`, `EngineProvenance`; `run_ruml_validation`: one rule against one twin, offline (convert, select subject objects, bind, one engine batch, statuses, records, shared report). |
| `ruml/service.py`, `router.py`, `gaps.py` | `prepare` (all input checks), `RumlRunner` (single worker, in-memory runs), per-rule outcomes, `EngineState`; `/api/ruml/*` via `create_router(job_rules, ...)` (the package never imports `odos.api`); Data Gap Report. |
| `ruml/errors.py` | `RumlError` hierarchy: `EngineUnavailable`, `EngineTimeout`, `EngineProtocolError`, `DocumentRejected`, `InvalidBinding`, `InvalidInputs`, `UnsafeExpression`. |
| `twin_mapping/demand.py`, `profile.py`, `text.py` | What the rules need; what the twin offers (schema, or inferred from instances); normalisation, stems, unit-suffix table. |
| `twin_mapping/generate.py` | Entity and fact candidates, gates, ranking, classification, output (`GENERATOR` `odos-twin-mapping-generator/0.2`, record `odos-mapping-proposal` 0.2). |
| `twin_mapping/semantic.py`, `assist.py` | Optional pinned embedding models; the optional language-model assistant. |
| `twin_mapping/review.py`, `router.py`, `evaluation.py` | Applying a person's decisions (stateless); `/api/twin-mapping`; benchmark metrics (tests and tooling only). |
| `shared/twin_schema.py`, `anchors.py` | TerminusDB schema reading (classes, paths, cardinality `one/optional/many`), used by `check_mapping`, the profile and anchors; reviewed ontology anchors (5.5). |

### 2.3 Data flow

```
Rule JSON 3.0 --convert_rule--> RUML 1.0 document ------------------------------+
twin documents + odos-twin-mapping --compile_mapping--> TwinBinding              |
        --bind_object (confirmed entries only)--> datapoint inputs --------------+--> RumlCliEngine --> ruml-cli
                                                                                 |    (JSON lines, complete mode, fixed clock)
ValidationReport (shared) <-- to_finding <-- RumlEvaluationRecord <-- derive_status <-- engine node results (never the root)
```

The **engine** evaluates every leaf expression and every AND/OR/NOT_AND/NOT_OR; the **converter** only translates (static, no twin data); the **binding** reads twin values before the engine and decides nothing; **`derive_status`** combines
the engine's node results afterwards (2.6). The shared four-value contract is unchanged.

### 2.4 Dependency boundaries

`backend/tests/validation/test_package_boundaries.py` checks the imports with `ast`: `shared` and `shacl` import neither `ruml` nor `twin_mapping`; `ruml` does not import `twin_mapping`; `twin_mapping` never imports the engine side of
`ruml` (`engine`, `pipeline`, `convert`, `report`, `gaps`, `expressions`, `numeric`) and may import only `ruml.mapping` (the contract), `ruml.errors` (`InvalidBinding`), `ruml.binding` (the twin reader) and `ruml.service` (`RumlInputError`,
router only). The allowed list is explicit so the dependency can only shrink (moving the contract to `shared` would end it). A compatibility test in the same directory pins the old import paths of `odos.validation`.

### 2.5 The third-party engine

* **Engine:** the unmodified crate `ruml-parser` 0.3.0 (pinned `=0.3.0`, Cargo.lock checksum) behind `backend/ruml-cli/src/main.rs` (about 130 lines). One process per batch isolates failures (a panic becomes an error line); no Python
  binding.
* **Protocol.** `ruml-cli --clock <RFC 3339>`; one request per line `{"op":"evaluate","caseId","evaluationId","mode":"complete","ruml":{...},"inputs":{...}}`, one response per line in the same order
  `{"caseId","op","valid","issues","status","result","inputIssues","error"}`. Mode and clock are mandatory, so a result is a pure function of document, inputs and clock.
* **Strictness.** `RumlCliEngine` always sends `complete` (Kleene logic; `optimized` stops at the first undefined child and disagreed with the oracle). It raises `EngineUnavailable` (not configured, missing, not executable, provenance
  mismatch), `EngineTimeout` (default 60 s), or `EngineProtocolError` (non-zero exit, not UTF-8, wrong line count or case id, an `error` field, not JSON, unknown status or node status, wrong mode, root status disagreeing with the reported
  one); the pipeline raises `DocumentRejected` for a document the engine finds invalid. An engine that is missing, slow or malformed never yields a status.
* **Input safeguard.** The engine drops an input with an error-severity schema issue and evaluates without it; `run_ruml_validation` turns every result carrying such an input issue into UNKNOWN, naming the refused paths.
* **Clock.** The adapter defaults to `1970-01-01T00:00:00Z`; a run uses the request's `clock` or, without it, its start time. The engine's answer contains the reference time, so response hashes reproduce only with the same clock.
* **Build provenance.** `backend/ruml-cli/build-provenance.sh` (in the Rust build stage) writes `ruml-cli.provenance.json` (schema `odos-ruml-engine-provenance/1`): binary SHA-256, CLI version and source digest, Cargo.lock digest, crate
  version and checksum, rustc, target, toolchain image and digest; it also copies the licence files of every compiled crate to `licenses/`. Before every batch the adapter hashes the binary: a malformed file, wrong schema, empty fields or
  another binary raise `EngineUnavailable`; no file gives status `unverified` unless `ODOS_RUML_REQUIRE_PROVENANCE=1` (set in the image), which fails instead. Every record the engine produced carries `engine`.
* **Build.** Toolchain `rust:1.90-slim-bookworm` pinned by the digest of its multi-architecture index; `cargo fetch --locked`, then `cargo build --release --locked --offline`. A bit-for-bit reproducibility check across architectures was
  built and run during the research and is archived, not part of the repository (see 10).

### 2.6 Status assembly (`report.derive_status`)

The status is read from the engine-evaluated child nodes named in `Conversion.plan`, never from the root. Rulemap: `1` root (recorded only), `1.1` applicability (governing scopes, the rule's `when`, NOT_OR of applying `not_applicable`
exceptions), `1.2` requirement in force (`require` or an applying `replace`, OR-ed with applying alternatives; for `must_not`/`should_not` the NOT_AND of the forbidden state), `1.3` (only with `review` exceptions or ambiguous derogations)
no person needs to decide. Every exception and derogation keeps its own nodes.

Order (Rule JSON 3.0 section 4.6): applying `not_applicable` exception, applicability, `review`, `replace`, alternatives OR-ed with the requirement. When every exception condition is decided the status is read directly from engine nodes;
only when a whole-rule exception's condition is undefined is it taken both ways (every combination, as the oracle does) and the status stands if all combinations agree, otherwise UNKNOWN_APPLICABILITY or UNKNOWN. This only recombines node
values. Derogations on a single node are encoded in Kleene logic inside the tree. `check_operators` verifies every operator node against its children; a contradiction raises `EngineProtocolError`.
When the status stands in every combination, the deciding node is the one of the combination in which no undecided exception applies: a status that holds anyway is never explained by an exception that may not apply (before
2026-12-13 the first combination was used, so e.g. a rule whose applicability is false and whose `not_applicable` derogation is undecided was reported as "an exception makes it not applicable"; status unchanged, only the deciding
node and that sentence).

### 2.7 Values for the explanation (`explain.py`)

The engine reports a status per node, not the numbers a comparison used. To explain a result, the converter records for every leaf the terms it reads or computes (`convert.Term`: facts, constants of the rule, arithmetic, `min` / `max`,
aggregates, with their Rule JSON text) and its comparisons. These are kept on `Conversion.nodes`, never in the RUML document, so documents, their hashes and statuses are unchanged. After a rule is evaluated, the pipeline sends the same
engine one more request per evaluated object, the explain request (case id `…#explain`): the document's datapoints with one leaf `guard ? value : null` per term and the same inputs. The engine reports each value in the node reason
(`the expression yielded a non-boolean value: <JSON>`). A value it cannot compute (missing input) is `null`, shown as unknown. Numbers are the engine's integers divided by the term's exact denominator and shown in the unit of their
resolution (m, m², °, s, days, dates); nothing is computed in Python or in the browser. The explain request never decides or changes a status, and if it fails the values are left out (`explainNote`). Records carry `objectName`,
`inputValues` (the inputs in readable units with the datapoint names), `terms`, `leaves` (terms and comparisons per leaf path), `explainResponseSha256` and `explainNote`; node traces carry each node's `operator`. Only `RumlCliEngine`
(`supports_explain`) answers explain requests; test doubles are not asked.

## 3. Setup

### 3.1 Docker

The default backend image, `compose.yaml` and `ci.yml` are unchanged. The engine has its own `backend/ruml-cli/Dockerfile`: a pinned Rust stage builds the CLI (binary, provenance, `licenses/`, `LICENSING.txt`), and the final stage adds it to
the backend image under `/opt/odos-ruml` (`ODOS_RUML_CLI=/opt/odos-ruml/ruml-cli`, `ODOS_RUML_REQUIRE_PROVENANCE=1`, label `org.odos.distribution="not permitted: ..."`).

```bash
docker build -t odos-backend:ruml-base ./backend
docker build -f backend/ruml-cli/Dockerfile --build-arg BACKEND_IMAGE=odos-backend:ruml-base -t odos-backend-ruml:local-only ./backend
docker compose -f compose.yaml -f compose.ruml.yml up --build        # the whole stack with the engine, local only
```

**Semantic model in Docker.** The image ships no model. Mount a directory holding the pinned model's real files (a Hugging Face snapshot copied with `cp -RL`: the cache stores weights as symlinks, which a bind mount of the snapshot
alone leaves dangling) and name it: `-v /path/potion-multilingual-128M:/models/twin-mapping:ro -e ODOS_TWIN_MAPPING_MODEL_DIR=/models/twin-mapping`, or `ODOS_TWIN_MAPPING_MODEL_HOST_DIR=/path/... docker compose -f compose.yaml -f
compose.ruml.yml -f compose.potion.yml up`. `/api/twin-mapping/status` then reports `semantic.state: available`.

`compose.ruml.yml` uses that Dockerfile and tags `odos-backend-ruml:local-only`. Only then does `/api/ruml/status` report `available`; without it the RUML panel says the engine is not enabled (inputs can still be checked). Approved rules of
a document also need the review store (`ODOS_DATABASE_ENABLED=1`, PostgreSQL), as the rule review itself.

### 3.2 Environment variables

| Variable | Meaning |
|---|---|
| `ODOS_RUML_CLI` (`engine.py`) | path of the `ruml-cli` executable; unset: engine `disabled` |
| `ODOS_RUML_CLI_TIMEOUT` | seconds per batch, default 60 (a non-number or value <= 0 is `EngineUnavailable`) |
| `ODOS_RUML_PROVENANCE`, `ODOS_RUML_REQUIRE_PROVENANCE` | provenance file (default `<binary>.provenance.json`); `1`: a missing file is `EngineUnavailable` |
| `ODOS_RUML_ENGINE_TESTS` (tests) | `required`: a missing engine fails the engine tests instead of skipping them |
| `ODOS_RUML_GOLDEN_OUT` (tests) | file receiving the answer digest (hashes and counts only) |
| `ODOS_TWIN_MAPPING_MODEL`, `_MODEL_DIR` (`semantic.py`) | key of a pinned model (unset: `potion-multilingual-128M` if installed, else the deterministic fallback; `off`/`none`: never); directory with its files (else the local Hugging Face cache; never downloaded) |
| `ODOS_TWIN_MAPPING_ASSIST` (`assist.py`) | `off` (default), `dry-run`, `bedrock` (allows `assistant=on`) |
| `ODOS_TWIN_MAPPING_ASSIST_MAX_USD`, `_PRICE_INPUT`, `_PRICE_OUTPUT`, `_CACHE` | cost limit per proposal request (default 0.50); USD per million tokens (needed for a model not in `assist.PRICES`); answer cache directory (default memory) |
| `ODOS_BEDROCK_*`, `AWS_BEARER_TOKEN_BEDROCK` | shared with the extraction (`odos.llm.bedrock`); used only by the assistant |

### 3.3 Running the tests

Without the engine (any host): `cd backend && python -m pytest tests/validation tests/rule_json_v3 -q`. Engine tests skip with a visible reason; everything else (converter, expressions, numerics, binding, mapping, generator, API with fake
engines) runs. With the engine, in the verified image, offline (as in [../DOCKER.md](../DOCKER.md)):

```bash
docker run --rm --network none -e ODOS_RUML_ENGINE_TESTS=required \
  -v "$PWD/backend/tests:/app/backend/tests:ro" -v "$PWD/dev-fixtures:/app/dev-fixtures:ro" \
  odos-backend-ruml:local-only python -m pytest -q -p no:cacheprovider tests/validation/ruml tests/validation/twin_mapping
```

On a Linux host with a built binary: `ODOS_RUML_ENGINE_TESTS=required ODOS_RUML_CLI=/path/to/ruml-cli python -m pytest tests/validation/ruml`. Database tests (approved export) skip without PostgreSQL unless `ODOS_REQUIRE_DATABASE=1`.

### 3.4 CI

There is no RUML workflow yet. `ci.yml` is unchanged; it runs the backend tests without the engine (engine tests skip with a visible reason, everything else runs) and the frontend tests. The real-engine tests run locally in the image above; the
last run (consolidated suite, native arm64 image) was 1 362 passed, 5 skipped (4 need PostgreSQL, 1 the pinned embedding model) in about 3 minutes. A `.github/workflows/ruml-engine.yml` that builds the image on the runner, never pushes it
and runs these tests is archived; it is added back when the engine is adopted.

## 4. Supported functionality

Only rules of `type: requirement` are converted, with modalities `must`, `must_not`, `should`, `should_not`, `may`. Definitions and derogation-type rules are not evaluated themselves; derogations act on the requirements they target.

### 4.1 Constructs that convert, and how they are evaluated

| Construct | Evaluation |
|---|---|
| `and` / `or` / `not`, `known`, comparisons, `between`, `in` / `not_in` | Kleene logic (RUML AND/OR/NOT_AND in `complete` mode); one dimension per comparison; `known` is never unknown |
| `+ - * /`, `min max abs`, rational constants | exact integers; `*` and `/` only by exact constants; constants kept as fractions and compared by cross-multiplication; every bound checked to stay <= 2^53 |
| `all` / `any` / `none` | exact Kleene per item: each item condition becomes a "definitely true" and a "definitely false" test; `all` is false if some item is definitely false, unknown if some item is not definitely true |
| `count`, `sum`, `min`, `max` over items | guarded by the collection's recorded flag, at least one item and every used field on every item; unknown otherwise. A `sum` of one item field is exact for the values read: the binding refuses the list (`out_of_bounds`, unknown) when the magnitudes together exceed 2^53 - 1; a sum of a compound item expression is refused when the largest permitted values could exceed it |
| `lookup` (one key), derived facts (`definition` + `means`) | choice chain over the rows (a key not in the table is null); inlined with cycle check, a condition-valued fact expanded in place |
| `cases`, `==` / `!=` of two conditions | strict if-then-else chain (an undecided earlier `when` gives unknown; no `else` and no case holds: unknown, noted on the rule); Kleene equivalence |
| relation paths and aggregates, `{rule, is: applicable or met, for}` | datapoints from the related object (an aggregate over a relation is a set of at most one object); the referenced rule is inlined, depth <= 8. A `for` whose relation or collection is declared on the other rule's object and leads to the subject (`platform_edge.guardrail` in a rule about the guardrail) is read from the other end: the rule's outcome for the object whose relation holds this one (Rule JSON finding `rule_of_whole`; an object held by no such object, or by several, is unknown) |
| a `collection` the twin records as one reference | read as a set of one object; an omitted reference is unknown, or no object when the reviewer's reading of the property is "omitted means none" (`missing: none`); a value that is no reference of the twin is refused (`wrong_type`) |
| `evidence`, `action`, `judgement` / `unresolved` | presence datapoint plus one per stated item (absent false, all stated true, an item not stated false, else unknown); boolean datapoint; `null` leaf giving REVIEW |
| exceptions `not_applicable`, `alternative`, `replace`, `review`; derogations; scopes | own nodes, nested cancels one level deep; targets as `odos.rule_json.model.resolve_targets` resolves them (ambiguous ones become review; subtype-specific changes use an `is_<subtype>` datapoint answered from the confirmed class mapping); a `for` restricts only the objects it names |
| dates and durations | days since 1970-01-01; `date +- days`, `date - date`; literals `{"date"}`, `{"duration": "PnD"/"PnW"}` |
| measurement series | each comparison in an "every" and a "some" form; the requirement holds for every measurement (a negated position reads "for some"); the binding passes every run as one item and decides nothing |
| `calendarSpan` | two date operands compared with whole calendar months or years, month-end clamping (2024-01-31 + 1 month = 2024-02-29), integer comparison inside the document |

### 4.2 Numbers

Every quantity is sent as an integer number of steps of a declared grid, because JSONata numbers are IEEE doubles (3 x 170.7 + 277.9 is 789.9999999999999). Grids (`numeric.DEFAULT_POLICY`): length 1 micrometre (<= 10^12 steps), area 0.01
mm^2 (<= 10^14 steps, 1 km^2), angle 1 micro-degree, time 1 microsecond, dimensionless 1, dates and days (<= 10^7). A value that is not a whole number of steps, non-finite, of the wrong dimension, offset-based or out of bounds is **refused
and withheld** (`refused_number` with `not_exact`, `out_of_bounds`, `wrong_dimension`, `unknown_unit` or `offset_unit`): the datapoint is missing and the result undecided. Nothing is rounded. A refused constant in a rule makes the rule
unsupported.

A scope about another kind of object that governs a rule through a declared relation of the rule's subject (`stufe.zugangsobjekt`) is decided for the related object (Rule JSON 3.0, scopes): its conditions are read through the relation, it
is unknown while that object is not recorded, and it does not restrict an object known to have none (since 2026-12-12; the real engine agrees with the oracle on sampled and pinned objects, `test_ruml_engine_differential`).

A rule may name a fact of another object without a path. (1) **The one related object:** the subject has exactly one relation to that kind of object (`maschine.montageanleitung`), and `montageanleitung.beigefuegt` is read as
`maschine.montageanleitung.beigefuegt` (the same document as the written path). (2) **The whole of a part** (`fact_of_whole` in the rule validator: a smoke section and `notwendiger_flur.ist_offener_gang`): with exactly one collection of the whole
whose items are the subject (`notwendiger_flur.rauchabschnitte`), the fact is read from the one twin object whose collection holds the part (a `via` step `^<collection>`). The mapping needs that relation or collection; the generator asks for it.
No object lists the part, or the whole does not record the fact: unknown. Several objects list it: refused for that object (`not_unique`). Several candidate relations or collections: the rule is refused (`fact of another object`). Since
2026-12-12; decided, boundary and undecided cases agree with the oracle on the real engine (`test_ruml_engine_mapping`, `test_ruml_engine_differential`).

### 4.3 Refused explicitly (`Unsupported`: status NEEDS_REVIEW, engine not called)


* product or division of two measured values; multi-key `lookup` or a lookup keyed by a measured value; `evidence.assess`; action time limits (`within`, `for`, `before`, `from`);
* `cases` inside an item predicate, aggregate body, lookup key or two-valued test; recursive rule references, derived-fact cycles, nested aggregates, outer facts inside item predicates; facts of another object; aggregates over a
  non-collection and non-relation;
* two `replace` exceptions at once; derogation targets inside a quantifier body or that cannot be resolved;
* series in an applicability, scope, exception condition or review trigger, two series or a series mixed with other recorded values in one comparison, `known` of a series, a series as an item field or inside an equivalence operand, one
  series in several operands where the quantifier does not distribute;
* calendar spans compared with days or weeks, fractional months, arithmetic on a span, span against span; years and months in date arithmetic; units without a grid (volume, current, others outside length, area, angle, time, dimensionless);
* limits (`convert.Limits`): 12 whole-rule exceptions enumerated, 2000 nodes, 20 000 characters per leaf, 500 datapoints, reference depth 8, 2 000 000 document bytes; collection items 10 000; twin 50 MB and 200 000 objects (`binding`).

### 4.4 Statuses

| RUML status | Meaning | Shared `ValidationFinding.status` |
|---|---|---|
| COMPLIANT / NON_COMPLIANT | applies; requirement holds / is violated (`must_not`: forbidden state false / true) | `pass` / `fail` |
| NOT_APPLICABLE | applicability false, or an applying `not_applicable` exception | `not_applicable` |
| UNKNOWN_APPLICABILITY | applicability undecided; also an object only classified as a supertype of the subject, or with an unconfirmed class mapping | `needs_data` |
| UNKNOWN | applies, requirement undecided | `needs_data` |
| REVIEW | a person must decide (judgement leaf, `review` exception, ambiguous derogation); REVIEW beats unknown, `false` in AND and `true` in OR beat REVIEW | `needs_data`, "Needs review: ..." |
| NEEDS_REVIEW | the converter refused the rule; not evaluated | `needs_data`, "Needs review: ..." |
| RECOMMENDATION_MET / _NOT_MET, PERMITTED_USED / _NOT_USED | `should`, `should_not`, `may` results | none: advisory, kept as records and in `RumlValidationResult.advisory`, not counted |

The shared contract has no `needs_review` or advisory status; adding one is a shared-contract change (open, 9).

## 5. Twin mapping

### 5.1 The contract `odos-twin-mapping` 0.1

One JSON file per rule set and twin schema: data, never code; the docstring of `ruml/mapping.py` is the specification. Header: `mappingFormat`, `mappingVersion` ("0.1"), `id`, `ruleSet`, `ontology` (`schema` IRI, `format`), `twin`,
`provenance`, `reviews` (reviewer, date, scope), `assumptions` (text, `risk` `wrong_pass|wrong_fail|wrong_not_applicable|either|none`, `status` `open|accepted|resolved`, `review`), `entities`, `facts`, `evidence`, `actions`, `unmapped`
(name to reason).

* Every entry has an SSSOM-style `mapping` block: `predicate_id` (skos exact/close/broad/narrow/relatedMatch), `object_id` (twin schema terms), `mapping_justification` (SEMAPV), **`status`: `confirmed` | `proposed` | `rejected`**, `review`
  (required when `confirmed`), optional `author_id`, `confidence` (a ranking number, not a probability), `comment`, `subject_concept`. No SSSOM export exists.
* **Only `confirmed` entries are read.** `proposed` and `rejected` entries, and every fact or evidence entry resting on an assumption with status `open`, are withheld: the datapoint stays missing, the binder reports `unconfirmed_mapping`,
  the result is undecided. A proposed entity mapping lists its objects but never classifies them (UNKNOWN_APPLICABILITY).
* A value is read with `path` (property names, references followed, `name[]` follows every list item, `^name` goes back to the one referring object), `unit`, `values` (twin to Rule JSON value), `missing` (`unknown`, the default, or `none`:
  an omitted reference or Set means none), `requires` / `requiresFor` / `sameAs`, and `derive`: read by the binding `present` (closed world), `exists` (open world), `referencedBy`, `positive` and the aggregates `count`, `sum`, `min`, `max`,
  `any`, `every` over the list at `path` with `item` and optional `where` (open world: an omitted list or an item without its value leaves the result unknown unless an item decides it; an empty recorded list gives 0 / 0 / false / true);
  computed inside the RUML document `series`, `difference`, `nonEmpty`, `allOf`, `calendarSpan`.
* **Nested item (one level).** For `sum`, `min`, `max` the `item` may be one aggregate over a list of each item, `{path, derive: sum|min|max|count, item, where}`: "the shortest route" is `{"path": ["routes"], "derive": "min",
  "item": {"path": ["segments"], "derive": "sum", "item": ["length_m"]}}`. This is another number than the flat `routes[] → segments` aggregate (one total, or one single segment, over all routes); neither is ever substituted for the other.
* `sharedWith`: a class is mapped to several entities only if every one lists the others (a person's statement), resolved per rule by its subject. `byClass` reads a default through a relation or replaces it per class. Binding formats
  1.0/1.1 are still read and compile into the same `TwinBinding`.
* Binder issue codes: `unconfirmed_mapping`, `unmapped`, `refused_number`, `not_unique`, `missing_reference`, `wrong_item_type`, `wrong_type`, `unmapped_value`, `too_many_items`. A reference to a missing object, to the wrong class or to
  several objects where one is allowed is reported and left unknown.

### 5.2 Compile and check

`parse_mapping` rejects unknown keys, inconsistent value specifications, a confirmed entry without review and a twin class under two entities without a mutual `sharedWith`. `check_mapping(mapping, schema, ruleset)` is deterministic.
**Errors:** classes and properties exist (inherited included), relation paths pass through classes, list steps only on lists, `series`/`nonEmpty` end on a list, `values` keys are enum values, a quantity declares its unit, entities and facts
exist in the rule set, a plain scalar reading does not end on a property that may hold several values (cardinality from the schema), no share between sub- and supertype. **Warnings:** a declared unit contradicting a property-name suffix,
unmapped enum values, a relation read from a list. A run refuses a mapping with errors. `compile_mapping` yields the `TwinBinding`, the `Realisation`s, the withheld entries (`unconfirmed`, `unconfirmed_types`) and the canonical hash
(`mappingId`, `mappingSha256` in every record). A plain open-world path that some classes of an entity carry and others do not is a warning for the others (their objects stay without the fact, undecided); a path no class carries, or a closed-world reading of it, is an error.

### 5.3 Without an ontology: the generator (`twin_mapping`)

Input: rule set, twin, optional TerminusDB schema (else one inferred from the instances, marked as such). Output: an ordinary `odos-twin-mapping` in which **every entry is `proposed`**, and the proposal record (input hashes, settings,
model, candidates with evidence and gate results, coverage). The generator never confirms and never writes a value; a closed-world reading is an assumption with a risk and status `open`.

* **Pipeline:** (1) demand from the converter's datapoints (types, units, enums, relation items, constants, rule texts, definitions); (2) twin profile (classes, properties, units from names flagged as such, fill rates, value ranges); (3)
  entity candidates ranked by name evidence and by how many of the entity's facts the class can carry, refined over up to 4 rounds, one class per entity unless shared; (4) fact candidates within `max_hops` = 2 references (forward, inverse
  `^name`, through lists): direct, relational, and derived (only templates with fixed meaning: `nonEmpty`, value tables, `exists`, `positive`, the aggregates with `where`); (5) gates; (6) ranking; (7) classification.
* **Evidence (ranking only):** lexical (stems, trigrams), semantic (cosine similarity of a pinned multilingual model, when available), type prior, unit and value plausibility, fill rate, structure (relations of the entities proposed so
  far), a penalty per reference step, grammatical cues of aggregates ("total", "highest", "number of", in six languages; they only shift priors) and reviewed anchors (5.5). Scores rank and choose what is shown first; they never decide
  compliance or declare data missing.
* **Gates (every proposed candidate passes them):** path exists; type compatible (including the transformations the contract supports); unit dimension matches and converts; single-valued where one value is needed; a relation's target class
  is a class of the item entity; enum values mapped; `sum/min/max` only over item properties of the fact's dimension. Safeguards: a property of another object is judged by its whole path; ambiguity compares whole readings (`any` against
  `every`); an exact tie, or wording that asks for an aggregate against a single property, preselects nothing; a `where` filter needs a repeating category.
* **Fact statuses:** `proposed` (one candidate leads clearly); `ambiguous` (several about equal, a person chooses); `unresolved` (candidates pass the gates but none has enough evidence, or an unknown unit or unmatched categorical values);
  `unsupported` (the value would be a product of two recorded quantities); `not_in_twin` and `not_recorded` (missing data: no compatible property exists, or it exists but no object records it; decided by the gates alone, never by a score);
  `entity_unresolved` (the fact's entity has no proposed class). Every candidate that passes the gates is kept (`moreCandidates` up to 60, entity alternatives up to 40) so a person can search beyond the first five.
* **Readings a person must choose (offered, never preselected):** for a list reached through another list, the per-item total (`min` / `max` of each item's `sum`, see 5.1) beside the flat total and the flat single item; for a boolean fact
  and an enum of at most 8 values none of which is worded like the fact (another language), one value table per value (`{value: true, others: false}`); for a yes/no fact worded as a negation ("ohne Fenster", "not accessible"; negating
  words of six languages) on a property that is not, the reading and its opposite (the value table `{"true": false, "false": true}` over the reading; a list read as `nonEmpty` has no opposite and is marked). The interface states each
  reading in words. A product of two numbers of a list's items is reported as `unsupported` only when the list is named like the fact.
* **Classes of no subtype (`exact`).** Where every subtype of an entity has classes and the schema shows that a class of the entity is none of them and no superclass of them, the generator proposes it as `exact` (5.1), so a rule about a
  subtype reports such objects as not applicable instead of "needs data". It is part of the entity's proposal: a person confirms it.
* **Supertypes and subtypes (since 2026-12-12).** Classes set for a supertype, also by a person, that its subtype entities realise go to the subtypes (one class, one entity; the objects stay objects of the supertype). A property that only a
  class of a subtype records is offered as a candidate for the supertype's fact, marked as such, and never proposed: the reviewer chooses it if the rules read the fact on those objects. The runner-up of an entity ignores classes another,
  unrelated entity already holds. Every constant a fact is compared with belongs to its demand, also the first, so a series reading is offered where the rules compare each value.
* **A measure and its reference.** A quantity fact worded "<measure> above / below / between <reference>" ("Höhe über Standfläche") whose leading property shares words only with the reference may record that reference (an elevation of the surface) and not the measure. It is shown with a warning and not preselected; the measure may be a `difference` of two properties.
* **Has at least one.** A list read as `nonEmpty` ranks lower when its items record yes/no properties of their own ("a fixed and grip-secure handrail" against handrails with `fixed` and `grip_secure`): that an item exists says less than
  the fact, so it is not preselected on its own; the same holds for a single reference read as `exists`.
* **A relation and a list.** A `relation` fact is one object (Rule JSON 3.0). A list in the twin that holds at most one object per object is offered for it with a warning; where some object records several, nothing is offered and the fact is
  `unsupported` (not `not_in_twin`): the twin has the objects, and which one a relation means is never guessed. Rules that mean all of them declare a `collection` (extraction prompt 17 says so; since 2026-12-12 the merge of an extraction declares a relation that the rules only count or quantify as a collection). A `collection` fact is also offered a single reference of the twin, read as a set of at most one object.
* **Words across languages (since 2026-12-12).** The phrase vector of a compound term of one language is often far from the phrase of another language that means the same ("lichte Durchgangsbreite" and "door clear width"). The semantic evidence is therefore the better of the phrase comparison and a word-by-word comparison (`Similarity.aligned`): compounds are also read as the vocabulary words they are made of, each word counts with its closest word of the other text, in both directions. For a class, its documentation is compared only as a whole: a description that merely mentions the term ("a test run of a self-closing leaf") is no evidence that the class is the term. A fact text that only repeats a part of another one (the label "to be lit" beside the name "has a window to be lit") is not scored on its own.
* **A word another property carries.** When the leading candidate does not carry a content word of the fact and another property of the class does ("window" for a candidate that reads the lamps, with a `window_count` beside it), nothing is preselected: the fact is `unresolved` and the reason names the word and the property.
* **Entity names:** a word that the texts of several classes share (the qualifier of "necessary corridor") weighs less than a word of one class.
* **Not generated:** series, differences, calendar spans, products, closed-world readings, `byClass`. Such facts end `unresolved` or missing and are written by hand or composed by the assistant.
* **Deterministic fallback.** The semantic model is optional and its weights are not shipped. Without it the ranking uses lexical, type, unit, structural and instance evidence and says so in `proposal.configuration.semanticNote`; this is
  not an error. A model that is *named* but missing is reported unavailable (`/api/twin-mapping/status`). Models are pinned by repository, revision and weights hash (`potion-multilingual-128M` recommended,
  `paraphrase-multilingual-MiniLM-L12-v2`, `multilingual-e5-small`), `safetensors` only, never downloaded, no remote code, no new Python dependency. The similarity is a ranking score from 0 to 1, shown as a plain number.
* **Reproducibility:** generation is a pure function of rule set, twin, schema and configuration (same output under any `PYTHONHASHSEED`, input order and concurrency; inputs not modified).

#### 5.3.1 Mapping-quality improvements and evaluation (Issue #195, 2026-12-25)

The deterministic twin-mapping generator was evaluated against reviewed mappings, synthetic regression cases, and extracted regulatory rules paired with Digital Twins. All generated entries remain proposals requiring human confirmation; no automatic suggestion is used directly to decide compliance.

**Changes evaluated:**
- Reduced false entity matches caused by weak shared prefixes and incomplete compound-name overlap, without hardcoding domain-specific entity names.
- Withheld weak relational and derived-boolean suggestions where structural compatibility or partial name overlap did not establish the fact's meaning.
- Allowed strongly supported direct numeric readings with verified units to lead competing candidates.
- Prevented a relation or collection fact from being confidently proposed when its target entity has an ambiguous class assignment. Candidates remain available for review.

**Evaluation results (deterministic fallback, without the optional embedding model):**

| Evaluation | Result |
| --- | --- |
| Seven reviewed fixture datasets | 16/36 correct entity top-1 mappings; 0 wrong entity suggestions |
| Fact mappings across those datasets | 30/104 correct top-1 readings, up from 29/104 before the quality changes |
| Remaining benchmark mismatch | 1, in `fts1-twin03` |
| Twin-mapping regression suite | 281 passed, 9 skipped, 0 failed |
| Real MBO extraction with school Digital Twin | Five previously observed incorrect entity matches withheld; `gebaeude` still maps to `Gebaeude` |
| MBO required fact readings | 105 total: 83 `entity_unresolved`, 22 `unresolved`, 0 proposed |
| Machinery Regulation with industrial-robot Twin | 20 required facts: 2 ambiguous, 5 `entity_unresolved`, 13 unresolved, 0 proposed |

The Machinery/Robot case exposed a dependent relation incorrectly suggested as `assembly_instructions` because its target entity, `eu_einbauerklarung`, was tentatively assigned to `AssemblyInstructions`. The ambiguity safeguard now withholds the relation. Its correct class candidate, `IncorporationDeclaration`, remains available for review. Greedy entity assignment and low cross-language coverage are not solved by this change.

The remaining `fts1-twin03` mismatch is `passage.double_barrier`: the generator proposes an open-world `exists` reading, while the reviewed mapping uses closed-world `present` under accepted assumption `A-2`. The generator cannot safely infer that omission means false from an optional reference alone. This is a reviewer-dependent semantic decision, not grounds for globally replacing `exists` with `present`.

A separate synthetic MBO validation exercised manually confirmed mappings through the RUML engine: 7 objects produced 2 compliant, 2 non-compliant, 1 needs-review, and 2 not-applicable results. This verifies the controlled validation workflow, not the accuracy of automatic mapping selection.

**Limitations:** Automatic coverage remains low on several real and cross-language datasets. The source extractions are not independently validated legal ground truth. These measurements describe the tested fixtures and must not be interpreted as general production accuracy or legal-compliance certification. The nine skipped tests require a configured local RUML CLI or an optional pinned semantic model.

### 5.4 The optional assistant and the review step

* **Assistant (`assist.py`).** Off by default. The request field `assistant` is `off` (default), `dry-run` (builds every request, estimates tokens and cost, sends nothing; always allowed) or `on` (needs the operator's
  `ODOS_TWIN_MAPPING_ASSIST=bedrock`, else `assistant_unavailable`). It handles only facts left `ambiguous`, `unresolved` or `not_in_twin`, through the existing Bedrock client: it may pick a candidate that passed the gates, compose a
  reading from seven closed operations (`valueTable`, `difference`, `calendarSpan`, `allOf` over boolean paths or listed candidates, `filter`, `series`, `perItemTotal`: the nested item of 5.1) over verified schema paths, or answer
  `missing` / `unsure`. It sends the minimum (fact declarations, at most two rule texts per
  fact, candidates with gate results, schema names and documentation, declared enum values; never twin objects, identifiers, numbers, dates or outcomes). The answer is a forced tool call whose schema enumerates the ids it may use; every
  proposal is re-checked (`parse_mapping`, `check_mapping`, units, declared values) and an invalid one is dropped. A valid one becomes one more candidate (`source: assistant`), **never preselected, never confirmed**, without changing a
  fact's status; `missing` is advice only a person can confirm. Budgets are enforced before each request: USD limit (default 0.50 per proposal request), 40 requests, 2 000 output tokens per request, bounded retries; answers are cached by
  the hash of model, prompt version and request. An answer whose reason names other paths (`P<n>`) than its composition reads is dropped as self-contradicting. **Advisory only:** its precision criterion was not met (section 8). A composed value is checked with the classes the reviewer declared as shared (`sharedWith`), so it is not refused for them.
* **Review (`POST /api/twin-mapping/review`, stateless).** Entities: `confirm`, `correct` (other classes, optional `sharedWith`), `reject`, `reset`. Facts: `confirm`, `choose` (another candidate by id), `correct` (a value spec the person
  wrote), `missing` (the person confirms the data is not in the twin), `reject`, `reset`. Only `confirm`, `choose` and `correct` give `confirmed`, each naming a review (reviewer, date, scope); a candidate the person did not choose never
  becomes confirmed. Afterwards `check_mapping` runs; the result carries issues and coverage. Two steps: first the entities, then the facts regenerated on the confirmed classes (`entityClasses`). There is no "accept all".

### 5.5 With an ontology: reviewed anchors (`shared/anchors.py`)

An anchor says that a person reviewed, in the ontology mapping step (SSSOM), which ontology class the legal definition of a term means; when a Rule JSON entity is that term, the generator starts from the reviewed class instead of guessing.
The producer is `odos.ontology_mapping.rule_alignment` (the semantic ontology mapping component); this module reads its document and does not import it. The contract is `odos-rule-alignment`, accepted for **major version 0**
(`parse_alignment` raises `AnchorContractError`, API code `invalid_alignment`, for another format or major). Frame: `ontology.id` and `ontology.sha256`; optional `ruleSet.document` and `ruleSet.sha256`; `mappingSetId` (top level or inside
`ruleSet`); `entities` and `facts` records. `resolve(alignment, ruleset, schema_documents, schema_sha256=...)` puts every entity record into one state:

| State | Condition | Effect |
|---|---|---|
| `confirmed` (verified) | all checks below hold | classes preselected; the entry stays `proposed`; review `anchor-<definitionId>` (reviewer, date, `source: odos-rule-alignment`, term, relation, ontology SHA-256, fingerprints) kept in `reviews` and `provenance.anchors` |
| `proposed` | consistent but unverifiable: schema file hash unknown (no `twinSchema`, or inferred), alignment names no rule set, or rules extracted with another `mappingSetId` | classes preselected, entry `proposed`, warning in `checks` |
| `overridden` | `entityClasses` names classes for the entity | the person's choice wins |
| rejected | `not_in_rule_set`, `conflict`, `contradictory`, `unconfirmed`, `stale`, `ontology_version`, `wrong_document`, `unknown_class`, `invalid` | no anchor; the class is a pointer under `proposal.anchors.hints`; generator scoring decides |
| `no_reuse` | only hints | pointers only |

Checks for `confirmed`: (1) **same ontology file:** `ontology.sha256` equals the SHA-256 of the uploaded `twinSchema` bytes (identical bytes mean the terms and cardinalities the person saw); a different file makes every anchor
`ontology_version` (not applied, a person decides). (2) **same rule set:** `ruleSet.document` equals the rule set's document id and, if given, `ruleSet.sha256` its canonical SHA-256 (`canonical_sha256`: sorted keys, no spaces, UTF-8);
another document is `wrong_document`, another version `stale`, a differing `mappingSetId` leaves anchors only `proposed`. Stale alignments are rejected, never reused. (3) **direction:** `skos:exactMatch` is `equivalent`, `skos:narrowMatch`
is `subset`; broad, close and related matches are hints and never classes. A reviewed close match is evidence for its class in the ranking (`ontologyHint`, since 2026-12-12): the class can lead and be proposed, with a note that it is no equivalence, and a person confirms it as any other proposal. (4) every backing mapping has reviewer, decision time and both fingerprints on this ontology version, comes from a definition that governs the whole document, and
agrees with the others and with the entity's `concept`. (5) the class exists in the schema's namespace.

Effects: the classes are the anchored class and its subclasses minus subtrees another anchor claims, limited to classes with objects. A `subset` anchor sets `predicate_id: skos:narrowMatch`, a note and `partial: true`, and is counted in
`entitiesPartial` and a run's `inputs.mapping.partialEntities` once confirmed: other kinds of the entity are not evaluated. Fact records are hints for the property step only (evidence 0.9, `anchorHints`); a path that fails a gate is never
proposed. **An anchor never confirms a twin mapping:** every entity and fact needs the reviewer's decision, `parse_mapping` refuses an entry confirmed by an anchor review, and a run lists `inputs.mapping.anchoredEntities` (with
`confirmedBy`, `confirmedOn`) only for entities a person confirmed. Without an uploaded `alignment`, and when the application gives `create_router` its optional `job_alignment` port (the ontology
mapping component does), a document's rules get the alignment of its reviewed ontology mappings, computed for exactly the rule set used
(`configuration.anchors.source: document`); `useJobOntology=true` (only with the `job_ontology` port, otherwise refused as `invalid_request`) makes the document's TerminusDB ontology the twin schema, so the anchors can be verified without a second upload. **The no-ontology workflow is unchanged:** without `alignment` the mapping and proposal are identical to before; the mapping id
includes the alignment hash only when one is given.

## 6. Validation workflow and API

### 6.1 Rule sources

A run reads one of: a document's **approved** rules (default; `rulesJobId` with `ruleSet=approved`): the rule review's approved export (`rule_reviews.approved_export`: accepted rules and edits, `review.status: approved`, rejected, pending
and stale rules left out; needs the database); the document's **draft** rules (`ruleSet=draft`, experimental, the unreviewed `rules.json`, labelled "DRAFT rules, not approved" on the panel, the run summary and each finding, with Rule
Review's decisions shown read-only); or an **uploaded** Rule JSON 3.0 file (`rules`; its own review state is reported, not filtered; `ruleSet` is refused with it). The export is all-or-nothing in this code (`ExportBlocked` when any accepted
rule or scope cannot be exported): RUML passes this on as `approved_export_blocked` (422, the blocking rules as `issues`) or `no_approved_rules`, never falls back to drafts and never substitutes a subset. If the rule review later offers a
partial export, the panel shows the rules it leaves out and asks; only then is `acknowledgeExclusions` (the plan's SHA-256) sent (`approved_export_partial` 422 without it, `export_plan_changed` 409 when the plan changed meanwhile, both
with `exportPlan`). The run reports `exportSha256` and `coverage` in `inputs.ruleSource` and a `coverageNote` naming the rules not validated.

### 6.2 Endpoints

All experimental. Errors answer `{detail, code, issues}` with the code also in `X-ODOS-Error`.

| Method, path | Purpose |
|---|---|
| `GET /api/ruml/status` | engine state `disabled` / `unavailable` / `available` (with verified provenance), `converterVersion`, accepted inputs, limits |
| `POST /api/ruml/check` | all input checks without the engine: rule source, twin, mapping summary (confirmed facts, withheld entries, open assumptions, anchored and partial entities, schema issues) |
| `POST /api/ruml/validations` | start a run; 202 with the run |
| `GET /api/ruml/validations`, `/{id}` | the runs of this process, newest first; one run: `queued/running/completed/failed`, progress, error, counts |
| `GET /api/ruml/validations/{id}/result` | report, every record, per-rule outcomes, Data Gap Report; 409 `run_not_finished` / `run_failed` |
| `GET /api/twin-mapping/status` | generator version, `semantic`, `assistant` states, supported models, limits |
| `POST /api/twin-mapping/proposals` | `{mapping, proposal}`; stateless |
| `POST /api/twin-mapping/review` | JSON `{mapping, proposal, decisions, reviewer, date?, scope?}`: reviewed mapping, issues, coverage |

Multipart fields of `check` and `validations`: `rulesJobId` or `rules`, `ruleSet`, `acknowledgeExclusions`, `twin`, `mapping`, `twinSchema` (optional; enables `check_mapping`), `ruleIds` (comma-separated) and, for `validations`, `clock` (`YYYY-MM-DDTHH:MM:SSZ`).
Fields of `proposals`: `rules` or `rulesJobId` (+`ruleSet`), `twin`, `twinSchema`, `ruleIds`, `entityClasses` (JSON entity to classes), `semantic` (`auto`|`off`), `sharedClasses` (`true`), `assistant`, `alignment`, `useJobOntology` (`true`), `acknowledgeExclusions`. Codes: `engine_disabled`,
`engine_unavailable` (503); `missing_twin`, `missing_mapping`, `invalid_rules`, `invalid_twin`, `invalid_mapping`, `invalid_schema`, `invalid_request`, `invalid_alignment`, `invalid_review`, `no_rules`, `no_approved_rules`,
`approved_export_blocked`, `approved_export_partial`, `job_ontology_incompatible`, `export_plan_changed` (409), `entity_class_conflict` (with classes and entities), `assistant_unavailable` (422); `generator_error` (500, a generator defect, with its reason); oversize (413); `busy` (429: more than
3 runs queued or running). Limits: 20 MB per JSON file, twin 50 MB and 200 000 objects, review body 60 MB.

### 6.3 Run lifecycle and outcomes

`prepare` checks everything before queuing: JSON and size, Rule JSON 3.0 schema, twin shape, mapping (`compile_mapping`, plus `check_mapping` with a schema; without one a warning says nothing was checked), rule ids, engine. `RumlRunner` has
one worker and keeps the newest 20 runs and results **in memory only** (gone after a restart; no cancellation; single API process). Rules run one at a time with progress `done/total/currentRule`. An engine failure fails the whole run
(`failed`, code `engine_<Error>`) with no partial result; one rule's own failure does not stop the others.

Per-rule outcome: `evaluated` (the engine ran for at least one object), `not_evaluated` (unsupported construct), `unmapped_subject` (the mapping says nothing about the subject), `unconfirmed_mapping` (the subject's mapping is unconfirmed or
too coarse: objects only need data), `no_twin_objects`, `error` (e.g. a rejected document). `rules` counts them; `conclusion` is `inconclusive` with a `conclusionReason` when no rule was evaluated: compliance counts stay 0 and nothing reads
as a pass. Records keep rule id and hash, source element ids, document id and hash, converter version, mapping id and hash, a deterministic evaluation id, the inputs with their twin evidence, binding and engine input issues (a finding's text names each distinct issue once), every node's
status, reason, role and pointer, the engine response hash and the engine provenance.

### 6.4 Data Gap Report (`gaps`)

Built only from diagnostics the run produced (mapping reasons, binder issue codes, unsupported constructs, rule dependencies, Rule Review decisions for draft runs); it decides nothing. Categories: confirmed and readable; unresolved entity
mappings; unresolved fact mappings; ambiguous or unconfirmed mappings; missing or unrecorded twin data; unsupported derivations; unsupported Rule JSON constructs; facts requiring human judgement; invalid rule dependencies (a draft rule
depends on a rule Rule Review has not accepted; direct, not transitive); unreadable twin values. A fact is listed once per object in the category of its recorded cause; an open mapping is never reported as missing data. Lists are capped at
200 items per category, with counts and examples.

### 6.5 User interface (in words)

The Validation step has an engine selector: SHACL (default, the existing preview, no RUML request) and RUML (experimental). RUML shows the engine state, the rule source (approved by default, "Draft rules Experimental" explicit), mapping and
schema inputs with a live input check, then runs with progress. The results page shows an "Inconclusive" alert when nothing was evaluated, the run summary (engine build, reference time, rule outcomes, per-rule rollup, withheld entries, open
assumptions, Data Gap Report) and per finding the RUML status, deciding node, node trace, source references, inputs read from the twin and provenance. While no mapping file is chosen, "Generate mapping proposals" leads through coverage by
status; entities (confirm, correct with class search, reject); "Propose facts for the confirmed classes"; facts grouped Proposed / Ambiguous / Unresolved / Missing data with evidence and candidate search (confirm, reject, "Data missing"); a
reviewer name and "Apply decisions"; then "Export mapping" or "Use for RUML validation" (disabled while errors exist). For a document with an ontology (when the semantic ontology mapping component is installed and wired), the proposals use its reviewed mappings and, for a TerminusDB ontology, offer it as the twin
schema; anchored entities show their ontology review and "preselected, your confirmation is required". A partial approved export is shown with the rules it leaves out and runs only after "Validate the N exportable rules only"; the results
repeat which rules were not validated. The page sets no reference time (the run's start is used).

Per finding, the results page is compact (the finding fits one screen). The two cards carry the comparison: the requirement card shows the required value with its operator and the legal text, the twin card the object by name and the actual
value, with the shortfall or margin as the difference of the two engine values (exact decimal arithmetic on the reported texts). A computed value shows a one-line calculation in usual notation with the properties' names, then the engine's
values, then the engine's result; the intermediate steps are expandable. When a result rests on several conditions, a table lists condition, required, actual and result, marked "all of these must hold" or "alternatives"; a failed
requirement is red, while a case that was not selected or an exception that does not apply is neutral ("Not selected", "Does not apply"). Aggregates show their result with the contributing objects expandable. Missing data that prevents a
decision is a visible box; unknown values that decided nothing are in a collapsed section. Collapsed by default: applicability, case selection and exceptions; full reasoning; values read from the twin; technical details (RUML status,
node trace, raw inputs, provenance, extraction diagnostics). The run summary is one collapsed line. The sidebar searches by rule id, legal paragraph ("§ 6" matches that paragraph exactly), object name or id, and rule text, filters by
paragraph and status, and lists the matching findings; previous / next, the list and every panel always show the same finding. The notation (`formula.ts`) only re-prints the rule's own arithmetic text; values are never computed in the browser.

## 7. Reproducibility and testing

**Deterministic:** conversion (fixed timestamps, ids derived from rule hash and path, depth-first node keys): the same rule and limits give byte-identical documents; engine requests (document, inputs, an evaluation id derived from both) are
byte-identical across runs, evaluated in `complete` mode with a fixed clock; mapping generation is a pure function of its inputs and configuration. **Checked by:** the golden digest (every rule of FTS-1 on twin 03 with the committed mapping
through the real engine, twice per process; request and response hashes and outcome counts, written to `ODOS_RUML_GOLDEN_OUT` and compared across amd64 and arm64 by CI; a converter-version change changes every document hash and hence the
digest); generator reproducibility tests (`PYTHONHASHSEED` 0, 1 and 4242 in subprocesses, input order, concurrent requests, no input mutation, run order on a shared similarity object); tests that depend on an installed model pin it off
(`ODOS_TWIN_MAPPING_MODEL=off`) or use a deterministic hash embedder; no test calls a paid model or the network.

**Strategy by topic** (organised by directory; individual files are being consolidated):

| Topic | Where | What is held |
|---|---|---|
| Converter, expressions, numbers | `tests/validation/ruml/` | convert-or-refuse per construct and rule, the guard linter, exact-or-refuse numerics and bounds, every limit tested set low, independent synthetic rule sets (three domains, two languages) that convert or refuse generically |
| Binding and mapping | `tests/validation/ruml/` | strict `parse_mapping` rejections, `check_mapping` errors and warnings, withheld unconfirmed and open-assumption entries, missing vs empty lists, nested field types, aggregates, relation cardinality, the older binding formats |
| Status, engine adapter | `tests/validation/ruml/` | status from child nodes; direct reading equals the full combination on all rules and synthetic derogations with random consistent engine answers; fake executables for every failure class; provenance (verified, mismatch, replaced, malformed, missing, required) |
| Real-engine differential | `tests/validation/ruml/` against `tests/rule_json_v3/oracle.py` | the oracle and an independent twin reader evaluate the same objects (suite variants, objects sampled from the rule set's declarations, hand-pinned boundary objects, synthetic derogations); every engine test asserts the engine reported no input issue |
| Golden digest | `tests/validation/ruml/` | as above; cross-architecture comparison in CI |
| Mapping safety | `tests/validation/twin_mapping/` | every generated entry is `proposed` and valid; a generated mapping alone decides nothing with the real engine; only chosen candidates become confirmed; missing data decided by gates, not scores; no domain names built in (renamed fixtures give the same result); assistant requests, budgets and dry run offline |
| Anchors | `tests/validation/twin_mapping/` | the frame, every state and rejection code, narrow match is partial, hints never become classes, fact hints never bypass gates, a cardinality change on the ontology is refused at binding, output without anchors unchanged |
| API, boundaries | `tests/validation/ruml/`, `twin_mapping/`, `tests/validation/` | engine states, every input refusal, runs with progress, outcomes, inconclusive runs, engine failure, approved export (database); the import boundaries of 2.4 |
| Frontend | `frontend/src/demo/ruml/*.test.tsx` | against a fake backend that records requests: SHACL default makes no RUML call, disabled or unavailable engine, refused mapping, full run, failure, Data Gap Report, mapping proposals (only the user's decisions are sent) |

## 8. Benchmarks (short)

Methodology. (1) **Oracle differential:** the real engine against the executable Rule JSON 3.0 oracle on the FTS-1 suite variants, on objects sampled from a rule set's own declarations and constants, and on synthetic derogations; a
disagreement is a defect. (2) **Cross-domain gold mappings** for the generator: fictional twins in several languages, each with a hand-written gold mapping (present and absent facts); `rack-it` and `clinic-nl` were written, with their gold,
before the generator 0.2 code. (3) **Seeded defects:** a twin with known violations, to see which are found after review. (4) **End to end** on the fictional twin through API and UI against a direct pipeline run. A simulated reviewer
confirms exactly what equals the gold; "top-1" means the preselected reading equals the gold. Apart from the runs marked blind, the fixtures were also used while tuning. Detailed reports and raw results are archived outside the repository.

| Check | Result |
|---|---|
| Engine vs oracle, FTS-1 twin 03 | 249 of 249 rule-object results agree; 1534 of 1534 over the four suite variants; 8280 of 8280 sampled objects; 6000 of 6000 synthetic derogation objects |
| Engine vs oracle, three synthetic rule sets (converter 0.4.0) | 26 400 evaluations, 0 disagreements |
| End to end, FTS-1 rules, twin 03, committed mapping | 25 rules: 21 evaluated; 253 records, 214 findings, all identical to a direct pipeline run, response hashes included |
| Golden request set | 249 requests, identical on repeat and after a rebuild; 498 recorded requests replayed with an emulated amd64 binary: byte-identical to arm64 |
| Generator, 4 cross-domain cases (16 entities, 44 present facts), confirmed entities | fact top-1 32 of 44 with the embedding model, 21 of 44 lexical fallback; 0 wrong, 1 false proposal for an absent fact; no present fact declared missing |
| Generator, blind fixtures `rack-it`, `clinic-nl` (confirmed entities) | top-1 9/16 and 12/16; derived facts reachable 6/7 and 6/6; 0 wrong |
| Real engine, generated mapping | the unreviewed mapping decides 0 object-rule pairs in all 6 cases; accept-every-suggestion stress: 0 contradictions with the gold results |
| Assistant, 8 fictional fixtures, 24 runs, 351 gold facts | automatic top-1 112 (deterministic), 175 (with embeddings), 175 (with assistant); reviewer-assisted 213; 14.6 % of checked suggestions wrong (strict) against a criterion of 10 %: **not met**; about USD 0.8 per pass |
| Anchors, 8 fixtures, simulated reviewer | FTS-1 producer alignment (measured when anchors still confirmed; now they only preselect, so every entity needs a decision): entity decisions 12 to 8, coverage unchanged; oracle anchors (upper bound): readable facts 0-3 to 8-14 on the cross-language cases |
| Seeded defects, 10 types, local non-public extraction and twin | 2 of 10 detected even with a perfect reviewer; the rest blocked upstream (rules, unsupported computations) |

## 9. Known limitations and open items

* **Refused constructs** (4.3) give NEEDS_REVIEW, never a pass; FTS-1: 2 of 25 rules (a derogation rule, a definition) do not convert. Converter conservatism: booleans as `in` operands or in two-valued tests are evaluated strictly (sound,
  possibly less decisive); a derogation on a single node is exact only while its condition occurs once in the tree; an object classified only as a supertype of a change's subtype stays undecided where the oracle applies the change; derived
  facts always use `means`; areas above 1 km^2 are refused; the 1 micrometre length grid is a prototype default (no per-rule resolution policy). A fact of a subtype read in a rule about its supertype, and a fact of another object reached by
  several relations or collections, stay refused. A fact the twin does not record cannot be stated by the reviewer (no constant values in the contract): an exception that depends on it leaves the rule undecided.
* **Unconfirmed entries are withheld:** they and entries resting on an open assumption never decide. In the FTS-1 mapping two proposed readings stay open (fall height = platform height, coverage = at least one assigned guardrail) and their
  facts are withheld.
* **Single-object limits:** an aggregate over a relation reads at most one object (several: `not_unique`; a missing reference or another class: unknown). One twin class realises one entity unless a person declares `sharedWith`. The twin
  cannot tell "not documented" from "not recorded"; every omission policy is a visible, reviewed assumption. The twin is an uploaded TerminusDB export (no live connection).
* **No persistence:** runs and results live in memory (newest 20), no cancellation, one API process; decisions on the results page are browser-session only; the proposal and review endpoints store nothing and confirmations do not carry over
  to a re-extracted rule set. Advisory and REVIEW results are not counted in the shared summary; there is no SHACL/RUML comparison mode (Issue #136); shared statuses for "needs a person" and "advisory" need agreement with the SHACL owner.
* **Generator:** missing data is mostly withheld (`unresolved`), not detected, because a compatible property almost always exists; false proposals come from the elimination rule (a single type- and unit-compatible candidate with weak name
  evidence, noted "check it"); entity assignment is greedy; `max_hops` is 2; the derivations of 5.3 are not generated; the UI has no free-form correction (the API accepts `correct`); a hand-written mapping is trusted as before; the semantic
  model is optional and **not shipped** (0.7-0.8 GB memory when used), so cross-language twins get few proposals without it.
* **Assistant:** off by default and advisory; the precision criterion was not met and it adds no defect type beyond the embedding candidates; one wrong suggestion can hide a defect, hence none is ever preselected or confirmed; it maps no
  entities and ignores facts the generator proposes. Data leaves the machine only in `on` mode (EU Bedrock).
* **Anchors:** the page builds no alignment file upload (the document's own alignment is used where the ontology mapping component provides it); an alignment without a `ruleSet` block leaves anchors `proposed`; the twin schema must be the very ontology file that was reviewed (a
  non-TerminusDB ontology cannot be). A SHACL compiler for the same mapping is not built.
* **Upstream (not changed here):** an invalid accepted rule still blocks the approved export (a partial export needs the user's confirmation); extraction names entities and facts differently per run, so a mapping fits one extraction (use
  proposals); dropped or wrong extracted rules reach the engine as written.
* **Placement debt:** the mapping contract (`parse_mapping`, `check_mapping`, `InvalidBinding`, the twin reader) still lives in `ruml/`; `convert.py` (about 1 900 lines) and `generate.py` (about 1 300) are large.
* **Engine and operations:** bus factor one (single maintainer, one release, no repository); the x86_64 binary was only built under emulation; each batch starts a process.

## 10. Licensing and third-party notices

* **`ruml-parser` 0.3.0: copyright notice unresolved.** Its MIT notice names a copyright holder (Microsoft Corporation) that does not match the crate's publisher (an individual; no repository, one release); the README refers to a
  `LICENSE-MIT` that is not in the package. It needs written confirmation from the author or a legal opinion. **Therefore the `ruml-cli` binary and the `backend-ruml` image stay local and experimental and must not be distributed:** no
  registry push, release or downloadable binary or image, and no CI artifact containing them. The image is tagged `odos-backend-ruml:local-only`, carries the label `org.odos.distribution` and holds the licence files of every compiled crate
  and the Rust standard library under `/opt/odos-ruml/licenses/` and `/opt/odos-ruml/LICENSING.txt`. Local build and test are not affected.
* **Schemas and trademark.** The binary embeds three RUML JSON schemas (Apache-2.0, Rulemapping Group GmbH), byte-identical to `Law-as-Code-Institute/ruml` tag `v1.0.0`; their licence files are stored with the crate's notice. "RUML" is a
  trademark of that company; a user-facing feature name is an open naming decision. The 83 crates in `backend/ruml-cli/Cargo.lock` are permissive; the build image `rust:1.90-slim-bookworm` has no single licence.
* **Deferred: SBOM and notices.** Issue #145 is a proof of concept and it is not decided whether RUML becomes the validation engine, so the project's SBOM (`sbom.spdx.json`), `frontend/notices/` and the Legal Notices page are unchanged: they do not
  list the Rust crates, the Rust image or the engine. They are updated with the full SBOM update about one week before Demo Day, if RUML is kept; the research tooling for it (Cargo ecosystem in the SBOM and notice collectors, a notice
  verifier test, the reproducible-build check and the CI workflow) is archived. Before the engine is distributed or the image is published: resolve the `ruml-parser` notice, add the Cargo part to the SBOM and notices, and review the base image.
* **Model weights are not in the repository or the image.** The pinned embedding models (MIT, Apache-2.0) are mounted read-only and loaded from local files only; no Python dependency was added for them.
