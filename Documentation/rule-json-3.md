# Rule JSON 3.0

**Status: the only active format.** Every extraction writes a Rule JSON 3.0 rule set, and every reader (API, review, export, reprocessing, CLI, frontend) reads only 3.0. There is no version setting. Rule JSON 2.0 is retired: its schema is kept as a historical artifact, and jobs extracted as 2.0 are handled as described in [§6](#6-historical-rule-json-20-jobs).

The design and the decisions behind it are in [rule-json-3-proposal.md](rule-json-3-proposal.md). The retired 2.0 format is summarised in [rule-json.md](rule-json.md).

| Part | Where |
|---|---|
| Schema | `backend/schemas/rule-json/3.0/rule.schema.json` (historical 2.0: `backend/schemas/rule-json/2.0/rule.schema.json`, not read) |
| Schema loading, detection of a stored 2.0 file | `backend/src/odos/rule_json/schemas.py` |
| Model helpers (sources, parents, scopes, targets) | `backend/src/odos/rule_json/model.py`, `units.py`; the source text and its quantities as the checks read them: `source_text.py`, `source_units.py`; document-type profiles: `document_profiles.py` |
| Deterministic validator and coverage | `backend/src/odos/rule_json/validate.py`, semantic review checks in `semantics.py` |
| Extraction (prompt 20, repairs, names, vocabulary, merge, revision, correction) | `backend/src/odos/llm/extraction/runner.py`, `prompt.py`, `recovery.py`, `answer_names.py`, `vocabulary.py`, `incremental.py`, `correction.py`, `verification.py` |
| Source fidelity, meaning, completeness, statement coverage and review classification | `backend/src/odos/rule_json/fidelity.py`, `meaning.py`, `completeness.py`, `statement_coverage.py`, `classification.py` |
| Shared pipeline (Bedrock client, input views, planning, context, results, reprocessing) | `backend/src/odos/llm/` (`bedrock.py`, `model_output.py`, `errors.py`, `inputs/`, `chunking/chunk_planner.py`, `chunking/scope.py`, `chunking/selection.py`, `extraction/request_context.py`, `extraction/results.py`, `extraction/replay.py`) |
| Review hashing and export | `backend/src/odos/rule_json/review.py`, used by `backend/src/odos/rule_reviews.py` |
| Reference semantics (test oracle only) | `backend/tests/rule_json_v3/oracle.py` |
| Frontend | `frontend/src/demo/rule3.ts`, `Rule3View.tsx`, `ruleEdit.ts` (`editableFields`), `ruleResults.ts` |

## 1. The model in one example

A 3.0 file is a **rule set**. Its root carries:

- the document;
- the shared vocabulary (`entities`, `facts`);
- the `scopes`;
- the `rules`.

Rules name facts. They do not redefine them. The example below is from the fictional test specification:

```json
{
  "schemaVersion": "3.0",
  "document": { "id": "spec", "language": "de", "type": "technical_standard" },
  "entities": { "stair": { "label": "Treppe", "is": "access_component" }, "step": { "label": "Stufe" } },
  "facts": {
    "stair.steps": { "label": "Stufen", "type": "collection", "items": "step" },
    "step.riser_height": { "label": "Steigung", "symbol": "h", "type": "quantity", "unit": "mm" },
    "step.tread_depth": { "label": "Auftritt", "symbol": "a", "type": "quantity", "unit": "mm" }
  },
  "scopes": [{ "id": "scope-document", "governs": "document", "subject": "access_component", "when": { "...": "..." }, "src": ["doc/c-1"] }],
  "rules": [
    { "id": "r-5.2.2", "type": "requirement", "modality": "must", "subject": "stair",
      "text": "Für jede Stufe muss 790 mm ≤ 3 × h + a ≤ 850 mm gelten (Gleichung (1)).",
      "require": { "op": "all", "over": "stair.steps", "as": "$s", "args": [
        { "op": "between", "bounds": "[]", "args": [
          { "value": 790, "unit": "mm" },
          { "op": "+", "args": [{ "op": "*", "args": [3, { "fact": "$s.riser_height" }] }, { "fact": "$s.tread_depth" }] },
          { "value": 850, "unit": "mm" } ] } ] },
      "src": ["doc/c-5/c-5_2/c-5_2_2", "doc/c-5/c-5_2/c-5_2_2/f-1"] },
    { "id": "d-6.1.3", "type": "derogation", "subject": "stair_ladder",
      "text": "Gleichung (1) gilt für Modell-Stufenleitern nicht.",
      "target": { "element": "doc/c-5/c-5_2/c-5_2_2/f-1" }, "effect": "not_applicable",
      "src": ["doc/c-6/c-6_1/c-6_1_3"] }
  ]
}
```

In 2.0, the formula needed an invented intermediate fact, with its bounds kept in descriptions. Its derogation disabled the record that contained it. In 3.0, both are explicit and checkable.

### Constructs

**Expressions.** One language serves conditions, requirements, formulas and thresholds. It has:

- literals, quantities `{value, unit}`, dates and ISO durations;
- `{fact}`;
- arithmetic: `+ - * / min max abs`;
- comparisons: `== != < <= > >=`, and `between` with explicit `bounds`;
- `in` and `not_in`;
- `and`, `or`, `not` and `known`;
- aggregates: `all`, `any`, `none`, `count`, `sum`, `min` and `max` over a collection, using `over` and `as`;
- `lookup` over a table;
- `cases`.

**Leaves for what is not a measurable fact:**

- `evidence`: a record with the items it must state, an issuer, and `assess`.
- `action`: an actor, a recipient, and `within` / `for` / `before` / `from`.
- `judgement`: an assessment by a person.
- `unresolved`: wording that could not be expressed, with a reason.
- `{rule, is: applicable|met}`: a reference to another rule.

**Rules.** A rule has a `type`: `requirement`, `definition` or `derogation`.

- A requirement has a `modality`: `must`, `must_not`, `may`, `should` or `should_not`. For `must_not`, `require` states the forbidden state.
- A rule also has a local `when`, its `scopes`, `references`, and one `text` sentence.
- `src` is allowed on every node.

**Exceptions** have one of four effects:

- `not_applicable`;
- `replace` (needs `require`);
- `alternative` (needs `require`);
- `review`.

An exception may contain exceptions one level deep, and these can only cancel it. A deeper structure has to be written as `unresolved`. It is never flattened.

**Derogations** target one of two things:

- a rule, optionally a node of it by `id`;
- a Legal JSON element, which reaches only the rules whose *primary* source is that element.

**Scopes** are declared once and govern the rules below their element, as follows:

- `governs`: `"document"`, one element, or a list of elements. `except` lists provisions inside `governs` that the scope does not reach ("for X only § 5 and Annex 1.3 apply": governs `"document"`, except those two, `unless` X).
- `subject`, `for`, `when`, `unless`. `for` is the class of objects the scope restricts; other objects are not restricted by it ("for X the document applies only if Y": `for` X, `when` Y). For the objects it restricts, the governed rules are not applicable if `when` is false or an `unless` entry is true.
- A scope governs a rule if the rule's primary source lies in a part of `governs` and in none of `except`, and the rule's subject is the scope's subject, a subtype or a supertype of it, or linked to it by a declared relation of the rule's subject (`bildschirm.arbeitsplatz`, items `arbeitsplatz`); the scope is then decided for the related object. Without that relation the scope cannot reach the rule; the validator reports it (`scope_without_rules`) and nothing is assumed.
- Every scope that governs a rule must hold. A scope that cannot be decided leaves the rule's applicability unknown, never false, compliant or not applicable.

**`review`** is written by the system:

- `status`: `draft`, `reviewed` or `approved`;
- `origin`: `llm`, `migrated` or `handwritten`;
- `ambiguities`: strings, or `{about, text, node}` objects. Every ambiguity requires human review. Ambiguous cardinality ("drei Wiederholungen") is kept as an ambiguity and is never decided silently.

**`reading`** (optional, on a rule and a scope) holds the words of the cited source that the logic was read from, as verbatim quotes ("…" may stand for words left out):

- `modal`: the words that carry the modality ("ist unzulässig", "shall");
- `conditions`: one quote per condition or trigger ("wenn …", "auf Verlangen");
- `exceptions`: one quote per exception or alternative;
- `exclusions` (scope only): one quote per excluded case.

It is provenance at phrase level, written by the extraction before the logic. It is never evaluated and changes no rule's meaning; a rule without it is valid. The validator compares it with the source and with the logic (§3, source fidelity).

## 2. Semantics

The semantics are three-valued: true, false and unknown, using Kleene logic.

- **Open world.** A fact that is missing, or evidence that was not recorded, is **unknown**, not false.
- **Applicability.** A rule applies when:
  - its scopes and its `when` hold, and
  - no `not_applicable` exception or derogation applies.
- **Requirements.** A `may` rule is never a non-compliance. `should` and `should_not` are recommendations.
- **Exceptions.** An exception applies while its `when` holds and none of its nested exceptions applies:
  - `replace` substitutes the requirement or the targeted node;
  - `alternative` adds another way to comply;
  - `review` hands the decision to a person.
- **Judgement and unresolved.** `judgement` and `unresolved` evaluate to unknown, with "needs a person".

Proposal §4.6 is the normative description. `backend/tests/rule_json_v3/oracle.py` implements it as an **isolated test oracle**. It is not a production evaluation engine, and no module of the application imports it.

## 3. Validation

`odos.rule_json.validate.validate(ruleset, legal=None)` checks a rule set deterministically. Every finding has a `category`, a `code`, a `message`, a `rule`, a JSON pointer `path` into the rule, and an `element` where one is known.

| Category | Meaning | Examples (number of codes) |
|---|---|---|
| `invalid_logic` | The rule cannot mean what it says. It blocks acceptance and export. | schema, undeclared fact, dimension mismatch (`>= compares length, mass`), unknown unit, always-true/false, a duty whose `require` is a constant, a membership test against an empty list, empty interval, unbound `$var`, self-disabling exception, cycle, unknown rule or scope, a requirement its own scope excludes (44); since 2026-12-04 also a missing scope, an exception that negates its requirement and an exception or derogation that can never apply |
| `source_mismatch` | The source does not support the rule. | unknown element or sentence, a source value missing from the cited text, a description-only requirement, uncited normative text, text only a rejected candidate cites (6) |
| `potential_issue` | Worth a look. | duplicate, conflict, redundant derogation, possible synonyms, unused fact, lookup gap, modality vs wording, `known` of a relation; the semantic and source-fidelity checks below (37); since 2026-12-04 the applicability and completeness checks below |
| `human_review` | A person must decide. | judgement, evidence assessment, unresolved, review exception, ambiguous or unresolved derogation target, competing replacements, ambiguities (8) |

The semantic checks (`semantics.py`) look for structure the logic does not carry. They are advisory and never change a rule:

| Code | Flags |
|---|---|
| `restates_rule` | a rule that repeats the requirement of a provision it cites (an annex or table restating a clause). Only the restatement is flagged: the one with fewer exceptions, else the later ID. |
| `exception_and_derogation` | an exception and a derogation that come from the same provision: one provision written twice |
| `unconditional_derogation` | a derogation without `subject` whose `when` is missing or literally `true`: it changes every case of its target |
| `cardinality_fixed` | a cardinality the model marked unclear but still wrote as `== n` |
| `quantifier_not_expressed` | "jede / alle / every / each <noun>" in the sentence, while the logic checks one value of another subject (only for value checks, not duties to act or prove; `min`/`max` over the collection state "every" as well) |
| `part_without_whole` | a rule about a part (the `items` of a `collection`) beside rules about the whole in the same provision, without an `all` over the whole. It is flagged only when one of these holds:<br>• the wording ties the part to its whole ("jede Stufe der Treppe");<br>• the part belongs to several unrelated kinds of whole, so the rule would hold for parts of the wrong one.<br>A part of the only kind of whole needs no aggregate (since 2026-12-04), and the one who must act for an object (`actor`) is no whole of it (since 2026-12-23) |
| `alternative_not_integrated` | wording that allows another way to meet or prove a requirement ("darf … nachgewiesen werden", "genügt", "may be demonstrated"), written as a rule of its own instead of an `alternative` exception. Ignored: negated wording, "den Anforderungen genügen" (to comply), and a requirement that already holds the alternatives (`or`, `cases`, a lookup) |
| `defined_twice` | a second definition of a term or fact that already has one ("Bauart" written as a second definition of the structure it belongs to). The finding names both ways out: a further case of one definition belongs into its `cases`, another term gets a name of its own |
| `list_not_in_logic` | a rule, exception or scope that cites three or more items of one list while its logic holds fewer than half as many conditions and nothing `unresolved`: the list was replaced by one summarising fact |
| `condition_as_requirement` | a duty whose required value the wording states only after a conditional conjunction ("bleibt außer Betracht, wenn … nicht mehr als 1,50 m"), also in a list whose introduction ends with one: the condition of a permission written as a `must` |
| `condition_not_in_logic` | a sentence (the cited one or the rule's own) that opens with a conditional conjunction ("Wenn …, muss …"), while the rule has no `when`, exception, case, `unresolved` part or `condition` ambiguity |
| `applicable_as_requirement` | a requirement that another rule "is applicable" (`{"rule": …, "is": "applicable"}` inside `require`): the other rule's own condition decides that and no conduct can fulfil it. Where the wording demands that the other rule is complied with ("eines der Verfahren nach den Absätzen 2 bis 4 durchführen"), it is `is: met`. As a condition (`when`) it is not reported |
| `fact_of_whole`, `rule_of_whole` | a fact, or another rule's outcome, of the object the subject is a part of, read without a declared relation from the part to the whole. Readable, so not invalid; a person confirms which whole is meant. The RUML validation reads it from the one object whose collection holds the part (ruml-validation.md 4.2) |
| `overlapping_scope`, `scope_without_rules` | two scopes for the same part and subject; a scope whose subject no requirement is about; a restricting scope (a condition, an exclusion or a class) while requirements of its part are about objects it cannot reach (another kind of object without a declared relation): those rules would apply to objects the text excludes. The same requirements out of reach of several restricting scopes are one gap: reported once, on the scope that leaves the most out of reach, naming the others (since 2026-12-05) |
| `scope_class_without_condition` (since 2026-12-12) | a scope names a class of objects (`for`) without a condition or exclusion: every object outside the class stays in scope. Where the cited wording restricts the document to the class ("ausschließlich für", "only to"), the class is moved to `when` after the merge (`exclusive_class_as_condition`, listed under `scopeClassesAsConditions` in the integration report); otherwise the finding is sent to the correction step |
| `scope_relation_ambiguous` | a scope reaches a rule through more than one declared relation; the first by name is used |
| `negated_prohibition` | a `must_not` / `should_not` whose forbidden state (its `require`, or that of a `replace` / `alternative` exception) is a `not`: the rule requires what the text forbids ("dürfen nicht angerechnet werden" as `must_not` of "not angerechnet"). Silent when the rule's sentence forbids an absence ("ohne", "without") |
| `inverted_limit` | a prohibition that forbids the side of a limit its wording permits (since 2026-12-23 also a duty that demands the side its wording rules out): a comparison with a literal that the cited wording states, in the same clause, as a maximum ("höchstens", "nicht überschreiten", "at most") or minimum ("mindestens", "at least"), e.g. "darf 15 m nicht überschreiten" as `must_not` of `<= 15 m` |

**Source fidelity** (`fidelity.py`, run by `validate` when the Legal JSON is given). A rule can be valid and still wrong. These checks compare, without a model, three things that must agree: the wording a rule cites, its `reading`, and its logic. All findings are `potential_issue`; nothing is repaired.

| Code | Flags |
|---|---|
| `quote_not_in_source` | the reading quotes words the document does not contain (an invented condition or exception) |
| `quote_outside_sources` | the quoted words are in the document, but not in the text the rule cites |
| `condition_not_grounded` | a condition of `when`, of an exception or of a scope (`when`, `unless`) names nothing the cited wording names: an applicability restriction the text does not state. Inflected and compound forms of a literal count as named |
| `condition_not_in_logic` | the reading quotes more conditions than the logic has places for; or the cited wording has a conditional clause, a trigger ("auf Verlangen", "where necessary") or an exception that no quote covers and the logic does not hold. A prohibition may state the sentence's condition as its forbidden state |
| `condition_only_quoted`, `exception_only_quoted` (since 2026-12-24) | the reading quotes a phrase that is a condition or an exception by its own words ("vor dem Verleih", "if the hall is let", "ausgenommen …"), and nothing of the logic names anything it says. Reported in place of `condition_not_in_logic` and `exception_not_in_logic`, which only count places |
| `condition_only_as_question` | the rule asks an open question about a condition of its wording but holds none in its logic, so it applies in every case |
| `exception_not_in_logic` | the reading quotes more exceptions or alternatives than the rule has |
| `modality_wording` | the modal words do not carry the rule's modality: a permission or convention written as a duty, a recommendation without recommending words, a prohibition without prohibiting words |
| `reference_as_duty` | the words quoted as modal only point to another text ("siehe", "see also"): the sentence demands nothing by itself. For the reviewer, not a reason for a second request |
| `convention_as_duty` | the wording says what is disregarded or not counted when something is measured ("bleibt außer Betracht", "is not counted"): a definition of what is measured, written as a duty. Wording governed by a verb of permission ("dürfen nicht angerechnet werden") is a prohibition and is not flagged |
| `exclusion_unresolved` | an exclusion of a scope is kept as text, so every rule the scope governs is "applicability unknown" for every object |
| `boolean_for_object` | a duty reduced to one yes/no fact that names an object the rule set declares: a summarising fact in place of a requirement on that object. Silent when the wording only demands that there is such an object ("muss … besitzen", "shall have") |
| `qualifier_not_in_logic` (since 2026-12-12) | the wording limits the demanded object by a qualifying word before a noun the logic names ("objektspezifischer Nachweis", "a written record") and no fact of the logic carries that word: the logic then accepts every such object. Words that say nothing about the kind ("solche", "zusätzliche", "erforderliche") and words of the subject's own name are not counted. The qualifier is also found at the start of a sentence ("Jede zugängliche …"). Sent for correction only when the source check confirms it |
| `necessity_not_in_logic` (since 2026-12-23) | the reading quotes "falls erforderlich", "where appropriate" as a condition, and the rule has neither a condition nor an open question for it: it demands in every case what the text leaves to an assessment |
| `exception_left_out` (since 2026-12-23) | the cited wording names an exception ("es sei denn", "ausgenommen", "except", "unless"), and neither the reading nor the logic of any rule that cites it has one. An exception may stand in the logic in any form: as a negated condition, in a table of cases, as an exception of an exception or as a rule that takes precedence. Since 2026-12-24 also reported beside a missing condition of the same rule, so that one answer can correct both |
| `restriction_as_permission` (since 2026-12-23) | the wording permits something only under a condition ("ist nur … zulässig", "may only"), and the rule is a permission, which nothing can violate |
| `value_not_stated` (since 2026-12-23) | `source_mismatch`: the logic holds a number that no text the rule cites or refers to states: made up, or taken from another provision without naming it. Read generously: items and introductions of the cited text, other units, percentages, fractions, number words, ranges and periods count as stated. On 61 stored runs it reported four rules. |

A reading that quotes a sentence denying that something satisfies the requirement ("… genügt nicht", "erfüllt diese Anforderung nicht", "is not sufficient", "does not satisfy") as an exception is not counted: such a sentence confirms the requirement (since 2026-12-04).

**Applicability and completeness** (`completeness.py`, since 2026-12-04, after the benchmark of 2026-12-03). Valid rule sets were still wrong in ways no earlier check named. These checks name them; none repairs anything. The word patterns are German and English; an applicability provision is found by its heading ("Anwendungsbereich", "Geltungsbereich", "Scope") or by a sentence in which the document names itself ("Diese Verordnung gilt für", "This Regulation applies to"). Nothing names a document.

| Code | Category | Flags |
|---|---|---|
| `scope_missing` | invalid | an applicability provision among the extracted provisions that no scope cites. Without the scope every rule applies to every object, so a check could report compliance for an object the document does not cover. The export is refused until a scope cites it (`review.export` checks against the provisions the extraction covered) |
| `applicability_not_selected` | human review | a selection left out the applicability provision that governs it (the provision is in the document's first part or in the part of a selected element), no scope cites it and some rule of the selection is reached by no scope. Recitals, the preamble, the closing formula and titles that only refer to the applicability ("Produkte, die in den Anwendungsbereich dieser Verordnung fallen", "within the scope of") are not applicability provisions (since 2026-12-05). The rules of the selection then carry no scope. Reported once for the rule set, shown in the extraction status and written into the export (`_generation.review.applicabilityNotSelected`), so that "no scope" is not read as "applies everywhere". Not `scope_missing`: the provision was not part of the request |
| `general_text_not_selected` | human review | the same for a general text above the selected provisions that says when they apply or what may stand in for them ("Die Pflichten dieses Anhangs gelten nur, wenn …", "The following requirements apply as a rule …"), when no rule or scope cites it. The request already holds it as `governingText`; the note is for the case that no rule took it over. Reported once per general text, with the number of rules below it |
| `scope_governs_own_provision` | potential | a scope whose `governs` is only the applicability provision itself: it reaches no requirement outside it |
| `scope_allow_list_missing` | potential | the cited wording lets only certain provisions apply ("gelten nur", "only … apply"), but the scope has no `except` |
| `scope_condition_without_class` | potential | the wording states a class of objects a restriction is about ("für … nur …"), and the scope has that class as `when` without `for`: nothing would apply to any other object |
| `exclusions_incomplete` | potential | a scope cites an exclusion list, and items of it are no entry of `unless` (one entry per excluded item, each with its own `src`); for a list of provisions that still apply, one `except` entry per provision |
| `exclusion_not_stated` | potential | an `unless` entry cites only text that excludes nothing: an applicability restriction the text does not state |
| `exclusion_fact_as_condition` | potential | a yes/no fact that a governing scope names as an exclusion is read as a (not negated) condition of the rule: what it opens applies only to objects outside the scope, or one fact carries two meanings |
| `exception_negates_requirement` | invalid | a `not_applicable` or `replace` exception whose condition is that the requirement is not met (for a prohibition: that the forbidden state holds): it releases exactly the violations |
| `exception_never_applies`, `derogation_never_applies` | invalid / potential | the exception's (the derogation's) condition contradicts the condition of the rule it changes: invalid when the logic contradicts (`x` and `not x`, `> 20` and `<= 20`), potential when yes/no facts state opposite sides of one value in their labels ("über 110 °C", "bis 110 °C") |
| `list_item_not_in_logic` | potential | a requirement cites the items of a list, its logic cites some of them by `src`, and a cited item is in none of its logic |
| `alternative_as_rule` (since 2026-12-12) | potential | a requirement whose condition is that another requirement of the same subject is not met, or two requirements whose conditions are one fact and its negation, where the wording offers the second as a permitted alternative ("sofern … nicht", "otherwise"): the first requirement then fails for every object that takes the alternative. The alternative belongs into the first rule as an exception with effect `replace` |
| `cases_without_default` (since 2026-12-12) | potential | a requirement that is only `cases` without `else` and without `when`: an object that meets no case has no requirement and no statement that the rule does not apply to it. Either a `when` that covers the cases or an `else`. Since 2026-12-30 also a table for the items of an aggregate (`all(doors: cases …)`): an item no case covers needs an `else` |
| `item_not_named` (since 2026-12-30) | potential | a fact of one of several items (`mat.rented`) read outside an aggregate, where the subject reaches the items only through a `collection`: the logic does not say which item is meant. What releases single items belongs into the aggregate, as `or` beside what every other item must meet. A fact reached through a `relation` (exactly one object) may be read directly |
| `convention_not_applied` | potential | a measuring convention ("bleibt außer Betracht") is defined, but no other rule (a requirement, or the definition of what one measures) reads what it defines |

Two existing findings reach further since 2026-12-04: `source_value_missing` also checks a **definition** (a convention kept as text, or with part of its values, in `means`; a number that names a class or section, "Unterklassen 1.1 und 1.2", is no value), and coverage counts an uncited sentence as possibly normative when it states a rule without a modal verb (a fused zu-infinitive, "ist eine Aufbauanleitung beizufügen"; a consequence clause, "…, so wird der Behälter … eingestuft"; a classification stated as fact). The 2.0 checks are unchanged.

Since 2026-12-30 these two rules decide what counts as missing. *Whose wording it is:* in a sentence that runs through a list, the items a rule does not cite are no wording of that rule, also when it cites the introduction together with its item (`list_coverage.other_items`; for every check that reads the cited text). *How a value is held:* "10 %" is also held by a factor of 1.1 or 0.9, "v. H." and "vom Hundert" are per cent, and a value given once more in brackets ("63 Pa (130 dB)", "72 Stunden (3 Tage)", "100 ppm (= 100 cm³/m³)") is no value of its own. It counts as given once more only if it is the same amount or the level of that sound pressure, or if the text says so; any other quantity in brackets is a limit of its own ("200 kPa (80 °C)"). "bar" is read as a pressure only as the symbol after a figure, not in "2 bar codes" or a product ("50 bar·L"). A value of the rule's **own** text that its logic lacks is `description_only`; `source_value_missing` stands for a value that only the cited passage states, or that the rule keeps where a person reads it (an open point, the label of a fact, a listed value). One value is reported once.

**Meaning** (`meaning.py`, since 2026-12-23). A rule can be valid, quote its wording correctly and still state the opposite, nothing at all, or more than its wording releases. These checks compare the logic of one rule with its own words by general properties of requirements; none knows a document, a term or a domain. All are `potential_issue` except the two marked invalid, where the logic alone shows it. The word patterns are German and English.

| Code | Flags |
|---|---|
| `restriction_inverted` | "may only X" with X as the forbidden state (or its negation as the required one), or a prohibition whose fact names what alone stays permitted |
| `negation_counted_twice` | the fact already holds every negation of the sentence ("steht nicht ohne Halterung") and the rule negates it once more, by its modality or by a `not`: it demands what the wording forbids. A fact that holds only one of two negations ("nicht geprüfte Seile dürfen nicht …") is right |
| `cannot_be_violated` (invalid) | the rule's condition already implies its requirement |
| `condition_always_met` (since 2026-12-24) | the condition is that another rule applies, and that rule has no condition, exception, scope or derogation of its own: the condition says nothing |
| `cannot_be_met` (invalid) | every object the rule applies to fails it: its condition contradicts what it demands, or an exception releases exactly the objects that meet it |
| `limit_boundary` | the wording and the logic put the limit itself on different sides ("exceeds 70" and `>= 70`) |
| `exception_wider_than_part` | an exception about one of several required parts releases all of them. Since 2026-12-30 also for the parts one item of an aggregate must meet ("a lift that takes a wheelchair and stops on every level"); a waiver is about what it waives |
| `exception_condition_missing` | an exception for every case, whose wording names a condition |
| `exception_without_effect` | an exception that requires exactly what the rule requires anyway |
| `alternative_voids_limit` | an alternative for every case that permits more than the requirement's own limit |
| `addition_as_alternative` | something named in addition ("on request also …") written as a way to comply instead |
| `special_case_not_excepted` | another rule of the same provision sets a weaker limit of the same thing for one case, and the general rule does not except that case |
| `waiver_not_excepted` | another rule of the same provision permits doing without what this rule requires. Since 2026-12-30 the finding names the exception that releases what is waived and no more: "a second X is not required" leaves one X required (`replace`), a waiver of one part leaves the others (`replace`), and "instead of X, Y is permitted" is an `alternative` |
| `either_or_not_in_logic` | the wording leaves a choice ("either … or"), the logic none |
| `criterion_not_stated` | a definition of a kind of object whose text names a value and that has no criterion, or only open wording. Not for a quantity: how it is measured is no criterion |
| `rest_not_stated` | a classification whose wording gives all other objects to one class, and whose logic does not |
| `several_as_one` | the wording speaks of several objects ("mehrere", "several"), and one is enough for the logic |
| `examples_as_duty` | the items of a list introduced as examples are each demanded |

**What a quoted condition may be held by** (since 2026-12-04). A `reading.conditions` entry is not counted as a missing place when the logic holds it elsewhere:
- a quantifier over the matching collection ("Bei jeder Stufe");
- the bounds of a comparison ("mindestens … und höchstens …", "Beide Grenzwerte sind eingeschlossen");
- a period with `for`/`within`;
- the wording of the duty (`action`, `evidence`, `judgement`, `unresolved`, `before`/`from`/`to`/`by`);
- the subject and its lineage;
- the words of the requirement's own conditions;
- the reference of a derogation ("Abweichend von Absatz 1").

Each branch of an `or` in `when` counts as one place. A quote is counted as missing when any of these holds:
- it contains a conditional conjunction;
- it states a number the logic lacks (cited provision numbers aside);
- it names a class the logic does not name ("Bei Sonderbauten").

Quotes are compared after unifying the multiplication dots (U+0387, U+2219, U+22C5, U+30FB → U+00B7). A modal quote may join passages with ";" or "…". A sentence reference that names its own element is that element.

The quote checks do not depend on the language. The lexical checks have German and English word lists; a document in another language is not checked by them. Nothing names a document or a document type. No finding means that these comparisons found no disagreement, never that the rule is correct.

`coverage(ruleset, legal, rejected=…)` counts:

- the sentences and elements that some rule cites as primary;
- uncited normative passages;
- coverage by category;
- node-level sources (`nodeSources`).

An uncited passage that holds no missing requirement is listed in `uncitedExplained` with a reason, not in `uncitedNormative`: `referenced` (a rule cites it as reference or context; text of any kind that a rule cites with role `reference` as completing it), `definition_used` / `declared` (a definition whose term is used; a table of symbols whose symbols are declared, also when a fact's label carries the symbol), `reference_list` (a table of references), `possibility` ("kann", "may"). `introduction` (the text that opens a list whose items are cited or reported on their own). Text that only a rejected candidate cites is in `citedOnlyByRejected` and gets its own `cited_only_by_rejected` finding: its requirement is not in the rule set.

**List items** (`rule_json/list_coverage.py`, since 2026-12-05). A list is often one sentence of the Legal JSON ("Im Sinne dieser Verordnung bezeichnet der Ausdruck 1. … 32. …" is one sentence over 33 elements). Citing one item therefore made the whole sentence "cited", and the other items could be missing without a notice. Each top-level list item (`number`, `letter`, `point`, `subpoint`, `numeral`, `item`, `listItem`, `dashItem`) is now a coverage unit of its own, identified by its element ID:

- An item counts as cited only when a record cites the item itself, an element inside it, or an element that contains it (the whole provision). A citation of the introductory text covers none of the items.
- When a top-level item is cited only through some of its nested items, each nested item that no record cites is reported on its own (`nestedIn`).
- Each item gets a `kind`, read from the wording of its list (its provision, introduction and parent item) and its own text: `definition`, `exclusion`, `scope`, `obligation`, `prohibition`, `permission`, `recommendation` or `requirement`. An item with none of these kinds (for example "besteht aus: a) …") is `descriptive` and is not counted as normative.
- An uncited normative item replaces its sentence in `uncitedNormative`. Its `uncited_normative` finding names the kind ("possibly missing definition (list item pt-7)"). An item that only a rejected candidate cites is listed in `uncitedExplained` (`cited_only_by_rejected`) and gets its own finding.
- `coverage.listItems` counts the items per kind and the uncited ones (`uncitedByKind`).

Detection is not extraction: a reported item is missing from the rule set until a new extraction or a person adds it. A cited item may still be represented incompletely.

**Statements of a cited passage** (`rule_json/statement_coverage.py`, since 2026-12-23). A passage counts as cited as soon as one record cites it, but it can hold several statements: "Labels shall be legible. Pictograms should be preferred." with one rule about legibility. A statement worded as a requirement, a permission or a recommendation is reported with the uncited passages (`coverage.uncitedNormative`, its entry has `statement`; finding `uncited_normative`) when no record that cites the passage quotes it in its `reading` or says it in its `text` or the labels of its facts. A passage cited by a rule without `reading` (written by hand, or by an early version) is not judged. This comparison uses words: it can overlook a statement that shares its words with another one.

A run of selected provisions is measured against those provisions only: `_generation.coverage.scope` holds their IDs (absent for a whole document), and the validator reads it from the stored rule set, so the review state reports the same passages as the run.

Existence. `known(x)` says that `x` is recorded, also when it is recorded as absent (`false`, `[]`). Used on a relation or collection it is no existence test: "there is a …" is `count` over it `>= 1`. Such a `known` is flagged (`known_relation`).

Scopes. A requirement whose own `when` implies an exclusion (`unless`) of a scope that governs it never applies: either the scope's wording does not state that exclusion or the rule's wording does not state that condition (`excluded_by_scope`, invalid). Implication is checked conservatively: a conjunct of the rule's `when` that equals the exclusion (a boolean fact and its comparison with `true` count as equal); a rule about a supertype of the scope's subject is not checked, since the scope restricts only some of its objects.

Aggregates. `over` names a collection, or a relation: a relation is a collection of at most one object, so `count` over it is 0 or 1 and `all` over a missing one holds vacuously ("ist eine Fußleiste vorhanden, muss ihre Höhe …"). An aggregate over any other fact is invalid (`not_a_collection`).

Stated values. A number in the cited wording must be in the logic as that number (245 is not 246); the same quantity in another unit counts (`1 m` = `1000 mm`). Only a fraction named in words ("ein Drittel") may be written rounded, or exactly as a division (`breite / 3`). Rules that share a sentence each hold their part of its values. Wording kept as `unresolved` may stand where a value is expected. An `alternative` exception may hold always (`when: true`, "darf auch …"); any other exception that always holds, and a duty or alternative whose `require` is literally `true`, are invalid.

These are counts, not a quality measure. The validator never claims that a rule states its source correctly, and the CLI prints this.

## 4. Extraction (prompt version 21, workflow 6)

Prompt 21 (2026-12-24) names what no check of the logic can notice, after the requirements that seven graded runs had not stated correctly were read one by one: the label of a yes/no fact says all of what the wording demands; every object of a sentence gets its rule; a condition set by the half-sentence before counts; "only if" is neither a permission nor the requirement `true`; a quantity the text does not define by a formula has an open `means`. The correction request also says that a recommendation is a rule. The note on the context says what `governingText`, `appliesTo` and `incomplete` stand for: an item takes from the text above it the subject, duty, condition or exception it lacks.

Prompt 20 (2026-12-23) was written after 178 requirements of five documents had been graded against expectations frozen before. It names errors of meaning in valid rules where the rule is written: "may … only" is a duty with what follows as its content; a relaxation in a later sentence of a provision belongs to the requirement it relaxes; an exception of one part releases that part only; an addition is no alternative; a sentence about two objects binds both; a definition by enumeration or by classes has `means`; "mehrere" is a count with a comparison; the examples of a list are not each demanded; a form is one document whose fields are its content. The context note says what the definitions of the document are given for. The results are in [§11](#extraction-quality-2026-12-23-and-2026-12-24).

Prompt 16 differs from prompt 15 in one sentence of rule 9 (PROVENANCE): a sentence is cited with `{"element", "sentence"}` only when `sentences` lists it, and an element no sentence spans is cited by its ID alone. A live run had cited `…/abs-1/s1` for an Absatz without sentence entries (the unit could not be segmented), which the validator reports as `unknown_sentence`.

Prompt 17 (2026-12-12) says what the two object-valued fact types are: a `collection` is what an object has several of, a `relation` exactly one other object. Prompts up to 16 named both types without their difference and showed only relations in the examples; two live runs with ontology mappings then declared lists ("Rauchabschnitte", "Handläufe") as relations (12 of 18 relation facts were the `over` of an aggregate, 2 collections in all), which reads as at most one object (Aggregates, above) and is refused for a twin with several. Measured in a fresh run: see the campaign report of 2026-12-12.

Prompt 18 (2026-12-12) adds five instructions, each with a check that names the defect when the answer still has it: a permitted alternative ("sofern … nicht", "otherwise") is a `replace` exception of the requirement it replaces, never a second rule (`alternative_as_rule`); a word that says which kind of the demanded object is meant stays in the logic (`qualifier_not_in_logic`); an enum lists every value the document names for the term; `cases` without `else` needs a `when` that covers them (`cases_without_default`); a fact of another object is read through a declared relation, never bare (`fact_of_other_entity`).

`backend/src/odos/llm/extraction/runner.py` uses the shared document pipeline of `backend/src/odos/llm/` (also used by the Legal JSON and LLM-input tooling):

- profiles;
- parts processed in parallel (at most 4);
- the Legal JSON input builder, with cross-reference, incoming-exception, scope and definition context;
- Bedrock and status reporting;
- quote repair;
- raw responses and per-part diagnostics.

Specific to Rule JSON 3.0:

- **Prompt.** The system prompt is compact (`prompt.py`): 11 rules, language and profile notes, the schema of the answer without descriptions, and two invented examples.
- **Read, then formalise.** Every rule and scope first quotes the words that carry the modality, each condition, each exception and each exclusion (`reading`), then writes the logic, each quote in exactly one place. The model separates subject, actor, modality, conditions, requirement, exceptions, alternatives and evidence inside the record it writes; no intermediate artifact and no extra request is needed, and the quotes are what the deterministic source-fidelity checks compare (§3).
- **Write forms** (`extraction.write_forms`). These forms exist only in the model's answer, because the model got their plain form wrong. The system rewrites them before validation; none is part of the schema on disk:
  - `forbid` in place of `require` states the forbidden state of a prohibition. A `must` / `should` with `forbid` becomes `must_not` / `should_not`.
  - `{"op":"exists","over":X}` says "there is a …" and becomes `count` over `X` `>= 1`; written with `as` and one condition on the item, the condition is kept (`args`: [condition]).
  - `{"op":"count","over":X,"as":"$i"}` without `args` counts every item: it becomes `args`: [true]. The schema of the answer shows `as` for every aggregate and now also `args`; the validation schema requires `args` (benchmark of 2026-12-14: 41 of 54 rejected rules were this form).
  - `{"value": 0.15}`, a number written as a quantity without a unit (the factor in "max(360 mm; 0,15 × H)"), becomes the plain number `0.15`. The schema's Quantity requires a unit, and the whole rule used to be rejected for it (benchmark of 2026-12-09, issue #151).
- **Declarations.** Every entity and fact the answer declares is checked against the schema, its name included (a fact is `entity.property`). One that fails is left out and listed in the part's `declarationsRejected` (a rule using such a name already fails the rule schema and is rejected with its reasons). A saved rule set therefore always validates against the set schema (benchmark of 2026-12-09: a fact `abschrift_verlangt` without its entity had made the whole EMC rule set invalid).
- **Repairs of an answer** (`recovery.py`, since 2026-12-23). A rule that is not valid Rule JSON is lost as a whole, although many such rules leave no doubt about what they say. Exactly these forms are rewritten before the schema check: one operand or entry without its list; several sources on a node, which holds one; `elementId` for `element`; an open point under a heading the format does not list; a detail the format has no key for, kept in the label; a limit written as the definition of a fact although the quoted modal words are a duty; a recommendation whose quoted modal verb binds in this type of document (since 2026-12-30: the "soll" of a German statute, `ExtractionProfile.binding_modals`; "sollte" and the "soll" of a standard stay as they are); "above the limit A, otherwise B" with B as an exception outside the rule's own condition; a fact without its object that only records about one object read; one ID given to several rules; the one who must act (`actor`) named as the subject too, in a rule that reads only facts of one other object (read as a rule about that object); a value (a text, a number, a date) where a requirement must be true or false (read as "this value is stated"); an undeclared fact that every rule reads as yes or no; a number compared with an enum that lists it as text. A repair never decides between two readings. Where it reads the answer rather than its form, it leaves an open point on the rule, so the rule is not shown as free of findings. `integration.answerRepairs` lists every repair. What an answer cites on a node that holds one source only moves to the rule's `src` with role `reference`. A fact declared by a repair is a guess: any declaration of it in another part or in the vocabulary goes first. A value of a wrong type (a list where a name must stand) costs only its own rule.
- **Calls per part** (`maxModelCalls`, 1, 2 or 3):
  - **1 call:** extraction, then every deterministic check. Nothing goes back to the model.
  - **Up to 2 calls** (since 2026-12-23): extraction → checks → one correction, sent only when a check shows a decisive problem (`correction.to_send`): a record that is not valid or was rejected, logic that states something else than its wording (`DECISIVE`), a passage no rule states, a missing scope. A part without such a problem costs one call. Findings that only ask a question are not sent. The dialog preselects this setting, the one that was measured ([§11](#extraction-quality-2026-12-23-and-2026-12-24)); API and CLI default to one call.
  - **Up to 3 calls:** extraction → `json_repair` only if the answer is unreadable → source check → one correction. When a repair has used a call, the last call goes to the correction if the deterministic checks already name a problem, and to the source check otherwise.
- **Which object is the answer** (`model_output.parse_model_output(…, answer_object=True)`). A model that reasons first writes prose around the JSON: a number pair, a quoted piece of logic, a draft and then the answer it means. Only an object with a `rules` list is an answer, and the last complete one of the reply is used (`answerObjects` in the report when there was more than one). An object that starts a line, carries `"rules": [` and does not decode is a broken answer: the reply is unreadable and the repair request is sent; nothing inside it is taken for the answer. The source check is read the same way (the last object with a `findings` list). Added after the benchmark of 2026-12-03, where a number pair was read as two rules and a part was lost.
- **Answer format** (prompt 14). The extraction, the repair, the correction and the source check each say that the whole reply is one JSON object, from its first character `{` to its last `}`, without analysis, code fence or a second version; the user message of an extraction says it once more in its first line. A reply that revises itself after its JSON ("Wait, …", "let me fix", "ich muss … korrigieren") without a complete revised answer is unreadable; prose, a number list or a broken object is never read as a result.
- **Source check** (`verification.py`). A second, independent reading: the model gets the source of the part as `id: text` lines and the rules without review metadata, no schema and no extraction instructions, and returns defects of a fixed list (`missing_condition`, `invented_condition`, `reversed_polarity`, `wrong_modality`, `incomplete_exception`, `missing_requirement`, `wrong_value`, `vague_fact`, `wrong_subject`), each with the words of the source that show it.
  - A finding counts only if it is grounded: it names a rule or scope of the part and a defect of the list, and its quote stands in the part's source. Anything else is dropped and counted.
  - A grounded finding is a claim to check, never a verdict. It becomes a correction requirement, or, if no correction answers it, a question on the rule (`review.ambiguities`, "Source check by a model (a claim to check, no proof): …").
  - No finding is no confirmation. Nothing marks a rule as verified.
  - What became of it is always stated per part (`sourceCheck`: `performed`, `unreadable`, `not_sent`, `skipped`, `not_planned`) and for the run (`workflow.sourceCheck.failed`, `notPerformed`). With three calls, a part without a usable source check has a notice ("checked only by the deterministic checks") and the run is `completed_with_issues`.
- **Correction** (`correction.py`). The request names the rules and scopes with problems: schema errors, invalid logic, the correctable findings of the semantic and source-fidelity checks, and the grounded findings of the source check, each with its path and what a correct form must hold. Cross-part findings are excluded, and a missing source value is not sent for a rule that cites text of another part. The reply is a patch: only those records, each complete, the declarations it adds, and `unchanged` for records the model stands by. A correction is a candidate; since the conservative policy of 2026-12-05 ([root causes §17](rule-json-3-root-causes.md#17-conservative-correction-policy-and-final-offline-verification-2026-120405)) only a *technical repair* is applied automatically: what the record states stays the same once its documentary fields (`src`, `reading`, `text`, `title`, `review`) are set aside and units are written canonically, and its primary sources stay the same unless a source problem was named. A correction of a schema-rejected original and a new scope for `scope_missing` are taken too, marked "Written anew". A rewrite of the documentation that drops content words of the provision (its sentences and the titles around it) from the human-readable `text`, or a quoted condition or exception from `reading`, is no technical repair (`correction.narrowed`, since 2026-12-05): it can make the text match a logic that misses part of the provision, so it is a suggestion ("human-readable wording", "quoted conditions or exceptions"). Every other valid correction — subject or actor, scope, modality, conditions, exceptions, values, relations, requirements, additions included — is a `suggested` outcome: the original stays byte for byte with its findings, and the correction is kept in `_generation.correctionSuggestions` (what it changes, which problems it would resolve, the declarations it needs) and shown on the rule or scope in the review, where "Edit with suggestion" opens the editor with it. A schema-invalid correction is `rejected` with its reasons. The guards below decide whether a correction is rejected or may be offered at all; a candidate is offered (or, for a technical repair, applied) only if it
  - is valid and has no invalid logic or correctable finding that the original did not have;
  - resolves at least one named problem;
  - does not regress: no value, condition, exception or source is dropped and neither modality nor type changes unless a named problem says so, and no comparison, collection, relation or requirement on another object is replaced by a newly declared yes/no fact.
  - Since the stabilization of 2026-12-04 (`correction.regression`, `condition_regression`) a correction is also refused when it changes what a scope reaches (`governs`, `except`, `for`) without a finding that names that form; drops a conditional clause the provision states, or moves it between `when` and the requirement; replaces a requirement by `true` or by the bare existence of an object; has fewer requirement leaves; loses a fact the provision names at its place (a renamed fact is no loss); or reverses a negation or the side of a limit. A refused correction keeps the original record and its findings stay visible.

  Since 2026-12-04, a finding of a word pattern (`condition_not_grounded`, `exclusion_not_stated`, `modality_wording`, `convention_as_duty`, `condition_not_in_logic`, `condition_only_as_question`, `exception_not_in_logic`, `boolean_for_object`, `list_item_not_in_logic`, `exclusions_incomplete`) counts as confirmed only when a grounded source-check finding on the same record names a matching defect. An unconfirmed finding that would remove or reinterpret something is not sent; it stays on the rule for the reviewer. An unconfirmed finding that asks for something to be added is sent marked "unconfirmed" and permits no removal. A correction that drops quotes from its `reading` instead of stating them is refused (a quantifier the logic states as an aggregate, "bei jeder Stufe", may go). A `scope_missing` is answered by a new scope that cites the provision; it is taken when it resolves the finding and adds no invalid logic.

  Since 2026-12-12 a correction that passes these guards is **applied** in two cases and stays a **suggestion** for the reviewer otherwise: it repairs a record whose logic was invalid and is valid afterwards (`repairs`), or it only adds what a confirmed problem asked for (`completes`: a condition, an exception, a list item, a qualifier or a default case; every expression of the original is still in the correction, `adds_only`). A correction that reinterprets a valid rule is never applied on its own. A correction that makes an invalid rule valid may bring along findings that only ask a question about the wording (`condition_not_grounded`, `condition_not_in_logic`, `condition_only_as_question`, `exception_not_in_logic`, `qualifier_not_in_logic`); they stay on the rule. Relations a correction declares for a path are kept with it, also when the path's last step is declared by another part.

  Since 2026-12-23 a third case is applied: the original has a **decisive** finding (`DECISIVE`: a check of its logic, not a word pattern, shows that it states something else than its wording) and the correction resolves it, passes every guard and adds no other decisive finding (`corrects`). A rule may be split for it when its wording holds two (`MAY_SPLIT`). A passage no rule states is answered by a new rule or scope that cites it. Whatever changes what a rule states is marked on the rule as an open point that says what was wrong, and the original stays in the report (`replaced`). An unexpected error while a correction is weighed keeps the first answer.

  Since 2026-12-24 (after 48 applied corrections were read one by one: 40 better, 2 equal, 6 worse) three more guards hold. A problem that asks only for a case (`ASKS_FOR_A_CASE`: a missing exception, "where necessary") leaves what the rule requires unchanged, apart from another permitted way beside it, and "where necessary" is answered by one condition. Where it cannot be told that the case that was added is the one the wording names (other words, the opposite sense, a value the text does not state), the answer is kept as a suggestion (`case_guard.py`). An answer that brings a value the text does not state into a rule that is otherwise in order is refused. A fact declared again for the object it belongs to keeps the label of the one it replaces where the new label only leaves words out. A new rule for a passage nothing states quotes a word that demands something, not only "where necessary"; what it still leaves out of its wording stays on it as a finding. A reference to a rule that no record of the part has (`CROSS_PART`) is no longer asked about: the rule may be in another part, and only the merged rule set can tell.

  Since 2026-12-30 four more findings are decisive, because they name logic that leaves objects undecided or lacks a limit of its own sentence: `alternative_as_rule`, `cases_without_default`, `item_not_named` and `description_only`. The guards take the forms these findings ask for: an exception of single items may move into the aggregate of the requirement (what it cited stays cited); a definition in terms of itself may become the requirement it is; in "for small halls X is not required" the "not" is said of the duty, not of the small halls; and a condition or exception quoted anew that the text does not contain is left out of the `reading` instead of costing the whole correction.

  Otherwise the original stays, with its findings, and the report says why. `workflow.corrections` counts what was asked about (`requested`) and what became of it: `applied`, `suggested`, `rejected` by a guard, `declined` by the model, and `failed` requests, after which the first answer stands. Of the applied ones, `technical` were repaired in form only, `changed` state something else than before, and `added` rules or scopes were written beside them. Every other rule of the part stays byte for byte what it was. A candidate the schema rejected is taken when its correction is valid. The guards cannot tell whether an accepted correction is right, only that it is not one of the known ways of making a finding disappear.
- **System-owned fields.** The system sets `review.status = draft` and `review.origin = llm`. A candidate that fails the schema is kept in `_generation.rulesRejected`, with its reasons, its part and the candidate as the model wrote it. A reason names the schema branch the candidate was written for, not the last alternative of a union.
- **Names** (`answer_names.py`). Entity and fact names are ASCII snake_case written from the document's term, not translated (`treppe.lichte_breite`). A name the model wrote with umlauts or accents is transliterated (ä → ae, ö → oe, ü → ue, ß → ss), and every reference in the part's answer follows: subjects, facts, `items`, `is`, `defines`, `$var` bindings. Labels and texts are never changed. When two names would become one, nothing is renamed; the rule that uses the invalid name is rejected with the plain reason. `integration.identifiersNormalised` lists the renamings.
- **Single-operand groups.** `and` / `or` need two operands. A group with one operand and nothing else is read as that operand, and the rule gets a `condition` ambiguity, because the text may name a further alternative. A group with more keys is rejected.
- **Records of context.** A part is given text of other provisions as background. A rule or scope whose primary sources all stand outside the part's own text is set aside: the part that holds this text extracts it. It is kept with its reason among the rejected candidates (`kind` `context`; scopes: `integration.scopesOfOtherParts`) and counted in `counts.setAside`, not as rejected (rules since 2026-12-23; they were kept and only noted before).
- **Schema.** Every exception of a requirement names its `effect`. The exceptions of a derogation, and nested exceptions, can only cancel (`NestedException`).
- **Shared vocabulary.** Every part receives the vocabulary as compact lines, e.g. `step.riser_height: quantity mm "Steigung" h`. It is built from these sources, in order:
  1. the previous rule set of the document (for a revision);
  2. an optional seed file (`ODOS_RULE_JSON_VOCABULARY`);
  3. the definitions of the document itself: the parts with defined terms (a definitions provision or `definition` elements) are extracted first, and their merged names are given to all other parts (`workflow.strategy = "definitions_first"`, `vocabulary.waves`).

  No paid vocabulary stage exists: the first wave is the same requests, only earlier.
- **Merge.** The merge is commutative: its result does not depend on the order in which parts finish.
  - A declaration conflict is resolved by: vocabulary > majority > canonical order.
  - Each rule of a part whose declaration lost gets an ambiguity with `about: "term"`. Nothing is merged silently.
  - A fact whose rules cannot be read with the declaration that is kept (a length where that one says yes or no, the values of another scale) is another fact, in whatever way the rules read it. It gets a name of its own, `<name>_2`, with an open point on each rule that names it and the conflict in the report (`reason: "own name"`). Under the common name these rules would be invalid. A difference every rule can be read with (mm and m) needs no second name. The same holds for an object that a rule needs as a kind of something else, with the kinds in between, and for a property that would be read under the same name from another kind of object: no rule silently reads something else after a merge.
  - What a declaration leaves out and another one adds is no conflict: the supertype of an entity (`is`) and further values of an enum are added. Two lists of values under one name are one scale when they have a value in common (`integration.enumValuesShared`).
  - Names of one term are made one name (`integration.unifiedNames`): the same normalised label and declarations that agree. Entities must not name different supertypes; two supertypes on one line of descent (`gebaude` is a `bauliche_anlage` in § 2 and an `anlage` in § 61, and a `bauliche_anlage` is an `anlage`) are one statement at two levels of detail, and the more specific is kept. Facts of one entity need the same type, unit, values and items. A declaration that leaves out a key (`is`, `unit`) is less specific, not conflicting. The kept name is the vocabulary's, else the document term's, else the one most parts use. The rules of the parts must not tell the names apart: where each of two names has a word of the texts that neither the label nor the other name has (the "dimension" of the height and of the width), they stay two.
  - Relations and collections that lead to the same objects are one also where only the ending of the label differs ("Tür", "Türen"). One that no rule names is left out where the vocabulary links the same two kinds of objects already: with two of them a rule that names no way could be read through either.
  - Other synonyms (same label, symbol or concept code, but a different meaning) are reported, never merged. A `concept` that is a description rather than an IRI or code is ignored in conflicts and synonyms.
  - ID collisions get `-2`, `-3`, … in canonical content order. References follow the new IDs.
  - Identical scopes are deduplicated.
  - Since 2026-12-12 three declarations are completed after the merge, each reported and noted on the rules concerned: a relation a rule reads as a path (`a.b.c` with `b` a declared entity that has the fact `c`) and no part declared is declared as a relation to one object (`integration.relationsDeclaredBySystem`); a relation that the rules only count, quantify or read from the other end of a rule reference, and never read as one object, is declared as a collection, which says the same without the limit of one object (`integration.relationsReadAsSets`; the reviewed vocabulary is never changed); enums of one term (same property name and label on related entities) share one value list (`integration.enumValuesShared`).
- **Restatements** (`vocabulary.consolidate`). A requirement that only restates one it cites (an annex or table repeating a clause) is folded into that requirement: same modality, same shape of `require` and `when`, a related subject, no exceptions or ambiguities of its own, not referenced by another rule, and primary sources that are disjoint from or a subset of the original's. The original gains the restatement's sources and a `review.notes` entry. The folded candidate is kept in `integration.consolidatedRestatements` and `_generation.consolidated` (`counts.consolidated`). A restatement that differs in any of these points stays a rule and is flagged `restates_rule`.
- **References across parts** (`vocabulary.resolve_element_references`). A part cannot know the IDs of the rules another part extracts. When it names a provision by its element ID where a rule ID belongs (`{"rule": "doc/c-7/…", "is": …}`, also in `references`), the reference is resolved to the one requirement whose primary source is that element. When its `for` stops one relation short of that rule's subject, the path is extended if exactly one declared relation leads on to it. Anything else (no rule, several rules, several relations) stays as written and is reported (`unknown_rule`, `rule_ref_subject`). A reference with only a `citation` (the cited provision was not in the part's request, so the model could not know its element ID) gets the element when the whole citation names one provision of the document itself, by the citation formats of the request context (`Artikel 14`, `Anhang III`, `§ 1 Abs. 1 Satz 2`: the sentence is part of its Absatz; `extraction.link_citations`). A citation of another act, a list, a range or an annex section of an EU act (`Nummer 2.1`) stays as written. Each resolution is listed in `integration.ruleReferencesResolved`. When a document is extracted again, references of the new rules and scopes that no rule of the run answered are resolved against the previous rules as well (`_generation.incremental.resolvedReferences`).
- **Entities no part declared.** An entity that rules use but no answer declares is declared by the system with a label made from its name, and listed in `_generation.entitiesDeclaredBySystem`.
- **Selected provisions.** A run of selected provisions packs them into requests of up to four, in document order (`odos.llm.chunking.selection`), instead of one request per top-level clause. Its coverage, per-part status and validation are limited to the selected provisions. The definitions-first wave applies only when the defining provision is in another request than the provisions that use it.
- **Status.** A failed or stopped part makes the run `incomplete`. It is never reported as complete. Each part reports `rulesRejected`, `rulesInvalid`, `uncitedNormative`, `sourceCheck` and, where no scope cites an applicability provision of the part, `scopeMissing` with a notice (`extractionStatus.scopeMissing` for the run, which is then `completed_with_issues`); the run reports `rejected` and `invalid`, and the job message names the rejected candidates. A scope declaration the schema rejected and no valid scope of the part replaced is kept with the rejected candidates (`kind` `scope`, with its reasons and the declaration as written) and counted apart: `scopesRejected` per part, for the run and in `counts`; the review shows it under "Rejected scope declarations" (since 2026-12-05).
- **Report.** The report has `integration`, which lists vocabulary conflicts, possible synonyms and renamed IDs.
- **Offline reprocessing.** `odos reprocess-rules` (and `odos.llm.extraction.replay`) recognises a 3.0 report and rebuilds the rule set from the stored raw answers, without a model call. Parts are planned in document order and each stored answer is found by its target, so the result does not depend on the order the run stored them in. A run of selected provisions is replayed with the same groups, rebuilt from the report's `selection`. The prompt version stays the one the answers were written with.
- **Prompt 11** (after the browser runs on three document types, §11). `subject` is the object the requirement is about, never the duty holder (`actor`); a term has one definition, and a kind of a term is an entity of its own with `is`; a derogation is limited by `subject` or `when`, never `when: true`; text that completes a requirement stated elsewhere is cited there with role `reference`; fractions are exact; every item of a cited list is a condition of its own or `unresolved`; a fact of another object is read only through a declared relation; an unconditional alternative has `when: true`; the condition of a permission or exemption is the `when` of a `may` rule or of an exception, never a `must`; one scope per applicability statement, each exclusion in `unless`.
- **Prompt 12** (after the root-cause analysis of every failing rule of the prompt-10 and prompt-11 runs, [rule-json-3-root-causes.md](rule-json-3-root-causes.md)). Three instructions had pulled the model away from correct forms: "do not invent facts", "never a summarising boolean" and "never an `or` of alternatives". The model gave them as its reasons for `unresolved` relations, classes and procedure choices, and wrote `require: true` for duties about objects it had not declared. Prompt 12 says that declaring the object, state, class or relation a stated condition needs is no invention, and that an area or a procedure can be a subject. The boolean ban now covers only criteria the text spells out. A choice left to the addressee is one `or` of its alternatives, each `and` its own condition; `cases` is for what the text decides. A duty's `require` is never `true`. A relative clause on the subject or the actor is a `when` condition, a `judgement` when it is someone's assessment. An exception for a class of objects has that class's condition as `when`. A relation may be the `over` of an aggregate. A second fictional example shows these forms. The prompt stays below 0.6 of the 2.0 prompt.
- **Prompt 13** (after the measured prompt-12 runs, [rule-json-3-root-causes.md §9](rule-json-3-root-causes.md#9-prompt-13-and-the-source-fidelity-pipeline)). The defects left were errors of meaning in valid rules. More instructions had not prevented them, so the way a rule is written changed (read, then formalise; the two write forms), a rule of measuring or counting is a `definition`, a scope's exclusions are yes/no facts of its subject, and a trigger is a condition. Every example and illustration is invented in domains no test document has (rental bicycles, an archive); `test_v3_prompt13.py` checks that no example shares a four-word phrase or an entity label with the benchmark documents.
- **Prompt 14** (after the benchmark of 2026-12-03, [rule-json-3-root-causes.md §11](rule-json-3-root-causes.md#11-post-benchmark-round-2-2026-12-04)). The answer format above; a provision that only says where the document applies always gives a scope, with every item of an exclusion list as one `unless` entry and no entry without wording; an exclusion's fact is never a rule's condition; an exception releases objects by what they are, never by their not meeting the requirement ("… genügt nicht" confirms it); a derogation's `when` must be possible together with its target's; a convention's `means` holds every stated criterion and value.
- **Extracting again** (`incremental.py`, since 2026-12-23; before, a new run only added). The new candidates are compared with the previous rules of the passages they state (`readings.compare`):

  | The new candidate … | What happens |
  |---|---|
  | says what a previous rule says, nothing beyond it, or what several of them say together | not added: the previous rules stay |
  | says everything a draft nobody decided on says, for the same cases, and demands more | takes the draft's place and its ID; what the draft said is kept as another reading |
  | is another version of a rule that stays and demands nothing beyond it (in other words, under other conditions), or of a definition | kept with that rule as another reading, not in force |
  | is another version of a rule that stays and demands something more, or the same in a further case | added, with an open point that names the rule |
  | is a statement of its own, also from the same sentence | added; with an open point that names the earlier rule of the passage, if there is one that the run did not state again (in the replay of §11, 98 % of those the gradings can judge were one requirement in two versions, which cannot be proven without a person) |
  | says once more what a person rejected as wrongly extracted | not added; anything else is, whatever the rejected rule says |

  - **One statement or two.** A sentence or a fact in common proves nothing: "indoors at least 30 cm, outdoors at least 50 cm" are two requirements about one fact. Names count in full, also where they differ only in the object or person the rule is about, or in a small word: the name of the maker and the name of the importer, before and after use, new and not new, class A and class B are two. Two records are one statement when neither says something the other contradicts or the source gives to another case: the kind of record, the force (duty, permission; a prohibition is the duty to avoid), the passage, the object, the conditions, the limits with their side and unit, what is taken out, and the rules they refer to. Order, units, names of the same term, a turned negation, `between` for two comparisons, a condition written as an exception and the wording of `text` make no difference. "A or B" is never the same as "A and B". Where the comparison cannot tell, both stay.
  - **More than the earlier rule.** A number, a period, a cited article, an object or a sentence in common does not say that the earlier rule states the rest too. "Report and record within 3 days" demands more than "report within 3 days", whether as a free text (`action`, `evidence`, `judgement`, `unresolved`) or in the name of a yes/no fact, and also where the passage has another word for it. "Record the inspection" does not demand the inspection. "In a fire or a power cut" is a further case of "in a fire". Each of these becomes a rule of its own beside a rule that stays. A quantity with the same limit and a more precise name (width, outer width) is the same quantity, unless the passage lists both side by side ("walls and ceilings"). The same holds for objects: a room and a workroom may be two names of one object, but where the passage says "in workrooms and in rooms under Annex 2", they are two, and the requirement for the second becomes a rule of its own.
  - **Other readings** (`_generation.otherReadings`: `target`, `changes`, `record`, `declarations`, `runId`) are kept from run to run and are compared too, so a reading put aside once is not added by a later run. Only a run that states both the rule and the reading shows that they are two requirements: then the reading becomes a rule of its own, with an open point. The review shows them with their rule, and an edit can take one over; it then declares what the reading needs. They are never in force and never exported.
  - **Decided records.** Rules and scopes a person accepted, rejected or edited keep their record, ID, declarations and decision. The decision stays in force as long as nothing changes that the rule's meaning depends on (`review.decision_payload`); it is then bound to the new hash (see §5). It lapses, and has to be confirmed, where the run adds something that changes the rule: a derogation that covers it, a definition of a fact it reads, or a second relation that makes a reading without a named relation ambiguous. One that had lapsed stays recorded as lapsed.
  - **Declarations.** A declaration a decision depends on stays word for word. A rule that cannot be read with the declaration that is kept, however it reads the fact (by a subtype's name, through a relation or for each member of a collection), gets a fact with a name of its own (`<name>_2`) and an open point. A valid rule stays valid, and the same answer gets the same names in every run. The number is no part of the name when statements are compared, unless the label has it too.
  - **Drafts.** A draft gives way only when all its passages were read again and no decision depends on it. A draft that other rules refer to is only replaced by a version about the same object. A previous draft the new run did not find again stays: a requirement is not lost to the variation between two runs. It gets a note when the run did read its passage (a part whose request failed did not: `coverage.notRead`), and loses it when a later run finds the rule again.
  - A correction kept as a suggestion follows its rule into the new rule set; one for a rule that was replaced or put aside goes with it.
  - The previous rule set is stored with the run (`previous-rules.json`). `_generation.incremental` lists what was replaced, already stated, read differently, added beside another version (`besideOthers`) or not found again, and the preview says beforehand how many decided rules stay and how many drafts may be replaced (`decidedRules`, `replaceableDrafts`).
- **A stored 2.0 `rules.json`** is replaced by the new run, with or without review decisions; a copy is kept in `extraction-runs/<run>/replaced-rules.json`, and its decisions stay in the database as history of the earlier extraction (§6).

## 5. Review

Review decisions stay append-only events in PostgreSQL. No DB migration was needed: the 3.0 hash is stored in the existing `rule_sha256` column of the event.

**Dependency hash.** For a 3.0 rule, the hash used to decide whether a decision is still in force is `dependency_sha256`. It covers the canonical closure of the rule:

- the rule, without `review`;
- the rules it names, without review, text or title; and rules missing from the set;
- the facts it reads, including those read through `$var` and relations;
- the entities;
- the scopes that govern it;
- the derogations that reach it, and their target resolution.

Effects of the hash:

- A change to any of these makes an earlier decision **stale**: state `pending`, with `stale: true` and `staleDecision`. The history keeps the decision.
- Extracting again adds declarations and rules, and the hash covers some that change nothing about the rule (a further relation to the same object, the note that a derogation no longer names its target). The merge binds a carried decision to the new hash when all that the rule's meaning depends on is unchanged (`review.decision_payload`); otherwise it lapses.
- Wording-only changes to *other* rules and review notes do not make it stale.
- Only the affected approvals are invalidated: the closure is computed per rule.

**The entry.** `ruleSha256` stays the hash of the stored record. It is the client's concurrency token.

**Edits** are validated against:

- the 3.0 schema;
- the rest of the rule set: the edited rule may not introduce invalid_logic findings, either in itself or elsewhere.

`id`, `type`, `src`, `review.status` and `review.origin` cannot be changed.

**Export** (`GET …/rule-reviews/approved-export`) is a self-contained 3.0 rule set:

- Every rule an exported rule *needs* must be exported with it (`review.Needs`):
  - the definitions of the derived facts it reads (also through `$item.property`, a relation, or a scope that governs it)
    and the rules it refers to (`{rule, is}`);
  - for a requirement, every derogation that changes it, ambiguous ones included. The only exception is a derogation a
    reviewer rejected as **not applicable** (the exception does not apply, with a justification): the requirement is
    exported without it, and `_generation.review.omittedDerogations` names each case with the reviewer, the
    justification and the time. A derogation rejected as **incorrectly extracted** (the default) states an exception that
    still applies: the requirements it changes are not exported (`derogation_rejected`) until it is corrected or a reviewer
    decides that it does not apply. A requirement is never exported without an exception the law makes, which would make it
    stricter than the law;
  - for a derogation, **one** of the requirements it changes. A derogation of several requirements does not make them
    depend on each other. When some of its targets are not exported, it is exported for the others and named in
    `projectedDerogations`. Its target must resolve inside the export exactly as in the rule set, restricted to the
    exported rules: an ambiguous derogation never becomes precise because a target was left out.
- This is not the hash closure (`closure`, which binds decisions and stays conservative: a derogation's hash still covers
  all of its targets).
- A derogation with an ambiguous or unresolved target is not exported, nor are the requirements it changes.
- A reference to a rule outside the export loses its `rule` key (it is listed in `droppedReferences`).
- The export is validated once more, and any invalid_logic finding rejects it.
- A scope that decides where an accepted rule applies must itself be accepted (`export.blockedByScopes`); a stale decision is no acceptance.
- An applicability provision whose scopes exist but govern none of the accepted rules refuses the export with `scope_unreached`, naming those scopes and what they restrict. It is not reported as a missing scope.
- Accepted requirements in the part of a restricting scope that cannot reach them are exported without that restriction and named in `_generation.review.scopeUnreached` (scope ID → rule IDs). `_generation.review.applicabilityNotSelected` names applicability provisions a partial selection left out.

**Export plan** (`odos.rule_json.export_plan`, since 2026-12-11). One computation says what the approved export contains.
The review state shows it (`export`), and the export makes it, so the page never announces an export the server then
refuses.

- **Candidates:** the accepted rules (a stale decision is no acceptance) that are valid in their rule set, whose
  governing scopes are accepted and valid, and, for a derogation, whose target resolves.
- **Plan:** the largest subset of the candidates in which every rule has what it needs and which passes the export's
  final check. A rule the final check names is left out, and the subset is computed again. The constraints are monotone,
  so this subset is unique.
- **`excluded`:** every accepted rule the export leaves out, with its reasons and its `rootCauses` (the rules or
  `scope:<id>` it is ultimately waiting for). Reason codes: `invalid`, `scope_not_accepted`, `derogation_target`,
  `dependency_not_accepted`, `dependency_stale`, `dependency_rejected`, `derogation_rejected`, `dependency_missing`,
  `dependency_excluded`, `no_exported_target`, `export_check`, `rule_set`.
- **`status`:**
  - `none`: nothing is accepted;
  - `complete`: every accepted rule is exported (`ready: true`). This is the export ODOS made before the plan.
  - `partial`: some accepted rules are left out. Nothing is exported unless the request carries
    `acknowledgeExclusions=<planSha256>` of the current plan (422 without it, 409 when the plan has changed since);
  - `blocked`: nothing can be exported, or the rule set itself has a problem (`setIssues`).
- **Coverage:** the export states `_generation.review.coverage` (`status` `complete` or `partial`, accepted and exported
  counts, `excludedRules`, `planSha256`, `acknowledged`). A consumer, such as a validation engine, reads it with
  `export_plan.coverage()`: a partial export checks only the exported rules, and an export without the field (made before
  the plan) is `unknown`. A partial download is named `<stem>.approved.partial.rules.json`.
- **Review entries:**
  - `blockedByDependency` lists the invalid rules a valid rule's meaning depends on. It is a review state, not a finding
    of the rule.
  - `requiredBy` lists the exported rules the export would lose if this rule were rejected as incorrectly extracted (for
    a derogation: the requirements it changes).
  - `exportedWithoutIt` (a derogation) lists the requirements that would be exported without it if a reviewer decided
    that the exception does not apply.
  - `rejection` (a rejected entry): `extraction_error` or `not_applicable` (stored in `rule_reviews.rejection`,
    `backend/db/005_rule_review_rejection.sql`; a rejection recorded before reads as `extraction_error`).
- **Identity:** the approved export is deterministic. The same rules and review state give the same document, so its
  SHA-256 as canonical JSON (sorted keys, no spaces, UTF-8; the `ruleSet.sha256` convention of the rule alignment) is its
  identity: `X-ODOS-Rules-SHA256` of the response and `export.exportSha256` of the review state. It carries no download
  time: `_generation.review.reviewedAt` is the time of the latest review decision of the extraction. Another decision,
  another plan, other rules or other provenance give another identity. `_generation.ontologyMapping` (with `mappingSetId`)
  and `document.id` are carried over from the rule set. Contract for consumers:
  [approved-export-contract.md](approved-export-contract.md).

**Review classification** (`odos.rule_json.classification`, since 2026-12-04). Every rule and scope of the review state, and the analytics of an extraction, carry one of four classes. The class is decided only by the deterministic checks of the effective rule set (after correction and merge). It is never decided by the model's confidence or by the review decision. Human review stays mandatory in every class.

| Class | When | UI label |
|---|---|---|
| `invalid` | schema or `invalid_logic`: cannot be accepted as it is | Invalid |
| `potential_issues` | at least one finding that may be a defect of the extraction | Potential issues |
| `requires_judgement` | only findings that leave something to a person | Requires human judgement |
| `no_issues` | no finding | No issues detected (no compliance decision) |

Each finding becomes a `reason` with a `concern`:

| Concern | Findings | Class it leads to |
|---|---|---|
| `potential_issue` | every `potential_issue` and `source_mismatch` finding except assumptions; `target_unresolved` within the selection | potential issues |
| `judgement` | judgement, evidence assessment, review exception, ambiguous target, competing replacements, `ambiguity_*`, and other `unresolved` wording | judgement |
| `assumption` | `fact_of_whole`: the model assumed which whole is meant | judgement |
| `missing_context` | `unresolved` wording the model left open because the referenced content was not available to its request, although it is in the selection | judgement |
| `not_selected` | `unresolved` wording that refers only to provisions outside the selected provisions | judgement |
| `external` | wording that needs data outside the document (a classification, a register), or a provision the document does not contain | judgement |

An `unresolved` reason that names a provision another part of the same extraction states carries `extractedBy`: the rules of that provision, found after the merge. The reviewer can relate them, which no single request could. The review state carries `classification` and `reasons` per entry and `classCounts` (rules per class, findings per concern). The extraction's `flagged` count is the number of rules in `potential_issues`; `counts.classes` gives all four.

## 6. Historical Rule JSON 2.0 jobs

Rule JSON 2.0 was the extraction format before 3.0. It is no longer read or written; there is no converter and no dual read.

- **Detection.** A stored `rules.json` that is a list of 2.0 records, or an envelope whose records declare `schemaVersion: "2.0"`, is recognised as 2.0 (`schemas.file_version`). Nothing else about it is interpreted.
- **Review API.** `GET/POST .../rule-reviews` and the approved export answer `409` with a message that the rules must be extracted again (header `X-ODOS-Error: legacy_rule_json`). The job, its files and its documents stay as they are.
- **Frontend.** The rule page shows "These rules need a new extraction" with the same explanation and a button to extract again; the extraction preview says that the run replaces the 2.0 rules.
- **New extraction.** It replaces the 2.0 file; a copy is kept in `extraction-runs/<run>/replaced-rules.json`.
- **Review history.** Decisions on 2.0 rules stay in PostgreSQL as events of the earlier extraction. They are never migrated or carried over: a 3.0 rule is a different record and is reviewed anew.
- **Schema.** `backend/schemas/rule-json/2.0/rule.schema.json` is kept unchanged, together with the hand-modeled 2.0 examples in `dev-fixtures/rule-json-examples/`.

**Validation CLI.** `odos validate-rules RULES [--legal-json L] [--json]` prints the findings of a 3.0 rule set. It exits with code 2 if any invalid_logic finding exists.

## 7. Frontend

The Rule Extraction and Rule Review pages read Rule JSON 3.0 only. A job extracted as 2.0 shows the re-extraction notice of §6 instead of its rules.

A rule is filed under the queue types:

| 3.0 | Filed as |
|---|---|
| `must` | obligation |
| `must_not` | prohibition |
| `may` | permission |
| `should`, `should_not` | recommendation |
| `definition` | definition |
| `derogation` | derogation (new type) |

The queue's filters, PDF highlights and Accept / Reject / Edit / Reset with their audit trail work as before.

`Rule3View.tsx` renders a 3.0 rule recursively:

- **Rule header:** sentence, modality, subject and actor labels, origin.
- **Expressions:**
  - conditions, AND / OR / NOT groups and quantifiers over collections;
  - limits with labels and units;
  - formulas written mathematically, with the facts' symbols and a legend;
  - lookup tables;
  - cases.
- **Leaves:**
  - evidence and action checklists, with deadlines (`within 14 days after …`) and actors;
  - judgement and unresolved wording, shown distinctly.
- **Exceptions and alternatives** as nested branches, including cancelling exceptions.
- **Links:**
  - derogations of the rule and rules it depends on, as links to those rules;
  - element targets, as links to the PDF.
- **Ambiguities:** cardinality is marked "How many?".
- **Compact groups:** up to four plain conditions (facts, limits without a symbol legend, options, "is stated") are written on one line, joined by AND / OR.
- **One sentence:** the card's heading is the title, or the sentence when there is none; the sentence is not written twice.
- **Validator findings:**
  - shown at the node their path points to, and in a list;
  - from the list, "Show part" scrolls to the node and "Show in PDF" opens the passage.

Fact identifiers appear only in the Rule JSON view.

The simple editor (`editableFields3`) offers the title, the sentence, comparison operators and values (numbers, quantities, texts, yes/no), `between` bounds, judgement wording and exception text. Structure is edited in the JSON editor. The backend validates every edit.

A stale decision is shown as "Review again", with what it was and who made it.

Above the rules, the extraction status lists the rejected candidates (ID, part, reasons) and the problems of the rule set as a whole (`setIssues`: a declaration or a scope). Such problems block only the approved export; every rule stays reviewable. For 3.0, the sidebar's "Automatic checks" group lists the classes: "Potential issues", "Requires human judgement" and "No issues detected". Each rule and scope is in exactly one of them; an invalid one is under "Invalid Rule JSON". A rule shows its class with an explanation, and each reason with its concern ("Potential issue", "Human judgement", "Assumption", "Missing context", "Not selected", "External data"), its message, links to the part and the PDF, and the rules that extracted a referenced provision. Review status (pending, accepted, rejected) stays a separate group. For 2.0, "Potential issues" counts `potential_issue` and `source_mismatch` findings as before.

For a run with up to three calls, the status also says how many parts a model read a second time, how many of its claims were tied to a passage, dropped or left as a question, and how many corrections were taken, refused or returned unchanged. It states that neither confirms a rule. A question from the source check is shown on its rule with the other open questions; a corrected rule carries a note. The preview names the budgets of a 3.0 run: "1 call: checked without a model", "Up to 2 calls: one correction where a check finds a clear problem or a missing rule" and "Up to 3 calls: with a source check and one correction". It states the output ceiling of the planned requests and, in brackets, that of the worst case in which parts are cut off and read again in smaller ones. After a repeated extraction the status says what became of the earlier rules (kept, replaced, already stated, read differently this time, not found again).

## 8. Measurements

Tokens are estimated at 3 characters per token, the backend's own conservative estimate (`estimate_tokens`). The table measures handwritten and migrated rule sets.

The first full-document 3.0 run (fictional spec, prompt 9, 11 model calls, measured by Bedrock) used 103,335 input and 25,797 output tokens in 41.65 s, against 165,166 / 39,272 tokens and 65.47 s for the 2.0 run of the same document.

| | Characters | ≈ Tokens |
|---|---:|---:|
| 2.0 schema, compact JSON | 22,917 | 7,639 |
| 3.0 schema, compact JSON | 18,241 | 6,080 |
| 3.0 schema of the answer as sent in the prompt (no descriptions, shortened) | 8,946 | 2,982 |
| System prompt 2.0 (spec document) | 43,112 | 14,371 |
| System prompt 3.0, prompt 13 (same document, no vocabulary) | 25,827 | 8,609 (0.60×) |
| Source-check system prompt (no schema) | 3,527 | 1,176 |
| Vocabulary of the spec (12 entities, 37 facts), sent with every part | 2,638 | 880 |
| Handwritten 3.0 rule set of the spec, 25 rules | 17,812 | 5,938 |
| Prototype measurement: the v8 (2.0, LLM) records for the same provisions, 39 records | 61,094 | 20,365 |
| Handwritten invented German law / EU act / standard (8 / 6 / 6 rules) | 4,948 / 4,162 / 3,960 | 1,650 / 1,388 / 1,320 |
| `mbo.rules.json`: 2.0 (6 records) → migrated 3.0 (6 rules) | 15,117 → 14,115 | 5,039 → 4,705 |
| `eu-machinery.rules.json`: 2.0 (5 records) → migrated 3.0 (5 rules) | 10,744 → 8,767 | 3,582 → 2,923 |

Runs through the application (Bedrock counts; one request per part, no correction round). The prompt-10 and prompt-11 rows are extractions of selected provisions:

| Run | Requests | Input / output tokens | Runtime | Rules kept | Invalid | Rejected |
|---|---:|---:|---:|---:|---:|---:|
| Fictional spec, prompt 9, whole document | 11 | 103,335 / 25,797 | 41.7 s | 58 | – | 5 |
| Fictional spec, prompt 10, 10 clauses and annexes | 3 | 43,235 / 20,813 | 94.5 s | 55 | 4 | 1 |
| Fictional spec, prompt 11, Clauses 1, 5–8 and Annex A | 2 | 29,158 / 13,402 | 48.2 s | 29 (1 folded) | 2 | 0 |
| MBO § 2 and § 6, prompt 10 | 1 | 30,135 / 15,669 | 93.9 s | 25 | 3 | 0 |
| MBO § 6, prompt 11 | 1 | 24,648 / 12,845 | 71.8 s | 14 | 4 | 0 |
| EU Machinery Regulation Art. 2, 10, 21, 25, prompt 10 | 1 | 35,526 / 13,960 | 77.1 s | 29 | 11 | 0 |
| EU Machinery Regulation Art. 2, 10, 25, prompt 11 | 1 | 34,908 / 13,584 | 76.9 s | 29 | 0 (1 scope problem) | 0 |

"Invalid" is counted with the current validator, on the stored answers reprocessed offline. Grouping selected provisions gave 2.4 times fewer input tokens for the spec than one request per clause, because the system prompt and the context are sent once per group.

Each extraction call saved about 5,760 tokens of system prompt against 2.0 (prompt 13, measured before 2.0 was retired). The vocabulary costs back about 1 k tokens for a document of the spec's size. The migrated-rule rows above were measured with the former 2.0 → 3.0 converter, which was removed with 2.0.

## 9. Verification

Run `backend/tests/rule_json_v3/` (590 tests). The cases cover:

- **Semantics with the oracle:**
  - the 12 Annex B cases of the fictional specification;
  - 28 further cases: counterexamples, nested exceptions, unknowns, scopes;
  - 25 invented German-law, EU and standard cases.

  Expected results come from the source texts. They were not adjusted to make tests pass.
- **Validator:** 14 seeded faults, each caught with its expected category and code; the handwritten examples have no invalid_logic findings.
- **Refinements A–G:**
  - A: vocabulary;
  - B: scope inheritance;
  - C: derogation targets;
  - D: migration (removed with the 2.0 converter);
  - E: dependency hashing;
  - F: units;
  - G: evidence and actions.
- **Review:** invalidation sets per change kind, stale decisions, edit validation, reset, export closure and blocking.
- **Export plan** (`test_v3_export_plan.py`, invented rule sets of four domains: a building ordinance, a machine-guard
  standard, a records-retention act, a food-hygiene code): rejected, pending, stale and invalid definitions and their
  readers; transitive dependencies and root causes; reference cycles; a derogation shared by several requirements; an
  ambiguous replacement that must not become precise; a derogation without exported targets; a derogation rejected as
  incorrectly extracted (its requirements are left out) or as not applicable (they are exported without it, the decision
  is named), only for the targets it reaches, and a lapsed not-applicable decision; the acknowledgement and its refusal
  when the plan changed; carried decisions without their hash; the identity of repeated, partial and changed exports;
  the cache of derived data (content keys, copies per caller). A seeded property test
  over every fixture checks that only current acceptances are exported, nothing is left out unnamed, the subset is the
  largest, and an export that succeeded before the plan carries the same declarations.
- **Extraction:** order independence, failed or unreadable parts, feedback, vocabulary conflicts.
- **Jobs and CLI:** a stored 2.0 file refused with the re-extraction message (409, nothing migrated or deleted), replaced by a new run with a snapshot, offline reprocessing.
- **Audit of the first real run** (`test_v3_run_audit.py`): names with umlauts and collisions, schema messages, derogation exceptions, single-operand groups, context-only scopes, definitions first, name unification, each semantic check (also where it must stay silent), coverage reasons, per-part status, reprocessing in another order, findings without an element in the review state.
- **Root causes** (`test_v3_root_causes.py`, fictional): an aggregate over a relation (valid, evaluated as 0 or 1 object) and over a value (invalid); a duty about a zone as a state of the zone, with exceptions read through relations and a class condition; the forms the runs produced (`require: true`, `when: true`) stay invalid; a choice of procedures as one `or` of actions; an assessed condition as a judgement; scope exclusions as class facts; the second prompt example. `tests/parsing/test_sentence_markers.py`: a number after a citation abbreviation is no Satz number.
- **Prompt-12 runs** (`test_v3_prompt12_runs.py`, fictional): element IDs resolved to the one rule of that element and `for` extended by the one fitting relation, never when two fit; references and the merge of two parts; a prohibition of a negation and of the permitted side of a limit flagged, and silent for the forbidden side, a duty, an unstated value or "ohne"; `known` of a relation or collection flagged, a `count` not; a requirement its own scope excludes invalid, not for a supertype, another part or a negated condition; the not-a-condition message names the aggregate forms.
- **Browser runs on three document types** (`test_v3_profile_runs.py`, one invented "Lagerordnung"): coverage and offline replay of a selection, `unresolved` as a value, unconditional alternatives, derogations limited by nothing, shared sentences, terms defined twice, lists replaced by one fact, conditions written as duties or left out of the logic, constant requirements, empty lists, exact numbers and word fractions, restatements folded or kept, facts and rules of a whole, entities declared by the system.
- **Source fidelity** (`test_v3_fidelity.py`, an invented German boat-house ordinance and an invented English kiosk regulation): one counterexample per finding code, each beside a faithful rule of the same sentence that must stay silent; clause and trigger detection.
- **Answer reading** (`test_v3_answer_object.py`, invented content in the shapes of the benchmark answers): a number pair or quoted logic before the answer, a draft and a revised answer, a broken answer before or after a complete one, the quotation-mark repair behind prose, the same for a whole part (repair request, never "complete") and for source-check answers.
- **After the benchmark** (`test_v3_benchmark_fixes.py`): `applicable_as_requirement` in `require` but not in `when`; `°C` as `Cel`.
- **Post-benchmark round 2** (`test_v3_post_benchmark.py`, the invented garden-house ordinance `fixtures/gartenhaus.legal.json`): a faithful rule set that raises none of the new findings, and one incorrect variant per defect (missing scope and refused export, a selection without the scope provision, an exclusion list as one entry or with an item left out, an invented exclusion, an exclusion fact as a condition, an exception that negates the requirement, "genügt nicht" in the reading, an exception and a derogation that never apply, by logic and by labels, a convention without values or never read, a list item left out, an operative sentence without a modal verb); the correction policy (unconfirmed subtractive findings not sent, unconfirmed additive findings marked and permitting no removal, dropped reading quotes, a negating exception refused and the original kept); a missing scope named per part and corrected by a new scope; a reply revised after its JSON, a number list and prose not read; an unreadable source check reported per part and for the run.
- **Meaning** (`test_v3_meaning.py`, an invented climbing hall and tool library): for every check a rule it must report and rules that look alike and are right; `test_v3_wording_precision.py`: the wording checks on correct rules that used to be reported, each next to a look-alike that must still be.
- **Repairs of an answer** (`test_v3_recovery.py`): every repair, the forms next to it that stay as written, and that a repair which reads the answer leaves an open point.
- **Second call** (`test_v3_second_call.py`): when it is sent and when not, what is applied, marked, suggested or refused, and that nothing else changes; `test_v3_statement_coverage.py`: statements of a cited passage no rule states.
- **Extracting again** (`test_v3_reextraction.py`): identical, re-read, replaced, vanished and new rules beside accepted, rejected and edited ones; scopes; declarations; that repeating an extraction does not grow the rule set.
- **Definitions of a part** (`tests/definitions/test_usage.py`, `tests/llm/extraction/test_definition_context.py`): names, inflections, abbreviations and symbols; scope, precedence, budget and order; no duty of a defining provision in the request.
- **Prompt cache** (`test_v3_prompt_cache.py`): what the requests of a run share, that each request says so, and how the report and a replay count the tokens.
- **Source check and correction** (`test_v3_correction.py`): one call asks nothing back; the source-check request (no schema, small); grounded, ungrounded and unanswered claims, none reported as "verified"; a correction that replaces a requirement by a vague yes/no fact is refused and the relation form is taken; each regression guard and each licence; declined, missing and unreadable corrections; other rules byte-identical; at most three calls; offline replay of a three-call run; accepted rules keep their decisions and the corrected rule arrives as a pending revision.
- **Prompt 13** (`test_v3_prompt13.py`): both examples validate against the schema of the answer as written and against the 3.0 schema after the write forms, with no invalid or correctable finding and every quote in its cited text; no example shares a four-word phrase or an entity label with the benchmark documents (the fixture, and the documents in `ODOS_BENCHMARK_LEGAL_DIR` when set); a malformed `reading` never costs the rule.

Frontend tests:

- `frontend/src/demo/rule3.test.ts`: reading a rule set (a 2.0 file is legacy), mapping, labels, formulas, editor.
- `rule3Review.test.tsx`: the page with a faked 3.0 backend.
- `rule3Card.test.tsx`: the sentence written once, compact groups, rejected candidates and rule-set problems, folded restatements, entities declared by the system, extraction notes, the source-check and correction summary.
- `ruleExtraction.test.tsx`: the call options of a 3.0 preview ("1 call - checks without a model", "Up to 3 calls - source check and one correction").
- `rule3Review.test.tsx` also covers the export note: a problem of the rule set blocks the approved export, as the server does.
- `ruleReview.test.tsx` covers the export plan: the page shows the backend's summary and excluded rules and computes no
  readiness itself, a partial export asks for confirmation and sends the plan's hash, a changed plan is refused and
  reloaded, a complete export needs no confirmation, a blocked plan disables the download, the plan is marked outdated
  after a decision until the new one is in, and the dependency notes on a rule.

## 10. Limitations and decisions

- **Context check.** The per-part context check (`prepare_chunk`) measures a part with the 3.0 system prompt (about 8.9 k tokens; before 2026-12-05 it used the larger 2.0 prompt, about 13.7 k, and refused some parts that would fit).
- **Conservative closure.** The dependency closure may invalidate more approvals than strictly necessary. Example: an unresolvable `$var.prop` counts every declared `*.prop`. It never invalidates fewer.
- **Reprocessing alignment.** Offline reprocessing reads the stored answers in the order of the parts of the stored run; a part that was not applicable then has no answer to read.
- **Advisory semantics.** The semantic checks match wording (German and English) and structure. They flag; they never drop or rewrite a rule. The one deterministic merge is a restatement that repeats the requirement it cites in every checked respect (§4); any other restatement is flagged, not removed.
- **Root causes of the prompt-11 defects** ([rule-json-3-root-causes.md](rule-json-3-root-causes.md)): the aggregate over a relation was the validator's mistake and is now valid; the sentence numbers of MBO § 6 Abs. 2 were the parser's and are fixed; the others were led by the prompt and are addressed by prompt 12, measured in §11. Dropped applicability conditions ("auf Verlangen", a class condition of an exception) and summarising booleans are still found by no check.
- **Prompt 13 was measured once and did not pass.** The paid benchmark of 2026-12-03 (three repetitions on four selections, one held out) met one of its eight go criteria: parts were lost to answer-reading defects, the held-out document reached 53–68 %, up to two silently wrong rules per run remained and three corrections made a correct rule wrong. The answer-reading defects are fixed since and shown offline on the stored answers only; the other causes are open. Details: [rule-json-3-root-causes.md §10](rule-json-3-root-causes.md#10-final-benchmark-of-2026-12-03).
- **What source fidelity cannot see.** The deterministic checks compare words, quotes, values and structure. A wrong value check with the right words, a missing second duty of a sentence, or a fact whose name fits but whose meaning does not, pass them. A model's second reading may find these, but its finding is a claim, and its silence proves nothing. Every rule stays a draft until a person has reviewed it.
- **Lexical checks.** Conditions, triggers, conventions and modal words are found by German and English word lists. Other languages get the quote checks only.
- **Correction guards.** A correction is refused when it introduces a new finding or loses part of the rule. A correction that changes what a sound rule states is a suggestion a person may take over. A correction of a rule that could not be evaluated, or that a check shows to be wrong, is applied and marked (§4): it can still be wrong, so the mark says what was changed and why, and the rule stays a draft.
- **Variance.** The same prompt on the same input gave 4 invalid and 3 inverted rules in one MBO run and 2 invalid (repaired) and none inverted in the next. A single run per document is not a benchmark.
- **Selection groups.** Selected provisions share a request and its answer limit (32,000 tokens by default; the largest group used 20,800). The definitions-first wave does not apply inside one request.
- **Scopes and other kinds of object.** A scope reaches a rule about another kind of object only through a relation the model declares (prompt 15 asks for it). Where it is missing, the scope's finding names how many requirements it cannot reach; the rule is not restricted and the export says so. In the one measured prompt-15 extraction (ArbStättV) the model declared no such relation for Anhang 6, so twelve rules stay ungoverned and their scope carries `scope_without_rules` ([root causes §17.4](rule-json-3-root-causes.md#174-silent-errors-measured)).
- **Findings by wording.** A dropped conjunct of a requirement, a yes/no fact that hides an assessment ("sicher benutzbar"), and a wrong value check with the right words are not found by a deterministic check. `unused_fact` is housekeeping of the rule set, not a defect of a rule.
- **Out of scope:** definition extraction, ontology mapping (`concept` is reserved for it), a production evaluation engine, SHACL / RUML export, OCR.

### Limitations after issue #151 (benchmark of 2026-12-09)

Chunking defects are resolved; what remains is the model's reading of the text. A paid run on the Muster-Bauordnung (§§ 2, 6, 61, 85), a fictional technical standard, Directives 2014/30/EU, 2014/68/EU and 2006/42/EC (one call per part) served every request that Bedrock answered: 0 truncated answers, 100 % planned and processed source coverage, and no part failed in the final files. The Machinery Regulation 2023/1230 was planned but not extracted, because the account's daily token quota stopped Bedrock; the one-call versus three-call comparison on the targeted provisions was likewise not run.

**Resolved (deterministic, with regression tests).** Answers that did not fit one response (planner and bounded recovery), heading and annex text lost in parsing, a unitless factor rejecting a formula rule, invalid declaration names making a rule set fail its schema, the general points of a divided annex missing from its later parts, one entity written at two levels of supertype not unified, citations of another act read as the document's own provision, and a citation never linked to its element.

**Remaining, and not fixed in this branch (the model's reading).** Each stays visible to a reviewer; none is silent in the sense of lost text.

- **Permit exemptions as definitions (MBO § 61).** Some "verfahrensfrei" exemptions are written as `definition` records ("defines mauer: height ≤ 2 m"), others as `requirement` with modality `may`. The part had the right text and context. `defined_twice` flags many of them; no check decides which type is right.
- **Annex-wide applicability conditions.** A condition in front of an annex ("these requirements apply only where the hazard exists", PED Annex I, 2006/42 Annex I) reaches every part as governing text, but the model states it once, as a requirement of its own part, not as a scope. A consumer must apply it to the annex's requirements itself.
- **Unresolved references.** A reference without `element` remains where its citation names another act, a list or range, or an EU annex point without its annex ("Nummer 2.1"): of all references, MBO 7 of 33, standard 1 of 16, EMC 11 of 53, PED 31 of 163, 2006/42 33 of 93. `unresolved` expression nodes remain the sanctioned placeholder for criteria that cannot be formalised.
- **Formula and relation modelling.** A rule may read a fact of an entity that is not its subject, with the relation declared in the opposite direction (standard 7.3.1: subject `umwehrung`, facts of `plattformkante`). `fact_of_other_entity` flags it (`invalid_logic`); the rule stays a flagged draft. A formula definition may define the measured value instead of the limit (standard A.2).
- **Run-to-run variability.** The same text yields different record cuts and, occasionally, different readings (PED 7.3 gave a bare "10 %" in one run and `0.1 × PS` in another; 2006/42 1.7.4.2 (u) gave one rule or three). The number of rules is not a completeness measure, and `sourceCoverage` (`semanticCompletenessVerified: false`) proves that text was sent, not that every norm became a correct rule.
- **Three calls.** On 2006/42 Annex X (34 text elements) the source check and one correction changed no rule: 5 grounded findings, 3 corrections kept as suggestions, 2 refused by the guards, at about twice the cost. More calls give a reviewer evidence, not better semantics by themselves. One call stayed the default; since 2026-12-23 the dialog preselects up to two.
- **Other.** A name with letters outside the Latin alphabet loses them in the ASCII normalisation (reported in `identifiersNormalised`); the content of figures in a standard is not read.

## 11. First controlled Bedrock run

This section is the dated record of the verification runs. Statements such as "3.0 stays opt-in" describe the state at that time; 2.0 was retired on 2026-12-05.


1. **Approve one paid call.** Choose one sample part of the fictional spec, e.g. Clause 5, which contains Gleichung (1). Use `maxModelCalls: 1` and the preview's token estimate.
2. **Compare the output** with `backend/tests/rule_json_v3/fixtures/spec.rules-3.0.json`:
   - `odos validate-rules` findings;
   - the Annex B cases through the oracle tests;
   - output tokens.
3. **Widen gradually.** Only then extend to the whole spec, then to one German law and one EU act, each with the 2.0 run of the same document beside it.
4. **Default.** 3.0 became the only format on 2026-12-05, after the benchmarks and the offline stabilization below.

The first full-document run (prompt 9) was audited by reprocessing its stored answers offline (`odos reprocess-rules`). The deterministic fixes (names, schema, merge, coverage, status) took it from 58 retained / 5 rejected / `schemaValid: false` to 63 retained / 0 rejected / `schemaValid: true`, and the possibly missing passages from 17 to 1. The remaining model defects are flagged by the semantic checks; prompt 10 addresses them.

### Browser runs on three document types (prompts 10 and 11)

Prompt 10 was run through the application on selected provisions of the fictional specification (10 clauses and annexes), the MBO (§ 2, § 6) and the EU Machinery Regulation (Art. 2, 10, 21, 25), one request per group and no correction round; every rule and rejected candidate was compared with the PDF and the Legal JSON. The deterministic defects were fixed and verified by offline reprocessing (§3, §4): coverage and replay of a selection, false findings on shared sentences, `unresolved` values, unconditional alternatives, "genügen", quantifiers, symbol tables and completing text; restatements folded; entities declared. The model defects led to prompt 11, which was then run once per document on the affected provisions as new uploads (a rerun on the same job is additive).

| | Prompt 10 | Prompt 11 |
|---|---|---|
| Spec: Annex B cases on the model's rules (test oracle, expected outcomes unchanged) | 9 / 12 | 11 / 12 |
| Spec: scope exclusions, 5.1.3 as an exception of 5.1.1, derogation limited by its subject | no | yes |
| MBO § 6: H as `wandhoehe + dachhoehe / 3`, exemptions as `may` rules with their conditions in `when` | no | yes |
| EU: rules about the product with the manufacturer as `actor`; each of the 17 exclusions listed in `unless` (as `unresolved` wording) | no (11 invalid) | yes (0 invalid; one empty `in` list in the scope) |

The Annex B mismatch is B10: the model kept the relation between the obstacle distance and the utilisation class `unresolved`, so the oracle answers "applicability unknown" where the document expects "met". Rule granularity was sound in all three profiles (one rule per independently reviewable requirement, exceptions attached, lookups and cases for tables); the fragmentation of the prompt-9 run came from restatements of annexes, not from the chunk boundaries.

Not confirmed by a real run: the defects listed in §10. 3.0 stays opt-in.

### Root-cause analysis (no paid call)

Every failing rule of both prompt versions was traced from the PDF to the validator finding, and its correct form was written by hand and validated: [rule-json-3-root-causes.md](rule-json-3-root-causes.md). Legal JSON carried every provision; the schema expressed every correct form. Fixes: aggregates over relations in the validator, Satz numbers after citation abbreviations in the parser, prompt 12. On the stored answers, the spec run goes from 2 to 0 invalid rules; the MBO and EU defects needed prompt 12 in a new run, measured below.

### Browser runs with prompt 12

New uploads (parser fix active), same selections as prompt 11, one call per group; then one targeted retest of the worst document (MBO) with up to three calls. Details, every rule classified, the correction round and the assessment: [rule-json-3-root-causes.md §8](rule-json-3-root-causes.md#8-results-of-the-prompt-12-retest).

| Run | Calls | Input / output tokens | Time | Rules | Invalid (current validator) | Oracle on the model's rules |
|---|---|---|---|---|---|---|
| Spec Clauses 1, 5–8, Annex A | 2 | 30,838 / 12,948 | 47 s | 28 (+1 scope) | 0 (2 before the reference resolution) | Annex B 10/16; 16/16 without the scope's two `unresolved` exclusions; B10 and its 4 variants met |
| MBO § 6 | 1 | 25,488 / 11,697 | 65 s | 15 | 4 | 6/13 wording cases (3 prohibitions inverted) |
| EU Art. 2, 10, 25 | 1 | 35,748 / 12,536 | 72 s | 28 (+1 scope) | 1 (an invented scope exclusion) | Art. 25 cases 2/10; 7/10 without the 17 `unresolved` exclusions |
| MBO § 6 retest, 3 calls | 2 | 62,528 / 22,943 | 132 s | 14 | 0 (2 repaired by the correction round) | 12/13 |

No candidate was rejected. 3.0 stays opt-in.

### Prompt 13 and the source-fidelity pipeline (no paid call)

Implemented after these runs and verified offline only: [rule-json-3-root-causes.md §9](rule-json-3-root-causes.md#9-prompt-13-and-the-source-fidelity-pipeline). On the stored prompt-12 answers the deterministic checks name the responsible rule or scope for 22 of the 24 failing oracle cases, and the guards refuse the two stored corrections that had replaced an invalid condition by a summarising yes/no fact. The oracle results themselves are unchanged, because no new model answer exists. The final benchmark planned in §9.6 of that document was run on 2026-12-03 (next section).

### Final benchmark (2026-12-03, paid)

Four selections (one held out), three repetitions of 3.0 with up to three calls, the one-call state rebuilt offline, and one 2.0 run each: 16 runs, $9.83. Seven of the eight go criteria were not met; the results, the defects and the fixes made afterwards are in [rule-json-3-root-causes.md §10](rule-json-3-root-causes.md#10-final-benchmark-of-2026-12-03). 3.0 stays opt-in and 2.0 stays in place.

### Testing locally with Docker

1. Run `docker compose up -d --build backend frontend`.
2. For a single part, open Rule Extraction → "Choose what to extract" → "Choose articles / § provisions" and tick one entry. A document without articles or § sections, such as the technical standard, offers its top-level clauses and annexes.
3. Check that the preview shows the current prompt version (§4). The preview is free; only "Start paid extraction" calls Bedrock.
4. A job extracted as Rule JSON 2.0 shows that its rules must be extracted again (§6).

### Stabilization of 2026-12-04 (offline, no paid call)

The pipeline was checked layer by layer against the whole local corpus and the 27 archived extractions; nothing was sent to a model. What changed, why, and what the replays show is in [rule-json-3-root-causes.md §16](rule-json-3-root-causes.md#16-stabilization-of-2026-12-04-offline-not-measured). In short: parser fixes for EU directives and embedded paragraph markers; the scope model above (`governs` lists, `except`, `for`, relations); corrections that can no longer make a right rule wrong; false positives removed where they arose; context for narrow selections; and the export statements above. Prompt 15 and the parser changes have not been measured in a live extraction.

### Extraction quality, 2026-12-23 and 2026-12-24

What the prompts 20 and 21, the checks of §3 and the second call of §4 change, measured with Amazon Bedrock (Claude Sonnet 4.6, `eu-central-1`, temperature 0) against the version before (prompt 19). Every run started without earlier rules.

**Method.** Three groups of texts, each with a list of its requirements that was fixed before the version it judges was run. An AI model wrote the lists; there was no second annotator:

- *Known:* sections of five real documents, 178 requirements of 2026-12-21. Their errors were read while this version was written, so they show how well known problems are solved, not how well it generalises.
- *First unread set:* three fictional texts (a German law, a German standard, an English act), 111 requirements. Measured with prompt 20.
- *Second unread set:* four further fictional texts, 137 requirements, written on 2026-12-23 before the changes of prompt 21 and kept unread since. Measured with the version here.

A separate model request that does not know which version it sees grades each requirement: *correct*, *partly*, *wrong* (a rule says something the text contradicts), *invalid* (a rule exists but cannot be evaluated) or *missing*; the last three are called serious. Compared with grades given by hand it agrees on the verdict in 76 % of the cases and on "serious or not" in 97 %; a second grading of the same rules changes 9 % of the verdicts.

**With the same number of calls.** Rows marked * need no request of their own. They are the first answers of a graded run, read again: the blind grades hold where the rules are the same, and the requirements whose rules differ (6, 19 and 20 in the three rows) were graded by hand, knowing the version.

| Known documents, 178 requirements | correct / partly / serious | wrong / invalid / missing | estimated cost |
|---|---|---|---|
| Before, one call | 120 / 39 / 19 | 3 / 9 / 7 | $2.73 |
| the same answers, read by the checks and repairs of this version * | 124 / 40 / 14 | 2 / 6 / 6 | $2.73 |
| Now, one call * | 139 / 26 / 13 | 2 / 6 / 5 | $2.82 |
| **Now, up to two calls** | **148 / 25 / 5** | 3 / 1 / 1 | $3.89 |
| Second run: before, one call | 106 / 39 / 33 | 5 / 11 / 17 | $2.67 |
| the same answers, read by the checks and repairs of this version * | 115 / 48 / 15 | 5 / 8 / 2 | $2.67 |
| **now, up to two calls** | **136 / 31 / 11** | 6 / 0 / 5 | $3.80 |
| Before, up to three calls (without 2014/30/EU: 153) | 106 / 41 / 6 | 1 / 2 / 3 | not recorded |
| Now, up to two calls (without 2014/30/EU: 153) | 124 / 25 / 4 | 2 / 1 / 1 | $3.39 |

| Document (requirements), first run | Before, one call: correct / partly / serious | Now, up to two calls | Cost before → now |
|---|---|---|---|
| Directive 2014/30/EU (25) | 19 / 5 / 1 | 24 / 0 / 1 | $0.34 → $0.50 |
| EN ISO 12100 (30) | 24 / 4 / 2 | 25 / 4 / 1 | $0.37 → $0.56 |
| Musterbauordnung (51) | 35 / 11 / 5 | 41 / 10 / 0 | $0.93 → $1.29 |
| Directive 2006/42/EC (35) | 25 / 5 / 5 | 29 / 6 / 0 | $0.53 → $0.70 |
| Directive 2014/68/EU (37) | 17 / 14 / 6 | 29 / 5 / 3 | $0.56 → $0.84 |
| **Known (178)** | **120 / 39 / 19** | **148 / 25 / 5** | **$2.73 → $3.89** |
| Second unread set: law, German (35) | 20 / 9 / 6 | 18 / 11 / 6 | $0.52 → $0.42 |
| standard, German (34) | 18 / 6 / 10 | 26 / 4 / 4 | $0.35 → $0.49 |
| specification, English (34) | 27 / 4 / 3 | 22 / 11 / 1 | $0.30 → $0.38 |
| act, English (34) | 13 / 10 / 11 | 21 / 8 / 5 | $0.64 → $0.54 |
| **Second unread set (137)** | **78 / 29 / 30** | **87 / 34 / 16** | **$1.81 → $1.82** |
| **the same, second run** | **81 / 32 / 24** | **93 / 32 / 12** | **$1.82 → $1.98** |
| First unread set (111), prompt 20 | 71 / 15 / 25 | 82 / 17 / 12 | $1.55 → $1.79 |

- **Serious errors are fewer in every group:** 19 → 5 and 33 → 11 in the two runs of the known documents, 30 → 16 and 24 → 12 in those of the second unread set, 25 → 12 on the first. The gain is in requirements that were invalid or missing before. Statements that contradict the text did not become reliably rarer (3 → 3, 5 → 6, 3 → 4, 2 → 0 and 1 → 4).
- **Fully correct requirements are more on the known documents (120 → 148 and 106 → 136),** where prompt 20 had shown no gain (118), and on the Musterbauordnung in particular (35 and 32 → 26 → 41 and 36). On the second unread set they are 78 → 87 and 81 → 93, but not in every text: the German standard and the English act are better in both runs, the English specification is worse in both (27 → 22 and 23 → 20), the German law once worse and once better (20 → 18, 20 → 27). That is no proof of a general gain in fully correct requirements.
- **Rules that say something the text does not support did not become fewer, and on unread texts they are more:** 0 of 167 → 3 of 226 and 6 of 161 → 5 of 225 on the known documents, 7 of 118 → 10 of 140 and 4 of 122 → 12 of 146 on the second unread set, 4 of 88 → 8 of 116 on the first.
- **Checks and repairs alone** remove 5 of the 19 serious errors, prompt and context 1 more and add 15 fully correct requirements, and the second call removes 8 and adds 9. In another run of the version before, the checks and repairs alone take the serious errors from 33 to 15: an answer whose rules had been rejected for their form can be read now.
- **Variation.** Both versions were graded twice on the known documents and on the second unread set. Two runs of one version differ by up to 14 fully correct requirements and 14 serious errors. The requirements of one provision depend on each other. No significance is claimed.
- **Cost and time.** Known documents: $2.73 → $3.89 (+42 %), 335 s → 441 s of processing added up over the documents (+32 %), 302,000 → 661,000 input tokens (the larger prompt is read from the prompt cache after the first request) and 105,000 → 137,000 output tokens. With one call the cost is +3 %. Second unread set: $1.81 → $1.82 and $1.82 → $1.98, 93 s → 104 s and 94 s → 119 s. Dollar amounts are estimates from a price list ($3.30 / $16.50 per million tokens, cache reads at a tenth), not a bill.
- API and CLI still default to one call; the dialog preselects up to two.

**Extracting again.** Every graded run of a known document was merged with every other one, as if the second had been a later extraction of the same provisions, and the second was then repeated twice. Each time without decisions, with every rule accepted, and with a mixture of accepted, rejected, edited and undecided rules:

| | 2026-12-23, 198 pairs | Now, 490 pairs (those and later runs) |
|---|---|---|
| rules a third run adds (no decisions / all accepted / mixed) | 0 / 1,037 / 521 | 0 / 0 / 0 |
| valid rules the merge made invalid | 6 / 19 / 29 | 0 / 0 / 0 |
| decided records changed or lost | 0 / 0 / 0 | 0 / 0 / 0 |
| graded requirements reported as no longer stated (no decisions) | 19 of 7,114 | 7 of 17,240, all still in force |

The 7 were read one by one: a rule of the same passage that is in force still says each of them, and the grader had credited another rule. Before a further requirement counted as one of its own (§4), 24 were reported, and in 5 of them, all about one provision, the second half of a sentence that no run could formalise was only kept as another reading. The price is a longer list. Where it cannot be proven that two versions say the same, both are kept: the first runs held 21,076 rules, the merged sets 31,818, and 5,080 more versions are kept as other readings. Of the 10,742 added rules, 9,459 carry an open point that names the rule they stand beside. With every rule accepted, 430 of 21,076 decisions lapse and have to be confirmed, because the later run adds a derogation, a definition or a relation that can change the rule.

**Definitions as context.** The earlier and the new selection of definitions were compared with two versions of the prompt on the five known documents: 245 and 244 of 356 requirements correct, 22 and 29 serious errors (8 each in the later pair). The difference is within chance. On probe texts with abbreviations, rules named the full term in 12 of 27 places with the new selection and in 6 of 27 with the earlier one. Annex IV of 2014/30/EU, for which an earlier experiment with more context had produced no rule in three runs, gave 10 rules without an invalid one in each of three runs (prompt 20). So the new selection helps with abbreviations and brings back neither known failure; a general gain is not shown.

**What stays open.**

- Two graded runs of this version per text, and one author for the expectations of the unread texts.
- An exception or relaxation that stands in another sentence or paragraph than its requirement is still missed in places. The checks name it; the correction does not always bring it.
- With one call, a rule often reads a fact of another object without declaring how the two are related. The rule is invalid and says so; the relation is not invented.
- Where two runs word one requirement differently and neither version can be proven to hold the other, a person decides which one stays.
- What only the text of a new rule names besides, and its logic does not, is no additional demand for the merge. Such a version is kept as another reading of the earlier rule. So is a duty whose words all stand in one longer free text of the earlier rule, unless one is an act and the other a record of it.
- How often something must be done has no field in Rule JSON 3.0 and stays in the text of the rule.
- While testing prompt 20, one rule of the first unread standard and the first two sentences of the first unread act became visible. Nothing was changed because of them.

### Rules the SHACL validation left undecided, 2026-12-30

The SHACL benchmarks of the pull requests 199 to 203 left 15 and 16 of 25 decidable rules undecided in their last two runs. Each was traced to its cause: a missing or ambiguous property of the test twin (most of them), a limit of the shape generation or its verification, an extraction error that current prompts no longer make, or one that they still make. Only the last group is changed here (workflow 6, §3 and §4); prompt, first request, SHACL, RUML and twin mapping are the same.

**Method.** Both versions read the same recorded first answers, so a difference comes from the checks, the repairs and the correction, not from chance in the first answer. Up to two calls, Claude Sonnet 4.6, `eu-central-1`. An AI model that did not know which version it saw graded the rules; there was no second annotator.

| Text | Rules | Rules that cannot be evaluated | Wording not reflected / possible issues | Cost | Model time |
|---|---|---|---|---|---|
| Musterbauordnung, 7 provisions | 109 | 7 → **1** | 5 / 66 → 4 / 49 | $1.83 → $2.06 | 397 s → 436 s |
| Directives 2014/30/EU, 2014/68/EU and 2006/42/EC, 8 parts | 115 | 0 | 3 / 49 → 2 / 49 | $1.79 | 331 s |
| *Held out:* a garage ordinance, BDSG § 78, Regulation (EU) 2023/1230 Art. 15 | 65 | 3 → 2 | 0 / 73 → 0 / 71 | $1.20 → $1.24 | 234 s → 246 s |
| **Total** | **289** | **10 → 3** | **8 / 188 → 6 / 169** | **$4.82 → $5.09** | **962 s → 1,013 s** |

- **Musterbauordnung:** 17 rules differ. Graded blind, 16 are better and one was worse (a check did not see that an exception takes up a permission; corrected afterwards, and the rule is now as before). Wrong rules 7 → 0, partly right 9 → 10, correct 1 → 7; rules with a statement the text does not make 4 → 2.
- **Held-out texts, version frozen before the run:** 80 statements, listed before any extraction. Both versions get the same grade for each: 46 correct, 26 partly, 4 wrong, 3 invalid, 1 missing; 12 statements without support in both. The changes did no harm there, and they brought **no gain**.
- **Two defects showed in that run and were corrected after it:** the unit "ppm" was unknown, and a guard refused a right correction because it did not read the name of a collection. The numbers of the table include them; the invalid statement of the ordinance is stated correctly since. This is no independent result any more.
- **False alarms on 15 stored runs (no paid call):** 34 fewer (17 `source_value_missing`, 6 `exception_left_out`, 3 each of `waiver_not_excepted`, `condition_not_in_logic` and `qualifier_not_in_logic`, 2 `modality_wording`), and 17 new findings that hold.

**Open.** What the held-out texts still get wrong is the same in both versions: a duty to check becomes the state that is checked; a belief ("has reason to believe") becomes the fact; a phrase such as "on every storey" stays in the description; the row "up to 45 degrees" of a table is looked up as exactly 45. A limit that only the label of a fact holds is a hint, no reason for a correction. No English text was held out. Most rules that stay undecided need data the twin does not have.
