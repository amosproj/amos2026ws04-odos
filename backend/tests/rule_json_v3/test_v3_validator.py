"""The deterministic Rule JSON 3.0 validator: the handwritten examples, 14 seeded faults (each must be caught with the
expected finding), requirements that appear only in descriptions, and wording that must NOT be mistaken for a
requirement (examples, section numbers, recommendations)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from odos.rule_json.schemas import rule_set_validator, rule_validator
from odos.rule_json.validate import CATEGORIES, evaluability, validate

FIX = Path(__file__).parent / "fixtures"
SPEC = json.loads((FIX / "spec.rules-3.0.json").read_text(encoding="utf-8"))
LEGAL = json.loads((FIX / "spec.legal.json").read_text(encoding="utf-8"))
EXAMPLES = sorted(FIX.glob("*.rules-3.0.json"))


@pytest.mark.parametrize("path", EXAMPLES, ids=[p.name for p in EXAMPLES])
def test_handwritten_examples_are_schema_valid_and_logically_consistent(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert list(rule_set_validator().iter_errors(data)) == []
    for rule in data["rules"]:
        assert list(rule_validator().iter_errors(rule)) == [], rule["id"]
    report = validate(data, LEGAL if path.name.startswith("spec") else None)
    assert [f for f in report.findings if f["category"] == "invalid_logic"] == []
    assert set(report.by_category()) == set(CATEGORIES)


def test_findings_point_to_node_and_source_passage():
    report = validate(SPEC, LEGAL)
    judgement = next(f for f in report.findings if f["code"] == "judgement")
    assert judgement["rule"] == "r-9.2.2" and judgement["path"] == "/require/args/1"
    assert judgement["element"].startswith("doc/")


def test_schema_validity_is_not_claimed_as_correctness():
    report = validate(SPEC, LEGAL).to_json()
    assert "not that the rules state the source correctly" in report["notVerified"]
    assert report["coverage"]["uncitedNormative"], "the example covers only part of the specification"


def mutate(rule_id, fn):
    data = copy.deepcopy(SPEC)
    fn(next(r for r in data["rules"] if r["id"] == rule_id))
    data["facts"]["access_component.in_scope"] = {"label": "im Anwendungsbereich", "type": "boolean"}
    return data


BASE = {(f["code"], f["rule"], f["path"]) for f in validate(SPEC, LEGAL).findings}
MM = lambda v: {"value": v, "unit": "mm"}  # noqa: E731
FAULTS = [
    ("table rows as unconditional OR (v8 c-5_1_1)", "invalid_logic", "or_of_thresholds",
     mutate("r-5.1.1", lambda r: r.__setitem__("require", {"op": "or", "args": [
         {"op": ">=", "args": [{"fact": "stair.clear_width"}, MM(v)]} for v in (870, 1030, 1190)]}))),
    ("bound only in text (v8 5.2.2: 790/850 in descriptions)", "source_mismatch", "source_value_missing",  # one finding per value
     mutate("r-5.2.2", lambda r: (r["require"]["args"][0].update({"op": ">=", "args": [{"op": "+", "args": [
         {"op": "*", "args": [3, {"fact": "$s.riser_height"}]}, {"fact": "$s.tread_depth"}]}, MM(790)]}), r["require"]["args"][0].pop("bounds")))),
    ("undefined artificial fact (v8 step_formula_value)", "invalid_logic", "undeclared_fact",
     mutate("r-5.2.2", lambda r: r["require"]["args"][0]["args"].__setitem__(1, {"fact": "$s.step_formula_value"}))),
    ("dimension error mm vs s", "invalid_logic", "dimension_mismatch",
     mutate("r-5.1.2", lambda r: r["require"]["args"].__setitem__(2, {"value": 37, "unit": "s"}))),
    ("mm + deg", "invalid_logic", "dimension_mismatch",
     mutate("r-5.2.2", lambda r: r["require"]["args"][0]["args"][1]["args"].__setitem__(1, {"fact": "stair.pitch_angle"}))),
    ("empty interval (bounds swapped)", "invalid_logic", "empty_interval", mutate("r-6.1.1", lambda r: r["require"]["args"].reverse())),
    ("enum value not declared (T4)", "invalid_logic", "enum_value", mutate("r-6.2.3", lambda r: r["when"]["args"].__setitem__(1, "T4"))),
    ("fact of another entity (guard fact on stair rule)", "invalid_logic", "fact_of_other_entity",
     mutate("r-5.1.2", lambda r: r["require"]["args"].__setitem__(1, {"fact": "guard.height"}))),
    # an alternative may hold always ("darf auch …"); an exception that disables or replaces the rule may not
    ("exception always true", "invalid_logic", "always_true",
     mutate("r-6.2.1", lambda r: r["exceptions"].__setitem__(0, {"when": True, "effect": "not_applicable", "src": r["exceptions"][0]["src"]}))),
    ("alternative without requirement", "invalid_logic", "schema", mutate("r-6.2.1", lambda r: r["exceptions"][0].pop("require"))),
    ("dependency on unknown rule", "invalid_logic", "unknown_rule", mutate("r-7.2.1", lambda r: r["when"].__setitem__("rule", "r-7.9.9"))),
    ("circular dependency", "invalid_logic", "cycle", mutate("r-7.1.1", lambda r: r.__setitem__("when", {"rule": "r-7.2.1", "is": "applicable"}))),
    ("scope modelled as obligation", "potential_issue", "scope_as_obligation",
     mutate("r-4.3.1", lambda r: r.__setitem__("require", {"op": "==", "args": [{"fact": "access_component.in_scope"}, False]}))),
    ("unsupported operator", "invalid_logic", "schema", mutate("r-5.1.2", lambda r: r["require"].__setitem__("op", "approx"))),
]


@pytest.mark.parametrize("name, category, code, data", FAULTS, ids=[f[0] for f in FAULTS])
def test_seeded_fault_is_caught(name, category, code, data):
    new = [f for f in validate(data, LEGAL).findings if (f["code"], f["rule"], f["path"]) not in BASE]
    assert any(f["category"] == category and f["code"] == code for f in new), new


def test_fourteen_seeded_faults():
    assert len(FAULTS) == 14


# ── what is and is not a requirement ──────────────────────────────────────────────────────────────────────────────────
def one_rule(text, require, language="de", **extra):
    return {"schemaVersion": "3.0", "document": {"id": "t", "language": language}, "entities": {"x": {"label": "X"}},
            "facts": {"x.d": {"label": "Abstand", "type": "quantity", "unit": "m"}},
            "rules": [{"id": "r", "type": "requirement", "modality": "must", "subject": "x", "text": text, "src": ["doc/p1"],
                       "require": require, **extra}]}


AT_LEAST = lambda v, u="m": {"op": ">=", "args": [{"fact": "x.d"}, {"value": v, "unit": u}]}  # noqa: E731


def codes(data):
    return [f["code"] for f in validate(data).findings]


def test_threshold_only_in_the_text_is_reported():
    assert "description_only" in codes(one_rule("Der Abstand muss mindestens 3 m und höchstens 5 m betragen.", AT_LEAST(3)))


def test_threshold_in_an_exception_text_only_is_reported():
    data = one_rule("Der Abstand muss mindestens 3 m betragen.", AT_LEAST(3),
                    exceptions=[{"when": True, "effect": "review", "text": "Mit Brandwand genügen 1,5 m."}])
    assert "description_only" in codes(data)


@pytest.mark.parametrize("text", [
    "Der Abstand muss mindestens 3 m betragen.",
    "Der Abstand nach 5.2.1 muss mindestens 3 m betragen.",  # section number
    "Der Abstand muss nach Abschnitt 4.3 mindestens 3 m betragen.",
    "Der Abstand muss mindestens 3 m betragen (z. B. 4 m bei Hallen).",  # an example, no threshold
    "Der Abstand muss mindestens 300 cm betragen.",  # the same quantity in another unit
    "Nach § 6 Abs. 2 muss der Abstand mindestens 3 m betragen.",
])
def test_section_numbers_examples_and_conversions_are_not_requirements(text):
    assert "description_only" not in codes(one_rule(text, AT_LEAST(3)))


def test_recommendation_wording_with_a_duty_is_reported_for_a_standard():
    legal = {"id": "std", "documentType": "technical_standard", "language": "de",
             "structure": [{"id": "doc/p1", "type": "clause", "text": "Der Abstand sollte mindestens 3 m betragen."}],
             "sentences": [{"id": "doc/p1/s1", "ranges": [{"elementId": "doc/p1", "start": 0, "end": 43}]}]}
    data = one_rule("Der Abstand sollte mindestens 3 m betragen.", AT_LEAST(3))
    assert "modality_wording" in [f["code"] for f in validate(data, legal).findings]
    data["rules"][0]["modality"] = "should"
    assert "modality_wording" not in [f["code"] for f in validate(data, legal).findings]


def test_cardinality_ambiguity_requires_review():
    data = one_rule("Drei Wiederholungen", AT_LEAST(3), review={"ambiguities": [{"about": "cardinality", "text": "genau oder mindestens drei?"}]})
    assert any(f["category"] == "human_review" and f["code"] == "ambiguity_cardinality" for f in validate(data).findings)


def test_nested_exceptions_are_one_level_deep():
    data = one_rule("t", AT_LEAST(3), exceptions=[{"when": True, "effect": "not_applicable", "exceptions": [
        {"when": False, "exceptions": [{"when": True}]}]}])
    assert "schema" in codes(data)


def test_evaluability_is_derived():
    assert evaluability({"require": AT_LEAST(3)})["class"] == "deterministic"
    assert evaluability({"require": {"op": "and", "args": [AT_LEAST(3), {"evidence": "x", "id": "e"}]}})["class"] == "evidence"
    assert evaluability({"require": {"action": "melden", "id": "a"}})["class"] == "procedure"
    assert evaluability({"require": {"judgement": "angemessen?"}})["class"] == "human_judgement"
    assert evaluability({"require": {"unresolved": "x", "reason": "y"}})["class"] == "unresolved"
