# Ontology alignment beyond legal definitions

Status: investigation and prototype on `feature/semantic-ontology-mapping` (11 December 2026), not merged. Sections
1–11 are offline analysis, prototypes and one removed feature. Section 12 is a bounded paid A/B/C experiment: 12 runs,
about $2.40–2.60. The handover to the RUML generator is [ontology-anchor-handover.md](ontology-anchor-handover.md).

The question: today ODOS maps only the terms a document defines (Definitions JSON) to an ontology, before rule
extraction ([ontology-mapping.md](ontology-mapping.md)). The extraction model then declares many more entities, facts
and relations in Rule JSON 3.0. Should ODOS also align those, and if so, where and how?

**Answer in short.**

- Keep the definition mapping as the only reviewed *semantic* layer.
- Do not add a concept extraction before rule extraction.
- Do not build a second matcher for the extracted vocabulary. The executable binding generator of the RUML work
  (`odos.validation.twin_mapping`, contract `odos-twin-mapping` 0.1) already proposes the bindings of extracted
  entities and facts. It does this better than the definition matcher can, because it checks types, units, paths and
  instance data.
- What was missing is the bridge. A reviewed definition mapping should carry over to the Rule JSON entity named after
  the defined term, so that nobody reviews it twice. That bridge is `ontology_mapping/rule_alignment.py` (section 5).
- The measured gain is real but small (section 6). The large gaps lie elsewhere: data the twin does not record,
  derived readings, and cross-language entities.

## 1. How Rule JSON 3.0 represents the vocabulary

From `backend/schemas/rule-json/3.0/rule.schema.json` and the real outputs:

| Element | Representation | Example (real MBO extraction) |
|---|---|---|
| Entity | `entities.<name>`: `label`, optional `is` (the broader entity whose facts and rules it also has), `concept`, `src` | `aufenthaltsraum_dachraum {label: "Aufenthaltsraum im Dachraum", is: aufenthaltsraum}` |
| Fact | `facts.<entity>.<property>`: `label`, `type` (quantity, number, integer, boolean, text, enum, date, duration, collection, relation), `unit` (fixes the dimension), `values`, `items` (target entity of a relation or collection), `concept` | `aufenthaltsraum.lichte_raumhoehe {type: quantity, unit: m}` |
| Relationship | a fact of type `relation` (at most one object) or `collection`, with `items`. A fact name with three parts, `entity.relation.property`, follows a declared relation | `gebaeude.raeume {type: relation, items: raum}` |
| Aggregation | an operation with `over` (a collection or relation) and `as`: `all`, `any`, `none`, `count`, `sum`, `min`, `max` | (in the fictional fixtures: 0 to 8 per rule set) |
| Condition, constraint | `when`, `require`, `exceptions`, `means` over expressions: facts, literals, quantities, operations, lookups, cases, evidence, actions, judgements, `unresolved` | `r-47.1.1: require aufenthaltsraum.lichte_raumhoehe >= 2.4 m, unless aufenthaltsraum.in_wohngebaeude_gk_1_oder_2` |
| Definition rule | `type: definition`, `defines` (an entity or a fact), `means` | `d-2-1-bauliche-anlage defines bauliche_anlage means (aus_bauprodukten_hergestellt and (mit_erdboden_verbunden or …))` |
| `concept` | on entities and facts: "Reserved for a later ontology mapping (an IRI or code). Not interpreted." | set only for reviewed exact matches (ontology-mapping.md §7) |

Rule JSON carries no binding to data, and it should not. Its vocabulary is chosen by the model in each run: the same
regulation gives `aufenthaltsraum.lichte_raumhoehe` in one run and other names in another. A mapping made before
extraction therefore cannot name the extracted facts.

What the real rule sets contain (`stats.py` in the local experiment folder):

| Rule set | Entities (`is` edges) | Facts | Fact types | Relation / collection facts | Facts read over a relation | Aggregates | Rules |
|---|---|---|---|---|---|---|---|
| MBO, E2E run (§ 2, § 47; Bedrock 11 Dec) | 32 (23) | 81 | 53 boolean, 15 quantity, 8 integer, 3 enum, 2 relation | 2 | 0 | 0 | 16 definition, 5 requirement |
| MBO, UAT run (§§ 33–47) | 41 (2) | 234 | 172 boolean, 34 quantity, 16 relation, 5 enum, 4 collection, 3 integer | 20 | 14 | 11 | 76 requirement, 5 definition, 1 derogation |
| Fictional equipment (FTS-1) | 12 (5) | 37 | 13 boolean, 12 quantity, 4 collection, 4 relation, 3 text, 1 enum | 8 | 0 | 8 | 25 |
| Fictional robot | 4 (0) | 10 | 4 date, 4 boolean, 1 collection, 1 quantity | 1 | 0 | 1 | 9 |
| Six fictional cross-language sets (electrical DE, pool ES, water EN/DE, records FR, rack IT, clinic NL) | 3–5 each | 11–19 each | mixed | 2–5 each | 0–7 each | 0–5 each | 9–15 each |

Booleans dominate the legal rule sets (172 of 234 facts in the UAT run). Many of them are legal qualifications
("ausreichend belüftbar", "in Wohngebäude der Gebäudeklassen 1 und 2") that no twin records.

## 2. What already exists

