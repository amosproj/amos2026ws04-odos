"""Regressions from the browser runs of prompt 10 on three document types (a technical standard, a German statute and
an EU regulation), each an extraction of selected provisions: coverage and offline reprocessing of a selection, wording
kept `unresolved` as a value, unconditional alternatives, derogations limited by nothing, sentences several rules share,
terms defined twice, lists replaced by one fact, conditions written as duties, "genügen" as "to comply", facts of the
object a part belongs to, restatements folded into the requirement they repeat, and entities no part declared.

Every fixture is fictional and written for these tests."""

from __future__ import annotations

import copy

from odos.llm.extraction.request_context import plan_chunks
from odos.llm.extraction.replay import reprocess
from odos.llm.chunking.selection import sample_groups
from odos.rule_json import semantics
from odos.llm.extraction.runner import extract_document
from odos.rule_json.validate import coverage, validate
from odos.llm.extraction.vocabulary import Part, consolidate, merge
from rule_json_v3.test_v3_extraction import Fake, stable
from rule_json_v3.test_v3_run_audit import WIDTH, Sink, req, ruleset


def node(element, kind, text=None, children=(), **extra):
    return {"id": element, "type": kind, **({"text": text} if text else {}), "children": list(children), **extra}


LAW = {"schemaVersion": "2.0", "id": "lagerordnung", "title": "Fiktive Lagerordnung", "documentType": "de_legislation",
       "legalSystem": "de", "language": "de", "structure": [
           node("doc/par-1", "section", number="1", title="Geltung", children=[
               node("doc/par-1/abs-1", "subsection", "Diese Ordnung gilt für Lagerhallen."),
               node("doc/par-1/abs-2", "subsection", "Sie gilt nicht für", [
                   node("doc/par-1/abs-2/nr-1", "number", "Zelte,"), node("doc/par-1/abs-2/nr-2", "number", "Container,"),
                   node("doc/par-1/abs-2/nr-3", "number", "Silos,"), node("doc/par-1/abs-2/nr-4", "number", "Kühlhäuser.")])]),
           node("doc/par-2", "section", number="2", title="Regale", children=[
               node("doc/par-2/abs-1", "subsection", "Regale müssen mindestens 2 m von der Wand entfernt und dürfen höchstens 6 m hoch sein."),
               node("doc/par-2/abs-2", "subsection", "Vordächer bleiben bei der Bemessung außer Betracht, wenn sie nicht mehr als 1,50 m vortreten."),
               node("doc/par-2/abs-3", "subsection", "Rampen bleiben bei der Bemessung außer Betracht, wenn sie", [
                   node("doc/par-2/abs-3/nr-1", "number", "eine Breite von nicht mehr als 3 m haben und"),
                   node("doc/par-2/abs-3/nr-2", "number", "mindestens 5 m von der Grenze entfernt bleiben.")]),
               node("doc/par-2/abs-4", "subsection", "Wenn die Halle höher als 10 m ist, muss der Gang mindestens 4 m breit sein."),
               node("doc/par-2/abs-5", "subsection", "Mit der Anzeige muss der Betreiber bestätigen, dass die Halle den Anforderungen dieser Ordnung genügt."),
               node("doc/par-2/abs-6", "subsection", "Der Halle muss der Plan beiliegen oder alternativ ein Verweis auf ihn angebracht sein.")]),
           node("doc/par-3", "section", number="3", title="Tore", children=[
               node("doc/par-3/abs-1", "subsection", "Tore müssen mindestens 3 m breit sein.")])]}

ENTITIES = {"halle": {"label": "Halle"}, "regal": {"label": "Regal"}, "rampe": {"label": "Rampe"}}
FACTS = {"halle.hoehe": {"label": "Höhe", "type": "quantity", "unit": "m"}, "halle.gangbreite": {"label": "Gangbreite", "type": "quantity", "unit": "m"},
         "halle.ausgenommen": {"label": "ausgenommen", "type": "boolean"}, "halle.art": {"label": "Art", "type": "text"},
         "regal.hoehe": {"label": "Höhe", "type": "quantity", "unit": "m"}, "regal.wandabstand": {"label": "Wandabstand", "type": "quantity", "unit": "m"},
         "rampe.breite": {"label": "Breite", "type": "quantity", "unit": "m"}, "rampe.grenzabstand": {"label": "Grenzabstand", "type": "quantity", "unit": "m"},
         "rampe.vortreten": {"label": "Vortreten", "type": "quantity", "unit": "m"}}


