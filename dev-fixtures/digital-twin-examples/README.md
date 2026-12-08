# Issue #119 — Digital twin validation tests

## Scope

Five synthetic RDF building graphs exercise MBO § 6 Abs. 5 using the existing
Issue #36 Rule JSON fixture and Python setback evaluator in
`Deliverables/sprint-05/issue-36-standard-evaluation/`.
The current main branch contains a frontend validation preview, but no
integrated backend digital twin compliance engine. The tests therefore
cover the available prototype; they do not exercise a production validation
API, SHACL engine or RUML runtime.

## Graph structure

Each `.rdf` file is an RDF/XML serialization of a graph. The
`DigitalTwin` resource connects to a `Building` via `hasBuilding`.
The building contains shared applicability facts (zone, residential use,
building class, storeys, statutory override). Each `ExteriorWall` carries
measured setback and the already determined legal measure H, both in metres.
A `hasExteriorWall` relation connects the building to each wall.
Building and wall resource IRIs are scoped to their digital twin.

The example namespace `https://example.org/odos/` defines a test vocabulary,
not an agreed production ODOS ontology. RDFLib parses the RDF/XML into triples.
The test-only adapter follows the relationships and maps typed literals to
the fact dictionary expected by the unchanged Issue #36 Python evaluator.
No missing property is filled with a default. No legal formula or verdict
calculation is implemented in the adapter.

The legal rule remains in Rule JSON; only the digital twin data has been
converted to RDF.

```mermaid
flowchart LR
    A[RDF digital twin] --> B[RDFLib graph]
    B --> C[Fact mapping]
    C --> D[Issue 36 evaluator]
    E[Rule JSON] --> D
    D --> F[pytest assertions]
```

## Test cases

For general zoning, the referenced prototype calculates the minimum setback
as max(0.4 × H, 3 m). Fixtures assume no applicable local statutory override.

| Fixture | H (m) | Actual setback (m) | Expected required depth (m) | Expected technical result |
| --- | ---: | ---: | ---: | --- |
| `mbo-above-threshold.rdf` | 5 | 3.000001 | 3 | PASS — minimum floor |
| `mbo-below-threshold.rdf` | 10 | 3.999999 | 4 | FAIL — just below threshold |
| `mbo-exact-threshold.rdf` | 10 | 4 | 4 | PASS — exact boundary |
| `mbo-missing-height.rdf` | absent | 4.5 | undetermined | No verdict — missing H |
| `mbo-multiple-walls.rdf` | 10 each | 4.2 / 3.8 | 4 each | Wall 1 PASS, wall 2 FAIL |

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
python -m pip install -e ".[dev]"
python -m pytest tests/test_digital_twins.py -v
```

The tests are in the existing `backend/tests` directory and will be
collected automatically by the existing pytest CI job. RDFLib is added to the dev dependencies in `backend/pyproject.toml`,
and RDFLib and its pyparsing dependency are pinned in
`backend/requirements.lock` for the existing CI installation.
No CI workflow changes are required. No database or Bedrock call is used by these tests.

To run only these standalone tests without loading the shared backend
conftest (for example in a minimal environment with pytest, jsonschema and rdflib):

```powershell
cd backend
python -m pip install pytest jsonschema rdflib
python -m pytest --noconftest tests/test_digital_twins.py -v
```

From the repository root, run the existing backend non-slow suite after
activating the normal backend environment:

```powershell
cd backend
python -m pytest -m "not slow"
```

## Replace the previous Issue #119 files

Copy the archive's files into the repository root, preserving directories.
Remove the five old `mbo-*.json` digital twin fixtures (not the Issue #36
Rule JSON fixture). If the branch has changed since the 2 December 2026 main
snapshot, merge only the new RDFLib dependency entries from the included
pyproject and lock file rather than overwriting unrelated dependency changes.

## Verification

All five tests passed against the 2 December 2026 main snapshot using Python
3.12 and RDFLib 7.6.0 with `--noconftest`. The full backend CI suite was not run.

## Integration follow-up

Once the real digital twin data contract and compliance engine are available,
reuse the five scenarios through that interface and replace the test-only
adapter/prototype invocation with production mapping and validation calls.
