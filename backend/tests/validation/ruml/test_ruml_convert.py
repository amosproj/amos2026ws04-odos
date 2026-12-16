"""Rule JSON 3.0 -> RUML conversion (no engine): structure-driven, deterministic and explicit about what it cannot express;
the constructs beyond the basics (known/in/judgement/evidence/actions, grids, rationals, lookups, aggregates, exceptions),
measurement series, dates, differences, and the converter's limits."""

from __future__ import annotations

import copy
import json
import re

from odos.validation.ruml.convert import APPLICABILITY_PATH, convert_rule, DEFAULT_LIMITS, Limits, Realisation, REQUIREMENT_PATH, REVIEW_PATH
from odos.validation.ruml.numeric import resolution_for
import pytest


RULE = "r-5.2.2"


UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def rule_of(rs, rid=RULE):
    return next(r for r in rs["rules"] if r["id"] == rid)


def requirement_expression(conv):
    return conv.nodes[REQUIREMENT_PATH].expression


def test_r_5_2_2_converts_to_the_documented_shape(spec_rules):
    conv = convert_rule(spec_rules, RULE)
    assert conv.supported and not conv.unsupported
    doc = conv.document
    assert doc["$format"] == "RUML" and doc["$specVersion"] == "1.0"
    assert set(doc["metadata"]) >= {"id", "version", "created", "modified", "status"}
    nodes = doc["rulemap"]["nodes"]
    assert nodes["1"]["operator"] == "AND" and nodes["1"]["metadata"]["odos"]["evaluationMode"] == "complete"
    assert all(UUID4.match(n["id"]) for n in nodes.values())
    assert len({n["id"] for n in nodes.values()}) == len(nodes)
    roles = {p: n.role for p, n in conv.nodes.items()}
    assert roles["1"] == "root" and roles[APPLICABILITY_PATH] == "applicability" and roles[REQUIREMENT_PATH] == "requirement"
    # both governing scopes were considered; scope-c5 (subject stair, no condition) restricts nothing and is omitted
    assert [r for r in roles.values() if r.startswith("scope:")] == ["scope:scope-document"]
    # provenance: rule id, JSON pointer into the rule set and source elements on the requirement node
    req = nodes[conv.nodes[REQUIREMENT_PATH].key]["metadata"]["odos"]
    index = spec_rules["rules"].index(rule_of(spec_rules))
    assert req["ruleId"] == RULE and req["pointer"] == f"/rules/{index}/require"
    assert conv.src == ["doc/c-5/c-5_2/c-5_2_2", "doc/c-5/c-5_2/c-5_2_2/f-1"]
    assert nodes["1"]["metadata"]["odos"]["src"] == conv.src


def test_the_formula_comes_from_the_rule_not_from_the_converter(spec_rules):
    expr = requirement_expression(convert_rule(spec_rules, RULE))
    # bounds in micrometres, the factor 3, both item fields, the recorded flag and the missing-data branch
    assert "790000 <= ((3 * riser_height) + tread_depth)" in expr
    assert "((3 * riser_height) + tread_depth) <= 850000" in expr
    assert expr.startswith("(($exists(stair__steps__recorded) and stair__steps__recorded = true) ?")
    # an item is definitely violating (-> false) only with both fields present; any other undecided item -> null
    assert "stair__steps[($exists(riser_height) and $exists(tread_depth) and $not(" in expr
    assert "stair__steps[$not(($exists(riser_height) and $exists(tread_depth) and " in expr
    assert expr.endswith(": null)")


def test_conversion_is_deterministic(spec_rules):
    a = convert_rule(spec_rules, RULE)
    b = convert_rule(copy.deepcopy(spec_rules), RULE)
    assert json.dumps(a.document, sort_keys=True) == json.dumps(b.document, sort_keys=True)
    assert a.document_sha256 == b.document_sha256


def test_changing_the_rule_changes_the_generated_ruml(spec_rules):
    base = convert_rule(spec_rules, RULE)
    rule = rule_of(spec_rules)
    between = rule["require"]["args"][0]
    between["args"][0] = {"value": 0.8, "unit": "m"}  # 800 mm, written in metres
    between["args"][2] = {"value": 84, "unit": "cm"}
    between["bounds"] = "()"
    between["args"][1]["args"][0]["args"][0] = 2
    changed = convert_rule(spec_rules, RULE)
    expr = requirement_expression(changed)
    assert "800000 < ((2 * riser_height) + tread_depth)" in expr and "((2 * riser_height) + tread_depth) < 840000" in expr
    assert changed.document_sha256 != base.document_sha256 and changed.rule_sha256 != base.rule_sha256
    assert changed.document["rulemap"]["nodes"]["1"]["id"] != base.document["rulemap"]["nodes"]["1"]["id"]