def law_rules(rules, scopes=()):
    return {"schemaVersion": "3.0", "document": {"id": "lagerordnung", "language": "de"}, "entities": ENTITIES, "facts": FACTS,
            "scopes": list(scopes), "rules": rules}


def cmp(op, fact, value, unit="m"):
    return {"op": op, "args": [{"fact": fact}, {"value": value, "unit": unit}]}


def codes(rs, legal=LAW, **kwargs):
    out: dict = {}
    for f in validate(rs, legal, **kwargs).findings:
        out.setdefault(f.get("rule"), set()).add(f["code"])
    return out


HEIGHT = req("r-2-1-hoehe", "regal", cmp("<=", "regal.hoehe", 6), "doc/par-2/abs-1")
DISTANCE = req("r-2-1-abstand", "regal", cmp(">=", "regal.wandabstand", 2), "doc/par-2/abs-1")


# ── a run of selected provisions ──────────────────────────────────────────────────────────────────────────────────────
def test_a_run_of_selected_provisions_reports_uncited_text_of_them_only_and_is_replayed_offline():
    scoped, _ = plan_chunks(LAW, None)
    groups = sample_groups(scoped, {}, {}, 1, selected_ids=["doc/par-1", "doc/par-2"])[0]
    answer = {"entities": {"regal": ENTITIES["regal"]}, "facts": {k: FACTS[k] for k in ("regal.hoehe", "regal.wandabstand")},
              "rules": [HEIGHT, DISTANCE]}
    result = extract_document(LAW, client=Fake({"doc/par-1": answer}), planned_chunks=groups)
    cov = result.generation["coverage"]
    uncited = {e["id"] for e in cov["uncitedNormative"]}
    assert cov["scope"] == ["doc/par-1", "doc/par-2"]
    assert "doc/par-2/abs-4" in uncited and not any(u.startswith("doc/par-3") for u in uncited)  # § 3 was not asked for
    assert result.generation["extractionStatus"]["parts"][0]["uncitedNormative"] == len(uncited)
    # the stored rule set is validated for the same provisions (the review state reads it without the run's arguments)
    stored = validate(result.to_json_dict(), LAW).findings
    assert not any(f["code"] == "uncited_normative" and f["element"].startswith("doc/par-3") for f in stored)
    assert any(f["code"] == "uncited_normative" and f["element"].startswith("doc/par-3") for f in validate(result.ruleset(), LAW).findings)

    report = {**result.report, "selection": {"articleIds": ["doc/par-1", "doc/par-2"], "sampleArticles": [{"id": "doc/par-1"}, {"id": "doc/par-2"}]}}
    again = reprocess(copy.deepcopy(report), LAW, result.generation)
    assert stable(again) == stable(result) and again.generation["coverage"]["scope"] == cov["scope"]
    assert again.generation["selection"]["articleIds"] == ["doc/par-1", "doc/par-2"]


# ── logic ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_wording_kept_unresolved_may_stand_for_a_value_and_is_left_to_a_person():
    rule = req("r-1", "treppe", {"op": "<=", "args": [{"unresolved": "Gesamthöhe der Anlage", "reason": "kein Merkmal benannt"},
                                                      {"value": 50, "unit": "m"}]}, "doc/c-5/p-1")
    found = validate(ruleset([rule]), None).findings
    assert not [f for f in found if f["category"] == "invalid_logic"]
    assert any(f["code"] == "unresolved" and f["category"] == "human_review" for f in found)


def test_an_alternative_may_hold_always_but_no_other_exception():
    always = {"when": True, "effect": "alternative", "require": {"fact": "treppe.bestand"}, "src": "doc/c-5/p-2"}
    assert "always_true" not in codes(ruleset([req("r-1", "treppe", WIDTH, "doc/c-5/p-1", exceptions=[always])]), None).get("r-1", set())
    never = {"when": True, "effect": "not_applicable", "src": "doc/c-5/p-2"}
    assert "always_true" in codes(ruleset([req("r-1", "treppe", WIDTH, "doc/c-5/p-1", exceptions=[never])]), None)["r-1"]


