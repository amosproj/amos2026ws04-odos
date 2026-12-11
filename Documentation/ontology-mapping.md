# Definition-to-ontology mapping

Status: implemented on `feature/semantic-ontology-mapping` (December 2026), not yet merged.

ODOS links the terms a legal document defines (Definitions JSON 1.3, [definitions-json.md](definitions-json.md)) to the classes, properties and enumeration values of an ontology the user uploads. The backend ranks candidates deterministically and offline. A reviewer accepts, rejects or edits them, the decisions are stored per document, the result can be exported as JSON and as SSSOM TSV, and **the accepted mappings reach rule extraction**: they are put into the LLM requests whose legal text uses the defined term.

What a mapping is not:
- It is not a legal interpretation. The legal wording always prevails, and the model is told so.
- It is not an executable rule and not a binding of digital twin data. RUML and SHACL validation (`odos.validation`) are unchanged and do not read these mappings. Mapping a rule's entities to twin data stays a separate step. The one thing that leaves this module is Rule JSON `concept`, which a twin binding may read as an exact identifier: section 7 says when it is set.

## 1. Architecture

`backend/src/odos/ontology_mapping/`:

| File | Responsibility |
|---|---|
| `model.py` | Pydantic models: `OntologyTerm`, `Ontology`, `Evidence`, `Candidate`, `Suggestion`, `Decision`, `DecisionRequest`; the five SKOS predicates and what each means. |
| `parsers.py` | `parse_ontology(bytes, filename) -> Ontology`: TerminusDB schema JSON, the older ODOS `{id, classes[]}` JSON, and RDF (Turtle, RDF/XML/OWL, N-Triples, N3, TriG, JSON-LD) through rdflib. One normalised model with the original identifiers, IRIs, namespaces and CURIEs. |
| `text.py` | Language-neutral normalisation: Unicode folding (ä→ae, ß→ss, accents removed), identifier splitting (camelCase, snake_case, kebab-case), a light German/English stemmer, stopwords, character trigrams. |
| `matching.py` | The staged matcher (section 3). `suggest_all(definitions, ontology, semantic=None)`. |
| `store.py` | Persistence in the job directory, decisions, ontology versions, the review view and term search (section 5). |
| `sssom.py` | SSSOM TSV export and a structural validator (section 6). |
| `llm_context.py` | What rule extraction receives (section 7). |
| `rule_alignment.py` | Reuse of reviewed mappings for the entities and facts of an extracted rule set ([ontology-alignment-after-extraction.md](ontology-alignment-after-extraction.md); the contract for the twin-mapping generator: [ontology-anchor-handover.md](ontology-anchor-handover.md)). |
| `evaluation.py` | Quality measurement against curated expected mappings (section 8); CLI `backend/scripts/evaluate_ontology_mapping.py`. |

Changed elsewhere:
- `api.py`: the endpoints of section 4.
- `rule_extraction_jobs.py`: loads the applicable mappings when a run is planned, shows them in the preview, passes them to each request and records their use in `_generation.ontologyMapping`.
- `llm/extraction/request_context.py`: `prepare_chunk(..., ontology=None)` adds `context.ontologyMappings` to a request.
- `llm/extraction/prompt.py`: `system_prompt(..., ontology_note=False)` adds the ontology-mappings instruction only when mappings are sent.
- `llm/extraction/runner.py`: passes the mappings through, and removes a `concept` the model writes into an entity or fact (only a reviewed mapping sets it).
- Frontend: `DefinitionExtraction.tsx` (the existing Definition Extraction page) now uses the backend instead of its own matcher. `ontologyMapping.ts` holds only the API types and the wording. `live.ts` has the API client, and the rule extraction preview shows how many accepted mappings a run uses, or why none can be used.

No new runtime library: rdflib and PyYAML were already locked (PyYAML through docling). PyYAML is now also declared as a direct backend dependency, because the SSSOM validator reads the metadata block with it, and the SBOM has the matching `DEPENDS_ON` relationship. The frontend has no new package.

## 2. Ontology formats