| Component | Where | What it does |
|---|---|---|
| Definition mapping (A) | `odos.ontology_mapping` | Defined term → ontology term, reviewed, SSSOM export, sent as context to extraction, `concept` for exact matches |
| Twin-mapping generator | `odos.validation.twin_mapping` (RUML work, separate worktree) | Rule set + twin (+ schema) → proposed bindings: entities → twin classes, facts → direct, relational or derived readings, behind deterministic gates for path, type, unit and cardinality; it separates missing data from a missing mapping |
| Binding contract `odos-twin-mapping` 0.1 | `odos.validation.ruml.mapping` | Engine-neutral. Per entity: classes. Per fact: `path` (with `^inverse` and `name[]` list steps), `unit`, `values`, `missing`, and `derive` (`present`, `exists`, `referencedBy`, `positive`, `count` / `sum` / `min` / `max` / `any` / `every` with `where` filters, `series`, `difference`, `nonEmpty`, `allOf`, `calendarSpan`), plus `sharedWith`, `byClass` and assumptions with a risk. A `mapping` block per entry uses SSSOM slot names, including `subject_concept` for the Rule JSON `concept`. Only `confirmed` entries decide anything |
| SHACL validation | `odos.validation.shacl` | Reads Rule JSON **2.0** and generates shapes with a model over twin patterns. It has no mapping contract and does not read either of the above |

So the executable side of approach C exists already. It is engine-neutral, and it is the place where paths, units,
filters and aggregations belong. A new binding abstraction would duplicate it.

## 3. Approaches compared

| | A. Definitions before extraction (current) | B. Concepts from Legal JSON / LLM input before extraction | C. Extracted entities and facts after extraction | D. A + C: reviewed definitions reused after extraction |
|---|---|---|---|---|
| What gets mapped | the defined terms (MBO: 50) | every term a new step extracts from the text | what the converted rules read (UAT: 19–26 entities, 123 facts) | A, plus the extracted entities named after reviewed terms |
| Reaches the extracted names | only through `concept` (exact match, definition rule present) | no: the model names entities per run, so a link step after extraction is still needed | yes | yes |
| Duplicates work | no | **yes**: extracting the terms of the text is what rule extraction does | no, if it is the binding generator; yes, if it is a second semantic matcher | no |
| Extra model calls and tokens | none (+3.9% tokens in the requests that use mappings) | a second pass over the text (UAT scope: about 88,000 input tokens), or a term extractor without a model, which is weak on German compounds | none | none |
| Determinism | full | not with a model | full (lexical; pinned model optional) | full |
| Review workload | one review per defined term | one per extracted concept, then again per binding | one per needed entity and fact | the reused entities need no review |
| Risk | low | ontology wording fed into extraction biases the legal reading (RUML UAT §11) | proposals only, gated | low; contradictions are reported |
| Executable value alone | none (semantics only) | none | the only path to bindings | anchors make the binding generator start from reviewed entities |

**B is rejected.** It extracts what rule extraction extracts anyway, and still needs C to reach the names the model
chose. In the UAT rule set only 8 of 41 entities and 13 of 234 facts correspond to a defined term. The other 80% are
ordinary nouns (Fenster, Aufzug, Umwehrung, Rauchabschnitt) that a concept step would have to find again.

## 4. Roles: SSSOM, semantic alignment, executable binding, RUML, SHACL

| Layer | Question it answers | Format | Status |
|---|---|---|---|
| Semantic alignment | Which ontology term means the same as, more or less than, or something related to this legal term? | SSSOM (subject = defined term; reviewed; negations; `sssom:NoTermFound`) | implemented (A) |
| Reuse after extraction | Which extracted entity is a defined term, and which reviewed mapping applies to it? | `rule_alignment.align` result. Expressible as SSSOM rows (Rule JSON entity → ontology term, `semapv:MappingChaining`) where the relation is unchanged | prototype (section 5) |
| Executable binding | How is a fact of an entity read from twin data? | `odos-twin-mapping` 0.1 | implemented on the RUML side |
| Engines | Evaluate the rules | RUML compiles the binding; a future SHACL compiler could read the same file | RUML yes, SHACL no (it reads Rule JSON 2.0) |

**What SSSOM can and cannot carry.**

- It can carry entity → class and fact → property pairs with a SKOS relation, provenance, review, negation and "no
  term found".
- It cannot carry:
  - paths over several relations, or inverse steps (`treppe.gebaeude` = `^flights`, `^stairwells`);
  - filters (`any` luminaire `where lighting_kind = safety`);
  - aggregations (`max` storey `floor_elevation_m` `where aufenthaltsraum_possible`);
  - unit conversions, value tables, or computations (the sum over windows of width × height).

  These need the binding contract. A separate binding model is therefore needed, and it exists already.

**`concept` is sufficient for what it is meant for:** an exact identifier of the same thing. It must stay exact-only.
A narrower match (`Gebäude` ⊐ `SchoolBuilding`) is sound for evaluation, but it is not identity. It belongs in the
binding's `mapping` block (`predicate_id: skos:narrowMatch`), not in `concept`. Rule JSON needs no new field.

**Does a twin that conforms to the ontology still need an ontology-to-twin mapping?**

- No separate *semantic* mapping is needed: the ontology class *is* the twin class.
- The *binding* is still needed: which class or classes realise an entity, and how each fact is read.
- One step is specific to conforming twins: an object carries exactly one type, so a class has to be expanded to the
  subclasses the twin instantiates. Aufenthaltsraum ≡ `OccupiedRoom` becomes Classroom, SpecialtyRoom, StaffRoom and
  AdministrationRoom. `twin_entity_classes` does this.

## 5. Prototype: `ontology_mapping/rule_alignment.py`

