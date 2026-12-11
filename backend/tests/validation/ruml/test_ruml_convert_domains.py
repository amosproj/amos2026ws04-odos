"""Converter 0.4.0: `cases`, derived (negated) conditions, areas and aggregates over one related object, checked on
three independent, hand-written fictional rule sets of different kinds, domains and languages:

* fixtures/electrical-de.case.json (rules)        a technical standard (en): cross-sections in mm², ventilation areas in
  cm² and m², protective devices and installations as relations, `cases` in a requirement, a value and a definition
* fixtures/gewaesser-en.case.json (rules)         a regulation (de): areas in ha and m², `cases` over relation
  aggregates, an enum defined by `cases`, a `cases` ending in a judgement
* fixtures/records-fr.case.json (rules)           a retention law (en): day counts by category through a `cases` without
  `else`, aggregates over an optional controller, a derived `not`

None of them is extracted from a document, and each uses all four constructs. Without an engine the tests check the
generated documents and the twin reading. With the real engine (ODOS_RUML_ENGINE_TESTS=required ODOS_RUML_CLI=...)
every converted requirement is compared with the Rule JSON 3.0 oracle (tests/rule_json_v3/oracle.py, independent of
the RUML code) on sampled objects and on hand-written boundary objects whose expected status is also pinned here."""

from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path

from odos.rule_json.schemas import rule_set_validator
from odos.rule_json.validate import validate
from odos.validation.ruml.binding import bind_object, parse_binding, TwinIndex, validate_inputs
from odos.validation.ruml.convert import convert_rule, REQUIREMENT_PATH
from odos.validation.ruml.engine import EngineRequest
from odos.validation.ruml.errors import InvalidInputs
from odos.validation.ruml.numeric import RefusedValue, resolution_for, to_steps
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.report import derive_status
import pytest
from rule_json_v3 import oracle

from .conftest import bundle
from .differential import encode, sample


HERE = Path(__file__).resolve().parent


SETS = ("electrical", "gewaesser", "records")


EVAL_ID = "00000000-0000-4000-8000-000000000000"


# requirements the converter must refuse, with the construct it names: a dimension without a declared grid (current,
# volume), a product of two measured values, and a `cases` whose branches would each need their own three-valued
# result inside a two-valued item predicate or an aggregate
REFUSED = {"electrical": {"r-e10": "unit", "r-e11": "*", "r-e12": "cases"},
           "gewaesser": {"r-w8": "unit"},
           "records": {"r-d7": "cases"}}


BUNDLES = {"electrical": "electrical-de", "gewaesser": "gewaesser-en", "records": "records-fr"}  # the rule sets of three case bundles


def load(name: str) -> dict:
    return json.loads(bundle(BUNDLES[name])["rules"].read_text())


def requirements(ruleset: dict) -> list[str]:
    return [r["id"] for r in ruleset["rules"] if r.get("type") == "requirement"]


def converted(ruleset: dict) -> list[str]:
    return [rid for rid in requirements(ruleset) if convert_rule(ruleset, rid).supported]


def exprs(conv) -> str:
    return "\n".join(n.expression or "" for n in conv.nodes.values())


def operator(conv, path: str) -> str | None:
    return conv.document["rulemap"]["nodes"][conv.nodes[path].key].get("operator")


@pytest.mark.parametrize("name", SETS)
def test_fixture_is_valid_rule_json_3(name):
    ruleset = load(name)
    assert not [e.message for e in rule_set_validator().iter_errors(ruleset)]
    assert validate(ruleset).valid


@pytest.mark.parametrize("name", SETS)
def test_each_requirement_converts_or_is_refused_with_its_construct(name):
    ruleset = load(name)
    for rid in requirements(ruleset):
        conv = convert_rule(ruleset, rid)
        if rid in REFUSED[name]:
            assert not conv.supported and conv.document is None, rid
            assert REFUSED[name][rid] in {u.construct for u in conv.unsupported}, (rid, conv.unsupported)
            assert all(u.reason for u in conv.unsupported)
        else:
            assert conv.supported, (rid, conv.unsupported)


