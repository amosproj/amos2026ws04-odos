# Rule JSON 3.0: architecture proposal

Status: design record. The proposal was accepted with the decisions in §13 and is implemented on `feature/rule-json-v3`, still behind an explicit setting; [rule-json-3.md](rule-json-3.md) describes what was built. The measurements in this document are those of the scratch prototype that preceded the implementation (its schema draft, examples and harness). The harness now lives in `backend/tests/rule_json_v3/oracle.py` as the test oracle. No paid model calls were made.

## 0. Summary

The v8 run recovered every chunk, and all 64 records are schema-valid. Even so, the same Annex B cases evaluated against the v8 records give wrong results:

- **6 of 23** record evaluations are wrong.
- In **5 further cases**, a schema-valid record gives the wrong compliance result.

The main causes are in the schema, not the prompt:

1. **Conditions and requirements use two different languages.** A `Predicate` needs `valueType`; a `Requirement` has kinds and no `valueType`.
   - Neither can compare two expressions.
   - So `790 ≤ 3h + a ≤ 850` can only be written by inventing an intermediate fact (`step_formula_value`) and moving the bounds into descriptions.
2. **Exceptions have no defined target.** `disapplies_rule` always disables the record that contains it. So "Gleichung (1) does not apply to stair ladders" (6.1.3) disables the riser rule itself.
3. **No construct selects a value by a condition.** A table such as A.1 becomes an unconditional `any` over three thresholds (the weakest always wins), or seven duplicate records.
4. **Applicability is repeated per rule, as text.**
   - `targets` is free text.
   - Section scope ("Abschnitt 5 gilt für Modelltreppen") and dependencies ("nach 7.1.1 erforderliche Umwehrung") exist only in descriptions.
5. **Textual duties are forced into Booleans.** Evidence, approvals, procedures, deadlines and judgements become `x_documented == true` or `*_permitted == true`.
6. **About 29 % of the output is free text** (`description`, `summary`, `rationale`). This text is not checked against the logic, and the logic does not show what it says.

The proposal is **Rule JSON 3.0**, a major version with fewer and more general constructs:

- **One expression language** for conditions, requirements, formulas, thresholds and exceptions. It has:
  - literals with units;
  - fact references;
  - arithmetic, comparison and `between` with explicit bounds;
  - `and`, `or`, `not` and `known`;
  - `lookup` and `cases` for condition-dependent values;
  - aggregates over collections.
- **Five leaves for what is not a measurable fact:** `evidence`, `action`, `judgement`, `unresolved`, and a reference to another rule.
- **Rules with an explicit `modality`**, a local `when` and a `require`.
- **Exceptions with one of four defined effects.** Nested exceptions may only cancel their parent.
- **Derogations** that target another rule or a Legal JSON element.
- **Scopes** stated once per document or section.
- **A fact and entity vocabulary** declared once per rule set. It gives the frontend readable labels, units and symbols instead of fact names.
- **One `text` sentence per rule** instead of descriptions on every node. `src` is allowed on every node.

Measured on the prototype:

| | Rule JSON 2.0 | Rule JSON 3.0 draft |
|---|---|---|
| Schema in the system prompt (compact JSON) | 22,913 chars ≈ 7,638 tokens | 13,915 chars ≈ 4,639 tokens (**−39 %**) |
| The same 25 provisions of the spec | 39 v8 records, 61,094 chars ≈ 20,365 tokens | 17,363 chars ≈ 5,788 tokens (**−72 %**, hand-written; see §10) |
| Annex B cases | 17 / 23 record evaluations right | **12 / 12** right |
| Further cases: counterexamples, nested exceptions, unknowns, scope | 5 of 5 compared v8 records wrong | **28 / 28** right |
| Invented German law, EU and standard cases | – | **25 / 25** right |
| Seeded logic faults caught by static checks | (most not detectable) | **14 / 14** |

## 1. What was examined

**Inputs:**

- **The specification and its Legal JSON.** The PDF and Legal JSON are identical to the ones stored for document `odos-test-zugang-001-2026-11`.
- **The v8 Rule JSON.** The auto-archived copy of the run: `dev-fixtures/bedrock-extraction-results/odos-test-zugang-001-2026-11_2026-12-03_12-33-19-336115Z.rules.json`.
  - Its details: run `75c8fb1c…`, prompt version 8, 64 rules, 11 chunks, 165,122 input and 46,087 output tokens.

**Code, read-only:**

- the 2.0 schema;
- `rule_extraction.py`: prompt, embedded schema and example;
- `model_output.py`;
- `rule_checks.py` and `source_checks.py`;
- `extraction_workflow.py` and `reprocess.py`;
- frontend: `ruleText.ts`, `ruleMath.ts`, `ruleEdit.ts`, `ruleResults.ts` and `RuleReview.tsx`;
- `Documentation/rule-json.md`, section 4f (the documented semantics).

**Persisted records:** 22 `*.rules.json` files with 2,041 records (MBO, EU and spec runs). All are schema version 2.0.

## 2. Limitations of Rule JSON 2.0

Each limitation is marked with where it lies:

- **S** — the schema cannot express it, or expresses it ambiguously;
- **X** — the extraction got it wrong, but the schema could express it;
- **V** — validation does not detect it;
- **E** — a requirement for a future evaluation engine.

### 2.1 Expressiveness and semantics