def test_renamed_facts_rename_the_datapoints(spec_rules):
    text = json.dumps(spec_rules).replace("riser_height", "steigung").replace("tread_depth", "auftritt").replace(
        '"stair.steps"', '"stair.stufen"')
    conv = convert_rule(json.loads(text), RULE)
    assert set(conv.datapoints) >= {"stair__stufen", "stair__stufen__recorded"}
    assert set(conv.datapoints["stair__stufen"].fields) == {"steigung", "auftritt"}
    assert "3 * steigung" in requirement_expression(conv)


def test_must_not_negates_the_forbidden_state(spec_rules):
    rule_of(spec_rules)["modality"] = "must_not"
    conv = convert_rule(spec_rules, RULE)
    node = conv.document["rulemap"]["nodes"][conv.nodes[REQUIREMENT_PATH].key]
    assert node["operator"] == "NOT_AND" and conv.nodes[REQUIREMENT_PATH].role == "requirement"
    assert conv.nodes[REQUIREMENT_PATH + ".1"].role == "forbidden-state" and conv.nodes[REQUIREMENT_PATH + ".1"].expression


def test_the_rules_own_condition_joins_the_applicability(spec_rules):
    rule_of(spec_rules)["when"] = {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 600, "unit": "mm"}]}
    conv = convert_rule(spec_rules, RULE)
    cond = [n for n in conv.nodes.values() if n.role == "condition"]
    assert len(cond) == 1 and cond[0].path.startswith(APPLICABILITY_PATH + ".")
    assert "(stair__clear_width >= 600000)" in cond[0].expression


@pytest.mark.parametrize(("mutate", "construct"), [
    (lambda r: r["require"].update(op="count"), "count"),  # a number is not a condition
    (lambda r: r["require"]["args"][0]["args"][1].update(op="/"), "/"),  # division by a measured value
    (lambda r: r["require"]["args"][0]["args"][1].update(op="*"), "*"),  # (3h) * a: product of two measured values
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, {"value": 790, "unit": "m3"}), "quantity"),  # no grid for volumes
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, {"value": 790, "unit": "m2"}), "<="),  # area vs length
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, {"value": 790, "unit": "Cel"}), "quantity"),  # offset scale
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, {"value": 790, "unit": "s"}), "<="),  # time vs length
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, 790), "<="),  # dimensionless vs length
    (lambda r: r["require"]["args"][0]["args"].__setitem__(0, {"fact": "stair.clear_width"}), "outer fact in item predicate"),
    (lambda r: r["require"]["args"][0]["args"][1]["args"].__setitem__(1, {"fact": "$s.unknown"}), "undeclared fact"),
    (lambda r: r.__setitem__("require", {"evidence": "Nachweis", "assess": "geeignet"}), "evidence assess"),
    (lambda r: r.__setitem__("require", {"action": "prüfen", "within": {"value": 1, "unit": "a"}}), "action time limit"),
    (lambda r: r.__setitem__("require", {"op": "==", "args": [{"lookup": [{"fact": "stair.clear_width"}, 1], "table": {}}, 1]}),
     "lookup"),
    (lambda r: r.__setitem__("require", {"op": "==", "args": [{"cases": [], "else": 1}, 1]}), "cases"),
    (lambda r: r.update(modality="shall"), "modality shall"),
    (lambda r: r.update(exceptions=[{"when": True, "effect": "replace", "require": True},
                                    {"when": True, "effect": "replace", "require": False}]), "replace"),  # competing
    (lambda r: r.update(exceptions=[{"when": True, "effect": "alternative"}]), "alternative"),  # no `require`
    (lambda r: r.update(exceptions=[{"when": True, "effect": "suspend"}]), "effect suspend"),
])
def test_unsupported_semantics_are_reported_not_guessed(spec_rules, mutate, construct):
    mutate(rule_of(spec_rules))
    conv = convert_rule(spec_rules, RULE)
    assert not conv.supported and conv.document is None
    assert construct in [u.construct for u in conv.unsupported], conv.unsupported
    assert all(u.pointer.startswith("/") and u.reason for u in conv.unsupported)


def test_unsafe_numeric_bounds_are_refused(spec_rules):
    rule_of(spec_rules)["require"]["args"][0]["args"][1]["args"][0]["args"][0] = 10**4  # 10^4 * 10^12 µm > 2^53
    conv = convert_rule(spec_rules, RULE)
    assert [u.construct for u in conv.unsupported] == ["*"] and "2^53" in conv.unsupported[0].reason


def test_derogations_become_exception_nodes(spec_rules):
    base = {"type": "derogation", "subject": "stair", "text": "Gleichung (1) gilt nicht.", "effect": "not_applicable",
            "when": {"fact": "access_component.escape_route"}, "src": ["doc/c-5/c-5_2/c-5_2_2"]}
    spec_rules["rules"].append({**base, "id": "d-rule", "target": {"rule": RULE}})
    # an element target inside the formula has no node id: the model resolves it as ambiguous -> a person decides
    spec_rules["rules"].append({**base, "id": "d-elem", "target": {"element": "doc/c-5/c-5_2/c-5_2_2/f-1"}})
    conv = convert_rule(spec_rules, RULE)
    assert conv.supported, conv.unsupported
    changes = {c["origin"]: c for c in conv.plan["changes"]}
    assert changes["derogation d-rule"]["effect"] == "not_applicable"
    assert changes["derogation d-rule"]["applies"].startswith(APPLICABILITY_PATH + ".")  # inside NOT_OR(...)
    assert changes["derogation d-elem"]["effect"] == "review"
    assert changes["derogation d-elem"]["applies"].startswith("1.3.")  # NOT_OR of the review triggers
    assert conv.nodes["1.3"].role == "no-review"