`align(rules, entries, ontology, decisions)` takes the rule set and the applicable reviewed mappings
(`llm_context.applicable_entries`, now a pure function that `llm_context.load` also uses). It returns, for each entity
and fact linked to a defined term:
- the definitions it is linked to, and how: by the same name, or through a definition rule citing the definition;
- each mapping with its reviewer;
- whether it can be reused.

`twin_entity_classes` turns the reusable ones into the class lists a binding needs.

The rules are those of the module docstring:

| Reviewed relation and term kind | Reuse for the entity | Why |
|---|---|---|
| `skos:exactMatch`, class or concept | `equivalent` | the class is the entity |
| `skos:narrowMatch`, class or concept | `subset` (relation stays narrowMatch) | every object of the class is one of the entity's, so its rules can be evaluated for them. Other kinds of the entity are not covered |
| `skos:broadMatch` | hint | a broader class also holds objects the legal term excludes (`notwendige Flure` → `Corridor`: only `necessary_corridor = true`) |
| close, related | hint | not the same thing (`Sonderbauten` → `declared_special_building`: a declaration, not the legal status) |
| a property or enum term for an entity | hint | it does not name objects |
| any relation for a fact | semantics only; a `path` only for a property of the entity's reused class or its ancestors | unit, value table and path are checked by the binding step against the twin |

Further behaviour:

- **Not reused:**
  - a definition that applies to a part of the document only;
  - a definition marked as uncertain (`scope_default`, `deeming`, `ambiguous`, …);
  - a rejected, pending, unmappable or outdated decision.
- **Contradictions withhold the reuse:**
  - several terms reached for one entity;
  - a `concept` that names another term;
  - an `is` edge that the ontology hierarchy does not confirm.
- **Reported as a warning:** two entities reusing one term. The binding contract needs `sharedWith` for that.
- **Entities named in a qualified way** (`aufenthaltsraum_dachraum`) are not linked. They are narrower and need a
  restriction.

Name linking is necessary in practice. The UAT extraction (§§ 33–47) contains no definition rule for
`aufenthaltsraum` or `gebaeude`, because § 2 was not part of the run. The strict attribution used for `concept`
therefore links nothing there. Legally, a defined term means the defined thing throughout the definition's scope, and
only document-wide definitions are linked by name.

The document (`odos-rule-alignment` 0.2) names the rule set it was computed for (`ruleSet.document`, `ruleSet.sha256`) and
the mapping set (`mappingSetId`), so that the consumer can confirm the reviewed anchors instead of only proposing them.
Conventions and refusals: [ontology-anchor-handover.md](ontology-anchor-handover.md), *Identity*.

Tests: `backend/tests/ontology_mapping/test_rule_alignment.py` (20, including one through the API with an accepted and a
rejected decision) and `test_rule_alignment_identity.py` (22: golden hashes of the consumer's canonical form, determinism,
refusals, and, when the RUML worktree is present, the real consumer confirming authentic output for the fictional FTS-1
rule set).

## 6. Measurements

All runs are offline, with no model call. Gold: the RUML session wrote gold mappings for eight fictional cases and two
MBO cases before its generator existed (`backend/tests/validation/twin_mapping`, and the local `mbo_gold.py` and
`uat2_gold.py`). The binding generator was a frozen copy of that worktree, made on 11 December 2026. Definition
decisions on the MBO data:
- **E2E job:** the real UI decisions (Aufenthaltsräume ≡ OccupiedRoom, Gebäude ⊐ SchoolBuilding, Sonderbauten related,
  Anlagen rejected).
- **UAT runs:** a simulated reviewer key, written from the ontology descriptions before the anchors were computed:
  - 9 accepted, of which 4 exact or narrower;
  - 1 rejected;
  - 2 marked as having no fitting term.

The scripts and the MBO material stay outside the repository.

**Entity alignment** (top-1 against the gold class sets; lexical only, no embedding model):

| Case | Gold entities | Binding generator: right / wrong / none | Definition matcher on entity labels: right / partly / wrong / none |
|---|---|---|---|
| Fictional equipment (FTS-1) | 11 | 11 / 0 / 0 | 9 / 1 / 1 / 0 |
| Fictional robot | 4 | 3 / 0 / 1 | 3 / 0 / 1 / 0 |
| Six fictional cross-language sets | 25 | 2 / 0 / 23 | 2 / 0 / 0 / 23 |
| MBO, 50 accepted UAT rules | 8 | 5 / 0 / 3 | 6 / 0 / 0 / 2 |
| MBO, all 82 UAT rules | 11 | 7 / 0 / 4 | 9 / 0 / 0 / 2 |

The two lexical methods find different entities on MBO. Neither works across languages: that needs the embedding
feature of the generator. Where the generator already succeeds, the definition matcher adds wrong suggestions.

**Reviewed definitions as anchors for the binding generator** (direct and derived gold facts; a "wrong" fact is a
proposal that contradicts the gold):

| Case | Variant | Entities right | Entities pre-confirmed (no review) | Facts: expected reading first | Among candidates | Wrong | Derived found |
|---|---|---|---|---|---|---|---|
| MBO, 50 rules | generator alone | 5 / 8 | 0 | 1 / 15 | 4 | 0 | 0 / 2 |
| | with anchors | 6 / 8 | 2 | **3 / 15** | 5 | 0 | 0 / 2 |
| MBO, 82 rules | generator alone | 7 / 11 | 0 | 2 / 20 | 10 | 0 | 0 / 9 |
| | with anchors | 8 / 11 | 2 | **5 / 20** | 11 | 0 | 0 / 9 |
| | anchors + matcher entities a reviewer confirmed | 9 / 11 | 9 | 5 / 20 | 9 | 0 | 0 / 9 |
| MBO, E2E job (5 requirements) | generator alone; with anchors | 1 / 1 | 0; 1 | 3 proposed (`clear_height_m`, `net_area_m2` twice), 6 unresolved, 2 unsupported | | | |

