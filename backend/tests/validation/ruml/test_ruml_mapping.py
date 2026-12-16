"""The external twin mapping (`odos-twin-mapping` 0.1): validation, ontology check, compilation, gating of unconfirmed
entries, shared classes and aggregate items."""

from __future__ import annotations

import copy
from decimal import Decimal
import json

from odos.validation.ruml.binding import bind_object, load_twin, parse_binding, subject_objects, TwinIndex
from odos.validation.ruml.convert import convert_rule, Realisation
from odos.validation.ruml.errors import InvalidBinding
from odos.validation.ruml.mapping import check_mapping, compile_mapping, parse_mapping
import pytest

from .conftest import BINDING_03, REPO, TWIN_03, bundle


HERE = BINDING_03.parent


FTS_MAPPING = HERE / "fts1-twin03.mapping.json"


FTS_ONTOLOGY = REPO / "dev-fixtures" / "validation-test-suite" / "03-fictional-technical-equipment" / "ontology.json"


ROBOT_DIR = REPO / "dev-fixtures" / "validation-test-suite" / "02-industrial-robot"


ROBOT_RULES = bundle("robot")["rules"]


ROBOT_MAPPING = bundle("robot")["mapping"]


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


PROPOSED_READINGS = ("A-4", "A-5")  # fall height = platform height; coverage = at least one assigned guardrail


def accept_proposed_readings(mapping: dict) -> dict:
    """TEST ONLY: the open readings A-4 and A-5 treated as accepted, to compare the converter and the binding with the
    oracle and binding 1.1, which both read them this way. It confirms nothing: the fixture keeps them open."""
    mapping["reviews"]["TEST-ONLY-proposed-readings"] = {"reviewer": "nobody (test only)", "date": "2026-12-10",
                                                         "scope": "A-4, A-5 assumed to compare with the oracle; not a review"}
    for key in PROPOSED_READINGS:
        mapping["assumptions"][key].update(status="accepted", review="TEST-ONLY-proposed-readings")
    return mapping


@pytest.fixture
def fts_mapping() -> dict:
    return _json(FTS_MAPPING)


@pytest.fixture
def robot_mapping() -> dict:
    return _json(ROBOT_MAPPING)


@pytest.fixture(scope="module")
def robot_rules() -> dict:
    return _json(ROBOT_RULES)


def test_fts1_mapping_is_valid_and_checks_clean_against_the_twin_schema(fts_mapping, spec_rules):
    parse_mapping(fts_mapping)
    assert check_mapping(fts_mapping, _json(FTS_ONTOLOGY), spec_rules) == []
    binding = compile_mapping(fts_mapping)
    assert binding.realisations() == {"gate.closing_time": Realisation("series"), "guard.height": Realisation("difference"),
                                      "edge.guard_assigned": Realisation("nonEmpty")}
    assert binding.source_id == "fts1-twin03" and len(binding.source_sha256) == 64
    # fall height and guardrail coverage: proposed readings, open until a person confirms them (no review recorded)
    assert {a: (v["status"], "review" in v) for a, v in fts_mapping["assumptions"].items() if a in ("A-4", "A-5")} == {
        "A-4": ("open", False), "A-5": ("open", False)}
    assert all(v["note"].startswith("PROPOSED READING") for a, v in fts_mapping["assumptions"].items() if a in ("A-4", "A-5"))


