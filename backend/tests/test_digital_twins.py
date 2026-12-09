"""Issue #119: graph-based digital twin tests for the MBO prototype.

The production compliance pipeline is not yet available. These tests use
the existing Issue #36 evaluator, not the frontend's preview verdicts.
"""

import importlib.util
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from rdflib import Graph, Literal, Namespace, RDF, URIRef

ROOT = Path(__file__).resolve().parents[2]
TWINS = ROOT / "dev-fixtures" / "digital-twin-examples"
PROTOTYPE = (
    ROOT / "Deliverables" / "sprint-05" / "issue-36-standard-evaluation"
)
RULE_ID = "doc-edf3ddf4fbff-par-6-abs-5-satz-1"
ODOS = Namespace("https://example.org/odos/")
BUILDING_FIELDS = (
    "zone", "residential", "building_class", "storeys",
    "statutory_override",
)
WALL_FIELDS = ("actual_setback_m", "measure_h_m")


@pytest.fixture(scope="module")
def setback_rule():
    path = PROTOTYPE / "fixtures" / "mbo-6-5.rules.json"
    rules = json.loads(path.read_text(encoding="utf-8"))["rules"]
    rule = next(rule for rule in rules if rule["id"] == RULE_ID)
    schema_path = (
        ROOT / "backend" / "schemas" / "rule-json" / "2.0" / "rule.schema.json"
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


def read_facts(graph, subject, fields):
    """Read RDF literals without supplying defaults for missing facts."""
    values = {}
    for field in fields:
        value = graph.value(subject, ODOS[field], any=False)
        if value is not None:
            assert isinstance(value, Literal), f"Expected literal: {field}"
            values[field] = value.toPython()
    return values


def wall_facts(graph, twin):
    """Map RDF graph relations to the existing evaluator's fact dictionary."""
    assert set(graph.subjects(RDF.type, ODOS.DigitalTwin)) == {twin}
    buildings = set(graph.subjects(RDF.type, ODOS.Building))
    assert buildings and set(graph.objects(twin, ODOS.hasBuilding)) == (
        buildings
    )
    walls = set(graph.subjects(RDF.type, ODOS.ExteriorWall))
    mapped = {}
    linked_walls = set()
    for building, wall in graph.subject_objects(ODOS.hasExteriorWall):
        assert building in buildings
        assert wall in walls
        assert wall not in linked_walls, "Wall has multiple building edges"
        linked_walls.add(wall)
        prefix = f"{twin}/"
        wall_id = str(wall).removeprefix(prefix)
        assert wall == URIRef(prefix + wall_id), "Unexpected wall URI"
        mapped[wall_id] = {
            **read_facts(graph, building, BUILDING_FIELDS),
            **read_facts(graph, wall, WALL_FIELDS),
        }
    assert walls and linked_walls == walls, "Every wall must be linked"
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
    path = TWINS / f"{name}.rdf"
    graph = Graph().parse(path, format="xml")
    facts = wall_facts(graph, ODOS[name])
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
