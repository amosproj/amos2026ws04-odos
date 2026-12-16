"""A definition that only says how a value is measured (`means` is `unresolved`, e.g. "Wandhöhe ist das Maß von der
Geländeoberfläche bis ...") gives the rule set nothing to compute. The declared fact it defines is read like any declared
fact: from the twin where the mapping confirms a reading, unknown where it does not. A definition with a computable
`means` still derives its fact. Without this, every rule reading such a fact stayed undecided whatever the twin
recorded, and a collection item reading it was refused by the converter ("derived item fact").

Invented rule set: a building is small when the gross area of its units, summed, is at most 400 m²; a wall must be at
least 3 m high. Unit area and wall height are defined only by how they are measured."""

from __future__ import annotations

import copy

from odos.rule_json.model import computed_facts, derived_facts
from odos.validation.ruml.binding import bind_object, TwinIndex
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.twin_mapping.demand import analyse

from .test_ruml_engine_mapping import statuses
from .test_ruml_mapping import _mapping

MEASURED = {"unresolved": "measured from the ground to the roof edge", "reason": "a measuring rule, recorded in the twin"}
RULES = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
         "entities": {"building": {"label": "building"}, "unit": {"label": "unit"}, "wall": {"label": "wall"}},
         "facts": {"building.units": {"label": "units", "type": "collection", "items": "unit"},
                   "building.small": {"label": "small", "type": "boolean"},
                   "unit.area": {"label": "gross area", "type": "quantity", "unit": "m2"},
                   "wall.height": {"label": "wall height", "type": "quantity", "unit": "m"}},
         "rules": [{"id": "d-area", "type": "definition", "defines": "unit.area", "src": ["doc/d1"], "text": "gross area ...",
                    "means": MEASURED},
                   {"id": "d-height", "type": "definition", "defines": "wall.height", "src": ["doc/d2"], "text": "wall height ...",
                    "means": MEASURED},
                   {"id": "d-small", "type": "definition", "defines": "building.small", "src": ["doc/d3"], "text": "small ...",
                    "means": {"op": "<=", "args": [{"op": "sum", "over": "building.units", "as": "$u", "args": [{"fact": "$u.area"}]},
                                                   {"value": 400, "unit": "m2"}]}},
                   {"id": "r-small", "type": "requirement", "modality": "must", "subject": "building", "src": ["doc/a"],
                    "text": "a building is small", "require": {"fact": "building.small"}},
                   {"id": "r-wall", "type": "requirement", "modality": "must", "subject": "wall", "src": ["doc/b"],
                    "text": "a wall is at least 3 m high", "require": {"op": ">=", "args": [{"fact": "wall.height"},
                                                                                           {"value": 3, "unit": "m"}]}}]}
ENTITIES = {"building": {"classes": ["Building"]}, "unit": {"classes": ["Unit"]}, "wall": {"classes": ["Wall"]}}
FACTS = {"building.units": {"path": ["units"]}, "unit.area": {"path": ["area_m2"], "unit": "m2"},
         "wall.height": {"path": ["height_m"], "unit": "m"}}
TWIN = [{"@type": "Building", "@id": "Building/small", "units": ["Unit/a", "Unit/b"]},
        {"@type": "Building", "@id": "Building/large", "units": ["Unit/a", "Unit/c"]},
        {"@type": "Unit", "@id": "Unit/a", "area_m2": 150}, {"@type": "Unit", "@id": "Unit/b", "area_m2": 200},
        {"@type": "Unit", "@id": "Unit/c", "area_m2": 300},
        {"@type": "Wall", "@id": "Wall/high", "height_m": 3.2}, {"@type": "Wall", "@id": "Wall/low", "height_m": 2.8},
        {"@type": "Wall", "@id": "Wall/unmeasured"}]


def test_only_computable_definitions_derive_their_fact():
    assert set(derived_facts(RULES)) == {"unit.area", "wall.height", "building.small"}
    assert set(computed_facts(RULES)) == {"building.small"}
    # an unresolved definition of a fact the rule set does not declare is still a definition (nothing to read it as)
    undeclared = copy.deepcopy(RULES)
    del undeclared["facts"]["wall.height"]
    assert "wall.height" in computed_facts(undeclared)


def test_a_measured_value_is_a_datapoint_also_as_a_collection_item():
    for rid in ("r-small", "r-wall"):
        conv = convert_rule(copy.deepcopy(RULES), rid)
        assert conv.supported, conv.unsupported
    conv = convert_rule(copy.deepcopy(RULES), "r-wall")
    height = next(dp for dp in conv.datapoints.values() if dp.fact == "wall.height")
    binding, index = compile_mapping(_mapping(ENTITIES, FACTS)), TwinIndex(TWIN)
    read = {o["@id"]: bind_object(conv, binding, index, o, RULES["entities"]).inputs.get(height.id) for o in TWIN if o["@type"] == "Wall"}
    assert read["Wall/unmeasured"] is None and read["Wall/high"] > read["Wall/low"] > 0


def test_the_mapping_demand_asks_for_the_measured_value():
    facts = analyse(copy.deepcopy(RULES)).facts
    assert {"unit.area", "wall.height"} <= set(facts)
    assert "building.small" not in facts


def test_the_engine_decides_with_the_measured_values(engine):
    """Expected by hand: 150 + 200 = 350 m² <= 400 passes, 150 + 300 = 450 m² fails; 3.2 m passes, 2.8 m fails, an
    unmeasured wall stays undecided; without a confirmed reading nothing is decided."""
    binding = compile_mapping(_mapping(ENTITIES, FACTS))
    got = statuses(copy.deepcopy(RULES), "r-small", TWIN, binding, engine)
    assert got == {"Building/small": "COMPLIANT", "Building/large": "NON_COMPLIANT"}, got
    got = statuses(copy.deepcopy(RULES), "r-wall", TWIN, binding, engine)
    assert got == {"Wall/high": "COMPLIANT", "Wall/low": "NON_COMPLIANT", "Wall/unmeasured": "UNKNOWN"}, got
    unmapped = compile_mapping(_mapping(ENTITIES, {k: v for k, v in FACTS.items() if k != "wall.height"}))
    got = statuses(copy.deepcopy(RULES), "r-wall", TWIN, unmapped, engine)
    assert set(got.values()) == {"UNKNOWN"}, got
