# Compliance Analysis workspace

The results page of the Compliance Validation step (`frontend/src/demo/RuleValidationResults.tsx`,
`frontend/src/demo/compliance/`). It shows a validation report exactly as the engine returned it.
It never recomputes, reorders or reinterprets a status. This is a frontend-only change: the RUML
engine, the SHACL pipeline, Rule JSON 3.0, the ontology mapping and the backend API are unchanged.

## Layout

| Area | Purpose |
| --- | --- |
| Run context | Rule source, digital twin, engine and run status. Long file names wrap at `_ . - /`, never mid-word. |
| Run notice (RUML) | Shows whether the saved result is Current or Historical, plus the engine details and data gaps. |
| Status tiles | All / Non-compliant / Needs review / Compliant / Not applicable. Each tile is a filter. Tiles stay visible in every mode. |
| Result distribution | A donut chart plus stacked bars by legal paragraph, object type or evaluated object. Clicking a part filters the list. The panel can be folded to a one-line bar ("Hide chart"); this choice is remembered in the browser. |
| Result list and detail | Search, sort, keyboard navigation and a resizable split. The detail shows the full rule title, the object, required and actual values, the engine's reasoning, evidence, links to the provision and the rule, and the local review actions. |
| Focus mode | The button next to the search field, or Esc to leave. Reduces the run context to one line and hides the distribution. The run notice, compact tiles, list and detail stay. Filters, selection and review notes are unchanged. Focus mode is kept when navigating to the Document View and back. |

The panel width and the folded state of the distribution are stored in `localStorage`
(`odos.complianceView.v1`). Filters, grouping, search, sort, selection, focus mode and review notes
are kept for as long as the document is open in the session.

## What the counts mean

| Label | Meaning |
| --- | --- |
| *results* (RUML) | One rule applied to one twin object. Every tile, the donut, the bars and the list count these. |
| *rules* (SHACL) | One row per rule, showing the worst status of its twin findings. The number of findings is stated next to it. |
| *N rules with results · M twin objects* (RUML "All results" tile) | The rules and objects that appear in the counted results. This can differ from the run notice's "X of Y rules evaluated": a rule the engine could not evaluate can still report Needs review results (Campus V2: 69 rules with results, 68 evaluated). |
| Recommendation and permission results (RUML) | These have no compliance status and are not counted. The note under the chart gives their number (Campus V2: 97 of 1,612 records); the run notice lists them. |
| Shares | Shares of the counted results, never a legal compliance rate. When results are not applicable, a second line gives the shares among the results whose rule applies. |

Counts are written in English ("1,515"), like the shares beside them ("2.3 %"), whatever the browser
locale is.

## Explaining a result

The details of a RUML result open with **Why this result?**, four steps derived from the record (no LLM, nothing recomputed):

1. **Applies?** Did the applicability node hold, or did an exception or a missing value decide it?
2. **Data:** the values the rule used, how they were derived (sum, count …), whether the twin mapping converted them, and what is missing.
3. **Checked:** the requirement or forbidden condition with the twin's value. A forbidden condition that holds is shown as *present* in red. It is never shown as "Met" or with a green check (`evidence.ts`, `presentRow` / `nodeState`).
4. **Result:** the outcome, worded from the engine status code (`REVIEW`, `UNKNOWN`, `NOT_APPLICABLE` …).

Below that are three folds:

- **Digital twin evidence:** one card per value. The deciding values come first; the others are behind a toggle. Each card keeps three things apart:
  - *Value used by the rule* (after the mapping);
  - *Read from / derived from the twin* (what the binding read);
  - *Original JSON*: the twin's own objects along the recorded path (inverse steps `^key` included), with the properties used highlighted, and a copy button.

  The original JSON is shown only from the run's own twin file: the file chosen in this session or the document's stored copy. It is used only if its SHA-256 equals `run.inputs.twin.sha256` (`twinSource.ts`). Otherwise the card says why it is unavailable. Nothing is reconstructed. Collection items show their raw values per object.