def test_a_derogation_limited_by_nothing_is_flagged_also_when_its_condition_is_literally_true():
    def derogation(**extra):
        return {"id": "d-1", "type": "derogation", "target": {"rule": "r-1"}, "effect": "not_applicable", "src": ["doc/c-6/p-1"], "text": "Satz.", **extra}
    base = req("r-1", "treppe", WIDTH, "doc/c-5/p-1")
    assert "unconditional_derogation" in codes(ruleset([base, derogation(when=True)]), None)["d-1"]
    assert "unconditional_derogation" not in codes(ruleset([base, derogation(subject="treppe")]), None).get("d-1", set())
    assert "unconditional_derogation" not in codes(ruleset([base, derogation(when={"fact": "treppe.bestand"})]), None).get("d-1", set())


def test_a_term_defined_twice_is_flagged_on_the_second_definition():
    def definition(rule_id, src):
        return {"id": rule_id, "type": "definition", "defines": "treppe", "means": {"fact": "treppe.bestand"}, "src": [src], "text": "Satz."}
    found = codes(ruleset([definition("def-1", "doc/c-3/p-1"), definition("def-2", "doc/c-3/p-2")]), None)
    assert "defined_twice" in found["def-2"] and "defined_twice" not in found.get("def-1", set())


def test_a_fact_of_the_object_a_part_belongs_to_is_readable_and_left_to_a_person():
    part = codes(ruleset([req("r-1", "stufe", WIDTH, "doc/c-5/p-1")]), None)["r-1"]  # treppe.stufen: a stufe is part of a treppe
    assert "fact_of_whole" in part and "fact_of_other_entity" not in part
    assert "fact_of_other_entity" in codes(ruleset([req("r-1", "zugang", WIDTH, "doc/c-5/p-1")]), None)["r-1"]


def test_a_quantifier_matters_only_where_the_requirement_checks_a_value():
    proof = req("r-1", "treppe", {"evidence": "Erklärung für sämtliche Rechtsakte", "id": "erklaerung"}, "doc/c-5/p-1",
                when={"fact": "treppe.bestand"}, text="Für sämtliche Rechtsakte ist eine Erklärung auszustellen.")
    assert "quantifier_not_expressed" not in codes(ruleset([proof]), None).get("r-1", set())
    value = req("r-1", "treppe", WIDTH, "doc/c-5/p-1", text="Jede Stufe muss 1000 mm breit sein.")
    assert "quantifier_not_expressed" in codes(ruleset([value]), None)["r-1"]


# ── logic against the wording ─────────────────────────────────────────────────────────────────────────────────────────
def test_rules_that_share_a_sentence_each_hold_their_part_of_its_values():
    assert "source_value_missing" not in {c for found in codes(law_rules([HEIGHT, DISTANCE])).values() for c in found}
    assert "source_value_missing" in codes(law_rules([HEIGHT]))["r-2-1-hoehe"]  # nobody holds the 2 m


def test_a_list_replaced_by_one_fact_is_flagged_for_scopes_and_rules_unless_it_is_unresolved():
    items = [f"doc/par-1/abs-2/nr-{n}" for n in range(1, 5)]

    def scope(unless):
        return {"id": "s-1", "governs": "document", "subject": "halle", "unless": unless, "src": ["doc/par-1/abs-1", *items], "text": "Satz."}
    collapsed = [f for f in validate(law_rules([], [scope([{"fact": "halle.ausgenommen"}])]), LAW).findings if f["code"] == "list_not_in_logic"]
    assert collapsed and collapsed[0]["path"] == "/scopes/0" and collapsed[0]["rule"] is None
    each = [{"op": "==", "args": [{"fact": "halle.art"}, kind]} for kind in ("Zelt", "Container", "Silo", "Kühlhaus")]
    kept = [{"op": "==", "args": [{"fact": "halle.art"}, "Zelt"]}, {"unresolved": "Container, Silos, Kühlhäuser", "reason": "nicht zugeordnet"}]
    for unless in (each, kept, [{"op": "in", "args": [{"fact": "halle.art"}, ["Zelt", "Container", "Silo", "Kühlhaus"]]}]):
        assert not [f for f in validate(law_rules([], [scope(unless)]), LAW).findings if f["code"] == "list_not_in_logic"]
    rule = req("r-1", "halle", {"fact": "halle.ausgenommen"}, items[0], exceptions=[
        {"when": {"fact": "halle.ausgenommen"}, "effect": "not_applicable", "src": items}])
    assert [f["path"] for f in validate(law_rules([rule]), LAW).findings if f["code"] == "list_not_in_logic"] == ["/exceptions/0"]


