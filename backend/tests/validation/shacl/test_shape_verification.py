"""The automatic check of generated shapes, and the verdicts that rest on it. No test calls a model.

All twins and rules are invented. The expected results are written by hand or come from the reference oracle of Rule JSON 3.0
(`rule_json_v3/oracle.py`), which shares no code with the evaluation under test."""

from __future__ import annotations

import itertools
import json
import random
from types import SimpleNamespace
from typing import Any

import pytest
from rdflib import Graph, URIRef

from odos.validation import run_validation_pipeline
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult, ShapeEvidence
from odos.validation.shacl.rule_reading import (
    FULFILLED, NOT_APPLICABLE, NOT_VIOLATED, POSSIBLY_VIOLATED, UNKNOWN, VIOLATED, NotReadable, RuleReading, TwinData, facts_of,
)
from odos.validation.shacl.saved_reports import withhold_unverified_verdicts
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule, unrecorded_conditions
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shacl.shape_examples import Example, disagreements, opposites
from odos.validation.shacl.shape_verification import (
    Verification, claimed_differences, compare_examples, differences_request, expected_results, reading_request, usable_reading, verify_shape, without_refuted,
)
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import build_twin_catalog
from odos.validation.shared.triage_scout import scout_patterns, triage_rules
from odos.validation.shared.twin_explorer import build_twin_explorer_snapshot
from odos.validation.shared.twin_indexer import index_twin, load_twin_graph
from rule_json_v3 import oracle

PREFIXES = """@prefix ex: <http://example.org/> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def fact(name: str) -> dict[str, str]:
    return {"fact": f"door.{name}"}


def width(value: float, unit: str = "mm") -> dict[str, Any]:
    return {"op": ">=", "args": [fact("width"), {"value": value, "unit": unit}]}


TEMPORARY = {"when": fact("temporary"), "effect": "not_applicable"}
RULE: dict[str, Any] = {
    "schemaVersion": "3.0", "id": "r-1", "type": "requirement", "modality": "must", "subject": "door",
    "text": "External doors are at least 0.90 m wide. This does not apply to temporary doors.",
    "when": fact("external"), "require": width(0.9, "m"), "exceptions": [TEMPORARY]}
FACTS = {"door.width": {"path": "ex:width_mm"}, "door.external": {"path": "ex:external"}, "door.temporary": {"path": "ex:temporary"}}
DOORS = """ex:a a ex:Door ; ex:width_mm 1000 ; ex:external true ; ex:temporary false .
ex:b a ex:Door ; ex:width_mm 850 ; ex:external false ; ex:temporary false .
ex:c a ex:Door ; ex:width_mm 900 ; ex:external true ; ex:temporary true .
ex:w a ex:Window ; ex:glazed true .
"""
LOW = DOORS + "ex:d a ex:Door ; ex:width_mm 800 ; ex:external true ; ex:temporary false .\n"
RIGHT = "$this ex:external true ; ex:width_mm ?w OPTIONAL { $this ex:temporary ?t } FILTER(?w < 900) FILTER(?t = false)"


class Client:
    """Answers with the given objects, one per request, and keeps the requests. An exception is raised."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.requests = list(answers), []

    def converse(self, system: str, user: str, **_: Any) -> Any:
        self.requests.append(SimpleNamespace(system=system, user=user))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=json.dumps(answer), input_tokens=10, output_tokens=1)


def graph(turtle: str) -> Graph:
    return Graph().parse(data=PREFIXES + turtle, format="turtle")


def shape(where: str, cls: str = "ex:Door") -> str:
    return PREFIXES + f'''ex:S a sh:NodeShape ; sh:targetClass {cls} ;
        sh:sparql [ sh:message "m" ; sh:select """PREFIX ex: <http://example.org/> SELECT $this WHERE {{ {where} }}""" ] .'''


def binding(facts: dict[str, Any] = FACTS, cls: str = "ex:Door", unsure: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"objects": [{"class": cls, "where": ""}], "unsure": list(unsure), "facts": facts}


def outcomes(data: str, rule: dict[str, Any], read: dict[str, Any]) -> dict[str, str]:
    twin = graph(data)
    reading = RuleReading(rule, read, TwinData(twin, {"ex": "http://example.org/"}))
    return {str(n).rsplit("/", 1)[-1]: reading.outcome(n) for n in reading.subjects()}


def checked(where: str, *, data: str = DOORS, rule: dict[str, Any] = RULE, facts: dict[str, Any] = FACTS) -> Verification:
    twin = graph(data)
    return verify_shape(shape(where), rule, binding(facts), build_twin_catalog(twin), twin, [])


# ── the rule on the data of the twin ─────────────────────────────────────────────────────────────────────────────────

def test_the_results_of_a_rule_with_a_condition_an_exception_and_another_unit() -> None:
    assert outcomes(LOW, RULE, binding()) == {"a": FULFILLED, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE, "d": VIOLATED}


@pytest.mark.parametrize(("data", "expected"), [
    ("ex:external true ; ex:temporary false", UNKNOWN),  # no width
    ("ex:width_mm 800 ; ex:external true", POSSIBLY_VIOLATED),  # too narrow, but it may be a temporary door
    ("ex:width_mm 1000 ; ex:temporary false", NOT_VIOLATED),  # wide enough, whether the rule applies or not
    ("ex:width_mm 1000", NOT_VIOLATED), ("ex:external true", UNKNOWN),
    ("ex:width_mm 800 ; ex:temporary true", NOT_APPLICABLE)])
def test_missing_values_leave_a_result_open_unless_it_cannot_depend_on_them(data: str, expected: str) -> None:
    assert outcomes(DOORS + f"ex:x a ex:Door ; {data} .", RULE, binding())["x"] == expected


def test_a_fact_the_twin_does_not_record_never_settles_a_result() -> None:
    assert outcomes(LOW, RULE, binding({**FACTS, "door.temporary": None})) == {"a": NOT_VIOLATED, "b": NOT_APPLICABLE, "c": NOT_VIOLATED, "d": POSSIBLY_VIOLATED}
    assert set(outcomes(LOW, RULE, binding({**FACTS, "door.width": None})).values()) <= {UNKNOWN, NOT_APPLICABLE}


ROOM: dict[str, Any] = {**RULE, "subject": "room", "exceptions": []}
ROOM.pop("when")
COUNTED = {"op": ">=", "args": [{"op": "count", "over": "room.windows", "as": "$w"}, {"value": 1}]}
GLAZED = {"op": "all", "over": "room.windows", "as": "$w", "args": [{"fact": "$w.glazed"}]}
WINDOWS = {"room.windows": {"path": "ex:windows"}, "room.windows[].glazed": {"path": "ex:glazed"}}


@pytest.mark.parametrize(("require", "with_none"), [(COUNTED, VIOLATED), (GLAZED, FULFILLED), ({"op": "not", "args": [COUNTED]}, FULFILLED)])
def test_a_relation_that_is_not_recorded_is_not_an_empty_one(require: dict[str, Any], with_none: str) -> None:
    """Room b states that it has no windows, room c states nothing about windows, although other rooms do."""
    twin, _ = load_twin_graph(json.dumps([
        {"@id": "a", "@type": "Room", "windows": ["w"]}, {"@id": "b", "@type": "Room", "windows": []}, {"@id": "c", "@type": "Room", "windows": None},
        {"@id": "d", "@type": "Room"}, {"@id": "w", "@type": "Window", "glazed": True, "height": 1.5}]).encode(), "t.json")
    for data in (twin, with_exact_numbers(twin)):  # the copy with exact numbers knows it as well
        reading = RuleReading({**ROOM, "require": require}, binding(WINDOWS, "ex:Room"), TwinData(data, {"ex": "urn:odos:twin:"}))
        assert [reading.outcome(URIRef(f"urn:odos:twin:{n}")) for n in "bcd"] == [with_none, UNKNOWN, UNKNOWN]


