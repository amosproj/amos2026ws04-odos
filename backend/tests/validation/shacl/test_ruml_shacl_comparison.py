
"""Regression tests for the reproducible RUML vs SHACL comparison."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from odos.validation.ruml.binding import parse_binding


ROOT = Path(__file__).resolve().parents[4]
FIXTURES = ROOT / "dev-fixtures" / "ruml-shacl-comparison"


def test_comparison_binding_declares_unit():
    """The committed binding must be complete without runtime modification."""
    binding_data = json.loads(
        (FIXTURES / "stair-width.binding.json").read_text(
            encoding="utf-8-sig"
        )
    )

    assert binding_data["facts"]["stair.width"] == {
        "path": ["flight_width_m"],
        "unit": "m",
    }

    # Exercise the actual ODOS binding parser.
    parse_binding(binding_data)


def test_comparison_rule_declares_expected_threshold():
    """The fictional comparison uses a known, explicit Rule JSON threshold."""
    rules = json.loads(
        (FIXTURES / "stair-width.rules.json").read_text(
            encoding="utf-8-sig"
        )
    )

    requirement = next(
        rule["require"]
        for rule in rules["rules"]
        if rule["id"] == "fictional-stair-width-min"
    )

    assert requirement["op"] == ">="
    assert requirement["args"] == [
        {"fact": "stair.width"},
        {"value": 1.0, "unit": "m"},
    ]


@pytest.mark.parametrize(
    "expected_line",
    [
        "fail_900mm: SHACL FAIL",
        "pass_1100mm: SHACL PASS",
        "missing_width: SHACL FAIL",
        "Missing width without minCount: SHACL PASS",
    ],
)
def test_shacl_comparison_scenarios(expected_line):
    """Run the real pySHACL comparison and verify its asserted outcomes.

    The script checks sourceConstraintComponent for violations,
    including the missing-width case without sh:minCount.
    """
    result = subprocess.run(
        [
            sys.executable,
            str(FIXTURES / "run_shacl_comparison.py"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert result.returncode == 0, (
        f"SHACL comparison failed:\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )

    assert expected_line in result.stdout
    assert "All 3 SHACL comparison checks passed." in result.stdout