| # | Limitation | Concrete example | Where |
|---|---|---|---|
| 1 | Conditions (`Predicate`, with `valueType`) and requirements (kinds, without `valueType`) are two separate languages. A requirement cannot use `and`/`or`/`not` inside a value. | Both exist side by side in every rule with conditions. | S |
| 2 | A formula is `fact op expression`. No expression can be compared with a literal or another expression. | 5.2.2 `790 ≤ 3h+a ≤ 850` → `step_formula_value >= 3h+a` and `step_formula_value <= 3h+a`. **790 and 850 are only in descriptions.** The fact `step_formula_value` is defined nowhere, so both records always give UNKNOWN (B05, B06). | S |
| 3 | No aggregate over a collection. | 5.2.3 "largest minus smallest riser ≤ 6 mm" → artificial facts `riser_height_max`/`_min`/`_variation`; **the 6 mm limit is lost**. 9.2.1 "three repetitions, each within the limit" → `function_test.each_repetition_within_time_limit == true`. | S |
| 4 | No condition-dependent value (table lookup or cases). | 5.1.1 + Table A.1 → one record with an unconditional `any` over 870/1030/1190 mm (**B02 gives ERFÜLLT; a T3 stair with 900 mm gives ERFÜLLT**), plus six more records for the same requirement (`-t1..t3`, `annex-a…-t1..t3`) using two different fact names (`clear_width`, `clear_walking_width`). | S, X |
| 5 | An exception has no target. `disapplies_rule` disables the record it sits in. | 6.1.3 (stair ladders: riser 205–245 mm; "Gleichung (1) gilt nicht") → the riser rule has the exception `access_component.type == Modell-Stufenleiter → disapplies_rule`. **The riser rule never applies to stair ladders.** In the 5.2.2 records the same idea uses a third fact name, `object_class`. | S |
| 6 | No nesting of exceptions. | 8.2.1 (material transfer may use a double barrier) and 8.2.2 (not when also a person passage) are separate records. 8.2.2 does not cancel 8.2.1's alternative. | S |
| 7 | Rule dependencies exist only as text and `references`. | 7.2.1 applies to "nach 7.1.1 erforderliche Umwehrung". The record has no condition, so **every guard is checked, including those on 300 mm edges** (counterexample: NON_COMPLIANT instead of NOT_APPLICABLE). | S |
| 8 | Ranges are split inconsistently. | 5.1.2 is two records (≥ 24, ≤ 37); 6.1.1 is one record with two requirements; 8.1.2 uses two requirements. Inclusive and exclusive bounds are separate operators that are easy to drop. | S, X |
| 9 | `modality` is mixed with structure. | Types `obligation`, `prohibition`, `permission`, `conditional_requirement`, `procedural_requirement` and `recommendation` mix modality (must/must not/may/should) with form (conditional, procedural). Prohibitions are written as `fact == false`, a double negation (106 records across the persisted files). | S |
| 10 | Scope is repeated per rule as free-text targets, and exclusions are per rule. | `targets[].entity = "Modelltreppe"` is text. Since prompt v8 the document scope (Wartungszugang, not powered, not escape route) is a `definition` record that, by design, no rule refers to (`rule-json.md` defers a scope object as a breaking change). An evaluator therefore cannot apply it. 52 persisted records test a scope fact as if it were a duty (e.g. `product.in_scope_of_regulation == false` as a prohibition). | S, X |
| 11 | Evidence, procedures, deadlines and judgements have no constructs. | `access_control.documented == true`, `approval_documented == true`; `instructions.digital_form_permitted == true` (92 permissions encoded as `*_permitted` Booleans); `public_safety_not_endangered == true`. 61 records model evidence or approval as a Boolean. 1.3, 2.2, 3.5, 4.2.2, 4.4.1, 9.1.2 and 9.3.1 are report or process duties encoded as artificial Booleans and marked `machineCheckable: true`. | S |
| 12 | `machineCheckable` is declared, not derived. | 55 of 64 v8 rules declare it, including those that need a human or a document. | S |
| 13 | Requirements are hidden in descriptions. | 82 persisted records have a value with a unit only in a description (spec: 790, 850, 6 mm). Overall, 29 % of the v8 output is `description`, `summary` or `rationale` text. | S, V |
| 14 | `formula` with `==` is ambiguous (definition or check?). | A.2: `minimum_clearance == max(360; 0.15·H_P)`; 48 persisted `==` formulas. | S |
| 15 | No vocabulary: fact names are invented per record. | v8: 102 distinct facts, 81 used only once. Synonyms: `usage_class` in 3 spellings, `clear_width` / `clear_walking_width`, `guard`/`guardrail`. | S, X |
| 16 | No relations between objects. | 8.3.1 (a passage linked to exactly one guard; nearness is not a link) cannot be stated. In 8.1.1 the gate and the lock are Booleans on the passage. | S, E |
| 17 | Missing data is only partly defined. | Clause 1.3 and 4.2.2 require "missing ≠ false ≠ compliant". `rule-json.md` says only that an unknown fact leaves a condition undecided. It does not say how undecided values combine with `any`, alternatives or exceptions, or how an empty collection differs from a missing one. | S, E |

### 2.2 Validation gaps

The current checks (`rule_checks.py`, `source_checks.py`) find:

- schema errors;
- missing sources;
- some duplicates (A.2 vs 7.3.1);
- uncited normative sentences.

They cannot find most of the above, because the logic gives them nothing to compare:

- an `any` over thresholds;
- a self-disabling exception;
- an undefined artificial fact;
- bounds only in descriptions;
- units of different dimensions;
- a scope modelled as an obligation;
- a missing dependency.

24 v8 rules were flagged, several of them false positives from the container's older code ("3.1").

### 2.3 Extraction (prompt) limitations that the schema causes

Prompt v8 has many rules that only work around the schema, for example:

- "put both bounds in…";
- "do not invent facts…";
- "use conditions for table rows…".

The model still breaks them, because the schema offers no correct alternative. A longer prompt does not fix that. A construct that makes the right encoding the shortest one does.

## 3. Features to keep

- **Legal JSON element IDs as provenance**, with sentence IDs. `source.elements[].role` (primary / context / definition) survives as optional `src` objects.
- **The review workflow:** `review.status` draft/reviewed/approved, the review store bound to a record hash, human-in-the-loop.
- **`references`** with relationship and resolution, for cross-references and external citations.
- **Temporal requirements and `unresolved` nodes.** Both are kept and generalised (as `action` with ISO durations, and as `unresolved` with a reason).
- **Definitions**, now with an optional executable meaning (`means`).
- **The idea behind exception effects** (disapply / modify / add alternative / review), with defined targets and precedence.
- **Document-type profiles, glossaries and the parallel chunk workflow.** They stay; only their schema-specific instructions get shorter.
- **The deterministic checks and the coverage report.** They are extended, not replaced.
- **`_generation` metadata**, unchanged in meaning, plus `migratedFrom` for converted files.
- **`externalMappings`**, kept as an optional extension point for ontology, SHACL or RUML later (not designed now).

