"""Counterexamples for the refinements of Rule JSON 3.0: scope inheritance (B), precise derogation targets (C), units
(F) and evidence, actions and judgement (G). Synthetic rule sets, invented for these tests."""

from __future__ import annotations

import copy
import random

import pytest

from odos.rule_json import model
from odos.rule_json.validate import validate
from rule_json_v3 import oracle as H

B = lambda f: {"fact": f}  # noqa: E731


def ruleset(rules, scopes=(), facts=None, entities=None):
    return {"schemaVersion": "3.0", "document": {"id": "synthetic", "language": "de"},
            "entities": entities or {"access_component": {"label": "Zugang"}, "stair": {"label": "Treppe", "is": "access_component"},
                                     "ladder": {"label": "Leiter", "is": "access_component"}, "gate": {"label": "Tor"}},
            "facts": facts or {}, "scopes": list(scopes), "rules": rules}


def req(rule_id, subject, require, src, **extra):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": subject, "text": rule_id, "src": src,
            "require": require, **extra}


# ── B: scope inheritance ──────────────────────────────────────────────────────────────────────────────────────────────
SCOPE_FACTS = {"access_component.marked": {"label": "gekennzeichnet", "type": "boolean"},
               "stair.has_landing": {"label": "mit Podest", "type": "boolean"},
               "ladder.fixed": {"label": "fest", "type": "boolean"}, "gate.closes": {"label": "schließt", "type": "boolean"},
               "access_component.in_hall": {"label": "in Halle", "type": "boolean"}}
SCOPED = ruleset([
    req("r-sup", "access_component", B("access_component.marked"), ["doc/s1/a"]),
    req("r-stair", "stair", B("access_component.marked"), ["doc/s1/b"]),
    req("r-ladder", "ladder", B("ladder.fixed"), ["doc/s1/c"]),
    req("r-gate", "gate", B("gate.closes"), ["doc/s1/d"]),
    req("r-sec2", "access_component", B("access_component.marked"), ["doc/s2/a"]),
    req("r-sec3", "access_component", B("access_component.marked"), ["doc/s3/a"]),
    req("r-sec3-named", "access_component", B("access_component.marked"), ["doc/s3/b"], scopes=["scope-s2"]),
], scopes=[
    {"id": "scope-stairs", "governs": "document", "subject": "stair", "when": B("stair.has_landing"), "src": ["doc/s0"]},
    {"id": "scope-s2", "governs": "doc/s2", "when": B("access_component.in_hall"), "src": ["doc/s2"]},
], facts=SCOPE_FACTS)
RS = H.RuleSet(SCOPED)


def ev(rule_id, entity, **facts):
    o = {"entity": entity, "facts": {k.replace("__", "."): v for k, v in facts.items()}}
    return H.evaluate(RS, RS.rules[rule_id], o)["status"]


def test_subtype_scope_governs_related_rules_only():
    governed = {r["id"]: [s["id"] for s in model.governing_scopes(SCOPED, r)] for r in SCOPED["rules"]}
    assert "scope-stairs" in governed["r-sup"] and "scope-stairs" in governed["r-stair"]
    assert "scope-stairs" not in governed["r-ladder"] and "scope-stairs" not in governed["r-gate"]


def test_subtype_scope_does_not_restrict_supertype_or_sibling_objects():
    # a ladder (sibling of stair) is an access_component: the stair-only scope does not make r-sup inapplicable to it
    assert ev("r-sup", "ladder", access_component__marked=True) == "COMPLIANT"
    assert ev("r-ladder", "ladder", ladder__fixed=False) == "NON_COMPLIANT"
    assert ev("r-gate", "gate", gate__closes=True) == "COMPLIANT"


def test_subtype_scope_restricts_objects_of_its_subject():
    assert ev("r-sup", "stair", access_component__marked=False, stair__has_landing=False) == "NOT_APPLICABLE"
    assert ev("r-sup", "stair", access_component__marked=False, stair__has_landing=True) == "NON_COMPLIANT"
    assert ev("r-stair", "stair", access_component__marked=True) == "UNKNOWN_APPLICABILITY"  # landing unknown


def test_missing_classification_leaves_applicability_open():
    # known only as an access component: it may or may not be a stair
    assert ev("r-sup", "access_component", access_component__marked=True) == "UNKNOWN_APPLICABILITY"
    assert ev("r-sup", "access_component", access_component__marked=True, stair__has_landing=True) == "COMPLIANT"
    assert ev("r-stair", "access_component", access_component__marked=True, stair__has_landing=True) == "UNKNOWN_APPLICABILITY"
    assert ev("r-ladder", "stair", ladder__fixed=True) == "NOT_APPLICABLE"  # an unrelated, classified object