def test_a_scope_for_condition_restricts_only_the_objects_it_names(spec_rules):
    spec_rules["scopes"][0]["for"] = {"fact": "access_component.powered"}
    conv = convert_rule(spec_rules, RULE)
    assert conv.supported, conv.unsupported
    roles = {n.role for n in conv.nodes.values()}
    assert {"scope-for", "scope-holds"} <= roles


def test_a_scope_about_another_object_is_decided_through_the_declared_relation():
    """A rule about shelves under a scope about depots (`shelf.depot`): the scope's conditions are read through the
    relation, and a shelf known to belong to no depot is not restricted. Evaluated against the oracle with the real
    engine in test_ruml_engine_differential."""
    ruleset = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
               "entities": {"shelf": {"label": "shelf"}, "depot": {"label": "depot"}},
               "facts": {"shelf.depot": {"label": "depot", "type": "relation", "items": "depot"},
                         "shelf.height": {"label": "height", "type": "quantity", "unit": "m"},
                         "depot.heated": {"label": "heated", "type": "boolean"}},
               "scopes": [{"id": "s-1", "governs": "document", "subject": "depot", "src": ["doc/a"], "text": "heated depots",
                           "when": {"fact": "depot.heated"}}],
               "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "shelf", "src": ["doc/b"], "text": "height",
                          "require": {"op": "<=", "args": [{"fact": "shelf.height"}, {"value": 2, "unit": "m"}]}}]}
    conv = convert_rule(ruleset, "r1")
    assert conv.supported, conv.unsupported
    assert conv.relation_targets == {"shelf.depot": "depot"}
    heated = next(dp for dp in conv.datapoints.values() if dp.fact == "depot.heated")
    assert heated.via == ("shelf.depot",)  # read from the shelf's depot, not from the shelf
    present = next(dp for dp in conv.datapoints.values() if dp.source == "relation")
    assert present.via == ("shelf.depot",)
    scope = next(n for n in conv.nodes.values() if n.role == "scope:s-1" and "über" in (n.label or ""))
    assert scope.operator == "OR"  # no depot recorded as none, or the scope holds for the depot


def test_unknown_rule_is_an_error(spec_rules):
    with pytest.raises(KeyError):
        convert_rule(spec_rules, "r-nope")


def rule(spec_rules: dict, rule_id: str) -> dict:
    return next(r for r in spec_rules["rules"] if r.get("id") == rule_id)


def leaves(conv) -> dict[str, str]:
    return {p: n.expression for p, n in conv.nodes.items() if n.expression}


def convert(spec_rules: dict, rule_id: str):
    conv = convert_rule(spec_rules, rule_id)
    assert conv.supported, conv.unsupported
    return conv


def test_known_is_never_unknown(spec_rules):
    conv = convert(spec_rules, "r-4.1.2")
    known = conv.nodes[REQUIREMENT_PATH + ".1"].expression
    assert known == "($exists(access_component__usage_class) ? true : false)"  # no `null` branch


def test_known_of_a_collection_reads_its_recorded_flag(spec_rules):
    rule(spec_rules, "r-4.1.2")["require"]["args"][0] = {"op": "known", "args": [{"fact": "access_component.damages"}]}
    conv = convert(spec_rules, "r-4.1.2")
    assert conv.nodes[REQUIREMENT_PATH + ".1"].expression == \
        "(($exists(access_component__damages__recorded) and access_component__damages__recorded = true) ? true : false)"


def test_in_and_not_in_compare_with_every_listed_value(spec_rules):
    conv = convert(spec_rules, "r-4.1.2")
    expr = conv.nodes[REQUIREMENT_PATH + ".2"].expression
    assert '(access_component__usage_class = "T1") or (access_component__usage_class = "T2")' in expr
    rule(spec_rules, "r-4.1.2")["require"]["args"][1]["op"] = "not_in"
    assert "$not(((access_component__usage_class" in convert(spec_rules, "r-4.1.2").nodes[REQUIREMENT_PATH + ".2"].expression
    rule(spec_rules, "r-4.1.2")["require"]["args"][1]["args"][1] = []
    assert "? $not(false) : null" in convert(spec_rules, "r-4.1.2").nodes[REQUIREMENT_PATH + ".2"].expression


def test_judgement_is_a_review_leaf(spec_rules):
    conv = convert(spec_rules, "r-9.2.2")
    node = conv.nodes[REQUIREMENT_PATH + ".2"]
    assert node.expression == "null" and node.review and node.review.startswith("judgement: ")
    raw = conv.document["rulemap"]["nodes"][node.key]
    assert raw["metadata"]["odos"]["review"] == node.review


