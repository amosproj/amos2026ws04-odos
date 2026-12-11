"""RUML validation engine (Issue #145): Rule JSON 3.0 -> RUML, evaluated by the external third-party engine (`ruml-parser`
0.3.0 behind a JSON-lines CLI) and mapped into the shared validation report. Optional and experimental; independent of SHACL.

Modules: `convert` (rule -> RUML document), `expressions` (guarded JSONata leaves and their safety check), `numeric`
(exact-or-refuse scaled integers), `mapping` (the external twin mapping `odos-twin-mapping`: validation, ontology check,
compilation), `binding` (twin objects -> datapoint inputs; the one twin check), `engine` (CLI adapter with build provenance),
`report` (statuses assembled from the engine's node results in the Rule JSON 3.0 exception order, evidence records, findings),
`pipeline` (one rule against one twin, offline), `gaps` (the Data Gap Report), `service` (input checks, asynchronous runs, per-rule outcomes, the inconclusive
conclusion) and `router` (the `/api/ruml` endpoints, included by `odos.api`; the package never imports `odos.api`)."""