def test_fts1_mapping_reads_what_binding_1_1_read(fts_mapping, spec_rules, twin03):
    """Every input the phase 2 binding read is read identically, or its parts give the same value: the difference of
    the two elevations, the list behind `nonEmpty`, the runs behind a uniform closing time. Only where the runs differ
    (phase 2: unknown) does the mapping read more: every run."""
    old, new = parse_binding(_json(BINDING_03)), compile_mapping(accept_proposed_readings(fts_mapping))
    index, entities = TwinIndex(twin03), spec_rules["entities"]
    same = parts = more = 0
    for rule in spec_rules["rules"]:
        if rule["type"] != "requirement":
            continue
        c_old, c_new = convert_rule(spec_rules, rule["id"]), convert_rule(spec_rules, rule["id"], realisations=new.realisations())
        assert c_old.supported and c_new.supported
        objects = subject_objects(new, twin03, entities, c_new.subject)
        assert [(o["@id"], cl) for o, _, cl in objects] == [(o["@id"], cl) for o, _, cl in subject_objects(old, twin03, entities, c_old.subject)]
        for obj, _, classified in objects:
            if not classified:
                continue
            bo, bn = bind_object(c_old, old, index, obj, entities), bind_object(c_new, new, index, obj, entities)
            assert not [i for i in bn.issues if i.code != "unmapped"], bn.issues
            for dp_id, value in bo.inputs.items():
                if dp_id in bn.inputs:
                    assert bn.inputs[dp_id] == value, (rule["id"], obj["@id"], dp_id)
                    same += 1
                    continue
                spec = c_old.datapoints[dp_id]
                got = {c_new.datapoints[k].part: v for k, v in bn.inputs.items()
                       if c_new.datapoints[k].fact == spec.fact and c_new.datapoints[k].via == spec.via and c_new.datapoints[k].part
                       and c_new.datapoints[k].kind != "recorded"}
                kind = new.facts[spec.fact].realise
                if kind == "difference":
                    assert got["minuend"] - got["subtrahend"] == value
                elif kind == "nonEmpty":
                    assert (len(got["items"]) > 0) == value
                else:
                    assert kind == "series" and {next(iter(i.values())) for i in got["series"]} == {value}
                parts += 1
            for dp_id, value in bn.inputs.items():
                spec = c_new.datapoints[dp_id]
                if spec.part == "series" and isinstance(value, list):
                    old_ids = [k for k, s in c_old.datapoints.items() if s.fact == spec.fact and s.via == spec.via]
                    more += old_ids[0] not in bo.inputs
    assert (same, parts, more) == (1490, 23, 4)


def _broken(data: dict, change) -> dict:
    data = copy.deepcopy(data)
    change(data)
    return data


@pytest.mark.parametrize(("change", "message"), [
    (lambda d: d["facts"]["guard.height"]["mapping"].pop("review"), "confirmed entry must name its review"),
    (lambda d: d["facts"]["guard.height"]["mapping"].update(review="nobody"), "review"),
    (lambda d: d["facts"]["guard.height"]["mapping"].update(predicate_id="owl:sameAs"), "predicate_id"),
    (lambda d: d["facts"]["guard.height"]["mapping"].update(mapping_justification="semapv:Guess"), "mapping_justification"),
    (lambda d: d["facts"]["guard.height"]["mapping"].update(status="maybe"), "status"),
    (lambda d: d["facts"]["guard.height"]["mapping"].update(confidence=1.5), "confidence"),
    (lambda d: d["facts"]["guard.height"].update(colour="red"), "allowed keys"),
    (lambda d: d["facts"]["guard.height"]["value"].update(path=["x"]), "no `path`"),
    (lambda d: d["facts"]["guard.height"]["value"]["operands"].pop(), "exactly two"),
    (lambda d: d["facts"]["gate.closing_time"]["value"].pop("item"), "`item`"),
    (lambda d: d["facts"]["gate.closing_time"]["value"].update(reading="some"), "every"),
    (lambda d: d["facts"]["edge.guard_assigned"]["value"].update(derive="max"), "derive"),
    (lambda d: d["facts"]["access_component.purpose"]["value"].update(missing="maybe"), "missing"),
    (lambda d: d["facts"]["access_component.purpose"]["value"].update(path=["a b"]), "path"),
    (lambda d: d["facts"]["guard.height"].update(byClass={"Guardrail": {"path": ["height_mm"], "unit": "mm"}}), "computed the same way"),
    (lambda d: d["facts"]["guard.height"].update(assumptions=["A-99"]), "unknown assumptions"),
    (lambda d: d["assumptions"]["A-4"].update(status="accepted"), "assumption A-4"),  # accepted needs its review
    (lambda d: d["evidence"]["zugangsfreigabe"]["present"].update(derive="nonEmpty"), "read, not computed"),
    (lambda d: d["entities"]["gate"].update(exact=["Guardrail"]), "subset of classes"),
    (lambda d: d.update(mappingVersion="9"), "mappingVersion"),
    (lambda d: d.update(extra=1), "unknown keys"),
])
def test_invalid_mappings_are_rejected_with_a_reason(fts_mapping, change, message):
    with pytest.raises(InvalidBinding, match=message):
        parse_mapping(_broken(fts_mapping, change))


def test_an_open_assumption_needs_no_review(fts_mapping):
    fts_mapping["assumptions"]["A-9"] = {"text": "under discussion", "risk": "wrong_pass", "status": "open"}
    parse_mapping(fts_mapping)