| Format | How it is read | Tested with |
|---|---|---|
| TerminusDB schema JSON (array with `@context`) | Classes with `@inherits`, `@documentation` (`@label`, `@comment`, `@properties`), properties (`Optional`/`Set`/`List` unwrapped to their class), `Enum` with `@value` | the three validation-suite fixtures (school building, industrial robot, fictional technical equipment) |
| Older ODOS schema JSON `{id, classes[]}` | Classes and their properties; `parentId` is not read as inheritance | unit test |
| Turtle, RDF/XML (OWL), N-Triples, N3, TriG | rdflib; `owl:Class`, `rdfs:Class`, `skos:Concept`, object, datatype and annotation properties; `rdfs:label`, `skos:prefLabel`/`altLabel`/`hiddenLabel`, `rdfs:comment`, `skos:definition`, `rdfs:subClassOf`, `rdfs:domain`/`range`, `owl:versionInfo` | unit tests (labels in several languages, namespace collision, versions) |
| JSON-LD | rdflib with only an inline `@context` | unit test |

Refused (HTTP 422 with an `X-ODOS-Error` code): files over 10 MB or with over 50,000 terms, non-UTF-8 text, a remote JSON-LD `@context` or `@import` (no network access while parsing), XML with `<!ENTITY` declarations, duplicate identifiers, and a file without classes or concepts.

A term keeps its own IRI. TerminusDB properties are owned by a class, so a property gets the id `<schema><Class>/<property>` and keeps the IRI `<schema><property>`; the same property name on two classes gives two terms. Prefixes are taken from the file, or derived from the schema IRI (`school_building:`, `industrial_robot:`). Terms are sorted by id, so the result does not depend on the order in the file.

The formats in this table are the only ones supported, and each was tested only with the files named. Other OWL constructs (restrictions, property chains, imports) are not interpreted.

## 3. Matching

The matcher never calls a model or the network. For each definition it compares the term, its citation form, aliases and designations, plus the definition text, with every term's label, local name, synonyms, description and structure. An inverted index of normalised tokens and trigrams limits the comparison to terms that share something.

| Stage | Evidence (`stage` · `measure`) | Score |
|---|---|---|
| Lexical | normalised label equality (`geschosse` = `Geschoss`, `OccupiedRoom` = `occupied room`) | 1.0 (label), 0.95 (other names) |
| Fuzzy | token Dice and character-trigram Dice ≥ 0.72 | 0.85 × similarity |
| Compound / phrase head | the shorter name (≥ 4 characters) is the head of the longer one (`Treppenraum` → `Raum`) | 0.72; suggests broad or narrow |
| Synonym / documentation | names in a term's documentation (`@label`, `skos:altLabel`, documented property names) | 0.9 equal, 0.8 × similarity |
| Description | the ontology term's name appears in the definition text, or the defined term in the term's description; a one-word term also as a close variant (trigram Dice ≥ 0.8: `Sonderbauten` / `Sonderbau`), found through a five-letter prefix index of description words | 0.6 to 0.66 |
| Structural | superclass named in the definition, owning class named, a relation property whose range is the candidate, TF-IDF cosine | +0.02 to +0.08, never alone above 0.6 |
| Semantic (optional) | a `SemanticScorer` (for example multilingual embeddings) blended 0.7 / 0.3 | off by default |

A candidate needs a score of at least 0.55. At most five are kept, ranked by score, then by the TF-IDF closeness of the term's label and description to the definition text, then by id. A relation property (`hasStair`) gives its evidence to its range class (`Stair`) and is itself demoted. The score is a similarity in [0, 1]. It is not a probability, and the API and the page call it "similarity".

The suggested relation (`suggestedPredicate`) is `skos:closeMatch` for equal or near-equal names, broad or narrow for compound heads and subclasses, and `skos:relatedMatch` otherwise. **The matcher never suggests `skos:exactMatch`**: identical names do not prove the same meaning, so only a reviewer with a comment can choose an exact match.

Warnings shown with the candidates: several candidates score alike (also within one class hierarchy), the property name is shared by several classes, the definition is marked ambiguous or uncertain, the term is defined more than once, the definition has a limited scope, the term is too short for name matching. A definition without candidates is shown as "no candidate". The reviewer can then search the ontology or confirm that no term fits.

