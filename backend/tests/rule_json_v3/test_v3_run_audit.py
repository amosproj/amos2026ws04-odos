"""Regressions from the audit of the first full-document 3.0 extraction (prompt 9, fictional specification): names with
umlauts, misleading schema messages, the derogation exception schema, single-operand groups, scopes stated in context,
the definitions-first vocabulary, names of one term from several parts, the semantic review checks, the coverage
reasons, the status of rejected and invalid rules, offline reprocessing in another part order and the review state."""

from __future__ import annotations

import copy
import json

from odos import rule_reviews as rv
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.llm.extraction.replay import reprocess
from odos.rule_json import model, schemas, semantics
from odos.llm.extraction import answer_names
from odos.llm.extraction.runner import extract_document, finalize
from odos.rule_json.validate import coverage, validate
from odos.llm.extraction.vocabulary import Part, merge
from rule_json_v3.test_v3_extraction import CHUNKS, LEGAL, SPEC, Fake, answers_by_part, stable
from rule_json_v3.test_v3_review import Storage

P = "doc/c-8/c-8_1/c-8_1_2"


def req(rule_id="r-1", subject="fluegel", require=None, src=P, **extra):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": subject, "src": [src], "text": "Satz.",
            "require": require or {"op": "<=", "args": [{"fact": f"{subject}.schliesszeit"}, {"value": 4.5, "unit": "s"}]}, **extra}


# ── names ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_names_with_umlauts_become_ascii_and_every_reference_follows_while_labels_stay():
    data = {"entities": {"flügel": {"label": "Flügel"}, "tür": {"label": "Tür"}},
            "facts": {"flügel.schließzeit": {"label": "Schließzeit", "type": "quantity", "unit": "s"},
                      "tür.flügel": {"label": "Flügel", "type": "collection", "items": "flügel"}}}
    rules = [req(subject="flügel", require={"op": "<=", "args": [{"fact": "flügel.schließzeit"}, {"value": 4.5, "unit": "s"}]},
                 text="Der Flügel muss schließen.")]
    before = copy.deepcopy((data, rules))
    out, new_rules, report = answer_names.normalise(data, rules)
    assert set(out["entities"]) == {"fluegel", "tuer"} and set(out["facts"]) == {"fluegel.schliesszeit", "tuer.fluegel"}
    assert out["facts"]["tuer.fluegel"]["items"] == "fluegel" and out["entities"]["fluegel"]["label"] == "Flügel"
    assert new_rules[0]["subject"] == "fluegel" and new_rules[0]["require"]["args"][0] == {"fact": "fluegel.schliesszeit"}
    assert new_rules[0]["text"] == "Der Flügel muss schließen." and new_rules[0]["src"] == [P]
    assert {"kind": "entity", "from": "flügel", "to": "fluegel"} in report["renamed"] and report["collisions"] == []
    assert (data, rules) == before  # the model's answer is only read


def test_a_name_that_would_collide_is_kept_and_its_rule_rejected_with_a_plain_reason():
    data = {"entities": {"fluegel": {"label": "Flügel"}, "flügel": {"label": "Fensterflügel"}},
            "facts": {"flügel.schliesszeit": {"label": "Schließzeit", "type": "quantity", "unit": "s"}}}
    part, rejected, notes = finalize(data, [req(subject="flügel")], "doc/c-8", 0, {P})
    assert notes["identifierCollisions"] and part.rules == []
    reasons = " ".join(rejected[0]["reasons"])
    assert "ASCII snake_case" in reasons and "is not valid under any of the given schemas" not in reasons
    assert rejected[0]["candidate"]["subject"] == "flügel"  # the candidate as the model wrote it