## 4. Proposed model

### 4.1 Design principles

1. **One expression language** everywhere a value or truth is needed.
2. **Declare once, refer by name:** entities, facts, scopes.
3. **Text once per rule** (`text`), for reviewers. The logic is the requirement, and the frontend renders it with labels from the vocabulary.
4. **Provenance on any node** (`src`); a node inherits its parent's when absent.
5. **Missing data is never false.** Every operator has a defined three-valued result.
6. **Nothing is silently reinterpreted:** the validator reports, people decide.
7. **Simple rules stay small.** A one-line threshold is one comparison:

```json
{"id":"r-6.1.1","type":"requirement","modality":"must","subject":"stair_ladder",
 "text":"Der Steigungswinkel muss größer als 52 deg und höchstens 66 deg sein.",
 "require":{"op":"between","bounds":"(]","args":[{"value":52,"unit":"deg"},{"fact":"stair_ladder.pitch_angle"},{"value":66,"unit":"deg"}]},
 "src":["doc/c-6/c-6_1/c-6_1_1"]}
```

### 4.2 Rule set (the file)

```text
{ schemaVersion: "3.0",
  document:  { id, title, version, language },        // once, not per rule
  entities:  { name: { label, is?, src? } },           // "stair": {label:"Modelltreppe", is:"access_component"}
  facts:     { "entity.property": { label, symbol?, type, unit?, values?, items?, src? } },
  scopes:    [ { id, governs, subject?, when?, unless[]?, text, src } ],
  rules:     [ Rule ],
  _generation: { … } }
```

**Fact types:**

| Type | Meaning |
|---|---|
| `quantity` | Value with a unit (dimension checked). |
| `number`, `integer` | Unitless number. |
| `boolean`, `text`, `enum` (with `values`), `date`, `duration` | As named. |
| `collection` (with `items`) | Several objects, e.g. `stair.steps`. |
| `relation` (with `items`) | Exactly one linked object, e.g. `guard.edge`. Zero or several → unknown (8.3.1). |

A fact belongs to an entity, and subtypes inherit facts (`stair` `is` `access_component`, so `access_component.usage_class` is valid on a stair).

### 4.3 Expressions

| Construct | JSON | Notes |
|---|---|---|
| Literal | `870`, `"T1"`, `true`, `["T1","T2"]`, `{"value":870,"unit":"mm"}`, `{"date":"2061-01-01"}`, `{"duration":"P2W"}` | Units from a closed list; dimension checked. |
| Fact | `{"fact":"stair.clear_width"}`, inside aggregates `{"fact":"$s.riser_height"}` | Must be declared. |
| Operation | `{"op":…, "args":[…]}` | `+ - * / min max abs`; `== != < <= > >=`; `between` (args `[low, value, high]`, `bounds` `[]` `[)` `(]` `()`); `in`, `not_in`; `and`, `or`, `not`; `known` |
| Aggregate | `{"op":"all","over":"stair.steps","as":"$s","args":[expr]}` | `all`, `any`, `none`, `count`, `sum`, `min`, `max` |
| Lookup | `{"lookup":{"fact":"…usage_class"},"table":{"T1":870,"T2":1030,"T3":1190},"unit":"mm"}` | Table rows that depend on one key. |
| Cases | `{"cases":[{"when":expr,"then":expr},…]}` | Values that depend on several conditions. No matching branch → unknown. |
| Evidence | `{"evidence":"Zugangsfreigabe","by":"verantwortliche Person","states":["verantwortliche Person","Datum"]}` | A document or record that must exist and state certain items. |
| Action | `{"action":"Störung anzeigen","by":"Betreiber","to":"Behörde","within":"P2W","from":"Eintritt der Störung"}` | Something a party must do, with `within`, `for`, `before` and `from`. |
| Judgement | `{"judgement":"Gefährdet der Betrieb die öffentliche Sicherheit?"}` | Always REVIEW: a person decides. |
| Unresolved | `{"unresolved":"Prüftiefe nach Rechtsverordnung","reason":"…"}` | Always UNKNOWN; text preserved. |
| Rule reference | `{"rule":"r-7.1.1","is":"applicable","for":"guard.edge"}` | Dependency on another rule's applicability or result, optionally for a related object. |

`790 mm ≤ 3h + a ≤ 850 mm` is one node:

```json
{"op":"between","bounds":"[]","args":[{"value":790,"unit":"mm"},
  {"op":"+","args":[{"op":"*","args":[3,{"fact":"$s.riser_height"}]},{"fact":"$s.tread_depth"}]},
  {"value":850,"unit":"mm"}],"src":"doc/c-5/c-5_2/c-5_2_2/f-1"}
```

**Deliberately not included** (no defined need yet):

- string functions;
- date arithmetic beyond `within`/`for`/`before`;
- user-defined functions;
- free quantifier variables outside aggregates;
- probability or fuzzy values;
- `exists` over the whole twin.

`count` and `sum` are included only because 9.2.1 and real standards need them. Their semantics are defined below.

### 4.4 Rules

| Field | Requirement | Definition | Derogation |
|---|---|---|---|
| `id`, `type`, `text`, `src` | ✓ | ✓ | ✓ |
| `modality` must / must_not / may / should / should_not | ✓ | – | – |
| `subject` (entity evaluated once per object), `actor` (duty holder if different) | ✓ | (subject from `defines`) | ✓ |
| `when` (local applicability) | optional | – | optional |
| `require` | ✓ | – | for `alternative`/`replace` |
| `exceptions` | optional | – | – |
| `defines`, `means` | – | ✓ (`means` optional) | – |
| `target` `{rule}` or `{element}`, `effect` | – | – | ✓ |
| `scopes` (extra scope IDs), `references`, `review` | optional | optional | optional |

**What is removed from the rule:**

