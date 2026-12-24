# Ontology mapping

Status: implemented on `feature/semantic-ontology-mapping` (December 2026), not merged. Detailed experiment reports,
the historical implementation notes and the research tooling are archived outside the repository (section 13).

ODOS links the terms a legal document defines (Definitions JSON 1.3, [definitions-json.md](definitions-json.md)) to the
classes, properties and enumeration values of an ontology the user uploads. The backend ranks candidates offline, a
reviewer decides, the decisions are stored per job and exported as JSON and SSSOM TSV, the accepted ones reach rule
extraction, and, after extraction, the reviewed ones can be handed to the twin-mapping generator as **anchors**
(`odos-rule-alignment` 0.2, section 9).

What it is not:
- **Not a legal interpretation.** The legal wording prevails; the model is told so.
- **Not an executable binding.** A semantic mapping says what a term means. Paths, units, value tables and
  aggregations are decided by the twin-mapping step and checked against the twin. **A confirmed semantic anchor is never
  a confirmed twin mapping** (section 10).
- **Not required.** Without an ontology, extraction, review and validation run exactly as before (tested).

## 1. Architecture

```
Definitions JSON ──► matcher (offline) ──► reviewer decisions ──► SSSOM / JSON export
                                                │
                                                ├─► rule extraction (accepted mappings in the request; `concept`)
                                                └─► rule_alignment.align (after extraction) ──► odos-rule-alignment 0.2
                                                         └─► twin-mapping generator (RUML, SHACL later): bindings stay a separate review
```

`backend/src/odos/ontology_mapping/` (engine-independent; imports nothing of `validation/`):

