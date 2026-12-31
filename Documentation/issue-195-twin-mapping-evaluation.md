# Issue #195: Twin Mapping Quality and Coverage Evaluation

## Scope and reproducibility

This document records the local evaluation of Issue #195, including
the improvements prepared for PR #198.

The comparison uses:

- Develop baseline: `111d2c8`.
- Historical feature snapshot (2026-12-29): `affb9a2` plus the local changes evaluated then.
- Seven identical reviewed benchmark datasets.
- Matching input SHA-256 hashes for all seven datasets.
- The same pinned `potion-multilingual-128M` semantic model.
- The same generator settings and status-aware scoring implementation.

The historical develop-versus-feature figures below describe the
working tree evaluated on 2026-12-29, not the latest local changes.
A separate follow-up comparison appears below.

The benchmark was rerun on 2026-12-29 after correcting the
status-aware scorer. Both revisions ran in isolated Python processes
using the same loaded input data, pinned semantic model, and scorer.
Corrected scorer SHA-256: `06692936742d9462a75fb5d865af87f0fde4d0e5498e186732bb925d9c6d944f`.
The comparison must be rerun after further generator or scorer
changes before final submission.

## Gold denominator

| Gold category | Count |
|---|---:|
| Active positive fact mappings | 104 |
| Active explicitly unmapped negative facts | 14 |
| Inactive positive facts | 1 |
| Active unreviewed facts | 0 |

All seven datasets share the same denominators in both revisions.

## Fair multilingual benchmark

| Metric | Develop | Feature working tree |
|---|---:|---:|
| Correct top-ranked fact candidates | 53 | 53 |
| Correct automatic fact proposals (structural) | 38 | 37 |
| Incorrect automatic fact proposals (structural) | 2 | 1 |
| Positive facts withheld | 64 | 66 |
| Negative facts incorrectly proposed | 0 | 0 |
| Correct automatically proposed entities | 20 | 22 |
| Incorrect automatically proposed entities | 0 | 0 |
| Entities withheld | 16 | 14 |
| Fully matched reviewed fact metadata | 28 | 29 |
| Structural matches with metadata conflicts | 10 | 8 |
| Proposals with additional fields | 1 | 1 |

Automatic structural proposal precision changes from 38/40 (95.0%)
to 37/38 (approximately 97.4%). Correct proposal coverage changes
from 38/104 to 37/104. This is a safety/precision tradeoff, not a
claim of improved total fact coverage.

Structural scoring compares path, derive, item, and where.
Missing or different metadata, including unit, values, missing,
and requires, and unexpected additional fields are audited
separately as metadata conflicts. Top-1 correctness measures
the first ranked candidate, independently of chosen status.

### Per-dataset correct and incorrect proposals

| Dataset | Develop correct | Feature correct | Develop wrong | Feature wrong |
|---|---:|---:|---:|---:|
| clinic-nl | 6 | 6 | 0 | 0 |
| electrical-de | 1 | 0 | 0 | 0 |
| fts1-twin03 | 21 | 21 | 2 | 1 |
| gewaesser-en | 4 | 3 | 0 | 0 |
| rack-it | 0 | 1 | 0 | 0 |
| records-fr | 1 | 1 | 0 | 0 |
| robot-twin02 | 5 | 5 | 0 | 0 |

The one remaining feature structural discrepancy is the
`fts1-twin03` double-barrier reading: `exists` versus the reviewed
gold `present`. The gold interpretation depends on accepted
closed-world assumption A-2. The generator does not automatically
infer that assumption.

### Follow-up: circular-confirmation safety benchmark (2026-12-31)

This is a separate comparison from the historical `develop` baseline
above. It compares committed `958ca49` against the local, uncommitted
circular-confirmation safeguard.

Both generators were evaluated in separate Python processes, using
the same seven reviewed datasets, identical inputs (7/7 SHA-256
matches), the pinned `potion-multilingual-128M` model, and the same
corrected scorer.

Corrected scorer SHA-256:
`0ef88c7174cbd6e67ab1577cb9c542133071e974c1a826ce5bad8a9f10b435db`

| Metric | Committed `958ca49` | Circular safety fix |
|---|---:|---:|
| Active positive gold facts | 104 | 104 |
| Active negative gold facts | 14 | 14 |
| Correct first-ranked fact candidates | 53 | 52 |
| Correct first-ranked entity candidates | 32 | 32 |
| Correct automatic fact proposals (structural) | 37 | 36 |
| Incorrect automatic fact proposals (structural) | 1 | 1 |
| Positive facts withheld | 66 | 67 |
| Correct automatically proposed entities | 22 | 20 |
| Incorrect automatically proposed entities | 0 | 0 |
| Entities withheld | 14 | 16 |
| Fully matched reviewed fact metadata | 29 | 29 |
| Structural matches with metadata conflicts | 8 | 7 |
| Negative facts incorrectly proposed | 0 | 0 |

Automatic structural proposal precision changed from 37/38
(97.37%) to 36/37 (97.30%). Correct automatic fact coverage
changed from 37/104 (35.58%) to 36/104 (34.62%).