def test_document_section_and_rule_scopes_are_handled_alike():
    assert ev("r-sec2", "ladder", access_component__marked=True, access_component__in_hall=False) == "NOT_APPLICABLE"
    assert ev("r-sec3", "ladder", access_component__marked=True, access_component__in_hall=False) == "COMPLIANT"
    assert ev("r-sec3-named", "ladder", access_component__marked=True, access_component__in_hall=False) == "NOT_APPLICABLE"
    assert ev("r-sec3-named", "ladder", access_component__marked=True) == "UNKNOWN_APPLICABILITY"


# ── C: precise derogation targets ─────────────────────────────────────────────────────────────────────────────────────
T_FACTS = {"plant.distance": {"label": "Abstand", "type": "quantity", "unit": "m"},
           "plant.exempt": {"label": "befreit", "type": "boolean"}, "plant.special": {"label": "Sonderfall", "type": "boolean"},
           "plant.height": {"label": "Höhe", "type": "quantity", "unit": "m"}}
T_ENT = {"plant": {"label": "Anlage"}, "tank": {"label": "Tank"}}
GE = lambda f, v: {"op": ">=", "args": [B(f), {"value": v, "unit": "m"}]}  # noqa: E731


def targeted(*derogations, extra_rules=()):
    r1 = req("r-1", "plant", {"op": "and", "args": [
        {**GE("plant.distance", 3), "id": "distance", "src": "doc/p5/a1"},
        {"evidence": "Standsicherheitsnachweis", "id": "proof", "src": "doc/p5/a2"}]}, ["doc/p5/a1", "doc/p5/a2"])
    r2 = req("r-2", "plant", GE("plant.height", 2), ["doc/p6", {"element": "doc/p5/a2", "role": "context"}])
    r3 = req("r-3", "plant", {"op": "and", "args": [GE("plant.height", 1), GE("plant.distance", 1)]}, ["doc/p7/a1", "doc/p7/a2"])
    return ruleset([r1, r2, r3, *extra_rules, *derogations], facts=T_FACTS, entities=T_ENT)


def dero(rule_id, target, effect="not_applicable", when=None, require=None, subject="plant", src="doc/p9"):
    d = {"id": rule_id, "type": "derogation", "subject": subject, "text": rule_id, "src": [src], "target": target,
         "when": when or B("plant.exempt"), "effect": effect}
    if require is not None:
        d["require"] = require
    return d


def resolutions(rs):
    return [(r.derogation, r.status, r.rule, r.node) for r in model.resolve_targets(rs).resolutions]


def test_element_target_reaches_only_the_requirement_it_words_not_context_citations():
    rs = targeted(dero("d-a2", {"element": "doc/p5/a2"}))
    assert resolutions(rs) == [("d-a2", "resolved", "r-1", "proof")]  # r-2 cites a2 only as context
    o = {"entity": "plant", "facts": {"plant.exempt": True, "plant.distance": {"value": 4, "unit": "m"},
                                      "plant.height": {"value": 1, "unit": "m"}}}
    h = H.RuleSet(rs)
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "COMPLIANT"  # proof disapplied, distance still checked
    assert H.evaluate(h, h.rules["r-2"], o)["status"] == "NON_COMPLIANT"  # untouched
    o["facts"]["plant.distance"] = {"value": 2, "unit": "m"}
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "NON_COMPLIANT"  # the other part of r-1 still binds


def test_node_target_replaces_only_that_node():
    rs = targeted(dero("d-node", {"rule": "r-1", "node": "distance"}, "replace", require=GE("plant.distance", 2)))
    assert resolutions(rs) == [("d-node", "resolved", "r-1", "distance")]
    h = H.RuleSet(rs)
    o = {"entity": "plant", "facts": {"plant.exempt": True, "plant.distance": {"value": 2.5, "unit": "m"}},
         "evidence": {"proof": True}}
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "COMPLIANT"
    o["evidence"] = {"proof": False}
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "NON_COMPLIANT"  # the proof is still required
    o["facts"]["plant.exempt"] = False
    o["evidence"] = {"proof": True}
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "NON_COMPLIANT"  # without the derogation 3 m applies


