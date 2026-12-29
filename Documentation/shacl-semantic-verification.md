# SHACL semantic verification: when a result is a verdict

A language model writes a SHACL shape for each rule. The shape can be valid and still mean something else than the rule. Since
the [safety baseline](shacl-safety-baseline.md), such a shape gives no verdict. This page describes the automatic check that
lets a generated shape count as verified, and what it was measured to do (2026-12-29, Claude Sonnet 4.6 on Bedrock,
`eu-central-1`; "before" is `develop` at `bd73305`). How shapes are written: [shacl-generation-quality.md](shacl-generation-quality.md).

## How it works

A second model that agrees with the first is no evidence, because both can misread a rule in the same way. The shape is
therefore compared with something that is not a model: the logic of the Rule JSON 3.0 itself.

1. **Blind reading of the data.** One small request asks where the twin records each fact of the rule. It sees the rule and the
   catalogue of the twin, not the shape or the examples. It returns paths, and for each whether the twin records the same thing,
   a part of it, something similar or nothing. Limits, operators, conditions and exceptions come from the Rule JSON, units from the twin. More in
   [Facts that are recorded in part](#facts-that-are-recorded-in-part).
2. **Evaluation without a model** (`rule_reading.py`). For each object the rule is fulfilled, violated, possibly violated, not
   applicable or unknown. Numbers are exact, units are converted, and whatever is not recorded stays unknown. What does not depend on the unknown is still
   decided: a test pressure below 1.43 PS breaks a rule that asks for the larger of two values, also if the other one is missing.
3. **Comparison** (`shape_verification.py`). Shape and rule must not contradict each other
   - on any object of the twin,
   - on systematically changed twins: values at a limit and just beside it, true and false, linked and not linked, stated and
     missing. Every condition, exception and comparison must decide the result at least once, and data that only the shape reads must make no difference. If the twin can decide a rule in one direction only, the
     shape has to tell a certain violation from the case beside it, at which a recorded value has just crossed the limit,
   - and the independent examples, written from the text of the rule, must agree with its logic. This finds a Rule JSON that differs from the text. An example that
     disagrees is judged once more, without saying with what. It is left out only if this judgement contradicts it and the other examples still confirm the rule.
4. One contradiction, or a part of the rule that cannot be tested, leaves the shape **unverified**, with the reason in the report.

A verified shape is not trusted blindly: in **every** run, also from the cache, each object is compared with the rule again. A
contradiction makes the shape unverified for that run and is remembered. RUML and its twin mapping are not involved.

### Facts that are recorded in part

A twin often records something close to what a rule asks for: the outer size of an opening instead of its clear size. Treating it as the same gives wrong
verdicts, ignoring it leaves the rule open. So the reading has to describe how the two can differ:

- **A pair of values** at which twin and fact differ, for example 0.95 m recorded and 0.90 m clear. The program derives from the pair in which direction
  the record is conclusive. It does not use the word the model has for it: in the recorded answers, this was sometimes the wrong way round.
- **The opposite case.** If the difference can go both ways, the fact is only similar and stays unknown.
- **A second look** if something stays open or cannot be used, at most three answers in all. The model is told only about the form of its answer, never about shape, examples or results.
- **A judgement of its own** for each claimed difference: can it happen if every recorded value is right? "The value might be wrong" or "a value might be missing" is no difference.
- One fact that cannot be used is left out. The others are still used.

A **condition that the shape names as not recorded** no longer blocks every result. A separate request relates it to the facts of the rule: what the logic asks for
itself is settled there, an open demand holds back only Compliant, and an open circumstance holds back only Non-compliant.

### What is not taken for granted

- **A missing relation is not an empty one.** "No emergency stop" is known only if the twin says so. In JSON that is an empty list
  (`"emergency_stop_devices": []`), which the loader keeps. A machine without the entry stays open, also if other machines have one.
  JSON with an `@context` and RDF lose empty lists; RDF can say it with `()`; a relation that points to the object can never be recorded as empty. Recorded links count as complete.
- **A forgotten class.** The reading names the classes the rule is about and those it is unsure about. If another class records what the
  requirement asks for, its objects are tried as well. One that does not fulfil the rule leaves the rule open: a violation of another object
  is still reported, but the rule is not Compliant. Objects of a subclass belong to the class.
- **A malformed reading** is never repaired. Every condition has to depend on data of the twin, and classes, properties
  and the texts it filters by have to exist there. A fact without a usable entry is unknown. The form is
  checked again in every run, and an error leaves only that rule undecided.

## What a result says

| Result | Needs |
|---|---|
| Compliant | verified shape, no violation, and every object the rule applies to is fulfilled by the logic of the rule. It may be unknown whether the rule applies to an object that fulfils it anyway |
| Non-compliant | verified shape, and at least one object that both the shape and the logic of the rule call violated |
| Not applicable | verified shape, and at least one object of the subject of the rule, all of them outside its conditions |
| Needs review | everything else |

- No matching object at all is not "not applicable" by this check: it stays undecided.
- `should` rules never give Non-compliant, only a hint.
- A shape that names a condition the twin does not record gives Non-compliant only if the condition cannot excuse the violation.
- A shape approved by a named reviewer counts as verified as before. A rejected shape never does.
- The report shows the reason and the number of test cases in "Why this result?", the explorer shows objects outside a rule.

## Corrections and refusals

- What was settled in one correction attempt no longer applies to the next shape: a decision about an example holds only for the
  result it was made about, and a condition that a correction finds in the twin is dropped.
- "Not checkable" is cached only if the model says so about the rule. A failed request, a time limit or an unusable shape is not
  remembered, and a stored shape removes an older refusal.
- The evidence is stored with the shape (`006_shape_evidence.sql`) and is only used for the same version of prompts and verifier.

## Measured

The expected results were written before the runs, by the author of the evaluation. "Wrong verdict" means a Compliant,
Non-compliant or Not applicable that contradicts them, for any object.

**New generation, whole pipeline**: 42 rules of PED, Machinery, EMC, MBO and a real tower, 25 of which this data can decide.

| | Before | First run | Final version |
|---|---|---|---|
| Decided | 4 of 25 | 10 of 25 | 9 of 25 |
| Wrong verdicts | 0 | 0 | 0 |
| Verdicts on the 17 other rules | 0 | 0 | 0 |
| Cost per rule | $0.13 | $0.15 | $0.17 |
| Median time of the model per rule | 35 s | 40 s | 45 s |

- Final version: 7 Non-compliant (PED Annex I 7.3, five rules of Machinery Annex I, MBO § 47(1)) and 2 Compliant (MBO § 35(7) and § 39(5)). The 4 rules decided before are among them.
- **Repeatability**: 18 of the 25 rules had the same outcome in both runs: 6 were decided with the same verdict, 12 stayed open. 7 were decided in only one of them
  (4 in the first, 3 in the final one), so 13 were decided at least once. No rule was Compliant in one run and Non-compliant in the other.
- The first run was made before the last changes (claimed differences judged by a request of their own, conditions that are tested in one direction, one sentence in the
  instructions for shapes). So the 7 differences come from the model and from these changes together, and two runs of the same version were not compared.
- The final run was spread over several hours because of the daily token limit. The later correction for malformed dates was checked by replaying its recorded answers: every verdict stayed the same.

**Recorded shapes, no new generation**, with the final version:

| Shapes | Verified before | Verified now | Rules with a verified shape | Wrong verdicts |
|---|---|---|---|---|
| Used during development, recorded readings | 34 of 143 | 63 of 166 | 12 → 19 of 49 | 0 |
| Held out, recorded readings | 36 of 105 | 38 of 105 | 13 → 13 of 32 | 0 |
| Shapes of the 42 rules, new readings by the model | | 32 of 69 | 18 of 36 | 0 |

- The held-out rules hardly gain anything here. Their recorded readings come from the old request, which does not ask in what direction a fact differs. New readings for them were stopped by the token limit.
- One verified shape is not as expected (PED Annex I 2.10). It gives possible violations only.
- **Deliberate mistakes** in 18 verified shapes (limits, operators, units, properties, targets): 146 of 154 changed shapes were refused. The 8 others change a note, a displayed value,
  or a case the rest of the shape does not depend on. None gave a wrong verdict.

**Docker, API and browser** with real requests: Machinery Annex I 1.4.2.2, which was undecided before, was found Non-compliant and shown with its evidence, and came from the cache
in about 1 s in the second run. When the token limit was reached in the middle of a run, the rules concerned stayed Needs review and were tried again the next time.

## Known limits

- **More than half of the checkable rules stay open.** For about half of those open in the first run the reason is right: the extracted rule is defective (a tautology, an inverted prohibition, a missing condition),
  has no formal logic, or the twin does not record what decides. For the others, a shape, a reading or an example was not good enough.
- **Not repeatable for a single rule.** Shape, reading and examples come from a model. The same rule can be verified in one run and stay open in the next, see the two runs above.
- **More requests.** An open reading is looked at up to three times, and examples, differences and notes can need one more request each.
- **Rule JSON 2.0** has no formal logic. Such rules always stay Needs review, and no request is spent on them.
- **A class that records nothing of the requirement** cannot be recognised as forgotten.
- **Shapes approved by a reviewer** are not compared with the rule. For them a missing link still counts as "none", see [shacl-safety-baseline.md](shacl-safety-baseline.md#known-limits).
- **Not evaluated:** working days, and durations that depend on something else than two dates.
- **Not found:** a property that shape and reading misunderstand in the same way, or an error of the Rule JSON that the examples share.
- The application keeps shapes and evidence in memory: a restart forgets them.
- The sample is small, and no expert of the domain has reviewed the expected results.

The evaluation is kept outside the repository, because it contains extracts of the development system. The regression tests are
in `backend/tests/validation/shacl/test_shape_verification.py`.
