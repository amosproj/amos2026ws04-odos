# RUML vs SHACL — Reproducible Stair-Width Comparison

## Purpose

This is a fictional, controlled comparison of a Rule JSON 3.0
requirement evaluated using RUML and SHACL.

Requirement: a stair flight must have a usable width >= 1.00 m.

The 1.00 m threshold is fictional and is not presented as
a legally authoritative MBO requirement.

## Test data

All scenarios use the same simplified StairFlight JSON object,
adapted from the ODOS fictional school-building twin.

| Scenario | Width |
| --- | --- |
| fail_900mm.json | 0.90 m |
| pass_1100mm.json | 1.10 m |
| missing_width.json | Property absent |

The original school-building fixture was not modified.

## Reproduce RUML

Run from the repository root with Docker Desktop running:

```powershell
docker run --rm `
  --entrypoint python `
  -v "${PWD}/dev-fixtures/ruml-shacl-comparison:/comparison:ro" `
  odos-backend-ruml:local-only `
  /comparison/run_ruml_comparison.py
```

The RUML-enabled Docker image is local-only and must not be published.

## Reproduce SHACL

Using the backend Python environment, run from the repository root:

```powershell
python dev-fixtures/ruml-shacl-comparison/run_shacl_comparison.py
```

## Verified results — 2026-12-20

| Scenario | RUML status | Shared ODOS status | SHACL |
| --- | --- | --- | --- |
| 900 mm | NON_COMPLIANT | fail | Non-conformant |
| 1100 mm | COMPLIANT | pass | Conformant |
| Missing width | UNKNOWN | needs_data | Non-conformant (minCount) |

Additional existing test evidence:

- RUML conversion tests: 139 passed, 20 skipped
  (the skipped tests required the engine in that Windows run).
- RUML real-engine integration via Docker: 9 passed.
- SHACL validation test file: 7 passed.

## Interpretation and limitations

Both implementations agree on the compliant and non-compliant
numeric examples.

For absent width data, RUML reports UNKNOWN / needs_data.
The selected SHACL shape explicitly requires a width using
sh:minCount 1, so it reports a constraint violation.

This is a difference between the selected representations and
reporting semantics, not proof that one language is generally
more correct or accurate.

The RUML runner uses Rule JSON conversion, a confirmed binding
and the real RUML engine. The SHACL runner manually constructs
the RDF data graph and shape and calls pySHACL directly.

This is not a full ODOS end-to-end benchmark, legal compliance
assessment, performance benchmark or production accuracy study.