| File | Responsibility |
|---|---|
| `model.py`, `text.py` | Models (term, candidate, decision, the five SKOS relations); language-neutral normalisation (folding, identifier splitting, light German/English stemmer, trigrams) |
| `parsers.py` | `parse_ontology(bytes, filename)`: TerminusDB schema JSON, the older ODOS `{id, classes[]}` JSON, RDF (Turtle, RDF/XML/OWL, N-Triples, N3, TriG, JSON-LD) |
| `matching.py` | The staged matcher, `suggest_all(definitions, ontology, semantic=None)` |
| `store.py` | Persistence, decisions, ontology versions, fingerprints, review view, term search |
| `refresh.py` | Keeps a job's definitions and its mapping up to date with each other (section 6) |
| `sssom.py` | SSSOM TSV export and a structural validator |
| `llm_context.py` | What rule extraction receives; `concept` annotation |
| `rule_alignment.py` | `align`: reviewed mappings reused for an extracted rule set; `alignment_for` (the alignment of a job's reviewed mappings for an exact rule set, section 10) |

Changed elsewhere: `api.py` (the endpoints below); `rule_extraction_jobs.py`, `llm/extraction/{request_context,prompt,runner}.py`
(mappings in requests, `_generation.ontologyMapping`, removal of a `concept` the model wrote); the Ontology Mapping
page (`DefinitionExtraction.tsx`, `ontologyMapping.ts`, `live.ts`, the extraction preview line).

## 2. Setup and formats

No new runtime library except PyYAML, now declared directly (the SSSOM validator reads the metadata block; it was already
locked through docling; the SBOM has the relationship). No setting is required. `ODOS_SSSOM_LICENSE` declares the
license of an export (default `https://w3id.org/sssom/license/unspecified`). The backend runs one worker process (writes
are serialised by an in-process lock).

| Format | Read as |
|---|---|
| TerminusDB schema JSON | classes with `@inherits`, `@documentation`, properties (`Optional`/`Set`/`List`/`Cardinality` unwrapped to their class, cardinality kept), `Enum` |
| Older ODOS JSON `{id, classes[]}` | classes and properties (`parentId` is not inheritance) |
| Turtle, RDF/XML (OWL), N-Triples, N3, TriG, JSON-LD (inline `@context` only) | rdflib: classes, concepts, properties, labels, SKOS names, comments, `subClassOf`, domain/range, version |

Refused with HTTP 422 and an `X-ODOS-Error` code: files over 10 MB or 50,000 terms, non-UTF-8 text, a remote JSON-LD
context or `@import`, XML with `<!ENTITY`, duplicate identifiers, a file without classes or concepts. Other OWL
constructs (restrictions, chains, imports) are not interpreted. A TerminusDB property keeps its IRI `<schema><property>`
and gets the id `<schema><Class>/<property>`, so one name on two classes gives two terms.

## 3. Workflow

1. Extract definitions (existing step). 2. Upload an ontology (`POST …/ontology`): candidates are ranked offline.
3. A reviewer accepts, rejects, marks "no fitting term" or edits (Ontology Mapping page). 4. Rule extraction sends
the accepted mappings that apply, and sets `concept` only for reviewed exact matches (section 8).
5. After extraction, `align` reuses the reviewed exact and narrower mappings for entities named after defined terms
(section 9). 6. The twin-mapping generator uses them as starting points; people still confirm every binding.
Deleting the ontology returns every step to the state without one.

**Automatic acceptance.** After matching, `store.auto_accept` accepts a suggestion as a decision with
`approval: "automatic"` (reviewer `automatic matching`) when `matching.auto_acceptable` holds: score >= 0.9, a lead of
>= 0.1 over the runner-up, an equality of the term with the ontology label or a documented name (not a fuzzy or
description hit), no warning (except the ones named below), and a suggested relation other than
exact or related. **An equal name alone is never enough.** Something besides the name has to support the meaning, and nothing may
speak against it (section 4, "What supports a name"); otherwise the suggestion waits for a person. The ignored warnings are `definition_scope_default`, `definition_scope_limited` and
`definition_external_definition`; ambiguity, deeming, extension and a term defined twice still go to a person. A documented
name alone (not the label) does not qualify for a property unless the definition introduces a symbol. It is never `skos:exactMatch`, so it never sets `concept` and the alignment reuses it only as the
relation says. Rows are grouped by `lane`: `auto`, `approved` (a person confirmed), `review` (candidates wait),
`unmatched` (no candidate; search the ontology or mark "no fitting term"), `rejected`, `unmappable`. A person can
approve (becomes `human`), reject, or reset an automatic mapping with one click; a reset one is not accepted again
(`autoDeclined`), and a definition with any human decision is never touched. Automatic decisions that no longer
qualify or apply (changed definition or ontology) are withdrawn at the next matching. Reviewer name and comment are
optional; to make an automatic close match exact a person changes the relation and approves; a missing relation defaults to the suggested one (`closeMatch` for a manually chosen term). SSSOM marks
automatic rows `semapv:LexicalMatching`, without a reviewer; the alignment `review` block carries `approval: "automatic"` only for them.

## 4. Matching

Never a model or the network. A term is compared (term, citation form, aliases, definition text) with every ontology
term's label, local name, synonyms, description and structure through a token and trigram index. A symbol definition
(`w`: "lichte Laufbreite") is compared by the quantity it stands for, and by its symbol.

| Stage | Evidence | Score |
|---|---|---|
| Lexical | normalised label equality | 1.0 label, 0.95 other names |
| Fuzzy | token and trigram Dice ≥ 0.72 | 0.85 × similarity |
| Compound head | the shorter name is the head of the longer (`Treppenraum` → `Raum`); not one letter before a derivational ending (`rung` in `Umwehrung`), not the words of a symbol's meaning | 0.72, suggests broad or narrow |
| Synonym / documentation | `@label`, `skos:altLabel`, documented names | 0.9 equal, 0.8 × similarity |
| Description | the term's name occurs in the definition (or the reverse), inflections through a prefix index; not as a mere part of a hyphenated compound (`Anlage` in `WC-Anlage`), and not inside a longer term the same document defines (`Maschine` in "unvollständige Maschinen"); an elliptic compound is read written out (`EG-/EU-Baumusterprüfung`) | 0.6–0.66 |
| Symbol | a symbol definition whose symbol the description introduces its quantity with ("Free distance g to …"): as written, a word of its own, in the first statement, not after a number, never a function word (`a`) | 0.62 |
| Meaning | the definition text and the description in the same language, compared without the names (weighted cosine over all words, at least three shared content words) | ≥ 0.25: 0.5 + 0.4 × similarity, related; ≥ 0.6: close |
| Genus, list | the definition opens with an ontology class ("Möbel, das …": broad) or only lists classes ("der Stuhl, der Hocker und die Bank": narrow) | 0.62 |
| Structural | named superclass, owning class, relation range, TF-IDF | +0.02 to +0.08, never alone above 0.6 |
| Semantic (optional) | a `SemanticScorer` blended 0.7 / 0.3 | off |

**What supports a name** (matcher 1.3). Two things with the same name can be different things, so an equal name is checked
against everything else that is known. It keeps its full score when at least one of these holds:

- the description and the definition share at least three content words beyond the names, compared per language. One is
  enough when the name itself has several words ("loan agreement"): one or two everyday words in common ("Person", "Einrichtung") are no
  sign that two things called "Leiter" or "Schalter" are the same;
- the description cites the provision the definition stands in ("§ 2 Abs. 5");
- the superclass, the owning class or a class joined by a property is named in the definition, or two or more classes of the
  ontology are named in both texts (this also works across languages, through the ontology's own labels);
- a neighbour of the class (superclass, subclass, sibling, joined class) is itself a term the document defines;
- at least ten classes, and at least half of all, bear names of terms the document defines: the ontology models this document.

Without any support the suggestion stays first, at no more than 0.85 of its score, with the warning `meaning_not_confirmed` or
`description_does_not_support_the_name`. The support is listed as evidence with the score 0.

**When the texts speak against a name.** If the description shares nothing with the definition while another term's description
fits clearly better (by 0.15), the name is a homonym: it falls to 0.6 × its score and to `relatedMatch`, stays visible, and the
better fitting term leads. A concept's own superclasses and properties resemble its definition by nature and are no rivals.
Descriptions are read per language, "Also called: …" / "Auch: …" as names. A name that ends with the term after an article or
preposition ("Datum der Ausleihe") is something of it: related, not narrower.

At least 0.55, at most five candidates, ties by TF-IDF closeness, then id; a relation property gives its evidence to its
range class. The score is a similarity, not a probability. **The matcher never suggests `skos:exactMatch`**: equal names
do not prove equal meaning, so only a reviewer with a comment can choose it. Warnings: alike scores, a property name
shared by several classes, ambiguous, uncertain, repeated or scoped definitions, terms too short for name matching
(a name of one or two letters that is no symbol definition), `another_term_fits_the_definition_better`,
`description_contradicts_definition` and `description_does_not_support_the_name` (about the first candidate), `same_name_has_another_meaning` (an equal name was ranked
lower), `meaning_not_confirmed`, and `names_differ_in_their_ending` (names equal but for a final "-er" may be a person and a thing:
"Verbraucher" and "Verbrauch"). Matcher 1.2.0 (12 December 2026) added the symbol,
longer-term, elliptic-compound and derivational-ending rules after a comparison with independent expectations on three
documents.
The output is deterministic across processes (a test runs several hash seeds). Embeddings were measured on three
domains and gave no gain (section 12), so they stay off.

## 5. API

Under `/api/jobs/{job_id}/ontology-mapping`; none calls a model: `POST /ontology` (multipart `file`, `source`), `GET`
(review view), `POST /regenerate`, `POST /dismiss-update?at=` (the notice of the update made `at` was read, section 6; a later one stays), `POST /decisions`, `DELETE`, `GET /terms?q=`, `GET /history`, `GET /export.json`,
`GET /export.sssom.tsv?candidates=`, `GET /llm-context`.

Review rules: a reviewer name is required; accepting needs a relation, and a comment for `skos:exactMatch`, an uncertain
or ambiguous definition, or a manually chosen term; rejecting needs a reason; "no fitting term" is refused while the
definition has accepted mappings; a definition may have several accepted mappings. Each row has a `revision`: a decision
made on an outdated row is refused (409 `decision_conflict`), and one made on a page that was opened before the mapping was
updated is refused once (409 `definitions_changed`); the page then loads the current state.

The view also has `update` (section 6), per row `returned` (why the last update gave it back to the reviewer, or null) and
`languageGap` (`{"document": "de", "ontology": ["en"]}` when the ontology has no text in the document's language and no term
bears a defined name, else null). The extraction preview returns the same notice as `ontologyUpdate`.

## 6. Persistence and versions

Per job, `ontology_mapping/`: `ontologies/<sha256>.{source,json}` (current and previous version), `state.json` (commit
point, written last; a failed upload leaves the previous mapping in force), `events.jsonl` (append-only; a line cut off
by a crash is skipped). Files are replaced atomically; no database table. Every decision stores the fingerprint of its
ontology term and of the definition. A new ontology version keeps a decision if its term is unchanged (`carriedFrom`);
otherwise it is dropped and logged. A decision **applies** only while its ontology version, term and definition are
unchanged. The mapping set id is `urn:odos:mapping-set:<job>:<first 16 hex of the ontology sha256>`.

**Keeping it up to date.** `refresh.up_to_date` runs before anything reads the mapping: opening it, exporting it, deciding, the
extraction preview, starting an extraction and the alignment. It brings the definitions up to date and, when the legal text, the
extractor version or the matcher version changed, matches again, once. The stored ontology file is read again as well, so an
existing document gets what a new upload would give. No page has to be opened for it. Then:

- a person's decision stays. It keeps applying when only the extraction changed and the definition is the same one (same legal
  text, same place, one form of the text contains the other). If the definition or the ontology term has changed, the decision is
  kept but not used, and the row waits for a person again;
- a rejected or reset suggestion is not accepted automatically again, also not when a new version of the ontology changed its term;
- an automatic mapping is judged again by the current rules and withdrawn when it no longer meets them;
- everything that is not used any more is listed in `update.attention` (term, ontology term, reason) and logged. The list is shown on
  the mapping page and in the extraction preview until each entry is decided or the notice is dismissed. A new ontology version adds
  to it what it could not keep, including "no fitting term" (the new version may have one).

An update that is interrupted (a restart, a failed extraction) is completed by the next request: the definitions the decisions were
made on are kept in `definitions.earlier.json` until `state.json` is written.

If the definitions cannot be brought up to date, the extraction runs without mappings and the preview says so.

## 7. Mapping contract and exports

Direction: subject = legal term, object = ontology term; `skos:broadMatch` means the ontology term is broader.

| Relation | Ontology term compared with the legal term |
|---|---|
| `skos:exactMatch` | the same (reviewer only) |
| `skos:narrowMatch` | narrower |
| `skos:broadMatch` | broader |
| `skos:closeMatch`, `skos:relatedMatch` | similar, associated |

**SSSOM TSV 1.0** (`export.sssom.tsv`): metadata block (`curie_map`, `mapping_set_id`, content-hash version, tool,
sources, license) and one row per mapping. `mapping_justification` says who established it: a person who chose the term or
changed the relation (`semapv:ManualMappingCuration`), a person who approved or rejected a suggestion as it was
(`semapv:MappingReview`), or the matcher alone (`semapv:LexicalMatching`; no `reviewer_label`, and the comment says that nobody
reviewed it). A definition that governs only a part of the document says so in the comment. Rows: accepted, rejected (`predicate_modifier: Not`), "no fitting term" (`sssom:NoTermFound`, `skos:relatedMatch`), and, only with
`candidates=true`, pending candidates (`semapv:LexicalSimilarityThresholdMatching` or `…CompositeMatching`). No row for a
decision that no longer applies; `confidence` is never written. `sssom.validate` checks every export; it was also
accepted by sssom-py 0.4 (not a dependency). **JSON export** (`odos-ontology-mapping` 1.0): the review view plus
history, keeping the legal citation and scope, uncertainty, comments, the reasons a decision no longer applies and the
ontology versions.

## 8. Rule extraction

`llm_context.load` uses the mappings only while the stored definitions are current (section 6 sees to that), and only **accepted decisions that
still apply**. For each request, a definition's mappings are included when the target defines the term, or uses it and the
definition is the one that applies there, and they fit their own budget (`ONTOLOGY_CONTEXT_TOKEN_BUDGET` = 2,000 tokens); the
legal context is never displaced, and a request that no longer fits is rebuilt without them. Which definition applies is
decided once, with the definitions of the request ([bedrock-rule-extraction.md](bedrock-rule-extraction.md), *Definitions of a
part*): a mapping of a definition that a narrower part replaces, or of a term that is only part of a longer one ("Abdeckung" in
"bewegliche Abdeckung"), is not sent. A match nobody has reviewed is sent with `"confirmed": false`, and the system note calls
it a hint for a name and never knowledge about the term. A term counts as used in any
inflection; a formula symbol only as written and as a word of its own ("die Steigung h muss", not "H", "hat", "24 h" or
"a)"), and one that reads like a function word (`a`) only next to an operator. An entry carries the definition
id, term, citation, scope, uncertainty, and per mapping the relation, CURIE, kind, label, owner, parents and range, but not
the text of the definition: what a term means is said by the definitions of the request.
**Ontology descriptions are never sent** (35 of 341 described terms in three fixture ontologies carry thresholds, duties or
citations). The system note says the mappings are not legal text and `concept` must not be written. Without an ontology,
requests and system prompt are byte-for-byte those of a run without the feature (tested).

After the run `annotate` sets Rule JSON 3.0 `concept` only when: a reviewer accepted the definition's only
`skos:exactMatch`; the definition applies to the whole document and has no uncertainty about meaning or scope; a
`definition` rule citing the definition's element names the term; no other definition claims the name with another
concept; and the term's kind fits the declaration (class or concept → entity; property or enum → fact). The mappings are read
again for this step: one withdrawn while the requests ran sets no `concept`. A `concept` the
model wrote, or one no current mapping confirms, is removed. `_generation.ontologyMapping` records the mapping set
(`mappingSetId`), the concepts attached, not attached and removed, and the mappings per request.

## 9. Alignment contract: `odos-rule-alignment` 0.2

`align(rules, entries, ontology, decisions, *, mapping_set_id)` is pure (no model, network, randomness or write): the
reviewed mappings an entity or fact of an extracted rule set can reuse. `entries` come from
`llm_context.applicable_entries` (accepted decisions that apply). A rule set without `document.id`, or a
`mapping_set_id` of the `urn:odos:mapping-set:` scheme that belongs to another ontology file, raises
`RuleSetIdentityError`.

| Field | Meaning |
|---|---|
| `format`, `version` | `odos-rule-alignment`, `0.2` (0.2 adds `ruleSet` and `mappingSetId` to 0.1; a reader refuses another format or major version) |
| `ontology` | `id`, `version`, `sha256` of the ontology file the reviewer decided on |
| `ruleSet` | `document` = the rule set's `document.id`; `sha256` = SHA-256 of the rule set exactly as given, canonical JSON (below) |
| `mappingSetId` | the mapping set of the decisions; omitted when not given |
| `entities.<n>` | `definitions[]`, `reuse` `{termId, reuse, relation}` or `null`, `conflicts[]`, `sharedWith` |
| `facts.<n>` | `definitions[]` and `readByRules`; a mapping carries `path` only for a reusable property of the entity's class |
| `summary` | counts |

A definition record: `definitionId`, `term`, `citation`, `elementId`, `scope` (`kind`, `governsElementId`), `link`
(`same name` or `definition rule <id>`), `mappings[]`. A mapping: `relation`, `termId`, `curie`, `kind`, `label`, `reuse`,
`why` (hints), `path` (facts) and `review` (`reviewer`, `decidedAt`, `ontologySha256`, `objectFingerprint`,
`definitionFingerprint`, `carriedFrom`), kept exactly as decided.

**Applicability.** `skos:exactMatch` to a class or concept → `equivalent`: the class may be the entity's class set.
`skos:narrowMatch` → `subset`: only the class's objects may be evaluated; other kinds of the entity are **not covered**,
and it is never shown as the whole extension, never fully mapped, never a `concept`. Broad, close and related matches,
properties and enumerations, definitions that govern only part of the document and uncertain definitions are `hint`s,
never bindings. A fact's `path` is a hint for the property step; type, unit, value table and path checks stay with the
generator. Entities with a conflict (`several_terms`, `concept_disagrees`, `hierarchy`) have no anchor; entities sharing a
class (`sharedWith`) pass only when a person declares the class shared. Anchors are valid for the rule set of the document
they were made for, not for another document or a merge of several.

**Identity** (the conventions of the consumer, `validation/shared/anchors.py` of the RUML work, and of the approved
export):
- `ruleSet.sha256` = `hashlib.sha256(json.dumps(rules, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()`,
  over the whole rule set, `_generation` included. Align the exact document the consumer receives (for approved rules:
  the export, whose identity is `X-ODOS-Rules-SHA256`); another export is another rule set and makes an older alignment
  `stale`.
- The consumer compares `mappingSetId` with `_generation.ontologyMapping.mappingSetId`. A different set keeps anchors
  `proposed` with a warning: a newer ontology upload legitimately changes it.
- The consumer confirms an anchor only when the twin schema file is byte-identical to the reviewed ontology
  (`ontology.sha256`), the alignment names this rule set, and the review is complete and made on this ontology.
  Otherwise the classes are preselected and stay proposed; a different ontology file blocks them.

## 10. Integration (built on `integration/semantic-validation`, 12 December 2026)

1. **Approved export.** RUML and the twin mapping read a document's approved rules through `rule_reviews.approved_export`.
   A partial export is used only with `acknowledgeExclusions`, the `planSha256` a person confirmed on the RUML panel
   (422 `approved_export_partial` with the `exportPlan` without it; 409 `export_plan_changed` for an outdated plan). It
   is never acknowledged automatically. The export's identity (`exportSha256`) and its `coverage` go into the proposal's
   `inputs.ruleSource` and into a run's `inputs.ruleSource`. A run of a partial export carries `coverageNote`, which
   names the accepted rules that were left out and not validated.
2. **Alignment in process, from the exact snapshot.** `rule_alignment.alignment_for(directory, rules)` aligns the
   parsed rule set the twin mapping reads, with the state's `mappingSetId`. It returns None without an ontology, so the
   workflow without one is unchanged. The twin-mapping router calls it for `rulesJobId`, and an uploaded `alignment`
   wins. `configuration.anchors.source` is `document` or `upload`.
3. **Endpoint** `GET …/ontology-mapping/rule-alignment?ruleSet=approved|draft[&acknowledgeExclusions=]` (inspection).
   It returns the alignment and `X-ODOS-Rules-SHA256`. Errors: 404 without an ontology, the export plan's 422/409, and
   422 when the rules have no `document.id`.
4. **`useJobOntology=true`** (proposals) uses the job's stored ontology file as the twin schema, only for a TerminusDB
   schema (otherwise 422 `job_ontology_incompatible`, 404 `no_ontology`). It cannot be combined with a `twinSchema`
   file. The same bytes verify the anchors, so the ontology is uploaded once.
5. **Anchors preselect, never confirm.** A verified anchor sets the entity's classes, `predicate_id` and
   `mapping_justification`. The entry stays `proposed`, the ontology review is kept in `reviews` and
   `provenance.anchors`, and the UI shows its source and "your confirmation is required". `parse_mapping` refuses an
   entry confirmed by an `odos-rule-alignment` review. A run lists an entity in `anchoredEntities` only after a person
   confirmed it (`confirmedBy`, `confirmedOn`).
6. **Tests** are in process (`test_rule_alignment_identity.py`, `tests/validation/test_semantic_validation_integration.py`).
   `twin_entity_classes` was removed: it duplicated the consumer's class carving.
7. **SHACL** is unchanged; it does not read alignments or twin mappings.

## 11. Limitations

- Only the formats of section 2, tested with the files named in the tests.
- Matching compares names and the words of definitions and descriptions; two texts that say the same in other words are not
  recognised. German and English only. Decisions are per document. In an ontology without descriptions an equal name mostly waits
  for a person, unless its structure or its other terms support it.
- Only defined terms are mapped. Entities and facts without a definition are bound by the twin-mapping step.
- **An ontology in another language only is not matched.** A German document finds nothing in an English-only ontology ("Maschine" and
  a description that says "machine"). The only dictionary ODOS has are the labels of the ontology itself, so an ontology with
  labels in both languages works also when its descriptions are in one. Nothing is guessed: the page says which languages do not
  meet (`languageGap`), and terms are chosen with the search. Two multilingual embedding models were measured without a gain
  (section 12). Equal scores are common where several
  descriptions use the same word; the reviewer chooses.
- A request carries no twin structure for a mapped term: not whether a property holds one value or several, not the
  relations that lead to a mapped class, not the values of an enum. A definitions clause that maps more terms than the
  budget holds loses the last ones in that request (they are still sent where the terms are used).
- Semantic coverage is not executable coverage: for the school twin, 81 of 123 needed facts are not recorded by the twin
  at all, 10 are judgements, 21 need derived readings and 11 are direct (RUML hand classification).
- No benchmark shows that the mappings improve rule quality; the real-model run only shows they reach the right requests
  and leave the rules valid (about +4% tokens). The A/B/C experiment's differences are as large as the repeats' (small
  sample, simulated reviewer).
- The compound-head rule (last word is the head) suits German and English; elsewhere the suggested broad/narrow relation
  can be reversed. A TerminusDB property `concept` is `<schema><Class>/<property>`, not an IRI TerminusDB defines.
- One worker process; several would need a file lock (the revision check still refuses outdated decisions).

## 12. Key results

**Matcher** (offline; measured with the archived harness against curated expected mappings written before tuning and then
held out; the school row is the 50 definitions ODOS extracts from the MBO against the school ontology, the other two are
invented. The tests keep the floors on three invented domains):

| Domain | P@1 | R@1 | R@5 | Coverage | False suggestions |
|---|---|---|---|---|---|
| School (50 MBO definitions, 12 expected) | 0.73 | 0.67 | 0.75 | 0.22 | 1 |
| Robot (18 invented, 14 expected) | 0.79 | 0.79 | 0.86 | 0.78 | 1 |
| Equipment (17 invented, 14 expected) | 0.87 | 0.93 | 0.93 | 0.88 | 1 |

**Matcher 1.3.3** (22 December 2026; five documents, an invented plant ontology with deliberate homonyms and the audit's
blind expectations). On the 40 expected terms that both versions extract, develop → now: right term first 15 → 24, with the right
relation 10 → 18, no candidate 21 → 14, none worse. Suggestions where none exists 4 → 4 of 49. The thresholds were chosen with the
five documents in view, so those figures are not blind.

Automatic acceptance (correct / wrong), and the right term in first place:

| Set | Automatic, develop | Automatic, now | First, develop | First, now |
|---|---|---|---|---|
| Five documents | 3 / 2 | 3 / 0 | 15 of 40 | 28 of 45 |
| Four aligned domains | 95 / 0 | 93 / 0 | 117 of 119 | 117 of 119 |
| New domains, sets 1 and 2 (seen) | 17 / 9 | 8 / 0 | 31 of 72 | 58 of 119 |
| **New domains, set 3 (blind, run once)** | **9 / 5** | **6 / 0** | **14 of 44** | **24 of 64** |

The blind row is matcher 1.3.2, frozen before the set was opened. Afterwards 1.3.3 asks for three shared words instead of two,
recognises the language of short German texts ("in" is a word of both languages) and gives the same automatic result there; it has no
independent figure of its own.
The number of terms differs because more definitions are found. **The price of no wrong automatic mapping:** twelve correct ones of
the new domains that develop accepted on the name alone now wait for a person, because their description is missing or uses quite
different words, which is what a homonym looks like. In set 3 the English-only ontology gives no candidate for 14 of 15 German
terms (section 11); develop had accepted a wrong one there. At most 0.1 s per document, 3 s for 8,000 classes and 70 definitions,
no model call.

The earlier frontend matcher scored 0.00 R@1 on school and equipment. School coverage cannot exceed about 0.24: 38 of the
50 definitions have no counterpart. Two multilingual embedding models gave no gain (one lowered equipment R@1 from 0.93
to 0.86; one added 3 to 37 false suggestions), so no model dependency was added.

**End-to-end run** (MBO PDF, school ontology, real review, Bedrock): 3 requests, 51,664 input and 20,692 output tokens
(about $0.47); 21 schema-valid candidate rules; one `concept` set (`aufenthaltsraum` → `OccupiedRoom`); no rule cites an
ontology term. Offline, the mappings add 3.9% tokens and leave the legal context unchanged.

**Ontology-aware extraction experiment** (12 paid runs, about $2.4): class outlines in the request gave no measurable gain
in executable rules, correct bindings or review workload and were removed. Reviewed definition mappings were the only
context with a consistent structural effect (the aggregate step appeared in 4 of 4 runs, 0 of 2 without; one clause, small
sample). Legal fidelity of an extraction varies from run to run in every variant.

**Anchors for the binding generator** (offline, lexical only): on MBO, reviewed anchors pre-confirmed 2 entities and moved
the expected fact reading to first place for 3 instead of 1 of 15 (5 instead of 2 of 20), with no wrong fact added and the
close, broad and uncertain mappings correctly withheld. The RUML consumer on the fictional FTS-1 set confirmed 5 entities
(entity decisions 12 → 8, executable coverage unchanged); a subset anchor narrowed `step` by design. With oracle anchors
(an upper bound) readable facts rose from 0–3 to 8–14 per case where the generator's entity step fails. One authentic
alignment, simulated reviewers: the mechanism is shown, not an expected gain.

## 13. Tests and archive

`backend/tests/ontology_mapping/`: parsers (formats, namespaces, refusals, cardinality), matching (quality floors per
domain, never exact, unmapped stay unmapped, determinism, warnings, tie-breaks; what a description supports, homonyms, languages),
refresh (documents of earlier versions, interrupted updates, the notice, decisions that must survive), API (review workflow, validation,
persistence, versions, concurrency, exports and SSSOM round trip, damaged state), extraction (no-ontology regression,
requests, `concept` rules), alignment (reuse rules, conflicts, facts) and alignment identity (golden hashes of the
consumer's canonical form, determinism, refusals, review provenance, and, when the RUML worktree is present, the real
consumer confirming authentic producer output). Frontend: `definitionExtraction.test.tsx`, `ontologyMapping.test.ts`,
`workflowNavigation.test.tsx`.

Archived locally, outside the repository: `~/Documents/FAU/ODOS-Ontology-Mapping-Cleanup-Archive-2026-12-11` (the
original documents, tests, research scripts and `evaluation.py` at commit 7655da4, and a git bundle of the seven commits)
and `~/Documents/FAU/ODOS-Ontology-Structure-Context-ABC-2026-12-11` (the A/B/C experiment harness, runs and metrics;
MBO runs hold partner text and are never committed).


## 14. Why an automatic mapping is never an exact match

`skos:exactMatch` is the one relation that changes what the rest of the pipeline does: an accepted, unique, whole-document
exact match becomes the Rule JSON `concept` (an identifier that a twin binding may read as "this entity is this ontology
term"), and `align` reuses it as `equivalent`. Equal names do not prove equal meaning or scope (a legal term defined for
one regulation, an ontology class with another extension), and a wrong identifier is silently inherited by every rule and
binding. So the matcher suggests at most `closeMatch` even for a label equal to the term, and the automatic decision keeps
that relation: the extraction still receives it as background (`reuse: hint`), but writes no `concept`. This is a policy of
the consumers' contract, not a technical limit: a person upgrades with the relation selector and Approve (one click more).
The rule was checked against hand-made expectations for four domains (MBO, EU 2014/30, EU 2014/68, the fictional standard): no automatic false positive, and every other expected term led its candidate list. The benchmark data are kept outside the repository.
