"""Twin binding (explicit bindings 1.0/1.1): exact values, value maps, recorded lists, relations, byType, derivations,
evidence and open-world aggregates; bad data is withheld, never guessed."""

from __future__ import annotations

import copy
from decimal import Decimal
import json

from odos.validation.ruml.binding import _ABSENT, _read, _Refused, bind_object, check_twin, FactBinding, load_twin, parse_binding, subject_objects, TwinIndex, TwinTooLarge, validate_inputs
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.errors import InvalidBinding, InvalidInputs
import pytest


RULE = "r-5.2.2"


@pytest.fixture
def conv(spec_rules):
    return convert_rule(spec_rules, RULE)


def bind(conv, binding, spec_rules, objects):
    stair = next(o for o in objects if o["@type"] == "ModelStair")
    bound = bind_object(conv, binding, TwinIndex(objects), stair, spec_rules["entities"])
    validate_inputs(conv, bound.inputs)
    return bound


def codes(bound):
    return [(i.datapoint, i.code, i.item) for i in bound.issues]


def test_the_real_twin_binds_exactly(conv, binding, spec_rules, twin03):
    stair = next(o for o in twin03 if o["@id"] == "ModelStair/stair-1")
    bound = bind_object(conv, binding, TwinIndex(twin03), stair, spec_rules["entities"])
    assert bound.issues == []
    assert bound.inputs["access_component__purpose"] == "Wartungszugang"
    assert bound.inputs["access_component__powered"] is False and bound.inputs["access_component__escape_route"] is False
    assert bound.inputs["stair__steps__recorded"] is True
    assert bound.inputs["stair__steps"][0] == {"riser_height": 172_000, "tread_depth": 310_000}
    ev = bound.evidence["stair__steps"]
    assert ev["path"] == ["steps"] and ev["items"][0] == {"ref": "StairStep/stair-1-step-01", "values": {"riser_height": 172, "tread_depth": 310}}
    assert bound.evidence["access_component__purpose"]["sources"] == ["ModelStair/stair-1", "AccessClassification/stair-1-classification"]


def test_decimal_values_stay_exact(conv, binding, spec_rules, make_stair):
    bound = bind(conv, binding, spec_rules, make_stair("s", [("170.7", "277.9")]))
    assert bound.inputs["stair__steps"] == [{"riser_height": 170_700, "tread_depth": 277_900}]


def test_values_finer_than_the_resolution_are_withheld_not_rounded(conv, binding, spec_rules, make_stair):
    bound = bind(conv, binding, spec_rules, make_stair("s", [("170.7", "277.8999999")]))
    assert bound.inputs["stair__steps"] == [{"riser_height": 170_700}]
    assert codes(bound) == [("stair__steps", "refused_number", 0)]


@pytest.mark.parametrize(("steps", "expected_items", "issue"), [
    ([(172, "300")], [{"riser_height": 172_000}], "refused_number"),  # the text "300" where a number is required
    ([(True, 300)], [{"tread_depth": 300_000}], "refused_number"),
    ([(10**13, 300)], [{"tread_depth": 300_000}], "refused_number"),  # outside the safe bound
])
def test_nested_field_types_are_validated(conv, binding, spec_rules, make_stair, steps, expected_items, issue):
    objects = make_stair("s", [(1, 1)])
    step = next(o for o in objects if o["@type"] == "StairStep")
    step["rise_mm"], step["tread_mm"] = steps[0]
    bound = bind(conv, binding, spec_rules, objects)
    assert bound.inputs["stair__steps"] == expected_items
    assert codes(bound) == [("stair__steps", issue, 0)]


def test_an_empty_recorded_list_differs_from_a_missing_list(conv, binding, spec_rules, make_stair):
    empty = bind(conv, binding, spec_rules, make_stair("a", []))
    assert empty.inputs["stair__steps"] == [] and empty.inputs["stair__steps__recorded"] is True
    missing = bind(conv, binding, spec_rules, make_stair("b", None))
    assert "stair__steps" not in missing.inputs and "stair__steps__recorded" not in missing.inputs
    assert missing.issues == []