def test_a_value_the_wording_states_as_a_condition_is_not_a_duty():
    canopy = req("r-2-2", "rampe", cmp("<=", "rampe.vortreten", 1.5), "doc/par-2/abs-2")
    listed = {**req("r-2-3", "rampe", {"op": "and", "args": [cmp("<=", "rampe.breite", 3), cmp(">=", "rampe.grenzabstand", 5)]}),
              "src": ["doc/par-2/abs-3", "doc/par-2/abs-3/nr-1", "doc/par-2/abs-3/nr-2"]}
    aisle = req("r-2-4", "halle", cmp(">=", "halle.gangbreite", 4), "doc/par-2/abs-4", when=cmp(">", "halle.hoehe", 10))
    found = codes(law_rules([canopy, listed, aisle]))
    assert "condition_as_requirement" in found["r-2-2"] and "condition_as_requirement" in found["r-2-3"]
    assert "condition_as_requirement" not in found.get("r-2-4", set())  # condition in `when`, duty in the main clause
    permitted = {**canopy, "modality": "may", "require": {"judgement": "bleibt außer Betracht"}, "when": canopy["require"]}
    assert "condition_as_requirement" not in codes(law_rules([permitted])).get("r-2-2", set())
    merged = req("r-2-4", "halle", {"op": "and", "args": [cmp(">", "halle.hoehe", 10), cmp(">=", "halle.gangbreite", 4)]}, "doc/par-2/abs-4")
    message = next(f["message"] for f in validate(law_rules([merged]), LAW).findings if f["code"] == "condition_as_requirement")
    assert "'10 m'" in message and "'4 m'" not in message


def test_to_comply_and_alternatives_inside_the_requirement_are_no_separate_alternative():
    for rule, text, expected in (
            ({"type": "requirement", "require": {"evidence": "Bestätigung", "id": "b"}},
             "Mit der Anzeige muss der Betreiber bestätigen, dass die Halle den Anforderungen dieser Ordnung genügt.", []),
            ({"type": "requirement", "require": {"evidence": "Bestätigung", "id": "b"}}, "Es genügt eine Tiefe von 3 m.", ["alternative_not_integrated"]),
            ({"type": "requirement", "require": {"op": "or", "args": [{"evidence": "Plan", "id": "p"}, {"evidence": "Verweis", "id": "v"}]}},
             "Der Halle muss der Plan beiliegen oder alternativ ein Verweis auf ihn angebracht sein.", []),
            ({"type": "requirement", "require": {"evidence": "Plan", "id": "p"}},
             "Der Halle muss der Plan beiliegen oder alternativ ein Verweis auf ihn angebracht sein.", ["alternative_not_integrated"])):
        sink = Sink()
        semantics.alternative_wording(sink, rule, text, "de")
        assert sink.codes == expected, text


def test_a_table_of_symbols_is_declared_when_the_labels_of_the_facts_carry_the_symbols():
    legal = {"id": "d", "language": "de", "documentType": "technical_standard", "structure": [
        node("doc/c-3", "clause", children=[{"id": "doc/c-3/tab-1", "type": "table", "children": [], "rows": [
            ["Symbol", "Bedeutung", "Einheit"], ["H_G", "Höhe der Umwehrung, muss gemessen werden", "mm"], ["w", "Breite des Laufs", "mm"]]}])]}
    facts = {"treppe.hoehe": {"label": "Höhe H_G", "type": "quantity", "unit": "mm"}, "treppe.breite": {"label": "lichte Laufbreite w", "type": "quantity", "unit": "mm"}}
    reasons = {e["id"]: e["reason"] for e in coverage({"rules": [], "facts": facts}, legal)["uncitedExplained"]}
    assert reasons.get("doc/c-3/tab-1") == "declared"
    lower = {"treppe.hoehe": {"label": "Höhe h_g", "type": "quantity", "unit": "mm"}}  # another symbol: symbols keep their case
    assert "doc/c-3/tab-1" not in {e["id"] for e in coverage({"rules": [], "facts": lower}, legal)["uncitedExplained"]}