The output is deterministic: the same definitions and ontology give the same candidates, scores and evidence in every process. A test runs the matcher under several `PYTHONHASHSEED` values, because a tie broken by set order once changed which terms were compared.

**Embeddings were measured and are not enabled.** The measurement used matcher 1.0.0; 1.1.0 changed only the inflection lookup and the order of equal scores. Two multilingual sentence-embedding models that were already in the local Hugging Face cache were run offline with transformers (mean pooling, cosine similarity) on the three domains of section 8:
- `paraphrase-multilingual-MiniLM-L12-v2`
- `multilingual-e5-small`

Two uses were measured:

| Use | Result |
|---|---|
| Re-ranking the matcher's candidates (the `SemanticScorer` stage, 0.7 × matcher + 0.3 × cosine) | No gain on any domain. MiniLM lowered equipment from P@1 0.87 / R@1 0.93 to 0.80 / 0.86; e5 changed nothing. |
| Proposing candidates by cosine for definitions without any lexical candidate | MiniLM at ≥ 0.7 found nothing new and added a false suggestion on school. e5 raised robot R@1 from 0.79 to 0.86 but added 3 false suggestions there, and 37 on school, where its similarities are high for almost every pair. |

The benefit did not justify a model dependency of several hundred megabytes, so the interface stays in place and is off by default. The measuring script is not part of the repository; it needs only `transformers` and a local model.

## 4. API

All endpoints are under `/api/jobs/{job_id}/ontology-mapping`. None calls a model.

| Endpoint | Purpose |
|---|---|
| `POST /ontology` (multipart `file`, form `source` = `enterprise`/`industry`) | Upload an ontology, or a new version of it, and rank the candidates. Returns the review view. |
| `GET ` | The review view: every definition with its candidates (and the terms they name), evidence, warnings, decisions, whether each accepted decision still applies, counts, and the five relations. `{"ontology": null}` without an ontology. |
| `POST /regenerate` | Rank again, for example after the legal text changed (`suggestionsStale`). |
| `POST /decisions` | `{definitionId, objectId, action: accept/reject/unmappable/reset, predicate, comment, reviewer, expectedRevision}` |
| `DELETE ` | Remove the ontology and all decisions. Rule extraction then runs exactly as without an ontology. |
| `GET /terms?q=` | Search terms for a manual choice. |
| `GET /history` | The event log. |
| `GET /export.json?download=` | The internal mapping document (section 6). |
| `GET /export.sssom.tsv?candidates=&download=` | SSSOM TSV. |
| `GET /llm-context` | What rule extraction will receive, and why other decisions are left out. |

Review rules, enforced by the backend:
- A reviewer name is required.
- Accepting needs a relation. It also needs a comment when the relation is `skos:exactMatch`, when the definition is uncertain or ambiguous, or when the term was chosen manually rather than from the candidates.
- Rejecting needs a reason.
- "No fitting term" (`unmappable`) is refused while the definition has accepted mappings.
- A definition may have several accepted mappings, for example a class and a property.
- Every review row has a `revision` (a hash of its decisions). A decision that names the revision it was made on is refused with 409 `decision_conflict` when another tab or reviewer changed the row meanwhile; the page then reloads the row instead of overwriting the other decision.
- A decision is refused with 409 `definitions_changed` while the suggestions were made for other definitions (another Legal JSON or definition extractor version): match again first.

## 5. Persistence and versions

Each job directory has an `ontology_mapping/` folder:
- `ontologies/<sha256>.source` and `ontologies/<sha256>.json`: an uploaded file as received, and the normalised ontology. The current and the previous version are kept, so a reader that loaded the previous state still finds its ontology; older ones are deleted.
- `state.json`: which ontology version is in use, the suggestions, the decisions, the version history and the mapping set id. It is written last and is the commit point: an upload that fails half-way (disk full, crash) leaves the previous mapping in force.
- `events.jsonl`: an append-only log of uploads, decisions, resets and invalidations. An event is appended only after its change was committed; a line cut off by a crash is skipped when the log is read.