def test_a_step_list_that_is_not_a_list_is_withheld(conv, binding, spec_rules, make_stair):
    bound = bind(conv, binding, spec_rules, make_stair("s", "not a list"))
    assert "stair__steps" not in bound.inputs and codes(bound) == [("stair__steps", "wrong_type", None)]


def test_unresolved_and_foreign_items_become_unknown_items(conv, binding, spec_rules, make_stair):
    objects = make_stair("s", [(172, 300)])
    stair = objects[0]
    objects.append({"@type": "GuardOpening", "@id": "GuardOpening/x"})
    stair["steps"] = stair["steps"] + ["StairStep/missing", "GuardOpening/x"]
    bound = bind(conv, binding, spec_rules, objects)
    assert bound.inputs["stair__steps"] == [{"riser_height": 172_000, "tread_depth": 300_000}, {}, {}]
    assert codes(bound) == [("stair__steps", "missing_reference", 1), ("stair__steps", "wrong_item_type", 2)]


def test_unmapped_enum_values_and_dangling_references_are_reported(conv, binding, spec_rules, make_stair):
    bound = bind(conv, binding, spec_rules, make_stair("s", [(172, 300)], purpose="cargo_lift"))
    assert "access_component__purpose" not in bound.inputs
    assert ("access_component__purpose", "unmapped_value", None) in codes(bound)
    objects = make_stair("t", [(172, 300)], classification=False)
    objects[0]["classification"] = "AccessClassification/nowhere"
    bound = bind(conv, binding, spec_rules, objects)
    assert {c for _, c, _ in codes(bound)} == {"missing_reference"}


def test_an_unbound_fact_is_reported(conv, binding_data, spec_rules, make_stair):
    del binding_data["facts"]["step.tread_depth"]
    bound = bind(conv, parse_binding(binding_data), spec_rules, make_stair("s", [(172, 300)]))
    assert bound.inputs["stair__steps"] == [{"riser_height": 172_000}]
    assert ("stair__steps", "unbound", 0) in codes(bound)


@pytest.mark.parametrize("bad", [
    {"bindingVersion": "2.0", "entities": {}, "facts": {}},
    {"bindingVersion": "1.0", "entities": {"stair": "ModelStair"}, "facts": {}},
    {"bindingVersion": "1.0", "entities": {}, "facts": {"a.b": {"path": []}}},
    {"bindingVersion": "1.0", "entities": {}, "facts": {"a.b": {"path": ["x"], "scale": 3}}},
    {"bindingVersion": "1.0", "entities": {}, "facts": {}, "extra": 1},
])
def test_malformed_bindings_are_rejected(bad):
    with pytest.raises(InvalidBinding):
        parse_binding(bad)


@pytest.mark.parametrize(("inputs", "message"), [
    ({"stair__steps": []}, "recorded flag"),
    ({"stair__steps__recorded": True}, "is missing"),
    ({"stair__steps": [{"riser_height": 1.5}], "stair__steps__recorded": True}, "whole number"),
    ({"stair__steps": [{"riser_height": True}], "stair__steps__recorded": True}, "whole number"),
    ({"stair__steps": [{"height": 1}], "stair__steps__recorded": True}, "undeclared fields"),
    ({"stair__steps": [{"riser_height": 2**60}], "stair__steps__recorded": True}, "safe bound"),
    ({"access_component__powered": "no"}, "boolean"),
    ({"nope": 1}, "undeclared datapoints"),
])
def test_validate_inputs_rejects_malformed_inputs(conv, inputs, message):
    with pytest.raises(InvalidInputs, match=message):
        validate_inputs(conv, inputs)