def features(ruleset: dict, rule_id: str) -> set[str]:
    """The new constructs one converted requirement uses, read from its conversion (not from the fixture's intent)."""
    conv = convert_rule(ruleset, rule_id)
    out = set()
    if any(n.role.startswith("cases-") for n in conv.nodes.values()):
        out.add("cases")
    if any(dp.kind == "collection" and dp.to_one for dp in conv.datapoints.values()):
        out.add("aggregate over a relation")
    if any(dp.resolution == resolution_for("m2") for dp in conv.datapoints.values()):
        out.add("area")
    negations = {r["defines"].split(".", 1)[1] for r in ruleset["rules"]
                 if r.get("type") == "definition" and isinstance(r.get("means"), dict) and r["means"].get("op") == "not"}
    rule = next(r for r in ruleset["rules"] if r["id"] == rule_id)
    used = {f.rsplit(".", 1)[-1] for f in _facts(rule)}
    if used & negations and not any(dp.fact and dp.fact.rsplit(".", 1)[-1] in negations for dp in conv.datapoints.values()):
        out.add("derived negation")
    return out


def _facts(x):
    if isinstance(x, dict):
        if isinstance(x.get("fact"), str):
            yield x["fact"]
        for v in x.values():
            yield from _facts(v)
    elif isinstance(x, list):
        for v in x:
            yield from _facts(v)


@pytest.mark.parametrize("name", SETS)
def test_every_rule_set_exercises_all_four_constructs(name):
    ruleset = load(name)
    used = set().union(*(features(ruleset, rid) for rid in converted(ruleset)))
    assert used == {"cases", "aggregate over a relation", "area", "derived negation"}


def test_cases_in_a_value_become_one_comparison_per_case():
    conv = convert_rule(load("electrical"), "r-e2")
    text = exprs(conv)
    for steps in (250, 150, 75):  # 2.5, 1.5 and 0.75 mm² on the 0.01 mm² grid
        assert f"(cable__cross_section >= {steps})" in text
    assert operator(conv, REQUIREMENT_PATH) == "OR"
    assert {n.role for n in conv.nodes.values()} >= {"cases-when", "cases-then", "cases-else", "cases-undecided"}


def test_cases_in_a_definition_are_expanded_where_the_fact_is_used():
    conv = convert_rule(load("electrical"), "r-e3")
    assert {dp.id for dp in conv.datapoints.values()} == {"cable__length", "cable__material", "cable__cross_section"}
    assert "(2 * cable__cross_section) >= (3 * 1600)" in exprs(conv)  # 1.5 × 16 mm²
    assert "(2 * cable__cross_section) >= (3 * 150)" in exprs(conv)  # 1.5 × 1.5 mm²


def test_an_enum_defined_by_cases_is_compared_in_each_case():
    conv = convert_rule(load("gewaesser"), "r-w5")
    assert "flaeche__groesse < 1000000000000" in exprs(conv)  # 1 ha on the 0.01 mm² grid
    assert not any("groessenklasse" in dp.id for dp in conv.datapoints.values())


def test_cases_without_else_leave_the_rest_unknown_and_say_so():
    conv = convert_rule(load("records"), "r-d1")
    (none,) = [n for n in conv.nodes.values() if n.role == "cases-none"]
    assert none.expression == "null" and none.review is None
    assert any("has no `else`" in note for note in conv.notes)
    with_else = convert_rule(load("records"), "r-d6")
    assert not any("has no `else`" in note for note in with_else.notes)
    assert any(n.role == "cases-else" for n in with_else.nodes.values())


def test_a_judgement_as_the_other_case_is_a_review_leaf():
    conv = convert_rule(load("gewaesser"), "r-w7")
    (other,) = [n for n in conv.nodes.values() if n.role == "cases-else"]
    assert other.expression == "null" and other.review and other.review.startswith("judgement: ")


@pytest.mark.parametrize(("name", "rule_id"), [("electrical", "r-e12"), ("records", "r-d7")])
def test_cases_inside_an_item_predicate_are_refused_not_approximated(name, rule_id):
    conv = convert_rule(load(name), rule_id)
    (u,) = conv.unsupported
    assert u.construct == "cases" and "two-valued" in u.reason