def test_text_a_rule_cites_as_completing_it_is_not_reported_as_uncited():
    rule = {**HEIGHT, "src": ["doc/par-2/abs-1", {"element": "doc/par-2/abs-4", "role": "reference"}]}
    cov = coverage(law_rules([rule]), LAW)
    assert ("doc/par-2/abs-4", "referenced") in {(e["id"], e["reason"]) for e in cov["uncitedExplained"]}
    context = {**HEIGHT, "src": ["doc/par-2/abs-1", {"element": "doc/par-2/abs-4", "role": "context"}]}
    assert "doc/par-2/abs-4" in {e["id"] for e in coverage(law_rules([context]), LAW)["uncitedNormative"]}  # context is not a citation


# ── merging ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def restating(**extra):
    return {**req("r-a.1", "treppe", WIDTH, "doc/annex-a/p-1", references=[{"citation": "5.1", "element": "doc/c-5/p-1"}]), **extra}


def test_a_rule_that_only_restates_the_requirement_it_cites_is_folded_into_it_with_its_sources():
    rs = ruleset([req("r-5.1", "treppe", WIDTH, "doc/c-5/p-1"), restating()])
    rules, folded = consolidate(copy.deepcopy(rs["rules"]), rs["entities"], rs["facts"])
    assert [r["id"] for r in rules] == ["r-5.1"] and rules[0]["require"] == WIDTH
    assert rules[0]["src"] == ["doc/c-5/p-1", "doc/annex-a/p-1"] and "r-a.1" in rules[0]["review"]["notes"][0]
    assert folded == [{"rule": "r-5.1", "restatement": "r-a.1", "sources": ["doc/annex-a/p-1"], "candidate": rs["rules"][1]}]
    assert not validate({**rs, "rules": rules}, None).by_category().get("invalid_logic")


def test_a_rule_another_part_wrote_again_from_the_same_wording_is_folded_into_the_one_with_the_exception():
    exception = {"when": {"fact": "treppe.bestand"}, "effect": "not_applicable", "src": "doc/c-5/p-2"}
    again = {**req("r-a.5.1", "treppe", WIDTH, "doc/c-5/p-1"), "src": ["doc/c-5/p-1", {"element": "doc/annex-a/p-1", "role": "reference"}]}
    rs = ruleset([req("r-5.1", "treppe", WIDTH, "doc/c-5/p-1", exceptions=[exception]), again])
    rules, folded = consolidate(copy.deepcopy(rs["rules"]), rs["entities"], rs["facts"])
    assert [r["id"] for r in rules] == ["r-5.1"] and folded[0]["restatement"] == "r-a.5.1" and rules[0]["exceptions"] == [exception]
    assert rules[0]["src"] == ["doc/c-5/p-1", {"element": "doc/annex-a/p-1", "role": "reference"}]
    twins = ruleset([req("r-b", "treppe", WIDTH, "doc/c-5/p-1"), req("r-a", "treppe", WIDTH, "doc/c-5/p-1")])
    rules, folded = consolidate(copy.deepcopy(twins["rules"]), twins["entities"], twins["facts"])
    assert [r["id"] for r in rules] == ["r-a"] and folded[0]["restatement"] == "r-b"  # exact twins: the earlier ID stays


def test_another_rules_outcome_may_be_read_from_the_other_end_of_a_relation_and_is_left_to_a_person():
    facts = {"zugang.treppe": {"label": "Treppe", "type": "relation", "items": "treppe"}}
    access = req("r-1", "zugang", {"fact": "zugang.wartung"}, "doc/c-4/p-1")
    stair = req("r-2", "treppe", WIDTH, "doc/c-5/p-1", when={"rule": "r-1", "is": "met", "for": "zugang.treppe"})
    found = codes(ruleset([access, stair], facts), None)["r-2"]
    assert "rule_of_whole" in found and not {"rule_ref_subject", "fact_of_other_entity"} & found
    unrelated = req("r-2", "stufe", {"fact": "stufe.steigung"}, "doc/c-5/p-1", when={"rule": "r-1", "is": "met", "for": "zugang.treppe"})
    assert {"rule_ref_subject", "fact_of_other_entity"} & codes(ruleset([access, unrelated], facts), None)["r-2"]