@pytest.mark.parametrize(("change", "where", "message"), [
    (lambda d: d["entities"]["gate"].update(classes=["SelfClosingGate"]), "entity gate", "not a class"),
    (lambda d: d["facts"]["stair.clear_width"]["value"].update(path=["clear_width"]), "fact stair.clear_width", "no property 'clear_width'"),
    (lambda d: d["facts"]["gate.closing_time"]["value"].update(path=["test_runs[]", "closing_time_s"], derive=None,
                                                                 item=None), None, None),
    (lambda d: d["facts"]["edge.platform_height"]["value"].update(path=["platform[]", "height_above_datum_mm"]), "fact edge.platform_height",
     "is not a list"),
    (lambda d: d["facts"]["access_component.damages"]["value"].update(path=["damage_assessment", "damages", "status"]),
     "fact access_component.damages", "is a list"),
    (lambda d: d["facts"]["damage.status"]["value"]["values"].update(exploded="zugangssperrend"), "fact damage.status", "not values of"),
    (lambda d: d["facts"]["stair.pitch_angle"]["value"].pop("unit"), "fact stair.pitch_angle", "needs the unit"),
    (lambda d: d["facts"].update({"stair.colour": copy.deepcopy(d["facts"]["stair.pitch_angle"])}), "fact stair.colour", "not a fact"),
])
def test_check_mapping_finds_schema_errors(fts_mapping, spec_rules, change, where, message):
    if where is None:  # an inconsistent value spec is a document error, before any schema check
        with pytest.raises(InvalidBinding):
            check_mapping(_broken(fts_mapping, lambda d: _strip_none(change, d)), _json(FTS_ONTOLOGY), spec_rules)
        return
    issues = check_mapping(_broken(fts_mapping, change), _json(FTS_ONTOLOGY), spec_rules)
    assert any(i.severity == "error" and i.where.startswith(where) and message in i.message for i in issues), issues


def _strip_none(change, d):
    change(d)
    v = d["facts"]["gate.closing_time"]["value"]
    for k in [k for k, x in v.items() if x is None]:
        del v[k]
    v["derive"] = "series"  # series without `item`


def test_check_mapping_warns_about_a_unit_that_contradicts_the_property_name(fts_mapping, spec_rules):
    fts_mapping["facts"]["stair.clear_width"]["value"]["unit"] = "m"
    issues = check_mapping(fts_mapping, _json(FTS_ONTOLOGY), spec_rules)
    assert [(i.severity, i.message) for i in issues] == [("warning", "unit 'm', but the property name 'clear_width_mm' suggests 'mm'")]


def test_a_proposed_fact_is_withheld_and_reported(fts_mapping, spec_rules, twin03):
    fts_mapping["facts"]["gate.closing_time"]["mapping"].update(status="proposed", confidence=0.9)
    fts_mapping["facts"]["gate.closing_time"]["mapping"].pop("review")
    binding = compile_mapping(fts_mapping)
    assert "gate.closing_time" not in binding.facts and binding.unconfirmed["gate.closing_time"] == "proposed"
    # the document keeps the twin's shape (a series), so the rule converts and the value is reported as withheld;
    # without it a realised fact could be refused as an unsupported construct, which names the wrong reason
    assert binding.realisations()["gate.closing_time"] == Realisation("series")
    conv = convert_rule(spec_rules, "r-8.1.2", realisations=binding.realisations())
    assert conv.supported
    index = TwinIndex(twin03)
    for obj, _, _ in subject_objects(binding, twin03, spec_rules["entities"], "gate"):
        bound = bind_object(conv, binding, index, obj, spec_rules["entities"])
        assert bound.inputs == {}
        assert [i.code for i in bound.issues] == ["unconfirmed_mapping"]
        assert "not confirmed" in bound.issues[0].message


def test_a_proposed_entity_never_decides_applicability(fts_mapping, spec_rules, twin03):
    fts_mapping["entities"]["gate"]["mapping"]["status"] = "proposed"
    binding = compile_mapping(fts_mapping)
    assert "gate" not in binding.entities and binding.unconfirmed_types == {"SelfClosingLeaf": "gate"}
    objects = subject_objects(binding, twin03, spec_rules["entities"], "gate")
    assert objects and all(not classified for _, _, classified in objects)