def test_evidence_reads_presence_and_every_stated_item(spec_rules):
    conv = convert(spec_rules, "r-6.2.3")
    ids = {d.id for d in conv.datapoints.values() if d.source.startswith("evidence")}
    assert ids == {"ev_zugangsfreigabe", "ev_zugangsfreigabe__st_verantwortliche_person", "ev_zugangsfreigabe__st_datum"}
    expr = conv.nodes[REQUIREMENT_PATH].expression
    assert expr.startswith("(($exists(ev_zugangsfreigabe)) ? ((ev_zugangsfreigabe = false) ? false :")
    assert expr.endswith(": null)")


def test_actions_are_boolean_records(spec_rules):
    conv = convert(spec_rules, "r-1.3")
    (dp,) = [d for d in conv.datapoints.values() if d.source == "action"]
    assert dp.kind == "boolean" and dp.id.startswith("act_")
    assert conv.modality == "must_not" and conv.nodes[REQUIREMENT_PATH].role == "requirement"


def test_angles_and_durations_use_their_declared_grids(spec_rules):
    assert resolution_for("deg").label == "udeg" and resolution_for("s").label == "us"
    angle = convert(spec_rules, "r-5.1.2")
    assert angle.datapoints["stair__pitch_angle"].resolution.label == "udeg"
    duration = convert(spec_rules, "r-8.1.2")
    assert duration.nodes[REQUIREMENT_PATH].expression == \
        "(($exists(gate__closing_time)) ? ((0 < gate__closing_time) and (gate__closing_time <= 4500000)) : null)"


def test_rational_constants_are_kept_exact_by_cross_multiplication(spec_rules):
    # g_min = max(360 mm, 0.15 * H_P) is a derived fact (definition with `means`); 0.15 = 3/20
    conv = convert(spec_rules, "r-7.3.1")
    expr = conv.nodes[REQUIREMENT_PATH].expression
    assert "(20 * guard__obstacle_clearance) >= (((20 * 360000) >= (3 * guard__platform_height))" in expr
    assert "0.15" not in expr and "." not in expr.replace("$exists", "")


def test_a_lookup_becomes_a_choice_over_the_table_rows(spec_rules):
    conv = convert(spec_rules, "r-5.1.1")
    expr = next(e for e in leaves(conv).values() if "1190000" in e)
    assert '(access_component__usage_class = "T1") ? (stair__clear_width >= 870000)' in expr
    assert '(access_component__usage_class = "T3") ? (stair__clear_width >= 1190000) : null' in expr  # a key not in the table


def test_min_and_max_need_a_recorded_non_empty_complete_collection(spec_rules):
    expr = convert(spec_rules, "r-5.2.3").nodes[REQUIREMENT_PATH].expression
    assert expr.startswith("((($exists(stair__steps__recorded) and stair__steps__recorded = true) and "
                           "($count(stair__steps) > 0) and ($count(stair__steps[$not(($exists(riser_height)))]) = 0)) ?")
    assert "($max(stair__steps.(riser_height)) - $min(stair__steps.(riser_height))) <= 6000" in expr


def test_count_of_a_predicate_needs_every_item_decided(spec_rules):
    rule(spec_rules, "r-9.2.1")["require"]["args"][0]["args"][0]["args"] = [
        {"op": "<=", "args": [{"fact": "$r.closing_time"}, {"value": 4.5, "unit": "s"}]}]
    expr = convert(spec_rules, "r-9.2.1").nodes[REQUIREMENT_PATH + ".1"].expression
    assert "$count(gate__test_repetitions[$not((($exists(closing_time) and (closing_time <= 4500000)) or " \
           "($exists(closing_time) and $not((closing_time <= 4500000)))))]) = 0" in expr


def test_items_are_decided_per_condition_not_only_when_complete(spec_rules):
    # all s: (h <= 195 mm and a >= 250 mm): an item with a too high riser is false even if its tread is missing
    rule(spec_rules, "r-5.2.2")["require"]["args"] = [{"op": "and", "args": [
        {"op": "<=", "args": [{"fact": "$s.riser_height"}, {"value": 195, "unit": "mm"}]},
        {"op": ">=", "args": [{"fact": "$s.tread_depth"}, {"value": 250, "unit": "mm"}]}]}]
    expr = convert(spec_rules, "r-5.2.2").nodes[REQUIREMENT_PATH].expression
    assert "[(($exists(riser_height) and $not((riser_height <= 195000))) or ($exists(tread_depth) and " \
           "$not((tread_depth >= 250000))))]" in expr


def test_a_product_of_two_measured_values_is_still_refused(spec_rules):
    rule(spec_rules, "r-8.1.2")["require"]["args"][1] = {"op": "*", "args": [{"fact": "gate.closing_time"}, {"fact": "gate.closing_time"}]}
    conv = convert_rule(spec_rules, "r-8.1.2")
    assert [u.construct for u in conv.unsupported] == ["*"]


