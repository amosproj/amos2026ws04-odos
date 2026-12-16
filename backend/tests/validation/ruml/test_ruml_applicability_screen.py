"""A rule whose requirement the converter cannot convert still says which objects it applies to. The pipeline evaluates
the rule with its requirement left open: objects it does not apply to are NOT_APPLICABLE (decided by the rule's own
conditions), every other object stays NEEDS_REVIEW with the unsupported construct, as before. An unsupported construct
in the applicability (or in an exception that decides it) gets no screen.

Invented rule set: an exterior wall must be at least 3 m high; two exceptions each replace the requirement (competing
replacements, which the converter refuses); an exception makes the rule inapplicable to listed walls."""

from __future__ import annotations

import copy

from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation

from .test_ruml_mapping import _mapping

HIGH = {"op": ">=", "args": [{"fact": "wall.height"}, {"value": 3, "unit": "m"}]}
RULES = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
         "entities": {"wall": {"label": "wall"}},
         "facts": {"wall.exterior": {"label": "exterior", "type": "boolean"}, "wall.listed": {"label": "listed", "type": "boolean"},
                   "wall.low_roof": {"label": "low roof", "type": "boolean"}, "wall.on_boundary": {"label": "on boundary", "type": "boolean"},
                   "wall.height": {"label": "height", "type": "quantity", "unit": "m"}},
         "rules": [{"id": "r-wall", "type": "requirement", "modality": "must", "subject": "wall", "src": ["doc/a"],
                    "text": "an exterior wall is at least 3 m high", "when": {"fact": "wall.exterior"}, "require": HIGH,
                    "exceptions": [
                        {"when": {"fact": "wall.listed"}, "effect": "not_applicable", "text": "not for listed walls"},
                        {"when": {"fact": "wall.low_roof"}, "effect": "replace", "text": "2 m under a low roof",
                         "require": {"op": ">=", "args": [{"fact": "wall.height"}, {"value": 2, "unit": "m"}]}},
                        {"when": {"fact": "wall.on_boundary"}, "effect": "replace", "text": "4 m on the boundary",
                         "require": {"op": ">=", "args": [{"fact": "wall.height"}, {"value": 4, "unit": "m"}]}}]}]}
ENTITIES = {"wall": {"classes": ["Wall"]}}
FACTS = {"wall.exterior": {"path": ["exterior"]}, "wall.listed": {"path": ["listed"]}, "wall.low_roof": {"path": ["low_roof"]},
         "wall.on_boundary": {"path": ["on_boundary"]}, "wall.height": {"path": ["height_m"], "unit": "m"}}
TWIN = [{"@type": "Wall", "@id": "Wall/interior", "exterior": False, "listed": False, "low_roof": False, "on_boundary": False, "height_m": 1},
        {"@type": "Wall", "@id": "Wall/listed", "exterior": True, "listed": True, "low_roof": False, "on_boundary": False, "height_m": 1},
        {"@type": "Wall", "@id": "Wall/applies", "exterior": True, "listed": False, "low_roof": False, "on_boundary": False, "height_m": 5},
        {"@type": "Wall", "@id": "Wall/unknown", "listed": False, "low_roof": False, "on_boundary": False, "height_m": 5}]


class NoEngine:
    def evaluate(self, requests):  # pragma: no cover - the screen must not reach the engine here
        raise AssertionError("no evaluation expected")


def test_competing_replacements_are_refused_at_the_competing_exception():
    conv = convert_rule(copy.deepcopy(RULES), "r-wall")
    assert not conv.supported
    assert [(u.pointer, u.construct) for u in conv.unsupported] == [("/rules/0/exceptions/2", "replace")]


def test_no_screen_when_the_applicability_is_not_supported():
    rules = copy.deepcopy(RULES)
    rule = rules["rules"][0]
    rule["when"] = {"op": "frobnicate", "args": []}  # unsupported in the applicability itself
    rule["exceptions"] = rule["exceptions"][:1]
    result = run_ruml_validation(rules, "r-wall", TWIN, compile_mapping(_mapping(ENTITIES, FACTS)), NoEngine(),
                                 twin_name="t", rule_source_name="t")
    assert {r.status for r in result.records} == {"NEEDS_REVIEW"}


def test_the_screen_decides_only_where_the_rule_does_not_apply(engine):
    """Expected by hand: the interior wall (condition false) and the listed wall (exception) are not applicable; the
    wall the rule applies to and the wall whose applicability is unknown stay NEEDS_REVIEW, whatever their height."""
    result = run_ruml_validation(copy.deepcopy(RULES), "r-wall", TWIN, compile_mapping(_mapping(ENTITIES, FACTS)), engine,
                                 twin_name="t", rule_source_name="t")
    got = {r.objectId: r.status for r in result.records}
    assert got == {"Wall/interior": "NOT_APPLICABLE", "Wall/listed": "NOT_APPLICABLE", "Wall/applies": "NEEDS_REVIEW",
                   "Wall/unknown": "NEEDS_REVIEW"}, got
    conv = convert_rule(copy.deepcopy(RULES), "r-wall")
    for r in result.records:
        assert r.ruleSha256 == conv.rule_sha256
        assert "not support" in r.explanation
        if r.status == "NEEDS_REVIEW":
            assert r.unsupported and r.validationStatus == "needs_data"
    assert "Whether the rule applies is not decided either." in next(r.explanation for r in result.records if r.objectId == "Wall/unknown")
