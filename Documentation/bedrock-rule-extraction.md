# LLM rule extraction with Amazon Bedrock

ODOS extracts a **Rule JSON 3.0** rule set from a processed document's Legal JSON (`document.json`) with Claude Sonnet 4.6 on Amazon Bedrock. Rule JSON 3.0 is the only format: the model, the checks, the review and the export are described in [rule-json-3.md](rule-json-3.md). This page covers the shared pipeline around it: configuration, what is sent, how answers are read, the job API and the limits.

```
document.json (Legal JSON 2.0) ──► parts + context (LLM input V2) ──► Bedrock Converse ──► answer reading, names, schema,
deterministic checks, optional source check and one correction ──► merge ──► rules.json (Rule JSON 3.0 rule set)
```

Every extraction is a paid request. The frontend's **LLM Rule Extraction & Review** page (Document Review → *Continue to Rule Extraction*) shows a free preview first (parts, estimated tokens, call budget) and starts the paid run only on an explicit click; a `rules.json` that already exists is shown without a request.

## Pipeline

| Step | Where | What happens |
|---|---|---|
| Parts | `backend/src/odos/llm/chunking/chunk_planner.py` | One planner for every selection (whole document, `articleIds`, `elementIds`, random samples): the provisions (§§, EU articles, annexes, the top-level clauses of a technical standard) in source order, a provision whose estimated answer exceeds the planning budget divided along its structure, checked provisions and samples packed at most four per request within the budget. Every text element is owned by exactly one part (see *Planning* below). Up to four workers run in parallel; results are merged in source order whatever the completion order. |
| Context | `backend/src/odos/llm/extraction/request_context.py`, `backend/src/odos/llm/inputs/` | Each part carries its target (LLM input V2, see [llm-input-reduction.md](llm-input-reduction.md)) and, under one budget, referenced provisions, incoming exceptions, applicability and definitions (below). |
| Request | `backend/src/odos/llm/extraction/prompt.py`, `backend/src/odos/llm/bedrock.py` | The compact 3.0 system prompt (prompt 20, about 10 k tokens; its shared part is marked for Bedrock's prompt cache, see *Prompt caching*) with the language and profile notes (`backend/src/odos/rule_json/document_profiles.py`), the document's shared vocabulary, and the part. The size check (`prepare_chunk`) refuses a part that would not fit the context window before anything is sent. |
| Answer | `backend/src/odos/llm/model_output.py`, `backend/src/odos/llm/extraction/recovery.py`, `answer_names.py` | Strict JSON parsing, the repair of a quotation mark or bracket, safe repairs of a rule's form, names written in ASCII, then schema validation of every rule. |
| Checks | `backend/src/odos/rule_json/validate.py`, `semantics.py`, `fidelity.py`, `meaning.py`, `completeness.py`, `statement_coverage.py` | Deterministic findings (invalid logic, potential issues, source mismatches, coverage); they flag and never change what a rule states. |
| Source check and correction | `backend/src/odos/llm/extraction/runner.py`, `correction.py` | `maxModelCalls: 2`: one correction request, only for a part with a decisive problem (an invalid or rejected record, logic that states something else than its wording, a passage no rule states). `maxModelCalls: 3`: a second reading of the source by the model, then one correction request. A correction is applied when it is a technical repair, when it replaces a rule that could not be evaluated or that a check shows to be wrong, or when it only adds what a confirmed problem asked for; it is marked on the rule. Any other change of what a rule states becomes a suggestion for the reviewer. |
| Merge | `backend/src/odos/llm/extraction/runner.py`, `incremental.py` | One rule set: declarations unified, restatements folded, IDs kept unique. A new run on a document with rules keeps every rule a person decided on or edited, replaces drafts nobody decided on by their new version, and adds what is new ([rule-json-3.md §4](rule-json-3.md#4-extraction-prompt-version-20-workflow-5)). |
| Result | `backend/src/odos/llm/extraction/results.py` | `rules.json` (the rule set plus `_generation`) and `rule_extraction_report.json`; each run's parts and raw answers under `extraction-runs/<runId>/`. |

The details of prompt, workflow and checks are in [rule-json-3.md §3–§4](rule-json-3.md#3-validation).

## What was verified in the AWS documentation

| Topic | Result | Source |
|---|---|---|
| Authentication | Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK`; sent as `Authorization: Bearer <key>`. boto3 reads the variable itself. Not usable with a few APIs (bidirectional streaming, Agents, Data Automation); `Converse` is supported. | [api-keys-use](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html) |
| API | `bedrock-runtime` client, `converse(modelId, messages, system, inferenceConfig)`; answer in `output.message.content[].text`, plus `stopReason` and `usage`. | [conversation-inference](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) |
| Model ID | Base ID `anthropic.claude-sonnet-4-6` has **no in-region support in `eu-central-1`**; geo (`eu.`) and global (`global.`) inference profiles are supported. Context window 1M tokens, 64K output tokens. | [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-6.html) |
| Not stated by AWS | A minimum boto3 version for the key variable; the exact exceptions Converse raises. | – |

Consequences: the default model ID is the EU geo profile **`eu.anthropic.claude-sonnet-4-6`** (requests stay in the EU; it needs the key to be allowed to use that profile). The tests confirm with a real botocore client that the key reaches Bedrock as a bearer token and that the endpoint is `bedrock-runtime.eu-central-1.amazonaws.com`. boto3 1.44.5 was used; `boto3>=1.40,<2` is the declared range.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AWS_BEARER_TOKEN_BEDROCK` | – (required) | Bedrock API key. Read by boto3, never logged, never part of an error message. |
| `ODOS_BEDROCK_REGION` | `eu-central-1` | AWS region (deliberately not `AWS_REGION`, so an unrelated shell setting cannot redirect the data) |
| `ODOS_BEDROCK_MODEL_ID` | `eu.anthropic.claude-sonnet-4-6` | Model or inference profile ID |
| `ODOS_BEDROCK_MAX_TOKENS` | `32000` | Answer limit per request (model maximum 64,000; MBO § 6 alone needed about 17,000). Billed per token actually generated. |
| `ODOS_BEDROCK_TEMPERATURE` | `0` | |
| `ODOS_BEDROCK_CONNECT_TIMEOUT_SECONDS` | `10` | |
| `ODOS_BEDROCK_READ_TIMEOUT_SECONDS` | answer limit ÷ 25 tokens/s, at least `600` (`1280` for 32,000) | A Converse answer arrives only when it is complete, so the timeout must cover the longest answer the limit allows (third-party measurements: about 47 to 95 tokens/s). AWS's own inference timeout for Claude 4 models is 60 minutes. TCP keep-alive is on; behind a NAT gateway or VPC endpoint (350 s idle timeout) the host must also send keep-alive packets earlier, e.g. `net.ipv4.tcp_keepalive_time=45`. |
| `ODOS_BEDROCK_MAX_ATTEMPTS` | `3` | Total attempts per request. botocore's `standard` retry mode retries throttling, 5xx and timeouts with back-off; authentication and validation errors are not retried. |
| `ODOS_BEDROCK_CONTEXT_TOKENS` | `1000000` | Context window used for the size check |
| `ODOS_BEDROCK_PROMPT_CACHE` | `on` | `off` sends requests without cache points (see *Prompt caching*) |
| `ODOS_RULE_EXTRACTION_OUTPUT_FACTOR` | `0.5` | Planning budget = `ODOS_BEDROCK_MAX_TOKENS` × this factor (greater than 0, at most 1): the largest estimated answer one part may hold. 0.5 keeps the largest underestimate of the calibration (1.35×) well below the limit; see *Planning*. |
| `ODOS_LLM_RUNS_DIR` | `~/.cache/odos/extraction-runs` | CLI: where the run reports with the raw model answers are kept (the API keeps them in the job directory under `extraction-runs/`) |
| `ODOS_RULE_EXTRACTION_MAX_QUEUED` | `3` | API: extractions that may wait or run at the same time (all jobs); more are refused with 429 |
| `ODOS_RULE_JSON_VOCABULARY` | – | A rule set whose entities and facts every part is given as shared vocabulary (the document's previous rule set is used anyway). The CLI has `--vocabulary`. |
| `ODOS_RULE_EXTRACTION_ACCEPT_PARTIAL` | off | API: `1` uses the complete rules before a JSON defect of the last answer (marked partial); the CLI has `--accept-partial` |

Copy the Bedrock block of `.env.example` into `.env` (git-ignored), paste the key there and **save the file**. Never commit a key.

`odos bedrock-check` and `odos extract-rules` read only the Bedrock settings (`AWS_BEARER_TOKEN_BEDROCK`, `ODOS_BEDROCK_*`) from the first `.env` they find: in the working directory, in one of its parents, or in the repository root (`ODOS_ENV_FILE=/path/to/file` names one explicitly). A non-empty variable exported in the shell wins over the file; other variables in `.env` (such as `POSTGRES_*`) are not loaded. The commands show the file they used, never a value. In Docker, Compose passes the variables instead.

## Running it locally

From `backend/` with the virtual environment active (the key is read from `.env`, see above):

```bash
odos bedrock-check
```

One request of a few tokens: prints the `.env` file used, region, model, the answer, and token counts. It fails with a message naming the problem (missing key, rejected key, wrong model ID, ...); if the `.env` it found has no key line, it says so.

```bash
odos extract-rules storage/<job-id>/document.json --dry-run
odos extract-rules storage/<job-id>/document.json --element-id doc/teil-2/par-6/abs-5
odos extract-rules storage/<job-id>/document.json
```

* `--dry-run` shows the parts and their estimated size and sends nothing.
* `--element-id ID` (repeatable) extracts only that element with its subtree; the ancestors travel with it, so the hierarchy stays intact. The ID is an `id` from `document.json`.
* Without `--element-id` the whole document is extracted, part by part. `--max-model-calls 2` adds one correction for a part with a decisive problem, `--max-model-calls 3` the source check and one correction.
* `rules.json` is written next to the input (`-o` changes that) and replaced atomically; the run report with the raw answers goes to `ODOS_LLM_RUNS_DIR`.

Every call is a paid request. Use `--dry-run` and `--element-id` while trying things out.

## Running it with Docker

`compose.yaml` passes the key and the `ODOS_BEDROCK_*` variables from `.env` to the backend container. Without a key the backend behaves exactly as before.

```bash
docker compose up --build -d
docker compose exec backend odos bedrock-check
docker compose exec backend odos extract-rules /data/odos-storage/<job-id>/document.json --element-id <element-id>
```

The job ID is the one the web UI shows (also the directory name in the `backend_storage` volume). The resulting `rules.json` is then shown by the Rule JSON view of that job.

## Context of a chunk

A document is extracted target by target (`odos.llm.extraction.request_context`). Each target receives the following context under one shared budget (`CONTEXT_TOKEN_BUDGET`, 12,000 estimated tokens):

| Context | For | How it is found | In the request |
|---|---|---|---|
| Referenced provisions | German law: "§ 6 Abs. 2", "§ 6 Absatz 2"; German annexes: "Anlage 2 Nummer 1", "Anhang Nummer 1.3", "Nummer 4.2 Absatz 1 des Anhangs" (to that section and Absatz), "nach Nummer 6.1" (a dotted number, when exactly one annex section has it); EU acts: "Artikel 10 Absatz 3", "Article 10(3)", "Anhang III", "Anhang IV Teil A"; any document whose parser resolved its references (Legal JSON `crossReferences`, today technical standards: clauses, tables, figures, formulas, annexes, also from footnotes) | one recogniser per citation format; a citation of another act ("Artikel 5 der Verordnung (EU) …", "Artikel 2 Nummern 7 und 8 der Verordnung (EG) …", "§ 2 BGB", "§ 52 Absatz 1 der Strafprozessordnung", "§ 31 des Gesetzes über überwachungsbedürftige Anlagen", "Anhang II der Richtlinie …"), a list or range, a missing target and a paragraph or part of the wrong type stay unresolved | `context.referencedProvisions` |
| Incoming exceptions | every document type | an element elsewhere whose citation of the target (same recognisers and `crossReferences`) follows a derogation ("abweichend von", "by way of derogation from", "notwithstanding") or is followed by its non-application ("gilt nicht", "ist nicht anzuwenden", "findet keine Anwendung", "shall not apply"); the cited element must contain target text. A citation relative to its own place counts as well ("Absatz 1 gilt nicht für …" two paragraphs on, "abweichend von Satz 1", "Paragraph 1 shall not apply"), so a paragraph extracted alone gets the exception its neighbour makes to it; an exception to one sentence reaches only a target that holds that sentence. The words may stand on either side of the citation ("für Zelte gilt § 5 nicht", "von § 5 kann abgewichen werden"), and an element that excepts several provisions is weighed for each of them (`derogations.py`). What extends a provision ("§ 5 gilt auch für …", "gilt nicht nur für … sondern auch …") is no exception. Other exception wording in the citing sentence (Legal JSON sentence index) is reported as `uncertain` and not supplied, unless the sentence clearly excepts another provision | `context.incomingExceptions`, with `excepts` and `citation` |
| Applicability | every document type | the innermost unit titled "Anwendungsbereich", "Geltungsbereich", "Scope" (also "Gegenstand und Anwendungsbereich", "Ziel, Anwendungsbereich", "Zweck und Anwendungsbereich"). It governs the whole document when it opens it (top-level, or inside the first top-level unit: MBO § 1, Artikel 2 in Kapitel I, clause 1), otherwise only its top-level part (BDSG § 45 for Teil 3, a clause 7.1 for clause 7) | `context.applicability`, with `appliesTo` |
| Definitions | every document type | the terms of the document's Definitions JSON ([definitions-json.md](definitions-json.md)) that the target uses; see *Definitions of a part* below | `context.definitions`: `term`, `means`, `alsoCalled`, `clarified`, `elementId` |

**Definitions of a part (since 2026-12-23).** The extraction reads the same definitions the application shows (`odos/definitions/usage.py`, shared with the ontology context), no longer a search of its own. A part is given an entry only for a term it uses, in its text, its notes, its table cells, a heading or the text that governs it:

- A term is found by its name, its nominative form, its other designations and its abbreviation, in any inflection and across a PDF line break, but not inside a longer compound, inside a longer defined term or in another word of the same stem ("betreiben" is no "Betreiber"). An abbreviation or a symbol is found only as it is written, also in brackets after what it stands for ("die Höhe (h)"): "V" is not "v", nor the number of "Annex V" or the letter of "point (h)".
- An entry holds what the term means (the defining expression, not the provision it stands in), its other names and what limits or extends it at its place (`clarified`): a later sentence ("Dies gilt nicht für …", "… bleiben außer Betracht"), a sentence about several terms, a note to the entry, the text after the list the term is an item of. It carries no duty of the defining provision.
- Scope is respected: a definition for one part of the document is given only to that part, to a sibling that cites it, and to a target that cites the paragraph, number or letter it stands in ("nach § 4 Abs. 2"; citing a whole provision or annex is not enough). Where a term is defined more than once, the definition for the innermost part that holds the target applies instead of the wider ones. The one of a cited paragraph stands beside it and says what it is for (`appliesTo`).
- A term that an ordinary provision names or extends is a rule of that provision and is not given as a definition.
- The definitions a given one cites or relies on follow it, one step only.
- All entries share a budget of 2,000 estimated tokens inside the context budget. They are given whole while they fit. Else a meaning of more than 900 characters is shortened to whole pieces, what is said of the whole term first and then its list items, and the entry says how many are missing (`incomplete`); nothing is cut without a word. The terms of the target itself come before those only its governing text uses. The parts that define terms used elsewhere are extracted first.
- The definitions come from the text the rules are read from. When a reviewer has corrected the text (`definitions.json` then follows the correction), the extraction reads both from the original `document.json`, so one request never holds two versions of a definition.

`contextFindings` records for every used term whether it was given (`included`, `shortened`) or why not (`omitted`, `out_of_scope`, `superseded`, `own_rule`).

**Governing text.** A part of a divided provision is given the text it was divided from as `governingText`, whatever the budget. Since 2026-12-23 a selected list item is given what introduces its list the same way ("An jeder Rampe sind anzubringen:"): alone, "2. Radabweiser" demands nothing. The text right after the list is given as well when it goes on with the sentence or limits it ("…, soweit dies möglich ist", "Satz 1 gilt nicht für Zelte."). A section selected on its own is given the general points of its annex or the opening of its clause as well, exactly as when the plan divides them. A general point is given whole or not at all; one that does not fit into the 2,000 tokens is reported (`context: "governing"`, `omitted`) and does not displace the shorter ones after it.

**Prompt caching (since 2026-12-23).** The system prompt is the same for all parts of a document except for its vocabulary, and mostly the same for all documents. Two cache points mark these two prefixes, so AWS bills a repeated prefix at its lower cache-read price and does not count it towards the token quotas. The text the model reads does not change. Reports state `cacheReadTokens` and `cacheWriteTokens`; `inputTokens` includes both. A model or region that refuses cache points is asked again without them.

**Planning (since 2026-12-09, issue #151). `odos/llm/chunking/chunk_planner.py` plans every extraction. The answer to a part is estimated from the text it owns (`odos/llm/chunking/output_budget.py`: 2,000 tokens plus 300 per text element or table row plus 0.5 per character, an upper envelope calibrated on 121 archived first answers of six documents with `backend/scripts/calibrate_output_budget.py`: 93 % within the estimate, the largest 1.35 times it). A provision (§, EU article, annex, top-level clause of a standard) is one part while its estimate stays within the planning budget (`ODOS_BEDROCK_MAX_TOKENS` × `ODOS_RULE_EXTRACTION_OUTPUT_FACTOR`, 16,000 by default) and its own text within 60,000 estimated input tokens. A larger one is divided between its children in source order, consecutive children sharing a part while it fits, a child that is still too large divided in turn; the text the divided element states itself (a lead-in "Folgende Anforderungen gelten:", a clause's opening) and its lead-in (the unnumbered text before its first numbered child, such as "Für die Zwecke dieser Verordnung gelten folgende Begriffsbestimmungen:"; for an annex divided into headed sections, the general points before its first section, such as the "VORBEMERKUNGEN" of the Pressure Equipment Directive's Annex I that make every requirement conditional on the corresponding hazard; at most 2,000 estimated tokens) belong to its first part and are given to every other part as `context.governingText`, whatever the context budget. An element without children that is still too large is not divided: it is planned whole and reported (`plan.overBudget`). A chapter, Teil or EU section is a container, never a part; its own text, if any, is a part of its own. A narrower selection stays narrow (an Absatz is extracted alone, under its § as target). Checked provisions and random samples are packed at most four per part within the budget; a divided provision is never packed. Each part owns the subtrees `roots` without the subtrees `exclude`; context (definitions, exceptions, cited provisions, governing text) may repeat text another part owns, ownership never overlaps. The report keeps the executed plan (`plan`: budget, parts, planned source coverage). `backend/scripts/plan_extraction_budgets.py` compares the plans of documents under several limits and factors.

**Recovery of a cut-off part (since 2026-12-09).** A part whose answer stops at a token limit (`max_tokens`, `model_context_window_exceeded`) or whose request does not fit the context window is divided once more along its structure into parts of about half its text and extracted again, at most `MAX_RECOVERY_TARGETS` (8) replacement parts per run, one level only. Its own answer is never used: the part stays in the report as `superseded` with `recovery.replacedBy`. A replacement that is cut off again, a part that cannot be divided (one element without children) and a part beyond the run's limit keep their status (`partial` or `failed`) with `recovery.status: "not_possible"` and the reason, and the extraction is `incomplete`. The preview names the worst case including recovery (`worstCaseModelCalls`, `worstCaseOutputTokens`).

**Coverage.** The report and `_generation.workflow.sourceCoverage` distinguish *planned* source coverage (every text element of the planned input owned by exactly one part: `plannedMissing` must be 0), *processed* source coverage (the text of parts whose answer was read completely) and semantic completeness, which is never verified (`semanticCompletenessVerified: false`): a processed text is not proof that every requirement in it became a rule.

On the ten archived documents (offline) the Arbeitsstättenverordnung's annex (estimated answer about 75,000 tokens, one target before) becomes eight parts, the annexes and chapters of EU 2023/1230 and the Pressure Equipment Directive (up to 255,000 and 208,000 estimated tokens) become per-article targets and annex parts, and no part's estimate exceeds 16,000 tokens.

**Order (since 2026-12-04).** What frames the target is supplied first: incoming exceptions, applicability, then definitions. It decides how the target is read, so it does not wait for a long cited annex. Referenced provisions follow with the budget that is left. A referenced provision too long for that budget is given as its outline (`outline: true`, headings only), and what depends on its content stays `unresolved`. A citation that resolves into a framing element already supplied is reported as `included` ("Given as definition, applicability or exception context") and is not supplied again. After the merge, the review links open wording to the rules another part extracted from the referenced provision (`extractedBy`, [rule-json-3.md §5](rule-json-3.md#5-review)). No request receives the whole document.

Nothing is supplied twice and nothing is followed recursively: an element in the target, on the target's path or already inside another context item is skipped, and the references of a context element are not resolved. Exception, applicability and definition items carry only their `structure`, `sentences` and `footnotes` (the document metadata is in the target), with the original element and sentence IDs, so a rule can cite them with role `context` or `definition`. What does not fit is listed in the chunk's `contextFindings` (`status: "omitted"`, `context`, `elementId`, reason); a reference that cannot be resolved stays `unresolved` with its reason. The run report keeps every finding; the request leaves out those that only repeat a supplied item and the uncertain ones.

On the regression documents (offline, no model call) the estimated input grows by 21 % for the MBO (97 targets), 27 % for the BDSG (86), 51 % for the EU Machinery Regulation (22 targets) and 14 % for the fictional specification (11). Most of it is the longer instructions (about 1,300 tokens per request, the same for every chunk of a document) and the scope provision (BDSG § 1: 3,400 tokens in 85 requests); the EU act's own article and annex citations were not followed before. Resolving "§ 27 Absatz 2" to the Absatz instead of the whole §, and no longer resolving another statute's "§ 52 Absatz 1 der Strafprozessordnung" to the document's own § 52, shortened the BDSG references by a third.

## Reading the model's answer

**Structured output was evaluated and is not used.** Bedrock Converse supports structured output (`outputConfig.textFormat`, `type: json_schema`, the schema passed as a string) for Claude Sonnet 4.6 on `bedrock-runtime` through the EU inference profile (AWS user guide "Structured outputs", Claude Sonnet 4.6 model card; botocore 1.44.5 has the field). It accepts only a subset of JSON Schema: no recursive schemas, no `oneOf`/`not`, no `minimum`/`maximum`/`minLength`, `additionalProperties: false` required on every object, at most 12 optional properties and 16 union-typed properties in the whole schema. The Rule JSON schema needs recursive predicates and requirement expressions, `oneOf` branches, `if`/`then` conditions, numeric bounds and far more than 12 optional properties. Using structured output would therefore need a second, flattened output schema, which is a change of the Rule JSON contract and was out of scope. It is the main candidate for a later step (a non-recursive transport schema converted into Rule JSON before validation).

**What is implemented** (`model_output.py`): strict parsing first; the answer is used if it is exactly a JSON value, or a JSON value inside a code fence or with text around it (the text is ignored and counted). The only edits ever made to the JSON are the two repairs below. A truncated answer is never used as complete: its part is divided and extracted again once (recovery above), or reported `partial`/`failed`. Only on explicit request (`--accept-partial`, `ODOS_RULE_EXTRACTION_ACCEPT_PARTIAL=1`) are the complete rules before a defect used; the result is then marked `modelOutput.partial: true`. Whatever is read goes through the same names, schema and checks as every answer.

**Quotation-mark repair.** Models copy a quotation of the source („Wartungszugang“, “exit door”) but often close it with an ASCII `"`, which ends the JSON string early: the whole answer becomes unreadable although its content is complete (5 of the 11 answers of the v7 run of the fictional specification; 2 MBO answers on 2026-11-22). Only this defect is repaired, and only where it is unambiguous: the decoder stopped right after a string (at most a `,` or `:` in between), that string ended on an unescaped `"`, and inside it a typographic quotation is still open. That one character becomes the closing mark of the open quotation (`“` after `„`, `”` after `“`); the repair is repeated at the next decoder error, at most 50 times per answer. Valid JSON, escaped quotes (`\"`), an ASCII-opened quotation (`"a "b" c"`, ambiguous) and a missing bracket are never touched. The second repair (since 2026-12-23) blanks a closing bracket that has no partner in any reading ("…]}}}],": one too many in deeply nested logic). Nothing else is added or removed. Each repair is listed with position, line, column and the marks (`rounds[].quoteRepairs`, `report.quoteRepairs`), the raw answer stays in the report, and the repaired records go through every check like any answer.

**Extraction status.** What became of the model's answer to each part is recorded as `response` and is never reported as an ordinary success when content was lost:

| `response` | Meaning | Part status |
|---|---|---|
| `complete` | valid JSON with rules | `completed` |
| `repaired` | valid after the repair of a quotation mark or bracket | `completed`, with a `notice` |
| `empty` | valid JSON without rules (e.g. an informative section) | `completed`, no failure |
| `partially_recovered` | the rules before a defect were kept, the rest is lost | `partial` |
| `unreadable` | not valid JSON and not repairable; no rules | `failed` |
| `truncated` | cut off at a token limit | `superseded` when divided and extracted again (recovery), else `partial` or `failed` |
| `not_sent` | the request would exceed the context window | `failed` |
| `request_failed` | Bedrock request failed (transport, throttling, authentication) | `failed` |

Every lost part carries a document-independent `actionRequired`. `_generation.extractionStatus` (also `extractionStatus` in the report) lists every part with label, status, `response`, rules kept, reason, repairs and the number of its uncited passages worded as a rule (`uncitedNormative`), and counts `failed`, `partial`, `stopped`, `repaired`, `empty` and `withUncitedNormativeText`. The integration report has `failedChunks`, `emptyChunks` (only valid empty answers), `repairedChunks` and `chunksWithUncitedNormativeText`. The outcome is `incomplete` as soon as one part failed, was stopped or is partial, and the job message then says so; `partial` in the generation and the report follows the same rule. A warning is logged per unreadable, partial or repaired answer with the part's IDs, the answer's length and a SHA-256 prefix, never its text. The result page shows lost parts as an error with reason and action, repaired parts and uncited normative passages as information, separate from the advisory flags of single rules; an empty informative part is no failure. Apart from the bounded recovery of a cut-off part, no new request is started automatically.

Raw answers are kept with each run's report (`extraction-runs/<runId>/`, never served, deleted with the job; the CLI uses `ODOS_LLM_RUNS_DIR`). Bedrock API keys, AWS access key IDs and bearer tokens are masked.

## Web API

Rule extraction is a step of an existing API job (the processed document), not a second job system. It needs the Bedrock configuration in the backend's environment (Compose passes it from `.env`).

| Request | Result |
|---|---|
| `POST /api/jobs/{id}/rule-extraction/preview` | Free: the parts, their estimated tokens and the call budget of the request below. Nothing is sent to Bedrock. When the saved rules are Rule JSON 2.0, `replacedRules` says that the run replaces them. |
| `POST /api/jobs/{id}/rule-extraction` with `{"maxModelCalls": 1 \| 2 \| 3, "articleIds": [...]}` (or `elementIds`) | `202` with the extraction status (`queued`) at once. Refused before anything is queued or paid for: unknown job `404`; job not completed or an extraction already queued/running `409`; Legal JSON missing `404` or unreadable `422`; unknown IDs or body fields `422`; a part too large for the context window `413`; more than `ODOS_RULE_EXTRACTION_MAX_QUEUED` extractions waiting `429`; Bedrock not configured `503`. |
| `GET /api/jobs/{id}/rule-extraction` (also `ruleExtraction` in `GET /api/jobs/{id}`) | `status` (`queued`, `running`, `completed`, `failed`, `cancelled`), stage, timestamps, `counts`, `coverage`, `modelOutput`, `workflow`, `review` (every rule is a draft that needs human review), `modelId`, `promptVersion`; on failure `errorCode` (`not_configured`, `bedrock_auth`, `bedrock_throttled`, `bedrock_quota` (the tokens of the account for the day are used up), `bedrock_timeout`, `bedrock_unavailable`, `bedrock_request`, `model_response`, `too_large`, `nothing_to_extract`, `invalid_scope`, `bedrock_error`, `internal`, `interrupted`) and a fixed message. |
| `POST .../rule-extraction/stop`, `POST .../rule-extraction/cancel` | `stop` finishes the requests already sent and schedules no further parts or corrections; `cancel` asks the running extraction to end and returns the current status (poll until it is terminal). |
| `GET /api/jobs/{id}/files/rules.json` | The rule set with `_generation`. A failed extraction never replaces an existing `rules.json`. |
| `GET/POST /api/jobs/{id}/rule-reviews`, `GET .../history`, `GET .../approved-export` | Human review and the approved export ([review-state-design.md](review-state-design.md)). The export is a self-contained Rule JSON 3.0 rule set. A job whose `rules.json` is Rule JSON 2.0 answers `409` with the message that the rules must be extracted again. |

The model calls run in a single-worker executor of their own, outside the HTTP request: one paid extraction at a time, never blocking PDF processing. The status is kept in `rule_extraction.json` in the job directory; with the database enabled it is restored with the job at startup, and an extraction that was queued or running at shutdown is reported as `failed` / `interrupted`. A job cannot be deleted while its extraction is queued or running. Status and errors never contain document text, model output or credentials.

## Reprocessing a stored run offline

```bash
cd backend
odos reprocess-rules path/to/rule_extraction_report.json path/to/document.json -o new.rules.json --rules path/to/rules.json
```

The parts are those of the plan the run stored (`plan.parts`), built again with its planning budget, so a cut-off part is divided into the same replacements; a run stored before 2026-12-09 has no plan and is refused (`StoredRunMismatch`). The raw answers kept in a report go through the current answer reading, names, schema, checks, correction guards and merge again (`odos.llm.extraction.replay`); **no request is sent**. Every stored answer is replayed only against the text it was given for: a part that is missing, duplicated or whose target text changed stops with `StoredRunMismatch`. The result keeps the model, the token counts and the prompt version of the stored answers. A replay is an offline re-reading, not a new model result: a correction the stored run never asked for cannot appear.

`odos validate-rules RULES [--legal-json L] [--json]` prints the findings of a rule set without any request.

## Errors

`odos.llm.bedrock.BedrockError` and its subclasses: `BedrockConfigError` (no key, bad number), `BedrockAuthError` (401/403, expired key, no access to the model), `BedrockThrottledError`, `BedrockTimeoutError`, `BedrockUnavailableError`, `BedrockRequestError` (wrong model ID, invalid request; `BedrockContextLimitError` when AWS reports the input too long) and `BedrockResponseError` (malformed, empty, filtered). Rule extraction adds `DocumentTooLargeError` (a part does not fit the context window), `InvalidScopeError` and `NotApplicableError` (nothing to extract in the selection). A part whose answer is unreadable or truncated does not raise: it is reported in the extraction status. The CLI prints the message and exits with status 2; nothing is written.

## Tests

```bash
cd backend
python -m pytest tests/llm/test_bedrock_client.py tests/llm/test_model_output.py tests/llm/extraction/test_rule_extraction.py tests/api/test_rule_extraction_api.py tests/llm/extraction/test_extraction_reliability.py tests/llm/test_no_live_bedrock.py tests/rule_json_v3 -v
```

No test calls AWS: `tests/conftest.py` blocks every botocore send, and `test_no_live_bedrock.py` checks that guard. `test_bedrock_client.py` drives a real boto3 client with a fake key and intercepts the HTTP request (authentication header, endpoint, model, retries, timeouts, error mapping). The other tests use canned model answers.

## Limits

* Structured output is not used (the Rule JSON schema exceeds what Bedrock structured output accepts).
* Only a quotation closed by the wrong mark and a closing bracket that closes nothing are repaired. A missing bracket, an ASCII-opened quotation and any other defect stay unreadable and are reported with `actionRequired`; with more than one call the model is asked for a corrected answer.
* The extraction status is a file in the job directory, not a database column: in-memory mode loses it with the job, and several API processes would not share it (the API is single-process).
* A new run keeps every rule a person decided on and replaces only drafts nobody decided on. It sends every selected part again except those whose rules were all accepted or edited.
* The planned input of a run (`effective_input`, then `scope_document` for a selection) is one function, `chunk_planner.planned_input`, used by `plan_chunks`, `runner.extract_document`, `rule_extraction_jobs.plan_request` and `replay.stored_plan`. `Index` → `plan_units` stays with each caller, because they plan different units (a selection, the eligible provisions of a restart, a stored plan). `extract_document` computes the planned input again when the job passes its planned parts; it is the same pure function of the same input.
* Quality of the extracted rules depends on the model; the deterministic checks flag what they can recognise, and every rule is a draft for human review. The known model limitations, including those that remain after issue #151, are listed in [rule-json-3.md §10](rule-json-3.md#10-limitations-and-decisions).
* A daily token quota of the AWS account (`ThrottlingException`: "Too many tokens per day") stops a run's remaining parts; each is `failed` with "Retry this target", and a narrower extraction into the same job adds it without duplicates. Its size and reset time cannot be read with an API key.