def test_an_alternative_with_a_cancelling_exception_keeps_both(spec_rules):
    conv = convert(spec_rules, "r-8.1.1")
    (alt,) = conv.plan["changes"]
    assert alt["effect"] == "alternative" and alt["require"]
    applies = conv.nodes[alt["applies"]]
    assert applies.role == "change-applies" and len(applies.children) == 2  # when, NOT_OR(nested whens)
    assert conv.nodes[applies.children[1]].role == "change-cancels"
    assert conv.nodes[REQUIREMENT_PATH].role == "requirement"
    assert conv.nodes[REQUIREMENT_PATH + ".1"].role == "with-alternatives"  # OR(require, AND(applies, alternative))


def test_not_applicable_exceptions_join_the_applicability(spec_rules):
    rule(spec_rules, "r-5.2.2")["exceptions"] = [{"when": {"fact": "stair.single_person_access"}, "effect": "not_applicable"}]
    conv = convert(spec_rules, "r-5.2.2")
    (na,) = conv.plan["changes"]
    assert na["applies"].startswith(APPLICABILITY_PATH + ".") and na["require"] is None
    assert na["applies"] not in conv.plan["applicability"]  # assembled first, before applicability (§4.6)


def test_a_replacement_keeps_the_old_and_the_new_requirement(spec_rules):
    rule(spec_rules, "r-5.1.2")["exceptions"] = [{"when": {"fact": "stair.single_person_access"}, "effect": "replace",
                                                   "require": {"op": "<=", "args": [{"fact": "stair.pitch_angle"}, {"value": 45, "unit": "deg"}]}}]
    conv = convert(spec_rules, "r-5.1.2")
    (rep,) = conv.plan["changes"]
    assert rep["effect"] == "replace" and "45000000" in conv.nodes[rep["require"]].expression
    assert "24000000" in conv.nodes[conv.plan["base"]].expression  # the original stays for objects it applies to
    assert [conv.nodes[c].role for c in conv.nodes[REQUIREMENT_PATH + ".1"].children] == ["replaced", "kept", "consensus"]


def test_review_exceptions_get_their_own_node(spec_rules):
    rule(spec_rules, "r-5.2.2")["exceptions"] = [{"when": {"fact": "stair.single_person_access"}, "effect": "review"}]
    conv = convert(spec_rules, "r-5.2.2")
    assert conv.nodes[REVIEW_PATH].role == "no-review"
    assert conv.document["rulemap"]["nodes"]["1"]["metadata"]["odos"]["statusFrom"] == ["1.1", "1.2", "1.3"]


def test_a_derogation_for_a_narrower_subject_tests_the_object_type(spec_rules):
    """Phase 3.1: a change scoped to a subtype of the rule's subject applies only to objects of that subtype. Whether an
    object is one is an `entity` datapoint the binding answers from the mapping (unknown for a coarse classification)."""
    spec_rules["rules"].append({"id": "d-x", "type": "derogation", "subject": "stair", "target": {"rule": "r-4.1.2"},
                                "effect": "not_applicable", "when": True, "src": ["doc/c-9"]})
    conv = convert_rule(spec_rules, "r-4.1.2")
    assert conv.supported and len(conv.plan["changes"]) == 1
    dp = conv.datapoints["is_stair"]
    assert (dp.source, dp.ref, dp.kind) == ("entity", "stair", "boolean")


def test_a_derogation_for_an_unrelated_subject_does_not_change_the_rule(spec_rules):
    spec_rules["rules"].append({"id": "d-x", "type": "derogation", "subject": "stair_ladder", "target": {"rule": "r-5.2.2"},
                                "effect": "not_applicable", "when": True, "src": ["doc/c-9"]})
    assert convert(spec_rules, "r-5.2.2").plan["changes"] == []


def test_a_node_derogation_changes_only_that_node(spec_rules):
    rule(spec_rules, "r-5.2.2")["require"]["id"] = "n-1"
    spec_rules["rules"].append({"id": "d-x", "type": "derogation", "subject": "stair", "target": {"rule": "r-5.2.2", "node": "n-1"},
                                "effect": "alternative", "when": {"fact": "stair.single_person_access"},
                                "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 900, "unit": "mm"}]},
                                "src": ["doc/c-9"]})
    conv = convert(spec_rules, "r-5.2.2")
    assert conv.plan["changes"] == []  # encoded in the tree (Kleene), not assembled
    assert "geändert durch derogation d-x" in conv.nodes[REQUIREMENT_PATH].label
    assert {"alternative-option", "change-applies"} <= {n.role for n in conv.nodes.values()}


def test_should_and_may_keep_the_same_tree(spec_rules):
    must = convert(spec_rules, "r-5.2.2")
    for modality in ("should", "may"):
        rule(spec_rules, "r-5.2.2")["modality"] = modality
        conv = convert(spec_rules, "r-5.2.2")
        assert conv.plan["modality"] == modality
        assert leaves(conv) == leaves(must)


