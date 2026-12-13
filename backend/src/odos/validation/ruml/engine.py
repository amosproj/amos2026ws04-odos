"""Adapter to the external RUML engine: the unmodified third-party `ruml-parser` 0.3.0 behind a small Rust CLI wrapper
that speaks JSON lines (Issue #145; protocol and wrapper documented in Documentation/ruml-validation.md §2.5).

    request  (one line each): {"op": "evaluate", "caseId", "evaluationId", "mode": "complete", "ruml": {...}, "inputs": {...}}
    response (same order):    {"caseId", "op", "valid", "issues", "status", "result", "inputIssues", "error"}
    command:                  <binary> --clock <RFC 3339 instant>

The mode is always `complete` (condition C1: `optimized` stops at the first undefined child and disagreed with the
Rule JSON oracle), the clock and the evaluation ids are fixed by the caller, so a result is a pure function of the
document and the inputs. The binary is configured by path (`ODOS_RUML_CLI`). Its source is `backend/ruml-cli/`; the
optional Docker target `backend-ruml` (backend/Dockerfile) builds it and installs it with its build provenance.

Build provenance (`<binary>.provenance.json` or `$ODOS_RUML_PROVENANCE`, schema `odos-ruml-engine-provenance/1`, written
by `ruml-cli/build-provenance.sh`): before every batch the binary's SHA-256 is compared with the recorded one.
* a provenance file that is malformed, or that does not describe the configured binary: EngineUnavailable;
* no provenance file: the results say `unverified` (local development, e.g. a docker launcher script), unless
  `ODOS_RUML_REQUIRE_PROVENANCE=1` (set in the `backend-ruml` image and in CI), which makes it EngineUnavailable.

Every failure is an exception (EngineUnavailable, EngineTimeout, EngineProtocolError, DocumentRejected): an engine that
is missing, slow or answers something malformed never yields a status."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from odos.validation.ruml.errors import EngineProtocolError, EngineTimeout, EngineUnavailable

ENV_BINARY = "ODOS_RUML_CLI"
ENV_TIMEOUT = "ODOS_RUML_CLI_TIMEOUT"
ENV_PROVENANCE = "ODOS_RUML_PROVENANCE"
ENV_REQUIRE_PROVENANCE = "ODOS_RUML_REQUIRE_PROVENANCE"
PROVENANCE_SCHEMA = "odos-ruml-engine-provenance/1"
DEFAULT_TIMEOUT_S = 60.0
DEFAULT_CLOCK = "1970-01-01T00:00:00Z"
MODE = "complete"
STATUSES = ("true", "false", "undefined")
NODE_STATUSES = ("true", "false", "undefined", "ignored")


@dataclass(frozen=True)
class EngineRequest:
    case_id: str
    evaluation_id: str
    document: dict
    inputs: dict


@dataclass
class EngineResponse:
    case_id: str
    valid: bool
    issues: list[dict]
    status: str | None
    result: dict | None
    input_issues: list[dict]
    raw: str
    node_statuses: dict[str, str] = field(default_factory=dict)
    node_reasons: dict[str, str | None] = field(default_factory=dict)

    @property
    def raw_sha256(self) -> str:
        return hashlib.sha256(self.raw.encode()).hexdigest()


class RumlEngine(Protocol):
    def evaluate(self, requests: list[EngineRequest]) -> list[EngineResponse]: ...

    def describe(self) -> dict: ...


class RumlCliEngine:
    """Runs the CLI once per batch. `binary` defaults to $ODOS_RUML_CLI, `timeout_s` to $ODOS_RUML_CLI_TIMEOUT or 60 s."""

    # it answers explain requests (explain.py): the value of a non-boolean leaf is reported in the node's reason
    supports_explain = True

    def __init__(self, binary: str | os.PathLike | None = None, *, timeout_s: float | None = None, clock: str = DEFAULT_CLOCK,
                 provenance: str | os.PathLike | None = None, require_provenance: bool | None = None):
        configured = binary if binary is not None else os.environ.get(ENV_BINARY)
        self.binary = Path(configured) if configured else None
        declared = provenance if provenance is not None else os.environ.get(ENV_PROVENANCE)
        self.provenance_path = Path(declared) if declared else (self.binary.with_name(self.binary.name + ".provenance.json")
                                                                if self.binary else None)
        self.require_provenance = (os.environ.get(ENV_REQUIRE_PROVENANCE, "") == "1") if require_provenance is None \
            else require_provenance
        self._provenance_cache: tuple[tuple, dict] | None = None
        if timeout_s is None:
            env_timeout = os.environ.get(ENV_TIMEOUT)
            try:
                timeout_s = float(env_timeout) if env_timeout else DEFAULT_TIMEOUT_S
            except ValueError as exc:
                raise EngineUnavailable(f"{ENV_TIMEOUT}={env_timeout!r} is not a number") from exc
        if timeout_s <= 0:
            raise EngineUnavailable("the engine timeout must be positive")
        self.timeout_s = timeout_s
        self.clock = clock

    def check_available(self) -> Path:
        if self.binary is None:
            raise EngineUnavailable(f"no RUML engine configured: set {ENV_BINARY} to the path of the ruml-cli executable")
        if not self.binary.is_file():
            raise EngineUnavailable(f"RUML engine {self.binary} does not exist or is not a file")
        if not os.access(self.binary, os.X_OK):
            raise EngineUnavailable(f"RUML engine {self.binary} is not executable")
        return self.binary

    def describe(self) -> dict:
        binary = self.check_available()
        provenance = self.provenance()
        return {"binary": str(binary), "binarySha256": provenance["binarySha256"], "mode": MODE, "clock": self.clock,
                "timeoutSeconds": self.timeout_s, "provenance": provenance}

    def provenance(self) -> dict:
        """The verified build provenance of the configured binary (see the module docstring); raises EngineUnavailable
        when it is malformed, does not match the binary, or is required and missing. Cached per binary file state."""
        binary = self.check_available()
        st = binary.stat()
        prov_path = self.provenance_path
        prov_state = prov_path.stat().st_mtime_ns if prov_path is not None and prov_path.is_file() else None
        key = (str(binary), st.st_size, st.st_mtime_ns, str(prov_path), prov_state)
        if self._provenance_cache is not None and self._provenance_cache[0] == key:
            return self._provenance_cache[1]
        actual = hashlib.sha256(binary.read_bytes()).hexdigest()
        if prov_state is None:
            if self.require_provenance:
                raise EngineUnavailable(f"{ENV_REQUIRE_PROVENANCE}=1 but there is no build provenance for {binary} "
                                        f"(expected {prov_path})")
            result = {"status": "unverified", "reason": "no build provenance file", "binarySha256": actual}
        else:
            assert prov_path is not None
            result = _verified_provenance(prov_path, actual)
        self._provenance_cache = (key, result)
        return result

    def evaluate(self, requests: list[EngineRequest]) -> list[EngineResponse]:
        if not requests:
            return []
        binary = self.check_available()
        self.provenance()  # a binary that does not match its provenance never evaluates
        payload = "".join(
            json.dumps({"op": "evaluate", "caseId": r.case_id, "evaluationId": r.evaluation_id, "mode": MODE,
                        "ruml": r.document, "inputs": r.inputs}, ensure_ascii=False, separators=(",", ":")) + "\n"
            for r in requests)
        try:
            proc = subprocess.run([str(binary), "--clock", self.clock], input=payload.encode("utf-8"), capture_output=True,
                                  timeout=self.timeout_s, check=False)
        except subprocess.TimeoutExpired as exc:
            raise EngineTimeout(f"RUML engine did not answer within {self.timeout_s} s") from exc
        except OSError as exc:
            raise EngineUnavailable(f"RUML engine {binary} could not be started: {exc}") from exc
        if proc.returncode != 0:
            raise EngineProtocolError(f"RUML engine exited with {proc.returncode}: {proc.stderr.decode('utf-8', 'replace')[-500:]}")
        try:
            lines = proc.stdout.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise EngineProtocolError("RUML engine output is not UTF-8") from exc
        if len(lines) != len(requests):
            raise EngineProtocolError(f"RUML engine returned {len(lines)} lines for {len(requests)} requests")
        return [parse_response(line, req.case_id) for line, req in zip(lines, requests)]


def _verified_provenance(path: Path, actual_sha256: str) -> dict:
    """The record-level provenance from a provenance file whose `binarySha256` matches the binary; anything else is
    EngineUnavailable, never a silently unverified engine."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EngineUnavailable(f"the engine provenance {path} is not readable JSON: {exc}") from exc
    try:
        if data["schema"] != PROVENANCE_SCHEMA:
            raise EngineUnavailable(f"the engine provenance {path} has schema {data['schema']!r}, not {PROVENANCE_SCHEMA}")
        recorded = data["binarySha256"]
        result = {"status": "verified", "reason": None, "binarySha256": recorded,
                  "cliVersion": data["cli"]["version"], "cliSourceSha256": data["cli"]["sourceSha256"],
                  "cargoLockSha256": data["cli"]["cargoLockSha256"], "engineCrate": data["engine"]["crate"],
                  "engineVersion": data["engine"]["version"], "engineChecksum": data["engine"]["checksum"],
                  "rustc": data["toolchain"]["rustc"], "target": data["toolchain"]["target"],
                  "toolchainImage": data["toolchain"]["image"], "toolchainImageDigest": data["toolchain"]["imageDigest"]}
    except (KeyError, TypeError) as exc:
        raise EngineUnavailable(f"the engine provenance {path} lacks {exc}") from exc
    if not all(isinstance(v, str) and v for k, v in result.items() if k not in ("status", "reason")):
        raise EngineUnavailable(f"the engine provenance {path} has empty or non-text fields")
    if recorded != actual_sha256:
        raise EngineUnavailable(f"the engine provenance {path} records binary {recorded[:12]}…, but the configured binary "
                                f"is {actual_sha256[:12]}…: it is not the engine the provenance describes")
    return result