def test_a_relation_in_the_other_direction_is_never_recorded_as_empty() -> None:
    data = "ex:a a ex:Room . ex:b a ex:Room . ex:w a ex:Window ; ex:room ex:a ."
    assert outcomes(data, {**ROOM, "require": COUNTED}, binding({"room.windows": {"path": "^ex:room"}}, "ex:Room")) == {"a": FULFILLED, "b": UNKNOWN}


def test_the_empty_list_of_rdf_is_a_recorded_empty_relation() -> None:
    data = "ex:a a ex:Room ; ex:windows ex:w . ex:b a ex:Room ; ex:windows () . ex:w a ex:Window ."
    assert outcomes(data, {**ROOM, "require": COUNTED}, binding(WINDOWS, "ex:Room")) == {"a": FULFILLED, "b": VIOLATED}


def test_a_recorded_state_can_rule_out_an_exception() -> None:
    excluded = {"excluded_by": {"op": "==", "args": [{"path": "ex:kind"}, "fire door"]}}
    data = """ex:x a ex:Door ; ex:width_mm 800 ; ex:external true ; ex:kind "fire door" .
              ex:y a ex:Door ; ex:width_mm 800 ; ex:external true ; ex:kind "other" ."""
    assert outcomes(data, RULE, binding({**FACTS, "door.temporary": excluded})) == {"x": VIOLATED, "y": POSSIBLY_VIOLATED}


def test_values_in_different_quantities_are_not_compared() -> None:
    with pytest.raises(NotReadable):
        outcomes(DOORS.replace("width_mm", "weight_kg"), RULE, binding({**FACTS, "door.width": {"path": "ex:weight_kg"}}))
    with pytest.raises(NotReadable):  # no unit is recorded
        outcomes(DOORS.replace("width_mm", "width"), RULE, binding({**FACTS, "door.width": {"path": "ex:width"}}))


def test_a_rule_without_formal_logic_is_not_read() -> None:
    for other in ({"schemaVersion": "2.0"}, {"modality": None}, {"require": None}):
        with pytest.raises(NotReadable):
            facts_of({**RULE, **other})


def random_rule(rnd: random.Random) -> dict[str, Any]:
    def condition(depth: int = 0) -> dict[str, Any]:
        kind = rnd.choice(["flag", "width", "height", "and", "or", "not"] if depth < 2 else ["flag", "width", "height"])
        if kind == "flag":
            return fact(rnd.choice(["external", "temporary"]))
        if kind in ("width", "height"):
            limit = {"value": 0.9, "unit": "m"} if kind == "width" else {"value": 200, "unit": "cm"}
            return {"op": rnd.choice(["<", "<=", ">", ">=", "==", "!="]), "args": [fact(kind), limit]}
        return {"op": kind, "args": [condition(depth + 1) for _ in range(1 if kind == "not" else 2)]}

    exceptions = [{"when": condition(1), "effect": effect, **({} if effect == "not_applicable" else {"require": condition(1)})}
                  for effect in rnd.sample(["not_applicable", "alternative", "replace"], rnd.randint(0, 2))]
    return {**RULE, "modality": rnd.choice(["must", "must_not"]), "when": condition(), "require": condition(), "exceptions": exceptions}


def test_random_rules_give_the_results_of_the_reference_oracle() -> None:
    """The oracle knows no "possibly violated" and no "not violated"; both are open results there. Where it decides, the results are the same. Where it does
    not, "not violated" is proved: however the missing values are filled in, the oracle never finds a violation. One difference is meant: an alternative to a prohibition has no clear meaning and stays open."""
    names = {"width": ("width_mm", [None, 899, 900, 901]), "height": ("height_mm", [None, 1999, 2000, 2001]),
             "external": ("external", [None, True, False]), "temporary": ("temporary", [None, True, False])}
    expected_of = {"COMPLIANT": FULFILLED, "NON_COMPLIANT": VIOLATED, "NOT_APPLICABLE": NOT_APPLICABLE}
    facts = {f"door.{n}": {"path": f"ex:{p}"} for n, (p, _) in names.items()}
    rnd, seen, proved = random.Random(7), set(), 0

    def about(values: dict[str, Any]) -> dict[str, Any]:
        return {"entity": "door", "facts": {f"door.{n}": {"value": v, "unit": "mm"} if n in ("width", "height") else v for n, v in values.items() if v is not None}}

    for _ in range(300):
        rule = random_rule(rnd)
        rules = oracle.RuleSet({"schemaVersion": "3.0", "entities": {"door": {}}, "rules": [rule]})
        rows, doors = [], []
        for number in range(8):
            values = {n: rnd.choice(options) for n, (_, options) in names.items()}
            rows.append(f"ex:d{number} a ex:Door" + "".join(
                f" ; ex:{names[n][0]} {str(v).lower()}" for n, v in values.items() if v is not None) + " .")
            doors.append(values)
        found = outcomes("\n".join(rows), rule, binding(facts))
        for number, door in enumerate(doors):
            status, here = oracle.evaluate(rules, rule, about(door))["status"], found[f"d{number}"]
            seen.add(status)
            unclear = rule["modality"] == "must_not" and any(e["effect"] == "alternative" for e in rule["exceptions"])
            allowed = {expected_of[status]} if status in expected_of else {UNKNOWN, POSSIBLY_VIOLATED}
            if here == NOT_VIOLATED and status not in expected_of:
                filled = [dict(zip(names, v, strict=True)) for v in itertools.product(*([door[n]] if door[n] is not None else names[n][1][1:] for n in names))]
                assert "NON_COMPLIANT" not in {oracle.evaluate(rules, rule, about(values))["status"] for values in filled}, (rule, door)
                proved += 1
                continue
            assert here in (allowed | {UNKNOWN, POSSIBLY_VIOLATED} if unclear else allowed), (rule, door, status, here)
    assert len(seen & set(expected_of)) == 3 and proved > 50


# ── comparing a shape with its rule ──────────────────────────────────────────────────────────────────────────────────

def test_a_right_shape_is_verified_although_the_twin_has_no_violation() -> None:
    found = checked(RIGHT)
    assert found.verified and found.violations > 0 and found.classes == ["http://example.org/Door"], found.reasons


WRONG = {
    "limit": RIGHT.replace("900", "910"),
    "operator": RIGHT.replace("?w < 900", "?w <= 900"),
    "direction": RIGHT.replace("?w < 900", "?w > 900"),
    "unit": RIGHT.replace("900", "0.9"),
    "applicability missing": RIGHT.replace("ex:external true ; ", ""),
    "applicability inverted": RIGHT.replace("external true", "external false"),
    "exception missing": RIGHT.replace("FILTER(?t = false)", ""),
    "exception inverted": RIGHT.replace("?t = false", "?t = true"),
    "logical operator": "$this ex:external ?e ; ex:temporary ?t ; ex:width_mm ?w FILTER(?w < 900 && (?e = true || ?t = false))",
    "nothing": RIGHT.replace("?w < 900", "?w < 0"),
    "property": RIGHT.replace("ex:width_mm", "ex:height_mm")}


@pytest.mark.parametrize("wrong", WRONG)
def test_a_shape_with_one_mistake_is_not_verified(wrong: str) -> None:
    """The twin itself shows none of these mistakes: only changed data does."""
    data = DOORS.replace("ex:external", "ex:height_mm 2100 ; ex:external")
    assert checked(RIGHT, data=data).verified
    found = checked(WRONG[wrong], data=data)
    assert not found.verified and found.reasons


def test_a_shape_for_other_objects_is_not_verified() -> None:
    twin = graph(DOORS.replace("ex:glazed true", "ex:width_mm 500"))
    found = verify_shape(shape("$this ex:width_mm ?w FILTER(?w < 900)", "ex:Door, ex:Window"), {**RULE, "when": None, "exceptions": []}, binding(),
                         build_twin_catalog(twin), twin, [])
    assert not found.verified and "w" in found.reasons[0]


def test_a_shape_is_not_verified_if_the_requirement_is_not_recorded() -> None:
    found = checked(RIGHT, facts={**FACTS, "door.width": None})
    assert not found.verified and found.reasons