def test_a_rule_reference_reads_the_related_object(spec_rules):
    conv = convert(spec_rules, "r-7.2.1")
    assert conv.relation_targets == {"guard.edge": "edge"}
    via = {d.id for d in conv.datapoints.values() if d.via == ("guard.edge",)}
    assert {"via_guard__edge__present", "via_guard__edge__edge__platform_height", "via_guard__edge__edge__closed_wall"} <= via
    assert any(n.role == "ref-applicability" for n in conv.nodes.values())


def test_met_keeps_an_undecided_applicability_unknown(spec_rules):
    conv = convert(spec_rules, "r-8.1.1")
    met = [n for n in conv.nodes.values() if n.role == "rule-met-unknown"]
    assert len(met) == 2  # r-8.1.2 for the gate, r-8.1.3 for the sliding lock


def test_recursive_rule_references_are_refused(spec_rules):
    rule(spec_rules, "r-7.1.1")["when"] = {"rule": "r-7.2.1", "is": "applicable", "for": "edge.guard"}
    spec_rules["facts"]["edge.guard"] = {"type": "relation", "items": "guard"}
    conv = convert_rule(spec_rules, "r-7.2.1")
    assert "recursive rule reference" in [u.construct for u in conv.unsupported]


def test_a_derived_fact_that_refers_to_itself_is_refused(spec_rules):
    definition = next(r for r in spec_rules["rules"] if r.get("defines") == "guard.g_min")
    definition["means"] = {"op": "+", "args": [{"fact": "guard.g_min"}, {"value": 1, "unit": "mm"}]}
    conv = convert_rule(spec_rules, "r-7.3.1")
    assert [u.construct for u in conv.unsupported] == ["cycle"]


def test_every_fts1_requirement_converts_deterministically(spec_rules):
    ids = [r["id"] for r in spec_rules["rules"] if r.get("type") == "requirement"]
    first = {i: convert_rule(spec_rules, i) for i in ids}
    assert all(c.supported for c in first.values()), {i: c.unsupported for i, c in first.items() if not c.supported}
    second = {i: convert_rule(json.loads(json.dumps(spec_rules)), i) for i in ids}
    assert {i: c.document_sha256 for i, c in first.items()} == {i: c.document_sha256 for i, c in second.items()}


@pytest.mark.parametrize("rule_id", ["r-5.2.3", "r-9.2.1"])
def test_aggregate_leaves_pass_the_safety_check(spec_rules, rule_id):
    conv = convert(spec_rules, rule_id)
    assert all(e.count("(") == e.count(")") for e in leaves(conv).values())


def test_the_synthetic_derogations_resolve_as_intended(spec_rules):
    from .differential import with_synthetic_changes

    ruleset = with_synthetic_changes(spec_rules)
    origins = {rid: sorted((c["origin"], c["effect"]) for c in convert(ruleset, rid).plan["changes"])
               for rid in ("r-5.1.2", "r-5.2.1", "r-6.1.1", "r-6.1.3", "r-7.1.1", "r-8.1.2")}
    assert origins == {
        "r-5.1.2": [("derogation d-s3", "replace")],
        "r-5.2.1": [("derogation d-s4", "review")],
        "r-6.1.1": [("derogation d-s9", "not_applicable")],  # element target
        "r-6.1.3": [("derogation d-s1", "not_applicable"), ("derogation d-s2", "alternative")],
        "r-7.1.1": [("derogation d-s7", "not_applicable")],
        "r-8.1.2": [("derogation d-s8", "alternative")],
    }


SERIES = {"gate.closing_time": Realisation("series")}


SLOW = {"op": ">", "args": [{"fact": "gate.closing_time"}, {"value": 4.5, "unit": "s"}]}


FAST = {"op": "<=", "args": [{"fact": "gate.closing_time"}, {"value": 4.5, "unit": "s"}]}


def add(ruleset: dict, rule_id: str, **rule) -> dict:
    ruleset["rules"].append({"id": rule_id, "type": "requirement", "modality": "must", "src": ["synthetic"], **rule})
    return ruleset


def constructs(conv) -> list[str]:
    return [u.construct for u in conv.unsupported]


def test_a_series_is_read_per_measurement(spec_rules):
    conv = convert_rule(spec_rules, "r-8.1.2", realisations=SERIES)
    assert conv.supported and conv.realised == {"gate.closing_time": "series"}
    parts = {d.id: (d.kind, d.part) for d in conv.datapoints.values()}
    assert parts == {"gate__closing_time__series": ("collection", "series"),
                     "gate__closing_time__series__recorded": ("recorded", "series")}
    leaf = conv.nodes["1.2"].expression
    # holds for every run: false as soon as one run violates it, unknown while a run is undecided, unknown with no run
    assert "$count(gate__closing_time__series) > 0" in leaf
    assert leaf.index("? false") < leaf.index("? null : true")


def test_a_forbidden_state_on_a_series_is_checked_for_some_measurement(spec_rules):
    conv = convert_rule(add(spec_rules, "t-slow", modality="must_not", subject="gate", require=SLOW), "t-slow", realisations=SERIES)
    assert conv.supported
    leaf = conv.nodes["1.2.1"].expression  # NOT_AND over the forbidden state: the state holds for SOME run
    assert leaf.index("? true") < leaf.index("? null : false")