- `classification.type` (7 values) becomes `type` (3 values) plus `modality` (5 values). A conditional duty is simply a requirement with `when`; a procedure is a requirement whose `require` is an `action`.
- `normativeCategory`, `summary`, every `description` and `rationale` → `text`.
- `machineCheckable` → derived. The validator classifies each rule by its leaves as `direct`, `evidence`, `procedure`, `human_review` or `unresolved`.
- `source.documentId`/`Title`/`Version`/`language`/`citation` per record → once in `document`. `src` is a list of element IDs; `pdfPages` comes from Legal JSON.
- `applicability.targets` (free text) → `subject` (declared entity). `applicability.conditions` → `when`. `applicability.scopeExclusions` → `unless` on a scope, or a `not_applicable` exception.
- Requirement kinds `boolean`/`numeric`/`text`/`formula`/`temporal` → expressions and leaves. `requirementExpression` → `and`/`or`/`not` inside `require`.
- `valueType` on predicates → the type comes from the fact declaration.

### 4.5 Exceptions, derogations and scopes

**An exception** belongs to the rule that contains it:

```text
{ when, effect, require?, exceptions?: [ { when, text?, src? } ], text?, src? }
```

| effect | While the exception applies |
|---|---|
| `not_applicable` | The rule does not apply (NOT_APPLICABLE). |
| `alternative` | The rule is also met by the exception's `require` (main OR alternative). |
| `replace` | The exception's `require` replaces the rule's `require`. |
| `review` | REVIEW: a person decides. |

Nested exceptions only cancel their parent: "§ 7 (2) does not apply where flammable liquids are stored". Deeper chains are written as further nesting or as separate derogations. The schema allows one level, which covered every case found so far; it can be relaxed later without breaking files.

**A derogation** is a provision that changes another provision: "Gleichung (1) gilt für Modell-Stufenleitern nicht"; "by way of derogation from paragraph 1…"; "die Behörde kann Abweichungen von § 7 zulassen". It is its own record with `target` (a rule ID or a Legal JSON element) and `effect`.

- At merge time, each derogation becomes an incoming exception of every rule whose `src` contains the target element.
- A target that matches nothing stays on the record and is reported. It is never dropped, because it may refer to another document or a later chunk.
- This fixes the 6.1.3 self-disable: the derogation targets `f-1` (Gleichung 1), not the rule it was found next to.

**A scope** states applicability once:

- `governs: "document"` or a section element ID;
- an optional `subject`;
- `when` (conditions of applicability);
- `unless` (exclusions).

It applies to every rule under `governs` whose subject is the scope's subject, a subtype or a supertype of it. A rule can add scopes by ID (`scopes`). Exclusions give NOT_APPLICABLE, never NON_COMPLIANT. Rules no longer repeat their scope, and a scope change is one edit.

### 4.6 Evaluation semantics (normative for any future engine)

Results per rule and object:

- `COMPLIANT` and `NON_COMPLIANT`;
- `NOT_APPLICABLE`;
- `UNKNOWN_APPLICABILITY` (applicability could not be decided);
- `UNKNOWN` (applicable, requirement undecidable);
- `REVIEW` (a person must decide);
- `RECOMMENDATION_MET` and `RECOMMENDATION_NOT_MET` (for `should`), reported separately as 4.3.1 requires;
- for `may`: whether the permission was used, never a non-compliance.

1. **Values.**
   - A missing fact is unknown.
   - A known empty collection is not unknown: `any` over `[]` is false and `all` is true (4.2.2: "kein Schaden bekannt" ≠ missing entry).
   - `known(x)` is true/false, never unknown.
   - `evidence` and `action` are true or false when recorded, and unknown when not recorded. A data set may declare its records complete; then an unrecorded item is false. That is a property of the data, not of the rule (4.4.1: an incomplete object set is never a complete proof).
2. **Logic.**
   - Kleene three-valued `and`/`or`/`not`. REVIEW behaves like unknown but is reported as REVIEW.
   - Comparisons with an unknown operand are unknown.
   - `cases` with no true branch, or an undecided earlier branch, is unknown.
   - `lookup` with an unknown key or a missing row is unknown.
3. **Units.** Values are converted to base units, and dimensions are tracked through `* /`. Comparing or adding different dimensions is an error, found statically. Equality uses a small relative tolerance.
4. **Applicability** = all governing scopes (`when` ∧ ¬any `unless`) ∧ the rule's `when`.
5. **Exceptions.**
   - An exception applies when its `when` is true and none of its nested exceptions applies.
   - Order of effects:
     1. An applying `not_applicable` decides first.
     2. Then applicability.
     3. Then `review`.
     4. Then `replace` substitutes the rule's `require`.
     5. Finally the `require`s of all applying `alternative` exceptions are OR-ed with the requirement in force.
   - Two `replace` exceptions applying at once → REVIEW.
   - An exception whose `when` is unknown is evaluated both ways. If both give the same result, that is the result. Otherwise the result is UNKNOWN (UNKNOWN_APPLICABILITY if it decides only applicability). This yields B04 "UNKLAR (Ausnahme)", and it does not report UNKNOWN when the exception cannot change the result.
6. **Modality.**
   - `must`: true → COMPLIANT, false → NON_COMPLIANT.
   - `must_not`: the inverse, so prohibitions need no double negation.
   - `should` and `should_not`: recommendation results.
   - `may`: informative.
7. **Rule references and relations.**
   - `{rule, is: applicable|met, for: path}` evaluates the other rule for the object reached by the relation path.
   - A path that reaches no object gives false. A path that reaches an undetermined or ambiguous object (several candidates, or the link missing) gives unknown (8.3.1).
   - Cycles are a static error.
8. **Aggregates.**
   - The collection itself unknown → unknown.
   - `count` counts items whose expression is true and is unknown if any item is unknown.
   - `min`/`max`/`sum` of an empty collection are unknown.

## 5. Examples: v8 compared with 3.0

### 5.1 Table A.1 with the 5.1.3 alternative (B01–B04)

**v8** (abridged): seven records. The main one is:

