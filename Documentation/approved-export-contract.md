# Approved export: contract for downstream consumers

Status: `fix/rule-review-export-plan`, 11 December 2026. This contract covers what the approved export of reviewed rules
(`GET /api/jobs/{id}/rule-reviews/approved-export`) promises. It also says what a consumer must do with it. Consumers
include a validation engine (the RUML integration), the ontology rule alignment (`odos-rule-alignment` 0.2) and any later
one. The RUML integration builds its own endpoint and consumer wiring; SHACL is not part of this branch, but the same
rules apply to it. Nothing here depends on a particular document.

## 1. Where the export plan comes from

The review state (`GET /api/jobs/{id}/rule-reviews`) holds the plan in `export`; the export endpoint makes exactly this
plan. Fields a consumer uses:

| Field | Meaning |
|---|---|
| `status` | `none` (nothing accepted), `complete` (every accepted rule is exported), `partial` (some accepted rules are left out), `blocked` (nothing can be exported) |
| `planSha256` | identifies the plan: which rules are exported, which are left out and why, which exceptions are omitted |
| `needsAcknowledgement` | `true` exactly when `status` is `partial` |
| `exportable`, `excluded[]` | the rule IDs in the export; each accepted rule left out with `reasons[]` (`code`, `rule` or `scope`, `issues`) and `rootCauses` |
| `omittedDerogations[]` | requirements exported **without** an exception, because a reviewer decided it does not apply (`rule`, `derogation`, `reviewer`, `justification`, `decidedAt`) |
| `projectedDerogations[]` | derogations exported for some of their targets only (the others are not in the export) |
| `exportSha256` | the identity the export will have (§4); `null` when nothing can be exported |
| `message` | one sentence for people (“50 of 52 accepted rules will be exported; 2 will not: …”) |

## 2. Acknowledgement of a partial export

* A `complete` (or `none`) plan is exported on request, without an acknowledgement.
* A `partial` plan is exported only with `?acknowledgeExclusions=<planSha256>` of the **current** plan:
  * without it: `422` `{detail, invalidRules, exportPlan, needsAcknowledgement: true}`, nothing exported;
  * with the hash of an earlier plan: `409` `{detail, exportPlan}`, nothing exported. The plan has changed since then:
    a decision, an edit or the rules.
* A `blocked` plan is never exported (`422`, `needsAcknowledgement: false`).

**Who may acknowledge.** The acknowledgement is a person's confirmation that these rules are left out of the validation.
A consumer must not acknowledge by itself. It must not read `planSha256` from the review state and send it back on its
own. It either:

1. passes on an acknowledgement a person gave in its own UI, after it has shown the person `message` and `excluded`
   (the ODOS Rule Review dialog does this: a checkbox, then "Download n of m rules"); or
2. accepts only `complete` exports and tells the person to finish the review or confirm the partial export in ODOS.

An acknowledgement is valid for one plan only. After a `409`, read the review state again, show the new plan, and ask
again.

## 3. Coverage: partial is not complete

Every export states its coverage in `_generation.review.coverage`. In Python, use
`odos.rule_json.export_plan.coverage(exported)`.

```json
{"status": "partial", "acceptedRules": 52, "exportedRules": 50, "planSha256": "…", "acknowledged": true,
 "excludedRules": [{"id": "r-2-1", "reasons": ["derogation_rejected"], "rootCauses": ["d-6"]}]}
```

`status` is `complete`, `partial`, or `unknown`. `unknown` marks an export made before the plan existed, which has no
coverage field. A consumer must:

* **Carry the coverage into every result.** A result over a partial export says so wherever it is shown or stored, with
  `exportedRules` of `acceptedRules` and the IDs of the excluded rules.
* **Never read "no finding" as compliance for an excluded rule.** An excluded requirement was not checked. Its absence
  from the findings is not a pass. Report it as not validated, with its reasons.
* **Not present a partial result as a complete one.** No summary, badge or count may suggest full coverage when the
  status is `partial`. Treat `unknown` like `partial` for the claim: do not state full coverage.
* **Name omitted exceptions.** For each entry of `omittedDerogations`, the requirement was checked without that
  exception, because a reviewer decided, with the justification given, that it does not apply. Show that decision with
  any finding on the requirement.
* **Keep projected derogations as they are.** An exported derogation applies to the exported requirements it names.
  It does not change the requirements left out.

