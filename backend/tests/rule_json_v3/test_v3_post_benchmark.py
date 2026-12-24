"""Defects the benchmark of 2026-12-03 showed, reproduced on an invented document (the fictional garden-house ordinance
`fixtures/gartenhaus.legal.json`). Each defect has a faithful and an incorrect rule set: the faithful one raises none of
the new findings, the incorrect one raises exactly the finding that names its defect. No benchmark document, rule or
expected outcome is used here; these are post-benchmark checks, not part of its measured results.

Covered: a missing scope (and the refused export), an incomplete exclusion list, an invented exclusion, an exclusion
fact reused as a condition, an exception that is the negated requirement, an exception and a derogation that can never
apply, a measuring convention without its values or never applied, an item of a list left out, an operative sentence
without a modal verb left out, and the correction guards against changing a faithful rule on an unconfirmed finding."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from odos.llm.extraction import correction
from odos.rule_json import review
from odos.llm.extraction.runner import extract_document
from odos.rule_json.validate import validate
from odos.llm.extraction.vocabulary import Part

from .test_v3_extraction import Fake

GH = json.loads((Path(__file__).parent / "fixtures" / "gartenhaus.legal.json").read_text(encoding="utf-8"))
NEW = {"scope_missing", "exclusions_incomplete", "exclusion_not_stated", "exclusion_fact_as_condition",
       "exception_negates_requirement", "exception_never_applies", "derogation_never_applies", "convention_not_applied",
       "list_item_not_in_logic", "source_value_missing", "uncited_normative"}

ENTITIES = {"gartenhaus": {"label": "Gartenhaus"}}
FACTS = {
    "gartenhaus.grundflaeche": {"label": "Grundfläche", "type": "quantity", "unit": "m2"},
    "gartenhaus.ist_gewaechshaus": {"label": "Gewächshaus", "type": "boolean"},
    "gartenhaus.auf_campingplatz": {"label": "auf einem Campingplatz", "type": "boolean"},
    "gartenhaus.fuer_tierhaltung": {"label": "für die Tierhaltung", "type": "boolean"},
    "gartenhaus.ist_holzhaus": {"label": "Holzhaus", "type": "boolean"},
    "gartenhaus.dachneigung": {"label": "Dachneigung", "type": "quantity", "unit": "deg"},
    "gartenhaus.hat_regenrinne": {"label": "Regenrinne vorhanden", "type": "boolean"},
    "gartenhaus.dach_begruent": {"label": "begrüntes Dach", "type": "boolean"},
    "gartenhaus.abstand_wand": {"label": "Abstand der Wand zur Grundstücksgrenze", "type": "quantity", "unit": "m"},
    "gartenhaus.dachueberstand": {"label": "Dachüberstand", "type": "quantity", "unit": "m"},
    "gartenhaus.abstand_bemessen": {"label": "bemessener Abstand zur Grundstücksgrenze", "type": "quantity", "unit": "m"},
    "gartenhaus.tuer_breite": {"label": "lichte Breite der Tür", "type": "quantity", "unit": "m"},
    "gartenhaus.hat_fenster": {"label": "Fenster vorhanden", "type": "boolean"},
    "gartenhaus.hat_rauchmelder": {"label": "Rauchmelder vorhanden", "type": "boolean"},
    "gartenhaus.anleitung_beigefuegt": {"label": "Aufbauanleitung beigefügt", "type": "boolean"},
    "gartenhaus.betrieb_ueber_30": {"label": "Betriebstemperatur über 30 °C", "type": "boolean"},
    "gartenhaus.betrieb_bis_30": {"label": "Betriebstemperatur bis 30 °C", "type": "boolean"},
}
REVIEW = {"status": "draft", "origin": "llm"}


def f(name):
    return {"fact": name}


def cmp(op, name, value, unit, src=None):
    node = {"op": op, "args": [f(name), {"value": value, "unit": unit}]}
    return {**node, "src": src} if src else node


def NOT(x):
    return {"op": "not", "args": [x]}


def AND(*xs):
    return {"op": "and", "args": list(xs)}


def req(rule_id, src, **parts):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": "gartenhaus", "text": rule_id, "src": src,
            "review": dict(REVIEW), **parts}


SCOPE = {"id": "s-1", "governs": "document", "subject": "gartenhaus", "src": ["doc/art-1/para-1", "doc/art-1/para-2"],
         "when": cmp(">", "gartenhaus.grundflaeche", 10, "m2", "doc/art-1/para-1"),
         "unless": [{**f("gartenhaus.ist_gewaechshaus"), "src": "doc/art-1/para-2/pt-a"},
                    {**f("gartenhaus.auf_campingplatz"), "src": "doc/art-1/para-2/pt-b"},
                    {**f("gartenhaus.fuer_tierhaltung"), "src": "doc/art-1/para-2/pt-c"}]}
ROOF = req("r-2-1", ["doc/art-2/para-1", "doc/art-2/para-2"], when=cmp(">", "gartenhaus.grundflaeche", 20, "m2"),
           require=AND(cmp(">=", "gartenhaus.dachneigung", 15, "deg"), f("gartenhaus.hat_regenrinne")),
           reading={"modal": "müssen", "conditions": ["mit einer Grundfläche von mehr als 20 m²"]})
GREEN = {"id": "d-2-3", "type": "derogation", "subject": "gartenhaus", "text": "begrüntes Dach: 5 Grad", "src": ["doc/art-2/para-3"],
         "target": {"rule": "r-2-1"}, "effect": "replace", "when": f("gartenhaus.dach_begruent"),
         "require": AND(cmp(">=", "gartenhaus.dachneigung", 5, "deg"), f("gartenhaus.hat_regenrinne")), "review": dict(REVIEW)}
DISTANCE = req("r-3-1", ["doc/art-3/para-1", {"element": "doc/art-3/para-2", "role": "definition"}],
               require=cmp(">=", "gartenhaus.abstand_bemessen", 3, "m"))
CONVENTION = {"id": "def-3-2", "type": "definition", "defines": "gartenhaus.abstand_bemessen", "text": "Dachüberstände bis 0,5 m bleiben außer Betracht",
              "src": ["doc/art-3/para-2"], "review": dict(REVIEW),
              "means": {"cases": [{"when": cmp("<=", "gartenhaus.dachueberstand", 0.5, "m"), "then": f("gartenhaus.abstand_wand")}],
                        "else": {"op": "-", "args": [f("gartenhaus.abstand_wand"), f("gartenhaus.dachueberstand")]}}}
EQUIPMENT = req("r-4-1", ["doc/art-4/para-1", "doc/art-4/para-1/pt-a", "doc/art-4/para-1/pt-b", "doc/art-4/para-1/pt-c"],
                require=AND(cmp(">=", "gartenhaus.tuer_breite", 0.8, "m", "doc/art-4/para-1/pt-a"),
                            {**f("gartenhaus.hat_fenster"), "src": "doc/art-4/para-1/pt-b"},
                            {**f("gartenhaus.hat_rauchmelder"), "src": "doc/art-4/para-1/pt-c"}))
MANUAL = req("r-4-2", ["doc/art-4/para-2"], require=f("gartenhaus.anleitung_beigefuegt"))
FAITHFUL = [ROOF, GREEN, DISTANCE, CONVENTION, EQUIPMENT, MANUAL]


def ruleset(rules=FAITHFUL, scopes=(SCOPE,)) -> dict:
    return {"schemaVersion": "3.0", "document": {"id": GH["id"], "title": GH["title"]}, "entities": ENTITIES, "facts": FACTS,
            **({"scopes": copy.deepcopy(list(scopes))} if scopes else {}), "rules": copy.deepcopy(list(rules))}


def replaced(rule, **parts):
    out = copy.deepcopy(rule)
    for key, value in parts.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def with_rule(new):
    return [new if r["id"] == new["id"] else r for r in FAITHFUL]


def new_findings(rs) -> list[dict]:
    return [x for x in validate(rs, GH).findings if x["code"] in NEW]


def found(rs) -> set[tuple[str, str | None]]:
    return {(x["code"], x["rule"]) for x in new_findings(rs)}


# ── the faithful rule set ─────────────────────────────────────────────────────────────────────────────────────────────
def test_the_faithful_rule_set_raises_none_of_the_new_findings():
    report = validate(ruleset(), GH)
    assert not new_findings(ruleset()), new_findings(ruleset())
    assert report.valid


# ── scope completeness ────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_missing_scope_is_invalid_and_refuses_the_export():
    rs = ruleset(scopes=())
    findings = [x for x in validate(rs, GH).findings if x["code"] == "scope_missing"]
    assert len(findings) == 1 and findings[0]["category"] == "invalid_logic" and findings[0]["element"] == "doc/art-1"
    with pytest.raises(review.Incomplete) as refused:
        review.export(rs, {r["id"]: r for r in rs["rules"]}, legal=GH)
    assert "scope_missing" in json.dumps(refused.value.problems)
    exported = review.export(ruleset(), {r["id"]: r for r in ruleset()["rules"]}, legal=GH)
    assert exported["ruleset"]["scopes"][0]["id"] == "s-1"


def test_an_extraction_of_other_provisions_does_not_need_the_scope():
    rs = {**ruleset(scopes=()), "_generation": {"coverage": {"scope": ["doc/art-4"]}}}
    assert not any(x["code"] == "scope_missing" for x in validate(rs, GH).findings)
    exported = review.export(rs, {"r-4-2": next(r for r in rs["rules"] if r["id"] == "r-4-2")}, legal=GH)
    assert exported["ruleset"]["rules"][0]["id"] == "r-4-2"


def test_an_exclusion_list_kept_as_one_entry_is_incomplete():
    one = replaced(SCOPE, unless=[{**f("gartenhaus.ist_gewaechshaus"), "src": "doc/art-1/para-2"}])
    assert ("exclusions_incomplete", None) in found(ruleset(scopes=[one]))
    left_out = replaced(SCOPE, unless=SCOPE["unless"][:2])
    message = next(x["message"] for x in new_findings(ruleset(scopes=[left_out])) if x["code"] == "exclusions_incomplete")
    assert "(c)" in message


def test_an_exclusion_the_text_does_not_state_is_reported():
    invented = replaced(SCOPE, unless=[*SCOPE["unless"], {**f("gartenhaus.ist_holzhaus"), "src": "doc/art-1/para-1"}])
    assert ("exclusion_not_stated", None) in found(ruleset(scopes=[invented]))


def test_an_exclusion_fact_reused_as_a_condition_is_reported():
    animals = req("r-4-9", ["doc/art-4/para-1"], when=f("gartenhaus.fuer_tierhaltung"), require=f("gartenhaus.hat_fenster"))
    assert ("exclusion_fact_as_condition", "r-4-9") in found(ruleset([*FAITHFUL, animals]))
    negated = req("r-4-9", ["doc/art-4/para-1"], when=NOT(f("gartenhaus.fuer_tierhaltung")), require=f("gartenhaus.hat_fenster"))
    assert ("exclusion_fact_as_condition", "r-4-9") not in found(ruleset([*FAITHFUL, negated]))


# ── exceptions and derogations that cannot work ───────────────────────────────────────────────────────────────────────
def test_an_exception_that_is_the_negated_requirement_is_invalid():
    # "Ein Dach ohne Regenrinne genügt dieser Anforderung nicht" read as an exception releases exactly the violations
    wrong = replaced(ROOF, exceptions=[{"when": NOT(f("gartenhaus.hat_regenrinne")), "effect": "not_applicable"}])
    findings = [x for x in validate(ruleset(with_rule(wrong)), GH).findings if x["code"] == "exception_negates_requirement"]
    assert findings and findings[0]["category"] == "invalid_logic" and findings[0]["rule"] == "r-2-1"


def test_a_sentence_that_denies_sufficiency_is_no_missing_exception():
    quoted = replaced(ROOF, reading={**ROOF["reading"], "exceptions": ["Ein Dach ohne Regenrinne genügt dieser Anforderung nicht"]})
    assert not {"exception_not_in_logic", "exception_only_quoted"} & {x["code"] for x in validate(ruleset(with_rule(quoted)), GH).findings}
    real = replaced(ROOF, reading={**ROOF["reading"], "exceptions": ["es sei denn, das Dach ist begrünt"]})
    assert "exception_only_quoted" in {x["code"] for x in validate(ruleset(with_rule(real)), GH).findings}


def test_an_exception_that_contradicts_its_rule_never_applies():
    never = replaced(ROOF, exceptions=[{"when": cmp("<=", "gartenhaus.grundflaeche", 20, "m2"), "effect": "not_applicable"}])
    findings = [x for x in validate(ruleset(with_rule(never)), GH).findings if x["code"] == "exception_never_applies"]
    assert findings and findings[0]["category"] == "invalid_logic"


def test_a_derogation_that_contradicts_its_target_never_applies():
    never = replaced(GREEN, when=cmp("<=", "gartenhaus.grundflaeche", 20, "m2"))
    findings = [x for x in validate(ruleset(with_rule(never)), GH).findings if x["code"] == "derogation_never_applies"]
    assert findings and findings[0]["category"] == "invalid_logic" and findings[0]["rule"] == "d-2-3"


def test_opposite_sides_of_one_value_in_labels_are_a_potential_issue():
    hot = replaced(ROOF, when=f("gartenhaus.betrieb_ueber_30"))
    labelled = replaced(GREEN, when=f("gartenhaus.betrieb_bis_30"))
    findings = [x for x in validate(ruleset([hot, labelled, *FAITHFUL[2:]]), GH).findings if x["code"] == "derogation_never_applies"]
    assert findings and findings[0]["category"] == "potential_issue"


# ── measuring conventions, lists and omitted statements ───────────────────────────────────────────────────────────────
def test_a_measuring_convention_without_its_values_is_reported():
    text_only = replaced(CONVENTION, means=None)
    findings = [x for x in new_findings(ruleset(with_rule(text_only))) if x["rule"] == "def-3-2"]
    assert [x["code"] for x in findings] == ["source_value_missing"] and "0,5 m" in findings[0]["message"]


def test_a_measuring_convention_no_requirement_reads_is_reported():
    unread = replaced(CONVENTION, defines="gartenhaus.dachueberstand_beruecksichtigt",
                      means=cmp("<=", "gartenhaus.dachueberstand", 0.5, "m"))
    direct = replaced(DISTANCE, require=cmp(">=", "gartenhaus.abstand_wand", 3, "m"))
    facts = {**FACTS, "gartenhaus.dachueberstand_beruecksichtigt": {"label": "Dachüberstand bleibt außer Betracht", "type": "boolean"}}
    rs = {**ruleset([ROOF, GREEN, direct, unread, EQUIPMENT, MANUAL]), "facts": facts}
    assert ("convention_not_applied", "def-3-2") in found(rs)


def test_a_measuring_convention_may_be_read_by_the_definition_of_what_is_measured():
    """The requirement reads the measured distance, and the definition of that distance reads the convention."""
    counted = "gartenhaus.dachueberstand_angerechnet"
    convention = replaced(CONVENTION, defines=counted, means=cmp(">", "gartenhaus.dachueberstand", 0.5, "m"))
    measured = {**replaced(CONVENTION, id="def-3-1", text="bemessener Abstand"), "src": ["doc/art-3/para-1"], "means": {
        "cases": [{"when": f(counted), "then": {"op": "-", "args": [f("gartenhaus.abstand_wand"), f("gartenhaus.dachueberstand")]}}],
        "else": f("gartenhaus.abstand_wand")}}
    facts = {**FACTS, counted: {"label": "Dachüberstand wird angerechnet", "type": "boolean"}}
    whole = {**ruleset([ROOF, GREEN, DISTANCE, convention, measured, EQUIPMENT, MANUAL]), "facts": facts}
    assert ("convention_not_applied", "def-3-2") not in found(whole)
    # what only the convention itself names is read by nobody
    unread = {**ruleset([ROOF, GREEN, DISTANCE, convention, EQUIPMENT, MANUAL]), "facts": facts}
    assert ("convention_not_applied", "def-3-2") in found(unread)


def test_an_item_of_a_list_left_out_of_the_logic_is_reported():
    short = replaced(EQUIPMENT, require=AND(*EQUIPMENT["require"]["args"][:2]))
    finding = next(x for x in new_findings(ruleset(with_rule(short))) if x["code"] == "list_item_not_in_logic")
    assert finding["rule"] == "r-4-1" and finding["element"] == "doc/art-4/para-1/pt-c"


def test_an_operative_sentence_without_a_modal_verb_that_no_rule_cites_is_reported():
    left_out = [r for r in FAITHFUL if r["id"] != "r-4-2"]
    assert any(x["code"] == "uncited_normative" and x["element"] == "doc/art-4/para-2" for x in new_findings(ruleset(left_out)))


# ── correction safety ─────────────────────────────────────────────────────────────────────────────────────────────────
def _finding(code, rule_id, path="/when"):
    return {"category": "potential_issue", "code": code, "rule": rule_id, "path": path, "message": code}


def test_an_unconfirmed_finding_that_would_remove_something_is_not_sent():
    rs = ruleset()
    lexical = [_finding("condition_not_grounded", "r-2-1"), _finding("modality_wording", "r-2-1", "")]
    assert correction.problems(lexical, [], rs) == []
    confirmed = correction.problems(lexical, [], rs, [{"rule": "r-2-1", "kind": "rule", "defect": "invented_condition",
                                                       "quote": "mehr als 20 m²", "path": "when"}])
    assert {p["code"] for p in confirmed} == {"condition_not_grounded", "invented_condition"}
    assert next(p for p in confirmed if p["code"] == "condition_not_grounded")["confirmed"] is True


def test_an_unconfirmed_finding_that_asks_to_add_is_sent_marked_and_permits_no_removal():
    rs = ruleset()
    items = correction.problems([_finding("condition_not_in_logic", "r-2-1")], [], rs)
    assert items and items[0]["confirmed"] is False
    assert "unconfirmed: add only" in correction.problem_lines(items)
    part = Part("doc/art-2", 1, entities=ENTITIES, facts=FACTS, rules=copy.deepcopy(FAITHFUL), scopes=[copy.deepcopy(SCOPE)])
    removed = replaced(ROOF, when=None, reading={"modal": "müssen"})

    def check(p):
        rs = {"schemaVersion": "3.0", "document": {"id": GH["id"], "title": GH["title"]}, "entities": p.entities,
              "facts": p.facts, "scopes": p.scopes, "rules": p.rules}
        return validate(rs, GH).findings, rs
    patched, outcomes = correction.apply(part, Part("doc/art-2", 1, entities={}, facts={}, rules=[removed], scopes=[]), [], [], items, check)
    assert outcomes[0]["outcome"] == "rejected" and next(r for r in patched.rules if r["id"] == "r-2-1") == ROOF


def test_a_correction_that_drops_reading_quotes_instead_of_stating_them_is_not_taken():
    quoted = replaced(ROOF, reading={**ROOF["reading"], "exceptions": ["es sei denn, das Dach ist begrünt"]})
    silenced = replaced(ROOF, reading={**ROOF["reading"], "exceptions": []})
    why = correction.regression(quoted, silenced, {"exception_not_in_logic"}, {}, FACTS)
    assert why and "reading" in why


def test_a_negating_exception_proposed_by_a_correction_is_rejected_and_the_rule_kept():
    rs = ruleset()
    items = correction.problems([_finding("exception_not_in_logic", "r-2-1", "/exceptions")], [], rs,
                                [{"rule": "r-2-1", "kind": "rule", "defect": "incomplete_exception", "quote": "genügt dieser Anforderung nicht"}])
    part = Part("doc/art-2", 1, entities=ENTITIES, facts=FACTS, rules=copy.deepcopy(FAITHFUL), scopes=[copy.deepcopy(SCOPE)])
    harmful = replaced(ROOF, exceptions=[{"when": NOT(f("gartenhaus.hat_regenrinne")), "effect": "not_applicable"}])

    def check(p):
        rs = {"schemaVersion": "3.0", "document": {"id": GH["id"], "title": GH["title"]}, "entities": p.entities,
              "facts": p.facts, "scopes": p.scopes, "rules": p.rules}
        return validate(rs, GH).findings, rs
    patched, outcomes = correction.apply(part, Part("doc/art-2", 1, entities={}, facts={}, rules=[harmful], scopes=[]), [], [], items, check)
    outcome = next(o for o in outcomes if o["target"] == "r-2-1")
    assert outcome["outcome"] == "rejected" and "exception_negates_requirement" in outcome["reason"]
    assert next(r for r in patched.rules if r["id"] == "r-2-1") == ROOF


# ── the pipeline: a missing scope is reported per part and may be corrected by a new scope ────────────────────────────
def _answer(rules=(), scopes=()):
    return {"entities": ENTITIES, "facts": FACTS, "scopes": copy.deepcopy(list(scopes)), "rules": copy.deepcopy(list(rules))}


def _pipeline(art_1, calls):
    answers = {"doc/art-1": art_1, "doc/art-2": _answer([ROOF, GREEN]), "doc/art-3": _answer([DISTANCE, CONVENTION]),
               "doc/art-4": _answer([EQUIPMENT, MANUAL])}
    fake = Fake(answers)
    return extract_document(GH, client=fake, max_workers=1, max_model_calls=calls), fake


def test_a_missing_scope_is_named_in_the_part_status_and_the_run_has_issues():
    result, _ = _pipeline(_answer(), calls=1)
    part = next(p for p in result.report["extractionStatus"]["parts"] if p["targetId"] == "doc/art-1")
    assert part["scopeMissing"] == ["doc/art-1"] and "no scope was extracted" in part["notice"]
    assert result.report["extractionStatus"]["scopeMissing"] == ["doc/art-1"]
    assert result.to_json_dict()["_generation"]["workflow"]["outcome"] == "completed_with_issues"


def test_a_missing_scope_is_corrected_by_a_new_scope_that_cites_the_provision():
    result, fake = _pipeline([_answer(), _answer(scopes=[SCOPE])], calls=3)
    assert [r["kind"] for r in fake.requests if r["target"] == "doc/art-1"][-1] == "correction"
    assert "scope (missing) for doc/art-1" in next(r["user"] for r in fake.requests if r["kind"] == "correction")
    assert [s["id"] for s in result.to_json_dict().get("scopes", [])] == ["s-1"]
    assert not any(x["code"] == "scope_missing" for x in result.report["validation"]["findings"])


# ── answers that must not be read as results ──────────────────────────────────────────────────────────────────────────
def test_an_answer_revised_after_its_json_is_not_taken():
    from odos.llm.model_output import OutputParseError, parse_model_output
    draft = json.dumps(_answer([MANUAL]), ensure_ascii=False)
    with pytest.raises(OutputParseError):
        parse_model_output(draft + "\n\nWait, the modality is wrong. Let me fix that.")
    with pytest.raises(OutputParseError):
        parse_model_output("[1, 2, 3]")
    with pytest.raises(OutputParseError):
        parse_model_output("Die Regel verlangt eine Aufbauanleitung.")
    assert parse_model_output(draft + "\n").rules[0]["id"] == "r-4-2"


def test_an_unreadable_source_check_is_reported_per_part_and_for_the_run():
    answers = {"doc/art-1": _answer(scopes=[SCOPE]), "doc/art-2": _answer([ROOF, GREEN]),
               "doc/art-3": _answer([DISTANCE, CONVENTION]), "doc/art-4": _answer([EQUIPMENT, MANUAL])}
    fake = Fake(answers, checks={"doc/art-4": "Ich habe die Regeln geprüft; alles scheint korrekt."})
    result = extract_document(GH, client=fake, max_workers=1, max_model_calls=3)
    part = next(p for p in result.report["extractionStatus"]["parts"] if p["targetId"] == "doc/art-4")
    assert part["sourceCheck"] == "unreadable" and "only by the deterministic checks" in part["notice"]
    workflow = result.to_json_dict()["_generation"]["workflow"]
    assert workflow["sourceCheck"]["failed"] == 1 and workflow["outcome"] == "completed_with_issues"


def test_a_scope_that_reaches_no_accepted_rule_is_named_in_the_refusal_not_reported_as_missing():
    """The scope exists and cites the applicability provision, but the only accepted rule is about another kind of object
    it cannot reach: the refusal names the scope and what to do. With the relation declared the scope governs the rule."""
    fence = {"id": "r-4-2", "type": "requirement", "modality": "must", "subject": "zaun", "text": "Dem Zaun ist eine Anleitung beizufügen.",
             "src": ["doc/art-4/para-2"], "require": f("zaun.anleitung_beigefuegt"), "review": dict(REVIEW)}
    rs = ruleset(rules=[ROOF, GREEN, DISTANCE, CONVENTION, EQUIPMENT, fence])
    rs["entities"] = {**ENTITIES, "zaun": {"label": "Zaun"}}
    rs["facts"] = {**FACTS, "zaun.anleitung_beigefuegt": {"label": "Anleitung beigefügt", "type": "boolean"}}
    with pytest.raises(review.Incomplete) as refused:
        review.export(rs, {"r-4-2": fence}, legal=GH)
    issue = json.dumps(refused.value.problems, ensure_ascii=False)
    assert "scope_unreached" in issue and "s-1" in issue and "gartenhaus" in issue and "scope_missing" not in issue
    related = copy.deepcopy(rs)
    related["facts"]["zaun.gartenhaus"] = {"label": "Gartenhaus des Zauns", "type": "relation", "items": "gartenhaus"}
    exported = review.export(related, {"r-4-2": fence}, legal=GH)["ruleset"]
    assert [s["id"] for s in exported["scopes"]] == ["s-1"] and "zaun.gartenhaus" in exported["facts"]


def test_the_export_names_the_rules_a_restricting_scope_cannot_reach():
    """Rules of two kinds of object are accepted; the scope governs one. The other is exported without a restriction, and
    the export says so. Nothing is named once the relation is declared, or when every rule is about the scope's subject."""
    fence = {"id": "r-4-2", "type": "requirement", "modality": "must", "subject": "zaun", "text": "Dem Zaun ist eine Anleitung beizufügen.",
             "src": ["doc/art-4/para-2"], "require": f("zaun.anleitung_beigefuegt"), "review": dict(REVIEW)}
    rs = ruleset(rules=[ROOF, GREEN, DISTANCE, CONVENTION, EQUIPMENT, fence])
    rs["entities"] = {**ENTITIES, "zaun": {"label": "Zaun"}}
    rs["facts"] = {**FACTS, "zaun.anleitung_beigefuegt": {"label": "Anleitung beigefügt", "type": "boolean"}}
    accepted = {"r-4-1": EQUIPMENT, "r-4-2": fence}
    built = review.export(rs, accepted, legal=GH)
    assert built["scopeUnreached"] == {"s-1": ["r-4-2"]} and [s["id"] for s in built["ruleset"]["scopes"]] == ["s-1"]
    related = copy.deepcopy(rs)
    related["facts"]["zaun.gartenhaus"] = {"label": "Gartenhaus des Zauns", "type": "relation", "items": "gartenhaus"}
    assert review.export(related, accepted, legal=GH)["scopeUnreached"] == {}
    assert review.export(ruleset(), {r["id"]: r for r in ruleset()["rules"]}, legal=GH)["scopeUnreached"] == {}