- The anchors reused were exactly the 2 to 3 reviewed exact or narrower mappings. Their precision was 100%, and no
  wrong fact was added.
- The anchors for Treppe, Treppenraum and Flur were withheld, correctly:
  - Treppe: a close match (a flight is part of a stair);
  - Flur: a broader match;
  - Treppenraum: the definition is marked uncertain (`scope_default`, validation ambiguous). Tolerating
    `scope_default` changes nothing.
- Reviewer workload: on the UAT run, the anchors remove 2 of 8 to 11 entity reviews, and 1 of 1 on the E2E job.

**Facts with structural context** (gold entity classes given to both; direct facts only):

| Case | Direct facts | Binding generator top-1 | Definition matcher, restricted to the entity's class and ancestors | The same without restriction |
|---|---|---|---|---|
| FTS-1 | 19 | 18 | 15 | 14 |
| Robot | 4 | 3 | 4 | 4 |
| Six cross-language sets | 61 | 50 | 3 | 3 |
| All ten cases | 92 | 76 | 25 | 24 |
| MBO (UAT, ideal entities) | 8 | 5 | 3 | 3 |

- Structural context helps the definition matcher only a little.
- It does turn an absurd suggestion into a plausible one: `fensterbruestung.hoehe` → `declared_high_rise` without
  context, `rough_opening_height_m` with it (expected: `sill_height_m`).
- The generator is far better at facts, because it also uses types, units, instance values and a small candidate set.
- A post-extraction fact matcher in `ontology_mapping` is therefore not justified.

**Where executable coverage is actually lost** (MBO / school twin, from the RUML hand classification of 123 needed
facts):
- 81 are not recorded by the twin at all;
- 10 are judgements;
- 21 are derivable but need derived readings (the generator found 0 of 9 in the UAT replay);
- 11 are direct.

Semantic mapping coverage is not executable coverage. Every definition mapping can be reviewed, and a rule can still
stay unknown because the twin lacks the data.

## 7. Simple and complex cases from the real artifacts

| Case | Rule JSON | Ontology / twin | Binding | Kind |
|---|---|---|---|---|
| Equivalent entity, subclasses instantiated | `aufenthaltsraum` | `OccupiedRoom` (abstract in the twin) → 4 room classes | classes [4] | reused from the definition review |
| Narrower class | `gebaeude` | `SchoolBuilding` | classes [SchoolBuilding], `narrowMatch` | reused; covers school buildings only |
| Inherited property | `aufenthaltsraum.lichte_raumhoehe` (m) | `Room/clear_height_m` (decimal, unit from the suffix) | `path: [clear_height_m]` | direct |
| Same unit, other meaning | `aufenthaltsraum.flaeche_mit_mindesthoehe_2_20` (m²) | `net_area_m2` exists | none: the reviewer rejected it | plausible but wrong |
| Another dimension | `aufenthaltsraum.fenster_rohbaumass` (m²) | `Window.rough_opening_width_m` × `height_m` per window, summed over `Room.windows` | not expressible (product per item) | unsupported |
| Several hops, opposite direction | `treppe.gebaeude` | `StairwellBase.flights`, `SchoolBuilding.stairwells` | `path: [^flights, ^stairwells]` | relational |
| Aggregation with a filter | `gebaeude.hoehe` | `SchoolBuilding.storeys[]`, `floor_elevation_m`, `aufenthaltsraum_possible` | `max` over storeys `where aufenthaltsraum_possible` | derived; not found automatically |
| Filter on items | `treppenraum.hat_sicherheitsbeleuchtung` | `luminaires[]`, `lighting_kind`, `operational` | `any` `item: operational` `where lighting_kind = safety` | derived |
| Another abstraction level | `treppe` ("Notwendige Treppe") | `StairFlight` (one flight) | classes [StairFlight]; a stair with several flights is read per flight | close match: reviewer decides |
| Broader class needing a restriction | `flur` ("Notwendiger Flur") | `Corridor` + `necessary_corridor` | sound only where the rules themselves test `flur.ist_notwendig`; the contract has no class filter | broad match: never automatic |
| Declaration, not legal status | `anlage.ist_sonderbau` | `SchoolBuilding.classification` → `LegalClassification.declared_special_building` | a declared value for a legal qualification | related: never promoted |
| Two entities, one class | `aufzug`, `fahrkoerb` | `Lift` | `sharedWith` needed; the contract refuses it otherwise | contract limit |
| Fact on a broader class than the property | `raum.bestimmt_fuer_personen` | `OccupiedRoom/planned_occupancy` (subclass only) | partial: undefined for other rooms | domain mismatch |
| No valid mapping | `gebaeude.klasse` (Gebäudeklasse 1–5) | none | `unmapped: not_in_twin` | missing data, not a missing mapping |

## 8. Proposed end-to-end architecture