def test_a_rejected_entity_mapping_says_its_classes_are_not_the_entity(fts_mapping, spec_rules, twin03):
    """A person rejected the reading 'SelfClosingLeaf is a gate': its objects are not gates (as for a class no mapping
    names), not gates of unknown standing. A merely proposed reading stays withheld (the test above)."""
    fts_mapping["entities"]["gate"]["mapping"]["status"] = "rejected"
    binding = compile_mapping(fts_mapping)
    assert "gate" not in binding.entities and binding.unconfirmed_types == {}
    assert subject_objects(binding, twin03, spec_rules["entities"], "gate") == []


def test_unmapped_names_are_reported_as_such(fts_mapping, spec_rules, twin03):
    binding = compile_mapping(fts_mapping)
    conv = convert_rule(spec_rules, "r-7.3.1", realisations=binding.realisations())
    guard = next(o for o in twin03 if o["@type"] == "Guardrail")
    bound = bind_object(conv, binding, TwinIndex(twin03), guard, spec_rules["entities"])
    reasons = {i.fact: i.message for i in bound.issues if i.code == "unmapped"}
    assert reasons["guard.obstacle_present"] == ("guard.obstacle_present is not mapped to the twin: obstacles (WalkwayObstacle) "
                                                 "belong to platforms, not to guardrails")


@pytest.fixture(scope="module")
def robot_twin() -> list[dict]:
    return load_twin(ROBOT_DIR / "twin.json")


def test_robot_mapping_checks_clean(robot_mapping, robot_rules):
    assert check_mapping(robot_mapping, _json(ROBOT_DIR / "ontology.json"), robot_rules) == []
    assert compile_mapping(robot_mapping).realisations() == {"estop.recognisable": Realisation("allOf", 3),
                                                             "file.kept_for": Realisation("calendarSpan")}


def _bind(rules, mapping, twin, rule_id, oid):
    binding = compile_mapping(mapping)
    conv = convert_rule(rules, rule_id, realisations=binding.realisations())
    assert conv.supported, conv.unsupported
    obj = next(o for o in twin if o["@id"] == oid)
    return bind_object(conv, binding, TwinIndex(twin), obj, rules["entities"])


def test_a_flattened_path_collects_the_devices_of_every_component(robot_rules, robot_mapping, robot_twin):
    by = {o["@id"]: o for o in robot_twin}
    for cell in ("PalletisingCell/pal-1", "MachineTendingCell/mt-1", "LoadAssistStation/assist-1"):
        expected = sum(len(by[c].get("emergency_stop_devices", [])) for c in by[cell].get("components", []))
        bound = _bind(robot_rules, robot_mapping, robot_twin, "t-estop-count", cell)
        assert len(bound.inputs["cell__estop_devices"]) == expected and not bound.issues
    assert len(_bind(robot_rules, robot_mapping, robot_twin, "t-estop-count", "PalletisingCell/pal-1").inputs["cell__estop_devices"]) == 3
    assert _bind(robot_rules, robot_mapping, robot_twin, "t-estop-count", "MachineTendingCell/mt-1").inputs["cell__estop_devices"] == []


def test_a_flattened_path_without_missing_none_is_unknown_when_a_list_is_omitted(robot_rules, robot_mapping, robot_twin):
    del robot_mapping["facts"]["cell.estop_devices"]["value"]["missing"]
    bound = _bind(robot_rules, robot_mapping, robot_twin, "t-estop-count", "PalletisingCell/pal-1")
    assert "cell__estop_devices" not in bound.inputs  # an end effector records no device list: not known what it holds


def test_an_inverse_reference_reads_incorporation(robot_rules, robot_mapping, robot_twin):
    twin = robot_twin + [{"@type": "RobotManipulator", "@id": "RobotManipulator/spare", "placed_on_market": "2026-01-05"}]
    assert _bind(robot_rules, robot_mapping, twin, "t-instructions", "RobotManipulator/korvane-2").inputs["manipulator__incorporated"] is True
    spare = _bind(robot_rules, robot_mapping, twin, "t-instructions", "RobotManipulator/spare")
    assert spare.inputs == {"manipulator__incorporated": False}  # closed world (missing: none); instructions not recorded
    del robot_mapping["facts"]["manipulator.incorporated"]["value"]["missing"]
    assert _bind(robot_rules, robot_mapping, twin, "t-instructions", "RobotManipulator/spare").inputs == {}