def test_a_restatement_that_differs_or_is_needed_stays_a_rule_of_its_own():
    original = req("r-5.1", "treppe", WIDTH, "doc/c-5/p-1")
    exception = {"when": {"fact": "treppe.bestand"}, "effect": "not_applicable", "src": "doc/annex-a/p-2"}
    for other, extra in ((restating(subject="zugang"), []),                                    # about another object
                         (restating(exceptions=[exception]), []),                              # adds an exception
                         (restating(when={"fact": "treppe.bestand"}), []),                     # holds under another condition
                         (restating(review={"ambiguities": [{"about": "term", "text": "?"}]}), []),  # carries a question
                         (restating(modality="should"), []),                                   # another modality
                         (restating(), [req("r-9", "treppe", {"rule": "r-a.1", "is": "met"}, "doc/c-9/p-1")]),  # another rule needs it
                         (req("r-a.1", "treppe", WIDTH, "doc/annex-a/p-1"), [])):              # does not cite the original
        rs = ruleset([original, other, *extra])
        rules, folded = consolidate(copy.deepcopy(rs["rules"]), rs["entities"], rs["facts"])
        assert folded == [] and rules == rs["rules"], other


def test_an_entity_the_answers_use_but_never_declare_is_declared_by_the_system_and_reported():
    facts = {"gitter.oeffnungen": {"label": "Öffnungen", "type": "collection", "items": "oeffnung"},
             "oeffnung.weite": {"label": "Weite", "type": "quantity", "unit": "mm"}}
    rule = req("r-1", "gitter", {"op": "all", "over": "gitter.oeffnungen", "as": "$o",
                                 "args": [{"op": "<=", "args": [{"fact": "$o.weite"}, {"value": 120, "unit": "mm"}]}]}, "doc/c-7/p-1")
    merged = merge([Part("doc/c-7", 0, {"gitter": {"label": "Gitter"}}, facts, [], [rule])])
    assert merged.implied == ["oeffnung"] and merged.entities["oeffnung"] == {"label": "oeffnung"} and merged.entities["gitter"] == {"label": "Gitter"}
    rs = {"schemaVersion": "3.0", "document": {"id": "d"}, "entities": merged.entities, "facts": merged.facts, "rules": merged.rules}
    assert not validate(rs, None).by_category().get("invalid_logic")


# ── the retests with prompt 11 ────────────────────────────────────────────────────────────────────────────────────────
def test_a_duty_whose_requirement_is_a_constant_checks_nothing_and_is_invalid_but_a_permission_may_hold_always():
    duty = {**req("r-1", "treppe", WIDTH, "doc/c-5/p-1"), "require": True}
    found = validate(ruleset([duty]), None).findings
    assert [(f["category"], f["path"]) for f in found if f["code"] == "constant_requirement"] == [("invalid_logic", "/require")]
    forbidden = {**duty, "modality": "must_not"}
    assert "constant_requirement" in codes(ruleset([forbidden]), None)["r-1"]
    permission = {**duty, "modality": "may", "when": {"fact": "treppe.bestand"}}
    assert "constant_requirement" not in codes(ruleset([permission]), None).get("r-1", set())
    kept = {**duty, "require": {"unresolved": "Abstandsflächen sind freizuhalten", "reason": "kein Merkmal benannt"}}
    assert "constant_requirement" not in codes(ruleset([kept]), None).get("r-1", set())
    # another way to meet the rule that is always met makes the whole rule a constant
    always = {"when": True, "effect": "alternative", "require": True, "src": "doc/c-5/p-2"}
    found = validate(ruleset([req("r-1", "treppe", WIDTH, "doc/c-5/p-1", exceptions=[always])]), None).findings
    assert [f["path"] for f in found if f["code"] == "constant_requirement"] == ["/exceptions/0/require"]


def test_a_membership_test_against_an_empty_list_is_a_constant():
    empty = req("r-1", "treppe", WIDTH, "doc/c-5/p-1", when={"op": "in", "args": [{"fact": "treppe.handlaeufe"}, []]})
    assert "constant" in codes(ruleset([empty]), None)["r-1"]
    listed = req("r-1", "treppe", WIDTH, "doc/c-5/p-1", when={"op": "in", "args": [{"fact": "treppe.handlaeufe"}, [1, 2]]})
    assert "constant" not in codes(ruleset([listed]), None).get("r-1", set())
    scope = {"id": "doc/c-1/p-1", "governs": "document", "subject": "treppe", "text": "Gilt für Treppen.", "src": ["doc/c-1/p-1"],
             "unless": [{"op": "in", "args": [{"fact": "treppe.handlaeufe"}, []]}]}
    assert any(f["code"] == "constant" and f["path"].startswith("/scopes/0") for f in validate(ruleset([], scopes=[scope]), None).findings)