def test_a_derived_negation_is_read_on_the_related_object():
    conv = convert_rule(load("electrical"), "r-e6")
    ids = {dp.id for dp in conv.datapoints.values()}
    assert "via_circuit__installation__installation__temporary" in ids
    assert not any("permanent" in i for i in ids)
    assert any(operator(conv, p) == "NOT_AND" for p in conv.nodes if p.startswith("1.1"))


@pytest.mark.parametrize("rule_id", ["r-e7", "r-e8"])
def test_comparing_two_conditions_keeps_each_ones_three_valued_result(rule_id):
    conv = convert_rule(load("electrical"), rule_id)
    assert operator(conv, REQUIREMENT_PATH) == "OR"
    cases = [p for p, n in conv.nodes.items() if n.role == "equivalence-case"]
    assert len(cases) == 2 and all(operator(conv, p) == "AND" for p in cases)


@pytest.mark.parametrize(("value", "unit", "steps"), [
    (Decimal("0.75"), "mm2", 75), (Decimal("1.5"), "mm²", 150), (20, "cm2", 200_000), (Decimal("0.002"), "m2", 200_000),
    (Decimal("12.5"), "m²", 1_250_000_000), (50, "ha", 50 * 10**12), (1, "km²", 10**14)])
def test_areas_are_exact_steps_of_a_hundredth_of_a_square_millimetre(value, unit, steps):
    assert to_steps(value, unit, resolution_for(unit)) == steps


@pytest.mark.parametrize(("value", "unit", "code"), [
    (Decimal("0.755"), "mm2", "not_exact"), (Decimal("0.00001"), "cm2", "not_exact"), (2, "km2", "out_of_bounds"),
    (1, "m", "wrong_dimension")])
def test_areas_off_the_grid_or_out_of_bounds_are_refused(value, unit, code):
    with pytest.raises(RefusedValue) as exc:
        to_steps(value, unit, resolution_for("m2"))
    assert exc.value.code == code


def test_area_constants_of_different_units_meet_on_one_grid():
    assert "(betrieb__betriebsflaeche <= 50000000000000)" in exprs(convert_rule(load("gewaesser"), "r-w3"))  # 50 ha, m²
    conv = convert_rule(load("electrical"), "r-e9")
    assert "(enclosure__vent_area >= 200000)" in exprs(conv)  # 0.002 m², the fact in cm²
    assert "(20 * enclosure__vent_area) <= enclosure__front_area" in exprs(conv)  # 5 % of the front area


ELECTRICAL_BINDING = {
    "bindingVersion": "1.1",
    "note": "Fictional twin of the synthetic electrical rule set (test data).",
    "entities": {"installation": ["Installation"], "circuit": ["Circuit"], "cable": ["Cable"],
                 "protective_device": ["Breaker", "Fuse"], "enclosure": ["Enclosure"]},
    "facts": {
        "installation.temporary": {"path": ["temporary"]},
        "installation.site_class": {"path": ["site"], "values": {"indoor": "dry", "basement": "damp", "outdoor": "wet"}},
        "circuit.installation": {"path": ["installation"]},
        "circuit.cable": {"path": ["cable"]},
        "circuit.protective_device": {"path": ["protection"]},
        "cable.material": {"path": ["conductor"], "values": {"Cu": "copper", "Al": "aluminium", "Fe": "other"}},
        "cable.cross_section": {"path": ["csa_mm2"], "unit": "mm2"},
        "cable.length": {"path": ["length_m"], "unit": "m"},
        "protective_device.breaking_capacity_ok": {"path": ["breaking_capacity_ok"]},
        "enclosure.installation": {"path": ["installation"]},
        "enclosure.ip_code": {"path": ["ip"]},
        "enclosure.vent_area": {"path": ["vent_cm2"], "unit": "cm2"},
        "enclosure.front_area": {"path": ["front_m2"], "unit": "m2"},
    },
}


def electrical_twin(**changes) -> list[dict]:
    objects = {
        "I1": {"@type": "Installation", "@id": "I1", "temporary": False, "site": "outdoor"},
        "C1": {"@type": "Circuit", "@id": "C1", "installation": "I1", "cable": "K1", "protection": "B1"},
        "K1": {"@type": "Cable", "@id": "K1", "conductor": "Al", "csa_mm2": 16, "length_m": 35},
        "B1": {"@type": "Breaker", "@id": "B1", "breaking_capacity_ok": True},
        "B2": {"@type": "Fuse", "@id": "B2", "breaking_capacity_ok": False},
        "E1": {"@type": "Enclosure", "@id": "E1", "installation": "I1", "ip": "IP65", "vent_cm2": 20,
               "front_m2": Decimal("0.04")},
    }
    for oid, change in changes.items():
        objects[oid] = {k: v for k, v in {**objects[oid], **change}.items() if v is not None}
    return list(objects.values())