def test_a_similar_fact_counts_as_not_recorded() -> None:
    entry = {"says": "nominal width", "twin": {"path": "ex:width_mm"}, "counterexample": "the clear width is smaller", "meaning": "similar"}
    read = usable_reading({"objects": [{"class": "ex:Door"}], "facts": {
        "door.width": entry, "door.external": {**entry, "meaning": "same", "counterexample": ""}, "door.temporary": {**entry, "meaning": "same"}}})
    assert read["facts"] == {"door.width": None, "door.external": {"path": "ex:width_mm"}, "door.temporary": None}  # the last one contradicts itself


AND, OR = ({"op": op, "args": [{"path": "ex:p"}, {"not_recorded": why}]} for op, why in (("and", "what the fact asks beyond this"), ("or", "the other cases of the fact")))


@pytest.mark.parametrize(("name", "pair", "opposite", "expected"), [
    ("door.width", [52, 60], "", {"at_least": {"path": "ex:p"}}), ("door.width", [52, 40], "", {"at_most": {"path": "ex:p"}}),
    ("door.width", [None, 52], "", {"path": "ex:p"}), ("door.temporary", [None, True], "", {"path": "ex:p"}),  # only a gap in the data
    ("door.temporary", [True, False], "", AND), ("door.temporary", [False, True], "", OR),
    # it can go the other way, there is no example, or the fact is of another kind
    ("door.width", [52, 60], "it could be smaller", None), ("door.width", None, "", None), ("door.width", [52, 52], "", None), ("door.width", ["52", "60"], "", None),
    ("door.width", [True, False], "", None), ("door.temporary", [1, 2], "", None)])
def test_a_fact_recorded_on_one_side_keeps_the_other_side_open(name: str, pair: Any, opposite: str, expected: Any) -> None:
    entry = {"twin": {"path": "ex:p"}, "counterexample": "something is not included", "pair": pair, "opposite": opposite, "meaning": "one-sided"}
    assert usable_reading({"facts": {name: entry}}, RULE)["facts"] == {name: expected}


@pytest.mark.parametrize(("judged", "expected"), [
    ({1: "wrong data", 2: "gap"}, {"path": "ex:p"}), ({1: "real", 2: "wrong data"}, {"at_least": {"path": "ex:p"}}), ({1: "not asked", 2: "real"}, {"at_most": {"path": "ex:p"}}),
    ({1: "real", 2: "real"}, None), ({}, None), ({2: "maybe"}, None)])
def test_only_a_difference_that_can_happen_limits_what_the_twin_records(judged: dict[int, str], expected: Any) -> None:
    entry = {"says": "peak", "twin": {"path": "ex:p"}, "counterexample": "17 is recorded, it was 19", "pair": [17, 19], "opposite": "it was 15", "meaning": "similar"}
    answer = {"facts": {"door.width": entry, "door.external": {"twin": None, "counterexample": "x", "meaning": "absent"}}}
    cases = claimed_differences(answer)
    assert cases == [("door.width", "counterexample"), ("door.width", "opposite")]
    assert "sh:" not in differences_request(RULE, ["A door is a door."], answer, cases)
    left = without_refuted(answer, cases, {"cases": [{"case": n, "result": result} for n, result in judged.items()]})
    assert usable_reading(left, RULE)["facts"] == {"door.width": expected, "door.external": None}


def test_a_difference_that_contradicts_the_data_is_dropped_by_an_independent_look() -> None:
    doubted = read_as("door.width", meaning="similar", counterexample="800 is recorded, but it was 950", pair=[800, 950], opposite="950 is recorded, but it was 800")
    judged = {"cases": [{"case": n, "why": "the record is right", "result": "wrong data"} for n in (1, 2)]}
    client = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, doubted, doubted, judged)
    (found,) = pipeline(client, InMemoryShapeCache()).findings
    assert found.status == "fail" and not client.answers and "sh:" not in client.requests[-1].system + client.requests[-1].user


BOUND = "ex:a a ex:Door ; ex:width_mm 1000 ; ex:external true ; ex:temporary false . ex:d a ex:Door ; ex:width_mm 800 ; ex:external true ; ex:temporary false ."


@pytest.mark.parametrize(("width", "expected"), [
    ({"at_least": {"path": "ex:width_mm"}}, {"a": FULFILLED, "d": UNKNOWN}),
    ({"at_most": {"path": "ex:width_mm"}}, {"a": UNKNOWN, "d": VIOLATED}),
    ({"at_least": {"path": "ex:width_mm"}, "at_most": {"op": "+", "args": [{"path": "ex:width_mm"}, {"value": 50, "unit": "mm"}]}}, {"a": FULFILLED, "d": VIOLATED}),
    ({"at_least": {"path": "ex:width_mm"}, "at_most": {"op": "+", "args": [{"path": "ex:width_mm"}, {"value": 100, "unit": "mm"}]}}, {"a": FULFILLED, "d": UNKNOWN}),
    ({"op": "min", "args": [{"path": "ex:width_mm"}, {"path": "ex:second_mm"}]}, {"a": UNKNOWN, "d": VIOLATED}),  # one of two is not known
    ({"op": "max", "args": [{"path": "ex:width_mm"}, {"path": "ex:second_mm"}]}, {"a": FULFILLED, "d": UNKNOWN}),
    ({"op": "*", "args": [{"at_least": {"path": "ex:width_mm"}}, 2]}, {"a": FULFILLED, "d": FULFILLED}),
    ({"op": "*", "args": [{"at_least": {"path": "ex:width_mm"}}, -1]}, {"a": VIOLATED, "d": VIOLATED})])
def test_a_bound_decides_only_what_it_settles(width: dict[str, Any], expected: dict[str, str]) -> None:
    assert outcomes(BOUND, RULE, binding({**FACTS, "door.width": width})) == expected


def test_bounds_that_contradict_each_other_are_not_used() -> None:
    with pytest.raises(NotReadable):
        outcomes(BOUND, RULE, binding({**FACTS, "door.width": {"at_least": {"value": 2, "unit": "m"}, "at_most": {"path": "ex:width_mm"}}}))


TEMPORARILY_NARROW = DOORS + "ex:t a ex:Door ; ex:width_mm 800 ; ex:external true ; ex:temporary true .\n"
IGNORES_EXCEPTION = "$this ex:external true ; ex:width_mm ?w FILTER(?w < 900)"


@pytest.mark.parametrize("temporary", [
    False, "ex:temporary", {"value": False}, {}, {"path": 5}, {"path": "ex:temporary", "unit": "mm"}, {"path": "ex:temporary", "not_recorded": "x"},
    {"op": "or", "args": []}, {"op": "or", "args": [False]}, {"op": "not"}, {"op": "==", "args": ["a", "b"]}, {"op": "==", "args": [{"path": "ex:temporary"}]},
    {"op": "in", "args": [{"path": "ex:temporary"}, "abc"]}, {"op": "in", "args": [{"path": "ex:temporary"}, []]}, {"op": "like", "args": [{"path": "ex:temporary"}]},
    {"op": "any", "over": "ex:temporary"}, {"op": "any", "over": ".", "args": [False]}, {"cases": []}, {"cases": [{"then": False}]}, {"cases": [{"when": True, "then": False}]},
    {"excluded_by": True}, {"stated": "."}, {"stated": ".[a=ex:Unknown]"}, {"stated": "ex:unknown"}])
def test_a_reading_that_does_not_rest_on_the_twin_never_supports_a_shape(temporary: Any) -> None:
    """Shape and reading share a mistake: both take no door for a temporary one. The shape alone would be found out by a correct reading."""
    twin = graph(TEMPORARILY_NARROW)
    found = verify_shape(shape(IGNORES_EXCEPTION), RULE, binding({**FACTS, "door.temporary": temporary}), build_twin_catalog(twin), twin, [])
    assert not found.verified and "reading of the" in found.reasons[0], found.reasons