def test_part_of_a_requirement_without_node_sources_is_ambiguous_and_reviewed():
    rs = targeted(dero("d-p7", {"element": "doc/p7/a1"}))
    assert resolutions(rs) == [("d-p7", "ambiguous", "r-3", None)]
    h = H.RuleSet(rs)
    o = {"entity": "plant", "facts": {"plant.exempt": True, "plant.height": {"value": 5, "unit": "m"}, "plant.distance": {"value": 5, "unit": "m"}}}
    assert H.evaluate(h, h.rules["r-3"], o)["status"] == "REVIEW"
    o["facts"]["plant.exempt"] = False
    assert H.evaluate(h, h.rules["r-3"], o)["status"] == "COMPLIANT"
    codes = [f["code"] for f in validate(rs).findings if f["category"] == "human_review"]
    assert "target_ambiguous" in codes


def test_unresolvable_target_is_kept_and_needs_review():
    rs = targeted(dero("d-x", {"element": "doc/p99"}))
    assert resolutions(rs)[0][:2] == ("d-x", "unresolved")
    assert any(f["code"] == "target_unresolved" and f["rule"] == "d-x" for f in validate(rs).findings)
    assert any(r["id"] == "d-x" for r in rs["rules"])  # preserved, nothing removed


def test_competing_replacements_are_never_resolved_by_order():
    a = dero("d-a", {"rule": "r-1", "node": "distance"}, "replace", require=GE("plant.distance", 2))
    b = dero("d-b", {"rule": "r-1", "node": "distance"}, "replace", require=GE("plant.distance", 1), when=B("plant.special"))
    rs = targeted(a, b)
    assert model.replace_conflicts(rs, model.resolve_targets(rs)) == [("r-1", "distance", ["d-a", "d-b"])]
    assert any(f["code"] == "competing_replacements" for f in validate(rs).findings)
    h = H.RuleSet(rs)
    o = {"entity": "plant", "facts": {"plant.exempt": True, "plant.special": True, "plant.distance": {"value": 5, "unit": "m"}}, "evidence": {"proof": True}}
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "REVIEW"
    o["facts"]["plant.special"] = False
    assert H.evaluate(h, h.rules["r-1"], o)["status"] == "COMPLIANT"


def test_one_replacement_for_several_requirements_is_ambiguous():
    rs = targeted(dero("d-p", {"element": "doc"}, "replace", require=GE("plant.distance", 1)))
    assert {s for _, s, _, _ in resolutions(rs)} == {"ambiguous"}


def test_disapplying_a_whole_provision_reaches_each_of_its_requirements():
    rs = targeted(dero("d-p", {"element": "doc/p7"}))
    assert resolutions(rs) == [("d-p", "resolved", "r-3", None)]


def test_derogation_for_an_unrelated_subject_has_no_effect():
    rs = targeted(dero("d-tank", {"element": "doc/p5/a1"}, subject="tank"))
    assert resolutions(rs)[0][:2] == ("d-tank", "no_effect")
    assert any(f["code"] == "redundant_derogation" for f in validate(rs).findings)


def test_resolution_does_not_depend_on_rule_order():
    rs = targeted(dero("d-a2", {"element": "doc/p5/a2"}), dero("d-p7", {"element": "doc/p7/a1"}),
                  dero("d-node", {"rule": "r-1", "node": "distance"}, "replace", require=GE("plant.distance", 2)))
    expected = resolutions(rs)
    for seed in range(5):
        shuffled = copy.deepcopy(rs)
        random.Random(seed).shuffle(shuffled["rules"])
        assert resolutions(shuffled) == expected


def test_node_replacement_must_keep_the_node_type():
    rs = targeted(dero("d-bad", {"rule": "r-1", "node": "distance"}, "replace", require={"value": 2, "unit": "m"}))
    assert any(f["code"] in ("replace_type", "not_a_condition") for f in validate(rs).findings if f["category"] == "invalid_logic")


# ── F: units ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def unit_case(fact_unit, literal):
    return ruleset([req("r", "plant", {"op": ">=", "args": [B("plant.x"), literal]}, ["doc/p1"])],
                   facts={"plant.x": {"label": "x", "type": "quantity", "unit": fact_unit}}, entities=T_ENT)


@pytest.mark.parametrize("fact_unit, literal, code", [
    ("mm", {"value": 3, "unit": "furlong"}, "unknown_unit"),
    ("parsec", {"value": 3, "unit": "m"}, "unknown_unit"),
    ("mm", {"value": 3, "unit": "s"}, "dimension_mismatch"),
    ("d", {"value": 1, "unit": "month"}, "dimension_mismatch"),  # calendar months are not a fixed number of days
    ("kN/m2", {"value": 3, "unit": "kN"}, "dimension_mismatch"),
    ("mm", 3, "dimension_mismatch"),  # a bare number is dimensionless, never silently millimetres
])
def test_unit_errors_are_invalid_logic(fact_unit, literal, code):
    assert code in [f["code"] for f in validate(unit_case(fact_unit, literal)).findings if f["category"] == "invalid_logic"]