def test_subject_objects_selects_the_rules_subject(binding_data, spec_rules, twin03):
    binding_data["entities"]["access_component"] = ["GenericAccess"]
    binding_data.pop("exactTypes", None)
    found = subject_objects(parse_binding(binding_data), twin03 + [{"@type": "GenericAccess", "@id": "GenericAccess/g"}],
                            spec_rules["entities"], "stair")
    assert [(o["@id"], ok) for o, _, ok in found] == [(f"ModelStair/stair-{i}", True) for i in range(1, 6)] + [("GenericAccess/g", False)]


GOOD = [{"@id": "A/1", "@type": "A"}, {"@id": "A/2", "@type": "A", "x": 1}]


def test_check_twin_accepts_terminusdb_documents_and_refuses_everything_else():
    assert check_twin(GOOD) == GOOD
    for bad in ({"@id": "A/1", "@type": "A"}, "text", [1, 2], [{"@id": "A/1"}], [{"@type": "A"}], [{"@id": 1, "@type": "A"}]):
        with pytest.raises(ValueError):
            check_twin(bad)


def test_check_twin_refuses_a_twin_beyond_the_object_limit_with_its_own_error():
    with pytest.raises(TwinTooLarge, match="more than the limit 1"):
        check_twin(GOOD, max_objects=1)
    assert issubclass(TwinTooLarge, ValueError)


def test_load_twin_applies_the_same_rules_and_keeps_decimals_exact(tmp_path):
    good = tmp_path / "twin.json"
    good.write_text(json.dumps([{"@id": "A/1", "@type": "A", "height": 1.10}]), encoding="utf-8")
    assert load_twin(good)[0]["height"] == Decimal("1.1")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"@type": "A"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="@id and @type"):
        load_twin(bad)
    with pytest.raises(TwinTooLarge):
        load_twin(good, max_objects=0)
    with pytest.raises(ValueError, match="more than the limit"):
        load_twin(good, max_bytes=3)


def twin(**changes) -> list[dict]:
    objects = {
        "C": {"@type": "AccessClassification", "@id": "C", "purpose": "maintenance_access", "drive": "non_powered",
              "model_category": "permanent_access", "use_class": "T2", "evidence_id": "ev-c"},
        "P": {"@type": "MaintenancePlatform", "@id": "P", "classification": "C", "height_above_datum_mm": 2400,
              "surface_proof": "SP", "maintenance_marking": "colour_code_only"},
        "SP": {"@type": "SurfaceSuitabilityProof", "@id": "SP", "proof_kind": "object_specific_test", "identifier": "sp-1"},
        "E": {"@type": "PlatformEdge", "@id": "E", "platform": "P", "boundary": "open", "guardrails": ["G"]},
        "G": {"@type": "Guardrail", "@id": "G", "edge": "E", "top_elevation_mm": 3500, "standing_surface_elevation_mm": 2400},
        "S": {"@type": "GuardrailPassage", "@id": "S", "guardrail": "G", "serves_material_transfer": True, "serves_personnel": False,
              "self_closing_leaf": "L", "barrier_pair": "BP"},
        "L": {"@type": "SelfClosingLeaf", "@id": "L", "test_runs": ["R1", "R2", "R3"]},
        "R1": {"@type": "ClosingTestRun", "@id": "R1", "closing_time_s": Decimal("3.0")},
        "R2": {"@type": "ClosingTestRun", "@id": "R2", "closing_time_s": Decimal("3.0")},
        "R3": {"@type": "ClosingTestRun", "@id": "R3", "closing_time_s": Decimal("3.00")},
        "BP": {"@type": "BarrierPair", "@id": "BP", "interlock_proof": "IP"},
        "IP": {"@type": "InterlockProof", "@id": "IP", "interlock_kind": "pair_specific_test", "proves_pair": "BP"},
    }
    for oid, change in changes.items():
        if change is None:
            del objects[oid]
        else:
            objects[oid] = {k: v for k, v in {**objects[oid], **change}.items() if v is not None}
    return list(objects.values())