def bind_circuit(protection, *, missing: str | None = None):
    ruleset = load("electrical")
    binding_data = copy.deepcopy(ELECTRICAL_BINDING)
    if missing:
        binding_data["facts"]["circuit.protective_device"]["missing"] = missing
    conv = convert_rule(ruleset, "r-e4")
    index = TwinIndex(electrical_twin(C1={"protection": protection}))
    bound = bind_object(conv, parse_binding(binding_data), index, index.objects["C1"], ruleset["entities"])
    validate_inputs(conv, bound.inputs)
    return bound


def test_an_aggregate_over_a_relation_ranges_over_at_most_one_object():
    conv = convert_rule(load("electrical"), "r-e4")
    (dp,) = [d for d in conv.datapoints.values() if d.kind == "collection"]
    assert dp.to_one and dp.single_object and dp.max_items == 1 and dp.item_entity == "protective_device"
    declared = conv.document["capabilities"][0]["payload"]["data"][dp.id]
    assert declared["type"] == "object" and declared["cardinality"] == {"min": 0, "max": 1}  # the engine: one object


@pytest.mark.parametrize(("protection", "missing", "value", "recorded", "issue"), [
    ("B1", None, {"breaking_capacity_ok": True}, True, None),  # one reference: that object itself
    (["B2"], None, {"breaking_capacity_ok": False}, True, None),  # a list of one
    ([], None, "missing", True, None),  # known: no device (recorded, no object)
    (None, None, "missing", False, None),  # not recorded: unknown
    (None, "none", "missing", True, None),  # not recorded, and the mapping says an omitted reference means none
    (["B1", "B2"], None, "missing", False, "not_unique"),  # never narrowed to one of them
    ("K1", None, "missing", False, "wrong_item_type"),  # a cable is not a protective device: unknown, not an empty device
    ("X9", None, "missing", False, "missing_reference"),
])
def test_a_relation_is_read_as_a_set_of_at_most_one_object(protection, missing, value, recorded, issue):
    bound = bind_circuit(protection, missing=missing)
    assert bound.inputs.get("circuit__protective_device", "missing") == value
    assert bound.inputs.get("circuit__protective_device__recorded", False) is recorded
    assert [i.code for i in bound.issues] == ([issue] if issue else [])


def test_inputs_of_a_single_object_collection_are_checked_as_one_object():
    conv = convert_rule(load("electrical"), "r-e4")
    validate_inputs(conv, {"circuit__protective_device__recorded": True})  # known: none
    for wrong in ([{"breaking_capacity_ok": True}], {"breaking_capacity_ok": "yes"}, {"other": True}):
        with pytest.raises(InvalidInputs):
            validate_inputs(conv, {"circuit__protective_device": wrong, "circuit__protective_device__recorded": True})
    with pytest.raises(InvalidInputs):
        validate_inputs(conv, {"circuit__protective_device": {"breaking_capacity_ok": True}})  # without its flag


