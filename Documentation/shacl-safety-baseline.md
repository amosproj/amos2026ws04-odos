# SHACL safety baseline

What a SHACL result may claim, why, and what that was measured to cost. It follows an audit of the SHACL validation on
`develop` at `111d2c8` (2026-12-28). The engine and its design are described in
[validation-backend-design.md](validation-backend-design.md).

A generated shape can be valid SHACL and still mean something else than the rule. Results of a shape count as a verdict only
if the shape is verified (`CachedShape.verified`): by the automatic check in
[shacl-semantic-verification.md](shacl-semantic-verification.md), or by an approval with a named reviewer. All other results are
shown as undecided. When this baseline was introduced, the automatic check did not exist and no run gave a confirmed verdict.

## What a result says

| Shape | pySHACL reports | Data complete | Status | Shown as |
|---|---|---|---|---|
| verified | violation shown by recorded values | any | `fail` | Non-compliant |
| verified, with a condition the twin does not record | violation | any | `needs_data`, `unverifiedViolation` | Possible violation |
| any | violation that rests only on a value that is not recorded | no | `needs_data` | Needs review |
| verified | none | yes | `pass` | Compliant |
| verified | none, and the rule applies to none of its objects | yes | `not_applicable` | Not applicable |
| verified | none | no | `needs_data` | Needs review |
| not verified | violation | any | `needs_data`, `unverifiedViolation` | Possible violation |
| not verified | none | any | `needs_data` | Needs review |
| verified | contradicts the logic of the rule on an object | any | `needs_data` | Needs review |
| any | refused, failed, or its target query failed | – | `needs_data` | Needs review |

- A possible violation keeps its object, observed value and message. `summary.unverifiedViolations` counts the rules that
  have one; they are part of `needs_data`.
- `provenance.undecidedReasons` names why there is no verdict, among them `target_query_failed`: a failed target query used
  to look like a rule without objects.
- **Cached shapes.** A shape that is refused, cannot be executed or has a failing target query is marked `rejected` with the
  reason, whoever approved it, and a new one is generated in the same run. Missing data never discards a shape.
- **Saved reports.** Reports from before the baseline do not say whether a shape was verified. The API returns them with
  their verdicts withheld (`verdictsWithheld`), in the list, the report and the Digital Twin Explorer. The files are not
  changed. RUML results are not affected.
- **Network.** `SERVICE`, `FROM` and SHACL terms outside an allow list are refused before anything of a shape runs
  (`shape_safety.py`); rdflib's `SERVICE` and graph loading are switched off in the process as well.

## Measured effect

Measured before missing values and unrecorded conditions were told apart from violations (the two rows added above).

The 386 object and rule verdicts of the audit with a hand-verified expectation (220 `pass`, 89 `fail`, 77 undecided or not
applicable), replayed without model calls. "All verified" treats every shape as verified, including the deliberately wrong ones.

| | Before | Not verified (the application at that time) | All verified |
|---|---|---|---|
| Wrong `pass` | 58 | 0 | 22 |
| Correct `pass` | 200 | 0 | 196 |
| Wrong `fail` | 53 | 0 (53 possible violations) | 53 |
| Correct `fail` | 68 | 0 (68 possible violations) | 68 |
| `needs_data` | 7 | 386 | 47 |

- The same shapes are accepted by the gate and run on the same objects. What changes is the claim made from the result.
- 53 of the 121 violations are wrong. This is why a violation of an unverified shape is no finding of non-compliance.
- Of the 22 wrong `pass` results that remain with verified shapes, 14 come from a shape that means something else than the
  rule and 8 from a rule that does not apply to the object. Only a semantic verification can find these, see [shacl-semantic-verification.md](shacl-semantic-verification.md).
- The completeness check takes 0.1 to 0.9 s on top of 9.5 to 20.6 s of pySHACL (SPARQL shapes, 5,000 objects).

## Known limits

- A shape approved by a reviewer with a wrong limit, unit, property or target still gives a wrong verdict.
- Only literals count as values. A missing status that the twin records as an IRI is treated like a missing link, so a shape can report it as a violation.
- A property that leads to no object anywhere in the twin counts as not recorded. If a twin has no emergency stop at all, the result is "undecided", not a violation.
- pySHACL and target queries have a time limit in the gate, not in the final run on the twin.
- The shape cache of the application is kept in memory: a restart forgets it, including rejected shapes.
