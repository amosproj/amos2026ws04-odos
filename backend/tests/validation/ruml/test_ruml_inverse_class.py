"""A class-qualified inverse path step `^Class.prop` (`^A|B.prop`): when objects of several kinds list the current
object through the same property name (a room listed by its storey and by its usage unit), the plain `^rooms` is
ambiguous (the binding reports `not_unique`, `check_mapping` refuses it); the qualified step counts only objects of
the listed classes. Classes are matched exactly, so with a schema an unlisted concrete subclass is refused.

Invented rule set and twin: a room must be at least 2.4 m high unless its building is of class 1."""

from __future__ import annotations

import copy

from odos.validation.ruml.binding import bind_object, TwinIndex
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.mapping import check_mapping, compile_mapping
from odos.validation.shared.twin_schema import inverse_step

from .test_ruml_engine_mapping import statuses
from .test_ruml_mapping import _mapping

RULES = {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
         "entities": {"room": {"label": "room"}},
         "facts": {"room.height": {"label": "height", "type": "quantity", "unit": "m"},
                   "room.building_class": {"label": "class of its building", "type": "enum", "values": ["1", "2"]}},
         "rules": [{"id": "r-room", "type": "requirement", "modality": "must", "subject": "room", "src": ["doc/a"],
                    "text": "rooms are at least 2.4 m high, except in buildings of class 1",
                    "when": {"op": "!=", "args": [{"fact": "room.building_class"}, "1"]},
                    "require": {"op": ">=", "args": [{"fact": "room.height"}, {"value": 2.4, "unit": "m"}]}}]}

SCHEMA = [{"@type": "@context", "@schema": "https://example.invalid/s#", "@base": "https://example.invalid/d/"},
          {"@type": "Class", "@id": "Room", "height_m": "xsd:decimal"},
          {"@type": "Class", "@id": "Storey", "rooms": {"@type": "Set", "@class": "Room"}},
          {"@type": "Class", "@id": "Unit", "rooms": {"@type": "Set", "@class": "Room"}, "storeys": {"@type": "Set", "@class": "Storey"}},
          {"@type": "Class", "@id": "Building", "storeys": {"@type": "Set", "@class": "Storey"}, "building_class": "xsd:string"},
          {"@type": "Class", "@id": "SchoolBuilding", "@inherits": "Building"}]

QUALIFIED = ["^Storey.rooms", "^Building|SchoolBuilding.storeys", "building_class"]


def mapping(path: list[str]) -> dict:
    return _mapping({"room": {"classes": ["Room"]}},
                    {"room.height": {"path": ["height_m"], "unit": "m"},
                     "room.building_class": {"path": path, "values": {"gk1": "1", "gk2": "2"}}})


TWIN = [{"@type": "Room", "@id": "Room/low-gk1", "height_m": 2.3}, {"@type": "Room", "@id": "Room/low-gk2", "height_m": 2.3},
        {"@type": "Room", "@id": "Room/high-gk2", "height_m": 2.6}, {"@type": "Room", "@id": "Room/orphan", "height_m": 2.3},
        {"@type": "Storey", "@id": "Storey/a", "rooms": ["Room/low-gk1"]},
        {"@type": "Storey", "@id": "Storey/b", "rooms": ["Room/low-gk2", "Room/high-gk2"]},
        {"@type": "Unit", "@id": "Unit/1", "rooms": ["Room/low-gk1", "Room/low-gk2"], "storeys": ["Storey/a", "Storey/b"]},
        {"@type": "Building", "@id": "Building/1", "storeys": ["Storey/a"], "building_class": "gk1"},
        {"@type": "SchoolBuilding", "@id": "SchoolBuilding/2", "storeys": ["Storey/b"], "building_class": "gk2"}]


def _issues(path):
    return [i for i in check_mapping(mapping(path), SCHEMA, copy.deepcopy(RULES)) if i.severity == "error"]


def test_the_step_names_the_property_and_the_classes():
    assert inverse_step("^rooms") == ("rooms", None)
    assert inverse_step("^Building|SchoolBuilding.storeys") == ("storeys", frozenset({"Building", "SchoolBuilding"}))


def test_only_objects_of_the_listed_classes_count():
    rules = copy.deepcopy(RULES)
    conv = convert_rule(rules, "r-room")
    assert conv.supported, conv.unsupported
    dp = next(dp for dp in conv.datapoints.values() if dp.fact == "room.building_class")
    index, qualified, plain = TwinIndex(TWIN), compile_mapping(mapping(QUALIFIED)), compile_mapping(mapping(["^rooms", "^storeys", "building_class"]))
    read = {o["@id"]: bind_object(conv, qualified, index, o, rules["entities"]) for o in TWIN if o["@type"] == "Room"}
    assert {k: b.inputs.get(dp.id) for k, b in read.items()} == \
        {"Room/low-gk1": "1", "Room/low-gk2": "2", "Room/high-gk2": "2", "Room/orphan": None}
    ambiguous = bind_object(conv, plain, index, TWIN[0], rules["entities"])  # listed by Storey/a and by Unit/1
    assert dp.id not in ambiguous.inputs and any(i.code == "not_unique" for i in ambiguous.issues), ambiguous.issues


def test_check_mapping_refuses_the_ambiguous_and_the_incomplete_step():
    assert _issues(QUALIFIED) == []
    assert any("2 classes refer to 'Room' through 'rooms'" in i.message for i in _issues(["^rooms", "^Building.storeys", "building_class"]))
    assert any("objects of ['SchoolBuilding'] refer through 'storeys' too" in i.message
               for i in _issues(["^Storey.rooms", "^Building.storeys", "building_class"]))
    assert any("do not refer to 'Room'" in i.message for i in _issues(["^Building.rooms", "building_class"]))


def test_the_engine_reads_each_room_with_its_own_building(engine):
    """By hand: the low room in the class 1 building is exempt, the low room in the class 2 building fails, the high one
    passes, the room no storey lists stays undecided."""
    got = statuses(copy.deepcopy(RULES), "r-room", [o for o in TWIN], compile_mapping(mapping(QUALIFIED)), engine)
    assert got == {"Room/low-gk1": "NOT_APPLICABLE", "Room/low-gk2": "NON_COMPLIANT", "Room/high-gk2": "COMPLIANT",
                   "Room/orphan": "UNKNOWN_APPLICABILITY"}, got
