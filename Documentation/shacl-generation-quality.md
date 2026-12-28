# SHACL generation: how a shape is written, and how good the shapes are

Measured on 2026-12-28 with Claude Sonnet 4.6 on Bedrock (`eu-central-1`), against `develop` at `38e8172`. This changes
which shapes are generated. It does not change what may be concluded from them: a generated shape stays unverified and
gives no `pass` or `fail`, see [shacl-safety-baseline.md](shacl-safety-baseline.md).

## Result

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

## What was tried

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
3. **Technical gate**. As before, plus a check for filters on variables their group does not bind (`query_checks.py`). They
   are silently false. The former Gate 4b is gone: it refused correct shapes on twins without a violation. Everything runs in a
   separate process with a hard time limit, on small twins too (`isolated.py`).
4. **Independent examples** (`shape_examples.py`). A second call writes small twins with the expected outcome from the rule and the
   catalogue. If the shape disagrees, the model sees the example and decides which of the two is right, at most twice. The
   best version is kept. Agreement does **not** verify a shape.
5. **Evaluation** (`sparql_semantics.py`). Three deviations from the SPARQL standard gave wrong results with correct shapes: a
   value exactly at the limit was reported (2.4 as a double is below the decimal 2.4), `xsd:date()` always failed, and
   "unknown and false" was an error instead of false.
6. **Rule context** (`triage_scout.py`). Scopes and derogations now come from the functions of the Rule JSON model. Before,
   a scope linked by a relation and the replacing requirement of a derogation were lost.

## Stale shapes

A cached shape was used again if the names of its paths existed in the twin. So it survived a change from metres to millimetres,
of a data type or of a definition, and new classes it did not know. A shape that matched half of the paths kept a new one from being written.

A shape is now used again only for the same rule and context, twin structure, definitions, prompts and model. The structure covers
classes, properties, data types, links, listed texts and the order of magnitude of numbers, not single values. An
approved shape comes first. Rejected ones are never used. `regenerate=true` on `POST /api/validation/run` writes new shapes without waiting for a change.

Shapes in an existing `shape_cache` table do not match the new key and are written anew. No migration is needed.

Checked in the Docker stack with real calls (MBO § 47 and § 38, school twin; results equal to the expected objects each time):

| Run | Shapes | Time |
|---|---|---|
| 3 rules, first one already cached | 1 reused, 1 new, 1 not checkable | 41 s |
| Same twin, one height corrected | 2 reused, new violation found | 14 s |
| Heights in millimetres, 1 rule | 1 new, limit 2400 | 16 s |
| `regenerate=true`, 1 rule | 1 new | 18 s |

## What is still wrong

| Rule | Error |
|---|---|
| PED Art. 6(5), 6(6) and 8(3) | An entry that is missing in the twin is reported as a violation instead of being left open. For 8(3) one run also missed an empty address |
| Age of records | The same: a record that does not say whether it is under legal hold is reported. **develop had this rule right** |
| MBO § 38(4) | The elevation of the lower surface is read as the height of the fall: violations are missed |
| Pitch of stairs | An escape stair is left out, because the document excludes it elsewhere. The expected outcome includes it, which is open to debate |

- **Cost and time**: about 1.5 to 1.9 times the cost and twice the time per rule. Rules are still generated one after the other.
- A rule that cannot be checked is not cached and asks the model in every run, as before.
- The time limit covers the gate and the examples, not the final run of a shape on the twin.
- The selection of classes for very large twins is tested only with a stand-in for the model. No existing twin is that large.
- The application keeps shapes in memory: a restart forgets them.
- 41 rules are a small sample, and the expected outcomes were written by the author of the evaluation, not by an expert of the domain.
  After the last run two details changed: which text of a name/value pair counts as the name (one checkable and one
  uncheckable rule affected, both measured again and right) and the rounding of the order of magnitude in the cache key.

The evaluation (cases, runner, answers) is kept outside the repository, because it contains extracts of the development
system. The regression tests are in `backend/tests/validation/shacl/test_shape_generation.py`.