@pytest.mark.parametrize("kind", ["emergency", "Notleuchte"])
def test_a_filter_for_a_text_the_twin_never_uses_supports_no_shape(kind: str) -> None:
    twin = graph("""ex:a a ex:Room ; ex:windows ex:l . ex:b a ex:Room ; ex:windows ex:n . ex:l a ex:Lamp ; ex:kind "Notleuchte" . ex:n a ex:Lamp ; ex:kind "Normal" .""")
    found = verify_shape(shape(f'FILTER NOT EXISTS {{ $this ex:windows/ex:kind "{kind}" }}', "ex:Room"), {**ROOM, "require": COUNTED},
                         binding({"room.windows": {"path": f'ex:windows[ex:kind="{kind}"]'}}, "ex:Room"), build_twin_catalog(twin), twin, [])
    assert found.verified is (kind == "Notleuchte"), found.reasons


@pytest.mark.parametrize("change", [
    {"objects": [{"class": "ex:Door", "where": "[ex:external=true]/ex:width_mm"}]}, {"objects": ["ex:Door"]}, {"objects": [{}]}, {"unsure": "ex:Hatch"},
    {"unsure": ["ex:Hatch"]}, {"unsure": ["ex:Door"]}, {"facts": None}, {"facts": []}])
def test_a_reading_with_unusable_classes_or_facts_supports_no_shape(change: dict[str, Any]) -> None:
    twin = graph(DOORS)  # it has no class ex:Hatch, and ex:Door is not both certain and unsure
    found = verify_shape(shape(RIGHT), RULE, {**binding(), **change}, build_twin_catalog(twin), twin, [])
    assert not found.verified and found.reasons and "did not finish" not in found.reasons[0], found.reasons


@pytest.mark.parametrize("answer", [
    {}, {"facts": []}, {"facts": {}, "objects": {"class": "ex:Door"}}, {"facts": {}, "objects": ["ex:Door"]}, {"facts": {}, "objects": [{"where": ""}]},
    {"facts": {}, "unsure": "ex:Hatch"}, {"facts": {}, "unsure": [{"class": "ex:Hatch"}]}])
def test_a_part_of_the_answer_that_cannot_be_read_is_not_left_out(answer: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        usable_reading(answer)


@pytest.mark.parametrize("found", [None, "ex:width_mm", {"meaning": "same"}, {"meaning": "same", "twin": None}, {"twin": {"path": "ex:width_mm"}}])
def test_an_incomplete_entry_counts_as_not_recorded(found: Any) -> None:
    assert usable_reading({"facts": {"door.width": found}})["facts"] == {"door.width": None}


@pytest.mark.parametrize("wanted", ['"true"', "ex:yes", "1"])
def test_a_filter_for_another_kind_of_value_is_no_answer(wanted: str) -> None:
    facts = {**FACTS, "door.temporary": {"stated": f".[ex:temporary={wanted}]"}}
    assert outcomes(LOW, RULE, binding(facts)) == {"a": NOT_VIOLATED, "b": NOT_APPLICABLE, "c": NOT_VIOLATED, "d": POSSIBLY_VIOLATED}


def test_an_unusable_reading_of_a_stored_shape_raises_only_not_readable() -> None:
    twin = graph(DOORS)
    for broken in ({}, {"facts": {}, "objects": 5}, binding({**FACTS, "door.width": {"op": "-", "args": [{"path": "ex:external"}]}}), None):
        with pytest.raises(NotReadable):
            expected_results(RULE, broken, {"ex": "http://example.org/"}, ["http://example.org/Door"], twin)  # type: ignore[arg-type]


HATCH = "ex:h a ex:Hatch ; ex:width_mm 500 ; ex:external true ; ex:temporary false .\n"


@pytest.mark.parametrize(("data", "expected"), [
    (HATCH, UNKNOWN), (HATCH.replace("ex:external true ; ", ""), UNKNOWN), (HATCH.replace("500", "950"), None), (HATCH.replace("external true", "external false"), None),
    ("ex:h a ex:Hatch ; ex:external true .\n", None)])
def test_a_class_that_the_reading_forgot_leaves_the_rule_open(data: str, expected: str | None) -> None:
    """The hatch records a clear width as a door does, but the reading names it neither as certain nor as unsure. It matters only if it does not fulfil the rule."""
    found = expected_results(RULE, binding(), {"ex": "http://example.org/"}, ["http://example.org/Door"], graph(DOORS + data))
    assert found.get("http://example.org/h") == expected and found["http://example.org/a"] == FULFILLED


def test_an_object_of_a_subclass_is_an_object_of_the_class() -> None:
    data = DOORS + "ex:FireDoor <http://www.w3.org/2000/01/rdf-schema#subClassOf> ex:Door . ex:f a ex:FireDoor ; ex:width_mm 600 ; ex:external true ; ex:temporary false ."
    assert outcomes(data, RULE, binding())["f"] == VIOLATED
    assert not checked(RIGHT + " FILTER EXISTS { $this a ex:Door }", data=data).verified  # this shape does not report it


def test_a_class_that_is_both_certain_and_unsure_is_unsure() -> None:
    found = expected_results(RULE, binding(unsure=("ex:Door",)), {"ex": "http://example.org/"}, ["http://example.org/Door"], graph(LOW))
    assert set(found.values()) == {UNKNOWN}


def test_the_question_about_the_facts_shows_neither_shape_nor_analysis() -> None:
    question = reading_request("The rule: ...", RULE)
    assert all(name in question for name in FACTS) and "sh:" not in question


# ── verdicts ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def run(data: str, expected: dict[str, str], *, where: str = RIGHT, rule: dict[str, Any] = RULE) -> list[Any]:
    return execute_shacl_for_rule(graph(data), shape(where), rule, shape_verified=True, expected={f"http://example.org/{k}": v for k, v in expected.items()})


def test_compliant_needs_every_object_decided_and_one_fulfilled() -> None:
    (found,) = run(DOORS, {"a": FULFILLED, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE})
    assert found.status == "pass" and len(found.provenance.notApplicableEntityIris) == 2
    (found,) = run(DOORS, {"a": UNKNOWN, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE})
    assert found.status == "needs_data" and found.provenance.undecidedEntityIris == ["http://example.org/a"]


def test_not_applicable_needs_a_certain_answer_for_every_object() -> None:
    data = DOORS.replace("ex:external true", "ex:external false")
    (found,) = run(data, dict.fromkeys("abc", NOT_APPLICABLE))
    assert found.status == "not_applicable"
    (found,) = run(data, {"a": UNKNOWN, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE})
    assert found.status == "needs_data"
    assert [f.status for f in run("ex:w a ex:Window .", {})] == ["needs_data"]  # no object at all


def test_non_compliant_needs_shape_and_rule() -> None:
    assert [f.status for f in run(LOW, {"a": FULFILLED, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE, "d": VIOLATED})] == ["fail"]
    (found,) = run(LOW, {"a": FULFILLED, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE, "d": POSSIBLY_VIOLATED})
    assert found.status == "needs_data" and found.provenance.unverifiedViolation


@pytest.mark.parametrize("d", [FULFILLED, NOT_APPLICABLE])
def test_a_contradiction_on_the_twin_takes_the_verdict_from_the_whole_shape(d: str) -> None:
    for data, expected in ((LOW, {"a": FULFILLED, "d": d}), (DOORS, {"a": VIOLATED})):
        found = run(data, {"b": NOT_APPLICABLE, "c": NOT_APPLICABLE, **expected})
        assert {f.status for f in found} == {"needs_data"}
        assert all("shape_contradicts_rule" in f.provenance.undecidedReasons and f.provenance.shapeVerified is False for f in found)


def test_a_recommendation_is_never_breached() -> None:
    expected = {"a": FULFILLED, "b": NOT_APPLICABLE, "c": NOT_APPLICABLE, "d": VIOLATED}
    (found,) = run(LOW, expected, rule={**RULE, "modality": "should"})
    assert found.status == "needs_data" and "recommendation" in found.provenance.undecidedReasons


# ── from the rule to the report ──────────────────────────────────────────────────────────────────────────────────────

ANALYSIS = {"facts": [{"rule": "width", "role": "requirement", "twin": "ex:width_mm", "recorded": "yes"}], "checkable": True, "reasoning": "r", "requiredPaths": []}
READING = {"objects": [{"class": "ex:Door"}], "unsure": [], "facts": {
    name: {"says": "literally this", "twin": twin, "counterexample": "", "meaning": "same"} for name, twin in FACTS.items()}}


def pipeline(client: Client, cache: InMemoryShapeCache, data: str = LOW, **options: Any) -> Any:
    generator = BedrockShaclGenerator(client, use_examples=False)
    return run_validation_pipeline((PREFIXES + data).encode(), [options.pop("rule", RULE)], twin_name="t.ttl", cache=cache, generator=generator, **options)


def test_a_verified_shape_gives_verdicts_and_is_checked_once() -> None:
    client, cache = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING), InMemoryShapeCache()
    report = pipeline(client, cache)
    assert [f.status for f in report.findings] == ["fail"] and report.findings[0].provenance.focusNodeIri == "http://example.org/d"
    assert report.findings[0].provenance.verification.verified and "sh:sparql" not in client.requests[1].system + client.requests[1].user
    corrected = pipeline(client, cache, LOW.replace("800", "950"))  # neither run asks the model again
    assert [f.status for f in corrected.findings] == ["pass"] and corrected.findings[0].provenance.cacheStatus == "exact_hit"
    outside = pipeline(client, cache, LOW.replace("external true", "external false"))
    assert [f.status for f in outside.findings] == ["not_applicable"] and len(client.requests) == 2