@pytest.mark.parametrize(("op", "polarity", "supported"), [
    ("and", "must", True),       # every run fast and every run fast again: the quantifier distributes over AND
    ("or", "must", False),       # (every run in A) or (every run in B) != every run in (A or B)
    ("or", "must_not", True),    # NOT(A or B) for every run = NOT A and NOT B: SOME run in A or B
    ("and", "must_not", False),
])
def test_a_series_may_repeat_only_where_the_quantifier_distributes(spec_rules, op, polarity, supported):
    other = {"op": ">", "args": [{"fact": "gate.closing_time"}, {"value": 0.5, "unit": "s"}]}
    rule = add(spec_rules, "t-two", modality=polarity, subject="gate", require={"op": op, "args": [FAST, other]})
    conv = convert_rule(rule, "t-two", realisations=SERIES)
    assert conv.supported is supported, conv.unsupported
    if not supported:
        assert constructs(conv) == ["series"] and "several operands" in conv.unsupported[0].reason


def test_a_series_in_a_condition_is_refused(spec_rules):
    conv = convert_rule(add(spec_rules, "t-when", subject="gate", when=SLOW, require={"op": "known", "args": [{"fact": "gate.test_repetitions"}]}),
                        "t-when", realisations=SERIES)
    assert constructs(conv) == ["series"] and conv.document is None
    assert "applicability per measurement is not defined" in conv.unsupported[0].reason


def test_a_series_cannot_be_asked_whether_it_is_known(spec_rules):
    conv = convert_rule(add(spec_rules, "t-known", subject="gate", require={"op": "known", "args": [{"fact": "gate.closing_time"}]}),
                        "t-known", realisations=SERIES)
    assert constructs(conv) == ["known"]


def test_without_a_realisation_the_fact_is_one_value(spec_rules):
    conv = convert_rule(spec_rules, "r-8.1.2")
    assert conv.supported and conv.realised == {}
    assert [d.id for d in conv.datapoints.values()] == ["gate__closing_time"]


def test_a_difference_reads_two_exact_operands(spec_rules):
    conv = convert_rule(spec_rules, "r-7.2.1", realisations={"guard.height": Realisation("difference")})
    assert conv.supported
    ops = {d.part: d for d in conv.datapoints.values() if d.fact == "guard.height"}
    assert set(ops) == {"minuend", "subtrahend"}
    assert ops["minuend"].resolution == ops["subtrahend"].resolution  # integers at one scale: the difference is exact
    assert "guard__height__minuend - guard__height__subtrahend" in conv.nodes["1.2"].expression.replace("(", "").replace(")", "")


def test_non_empty_counts_in_the_document(spec_rules):
    conv = convert_rule(spec_rules, "r-7.1.1", realisations={"edge.guard_assigned": Realisation("nonEmpty")})
    assert conv.supported
    assert {d.part for d in conv.datapoints.values() if d.fact == "edge.guard_assigned"} == {"items"}


def test_all_of_is_an_and_operator_over_recorded_booleans(spec_rules):
    spec_rules["facts"]["gate.certified"] = {"label": "certified (synthetic)", "type": "boolean"}
    conv = convert_rule(add(spec_rules, "t-cert", subject="gate", require={"fact": "gate.certified"}), "t-cert",
                        realisations={"gate.certified": Realisation("allOf", 2)})
    assert conv.supported and conv.nodes["1.2"].operator == "AND"
    assert [n.expression.count("gate__certified__op") > 0 for k, n in conv.nodes.items() if k.startswith("1.2.")] == [True, True]


def test_a_realised_fact_is_refused_where_it_cannot_be_computed(spec_rules):
    bad_kind = convert_rule(spec_rules, "r-7.2.1", realisations={"guard.height": Realisation("nonEmpty")})
    assert constructs(bad_kind) == ["nonEmpty"]
    with pytest.raises(ValueError):
        Realisation("allOf", 1)
    with pytest.raises(ValueError):
        Realisation("average")


def dated(spec_rules: dict) -> dict:
    spec_rules["facts"].update({"gate.installed_on": {"label": "installed (synthetic)", "type": "date"},
                                "gate.inspected_on": {"label": "inspected (synthetic)", "type": "date"}})
    return spec_rules