def parse_response(line: str, case_id: str) -> EngineResponse:
    """Validate one response line strictly; anything unexpected is an EngineProtocolError."""
    try:
        data = json.loads(line)
    except json.JSONDecodeError as exc:
        raise EngineProtocolError(f"response for {case_id} is not JSON") from exc
    if not isinstance(data, dict):
        raise EngineProtocolError(f"response for {case_id} is not an object")
    if data.get("caseId") != case_id:
        raise EngineProtocolError(f"response caseId {data.get('caseId')!r} does not match request {case_id!r}")
    if data.get("error") is not None:
        raise EngineProtocolError(f"RUML engine reported an error for {case_id}: {data.get('error')}")
    valid = data.get("valid")
    if not isinstance(valid, bool):
        raise EngineProtocolError(f"response for {case_id} has no boolean `valid`")
    issues = data.get("issues")
    input_issues = data.get("inputIssues", [])
    if not isinstance(issues, list) or not isinstance(input_issues, list):
        raise EngineProtocolError(f"response for {case_id}: `issues`/`inputIssues` must be lists")
    resp = EngineResponse(case_id, valid, issues, data.get("status"), data.get("result"), input_issues, line)
    if not valid:
        return resp
    if resp.status not in STATUSES:
        raise EngineProtocolError(f"response for {case_id} has status {resp.status!r}")
    result = resp.result
    if not isinstance(result, dict):
        raise EngineProtocolError(f"response for {case_id} has no evaluation.results")
    try:
        if result.get("$format") != "RUML-Result":
            raise EngineProtocolError(f"response for {case_id} is not a RUML-Result")
        nodes = result["evaluation"]["results"]
        if result["evaluation"].get("mode") != MODE:
            raise EngineProtocolError(f"response for {case_id} was evaluated in mode {result['evaluation'].get('mode')!r}")
    except (AttributeError, KeyError, TypeError) as exc:
        raise EngineProtocolError(f"response for {case_id} has no evaluation.results") from exc
    if not isinstance(nodes, dict) or not nodes:
        raise EngineProtocolError(f"response for {case_id} has no node results")
    for path, node in nodes.items():
        st = node.get("status") if isinstance(node, dict) else None
        if st not in NODE_STATUSES:
            raise EngineProtocolError(f"response for {case_id}: node {path} has status {st!r}")
        resp.node_statuses[path] = st
        reason = node.get("reason")
        resp.node_reasons[path] = reason if isinstance(reason, str) or reason is None else (reason.get("message") if isinstance(reason, dict) else str(reason))
    if resp.node_statuses.get("1") != resp.status:
        raise EngineProtocolError(f"response for {case_id}: root node status disagrees with the reported status")
    return resp
