# RUML Prototype Evaluation

## 01 / Executive summary

AMOS ODOS | Sprint 08 | Issue #145 | 15 December 2026

Evaluation and integration contribution: Wasim Akram Shuvo. Prototype implementation is a team contribution; this report distinguishes the four subsequent fixes and integration work from the existing architecture.

Decision proposal: retain RUML as an experimental deterministic validation path alongside the existing SHACL path. The prototype is technically viable for supported rules and reviewed mappings, but the evidence does not establish legal correctness, full coverage or equivalence with SHACL.

| Metric | Verified outcome |
| --- | --- |
| Original extracted entries | 132 (60 definitions; 72 requirements) |
| Requirement conversion | 61/72 (84.7%); 11 unsupported |
| Repeated successful conversions | 62/62 identical documents and hashes |
| Post-integration tests | 2,323 distinct passing cases; 13 skipped; 0 failed |
| Final browser run | 7 findings; zero runtime errors |
| Integration commit | bf7718b (DCO sign-off verified) |

### Acceptance criteria status

Completed: syntax/engine assessment, draft conversion inventory, repeatability, unsupported constructs, representative §47 end-to-end testing, integration and regression verification. Partial: source traceability and extraction effort (token counts recorded; monetary cost not verified). Open: same-twin SHACL comparison, additional §6/§61 runtime cases, team architecture decision and release approval. Issue #145 should not be closed as fully satisfied on this evidence alone.

### Scope and method

Evidence comes from local terminal logs, Rule JSON exports, batch conversion artifacts and the final UI screenshots supplied during the evaluation. The batch files were independently cross-checked for 134 records and matching dataset, rule ID, section, status and source-link flag. No additional paid model calls were made to prepare this report.

## 02 / Architecture and contributions

Workflow: source document → Rule JSON 3.0 extraction → human rule review → approved export → digital twin and ontology → candidate mapping → human confirmation → binding and conversion → RUML CLI → findings and data-gap report.

### Engine and design

RUML documents encode rule logic, inputs and source references. The prototype converts supported requirement expressions into RUML, binds reviewed twin values, executes the local CLI and reports evidence. Definitions may support requirements through derived facts, but standalone definitions are not evaluated independently. Permissions are advisory, not automatic compliance verdicts.

Verified runtime: ruml-parser 0.3.0, ruml-cli 0.0.1, odos-ruml-converter 0.4.0; binary provenance verified. Numeric conversion uses declared exact integer grids, rejecting off-grid values rather than rounding. Unresolved data and unsupported constructs must remain inconclusive.

| Commit | Change and evidence |
| --- | --- |
| 25c2bde | Missing-data explanation: focus on relevant unresolved facts; tested missing height. |
| 0399da6 | Negation display: correct simple negated Boolean labels and status; tested attic applicability. |
| 4dd258c | Enum membership: show literal allowed values when appropriate; tested class membership and unknown values. |
| 8254474 | Review-only prefixed numeric enum candidates; explicit confirmation, no automatic approval. |
| bf7718b | Merge develop into feature branch; two parents, signed off, no unresolved conflicts. |

Existing team prototype commits include 286eb84 (converter/binding/adapter), be89cd8 (twin mapping), 5e02bb5 (API), 538b1c7 (local engine image), 8566b8c (regression suites), 548137e (UI engine option) and 6419d09 (documentation).

Remaining design limitations: nested/compound explanation coverage is not exhaustive; review UI does not fully preview enum value tables before confirmation. Do not weaken the mapping confirmation gate.

## 03 / Extraction and conversion

Combined export: MusterBauVerordnung.rules(4).json, run c8dbdf9950704c7088fa14eb5b6a2558. Prompt 18; Claude Sonnet 4.6 via Bedrock. Incremental run selected §§6, 61, 85 and retained 31 previous entries from §§2 and 47.

| Section | Converted | Unsupported | Definitions | Total |
| --- | --- | --- | --- | --- |
| §2 | 0 | 0 | 19 | 19 |
| §6 | 4 | 4 | 6 | 14 |
| §47 | 10 | 0 | 2 | 12 |
| §61* | 36 | 7 | 33 | 76 |
| §85 | 11 | 0 | 0 | 11 |
| Total | 61 | 11 | 60 | 132 |

*Includes one definition cross-referenced to §86. Counts refer to original entries, including unreviewed and rejected drafts. The approved export is a separate two-entry dataset (one requirement converted, one standalone definition).

### Extraction effort and quality