# ── schema ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_single_operand_group_is_read_as_its_operand_and_left_to_the_reviewer():
    data = {"entities": {"fluegel": {"label": "Flügel"}}, "facts": {"fluegel.schliesszeit": {"label": "t", "type": "quantity", "unit": "s"},
                                                                    "fluegel.automatisch": {"label": "a", "type": "boolean"}}}
    rule = req(when={"op": "or", "args": [{"fact": "fluegel.automatisch"}]})
    part, rejected, notes = finalize(data, [rule], "doc/c-8", 0, {P})
    assert rejected == [] and part.rules[0]["when"] == {"fact": "fluegel.automatisch"} and notes["singleOperandGroups"] == ["r-1"]
    assert any(a["about"] == "condition" for a in part.rules[0]["review"]["ambiguities"])
    # an ID or citation of the group changes nothing of what it states; any other key does, and is not read silently
    part, rejected, _ = finalize(data, [req(when={"op": "or", "id": "c", "args": [{"op": "not", "args": [{"fact": "fluegel.automatisch"}]}]})],
                                 "doc/c-8", 0, {P})
    assert rejected == [] and part.rules[0]["when"] == {"op": "not", "args": [{"fact": "fluegel.automatisch"}], "id": "c"}
    _, rejected, _ = finalize(data, [req(when={"op": "or", "bounds": "[]", "args": [{"fact": "fluegel.automatisch"}]})], "doc/c-8", 0, {P})
    assert any("at least 2" in r for r in rejected[0]["reasons"])


def test_a_single_operand_group_that_only_adds_a_citation_keeps_the_rule_and_the_citation():
    data = {"entities": {"fluegel": {"label": "Flügel"}}, "facts": {"fluegel.schliesszeit": {"label": "t", "type": "quantity", "unit": "s"},
                                                                    "fluegel.automatisch": {"label": "a", "type": "boolean"},
                                                                    "fluegel.schwer": {"label": "s", "type": "boolean"}}}
    inner = {"op": "or", "args": [{"fact": "fluegel.automatisch"}, {"fact": "fluegel.schwer"}]}
    nested = req(when={"op": "or", "args": [{"fact": "fluegel.schwer"}, {"op": "and", "src": P, "args": [inner]}]})
    part, rejected, notes = finalize(data, [nested], "doc/c-8", 0, {P})
    assert rejected == [] and notes["singleOperandGroups"] == ["r-1"]
    assert part.rules[0]["when"]["args"][1] == {**inner, "src": P}  # read as its operand, which now carries the citation
    leaf = req(when={"op": "and", "src": P, "args": [{"fact": "fluegel.automatisch"}]})
    part, rejected, _ = finalize(data, [leaf], "doc/c-8", 0, {P})
    assert rejected == [] and part.rules[0]["when"] == {"fact": "fluegel.automatisch"}  # a bare fact carries no `src`


def test_a_count_without_a_condition_counts_every_item_and_keeps_the_rule():
    # what a correction of a live run wrote by analogy with `exists` (and lost for it): {"op": "count", "over": relation}
    data = {"entities": {"fluegel": {"label": "Flügel"}, "antrieb": {"label": "Antrieb"}},
            "facts": {"fluegel.antriebe": {"label": "Antriebe", "type": "collection", "items": "antrieb"},
                      "fluegel.automatisch": {"label": "a", "type": "boolean"}}}
    bare = req(when={"op": "<", "args": [{"op": "count", "over": "fluegel.antriebe"}, 1]}, require={"fact": "fluegel.automatisch"})
    part, rejected, _ = finalize(data, [bare], "doc/c-8", 0, {P})
    assert rejected == []
    assert part.rules[0]["when"]["args"][0] == {"op": "count", "over": "fluegel.antriebe", "as": "$item", "args": [True]}
    named = req(when={"op": "<", "args": [{"op": "count", "over": "fluegel.antriebe", "as": "$a"}, 1]}, require={"fact": "fluegel.automatisch"})
    part, rejected, _ = finalize(data, [named], "doc/c-8", 0, {P})  # the schema of the answer demands `as`, so a model writes it
    assert rejected == [] and part.rules[0]["when"]["args"][0] == {"op": "count", "over": "fluegel.antriebe", "as": "$a", "args": [True]}


