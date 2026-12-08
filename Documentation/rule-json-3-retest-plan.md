# Rule JSON 3.0: targeted retest after post-benchmark round 2

Status: **plan, not run.** Nothing here has been sent to a model. Every run needs a paid Bedrock request and therefore the
explicit approval of its budget first. Background: [rule-json-3-root-causes.md §10](rule-json-3-root-causes.md#10-final-benchmark-of-2026-12-03)
(the measured benchmark, unchanged) and [§11](rule-json-3-root-causes.md#11-post-benchmark-round-2-2026-12-04) (the
fixes, checked offline only).

## 1. Purpose

The benchmark of 2026-12-03 ran 16 runs. Most of its failures are now either fixed or reported by a check, but only on
stored answers. This retest asks one question per remaining failure, with the fewest runs that can answer it:

| Failure (benchmark) | Question | Selection |
|---|---|---|
| D2 answers with prose, drafts, number lists | Does prompt 14 give one JSON object per reply, and is every unusable reply reported as unreadable? | all runs below |
| D3 corrections that made faithful rules wrong | Does any applied correction make a faithful rule wrong? | specification (A) |
| D7 / scope: no scope, exclusions as one fact | Is a scope with one `unless` entry per excluded item extracted, and is a missing one reported and corrected? | specification (A), EU regulation (C), EU directive (U) |
| D4 derogation that can never apply, exclusion fact as condition | Are derogations reachable and exclusion facts kept out of rule conditions? | EU directive (U) |
| Measuring conventions (MBO-type § 6 Abs. 6–7) | Are the conventions definitions with every stated value, read by the requirements they change? | MBO (B) |
| Source check unreadable in 7 of 12 runs | Is every source-check answer usable, or reported per part? | all runs below |

## 2. Frozen state

Before the first run: the working tree of the post-benchmark round 2 is committed (by the user), the containers are
rebuilt from that commit, and its hash, prompt version (14), workflow version (3) and model are written into the
retest's `README.md`. No code changes between the runs of the retest. A defect found during the retest is recorded and
fixed afterwards, never between runs.

## 3. Runs

All runs: Rule JSON 3.0, `maxModelCalls` 3, the same model and region as the benchmark, the same Legal JSON documents
(not re-parsed). Each run is first previewed (`POST /api/jobs/{id}/rule-extraction/preview`, no request), and its
estimate is compared with the budget below.

| ID | Document | Selection | Runs | Estimated cost (list price) |
|---|---|---|---|---|
| R-A | fictional test specification | `doc/c-1`, `doc/c-6`, `doc/c-8` | 2 | about 1.00 USD |
| R-B | MBO | `doc/teil-2/par-6` | 2 | about 1.20 USD |
| R-C | EU machinery regulation | `doc/chp-1/art-2`, `doc/chp-2/art-10` | 1 | about 0.70 USD |
| R-U | EU pressure equipment directive | `doc/art-1`, `doc/art-4` | 2 | about 1.20 USD |
| | | | **7** | **about 4.10 USD, ceiling 5.00 USD** |

The estimates scale the measured costs of the benchmark (0.50–0.82 USD per three-call run of a larger selection) by
the size of the selection. Prompt 14 is about 1 % longer than prompt 13. The ceiling is a stop rule: a run that would
exceed it is not started.

## 4. Criteria (fixed before the first run)

The criteria are judged by the same method as the benchmark (§10.3: every rule against its source by a person, the
unchanged test oracle where it exists). They are written as properties, not as expected rules, so that no expected
outcome enters the code.

1. **Answers.** Every reply of every call is read as one JSON object or reported unreadable; no part is reported
   complete on prose, a draft or a number list.
2. **Source check.** Every part states its `sourceCheck`; at least 5 of 7 runs have a usable source check in every part.
3. **No harmful correction.** 0 applied corrections that make a rule wrong which the first answer had right (each
   applied correction compared with the first answer by a person).
4. **Scope.** Where the selection holds an applicability provision (R-A, R-C, R-U): a scope cites it in every run, with
   one `unless` entry per excluded item; `scope_missing` 0 in the final rule set; every `exclusion_not_stated` checked by
   a person.
5. **Derogations and exclusions.** `derogation_never_applies` and `exception_never_applies` 0 (invalid), every
   potential one checked; `exclusion_fact_as_condition` 0 or justified by a person.
6. **Conventions.** In R-B, every convention of Abs. 6 and 7 is a definition with all stated criteria and values
   (`source_value_missing` 0 on definitions) and read by the requirement it changes (`convention_not_applied` 0).
7. **Oracle.** R-A at least as good as the benchmark's three-call A runs (16/16 Annex B cases, 2/2 probes).
8. **No new silent errors.** The number of rules a person judges wrong without any finding is not higher than in the
   benchmark runs of the same selections.

The retest passes when 1–8 hold in every run. It does not decide the replacement of 2.0 on its own: that needs §5.

## 5. Reserved unseen document

For the independent check afterwards, one document is reserved that no part of the pipeline, its tests, prompts,
examples or the benchmark has used, and of a type the benchmark did not have: a German federal ordinance with its own
scope provision, definitions and an annex with technical values. Proposed: the German workplace ordinance
(Arbeitsstättenverordnung, ArbStättV). A search of the repository and of the benchmark archive found no use of it. The
user may choose another document with the same properties.

Rules for it:

- Nobody who changes the pipeline reads it before its run. Its selection (the scope provision and two or three
  provisions with values or exceptions) and its expected outcomes are written down by another person before the run,
  and are not added to the repository's tests.
- It is run once, after the retest of §3 passed, with the state frozen as in §2, three runs at three calls
  (estimate: about 2.50 USD, separate approval).
- Defects it shows are reported as its result. Fixing them makes the document seen; a later independent check needs
  another unseen document.

## 6. After the retest

Record the results apart from the benchmark (a new archive folder; `REPORT.md` of 2026-12-03 is not edited). Rule JSON
2.0 stays unchanged and active until the retest and the unseen document both pass; the intended final architecture
remains 3.0 only, with the historical 2.0 schema kept.

## 7. Final independent extraction (prepared 2026-12-04, run 2026-12-04: criteria 3, 4 and 5 not met)

**Outcome.** Run once on 2026-12-04 ($4.91). Criteria 1, 2, 6 and 7 hold. Criterion 3 fails (6 harmful corrections) and criterion 5 fails (10 % silent wrong in a sample). Criterion 4 holds as worded but fails in substance: the scopes of § 1 do not reach the annex, and one is inverted. The active Rule JSON 2.0 implementation therefore stays. Results: [root-causes §15](rule-json-3-root-causes.md). The text below is the plan as it was fixed before the run.

After the fixes of [root-causes §13](rule-json-3-root-causes.md) and the false-positive and classification work of
[§14](rule-json-3-root-causes.md), one independent run on the reserved unseen document
(§5, the German workplace ordinance ArbStättV) decides whether Rule JSON 3.0 delivers reliable **Rule Drafts with
transparent limitations under mandatory Human Review**. Perfect automatic extraction is not the criterion. Nothing
here has been run. The document has not been read by anyone who changed the pipeline.

**State**
- The working tree with the fixes is committed by the user.
- The containers are rebuilt from that commit.
- Its hash, prompt 14, workflow 3 and the model are written into the run's `README.md`.
- No code change until the run is evaluated.

**Selection**
- The complete document: its §§ and its annex, selected in the provision picker (which now offers the annex).
- If the free preview (`POST /api/jobs/{id}/rule-extraction/preview`, no request) estimates more than the ceiling,
  fall back to:
  - its scope provision (§ 1);
  - its definitions (§ 2);
  - two or three further §§ and the annex sections they cite.

  This fallback is chosen by another person from the table of contents only.

**Runs and cost**
- One upload, one run, 3 calls (extraction, source check, one correction).
- Estimate from the measured cost of the targeted benchmark ($1.28–1.71 per run of 6 provisions; MBO §§ 1, 2, 6,
  33–35: $1.68): about **$3–5 at list price** for the complete ordinance with its annex.
- **Ceiling: $6.** A run whose preview exceeds it is not started. The fallback selection is about $1.50–2.
- Separate approval by the user before the paid request.

**Classification in the evaluation**
- "Potential issues", "Requires human judgement" and "No issues detected" are evaluated separately.
- A rule in "No issues detected" that is wrong counts as a silent wrong rule (criterion 5).
- A rule in "Requires human judgement" is checked by a person all the same.

**Expected outcomes**
- Written by another person before the run, as properties and a small set of cases for the unchanged oracle method.
- Not added to the repository's tests.

**Criteria (fixed before the run)**
1. Every reply is readable or reported unreadable.
2. Every part states its source check.
3. 0 applied corrections that make a faithful rule wrong. Each applied correction is compared with the first answer by
   a person.
4. The scope provision is cited by a scope. Each exclusion is either logic or marked unresolved and visible in Rule
   Review. `scope_missing` is 0.
5. No silent wrong rule above 5 %: a wrong rule without any finding, judged by a person against the source.
6. Missing requirements are visible as coverage findings (`uncited_normative`, `clause_not_in_logic`,
   `list_item_not_in_logic`), or counted as silent omissions.
7. The approved export cannot be produced while a governing scope is not accepted (checked in the browser).

**After the run**
- The results are archived apart from all earlier reports, and defects found are reported as its result.
- If criteria 1–7 hold, the active Rule JSON 2.0 implementation is removed in a separate change, and only its
  historical JSON schema is kept.
- If they do not hold, the defects are fixed, and the document counts as seen.
