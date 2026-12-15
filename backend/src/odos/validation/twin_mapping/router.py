"""HTTP API of the mapping generator (experimental): stateless; nothing is stored on the server.

* `GET  /api/twin-mapping/status`: generator version, semantic model state (off / available / unavailable), assistant
  state, limits;
* `POST /api/twin-mapping/proposals` (multipart): `rules` (Rule JSON 3.0 file) or `rulesJobId` (+ `ruleSet`
  approved | draft), `twin` (TerminusDB documents), optional `twinSchema`, `ruleIds` (comma-separated),
  `entityClasses` (JSON object entity -> [classes], the classes a person chose; facts are proposed on them), `semantic`
  (auto | off) -> `{"mapping": ..., "proposal": ...}`: an `odos-twin-mapping` in which every entry is `proposed`, and the
  candidates with their evidence;
  `sharedClasses` (true: the person declared that classes they chose for several entities realise all of them);
  `assistant` (off, the default | dry-run: estimate the language-model requests, send nothing | on: ask the assistant
  about the facts left open, only where the operator enabled it with ODOS_TWIN_MAPPING_ASSIST=bedrock; see `assist`);
  `alignment` (optional file: an `odos-rule-alignment` document with reviewed ontology anchors, see
  `odos.validation.shared.anchors`; an anchor is verified only when the twin schema is the very ontology file that was
  reviewed, compared by the SHA-256 of its bytes). Without the file, a document's rules (`rulesJobId`) get the alignment
  of the document's reviewed ontology mappings, computed for exactly the rule set used here (none without an ontology).
  Anchors only preselect entity classes; every entry stays proposed until a person confirms it;
  `useJobOntology` (true: the document's stored ontology is the twin schema, when it is a TerminusDB schema; instead of
  `twinSchema`, so the same file is not uploaded twice);
  `acknowledgeExclusions` (the planSha256 of a partial approved export a person confirmed; see `/api/ruml`);
* `POST /api/twin-mapping/review` (JSON): `{"mapping", "proposal", "decisions", "reviewer", "date"?}` -> the reviewed
  mapping, the deterministic checks and the coverage (only confirmed entries are ever read by a validation).

Every refusal is a JSON answer `{"detail", "code", "issues", ...}` with a stable `code` the page explains: the approved
rules cannot be exported (`approved_export_blocked`, with the blocking rules), the same class was chosen for several
entities (`entity_class_conflict`, with the classes and entities and how to resolve it), an invalid input
(`invalid_*`), and, for a defect of the generator itself, `generator_error` (HTTP 500, still with a reason).

The generator never runs a validation; RUML is run separately (`/api/ruml/validations`) with the reviewed mapping."""

from __future__ import annotations

import copy
import json
import hashlib
import logging
from collections.abc import Callable
from functools import partial
from datetime import date as Date
from decimal import Decimal
from typing import Literal, cast

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from odos.rule_json.schemas import describe_schema_error, file_version, rule_set_validator
from odos.validation.ruml.binding import MAX_TWIN_BYTES, MAX_TWIN_OBJECTS, TwinTooLarge, check_twin
from odos.validation.ruml.errors import InvalidBinding
from odos.validation.ruml.service import RuleSet, RumlInputError, acknowledgement, export_identity
from odos.validation.shared.anchors import AnchorContractError, parse_alignment
from odos.validation.twin_mapping import assist, semantic
from odos.validation.twin_mapping.generate import GENERATOR, ClassConflict, generate
from odos.validation.twin_mapping.review import ReviewError, apply_review

MAX_JSON_BYTES = 20_000_000
MAX_REVIEW_BYTES = 60_000_000
JobRules = Callable[[str, Literal["approved", "draft"], str | None], tuple[bytes, str]]
JobAlignment = Callable[[str, dict], tuple[dict | None, str | None]]
"""job id, the exact rule set used -> (the `odos-rule-alignment` of the job's reviewed ontology mappings, or None with
the reason: no ontology, no document id, an unreadable mapping state)"""
JobOntology = Callable[[str], tuple[bytes, str]]
"""job id -> (the stored ontology file's bytes, its name) when it is a TerminusDB schema; raises RumlInputError"""
log = logging.getLogger(__name__)