- **Evaluation flow:** the engine's node trace as a tree. By default it shows only the deciding conditions (the `whyTree` of `explanation.ts`, unchanged). "All N nodes" opens the full trace one level at a time. Each node shows its role, operator (all of / any of / not all of), state, label, the compared values (`.ruml-why-values`) and its path. Only the result and the requirement nodes that justify it are coloured. An unselected case, an unused alternative or an exception that did not apply shows its status in words, without colour, so it can never read as the verdict.
- **Advanced details** (collapsed): RUML status and deciding node; object, rule and source identifiers; the complete node-trace table; raw engine inputs and input evidence as JSON; provenance with full hashes, engine build, binary SHA-256, crate, CLI and toolchain, each with a copy button.

SHACL results get the same "Why this result?" box, built from the grouped findings: entities checked, the most severe observation, the expected value and how the findings add up. Their "Provenance & rule details" became **Advanced details**, which also lists the focus node, result path, shape and cache of every finding.

Checked on the Campus V2 run (1,515 results, 80,492 trace nodes): the outcome step matches the engine result for every record. No compliant record shows a failing requirement row, a failing card comparison or a red node; no non-compliant record lacks a failing row or shows a green one. No forbidden condition is shown as "Met". The original-JSON path resolves completely for 3,938 of 4,320 values; for the rest the twin does not contain the property, and the card says so.

## Known limitation: saved SHACL reports in the local development stack

The saved-report picker and "Explore Digital Twin" read `GET /api/validation/reports`,
`GET /api/validation/reports/{id}` and `GET /api/validation/reports/{id}/explorer`. These routes
exist on `develop`, in `backend/src/odos/api.py`; they were added in c15b6bc.

On the local stack checked on 2026-12-16, all of these routes return `404 {"detail":"Not Found"}`:

- The container `amos2026ws04-odos-next-backend-1` on port 8000 runs the image
  `odos-backend-ruml:local-only`. That image's `/app/backend/src/odos/api.py` has no
  `/api/validation` routes. Its OpenAPI document lists only `/api/ruml/*` and
  `/api/jobs/{id}/validation-workspace*` for validation. `/api/validation/run` is missing too, so a
  live SHACL run cannot start against this backend either.
- Even with the routes in place, no SHACL report has ever been persisted on this machine. The
  backend stores reports in `<ODOS_STORAGE_DIR>/validation_reports/`, and that folder does not exist
  in the backend's storage volume. (The `validation_report.json` files inside the job folders are
  Legal JSON parse reports, not SHACL results.)
- A new SHACL report cannot be created without the SHACL pipeline's LLM evaluation and shape
  synthesis, which this UI work must not trigger.

The frontend handles this as it did before: when the report list cannot be loaded, the picker is
hidden and "Check Result" falls back to the clearly labelled sample results. SHACL rendering is
therefore covered by unit tests with fictional reports (rule-level counts, the evidence table with
each finding's explanation, filters, links) and by the end-to-end sample flow. No real SHACL report
was available to check it in the browser.

**What this means for the SHACL explanation.** The SHACL "Why this result?" box and its
Advanced details were also checked only with fictional findings (unit tests), not with a real
report. Their scope is narrower than RUML's, because a SHACL finding records less:

- no node trace, so there is no evaluation flow;
- no binding path and no twin hash, so there is no digital twin evidence and no original JSON;
- the steps only restate the fields the 08C pipeline reported (focus node, result path, expected,
  observed, explanation) and count the findings of the rule.

**To check it with real data:** rebuild the backend image from `develop`, so that it contains
c15b6bc, run one SHACL validation (this uses the LLM unless every shape is cached), and then open
the result in the workspace.

## Changes compared with the previous results page

- **Removed:** the disabled "Save Results" placeholder button. It had no function ("Saving requires
  backend integration").
- **Replaced:** the paragraph drop-down, replaced by the group bars and search, which cover the same
  filter; the per-finding JSON of the SHACL "Twin Evidence", now a table with the same fields,
  including each finding's explanation.
- **Display fix:** RUML prohibitions (a comparison inside a negated `forbidden-state`) used to be
  shown as a met requirement. They now read "Allowed ≤ 15 m · The rule forbids > 15 m". This affects
  the display only; the engine's status was always correct.
