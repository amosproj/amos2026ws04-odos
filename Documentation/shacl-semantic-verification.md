# SHACL semantic verification: when a result is a verdict

A language model writes a SHACL shape for each rule. The shape can be valid and still mean something else than the rule. Since
the [safety baseline](shacl-safety-baseline.md), such a shape gives no verdict. This page describes the automatic check that
lets a generated shape count as verified, and what it was measured to do (2026-12-29, Claude Sonnet 4.6 on Bedrock,
`eu-central-1`, against `develop` at `b41ab27`). How shapes are written: [shacl-generation-quality.md](shacl-generation-quality.md).

## How it works

A second model that agrees with the first is no evidence, because both can misread a rule in the same way. The shape is
therefore compared with something that is not a model: the logic of the Rule JSON 3.0 itself.

1. **Blind reading of the data.** One small request asks where the twin records each fact of the rule. It sees the rule and the
   catalogue of the twin, not the shape or the examples. It returns paths, and for each whether the twin records the same thing,
   something similar or nothing. Only "the same" is used. Limits, operators, conditions and exceptions come from the Rule JSON, units from the twin.
2. **Evaluation without a model** (`rule_reading.py`). For each object the rule is fulfilled, violated, possibly violated, not
   applicable or unknown. Numbers are exact, units are converted, and whatever is not recorded stays unknown.
3. **Comparison** (`shape_verification.py`). Shape and rule must not contradict each other
   - on any object of the twin,
   - on systematically changed twins: values at a limit and just beside it, true and false, linked and not linked, stated and
     missing. Every condition, exception and comparison must decide the result at least once, and data that only the shape reads must make no difference,
   - and the independent examples, written from the text of the rule, must agree with its logic. This finds a Rule JSON that differs from the text.
4. One contradiction, or a part of the rule that cannot be tested, leaves the shape **unverified**, with the reason in the report.

A verified shape is not trusted blindly: in **every** run, also from the cache, each object is compared with the rule again. A
contradiction makes the shape unverified for that run and is remembered. RUML and its twin mapping are not involved.

### What is not taken for granted

- **A missing relation is not an empty one.** "No emergency stop" is known only if the twin says so. In JSON that is an empty list
  (`"emergency_stop_devices": []`), which the loader keeps. A machine without the entry stays open, also if other machines have one.
  JSON with an `@context` and RDF lose empty lists; RDF can say it with `()`; a relation that points to the object can never be recorded as empty. Recorded links count as complete.
- **A forgotten class.** The reading names the classes the rule is about and those it is unsure about. If another class records what the
  requirement asks for, its objects are tried as well. One that does not fulfil the rule leaves the rule open: a violation of another object
  is still reported, but the rule is not Compliant. Objects of a subclass belong to the class.
- **A malformed or incomplete reading** is refused as a whole, never repaired or skipped. Every condition has to depend on data of the twin, and classes, properties
  and the texts it filters by have to exist there. A fact without a usable entry is unknown. The form is
  checked again in every run, and an error leaves only that rule undecided.

## What a result says

| Result | Needs |
|---|---|
| Compliant | verified shape, no violation, and every object the rule applies to is fulfilled by the logic of the rule |
| Non-compliant | verified shape, and at least one object that both the shape and the logic of the rule call violated |
| Not applicable | verified shape, and at least one object of the subject of the rule, all of them outside its conditions |
| Needs review | everything else |

- No matching object at all is not "not applicable" by this check: it stays undecided.
- `should` rules never give Non-compliant, only a hint.
- A shape that names a condition the twin does not record never gives Non-compliant.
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

| Recorded shapes, no new generation | Shapes | Correct | Verified | Verified but not as expected | Wrong verdicts | Rules with a verified shape |
|---|---|---|---|---|---|---|
| Used during development | 143 | 115 | 34 | 1 | 0 | 12 of 49 |
| Held out | 105 | 89 | 36 | 0 | 0 | 13 of 32 |

- The shape that is not as expected (MBO § 38(3)) also reports two windows that have an additional guardrail. The twin does not
  say whether the guardrail is sufficient, so the shape gives possible violations only.
- Measured again after missing relations, forgotten classes and malformed readings were handled more strictly (offline, with the recorded answers). Before that, 36 shapes of 13 rules were
  verified in the first row. The two others (Machinery Annex I 1.2.4.3) leave out power tools, which was not noticed before. In two rules, a few objects of classes that the reading
  does not name are now open.
- The first run on the held-out rules, before any later change, verified 31 shapes of 11 rules, also without a wrong verdict. The
  numbers above were measured after further changes and are no longer strictly held out.
- **Deliberate mistakes** in 25 correct shapes (limits, operators, units, properties, targets): 244 of 293 changed shapes were
  refused. The 49 others were inspected: they change only displayed columns or texts, or cases that the rule leaves open.

**New generation, whole pipeline** (42 rules of PED, Machinery, EMC, MBO and a real tower, about $0.13 per rule):

- 0 wrong verdicts.
- Of the 25 rules that this data can decide, 4 got a verdict: 3 Non-compliant (Machinery Annex I) and 1 Compliant (MBO § 39(5)). The other 21 stay Needs review.
- None of the 17 other rules got a verdict.
- One gate was narrowed after the first of these runs, and the order of two steps corrected after the second. The later runs, the last one with the stricter handling, repeat the recorded answers.

**Docker, API and browser** with real requests: all four results were produced and shown, among them Compliant → Non-compliant after
one changed value, with the shape from the cache in 1 to 2 s. Two later generations for the same rule stayed Needs review
because of an example that contradicts the rule.

## Known limits

- **Few verdicts.** The check prefers Needs review. Most rules fail because the twin records a fact only in a similar way, or too little to test the shape.
- **Not repeatable for a single rule.** Shape, reading and examples come from a model. The same rule can be verified in one run and not in the next.
  A wrong example is enough: 1 of 28 recorded examples of the date rule has its dates the wrong way round.
- **Rule JSON 2.0** has no formal logic. Such rules always stay Needs review, and no request is spent on them.
- **A class that records nothing of the requirement** cannot be recognised as forgotten.
- **Shapes approved by a reviewer** are not compared with the rule. For them a missing link still counts as "none", see [shacl-safety-baseline.md](shacl-safety-baseline.md#known-limits).
- **Not evaluated:** durations and differences of dates ("10 years after").
- **Not found:** a property that shape and reading misunderstand in the same way, or an error of the Rule JSON that the examples share.
- The application keeps shapes and evidence in memory: a restart forgets them.
- The sample is small, and no expert of the domain has reviewed the expected results.

The evaluation is kept outside the repository, because it contains extracts of the development system. The regression tests are
in `backend/tests/validation/shacl/test_shape_verification.py`.