def test_a_fact_declared_without_its_entity_is_rejected_and_the_rule_set_stays_valid():
    data = {"entities": {"fluegel": {"label": "Flügel"}},
            "facts": {"fluegel.automatisch": {"label": "a", "type": "boolean"}, "abschrift_verlangt": {"label": "Abschrift verlangt", "type": "boolean"}}}
    part, rejected, notes = finalize(data, [req(require={"fact": "fluegel.automatisch"})], "doc/c-8", 0, {P})
    assert rejected == [] and list(part.facts) == ["fluegel.automatisch"]
    assert notes["declarationsRejected"] == [{"kind": "facts", "name": "abschrift_verlangt"}]
    rule_set = {"schemaVersion": "3.0", "document": {"id": "demo"}, "entities": part.entities, "facts": part.facts, "rules": part.rules}
    assert list(schemas.rule_set_validator().iter_errors(rule_set)) == []


def test_a_derogation_may_have_cancelling_exceptions_and_every_requirement_exception_names_its_effect():
    valid = schemas.rule_validator()
    derogation = {"id": "d-1", "type": "derogation", "target": {"rule": "r-1"}, "effect": "not_applicable", "src": [P], "text": "Satz.",
                  "when": {"fact": "fluegel.automatisch"}, "exceptions": [{"when": {"fact": "fluegel.verriegelt"}, "text": "außer verriegelt"}]}
    assert list(valid.iter_errors(derogation)) == []
    assert list(valid.iter_errors({**derogation, "exceptions": [{"when": True, "effect": "replace", "require": True}]}))
    assert list(valid.iter_errors(req(exceptions=[{"when": {"fact": "fluegel.automatisch"}}])))  # effect missing


def test_a_scope_the_part_only_quotes_as_context_is_left_to_its_own_part():
    scope = {"id": "scope/doc", "governs": "document", "subject": "fluegel", "src": [{"element": "doc/c-1/txt-1", "role": "primary"}]}
    part, _, notes = finalize({"entities": {"fluegel": {"label": "Flügel"}}, "scopes": [scope]}, [], "doc/c-8", 0, {P})
    assert part.scopes == [] and notes["contextOnlyScopes"] == [scope]


# ── vocabulary ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_definitions_are_extracted_first_and_their_names_given_to_the_other_parts_without_extra_requests():
    answers = answers_by_part()
    answers["doc/c-3"] = {**answers["doc/c-3"], "entities": {"stair": SPEC["entities"]["stair"]},
                          "facts": {"stair.clear_width": SPEC["facts"]["stair.clear_width"]}}
    defined = ["stair", "stair.clear_width"]
    client = Fake(answers)
    result = extract_document(LEGAL, client=client, max_workers=4)
    assert [r["target"] for r in client.requests][0] == "doc/c-3" and len(client.requests) == len(CHUNKS)
    later = [r["system"].split("VOCABULARY", 1)[1] for r in client.requests[1:]]
    assert defined and all(name in text for text in later for name in defined)
    assert result.generation["workflow"]["strategy"] == "definitions_first"
    assert stable(result) == stable(extract_document(LEGAL, client=Fake(answers), max_workers=1))


def test_names_of_one_term_become_one_name_unless_their_declarations_disagree():
    first = Part("doc/c-5", 0, {"modelltreppe": {"label": "Modelltreppe", "is": "zugangsobjekt"}, "zugangsobjekt": {"label": "Zugangsobjekt"}}, {}, [], [])
    second = Part("doc/c-9", 1, {"model_stair": {"label": "Modelltreppe"}}, {}, [],
                  [req("r-9", "model_stair", {"op": "known", "args": [{"fact": "model_stair.breite"}]})])
    merged = merge([second, first])
    unified = merged.unified[0]
    assert set(unified["names"]) == {"modelltreppe", "model_stair"} and merged.conflicts == []  # a missing `is` is not a conflict
    assert merged.rules[0]["subject"] == unified["into"] and merged.entities[unified["into"]]["is"] == "zugangsobjekt"
    other = Part("doc/c-9", 1, {"model_stair": {"label": "Modelltreppe", "is": "geruest"}, "geruest": {"label": "Gerüst"}}, {}, [], [])
    assert merge([first, other]).unified == []  # another supertype: two meanings, reported, never merged


