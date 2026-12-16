"""The RUML validation API (Issue #145, phase 5): `/api/ruml/*`. OPTIONAL, EXPERIMENTAL; independent of SHACL.

* `GET  /api/ruml/status`                    -- the engine: disabled (standard ODOS), unavailable (configured but unusable) or
                                                available, with its verified build provenance; the converter version; limits.
* `POST /api/ruml/check`                     -- check rules, twin and mapping (multipart, as below) without the engine: the
                                                inputs' summary, the withheld (unconfirmed) mapping entries, mapping issues.
* `POST /api/ruml/validations`               -- start a run (multipart; 202 with the run). The rules are a document's
                                                (`rulesJobId`) or an uploaded Rule JSON 3.0 file (`rules`). A document's rules
                                                are its approved rules (`ruleSet` "approved", the default: the rule review's
                                                approved export, accepted edits included, rejected and pending rules left out)
                                                or, only when asked for with `ruleSet=draft` (experimental), its unreviewed
                                                extraction; a failing approved export is an error, never a fallback to drafts.
                                                A partial approved export (some accepted rules cannot be exported) is used
                                                only with `acknowledgeExclusions` = the `planSha256` a person confirmed (422
                                                `approved_export_partial` with the `exportPlan` otherwise; 409
                                                `export_plan_changed` when the confirmed plan is no longer the current one).
                                                `twin` (TerminusDB documents, a JSON array), `mapping` (odos-twin-mapping),
                                                optional `twinSchema` (TerminusDB schema documents: the mapping is checked against
                                                it), `ruleIds` (comma-separated subset), `clock` (reference time).
* `GET  /api/ruml/validations`               -- the runs this process keeps, newest first.
* `GET  /api/ruml/validations/{id}`          -- one run: status (queued/running/completed/failed), progress, error.
* `GET  /api/ruml/validations/{id}/result`   -- a completed run's report, every RUML record and the per-rule outcomes.

Errors answer `{"detail", "code", "issues"}` with the code also in `X-ODOS-Error` (as the other ODOS endpoints do).
`create_router(job_rules)` takes the application's way to read a job's rules (approved or draft), so this module needs
nothing of `odos.api` and the API needs nothing of RUML beyond including the router."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from odos.validation.ruml.binding import MAX_TWIN_BYTES, MAX_TWIN_OBJECTS
from odos.validation.ruml.convert import CONVERTER_VERSION
from odos.validation.ruml.service import (MAX_JSON_BYTES, RuleSet, RumlInputError, RumlRun, RumlRunner, RumlRunResult, RunInputs,
                                          acknowledgement, parse_clock, prepare, summarize)

JobRules = Callable[[str, Literal["approved", "draft"], str | None], tuple[bytes, str]]
"""job id, which rules, the confirmed planSha256 of a partial approved export (or None) -> (a Rule JSON 3.0 rule set as
bytes, display name); raises HTTPException or RumlInputError"""


def ids_of(rule_ids: str | None) -> list[str] | None:
    return [r.strip() for r in (rule_ids or "").split(",") if r.strip()] or None


async def _read(upload: UploadFile, what: str, limit: int) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise RumlInputError(f"invalid_{what}", f"The {what} file is larger than the limit of {limit} bytes.", status=413)
    return data


def _error(exc: RumlInputError) -> JSONResponse:
    return JSONResponse({"detail": exc.message, "code": exc.code, "issues": exc.issues, **exc.extra}, status_code=exc.status,
                        headers={"X-ODOS-Error": exc.code})


SaveInputs = Callable[[str, dict[str, tuple[bytes, str] | None]], dict[str, str]]
"""job id, {"twin" | "mapping" | "schema": (bytes, file name) or None} -> the SHA-256 of each saved file: makes these the
document's current validation inputs"""
SaveRun = Callable[[str, RumlRunResult, dict], None]
"""job id, the completed result, its fingerprint (what it was made from) -> None: keeps the result with the document"""


