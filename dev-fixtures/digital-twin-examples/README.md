# Issue #119 — Digital twin validation tests

## Scope

Five synthetic building graphs exercise MBO § 6 Abs. 5 using the existing
Issue #36 Rule JSON fixture and Python setback evaluator in
`Deliverables/sprint-05/issue-36-standard-evaluation/`.
The current main branch contains a frontend validation preview, but no
integrated backend digital twin compliance engine. The tests therefore
cover the available prototype; they do not exercise a production validation
API, SHACL engine or RUML runtime.

## Graph structure

Each JSON file contains an `id`, `nodes` and `edges`. A `Building` node
contains shared applicability facts (zone, residential use, building class,
storeys, statutory override). `ExteriorWall` nodes carry measured setback
and the already determined legal measure H, both in metres. A
`hasExteriorWall` edge connects the building to each wall.

This is a test-specific JSON property graph, not an agreed ODOS digital twin
schema or RDF serialization. The test-only adapter follows the edges and
passes each wall's facts and building context to the existing evaluator.
No missing property is filled with a default. No legal formula or verdict
calculation is implemented in the adapter.

## Test cases

For general zoning, the referenced prototype calculates the minimum setback
as max(0.4 × H, 3 m). Fixtures assume no applicable local statutory override.

| Fixture | H (m) | Actual setback (m) | Expected required depth (m) | Expected technical result |
| --- | ---: | ---: | ---: | --- |
| `mbo-above-threshold.json` | 5 | 3.000001 | 3 | PASS — minimum floor |
| `mbo-below-threshold.json` | 10 | 3.999999 | 4 | FAIL — just below threshold |
| `mbo-exact-threshold.json` | 10 | 4 | 4 | PASS — exact boundary |
| `mbo-missing-height.json` | absent | 4.5 | undetermined | No verdict — missing H |
| `mbo-multiple-walls.json` | 10 each | 4.2 / 3.8 | 4 each | Wall 1 PASS, wall 2 FAIL |

Expected results are specified independently in `backend/tests/test_digital_twins.py`.
The tests also validate the rule against the existing Rule JSON schema,
check the graph links, assert that every wall is evaluated, and verify that
the evaluator retains `NEEDS_REVIEW` and the draft rule status for every
result. The prototype uses a 1e-9 m numeric tolerance; the near-boundary
cases use a 1e-6 m offset, outside that tolerance. No final legal compliance
verdict or graph-wide production aggregation is asserted.

## Run the tests

From the repository root, in a configured backend Python 3.12 environment:

```powershell
cd backend
python -m pytest tests/test_digital_twins.py -v
```

The tests are in the existing `backend/tests` directory and will be
collected automatically by the existing pytest CI job. No new dependencies
or CI changes are required. No database or Bedrock call is used by these tests.

To run only these standalone tests without loading the shared backend
conftest (for example in a minimal environment with pytest and jsonschema):

```powershell
python -m pytest --noconftest tests/test_digital_twins.py -v
```

From the repository root, run the existing backend non-slow suite after
activating the normal backend environment:

```powershell
cd backend
python -m pytest -m "not slow"
```

## Integration follow-up

Once the real digital twin data contract and compliance engine are available,
reuse the five scenarios through that interface and replace the test-only
adapter/prototype invocation with production mapping and validation calls.