def test_a_fraction_the_wording_names_is_in_the_logic_when_it_is_written_as_a_division():
    facts = {"treppe.podestbreite": {"label": "Podestbreite", "type": "quantity", "unit": "mm"}}
    def rule(share):
        return req("r-1", "treppe", {"op": "<=", "args": [{"fact": "treppe.podestbreite"}, share]}, "doc/c-5/p-1",
                   text="Das Podest darf höchstens ein Drittel der Breite der Treppe einnehmen.")
    third = {"op": "/", "args": [{"fact": "treppe.breite"}, 3]}
    assert "description_only" not in codes(ruleset([rule(third)], facts), None).get("r-1", set())
    assert "description_only" not in codes(ruleset([rule({"op": "*", "args": [{"op": "/", "args": [1, 3]}, {"fact": "treppe.breite"}]})], facts), None).get("r-1", set())
    assert "description_only" in codes(ruleset([rule({"op": "/", "args": [{"fact": "treppe.breite"}, 2]})], facts), None)["r-1"]


def test_a_value_that_suffices_in_one_case_of_the_requirement_is_no_separate_alternative():
    text = "Die Tiefe beträgt 4 m; in Gewerbegebieten genügen 2 m."
    by_case = {"op": ">=", "args": [{"fact": "halle.gangbreite"}, {"cases": [{"when": {"op": "==", "args": [{"fact": "halle.art"}, "Gewerbe"]},
                                                                             "then": {"value": 2, "unit": "m"}}], "else": {"value": 4, "unit": "m"}}]}
    for require, expected in ((by_case, []), (cmp(">=", "halle.gangbreite", 4), ["alternative_not_integrated"])):
        sink = Sink()
        semantics.alternative_wording(sink, {"type": "requirement", "require": require}, text, "de")
        assert sink.codes == expected


def test_a_condition_that_opens_the_sentence_but_is_in_no_logic_is_flagged():
    duty = cmp(">=", "halle.gangbreite", 4)
    bare = req("r-2-4", "halle", duty, "doc/par-2/abs-4")
    assert "condition_not_in_logic" in codes(law_rules([bare]))["r-2-4"]
    for expressed in (req("r-2-4", "halle", duty, "doc/par-2/abs-4", when=cmp(">", "halle.hoehe", 10)),
                      req("r-2-4", "halle", {"op": "and", "args": [duty, {"unresolved": "höher als 10 m", "reason": "kein Merkmal"}]}, "doc/par-2/abs-4"),
                      req("r-2-4", "halle", duty, "doc/par-2/abs-4", review={"ambiguities": [{"about": "condition", "text": "Bezugshöhe unklar"}]})):
        assert "condition_not_in_logic" not in codes(law_rules([expressed])).get("r-2-4", set())
    # the rule's own sentence opens with the condition, the cited one states it in the middle
    own = req("r-3-1", "halle", duty, "doc/par-3/abs-1", text="Wenn die Halle beheizt ist, muss der Gang 4 m breit sein.")
    assert "condition_not_in_logic" in codes(law_rules([own]))["r-3-1"]
    assert "condition_not_in_logic" not in codes(law_rules([req("r-3-1", "halle", duty, "doc/par-3/abs-1")])).get("r-3-1", set())


def test_a_stated_number_is_that_number_and_only_a_fraction_named_in_words_may_be_rounded():
    def rule(limit, text="Die Breite muss mindestens 1000 mm betragen."):
        return req("r-1", "treppe", {"op": ">=", "args": [{"fact": "treppe.breite"}, limit]}, "doc/c-5/p-1", text=text)
    assert "description_only" not in codes(ruleset([rule({"value": 1000, "unit": "mm"})]), None).get("r-1", set())
    assert "description_only" in codes(ruleset([rule({"value": 1004, "unit": "mm"})]), None)["r-1"]  # an edit of 0.4 % is no rounding
    assert "description_only" not in codes(ruleset([rule({"value": 1, "unit": "m"})]), None).get("r-1", set())  # the same quantity
    share = "Das Podest darf höchstens ein Drittel der Breite einnehmen."
    facts = {"treppe.podestanteil": {"label": "Podestanteil", "type": "number"}}
    third = req("r-1", "treppe", {"op": "<=", "args": [{"fact": "treppe.podestanteil"}, 0.333]}, "doc/c-5/p-1", text=share)
    assert "description_only" not in codes(ruleset([third], facts), None).get("r-1", set())
