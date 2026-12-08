"""The versioned Rule JSON schemas. 3.0 is the only format ODOS reads and writes; the 2.0 schema and the hand-modeled 2.0
examples in dev-fixtures/rule-json-examples are kept unchanged as historical artifacts (jobs extracted before 3.0)."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from odos.rule_json.schemas import rule_set_validator

ROOT = Path(__file__).parents[1] / "schemas/rule-json"
HISTORICAL = json.loads((ROOT / "2.0/rule.schema.json").read_text(encoding="utf-8"))
CURRENT = json.loads((ROOT / "3.0/rule.schema.json").read_text(encoding="utf-8"))
EXAMPLES_DIR = Path(__file__).parents[2] / "dev-fixtures/rule-json-examples"


def test_rule_json_schemas_are_versioned_like_legal_json():
    assert sorted(p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*.json")) == ["2.0/rule.schema.json", "3.0/rule.schema.json"]
    assert HISTORICAL["$defs"]["Rule"]["properties"]["schemaVersion"] == {"const": "2.0"}
    assert HISTORICAL["$id"].endswith("/schemas/rule-json/2.0/rule.schema.json")
    assert CURRENT["properties"]["schemaVersion"] == {"const": "3.0"}


@pytest.mark.parametrize("schema", [HISTORICAL, CURRENT], ids=["2.0", "3.0"])
def test_schemas_are_valid_draft_2020_12(schema):
    Draft202012Validator.check_schema(schema)


def test_the_backend_validates_with_the_3_0_schema():
    assert rule_set_validator().schema["properties"]["schemaVersion"] == {"const": "3.0"}


@pytest.mark.parametrize("path", sorted(EXAMPLES_DIR.glob("*.rules.json")), ids=lambda p: p.name)
def test_historical_examples_still_match_the_historical_schema(path):
    validator = Draft202012Validator(HISTORICAL, format_checker=FormatChecker())
    errors = [e.message for rule in json.loads(path.read_text(encoding="utf-8"))["rules"] for e in validator.iter_errors(rule)]
    assert errors == []