def test_all_of_reads_each_operand(robot_rules, robot_mapping, robot_twin):
    bound = _bind(robot_rules, robot_mapping, robot_twin, "t-estop-recognisable", "EmergencyStopButton/deb-1-panel-es1")
    assert bound.inputs == {"estop__recognisable__op1": True, "estop__recognisable__op2": True, "estop__recognisable__op3": False}


def test_dates_are_exact_day_numbers(robot_rules, robot_mapping, robot_twin):
    bound = _bind(robot_rules, robot_mapping, robot_twin, "t-retention", "PalletisingCell/pal-1")
    assert bound.inputs == {"cell__placed_on_market": 20200, "cell__file_retention_end": 23793}  # 2025-04-22, 2035-02-22
    robot_twin = copy.deepcopy(robot_twin)
    cell = next(o for o in robot_twin if o["@id"] == "PalletisingCell/pal-1")
    for bad in ("2025-02-30", "22.04.2025", 20200):
        cell["placed_on_market"] = bad
        bound = _bind(robot_rules, robot_mapping, robot_twin, "t-retention", "PalletisingCell/pal-1")
        assert "cell__placed_on_market" not in bound.inputs and [i.code for i in bound.issues] == ["wrong_type"]


def test_a_twin_beyond_the_limits_is_refused_not_truncated(tmp_path):
    path = tmp_path / "twin.json"
    path.write_text(json.dumps([{"@id": f"X/{i}", "@type": "X"} for i in range(5)]))
    assert len(load_twin(path)) == 5
    with pytest.raises(ValueError, match="more than the limit 4"):
        load_twin(path, max_objects=4)
    with pytest.raises(ValueError, match="bytes, more than the limit 10"):
        load_twin(path, max_bytes=10)


def test_load_twin_keeps_decimals_exact():
    twin = load_twin(TWIN_03)
    run = next(o for o in twin if o["@type"] == "ClosingTestRun")
    assert isinstance(run["closing_time_s"], Decimal)


def test_an_inverse_step_reads_the_one_referring_object(robot_rules, robot_mapping, robot_twin):
    bound = _bind(robot_rules, robot_mapping, robot_twin, "t-file-kept", "ConformityDossier/pal-1-dossier")
    assert bound.inputs["file__kept_for__start_month"] == 12 * 2025 + 1  # PalletisingCell/pal-1 completed 2025-02-23
    assert bound.evidence["file__kept_for__start_month"]["sources"][-1] == "PalletisingCell/pal-1"
    twin = robot_twin + [{"@type": "MachineTendingCell", "@id": "MachineTendingCell/x", "dossier": "ConformityDossier/pal-1-dossier"}]
    bound = _bind(robot_rules, robot_mapping, twin, "t-file-kept", "ConformityDossier/pal-1-dossier")
    assert "file__kept_for__start_month" not in bound.inputs
    assert {i.code for i in bound.issues if i.datapoint.startswith("file__kept_for__start")} == {"not_unique"}


def test_check_mapping_resolves_inverse_steps(robot_mapping, robot_rules):
    onto = _json(ROBOT_DIR / "ontology.json")
    robot_mapping["facts"]["file.kept_for"]["value"]["operands"][0]["path"] = ["^manipulators", "completed_on"]
    issues = check_mapping(robot_mapping, onto, robot_rules)
    assert any(i.severity == "error" and "refer to 'ConformityDossier' through 'manipulators'" in i.message for i in issues), issues


@pytest.mark.parametrize("operands", [[{"path": ["completed_on"]}], [{"path": ["a"]}, {"path": ["b"]}, {"path": ["c"]}]])
def test_a_calendar_span_needs_exactly_two_dates(robot_mapping, operands):
    robot_mapping["facts"]["file.kept_for"]["value"]["operands"] = operands
    with pytest.raises(InvalidBinding, match="exactly two"):
        parse_mapping(robot_mapping)


def test_a_twin_class_is_mapped_to_one_entity(robot_mapping):
    """With two entities the binding could not classify its objects and they would drop out of every rule unseen."""
    robot_mapping["entities"]["file"]["classes"].append("RobotManipulator")
    with pytest.raises(InvalidBinding, match="already mapped to entity"):
        parse_mapping(robot_mapping)


