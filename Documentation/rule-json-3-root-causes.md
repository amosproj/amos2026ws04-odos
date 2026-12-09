# Rule JSON 3.0: root causes of invalid and unresolved rules

Every rule that was invalid, rejected, wrongly unresolved or semantically wrong in the browser runs of prompt 10 and
prompt 11 (selected provisions of the fictional specification, MBO § 2 and § 6, EU Machinery Regulation Art. 2, 10, 21,
25; see [rule-json-3.md §11](rule-json-3.md#11-first-controlled-bedrock-run)) was traced through the whole pipeline. For each rule, the correct
3.0 form was written by hand and checked with the validator, and where the specification has expected outcomes, with
the test oracle. No paid model call was made for this analysis. The run artefacts are archived outside the repository.

§8 holds the measured results of prompt 12. §9 describes what was implemented after them (prompt 13, the
source-fidelity checks, the source check and the guarded correction), its offline verification and the plan for the
final paid benchmark.

## 1. Method

Each rule was followed through nine stages:

1. the PDF passage;
2. the Docling item;
3. the Legal JSON element and its sentences;
4. the exact model input (target, context, definitions, references, vocabulary);
5. the system prompt and schema;
6. the raw answer;
7. the normalised rule;
8. the merged rule;
9. the validator finding.

The exact input was captured by replaying the stored answers through the real pipeline (`reprocess`) with the model
call replaced. For each rule, the first stage where information is missing, wrong or ambiguous names the cause.

Findings that hold for all rules:

- **PDF, Docling and Legal JSON (stages 1–3)** carried the full wording of every traced provision, with one exception:
  the Satz numbers of MBO § 6 Abs. 2 (see `mbo-6-2-s1` below).
- **The model input (stage 4)** held the target, the definitions (MBO § 2) and the cited provisions. The vocabulary was
  empty in all three runs: there was one wave, and no definitions part ran first.
- **Normalisation and merge (stages 7–8)** changed nothing in the logic of any prompt-11 rule. Only `review.status` and
  `review.origin` were added.

## 2. Root-cause matrix

The "Verified" column says how the fix was checked:

- **offline**: by the validator, the oracle and tests, on archived answers or on hand-built rules;
- **retest**: by the paid prompt-11 retest;
- **needs run**: only a new extraction can confirm it.

Rule IDs are those of the runs; "P10" and "P11" name the prompt version.

| Rule | Normative meaning | Generated | Finding | First failing stage · cause | Correct 3.0 form (validated) | Fix | Verified |
|---|---|---|---|---|---|---|---|
| Spec P11 `r-7.1.1` | An accessible platform edge over 480 mm needs a guard, unless a closed wall is proven for that edge (7.1.2) | `count` over the relation `plattformkante.umwehrung` ≥ 1; closed wall as `not` in `when`; 7.1.2 only as context | `not_a_collection` | 9 · validator too strict: a relation is a collection of at most one object | as generated; better: `when` H_P > 480 mm, exception `not_applicable` when the evidence of the closed wall for this edge is given (7.1.2) | validator, oracle and schema accept a relation as `over` | offline (valid; Annex B 12/12) |
| Spec P11 `r-7.2.3` | If a toe board exists, it is at least 145 mm high | `when` count ≥ 1, `all` over the relation `umwehrung.fussleiste` | `not_a_collection` ×2 | 9 · validator too strict | as generated | same | offline |
| Spec P11 `r-7.3.1` (B10) | For class T3 and an obstacle: g ≥ max(360 mm, 0.15·H_P) | class and H_P `unresolved`, reason "Relation fehlt im Modell" | `unresolved` ×2; B10 "unknown" instead of "met" | 6 · model, driven by prompt conflict: "do not invent facts" versus "declare a relation"; secondary: Clause 4 not selected, parallel parts with an empty vocabulary | relations `umwehrung.kante` → `plattformkante.zugangsbauteil`; `when` `umwehrung.kante.zugangsbauteil.nutzungsklasse == "T3"` and the obstacle; `require` g ≥ max(360 mm, 0.15 × `umwehrung.kante.plattformhoehe`) | prompt 12: declaring a relation a condition needs is no invention; second example with a relation path | offline (B10 met; also 440 mm not met, T2 not applicable, unknown class unknown applicability); needs run |
| Spec P11 `r-6.3.1` | Handrail continuity may be proven by an object-specific test result if the geometry cannot be modelled | a `must` rule requiring the evidence | `alternative_not_integrated` (potential) | 6 · model ignored prompt rule 5 | an `alternative` exception (or a derogation with `effect: alternative` when the requirement is in another provision): `when` the judgement, `require` the evidence | none beyond the flag | needs run |
| Spec P11 `r-A.2.1-req` | Annex A.2.1 restates 7.3.1 | a rule of its own | none | 6 · model; it was not folded because 7.3.1 held `unresolved` parts | cited as `reference` in `r-7.3.1` | the existing consolidation should fold it once 7.3.1 is complete | needs run |
| Spec P10 `r-7.2.1`, `r-7.2.2`, `r-8.1.1` | Requirements on "a guard required by 7.1.1" | `{"rule": "r-7.1.1"}` without `for` | `rule_ref_subject` | 6 · model; prompt 10 did not say how to reach another object's rule | `{"rule": "r-7.1.1", "is": "applicable", "for": "umwehrung.kante"}` with the relation declared | prompt 11 (`for`); prompt 12 (relation in the reading direction) | retest (valid; `rule_of_whole` caveat); offline |
| Spec P10 `r-9.2.1-b` (rejected) | Every repetition meets the time limit of 8.1.2 | `require` with an extra key `"all": true` | schema | 6 · model (syntax) | `all` over `funktionstest_fluegel.wiederholungen` with `between(0 s, $w.schliesszeit, 4.5 s)` | none needed: rejected and listed | offline; Clause 9 not in the retest |
| Spec P10 set | Entities `oeffnung`, `wiederholung` used, not declared | facts with undeclared item entities | `undeclared_entity` ×3 | 6 · model omission | declared entities | the system declares entities no part declared (earlier fix) | offline (reprocessed: 0) |
| MBO P11 `mbo-6-1-s1` | The Abstandsfläche in front of an outer wall is kept free of buildings; none is needed at a boundary wall where planning law requires or allows building on it, or where the surroundings allow other distances | `require: true`, subject `gebaeude`; the boundary-wall condition only in an ambiguity | `constant_requirement` | 6 · model, driven by prompt: the subject list named no area; "never a summarising boolean"; "do not invent facts"; the only example was a quantity | subject `abstandsflaeche`; `require` `abstandsflaeche.frei_von_oberirdischen_gebaeuden`; exceptions through `abstandsflaeche.aussenwand(.gebaeude)` incl. `an_grundstuecksgrenze` | prompt 12 (area as subject, state as boolean, no invention, second example) | offline; needs run |
| MBO P11 `mbo-6-1-s2` | Sentence 1 applies to other installations with effects like buildings; not to antennas ≤ 1.5 m wide and ≤ 50 m high (Satz 3) | `require: true`; a quantity as an `and` operand | `constant_requirement`, `not_a_condition` | 6 · model (same cause; the operand is a slip) | subject `aussenanlage`, `aussenanlage.abstandsflaeche.frei_…`; exception with the two comparisons and the location | prompt 12; the operand error is caught, and the feedback round (`maxModelCalls: 3`) would return it | offline; needs run |
| MBO P11 `mbo-6-2-s1` | Distance areas lie on the plot itself; they may lie on public traffic, green or water areas up to their middle; they may extend onto other plots if secured | `require: true`; alternative `require: true` | `constant_requirement` ×2, `same_alternative` | 3 · Legal JSON: the "2" of "§ 30 Abs. 2" was taken as Satz 2 (Satz 1 cut after "Abs.", Satz 2 merged into it), wrong provenance; 6 · model (logic) | enum `abstandsflaeche.lage_ausserhalb_des_grundstuecks`; `require` == "keine"; alternative: one of the three public areas and not beyond the middle; alternative under `when` secured: "anderes Grundstück" | parser: a number after a citation abbreviation is no Satz number; prompt 12 | offline (re-parse: 6 sentences in 3 units of 673 corrected, EU unchanged); needs run |
| MBO P11 `mbo-6-2-s3-anrechnung` | Distance areas on other plots must not be counted for the distance areas required there | `unresolved` | `unresolved` | 6 · model (same cause) | `must_not`, `when` lage == "anderes Grundstück", `require` the state "angerechnet" | prompt 12 | offline; needs run |
| MBO P11 `mbo-6-3` | Distance areas must not overlap, except at walls at more than 75°, at courtyard walls of residential buildings of classes 1–2, and for buildings permitted in distance areas | `require: true`, subject `gebaeude`; exceptions `any` over all walls; Nr. 3 `when: true` | `constant_requirement`, `always_true` | 6 · model (same cause, plus the class exception without its class) | subject `abstandsflaeche`, `must_not` the overlap; exceptions through `abstandsflaeche.aussenwand(.gebaeude)`; Nr. 3 `when` `…gebaeude.in_abstandsflaechen_zulaessig` (reference to Abs. 8) | prompt 12 (class condition as `when`) | offline (oracle: 80° not applicable, 60° not met, class 2 courtyard not applicable; 9 MBO cases in all); needs run |
| MBO P10 `r-6-6-bemessung-ausnahmen`, `r-6-8-zulaessige-bebauung-abstandsflaeche`, `r-6-8-gesamtlaenge-bebauung` | Exemptions about protruding parts, garages, total length per plot | subject `gebaeude` / `grundstueck`, facts of `vorbau` / `garage` | `fact_of_other_entity` | 6 · model; prompt 10 had no subject definition | subject `vorbau`, `garage_nebengebaeude`, `grundstueck` with their own facts | prompt 11 | retest (valid) |
| EU P11 scope `art-2` | Applies to machinery and six related products and to partly completed machinery; not to the 17 listed products | `unless`: an `in` over an empty list and 17 `unresolved` entries ("categorical exclusion without computable fact") | `constant`; 17 `unresolved` | 6 · model, driven by prompt ("do not invent", "summarising boolean"; enum guidance not applied to exclusions) | `when` `produkt.art` in the seven kinds; 17 `unless` entries as class facts or an `and` of their criteria; c) with a judgement; each with its `src` | prompt 12 (rule 2: declaring a class is no invention; rule 6: a category as enum value or boolean, a qualified one as `and`) | offline; needs run |
| EU P11 `r-art25-para1` | One of the procedures of paragraphs 2–4 applies | `unresolved` | `unresolved` | 6 · model ("`or` without conditions" rule) | `or` of `{"rule": …, "is": "met"}` for paragraphs 2, 3, 4 | prompt 12 (choice as `or`) | offline; needs run |
| EU P11 `r-art25-para2` | Annex I Part A: B+C, H or G, at the manufacturer's choice | `unresolved`, reason "cannot be an `or` without conditions" | `unresolved` | 5 · prompt contradiction: rule 4 forbade an `or` of alternatives | `or`(`and`(Module B, Module C), Module H, Module G) of actions | prompt 12: a choice left to the addressee is one `or`; `cases` only where the text decides | offline; needs run |
| EU P11 `r-art25-para3-mit-normen` / `-ohne-normen` | Annex I Part B: A (only with harmonised standards), B+C, H or G | split into "with standards: must apply A" (valid but wrong: it forbids B+C, H, G) and "without: `unresolved`" | `unresolved`; the error in the valid rule is found by no check | 5 · same prompt contradiction | one rule: `when` Part B; `or`(`and`(standards, Module A), `and`(B, C), H, G) | prompt 12 | offline; needs run |
| EU P11 `r-art10-para9-korrekturmassnahmen` | Manufacturers who consider or have reason to believe a product non-conforming take corrective action, withdraw or recall it | no `when`: applies always | none (valid but wrong) | 6 · model: a relative-clause condition on the actor; prompt 10 had it as a fact of the manufacturer, and prompt 11 moved the subject without saying where it goes | `when` `{"judgement": "… Grund zu der Annahme …"}`; `or` of three actions | prompt 12 (a relative clause on subject or actor is `when`, an assessment a judgement; example r-4.3) | offline; needs run |
| EU P11 `r-art10-para9-behoerdenunterrichtung` | If the product presents risks to persons, domestic animals and property, or the environment, inform the authorities | no `when` | `condition_not_in_logic` (potential) | 6 · model (same) | `when` `and`(`{"rule": "…korrekturmassnahmen", "is": "applicable"}`, `or` of the three risk facts) | prompt 12 | offline; needs run |
| EU P10 11 rules (Art. 10, 21, 25) | Duties of the manufacturer about the product | subject `hersteller`, facts of `maschine` | `fact_of_other_entity` | 6 · model; prompt 10 had no subject definition | subject `produkt`, `actor` "Hersteller" | prompt 11 | retest (0 invalid) |
| EU P11 `r-art10-para3-quellcode`, `r-art10-para4-stichproben` | "gegebenenfalls", "falls … angemessen" | `judgement` / ambiguity | `human_review` | none: the source leaves it open | as generated | none | represented explicitly |

## 3. Causes by class

| Cause | Rules | Fix |
|---|---|---|
| Validator too restrictive | 2 (spec 7.1.1, 7.2.3) | relation as `over` (validator, oracle, schema) |
| PDF parsing / Legal JSON sentences | 1 provision (MBO § 6 Abs. 2) and two further units of the MBO | Satz-number detection skips citation numbers |
| Prompt contradiction (instructions that pull the model away from a correct form) | 13 of the prompt-11 failures: the MBO `require: true` family, B10, the scope exclusions, Art. 25 | prompt 12 |
| Model omission or slip despite clear instructions | spec 6.3.1, A.2.1, P10 9.2.1-b, an operand in MBO 6-1-s2, the P10 set-level declarations | existing checks; the feedback round when `maxModelCalls` is 3 |
| Missing context in the input | secondary for B10 only (Clause 4 not selected, empty vocabulary) | none needed for B10; the relation is in the target's own wording |
| Normalisation / merge | none in prompt 11 | — |
| Schema cannot express | none of the traced rules | — |

## 4. Assessment

**Legal JSON is sufficient.** Every traced provision reached the model complete and correctly structured (lists as
`nr-` / `pt-` children, the definitions of MBO § 2 as context, cited provisions resolved). The one defect was the
sentence segmentation of German Satz numbers after a citation abbreviation; it affected provenance, not the logic, and
is fixed in the parser.

**The schema does not need simplification.** Every correct form above uses existing constructs: boolean and enum
facts, relation paths, `or` of actions, rule references with `for`, judgements in `when`, scope `unless`. One gap is
minor: an order between actions ("Modul B, gefolgt von Modul C") is kept only in the label. An exception that applies
to one subtype only (antennas among the installations) is expressed through that subtype's facts; a `subject` on an
exception would be clearer, but nothing was wrong without it.

**Overload.** One call writes entities, facts, scopes, definitions, relations, rules and exceptions. The model's own
`reason` strings point to instructions, not to the size of the task: "Relation fehlt im Modell" (a relation it could
declare), "categorical exclusion without computable fact" (a class it could declare), "cannot be expressed as `or`"
(a rule that forbade it). The failures are systematic: the same constructs fail in every profile. They are not random
omissions that would point to overload. Splitting declaration from formalisation would add a model call per part and a
new stage. That is not justified before prompt 12 has been measured. The feedback round already exists: the browser
runs used `maxModelCalls: 1`, so none of the deterministic findings were returned to the model.

**Vocabulary and examples.** With one wave and no definitions provision in the selection, every part started from an
empty vocabulary. The same property then got two names (`zugangsbauteil.nutzungsklasse` and
`modelltreppe.nutzungsklasse`); this is flagged as a possible synonym and resolves through the supertype. The single
example covered quantities and lookups only, while the failures were about states, classes, relations and choices.
Prompt 12 adds a second, fictional example for these. It is not taken from any of the three documents.

## 5. Implemented fixes

| Fix | Files | Verified offline |
|---|---|---|
| An aggregate over a relation is valid (0 or 1 object); over a value it stays invalid | `rule_json/validate.py`, `tests/rule_json_v3/oracle.py`, `schemas/rule-json/3.0/rule.schema.json` (description) | spec prompt-11 answers: 2 → 0 invalid rules; `test_v3_root_causes.py` |
| A number after "Abs.", "Nr.", "Art.", "Buchst.", … is not a Satz number | `parsing/sentences.py` | MBO re-parsed: 6 sentences in 3 units corrected, the other 667 and all 517 of the EU regulation unchanged; `tests/parsing/test_sentence_markers.py` |
| Prompt 12 | `llm/extraction/prompt.py` | the second example is schema-valid and has no validator finding beyond a judgement; still below 0.6 of the 2.0 prompt; needs a paid run for the effect |
| Hand-built correct forms of every failing rule | archive, `test_v3_root_causes.py` (fictional equivalents) | all valid; spec Annex B 12/12 with the corrected B10 |

Nothing was weakened: `require: true` for a duty, an empty `in`, a class exception with `when: true`, a quantity as a
condition and an aggregate over a value stay invalid, as the new tests assert.

## 6. Remaining blockers

- **Prompt 12 is not measured.** Whether the model now declares areas, states, relations and classes, and writes
  choices as `or`, needs one paid run per profile. (Measured since: §8.)
- **Semantically wrong but valid rules** (EU Art. 25(3) split, Art. 10(9) without its condition) are found by no
  check. Detecting a dropped relative-clause condition reliably needs more than wording patterns, so no check was added.
  (Addressed since by the quoted `reading`, the source-fidelity checks and the source check: §9.)
- **No feedback round in the browser runs.** With `maxModelCalls: 1`, invalid findings are reported but never
  returned to the model.
- **Parallel parts without a shared vocabulary** may name one property twice. This is flagged, not unified.

## 7. Targeted browser retest (needs approval: paid)

New uploads of the same three PDFs (a rerun on the same job is additive), Rule JSON 3.0, prompt 12, the same
selection as the prompt-11 runs. Estimates from the prompt-11 runs plus about 700 tokens of system prompt per call:

| Run | Selection | Calls | Input / output tokens (estimate) | Expected if fixed |
|---|---|---|---|---|
| A | Spec Clauses 1, 5–8, Annex A (as prompt 11), `maxModelCalls: 1` | 2 | about 30,600 / 13,400 | B10 met, Annex B 12/12, relations `umwehrung.kante` declared, 0 invalid |
| B | MBO § 6 (as prompt 11), `maxModelCalls: 1` | 1 | about 25,400 / 12,800 | no `require: true` for a duty; subject `abstandsflaeche`; Abs. 2 cited with corrected sentences; 0 invalid |
| C | EU Art. 2, 10, 25 (as prompt 11), `maxModelCalls: 1` | 1 | about 35,600 / 13,600 | scope with class facts and no `unresolved` exclusion; Art. 25(2)/(3) as `or` of actions (one rule for (3)); Art. 10(9) with `when` |
| D (optional) | the one of A–C with most remaining invalid rules, `maxModelCalls: 3` | up to 3 per part | up to 3 × the run above | the feedback round repairs what prompt 12 left |

Checks per run: `odos validate-rules`, the trace tool on each rule of the matrix, the Annex B oracle for A, and a
comparison of the hand-built forms. The preview shows the token estimate before anything is paid.

## 8. Results of the prompt-12 retest

Runs of 2026-12-03 through the browser: new uploads of the three PDFs, so the corrected parser built the Legal JSON
(MBO § 6 Abs. 2 now has Satz 1 and Satz 2 apart), Rule JSON 3.0, prompt 12, the selections of the prompt-11 runs.
Run D is the one authorised targeted retest. Job directories, raw answers, the oracle scripts and their output are
archived outside Git (`~/Documents/FAU/ODOS-Rule-JSON-3.0/test-runs/2026-12-03-browser-runs/prompt-12-runs/`).

### 8.1 Runs

| Run | Calls | Input / output tokens | Time | Cost at $3 / $15 per million | Rules | Rejected | Invalid as extracted | Invalid now |
|---|---|---|---|---|---|---|---|---|
| A Spec | 2 | 30,838 / 12,948 | 46.8 s | $0.29 | 28 + 1 scope (1 restatement folded) | 0 | 2 | 0 |
| B MBO § 6 | 1 | 25,488 / 11,697 | 64.8 s | $0.25 | 15 | 0 | 4 | 4 |
| C EU Art. 2, 10, 25 | 1 | 35,748 / 12,536 | 72.0 s | $0.30 | 28 + 1 scope | 0 | 0 | 1 |
| D MBO § 6, `maxModelCalls: 3` | 2 (1 correction) | 62,528 / 22,943 | 131.8 s | $0.53 | 14 | 0 | 2 → 0 | 0 |
| Total | 6 | 154,602 / 60,124 | | about $1.37 | | | | |

Model `eu.anthropic.claude-sonnet-4-6`. The rate is Anthropic's list price for Sonnet 4.6; Bedrock bills it, and its
EU cross-region profile may differ, so the AWS invoice is the reference. "Invalid now" uses the current validator:
A's two references were resolved (§8.4), C has the new `excluded_by_scope` finding.

### 8.2 Every rule against its source

Each rule was read against the PDF wording in the Legal JSON. "Wrong" means valid but not what the text says.

| Run | Correct | Wrong (valid) | Invalid | `unresolved` (acceptable) |
|---|---|---|---|---|
| A Spec (28) | 21 | 6: 7.1.1 and 7.3.1 use `known` of a relation as "there is" (an edge without a guard is met; no obstacle is unknown), 7.2.3 the same (outcome right by vacuous `all`), 6.2.1 alternative `when: true` with its condition inside `require`, A.2.1 restates 7.3.1 for a `plattform` and drops "Nutzungsklasse T3", and the scope keeps "Fluchtwege" and "temporärer Transport" `unresolved` | 0 | 1 (1.3, output of the report) |
| B MBO (15) | 4 | 5: Abs. 1 S. 1 requires "liegt auf dem Grundstück" instead of "freizuhalten"; Abs. 2 S. 3 forbids a negation and Abs. 8 S. 2 forbids `<= 15 m` (both inverted); Abs. 6 Nr. 2 and Abs. 7 write the exemption's conditions as duties | 4: Abs. 3 (also inverted), Abs. 5 S. 1, Abs. 8 Nr. 1, Nr. 3 read facts of the outer wall, plot, building or enclosure with no relation from the subject (`fact_of_other_entity`, 11 findings) | 2 (Abs. 1 S. 2, Abs. 6) |
| C EU (28) | 21 | 7: Art. 10(3) source code, 10(7) paper copy, 10(10) information and cooperation lack their trigger "auf (begründeten) Antrag / Verlangen", 10(4) register lacks "erforderlichenfalls"; 10(4) sampling is `should` for an indicative duty; 10(5) main requirement already allows the packaging | 1 (r-art25-para2, through the scope) | 0 |
| D MBO (14) | 7 | 6: Abs. 1 S. 1 and S. 2 require a summarising `hat_abstandsflaechen`; Abs. 3 Nr. 2 without "Wohngebäude der Gebäudeklassen 1 und 2"; Abs. 6 Nr. 2 and Abs. 7 conditions as duties (Abs. 7 drops the energy-saving measures); Abs. 8 Nr. 1 conditions in `require` of a `may` and without "ohne Aufenthaltsräume und Feuerstätten" | 0 | 1 (Abs. 6) |

Every value and unit of A was in the logic as stated: Table A.1 (T1 870, T2 1030, T3 1190 mm), 760 mm, 24–37°,
145–195 mm, 250 mm, `790 ≤ 3h + a ≤ 850 mm`, 6 mm, (52, 66]°, 610, 135, 205–245 mm, 1270, 95, 145 mm,
`g_min = max(360 mm; 0,15 × H_P)`, (0, 4.5] s. B and D state 0.4 H / 0.2 H / 3 m, 70°, 75°, 1.50 m, 2 m, 0.25 m,
2.50 m, 3 m, 9 m, 15 m and 2 m correctly; the corrected Satz numbers of Abs. 2 are cited.

### 8.3 Oracle on the model's rules

Expected outcomes are those of the wording and were not changed. Spec: the unchanged Annex B values and expectations,
B10 with four variants and two probes (`tools/annexb5.py`). MBO and EU: cases written from the wording, the same
expectations for each run, only the fact names mapped (`tools/mbo12.py`, `tools/eu12.py`).

| | As extracted | Diagnostic (expectations unchanged) |
|---|---|---|
| Spec Annex B + B10 variants | 10/16: B01–B07 "applicability unknown" | 16/16 with the scope's two `unresolved` exclusions removed |
| Spec probes (no obstacle; edge without guard) | 0/2 (`known` of a relation) | |
| MBO B | 6/13: inverted Abs. 2 S. 3 and Abs. 8 S. 2 (4 cases), Abs. 3 unknown (Nr. 3 `unresolved`) | |
| MBO D | 12/13: Abs. 3 Nr. 2 holds for class 4 | |
| EU Art. 25 | 2/10: every product "applicability unknown"; Annex I Part A excluded | 7/10 without the 17 `unresolved` exclusions; the 3 left fail on the invented exclusion |

### 8.4 Targets of prompt 12

| Target | Verdict |
|---|---|
| Constant requirements in MBO | Resolved in form: no duty has `require: true` in B or D. In D the correction round replaced a collection by a summarising boolean (`hat_abstandsflaechen`), so "freizuhalten" is still not checked. |
| Missing facts and relations | Spec resolved (`umwehrung.plattformkante`, `durchgang.umwehrung`, `umwehrung.fussleiste`, `umwehrung.hindernisse` declared and used). MBO not: B reads outer-wall and plot facts with no relation (4 invalid); D reads them from the building (`fact_of_whole`). |
| Collection and relation handling | Aggregates over relations valid and used. New error: `known` of a relation as "there is a …" (3 spec rules); now flagged. |
| Annex B10 | Resolved: B10 and all four variants correct, through `umwehrung.plattformkante.plattformhoehe`. |
| EU scope exclusions | Not resolved: 17 of 17 `unresolved` ("Category not expressible as a single fact"), plus one exclusion the text does not state (Annex I Part A products), which made Art. 25(2) unreachable. Now invalid (`excluded_by_scope`). |
| Conditional procedural obligations | Resolved for Art. 10(2) (declaration and CE marking after the assessment, as a rule reference), 10(7) digital manuals and 10(9) (assessed condition). Not for the request-triggered duties of 10(3), 10(7) and 10(10). |
| Alternative conformity assessment procedures | Resolved: Art. 25(2) as `in`, 25(3) as one `or` with Module A conditioned on the standards, 25(1) as an `or` of the three rules; all cases correct once the scope is neutralised. |
| Missing applicability conditions | Partly: spec 7.3.1 and A.2.1 differ (A.2.1 drops T3); MBO D drops the class of Abs. 3 Nr. 2 and the use condition of Abs. 8 Nr. 1; EU drops four request triggers. |

Run-to-run variance is large: B and D are the same prompt on the same input (D's first answer before correction),
yet B has 4 invalid and 3 inverted rules and D 2 invalid and none inverted. One run per document is not a benchmark.

### 8.5 The correction workflow (run D)

- **Feedback.** Round 1 returned 2 `invalid_logic` findings: "expected a condition, found a coll value" (Abs. 1 S. 1)
  and an undeclared fact (Abs. 1 S. 2). The message located the problem but did not say how a collection becomes a
  condition.
- **Correction.** Round 2 changed only those two rules and added two facts; the other 12 rules, all entities and all
  sources were identical. Nothing was inverted or weakened, and no new finding appeared.
- **Semantics.** Both repairs are the cheapest valid form: a summarising boolean "has distance areas". Valid, the
  model's intent kept, but the requirement "keep free" is still not expressed. The correction round improves form,
  not content.
- **Reach.** Only `invalid_logic` goes back to the model. The inverted prohibitions of B, the conditions written as
  duties and `known` of a relation are `potential_issue`s and would not have been sent.
- **Cost.** The correction call resends the prompt and the first answer: D cost twice B for two repaired rules.

Fix: the `not_a_condition` message for a collection or relation now names the forms (`all` / `any` over it, or
`count` over it `>= 1`), so a correction round is pointed at a condition, not at a summarising boolean.

### 8.6 Defects found and fixed (universal, with synthetic tests)

All in `tests/rule_json_v3/test_v3_prompt12_runs.py` (fictional fixtures); nothing was relaxed, no expected outcome changed.

| Defect | Kind | Fix |
|---|---|---|
| A part names another part's provision by element ID where a rule ID belongs, and its `for` stops one relation short (spec 8.1.1: 2 invalid) | implementation (a part cannot know the other part's IDs) | `vocabulary.resolve_element_references` in the merge: the one requirement of that element; `for` extended only by the one fitting relation; reported in `integration.ruleReferencesResolved` |
| A requirement its own scope excludes never applies (EU 25(2)) | missing check | `excluded_by_scope` (`invalid_logic`) |
| Prohibitions whose logic inverts the text (MBO B: 3 rules), no finding | missing check | `negated_prohibition`, `inverted_limit` (`potential_issue`) |
| `known` of a relation used as existence (spec: 3 rules) | missing check | `known_relation` (`potential_issue`) |
| The correction feedback for a collection used as a condition gives no direction | implementation | message names the aggregate forms |

### 8.7 Is the pipeline document-agnostic?

- **Code.** No document-specific logic: `src/odos/rule_json`, the source checks and the sentence parser contain no
  term, ID or value of the three documents outside comments and docstrings. Every fix of this round is phrased over
  the model (element IDs, relations, scopes, modality, operators) and tested on invented documents.
- **Language and type dependence.** The wording checks (`condition_as_requirement`, `inverted_limit`, quantifiers,
  alternatives, conditions) have German and English patterns only; other languages lose them silently. The document
  hints in the prompt are per type (German law, EU law, technical standard), and the parser's structure rules were
  built on a few documents of each profile.
- **Prompt contamination.** The prompt's illustrations quote constructs of two test documents ("die Umwehrung der
  Kante", "Modelltreppe: Zugangsobjekt mit …", "alle Öffnungen der Umwehrung", "Hersteller, die Grund zur Annahme
  haben"). The spec's relation results (B10) and EU Art. 10(9) are therefore not independent evidence. Prompt 13 should
  use neutral examples, and the next measurement should include documents never used during development.
- **Generalisable mechanisms.** Typed facts, entities with `is`, relations and paths, aggregates, scopes with
  exclusions, exceptions, derogations with targets, rule references, evidence / action / judgement, provenance per
  node; the deterministic validator; the merge (unification, restatements, reference resolution); the oracle as a
  test harness. None of these assumes a document, and each correct form found in this round was expressible.
- **Architectural limitations.** Measurement conventions ("bleiben bei der Bemessung außer Betracht", MBO § 6 Abs. 6
  and 7) change how a fact is measured, which a requirement cannot express; they stay definitions or `unresolved`.
  Implication between conditions is checked only syntactically. Facts are inputs: whether `hat_abstandsflaechen` is
  a faithful fact is not decidable by the validator.
- **Implementation defects.** The five above, fixed. The feedback round sends only `invalid_logic`.
- **LLM errors.** Dominant and variable: inverted prohibitions, missing relations, summarising booleans, dropped
  triggers and class conditions, scope exclusions left `unresolved` against an explicit instruction, an invented
  exclusion.

Three documents, one run each (two for the MBO), are no proof of universal correctness. What they show is that the
representation and the deterministic parts carry all three document types without special cases, while the model's
output still needs review for meaning on every document.

### 8.8 Recommendation

**NO-GO** for making 3.0 the default or for using its rules without review: on the EU run, the scope would have
excluded the highest-risk machinery and made every rule "applicability unknown"; on one of two MBO runs three
prohibitions were inverted. Both are now flagged, but not repaired.

**GO** for keeping 3.0 opt-in as a reviewed draft pipeline, with the fixes of this round. Before the next paid
measurement: prompt 13 with neutral examples and the forms this round found missing (existence as `count`,
prohibition polarity, scope exclusions as enum or boolean with their own `src`, request triggers as `when`, the
condition of a permission in `when`); then at least three runs per document, including one document not used in
development, with `maxModelCalls: 3`.


## 9. Prompt 13 and the source-fidelity pipeline

Implemented after the prompt-12 measurement, without a paid call. The defects that were left are errors of meaning
in rules that are valid Rule JSON. More instructions had not prevented them, and validation warnings did not repair
them, so three things changed: how the model writes a rule, what is compared with the source afterwards, and what a
correction may do. Reference: [rule-json-3.md §3 and §4](rule-json-3.md#3-validation).

### 9.1 Architecture

| Stage | What happens | Model calls |
|---|---|---|
| 1. Extraction (`prompt.py`, prompt 13) | Read, then formalise: each rule and scope first quotes the words that carry the modality, each condition, each exception and each exclusion (`reading`), then writes the logic. Two write forms remove the two forms the model got wrong: `forbid` for the forbidden state of a prohibition, `exists` for "there is a …". The system turns both into plain 3.0 | 1 |
| 2. Deterministic checks (`validate.py`, `semantics.py`, `fidelity.py`) | Schema, logic, source values, and source fidelity: the quotes must stand in the cited text, every quoted or worded condition must be in the logic, every condition of the logic must name something the wording names, the modal words must carry the modality | 0 |
| 3. Source check (`verification.py`, budget 3 only) | A second reading by a model: source text and rules, no schema. Only findings that name a rule, a defect of a fixed list and words of the source count, and only as claims | 0 or 1 |
| 4. Correction (`correction.py`, budget 3 only, only if 2 or 3 found something) | A patch for the named records. A corrected record is taken only if it resolves a named problem, introduces none and loses nothing of the original | 0 or 1 |
| 5. Merge, revisions, review (unchanged) | Other rules stay byte-identical; rules a person decided on are kept, a corrected version arrives as a pending `-revision-` candidate | 0 |

No intermediate artifact is stored between the stages, the schema gained one optional property (`reading`), and
Legal JSON is unchanged. Rule JSON 2.0 was not touched.

### 9.2 How each known defect is addressed

| Defect | Prevention in the answer | Detection without a model | Correction |
|---|---|---|---|
| Scope exclusions wrong or unresolved | each exclusion is quoted (`reading.exclusions`) and written as a yes/no fact of the scope's subject with its own `src`; example with two exclusions | `exclusion_unresolved`, `condition_not_grounded` on `unless`, `list_not_in_logic`, `excluded_by_scope` (invalid) | the scope is a record of the patch; an exclusion may be removed only when a finding says the text does not state it |
| Invented applicability restrictions | a condition needs a quote of the cited text | `quote_not_in_source`, `quote_outside_sources`, `condition_not_grounded` | only the named condition may be removed |
| Inverted prohibitions | `forbid`: the key names the side; the modality follows from it | `negated_prohibition`, `inverted_limit`, `modality_wording` | modality or side may change only under these findings |
| Missing conditions and triggers | `reading.conditions`, each quote in exactly one place of the logic | `condition_not_in_logic` (conditional clauses, triggers such as "auf Verlangen", "where necessary"), `condition_only_as_question`, `exception_not_in_logic` | the requirement names the clause that is missing |
| `known()` instead of existence | `exists` over a relation or collection | `known_relation` | sent to correction |
| Requirements replaced by a yes/no fact | objects and parts are declared with relations; the example shows a requirement on a related object | `boolean_for_object` | a correction that replaces a comparison, collection, relation or requirement on another object by a new yes/no fact is refused |
| Exemption conditions as obligations | the condition of a permission is `when`, shown in the example | `condition_as_requirement`, `modality_wording` | modality may change under these findings |
| Missing entity relationships | relation paths (`leihrad.akku.ladezustand` in the example) | `fact_of_other_entity` (invalid), `fact_of_whole`, `rule_of_whole` | the patch may add declarations; the relation form is taken, the summarising fact refused |
| Measurement conventions | a rule of measuring or counting is a `definition` | `convention_as_duty` | the type may change under this finding |
| Procedural requirements | actions with actor, trigger and deadline; a choice left to the addressee is one `or`; both in the example | `modality_wording`, `condition_not_in_logic` for triggers, `list_not_in_logic`, uncited normative text | by the source check (`missing_requirement`, `wrong_modality`); weakest deterministic coverage |

The source check covers what words and structure cannot show (`missing_condition` for a qualifier of a noun,
`vague_fact`, `wrong_subject`, `missing_requirement`, `wrong_value`). Its findings are claims: grounded ones go to
the correction, unanswered ones stand on the rule as a question for the reviewer, and its silence confirms nothing.

### 9.3 Offline verification

All without a model call.

**Stored prompt-12 answers, replayed** (`odos reprocess-rules`; the answers are prompt-12 answers, so this measures
detection and the guards, not prompt 13):

| Run | Oracle (expected outcomes unchanged) | Records the checks would send to correction | Examples |
|---|---|---|---|
| Spec Clauses 1, 5–8, Annex A | Annex B 10/16, probes 0/2 | 7 of 29 (7 problems) | scope `exclusion_unresolved`; three `known_relation`; two `boolean_for_object` |
| MBO § 6, 1 call | 6/13 | 10 of 15 (23 problems) | Abs. 3 `negated_prohibition` and facts of another object; Abs. 8 `inverted_limit`; Abs. 6 and 7 `convention_as_duty` and `condition_as_requirement` |
| EU Art. 2, 10, 25 | 2/10 | 9 of 29 (10 problems) | scope `exclusion_unresolved` and an ungrounded exclusion; Art. 10(1), (6), (10) `condition_not_in_logic`; Art. 10(3), (4) `condition_only_as_question` |
| MBO § 6, 3 calls | 12/13 | 5 of 14 (8 problems) | the two stored corrections that had replaced invalid conditions by `hat_abstandsflaechen` are now refused |

The oracle results are those of §8.3, as they must be: no new answer exists. Of the 24 failing oracle cases, 22 have
the responsible rule or scope named by a deterministic finding. Not named: the courtyard exception of MBO § 6 Abs. 3
in the three-call run, and one EU Art. 25(1) case. In the three-call replay the guard refuses both stored
corrections that satisfied the validator with a summarising yes/no fact; three records came back unchanged and eight
rules the model returned without being asked are ignored.

**Synthetic regression tests** (invented documents only): 372 tests in `backend/tests/rule_json_v3/`, of which the new
files hold one counterexample per finding code beside a faithful rule that must stay silent
(`test_v3_fidelity.py`), the source check and the correction workflow with fake model replies
(`test_v3_correction.py`), and the prompt examples and their independence from the benchmark documents
(`test_v3_prompt13.py`). The handwritten reference rule set of the fictional specification has no correctable finding.

**Suites:** backend 1,613 passed, 15 skipped (with the Postgres tests; 1,550 passed without); frontend 538 passed,
8 skipped; `ruff` and `tsc` clean. No expected outcome and no validator rule was weakened.

**Live application** (rebuilt containers, no extraction started): the free preview shows Rule JSON 3.0, prompt 13
and the call options "1 call - checks without a model" / "Up to 3 calls - source check and one correction"; the
stored prompt-12 result opens in the review.

### 9.4 Remaining limitations

- **No real answer to prompt 13 exists.** Whether the model fills `reading` faithfully, uses `forbid` and `exists`
  correctly, and how often the correction passes the guards, is unknown until the benchmark of §9.6.
- **Detection is not proof.** The deterministic checks compare words, quotes, values and structure. A wrong
  comparison with the right words, a second duty of a sentence that is missing, or a fact that is named well but
  means something else, pass them. The source check may find these; it can also be wrong or silent.
- **A dishonest reading.** The model can quote a condition and place it in the logic wrongly. The checks see that a
  place exists, not that it is the right one.
- **Debatable flags.** `boolean_for_object` also fires on text-faithful predicates (MBO § 6 Abs. 2 Satz 1, spec
  8.3.1), and `condition_not_grounded` on spec 1.3. The correction may return such a record unchanged; the flag stays
  for the reviewer.
- **Lexical checks are German and English.** Other languages get the quote checks only.
- **An invalid rule can stay invalid.** When the only correction offered is refused by the guards, the original
  remains with its findings and blocks acceptance until a person edits it.
- **One correction round.** A record whose correction is refused is not sent again.

### 9.5 Token and runtime impact

Estimates (3 characters per token; Bedrock measured about 10 % more input than this estimate on the prompt-12 runs).

| | Prompt 12 | Prompt 13 |
|---|---|---|
| System prompt per extraction request | about 0.5–1.5 k less (from the estimates below) | 8,530–8,630 (0.60 × the 2.0 prompt) |
| Estimated input, MBO § 6 / EU Art. 2, 10, 25 (1 request each) | 22,524 / 32,795 | 24,053 / 33,276 (+7 % / +1.5 %) |
| Output of the extraction | – | about +6 to +12 % (`reading`: 20–25 tokens per record), minus the shorter `exists` |
| Source-check request (budget 3) | – | 1,176 (system) + source + rules without metadata; about 10–15 k in, 1–2 k out |
| Correction request (budget 3) | whole answer again (run D: 37 k in, 11 k out, 67 s) | a patch: about 40–45 k in, 3–6 k out |
| A part with budget 3, MBO § 6 | 62.5 k in / 22.9 k out, 132 s (measured) | about 80 k in / 18 k out, 110–130 s (estimated) |

A one-call run costs about 5 % more than with prompt 12 and takes about 5 s longer per request (output dominates:
about 180 tokens per second). A three-call run costs about as much as the prompt-12 three-call run, because the
patch replaces the full second answer and pays for the source check. At $3 / $15 per million tokens: about $0.28
(one call) and $0.50 (three calls) for a selection of the size of MBO § 6.

### 9.6 Final paid benchmark (needs approval)

This was the plan. The benchmark was run on 2026-12-03; its results are in [§10](#10-final-benchmark-of-2026-12-03).
It ran on a frozen working tree (a hash manifest of 224 files, verified unchanged after the last call), not on a commit.

**Freeze first.** The benchmark runs on a committed state of prompt 13 and the checks; nothing is changed between
runs. The expected outcomes for the held-out document are written from its PDF before its first run.

**Documents and selections** (new uploads, so no stored rules are merged):

| | Document | Selection | Estimated input per run |
|---|---|---|---|
| A | Fictional specification | Clauses 1, 5–8, Annex A (as prompts 11 and 12) | about 31,700 (2 requests) |
| B | MBO | § 6 (as prompts 11 and 12) | about 24,100 |
| C | EU Machinery Regulation | Art. 2, 10, 25 (as prompts 11 and 12) | about 33,300 |
| U | Directive 2014/68/EU (held out: never used in a prompt, test or analysis) | Art. 1 (scope), Art. 4 (technical requirements), Art. 13 (classification) | about 24,700 |

**Runs.**

1. Rule JSON 3.0, `maxModelCalls: 3`, three repetitions of each selection (12 runs). The one-call result of each run
   is rebuilt offline from its stored first answer (as for run D, §8.5), so both budgets are compared on identical
   answers without paying twice.
2. Rule JSON 2.0, one run of each selection with its default settings (4 runs), for tokens, runtime, rule count and
   the manual audit of the same provisions.

**Measured per run:** the oracle cases of §8.3 (A: Annex B 16 and 2 probes; B: 13; C: 10) and about 10 new cases
for U; every rule compared with its source by hand and classified as in §8.2; findings by code; source-check claims
grounded, dropped and open; corrections requested, applied, refused and declined, each applied one judged against
the original; tokens, runtime and cost.

**Criteria for GO as the default**, each to hold in every repetition, not on average:

- no inverted prohibition and no unresolved or invented scope exclusion that is neither corrected nor flagged;
- oracle: A at least 15/16 and both probes, B at least 12/13, C at least 8/10, U at least 80 %;
- at most one rule per run that the manual audit finds wrong in meaning while it carries no finding and no question;
- no applied correction that the audit judges worse than the original;
- no lost part, at most one rejected candidate per run;
- U within the same bounds as A–C (no drop on the held-out document).

**Cost estimate:** 12 three-call runs at about 100 k input and 20 k output tokens each (A has two requests) come to
about 1.2 M input and 0.24 M output tokens, about $7.20; the four 2.0 runs about $1.80. Total about $9; proposed
ceiling $12. A second held-out document of another type (a German statute the pipeline has not seen) would add
about $1.60.

### 9.7 Recommendation

**GO** for the paid benchmark of §9.6 on this state, and for keeping 3.0 opt-in until its results are in.
(The benchmark has been run since: §10. This section is the recommendation as it stood before it.)

**NO-GO**, for now, for making 3.0 the default or removing 2.0: every claim about prompt 13, the source check and
the correction rests on synthetic cases, stored prompt-12 answers and fake replies. The offline results show that
22 of the 24 known failures are now named to the model with the passage that shows them, and that the known way of
"repairing" a rule by a vague fact is refused. They do not show that the model then writes the right rule.

## 10. Final benchmark of 2026-12-03

Prompt 13, workflow 2, `eu.anthropic.claude-sonnet-4-6`, all runs started in the browser. The plan of §9.6 was followed:
four selections, three repetitions of Rule JSON 3.0 with up to three calls, the one-call state of each run rebuilt
offline from its stored first answer, and one Rule JSON 2.0 run per selection. The expected outcomes of the held-out
document (19 cases, a checklist of 25 items) were written and hashed before its first extraction. No expected outcome
was changed, no scope exclusion removed and no generated rule edited. All answers, rule sets, audits and tools are
archived outside the repository.

§10.1 to §10.4 are measured with the frozen implementation. §10.5 was done afterwards and is not part of the measurement.

### 10.1 Cost and runtime

16 runs, 51 requests, 1,400,687 input and 375,254 output tokens: $9.83 at list price ($10.81 with 10 % added), under the
authorised ceiling of $12. A 3.0 run with up to three calls cost $0.50 to $0.82 and took 76 to 184 s. Its first call
alone cost $0.25 to $0.40, the same as the single 2.0 call for that selection ($0.24 to $0.42). The source check and the
correction about double the cost and the runtime.

### 10.2 Oracle (one call → up to three calls)

| Selection | Repetition 1 | Repetition 2 | Repetition 3 |
|---|---|---|---|
| A specification (16 cases, 2 probes) | 13 → 16, probes 2/2 | 16 → 16, probes 2/2 | 0 → 2, probes 0/2 (Clauses 1, 5–7 lost) |
| B MBO § 6 (13) | 4 → 8 | 0 → 13 (first answer unreadable) | 6 → 8, 2 wrong outcomes |
| C Machinery Regulation Art. 2, 10, 25 (10) | 9 → 9 | 2 → 8, 1 wrong outcome | 2 → 9, 1 wrong outcome |
| U held-out, Directive 2014/68/EU Art. 1, 4, 13 (19) | 10 → 13 (68 %), 5 wrong outcomes | 10 → 10 (53 %), 3 wrong | 10 → 10 (53 %), 9 undecided |

Held-out checklist (yes / partly / no of 25): 13/4/8, 13/6/6, 13/8/4 for 3.0; 1/1/23 for 2.0, whose answer was lost.

The oracle is not sufficient on its own: runs A1 and A2 pass 16/16 and still contain rules the audit found wrong,
outside the 16 cases.

### 10.3 Every rule against its source

| | Result |
|---|---|
| Silently wrong rules (wrong, no finding and no question) | A1 2, A2 2, B2 1, B3 1, C2 1, C3 1, U1 1, U2 2 and its scope, U3 1; none in A3, B1, C1 |
| Wrong and flagged (includes rules kept with invalid logic) | 1 to 3 per run in nine of twelve runs |
| Completeness | A3 lost four clauses; C1 and U1 have no scope at all (Art. 2 and Art. 1 missing); no 3.0 run holds the numbers of MBO § 6 Abs. 6 and 7, which 2.0 does |
| Inverted prohibitions | none found |
| Corrections | 103 applied: 45 improved a rule, 3 made a correct rule wrong (A1 `r-8.2.3`; A2 `r-6.2.1`, `r-8.2.3`), the rest neutral. The largest gains: the repair of an unreadable answer (B2, A3 part 2) and 17 unresolved scope exclusions turned into facts (C2, C3: 2/10 → 8/10 and 9/10) |
| Source check | 12 requests; 6 answers could not be read (defect D1), the other 6 gave 19 grounded findings. The held-out document had no usable source check in any repetition |
| Schema | every written rule set is schema-valid; rejected candidates: A1 1, U1 2 |
| Rule JSON 2.0 | specification: 35 rules, 5 wrong, four of them `machineCheckable: true`; MBO § 6: 14 rules, 2 wrong and reported, Abs. 6 and 7 with their numbers; Machinery Regulation: 35 sentence-level rules with one boolean each, the scope only as quoted text, none wrong; held-out: answer unreadable, 2 rules after two patch requests ($0.74) |
| Human Review, live | accept, reject with a reason, edit and save, counts, history and approved export work; stale decisions were not exercised live (they need a new paid extraction) |

### 10.4 Go criteria of §9.6

| Criterion | Measured |
|---|---|
| A at least 15/16 and both probes in every repetition | not met (A3: 2/16) |
| B at least 12/13 | not met (B1, B3: 8/13) |
| C at least 8/10 | met (9, 8, 9) |
| Held-out at least 80 % | not met (68 %, 53 %, 53 %) |
| No unflagged scope-exclusion error | not met (U1 and C1 without a scope, U2 with a wrong one) |
| At most one silently wrong rule per run | not met (A1, A2, U2) |
| No applied correction worse than the original | not met (3) |
| No lost part, at most one rejected candidate | not met (A3; U1 with 2 rejected) |

Defects behind these results:

| | Defect | Effect in the benchmark |
|---|---|---|
| D1 | the source-check answer was decoded from its first `{`; a quoted piece of logic before the answer made it unreadable | 6 of 12 source checks unused |
| D2 | the extraction answer was decoded from its first bracket: a number pair in the prose was read as "two rules" and the part reported complete (A3 part 1, 10,191 output tokens lost); of a draft and a revised answer the draft was read (A1, A2 part 2) | a lost part; 8 of 15 first answers began with prose |
| D3 | the correction follows findings that are false positives (`exception_not_in_logic` on "… erfüllt diese Anforderung nicht", `condition_not_grounded` on a condition of the neighbouring clause) | 3 correct rules made wrong |
| D4 | no check for "rule X is applicable" where "is met" is meant, for a derogation that replaces a rule whose condition excludes the case, or for a scope exclusion fact reused as a rule condition | silent errors in C2, C3, U1–U3 |
| D5 | `°C` was not a registered unit | a correct rule invalid in U1–U3 |
| D7 | a run without any scope is reported like any other | C1, U1 |

### 10.5 After the benchmark (not measured)

Fixed, with tests, and without a paid request:

- **Which object is the answer** (`model_output.parse_model_output(…, answer_object=True)`, used by Rule JSON 3.0 only).
  Only an object with a `rules` list is an answer; the last complete one of the reply is used; an object that starts a
  line, carries `"rules": [` and does not decode makes the reply unreadable, so the repair request is sent instead of
  going on with a fragment. `verification.parse` takes the last object with a `findings` list and applies the
  quotation-mark repair. Rule JSON 2.0 reads its answers as before.
- **`applicable_as_requirement`**: a requirement that another rule "is applicable". A potential issue for the reviewer;
  it is not sent to the correction.
- **`°C`** (and `℃`) is read as `Cel`.

The stored answers read again with these changes: A3 at one call has 33 rules instead of 0 and passes 10/16 and both
probes instead of 0/16; A1 and A2 use the revised answer of part 2 (oracle unchanged, the rejected candidate of A1 is
gone); all 12 source-check answers are readable, the six recovered ones with 24 grounded findings, none of which names
one of the silently wrong rules; the new check reports `r-25.1` in C2 and C3 and nothing else in the twelve runs; no
`unknown_unit` remains. B2 stays unreadable at one call: its answer has a real syntax error.

Open: an answer-format instruction in the prompt (D2, needs a new prompt version), the correction that follows a false
positive (D3), the two other missing checks (D4) and the missing scope (D7). Each needs a paid run to show its effect.

### 10.6 Recommendation

**Rule JSON 3.0 is not ready to replace Rule JSON 2.0 entirely.** Seven of eight criteria failed with the frozen
implementation, on documents the pipeline had seen and more clearly on the held-out one. The fixes of §10.5 remove the
lost part and the lost source checks on the same answers, but the held-out result, the silently wrong rules and the
corrections that made rules worse are not parsing defects.

The benchmark does not speak for 2.0 as the target either: it lost the whole held-out answer, wrote silent errors with
`machineCheckable: true` on the specification, has no operational scope and cannot be evaluated. The intended
architecture (only the historical 2.0 schema kept, no active 2.0 implementation) remains the right goal.

Next steps, in this order: (1) D3 and an answer-format instruction as prompt 14 / workflow 3; (2) the scope as a
required part of a run that selects a scope article (D7); (3) a repeat of this benchmark on the frozen new state, with a
second held-out document of another type; (4) removal of the active 2.0 implementation only after every criterion of
§9.6 holds in every repetition. Until then 3.0 stays opt-in and 2.0 stays in place.


## 11. Post-benchmark round 2 (2026-12-04)

**Not a measured result.** The measured results of the benchmark of 2026-12-03 (§10, and `REPORT.md` of its archive) are
unchanged. Everything here was implemented and checked without a paid request: unit tests with invented documents, and
the stored answers of the benchmark replayed through the current code. The benchmark documents and their expected
outcomes appear in no check or test.

### 11.1 What changed

| Area | Change |
|---|---|
| Answer format (D2) | Prompt 14: the extraction, repair, correction and source check each say that the whole reply is one JSON object, first character `{`, last `}`; the first line of the user message says it again. A reply that revises itself after its JSON without a complete revised answer is unreadable (`model_output._REVISION`); prose, number lists and broken objects stay unreadable |
| Source check reporting | Every part states `sourceCheck` (`performed`, `unreadable`, `not_sent`, `skipped`, `not_planned`); with three calls a part without a usable source check gets a notice, the run counts `failed` and `notPerformed` and is `completed_with_issues`; the frontend names the parts |
| Missing scope (D7) | `scope_missing` (invalid): an applicability provision among the extracted provisions that no scope cites. The part status names it, the export is refused, and the correction may answer it with a new scope (also for a part whose answer had no rules) |
| Incomplete and invented exclusions | `exclusions_incomplete`, `exclusion_not_stated` |
| Exclusion facts as conditions (D4) | `exclusion_fact_as_condition` |
| Never-applicable derogations (D4) | `derogation_never_applies`, `exception_never_applies`: invalid when the logic contradicts, potential when the labels of yes/no facts state opposite sides of one value |
| Negated sufficiency (D3) | "… genügt nicht", "erfüllt diese Anforderung nicht", "is not sufficient", "does not satisfy" in a reading is no missing exception; an exception whose condition is the negated requirement is invalid (`exception_negates_requirement`) |
| Correction safety (D3) | lexical findings count as confirmed only by a grounded source-check finding of a matching defect on the same record; unconfirmed subtractive findings are not sent, unconfirmed additive ones are marked and permit no removal; a correction that drops reading quotes instead of stating them is refused |
| Measuring conventions (MBO-type § 6 Abs. 6–7 patterns) | `source_value_missing` also for definitions (codes such as "Unterklassen 1.1" excluded); `convention_not_applied` when no requirement reads the convention |
| Omitted requirements | `list_item_not_in_logic`; coverage counts operative sentences without a modal verb (fused zu-infinitive, "…, so wird … eingestuft", classification as fact) as possibly normative (3.0 only) |

Prompt 14 is 26,146 characters, 61 % of the 2.0 prompt. The budget test was raised from 60 % to 61 % deliberately for
the answer-format, scope and derogation instructions. `WORKFLOW_VERSION` is 3.

### 11.2 The three corrections that made correct rules wrong

| Run, rule | What happened | Cause | Safeguard |
|---|---|---|---|
| A1 `r-8.2.3` | the correction removed the condition of the double barrier | `condition_not_grounded`, a word-pattern finding on a condition named in the neighbouring clause, sent as a problem that permits removal | an unconfirmed subtractive lexical finding is not sent; without it the removal is refused by the existing regression guard |
| A2 `r-6.2.1` | the correction added an exception "not applicable when not both handrails" | `exception_not_in_logic` counted "Ein nur auf einer Seite vorhandener Handlauf erfüllt diese Anforderung nicht" as an exception | negated sufficiency is no exception (no finding); the proposed exception is `exception_negates_requirement` (invalid), so the guard "introduces invalid logic" refuses it |
| A2 `r-8.2.3` | the correction added an exception releasing proofs without object reference | as above ("… ohne Objektbezug genügt nicht"), together with a `wrong_subject` source-check finding | the same invalid finding refuses the patch; the faithful original stays |

The safeguards are generic: none names a document, a rule or a wording of the benchmark.

### 11.3 Offline evidence on the archived benchmark

Kept in the archive under `postfix-2/` (tools, outputs, `README.md`); the measured files are not touched.

- **New findings on the measured rule sets** (`new-findings-on-measured-rule-sets.txt`): `scope_missing` for the
  specification run without scope (A3), the machinery run without scope (C1) and the held-out run without scope (U1);
  `exception_negates_requirement` for both A2 rules of §11.2; `derogation_never_applies` (labels) for U1 `r-4.2-abw`;
  `exclusion_fact_as_condition` and `exclusions_incomplete` (20 of 21 items) for U2; `convention_not_applied` for the
  conventions of B1 and B3; `source_value_missing` for the text-only convention of B2 (`ein Drittel`, `1,50 m`, `2 m`).
- **Stored corrections through the current guards** (`replay-3calls/corrections.md`; a real run would get a different
  correction request and may answer otherwise): the three corrections of §11.2 are no longer applied and the replayed
  rules equal the first answers. Five more corrections are now refused: three that only removed a quote from the
  reading without stating it ("Gleichung (1)", "innerhalb einer Modelltreppe"; logic unchanged), one that introduced
  `convention_not_applied` (B3 `d-6-6`) and one that introduced `list_item_not_in_logic` (C1 `r-10.7c`). The originals
  stay in each case. Three corrections are now applied that were refused at measurement; they answer source-check
  findings that only the answer reading of §10.5 made readable.
- **Oracle** (unchanged test oracle, `postfix-2/oracle-A*-runs-replay.txt`): A1 and A2 at three calls stay 16/16 and
  2/2. The oracle cases do not cover the rules of §11.2.

### 11.4 Limits

- Every check is a pattern or a satisfiability test over the logic, in German and English. An applicability provision
  without a recognisable heading or self-reference is not found; an exclusion list without excluding wording is not
  checked; label contradictions are found only for the forms "über/bis", "mehr als/höchstens" and the like.
- `exclusion_not_stated`, `list_item_not_in_logic` and `convention_not_applied` are potential issues: they ask a person.
- The effect of prompt 14 on what a model writes is not measured. The correction policy changes which problems a real
  correction request names; the replay can show only what the guards do with the stored answers.

### 11.5 Next

A small targeted retest of the remaining failures instead of all 16 runs, and one genuinely unseen document reserved for
the independent check afterwards: [rule-json-3-retest-plan.md](rule-json-3-retest-plan.md). Rule JSON 2.0 stays in place
until that plan's criteria hold.

## 12. Targeted benchmark of 2026-12-04 (measured)

Four browser runs with prompt 14, workflow 3 and three calls. The implementation was frozen. The selections were larger
than in [rule-json-3-retest-plan.md](rule-json-3-retest-plan.md) and contain its targeted selections:
- the complete fictional specification;
- MBO §§ 1, 2, 6, 33–35;
- EU 2023/1230 Art. 1–3, 10, 21, 25;
- EU 2014/68 Art. 1, 2, 4, 13, 14.

The four runs cost $6.02 at list price for 235 rules.

**Results**
- Every part was readable.
- The source check ran in every part.
- Silent wrong rules: at most 3 % per run.
- Oracles: the specification scored 16/16 (as in the benchmark). The held-out directive scored 15/19 (benchmark at
  most 13).
- Corrections raised the specification from 10/16 to 16/16 and the directive from 6/19 to 15/19.

**Defects that remain open**
- **Harmful corrections.**
  - The lexical modality table reads "nur zulässig, wenn" as a permission.
  - A correction may move a rule to an unrelated new subject entity.
- **Scopes are not shown in Rule Review.** Their exclusions cannot be reviewed; all 17 exclusions of the machinery
  regulation stayed `UNRESOLVED` without a notice in the browser.
- **An unreachable derogation was not detected.**

**Verdict:** NO-GO for 3.0 as the only representation until these three are fixed and verified offline. Results,
audit and decisions are archived outside Git, in `test-runs/2026-12-04-targeted-benchmark/REPORT.md`.

**Test guard**
`backend/tests/conftest.py` now removes all AWS credential and profile variables and blocks botocore's
`Endpoint._send` in every test, so no automated test can reach the live Bedrock API, even with a valid key in the
shell. `tests/llm/test_no_live_bedrock.py` checks both.

## 13. Final fixes after the targeted benchmark (2026-12-04, not measured)

The defects of §12 were fixed without a paid request, and the stored answers of the four runs were replayed. The
measured results of §12 are unchanged. The replay results are reported separately, in the archive's
`REPLAY-AFTER-FIXES.md`.

**Correction safety** (`rule_json/fidelity.py`, `llm/extraction/correction.py`)
- Restrictive permission wording carries must or must_not, never may. Examples: "nur zulässig/gestattet/erlaubt,
  wenn" and "permitted/allowed only if".
- A correction that changes the modality to one the quoted modal words cannot carry is rejected, even when a problem
  names the modality.
- A correction may move a rule to another subject only if that subject is reachable from the rule set as it was:
  - an object type declared before the correction, or a subtype of one;
  - the items of a declared relation;
  - a subtype of a scope's subject;
  - the type whose facts the rule already read.
- An invented type (for example "device or assembly") is rejected.

**Scope Human Review**
- Backend (`rule_reviews.py`, `rule_json/review.py`): scopes are review items keyed `scope:<id>`, in the same event
  table as rules.
  - A decision is bound to the scope's dependency hash (the scope without its text, plus the facts and entities it
    reads), and it goes stale when that hash changes.
  - `id` and `governs` cannot be edited.
  - Accepting a scope with unresolved exclusions requires a reason.
  - The review state lists every scope with its findings, its unresolved exclusions and the rules it governs.
  - The approved export is refused while a scope that governs an accepted rule is not accepted, was rejected or went
    stale. It records the decision on every exported scope.
  - Found in the browser check and fixed: the export's own `scope_missing` guard no longer blocks for a provision
    whose scope governs a part of the document that holds no exported rule.
- Frontend: scopes are the first items of the review queue, with their own view:
  - governs and subject;
  - the condition;
  - every exclusion with its source, unresolved ones marked;
  - sources;
  - the governed rules, as links;
  - findings.

  The Rule Review page also has:
  - a banner for scopes that are not accepted and for unresolved exclusions;
  - a reason form when accepting a scope with unresolved exclusions;
  - on each rule, the scopes that govern it, with their state;
  - an export note naming the blocking scopes.

**Validator** (`rule_json/units.py`, `rule_json/completeness.py`)
- `°` and `º` are degrees.
- `derogation_never_applies` (potential issue) also comes from the derogation's own wording, for example "nicht höher
  als 110 °C" against a target that applies only above 110 °C.
- `clause_not_in_logic` (potential issue): a further clause after ";" in a sentence cited by a requirement or
  derogation that has a modal verb, and that no citing record holds. Review notes do not count as holding it.

**Annexes** (`llm/chunking/selection.py`, `llm/extraction/request_context.py`)
- The provision picker offers top-level annexes of article- and §-based documents. Clause-based standards already
  offered theirs.
- A cited annex that is not selected is supporting context, never a target. A selected annex is a target and is not
  given again as context.
- An annex too long for the context budget is given as an outline (headings and opening words, no sentences, own
  reserve of 6,000 tokens). Rules that depend on its content stay `unresolved`.
- German law now resolves its own annex citations: "Anlage 2", "Anhang 3 Nummer 4.1", and "des Anhangs" when the act
  has exactly one annex. "Anlage" without a number is a word, not a citation. Standards keep their parser's resolved
  cross-references.

**Replay** (stored answers, unchanged oracles)

| Run | Before | After |
|---|---|---|
| A | 16/16 + 2/2 | unchanged |
| B | 6/13 | 8/13 |
| C | 2/10 | unchanged, 0 wrong decisive |
| U | 15/19 | 14/19 |

- In B, both harmful corrections are rejected.
- In U, the four cases the harmful subject correction had decided (three wrong, one right by accident) are now
  `UNKNOWN_APPLICABILITY`; only U17 is wrong.
- New findings: U `derogation_never_applies` and B `clause_not_in_logic`; no false clause finding in A, C or U.

**Tests** (`tests/rule_json_v3/test_v3_final_fixes.py`, `test_v3_review.py`, `frontend/src/demo/scopeReview.test.tsx`)
- All fixtures are invented: a kiosk, a garden house, weather stations, jetties, ramps.
- Backend: 1,714 passed, including PostgreSQL. Frontend: 545 passed. Ruff, the TypeScript check and the build pass.
  The Bedrock test guard stays on.

**Limits**
- The guards make corrections safer, not complete.
- A scope with unresolved exclusions can be accepted with a reason. The rules it governs then stay "applicability
  unknown" for the excluded cases, and a person decides those cases.
- Outlines do not give the content of long annexes.
- The final independent check is prepared in [rule-json-3-retest-plan.md §7](rule-json-3-retest-plan.md) and not
  run.

## 14. False positives and review classification (2026-12-04, not measured)

On the targeted benchmark (§12), many "Potential issues" were not defects. Some were lexical findings that the logic
already held. Others were judgements, assumptions, or references to content outside the selection. Their causes were
fixed without a paid request; no warning was hidden and no check was weakened. The stored answers were replayed, and
the measured results of §12 are unchanged. The replay is reported separately, in the archive's
`REPLAY-FALSE-POSITIVES.md`.

**Causes fixed**

- **`condition_not_in_logic`.** It counted quoted "conditions" that the logic holds elsewhere: a quantifier, bounds, a
  period, an event, the wording of the duty, the subject, a derogation's reference, or each branch of an `or`. Rules for
  this are in [rule-json-3.md §3](rule-json-3.md#3-validation). A conditional clause, a number the logic lacks, or a
  class it does not name is still counted.
- **`quote_not_in_source`.** The PDF's middle dot U+0387 and modal quotes of two passages joined by ";" caused false
  findings.
- **`unknown_sentence`.** A sentence reference that names its own element was flagged.
- **`part_without_whole`.** It is now flagged only when the wording ties the part to its whole, or when the part has
  several kinds of whole.
- **Wording checks.**
  - `min`/`max` over the collection now satisfy the quantifier check.
  - "ausreichend lang / belüftet / …" is a degree, not an alternative.
- **Values.**
  - One finding per missing value.
  - Numbers of cited provisions ("Nummern 2.10, 2.11") are no values.

**Classification** (`rule_json/classification.py`, [rule-json-3.md §5](rule-json-3.md#5-review))

- **Classes.** Every rule and scope is in one of four classes: No issues detected, Potential issues, Requires human
  judgement, Invalid.
- **Concerns.** Each reason carries what it means:
  - a possible defect;
  - a judgement;
  - an assumption of the model;
  - missing context;
  - a provision that was not selected;
  - external data.
- **What decides the class.** Neither the review decision nor the model's confidence changes the class. Human review
  stays mandatory in every class.
- **Analytics.** The extraction's `flagged` count is the number of rules with potential issues; `counts.classes` gives
  all four classes.

**Context**

- Definitions, applicability and incoming exceptions now take the budget before cited provisions (see
  [bedrock-rule-extraction.md](bedrock-rule-extraction.md), "Context of a chunk").
- Cited provisions use what is left, as outlines when they are too long.
- After the merge, open wording links to the rules another part extracted from the referenced provision.

**Replay** (stored answers, unchanged oracles)

| | Before | After |
|---|---|---|
| Rules with potential issues (235 rules, A/B/C/U) | 104 | 48 |
| Rules requiring human judgement | 42 | 60 |
| Rules with no issues detected | 84 | 122 |
| Invalid rules | 5 | 5 |
| `potential_issue` + `source_mismatch` findings | 164 | 65 |

- **Genuine defects.** Every genuine defect of §12 is still found:
  - the missing conditions;
  - the misquotes;
  - the duplicate definitions;
  - the unintegrated alternative;
  - the missing source values;
  - the scope whose exclusions are all text.
- **Rule sets.** Two rules gained a missing clause through a correction the guard now accepts. One rule lost a
  judgement condition, which stays in its `unresolved` require. Two trivial corrections were not taken.

**Tests**

- `tests/rule_json_v3/test_v3_false_positives.py`: 38 tests on an invented stair ordinance. Each fixed false positive
  has a twin that must still be found.
- Three older context tests now state the framing-first order.
- Results:
  - Backend: 1,752 passed.
  - Frontend: 546 passed.
  - Ruff, tsc and the build pass.
- The browser check also found that a rule with both a potential issue and a judgement note was counted in both groups.
  Fixed: the groups follow the class.

## 15. Final independent extraction: ArbStättV (2026-12-04, measured)

One run of the complete ordinance (§§ 1–9 and the Anhang) with the frozen code of §13–§14 and the German annex parser
fix ([parsing](parsing.md), "German-law annexes").

**Run**
- 8 groups, 24 calls, 482.7 s.
- $4.91 including the surcharge.
- 245 records and 5 scopes.
- Every part was readable and source-checked.
- The full report is archived outside the repository with the run.

**Classes**

| Class | Rules | Share |
|---|---|---|
| No issues detected | 139 | 56.7 % |
| Potential issues | 61 | 24.9 % |
| Requires human judgement | 41 | 16.7 % |
| Invalid | 4 | 1.6 % |

**Result: the criteria of [retest plan §7](rule-json-3-retest-plan.md) do not hold, so Rule JSON 2.0 is not removed.**

**Criterion 3, corrections.** 6 of 70 applied corrections made a faithful rule wrong:
- "entsprechend / in Abhängigkeit von …" was moved into `when`, which turns a requirement into an applicability gate;
- `known(…)` was used as a condition, so missing data gives Not Applicable;
- a condition carried from the previous sentence was removed on an `invented_condition` claim.

**Criterion 5, silent wrong rules.** In a sample of 40 "No issues detected" rules, 4 are wrong (10 %):
- a dropped condition;
- the `known()` gate;
- the unconditional duty after a correction;
- a subject that is too broad.

**Criterion 4, in substance: scopes.** § 1 is cited, every exclusion is logic, and `scope_missing` is 0. But:
- "für … gelten nur § 5 und Anhang Nummer 1.3" cannot be expressed: a scope governs one part and has no allow-list.
  The model wrote `governs: doc/par-1`, so the restrictions reach no rule outside § 1.
- The German scope checks do not know "gelten nur" / "nur … anzuwenden" (`EXCLUDING`). They report real restrictions
  as `exclusion_not_stated`.
- `exclusions_incomplete` checks every scope that cites § 1 against the one exclusion list of § 1 Abs. 5.
- The Bergbau scope (§ 1 Abs. 6) is inverted. It governs the whole document with `when: in a mining company`, which
  makes 92 requirements Not Applicable for every ordinary workplace. No finding names this.
- The Anhang 6 scope restricts only `arbeitsplatz`, so the rules about devices and software stay unrestricted.

These scope errors decide 8 of the 20 frozen oracle cases wrongly. Without the inverted scope, 17 of 20 are correct.

**What held**
- The approved export is blocked while a governing scope is not accepted, and a rule whose definition is not accepted
  is also blocked.
- Cross-references inside the document resolve: Nummer 2.3, § 3 Absatz 1, Anhang Nummer 1.3 and 6.
- The shared vocabulary works across parts.

**Noise in Potential issues.** 45 of 61 rules (74 %) carry no real defect. The causes:
- `boolean_for_object` matches entity names as substrings of fact names;
- `unknown_sentence` rejects a sentence of the Absatz's trailing text when the rule cites the Absatz;
- `condition_not_in_logic` is raised on a list sentence that several items share;
- correct double negations are reported;
- anaphora ("Sie", "diese Bereiche") is read as an invented condition.

**Coverage.** 139 of 145 normative units are cited and 1 is reported. 5 are silent omissions:
- § 2 Abs. 2, 9, 10 and 11;
- Anhang 4.1(4), which Docling merged into the text after 4.1(3).

ArbStättV now counts as a seen document.

## 16. Stabilization of 2026-12-04 (offline, not measured)

After the ArbStättV run of §15 the pipeline was checked layer by layer, and every defect was fixed in the layer that
causes it. No request was sent to a model. The evidence is of three kinds, which must not be mixed:

- **Replay**: the stored answers of all 27 archived Rule JSON 3.0 runs (1022 rules; prompts 10–14) read again by the
  code before the stabilization and by the final code. A replay shows what the checks, the correction guards and the
  merge now do with answers a model once gave. It cannot show what a model answers to prompt 15.
- **Handwritten diagnostic**: the archived ArbStättV rules with the five scopes of § 1 rewritten by hand in the new
  form. It shows that the format and the checks can carry the right scopes, not that a model writes them.
- **Live**: the measured results of §10, §12 and §15. Nothing was added to them.

### 16.1 Corpus

Eleven documents were run through the parser and the input builder: ArbStättV, MBO, BDSG, Regulation (EU) 2023/1230,
Directives 2006/42/EC, 2014/30/EU and 2014/68/EU, the fictional specification, and three user-supplied fictional
standards. Directive 2014/35/EU is not available locally. Published standards that are present locally were not
processed: they need authorization. Archived extractions exist for five of the eleven (ArbStättV, MBO, 2023/1230,
2014/68/EU, the fictional specification); for the others only parser and input can be judged.

### 16.2 Causes and fixes by layer

| Layer | Cause | Fix | Regression test |
|---|---|---|---|
| Hygiene | A heading block Docling emits after the body of its page | moved by geometry (`restore_page_top_headings`); since 2026-12-09 also when Docling labels the heading plain text, if the line is nothing but a structural marker ("ANHANG I"): the essential requirements of Directive 2014/30/EU had landed in its signature block | [parsing](parsing.md) tests, invented (`test_source_identity_structure.py`) |
| Hygiene | "(4)" of a new Absatz inside the text of the one before (ArbStättV Anhang 4.1) | embedded marker that continues the open numbering is cut | same |
| EU recognizer | "KAPITEL 1" in arabic, "Artikel 26 Umsetzung" with inline title, "Geschehen zu", quoted text of amended acts, headings that carry their own numbering (PED Annex III modules), "ANHANG VIII" labelled as page header, image-only figures | recognised; a picture is typed `picture` with `PICTURE_CONTENT_NOT_READ` | same |
| Scope model | "for X only § 5 and Annex 1.3 apply" could not be written: a scope governed one part and had no allow-list | `governs` may list parts; `except`; `for` (the class a restriction is about); a declared relation lets a scope reach rules about a related object | `test_v3_scopes.py` (49) |
| Scope checks | "gelten nur" was unknown; every scope was checked against the one exclusion list; an inverted scope was named by nothing | `scope_governs_own_provision`, `scope_allow_list_missing`, `scope_condition_without_class`, `scope_without_rules` for unreached requirements; exclusion lists per scope | same |
| Correction | A correction could move a clause into `when`, gate on `known(…)`, or drop a condition carried from the sentence before | `correction.regression` and `condition_regression` (§4 of [rule-json-3.md](rule-json-3.md)); a refused correction keeps the original and its findings | `test_v3_correction_safety.py` (19) |
| Findings | `boolean_for_object` matched a shared five-letter prefix | an object is named by its own word (inflection, compound) | `test_v3_stabilization_findings.py` (24), each with a counterpart that must still be found |
| Findings | `unknown_sentence` for a sentence in the trailing text of the cited Absatz | a sentence belongs to its element and every element around it | same |
| Findings | `condition_not_in_logic` on a list sentence several rules share; on a result clause, an emphasis, "nach Möglichkeit"; when the condition is an exception or an implication | wording units per cited item; those forms are no missing condition | same |
| Findings | correct double negations reported; anaphora read as an invented condition | absence words and restrictive wording; conditions of earlier sentences of the same provision are grounded | same |
| Findings (missed) | "dürfen nur …, wenn" written as a permission; a restricting relative clause dropped from the subject | `modality_wording`, `condition_not_in_logic` (`_subject_clause`) | same |
| Coverage (missed) | uncited sentences of a definitions provision ("Einrichten ist …", "… umfasst …") carry no normative verb and were not reported | every uncited sentence of a definitions provision is reported; one a rule cites as its definition is explained | same |
| Input builder | a narrow selection got no definition of a term that only its heading names | defined terms are matched against headings too | same |
| Completeness | a selection without the applicability provision produced rules without a scope, and nothing said so | `applicability_not_selected`: in the status, the review and the export | `test_v3_scopes.py` |
| Export | the refusal for scopes that govern no accepted rule said "no scope cites it"; requirements a scope cannot reach were exported without a note | `scope_unreached` names the scopes; `_generation.review.scopeUnreached` names the rules | `test_v3_post_benchmark.py` |

### 16.3 Replay of the archive (pre-stabilization code → final code)

| | Before | After |
|---|---|---|
| Rules classed "potential issues", 27 runs | 216 | 172 |
| Rules classed "no issues detected" | 551 | 579 |
| Rules classed "requires human judgement" | 207 | 221 |
| Rules classed "invalid" | 48 | 50 |
| ArbStättV: potential issues / no issues / judgement / invalid | 61 / 139 / 41 / 4 | 20 / 167 / 52 / 6 |
| ArbStättV: corrections applied | 70 | 54 |

- The six corrections of §15 that made a faithful rule wrong are no longer applied. Two of the refused corrections had
  repaired an invalid rule by dropping a condition its provision states: those two rules now stay invalid and visible,
  which is why "invalid" rises.
- The 61 flagged ArbStättV rules had been audited at 74 % without a real defect. The 20 that remain were read once by
  the author of the fixes and look mostly real; that is no independent audit.
- New findings on the same answers: the form of four scopes of § 1, among them the inverted mining scope; three
  permissions that the wording states as restricted duties; one dropped relative clause in ArbStättV and one in MBO;
  nine uncited sentences of definitions provisions (five in ArbStättV § 2 Abs. 2, 9, 10 and 11, four in an MBO
  selection); requirements a scope cannot reach (`scope_without_rules` 5 → 18).
- Frozen oracles: every archived run gives the same result with the code before and after, so nothing regressed.
  ArbStättV stays at 12 of 20, because its eight wrong cases come from the scopes of the stored answers, which only a
  new extraction can change. With the hand-written scopes the same oracle gives 18 of 20 (one wrong, one undecided).

### 16.4 What is not known

- Whether a model writes `except`, `for` and the relations under prompt 15. No extraction with prompt 15 has been paid
  for. This is the one question no offline check answers.
- Extraction quality on BDSG, 2006/42/EC, 2014/30/EU and the fictional DIN documents: there is no answer to replay.
- Deterministic checks do not see a dropped conjunct, a yes/no fact that hides an assessment, or a wrong value check
  with the right words.

**Recommendation.** Rule JSON 2.0 stays. One complete ArbStättV extraction with prompt 15 against the frozen oracle and
the criteria of the [retest plan](rule-json-3-retest-plan.md) decides whether it can go; it needs approval because it
is paid (the run of §15 cost $4.91).

## 17. Conservative correction policy and final offline verification (2026-12-04/05)

The ArbStättV extraction with prompt 15 (paid, 2026-12-04, $4.86) was measured against the frozen oracle: 9 of 20
correct. Two of the wrong cases (W11, W13) were made wrong by the correction round: it moved a requirement to a
sibling subject. The policy below ends the cycle of adding guards for each such case. No further request was sent to a
model; everything in this section is a replay of stored answers.

### 17.1 Policy

The correction round still asks a model once per part, but its answer is no longer applied by default.

| Outcome | When | Effect |
|---|---|---|
| `applied` (technical repair) | what the record states is unchanged once the documentary fields (`src`, `reading`, `text`, `title`, `review`) are set aside and units are written canonically; the primary sources stay the same, or are dropped only for a source-repair problem | the corrected record replaces the original, with a note naming what was repaired and what it did not resolve |
| `applied` (replacement) | the original failed the schema, so there is no rule to preserve; or a `scope_missing` is answered by a new scope | the valid correction is taken, marked "Written anew" for the reviewer |
| `suggested` | anything else that is valid: a change of subject or actor, scope or applicability, modality, conditions, exceptions or derogations, values, thresholds or formulas, relations, requirements; additive changes included | the original stays byte for byte, with its findings; the correction is kept in `_generation.correctionSuggestions` with what it changes, the problems it would resolve and the declarations it needs |
| `rejected` | schema-invalid (with the schema's reasons, no longer "not returned"), a new problem, part of the requirement lost, a documentary-only rewrite that would make a semantic finding disappear, or a sibling subject without a finding that names the subject | the original stays with its findings |

The review shows a suggestion on its rule or scope ("Correction suggestion (not applied)"); "Edit with suggestion"
opens the existing editor with it, and the edit declares the facts and entities the suggestion needs. A suggestion is
applied only by a person's edit, through the same validation as any edit.

### 17.2 Defects fixed

| Defect | Fix | Test |
|---|---|---|
| Correction moved a requirement to a sibling subject (W11, W13) | subject change only with a finding that names the subject; never to a sibling | `test_v3_final_fixes.py` |
| Schema-invalid correction counted as "not returned" | `rejected` with reasons | `test_v3_conservative_correction.py` |
| False positives: "dürfen keine", "insbesondere", "je nach", "Nähe", compounds, "bei jeder Witterung", a citation date, a limit held by a `date` literal, conditions inside `for`/`except` | patterns and held keys in `fidelity.py`; scope list items include `for`, `governs`, `except` | same, each with a counterpart that is still found |
| Missing temporal applicability ("bis zum 31. Dezember 2020") not reported | `temporal_condition_missing` | same |
| Scope Review did not render selective applicability | "Selective applicability: where an exclusion below holds, only … apply"; allow-list missing and a `for` without condition ("restricts nothing") shown | `scopeReview.test.tsx` |
| An uncertain scope could be accepted silently | accepting a scope with an open finding or an unresolved exclusion or condition needs a reason; the export names `openFindings` and `unresolvedCondition` per scope; an accepted but invalid scope blocks the export | `test_v3_conservative_correction.py` |
| Export refused valid rules that read a fact through a relation (`fact_of_other_entity`) | the export closure carries the relation and collection facts a rule reads through | same |
| A rule that no scope governs was not said so on the rule | "No scope of this rule set governs this rule" on the rule page | `scopeReview.test.tsx` |

### 17.3 Replay (28 archived runs, final code)

- Every applied correction is a technical repair (31) or the replacement of a schema-rejected original (8). No
  semantic correction is applied automatically.
- ArbStättV prompt 15: 72 records sent back; 2 technical repairs applied, 30 suggestions, 30 rejected, 9 declined,
  1 not returned (absent from the reply). Classes: no issues 132, requires judgement 66, potential issues 33,
  invalid 11 (baseline replay 153 / 67 / 17 / 5). The invalid rules are originals whose correction is now a
  suggestion; they cannot be accepted or exported until a person edits them.
- Frozen oracle (unchanged, sha256 checked): measured 9/20; replay with the code before 9/20; final 11/20 with one
  wrong case (W17) and eight undecided. W11 and W13 are correct again. With § 8.1 removed and the § 1 scopes written by
  hand, 15/20.

### 17.4 Silent errors, measured

All 132 rules classed "no issues detected" in the final ArbStättV replay were read against their source sentences
(`silent-all.txt` in the archive):

- **1 of 132 (0.8 %) states something wrong or incomplete without any finding**: r-4.2-abs3-s1 omits "Pausenräume, die
  als Bereitschaftsräume genutzt werden". With one borderline case (r-6.5-abs4 omits "Bildschirmgeräte"), 2 of 132
  (1.5 %). Both are omissions by the model.
- **Applicability gap (W17, model limitation)**: 12 rules of Anhang 6 are about objects (Bildschirm, Software, …) that
  the scope of § 1 Abs. 5 (subject `arbeitsplatz`) cannot reach, because the model declared no relation. This is not
  silent: the scope carries `scope_without_rules`, its acceptance needs a reason, the export records the open finding,
  and each rule says that no scope governs it.

### 17.5 Export

With the offline review API on the final ArbStättV replay (`export-offline.json` in the archive): all 11 invalid rules
are refused (422); the five scopes with open findings are refused without a reason and accepted with one; the export
is blocked by the one rule with an unresolved target (r-8.1-s1, the expired transition of § 8.1) until it is rejected;
after that it holds 230 rules and 6 scopes, only valid ones (schema errors 0, invalid logic 0), and names the open
findings of every accepted scope. The same was checked in the browser on a copy of the job.

### 17.6 Implementation defects and model limitations

Fixed (reproducible, deterministic): the items of §17.2. Open, by the model: omissions inside a rule (§17.4), relations
a scope needs to reach other objects (W17), the allow-list form of "gelten nur" (written by none of the stored answers),
and the expired transition of § 8.1. These are visible in the review or block the export; they are why every rule stays
a draft until a person reviews it.