@pytest.mark.parametrize(("name", "seed", "expected"), [
    ("electrical", 11, {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY", "UNKNOWN"}),
    ("gewaesser", 12, {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY", "UNKNOWN", "REVIEW"}),
    ("records", 13, {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY", "UNKNOWN"}),
])
def test_every_converted_requirement_agrees_with_the_oracle(engine, name, seed, expected):
    ruleset = load(name)
    rs = oracle.RuleSet(ruleset)
    cases, requests = [], []
    for rid in converted(ruleset):
        conv = convert_rule(ruleset, rid)
        for i, (obj, status) in enumerate(sample(ruleset, rid, 60, seed, lambda o, r=rid: oracle.evaluate(rs, rs.rules[r], o)["status"])):
            inputs = encode(conv, obj, ruleset.get("entities"))
            validate_inputs(conv, inputs)
            requests.append(EngineRequest(f"{rid}@{i}", EVAL_ID, conv.document, inputs))
            cases.append((conv, status, inputs))
    seen, wrong = set(), []
    for (conv, status, inputs), response in zip(cases, engine.evaluate(requests), strict=True):
        assert response.valid, response.issues
        assert not response.input_issues, response.input_issues  # the engine read every input as declared
        got = derive_status(conv, response)[0]
        seen.add(status)
        if got != status:
            wrong.append((conv.rule_id, status, got, inputs))
    assert not wrong, wrong[:5]
    assert seen >= expected


def q(value, unit: str) -> dict:
    return {"value": Decimal(str(value)), "unit": unit}


def obj(entity: str, **facts) -> dict:
    return {"entity": entity, "facts": {f"{entity}.{k}": v for k, v in facts.items()}}


# (rule set, rule, object, status): each status is read from the rule text by hand, and the oracle must agree
BOUNDARIES = [
    # cases in a requirement, the related cable reached through a relation
    ("electrical", "r-e1", obj("circuit", cable=obj("cable", material="aluminium", cross_section=q(16, "mm2"))), "COMPLIANT"),
    ("electrical", "r-e1", obj("circuit", cable=obj("cable", material="aluminium", cross_section=q("15.99", "mm2"))), "NON_COMPLIANT"),
    ("electrical", "r-e1", obj("circuit", cable=obj("cable", material="aluminium", cross_section=q("0.16", "cm2"))), "COMPLIANT"),
    ("electrical", "r-e1", obj("circuit", cable=obj("cable", material="other", cross_section=q(95, "mm2"))), "UNKNOWN"),  # no case
    ("electrical", "r-e1", obj("circuit", cable=[]), "UNKNOWN"),  # no cable: its material is unknown
    # cases in a value: an undecided earlier case is unknown even where every case would pass
    ("electrical", "r-e2", obj("cable", length=q(50, "m"), cross_section=q("1.5", "mm2")), "COMPLIANT"),
    ("electrical", "r-e2", obj("cable", length=q("50.000001", "m"), cross_section=q("1.5", "mm2")), "NON_COMPLIANT"),
    ("electrical", "r-e2", obj("cable", cross_section=q(3, "mm2")), "UNKNOWN"),
    ("electrical", "r-e2", obj("cable", length=q(10, "m"), cross_section=q("0.75", "mm2")), "COMPLIANT"),
    # cases in a definition, scaled
    ("electrical", "r-e3", obj("cable", length=q(31, "m"), material="aluminium", cross_section=q(24, "mm2")), "COMPLIANT"),
    ("electrical", "r-e3", obj("cable", length=q(31, "m"), material="copper", cross_section=q("2.24", "mm2")), "NON_COMPLIANT"),
    ("electrical", "r-e3", obj("cable", length=q(30, "m"), material="copper", cross_section=q(1, "mm2")), "NOT_APPLICABLE"),
    # count and all over one related object
    ("electrical", "r-e4", obj("circuit", protective_device=[]), "NON_COMPLIANT"),
    ("electrical", "r-e4", obj("circuit", protective_device=obj("protective_device", breaking_capacity_ok=True)), "COMPLIANT"),
    ("electrical", "r-e4", obj("circuit", protective_device=obj("protective_device")), "UNKNOWN"),
    ("electrical", "r-e4", obj("circuit"), "UNKNOWN"),
    # a derived negation on the related installation
    ("electrical", "r-e6", obj("circuit", installation=obj("installation", temporary=True)), "NOT_APPLICABLE"),
    ("electrical", "r-e6", obj("circuit", installation=obj("installation", temporary=False),
                               protective_device=obj("protective_device", breaking_capacity_ok=False)), "NON_COMPLIANT"),
    ("electrical", "r-e6", obj("circuit", installation=obj("installation")), "UNKNOWN_APPLICABILITY"),
    # conditions compared: an `or` with one true operand is true although its other operand is unknown
    ("electrical", "r-e8", obj("installation", temporary=False), "COMPLIANT"),
    ("electrical", "r-e8", obj("installation", temporary=True, site_class="damp"), "COMPLIANT"),
    ("electrical", "r-e8", obj("installation", temporary=True, site_class="dry"), "NON_COMPLIANT"),
    ("electrical", "r-e7", obj("installation", temporary=False), "UNKNOWN"),
    ("electrical", "r-e7", obj("installation", temporary=False, site_class="wet"), "NON_COMPLIANT"),
    # areas of different units
    ("electrical", "r-e9", obj("enclosure", vent_area=q(20, "cm2"), front_area=q("0.04", "m2")), "COMPLIANT"),
    ("electrical", "r-e9", obj("enclosure", vent_area=q("19.99", "cm2"), front_area=q(1, "m2")), "NON_COMPLIANT"),
    ("electrical", "r-e9", obj("enclosure", vent_area=q(21, "cm2"), front_area=q("0.04", "m2")), "NON_COMPLIANT"),
    ("gewaesser", "r-w3", obj("betrieb", betriebsflaeche=q(500000, "m²")), "COMPLIANT"),
    ("gewaesser", "r-w3", obj("betrieb", betriebsflaeche=q("500000.0001", "m²")), "NON_COMPLIANT"),
    # cases over aggregates of a relation
    ("gewaesser", "r-w1", obj("flaeche", gewaesser=[], randstreifen=q(3, "m")), "COMPLIANT"),
    ("gewaesser", "r-w1", obj("flaeche", gewaesser=obj("gewaesser", ordnung="1"), randstreifen=q("9.999999", "m")), "NON_COMPLIANT"),
    ("gewaesser", "r-w1", obj("flaeche", randstreifen=q(20, "m")), "UNKNOWN"),
    # an enum defined by cases
    ("gewaesser", "r-w5", obj("flaeche", groesse=q(10, "ha"), betrieb=obj("betrieb", oekologisch=True)), "COMPLIANT"),
    ("gewaesser", "r-w5", obj("flaeche", groesse=q("9.999999", "ha")), "NOT_APPLICABLE"),
    ("gewaesser", "r-w5", obj("flaeche", groesse=q(12, "ha"), betrieb=[]), "NON_COMPLIANT"),
    # a derived negation through a relation
    ("gewaesser", "r-w6", obj("flaeche", betrieb=obj("betrieb", oekologisch=True)), "NOT_APPLICABLE"),
    ("gewaesser", "r-w6", obj("flaeche", betrieb=obj("betrieb", oekologisch=False), randstreifen=q("4.99", "m")), "NON_COMPLIANT"),
    # a judgement as the other case; an undecided case is unknown, never review
    ("gewaesser", "r-w7", obj("gewaesser", ordnung="2"), "REVIEW"),
    ("gewaesser", "r-w7", obj("gewaesser", ordnung="1", schutzgebiet=False), "NON_COMPLIANT"),
    ("gewaesser", "r-w7", obj("gewaesser"), "UNKNOWN"),
    # cases without else in a prohibition
    ("records", "r-d1", obj("record", anonymised=False, legal_hold=False, category="applicant", age_days=181), "NON_COMPLIANT"),
    ("records", "r-d1", obj("record", anonymised=False, legal_hold=False, category="applicant", age_days=180), "COMPLIANT"),
    ("records", "r-d1", obj("record", anonymised=False, legal_hold=False, category="log", age_days=99999), "UNKNOWN"),
    ("records", "r-d1", obj("record", anonymised=True, category="log"), "NOT_APPLICABLE"),
    ("records", "r-d1", obj("record", legal_hold=False, category="invoice", age_days=1), "UNKNOWN_APPLICABILITY"),
    # a definition by cases without else, used in a sum
    ("records", "r-d2", obj("record", category="contract", age_days=2220), "COMPLIANT"),
    ("records", "r-d2", obj("record", category="contract", age_days=2221), "NON_COMPLIANT"),
    ("records", "r-d2", obj("record", category="log", age_days=0), "UNKNOWN"),
    # none / all over an optional controller
    ("records", "r-d3", obj("record", controller=[], anonymised=False, legal_hold=False), "NON_COMPLIANT"),
    ("records", "r-d3", obj("record", controller=obj("controller", public_body=True)), "NOT_APPLICABLE"),
    ("records", "r-d4", obj("record", controller=[]), "COMPLIANT"),
    ("records", "r-d4", obj("record", controller=obj("controller", certified=False)), "NON_COMPLIANT"),
    ("records", "r-d4", obj("record"), "UNKNOWN"),
    # cases with else in a requirement
    ("records", "r-d6", obj("record", legal_hold=True, age_days=99999), "COMPLIANT"),
    ("records", "r-d6", obj("record", legal_hold=False, anonymised=False, age_days=3651), "NON_COMPLIANT"),
    ("records", "r-d6", obj("record", anonymised=True, age_days=99999), "UNKNOWN"),  # legal hold undecided
]


def test_boundary_objects_have_the_pinned_status_in_the_oracle_and_the_engine(engine):
    rulesets = {name: load(name) for name in SETS}
    oracles = {name: oracle.RuleSet(rs) for name, rs in rulesets.items()}
    requests, convs = [], []
    for i, (name, rid, o, _) in enumerate(BOUNDARIES):
        conv = convert_rule(rulesets[name], rid)
        inputs = encode(conv, o, rulesets[name].get("entities"))
        validate_inputs(conv, inputs)
        requests.append(EngineRequest(f"{rid}@{i}", EVAL_ID, conv.document, inputs))
        convs.append(conv)
    responses = engine.evaluate(requests)
    assert not [r.input_issues for r in responses if r.input_issues]
    got = [derive_status(conv, r)[0] for conv, r in zip(convs, responses, strict=True)]
    want = [status for *_, status in BOUNDARIES]
    by_oracle = [oracle.evaluate(oracles[n], oracles[n].rules[rid], o)["status"] for n, rid, o, _ in BOUNDARIES]
    assert [(b[1], w, s) for b, w, s in zip(BOUNDARIES, want, by_oracle) if w != s] == []
    assert [(b[1], w, g) for b, w, g in zip(BOUNDARIES, want, got) if w != g] == []


@pytest.mark.parametrize(("changes", "rule_id", "status"), [
    ({}, "r-e1", "COMPLIANT"),  # aluminium, 16 mm²
    ({"K1": {"csa_mm2": Decimal("15.99")}}, "r-e1", "NON_COMPLIANT"),
    ({"K1": {"conductor": "Fe"}}, "r-e1", "UNKNOWN"),  # mapped to `other`: no case holds
    ({"K1": {"csa_mm2": Decimal("16.001")}}, "r-e1", "UNKNOWN"),  # not on the 0.01 mm² grid: refused, never rounded
    ({}, "r-e4", "COMPLIANT"),
    ({"C1": {"protection": []}}, "r-e4", "NON_COMPLIANT"),
    ({"C1": {"protection": "B2"}}, "r-e4", "NON_COMPLIANT"),
    ({"C1": {"protection": ["B1", "B2"]}}, "r-e4", "UNKNOWN"),  # two devices for one relation: not unique
    ({}, "r-e5", "COMPLIANT"),  # outdoor -> wet site, IP65
    ({"E1": {"ip": "IP44"}}, "r-e5", "NON_COMPLIANT"),
    ({"I1": {"site": "indoor"}}, "r-e5", "NOT_APPLICABLE"),
    ({}, "r-e6", "COMPLIANT"),  # not temporary -> permanent; B1 has a sufficient breaking capacity
    ({"I1": {"temporary": True}}, "r-e6", "NOT_APPLICABLE"),
    ({"I1": {"temporary": None}}, "r-e6", "UNKNOWN_APPLICABILITY"),
    ({}, "r-e9", "COMPLIANT"),  # 20 cm² = 0.002 m² = 5 % of 0.04 m²: both bounds met exactly
    ({"E1": {"front_m2": Decimal("0.0399")}}, "r-e9", "NON_COMPLIANT"),
])
def test_the_electrical_twin_end_to_end(engine, changes, rule_id, status):
    twin = electrical_twin(**changes)
    result = run_ruml_validation(load("electrical"), rule_id, twin, parse_binding(ELECTRICAL_BINDING), engine,
                                 twin_name="electrical twin", rule_source_name="synthetic electrical rules")
    subject = {"r-e5": "E1", "r-e9": "E1"}.get(rule_id, "C1")
    (record,) = [r for r in result.records if r.objectId == subject]
    assert record.status == status, (record.explanation, record.inputIssues)
    assert not [i for i in record.inputIssues if i.source == "engine"]