def bind_rule(spec_rules, binding, rule_id, object_id, objects):
    conv = convert_rule(spec_rules, rule_id)
    assert conv.supported, conv.unsupported
    index = TwinIndex(objects)
    bound = bind_object(conv, binding, index, index.objects[object_id], spec_rules["entities"])
    validate_inputs(conv, bound.inputs)
    return conv, bound


def test_by_type_reads_the_platforms_classification_for_an_edge(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-7.1.1", "E", twin())
    assert bound.inputs["access_component__purpose"] == "Wartungszugang"
    assert bound.inputs["access_component__powered"] is False
    assert bound.evidence["access_component__purpose"]["path"] == ["platform", "classification", "purpose"]
    assert bound.evidence["access_component__purpose"]["sources"] == ["E", "P", "C"]


@pytest.mark.parametrize(("guardrails", "expected"), [(["G"], True), ([], False), (None, "missing")])
def test_non_empty_reads_a_list_without_guessing(spec_rules, binding, guardrails, expected):
    _, bound = bind_rule(spec_rules, binding, "r-7.1.1", "E", twin(E={"guardrails": guardrails}))
    assert bound.inputs.get("edge__guard_assigned", "missing") == expected


def test_a_difference_is_exact(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"top_elevation_mm": Decimal("3500.5")}))
    assert bound.inputs["guard__height"] == 1_100_500  # µm
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"top_elevation_mm": None}))
    assert "guard__height" not in bound.inputs and not bound.issues
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"top_elevation_mm": "hoch"}))
    assert "guard__height" not in bound.inputs and [i.code for i in bound.issues] == ["wrong_type"]


def test_a_relation_leads_to_the_related_objects_facts(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin())
    assert bound.inputs["via_guard__edge__present"] is True
    assert bound.inputs["via_guard__edge__edge__platform_height"] == 2_400_000
    assert bound.inputs["via_guard__edge__edge__closed_wall"] is False


def test_an_omitted_relation_is_unknown_unless_the_binding_says_none(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"edge": None}))
    assert not any(k.startswith("via_") for k in bound.inputs)  # guard.edge: missing = unknown
    _, bound = bind_rule(spec_rules, binding, "r-8.1.1", "S", twin(S={"self_closing_leaf": None}))
    assert bound.inputs["via_passage__gate__present"] is False  # passage.gate: missing = none
    assert not any(k.startswith("via_passage__gate__") and k != "via_passage__gate__present" for k in bound.inputs)


def test_a_dangling_or_foreign_relation_is_reported(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"edge": "E-gone"}))
    assert "via_guard__edge__present" not in bound.inputs and {i.code for i in bound.issues} == {"missing_reference"}
    _, bound = bind_rule(spec_rules, binding, "r-7.2.1", "G", twin(G={"edge": "P"}))
    assert "via_guard__edge__present" not in bound.inputs and {i.code for i in bound.issues} == {"wrong_item_type"}


@pytest.mark.parametrize(("runs", "change", "expected"), [
    (["R1", "R2", "R3"], {}, 3_000_000),                          # 3.0, 3.0, 3.00: one closing time
    ([], {}, "missing"),                                          # no runs: unknown
    (["R1", "R2"], {"R2": {"closing_time_s": None}}, "missing"),  # one run without a time: unknown
    (["R1", "R2"], {"R2": {"closing_time_s": Decimal("2.1")}}, "missing"),  # runs disagree: unknown, reported
])
def test_one_value_from_items_only_when_they_agree(spec_rules, binding, runs, change, expected):
    _, bound = bind_rule(spec_rules, binding, "r-8.1.2", "L", twin(L={"test_runs": runs}, **change))
    assert bound.inputs.get("gate__closing_time", "missing") == expected
    assert [i.code for i in bound.issues] == (["not_uniform"] if change.get("R2", {}).get("closing_time_s") else [])