Latest incremental run: 6 model calls, 6 planned chunks, 0 failed, 4 workers maximum; 164,265 input and 51,789 output tokens (216,054 total); 81.9317 seconds total. 101 new candidates and 31 retained entries; 140 entities and 257 facts. These metrics are for this run, not cumulative project cost.

Metadata: completed_with_issues; schemaValid=true at document level, but 10 invalid entries; 43 no issues, 62 potential issues, 17 require judgement. No second model source check; semantic completeness not verified. Earlier §2 run: 2 calls, 51,431 tokens, 60.1835 seconds. Monetary cost, actual billing and extraction repeatability not measured.

### Conversion repeatability and traceability

Two conversions of each supported requirement produced identical documents and hashes in all 62 successful original/approved cases; no unexpected exceptions. All 134 batch rows have a source-link flag. This establishes recorded linkage, not independently audited source accuracy. Batch conversion did not execute each generated document in the engine.

§2 extraction contained undeclared fact references in four rules (11 unique references in the targeted scan). This is an upstream modelling/extraction issue, not evidence of an engine failure. Human review must correct semantics before approval.

## 04 / Unsupported constructs and boundaries

Eleven original requirements were refused by the converter, with twelve diagnostic occurrences. The full pointers and reasons are preserved in the accompanying JSON and CSV.

| Rule IDs | Reason / proposed handling |
| --- | --- |
| r-6.1.2; r-6.8.1; r-6.8.2 | Cross-owner fact references (four occurrences). Correct entity relationships and extraction scope; do not bypass binding checks. |
| r-6.5.1 | Two competing replacement exceptions. Define and review precedence before implementing support. |
| r-61.1.5a-standsicherheit; r-61.1.5f-standsicherheit | Unsupported action deadline: before. Specify temporal semantics. |
| r-61-1-8 | Quantity used as Boolean. Correct extracted expression. |
| r-61-1-10a | Volume m³ has no declared numeric grid. Deliberate restriction; define exact resolution and safe bounds before extension. |
| r-61-1-13e | Duration fact type unsupported. Define calendar/elapsed-time semantics. |
| r-61.3.2 | Unsupported within/from deadline. Clarify reference and direction. |
| r-61.3.3 | Evidence content requires human assessment. Retain human review. |

### Additional semantic risks

§6 setback aggregation may fail to represent every exterior wall; unresolved geometry and exception conditions need explicit review. §2 building-class derivation needs verification of case precedence and basement exclusions. §85 contains administrative powers and actions: a converted permission is not evidence that a physical asset complies.

Existing regression tests cover supported aggregations, relationships, numerical boundaries and exceptions. They do not prove that all newly extracted provisions execute correctly. Additional representative §6 and §61 runtime testing remains open.

## 05 / Actual runtime and mapping

Final browser run after both Docker images were rebuilt: reference time 2026-12-15 18:48:30 UTC. Approved rules r-47-1-s1 and d-2-5, seven synthetic room objects, ontology.synthetic.json, and ruml-height-synthetic-manual-confirmed mapping with four confirmed facts.

| Outcome | Count | Interpretation |
| --- | --- | --- |
| Compliant | 2 | 2.8 m and 2.4 m |
| Non-compliant | 2 | 2.3 m and 2.39 m |
| Needs review | 1 | Missing room height |
| Not applicable | 2 | Attic and class-2 residential exception |

![Figure 1. Final actual-engine run: one of two approved entries evaluated; seven findings, zero errors.](evidence/runtime-results.png)

Earlier school twin run: 458 objects, 28 findings requiring review because applicability and residential/building-class facts were not available through confirmed mapping. Synthetic mapping improved from three to four confirmed facts after review of the enum mapping candidate. These are distinct datasets, not an accuracy comparison.

The final run excluded standalone definition d-2-5 with type definition and modality None diagnostics. This is expected non-evaluation, not an execution failure; the extra modality diagnostic is redundant.

## 06 / Data gaps and regression evidence

![Figure 2. Expanded final report: confirmed facts, one missing value, two unsupported diagnostics on one definition.](evidence/data-gap-report.png)

Room height is readable on six of seven objects; the remaining value is absent despite confirmed mapping. No unresolved entity or fact mappings, ambiguous mappings, unreadable values or invalid dependencies were reported in this run.

| Test run | Result |
| --- | --- |
| Pre-integration RUML suite | 524 passed, 4 skipped |
| Post-integration backend selection | 1,651 passed, 9 skipped, 3 warnings |
| Targeted identity suite | 22 passed; 4 previously skipped now passed |
| Frontend suite | 668 passed, 8 skipped; typecheck/build passed |
| Distinct post-integration total | 2,323 passed; 13 still skipped; 0 failed |