@pytest.mark.parametrize(("require", "ok"), [
    ({"op": ">=", "args": [{"fact": "gate.installed_on"}, {"date": "2027-01-20"}]}, True),
    ({"op": "<", "args": [{"fact": "gate.installed_on"}, {"fact": "gate.inspected_on"}]}, True),
    ({"op": "<=", "args": [{"op": "-", "args": [{"fact": "gate.inspected_on"}, {"fact": "gate.installed_on"}]}, {"duration": "P2W"}]}, True),
    ({"op": ">=", "args": [{"fact": "gate.inspected_on"}, {"op": "+", "args": [{"fact": "gate.installed_on"}, {"duration": "P14D"}]}]}, True),
    ({"op": "<=", "args": [{"op": "-", "args": [{"fact": "gate.inspected_on"}, {"fact": "gate.installed_on"}]}, {"duration": "P1Y"}]}, False),
    ({"op": "<=", "args": [{"op": "-", "args": [{"fact": "gate.inspected_on"}, {"fact": "gate.installed_on"}]}, {"duration": "P6M"}]}, False),
    ({"op": "<=", "args": [{"op": "-", "args": [{"fact": "gate.inspected_on"}, {"fact": "gate.installed_on"}]}, {"duration": "PT12H"}]}, False),
    ({"op": ">=", "args": [{"op": "+", "args": [{"fact": "gate.inspected_on"}, {"fact": "gate.installed_on"}]}, {"date": "2027-01-20"}]}, False),
    ({"op": ">=", "args": [{"fact": "gate.installed_on"}, {"date": "2027-02-30"}]}, False),
    ({"op": ">=", "args": [{"fact": "gate.installed_on"}, {"value": 3, "unit": "s"}]}, False),
])
def test_dates_are_exact_and_calendar_durations_are_refused(spec_rules, require, ok):
    conv = convert_rule(add(dated(spec_rules), "t-date", subject="gate", require=require), "t-date")
    assert conv.supported is ok, conv.unsupported


def test_a_date_literal_is_a_day_number(spec_rules):
    conv = convert_rule(add(dated(spec_rules), "t-date", subject="gate",
                            require={"op": ">=", "args": [{"fact": "gate.installed_on"}, {"date": "2027-01-20"}]}), "t-date")
    assert "gate__installed_on >= 20838" in conv.nodes["1.2"].expression  # 2027-01-20 is day 20838 after 1970-01-01
    assert conv.datapoints["gate__installed_on"].kind == "date"


@pytest.mark.parametrize(("limits", "reason"), [
    (Limits(max_nodes=5), "more than 5 nodes"),
    (Limits(max_leaf_chars=40), "exceeds 40"),
    (Limits(max_datapoints=2), "more than 2 datapoints"),
    (Limits(max_document_bytes=1000), "more than 1000"),
    (Limits(max_reference_depth=0), "reference"),
    (Limits(max_enumerated_changes=0), "more than 0"),
])
def test_every_limit_refuses_the_rule(spec_rules, limits, reason):
    conv = convert_rule(spec_rules, "r-8.1.1", limits=limits)
    assert not conv.supported and conv.document is None and conv.document_sha256 is None
    assert any(u.construct in ("limit", "rule reference") and reason in u.reason for u in conv.unsupported), conv.unsupported


def test_the_default_limits_admit_every_fts1_rule(spec_rules):
    for rule in spec_rules["rules"]:
        if rule["type"] == "requirement":
            assert convert_rule(spec_rules, rule["id"], limits=DEFAULT_LIMITS).supported, rule["id"]


def spanned(spec_rules: dict, require: dict) -> object:
    spec_rules["facts"]["gate.service_life"] = {"label": "service life (synthetic)", "type": "quantity", "unit": "a"}
    return convert_rule(add(spec_rules, "t-span", subject="gate", require=require), "t-span",
                        realisations={"gate.service_life": Realisation("calendarSpan")})


@pytest.mark.parametrize(("constant", "months"), [({"value": 10, "unit": "a"}, 120), ({"value": 0.5, "unit": "a"}, 6),
                                                  ({"value": 18, "unit": "month"}, 18), ({"value": 2, "unit": "year"}, 24)])
def test_a_calendar_span_is_compared_in_whole_months(spec_rules, constant, months):
    conv = spanned(spec_rules, {"op": "<", "args": [constant, {"fact": "gate.service_life"}]})  # constant first: flipped
    assert conv.supported, conv.unsupported
    assert f"gate__service_life__start_month + {months})" in conv.nodes["1.2"].expression
    assert {d.part for d in conv.datapoints.values()} == {"start:month", "start:day", "end:month", "end:day", "end:last"}


@pytest.mark.parametrize(("require", "reason"), [
    ({"op": ">=", "args": [{"fact": "gate.service_life"}, {"value": 1.05, "unit": "a"}]}, "whole number of calendar months"),
    ({"op": ">=", "args": [{"fact": "gate.service_life"}, {"value": 365, "unit": "d"}]}, "never compared with a fixed length"),
    ({"op": ">=", "args": [{"op": "+", "args": [{"fact": "gate.service_life"}, {"value": 1, "unit": "a"}]}, {"value": 10, "unit": "a"}]},
     "compared directly"),
    ({"op": ">=", "args": [{"fact": "gate.service_life"}, {"fact": "gate.service_life"}]}, "only be compared with a constant"),
])
def test_a_calendar_span_is_refused_outside_a_direct_comparison(spec_rules, require, reason):
    conv = spanned(spec_rules, require)
    assert not conv.supported and reason in conv.unsupported[0].reason, conv.unsupported