def test_a_forgotten_class_prevents_compliant_but_not_a_certain_violation() -> None:
    client, cache = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING), InMemoryShapeCache()
    found = pipeline(client, cache, LOW + HATCH).findings
    assert [f.status for f in found] == ["fail"] and "rule_open" in found[0].provenance.undecidedReasons
    (open_one,) = pipeline(client, cache, LOW.replace("800", "950") + HATCH).findings
    assert open_one.status == "needs_data" and open_one.provenance.undecidedEntityIris == ["http://example.org/h"]
    assert [f.status for f in pipeline(client, cache, LOW.replace("800", "950") + HATCH.replace("500", "950")).findings] == ["pass"]


def test_only_a_relation_that_the_twin_records_as_empty_gives_a_verdict() -> None:
    """From the JSON of the twin to the report: "windows": [] is a violation of "has a window", a room without the entry is not."""
    rule = {**ROOM, "text": "Every room has a window.", "require": COUNTED}
    turtle = shape("FILTER NOT EXISTS { $this ex:windows ?w }", "ex:Room").replace("http://example.org/", "urn:odos:twin:")
    reading = {"objects": [{"class": "odos:Room"}], "facts": {"room.windows": {"twin": {"path": "odos:windows"}, "counterexample": "", "meaning": "same"}}}
    client, cache = Client({**ANALYSIS, "shaclTurtle": turtle}, reading), InMemoryShapeCache()

    def statuses(*rooms: dict[str, Any]) -> list[str]:
        twin = [{"@id": "w1", "@type": "Window"}, *({"@id": f"r{i}", "@type": "Room", "name": f"r{i}", **room} for i, room in enumerate(rooms))]
        report = run_validation_pipeline(json.dumps(twin).encode(), [rule], twin_name="t.json", cache=cache, generator=BedrockShaclGenerator(client, use_examples=False))
        return [f.status for f in report.findings]

    assert statuses({"windows": ["w1"]}, {"windows": []}) == ["fail"]
    assert statuses({"windows": ["w1"]}, {}) == ["needs_data"]
    assert statuses({"windows": ["w1"]}, {"windows": ["w1"]}) == ["pass"] and not client.answers


def read_as(name: str, **entry: Any) -> dict[str, Any]:
    return {**READING, "facts": {**READING["facts"], name: {**READING["facts"][name], **entry}}}


@pytest.mark.parametrize("answer", [
    {**READING, "objects": ["ex:Door"]}, {**READING, "facts": []}, read_as("door.width", twin=False), read_as("door.width", meaning="similar", counterexample="nominal width")])
def test_an_unusable_answer_about_the_twin_gives_no_verdict(answer: dict[str, Any]) -> None:
    client = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, answer, answer, answer, {"cases": []})  # looking again changes nothing
    (found,) = pipeline(client, InMemoryShapeCache()).findings
    assert len(client.requests) >= 3 and found.status == "needs_data" and not found.provenance.verification.verified and found.provenance.verification.reasons


@pytest.mark.parametrize("first", [
    {**READING, "facts": []}, read_as("door.width", twin={"path": "ex:breadth_mm"}), read_as("door.width", meaning="similar", counterexample="the door could be broken"),
    read_as("door.width", meaning="similar", counterexample="it could be wider", pair=[900, 950], opposite=""),
    read_as("door.width", counterexample="there is none"), {**READING, "objects": [{"class": "ex:Door", "where": "[ex:external=true]"}]}])
def test_the_model_looks_twice_at_a_reading_that_leaves_something_open(first: dict[str, Any]) -> None:
    client = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, first, READING)
    assert [f.status for f in pipeline(client, InMemoryShapeCache()).findings] == ["fail"] and not client.answers
    assert "sh:" not in client.requests[-1].system + client.requests[-1].user  # still without shape, examples or results


def test_one_unusable_fact_is_left_open_and_the_others_are_used() -> None:
    broken = read_as("door.temporary", twin=False)
    (found,) = pipeline(Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, broken, broken, broken), InMemoryShapeCache()).findings
    assert found.status == "needs_data" and found.provenance.focusNodeIri == "http://example.org/d"  # it may be a temporary door
    assert found.provenance.verification.verified


def test_a_reading_that_fails_on_a_later_twin_does_not_end_the_run() -> None:
    client, cache = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING), InMemoryShapeCache()
    pipeline(client, cache)
    (stored,) = cache._shapes.values()
    broken = stored.evidence.model_copy(update={"reading": {"facts": {"door.width": {"op": "not"}}}})
    cache._shapes[stored.shapeId] = stored.model_copy(update={"evidence": broken})
    assert {f.status for f in pipeline(client, cache).findings} == {"needs_data"}


def test_a_wrong_shape_reports_possible_violations_only() -> None:
    report = pipeline(Client({**ANALYSIS, "shaclTurtle": shape(WRONG["exception missing"])}, READING), InMemoryShapeCache())
    assert {f.status for f in report.findings} == {"needs_data"} and not report.findings[0].provenance.verification.verified


def test_a_check_that_was_not_possible_is_done_later() -> None:
    client, cache = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, RuntimeError("quota"), READING), InMemoryShapeCache()
    assert [f.status for f in pipeline(client, cache).findings] == ["needs_data"]
    assert [f.status for f in pipeline(client, cache).findings] == ["fail"] and not client.answers


def test_a_rule_without_formal_logic_costs_no_request_and_gets_no_verdict() -> None:
    old = {"schemaVersion": "2.0", "id": "r-1", "classification": {"type": "obligation", "summary": "Doors are wide."},
           "requirements": [{"kind": "numeric", "fact": "width", "operator": ">=", "value": 0.9, "unit": "m"}]}
    client = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)})
    (found,) = pipeline(client, InMemoryShapeCache(), rule=old).findings
    assert found.status == "needs_data" and not client.answers and "Rule JSON 3.0" in found.provenance.verification.reasons[0]


def test_a_contradiction_found_on_a_later_twin_is_remembered() -> None:
    cache, twin = InMemoryShapeCache(), graph(LOW)
    client = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING)
    pipeline(client, cache)
    (stored,) = cache._shapes.values()
    cache._shapes[stored.shapeId] = stored.model_copy(update={"shaclTurtle": shape(WRONG["operator"])})  # a mistake no test had found
    exact = LOW.replace("800", "900")
    assert {f.status for f in pipeline(client, cache, exact).findings} == {"needs_data"}
    remembered = cache._shapes[stored.shapeId]
    assert not remembered.verified and len(twin)
    assert remembered.evidence and remembered.evidence.reasons == ["The shape contradicted the rule on a twin it was run on, so it is not used for verdicts."]
    assert {f.status for f in pipeline(client, cache).findings} == {"needs_data"}


