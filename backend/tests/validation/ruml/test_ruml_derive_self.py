"""`{"derive": "self"}` realises a relation fact by the object itself: the related entity is realised by the same twin
object (an exterior wall that records its own distance area and roof). It is accepted only between entities a person
declared to share their classes (`sharedWith` on both); anywhere else `check_mapping` refuses it.

Invented rule set: a wall's roof is steeper than 45° only if the wall is high enough; read through `wall.roof`."""

from __future__ import annotations

import copy

from odos.validation.ruml.binding import bind_object, TwinIndex
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.errors import InvalidBinding
from odos.validation.ruml.mapping import check_mapping, compile_mapping, parse_mapping
import pytest

from .test_ruml_engine_mapping import statuses
from .test_ruml_mapping import _mapping

RULES = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
         "entities": {"wall": {"label": "wall"}, "roof": {"label": "roof"}},
         "facts": {"wall.roof": {"label": "roof", "type": "relation", "items": "roof"},
                   "wall.height": {"label": "height", "type": "quantity", "unit": "m"},
                   "roof.pitch": {"label": "pitch", "type": "quantity", "unit": "deg"}},
         "rules": [{"id": "r-wall", "type": "requirement", "modality": "must", "subject": "wall", "src": ["doc/a"],
                    "text": "a wall under a steep roof is at least 4 m high",
                    "when": {"op": ">", "args": [{"fact": "wall.roof.pitch"}, {"value": 45, "unit": "deg"}]},
                    "require": {"op": ">=", "args": [{"fact": "wall.height"}, {"value": 4, "unit": "m"}]}}]}

SCHEMA = [{"@type": "@context", "@schema": "https://example.invalid/s#", "@base": "https://example.invalid/d/"},
          {"@type": "Class", "@id": "Wall", "height_m": "xsd:decimal", "roof_pitch_deg": {"@type": "Optional", "@class": "xsd:decimal"}}]

SHARED = {"wall": {"classes": ["Wall"], "sharedWith": ["roof"]}, "roof": {"classes": ["Wall"], "sharedWith": ["wall"]}}
FACTS = {"wall.roof": {"derive": "self"}, "wall.height": {"path": ["height_m"], "unit": "m"},
         "roof.pitch": {"path": ["roof_pitch_deg"], "unit": "deg"}}

TWIN = [{"@type": "Wall", "@id": "Wall/steep-low", "height_m": 3, "roof_pitch_deg": 50},
        {"@type": "Wall", "@id": "Wall/steep-high", "height_m": 5, "roof_pitch_deg": 50},
        {"@type": "Wall", "@id": "Wall/flat-low", "height_m": 3, "roof_pitch_deg": 10},
        {"@type": "Wall", "@id": "Wall/unrecorded", "height_m": 3}]


def test_the_object_is_its_own_related_object_when_the_entities_share_its_class():
    rules, binding = copy.deepcopy(RULES), compile_mapping(_mapping(SHARED, FACTS))
    conv = convert_rule(rules, "r-wall")
    assert conv.supported, conv.unsupported
    index = TwinIndex(TWIN)
    pitch = next(dp for dp in conv.datapoints.values() if dp.fact == "roof.pitch")
    read = {o["@id"]: bind_object(conv, binding, index, o, rules["entities"]).inputs.get(pitch.id) for o in TWIN}
    # each wall reads its own pitch (inputs are in the binding's fixed-point scale: compare them with each other)
    assert read["Wall/unrecorded"] is None
    assert read["Wall/steep-low"] == read["Wall/steep-high"] == 5 * read["Wall/flat-low"] > 0
    assert check_mapping(_mapping(SHARED, FACTS), SCHEMA, rules) == []


def test_derive_self_stands_alone():
    for extra in ({"path": ["roof"]}, {"unit": "m"}, {"values": {}}):
        with pytest.raises(InvalidBinding, match="derive self stands alone"):
            parse_mapping(_mapping(SHARED, {**FACTS, "wall.roof": {"derive": "self", **extra}}))


def test_derive_self_is_refused_without_a_mutual_share_and_for_other_facts():
    unshared = {"wall": {"classes": ["Wall"]}, "roof": {"classes": ["Roof"]}}
    schema = SCHEMA + [{"@type": "Class", "@id": "Roof", "pitch_deg": "xsd:decimal"}]
    facts = {**FACTS, "roof.pitch": {"path": ["pitch_deg"], "unit": "deg"}}
    issues = check_mapping(_mapping(unshared, facts), schema, copy.deepcopy(RULES))
    assert [(i.severity, i.where) for i in issues] == [("error", "fact wall.roof")], issues
    assert "sharedWith on both" in issues[0].message
    issues = check_mapping(_mapping(SHARED, {**FACTS, "wall.height": {"derive": "self"}}), SCHEMA, copy.deepcopy(RULES))
    assert any("realises a relation, not a quantity" in i.message for i in issues), issues


def test_the_engine_decides_each_wall_with_its_own_roof(engine):
    """Expected by hand: steep and 3 m fails, steep and 5 m passes, flat is not applicable, no recorded pitch is
    undecided."""
    got = statuses(copy.deepcopy(RULES), "r-wall", TWIN, compile_mapping(_mapping(SHARED, FACTS)), engine)
    assert got == {"Wall/steep-low": "NON_COMPLIANT", "Wall/steep-high": "COMPLIANT",
                   "Wall/flat-low": "NOT_APPLICABLE", "Wall/unrecorded": "UNKNOWN_APPLICABILITY"}, got