```
Legal JSON ──► Definitions JSON ──► (A) definition → ontology suggestions ──► review ──► SSSOM (semantic layer)
                                                                                 │
                        reviewed mappings as context (names only, never legal) ──┤
                                                                                 ▼
Legal JSON ──► rule extraction (LLM, unchanged) ──► Rule JSON 3.0 ── concept (exact only)
                                                          │
                                                          ▼
                     rule_alignment.align: entities named after reviewed terms
                     ─ equivalent / subset → anchored entity classes (no second review)
                     ─ everything else → hints with provenance; contradictions reported
                                                          │
                                                          ▼
              twin-mapping generator (RUML side): anchors as `entity_classes`, then
              facts: direct / relational / derived readings behind deterministic gates
                                                          │
                                                          ▼
                     review of the remaining bindings ──► odos-twin-mapping 0.1 (confirmed only)
                                                          │
                                         ┌────────────────┴────────────────┐
                                         ▼                                 ▼
                                RUML (compile, run)            SHACL (future: same file)
```

Responsibilities:

- `ontology_mapping` owns meaning: SSSOM and reviewed decisions.
- `twin_mapping` owns reading: paths, units, filters and aggregations.
- `rule_alignment` is the thin bridge between the two.
- The legal rule set never adapts to the ontology. Thresholds, conditions and obligations stay as extracted. A missing
  binding leaves a rule unknown; it never rewrites the rule.

## 9. Limitations and integration risks

- **Small measured gain.** The anchors help only where definitions exist and a reviewer has accepted exact or narrower
  mappings. On the MBO the gain is 2 entities and 2 to 3 facts. Fictional rule sets without definitions gain nothing.
- **Only one real ontology with MBO definitions.** The anchor experiment ran on one ontology and one regulation, with a
  simulated reviewer key for the UAT runs. It shows the mechanism, not a general effect size.
- **The integration is not built.**
  - The generator accepts `entity_classes` today, but treats them as chosen without provenance.
  - To keep the review record, the RUML side needs to accept anchors with their predicate (`exactMatch` /
    `narrowMatch`), `subject_concept` and a review reference.
  - Its planned provenance gate (generator doc §2 P3: confirmations only through its review API) would otherwise refuse
    them.
- **The anchor experiment depended on another session's moving code.** It read the RUML worktree and its fixtures,
  frozen on 11 December 2026. That code changes daily.
- **Definitions with an unresolved scope are not reused.** The MBO definitions outside § 2 are marked `scope_default`
  and ambiguous. That is deliberate, but it costs the Treppenraum anchor.
- **Name linking assumes document-wide definitions mean the same throughout.** A model that names an entity after a
  defined term but means something narrower would be linked wrongly. The rule hierarchy check and the reviewer see it;
  nothing else does.
- **Twin class names.** `twin_entity_classes` returns local names, which is the TerminusDB convention. Another twin
  format needs the matching identifier.
- **SHACL.** The SHACL path reads Rule JSON 2.0 and has no binding contract. Consuming the same bindings there needs a
  compiler that does not exist yet.

## 10. Recommendation

1. **Keep the definition mapping (A)** as the single reviewed semantic layer, unchanged.
2. **Do not implement B**, a concept mapping before extraction. It duplicates the extraction and cannot reach the
   extracted names.
3. **Do not build a second post-extraction semantic matcher.** Post-extraction alignment is the binding generator's
   job, and it measured better at facts.
4. **Combine A with C through the bridge (D, minimal).**
   - Merge `rule_alignment` (pure functions, no API or UI change, no model call).
   - Agree with the RUML side that its generator takes the anchors as pre-confirmed entities with their relation and
     review provenance. The contract is [ontology-anchor-handover.md](ontology-anchor-handover.md).
5. **Spend the larger effort where coverage is lost:**
   - derived readings in the generator (aggregates with filters; products per item in the contract);
   - cross-language entity matching (the embedding feature);
   - twin data requests for facts the twin does not record.

## 11. Ontology-aware extraction: class outlines in the request (tried, measured, removed)

Can the extraction model write entities, facts and relations that are easier to bind to the twin if it sees the
ontology structure around the reviewed mappings? A prototype added class outlines to the request. It was measured
offline and then in a paid A/B/C experiment (section 12), found to give no benefit, and **removed**. The code is not in
the repository (it is archived, see 12.8). This section keeps what it learned.

### 11.1 What the model receives (the state that stays)

Rebuilt offline from the real MBO job (scope § 2 and § 47) with the job's own planning code. The stored run reports keep
only the selection findings, not the request bodies.

| Information | Sent? | Where |
|---|---|---|
| Full ontology identifier (IRI) and CURIE of the mapped term | yes | `context.ontologyMappings[].mappings[].ontologyTerm.id`, `curie` |
| Label of the mapped term | yes | `label` |
| **Description of the mapped term** | **no** (since 11 December 2026, see 11.4) | – |
| Direct superclasses of a mapped class | yes, label and CURIE | `parents` |
| Owner (domain) and range of a mapped *property* | yes | `owner`, `range` |
| Properties, relations, subclasses of a mapped class | no | – |
| Datatypes of other properties, units | no; units exist only in property names (`clear_height_m`) | – |
| Cardinality | no (the parser keeps it, nothing sends it) | `OntologyTerm.cardinality` |
| Definition, citation, scope, uncertainty, the SKOS relation | yes | per entry; `SYSTEM_NOTE` explains the relations |

The system prompt adds `SYSTEM_NOTE` (about 250 tokens) when a request carries mappings. The model is told never to
write `concept`, and the runner removes any `concept` the model writes. Only `annotate` sets `concept`, for a reviewed
exact match.

### 11.2 What the prototype added

