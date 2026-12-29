"""The automatic check of generated shapes, and the verdicts that rest on it. No test calls a model.

All twins and rules are invented. The expected results are written by hand or come from the reference oracle of Rule JSON 3.0
(`rule_json_v3/oracle.py`), which shares no code with the evaluation under test."""

from __future__ import annotations

import json
import random
from types import SimpleNamespace
from typing import Any

import pytest
from rdflib import Graph, URIRef

from odos.validation import run_validation_pipeline
from odos.validation.shacl.missing_values import link_properties
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult, ShapeEvidence
from odos.validation.shacl.rule_reading import (
    FULFILLED, NOT_APPLICABLE, POSSIBLY_VIOLATED, UNKNOWN, VIOLATED, NotReadable, RuleReading, TwinData, facts_of,
)
from odos.validation.shacl.saved_reports import withhold_unverified_verdicts
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule, unrecorded_conditions
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shacl.shape_examples import Example, disagreements, opposites
from odos.validation.shacl.shape_verification import Verification, reading_request, usable_reading, verify_shape
from odos.validation.shacl.twin_catalog import build_twin_catalog
from odos.validation.shared.triage_scout import scout_patterns, triage_rules
from odos.validation.shared.twin_explorer import build_twin_explorer_snapshot
from odos.validation.shared.twin_indexer import index_twin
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
ex:w a ex:Window ; ex:width_mm 500 .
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
    reading = RuleReading(rule, read, TwinData(twin, link_properties(twin), {"ex": "http://example.org/"}))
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
    ("ex:width_mm 1000 ; ex:temporary false", UNKNOWN),  # fulfilled only if the rule applies
    ("ex:width_mm 800 ; ex:temporary true", NOT_APPLICABLE)])
def test_missing_values_leave_a_result_open_unless_it_cannot_depend_on_them(data: str, expected: str) -> None:
    assert outcomes(DOORS + f"ex:x a ex:Door ; {data} .", RULE, binding())["x"] == expected


def test_a_fact_the_twin_does_not_record_never_settles_a_result() -> None:
    assert outcomes(LOW, RULE, binding({**FACTS, "door.temporary": None})) == {"a": UNKNOWN, "b": NOT_APPLICABLE, "c": UNKNOWN, "d": POSSIBLY_VIOLATED}
    assert set(outcomes(LOW, RULE, binding({**FACTS, "door.width": None})).values()) <= {UNKNOWN, NOT_APPLICABLE}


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
    """The oracle knows no "possibly violated"; it is one of its open results. Where it decides, the results are the same, and nothing
    is decided here that it leaves open. One difference is meant: an alternative to a prohibition has no clear meaning and stays open."""
    names = {"width": ("width_mm", [None, 899, 900, 901]), "height": ("height_mm", [None, 1999, 2000, 2001]),
             "external": ("external", [None, True, False]), "temporary": ("temporary", [None, True, False])}
    expected_of = {"COMPLIANT": FULFILLED, "NON_COMPLIANT": VIOLATED, "NOT_APPLICABLE": NOT_APPLICABLE}
    facts = {f"door.{n}": {"path": f"ex:{p}"} for n, (p, _) in names.items()}
    rnd, seen = random.Random(7), set()
    for _ in range(300):
        rule = random_rule(rnd)
        rules = oracle.RuleSet({"schemaVersion": "3.0", "entities": {"door": {}}, "rules": [rule]})
        rows, doors = [], []
        for number in range(8):
            values = {n: rnd.choice(options) for n, (_, options) in names.items()}
            rows.append(f"ex:d{number} a ex:Door" + "".join(
                f" ; ex:{names[n][0]} {str(v).lower()}" for n, v in values.items() if v is not None) + " .")
            doors.append({"entity": "door", "facts": {
                f"door.{n}": {"value": v, "unit": "mm"} if n in ("width", "height") else v for n, v in values.items() if v is not None}})
        found = outcomes("\n".join(rows), rule, binding(facts))
        for number, door in enumerate(doors):
            status, here = oracle.evaluate(rules, rule, door)["status"], found[f"d{number}"]
            seen.add(status)
            unclear = rule["modality"] == "must_not" and any(e["effect"] == "alternative" for e in rule["exceptions"])
            allowed = {expected_of[status]} if status in expected_of else {UNKNOWN, POSSIBLY_VIOLATED}
            assert here in (allowed | {UNKNOWN, POSSIBLY_VIOLATED} if unclear else allowed), (rule, door, status, here)
    assert len(seen & set(expected_of)) == 3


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
    twin = graph(DOORS)
    found = verify_shape(shape("$this ex:width_mm ?w FILTER(?w < 900)", "ex:Door, ex:Window"), {**RULE, "when": None, "exceptions": []}, binding(),
                         build_twin_catalog(twin), twin, [])
    assert not found.verified and "w" in found.reasons[0]


def test_a_shape_is_not_verified_if_the_requirement_is_not_recorded() -> None:
    found = checked(RIGHT, facts={**FACTS, "door.width": None})
    assert not found.verified and found.reasons


def test_a_similar_fact_counts_as_not_recorded() -> None:
    entry = {"says": "nominal width", "twin": {"path": "ex:width_mm"}, "counterexample": "the clear width is smaller", "meaning": "similar"}
    read = usable_reading({"objects": [{"class": "ex:Door"}], "facts": {"door.width": entry, "door.external": {**entry, "meaning": "same"}}})
    assert read["facts"] == {"door.width": None, "door.external": {"path": "ex:width_mm"}}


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
    assert not cache._shapes[stored.shapeId].verified and len(twin)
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
