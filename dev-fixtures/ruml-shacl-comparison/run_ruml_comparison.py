
"""Reproduce the fictional stair-width comparison with the real RUML engine.

Uses Rule JSON 3.0, an explicit Digital Twin binding, and three
fictional stair-width scenarios.

This is a controlled comparison, not a full ODOS benchmark.
"""

import json
from pathlib import Path

from odos.validation.ruml.binding import load_twin, parse_binding
from odos.validation.ruml.engine import RumlCliEngine
from odos.validation.ruml.pipeline import run_ruml_validation


# Docker mounts the comparison folder at /comparison.
folder = Path("/comparison")

# Load fictional Rule JSON 3.0.
rules = json.loads(
    (folder / "stair-width.rules.json").read_text(
        encoding="utf-8-sig"
    )
)

# Load the explicit Digital Twin mapping.
binding_data = json.loads(
    (folder / "stair-width.binding.json").read_text(
        encoding="utf-8-sig"
    )
)

# The twin stores stair width in metres.
binding_data["facts"]["stair.width"]["unit"] = "m"
binding = parse_binding(binding_data)

# Use the actual RUML CLI engine inside Docker.
engine = RumlCliEngine()
engine.check_available()

# Expected results for the three fictional scenarios.
expected_results = {
    "fail_900mm": ("NON_COMPLIANT", "fail"),
    "pass_1100mm": ("COMPLIANT", "pass"),
    "missing_width": ("UNKNOWN", "needs_data"),
}

for name, (expected_ruml, expected_shared) in expected_results.items():
    twin = load_twin(folder / f"{name}.json")

    result = run_ruml_validation(
        rules,
        "fictional-stair-width-min",
        twin,
        binding,
        engine,
        twin_name=name,
        rule_source_name="stair-width.rules.json",
    )

    assert result.conversion.supported, (
        f"RUML conversion unsupported for {name}"
    )

    assert len(result.records) == 1, (
        f"Expected exactly one evaluation record for {name}"
    )

    record = result.records[0]

    print(f"\nScenario: {name}")
    print(f"RUML status: {record.status}")
    print(f"Shared status: {record.validationStatus}")

    assert record.status == expected_ruml, (
        f"Unexpected RUML status for {name}: {record.status}"
    )

    assert record.validationStatus == expected_shared, (
        f"Unexpected shared status for {name}: {record.validationStatus}"
    )

print("\nAll 3 RUML comparison checks passed.")