def test_a_proposed_calendar_span_converts_and_is_withheld(robot_rules, robot_mapping, robot_twin):
    """Without the span's shape the rule would be refused as an unsupported unit (`a`): the wrong reason."""
    robot_mapping["facts"]["file.kept_for"]["mapping"].update(status="proposed")
    robot_mapping["facts"]["file.kept_for"]["mapping"].pop("review")
    bound = _bind(robot_rules, robot_mapping, robot_twin, "t-file-kept", "ConformityDossier/pal-1-dossier")
    assert bound.inputs == {}
    assert {i.code for i in bound.issues} == {"unconfirmed_mapping"}


def test_facts_resting_on_an_open_reading_are_withheld(fts_mapping, spec_rules, twin03):
    """A-4 / A-5 are proposed readings awaiting human confirmation: the facts that rest on them never decide, although
    the mapping of their classes and properties is confirmed. Accepting the assumption (with a review) releases them."""
    binding = compile_mapping(fts_mapping)
    held = {"edge.platform_height": "open assumption A-4", "guard.platform_height": "open assumption A-4",
            "edge.guard_assigned": "open assumption A-5"}
    assert {k: binding.unconfirmed.get(k) for k in held} == held
    assert not set(held) & set(binding.facts)
    assert binding.realisations()["edge.guard_assigned"] == Realisation("nonEmpty")  # the shape stays, the value is held
    for rid in ("r-7.1.1", "r-7.2.1"):
        conv = convert_rule(spec_rules, rid, realisations=binding.realisations())
        assert conv.supported
        for obj, _, classified in subject_objects(binding, twin03, spec_rules["entities"], conv.subject):
            bound = bind_object(conv, binding, TwinIndex(twin03), obj, spec_rules["entities"])
            held_here = [i for i in bound.issues if i.fact in held]
            assert held_here and all(i.code == "unconfirmed_mapping" and "open assumption" in i.message for i in held_here)
            assert not {d for d in bound.inputs if conv.datapoints[d].fact in held}
    released = compile_mapping(accept_proposed_readings(fts_mapping))
    assert set(held) <= set(released.facts)


def _mapping(entities: dict, facts: dict | None = None) -> dict:
    block = {"predicate_id": "skos:exactMatch", "object_id": [], "mapping_justification": "semapv:ManualMappingCuration",
             "status": "confirmed", "review": "r"}
    return {"mappingFormat": "odos-twin-mapping", "mappingVersion": "0.1", "id": "m",
            "ontology": {"schema": "https://example.invalid/s#", "format": "terminusdb-schema"},
            "reviews": {"r": {"reviewer": "t", "date": "2026-12-11"}},
            "entities": {n: {**e, "mapping": dict(block)} for n, e in entities.items()},
            "facts": {n: {"value": v, "mapping": dict(block)} for n, v in (facts or {}).items()}, "unmapped": {}}


def test_a_class_is_shared_only_when_both_entities_declare_it():
    with pytest.raises(InvalidBinding, match="sharedWith"):
        parse_mapping(_mapping({"lift": {"classes": ["Lift"]}, "car": {"classes": ["Lift"]}}))
    with pytest.raises(InvalidBinding, match="sharedWith"):
        parse_mapping(_mapping({"lift": {"classes": ["Lift"], "sharedWith": ["car"]}, "car": {"classes": ["Lift"]}}))
    binding = compile_mapping(_mapping({"lift": {"classes": ["Lift"], "sharedWith": ["car"]},
                                        "car": {"classes": ["Lift"], "sharedWith": ["lift"]}}))
    assert binding.entities_of("Lift") == ["car", "lift"]
    declared = {"car": {}, "lift": {}}  # the rule set's entities
    assert binding.entity_of("Lift", "car", declared) == "car" and binding.entity_of("Lift", "lift", declared) == "lift"
    assert binding.entity_of("Lift") is None  # without the rule's subject the choice is not determined


def test_where_and_item_are_only_allowed_with_aggregates():
    with pytest.raises(InvalidBinding):
        parse_mapping(_mapping({"e": {"classes": ["A"]}}, {"e.f": {"path": ["x"], "where": [{"path": ["k"], "equals": "v"}]}}))
    with pytest.raises(InvalidBinding):
        parse_mapping(_mapping({"e": {"classes": ["A"]}}, {"e.f": {"path": ["xs"], "derive": "sum"}}))  # sum needs item