With `ODOS_ONTOLOGY_STRUCTURE_CONTEXT=1`, a request that carried a mapping also got `context.ontologyStructure`: one
outline per class reached by a reviewed `exactMatch` or `narrowMatch` of a definition without doubt. An outline held
the super- and subclasses, the own and inherited properties (name, datatype or value class, `many` / `optional`), the
properties that point to the class, and one step further the property names of the classes it points to. It had its own
1,500-token budget, no property descriptions, and a note in the system prompt (about 425 tokens) saying that it is not
law and may never add, drop or change a rule, fact or threshold.

### 11.3 Offline measurements

**Token overhead** (real MBO job, the pipeline's own estimator):

| Scope | A: no ontology | B: mappings | C: + outlines |
|---|---|---|---|
| § 2 and § 47 (3 requests) | 52,454 | 54,340 (+3.6%) | 56,689 (+8.1%) |
| §§ 33–47 (15 requests) | 262,756 | 269,638 (+2.6%) | 279,454 (+6.4%) |

**What the outlines would expose** (gold bindings of the RUML session): of 102 gold facts of eight fictional cases, with
every gold entity anchored (an upper bound), the outline showed the first property of 101 and every property of 84
(96 one step further). But the twin-mapping generator reads the whole schema after extraction anyway, and put the
expected property first for 76 of 92 direct facts (section 6). For properties, the outline duplicated the binding step.

**Which facts in the real outputs could have benefited?** One (`gebaeude.hoehe`: max over `storeys` of
`floor_elevation_m`). Five sat next to a plausible wrong property (`net_area_m2` beside a legal area "mit einer lichten
Höhe von mindestens 2,20 m"; `floor_elevation_m` beside a height measured from another reference point).

### 11.4 Ontology descriptions are not context (fixed)

Ontologies written for a regulation carry legal wording in their descriptions. A scan of the three fixture ontologies
found 35 of 341 described terms with thresholds, duties or citations:

| Ontology | Descriptions with legal wording | Example |
|---|---|---|
| school | 21 of 109 | "Schulgebäude (Sonderbau nach MBO § 2 Abs. 4 Nr. 13)" |
| robot | 10 of 114 | – |
| equipment | 4 of 118 | "above 480 mm (7.1.1)" |

`ontologyMappings` used to send the mapped term's description (cut at 240 characters). It no longer does: a description
would be a second source of normative wording, and the legal text must stay the only one. A regression test asserts
that no request contains a description and that its legal wording is absent.

### 11.5 Ontology identifiers in Rule JSON

- **`concept`** is an identifier that a reviewed exact match attached, and nothing else. A model proposal there would be
  read by consumers as a reviewed identity. The runner removes model-written concepts.
- **A separate suggestion artifact is not proposed.** The model would propose identifiers that then need validation
  against the ontology, the type, unit, path and cardinality gates, and a review. The twin-mapping generator does all
  of this deterministically after extraction.
- **Rule JSON needs no schema change.**

### 11.6 Outcome

The outline was cheap (+6–9% input over B) and deterministic, but the paid experiment (section 12) found no gain and one
lost threshold in a C run, so the code, the flag, the prompt note, the request field and their tests were removed on
11 December 2026. The parser keeps the cardinality (harmless, and useful to a binding step).

## 12. Controlled A/B/C extraction experiment (paid, 11 December 2026)

### 12.1 Set-up

- **Variants.**
  - A: no ontology.
  - B: the reviewed definition mappings, as in production.
  - C: B plus the class outlines of section 11 (`ODOS_ONTOLOGY_STRUCTURE_CONTEXT=1`; removed since).
- **Run path.** Every run is a fresh job created through the real API, in-process: the Legal JSON is injected in place
  of a PDF, then for B and C the ontology is uploaded and the decisions are posted. Every variant uses the same Legal
  JSON, scope, chunking, model (`eu.anthropic.claude-sonnet-4-6`, eu-central-1), model settings, prompt version and
  code. The variants differ only in the ontology context, which the run reports confirm per request.
- **Description fix first.** Before the runs, the mapped terms' ontology descriptions were removed from
  `ontologyMappings`: 35 of 341 described terms in the fixture ontologies carry legal thresholds or citations.
- **Cases.**
  - *MBO / school twin:* § 2 Abs. 3, 5 and 6, and § 47 (2 requests). The reviewed decisions are the simulated reviewer
    key of the earlier study, written before any run: 11 accepted (3 exact, 2 narrower, 1 close, 1 broader, 4 related)
    and 1 rejected. C outlined `SchoolBuilding`, `OccupiedRoom` and `Storey`.
  - *Fictional technical standard FTS-1 / equipment twin:* clauses 5 and 7 (2 requests). Clause 3, the
    definitions, was dropped from the scope to stay inside the budget; its terms still reach B and C through the
    mappings. The reviewed decisions come from a simulated reviewer who read the definitions and the ontology descriptions
    before any run:
    - Modelltreppe ≡ `ModelStair`, Modell-Stufenleiter ≡ `ModelLadder`, Umwehrung ≡ `Guardrail`;
    - Lichte Laufbreite ⊐ `ModelStair/clear_width_mm`;
    - lokale Standfläche related to `standing_surface_elevation_mm`;
    - alpha rejected.
- **Repeats.** Two runs per variant and case, interleaved A, B, C, so the model's own variation can be measured.
- **Evaluation.**
  - *Key.* Written from the legal text before any output was read: 9 MBO requirement groups and 12 FTS-1
    requirements, each with its thresholds and the correct twin binding of its key fact.
  - *Matching.* Rules are matched to requirements by cited element and threshold, not by generated names.
  - *Bindings.* The frozen copy of the RUML twin-mapping generator (11 December 2026) ran on every output with the same
    anchors (`rule_alignment` with the case's reviewed decisions), so the binding step is identical across variants.

### 12.2 Volume and cost

Mean tokens per run (input / output), all 12 runs, as reported by Bedrock:

| Case | A | B | C | C over B (input) |
|---|---|---|---|---|
| MBO | 27,425 / 9,292 | 28,830 / 9,308 | 31,380 / 9,958 | +8.8% |
| FTS-1 | 22,246 / 6,079 | 23,369 / 6,116 | 24,743 / 6,163 | +5.9% |

- **Totals.** 315,988 input and 93,834 output tokens.
- **Cost.** $2.36 at Sonnet 4.6 first-party list prices ($3 / $15 per million). The budget was guarded at a
  conservative $3.30 / $16.50 per million, which gives $2.59. Bedrock bills separately and its invoice was not read.
- **Output length.** It varies more between repeats of one variant (MBO A: 8,376 vs 10,208) than between variants.

### 12.3 Legal fidelity

These checks came out the same for every variant:

| Check (12 artifacts) | A | B | C |
|---|---|---|---|
| Rule JSON 3.0 schema errors | 0 | 0 | 0 |
| Numbers in rules that are not in the legal text (hallucinated thresholds) | 0 | 0 | 0 |
| Rules without provenance, or citing outside the scope (other than the secondary `definition` citation of FTS-1 3.4) | 0 | 0 | 0 |
| Ontology identifiers or ontology names in model-authored content (leakage) | 0 | 0 | 0 |
| Requirement groups (MBO 9, FTS-1 12) cited by at least one rule; a missing threshold or clause is counted in the next table | all | all | all |

The substantive errors, found by reading every rule against the key:

| Run | Error | Kind |
|---|---|---|
| MBO A-1 | Gebäudeklassen 1–5 (7 m / 13 m / 400 m² / two units) not extracted at all | missing requirement group |
| MBO B-2 | GK 1a and GK 2 missing (the runner rejected 2 model declarations as invalid Rule JSON); GK 5 encoded as `true` instead of "sonstige" | missing requirements, changed condition |
| MBO C-2 | § 47 Abs. 1 Satz 2: the 2.20 m threshold is gone; the rule sums room parts above 1.50 m instead | changed threshold, misread exclusion |
| FTS-1 B-1 | 7.1.1: the condition "zugängliche Kante" is dropped | missing condition |
| FTS-1 B-2 | 5.1.3: the 760 mm derogation is replaced by a restatement of the angle limits | missing derogation |
| FTS-1 C-1 | 5.1.1: the table lookup lists T1 and T2 only, T3 is missing | incomplete condition |

- **Totals.** A 1, B 3, C 2 errors.
- **Spread.** Every variant has a clean run and a faulty run, and no error repeats within a variant. The errors are
  run-to-run variation of the model, not an effect of the context.
- **Where the threshold sits.** In 4 of 6 MBO runs (A-2, B-1, B-2, C-1) the 2.20 m of § 47 Abs. 1 Satz 2 appears only
  in a fact label ("Fläche mit lichter Raumhöhe von mindestens 2,20 m"), not as a literal. That is legally faithful
  but not checkable as a threshold. It is independent of the variant.

### 12.4 Structure of the extraction

| Observation | A | B | C |
|---|---|---|---|
| FTS-1 5.2.3 (max − min riser): aggregate over the steps, instead of opaque `max_steigung` / `min_steigung` facts | 0/2 | 2/2 | 2/2 |
| FTS-1 7.2.2 (largest opening, all openings): quantified over `umwehrung.oeffnungen` | 1/2 | 1/2 | 2/2 |
| FTS-1 7.2.1 H_G as the difference of top edge and local standing surface | 0/2 | 0/2 | 0/2 |
| MBO Höhe as max over storeys where an Aufenthaltsraum is possible | 0/2 | 0/2 | 1/2 |
| Rules flagged with validation issues by the run | 1 | 4 | 5 |

- **The only structural gain shared by B and C is the steps aggregate.** It comes with the reviewed definition
  mappings: Modelltreppe anchored, not the outline.
- **C's own gains are single runs.** Openings and Höhe each appear in one more run than B, which is inside the
  variation measured for every variant.
- **The case the outline was built for did not change.** Neither variant derives H_G from the two elevations the
  outline lists.

### 12.5 Downstream: frozen RUML twin-mapping generator

The same generator and the same anchors were used for every run. Bindings were judged by hand against the FTS-1 gold
mapping (`fts1-twin03.mapping.json`) and the school twin.

| Run | Correct entity classes | Wrong entity classes | Correct direct facts | Correct relationships | Wrong suggestions | Executable rules |
|---|---|---|---|---|---|---|
| FTS-1 A-1 | 4 | 2 | 6 | 0 | 2 | 4 / 14 |
| FTS-1 A-2 | 3 | 1 | 6 | 1 | 1 | 4 / 14 |
| FTS-1 B-1 | 3 | 1 | 7 | 1 | 1 | 6 / 14 |
| FTS-1 B-2 | 5 | 1 | 7 | 2 | 1 | 6 / 14 (one of them the faulty 5.1.3) |
| FTS-1 C-1 | 4 | 1 | 6 | 1 | 1 | 5 / 14 |
| FTS-1 C-2 | 4 | 1 | 6 | 1 | 1 | 5 / 14 |
| MBO A-1 | 1 | 0 | 2 | 0 | 1 | 0 / 5 |
| MBO A-2 | 1 | 0 | 3 | 0 | 1 | 0 / 5 |
| MBO B-1 | 1 | 0 | 2 | 0 | 1 | 0 / 5 |
| MBO B-2 | 2 | 0 | 2 | 0 | 1 | 0 / 5 |
| MBO C-1 | 1 | 0 | 2 | 0 | 1 | 0 / 5 |
| MBO C-2 | 2 | 0 | 3 | 1 | 1 | 0 / 5 |

- **Correct bindings, every run.**
  - FTS-1: `clear_width_mm`, `pitch_angle_deg`, `rise_mm` / `tread_mm` on `StairStep`, `documented_access_control`
    and `single_person_marking`.
  - MBO: `clear_height_m` on the four `OccupiedRoom` classes and `net_area_m2`.
- **Same wrong suggestion in every run.**
  - FTS-1: *Plattformkante* is classed as `MaintenancePlatform`, not `PlatformEdge`, so the platform height is bound on
    the wrong entity.
  - MBO: "Netto-Raumfläche einschließlich verglaster Vorbauten und Loggien" is bound to `net_area_m2`, which has no
    loggias.
- **Executable rules.**
  - FTS-1: B's lead over A comes from the steps aggregate (5.2.3) and from `use_class` being proposed in both B runs.
    C has the aggregate but not `use_class`, so it lands between A and B.
  - MBO: no requirement is executable in any variant, because the residential and building-class exception of § 47
    cannot be bound to the school twin. That is a twin limitation, not an extraction one.
- **Review workload.** The generator's review items (proposed or ambiguous facts, plus unanchored entity classes) were
  A 3 / 4, B 3 / 3, C 3 / 5 for MBO and A 12 / 10, B 11 / 14, C 11 / 11 for FTS-1. There is no variant effect.

### 12.6 Decision (implemented 11 December 2026)

- **C does not demonstrably improve downstream mapping.**
  - Executable rules: C 5 against B 6 on FTS-1, and 0 against 0 on MBO.
  - Correct direct bindings: C 6 against B 7 on FTS-1.
  - Wrong suggestions and review workload are the same.
- **C does not measurably reduce legal fidelity either.** Its two errors are within the spread of A and B. But one of
  them (the lost 2.20 m) touches exactly the kind of threshold the guards were written for.
- **The experimental outline context was removed:** `structure_context.py`, the request and prompt wiring,
  `STRUCTURE_NOTE`, the env flag and their tests.
- **Kept:**
  - the description fix in `ontologyMappings` (a real legal-contamination guard);
  - the parser's cardinality (harmless, and useful to the binding step);
  - `rule_alignment.py` (sections 5–6);
  - the reviewed definition mappings (B). They are the only context with a consistent structural effect: the steps
    aggregate, in 4 of 4 runs.

### 12.7 Small-sample findings and general conclusions

| Finding | Strength | Basis |
|---|---|---|
| The outline gave no measurable gain in executable rules, correct bindings, wrong suggestions or review workload | **small sample** (2 repeats × 2 cases × 3 variants; 12 runs) | the differences between C and B (1 executable rule, 1 correct binding) are as large as those between repeats of one variant |
| Neither variant lost legal fidelity systematically | **small sample** | 1, 3 and 2 errors in 4 runs each; none repeated |
| Definition mapping (B) made the steps aggregate appear in 4 of 4 runs, A in 0 of 2 | **small sample, one rule** (FTS-1 5.2.3) | a single clause in a fictional standard |
| Legal fidelity of a Rule JSON run varies from run to run: every variant had a clean run and a faulty one | **general** (same pattern in every variant, MBO and FTS-1) | a reviewer has to read every rule whatever the context |
| Ontology descriptions can carry legal wording | **general** | 35 of 341 descriptions in three fixture ontologies; independent of the model |
| Reading properties from the schema is the binding step's job | **general** | the generator proposes the same bindings for A, B and C; the schema is read after extraction |
| The generator cannot bind the legal exceptions of § 47 to the school twin | twin limitation, not an extraction result | no residential-building or building-class data in the twin |

What the experiment does **not** show: whether outlines help with other models, other ontologies, much larger scopes, or
a reviewer who is not simulated. It does not show that the definition mapping improves legal fidelity either; its
measured effect is on structure only.

### 12.8 Reproduction

- **Kept in the repository:** `backend/scripts/compare_extraction_variants.py` (offline comparison of the rule sets of
  two variants: quantities and cited sentences per element, structure counts, ontology leakage). It decides nothing.
- **Archived locally (not in Git, because the MBO runs hold partner text):** the harness, the evaluation key, the
  evaluation scripts, the 12 runs with their reports, the metrics, and the removed outline code, in the author's folder
  `ODOS-Ontology-Structure-Context-ABC-2026-12-11`. Its README lists the order of the scripts.
- **Method in short.**
  1. A fresh job per run through the API, Legal JSON injected, the same scope, a one-call extraction.
  2. For B and C: upload the ontology, post the decisions of the simulated reviewer.
  3. The variant sets the ontology context. The recorded findings of each request confirm what was sent.
  4. Evaluate: schema validity, numbers that are not in the legal text, leakage, the key per requirement, the generator
     with identical anchors, executable rules.
- **Cost of a repetition.** About $2.4 at list price for the 12 runs (316k input and 94k output tokens).
