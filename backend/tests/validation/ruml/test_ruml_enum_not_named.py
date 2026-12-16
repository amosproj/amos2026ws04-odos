"""An enum fact lists the values the document names. A twin value that is none of them is refused (`unmapped_value`)
unless the reviewer marks it explicitly in the mapping's `values` table with `{"notNamed": true}`: then it is a known
value unequal to every named value, so a scope that excludes one named category becomes decidable for the others.

Found with a live extraction that declared `model_category` as an enum of its one named value ("temporärer
Transport"): without the marker every permanent object stayed of unknown applicability. Fictional FTS-1 data."""

from __future__ import annotations

import copy
import json

from odos.validation.ruml.binding import NOT_NAMED, NOT_NAMED_PREFIX, bind_object, TwinIndex, validate_inputs
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.mapping import check_mapping, compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
import pytest

from .conftest import stair_objects
from .test_ruml_mapping import FTS_MAPPING, FTS_ONTOLOGY

FACT = "access_component.model_category"
DP = "access_component__model_category"
RULE = "r-5.2.2"  # a stair rule under the document scope, which excludes the category "temporärer Transport"


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def enum_rules(spec_rules) -> dict:
    """The spec rule set with the category declared as an enum of the one value the document names."""
    rules = copy.deepcopy(spec_rules)
    rules["facts"][FACT] = {**rules["facts"][FACT], "type": "enum", "values": ["temporärer Transport"]}
    return rules


def mapping_with(values: dict) -> dict:
    mapping = _json(FTS_MAPPING)
    mapping["facts"][FACT]["value"]["values"] = values
    return mapping


MARKED = {"temporary_transport": "temporärer Transport", "permanent_access": NOT_NAMED}
UNMARKED = {"temporary_transport": "temporärer Transport", "permanent_access": "dauerhafter Zugang"}


def bind(rules: dict, values: dict, category: str):
    conv = convert_rule(rules, RULE)
    objects = stair_objects("s", [(172, 300)], category=category)
    bound = bind_object(conv, compile_mapping(mapping_with(values)), TwinIndex(objects), objects[0], rules["entities"])
    validate_inputs(conv, bound.inputs)
    return bound


def test_a_marked_twin_value_is_a_known_value_that_no_named_value_equals(enum_rules):
    bound = bind(enum_rules, MARKED, "permanent_access")
    assert bound.inputs[DP] == NOT_NAMED_PREFIX + "permanent_access"
    assert bound.inputs[DP] not in enum_rules["facts"][FACT]["values"]
    assert [i for i in bound.issues if i.datapoint == DP] == []
    assert bind(enum_rules, MARKED, "temporary_transport").inputs[DP] == "temporärer Transport"


def test_an_unmarked_value_outside_the_declared_values_is_still_refused(enum_rules):
    bound = bind(enum_rules, UNMARKED, "permanent_access")
    assert DP not in bound.inputs
    assert [(i.datapoint, i.code) for i in bound.issues if i.datapoint == DP] == [(DP, "unmapped_value")]


def test_the_marker_is_refused_for_a_fact_without_declared_values(spec_rules):
    bound = bind(spec_rules, MARKED, "permanent_access")  # model_category is a free text in the spec rule set
    assert DP not in bound.inputs
    assert [(i.datapoint, i.code) for i in bound.issues if i.datapoint == DP] == [(DP, "wrong_type")]


def test_check_mapping_warns_about_the_marker_and_rejects_unmarked_values(enum_rules):
    onto = _json(FTS_ONTOLOGY)
    marked = [i for i in check_mapping(mapping_with(MARKED), onto, enum_rules) if i.where.startswith(f"fact {FACT}")]
    assert [(i.severity, i.where) for i in marked] == [("warning", f"fact {FACT}")]
    assert "values the document names" in marked[0].message and "'permanent_access'" in marked[0].message
    unmarked = [i for i in check_mapping(mapping_with(UNMARKED), onto, enum_rules) if i.where.startswith(f"fact {FACT}")]
    assert [(i.severity, i.where) for i in unmarked] == [("error", f"fact {FACT}")]
    assert "'dauerhafter Zugang'" in unmarked[0].message and '{"notNamed": true}' in unmarked[0].message


def test_the_scope_is_decided_with_the_marker_and_undecided_without(enum_rules, engine):
    twin = stair_objects("perm", [(172, 300)], category="permanent_access") \
        + stair_objects("temp", [(172, 300)], category="temporary_transport")

    def statuses(values: dict) -> dict[str, str]:
        result = run_ruml_validation(enum_rules, RULE, twin, compile_mapping(mapping_with(values)), engine,
                                     twin_name="test", rule_source_name="test")
        assert result.conversion.supported, result.conversion.unsupported
        return {r.objectId: r.status for r in result.records}

    marked = statuses(MARKED)
    assert marked["ModelStair/temp"] == "NOT_APPLICABLE"  # excluded by the named category
    assert marked["ModelStair/perm"] not in ("NOT_APPLICABLE", "UNKNOWN_APPLICABILITY")  # in scope: evaluated
    assert marked["ModelStair/perm"] == "COMPLIANT"  # 3 x 172 + 300 = 816 mm, within 790..850
    unmarked = statuses(UNMARKED)
    assert unmarked["ModelStair/temp"] == "NOT_APPLICABLE"
    assert unmarked["ModelStair/perm"] == "UNKNOWN_APPLICABILITY"  # the category cannot be read: undecided, as before