The change was concentrated in `gewaesser-en`, where correct
automatic fact proposals fell from 3 to 2 and correct automatic
entity proposals fell from 3 to 1. No new incorrect automatic
fact or entity proposals were observed in the seven-dataset benchmark.

This is a measurable safety-versus-coverage tradeoff, not evidence
of improved total mapping accuracy or coverage. An explicit,
simulated reviewer confirmation of `gewaesser -> WaterBody`
allowed `flaeche -> Parcel` to become proposed without
circular tentative support. The `ordnung -> order` enum mapping
remained reviewable but not automatically chosen because only
two of three observed values matched.

The scorer's `entity_top1_correct` metric now evaluates the
first-ranked entity alternative independently of the selected
assignment and proposal status.

After these local changes, the Windows Twin Mapping suite
reported 340 passed and 8 skipped, with Ruff and Git diff checks
passing. The skipped tests require a configured RUML engine and
are not evidence of engine execution.


### Follow-up: single absolute-reference safety benchmark (2026-12-31)

The measurement reference-frame safeguard was evaluated separately
from the circular-confirmation change above. The baseline is the
circular-safety working tree before the single absolute-reference fix;
the new run includes the measurement safeguard.

Both runs used seven identical reviewed datasets (7/7 matching input
SHA-256 fingerprints), the same pinned `potion-multilingual-128M`
model, and the same corrected benchmark scorer.

Scorer SHA-256: `0ef88c7174cbd6e67ab1577cb9c542133071e974c1a826ce5bad8a9f10b435db`.

| Metric | Before measurement fix | After measurement fix |
|---|---:|---:|
| Active positive gold facts | 104 | 104 |
| Active negative gold facts | 14 | 14 |
| Correct first-ranked facts | 52 | 52 |
| Correct first-ranked entities | 32 | 32 |
| Correct automatic fact mappings | 36 | 36 |
| Incorrect automatic fact mappings | 1 | 1 |
| Positive facts withheld | 67 | 67 |
| Correct automatic entity mappings | 20 | 20 |
| Incorrect automatic entity mappings | 0 | 0 |
| Entities withheld | 16 | 16 |
| Fully matched fact metadata | 29 | 29 |
| Fact metadata conflicts | 7 | 7 |
| Negative facts incorrectly proposed | 0 | 0 |

All thirteen metrics shown above were unchanged within each of the
seven datasets. Automatic structural precision remained 36/37
(97.30%), and correct automatic fact coverage remained 36/104
(34.62%). No benchmark dataset showed a change in those metrics.

The focused measurement tests demonstrate that a single direct
absolute elevation, level, or coordinate cannot be automatically
selected as a relative height, clearance, depth, or distance
in the tested lexical-only and semantic-assisted cases.
The specific reviewer warning for a property describing a
measurement reference is preserved. Explicit absolute
measurements and direct relative-measurement candidates remain
eligible in the tested scenarios.

This is evidence of improved safety for the covered regression
cases without a measured change in the seven-dataset benchmark.
It does not establish a general accuracy or coverage improvement,
and the existing one incorrect structural automatic proposal
remains.

The local full Twin Mapping suite after the change reported
350 passed, 8 skipped. The skipped tests require a configured
RUML engine and are not counted as passed.

Local benchmark JSON evidence fingerprints (SHA-256):

- Before measurement fix: `f36eaf7edae951944c7b94c9e9cc705f6065c3ce66022919cc104372a37f366f`
- After measurement fix: `09190edc8b48bed246bece529cf11946ea303cf84de90193e0d839a81314264d`

The two benchmark result files were saved outside the repository
in the local temporary directory; their full JSON content is
not included in this report.



### Follow-up: real RUML engine verification (2026-12-31)

The real-engine integration tests were run separately in the
local-only Docker image `odos-backend-ruml:local-only`,
using `ODOS_RUML_ENGINE_TESTS=required`.

The current working-tree backend source, tests, and fictional
fixtures were mounted read-only. The preflight verified that
the container imported the current local `generate.py` rather
than the older generator copied into the Docker image.

- Generator SHA-256:
  `cd1f85ca019915080637f93d12c6d7c64baa6aa9b0ec0f23f5f3e28c38b480ec`
- RUML CLI SHA-256:
  `5d1173b46b020aaecaf196af222710a626f85825c08cfbfa3390553813ed459a`
- RUML binary provenance: `verified`.
- Docker image ID:
  `sha256:cb5f8589a9e30d8334e6c3f3dc3c80ddd6810dd24475391caa77fd36f1b39e2c`
- Docker test result: **8 passed in 21.88 seconds**.
- Test command:
  `python -m pytest -p no:cacheprovider -vv -ra tests/validation/twin_mapping/test_twin_mapping_engine.py`

Seven parameterized tests exercised generated and reviewed mappings
for `clinic-nl`, `electrical-de`, `fts1-twin03`, `gewaesser-en`,
`rack-it`, `records-fr`, and `robot-twin02`. An eighth test
verified that an invalid reviewed mapping is refused.