class MappingInputError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 422, issues: list[dict] | None = None,
                 extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.issues, self.extra = code, message, status, issues or [], extra or {}


def _error(exc: MappingInputError) -> JSONResponse:
    return JSONResponse({"detail": exc.message, "code": exc.code, "issues": exc.issues, **exc.extra}, status_code=exc.status,
                        headers={"X-ODOS-Error": exc.code})


def _conflict(exc: ClassConflict) -> MappingInputError:
    return MappingInputError(
        "entity_class_conflict",
        "The same twin class was chosen for several entities. A class is mapped to one entity unless you state that its "
        "objects realise all of them (a lift object that also records its car): withdraw one choice, or confirm the "
        "share.", issues=[{"severity": "error", "where": f"class {c['class']}",
                           "message": f"chosen for {' and '.join(c['entities'])}"} for c in exc.conflicts],
        extra={"conflicts": exc.conflicts})


def _json(data: bytes, what: str, *, decimals: bool = False, limit: int = MAX_JSON_BYTES) -> object:
    if len(data) > limit:
        raise MappingInputError(f"invalid_{what}", f"The {what} file has {len(data)} bytes, more than the limit of {limit}.", status=413)
    try:
        return json.loads(data.decode("utf-8"), parse_float=Decimal if decimals else float)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MappingInputError(f"invalid_{what}", f"The {what} file is not valid UTF-8 JSON: {exc}.") from exc


async def _read(upload: UploadFile, what: str, limit: int) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise MappingInputError(f"invalid_{what}", f"The {what} file is larger than the limit of {limit} bytes.", status=413)
    return data


def _ruleset(data: bytes) -> dict:
    ruleset = _json(data, "rules")
    if not isinstance(ruleset, dict) or file_version(ruleset) != "3.0":
        raise MappingInputError("invalid_rules", "The rule source is not a Rule JSON 3.0 rule set (schemaVersion \"3.0\").")
    errors = sorted(rule_set_validator().iter_errors(ruleset), key=lambda e: list(e.absolute_path))
    if errors:
        raise MappingInputError("invalid_rules", f"The rule set does not match the Rule JSON 3.0 schema ({len(errors)} problems).",
                                issues=[{"severity": "error", "where": "/" + "/".join(map(str, e.absolute_path)),
                                         "message": describe_schema_error(e)} for e in errors[:10]])
    if not ruleset.get("rules"):
        raise MappingInputError("no_rules", "The rule set has no rules, so no data is needed.")
    return ruleset


def _semantic(choice: str | None):
    """(Similarity or None, model description, note). `auto`: the configured model, or the recommended one when none is
    configured, if it is available; else lexical and structural evidence only (stated in the note); `off`: never a
    model."""
    if choice not in (None, "", "auto", "off"):
        raise MappingInputError("invalid_request", "semantic must be \"auto\" (the default) or \"off\".")
    if choice == "off":
        return None, None, "semantic matching switched off for this request"
    key, directory = semantic.configured()
    if key is None:
        return None, None, "semantic matching is switched off: lexical, type, unit and structural evidence only"
    try:
        return semantic.Similarity(semantic.load(key, directory)), semantic.MODELS[key].as_json(), None
    except semantic.ModelUnavailable as exc:
        what = "the recommended semantic model is not installed" if semantic.is_default() else "the semantic model is unavailable"
        return None, None, f"{what} ({exc}); lexical, type, unit and structural evidence only"


def _input_error(exc: RumlInputError) -> MappingInputError:
    return MappingInputError(exc.code, exc.message, status=exc.status, issues=exc.issues, extra=exc.extra)


def _schema(data: bytes) -> list[dict]:
    docs = _json(data, "schema")
    if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
        raise MappingInputError("invalid_schema", "A TerminusDB schema must be a JSON array of schema documents.")
    return docs


