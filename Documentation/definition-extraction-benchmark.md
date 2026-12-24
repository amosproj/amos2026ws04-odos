# Definition extraction: audit and offline benchmark (Phase 1)

Research result as of 5 December 2026. The Definitions JSON versions before 1.3 named in this record were development stages that were never released; their schemas are not part of the repository, and the measurements are kept as taken. Sections 0–10 are the Phase 1 record: the audit and benchmark that were reviewed and accepted. Approach A has since been implemented as `odos.definitions` (Phase 2). [Section 11](#11-phase-2-the-production-module) measures it on the same frozen reference and on a new held-out set. The extractor prototypes, benchmark corpus, reference annotations and generated outputs are kept outside the repository (see [section 10](#10-reproduction)). No Bedrock or other paid API was called.

[Section 13](#13-quality-audit-and-definitions-json-12) is the quality audit and benchmark of Definitions JSON 1.2 (6 December 2026).

The implemented format, lifecycle and API are described in [definitions-json.md](definitions-json.md). The Phase 1 design proposal is kept as a record in [definitions-json-proposal.md](definitions-json-proposal.md).

## Recommendation

| Question | Answer |
|---|---|
| Can definitions be extracted reliably from Legal JSON? | **Yes, for the patterns ODOS documents use today.** Strict F1 is 0.86 on the first blind run and 0.98 after generic tuning on 336 annotated definitions. On a held-out set written after the tuning, F1 is 0.88. |
| Which approach? | **Approach A:** Legal JSON structure plus standard-library regular expressions. |
| Is spaCy necessary? | **No.** spaCy did not improve results (tuned corpus F1 0.969 vs 0.978; held-out F1 0.833–0.857 vs 0.875). It is about 30 times slower, uses about 150 times more memory and adds about 240 MB of environment. It also still needed the same kind of hand-written guards. |
| Where in the pipeline? | `_run_structured` in `backend/src/odos/pipeline.py`, directly after `_legal_json(model, out_dir)`. It runs as a separate module that reads the written `document.json` and never fails the document. |
| Main remaining risk | Recall on phrasings that have no rule yet ("Unter X versteht man", "shall be understood as"). The fix is a growing, tested pattern catalogue, not NLP. |

## 0. Git state

- The work is on `feature/definition-extraction`, created from `origin/develop` at `025219b`. The repository has no changes: all experiment files are outside it, and this document and the proposal are the only new files.
- `git pull --ff-only` on local `develop` failed because local `develop` has diverged from `origin/develop`. It contains an unpushed merge of `main` that adds Sprint 7/8 backlog files under `Deliverables/`. The new branch was therefore created from `origin/develop` with `--no-track`, and local `develop` was left untouched. Whether to push, rebase or discard that local merge is your decision.

## 1. Audit: what Legal JSON offers for definition extraction

### 1.1 Lifecycle

`run_pipeline` runs these steps in order:
1. Docling conversion, or reuse of `extracted.md` / `docling_raw.json`.
2. `parse(raw, profile)` for each profile, which builds the canonical `document_model.json`.
3. `profile.write_reports`.
4. `build_legal_json_artifacts`, which writes `document.json`, `legal_json_validation_report.json` and the LLM inputs.
5. Profile summary.

Elsewhere:
- The structure review (`legal_structure_reviews.py`) keeps corrected text in `reviewed_legal.json`. The original `document.json` is left unchanged.
- The API regenerates derived files, such as the LLM inputs, on demand from the current `document.json`.

`document.json` is valid against schema `odos-legal-json/2.0` for all 14 benchmark documents. They were regenerated with the current code from existing Docling output. A guard refused any new Docling conversion, and none was needed.

### 1.2 Usable fields

| Field | Use for definitions |
|---|---|
| `structure[*]`: `id`, `type`, `marker`, `number`, `title`, `text`, `pages`, `children` | Stable element ids give provenance. `title` finds definition units by heading ("Begriffsbestimmungen", "Begriffe", "Terms and definitions", "Symbole", …) without fixed numbers. `children` gives lettered and numbered lists and sub-items. `pages` gives page provenance, including definitions that span page breaks. |
| `type == "definition"` (technical standards) | One node per term entry; `title` is the term. Notes and examples are separate children (`note`, `example`) for English standards. |
| `type` of annexes, recitals, front matter, table of contents | Annexes set default scope. Recitals, citations, front matter, TOC and bibliography are excluded from extraction. |
| `crossReferences` (`sourceElementId`, `targetElementId`) | Internal references inside definitions, already resolved to element ids where the parser could. |
| `sentences`, `footnotes` | Not needed. The extractor splits sentences itself. Footnotes stay outside the definition text. |
| `document_model.json` provenance | Has bounding boxes. `document.json` has none, so page numbers are the finest public provenance. |

### 1.3 Findings per family

- **German legislation** (German law profile):
  - Definitions appear in dedicated sections (§ 2 "Begriffe" / "Begriffsbestimmungen").
  - Inside those sections they take several forms:
    - numbered lists, with an introduction ("Im Sinne dieses Gesetzes ist …: 1. …");
    - colon-style labels ("X: …");
    - whole paragraphs that are definition sentences ("X sind …", "X ist, wer …"), with nested lists and continuing sentences;
    - classifications ("Gebäudeklasse 1: …").
  - Many definitions are embedded in ordinary provisions:
    - Klammerdefinitionen ("… (Fliegende Bauten)");
    - "im Sinne dieses Gesetzes" sentences;
    - deeming provisions ("gilt als", "gelten auch").
- **EU legislation** (EU profile; German-language EUR-Lex PDFs only, since the profile's patterns are German):
  - The usual form is a numbered list of quoted terms in a "Begriffsbestimmungen" article ("„X“ bezeichnet …", "„X“: …", "Im Sinne dieser Richtlinie bezeichnet der Ausdruck „X“").
  - Annexes contain further titled and untitled definition lists, for example a list introduced only by "Für die Zwecke dieses Anhangs gelten folgende Begriffsbestimmungen".
  - Conformity-assessment modules are defined in annexes ("Bei der X handelt es sich um …").
  - Symbol definitions appear in technical annexes.
  - External definitions are imported by reference ("im Sinne des Artikels 2 Nummer 10 der Verordnung (EG) Nr. 765/2008").
- **Technical standards** (technical-standard profile):
  - Term entries are already `definition` nodes.
  - There are symbol sections and symbol tables.
  - Some terms are defined inline in requirement clauses.
  - The "terms and definitions given in ISO 99778 apply" imports of whole definition sets need to be recorded as imports.
- **English:**
  - Only the technical-standard profile accepts English documents. The two legislation profiles are German-only.
  - English legal patterns were therefore tested on a synthetic English standard (run through the real parser) and on a hand-built English EU-style Legal JSON, marked `"simulated": true`.
  - Real English EU acts cannot be benchmarked until an English legislation profile exists.
- **Hard cases seen in the corpus:**
  - The same term defined twice with different scope or meaning: "Maschine" in two places of the Machinery Directive, "operator" in a clause and an annex, "Gärtner" in § 3 and § 4.
  - Definitions spanning paragraphs and pages.
  - Exceptions and qualifications inside the definition ("ausgenommen …", "except …").
  - Notes to entry and examples.
  - Repeated parentheses that only use a term again.
  - Garbled brackets from PDF line breaks.

### 1.4 Existing code to reuse later

`odos.llm.extraction.request_context` already contains:
- `DEFINITIONS_TITLE`, `QUOTED_TERM` and `STATED_TERM`;
- `defined_terms()`;
- a scope rule for framing units: a unit that opens the document governs the document, otherwise its top-level part.

`odos.rule_json.list_coverage` has a small set of DEFINING patterns. The production module should take over these patterns, and the Rule JSON code should later read from the new artifact. That switch is a separate change and is out of scope here.

## 2. Benchmark design

### 2.1 Corpus (14 documents, no new Docling conversion)

| Family | Documents | Annotated definitions (certain) |
|---|---|---|
| German law | MBO, ArbStättV, BDSG, synthetic Klangbeetgesetz | 115 |
| EU legislation | Machinery Regulation (EU) 2023/1230, Machinery Directive 2006/42/EC, PED 2014/68/EU, EMC 2014/30/EU, simulated English act | 184 |
| Technical standards | 4 fictional user-supplied samples, synthetic English ISO 99777:2088 | 37 |
| **Total** | 14 (3 of them English or simulated) | **336**, plus 23 uncertain |

The synthetic and simulated documents use invented wording only (identifiers 99xxx, years 2080+). No document content is committed. This report quotes only invented examples and patterns.

### 2.2 Reference inventory

- The reference was written by hand from text dumps and two deliberately over-inclusive candidate scans, before any extractor code existed.
- It was frozen by SHA-256. One documented amendment was made before the first extractor run: a parenthetical definition's text unit is its `;`-delimited clause, plus two span corrections.
- Each entry records:
  - document, anchor element, accepted term forms and kind;
  - location: dedicated (definitions unit) or embedded;
  - scope;
  - the required text, as subtree, own text, sentence, clause or span;
  - optional text (notes, examples, qualifications that may be included);
  - external-reference expectation;
  - an `uncertain` flag.
- By kind (certain entries): list_item 171, parenthetical 56, sentence 27, provision 26, module 22, term_entry 16, symbol 13, classification 5.
- By location: dedicated 237, embedded 99.
- Recitals are excluded by design. Recall of embedded definitions in the reference depends on the scans and manual reading, so the reference may itself miss some definitions (see [section 9](#9-limitations)).

### 2.3 Held-out set

Approach A was tuned on the main corpus (section 4). To measure that effect, three more invented documents were written afterwards: a German law, a German standard and an English EU-style act. They have 26 certain and 2 uncertain definitions. Their reference was frozen before either approach ran on them.

Several patterns in it were chosen because no tuned rule targets them:
- "Unter X versteht man";
- "Unter X ist … zu verstehen";
- "shall be understood as";
- "a ‘X’ is a";
- "Für die Zwecke dieses Anhangs ist eine X eine …";
- a quoted designation without "hereinafter".

### 2.4 Matching and metrics

- **Match:** same document, same term (normalised: NFC, case-folded, quotes and soft hyphens removed), and a compatible anchor. Compatible means the same element, the reference anchor inside the extracted element set, or, for list and provision kinds, the extracted anchor inside the reference subtree. Each reference entry and each extracted entry is matched at most once.
- **Strict success (TP):** term correct, source element correct, text complete (every required piece present) and text accurate (not more than 15 % + 40 characters longer than required plus optional text). **Missing or partial definitions are not counted as found.**
- **Precision** = TP / (matched + false positives + duplicates). **Recall** = TP / certain reference entries. Detection-only figures (term + element) are kept in the result files.
- **Uncertain entries** are excluded from precision and recall in both directions and reported separately.
- **Page accuracy:** the extracted start page is compared with a reference page found independently in the PDF text layer (pypdfium2 text search). Synthetic documents have no PDF.
- **Also measured:** scope accuracy (secondary, see 5.3), external references detected inside definitions, imported definition sets, runtime and memory.

## 3. The two approaches

Both approaches share one structural layer (`defx_core.py`):
- definition units: found by heading, by an introducing sentence, and from `definition` nodes;
- items inside units: quoted terms, labels, provisions made of definition sentences, symbol lines and symbol tables;
- an embedded pass over all normative text;
- deduplication, scope, references and imports.

They differ only in the linguistic layer:

| | Approach A | Approach B |
|---|---|---|
| Library | Python standard library `re` | spaCy 3.8.18 (`de_core_news_sm`/`md`, `en_core_web_sm`) |
| Sentences | Legal-text splitter (abbreviations, sentence numbers) | Same splitter. Variant `sents` uses parser sentences. |
| Copula definitions "X ist/sind Y", "X is Y" | Patterns for noun phrase, predicate and connector, with guards: modal verbs, zu-infinitive obligations, normative adjectives (zulässig, erforderlich), prepositional predicates, inverted predicates (Zuständig ist …), dative/genitive subjects, anaphoric subjects | Dependency parse. The argument at the sentence start (`sb`/`pd`, `nsubj`) is the term. The predicate must be nominal. Modal verbs and zu-infinitives come from the tags, case from the morphology. |
| Klammerdefinitionen | Suffix test for adjectives | POS tag |
| Everything else | Shared patterns: "bezeichnet", "im Sinne", "handelt es sich um", "means", "hereinafter", "gilt als", … | Shared |

## 4. Results

### 4.1 Main corpus (336 certain definitions) and held-out set (26)

| Run | P | R | **F1** | TP | FP | de law F1 | EU F1 | standard F1 | English F1 | Held-out P / R / **F1** |
|---|---|---|---|---|---|---|---|---|---|---|
| A, first blind run | 0.848 | 0.878 | **0.863** | 295 | 50 | 0.894 | 0.838 | 0.875 | 0.973 | 0.913 / 0.808 / **0.857** |
| **A, tuned** | 0.963 | 0.994 | **0.978** | 334 | 10 | 0.974 | 0.979 | 0.987 | 1.000 | 0.955 / 0.808 / **0.875** |
| B, spaCy sm | 0.954 | 0.985 | **0.969** | 331 | 13 | 0.961 | 0.973 | 0.974 | 1.000 | 0.909 / 0.769 / **0.833** |
| B, spaCy md | 0.951 | 0.988 | **0.969** | 332 | 14 | 0.961 | 0.976 | 0.961 | 1.000 | 0.913 / 0.808 / **0.857** |
| B, spaCy sm + parser sentences | 0.946 | 0.982 | **0.964** | 330 | 15 | 0.952 | 0.968 | 0.974 | 1.000 | 0.909 / 0.769 / **0.833** |

- **Tuning:** Approach A went through three rounds of fixes on the main corpus, and B through two. Every fix was a generic rule, never a document id or a specific wording, and the reference stayed frozen. The first blind run is the honest pre-tuning figure.
- **Held-out set:** tuning did not overfit. Held-out F1 rose slightly (0.857 → 0.875). All held-out misses are untargeted phrasings, and both approaches miss the same ones.

### 4.2 Tuned Approach A in detail

| Measure | Result |
|---|---|
| Dedicated / embedded | 236/237 / 98/99 strict |
| By kind (strict / reference) | list_item 171/171, module 22/22, term_entry 16/16, symbol 13/13, sentence 27/27, classification 5/5, provision 25/26, parenthetical 55/56 |
| Source element exact (anchor) | 335/335 matched |
| PDF start page | 285/285 where the reference page could be found in the text layer (24 references could not be located by text search) |
| Scope (secondary) | 312/335 |
| External reference recognised inside a definition | 11/12 |
| Imported definition sets ("given in ISO 99778 apply", "in addition to the definitions in Regulation …", "bestimmt sich nach …") | 3/3 main, 1/2 held-out |
| Uncertain reference entries | 23 in total, 11 extracted (not scored) |
| Per document | all ≥ 0.96 F1; 8 of 14 at 1.0 |
| Output validated as Definitions JSON 1.0 prototype | 358 definitions in 14 documents, 22 in 3 held-out documents; 0 validation errors |

### 4.3 Runtime and dependency overhead (14 documents, Apple Silicon, Python 3.12)

| | A | B sm | B md | B sm + sentences |
|---|---|---|---|---|
| Model load | 0.01 s | 0.85 s | 1.0 s | 0.85 s |
| Extraction, 14 documents | **0.47 s** (MBO, the largest: 0.11 s) | 14.2 s | 15.2 s | 21.5 s |
| Peak Python heap | 0.8 MB | 125 MB | 125 MB | 194 MB |
| New dependencies | none | spaCy (25 MB), thinc, blis, numpy and others, 51 packages, isolated environment of 241 MB in total | + `de_core_news_md` (62.5 MB) | as B sm |
| Models | none | `de_core_news_sm` 22 MB, `en_core_web_sm` 15 MB | | |

## 5. Representative examples (invented documents)

The examples below are output of tuned Approach A in the proposed Definitions JSON, shortened here.

1. **Colon-style list item with lettered sub-items** (German law, § 3 of the synthetic act):
   - Term `Gärtner`, text "Gärtner: wer ein Klangbeet anlegt oder dauerhaft pflegt;".
   - Elements `nr-3`, `nr-3/lit-a`, `nr-3/lit-b`.
   - Scope `document` (basis: text "Im Sinne dieses Gesetzes").
   - Flag `duplicate_term`, because § 4 defines the term again.
2. **Same term, narrower scope:**
   - "Im Sinne dieses Paragraphen ist Gärtner auch, wer ein Klangbeet nur gießt."
   - Kind `sentence`, location `embedded`, scope `paragraph` governing `doc/par-4`, flag `duplicate_term`.
3. **Definition across a page break:**
   - `Lautstärke`, pages [2, 3].
   - The full text is joined from both pages; flag `spans_pages`.
4. **Standard term entry with a note:**
   - `glow wheel`, text "rotating disc of an imaginary instrument that emits light when it is turned".
   - "Note 1 to entry" is kept in `notes`, not in the definition text.
5. **Term redefined in an annex:**
   - "For the purposes of this annex, operator means any person or machine that turns the glow wheel."
   - Scope `annex` governing `doc/annex-a`.
   - The clause 3.4 entry for the same term keeps its document scope and the flag `duplicate_term`.
6. **Definition by external reference:**
   - "‘accreditation’ means accreditation as defined in point 10 of Article 2 of Regulation (EC) No 9999/2084;".
   - External reference recorded with its target; flag `external_definition`.
7. **Designations:**
   - "An Imaginary Glow Board (hereinafter ‘the Board’) is established." gives term `Board`, kind `parenthetical`, scope `document` (basis: default, flagged).
   - In the real corpus the same mechanism finds Klammerdefinitionen in the MBO and BDSG, and conformity-assessment modules in the EU annexes. Module names are restored to their citation form ("Bei der internen Fertigungskontrolle" → "interne Fertigungskontrolle").
8. **Imported definition sets:**
   - "the terms and definitions given in ISO 99778 and the following apply" is recorded as an import, not as a term.

## 6. Failure cases (tuned Approach A)

| Case | Type | Cause | Remedy |
|---|---|---|---|
| Untargeted phrasings (held-out): "Unter X versteht man", "Unter X ist … zu verstehen", "shall be understood as", "a ‘X’ is a", "Für die Zwecke dieses Anhangs ist eine X eine …" | miss | no rule yet; spaCy misses them too | add to the pattern catalogue with tests (each is a one-line pattern) |
| Status statements that read like definitions: "Die Beamtinnen … sind Beamtinnen und Beamte des Bundes", "Gemeinsamer Vertreter … ist die oder der Bundesbeauftragte" | FP | copula with a nominal predicate | flag low confidence, or leave to review; not fully solvable with rules |
| Synonyms in parentheses that the reference does not count: "Bohrlochkopf (Eruptionskreuz)", "(Cenelec)" after an organisation name, "(Baumuster)", "(Entwurfsmuster)" qualifying a module name | FP | Klammer rule; some of these are arguably designations | accept as `parenthetical` with low confidence, or let review decide |
| A formula symbol defined in a sentence after a formula (one fictional standard sample) | FP (disputed) | the reference missed a symbol definition | reference annotation gap, see [section 9](#9-limitations) |
| PDF text garbled at line breaks (brackets moved) | overlong text | input quality | none in the extractor; visible in the uncertainty report |
| "X ist … beigefügt und sind anschließend Teil der …" | FP | participle predicate | low impact |
| One definition referring to an EU regulation by abbreviation only | external reference missed (1/12) | short citation form | extend the citation patterns |
| Nested definition units in annexes (point 3.1.1 "Begriffsbestimmungen" inside Annex I part 3): does the unit govern the annex or only the part? | scope disagreement | interpretation question | keep the structural default and mark it with `scope.basis = "structure"` so reviewers see it |

Typical failures of the first blind run, all fixed generically:
- an introducing sentence nested inside a titled unit hid a whole list (26 of the 29 EMC definitions);
- "X im Sinne dieses Gesetzes sind:" was read as a list of definitions;
- quoted terms after an article ("Ein „Fahrer“ ist …");
- soft hyphens from PDF line breaks;
- dative case in module names;
- modal verbs inside relative clauses wrongly rejected real definitions;
- prepositional, inverted and obligation sentences were accepted as definitions;
- prose lines in symbol sections were read as symbols.

## 7. Is spaCy necessary?

**No.** The evidence:
1. **Accuracy.** No improvement on either set. The tuned corpus gives 0.969 vs 0.978. The held-out set gives 0.833 (sm) / 0.857 (md) vs 0.875. The medium German model and parser-based sentence splitting did not help.
2. **Generalisation.** spaCy did not find a single held-out definition that Approach A missed. On the main corpus it found 1 that A missed and missed 3–4 that A found. Every remaining miss is a phrasing problem, and a parse does not tell whether "Unter X versteht man" is a definition.
3. **Hand-written rules are still needed.** Two examples:
   - German copula clauses have two nominative arguments, and the parser labels the term as subject or as predicate inconsistently. Approach B needed a rule that the argument at the sentence start is the term.
   - B also needed negation, anaphora and obligation guards.
   In other words, the parse replaces some regular expressions with tree rules, not with knowledge.
4. **Cost.** About 30 times the runtime and about 150 times the memory. A 241 MB isolated environment with 51 packages, plus a German and an English model. In production this means two more model downloads in Docker images.
5. **Text quality.** Legal JSON text from PDFs contains soft hyphens, sentence numbers and joined list items. These hurt the statistical models more than the patterns.

spaCy, or a lemmatiser alone, would be worth revisiting only for:
- broad citation-form normalisation (lemmas of every inflected term) when terms are linked to an ontology;
- English legislation, once an English profile exists, if its phrasing varies more than the tested EU style.

Neither is needed for Phase 2.

## 8. Recommended next steps (after review)

1. Implement Approach A as `odos.definitions`, with the Definitions JSON 1.0 model and the pipeline hook, as described in [definitions-json-proposal.md](definitions-json-proposal.md). *Done in Phase 2: [definitions-json.md](definitions-json.md).*
2. Before implementing, add the five untargeted held-out phrasings to the pattern catalogue. Each pattern gets its own fictional unit test. *Done in Phase 2 (`backend/tests/definitions/test_definitions_patterns.py`).*
3. Use the frozen benchmark as a regression check. The public test suite gets only invented fixtures; the real-document benchmark stays local.
4. Later: let `odos.llm.extraction.request_context` and `odos.rule_json.list_coverage` read definitions from the new artifact instead of their own patterns.

## 9. Limitations

- The reference was written by one annotator, the same person who wrote the extractors. Annotation bias is possible.
  - Mitigations: the reference was frozen before any code existed; uncertain cases are flagged and excluded; a held-out set was added.
  - Gaps: disputed false positives (for example a formula symbol in a fictional standard sample, or "The limit is the quantity set out in Annex II" in the held-out act) show that the reference itself misses some definitions.
- The held-out set is small (26 definitions) and invented, so its F1 has a wide margin of error.
- English legislation is covered only by a simulated Legal JSON, because there is no English legislation profile.
- The real technical-standard samples are fictional user-supplied documents with few definitions (3 each). Licensed standards were not used.
- Scope is scored against the reference's reading of each provision. It is a secondary measure: nested units and embedded definitions are matters of interpretation.
- Bounding-box provenance was not evaluated, because `document.json` carries pages only.

## 10. Reproduction

The workspace is outside the repository: `~/Documents/FAU/ODOS-Definition-Extraction/2026-12-05-phase1/`.

| Path | Contents |
|---|---|
| `corpus/`, `synthetic/`, `holdout/` | Regenerated Legal JSON (no new Docling conversions; `results/regen_summary.json`) |
| `annotation/reference.py`, `annotation/holdout_reference.py`, `annotation/REFERENCE.sha256` | Frozen reference inventories and their hashes |
| `tools/defx_core.py`, `tools/approach_a.py`, `tools/approach_b.py` | Extractors (A runs in `backend/.venv`; B only in `.venv-spacy`) |
| `tools/evaluate.py` | `python evaluate.py A` · `.venv-spacy/bin/python evaluate.py B B-sm sm` · `DEFX_SET=holdout …` for the held-out set |
| `tools/definitions_model.py` | Pydantic prototype of Definitions JSON 1.0; writes `results/definitions.schema.json` |
| `results/<run>/` | Per-document outputs, `summary.json`, `rows.json`, `false_positives.json` |
| `results/*.v1.py` | The extractor code of the first blind run |
| `tools/approach_prod.py` | Phase 2: adapter that runs the production module `odos.definitions` in the benchmark's format (`python evaluate.py P P-prod`) |
| `tools/build_holdout2.py`, `holdout2/`, `annotation/holdout2_reference.py` | Phase 2 held-out set 2 and its reference (`DEFX_SET=holdout2 …`), frozen in `REFERENCE.sha256` together with the hashes of the extractor files |
| `results/P-prod*`, `results/A-holdout2` | Phase 2 runs; `results/P-prod-holdout2-blind` is the blind run before the one post-hoc fix |

## 11. Phase 2: the production module

The production module was run through `tools/approach_prod.py`, an adapter outside the repository. It reports `term.citationForm` (or `term.original`) as the term and the other form as an alias, as the prototype did. The frozen references were not changed. Their recorded hashes still match. The only exception is `tools/common.py`: it was extended twice, by a selector for each held-out set (for set 1 in Phase 1, for set 2 now); its scoring is unchanged, and its current hash is recorded with held-out set 2.

| Set | Run | Refs | TP | FP | Dup | P | R | **F1** | Scope |
|---|---|---|---|---|---|---|---|---|---|
| Main corpus (Phase 1 tuned on it) | A, tuned (Phase 1) | 336 | 334 | 10 | 2 | 0.963 | 0.994 | **0.978** | 312/335 |
| | Production | 336 | 334 | 22 | 2 | 0.930 | 0.994 | **0.961** | 312/335 |
| | Production without its formula-legend entries | 336 | 334 | 10 | 2 | 0.963 | 0.994 | **0.978** | 312/335 |
| Held-out set 1 (Phase 1) | A, first blind run | 26 | 21 | 2 | 0 | 0.913 | 0.808 | **0.857** | |
| | A, tuned (Phase 1 result) | 26 | 21 | 1 | 0 | 0.955 | 0.808 | **0.875** | 20/21 |
| | Production (**not blind**, see below) | 26 | 26 | 0 | 0 | 1.000 | 1.000 | **1.000** | 24/26 |
| Held-out set 2 (new) | A, tuned (Phase 1) | 24 | 18 | 0 | 0 | 1.000 | 0.750 | **0.857** | 15/18 |
| | **Production, blind** | 24 | 22 | 0 | 0 | 1.000 | 0.917 | **0.957** | 20/22 |
| | Production after one post-hoc fix | 24 | 22 | 0 | 0 | 1.000 | 0.917 | **0.957** | 22/22 |

- **Main corpus:**
  - The production module finds, delimits, places and scopes exactly what tuned Approach A finds. Pages, external references and imports match too.
  - The only difference is 12 additional entries: symbols explained in the formula legends of the three fictional standard samples. These come from the new structural `formula-legend` rule (the `variables` of a formula node, scope `formula`).
  - The frozen reference does not annotate formula legends (section 9 already lists one such symbol as a reference gap), so they count as false positives here. The row without them is the same output minus these 12 entries.
- **Held-out set 1 is no longer a blind test.** Phase 1 named its misses (section 6), and Phase 2 added exactly those generic patterns ("Unter X versteht man", "Unter X ist … zu verstehen", "shall be understood as", "a ‘X’ is a", quoted designations). Its 1.000 shows that the new patterns work, not how well the module generalises. The Phase 1 figures above are kept as they were reported.
- **Held-out set 2 is the honest generalisation figure:**
  - Three new invented documents (German law and German standard through the real ODOS parser, and an English EU-style act as simulated Legal JSON), with 24 certain definitions, 1 uncertain definition and 1 imported definition set.
  - They were written after the module was finished. Their reference was frozen by SHA-256, together with the hashes of the extractor files, before the module first ran on them.
  - Some wordings in them are targeted by rules in other phrasings; others are targeted by no rule.
  - Blind result: 22 of 24 with no false positive. Both misses are untargeted wordings: a lowercase quoted designation "(‘networks’)", and „X“ followed by a definition without an article ("In diesem Anhang bezeichnet „Referenzluft“ Luft mit …"). The import "Für den Begriff … gilt § …" was also not recognised (0/1).
  - These misses were **not** tuned away. They are listed as limitations in [definitions-json.md](definitions-json.md#8-limitations).
- **One post-hoc fix, made after the blind run and reported separately:**
  - Two definitions in "Teil 1" of the law were scoped to that part instead of the document. The act's title was a loose top-level text line, and it counted as the first division.
  - The fix is generic: loose top-level text lines no longer count as a division. It has its own unit test. It changes no detection, and the main corpus is unaffected (scope still 312/335).
- **Runtime:** 1.3 s for the 14 main documents (tuned A: 0.48 s), because of Pydantic validation, qualifications and references. The largest document takes 0.32 s, and memory stays below 5 MB.
- **Further tuning:** none against these sets. Held-out set 2 is now known too; a new independent set is needed before the next round of pattern work.

## 12. Context enrichment (Definitions JSON 1.1)

This section evaluates the context layer of [definitions-json.md, section 11](definitions-json.md#11-context-enrichment): context items, scope status, exclusion qualifications and resolved references. It reports the effect of that layer on the existing definition results, and its cost.

### 12.1 Reference

The workspace is outside the repository: `~/Documents/FAU/ODOS-Definition-Extraction/2026-12-05-context/`. An annotation guideline (`annotation/GUIDELINE.md`) and the main reference were written by hand and frozen by SHA-256 before `odos.definitions.context` existed. The Phase 1 references were not touched. Every item names its definition (anchor element id and term) and its evidence (a Legal JSON sentence id, or the k-th sentence of an element).

| Item kind | Meaning | Main corpus | Held-out 1 | Held-out 2 |
|---|---|---|---|---|
| `REQ` | Required context item, with type, evidence, target and certainty | 198 | 43 | 57 |
| `OK` | Acceptable, but not required | 90 | 7 | 10 |
| `NEG` | Must **not** be produced. Examples: applicability ("gilt nicht für", "shall not apply to"), obligations, normative extensions ("gilt auch für"), a negated adjective, a lexical link across a scope boundary, a citation of another act, a range citation in final provisions. | 112 | 25 | 29 |
| `SCOPE` | Expected scope status | 73 | 18 | 18 |
| `QUAL` | Required exclusion qualification inside the definition text | 2 | 1 | 0 |
| `REF` | Required resolved internal reference | 4 | 0 | 0 |

The three sets:
- **Main corpus:** the 14 documents of section 2.1. The selected definitions are 25 MBO, 10 BDSG, 14 ArbStättV, 11 EU 2023/1230, 13 PED, 8 EMC, 14 MD, 20 of the fictional DIN specification and 7 of each of the three DIN samples, plus every definition of the three synthetic documents. Per family the required items are German law 72, EU 72 and technical standards 54.
- **Held-out set 1:** three invented documents (a German law and a German standard through the real ODOS parser, and an English EU-style act as simulated Legal JSON). They were written and frozen before the context layer first ran on them.
- **Held-out set 2:** three new invented documents (a German law, an English ISO-style standard and a German EU-style regulation, all through the real ODOS parser). They were written after the layer was finished. Their reference was frozen together with the hashes of the builder and of the three Legal JSON files before the first run. The run is recorded in `results/context-runs/holdout2-once.txt`.

Matching:
- A produced item matches when type, definition and evidence agree. For relations, the target (definition, formula element or symbol) must agree too.
- A *false* item is a produced item that is neither `REQ` nor `OK`.
- *Certainty* counts matched items whose certainty equals the reference.

### 12.2 Results

| Set | Run | REQ found | Recall | Produced | False | Precision | NEG produced | Certainty | Scope status |
|---|---|---|---|---|---|---|---|---|---|
| Main | first complete run | 191/198 | 0.965 | 259 | 34 | 0.869 | 0 | | |
| | **final** | 197/198 | **0.995** | 255 | 11 | **0.957** | **0** | 192/192 | 73/73 |
| Held-out 1 | first run (blind) | 40/43 | 0.930 | 51 | 5 | 0.902 | 0 | | |
| | final (**not blind**) | 43/43 | 1.000 | 50 | 1 | 0.980 | 0 | 43/43 | 18/18 |
| Held-out 2 | **blind** | 36/57 | **0.632** | 42 | 3 | **0.929** | **0** | 36/36 | 16/18 |
| | after two disclosed fixes | 39/57 | 0.684 | 42 | 0 | 1.000 | 0 | 39/39 | 16/18 |

Per family:

| Set | German law R / P | EU R / P | Technical standards R / P |
|---|---|---|---|
| Main, final | 0.986 / 0.975 | 1.000 / 0.907 | 1.000 / 1.000 |
| Held-out 1, final | 1.000 / 1.000 | 1.000 / 0.923 | 1.000 / 1.000 |
| Held-out 2, blind | 0.571 / 0.857 | 0.526 / 1.000 | 0.824 / 0.944 |

By type (REQ found / required):

| Type | Main, final | Held-out 2, blind |
|---|---|---|
| `uses_definition` | 117/117 | 18/18 |
| `formula` | 16/16 | 4/4 |
| `symbol_usage` | 20/20 | 1/4 |
| `qualification` | 9/9 | 1/2 |
| `cited_by` | 10/11 | 3/5 |
| `inclusion` | 6/6 | 5/7 |
| `extends` | 6/6 | 0/0 (1 false) |
| `exclusion` | 3/3 | 2/4 |
| `calculation` | 3/3 | 1/5 |
| `denotes` | 2/2 | 0/1 |
| `distinction`, `local_redefinition`, `supplementary_definition`, `result_symbol`, `applies_accordingly` | 1/1 each | distinction 1/2, supplementary 0/1, result 0/2, accordingly 0/2 |

Other measures (main corpus, final):
- Exclusion qualifications 2/2, with none false. Resolved internal references 4/4.
- **Provenance:** every one of the 543 items produced for the 14 documents (all definitions, not only the selected ones) has a text equal to the Legal JSON text at its element and range. The test suite checks the same invariant on every item of its documents.
- **Incorrect links:** no `NEG` item was produced in any set or run, and no matched item had a wrong certainty.

**The 11 false items of the main corpus are reference omissions, not errors.** Nine are `cited_by` items for sentences that do cite the definition but were not annotated: "gemäß der Begriffsbestimmung in Artikel 3", "Sonderbauten nach § 2 Abs. 4 Nr. …", "(§ 2 Abs. 8)", "in Artikel 2 Buchstabe c genannten …". Two are `symbol_usage` items for a symbol in a dash list. The reference stays frozen, so they count as false. The one main-corpus miss is a `cited_by` item: a definition sentence that cites the provision of another definition. It is suppressed by the rule that a definition's own sentence is not its citation.

### 12.3 Reading

- **Precision and the absence of wrong links generalise.** No `NEG` item and no wrong certainty in three sets. The blind held-out precision was 0.929.
- **Explicit structural relations generalise:**
  - uses through a citation or within scope: 18/18 blind;
  - formula legends: 4/4;
  - citations, where the parser kept the markers;
  - exclusions and inclusions with common cues.
- **Cue-dependent relations do not generalise well.** `calculation`, `result_symbol`, `applies_accordingly` and `supplementary_definition` depend on a closed lexicon of wordings. On new wordings their blind recall was 1 of 10. These items are candidates for human review in any case. The view marks them *Check* and adds that the calculation belongs to the rules.
- **The main corpus and held-out set 1 are tuning sets.** The main corpus was used for development (first complete run R 0.965 / P 0.869), and held-out set 1 was looked at once and then fixed (blind R 0.930 / P 0.902). **Held-out set 2 gives the honest generalisation figure:** R 0.632, P 0.929.

### 12.4 Fixes after the blind run, and stop

Two generic fixes were made after the blind run of held-out set 2. They are reported separately above.
1. **A definition-extractor bug.** In a definitions unit, "X gelten *nicht* als T" was read as a deeming definition of T. Its exclusion was therefore reported as an extension of a false definition. A negation between "gilt/gelten" and "als" now rejects the deeming pattern. Unit test added. The definition benchmarks are unchanged (section 12.5).
2. **A symbol description with an article** ("z is the datum offset") did not match its term, so `denotes` was missed. A leading article is now dropped.

Further misses were **not** tuned away. Held-out set 2 is now known, and a new independent set is needed before more cue work. The remaining misses by cause:

| Cause | Items |
|---|---|
| Cue wording outside the lexicon: "sinngemäß" (alone), "richtet sich nach", "wird … bestimmt", "Das Ergebnis wird als h bezeichnet", "Der so berichtigte Wert wird mit W bezeichnet", "Ergänzend zu … gelten für den Begriff", "the term … also covers" | 2 applies_accordingly, 2 calculation, 2 result_symbol and 4 dependent symbol_usage, 1 supplementary_definition, 2 inclusion |
| A continuation sentence that does not name the term | 2 calculation |
| Article-level application of an embedded definition (a large-unit citation needs the term) | 1 applies_accordingly |
| A meaning-changing sentence without a cue | 1 qualification |
| An exclusion whose subject contains the term itself | 1 exclusion |
| Synthetic input artefact: list items whose number was only in Docling's `marker` field became text nodes, so they cannot be cited | 2 cited_by |
| Annotation disagreement: the English terms-clause intro read as a scope phrase (`explicit`); the reference followed the German precedent (`inferred`) | 2 scope |
| Definitions the extractor misses ("In this subclause, a dry reading is …"; "bezeichnet „Hersteller“ auch" in an annex), so their context cannot be found | counted in the rows above |

### 12.5 Regression

- **Definition benchmarks unchanged.** The production module with the context layer gives exactly the results of section 11 on all three Phase 1/2 sets:
  - main: TP 334/336, FP 22, F1 0.961;
  - held-out 1: 26/26;
  - held-out 2: 22/24, F1 0.957.
- **The 1.0 fields of every definition are unchanged** in all 23 documents with a 1.0 baseline (same definitions, ids, texts, parts, scope, kinds, flags), except for intended additions and corrections:
  - 4 exclusion qualifications added to definition texts. Two are in the MBO (Garagen, Geschosse), one in the BDSG (Empfänger) and one in an invented act.
  - 52 printed citations in definition texts added as internal references. 53 internal references now resolve to an element; 4 do not.
  - 10 false external references removed. They were references inside the same document: "im Sinne des Satzes 1", "im Sinne der Buchstaben a und b", "im Sinne des ersten Gedankenstrichs", "im Sinne der vorstehenden Begriffsbestimmung".
- **Definition ids are unchanged**, so a future review can still attach to them.

### 12.6 Cost

| Measure | 1.0 | 1.1 |
|---|---|---|
| Extraction time, 11 PDF-derived corpus documents, best of 3 (Apple Silicon, Python 3.12) | 0.51 s | 1.55 s |
| Slowest document (EU 2023/1230) | | 0.45 s |
| Whole benchmark run including scoring, with `tracemalloc` | 1.29 s | 4.77 s |
| Peak Python heap during that run | 4.6 MB | 12.1 MB |
| Definitions JSON size, 23 documents (pretty-printed) | 722 kB | 1,058 kB (+46 %; 21–82 % per document) |
| Context items, 23 documents | | 617 |

- Extraction runs once per processed document and on later stale requests, never per view. The extra second is spread over 11 documents.
- The size grows least for the ArbStättV (+24 %) and the BDSG (+34 %), and most for the small standard samples (+81–82 %), which have proportionally more legend and citation items.

### 12.7 Limitations of this benchmark

- One annotator, who also wrote the layer. The guideline and references were frozen first, and a blind set was added, but annotation bias is possible. The false items in 12.2 show reference gaps.
- The sets are small, held-out set 2 especially: 57 required items, so its recall has a wide margin of error.
- The invented documents were written by the same person who wrote the cues. Real legislative drafting varies more.
- Evidence matching is at sentence level. Partial-sentence evidence (a word or formula) is matched by its sentence.
- Real technical standards were not available: the samples are fictional, and the ISO/IEC/VDE-style wording comes only from invented documents.

### 12.8 Reproduction

| Path | Contents |
|---|---|
| `annotation/GUIDELINE.md`, `context_reference.py`, `context_holdout_reference.py`, `context_holdout2_reference.py`, `*.sha256` | Guideline and frozen references with their hashes |
| `tools/build_context_holdout.py`, `tools/build_context_holdout2.py`, `holdout-context/`, `holdout-context2/` | The held-out documents and their builders |
| `tools/evaluate_context.py main\|holdout\|holdout2 [-v]` | Scoring, run in `backend/.venv` |
| `tools/snapshot.py` | Writes every document's Definitions JSON to `results/<name>/`; `results/baseline` (1.0) and `results/final-context` (1.1) are the compared snapshots |
| `results/context-runs/` | Recorded runs: `main-r1`, `holdout-first-look`, `holdout2-once` (blind), the `*-final` runs and `holdout2-analysis.md` |

## 13. Quality audit and Definitions JSON 1.2

As of 6 December 2026, this section evaluates [definitions-json.md, section 12](definitions-json.md#12-the-defining-expression-and-deterministic-validation): the exact defining expression, categories, typed designations and deterministic validation.
- No paid LLM or Bedrock request was made.
- **This is not an independent validation:** the same agent wrote the guideline, the references, the held-out documents and the extractor.

### 13.1 Why a new reference

The Phase 1 reference asks whether the *source statement* of a definition was found complete. It cannot see the main defect of 1.1: for a designation, the "definition" was often a whole requirement sentence. The 1.1 output scored F1 0.961 on it, while only 4 % of its defining expressions were exact (table below).

### 13.2 Reference and method

- **Quality reference for the main corpus** (14 documents, outside the repository):
  - It was written after the audit and **before any change** to the extractor, following a written guideline, and frozen by SHA-256.
  - It reuses the anchors and accepted terms of the frozen Phase 1 reference.
  - It adds the expected defining expression, category, typed designations, validation status, explicit-scope expectations, ambiguous entries and negative entries.
  - Size: 350 positive entries and 7 negatives.
- **Held-out set 3:**
  - Five new invented documents: a German law, a German EU-style act and a German standard, all through the real ODOS parser, plus an English standard and an English EU act.
  - 77 positives and 12 negatives.
  - Its reference and documents were frozen, and the 1.1 output on it was sealed, before any 1.2 code ran on it.
  - The 1.2 implementation was frozen by checksum before its first run.
- **Metrics:**
  - **P:** precision of `confirmed` definitions. Recall over positives, with F1 from the two.
  - **FP rate:** false-positive rate on the negatives.
  - **Boundary:** exact defining expression, after normalising whitespace, soft hyphens and a leading article.
  - **Category** and **validation status.**
  - **Designation:** typed designations, text and type.
  - **Scope:** scope kind, and whether an explicit scope is recognised as explicit.
  - **Provenance:** every part and designation is the Legal JSON text at its offsets.
  - Also measured: runtime and size.

### 13.3 Results

| Set | Version | P | R | F1 | FP on negatives | Boundary | Category | Status | Designation | Scope kind | Explicit scope | Provenance | Definitions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main (350 / 7) | 1.1 | 0.966 | 0.983 | 0.975 | 7 of 7 | 0.041 | 0.974 | 0.968 | 0.200 (n 5) | 0.793 | 0.974 | 1.000 | 370 |
| | **1.2** | **0.997** | **1.000** | **0.999** | 1 of 7 | **0.994** | **1.000** | **1.000** | **1.000** (n 10) | **0.919** | **0.988** | **1.000** | 363 |
| held-out 3 (77 / 12) | 1.1, sealed | 0.845 | 0.636 | 0.726 | 4 of 12 | 0.064 | 0.939 | 0.939 | 0.375 (n 8) | 1.000 | 0.944 | 1.000 | 60 |
| | **1.2, first blind run** | **1.000** | **0.701** | **0.824** | **0 of 12** | **0.904** | **0.963** | **0.981** | **0.667** (n 12) | **1.000** | **1.000** | **1.000** | 56 |
| | 1.2 after the disclosed fixes | 1.000 | 0.701 | 0.824 | 0 of 12 | 0.923 | 0.963 | 0.981 | 0.750 | 1.000 | 1.000 | 1.000 | 56 |

**Main corpus.** The main corpus is the development set, so its 1.2 figures show what the rules cover, not how they generalise. The remaining differences are reference or evaluator issues, listed in 13.8.

**Held-out 3: what generalises.** Precision, the rejection of negatives, provenance and scope hold on unseen text. The defining expression is exact in 9 of 10 cases.

**Held-out 3: what does not.** Recall does not generalise. The 23 misses are wordings that do not occur in the development corpus:

| Cause | Misses |
|---|---|
| Symbol legends inside running text ("Hierin bedeuten …", "where W is …") | 8 |
| Legend lines outside a symbols unit | 3 |
| Lowercase quoted designations | 3 |
| Inverted copula with a scope phrase | 2 |
| "Als X gilt …" | 2 |
| Single phrasings | 5 |

Most of these constructs were noticed while reading the held-out documents before the run. They were deliberately not implemented, so that the run stayed blind.

### 13.4 Targets

| Target | Main | Held-out 3, blind | Met? |
|---|---|---|---|
| P ≥ 0.98 | 0.997 | 1.000 | yes |
| R ≥ 0.95 | 1.000 | 0.701 | **no** on unseen text |
| Boundary ≥ 0.98 | 0.994 | 0.904 | **no** on unseen text |
| Classification ≥ 0.95 | 1.000 | 0.963 | yes |
| Provenance 100 % | 100 % | 100 % | yes |

- **Recall ≥ 0.95 on unseen wording is not realistic for a pattern-based extractor.** Each new wording family needs a rule. The main-corpus 1.000 is not evidence either way.
- **Boundary ≥ 0.98 is realistic on known constructions.** The blind errors come from constructions without a rule:
  - a nominalised clause;
  - the short form of a compound;
  - a shared suffix in a coordination.
- Both targets need new construct families, validated on a new blind set. Tuning against held-out 3 would not show progress.

### 13.5 Changes after the blind run (disclosed)

| Fix | Found by | Change | Effect |
|---|---|---|---|
| 1 | a held-out-3 boundary error | A parenthesis between a quoted term and its connector is a designation ("‘X’ (Rmax) means") | held-out-3 boundary 0.904 → 0.923; main unchanged |
| 2 | fictional unit tests | Four defects (see below) | main and held-out 3 unchanged, except one EMC case, now a diagnostic as in the reference |
| 3 | a fictional unit test | An alias has no definiens (guideline and schema); before, the output repeated the full form as its definiens. The evaluator skips aliases for the boundary metric | no metric change |

The four defects of fix 2:
- **"den" + noun after a comma.** It was read as a relative pronoun. Now a V2 main clause is recognised, so the case becomes a clause designation.
- **A genitive "-s".** It defeated the compound check, so "Musters (Entwurfsmuster)" became a synonym alias.
- **"ohne" before the antecedent.** Negation was detected only directly before it. Now it applies within the "ohne" phrase.
- **Split words were never joined.** The first piece was always in the vocabulary. Now joining works, and the verbatim text is unchanged.

### 13.6 Regression

**Phase 1 reference (strict source statement):**

| Set | 1.1 | 1.2 |
|---|---|---|
| main | TP 334 of 336, FP 22, F1 0.961, scope 312/335 | TP 335 of 336, FP 16, F1 0.972, scope 327/336 |
| held-out 1 | 26 of 26 | 26 of 26 |
| held-out 2 | 22 of 24, F1 0.957 | 22 of 24, F1 0.957 |

**Context benchmark, main set:**
- Required items: 197 → 191 of 198. Precision: 0.957 → 0.900. Scope-status agreement: 73 → 58 of 73.
- These changes follow from intended 1.2 behaviour.
- **Renamed term.** „maximal zulässiger Druck (PS)“ is now the term "maximal zulässiger Druck" with the symbol "PS". The context reference keys items by the old name, so 4 links count as missed and 5 as false. The same links are still produced.
- **No longer a definition:**
  - A status rule is now a diagnostic, so its one context item is gone.
  - A symbol's name moved into the symbol's `designations`, which removes one `denotes` item.
- **Scope status.** Use elsewhere no longer makes a scope `inferred` (requirement D), so 12 items became `unresolved`. One became `explicit` through "hier".
- **New links.** 10 links between the MBO § 2 definitions are new, for example "Gebäude sind … bauliche Anlagen". The context reference does not list them. Read individually, they are uses of the defined terms, but they were not re-annotated.
- **Not a regression.** One `cited_by` miss already existed in 1.1.

**Context benchmark, held-out sets:** only the scope-status change (2 items each) and one extra link.

### 13.7 Cost

On the 14 documents that both versions measured with the same tool:

| Measure | 1.1 | 1.2 | Change |
|---|---|---|---|
| Extraction time | 1.57 s | 1.84 s | +18 % |
| Definitions JSON | 920 kB | 1,258 kB | +37 % |

- The quality run over the main corpus peaks at 34.6 MB of Python heap.
- No dependency was added.

### 13.8 Known reference and evaluator issues

These are not fixed, because the reference must not be changed in the implementation's favour.
- **Scope of definitions embedded in a normal provision.** The Phase 1 reference uses the definition's "own section" in five cases, but the guideline says document by default. These cases are Wandhöhe, Ruhezeit, quiet zone, Pflanzenschutz and large wheels.
- **"this Article".** One reference entry expects the section, but the documented scope kind is `paragraph`.
- **A PED symbol unit.** It is annotated `annex`, but the guideline says that a unit inside an annex section scopes to that section.
- **Abbreviation list of the reference resolver.** It does not know "z", which cuts one expected expression at "wie z".
- **"; …" in the reference resolver.** It keeps a new statement after "; " in one expected expression (Empfänger).
- **"Elastizitätsgrenze".** It is the only main false positive: the reference negative matches through a designation.

### 13.9 Automated semantic validation

**Question.** Does deterministic extraction alone reach the targets?

**Answer.** It does for precision, provenance, category, scope and boundaries on known constructions. It does not for recall on unseen wording.

**Local parser as a second opinion (measured).**
- Setup: spaCy `de_core_news_md` / `en_core_web_sm`, run in Phase 1's isolated environment. The antecedent of each reference designation was taken from the dependency tree.

  | Set | Rules exact | Parser exact | Rules or parser | Parser only |
  |---|---|---|---|---|
  | main | 53 of 53 | 33 of 53 | 53 | 0 |
  | held-out 3 | 9 of 15 | 5 of 15 | 11 | 2 |

- Using parser disagreement as an ambiguity signal would flag 26 correct designations to catch at most 6 errors.
- Not recommended. This matches section 7.

**LLM stage (not run; recommendation only).**
- **A verifier on the existing candidates can hardly help.** Precision is already ≥ 0.997, and only 14 (main) and 2 (held-out) definitions are ambiguous.
- **The gap is recall.** Only an extraction step over cue sentences without a candidate could close it, for example legends and "Als X gilt".
- If benchmarked, it should meet all of these conditions:
  - a local or approved model;
  - results accepted only as verbatim ranges of the Legal JSON;
  - recorded with their method and never blocking;
  - accepted only if blind recall rises while P (confirmed) stays ≥ 0.99.

**Cheaper next step.** The missing construct families as rules, measured on a new blind set (held-out 4).

### 13.10 Limitations of this benchmark

- **One author** wrote everything. The references were frozen before the code they measure, but annotation bias remains possible.
- **The held-out set is small.** 77 positives give a wide margin of error.
- **Held-out 3 is no longer blind** after this report.
- **The documents are invented** by the same author as the rules. Real drafting varies more.

### 13.11 Reproduction

The workspace is `~/Documents/FAU/ODOS-Definition-Extraction/2026-12-06-quality/`, outside the repository.
- **Contents:**
  - `audit/AUDIT.md`;
  - `annotation/` (guideline, reference, checksums);
  - `holdout3/` (documents, reference, checksums);
  - `results/` (every run, `POST-BLIND-CHANGES.md`, `SEMANTIC-VALIDATION.md`, `IMPLEMENTATION-FROZEN.sha256`).
- **Commands, from `tools/`:**
  - `python evaluate_quality.py run <label> main|ho3` scores an extraction run;
  - `.venv-spacy/bin/python parser_antecedent.py <set> <label>` runs the parser experiment.

## 14. Construct families and real-document verification (extractor 1.2.1)

As of 6 December 2026, this section evaluates [definitions-json.md, section 13](definitions-json.md#13-construct-families-and-real-document-verification-extractor-121).
- No paid LLM or Bedrock request was made.
- **This is not an independent validation.** The same agent wrote the held-out documents, their reference, the rules and this report.

### 14.1 Method

- **Held-out 3 became development data.** Its 23 misses were analysed as families of wording. Each family got a generic rule and an invented test. No held-out sentence, term or document name went into a rule or test.
- **The parser fix changed held-out 3's input.** The technical-standard parser now reads spaced legend lines. The Legal JSON of held-out 3 was therefore regenerated with the same build script; element ids did not change. Its reference was not changed.
- **Real pipeline.** The 11 benchmark PDFs went through an isolated Compose stack: upload → Docling → Legal JSON → definitions → context. Each was inspected in the Definitions tab next to its PDF ([definitions-json.md, section 13.3](definitions-json.md#133-verification-on-real-documents)).
- **Held-out set 4** (five new invented documents) was built and its reference frozen by SHA-256 *before* any change of this round:
  - a German law, a German EU-style act and a German standard, rendered as PDFs and processed by the real pipeline;
  - an English standard, also processed by the real pipeline;
  - an English EU act as hand-built Legal JSON (there is no English legislation profile).

  Its extraction output was not looked at during development.
- **Disclosed contact with held-out 4 before its first run:**
  - The upload script printed the number of definitions the extractor *of that time* wrote for three documents (13, 13, 12). No definition was viewed.
  - The EU test act was first rendered without a preamble. The EU parser requires one, so the act was re-rendered with a preamble before its reference was written. Its definitions did not change.
- **The implementation was frozen by checksum** before the first held-out-4 run (`IMPLEMENTATION-AT-FIRST-RUN.sha256`) and again after the disclosed fixes (`IMPLEMENTATION-AFTER-FIXES.sha256`).

### 14.2 Development sets

| Set | Before this round | 1.2.1 |
|---|---|---|
| Quality, main (350 / 7) | P 0.997, R 1.000, boundary 0.994, category 1.000, status 1.000, designation 1.000, scope kind 0.919, provenance 1.000, 363 definitions | unchanged |
| Quality, held-out 3 (77 / 12), now development data | P 1.000, R 0.701, F1 0.824, boundary 0.923, category 0.963, status 0.981, designation 0.750 | P 1.000, R 1.000, boundary 1.000, category 1.000, status 1.000, designation 1.000, provenance 1.000, 80 definitions |
| Phase 1, main (336) | TP 335, FP 16, F1 0.972 | TP 336, FP 16, F1 0.975, no overlong statement |
| Phase 1, held-out 1 (26) | 26 | 26 |
| Phase 1, held-out 2 (24) | 22, F1 0.957 | 23, F1 0.979 |

- The main corpus is unchanged because its wordings already had rules. The new families come from held-out 3, so its 1.000 shows that the rules cover what was analysed, not that they generalise.
- The 16 Phase 1 false positives are symbols and designations that the older Phase 1 reference does not list. They are confirmed by the quality reference.

### 14.3 Real documents

Final run (r8) of the 11 benchmark PDFs through the isolated real stack, against the run at the start of this round. Changes are in bold.

| Document | Definitions | Confirmed / ambiguous | Definition / designation / alias / symbol / supplementary | Diagnostics | Context items | Scope explicit / inferred / unresolved |
|---|---|---|---|---|---|---|
| Musterbauordnung | 50 | 42 / 8 | 25 / 24 / 1 / 0 / 0 | 0 | 71 → **70** | 3 / 18 / 29 |
| ArbStättV | 14 | 14 / 0 | 12 / 1 / 0 / 0 / 1 | 0 | 13 → **14** | 2 / 12 / 0 |
| BDSG | 48 | 47 → **46** / 1 → **2** | 21 / 23 / 1 / 0 / 3 | 2 | 48 | 2 / 23 / 23 |
| Machinery Regulation (EU) 2023/1230 | 67 | 66 / 1 | 64 / 3 / 0 / 0 / 0 | 0 | 103 | 51 / 7 / 9 |
| Machinery Directive 2006/42/EC | 37 | 33 / 4 | 33 / 3 / 0 / 0 / 1 | 2 | 45 | 22 / 12 / 3 |
| Pressure Equipment Directive 2014/68/EU | 50 | 50 / 0 | 46 / 0 / 1 / 3 / 0 | 3 | 113 | 32 / 3 / 15 |
| EMC Directive 2014/30/EU | 30 | 30 / 0 | 29 / 0 / 0 / 0 / 1 | 1 | 50 | 27 / 0 / 3 |
| Fictional specification | 20 | 20 / 0 | 11 / 0 / 0 / 9 / 0 | 0 | 16 | 1 / 13 / 6 |
| DIN sample 1 | 3 → **7** | 3 → **7** / 0 | 3 / 0 / 0 / 0 → **4** / 0 | 0 | 1 → **17** | 0 / 3 → **7** / 0 |
| DIN EN sample | 7 | 7 / 0 | 3 / 0 / 0 / 4 / 0 | 0 | 17 | 0 / 7 / 0 |
| DIN ISO sample | 7 | 7 / 0 | 3 / 0 / 0 / 4 / 0 | 0 | 17 | 0 / 7 / 0 |
| **Total** | 337 | 322 / 15 | 250 / 54 / 3 / 24 / 6 | 8 | 510 | 140 / 109 / 88 |

- **Few changes on the real documents.** Their wordings were already covered before this round; the new families target unseen wording. The changes are the fixes listed in [definitions-json.md, section 13.3](definitions-json.md#133-verification-on-real-documents):
  - the DIN legend read through the parser fix (+4 symbols and their context);
  - BDSG "öffentliche Stellen der Länder" with a pronoun subject is `ambiguous` (no defining expression) instead of "Andernfalls";
  - MBO: the circular context link "Bauliche Anlagen uses Anlagen" is gone;
  - ArbStättV: the inclusion "Zur Arbeitsstätte gehören insbesondere …" is now a context item of "Arbeitsstätten", because a supplement is hosted by the definition it supplements.
- **Machinery Directive.** "Aufzug" gets the right defining expression, and "Lastträger" gets a defining expression and is `ambiguous: amending_text` like its neighbours. The totals per category are unchanged.
- **Legal JSON** of all 11 documents is identical between the last runs. Against the cached corpus it differs only in the formula `variables` the parser fix adds, plus the equation number "(1)" of one formula in two DIN samples, which the real pipeline already wrote before this round.
- **Screenshots** of every document in the Definitions tab next to its PDF are in the workspace (`screenshots/final/`), with earlier runs in `screenshots/r4` … `r7`.

### 14.4 Blind held-out set 4: first run

- **Reference:** 109 positives, 11 ambiguous entries and 17 negatives in five documents. Frozen at 2026-12-06T10:41:07Z; all 18 hashes verified immediately before the run.
- **Input:** the frozen Legal JSON, produced by the real pipeline at freeze time.
- **Run:** once, with the implementation frozen by checksum. The first run is reported as it came out.

| Run | P | R | F1 | FP on negatives | Boundary | Category | Status | Designation | Scope kind | Explicit scope | Provenance | Definitions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **1.2.1, first blind run** | **1.000** | **0.835** (91/109) | **0.910** | **0 of 17** | **0.934** | **1.000** | **1.000** | **0.500** (n 8) | **0.971** | **0.900** | **1.000** | 92 |
| 1.2.1 after six disclosed fixes (not blind) | 1.000 | 0.936 (102/109) | 0.967 | 0 of 17 | 0.990 | 1.000 | 1.000 | 0.889 (n 9) | 0.976 | 0.903 | 1.000 | 103 |
| *For comparison: 1.2 on held-out 3, first blind run* | *1.000* | *0.701* | *0.824* | *0 of 12* | *0.904* | *0.963* | *0.981* | *0.667* | *1.000* | *1.000* | *1.000* | *56* |

- **Recall by family, first run:** German law 0.783 (23 positives), EU 0.875 (40), standards 0.826 (46).
- **What generalises:**
  - Precision, the rejection of negatives, category, validation status and provenance hold on unseen text.
  - Blind recall rose from 0.701 (held-out 3) to 0.835, so the families of this round carry over to new documents.
- **What does not:** recall ≥ 0.95 and an exact defining expression ≥ 0.98 are still missed on unseen wording.

**The 18 misses of the first run:**

| Cause | Misses | Fixed afterwards |
|---|---|---|
| "Als X gilt …" and "Als X wird … bezeichnet" as items of a definitions unit; these cue forms were only tried outside units | 2 | yes |
| Legend lines after a cue ("Dabei ist") that stands on its own line | 8 | yes |
| A unit label with a bracketed short form ("X (XY): …") | 1 | yes |
| A unit item without a colon or connector | 2 | no |
| A table with a description column ("Bauart / Beschreibung", "Grade / Description") | 4 | no |
| A second definition after a semicolon in the same sentence | 1 | no |

**The 6 boundary errors of the first run:**
- 3: an admitted-term or symbol line of a terminology entry was taken as its definition (fixed);
- 1: "(im Folgenden „Y“)" after a quoted term stayed in the meaning (fixed);
- 1: "includes" stayed in the meaning (fixed);
- 1: an antecedent through a coordinated object (not fixed).

**The six fixes after the run** (disclosed; each tested with invented content, none from the held-out documents):
1. Cue-anchored forms are also read inside definitions units.
2. Legend lines after a cue line are read; a formula whose legend the parser read already is left to the parser.
3. Admitted-term and symbol lines of terminology entries are designations.
4. A designation parenthesis after a quoted term is skipped.
5. "includes" is a connector.
6. A label may carry a bracketed short form.

They left the main corpus, held-out 3, the Phase 1 sets and the context benchmark unchanged. Tuning stopped after this one pass; the remaining causes are listed in [definitions-json.md, section 8](definitions-json.md#8-limitations). The record is `2026-12-06-holdout4/RESULTS.md`.

**Held-out 4 through the final real pipeline.** The four PDFs of held-out 4 were processed again by the final stack, and only their Legal JSON was downloaded. It equals the frozen Legal JSON, except that the parser now reads the legend of one formula (5 `variables`) in the German standard. On it, extractor 1.2.1 after the fixes gives the same figures as on the frozen input: P 1.000, R 0.936, boundary 0.990. Five of the eight first-run legend misses lie in that formula's legend, which the frozen Legal JSON (written before the parser fix) did not carry.

**Targets.**

| Target | Main | Held-out 4, first blind run | Met? |
|---|---|---|---|
| P ≥ 0.98 | 0.997 | 1.000 | yes |
| R ≥ 0.95 | 1.000 | 0.835 | **no** on unseen text (0.936 after the fixes, no longer blind) |
| Exact defining expression ≥ 0.98 | 0.994 | 0.934 | **no** on unseen text (0.990 after the fixes) |
| Classification ≥ 0.95 | 1.000 | 1.000 | yes |
| Provenance 100 % | 100 % | 100 % | yes |


### 14.5 Context regression

The context reference was not changed. "Strict" keys items by the term annotated for 1.1; "alias-aware" also accepts an alias's full form.

| Set | 1.1 final | 1.2.1 strict | 1.2.1 alias-aware |
|---|---|---|---|
| main | 197 / 198, P 0.957 (11 false) | 191 / 198, P 0.903 (25 false) | 195 / 198, P 0.923 (20 false) |
| held-out 1 | 43 / 43, P 0.980 | 43 / 43, P 0.980 | 43 / 43, P 0.980 |
| held-out 2 | 39 / 57, P 1.000 | 39 / 57, P 0.913 | 39 / 57, P 0.913 |

Every change on the main set, classified:

| Change | Items | Class |
|---|---|---|
| "Bauliche Anlagen" is its own definition since 1.2. The MBO definitions that use it now link to it: Gebäude, Sonderbauten, Bauart, Fliegende Bauten and others. The reference has no items for them. | 9 false | correct new |
| "maximal zulässiger Druck (PS)" is now the term "maximal zulässiger Druck" with the symbol "PS". The same links are produced under the new key. | 5 false, 4 missed | intended |
| A symbol's name is now its typed designation, so it no longer `denotes` it | 1 missed | intended |
| A status rule is now a diagnostic, not a definition | 1 missed | intended |
| Use elsewhere no longer makes a scope `inferred` (requirement D); "hier" makes one `explicit`; two terms are now aliases | 15 scope statuses | intended |
| "Höhe" cited_by | 1 missed | pre-existing |
| The other 11 false items | 11 false | pre-existing, as in 1.1 |
| "Bauliche Anlagen uses Anlagen", a circular link | — | incorrect new, **fixed** |
| "unvollständige Maschine" lost "uses Maschine" through the first circular-link fix | — | genuine regression, **fixed** |

- **No genuine regression or incorrect new item remains.**
- **Adjudicated precision.** Counting the 9 correct new and 5 renamed items as correct, main precision is 248 / 259 = 0.958 (1.1: 0.957). The drop to 0.900–0.903 is therefore a keying effect of the reference, not a loss of context quality.
- **Held-out 2.** The 4 new false items belong to two definitions that 1.2.1 finds for the first time: a supplementary definition that uses "Nebelhorn" and extends "Hornanlage", and the designation "dry reading", which uses "reading" and "float". All four are correct new. Recall 0.684 is unchanged from 1.1.

### 14.6 Cost

| Measure (main corpus, quality tool) | Before this round | 1.2.1 |
|---|---|---|
| Extraction time, 14 documents | 5.46 s | 6.03 s (+10 %) |
| Peak Python heap | 34.6 MB | 34.8 MB |
| Definitions JSON | 934 kB | 935 kB |

- Times are measured with `tracemalloc` running, so they are higher than in section 13.7.
- No dependency was added.

### 14.7 Limitations of this benchmark

- **One author** wrote everything; held-out 4 is small (109 positives), so a difference of one definition moves recall by about 0.01.
- **Held-out 3 is development data** and held-out 4 is no longer blind after this report.
- **The documents are invented**; real drafting varies more.
- **Context benchmark recall on held-out 2** (0.684) is a pre-existing limit of cue-dependent context types.

### 14.8 Reproduction

From `~/Documents/FAU/ODOS-Definition-Extraction/2026-12-06-quality/tools/`:
- `python evaluate_quality.py run <label> main|ho3|ho4`;
- the context benchmark with `CTX_ALIAS_AWARE=1` for the alias-aware variant;
- the classification of every context change is in `2026-12-05-context/results/context-runs/2026-12-06-classification.md`.

## 15. Hierarchies, abbreviations, deemings and sentence forms (extractor 1.4.4, 22 December 2026)

Same Legal JSON before (1.3.3, develop 8326511) and after. References: written blind in the end-to-end quality audit for two
documents (unchanged), the older frozen sets of this file, and three sets of invented documents by authors who saw neither code
nor results.

| Set | Precision | Recall | F1 |
|---|---|---|---|
| 2014/30/EU (34 clear definitions) | 1.000 → 1.000 | 0.853 → 0.941 | 0.921 → 0.970 |
| Technical standard, 98 pages (73) | 0.714 → 0.970 | 0.548 → 0.877 | 0.620 → 0.921 |
| Main corpus (350) | 0.991 → 0.960 | 1.000 → 1.000 | 0.996 → 0.980 |
| Held-out 3 (77) / held-out 4 (109) | 1.000 / 0.991, unchanged | 1.000 / 0.963, unchanged | 1.000 / 0.977, unchanged |
| **New domains, blind (86, set 3), extractor 1.4.3** | **0.942 → 0.934** | **0.570 → 0.826** | **0.710 → 0.877** |

- **Only the last row is an independent result.** Set 3 (five documents: a German act, an EU regulation, a technical standard, an
  English act, a German regulation with an English ontology) was run once, after the code was frozen as 1.4.3. It showed general
  defects: a quoted term with an apostrophe ("“ship’s agent” means …") was not read, two quoted terms in one sentence shared one
  meaning, and the second name of a terminology entry was taken for its meaning. They are fixed in 1.4.4, which reaches 0.987 /
  0.907 on the same set. That figure is not independent, and there is no blind figure for 1.4.4. All other rows are the same for
  both versions. During the work seven sentences of the unfinished set were displayed by mistake; its author replaced them (and the
  other passages of that kind) before the run.
- The sets 1 and 2 (64 and 67 clear definitions, eight domains) were blind at first and then used for development: found
  41 → 64 and 36 → 65, precision 0.891 → 1.000 and 0.878 → 1.000. The technical standard was a development case as well.
- All 17 nested entries of the standard are found (57 of 57 term entries). No duplicates; every part is the verbatim range of
  its element.
- **The lower precision on the main corpus** is 13 confirmed outputs that the older reference does not list, against two before.
  Read one by one, they are genuine: five abbreviations with their long form, a year of construction defined in three places, and
  five deemings. The one false positive ("Elastizitätsgrenze") is the same before and after. The reference was not changed.
- Counts (five documents): 51 → 51, 39 → 42, 30 → 33, 51 → 58, 62 → 70. At most 0.7 s per document (0.6 s before).
- **Still missed** (set 3): "Alle übrigen Gewässer sind X", "Die X entspricht dem Anteil …", "Ein X besteht, wenn …" (also the form of
  a legal claim, "Ein Anspruch besteht, wenn …"), "The X is the person who …" without quotation marks, and "Die X, das heißt …" when
  the explanation does not repeat the head of the term. In the standard: eight terms explained only in its foreword, introduction,
  notes or running text, and an abbreviation given in a heading; in the directive a negative deeming (kept as context) and an
  abbreviation of a recital.

## 16. Later sentences, local scopes and abbreviations in headings (extractor 1.4.5, 24 December 2026)

A repeat of all sets of section 15 with 1.4.4 and 1.4.5 on the same Legal JSON: precision, recall and mapping results are the same
in every set. Of the 254 definitions of the five audited documents one changed its content: an exclusion that had been cut to its last two
words is now a whole sentence. The definitions of the technical standard name the scope their introduction states ("Für die
Anwendung dieses Dokuments"); it is the scope they had. The new forms are covered by tests on invented texts only: there is no
independent figure for them.