def test_the_slowest_run_would_hide_a_zero_second_run():
    """Why `max` is not used for the closing time: 8.1.2 bounds it on both sides, (0 s, 4.5 s]. Runs of 0 s and 2.1 s
    have the maximum 2.1 s, inside the interval, although one run breaks the lower bound. `max` (or `min`) is only sound
    for a one-sided bound; `uniform` is sound for every comparison."""
    runs = [Decimal("0"), Decimal("2.1")]
    assert Decimal("0") < max(runs) <= Decimal("4.5") and not all(Decimal("0") < r <= Decimal("4.5") for r in runs)


@pytest.mark.parametrize(("change", "expected"), [
    ({}, True),                                   # the proof names this passage's pair
    ({"IP": {"proves_pair": "BP2"}}, False),      # it names another pair: it does not state this one
    ({"IP": {"proves_pair": None}}, "missing"),   # it names no pair: incomplete record
    ({"IP": {"interlock_kind": "generic_description"}}, False),
])
def test_the_interlock_proof_must_name_this_passages_pair(spec_rules, binding, change, expected):
    objects = twin(**change) + [{"@type": "BarrierPair", "@id": "BP2"}]
    _, bound = bind_rule(spec_rules, binding, "r-8.1.1", "S", objects)
    stated = [v for k, v in bound.inputs.items() if k.startswith("ev_nachweis_gegenseitigen_sperrung__st_")]
    assert stated == ([] if expected == "missing" else [expected])


@pytest.mark.parametrize(("change", "expected"), [
    ({}, "Wartungszugang"),
    ({"C": {"evidence_id": None}}, "missing"),  # classification not proven: applicability stays open (1.1, 1.3)
])
def test_an_unproven_classification_is_not_read(spec_rules, binding, change, expected):
    _, bound = bind_rule(spec_rules, binding, "r-7.1.1", "E", twin(**change))
    assert bound.inputs.get("access_component__purpose", "missing") == expected


@pytest.mark.parametrize(("edge", "expected"), [
    ({"boundary": "open"}, False),                                          # an open edge needs no proof
    ({"boundary": "closed_wall_full", "wall_evidence_id": "w-1"}, True),    # a proven closed wall
    ({"boundary": "closed_wall_full"}, "missing"),                          # claimed but not proven (7.1.2)
])
def test_a_closed_wall_counts_only_with_its_proof(spec_rules, binding, edge, expected):
    _, bound = bind_rule(spec_rules, binding, "r-7.1.1", "E", twin(E=edge))
    assert bound.inputs.get("edge__closed_wall", "missing") == expected


@pytest.mark.parametrize(("release", "expected"), [
    ({"released_by": "A. Muster", "release_date": "2026-11-02"}, (True, True)),
    ({"released_by": "A. Muster"}, (True, "missing")),  # an omitted date is not recorded, not "not stated"
])
def test_omitted_release_fields_stay_unknown(spec_rules, binding, release, expected):
    rel = {"@type": "AccessRelease", "@id": "AR", **release}
    lad = {"@type": "ModelLadder", "@id": "LD", "classification": "C", "release": "AR"}
    _, bound = bind_rule(spec_rules, binding, "r-6.2.3", "LD", twin() + [rel, lad])
    states = {k: v for k, v in bound.inputs.items() if k.startswith("ev_zugangsfreigabe__st_")}
    by_state = sorted(states.items())
    got = tuple(v for _, v in by_state) if len(by_state) == 2 else (by_state[0][1], "missing")
    assert got == expected


def test_relation_facts_through_two_relations(spec_rules, binding):
    _, bound = bind_rule(spec_rules, binding, "r-8.1.1", "S", twin())
    assert bound.inputs["via_passage__guard_guard__edge__present"] is True
    assert bound.inputs["via_passage__guard_guard__edge__edge__platform_height"] == 2_400_000
    assert bound.inputs["via_passage__gate__gate__closing_time"] == 3_000_000
    assert bound.inputs["passage__double_barrier"] is True


