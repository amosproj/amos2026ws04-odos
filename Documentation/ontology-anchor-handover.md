# Handover: reviewed entity anchors for the twin-mapping generator

Status: contract and producer on `feature/semantic-ontology-mapping` (11 December 2026). The consumer, the
`odos-twin-mapping` generator (`odos.validation.twin_mapping`) of the RUML work, was only read, never modified. Nothing
below has been built on its side yet.

**What is handed over.** For each entity of an extracted Rule JSON 3.0 rule set, the ontology class that a reviewer
accepted for the legal definition of the same term, with the relation, where it applies, who reviewed it, and on which
ontology version. The generator may use it as the *starting point* of its entity step. It does not need to guess a
class the reviewer already chose.

**What is not handed over, and not built.** No concept extractor, no second fact matcher, no binding engine. Paths,
units, value tables, filters and aggregations stay with the generator, which checks them against the twin. Nothing in
the handover is a binding.

## 1. Producer

`odos.ontology_mapping.rule_alignment` is pure: no model call, no network, no randomness, no write.

```python
from odos.ontology_mapping import store
from odos.ontology_mapping.llm_context import load
from odos.ontology_mapping.model import Decision
from odos.ontology_mapping.rule_alignment import align, twin_entity_classes

context = load(job_dir)                      # applicable accepted mappings; None without an ontology
state, ontology = store.read(job_dir)
decisions = [Decision.model_validate(d) for d in state["decisions"]]
alignment = align(rules_json, context.entries, ontology, decisions)   # format "odos-rule-alignment" 0.1
classes = twin_entity_classes(alignment, ontology, instantiated=None)  # {entity: [twin class names]}
```

Only accepted decisions that still apply reach `align` (`llm_context.applicable_entries`): pending, rejected,
unmappable, outdated, and those whose definitions are no longer current are excluded before.

### The document

| Field | Meaning |
|---|---|
| `format`, `version` | `odos-rule-alignment`, `0.1`. A consumer refuses any other format and any other major version |
| `ontology` | `id`, `version`, `sha256` of the ontology file the reviewer decided on |
| `entities.<name>.definitions[]` | one record per legal definition that reaches the entity (below) |
| `entities.<name>.reuse` | `{termId, reuse, relation}` when the entity has exactly one reusable ontology class, else `null` |
| `entities.<name>.conflicts[]` | `several_terms`, `concept_disagrees` or `hierarchy`; with a conflict `reuse` is `null` |
| `entities.<name>.sharedWith` | other entities that reuse the same class |
| `facts.<name>` | the same records for facts; a `path` is present only for a reusable property of the entity's class |
| `summary` | counts |

A definition record: `definitionId`, `term`, `citation`, `elementId` (the legal element that defines it), `scope`
(`kind`, `governsElementId`), `link` (`"same name"` or `"definition rule <id>"`), and `mappings[]`.

A mapping record: `relation`, `termId` (the full IRI), `curie`, `kind`, `label`, `reuse`, `why` (only for a hint), `path`
(only for a fact), and `review`: `reviewer`, `decidedAt`, `ontologySha256`, `objectFingerprint`,
`definitionFingerprint`, and `carriedFrom` when the decision was carried over from an earlier ontology version.

Example (fictional standard FTS-1, a real run of the experiment in
[ontology-alignment-after-extraction.md](ontology-alignment-after-extraction.md) section 12):