def test_a_rejected_shape_is_not_verified_by_the_automatic_check() -> None:
    evidence = ShapeEvidence(checked=True, verified=True)
    make = lambda status: CachedShape(shapeId="s", ruleId="r", ruleSha256="h", requiredPaths=[], patternHash="k", shaclTurtle="t",  # noqa: E731
                                      reviewStatus=status, evidence=evidence)
    assert make("pending_review").verified and not make("rejected").verified


# ── assumptions of earlier attempts, and refusals ────────────────────────────────────────────────────────────────────

AT_LIMIT = {"about": "at the limit", "object": "sample:a", "expected": "no violation",
            "turtle": "sample:a a ex:Door ; ex:width_mm 900 ; ex:external true ; ex:temporary false ."}
NARROW = {**AT_LIMIT, "about": "narrow", "expected": "violation", "turtle": AT_LIMIT["turtle"].replace("900", "800")}
REFUSAL = {"facts": [], "checkable": False, "reasoning": "not recorded", "shaclTurtle": ""}


BUNDLE = scout_patterns(triage_rules([RULE])[0], index_twin((PREFIXES + LOW).encode(), twin_name="t.ttl")[1])


def generated(*answers: Any) -> tuple[GeneratedShapeResult, Client]:
    client = Client(*answers)
    return BedrockShaclGenerator(client).generate(BUNDLE, graph(LOW)), client


def test_a_decision_for_a_shape_does_not_excuse_another_result_of_the_next_one() -> None:
    example = Example(1, "at the limit", "sample:a", "no violation", AT_LIMIT["turtle"])
    settled = {1: "violation"}  # the shape was right to report it
    assert not disagreements([example], ["violation"], settled)
    assert disagreements([example], ["undecided"], settled)  # nobody has decided on this result of a corrected shape


def test_a_shape_that_still_contradicts_an_example_is_not_verified() -> None:
    first = {**ANALYSIS, "shaclTurtle": shape(WRONG["operator"])}
    result, client = generated(first, {"examples": [AT_LIMIT, NARROW]}, *[{**first, "decisions": []}] * 2)
    assert result.success and result.objections and len(result.examples) == 2
    evidence, *tokens = BedrockShaclGenerator(client).verify(BUNDLE, graph(LOW), result.shaclTurtle or "", ShapeEvidence(objections=result.objections))
    assert not evidence.verified and evidence.checked and tokens == [0, 0]  # and no request is spent on it


def test_an_example_decided_in_favour_of_the_final_shape_is_no_objection() -> None:
    wrong = {**AT_LIMIT, "turtle": NARROW["turtle"]}  # expects "no violation" for a door that is too narrow
    result, _ = generated({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, {"examples": [wrong]}, {"decisions": [{"example": 1, "right": "shape"}]})
    assert result.success and result.objections == []
    # the rule itself decides then, and the example still counts against it
    twin = graph(DOORS)
    found = verify_shape(shape(RIGHT), RULE, binding(), build_twin_catalog(twin), twin, [Example(1, "a", "sample:a", "no violation", wrong["turtle"])])
    assert not found.verified and "independent example" in found.reasons[0]


def test_only_opposite_results_of_an_example_exclude_a_shape_from_the_check() -> None:
    rows = [("violation", "no violation", True), ("possible violation", "not targeted", True), ("no violation", "possible violation", True),
            ("violation", "possible violation", False), ("possible violation", "undecided", False), ("undecided", "no violation", False)]
    for expected, result, blocked in rows:
        assert bool(opposites([Example(1, "a", "sample:a", expected, "")], [result], {})) is blocked, (expected, result)


def test_a_condition_that_a_correction_finds_recorded_is_no_longer_open() -> None:
    """The first answer and the examples took the exception for unrecorded. The correction finds it in the twin."""
    row = {"rule": "temporary doors"}
    wide = {**ANALYSIS, "conditions": [{**row, "twin": None}], "shaclTurtle": shape(WRONG["operator"].replace("OPTIONAL { $this ex:temporary ?t }", "").replace("FILTER(?t = false)", ""))}
    fixed = {**ANALYSIS, "conditions": [{**row, "twin": "ex:temporary"}], "shaclTurtle": shape(RIGHT), "decisions": [{"example": 1, "right": "example"}]}
    result, _ = generated(wide, {"notRecorded": ["temporary"], "examples": [AT_LIMIT]}, fixed)
    assert result.success and unrecorded_conditions(Graph().parse(data=result.shaclTurtle, format="turtle")) == []


def test_a_refusal_after_a_shape_that_worked_is_not_kept() -> None:
    first = {**ANALYSIS, "shaclTurtle": shape(WRONG["operator"])}
    result, _ = generated(first, {"examples": [AT_LIMIT, NARROW]}, {**REFUSAL, "decisions": [{"example": 1, "right": "example", "why": "w"}]})
    assert not result.checkable and not result.refusalFinal


def test_a_refusal_after_a_technical_failure_is_not_kept() -> None:
    result, _ = generated({**ANALYSIS, "shaclTurtle": "no turtle"}, REFUSAL)
    assert not result.checkable and not result.refusalFinal


def test_a_refusal_against_the_own_analysis_is_not_kept() -> None:
    contradicting = {**REFUSAL, "facts": ANALYSIS["facts"]}
    result, client = generated(contradicting, contradicting)
    assert not result.checkable and not result.refusalFinal and len(client.requests) == 2
    assert generated(REFUSAL)[0].refusalFinal


def test_only_a_settled_refusal_is_reused_and_a_shape_replaces_it() -> None:
    cache = InMemoryShapeCache()
    broken = Client({**ANALYSIS, "shaclTurtle": "no turtle"}, REFUSAL, REFUSAL)
    pipeline(broken, cache)
    assert not cache._refusals
    pipeline(broken, cache)
    assert len(cache._refusals) == 1 and not broken.answers
    pipeline(broken, cache)  # asks nothing
    assert [f.status for f in pipeline(Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING), cache, regenerate=True).findings] == ["fail"]
    assert not cache._refusals