def test_supertypes_on_one_line_of_descent_are_one_term_and_the_more_specific_is_kept():
    """MBO benchmark 2026-12-09: § 2 declared "gebaude" a bauliche_anlage, § 61 "gebaude" an anlage, § 6 "gebaeude" a
    bauliche_anlage; a bauliche_anlage is an anlage. One term, not three declarations in conflict."""
    general = Part("doc/par-2", 0, {"gebaude": {"label": "Gebäude", "is": "bauliche_anlage"}, "anlage": {"label": "Anlage"},
                                    "bauliche_anlage": {"label": "Bauliche Anlage", "is": "anlage"}}, {}, [], [])
    exempt = Part("doc/par-61", 1, {"gebaude": {"label": "Gebäude", "is": "anlage"}},
                  {"gebaude.hoehe": {"label": "Höhe", "type": "quantity", "unit": "m"}}, [],
                  [req("r-61", "gebaude", {"op": "<=", "args": [{"fact": "gebaude.hoehe"}, {"value": 10, "unit": "m"}]})])
    distance = Part("doc/par-6", 2, {"gebaeude": {"label": "Gebäude", "is": "bauliche_anlage"}}, {}, [], [])
    merged = merge([exempt, distance, general])
    assert [(u["names"], u["into"]) for u in merged.unified if u["kind"] == "entity"] == [(["gebaeude", "gebaude"], "gebaeude")]
    assert merged.entities["gebaeude"]["is"] == "bauliche_anlage" and "gebaude" not in merged.entities
    assert merged.conflicts == [] and merged.rules[0]["subject"] == "gebaeude" and "gebaeude.hoehe" in merged.facts
    assert "ambiguities" not in merged.rules[0].get("review", {})  # no "declared differently" question for the reviewer
    siblings = Part("doc/par-9", 3, {"gebaeude": {"label": "Gebäude", "is": "fahrzeug"}, "fahrzeug": {"label": "Fahrzeug"}}, {}, [], [])
    assert not [u for u in merge([general, distance, siblings]).unified if u["kind"] == "entity"]  # another line: two meanings


# ── semantic review checks ────────────────────────────────────────────────────────────────────────────────────────────
def ruleset(rules, facts=None, scopes=()):
    return {"schemaVersion": "3.0", "document": {"id": "doc", "language": "de"}, "scopes": list(scopes),
            "entities": {"treppe": {"label": "Treppe"}, "stufe": {"label": "Stufe"}, "zugang": {"label": "Zugang"}},
            "facts": {"treppe.stufen": {"label": "Stufen", "type": "collection", "items": "stufe"},
                      "treppe.breite": {"label": "Breite", "type": "quantity", "unit": "mm"},
                      "treppe.bestand": {"label": "Bestand", "type": "boolean"},
                      "treppe.handlaeufe": {"label": "Anzahl Handläufe", "type": "integer"},
                      "stufe.steigung": {"label": "Steigung", "type": "quantity", "unit": "mm"},
                      "zugang.wartung": {"label": "Wartung", "type": "boolean"}, **(facts or {})},
            "rules": rules}


WIDTH = {"op": ">=", "args": [{"fact": "treppe.breite"}, {"value": 1000, "unit": "mm"}]}
EXISTING = {"when": {"fact": "treppe.bestand"}, "effect": "not_applicable", "src": "doc/c-5/p-2"}


def findings(rs):
    out: dict = {}
    for f in validate(rs, None, None).findings:
        if f["category"] == "potential_issue":
            out.setdefault(f.get("rule"), set()).add(f["code"])
    return out


def test_restated_annex_requirements_derogations_written_twice_and_unclear_counts_are_flagged():
    found = findings(ruleset([
        req("r-5.1", "treppe", WIDTH, "doc/c-5/p-1", exceptions=[EXISTING]),
        req("r-a.1", "treppe", WIDTH, "doc/annex-a/p-1", references=[{"citation": "5.1", "element": "doc/c-5/p-1", "relationship": "related_to"}]),
        {"id": "d-5.2", "type": "derogation", "target": {"rule": "r-5.1"}, "effect": "not_applicable", "src": ["doc/c-5/p-2"], "text": "Satz."},
        req("r-6", "treppe", {"op": "==", "args": [{"fact": "treppe.handlaeufe"}, 3]}, "doc/c-6/p-1",
            review={"ambiguities": [{"about": "cardinality", "text": "drei oder mindestens drei?"}]}),
    ]))
    assert "restates_rule" in found["r-a.1"] and "restates_rule" not in found.get("r-5.1", set())
    assert "exception_and_derogation" in found["r-5.1"] and "unconditional_derogation" in found["d-5.2"]
    assert "cardinality_fixed" in found["r-6"]


