# SHACL generation: how a shape is written, and how good the shapes are

Measured on 2026-12-28 with Claude Sonnet 4.6 on Bedrock (`eu-central-1`), against `develop` at `38e8172`. This changes
which shapes are generated. It does not change what may be concluded from them: at the time of these measurements every
generated shape was unverified and gave no `pass` or `fail`. The check that came later is described in
[shacl-semantic-verification.md](shacl-semantic-verification.md).

## Result of the first version

These numbers are from before the review of the pull request. What the review changed is measured [below](#after-the-review).

50 rules with a hand-written expected outcome for every object. 41 can be checked on their twin, 9 cannot. A rule counts as
right only if its shape gives the expected outcome for every object of the twin **and** of every variant of it (value missing, exactly
at the limit, exception applies, ...). The approach was chosen on the development half. The held-out half was scored after
the prompts and the logic were final.

| | develop, development | new, development | develop, held-out | new, held-out (two runs) |
|---|---|---|---|---|
| Checkable rules exactly right | 2 / 19 | 17 / 19 | 9 / 22 | **18 / 22** and **18 / 22** |
| Checkable rules with a shape (coverage) | 13 / 19 | 19 / 19 | 14 / 22 | 22 / 22 and 22 / 22 |
| Rules correctly reported as not checkable | 6 / 6 | 6 / 6 | 2 / 3 | 3 / 3 and 3 / 3 |
| Violations found / wrong / missed | 34 / 7 / 17 | 78 / 1 / 3 | 24 / 5 / 3 | 52 / 4 / 2 and 51 / 4 / 3 |
| Model cost, 25 rules | $1.42 | $2.69 | $1.25 | $1.92 and $1.94 |
| Mean time per rule | 15 s | 31 s | 14 s | 27 s and 28 s |

"Violations" counts only shapes that were made: rules without a shape are missing from develop's numbers.

| Exactly right | MBO | Machinery | EMC | PED | Other |
|---|---|---|---|---|---|
| develop, development | 2 / 8 | 0 / 3 | 0 / 3 | 0 / 5 | – |
| new, development | 7 / 8 | 3 / 3 | 3 / 3 | 4 / 5 | – |
| develop, held-out | 2 / 3 | 1 / 2 | 1 / 1 | 0 / 4 | 5 / 12 |
| new, held-out (both runs) | 3 / 3 | 2 / 2 | 1 / 1 | 2 / 4 | 10 / 12 |

"Other" are rules of invented domains (racks, clinic, water, electrical, records, stairs), there to show that nothing is
tuned to the four regulations. The twins are the existing ones of the repository and the audit, in JSON and Turtle.

## What was tried for the first version

Development half, one run each. Every row builds on the catalogue.

| Strategy | Exactly right | Wrong / missed violations | Cost | Time per rule |
|---|---|---|---|---|
| develop: three best pattern cards by word match | 2 / 19 | 7 / 17 | $1.42 | 15 s |
| Catalogue of the whole twin, prompt unchanged | 5 / 19 | 27 / 21 | $1.07 | 14 s |
| + analysis before the shape | 13 / 19 | 12 / 14 | $0.75 | 11 s |
| + hints on query logic | 13 / 19 | 3 / 12 | $0.84 | 13 s |
| + hints + model reviews the result of its own shape | 12 / 19 | 12 / 13 | $1.11 | 17 s |
| + **independent examples** | 16 / 19 | 2 / 7 | $2.03 | 26 s |
| The same in the product, corrections limited to two | **17 / 19** | 1 / 3 | $2.69 | 31 s |

- Better retrieval alone gives every rule a shape, but also more wrong ones. It pays off only with the analysis.
- A model that reviews its own shape repeats its own misreading. It costs more and finds nothing.
- Examples written by a call that never sees the shape do find misreadings. They cost about as much as the shape itself.
- One run has a spread of one or two rules. The differences between 12, 13 and 13 mean nothing. Those to 5 and 17 do.

## How it works now

1. **Catalogue** (`twin_catalog.py`). The model sees every class with its properties, data types, ranges, listed texts, links and how
   many objects have a value: 1,800 to 36,000 characters for the existing twins. It is in the cached part of the prompt, so further
   rules on the same twin pay a tenth for it. Above 100,000 characters the model first selects classes. The word match
   (`scout_patterns`) no longer decides what the model sees. It is kept for the LLM evaluator.
2. **Analysis, then shape** (`shacl_generator.py`). The answer states the obligation, the population, conditions and exceptions, and for each
   fact its place in the twin, its unit and any difference in meaning. Only then it decides whether the rule can be checked.
3. **Technical gate**. As before, plus a check for filters on variables their group does not bind, which are silently false, and for
   classes, properties and names the twin does not have (`query_checks.py`). The former Gate 4b is gone: it refused correct shapes on twins without a violation. Everything runs in a
   separate process with a hard time limit, on small twins too (`isolated.py`).
4. **Independent examples** (`shape_examples.py`). A second call writes small twins with the expected outcome from the rule and the
   catalogue. It gets nothing the first call concluded. If the shape disagrees, the model sees the example and decides which of the two is
   right, at most twice. The best version is kept. An example counts as confirmed only if the shape evaluated its object: "no
   violation" for an object that is no target, or that the condition of the query leaves out, is logged as not checked. A violation
   counts only if the recheck of point 7 ended with a clear result for it. Examples
   with classes, properties or names the twin does not have are not used. If the shape finds nothing wrong in an example with a "possible
   violation", the writer of the examples first decides again, without learning about the shape. Agreement does **not** verify a shape.
5. **Conditions the twin does not record.** They are no longer taken as met. They stay with the shape, and its violations are reported
   as possible ones that name the condition (`condition_not_recorded`), also with a verified shape. If both calls name such a
   condition, no correction can drop it.
6. **Evaluation** (`sparql_semantics.py`). Three deviations from the SPARQL standard gave wrong results with correct shapes: a
   value exactly at the limit was reported (2.4 as a double is below the decimal 2.4), `xsd:date()` always failed, and
   "unknown and false" was an error instead of false. Numbers are calculated exactly but keep their data type and text, so
   `sh:datatype` and `datatype()` work as the standard says. A text or a typed literal is a date only if all of it is
   one, including the offset (at most 14:00): rdflib read `"2025-03-01+99:99"^^xsd:date` as 1 March.
7. **Missing values** (`missing_values.py`). A shape can turn "not recorded" into "no" with `!BOUND`, `COALESCE`, `NOT EXISTS` or
   `sh:minCount`. Every reported object is therefore evaluated again with a missing value as unknown. If the violation is gone, the object
   is undecided. If the recheck runs out of time, or a missing value is counted, compared or read below `sh:not` or a linked object,
   the violation is shown as a possible one. A missing link to another object still counts, if the twin has such links at all.
8. **Rule context** (`triage_scout.py`). Scopes and derogations now come from the functions of the Rule JSON model. Before,
   a scope linked by a relation and the replacing requirement of a derogation were lost.

## Stale shapes

A cached shape was used again if the names of its paths existed in the twin. So it survived a change from metres to millimetres,
of a data type or of a definition, and new classes it did not know. A shape that matched half of the paths kept a new one from being written.

A shape is now used again only for the same rule and context, twin structure, definitions, prompts and model. The structure covers
classes, properties, data types, links, the order of magnitude of numbers and everything that can state a unit: the text around a
number ("2.4 m"), short texts ("m"), IRIs outside of the twin, and what the twin says about a property. These are compared for each way
that leads to an object and for each name of a name/value node, so a change is found although the other unit is still used elsewhere. An
approved shape comes first. Rejected ones are never used. `regenerate=true` on `POST /api/validation/run` writes new shapes without waiting for a change.

Shapes in an existing `shape_cache` table do not match the new key and are written anew. No migration is needed.

Checked in the Docker stack with real calls, first version (MBO § 47 and § 38, school twin; results equal to the expected objects each time):

| Run | Shapes | Time |
|---|---|---|
| 3 rules, first one already cached | 1 reused, 1 new, 1 not checkable | 41 s |
| Same twin, one height corrected | 2 reused, new violation found | 14 s |
| Heights in millimetres, 1 rule | 1 new, limit 2400 | 16 s |
| `regenerate=true`, 1 rule | 1 new | 18 s |

After the review this could be repeated only in part, because of the token limit: the shape of § 38 was written and used again with the
expected objects. The rule from § 47 got no answer. A change of unit is covered by tests for eight ways to state one.

## After the review

The review found that units, missing values and unrecorded conditions were handled wrongly in places. The changes are described
in points 4 to 7 and in "Stale shapes" above. The held-out rules are **no longer unseen**: their errors led to these changes. So 14 new rules
were written with their expected outcomes before anything ran on them: 6 on missing values, 3 with a condition the twin does not
record, 3 with units stated in the twin, and 2 where a missing object is the violation.

| | develop, 14 new | now, 14 new | first version, held-out | now, held-out |
|---|---|---|---|---|
| Checkable rules exactly right | 5 / 14 | **14 / 14** | 18 / 22 and 18 / 22 | **20 / 22** |
| Checkable rules with a shape | 8 / 14 | 14 / 14 | 22 / 22 | 22 / 22 |
| Rules correctly reported as not checkable | – | – | 3 / 3 | 3 / 3 |
| Violations found / wrong / missed | 26 / 3 / 0 | 68 / 0 / 0 | 52 / 4 / 2 and 51 / 4 / 3 | 51 / 0 / 3 |
| Model cost | $0.21 | $0.87 | $1.92 and $1.94 | $2.03 |
| Mean time per rule | 5 s | 21 s | 27 s and 28 s | 29 s |

- The new rules were run twice, 14 / 14 each time. Between the runs the prompts changed because of errors in the older rules.
- The new rules are simpler than the older ones and use the same twins as the "other" domains. They test the points of the review, not everything.
- **Missing values, without the model**: the held-out shapes of the first version, run again with the new evaluation, are right for 20 instead of 18 of
  22 rules in both runs. All wrong violations but one are gone, and no correct one is lost.
- **The development half could not be completed.** The daily token limit of the Bedrock account was reached and 10 of its 25 rules were cut short.
  Of the other 15, 9 of 10 checkable rules are right and 5 of 5 are correctly refused. The run before, with slightly older prompts,
  was complete: 16 / 19. All three rules it got wrong were right in a later run.
- "Violations" counts certain and possible ones. A possible violation counts as right if the requirement is not met.

## Final end-to-end run

Rules that were already extracted from the real directives and the Musterbauordnung were checked on two larger twins, a biogas plant and a
school (invented). 79 rules were chosen, and the expected results were written down before the first run. The daily token limit of the Bedrock
account split the run into parts. Errors found on the way were fixed, so the rules did not all run with the same prompts. **42 rules ran with the final
prompts, 30 more only with earlier ones, 7 not at all** (3 of EMC Art. 17 and Annex I, 3 of Machinery, 1 of the MBO).

| Rules as expected | Final prompts | Latest result of each rule |
|---|---|---|
| PED 2014/68/EU, biogas plant | 2 / 2 | 16 / 16 |
| Machinery 2006/42/EC, biogas plant | 0 / 1 | 16 / 17 |
| EMC 2014/30/EU, biogas plant | 13 / 13 | 13 / 13 |
| Musterbauordnung, school | 22 / 24 | 22 / 24 |
| Musterbauordnung, a real tower without the needed data | 2 / 2 | 2 / 2 |
| **All** | **39 / 42** | **69 / 72** |

- Final prompts: 29 violations found, 4 wrong (one rule), 2 missed (two rules refused as not checkable). $0.10 per rule. All are shown as possible violations,
  because generated shapes were unverified at that time.
- The three errors:
  - Machinery Annex I 1.2.4.3 (an emergency stop must not replace other measures): the twin only says that the emergency stop reduces the risk. The model
    took this for the forbidden state in three of five measurements with different versions of the prompts, and refused the rule in the other two.
  - MBO § 33(1): refused, because the twin has no usage units. The school as a whole would be one.
  - MBO § 35(3): refused, or checked without noticing that the exit through an unprotected space is not a direct one.
- **Repeatability**: 21 of the 42 rules ran a second time with the same prompts and temperature 0 ($2.01). See the table below.
- **The held-out rules above were not repeated with the final prompts.**

| 21 rules, two runs with the same prompts | Result |
|---|---|
| As expected | 18 and 17 |
| The same objects reported | 16 / 21 |
| The same decision, shape or refusal | 20 / 21 |
| Every expected violation found in one run found in the other | 27 / 27 |
| Wrong violations | 4 and 2 |

- Every wrong violation is in one of the 5 rules whose reported objects changed, but the change was not always an error:
  - Machinery 1.2.4.3 turned around: four machines with "reduces the risk" in the first run, the only one without it in the second. The property does not say what the rule asks for.
  - EMC Art. 9(4) was right in the first run. In the second its shape reports `true`, `false` and a missing value alike, so that no device can comply.
    The examples were only corrected if none complies, and here one did, because the rule does not apply to it. **Fixed after these runs**, see below.
  - PED 2.10 and EMC Art. 7(3) also reported further objects (pipes, a generating set) whose scope the expected results leave open. MBO § 35(3) got a shape instead of a refusal; the violation is missed either way.
- One further rule (MBO § 35(2)) named an open condition in the second run only: the same violations, once with and once without the note.
- So a single run is no reliable statement about a single rule. This is one reason why a shape needs a verification of its own.

What the run showed and what was changed:

- **Requirement and condition were mixed up**, in three places. The analysis now says for each fact whether it is the requirement or a condition, and
  whether the twin records it, proves a breach of it, only suggests it, or does not have it. The model is asked once more if a shape is written although the
  requirement is not recorded, if a rule is refused although it is, and if a breach only follows from what the twin records. If no example of the independent call
  complies with the rule, because an open condition was taken for a violation, the examples are corrected once.
- **The same mistake next to an example the rule does not apply to** was not noticed: EMC Art. 9(4), and five other rules in which it did no harm.
  Now the writer of the examples also decides again if the independent shape finds nothing wrong in a "possible violation". This adds a request to 9 of the
  63 generations above. 7 of them were measured again ($0.97 with the 2 below): all as expected, and Art. 9(4) now reports only the device without
  instructions. The budget ended before the other 2 (MBO § 38(3) and § 39(5), second run) were finished. 53 of the other
  54 were replayed with the recorded answers and are unchanged (the last one could not be, see the next point). If the writer
  confirms its example, the model still decides: the mistake is less likely now, not impossible.
- **The catalogue was not always the same text.** Two examples are shown of a property with many texts, and equally frequent ones came in the order of
  the triples. The tower got up to four different prompts for the same data. They are sorted now. The catalogue of the biogas plant is the same as in the
  runs above, that of the school shows two other room names as examples.
- **Rules that forbid a class.** A query that reads nothing about its objects is undecided, unless the shape states that the rule does not allow such
  objects at all. The model is asked for this once. Tested offline only: none of the 79 rules is of this kind.
- **A query that starts with an optional value** counted objects without the value as checked. A verified shape would have passed them.
- **A rule the twin cannot answer** is remembered like a shape, with the same key. It is asked again after a change of the structure of the twin, of the rule, its
  definitions, or the prompts, and with "regenerate". Failed requests are not remembered.

Docker, API and browser were tested with the recorded answers of the run: the same violations, 72 requests for 24 MBO rules in the first validation and none in the second.
A new property leads to new requests, a changed value does not. On 8 changed twins the shapes of the two calculated PED rules agree with a separate calculation in 16 of 16 cases.

## What is still wrong

| Rule | Error |
|---|---|
| PED Art. 8(3) | An empty address is missed. The twin records it with a language tag (`""@de`), and `?address = ""` is false for it in SPARQL |
| MBO § 38(4) | The elevation of the lower surface is read as the height of the fall: violations are missed, not in every run |
| Pitch of stairs | An escape stair is left out, because the document excludes it elsewhere. The expected outcome includes it, which is open to debate |

- **Too many open conditions.** In the last run a condition was named for 12 of the older rules. Read by hand, 4 of these are really
  open, for example an exception for machines whose risk an emergency stop cannot reduce. In the other 8 the twin or the text decides them.
  The violation is then reported, but as a possible one. The note applies to the whole shape, not to single branches of a rule.
- **Units that are stated nowhere** are only noticed through the order of magnitude: a change by a factor of 10 without any stated unit can be missed.
  A changed short text (a status, a note) makes a shape stale as well, because it cannot be told apart from a unit.
- Only literals count as missing values, see [shacl-safety-baseline.md](shacl-safety-baseline.md#known-limits).
- **Cost and time**: about 1.5 to 1.9 times the cost of develop and twice the time per rule, on the short new rules four times.
  Rules are still generated one after the other. The questions about contradictions add requests, mostly for rules that rest on a missing part.
- The time limit covers the gate and the examples, not the final run of a shape on the twin.
- The selection of classes for very large twins is tested only with a stand-in for the model. No existing twin is that large.
- The application keeps shapes in memory: a restart forgets them.
- 55 checkable rules are a small sample, and the expected outcomes were written by the author of the evaluation, not by an expert of the domain.

The evaluation (cases, runner, answers) is kept outside the repository, because it contains extracts of the development
system. The regression tests are in `backend/tests/validation/shacl/test_shape_generation.py`.