def create_router(job_rules: JobRules, runner: RumlRunner | None = None,
                  review_decisions: Callable[[str], dict[str, str] | None] | None = None,
                  save_inputs: SaveInputs | None = None, save_run: SaveRun | None = None) -> APIRouter:
    """`review_decisions(job_id)`: Rule Review's decision per rule of a document (read only), shown with draft rules.
    `save_inputs` / `save_run`: when given, a run of a document's rules (`rulesJobId`) is saved with that document: its
    input files when it starts, its result when it completes (see `odos.validation.workspace`)."""
    router = APIRouter(prefix="/api/ruml", tags=["ruml (experimental)"])
    router.runner = runner or RumlRunner()  # type: ignore[attr-defined]
    run_state: RumlRunner = router.runner  # type: ignore[attr-defined]

    async def _prepare(rules: UploadFile | None, rules_job_id: str | None, rule_set: str | None, twin: UploadFile | None,
                       mapping: UploadFile | None, schema: UploadFile | None, rule_ids: str | None, acknowledge: str | None):
        if (rules is None) == (not rules_job_id):
            raise RumlInputError("invalid_request", "Give the rules either as a document's rules (rulesJobId) or as a "
                                 "Rule JSON 3.0 file (rules), not both.")
        if rule_set not in (None, "approved", "draft"):
            raise RumlInputError("invalid_request", "ruleSet must be \"approved\" (the default) or \"draft\" (experimental).")
        if rules is not None and rule_set is not None:
            raise RumlInputError("invalid_request", "ruleSet applies to a document's rules (rulesJobId), not to an uploaded file.")
        acknowledged = acknowledgement(acknowledge, rules_job_id, rule_set)
        if twin is None:
            raise RumlInputError("missing_twin", "Choose a digital twin (TerminusDB documents as JSON).")
        if mapping is None:
            raise RumlInputError("missing_mapping", "RUML needs an explicit external twin mapping (odos-twin-mapping); "
                                 "none was given. Mappings are never guessed.")
        chosen: RuleSet
        if rules_job_id:
            chosen = "draft" if rule_set == "draft" else "approved"
            rules_bytes, rules_name = job_rules(rules_job_id, chosen, acknowledged)
        else:
            assert rules is not None
            chosen, rules_bytes, rules_name = "upload", await _read(rules, "rules", MAX_JSON_BYTES), rules.filename or "rules.json"
        ids = [r.strip() for r in (rule_ids or "").split(",") if r.strip()] or None
        decisions = review_decisions(rules_job_id) if rules_job_id and chosen == "draft" and review_decisions else None
        files: dict[str, tuple[bytes, str] | None] = {"twin": (await _read(twin, "twin", MAX_TWIN_BYTES), twin.filename or "twin.json"),
                 "mapping": (await _read(mapping, "mapping", MAX_JSON_BYTES), mapping.filename or "mapping.json"),
                 "schema": (await _read(schema, "schema", MAX_JSON_BYTES), schema.filename or "schema.json") if schema else None}
        twin_file, mapping_file, schema_file = files["twin"], files["mapping"], files["schema"]
        assert twin_file is not None and mapping_file is not None
        prepared = prepare(rules=rules_bytes, rules_name=rules_name, rule_set=chosen, job_id=rules_job_id, review_decisions=decisions,
                           twin=twin_file[0], twin_name=twin_file[1], mapping=mapping_file[0], mapping_name=mapping_file[1],
                           schema=schema_file[0] if schema_file else None,
                           schema_name=schema_file[1] if schema_file else None, rule_ids=ids)
        return prepared, files, acknowledged

    @router.get("/status")
    def status() -> dict:
        state = run_state.state()
        return {"experimental": True, "engine": state.model_dump(), "converterVersion": CONVERTER_VERSION,
                "inputs": {"rules": "Rule JSON 3.0: a document's approved rules (default), its draft rules (experimental) or a file",
                           "twin": "TerminusDB documents (JSON array)", "mapping": "odos-twin-mapping 0.1",
                           "schema": "TerminusDB schema documents (optional)"},
                "limits": {"jsonBytes": MAX_JSON_BYTES, "twinBytes": MAX_TWIN_BYTES, "twinObjects": MAX_TWIN_OBJECTS}}

    @router.post("/check", response_model=RunInputs, response_model_by_alias=True)
    async def check(rules: UploadFile | None = File(default=None), rulesJobId: str | None = Form(default=None),  # noqa: N803
                    ruleSet: str | None = Form(default=None),  # noqa: N803
                    twin: UploadFile | None = File(default=None), mapping: UploadFile | None = File(default=None),
                    twinSchema: UploadFile | None = File(default=None), ruleIds: str | None = Form(default=None),  # noqa: N803
                    acknowledgeExclusions: str | None = Form(default=None)):  # noqa: N803
        try:
            return summarize((await _prepare(rules, rulesJobId, ruleSet, twin, mapping, twinSchema, ruleIds, acknowledgeExclusions))[0])
        except RumlInputError as exc:
            return _error(exc)

    @router.post("/validations", status_code=202, response_model=RumlRun, response_model_by_alias=True)
    async def start(rules: UploadFile | None = File(default=None), rulesJobId: str | None = Form(default=None),  # noqa: N803
                    ruleSet: str | None = Form(default=None),  # noqa: N803
                    twin: UploadFile | None = File(default=None), mapping: UploadFile | None = File(default=None),
                    twinSchema: UploadFile | None = File(default=None), ruleIds: str | None = Form(default=None),  # noqa: N803
                    clock: str | None = Form(default=None), acknowledgeExclusions: str | None = Form(default=None)):  # noqa: N803
        try:
            run_state.require_engine()  # before reading the files: nothing can run without it
            reference = parse_clock(clock)
            prepared, files, acknowledged = await _prepare(rules, rulesJobId, ruleSet, twin, mapping, twinSchema, ruleIds,
                                                           acknowledgeExclusions)
            on_finish = None
            if rulesJobId and save_inputs is not None and save_run is not None:
                job_id = rulesJobId
                digests = save_inputs(job_id, files)  # the run's inputs become the document's current ones
                fingerprint = {"ruleSet": prepared.rule_set, "acknowledged": acknowledged, "ruleIds": ids_of(ruleIds),
                               "rules": prepared.rule_source.sha256, "twin": digests["twin"], "mapping": digests["mapping"],
                               "schema": digests.get("schema"), "converter": CONVERTER_VERSION}

                def on_finish(result: RumlRunResult) -> None:
                    save_run(job_id, result, {**fingerprint, "engine": result.run.engine.binarySha256 if result.run.engine else None})
            return run_state.submit(prepared, reference, on_finish)
        except RumlInputError as exc:
            return _error(exc)

    @router.get("/validations", response_model=list[RumlRun], response_model_by_alias=True)
    def runs() -> list[RumlRun]:
        return run_state.list()

    def _run(run_id: str) -> RumlRun:
        run = run_state.get(run_id)
        if run is None:
            raise HTTPException(404, "No such RUML validation in this process (runs are kept in memory; a run of a document's rules "
                                "is also saved with the document: GET /api/jobs/{job_id}/validation-workspace).")
        return run

    @router.get("/validations/{run_id}", response_model=RumlRun, response_model_by_alias=True)
    def get_run(run_id: str) -> RumlRun:
        return _run(run_id)

    @router.get("/validations/{run_id}/result", response_model=RumlRunResult, response_model_by_alias=True)
    def get_result(run_id: str):
        run = _run(run_id)
        result = run_state.result(run_id)
        if result is None:
            code = "run_failed" if run.status == "failed" else "run_not_finished"
            message = (f"The RUML validation failed: {run.error['message']}" if run.status == "failed" and run.error
                       else "The RUML validation has not finished yet.")
            return JSONResponse({"detail": message, "code": code, "issues": []}, status_code=409, headers={"X-ODOS-Error": code})
        return result

    return router