def test_an_item_may_be_one_nested_aggregate_and_no_more():
    nested = {"path": ["tours"], "derive": "min", "unit": "m", "item": {"path": ["legs"], "derive": "sum", "item": ["length_m"]}}
    binding = compile_mapping(_mapping({"e": {"classes": ["Depot"]}}, {"e.f": nested}))
    inner = binding.facts["e.f"].item_binding
    assert inner is not None and inner.derive == "sum" and inner.path == ("legs",) and inner.item_path == ("length_m",)
    assert binding.facts["e.f"].item_path == ()
    for bad in ({**nested, "derive": "any"},  # a boolean aggregate reads no computed number
                {**nested, "item": {"path": ["legs"], "derive": "sum"}},  # the inner sum needs its item
                {**nested, "item": {"path": ["legs"], "derive": "sum", "item": {"path": ["x"], "derive": "sum", "item": ["y"]}}},  # one level
                {**nested, "item": {"path": ["legs"], "derive": "every", "item": ["ok"]}},
                {**nested, "item": {"path": ["legs"], "derive": "count", "item": ["length_m"]}},
                {**nested, "item": {"path": ["legs"], "derive": "sum", "item": ["length_m"], "unit": "m"}}):
        with pytest.raises(InvalidBinding):
            parse_mapping(_mapping({"e": {"classes": ["Depot"]}}, {"e.f": bad}))


def test_a_nested_aggregate_is_checked_against_the_schema():
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Depot", "tours": {"@type": "Set", "@class": "Tour"}},
              {"@type": "Class", "@id": "Tour", "legs": {"@type": "Set", "@class": "Leg"}, "driver": "xsd:string"},
              {"@type": "Class", "@id": "Leg", "length_m": {"@type": "Optional", "@class": "xsd:decimal"}}]
    rules = {"entities": {"e": {}}, "facts": {"e.f": {"type": "quantity", "unit": "m"}}}

    def errors(item: dict, **more) -> list[str]:
        spec = {"path": ["tours"], "derive": "min", "unit": "m", "item": item, **more}
        return [i.message for i in check_mapping(_mapping({"e": {"classes": ["Depot"]}}, {"e.f": spec}), schema, rules) if i.severity == "error"]

    assert not errors({"path": ["legs"], "derive": "sum", "item": ["length_m"]})
    assert any("item list" in m for m in errors({"path": ["stops"], "derive": "sum", "item": ["length_m"]}))
    assert any("needs a list" in m for m in errors({"path": ["driver"], "derive": "sum", "item": ["length_m"]}))
    assert any("item value" in m for m in errors({"path": ["legs"], "derive": "sum", "item": ["width_m"]}))
    assert any("plain number" in m for m in errors({"path": ["legs"], "derive": "count"}))


def test_a_path_only_some_classes_of_an_entity_carry_is_a_warning_for_the_others():
    """An entity mapped to several twin classes, a value only some of them record: the others stay without the fact
    (a warning, their objects are undecided). A path no class carries, or a closed-world reading of it, stays an error."""
    schema = [{"@type": "@context", "@schema": "https://example.invalid/s#", "@base": "https://example.invalid/d/"},
              {"@type": "Class", "@id": "Ramp", "clear_width_mm": "xsd:decimal"}, {"@type": "Class", "@id": "Hatch", "locked": "xsd:boolean"}]
    rules = {"schemaVersion": "3.0", "entities": {"access": {"label": "access"}},
             "facts": {"access.width": {"label": "width", "type": "quantity", "unit": "mm"}, "access.locked": {"label": "locked", "type": "boolean"}}}
    entities = {"access": {"classes": ["Ramp", "Hatch"]}}
    issues = check_mapping(_mapping(entities, {"access.width": {"path": ["clear_width_mm"], "unit": "mm"}}), schema, rules)
    assert [(i.severity, i.where) for i in issues] == [("warning", "fact access.width (Hatch)")]
    assert "stays missing for Hatch objects" in issues[0].message and "Ramp" in issues[0].message
    wrong = check_mapping(_mapping(entities, {"access.width": {"path": ["clear_width"], "unit": "mm"}}), schema, rules)
    assert sorted((i.severity, i.where) for i in wrong) == [("error", "fact access.width (Hatch)"), ("error", "fact access.width (Ramp)")]
    closed = check_mapping(_mapping(entities, {"access.locked": {"path": ["locked"], "derive": "present"}}), schema, rules)
    assert ("error", "fact access.locked (Ramp)") in [(i.severity, i.where) for i in closed]  # absent would read as false