```json
"requirementExpression":{"kind":"any","requirements":[
  {"kind":"requirement","requirement":{"kind":"numeric","fact":"clear_width","operator":">=","value":870,"unit":"mm"}},
  {"kind":"requirement","requirement":{"kind":"numeric","fact":"clear_width","operator":">=","value":1030,"unit":"mm"}},
  {"kind":"requirement","requirement":{"kind":"numeric","fact":"clear_width","operator":">=","value":1190,"unit":"mm"}}]}
```

The results are wrong in three cases:

- B02 (T2, 1029 mm) → ERFÜLLT;
- a T3 stair with 900 mm → ERFÜLLT;
- a stair with a missing class and 1200 mm → ERFÜLLT, against 1.3.

**3.0**: one rule.

```json
{"id":"r-5.1.1","type":"requirement","modality":"must","subject":"stair",
 "text":"Die lichte Laufbreite w muss mindestens dem Wert der Nutzungsklasse nach Tabelle A.1 entsprechen.",
 "require":{"op":">=","args":[{"fact":"stair.clear_width"},
   {"lookup":{"fact":"access_component.usage_class"},"table":{"T1":870,"T2":1030,"T3":1190},"unit":"mm","src":"doc/annex-a/c-A_1/tab-A_1"}]},
 "exceptions":[{"when":{"op":"and","args":[
     {"op":"==","args":[{"fact":"access_component.usage_class"},"T1"]},
     {"evidence":"dokumentierte Zutrittskontrolle"},
     {"fact":"stair.single_person_access"}]},
   "effect":"alternative",
   "require":{"op":">=","args":[{"fact":"stair.clear_width"},{"value":760,"unit":"mm"}]},
   "text":"Bei T1 genügen 760 mm mit dokumentierter Zutrittskontrolle und Einpersonen-Kennzeichnung.",
   "src":"doc/c-5/c-5_1/c-5_1_3"}],
 "src":["doc/c-5/c-5_1/c-5_1_1","doc/annex-a/c-A_1/tab-A_1","doc/c-5/c-5_1/c-5_1_3"]}
```

Results:

| Case | Data | Result | Expected |
|---|---|---|---|
| B01 | 1.03 m | COMPLIANT (unit converted) | ✓ |
| B02 | T2, 1029 mm | NON_COMPLIANT | ✓ |
| B03 | T1, 760 mm, both conditions proven | COMPLIANT | ✓ |
| B04 | T1, 800 mm, evidence missing | UNKNOWN (the outcome depends on the unproven exception) | ✓ |
| — | T3, 900 mm | NON_COMPLIANT | ✓ |
| — | class missing | UNKNOWN | ✓ |

### 5.2 Gleichung (1) and its derogation (B05, B06, 6.1.3)

**v8:**

- `c-5_2_2-formula-lower/upper`: `step_formula_value >= 3h+a` and `step_formula_value <= 3h+a`, with 790 and 850 only in descriptions. The result is always UNKNOWN.
- `c-6_1_3-riser`: an exception `access_component.type == Modell-Stufenleiter → disapplies_rule`, which disables the riser rule for every stair ladder. A riser of 300 mm gives NOT_APPLICABLE.

**3.0:** the 5.2.2 rule is `all` over `stair.steps` with the `between` node from §4.3. The 6.1.3 riser rule is a plain `between 205–245 mm`. The sentence about Gleichung (1) is a derogation:

```json
{"id":"d-6.1.3","type":"derogation","subject":"stair_ladder",
 "text":"Gleichung (1) gilt für Modell-Stufenleitern nicht.",
 "target":{"element":"doc/c-5/c-5_2/c-5_2_2/f-1"},"effect":"not_applicable","src":["doc/c-6/c-6_1/c-6_1_3"]}
```

Results: B05 COMPLIANT, B06 NON_COMPLIANT, and the 300 mm riser NON_COMPLIANT.

The validator notes that the derogation is redundant here, because section 5 already applies only to stairs. That is a correct observation for a reviewer, not an error.

### 5.3 Dependencies and relations (7.1.1, 7.2.1, 8.1.1, 8.2, 8.3.1)

```json
{"id":"r-7.2.1","type":"requirement","modality":"must","subject":"guard",
 "text":"Eine nach 7.1.1 erforderliche Umwehrung muss mindestens 1270 mm hoch sein.",
 "when":{"rule":"r-7.1.1","is":"applicable","for":"guard.edge"},
 "require":{"op":">=","args":[{"fact":"guard.height"},{"value":1270,"unit":"mm"}]},
 "src":["doc/c-7/c-7_2/c-7_2_1"]}
```

```json
{"id":"r-8.1.1","type":"requirement","modality":"must","subject":"passage",
 "when":{"rule":"r-7.1.1","is":"applicable","for":"passage.guard.edge"},
 "require":{"op":"or","args":[{"rule":"r-8.1.2","is":"met","for":"passage.gate"},
                              {"rule":"r-8.1.3","is":"met","for":"passage.sliding_lock"}]},
 "exceptions":[{"when":{"fact":"passage.material_transfer"},"effect":"alternative",
   "require":{"op":"and","args":[{"fact":"passage.double_barrier"},
              {"evidence":"Nachweis der gegenseitigen Sperrung","states":["betreffendes Sperrenpaar"]}]},
   "src":"doc/c-8/c-8_2/c-8_2_1",
   "exceptions":[{"when":{"fact":"passage.person_passage"},"src":"doc/c-8/c-8_2/c-8_2_2"}]}],
 "text":"…","src":["doc/c-8/c-8_1/c-8_1_1","doc/c-8/c-8_2/c-8_2_1","doc/c-8/c-8_2/c-8_2_2","doc/c-8/c-8_2/c-8_2_3"]}
```

Results:

| Case | Result |
|---|---|
| B09 (guard required, height missing) | UNKNOWN ✓ |
| Guard on a 300 mm edge | NOT_APPLICABLE (v8: NON_COMPLIANT) |
| Passage linked to two guards | UNKNOWN_APPLICABILITY (8.3.1) |
| Material transfer with a proven double barrier | COMPLIANT |
| The same passage, also a person passage | NON_COMPLIANT (exception to the exception) |
| Person-passage status missing | UNKNOWN |