STATE = "ev_nachweis_gegenseitigen_sperrung__st_betreffendes_sperrenpaar"


@pytest.mark.parametrize(("proof", "present", "stated"), [
    ({}, True, True),
    ({"interlock_kind": "generic_description"}, True, False),
    ({"proves_pair": None}, True, "missing"),  # requires proves_pair: an incomplete record says nothing
    ({"interlock_kind": None}, "missing", "missing"),
])
def test_evidence_states_follow_the_record(spec_rules, binding, proof, present, stated):
    _, bound = bind_rule(spec_rules, binding, "r-8.1.1", "S", twin(IP=proof))
    assert bound.inputs.get("ev_nachweis_gegenseitigen_sperrung", "missing") == present
    assert bound.inputs.get(STATE, "missing") == stated


@pytest.mark.parametrize(("proof", "present", "kennung", "datum"), [
    ({}, True, True, "missing"),        # partial record: a date that is not stated is unknown, not false
    ({"proof_date": "2026-10-12"}, True, True, True),
    ({"proof_kind": "textual_statement_only"}, False, "missing", "missing"),  # not present: states are not read
])
def test_partial_evidence_never_says_not_stated(spec_rules, binding, proof, present, kennung, datum):
    _, bound = bind_rule(spec_rules, binding, "r-4.2.3", "P", twin(SP=proof))
    ev = "ev_nachweis_oberflaecheneignung_objektspezi"
    assert bound.inputs.get(ev, "missing") == present
    assert bound.inputs.get(ev + "__st_kennung", "missing") == kennung
    assert bound.inputs.get(ev + "__st_datum", "missing") == datum


def test_exact_types_are_no_subtype(binding_data, spec_rules):
    objects = twin() + [{"@type": "ModelStair", "@id": "ST", "steps": []}]
    entities = spec_rules["entities"]
    found = subject_objects(parse_binding(binding_data), objects, entities, "stair")
    assert [(o["@id"], e, c) for o, e, c in found] == [("ST", "stair", True)]
    data = copy.deepcopy(binding_data)
    del data["exactTypes"]
    found = subject_objects(parse_binding(data), objects, entities, "stair")
    assert [(o["@id"], c) for o, _, c in found] == [("P", False), ("ST", True)]  # a platform might be a stair


def test_version_1_0_bindings_are_still_read(binding_data):
    old = {"bindingVersion": "1.0", "entities": {"stair": ["ModelStair"]}, "facts": {"stair.steps": {"path": ["steps"]}}}
    assert parse_binding(old).facts["stair.steps"].path == ("steps",)
    with pytest.raises(InvalidBinding, match="allowed keys"):
        parse_binding({**old, "facts": {"stair.steps": {"path": ["steps"], "derive": "present"}}})


@pytest.mark.parametrize("change", [
    {"facts": {"x.y": {"path": ["a"], "derive": "average"}}},
    {"facts": {"x.y": {"derive": "difference", "paths": [["a"]]}}},
    {"facts": {"x.y": {"path": ["a"], "itemPath": ["b"]}}},
    {"facts": {"x.y": {"path": ["a"], "missing": "maybe"}}},
    {"facts": {"x.y": {"path": ["a"], "byType": {"T": {"path": ["b"], "byType": {}}}}}},
    {"facts": {"x.y": {"path": ["a"], "requires": "b"}}},
    {"evidence": {"e": {"states": {}}}},
    {"evidence": {"e": {"present": {"path": ["a"]}, "partial": "yes"}}},
    {"exactTypes": ["NotBound"]},
    {"actions": {"a": {"path": []}}},
])
def test_malformed_1_1_bindings_are_rejected(binding_data, change):
    with pytest.raises(InvalidBinding):
        parse_binding({**binding_data, **change})


