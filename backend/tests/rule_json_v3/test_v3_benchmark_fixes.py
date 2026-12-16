"""Checks added after the benchmark of 2026-12-03 for defects it showed (they are not part of its measured results)."""

from __future__ import annotations

from odos.rule_json import units
import pytest
from odos.rule_json.validate import validate

ENTITIES = {"product": {"label": "Product"}}
FACTS = {"product.category_listed": {"label": "listed category", "type": "boolean"},
         "product.internal_control_applied": {"label": "internal control applied", "type": "boolean"},
         "product.max_temperature": {"label": "maximum temperature", "type": "quantity", "unit": "°C"}}
SRC = [{"element": "doc/a-1", "role": "primary"}]


def rule(rule_id: str, **parts) -> dict:
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": "product", "src": SRC, "text": rule_id,
            "review": {"status": "draft", "origin": "llm"}, **parts}


def ruleset(*rules: dict) -> dict:
    return {"schemaVersion": "3.0", "document": {"id": "doc", "title": "t"}, "entities": ENTITIES, "facts": FACTS, "scopes": [], "rules": list(rules)}


def codes(report, rule_id: str) -> set[str]:
    return {f["code"] for f in report.findings if f["rule"] == rule_id}


PROCEDURE = rule("r-2", when={"fact": "product.category_listed"}, require={"fact": "product.internal_control_applied"})
OTHER = rule("r-4", when={"op": "not", "args": [{"fact": "product.category_listed"}]}, require={"fact": "product.internal_control_applied"})


def test_requiring_that_another_rule_is_applicable_is_reported():
    wrong = rule("r-1", require={"op": "or", "args": [{"rule": "r-2", "is": "applicable"}, {"rule": "r-4", "is": "applicable"}]})
    report = validate(ruleset(wrong, PROCEDURE, OTHER))
    assert "applicable_as_requirement" in codes(report, "r-1")
    finding = next(f for f in report.findings if f["code"] == "applicable_as_requirement")
    assert finding["category"] == "potential_issue" and finding["path"] == "/require/args/0"


def test_requiring_that_another_rule_is_met_and_applicability_as_a_condition_are_not_reported():
    met = rule("r-1", require={"rule": "r-2", "is": "met"})
    condition = rule("r-3", when={"rule": "r-2", "is": "applicable"}, require={"fact": "product.internal_control_applied"})
    report = validate(ruleset(met, PROCEDURE, condition))
    assert not any(f["code"] == "applicable_as_requirement" for f in report.findings)


def test_the_degree_celsius_as_documents_write_it_is_a_registered_unit():
    assert units.parse("°C") == units.parse("Cel") == units.parse("℃")
    hot = rule("r-1", require={"op": "<=", "args": [{"fact": "product.max_temperature"}, {"value": 110, "unit": "°C"}]})
    report = validate(ruleset(hot))
    assert not any(f["code"] == "unknown_unit" for f in report.findings) and report.valid


def test_the_newton_metre_as_documents_write_it_is_a_registered_unit_and_nm_stays_the_nanometre():
    nm_upper, newton_metre = units.parse("Nm"), units.parse("N.m")
    assert (nm_upper.dim, nm_upper.factor) == (newton_metre.dim, newton_metre.factor)
    assert nm_upper.dim == units.parse("J").dim  # a moment, not a length
    with pytest.raises(units.UnknownUnit):  # lowercase "nm" is the nanometre, which the registry does not have (no
        units.parse("nm")                   # nano prefix): it is never read as the newton metre
    facts = {**FACTS, "product.tilting_moment": {"label": "tilting moment", "type": "quantity", "unit": "Nm"}}
    tilt = rule("r-1", require={"op": "<", "args": [{"fact": "product.tilting_moment"}, {"value": 40000, "unit": "Nm"}]})
    report = validate({**ruleset(tilt), "facts": facts})
    assert not any(f["code"] == "unknown_unit" for f in report.findings) and report.valid