This is separate from the Windows full Twin Mapping suite
result of 350 passed and 8 skipped; it is not presented as
a single combined 358-test run.

The experimental RUML Docker image remains local-only because
the third-party `ruml-parser` licensing notice is unresolved.
It must not be pushed or distributed.

These results do not replace the outstanding Biogas-specific
end-to-end validation or establish improved mapping coverage.


## Mapping safety regression

Two PED Huldra twins provide four positive actor-specific fact
mapping decisions with explicitly supplied entity classes.

Both manufacturer and importer retention properties are correctly
automatically proposed in both twins.

The negative tests remove the manufacturer's field, the importer's
field, or both, in memory. An unsafe fallback previously proposed
the other actor's retention property by traversing reverse and
forward relationships.

The weak-evidence scalar fallback now requires a direct,
zero-hop property. Stronger indirect classification is not
globally disabled.

The PED integration module has eight passing pytest cases:
two positive fixture cases and six negative mutation scenarios.

This verifies automatic fact choice with predefined entity
classes; it does not demonstrate automatic entity discovery
or legal compliance.

## Real RUML engine evidence

The tests use a local Docker RUML engine and source-grounded
fixtures. They must not be presented as complete legal approval.

### MBO

Test:
`backend/tests/validation/ruml/test_ruml_mbo_general_case_engine.py`

Five test cases cover six wall evaluations across above-threshold,
below-threshold, exact-threshold, missing-height, and multiple-wall
fixtures. The real engine matches independently pinned technical
PASS, FAIL, and NEEDS_DATA expectations.

The test covers a specified general-case setback calculation,
with explicitly fixed contextual assumptions. Existing extracted
MBO Rule JSON 2.0 drafts are not executable reviewed Rule JSON 3.0.

### PED

Test:
`backend/tests/validation/ruml/test_ruml_ped_retention_indicator_engine.py`

Six real-engine evaluations cover declared manufacturer and importer
retention-year counts of 10, 5, and missing values across existing
Huldra twins and in-memory missing-value scenarios.

The engine returns COMPLIANT, NON_COMPLIANT, or UNKNOWN for this
separate integer indicator, respectively.

Calendar-aware document retention, historical evidence,
and full PED legal compliance are not established. The original
PED extraction remains draft Rule JSON 2.0; it is not silently
converted or relabelled.

### EMC / EMV

Test:
`backend/tests/validation/ruml/test_ruml_emc_missing_evidence_engine.py`

Both real product catalogue twins, IG512A and VTV121, lack the
diagnostic `emcDeclarationEvidenceCount` field. The engine returns
UNKNOWN / needs_data in both original-source cases.

Four additional tests use synthetic in-memory count values of
one and zero to verify engine PASS/FAIL behavior. They are control
cases, not actual product conformity verdicts.

Each existing EMC SHACL report contains 144 rule findings:
0 PASS, 0 FAIL, 15 NEEDS_DATA, and 129 NOT_APPLICABLE.
Three of the NEEDS_DATA findings refer to importer obligations;
twelve are identified as qualitative/non-machine-checkable in
the inspected reports.

The source rule filename reported as
`RL_2014_30_EU_EMV.rules.json` could not be located in the
inspected `dev-fixtures` tree.

Both catalogues contain EMC standard references under the
`EMV` property. A cited standard alone is not a declaration
of conformity or proof that all legal obligations are met.

### Biogas evidence gap

A repository audit scanned 322 text files in the selected fixture,
documentation, deliverable and validation source/test areas.

No Biogas-specific filename or usable Biogas fixture candidate
was identified. The one content reference is in
`dev-fixtures/ruml-shacl-comparison/README.md`, where the biogas
plant case study is listed as future work.

One oversized text file was not inspected. This is a scoped
evidence-gap finding, not proof that no materials exist anywhere.

Independent Biogas compliance validation requires:

1. A concrete Digital Twin fixture.
2. Reviewed, applicable machine-readable rules.
3. Explicit mapping and required contextual facts.
4. Independently established PASS, FAIL, and NEEDS_DATA oracles.
5. A real-engine run showing the expected outcomes.

Do not fabricate domain facts, legal requirements or verdicts
to close this gap.

## Final verification and submission checks

- Final Windows Twin Mapping regression on 2026-12-29:
  337 passed, 8 skipped, 0 failed, with one dependency-related
  StarletteDeprecationWarning. The skipped tests require a RUML
  CLI unavailable in the Windows environment.
- The eight RUML-dependent test cases were included in the
  separate successful Docker real-engine regression.
- Ruff lint passed for all 13 changed or new Python files.
- Real RUML Docker engine regression: 49 passed, 0 skipped.
- Check staged and unstaged diffs, fixture safety, and test coverage.
- Review known structural and metadata discrepancies.
- Finalize this evaluation with the verified test and revision
  results before the signed-off commit.
- Keep the 12 pre-existing untracked JSON reports untouched.
- Do not distribute the experimental local RUML Docker image.

This evaluation is technical evidence for review, not a legal
conformity certification.