## 4. Identity of an approved export

The export is deterministic: the same rules and the same review state give the same document. Its identity is the
SHA-256 of the whole document as canonical JSON:

```python
hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
```

This is the convention of `ruleSet.sha256` in `odos-rule-alignment` 0.2 and of its consumer
(`validation/shared/anchors.py`). The whole document counts, `_generation` included. The export serves the identity as
`X-ODOS-Rules-SHA256`, with the same value as `ETag`. The review state shows it in advance as `export.exportSha256`. In
Python it is `rule_reviews.export_sha256(doc)`.

* **Stable.** A repeated download of an unchanged review gives the same bytes and the same identity. A partial export
  is reproducible after its acknowledgement. There is no download time in the document.
  `_generation.review.reviewedAt` is the time of the latest review decision of the extraction (`exportedAt` no longer
  exists).
* **What changes it.** Any change to the rules in force (an edit or a new extraction) or to a review decision (including
  one made later with the same outcome). Also a change of coverage, the plan or provenance (`_generation.ontologyMapping`,
  the source generation). A consumer that stores results keys them by this identity.
* **What is preserved.** `document.id` of the rule set, and `_generation.ontologyMapping` as the extraction wrote it,
  including `mappingSetId`. The alignment's consumer compares that ID with the alignment's `mappingSetId`.

**Order for the ontology alignment.**

1. Fetch the export.
2. Align exactly the document received: `align(export, …, mapping_set_id=…)`.
3. Hand both to the consumer.

The alignment's `ruleSet.sha256` then equals `X-ODOS-Rules-SHA256`. If the review changes afterwards, the next export has
another identity and the old alignment is `stale`, as intended. Aligning again is cheap. The alignment endpoint itself is
not part of this branch.

## 5. Exceptions (derogations): the conservative policy

A requirement is never exported without an exception the law makes. That would make the requirement stricter than the
law and produce false findings. The same holds for a rule that a derogation names as its target rule (`target.rule`)
even where that target cannot be resolved (a limit of an exception extracted as a derogation of the derogation, an
unknown node): the named rule waits for it, so an exception is never exported wider than the text allows.

| Derogation | Requirements it changes |
|---|---|
| accepted and exportable | exported with it |
| pending, stale, invalid, or accepted but not exportable | left out (`dependency_not_accepted`, `dependency_stale`, `dependency_excluded`) |
| rejected as `extraction_error` (the default: the record is wrong, the exception still applies) | left out (`derogation_rejected`, root cause the derogation) until it is corrected or decided not to apply |
| rejected as `not_applicable` (a reviewer decided, with a justification, that the exception does not apply) | exported without it, named in `omittedDerogations` |

A derogation is exported only with at least one requirement it changes. In the export it must change exactly what it
changes in the full rule set, restricted to the exported rules: an ambiguous derogation never becomes precise, and an
exception never moves to another requirement. Requirements that no derogation reaches are not affected. Only a
derogation can be rejected as `not_applicable`. Such a decision lapses, like any decision, when the derogation or what
it depends on (including its targets) changes.

## 6. Compatibility

* Plan version 2 (`export_plan.PLAN_VERSION`). A rejected derogation is no longer waived, unless it was rejected as
  `not_applicable`.
* Exports made before the plan: no `coverage` (read as `unknown`). Exports made before this branch also carry
  `exportedAt` and no `reviewedAt`.
* Review storage: `rejection` needs `backend/db/005_rule_review_rejection.sql` (see `Documentation/database-poc.md`).
  Without it every rejection reads as `extraction_error`, the conservative meaning.

## 7. Checklist for a consumer (RUML integration)

- [ ] Read `coverage()`. Refuse a `blocked` export (there is none to read). Show `partial` and `unknown` coverage in every
      result.
- [ ] Never send `acknowledgeExclusions` without a person's confirmation of the plan shown to them. Handle `422` and
      `409` by showing the plan again.
- [ ] List the excluded rules as "not validated", with their reasons. Never as passed.
- [ ] Show `omittedDerogations` with the reviewer's justification next to the requirement's result.
- [ ] Key stored results and alignments by `X-ODOS-Rules-SHA256` (equal to `ruleSet.sha256`). Compare
      `_generation.ontologyMapping.mappingSetId` with the alignment's `mappingSetId`.