def test_quantifiers_parts_and_scopes_the_logic_does_not_carry_are_flagged():
    scope = {"id": "scope/doc", "governs": "document", "subject": "zugang", "when": {"fact": "zugang.wartung"}, "src": ["doc/c-1/p-1"]}
    rules = [req("r-5.1", "treppe", WIDTH, "doc/c-5/p-1", text="Die Treppe muss 1000 mm breit sein."),
             req("r-5.2", "stufe", {"op": "<=", "args": [{"fact": "stufe.steigung"}, {"value": 190, "unit": "mm"}]}, "doc/c-5/p-2",
                 text="Jede Stufe der Treppe darf höchstens 190 mm hoch sein."),
             req("r-5.3", "treppe", {"op": "<=", "args": [{"fact": "treppe.breite"}, {"value": 190, "unit": "mm"}]}, "doc/c-5/p-3",
                 text="Jede Stufe muss ein Profil haben."),
             req("r-5.4", "treppe", {"action": "Prüfprotokoll aufbewahren", "id": "aufbewahren"}, "doc/c-5/p-4",
                 text="Der Betreiber muss jedes Prüfprotokoll aufbewahren.")]
    found = findings(ruleset(rules, scopes=[scope, {**scope, "id": "scope/doc-2"}]))
    assert "part_without_whole" in found["r-5.2"] and "quantifier_not_expressed" not in found["r-5.2"]
    assert "quantifier_not_expressed" in found["r-5.3"] and "quantifier_not_expressed" not in found.get("r-5.4", set())
    assert {"scope_without_rules", "overlapping_scope"} <= found[None]
    related = findings(ruleset(rules, {"treppe.stufen": {"label": "Stufen", "type": "relation", "items": "stufe"}}))
    assert "part_without_whole" not in related.get("r-5.2", set())  # an association is not a part


class Sink:
    def __init__(self):
        self.codes = []

    def add(self, category, code, *_, **__):
        self.codes.append(code)


def test_wording_that_allows_another_proof_is_an_alternative_exception_unless_negated():
    for text, expected in (("Der Nachweis darf durch ein objektspezifisches Prüfergebnis erbracht und belegt werden.", ["alternative_not_integrated"]),
                           ("Ein Musterobjekt darf nicht als Nachweis für andere Objekte belegt werden.", []),
                           ("A test report may be shown instead.", [])):
        sink = Sink()
        semantics.alternative_wording(sink, {"type": "requirement"}, text, "de")
        assert sink.codes == expected, text
    sink = Sink()
    semantics.alternative_wording(sink, {"type": "requirement", "exceptions": [{"when": True, "effect": "alternative", "require": True}]},
                                  "Es genügt ein Prüfbericht.", "de")
    assert sink.codes == []


# ── coverage and status ───────────────────────────────────────────────────────────────────────────────────────────────
def test_uncited_text_is_explained_where_it_holds_no_requirement_and_text_only_a_rejected_rule_cites_is_named():
    reasons = {e["id"]: e["reason"] for e in coverage(SPEC, LEGAL)["uncitedExplained"]}
    assert reasons["doc/c-4/c-4_3/c-4_3_2"] == "possibility" and reasons["doc/c-2/c-2_1/tab-1"] == "reference_list"
    assert reasons["doc/c-3/c-3_4/tab-1"] == "declared"
    uncited = coverage(SPEC, LEGAL)["uncitedNormative"][0]["id"]
    rejected = [{"id": "r-x", "reasons": ["…"], "candidate": {"id": "r-x", "src": [uncited]}}]
    cov = coverage(SPEC, LEGAL, rejected=rejected)
    assert uncited in cov["citedOnlyByRejected"] and uncited not in {e["id"] for e in cov["uncitedNormative"]}
    report = validate({**SPEC, "_generation": {"rulesRejected": rejected}}, LEGAL, None)
    assert any(f["code"] == "cited_only_by_rejected" and f["element"] == uncited for f in report.findings)