### 5.4 Purely textual requirements

| Provision | 3.0 encoding | Result type |
|---|---|---|
| 4.2.3 surface suitability proven with ID and date | `evidence` with `states` | evidence |
| 6.2.3 T3 approval by a responsible person with date | `when` T3; `evidence … by … states` | evidence |
| 9.2.2 the lock test must state target state and result; sufficiency of a text description is assessed by a person | `and(evidence, judgement)` | REVIEW once the evidence is complete; NON_COMPLIANT if an item is missing |
| 1.3 an object with missing classification must not be reported as compliant | `must_not` + `action` on subject `assessment` (a duty of the assessment, not of the stair) | procedure |
| 4.3.1 should add a text marking | `should` + `evidence` | recommendation, reported separately |
| EAnlG § 5 keep test reports for ten years | `action … for: "P10Y" from: "Erstellung"` | procedure |
| EAnlG § 5 (2) notify a malfunction within two weeks | `when` malfunction; `action … to: Behörde within: "P2W"` | procedure |
| EAnlG § 8 must not endanger public safety | `must_not` + `judgement` | REVIEW |
| EU Art. 7 inform authorities "without undue delay" | `and(action, judgement("without undue delay?"))` | REVIEW, or NON_COMPLIANT if not informed |
| EAnlG § 10 (2) details by ordinance | `unresolved` + `references` | UNKNOWN, text preserved |

### 5.5 Invented German law, EU act and standard (full files in `backend/tests/rule_json_v3/fixtures/`)

- **German law, fictional EAnlG 2061.**
  - Document scope: ≥ 1 MW `when`; `unless` Zelt / fliegender Bau.
  - § 7: 3 m, or 1.5 m with a fire wall (alternative), unless flammable liquids are stored (nested).
  - § 9: the authority may permit deviations from § 7. This is a derogation whose `when` is the evidence of the permit.
  - The permission itself needs no separate `may` record: the derogation is its legal effect.
- **EU act, fictional Regulation 2063/999.**
  - Art. 2 scope with a military exclusion (an exclusion, not a prohibition).
  - Art. 5(1): an action `before: "placing on the market"`.
  - Art. 6(2): a derogation with effect `alternative` targeting Art. 6(1). This replaces `instructions.digital_form_permitted == true`.
  - Art. 8: a standby limit via `cases` (0.5 W, or 2 W with networked standby).
- **Standard, fictional DIN 99123:2062-03.**
  - 4.1: cross-section via `cases` over material and rated current.
  - 4.2: `Z_s ≤ U_0 / I_a`, with ohm = V/A checked dimensionally.
  - 5.3: 1 MΩ (1500 kΩ is converted).
  - 7.1 / 7.4: two unconditional depth limits that cannot both hold. Detected as a conflict for review.

## 6. Exact schema changes against 2.0

