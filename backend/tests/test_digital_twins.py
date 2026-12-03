"""Issue #119: graph-based digital twin tests for the MBO prototype.

The production compliance pipeline is not yet available. These tests use
the existing Issue #36 evaluator, not the frontend's preview verdicts.
"""

import importlib.util
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
TWINS = ROOT / "dev-fixtures" / "digital-twin-examples"
PROTOTYPE = (
    ROOT / "Deliverables" / "sprint-05" / "issue-36-standard-evaluation"
)
RULE_ID = "doc-edf3ddf4fbff-par-6-abs-5-satz-1"


@pytest.fixture(scope="module")
def setback_rule():
    path = PROTOTYPE / "fixtures" / "mbo-6-5.rules.json"
    rules = json.loads(path.read_text(encoding="utf-8"))["rules"]
    rule = next(rule for rule in rules if rule["id"] == RULE_ID)
    schema_path = (
        ROOT / "backend" / "schemas" / "rule-json" / "rule.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(rule)
    return rule


@pytest.fixture(scope="module")
def evaluate_building():
    """Load the existing prototype without changing the backend import path."""
    path = PROTOTYPE / "src" / "rule_evaluator.py"
    spec = importlib.util.spec_from_file_location("issue119_evaluator", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.evaluate_building


def wall_facts(twin):
    """Test-only graph adapter; missing properties stay missing.

    Resolve each building-to-wall edge and combine the building context
    with that wall's measurements. This is not a production DT mapping.
    """
    nodes = {node["id"]: node for node in twin["nodes"]}
    assert len(nodes) == len(twin["nodes"]), "Duplicate node IDs"
    walls = {
        node_id for node_id, node in nodes.items()
        if node["type"] == "ExteriorWall"
    }
    mapped = {}
    for edge in twin["edges"]:
        assert edge["type"] == "hasExteriorWall"
        building = nodes[edge["source"]]
        wall = nodes[edge["target"]]
        assert building["type"] == "Building"
        assert wall["type"] == "ExteriorWall"
        assert wall["id"] not in mapped, "Wall has multiple building edges"
        assert not building["properties"].keys() & wall["properties"].keys()
        mapped[wall["id"]] = {
            **building["properties"], **wall["properties"]
        }
    assert walls and set(mapped) == walls, "Every wall must be linked"
    return mapped


@pytest.mark.parametrize(
    "name, expected",
    [
        pytest.param(
            "mbo-above-threshold",
            {"wall-1": (3.0, "PASS")},
            id="above-minimum-3m",
        ),
        pytest.param(
            "mbo-below-threshold",
            {"wall-1": (4.0, "FAIL")},
            id="just-below-calculated-threshold",
        ),
        pytest.param(
            "mbo-exact-threshold",
            {"wall-1": (4.0, "PASS")},
            id="exact-calculated-threshold",
        ),
        pytest.param(
            "mbo-missing-height",
            {"wall-1": (None, None)},
            id="missing-measure-h",
        ),
        pytest.param(
            "mbo-multiple-walls",
            {"wall-1": (4.0, "PASS"), "wall-2": (4.0, "FAIL")},
            id="multiple-walls-mixed-results",
        ),
    ],
)
def test_digital_twin_setback(name, expected, setback_rule, evaluate_building):
    path = TWINS / f"{name}.json"
    twin = json.loads(path.read_text(encoding="utf-8"))
    assert twin["id"] == name
    facts = wall_facts(twin)
    results = {
        wall_id: evaluate_building(setback_rule, data)
        for wall_id, data in facts.items()
    }

    # No linked wall may be silently dropped from the evaluation.
    assert set(results) == set(expected)
    for wall_id, (depth, verdict) in expected.items():
        result = results[wall_id]
        assert result["ruleId"] == RULE_ID
        assert result["reviewStatus"] == "draft"
        assert result["status"] == "NEEDS_REVIEW"
        assert result["technicalResult"] == verdict, wall_id
        if depth is None:
            assert result["requiredDepthM"] is None
            assert "measure_h_m" in result["reason"]
        else:
            assert result["requiredDepthM"] == pytest.approx(depth)
            assert result["actualDepthM"] == facts[wall_id]["actual_setback_m"]
