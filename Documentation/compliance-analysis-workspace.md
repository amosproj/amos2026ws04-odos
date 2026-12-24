# Compliance Analysis workspace

The results page of the Compliance Validation step (`frontend/src/demo/RuleValidationResults.tsx`,
`frontend/src/demo/compliance/`). It shows a validation report exactly as the engine returned it.
It never recomputes, reorders or reinterprets a status. This is a frontend-only change: the RUML
engine, the SHACL pipeline, Rule JSON 3.0, the ontology mapping and the backend API are unchanged.

## Layout

| Area | Purpose |
| --- | --- |
| Run context | Rule source, digital twin, engine and run status. Long file names wrap at `_ . - /`, never mid-word. |
| Run notice (RUML) | Shows when the result was saved and whether its inputs are still the document's own (see below), or that it is temporary, plus the engine details and data gaps. |
| Status tiles | All / Non-compliant / Needs review / Compliant / Not applicable. Each tile is a filter. Tiles stay visible in every mode. |
| Result distribution | A donut chart plus stacked bars by legal paragraph, object type or evaluated object. Clicking a part filters the list. The panel starts as a one-line bar, so the results are on the first screen; "Show chart" opens it, and the choice is remembered in the browser. |
| Result list and detail | Search, sort, keyboard navigation and a resizable split. The detail shows the full rule title, the object, required and actual values, the engine's reasoning, evidence, links to the provision and the rule, and the local review actions. |
| Focus mode | The button next to the search field, or Esc to leave. Reduces the run context to one line and hides the distribution. The run notice, compact tiles, list and detail stay. Filters, selection and review notes are unchanged. Focus mode is kept when navigating to the Document View and back. |

The panel width and the folded state of the distribution are stored in `localStorage`
(`odos.complianceView.v1`). Filters, grouping, search, sort, selection, focus mode and review notes
are kept for as long as the document is open in the session.

## What the counts mean

| Label | Meaning |
| --- | --- |
| *results* (RUML) | One rule applied to one twin object. Every tile, the donut, the bars and the list count these. |
| *rules* (SHACL) | One row per rule, showing the worst status of its findings. |
| *findings* and *objects* (SHACL) | A finding is one violation the shape reported (a compliant or undecided rule has one summary finding). One twin object can have several findings of the same rule, so the objects are counted by their identifier: "47 findings on 33 objects", "139 checked · 33 non-compliant". The Digital Twin Explorer counts objects, and the rules that checked an object, the same way. |
| *N rules · M objects* (RUML "All results" tile) | The rules and objects that appear in the counted results. This can differ from the run notice's "X of Y rules evaluated": a rule the engine could not evaluate can still report Needs review results (Campus V2: 69 rules with results, 68 evaluated). |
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

SHACL results get the same "Why this result?" box, built from the grouped findings: objects checked, the most severe observation, the expected value and how the findings add up. Their "Provenance & rule details" became **Advanced details**, which also lists the focus node, result path, shape and cache of every finding.

Checked on the Campus V2 run (1,515 results, 80,492 trace nodes): the outcome step matches the engine result for every record. No compliant record shows a failing requirement row, a failing card comparison or a red node; no non-compliant record lacks a failing row or shows a green one. No forbidden condition is shown as "Met". The original-JSON path resolves completely for 3,938 of 4,320 values; for the rest the twin does not contain the property, and the card says so.

## Runs, documents and addresses

A run belongs to the document it was started from (`frontend/src/demo/validationJobs.tsx`). It goes on in the background when the
user opens another step or document, and after a reload of the page. The header shows how many runs are active; the end of a
run is announced there with the document's name and never changes the page by itself.

Every step and every result has its own address, so reload, Back and Forward work:

```
#/documents/<document>/validation                   the validation inputs and the saved results of the document
#/documents/<document>/validation/shacl/<report>    one SHACL result
#/documents/<document>/validation/ruml/<run>        one RUML result
```

A result is opened only with the document it was made for. The address of a result under another document shows a message with a
link to the right one. Reports saved before the document was recorded are listed separately ("without a recorded document") and
offer no links to provisions or rules. There are no sample results: without a finished run the page says so.

### Saved and temporary results

| Badge | Meaning |
| --- | --- |
| *Inputs unchanged* (RUML) | The rules, twin, mapping, schema, converter and engine are still the same as in that run (`workspace.py`, decided when it is read). It does not say that the result is the newest one. |
| *Inputs changed* / *Engine changed* | At least one of them is different now; the entry says which. The result still describes the inputs of its run. |
| no badge (SHACL) | A SHACL report records no inputs to compare. Only a later extraction of the rules is recognised, by its date, and shown as *Inputs changed*. |
| *Temporary* | Only the server's memory holds the result: a RUML run of an uploaded rule file, or one that could not be saved. It is not in the list of saved results. It stays on the validation page and is marked in the header, in the notice and on the results page, until it is dismissed, the server restarts or newer runs replace it. |

A summary always names what it counts: "109 rules: 12 non-compliant …" for SHACL, "440 results: 15 non-compliant …" for RUML.

`GET /api/validation/reports` and the reports themselves state `rulesUploaded`: the rules came from an uploaded file, and `jobId`
is then only the document the run was started from.

## SHACL explanations

The scope of the SHACL explanation is narrower than RUML's, because a SHACL finding records less:

- no node trace, so there is no evaluation flow;
- no binding path and no twin hash, so there is no digital twin evidence and no original JSON;
- the steps only restate the fields the 08C pipeline reported (focus node, result path, expected,
  observed, explanation) and count the findings of the rule.

## Changes compared with the previous results page

- **Removed:** the disabled "Save Results" placeholder button. It had no function ("Saving requires
  backend integration").
- **Replaced:** the paragraph drop-down, replaced by the group bars and search, which cover the same
  filter; the per-finding JSON of the SHACL "Twin Evidence", now a table with the same fields,
  including each finding's explanation.
- **Display fix:** RUML prohibitions (a comparison inside a negated `forbidden-state`) used to be
  shown as a met requirement. They now read "Allowed ≤ 15 m · The rule forbids > 15 m". This affects
  the display only; the engine's status was always correct.