| 2.0 | 3.0 | Why |
|---|---|---|
| Per record `schemaVersion`, `id`, `source{documentId, documentTitle, documentVersion, language, citation, elements[{elementId, role, description, pdfPages}]}` | File `schemaVersion`, `document{…}` once; rule `id`, `src[]` (element IDs or `{element, sentence, role}`); `src` allowed on every node | Removes duplication. `description` and `pdfPages` come from Legal JSON. Provenance becomes fine-grained (a threshold or exception can cite its own element). |
| `classification{type(7), normativeCategory, summary}` | `type` requirement / definition / derogation; `modality` must / must_not / may / should / should_not; `text` | Modality and structure are independent; no double negation; one human sentence. |
| `applicability{targets[{entity, entityType}], actors, conditions: Predicate, scopeExclusions: Predicate[]}` | `subject` (declared entity), `actor`, `when: Expr`; exclusions on `scopes[].unless` or as a `not_applicable` exception | Applicability is stated once and is evaluable. Exclusions are never obligations. |
| `Predicate` (comparison with `valueType`, all/any/not) and `Requirement` kinds boolean/numeric/text/formula/temporal/unresolved, `requirementExpression` | One `Expr`: literal, fact, op, aggregate, lookup, cases, evidence, action, judgement, unresolved, rule reference | One language: any expression can be compared with any other; ranges are one node; textual duties have their own leaves. |
| `exceptions[{kind, effect: disapplies_rule / modifies_rule / adds_alternative / requires_review / unspecified, condition, requirements, references}]` | `exceptions[{when, effect: not_applicable / replace / alternative / review, require, exceptions[], text, src}]`, and `type: derogation` records with `target` | Defined target (the containing rule, or the derogation's target). Defined precedence. Nesting. `unspecified` removed (use `review`). |
| `definition{term, text}` | `type: definition`, `defines`, `means?` | A definition can be executable (g_min). |
| `review{status, machineCheckable, checkMethods, ambiguities, notes}` | `review{status, ambiguities, notes}`; evaluability derived | `machineCheckable` was declared and often wrong. |
| (none) | `entities`, `facts`, `scopes` at file level | Vocabulary, labels, units and symbols for the frontend; type checking; scope once. |
| `references`, `externalMappings`, `_generation` | unchanged (`externalMappings` optional) | Kept. |

All of this fits in a schema of 13,915 chars, compared with 22,913.

## 7. Validation strategy

**Four finding categories**, kept apart in the report and the UI:

- **invalid logic** — the rule cannot mean what it says: schema/type/dimension errors, undeclared facts, unbound variables, empty intervals, comparisons of constants, unreachable or always-true exceptions, a not_applicable exception carrying a requirement, a dependency on an unknown rule, cycles, an unsupported operator.
- **source mismatch** — the logic does not match the source: a number in `text` not used in the logic, a derogation target that is not found, or uncited normative sentences (coverage).
- **potential semantic issue**, a plausible but suspect pattern:
  - an OR over literal thresholds of one fact without a selecting condition;
  - two mandatory rules whose allowed ranges cannot overlap under the same condition (conflict);
  - duplicates;
  - a requirement that only tests a scope fact;
  - a redundant derogation;
  - an alternative identical to the main requirement.
- **human review** — the rule needs a person by construction (`judgement`, `unresolved`, the derived evaluability class, `review.ambiguities`). This is informational and not an error.

**Rules for the validator:**

- It **never changes a rule**. Repairs stay limited to syntax (quote repair, as now).
- Each finding names the node (rule ID and JSON path) and its `src`, so the reviewer sees the sentence next to the logic.
- Static checks run on every extraction result, on migrated files, and after every human edit in the frontend (the same code in Python; the frontend shows the results).

**Prototype result:**

- All 14 seeded faults are detected, each modelled on a real v8 defect.
- On the four example files, the validator reports one redundant derogation and the planted conflict, and nothing else.

## 8. Coverage

Citation is not completeness. Three cheap, deterministic additions:

1. **Per-node provenance.** Each threshold, exception and alternative can carry its own `src`, so the report shows which sentence produced which node, not only which rule cites an element.
2. **Normative statements as units.** Count sentences with modal markers (muss / darf nicht / soll / kann / shall / may / should, "ist … zu", "bedarf") per element.
   - Compare the count with the number of `require` / `when` / exception nodes citing that element.
   - Elements with more modal statements than nodes are reported as possibly incomplete.
   - This is a heuristic shown for review; it never fails a run.
3. **Numbers and units.** Every number with a unit in a cited sentence should appear as a literal (or table row) in the logic of a rule citing it. This is the same check as for `text`, applied to the source; it finds the "790/850 only in descriptions" class directly.

None of these needs a model call.

## 9. Compatibility and migration

Rule JSON 3.0 is a **major version**:

- the top level changes from a list of records to a rule set;
- fields are removed and meanings change (exception targets, `machineCheckable`).

A 2.1 with additive fields would keep both languages and all ambiguities, and every consumer would have to understand both forms anyway.

1. **Dual read.** Keep the 2.0 schema, validator and renderer for stored files. Dispatch on `schemaVersion`. Never re-interpret a 2.0 file as 3.0.
2. **Offline converter** (`odos reprocess-rules --to 3.0`, no model calls). It writes a new file next to the old one with `_generation.migratedFrom {file, sha256, schemaVersion: "2.0"}` and never overwrites. The mapping is mechanical where the meaning is clear:
   - numeric / boolean / text / formula requirements → comparisons;
   - `requirementExpression` → and/or/not;
   - `conditions` → `when`;
   - `scopeExclusions` → a `not_applicable` exception;
   - `disapplies_rule` → `not_applicable`, `modifies_rule` → `replace`, `adds_alternative` → `alternative`, `requires_review` / `unspecified` → `review`;
   - prohibition → `must_not` with the requirement negated back (simplified);
   - permission → `may`, recommendation → `should`;
   - facts collected into `facts` with type inferred, label = fact name, marked `"src": null` for review;
   - descriptions → `review.notes` (kept, not lost).
3. **What the converter must not guess.** It flags these for review instead:
   - an `any` over thresholds;
   - artificial result facts (`step_formula_value`);
   - Booleans that look like evidence or permissions;
   - self-disabling exceptions;
   - scope tests.

   It does not invent `lookup`, derogation targets or dependencies; a reviewer or a new extraction does that.
4. **Reviews.** Existing reviews stay bound to the 2.0 file and its hash. A migrated rule starts as `draft` with a link to the reviewed 2.0 record, so the reviewer sees the earlier decision but must confirm the new encoding.
5. **New extractions** produce 3.0 only. This needs prompt version 9 and a schema switch. The 2.0 prompt path stays available behind a setting until the converter and frontend are done, then is removed.

## 10. Impact

### 10.1 Prompt and tokens

| | Measured or estimated |
|---|---|
| System prompt per call | 36,861 chars today, of which the 2.0 schema is 22,913. The 3.0 schema saves ≈ 9,000 chars ≈ 3,000 tokens per call. For the 11-call v8 run that is ≈ 33,000 of 165,122 input tokens (−20 %). |
| Instructions | Many v8 instructions only work around the schema (table rows, bounds, artificial facts, exception targets). They can be dropped or become one line each. Not measured: it needs the prompt rewrite. |
| Output | For the same 25 provisions: 61,094 → 17,363 chars (−72 %). The 3.0 file is hand-written with no `_generation`/`review`; a model output will be larger. A realistic expectation is −50 % to −65 %, to be measured with a single sample chunk before any full run. Smaller outputs also reduce truncation risk and the 35 quote repairs of v8 (fewer free-text fields). |
| Vocabulary across chunks | Chunks run in parallel. Each returns its own `entities`/`facts`, and the merge unifies them by name (same name and same type and unit → one; a conflict → finding). Optionally, a compact list of names and units from the document's definitions section can be sent to every chunk (≈ 1–2 k tokens) to reduce synonyms. That is a separate decision. |

### 10.2 Frontend

The machine representation and its presentation are separate.

- **Labels, symbols and units** come from `facts` and `entities`: "Lichte Laufbreite w ≥ 1030 mm (Nutzungsklasse T2, Tabelle A.1)" instead of `clear_width >= 1030`.
- **The renderer** handles one recursive `Expr` instead of six requirement kinds plus predicates. `ruleMath.ts` already renders formulas and can render `between` as `790 mm ≤ 3·h + a ≤ 850 mm`. A `lookup` becomes a small table, and `cases` become "if … then …" lines.
- **Exceptions** are shown as indented branches under the rule, with their effect in words ("alternatively met if…", "does not apply if…", "except when…"). Derogations appear on both the source and the target rule.
- **Evidence, actions and judgements** are shown as checklists ("Nachweis: Zugangsfreigabe — durch verantwortliche Person — enthält: Person, Datum"), not as `x == true`.
- **Editing** (`ruleEdit.ts`) moves from field paths of fixed kinds to editing expression nodes, plus the vocabulary (rename a fact once, everywhere).
- **Validator findings** are grouped by the four categories and anchored to the node and its source sentence.

### 10.3 Backend modules affected

Changed:

- `schemas/rule-json/` — new 3.0 schema; the 2.0 schema is kept.
- `llm/extraction/results.py` — prompt v9, example, schema switch.
- `llm/model_output.py` — parse rule sets.
- `llm/extraction_workflow.py` — merge of vocabularies, scopes and derogations.
- `llm/rule_checks.py` and `rule_json/source_text.py` — the new checks.
- `rule_json/source_units.py` — dimension table.
- `llm/extraction/replay.py` and `cli.py` — the converter.
- `rule_extraction_jobs.py` and the API — dispatch on version.
- Docs: `rule-json.md`, `bedrock-rule-extraction.md`.

Not changed: Legal JSON, the parser, profiles (except instruction text), review storage format (hash binding stays).

## 11. Verification (prototype, scratch only)

The prototype harness (now `backend/tests/rule_json_v3/oracle.py`) uses the backend's Python with `jsonschema`. It is a reference harness for the semantics above: a few hundred lines with no persistence, no twin model and no data import. It is not an evaluation engine.

- **Schema:** the 4 example files are valid.
- **Annex B: 12/12.**
  - B05–B09 do not state "Anwendbarkeit bestätigt". Annex B says each case concerns only the named requirement, so the harness supplies the scope facts.
  - Without them, the strict reading of 1.3 gives UNKNOWN_APPLICABILITY for B05–B07 and B09. That is the correct result for a real twin, and it is shown in the results.
- **v8 records on the same cases: 17/23 evaluations right.** The harness used a charitable 2.0 reading with the same three-valued logic. The six wrong ones:
  - `c-5_1_1` on B02;
  - both 5.2.2 formula records on B05 and B06 (four evaluations);
  - the A.2 `==` formula on B10.
- **Further cases: 28/28**, among them:
  - the five counterexamples where v8 is wrong (T3 900 mm, missing class, ladder riser 300 mm, guard on a 300 mm edge, riser spread 10 mm);
  - nested exceptions;
  - an ambiguous relation (8.3.1);
  - an empty vs a missing damage list (4.2.2);
  - scope exclusion vs unknown scope;
  - recommendation; judgement; evidence with a missing item; count of repetitions.
- **Boundaries:** `[]`, `(]` and `>` at 24/37 deg, 52/66 deg, 0/4.5 s and 480 mm; Gleichung (2) around H_P = 2400 mm. All correct.
- **Truth tables:** Kleene and/or/not; each exception effect × T/F/U for the exception condition, the main requirement and the alternative; nested exception × T/F/U; modality × T/F/U; applicability × requirement. All are in `results.md`.
- **Invented German law, EU and standard: 25/25.** They include:
  - an exception to an exception;
  - an authority permission as a derogation;
  - a scope exclusion that is not a violation;
  - deadline actions;
  - judgements;
  - an unresolved reference;
  - `cases` thresholds;
  - Ω = V/A;
  - kΩ → MΩ conversion;
  - a planted conflict.
- **Persisted 2.0 base (heuristic pattern counts, 2,041 records):**
  - 106 prohibitions as `fact == false`;
  - 92 permissions as `*_permitted` Booleans;
  - 82 values with a unit only in descriptions;
  - 61 evidence or approval Booleans;
  - 52 scope or applicability facts used as requirements;
  - 48 `==` formulas.

  These are what the converter must flag rather than translate.

**Not verified:**

- how a model performs with the 3.0 schema (needs paid calls, after review);
- the converter on all 2,041 records (not written);
- frontend rendering.

## 12. Plan

**Essential (in this order):**

1. Freeze the 3.0 schema and the semantics in §4.6, after review of the open decisions below. Put the reference harness into `backend/tests` as the oracle for the semantics, not as an engine.
2. Static validator with the four categories, and per-node provenance in the report.
3. Prompt v9 with schema 3.0, one example rule set and a short instruction set. Test it with **one** sample chunk first (with approval for the paid call), then compare against the spec and Annex B.
4. Merge: vocabularies, scope inheritance, derogation resolution, duplicate and conflict findings.
5. Frontend renderer and editor for `Expr`, the vocabulary, exceptions, evidence and actions; validator findings in the review screen.
6. Offline 2.0 → 3.0 converter with flags; dual-read in API and frontend; migrated rules start as drafts linked to their reviewed 2.0 record.
7. Coverage additions (§8).

**Future (defined hooks, not built now):**

- an evaluation engine against the Digital Twin, using §4.6 and the harness as its specification;
- ontology mapping of entities and facts (`externalMappings`);
- SHACL or RUML export;
- a separate definition-extraction pipeline that fills `facts` and `entities`;
- cross-document derogations and references (target by document and element);
- more aggregate and date functions when a real document needs them.

## 13. Decisions for review

1. **Major version 3.0 with dual-read and an offline converter** (recommended), or an additive 2.1 (keeps both languages).
2. **Open-world evidence:** an unrecorded proof is unknown unless the data set declares its records complete. This is what Annex B B04 requires; it means a twin must record known absence explicitly.
3. **One level of nested exceptions in the schema** (all cases so far), relaxable later.
4. **Whether to send a compact document vocabulary to every chunk** (more consistent names, about 1–2 k extra input tokens per call).
5. **9.2.1 "drei Wiederholungen":** at least three or exactly three. The prototype reads "at least" and records the ambiguity. The extraction must not decide this silently.
6. **Where this proposal and the harness should live** in the repository (`Documentation/` and `backend/tests`), and on which branch, once you approve.

**Decided** (review of this proposal):

1. Major version 3.0, with dual read and an offline converter.
2. Open world: missing data is unknown.
3. One level of nested exceptions, with cancellation semantics. A deeper structure is written as `unresolved`, never flattened.
4. A compact shared vocabulary is sent with every part, and its token cost is measured ([rule-json-3.md §8](rule-json-3.md#8-measurements)).
5. Ambiguous cardinality is kept as an ambiguity that a person must resolve.
6. This document and the reference documentation are in `Documentation/`. The harness and fixtures are in `backend/tests/rule_json_v3/`. The work is on `feature/rule-json-v3`.