def create_router(job_rules: JobRules, job_alignment: JobAlignment | None = None, job_ontology: JobOntology | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/twin-mapping", tags=["twin mapping (experimental)"])

    @router.get("/status")
    def status() -> dict:
        return {"generator": GENERATOR, "semantic": semantic.state(), "assistant": assist.state(),
                "models": [m.as_json() for m in semantic.MODELS.values()],
                "limits": {"jsonBytes": MAX_JSON_BYTES, "twinBytes": MAX_TWIN_BYTES, "twinObjects": MAX_TWIN_OBJECTS}}

    @router.post("/proposals")
    async def proposals(rules: UploadFile | None = File(default=None), rulesJobId: str | None = Form(default=None),  # noqa: N803
                        ruleSet: str | None = Form(default=None), twin: UploadFile | None = File(default=None),  # noqa: N803
                        twinSchema: UploadFile | None = File(default=None), ruleIds: str | None = Form(default=None),  # noqa: N803
                        entityClasses: str | None = Form(default=None), semantic_choice: str | None = Form(default=None, alias="semantic"),  # noqa: N803
                        sharedClasses: str | None = Form(default=None), assistant: str | None = Form(default=None),  # noqa: N803
                        alignment: UploadFile | None = File(default=None), useJobOntology: str | None = Form(default=None),  # noqa: N803
                        acknowledgeExclusions: str | None = Form(default=None)):  # noqa: N803
        try:
            if (rules is None) == (not rulesJobId):
                raise MappingInputError("invalid_request", "Give the rules either as a document's rules (rulesJobId) or as a "
                                        "Rule JSON 3.0 file (rules), not both.")
            if ruleSet not in (None, "approved", "draft") or (rules is not None and ruleSet is not None):
                raise MappingInputError("invalid_request", "ruleSet (approved | draft) applies to a document's rules only.")
            if twin is None:
                raise MappingInputError("missing_twin", "Choose a digital twin (TerminusDB documents as JSON).")
            if useJobOntology not in (None, "", "true", "false"):
                raise MappingInputError("invalid_request", "useJobOntology must be \"true\" or \"false\".")
            use_job_ontology = useJobOntology == "true"
            if use_job_ontology and (twinSchema is not None or not rulesJobId or job_ontology is None):
                raise MappingInputError("invalid_request", "useJobOntology uses a document's own ontology as the twin schema: it "
                                        "needs the document's rules (rulesJobId) and replaces a twinSchema file.")
            try:
                acknowledged = acknowledgement(acknowledgeExclusions, rulesJobId, ruleSet)
                if rulesJobId:  # e.g. approved_export_partial / _blocked: the rules that block it are the issues
                    rules_bytes, _ = job_rules(rulesJobId, "draft" if ruleSet == "draft" else "approved", acknowledged)
            except RumlInputError as exc:
                raise _input_error(exc) from exc
            if not rulesJobId:
                assert rules is not None
                rules_bytes = await _read(rules, "rules", MAX_JSON_BYTES)
            ruleset = _ruleset(rules_bytes)
            try:
                objects = check_twin(_json(await _read(twin, "twin", MAX_TWIN_BYTES), "twin", decimals=True, limit=MAX_TWIN_BYTES))
            except TwinTooLarge as exc:
                raise MappingInputError("invalid_twin", f"The {exc}.", status=413) from exc
            except ValueError as exc:
                raise MappingInputError("invalid_twin", f"The digital twin cannot be used: {exc}.") from exc
            schema_docs = None
            schema_sha256 = None
            schema_source = "inferred"
            if use_job_ontology:
                assert job_ontology is not None and rulesJobId
                try:
                    schema_bytes, _ = job_ontology(rulesJobId)
                except RumlInputError as exc:
                    raise _input_error(exc) from exc
                schema_source = "document-ontology"
            elif twinSchema is not None:
                schema_bytes = await _read(twinSchema, "schema", MAX_JSON_BYTES)
                schema_source = "upload"
            if schema_source != "inferred":
                schema_sha256 = hashlib.sha256(schema_bytes).hexdigest()  # compared with the reviewed ontology file's
                schema_docs = _schema(schema_bytes)
            ids = [r.strip() for r in (ruleIds or "").split(",") if r.strip()] or None
            if ids:
                known = {r.get("id") for r in ruleset["rules"]}
                if unknown := [r for r in ids if r not in known]:
                    raise MappingInputError("invalid_request", f"The rule set has no rule {', '.join(unknown[:5])}.")
            classes = None
            if entityClasses:
                classes = _json(entityClasses.encode(), "entityClasses")
                if not isinstance(classes, dict) or not all(isinstance(v, list) and v and all(isinstance(c, str) for c in v)
                                                            for v in classes.values()):
                    raise MappingInputError("invalid_request", "entityClasses must map entity names to lists of twin classes.")
            anchors, anchor_source, anchor_note = None, None, None
            if alignment is not None:  # an explicit file wins
                anchors, anchor_source = _json(await _read(alignment, "alignment", MAX_JSON_BYTES), "alignment"), "upload"
            elif rulesJobId and job_alignment is not None:
                # computed now from the very rule set the generator reads, so it can never belong to other rules
                anchors, anchor_note = job_alignment(rulesJobId, copy.deepcopy(ruleset))
                anchor_source = "document" if anchors is not None else None
            if anchors is not None:
                try:
                    parse_alignment(anchors)
                except AnchorContractError as exc:
                    raise MappingInputError("invalid_alignment", f"The alignment cannot be used: {exc}.") from exc
            if sharedClasses not in (None, "", "true", "false"):
                raise MappingInputError("invalid_request", "sharedClasses must be \"true\" or \"false\".")
            try:
                helper = assist.configured(assistant or "off")
            except assist.AssistUnavailable as exc:
                raise MappingInputError("assistant_unavailable", str(exc)) from exc
            sim, model, note = _semantic(semantic_choice)
            try:
                run = partial(generate, ruleset, objects, schema_docs, rule_ids=ids,
                              similarity=sim, semantic_model=model, entity_classes=cast("dict[str, list[str]] | None", classes),
                              shared_classes=sharedClasses == "true", assistant=helper,
                              alignment=cast("dict | None", anchors), schema_sha256=schema_sha256)
                # model requests wait on the network: off the event loop
                mapping, proposal = await run_in_threadpool(run) if helper is not None and helper.model.sends else run()
            except ClassConflict as exc:
                raise _conflict(exc) from exc
            except InvalidBinding as exc:  # the generator's own output broke the mapping contract: a defect, explained
                log.exception("twin-mapping generator produced an invalid mapping")
                raise MappingInputError("generator_error", f"The generated mapping breaks the mapping contract ({exc}). "
                                        "This is a defect of the generator; nothing was proposed.", status=500) from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise MappingInputError("invalid_schema" if schema_docs is not None else "invalid_twin",
                                        f"No proposals could be made from these inputs: {exc}") from exc
            proposal["configuration"]["semanticNote"] = note
            if proposal["configuration"].get("anchors"):
                proposal["configuration"]["anchors"]["source"] = anchor_source
            if anchor_note:
                proposal["checks"].append({"severity": "info", "where": "anchors", "message": anchor_note})
            chosen: RuleSet = "upload" if rules is not None else ("draft" if ruleSet == "draft" else "approved")
            proposal["inputs"]["ruleSource"] = {"jobId": rulesJobId, "ruleSet": chosen, **export_identity(ruleset, chosen)}
            proposal["inputs"]["schemaSource"] = schema_source
            return {"mapping": mapping, "proposal": proposal}
        except MappingInputError as exc:
            return _error(exc)

    @router.post("/review")
    async def review(request: Request):
        try:
            body = _json(await request.body(), "review", limit=MAX_REVIEW_BYTES)
            if not isinstance(body, dict) or not isinstance(body.get("mapping"), dict) or not isinstance(body.get("proposal"), dict) \
                    or not isinstance(body.get("decisions"), list):
                raise MappingInputError("invalid_request", "Send {\"mapping\", \"proposal\", \"decisions\", \"reviewer\"}.")
            day = body.get("date") or Date.today().isoformat()
            try:
                result = apply_review(body["mapping"], body["proposal"], body["decisions"], reviewer=str(body.get("reviewer") or ""),
                                      date=day, scope=body.get("scope"))
            except ReviewError as exc:
                raise MappingInputError("invalid_review", str(exc)) from exc
            except (InvalidBinding, ValueError, KeyError, TypeError) as exc:
                raise MappingInputError("invalid_mapping", f"The reviewed mapping is not valid: {exc}") from exc
            return result.as_json()
        except MappingInputError as exc:
            return _error(exc)

    return router