# ── what people see ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_twin_explorer_shows_objects_the_rule_does_not_apply_to() -> None:
    client, cache = Client({**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING), InMemoryShapeCache()
    report = pipeline(client, cache)
    shown = build_twin_explorer_snapshot(graph(LOW), report.model_dump())
    status = {e["iri"].rsplit("/", 1)[-1]: e["status"] for e in shown["entities"]}
    assert status == {"a": "pass", "b": "not_applicable", "c": "not_applicable", "d": "fail", "w": "unchecked"}


@pytest.mark.parametrize("status", ["pass", "fail", "not_applicable"])
def test_a_saved_verdict_without_a_verified_shape_is_withheld(status: str) -> None:
    saved = {"findings": [{"ruleId": "r-1", "status": status, "severity": "info", "explanation": "e", "provenance": {"kind": "shacl", "shapeId": "s"}}],
             "summary": {}}
    shown = withhold_unverified_verdicts(json.loads(json.dumps(saved)))
    assert shown["findings"][0]["status"] == "needs_data"


def test_the_gate_accepts_the_shapes_of_these_tests() -> None:
    assert run_technical_gate(graph(DOORS), shape(RIGHT)).passed and URIRef("http://example.org/a") in set(graph(DOORS).subjects())


# ── more rules that can be decided ───────────────────────────────────────────────────────────────────────────────────

ALWAYS = {k: v for k, v in RULE.items() if k not in ("when", "exceptions")}
LOAD: dict[str, Any] = {**ALWAYS, "require": {"op": ">=", "args": [
    fact("test"), {"op": "max", "args": [{"op": "*", "args": [fact("load"), 1.25]}, {"op": "*", "args": [fact("limit"), 1.43]}]}]}}
TANKS = "".join(f"ex:t{i} a ex:Door ; ex:test_bar {test} ; ex:limit_bar {limit} .\n" for i, (test, limit) in enumerate([(143, 100), (120, 100), (200, 110)]))
ONLY_LIMIT = {"door.test": {"path": "ex:test_bar"}, "door.limit": {"path": "ex:limit_bar"}, "door.load": None}


def test_a_known_part_of_a_requirement_can_break_it() -> None:
    """The load is not recorded. 1.43 x limit is needed in any case, so too little is a violation, but enough of it is no proof."""
    assert outcomes(TANKS, LOAD, binding(ONLY_LIMIT)) == {"t0": UNKNOWN, "t1": VIOLATED, "t2": UNKNOWN}


@pytest.mark.parametrize(("test", "right"), [
    ("?t < 1.43 * ?l", True), ("?t < 1.4 * ?l", False), ("?t < 1.5 * ?l", False), ("?t <= 1.43 * ?l", False), ("?t > 1.43 * ?l", False), ("?t < 0", False)])
def test_a_shape_of_a_rule_that_can_only_be_broken_is_compared_at_the_limit(test: str, right: bool) -> None:
    found = checked(f"$this ex:test_bar ?t ; ex:limit_bar ?l FILTER({test})", data=TANKS, rule=LOAD, facts=ONLY_LIMIT)
    assert found.verified is right, found.reasons


KEPT = {**ALWAYS, "require": {"op": ">=", "args": [fact("period"), {"value": 10, "unit": "a"}]}}


@pytest.mark.parametrize(("end", "expected"), [
    ("2030-02-27", VIOLATED), ("2030-02-28", FULFILLED), ("2030-03-01", FULFILLED), (None, UNKNOWN)])
def test_a_period_between_two_dates_is_compared_by_the_calendar(end: str | None, expected: str) -> None:
    data = 'ex:x a ex:Door ; ex:from "2020-02-29"' + (f' ; ex:until "{end}"' if end else "") + " ."
    read = binding({"door.period": {"op": "-", "args": [{"path": "ex:until"}, {"path": "ex:from"}]}})
    assert outcomes(data, KEPT, read) == {"x": expected}


NO_DAY = ("soon", "2026-02-30")


@pytest.mark.parametrize("op", ["+", "-"])
@pytest.mark.parametrize(("left", "right"), [*itertools.product(NO_DAY, NO_DAY), *((d, "2026-01-10") for d in NO_DAY), *(("2026-01-10", d) for d in NO_DAY)])
def test_a_text_that_is_no_day_leaves_only_its_object_open(op: str, left: str, right: str) -> None:
    """The other objects are still decided. Two such texts used to be swapped for ever."""
    data = f'ex:x a ex:Door ; ex:until "{left}" ; ex:from "{right}" . ex:y a ex:Door ; ex:until "2030-02-28" ; ex:from "2020-02-29" .'
    read = binding({"door.period": {"op": op, "args": [{"path": "ex:until"}, {"path": "ex:from"}]}})
    if op == "-":
        assert outcomes(data, KEPT, read) == {"x": UNKNOWN, "y": FULFILLED}
    else:  # two days have no sum, so this reading says nothing about the object with two proper ones
        assert outcomes(data.split(" ex:y ")[0], KEPT, read) == {"x": UNKNOWN}
        with pytest.raises(NotReadable):
            outcomes(data, KEPT, read)


@pytest.mark.parametrize("args", [["ex:from", 10], [10, "ex:from"]])
def test_a_day_that_does_not_exist_has_no_day_after_it(args: list[Any]) -> None:
    rule = {**ALWAYS, "require": {"op": "<=", "args": [fact("until"), fact("limit")]}}
    data = "".join(f'ex:{n} a ex:Door ; ex:from "{start}" ; ex:until "2026-01-15" . ' for n, start in (("x", "2026-02-30"), ("y", "2026-01-10"), ("z", "2026-01-01")))
    limit = {"op": "+", "args": [{"path": a} if isinstance(a, str) else {"value": a, "unit": "d"} for a in args]}
    assert outcomes(data, rule, binding({"door.until": {"path": "ex:until"}, "door.limit": limit})) == {"x": UNKNOWN, "y": FULFILLED, "z": VIOLATED}


def test_malformed_days_do_not_interrupt_the_validation() -> None:
    """From a cached shape to the report: the rule stays undecided, and the next rule gets its verdict."""
    dated = {**ALWAYS, "id": "r-days", "text": "Every door is serviced in time.", "require": {"op": "<=", "args": [fact("until"), fact("limit")]}}
    data = LOW + 'ex:a ex:until "2026-01-15" ; ex:from "soon" ; ex:grace "2026-02-30" .'
    client = Client({**ANALYSIS, "shaclTurtle": shape('$this ex:until ?day FILTER(?day > "2026-01-20")')}, READING, READING, READING,
                    {**ANALYSIS, "shaclTurtle": shape(RIGHT)}, READING)
    cache, generator = InMemoryShapeCache(), BedrockShaclGenerator(client, use_examples=False)

    def statuses() -> list[tuple[str, str]]:
        report = run_validation_pipeline((PREFIXES + data).encode(), [dated, RULE], twin_name="t.ttl", cache=cache, generator=generator)
        return [(f.ruleId, f.status) for f in report.findings]

    statuses()  # writes the shapes; the evidence of the first one is replaced by a reading that adds the two values
    (stored,) = (s for s in cache._shapes.values() if s.ruleId == "r-days")
    limit = {"op": "+", "args": [{"path": "ex:from"}, {"path": "ex:grace"}]}
    cache.store_evidence(stored.shapeId, ShapeEvidence(checked=True, verified=True, prefixes={"ex": "http://example.org/"}, classes=["http://example.org/Door"],
                                                       reading=binding({"door.until": {"path": "ex:until"}, "door.limit": limit})))
    assert statuses() == [("r-days", "needs_data"), (RULE["id"], "fail")]


def test_a_filter_can_name_several_values() -> None:
    lamps = 'ex:r a ex:Room ; ex:windows ex:l, ex:m, ex:n . ex:l ex:kind "a" . ex:m ex:kind "b" . ex:n ex:kind "c" .'
    rule = {**ROOM, "require": {"op": "==", "args": [COUNTED["args"][0], 2]}}  # type: ignore[index]
    assert outcomes(lamps, rule, binding({"room.windows": {"path": 'ex:windows[ex:kind in ["a", "b"]]'}}, "ex:Room")) == {"r": FULFILLED}


TWO_VALUES = {**ALWAYS, "require": {"op": "and", "args": [width(0.9, "m"), {"op": ">=", "args": [fact("height"), {"value": 2, "unit": "m"}]}]}}
SIZES = "ex:a a ex:Door ; ex:width_mm 1000 ; ex:height_mm 2100 . ex:b a ex:Door ; ex:width_mm 850 ; ex:height_mm 2100 ."
BOTH = {"door.width": {"path": "ex:width_mm"}, "door.height": {"path": "ex:height_mm"}}


def test_a_shape_may_be_silent_about_an_object_with_a_missing_value() -> None:
    """Without a height the door is too narrow all the same. A shape that reads both values first does not report it; that never makes it compliant."""
    where = "$this ex:width_mm ?w ; ex:height_mm ?h FILTER(?w < 900 || ?h < 2000)"
    assert checked(where, data=SIZES, rule=TWO_VALUES, facts=BOTH).verified
    assert not checked(where.replace("?h < 2000", "?h < 1900"), data=SIZES, rule=TWO_VALUES, facts=BOTH).verified
    (found,) = run("ex:x a ex:Door ; ex:width_mm 850 .", {"x": VIOLATED}, where=where, rule=TWO_VALUES)
    assert found.status == "needs_data"


def test_no_count_below_zero_is_tried() -> None:
    rule = {**ROOM, "require": {"op": "or", "args": [{"op": "==", "args": [{"fact": "room.count"}, 0]}, {"fact": "room.lit"}]}}
    data = "ex:a a ex:Room ; ex:window_count 0 ; ex:lit false . ex:b a ex:Room ; ex:window_count 3 ; ex:lit false . ex:c a ex:Room ; ex:window_count 2 ; ex:lit true ."
    found = verify_shape(shape("$this ex:window_count ?n ; ex:lit false FILTER(?n > 0)", "ex:Room"), rule, binding(
        {"room.count": {"path": "ex:window_count"}, "room.lit": {"path": "ex:lit"}}, "ex:Room"), build_twin_catalog(graph(data)), graph(data), [])
    assert found.verified, found.reasons




def test_an_example_about_a_part_is_an_example_about_its_object() -> None:
    twin = graph(LOW + "ex:q a ex:Plate . ex:a ex:plate ex:q .")
    examples = [Example(1, "a", "sample:p", expected, "sample:p a ex:Plate .\nsample:m a ex:Door ; ex:plate sample:p ; ex:width_mm 800 ; ex:external true ; ex:temporary false .")
                for expected in ("violation", "possible violation", "undecided")]
    agreed = [compare_examples(RULE, binding(), build_twin_catalog(twin), [e])[1].agrees for e in examples]
    assert agreed == [True, True, None]
    assert compare_examples(RULE, binding(), build_twin_catalog(twin), [Example(1, "a", "sample:p", "no violation", examples[0].turtle)])[1].agrees is False


@pytest.mark.parametrize(("judged", "status"), [("no violation", "fail"), ("violation", "needs_data"), ("open", "needs_data")])
def test_a_doubtful_example_blocks_a_shape_only_if_a_second_look_confirms_it(judged: str, status: str) -> None:
    """The first example expects a violation of a door that is exactly wide enough. The judge sees the case, not what anybody expects of it."""
    wrong = Example(1, "at the limit", "sample:a", "violation", AT_LIMIT["turtle"])
    right = [Example(2, "narrow", "sample:a", "violation", NARROW["turtle"]), Example(3, "wide", "sample:a", "no violation", AT_LIMIT["turtle"].replace("900", "990"))]
    known = ShapeEvidence(examples=[vars(e) for e in (wrong, *right)], objections=["the shape reports no violation"], disputed=[1])
    client = Client({"cases": [{"case": 1, "steps": "900 is not less than 900", "result": judged}]}, READING)
    evidence, *_ = BedrockShaclGenerator(client).verify(BUNDLE, graph(LOW), shape(RIGHT), known)
    assert evidence.verified is (status == "fail"), evidence.reasons
    assert "expect" not in client.requests[0].user and "at the limit" not in client.requests[0].user


def test_without_a_reliable_example_on_each_side_the_logic_is_not_confirmed() -> None:
    wrong = Example(1, "at the limit", "sample:a", "violation", AT_LIMIT["turtle"])
    known = ShapeEvidence(examples=[vars(wrong)], objections=["the shape reports no violation"], disputed=[1])
    client = Client({"cases": [{"case": 1, "result": "no violation"}]}, READING)
    evidence, *_ = BedrockShaclGenerator(client).verify(BUNDLE, graph(LOW), shape(RIGHT), known)
    assert not evidence.verified and "doubtful" in evidence.reasons[0]


@pytest.mark.parametrize(("relation", "facts", "low", "wide"), [
    ("covered", ["door.temporary"], "fail", "pass"), ("requirement", [], "fail", "needs_data"), ("open", ["door.temporary"], "needs_data", "pass"),
    ("covered", [], "needs_data", "pass"), ("covered", ["door.age"], "needs_data", "pass")])
def test_a_note_of_the_shape_holds_back_only_the_verdict_it_concerns(relation: str, facts: list[str], low: str, wide: str) -> None:
    note = "whether the door is a temporary one"
    noted = {**ANALYSIS, "conditions": [{"rule": note, "twin": None}], "shaclTurtle": shape(RIGHT)}
    client, cache = Client(noted, READING, {"notes": [{"note": 1, "relation": relation, "facts": facts}]}), InMemoryShapeCache()
    assert [f.status for f in pipeline(client, cache).findings] == [low]
    assert [f.status for f in pipeline(client, cache, LOW.replace("800", "950")).findings] == [wide] and not client.answers


def test_an_object_that_meets_the_requirement_passes_although_an_exception_is_open() -> None:
    """The twin does not say which doors are temporary. A door that is wide enough is right either way, a narrow one may be excused."""
    absent = read_as("door.temporary", twin=None, meaning="absent")
    noted = {**ANALYSIS, "conditions": [{"rule": "temporary doors", "twin": None}], "shaclTurtle": shape(IGNORES_EXCEPTION)}
    client, cache = Client(noted, absent, absent, {"notes": [{"note": 1, "relation": "open"}]}), InMemoryShapeCache()
    assert [f.status for f in pipeline(client, cache).findings] == ["needs_data"]
    (found,) = pipeline(client, cache, LOW.replace("800", "950")).findings
    assert found.status == "pass" and "requirement is met anyway" in found.explanation and not client.answers


EXCUSED = "ex:h a ex:Hatch ; ex:width_mm 500 ; ex:external true ; ex:temporary true .\n"


def test_a_shape_may_leave_out_a_class_that_is_excepted_as_a_whole() -> None:
    twin = graph(DOORS + EXCUSED)
    read = {**binding(), "objects": [{"class": "ex:Door"}, {"class": "ex:Hatch"}]}
    found = verify_shape(shape(RIGHT), RULE, read, build_twin_catalog(twin), twin, [])
    assert found.verified and found.classes == ["http://example.org/Door"], found.reasons
    # an exception that ends is not missed: nothing was shown for hatches
    later = graph(DOORS + EXCUSED.replace("ex:temporary true", "ex:temporary false"))
    assert expected_results(RULE, read, {"ex": "http://example.org/"}, found.classes, later)["http://example.org/h"] == UNKNOWN
    assert not verify_shape(shape(RIGHT), RULE, read, build_twin_catalog(later), later, []).verified  # already violated


LOCKED: dict[str, Any] = {**ALWAYS, "when": fact("external"), "require": {"op": "and", "args": [width(0.9, "m"), fact("approved")]}}


@pytest.mark.parametrize(("test", "right"), [("?w < 900", True), ("?w <= 900", False), ("?w < 890", False), ("?w < 0", False)])
def test_a_part_that_can_only_break_a_rule_is_tested_beside_a_condition_that_is_decided_both_ways(test: str, right: bool) -> None:
    """Whether a door is approved is not recorded: a narrow external door breaks the rule, a wide one stays open, an internal one is not concerned."""
    facts = {"door.width": FACTS["door.width"], "door.external": FACTS["door.external"], "door.approved": None}
    found = checked(f"$this ex:external true ; ex:width_mm ?w FILTER({test})", rule=LOCKED, facts=facts)
    assert found.verified is right, found.reasons


PANES = """ex:a a ex:Door ; ex:panes ex:p1, ex:p2 . ex:b a ex:Door ; ex:panes ex:p3 . ex:c a ex:Door ; ex:panes ex:p4 .
ex:p1 a ex:Pane ; ex:width_mm 500 . ex:p2 a ex:Pane ; ex:width_mm 600 . ex:p3 a ex:Pane ; ex:width_mm 950 . ex:p4 a ex:Pane ; ex:width_mm 910 .
"""


@pytest.mark.parametrize(("read", "right"), [("width_mm", True), ("depth_mm", False)])
def test_a_shape_that_reads_what_nobody_records_is_not_excused_by_the_missing_value(read: str, right: bool) -> None:
    """It is silent about every door with a pane. That each of these doors lacks the value it reads is its own mistake."""
    where = (f"{{ $this a ex:Door FILTER NOT EXISTS {{ $this ex:panes ?any }} }} UNION "
             f"{{ SELECT $this (SUM(?w) AS ?all) WHERE {{ $this ex:panes ?p . ?p ex:{read} ?w }} GROUP BY $this HAVING(SUM(?w) < 900) }}")
    facts = {"door.width": {"op": "sum", "over": "ex:panes", "args": [{"path": "ex:width_mm"}]}}
    found = checked(where, data=PANES, rule={**ALWAYS, "require": width(900)}, facts=facts)
    assert found.verified is right, found.reasons