def test_rejected_and_invalid_rules_show_in_the_status_of_their_part():
    answers = answers_by_part()
    answers["doc/c-5"] = copy.deepcopy(answers["doc/c-5"])
    answers["doc/c-5"]["rules"].append({"id": "r-bad", "type": "requirement", "modality": "must"})
    answers["doc/c-5"]["rules"].append(req("r-5.9", "nobody", {"op": "known", "args": [{"fact": "nobody.x"}]}, "doc/c-5/c-5_1/c-5_1_1"))
    result = extract_document(LEGAL, client=Fake(answers), max_workers=1)
    status = result.generation["extractionStatus"]
    part = next(p for p in status["parts"] if p["targetId"] == "doc/c-5")
    assert part["rulesRejected"] == 1 and part["rulesInvalid"] >= 1 and status["rejected"] == 1 and status["invalid"] >= 1
    assert result.generation["counts"]["rejected"] == 1 and [r["id"] for r in result.to_json_dict()["_generation"]["rulesRejected"]] == ["r-bad"]


# ── offline reprocessing and review ───────────────────────────────────────────────────────────────────────────────────
def test_stored_answers_are_replayed_to_their_own_part_in_any_order():
    result = extract_document(LEGAL, client=Fake(answers_by_part()), max_workers=1)
    report, generation = json.loads(json.dumps(result.report)), json.loads(json.dumps(result.generation))
    report["chunks"] = list(reversed(report["chunks"]))
    again = reprocess(report, copy.deepcopy(LEGAL), generation)
    assert again.generation["reprocessing"]["modelCalls"] == 0
    assert stable(again) == stable(result)


def test_the_review_state_lists_findings_that_belong_to_no_element(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    data = copy.deepcopy(SPEC)
    rule = next(r for r in data["rules"] if r["type"] == "requirement" and r.get("subject") == "stair")
    rule["review"] = {"ambiguities": [{"about": "cardinality", "text": "genau oder mindestens?"}]}
    rule["require"] = {"op": "==", "args": [{"op": "count", "args": [{"fact": "stair.steps"}]}, 3]}
    rule["src"] = [{"element": model.primary_elements(rule)[0], "role": "context"}]  # no primary source: no element
    data["_generation"] = {"generatedAt": "2026-12-03T10:00:00+00:00", "origin": "llm"}
    (tmp_path / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (tmp_path / LEGAL_JSON).write_text(json.dumps(LEGAL, ensure_ascii=False), encoding="utf-8")
    entry = rv.review_state("doc", tmp_path)["rules"][rule["id"]]
    finding = next(f for f in entry["findings"] if f["code"] == "cardinality_fixed")
    assert finding["category"] == "potential_issue" and finding["element"] is None


def test_an_exists_over_items_with_a_condition_keeps_the_condition():
    # live runs wrote "there is a left handrail that is continuous" as exists with `as` and `args`; it must not become "there is a handrail"
    data = {"entities": {"fluegel": {"label": "Flügel"}, "antrieb": {"label": "Antrieb"}},
            "facts": {"fluegel.antriebe": {"label": "Antriebe", "type": "collection", "items": "antrieb"},
                      "antrieb.links": {"label": "links", "type": "boolean"}, "fluegel.automatisch": {"label": "a", "type": "boolean"}}}
    some = req(when={"op": "exists", "over": "fluegel.antriebe", "as": "$a", "args": [{"fact": "$a.links"}]}, require={"fact": "fluegel.automatisch"})
    part, rejected, _ = finalize(data, [some], "doc/c-8", 0, {P})
    assert rejected == []
    assert part.rules[0]["when"] == {"op": ">=", "args": [{"op": "count", "over": "fluegel.antriebe", "as": "$a", "args": [{"fact": "$a.links"}]}, 1]}