```json
{"format": "odos-rule-alignment", "version": "0.1",
 "ontology": {"id": "https://example.invalid/odos/fixtures/fictional-technical-equipment/schema#",
              "version": "59cc1880a4ef", "sha256": "59cc1880a4ef5b92…"},
 "entities": {"modelltreppe": {
   "definitions": [{"definitionId": "def-6ed7b70273914440", "term": "Modelltreppe", "citation": "3 3.1",
                    "elementId": "doc/c-3/c-3_1", "scope": {"kind": "document", "governsElementId": null},
                    "link": "same name",
                    "mappings": [{"relation": "skos:exactMatch",
                                  "termId": "https://example.invalid/odos/fixtures/fictional-technical-equipment/schema#ModelStair",
                                  "curie": "fictional_technical_equipment:ModelStair", "kind": "class", "label": "Model stair",
                                  "reuse": "equivalent",
                                  "review": {"reviewer": "Simulated reviewer", "decidedAt": "2026-12-11T16:41:28+00:00",
                                             "ontologySha256": "59cc1880a4ef5b92…",
                                             "objectFingerprint": "ed43ae4ce579dfb7",
                                             "definitionFingerprint": "70f98032bb909c51"}}]}],
   "reuse": {"termId": "…#ModelStair", "reuse": "equivalent", "relation": "skos:exactMatch"}, "conflicts": []}}}
```

`twin_entity_classes` turns each reusable class into the class list the generator takes today: the class and its
subclasses (an object has exactly one type), minus the subtrees that another entity reuses more specifically, and kept to
the classes the twin instantiates when `instantiated` is given. For the example: `{"modelltreppe": ["ModelStair"],
"umwehrung": ["Guardrail"]}`. The names are TerminusDB class names (local names).

## 2. The meaning the consumer must keep

**Direction.** A mapping runs from the *legal definition's term* (the subject) to the *ontology term* (the object), as in
the SSSOM export. The relation is read from the subject:

| `relation` | The ontology class is, compared with the legal term | `reuse` |
|---|---|---|
| `skos:exactMatch` | the same | `equivalent` |
| `skos:narrowMatch` | narrower: every object of the class is one of the legal term's objects | `subset` |
| `skos:broadMatch` | broader: it also holds objects the legal term excludes | `hint` |
| `skos:closeMatch`, `skos:relatedMatch` | similar or associated, not the same | `hint` |

A consumer must not turn the relation around, and must not read a `subset` as `equivalent`.

**Applicability (`reuse`).**
- `equivalent`: the class may be the entity's class set.
- `subset`: the entity's rules may be evaluated for the objects of the class, and for no others. Other kinds of objects
  the legal term covers are **not covered**, and the consumer must say so. It must never present the class as the
  entity's whole extension, never call the entity fully mapped, and never write `concept` for it.
- `hint`: a pointer for the reviewer of the binding, never a binding. `why` says what is missing.

**Scope.** A definition that governs only a part of the document (`scope.governsElementId` set) or is marked uncertain
is already a `hint`. A consumer must not promote it. Anchors are valid for the rule set of the document they were made
for. They must not be reused for another document or for a rule set that merges several documents.

**Provenance.** Keep `definitionId`, `elementId`, `citation`, `link` per anchor, so that a reviewer can go from a class
back to the legal definition that justifies it.

**Review references.** Keep `reviewer`, `decidedAt`, both fingerprints and `carriedFrom` as given. The job's
`rules.json` holds the mapping set in `_generation.ontologyMapping.mappingSetId`; the SSSOM export holds the same
`mapping_set_id`. A consumer that sees a different set than the one the rules were extracted with must say so.

**Ontology versions.** `ontology.sha256` identifies the ontology the reviewer saw. If the twin schema is not that file
(another hash), classes may differ. The consumer then warns and lets a person decide. It must not silently apply the
anchors.

**Conflicts and sharing.** Entities with a conflict have no anchor. Entities that share a class (`sharedWith`) are
passed only when a person declared the class shared (`shared_classes`); otherwise the generator's own refusal stands.

## 3. The consumer today (read from the RUML snapshot of 11 December 2026)

`generate(ruleset, objects, schema_documents, *, entity_classes: dict[str, list[str]] | None, shared_classes: bool, …)`
and the API form fields `entityClasses` (JSON object, entity → non-empty list of class names) and `sharedClasses`
(`"true"` / `"false"`).