@pytest.mark.parametrize("fact_unit, literal", [("kN/m2", {"value": 3, "unit": "kPa"}), ("N/mm2", {"value": 3, "unit": "MPa"}),
                                                ("mm", {"value": 0.87, "unit": "m"}), ("%", 0.4), ("W/(m2.K)", {"value": 1, "unit": "W/(K.m2)"})])
def test_compatible_units_pass(fact_unit, literal):
    assert not [f for f in validate(unit_case(fact_unit, literal)).findings if f["category"] == "invalid_logic"]


def test_arithmetic_on_celsius_is_reported():
    rs = ruleset([req("r", "plant", {"op": "<=", "args": [{"op": "-", "args": [B("plant.t1"), B("plant.t2")]}, {"value": 5, "unit": "K"}]}, ["doc/p1"])],
                 facts={f"plant.{n}": {"label": n, "type": "quantity", "unit": "Cel"} for n in ("t1", "t2")}, entities=T_ENT)
    assert "offset_unit_arithmetic" in [f["code"] for f in validate(rs).findings]


# ── G: evidence, actions, judgement, modality ─────────────────────────────────────────────────────────────────────────
def g_rule(require, modality="must"):
    rs = ruleset([{**req("r", "plant", require, ["doc/p1"]), "modality": modality}], facts={}, entities=T_ENT)
    return H.RuleSet(rs)


PROOF = {"evidence": "Prüfbericht", "id": "test_report", "states": ["Datum"]}
ASSESSED = {**PROOF, "assess": True}
NOTIFY = {"action": "Behörde informieren", "id": "notify", "within": "P14D", "from": "Störung"}


@pytest.mark.parametrize("node, data, complete, expected", [
    (PROOF, {"test_report": True}, False, "COMPLIANT"),  # known to exist
    (PROOF, {"test_report": False}, False, "NON_COMPLIANT"),  # explicitly missing
    (PROOF, {}, False, "UNKNOWN"),  # existence unknown (open world)
    (PROOF, {}, True, "NON_COMPLIANT"),  # absence established by complete records
    (PROOF, {"test_report": {"present": True, "states": []}}, False, "NON_COMPLIANT"),  # lacks a required item
    (PROOF, {"test_report": {"present": True, "states": [], "partial": True}}, False, "UNKNOWN"),
    (ASSESSED, {"test_report": True}, False, "REVIEW"),  # exists, needs professional assessment
    (ASSESSED, {"test_report": {"present": True, "states": ["Datum"], "assessed": False}}, False, "NON_COMPLIANT"),
    (ASSESSED, {}, True, "NON_COMPLIANT"),
    (NOTIFY, {"notify": True}, False, "COMPLIANT"),
    (NOTIFY, {}, False, "UNKNOWN"),
    ({"judgement": "hinreichend sicher?"}, {}, True, "REVIEW"),
])
def test_evidence_action_and_judgement_states(node, data, complete, expected):
    rs = g_rule(node)
    o = {"entity": "plant", "facts": {}, "evidence": data, "actions": data, "records_complete": complete}
    assert H.evaluate(rs, rs.rules["r"], o)["status"] == expected


@pytest.mark.parametrize("modality, done, expected", [
    ("must", True, "COMPLIANT"), ("must", False, "NON_COMPLIANT"),
    ("must_not", True, "NON_COMPLIANT"), ("must_not", False, "COMPLIANT"),  # prohibition of an action
    ("may", False, "PERMITTED_NOT_USED"), ("may", True, "PERMITTED_USED"),  # a permission is never a violation
    ("should", False, "RECOMMENDATION_NOT_MET"),
])
def test_modalities_of_actions(modality, done, expected):
    rs = g_rule(NOTIFY, modality)
    assert H.evaluate(rs, rs.rules["r"], {"entity": "plant", "actions": {"notify": done}})["status"] == expected


def test_evidence_and_actions_need_stable_identifiers():
    rs = ruleset([req("r", "plant", {"evidence": "Prüfbericht"}, ["doc/p1"])], facts={}, entities=T_ENT)
    assert any(f["code"] == "schema" for f in validate(rs).findings)
    dup = ruleset([req("r", "plant", {"op": "and", "args": [PROOF, {**PROOF, "evidence": "Zweitbericht"}]}, ["doc/p1"])], facts={}, entities=T_ENT)
    assert "duplicate_node_id" in [f["code"] for f in validate(dup).findings]
