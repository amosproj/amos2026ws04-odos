
# RUML vs SHACL — Reproducible Stair-Width Comparison

## Purpose

This directory provides a reproducible, fictional comparison of a Rule JSON 3.0 requirement evaluated using RUML and SHACL.

**Requirement:** Every stair flight must have a usable width of at least **1.00 m**.

The threshold is fictional and must not be interpreted as a legally authoritative requirement from the Musterbauordnung (MBO) or any other building regulation.

The comparison focuses on:

- Compliance and non-compliance results.
- Missing-data handling.
- SHACL constraint violation reasons.
- Consistency of the threshold used by both implementations.
- Reproducibility using the existing ODOS validation components.

This is a controlled comparison, not a comprehensive benchmark of either validation language.

## Test Data

All scenarios use a simplified `StairFlight` JSON object adapted from the fictional ODOS school-building twin.

| Scenario | Width | Expected outcome |
|---|---|---|
| `fail_900mm.json` | 0.90 m | Below minimum width |
| `pass_1100mm.json` | 1.10 m | Above minimum width |
| `missing_width.json` | Property absent | Missing measurement |

The original school-building fixture remains unchanged.

### Comparison Files

| File | Purpose |
|---|---|
| `stair-width.rules.json` | Shared fictional Rule JSON 3.0 requirement |
| `stair-width.binding.json` | Explicit Digital Twin binding, including measurement unit |
| `fail_900mm.json` | Non-compliant example |
| `pass_1100mm.json` | Compliant example |
| `missing_width.json` | Missing-data example |
| `run_ruml_comparison.py` | RUML comparison using the real RUML engine |
| `run_shacl_comparison.py` | SHACL comparison using RDFLib and pySHACL |

The dedicated automated regression tests are located at:

`backend/tests/validation/shacl/test_ruml_shacl_comparison.py`

## Shared Rule and Threshold

Both comparison runners use the same Rule JSON requirement in `stair-width.rules.json`.

The requirement specifies:

```json
{
  "op": ">=",
  "args": [
    {"fact": "stair.width"},
    {"value": 1.0, "unit": "m"}
  ]
}
```

The RUML runner uses this rule through the ODOS RUML validation pipeline.

The SHACL runner reads the minimum-width value directly from the same Rule JSON file and constructs the `sh:minInclusive` constraint using that value.

This avoids maintaining two independent hardcoded thresholds.

### Explicit Digital Twin Binding

The binding file declares the relevant property and measurement unit:

```json
{
  "bindingVersion": "1.1",
  "entities": {
    "stair": ["StairFlight"]
  },
  "facts": {
    "stair.width": {
      "path": ["flight_width_m"],
      "unit": "m"
    }
  }
}
```

The RUML runner reads this binding without injecting or modifying the unit at runtime.

## Reproduce RUML

### Requirements

- Docker Desktop or a compatible Docker installation.
- The local RUML-enabled Docker image `odos-backend-ruml:local-only`.
- The repository checked out locally.

The RUML-enabled Docker image is intended for local use only and must not be published.

Run the commands from the repository root.

### PowerShell — Windows

```powershell
docker run --rm `
  --entrypoint python `
  -v "${PWD}/dev-fixtures/ruml-shacl-comparison:/comparison:ro" `
  odos-backend-ruml:local-only `
  /comparison/run_ruml_comparison.py
```

### Bash — Linux/macOS

```bash
docker run --rm \
  --entrypoint python \
  -v "$PWD/dev-fixtures/ruml-shacl-comparison:/comparison:ro" \
  odos-backend-ruml:local-only \
  /comparison/run_ruml_comparison.py
```

### Expected RUML Output

```text
Scenario: fail_900mm
RUML status: NON_COMPLIANT
Shared status: fail

Scenario: pass_1100mm
RUML status: COMPLIANT
Shared status: pass

Scenario: missing_width
RUML status: UNKNOWN
Shared status: needs_data

All 3 RUML comparison checks passed.
```

The runner uses:

- Rule JSON conversion through the ODOS pipeline.
- The explicit Digital Twin binding.
- The real RUML CLI engine inside Docker.
- Assertions against the expected validation statuses.

## Reproduce SHACL

### Requirements

- Python with the backend dependencies installed.
- RDFLib and pySHACL available in the active Python environment.

Activate the backend Python environment before running the comparison.

Run the commands from the repository root.

### PowerShell — Windows

```powershell
python dev-fixtures/ruml-shacl-comparison/run_shacl_comparison.py
```

### Bash — Linux/macOS

```bash
python dev-fixtures/ruml-shacl-comparison/run_shacl_comparison.py
```

### Expected SHACL Output

```text
fail_900mm: SHACL FAIL
pass_1100mm: SHACL PASS
missing_width: SHACL FAIL
Missing width without minCount: SHACL PASS
All 3 SHACL comparison checks passed.
```

The SHACL runner converts the simplified JSON scenarios into RDF data graphs and evaluates them using pySHACL.