ITEMS = {
    "a": {"@id": "a", "@type": "Item", "kind": "safety", "ok": True, "load": Decimal("2.5")},
    "b": {"@id": "b", "@type": "Item", "kind": "normal", "ok": False, "load": Decimal("1.5")},
    "c": {"@id": "c", "@type": "Item", "ok": True},  # kind and load not recorded
}


def read(derive: str, items: list[str] | None, *, item=(), where=(), objects=ITEMS):
    obj = {"@id": "o", "@type": "Owner", **({"items": items} if items is not None else {})}
    index = TwinIndex([obj, *copy.deepcopy(list(objects.values()))])
    value, _, _ = _read(index, obj, FactBinding("f", ("items",), derive=derive, item_path=tuple(item), where=tuple(where)))
    return value


def known(value):
    return None if value is _ABSENT or value is None else value


def test_an_omitted_list_leaves_every_aggregate_unknown():
    for derive, item in (("count", ()), ("sum", ("load",)), ("any", ("ok",)), ("every", ("ok",))):
        assert known(read(derive, None, item=item)) is None, derive


def test_an_empty_recorded_list_has_defined_aggregates():
    assert read("count", []) == 0
    assert known(read("sum", [], item=("load",))) == 0
    assert read("any", [], item=("ok",)) is False
    assert read("every", [], item=("ok",)) is True


def test_a_missing_item_value_makes_sum_unknown_but_does_not_hide_a_decisive_item():
    assert known(read("sum", ["a", "b", "c"], item=("load",))) is None  # c has no load: the total is unknown
    assert known(read("sum", ["a", "b"], item=("load",))) == Decimal("4.0")
    assert read("every", ["a", "b", "c"], item=("ok",)) is False  # b decides it
    assert read("any", ["a", "b", "c"], item=("ok",)) is True  # a decides it


def test_a_filter_with_an_unknown_value_never_counts_as_a_non_member():
    safety = ((("kind",), "safety"),)
    assert read("any", ["a"], where=safety) is True
    assert read("any", ["b"], where=safety) is False
    assert known(read("any", ["b", "c"], where=safety)) is None  # c may be a safety item: unknown, not false
    assert known(read("count", ["a", "c"], where=safety)) is None
    assert read("count", ["a", "b"], where=safety) == 1


def test_a_wrong_item_type_is_refused_not_read():
    bad = {**ITEMS, "a": {**ITEMS["a"], "ok": "yes"}}
    with pytest.raises(_Refused, match="not a boolean"):  # reported as an input issue, never read as true or false
        read("every", ["a"], item=("ok",), objects=bad)


def test_positive_reads_a_count_as_has_at_least_one():
    for raw, expected in ((3, True), (0, False), (None, None)):
        obj = {"@id": "o", "@type": "Owner", **({"n": raw} if raw is not None else {})}
        value, _, _ = _read(TwinIndex([obj]), obj, FactBinding("f", ("n",), derive="positive"))
        assert known(value) == expected


# ── an item value that is itself an aggregate (the shortest tour: min over the tours of the sum of each tour's legs) ──

TOURS = {
    "t1": {"@id": "t1", "@type": "Tour", "legs": ["l1", "l2"]},
    "t2": {"@id": "t2", "@type": "Tour", "legs": ["l3"]},
    "t3": {"@id": "t3", "@type": "Tour", "legs": ["l4", "l5"]},  # l5 has no length
    "t4": {"@id": "t4", "@type": "Tour"},  # legs not recorded
    "t5": {"@id": "t5", "@type": "Tour", "legs": []},
    "l1": {"@id": "l1", "@type": "Leg", "length_m": Decimal("10.5")}, "l2": {"@id": "l2", "@type": "Leg", "length_m": Decimal("30")},
    "l3": {"@id": "l3", "@type": "Leg", "length_m": Decimal("12")}, "l4": {"@id": "l4", "@type": "Leg", "length_m": Decimal("1")},
    "l5": {"@id": "l5", "@type": "Leg"},
}