- Entities in `entity_classes` are taken as given (`status: proposed`, `reviewed: true`, note "classes chosen by the
  reviewer"), before the generator's own scoring.
- A class the twin does not have raises `ValueError`, and the whole proposal fails.
- Two unrelated entities on one class raise `ClassConflict`, unless `shared_classes`.
- `proposal.configuration.entityClasses` echoes the input.

**What this loses.** Only class names go in. The relation, `reuse`, scope, provenance, review references and ontology
version are gone, so a `subset` anchor is indistinguishable from an `equivalent` one, and the reviewer of the bindings
cannot see where a class came from.

## 4. Requested change on the consumer's side

To be made in the RUML work, not here. Acceptance criteria:

1. **Input.** Accept the `odos-rule-alignment` document (or the list of its `entities.*` records with their classes)
   next to or instead of `entity_classes`. Refuse a different `format` or major `version`.
2. **Same classes.** For each entity with `reuse` not null, use `twin_entity_classes`' list exactly as today.
3. **Subset.** For `reuse: "subset"`, mark the entity's proposal as partial: its facts are read on the listed classes
   only, and the proposal notes that other kinds of the entity are not covered. No coverage figure counts it as covered
   in full.
4. **Echo.** Put each anchor into `proposal.entities.<name>.anchor`: `reuse`, `relation`, `termId`, `definitionId`,
   `elementId`, `citation`, `scope`, `link`, `review`. Put `ontology` and the alignment's SHA-256 into
   `proposal.configuration`. The mapping itself (`odos-twin-mapping` 0.1) does not change.
5. **Unknown classes.** An anchor class the twin lacks is reported for that entity (status `unresolved`, with the
   reason) and does not fail the proposal.
6. **Ontology version.** Compare `ontology.sha256` with the schema the generator was given, if it can know it, and put
   a warning into `checks` when they differ.
7. **Conflicts.** An entity with `conflicts` or without `reuse` gets no anchor. A `hint` is shown to the reviewer as a
   pointer and never enters `entity_classes`.
8. **Facts.** `facts.*.mappings[].path` is a hint for the property step: the generator keeps its own checks of type,
   unit, value table and path, and the reviewer still confirms the binding.

Tests the consumer should add: an `equivalent` and a `subset` anchor give the same classes but different `anchor` and
coverage notes; a scoped definition and a `broadMatch` give no class; an unknown class fails one entity only; two
entities on one class need `shared_classes`; a different `format` is refused; the ontology hash mismatch warns.

## 5. Remaining integration risks

| Risk | Why | Mitigation |
|---|---|---|
| The ontology is not the twin schema | The ontology file is uploaded for the mapping; the twin's schema may be another version or another model. Classes then do not exist, and today one unknown class fails the whole proposal | criteria 5 and 6 |
| The gain is small | On the MBO, anchors added 2 entities and 2–3 facts ([section 6](ontology-alignment-after-extraction.md)); in the A/B/C experiment no run differed beyond the repeat noise | measure again on a larger, reviewed set before relying on it |
| Name linking is lexical | An entity is linked to a definition by stemmed name or by the `definition` rule that cites it. A qualified entity ("Aufenthaltsraum im Dachraum") is not the defined term (tested), but a synonym with another name is missed | the reviewer sees `link` and can add the class by hand |
| `narrowMatch` read as equivalence | The most likely misuse, because the class list is the same | criterion 3 |
| A class shared by two entities | Two legal terms may reach one class. The generator refuses unless a person says it is shared | `sharedWith` is in the alignment |
| Subclass lists depend on the twin | `instantiated` shrinks the list to what the twin has; a class with no instances falls back to the root class | pass the twin's instantiated classes |
| Decisions made on an older ontology | `carriedFrom` marks decisions carried to a new version; the mapping set can differ from the one the rules were extracted with | criteria 4 and 6; compare `mappingSetId` |
| Reviewers in the evidence were simulated | The measurements used a written key, not people | re-measure with real review |
| The snapshot may be outdated | The consumer was read as of 11 December 2026 | re-check `generate()` and the router before building |
| Fact semantics are not bindings | An exact match of a property says nothing about path, unit or value table | criterion 8 |