Every file is replaced atomically (temporary file, fsync, rename), so a reader sees the old or the new content. Writes are serialised by the API's lock; the backend runs one worker process (`backend/Dockerfile`). An uploaded file is parsed before the lock is taken, because a large RDF file can take seconds; matching 12,000 terms against 50 definitions takes about 0.5 s. Every decision stores the fingerprint of its ontology term and of the definition (text, scope, anchor).

When a new ontology version is uploaded, a decision is kept (`carriedFrom` = the earlier version) if its term is unchanged. Otherwise the decision is dropped and the log records `decision_invalidated`.

An accepted decision is used only while it still applies. It stops applying when it was made on another ontology version, when its term changed, or when its definition was removed or changed. The view gives the reason, and the page shows it ("not used by rule extraction: …").

Deleting the job deletes the folder. The mapping uses no database table: with `ODOS_DATABASE_ENABLED=1` the job directory lies in `ODOS_STORAGE_DIR` (the `backend_storage` volume in `compose.yaml`) next to the files the database rows point to, so it is restored with the job after a restart (tested in the run of section 8a) and removed with it.

## 6. Exports and SSSOM

**SSSOM TSV** ([SSSOM](https://mapping-commons.github.io/sssom/) 1.0) has a `#` YAML metadata block and one row per mapping.

The metadata block holds `curie_map`, `mapping_set_id`, `mapping_set_version` (a content hash), title, description, license, `mapping_tool` and its version, and the subject and object sources with their versions.

Columns per row:
- `subject_id` and `subject_label`: the definition, as `odosdef:<definition id>`.
- `predicate_id`.
- `predicate_modifier`.
- `object_id`, `object_label` and `object_type`: the ontology term, as its CURIE.
- `mapping_justification`.
- `mapping_date`.
- `reviewer_label`.
- `similarity_score` and `similarity_measure`.
- `match_string` and the match fields.
- `comment`.

Decisions and candidates become rows as follows:

| Decision | Row |
|---|---|
| accepted | the reviewer's relation, `semapv:ManualMappingCuration`, reviewer, comment |
| rejected | `predicate_modifier: Not` with the rejected relation, `semapv:ManualMappingCuration` |
| unmappable ("no fitting term") | object `sssom:NoTermFound` with `skos:relatedMatch`, the weakest relation: not even a related term was found |
| made on an earlier definition text or ontology term | no row: it is not part of the current set |
| pending candidate (only with `candidates=true`, and only while the suggestions are current) | the suggested relation, `semapv:LexicalSimilarityThresholdMatching` (`semapv:CompositeMatching` when structural evidence contributed), similarity score |

Direction: the subject is the legal term and the object the ontology term. `skos:broadMatch` means that the ontology term is broader. `confidence` is never written, because the matcher has no calibrated confidence, and the similarity score is not one. The license defaults to `https://w3id.org/sssom/license/unspecified`; set `ODOS_SSSOM_LICENSE` to declare one.

Before anything is returned, the export is checked by `sssom.validate`. The check covers:
- the YAML block and the required mapping set slots;
- the required columns;
- CURIEs with declared prefixes;
- the SKOS predicates and the semapv justifications;
- `Not` as the only modifier;
- scores in [0, 1];
- the absence of `confidence`.

The subject id prefix and `subject_source` name the Legal JSON the current definitions come from. A test reads an export back (YAML block, rows, CURIEs expanded with the `curie_map`) and compares it with the stored decisions. The exports were also cross-checked with the reference implementation, [sssom-py](https://github.com/mapping-commons/sssom-py) 0.4 (`sssom validate`, `sssom convert -O json`): the MBO run of section 8a (4 and 21 mappings) and, after the audit, a set with an accepted exact match, a narrower match, a rejection and a `sssom:NoTermFound` row (4 mappings; 11 with candidates). It accepted all of them without any message. sssom-py is not a runtime dependency: it pulls in pandas, linkml and their dependencies, and ODOS writes the format itself.

**The JSON export** (`odos-ontology-mapping` 1.0) is the review view plus the history. It keeps what SSSOM does not carry: the legal citation and scope, uncertainty, warnings, review comments, decisions on "no fitting term", whether each decision applies, and the ontology versions.

## 7. Rule extraction

When a rule extraction is planned, `llm_context.load` reads the job's mappings. It uses them only while the stored definitions are current for the effective Legal JSON, and it never extracts the definitions itself. It keeps only **accepted decisions that still apply**. Pending, rejected, unmappable and stale decisions are counted in `excluded` and never sent.

For each request (one extraction target with its context), `select` includes a definition's mappings only when the following hold:
- the target defines the term, or its wording or heading uses the term (normalised and inflection-tolerant);
- the definition's legal scope covers the target (`out_of_scope` otherwise);
- the mappings fit a budget of their own, `ONTOLOGY_CONTEXT_TOKEN_BUDGET` = 2,000 tokens. The legal context budget, the chunking, the coverage checks and the recovery are unchanged. If a request would no longer fit with the mappings, it is rebuilt without them, and the omission is recorded.

Each entry gives:
- the definition id, term, names, citation and element ids;
- the definition text, unless the request already carries it;
- the scope and uncertainty;
- per mapping: the relation (what the relations mean is said once, in the system note), and the term's CURIE, kind, label, owner, parents and range. The term's description is not sent: ontologies written for a regulation carry thresholds, duties and citations there, and the legal text must stay the only source of requirements (the reviewer sees descriptions in the review UI).

The whole ontology is never sent.

The system prompt receives one more paragraph, only when a request carries mappings (`SYSTEM_NOTE` in `llm_context.py`). It says that the mappings are not legal text: they must never be cited, no condition, value or obligation may be taken from them, and `concept` must never be written. It also says that only an exact match is the same thing, and that the legal wording prevails. Without an ontology, the system prompt and every request are byte-for-byte those of a run without this feature; a test checks this.

After the run, `annotate` sets Rule JSON 3.0 `concept`. A consumer may read it as an exact identifier (the planned twin binding maps an entity to a class through it), so it is set only when all of these hold:
- a reviewer accepted `skos:exactMatch`, and it is the definition's only exact match;
- the definition applies to the whole document and has no uncertainty about its meaning or scope (`ambiguous_term`, `deeming`, `extension`, `duplicate_term`, `scope_default`, `missing_definition_text`, `external_definition`, or validation status `ambiguous`; `spans_pages` and `abbreviation` do not count);
- a `definition` rule cites the definition's element, and its name (same stemmed words up to a short inflection suffix) or else its text names the defined term, so the rule belongs to exactly this definition. Two definitions in one paragraph (`Bauliche Anlagen` and `Anlagen` in MBO § 2 (1)) are told apart this way; a rule that cannot be attributed gets nothing;
- no other definition claims the same entity or fact name with another concept;
- the ontology term's kind fits the declaration: a class or SKOS concept an entity, a property or enumeration a fact.

Close, broad, narrow and related matches are never written as `concept`. A `concept` the model writes is removed when its answer is read, and a `concept` the current mappings do not confirm (from an earlier run whose mapping was reset since) is removed from the rule set; with no ontology and no such concept, `rules.json` is exactly as without this feature. The `concept` value is the ontology term's id: a class IRI, or for a TerminusDB property the class-scoped `<schema><Class>/<property>`. `_generation.ontologyMapping` records:
- which concepts were attached, which were not and why, and which were removed;
- the policy;
- per request, which mappings were included, omitted or out of scope.

Rules stay traceable to the legal text: `src` still cites only legal elements, and the coverage checks are unchanged.

The extraction preview shows "Accepted ontology mappings: N for M definitions", "None (no ontology)", or why none can be used: the definitions are not current, or the stored mapping cannot be read. In both cases the extraction runs without mappings.

## 8. Measured quality

`backend/scripts/evaluate_ontology_mapping.py --definitions … --ontology … --gold …` compares the matcher's top candidates with curated expected mappings. The baseline is a port of the earlier frontend matcher (token Dice ≥ 0.65, label only, unique best).

Metrics:
- P@1: among definitions that got any candidate, the share whose top candidate is expected.
- R@1 and R@5: among definitions with an expected mapping, the share with an expected term first, or among the first five.
- Coverage: the share of all definitions that got any candidate. A definition without an ontology counterpart should get none, so the highest useful coverage is the share of definitions with an expected mapping (school: 12 of 50 = 0.24).
- False suggestions: definitions without an expected mapping that got a candidate.

The counts behind each value are in the script's `--json` output; for school with matcher 1.1.0: 11 definitions with candidates, 8 of them with an expected top candidate (P@1 8/11), 12 with an expected mapping (R@1 8/12, R@5 9/12), coverage 11/50, 1 false suggestion.

| Domain (definitions → ontology) | Matcher | P@1 | R@1 | R@5 | Coverage | False suggestions |
|---|---|---|---|---|---|---|
| School: 50 definitions ODOS extracts from the MBO → `01-school-building` (12 expected, from the issue #129 tables) | baseline | – | 0.00 | 0.00 | 0.00 | 0 |
| | staged 1.0.0 | 0.80 | 0.67 | 0.67 | 0.20 | 1 |
| | staged 1.1.0 | 0.73 | 0.67 | 0.75 | 0.22 | 1 |
| Robot: 18 invented English definitions (EU machinery style) → `02-industrial-robot` (14 expected) | baseline | 0.86 | 0.43 | 0.43 | 0.39 | 1 |
| | staged 1.1.0 | 0.79 | 0.79 | 0.86 | 0.78 | 1 |
| Equipment: 17 invented German definitions (standard style) → `03-fictional-technical-equipment` (14 expected) | baseline | – | 0.00 | 0.00 | 0.00 | 0 |
| | staged 1.1.0 | 0.87 | 0.93 | 0.93 | 0.88 | 1 |

The school gold is `dev-fixtures/validation-test-suite/ontology-mapping-gold/01-school-building.gold.json`. The robot and equipment definitions and their expected mappings are in `backend/tests/ontology_mapping/synthetic_domains.py`. They were written before the matcher was tuned and were then held out: no threshold was changed for them.

**Why school coverage is low.** By the gold (the issue #129 tables), 38 of the 50 MBO definitions have no counterpart in the school ontology (for example Bauprodukte, Bauart, Gebäudeklasse 1 to 5, Grundflächen der Nutzungseinheiten, Typenprüfung; the ontology has no building-class enumeration). The matcher offers nothing for 37 of them; the 38th is the false suggestion Anlagen → Toilet. Coverage can therefore not exceed about 0.24. Of the 12 definitions with an expected mapping, each miss was checked by hand:

| Domain | Missed term | Cause | Kind |
|---|---|---|---|
| School | Sonderbauten | The irregular plural (Bau → Bauten) was never looked up in the descriptions that say "Sonderbau". | Matcher failure, **fixed in 1.1.0** (prefix index for the inflection stage). It is now found (R@5); four candidates score alike and are flagged, and the expected property ranks second after its class `LegalClassification`. |
| School | Höhe | The ontology has no building height. The expected terms are the inputs from which a height is computed (`floor_elevation_m`, `aufenthaltsraum_possible`, `storeys`). | Missing concept; at most related. The two candidates offered (`declared_high_rise`, `rough_opening_height_m`) share the word Höhe only. |
| School | Bauliche Anlagen | Only the narrower `SchoolBuilding` exists; nothing in its name or description says "bauliche Anlage". | Missing concept (no class at that level). |
| School | Barrierefrei | The ontology has no accessibility concept; the expected terms are lift components. | Missing concept; linking them needs world knowledge. |
| Robot | partly completed machinery | The ontology names it differently, with no shared description words. | Matcher limit (names and descriptions only). |
| Robot | placing on the market | An act, not a thing. | Missing concept. |
| Equipment | Kennung | `Kennzeichnung` is a different word (trigram Dice 0.64). | Matcher limit. |

No threshold, gold entry or test fixture was changed to raise these values. P@1 on school went from 0.80 to 0.73 because Sonderbauten now has candidates, and its top candidate (`LegalClassification`, the class whose property is expected) is not in the gold list.

Each domain has one false suggestion, and each is a trap the tests keep: "Anlagen" → Toilet, "controller" (the person) → RobotController (the device), "Begehungszone" → a zone class.

The tests fix minimum values per domain, so a change that lowers quality fails.

## 8a. End-to-end run (11 December 2026)

The run used isolated infrastructure:
- the backend on port 8040, the Vite frontend on 5213;
- a PostgreSQL container of its own on 5472, with its own volume, storage directory and generated credentials.

The flow, step by step:

1. **PDF to Legal JSON.** `dev-fixtures/biogas-normatives/MusterBauVerordnung.pdf` gave 83 pages and schema-valid Legal JSON.
2. **Definition extraction.** 50 definitions, current.
3. **Ontology upload.** `01-school-building/ontology.json`: 135 terms (29 classes, 72 properties, 8 enums, 26 enum values). 10 of the 50 definitions got candidates (matcher 1.0.0; 1.1.0 gives 11).
4. **Review in the Definition Extraction page.** The page stored the following decisions:
   - Aufenthaltsräume → `OccupiedRoom`, exact match with a comment. Without the comment the backend refused it, and the page showed the reason in the row.
   - Gebäude → `SchoolBuilding`, narrower.
   - Anlagen → `Toilet`, rejected with a reason.
   - Sonderbauten → `LegalClassification/declared_special_building`, related, chosen through the term search with a comment. Again refused first without one.
   - 46 definitions stayed pending.

   The decisions survived a backend restart.
5. **Exports.** Both SSSOM files were accepted by sssom-py: the reviewed set (4 rows, the rejection as `Not`) and the set with candidates (21 rows).
6. **What rule extraction receives.** The 3 applicable mappings; 1 rejected decision excluded. The preview showed "Accepted ontology mappings: 3 for 3 definitions".
7. **Rule extraction on Amazon Bedrock** (`eu.anthropic.claude-sonnet-4-6`, prompt 15) of § 2 and § 47:
   - 3 requests, 51,664 input and 20,692 output tokens, about $0.47 at $3 / $15 per million tokens.
   - Each request carried only the mappings of the terms it uses: § 2 part 1 carried Gebäude, § 2 part 2 all three, § 47 only Aufenthaltsräume.
   - Result: 21 candidate rules in Rule JSON 3.0, valid against the schema with 0 errors. The validator's 97 quality findings are the same with and without the mapping.
   - `concept` was set once, on the entity `aufenthaltsraum` (→ `OccupiedRoom`), defined by rule `d-2.5` from § 2 (5). No rule cites an ontology term: every `src` is a legal element.
   - `_generation.ontologyMapping` records the mapping set, the attached concept and the mappings of each request.

The two uploads (PDF and ontology) were sent to the same endpoints the page uses, because the browser pane used for the test cannot choose files. Every review step and the extraction start were done in the UI.

After the audit, the stored Bedrock answer was annotated again offline with the stricter `concept` rules: the same single concept (`aufenthaltsraum` → `OccupiedRoom`) is attached, nothing else.

## 8b. Requests with and without mappings (offline)

The three requests of the run above were built again from the stored job, once without and once with the three approved mappings, without calling a model:

| Request | Tokens without | Tokens with | Added |
|---|---|---|---|
| § 2, part 1 | 16,796 | 17,294 | +498 (3.0%) |
| § 2, part 2 | 19,790 | 20,814 | +1,024 (5.2%) |
| § 47 | 15,806 | 16,305 | +499 (3.2%) |
| Total | 52,392 | 54,413 | +3.9% |

- The system prompts differ only in the ontology note (about 250 tokens).
- After removing `context.ontologyMappings`, every request is identical to the one without mappings: the target, the definitions, the references and the legal context are unchanged and nothing legal is displaced.
- Each definition text is referenced, not repeated, because the request already carries it.
- Contamination risk: ontology descriptions are written by whoever made the ontology and can contain legal-looking statements (the school ontology's `SchoolBuilding` says "Sonderbau nach MBO § 2 Abs. 4 Nr. 13"; 35 of 341 described terms in the three fixture ontologies carry thresholds, duties or citations). Descriptions are therefore not sent to the extraction model (since 11 December 2026); labels are, and the system note forbids taking conditions, values or obligations from them. Rules can only cite legal elements, and the fidelity checks compare rule values with the cited legal wording.

## 9. Tests

`backend/tests/ontology_mapping/` (115 tests; `test_rule_alignment.py` (20) and `test_rule_alignment_identity.py` (22) are described in [ontology-alignment-after-extraction.md](ontology-alignment-after-extraction.md) and [ontology-anchor-handover.md](ontology-anchor-handover.md)):

| Test file | Tests | What it covers |
|---|---|---|
| `test_ontology_parsers.py` | 19 | All formats, namespace collisions, labels in several languages, versions, refused inputs, the TerminusDB cardinality of a property (and that it does not change a decision's fingerprint) |
| `test_ontology_matching.py` | 16 | Quality floors per domain, German ↔ English, never exactMatch, unmapped definitions, the controller trap, relation ranking, shared property names, warnings, determinism across processes, the tie-break of rare words, inflections found only in descriptions, the order of equal scores |
| `test_ontology_mapping_api.py` | 20 | The review workflow through the API, validation, persistence, version files and their pruning, an upload interrupted before its commit, concurrent decisions (409), a log line cut off by a crash, stale suggestions after a new extractor, version carry-over, legal text changes, both exports with the validator, the SSSOM round trip, `sssom:NoTermFound`, no stale rows, candidate justifications, a damaged mapping, RDF upload, removal and job deletion |
| `test_ontology_mapping_extraction.py` | 18 | Rule extraction with a fake Bedrock (see below), that no ontology description reaches a request, and the `concept` rules: shared elements, several exact matches, scoped and uncertain definitions, approximate relations, two definitions claiming one name, entity and fact kinds, removal of unconfirmed and model-written concepts |

`test_ontology_mapping_extraction.py` checks the following:
- Without an ontology, requests and rules are unchanged.
- With an exact match, a narrow match, a rejected and a pending decision:
  - only the accepted mappings reach the requests whose text uses the terms;
  - the rejected and the pending one never do;
  - `concept` is set only for the exact match on the defining rule;
  - the result is valid Rule JSON 3.0;
  - `_generation` records the use.
- Scope, budget and the no-ontology case of `select`.

Frontend: `definitionExtraction.test.tsx` covers upload, decisions (with the row revision), errors, a concurrent change, manual search, "not used" decisions and skip with a stored mapping. `ontologyMapping.test.ts` covers the wording and the preview line. `workflowNavigation.test.tsx` checks that the ontology is kept across steps and that the upload is the only write.

## 10. Limitations

- The supported formats are those of section 2, tested with the files named there. "Universal" means that nothing in the code is specific to a domain, language or customer; it does not mean every ontology language is supported.
- Matching uses names and descriptions. It does not understand meaning. Terms named differently in the two sources and without shared description words are missed: on the test domains, 1 to 4 of 12 to 14 expected mappings.
- The stemmer covers German and English only. Other languages are matched by folding, trigrams and identifier splitting.
- Embeddings were measured and are off (section 3). Synonyms that neither the names nor the descriptions share stay unmatched.
- Decisions are stored per document. Reuse across documents of the same regulation family is not implemented.
- Only defined terms are mapped. Entities and facts the extraction declares without a definition are bound by the twin-mapping step after extraction; [ontology-alignment-after-extraction.md](ontology-alignment-after-extraction.md) explains why, and how reviewed mappings are reused there.
- The real-model run (section 8a) shows that the mappings reach the right requests and leave the rules valid. No benchmark compares rule quality with and without mappings, so it is not shown that the mappings improve the rules; the offline comparison (section 8b) shows only that they add about 4% tokens and leave the legal context unchanged.
- The compound-head rule (the last word is the head: `Schulgebäude`, `school building`) fits German and English; in languages whose heads come first the suggested broad or narrow relation can be the wrong way round. The reviewer chooses the relation.
- Writes are serialised by a lock inside the process. Running the backend with several worker processes would need a file lock as well; the revision check still refuses a decision made on an outdated row.
- A TerminusDB property `concept` is the ODOS id `<schema><Class>/<property>`, not an IRI that TerminusDB defines. A twin binding that expects `Class.property` has to convert it.