Remaining skips: four PostgreSQL tests, one pinned semantic model test, six missing MBO demo fixture tests and two missing real-pipeline fixture tests. No double-counting of the 18 repeated identity tests. Warnings include React act(), deprecations, bundle size and unresolved notices. These selected suites are not a full repository CI run.

## 07 / SHACL comparison and next steps

Historical SHACL reports dated 4 December 2026 were inspected; the reports are labelled warm_shacl but both have zero cache hits and zero generated shapes in their summary.

| Dataset | Total | Pass | Fail | Needs data | N/A |
| --- | --- | --- | --- | --- | --- |
| EMV VTV121 | 144 | 0 | 0 | 15 | 129 |
| PED 8216300 | 83 | 0 | 0 | 35 | 48 |

Both historical runs demonstrate data/assessment limitations, not a head-to-head result. Their regulations, twins, rule sets and evaluation units differ from the MBO RUML run. Some SHACL not-applicable entries are skipped definitional or procedural clauses. Do not compare these counts as accuracy or speed. Same-twin, same-rule SHACL/RUML comparison remains outstanding.

### Proposed architecture

Keep a shared reviewed Rule JSON and mapping/identity contract, explicit engine capability checks, deterministic execution, source-linked findings and human review for undecidable cases. Retain existing SHACL path for RDF constraints and RUML as opt-in for supported expressions. Do not automatically turn unsupported or missing data into a pass. Reuse shared fixtures and normalize outcome semantics before choosing an architecture.

### Indicative remaining engineering effort (estimate, not measured)

| Work item | Person-days |
| --- | --- |
| Matched fixtures and comparison, §6/§61 runtime cases | 2–4 |
| Extraction modelling repairs and source audit | 2–4 |
| Database/model/fixture checks and release review | 1–2 |
| Optional new temporal/volume/exception capabilities | 3–7 additional |

Core follow-up estimate: 5–10 person-days; excludes optional capabilities, legal review and external approvals. Team should validate scope and estimates.

### Release status and constraints

Local merge bf7718b is signed off; remote push, develop PR/CI and authorized main merge are not yet verified. RUML image must remain local-only: ruml-parser copyright notice unresolved. Three composite base images (Node, PostgreSQL, Python) lack verified full notice coverage; separate distribution review required. Credentials exposed in an earlier diagnostic must be rotated; confirmation outstanding. No secrets included in this report.

## 08 / Reproducibility and evidence index

### Artifacts and provenance

Batch evidence: mbo_ruml_batch_conversion.csv and mbo_ruml_batch_conversion.json (134 rows each; original and approved datasets). Source exports: MusterBauVerordnung.rules(4).json and MusterBauVerordnung.approved.rules(3).json (reviewed source inputs retained locally; not bundled). Screenshots: evidence/runtime-results.png and evidence/data-gap-report.png.

Repository references: Documentation/ruml-validation.md; Documentation/ruml-law-as-code-assessment.md; backend/src/odos/validation/ruml; backend/tests/validation/ruml; backend/tests/ontology_mapping/test_rule_alignment_identity.py; frontend/src/demo/ruml. Historical SHACL reports: dev-fixtures/validation-results/EMV_Live_2026-12-04_13-25-22Z/VTV121_warm_shacl/validation_report.json and PED_Live_2026-12-04_13-19-57Z/8216300_warm_shacl/validation_report.json.

### Reproduction outline

Use the tested merge commit bf7718b. Build the backend base and optional RUML image locally as documented in compose.ruml.yml. Start the stack and confirm /api/ruml/status is available with verified provenance. Do not distribute the optional image.

Run pytest against tests/validation, tests/ontology_mapping and tests/rule_json_v3 in an isolated container with a read-only repository mount, ODOS_RUML_CLI=/opt/odos-ruml/ruml-cli and ODOS_RUML_ENGINE_TESTS=required. Use ODOS_RUML_WORKTREE=/workspace for the targeted identity suite. The broad regression run used the pre-rebuild image with merged source mounted; rebuilt images were subsequently smoke-tested.

Frontend: npm run test -- --run; npx tsc --noEmit; npm run build. In the UI use the two-entry approved rules export, twin.synthetic.json, ontology.synthetic.json and mapping.synthetic.manual.confirmed.json. Verify the seven expected findings and expanded data-gap diagnostics.

### Handover

Before closing Issue #145, agree the remaining comparison scope with the team, record actual monetary cost if available, verify release/licensing and CI gates, and share the architecture decision. This evaluation supports a prototype integration decision, not a legal compliance certification.