It also verifies the actual SHACL constraint components reported in the validation results graph, rather than checking only the overall conformance Boolean.

## Comparison Results

Verified locally on **2026-12-24**.

| Scenario | RUML status | Shared ODOS status | SHACL with `sh:minCount 1` |
|---|---|---|---|
| 900 mm | `NON_COMPLIANT` | `fail` | FAIL |
| 1100 mm | `COMPLIANT` | `pass` | PASS |
| Missing width | `UNKNOWN` | `needs_data` | FAIL |

### SHACL Violation Reasons

| Scenario | Expected SHACL constraint component |
|---|---|
| 900 mm | `sh:MinInclusiveConstraintComponent` |
| 1100 mm | No violations |
| Missing width with `sh:minCount 1` | `sh:MinCountConstraintComponent` |
| Missing width without `sh:minCount 1` | No violations |

The runner checks these results against the actual SHACL validation report graph.

## Missing-Data Handling

The missing-width scenario demonstrates an important semantic difference.

### RUML

When the stair width is absent, RUML reports:

```text
UNKNOWN
needs_data
```

The validation cannot establish whether the width requirement is satisfied or violated.

### SHACL with `sh:minCount 1`

When the SHACL shape includes:

```turtle
sh:minCount 1 ;
sh:minInclusive "1.00"^^xsd:decimal
```

the missing width produces a `sh:MinCountConstraintComponent` violation.

SHACL reports non-conformance because the shape explicitly requires at least one width value.

### SHACL without `sh:minCount 1`

When the shape contains only:

```turtle
sh:minInclusive "1.00"^^xsd:decimal
```

the missing-width example conforms.

This is because `sh:minInclusive` constrains existing property values; it does not independently require the property to be present.

Therefore, the missing-data behavior depends on how the SHACL shape is modeled.

A SHACL PASS in this case does not prove that the real-world stair width is compliant. It only indicates that the RDF graph conforms to the selected shape.

## Automated Regression Tests

The comparison includes automated regression tests in:

`backend/tests/validation/shacl/test_ruml_shacl_comparison.py`

These tests verify:

- The committed binding explicitly declares the measurement unit.
- The fictional Rule JSON requirement declares the expected threshold.
- All three SHACL comparison scenarios produce their expected results.
- The missing-width scenario conforms when `sh:minCount` is removed.
- The SHACL runner's assertions check the expected constraint-violation components.

### PowerShell — Windows

Run from the repository root:

```powershell
$env:PYTHONPATH = "$PWD\backend\src"

python -m pytest backend/tests/validation/shacl/test_ruml_shacl_comparison.py -v
```

To run the entire SHACL test directory:

```powershell
python -m pytest backend/tests/validation/shacl/ -q
```

### Bash — Linux/macOS

Run from the repository root:

```bash
export PYTHONPATH="$PWD/backend/src"

python -m pytest backend/tests/validation/shacl/test_ruml_shacl_comparison.py -v
```

To run the entire SHACL test directory:

```bash
python -m pytest backend/tests/validation/shacl/ -q
```

### Verified Test Results — 2026-12-24

| Verification | Result |
|---|---|
| Comparison regression tests | 6 passed |
| Complete SHACL test directory | 13 passed |
| RUML real-engine comparison | 3 scenarios passed |
| SHACL comparison with `sh:minCount` | 3 scenarios passed |
| Additional missing-width case without `sh:minCount` | Passed |
| Git whitespace check | Passed |

The six automated regression cases run the SHACL comparison script and its assertions, along with checks of the binding and rule fixtures.

The real RUML engine comparison requires the locally built Docker image and is verified separately. It is not executed by the six pytest cases.

## Interpretation

Both approaches agree on the two numeric cases:

- A width of 0.90 m violates the minimum requirement.
- A width of 1.10 m satisfies the requirement.

The primary observed difference concerns missing data.

RUML distinguishes an unknown result from confirmed compliance or non-compliance.

SHACL reports conformance against the selected shape, so the outcome depends on whether the shape explicitly requires the width property.

This comparison does not establish that one validation language is generally more correct, complete or accurate.

## Limitations and Future Work

The current comparison is based on a single fictional stair-width requirement.

The RUML runner uses the actual ODOS RUML validation pipeline and real engine, while the SHACL runner manually constructs an RDF data graph and shape and invokes pySHACL directly.

The comparison does not yet cover:

- Multiple real normative documents from different domains.
- Rules extracted through the complete ODOS extraction pipeline.
- Corresponding real-world digital twins.
- Systematic rule coverage and correctness metrics.
- False-positive and false-negative measurements.
- Quantitative performance benchmarking.
- Comprehensive missing-data and edge-case analysis.

Future work should extend the comparison to real normative documents, including MBO-related documents and the biogas plant case study, using corresponding digital twins and rules extracted through the ODOS pipeline.

The extended study should compare correctness, rule coverage, false positives, false negatives, missing-data behavior and performance.

The goal is to identify general, domain-independent validation weaknesses and improvements rather than optimize for individual examples.