def tours(derive: str, refs: list[str], inner: str = "sum"):
    obj = {"@id": "o", "@type": "Depot", "tours": refs}
    index = TwinIndex([obj, *copy.deepcopy(list(TOURS.values()))])
    per_tour = FactBinding("f (each item)", ("legs",), derive=inner, item_path=() if inner == "count" else ("length_m",))
    value, sources, _ = _read(index, obj, FactBinding("f", ("tours",), "m", derive=derive, item_binding=per_tour))
    return value, sources


def test_a_nested_aggregate_reads_each_items_own_total_first():
    assert tours("min", ["t1", "t2"])[0] == Decimal("12")  # the shortest tour, not the shortest leg (10.5)
    assert tours("max", ["t1", "t2"])[0] == Decimal("40.5")  # the longest tour, not the total of all legs (52.5)
    assert tours("sum", ["t1", "t2"])[0] == Decimal("52.5")
    assert tours("max", ["t1", "t2"], inner="count")[0] == Decimal(2)
    value, sources = tours("min", ["t1", "t2"])
    assert set(sources) == {"o", "t1", "t2", "l1", "l2", "l3"}  # every object the value was computed from is evidence


def test_a_nested_aggregate_keeps_the_open_world():
    assert known(tours("min", ["t1", "t3"])[0]) is None  # a leg of t3 has no length: t3's total is unknown, so is the minimum
    assert known(tours("min", ["t1", "t4"])[0]) is None  # t4 does not record its legs
    assert tours("min", ["t1", "t5"])[0] == Decimal(0)  # a recorded empty list is a total of 0 (as for a plain sum)
    assert known(tours("min", [])[0]) is None  # the extreme of no tours is unknown


def test_a_total_beyond_the_exact_range_is_refused_where_the_items_are_read():
    """A rule sums one field over a list: 90 areas of 1 km2 (9 * 10^15 steps of 0.01 mm2) are still exact, 91 are not.
    The list is then not given to the engine at all (unknown), never summed inexactly."""
    rules = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
             "entities": {"rack": {"label": "rack"}, "crate": {"label": "crate"}},
             "facts": {"rack.crates": {"label": "crates", "type": "collection", "items": "crate"},
                       "crate.area": {"label": "floor area", "type": "quantity", "unit": "m2"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "rack", "src": ["doc/a"], "text": "area",
                        "require": {"op": "<=", "args": [{"op": "sum", "over": "rack.crates", "as": "$c", "args": [{"fact": "$c.area"}]},
                                                         {"value": 400, "unit": "m2"}]}}]}
    conv = convert_rule(rules, "r1")
    assert conv.supported, conv.unsupported
    binding = parse_binding({"bindingVersion": "1.0", "entities": {"rack": ["Rack"], "crate": ["Crate"]},
                             "facts": {"rack.crates": {"path": ["crates"]}, "crate.area": {"path": ["area_m2"], "unit": "m2"}}})

    def bound(n: int):
        twin = [{"@type": "Rack", "@id": "Rack/r", "crates": [f"Crate/{i}" for i in range(n)]}] + \
               [{"@type": "Crate", "@id": f"Crate/{i}", "area_m2": 1_000_000} for i in range(n)]
        return bind_object(conv, binding, TwinIndex(twin), twin[0], rules["entities"])

    ok = bound(90)
    assert not ok.issues and len(ok.inputs["rack__crates"]) == 90
    validate_inputs(conv, ok.inputs)
    refused = bound(91)
    assert [i.code for i in refused.issues] == ["out_of_bounds"] and "rack__crates" not in refused.inputs
    with pytest.raises(InvalidInputs, match="total"):
        validate_inputs(conv, {**ok.inputs, "rack__crates": ok.inputs["rack__crates"] + [{"area": 10**14}]})
