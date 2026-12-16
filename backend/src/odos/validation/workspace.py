"""The saved validation state of one document (experimental): its RUML inputs, mapping proposals, mapping reviews and
validation runs, kept in the job's directory (`validation/`) like the ontology mapping state, so it survives a page
reload and a restart without a database change.

Files (all written atomically: temporary file, fsync, rename):
- `files/<sha256>`: an input exactly as received (twin, twin schema, mapping) or a saved bundle (a proposal with its
  generated mapping, a review with its reviewed mapping, a run result, gzip-compressed). Content-addressed, so one twin
  used by ten runs is stored once;
- `state.json`: the index (the commit point): the current inputs, the proposals, the reviews and the runs, newest
  first, each with the fingerprint of what it was made from;
- `events.jsonl`: every save, appended and never rewritten (the audit trail).

What is current is decided when it is read, never stored: a run is current only while the document's rules (the same
rule set: approved export or drafts, compared by their canonical SHA-256), the saved twin, mapping and twin schema, the
converter and the engine binary are the ones it used. Anything else is historical and says why (`changes`). A proposal
is current while the rules, the twin, the schema and the reviewed ontology anchors it was made from are unchanged. Saved
results are never re-run here and never shown as current when an input changed.

Nothing here knows a dataset: it stores what the API was given, under the document it was given for."""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from odos.validation.ruml.convert import CONVERTER_VERSION, canonical_sha256
from odos.validation.twin_mapping.generate import GENERATOR

DIRECTORY = "validation"
STATE = "state.json"
FILES = "files"
EVENTS = "events.jsonl"
STATE_VERSION = "1.0"
KEEP = {"runs": 20, "proposals": 10, "reviews": 30}  # newest entries kept per document; older ones (and their files) go
INPUT_KINDS = ("twin", "schema", "mapping")

_lock = threading.RLock()  # one API process: every read-modify-write of a workspace goes through it


class WorkspaceError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _empty() -> dict:
    return {"version": STATE_VERSION, "inputs": {}, "proposals": [], "reviews": [], "runs": []}


class Workspace:
    """The `validation/` directory of one job."""

    def __init__(self, job_directory: Path):
        self.root = job_directory / DIRECTORY

    # ── files ──
    def _file(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise WorkspaceError(404, "not_found", "No such saved file.")
        return self.root / FILES / digest

    def put(self, data: bytes) -> str:
        digest = sha256(data)
        path = self._file(digest)
        if not path.is_file():
            _write(path, data)
        return digest

    def get(self, digest: str) -> bytes:
        path = self._file(digest)
        if not path.is_file():
            raise WorkspaceError(404, "not_found", "The saved file is no longer kept.")
        return path.read_bytes()

    def put_json(self, value: object) -> str:
        """A bundle, gzip-compressed (mtime 0: the same content is the same file)."""
        return self.put(gzip.compress(json.dumps(value, ensure_ascii=False).encode("utf-8"), mtime=0))

    def get_json(self, digest: str) -> Any:
        return json.loads(gzip.decompress(self.get(digest)).decode("utf-8"))

    # ── index ──
    def state(self) -> dict:
        path = self.root / STATE
        if not path.is_file():
            return _empty()
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkspaceError(500, "workspace_unreadable", f"The saved validation state cannot be read: {exc}") from exc
        return {**_empty(), **state}

    def _commit(self, state: dict, event: dict) -> None:
        for key, keep in KEEP.items():
            state[key] = state[key][:keep]
        _write(self.root / STATE, json.dumps(state, ensure_ascii=False, indent=1).encode("utf-8"))
        with (self.root / EVENTS).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": now(), **event}, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self._collect(state)

    def _collect(self, state: dict) -> None:
        """Remove files no entry of the index refers to any more (entries beyond `KEEP`)."""
        used = {v["sha256"] for v in state["inputs"].values() if v}
        for key in ("proposals", "reviews", "runs"):
            for entry in state[key]:
                fingerprint = entry.get("fingerprint") or {}
                used.update(d for d in (entry.get("bundle"), *(fingerprint.get(k) for k in INPUT_KINDS)) if d)
        directory = self.root / FILES
        for path in directory.iterdir() if directory.is_dir() else ():
            if path.name not in used and not path.name.startswith("."):
                path.unlink(missing_ok=True)

    # ── saving ──
    def save_inputs(self, files: dict[str, tuple[bytes, str] | None], *, origin: str) -> dict[str, str]:
        """Make these the document's current inputs (a kind given as None is cleared; a kind left out is kept).
        Returns the SHA-256 of every kind given."""
        with _lock:
            state = self.state()
            digests: dict[str, str] = {}
            for kind, value in files.items():
                if kind not in INPUT_KINDS:
                    raise ValueError(kind)
                if value is None:
                    state["inputs"][kind] = None
                    continue
                data, name = value
                digests[kind] = self.put(data)
                state["inputs"][kind] = {"sha256": digests[kind], "name": name, "bytes": len(data), "savedAt": now(),
                                         "origin": origin}
            self._commit(state, {"event": "inputs", "origin": origin, "files": digests})
            return digests

    def add_proposal(self, bundle: dict, fingerprint: dict, summary: dict) -> str:
        with _lock:
            state = self.state()
            entry: dict[str, Any] = {"id": uuid.uuid4().hex, "savedAt": now(), "bundle": self.put_json(bundle), "fingerprint": fingerprint,
                     "summary": summary}
            state["proposals"].insert(0, entry)
            self._commit(state, {"event": "proposal", "id": entry["id"]})
            return entry["id"]

    def add_review(self, proposal_id: str, record: dict, summary: dict) -> str:
        with _lock:
            state = self.state()
            if not any(p["id"] == proposal_id for p in state["proposals"]):
                raise WorkspaceError(404, "unknown_proposal", "The mapping proposal this review belongs to is not saved for this document.")
            entry: dict[str, Any] = {"id": uuid.uuid4().hex, "savedAt": now(), "proposalId": proposal_id, "bundle": self.put_json(record),
                     "summary": summary}
            state["reviews"].insert(0, entry)
            self._commit(state, {"event": "review", "id": entry["id"], "proposalId": proposal_id,
                                 "reviewer": summary.get("reviewer"), "decisions": summary.get("decisions")})
            return entry["id"]

    def add_run(self, run_id: str, result: dict, fingerprint: dict, summary: dict) -> None:
        with _lock:
            state = self.state()
            state["runs"] = [r for r in state["runs"] if r["id"] != run_id]
            state["runs"].insert(0, {"id": run_id, "savedAt": now(), "bundle": self.put_json(result), "fingerprint": fingerprint,
                                     "summary": summary})
            self._commit(state, {"event": "run", "id": run_id, "counts": summary.get("counts")})

    # ── reading ──
    def entry(self, key: str, entry_id: str) -> dict:
        found = next((e for e in self.state()[key] if e["id"] == entry_id), None)
        if found is None:
            raise WorkspaceError(404, "not_found", f"No saved {key[:-1]} {entry_id} for this document (only the newest "
                                 f"{KEEP[key]} are kept).")
        return found


def changes(fingerprint: dict, current: dict) -> list[dict]:
    """What differs between what an entry was made from and what is current now: `[{"what", "was", "now"}]`; an entry is
    current only when this is empty. A value the caller could not determine now (None) counts as a change."""
    out = []
    for key, was in fingerprint.items():
        if key not in current:
            continue
        if current[key] != was:
            out.append({"what": key, "was": was, "now": current[key]})
    return out


# ── the API: /api/jobs/{job_id}/validation-workspace ──────────────────────────────────────────────────────────────────

JobDirectory = Callable[[str], Path]
"""job id -> the job's directory (raises HTTPException 404 for an unknown job)"""
JobRules = Callable[[str, Literal["approved", "draft"], str | None], tuple[bytes, str]]
JobAlignment = Callable[[str, dict], tuple[dict | None, str | None]]
JobOntology = Callable[[str], tuple[bytes, str]]


class Current:
    """What is current for one document, computed once per request and only as far as it is asked for."""

    def __init__(self, job_id: str, ws: Workspace, job_rules: JobRules, engine_binary: Callable[[], str | None],
                 job_alignment: JobAlignment | None, job_ontology: JobOntology | None):
        self.job_id, self.ws, self.job_rules, self.engine_binary = job_id, ws, job_rules, engine_binary
        self.job_alignment, self.job_ontology = job_alignment, job_ontology
        self.inputs = ws.state()["inputs"]
        self._rules: dict[tuple, tuple[dict | None, str | None]] = {}
        self._engine: list[str | None] = []

    def rules(self, rule_set: str, acknowledged: str | None) -> tuple[dict | None, str | None]:
        """(the document's rule set now, or None) and its canonical SHA-256 (None when it cannot be read now)."""
        key = (rule_set, acknowledged)
        if key not in self._rules:
            try:
                data, _ = self.job_rules(self.job_id, "draft" if rule_set == "draft" else "approved", acknowledged)
                ruleset = json.loads(data)
                self._rules[key] = (ruleset, canonical_sha256(ruleset))
            except Exception:  # noqa: BLE001 - not exportable now (blocked, plan changed, no rules): not current
                self._rules[key] = (None, None)
        return self._rules[key]

    def engine(self) -> str | None:
        if not self._engine:
            try:
                self._engine.append(self.engine_binary())
            except Exception:  # noqa: BLE001 - no engine now: a saved run cannot be current
                self._engine.append(None)
        return self._engine[0]

    def input(self, kind: str) -> str | None:
        return (self.inputs.get(kind) or {}).get("sha256")

    def for_run(self, fp: dict) -> dict:
        return {"rules": self.rules(fp.get("ruleSet", "approved"), fp.get("acknowledged"))[1], "twin": self.input("twin"),
                "mapping": self.input("mapping"), "schema": self.input("schema"), "converter": CONVERTER_VERSION,
                "engine": self.engine()}

    def for_proposal(self, fp: dict) -> dict:
        ruleset, rules_sha = self.rules(fp.get("ruleSet", "approved"), fp.get("acknowledged"))
        current = {"rules": rules_sha, "twin": self.input("twin"), "generator": GENERATOR}
        if fp.get("schemaSource") == "document-ontology":
            try:
                current["schema"] = sha256(self.job_ontology(self.job_id)[0]) if self.job_ontology else None
            except Exception:  # noqa: BLE001 - the ontology was removed or replaced by another format
                current["schema"] = None
        elif fp.get("schemaSource") == "upload":
            current["schema"] = self.input("schema")
        if "anchors" in fp and fp.get("anchorSource") == "document":
            anchors = None
            if ruleset is not None and self.job_alignment is not None:
                anchors = self.job_alignment(self.job_id, copy.deepcopy(ruleset))[0]
            current["anchors"] = canonical_sha256(anchors) if anchors is not None else None
        return current


CHANGE_TEXT = {"rules": "the rule set changed (Rule Review decisions or the extraction)", "twin": "another digital twin was used since",
               "mapping": "another mapping was used since", "schema": "another twin schema was used since",
               "converter": "the RUML converter version changed", "engine": "the RUML engine binary changed",
               "anchors": "the reviewed ontology mappings changed", "generator": "the mapping generator version changed"}


def _with_currency(entry: dict, found: list[dict]) -> dict:
    return {"current": not found, "changes": [{**c, "text": CHANGE_TEXT.get(c["what"], c["what"])} for c in found]}


def create_router(job_directory: JobDirectory, job_rules: JobRules, engine_binary: Callable[[], str | None],
                  job_alignment: JobAlignment | None = None, job_ontology: JobOntology | None = None) -> APIRouter:
    """`GET` endpoints only: saving happens where the data is made (a RUML run, a mapping proposal, a mapping review)."""
    router = APIRouter(prefix="/api/jobs/{job_id}/validation-workspace", tags=["validation workspace (experimental)"])

    def _current(job_id: str) -> Current:
        return Current(job_id, Workspace(job_directory(job_id)), job_rules, engine_binary, job_alignment, job_ontology)

    def _error(exc: WorkspaceError) -> JSONResponse:
        return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status, headers={"X-ODOS-Error": exc.code})

    @router.get("")
    def overview(job_id: str):
        """The saved inputs, runs, proposals and reviews of the document, newest first, each marked current or not."""
        try:
            cur = _current(job_id)
            state = cur.ws.state()
            runs = [{k: v for k, v in r.items() if k != "bundle"} | _with_currency(r, changes(r["fingerprint"], cur.for_run(r["fingerprint"])))
                    for r in state["runs"]]
            reviews = [{k: v for k, v in r.items() if k != "bundle"} for r in state["reviews"]]
            proposals = [{k: v for k, v in p.items() if k != "bundle"}
                         | _with_currency(p, changes(p["fingerprint"], cur.for_proposal(p["fingerprint"])))
                         | {"reviews": [r["id"] for r in reviews if r["proposalId"] == p["id"]]}
                         for p in state["proposals"]]
            return {"jobId": job_id, "inputs": state["inputs"], "runs": runs, "proposals": proposals, "reviews": reviews,
                    "kept": KEEP}
        except WorkspaceError as exc:
            return _error(exc)

    @router.get("/files/{digest}")
    def file(job_id: str, digest: str):
        """A saved input file (twin, schema, mapping) as it was received."""
        try:
            ws = Workspace(job_directory(job_id))
            state = ws.state()
            known = {v["sha256"]: v["name"] for v in state["inputs"].values() if v}
            for key in ("runs", "proposals"):
                for e in state[key]:
                    known.update({e["fingerprint"][k]: f"{k}.json" for k in INPUT_KINDS if e["fingerprint"].get(k)})
            if digest not in known:
                raise WorkspaceError(404, "not_found", "No saved input file with this SHA-256.")
            return Response(ws.get(digest), media_type="application/json",
                            headers={"Content-Disposition": f'inline; filename="{Path(known[digest]).name}"', "X-ODOS-SHA256": digest})
        except WorkspaceError as exc:
            return _error(exc)

    @router.get("/runs/{run_id}")
    def run(job_id: str, run_id: str):
        """A saved RUML run result, exactly as it was produced, with `saved` (when, and whether it is still current)."""
        try:
            cur = _current(job_id)
            entry = cur.ws.entry("runs", run_id)
            result = cur.ws.get_json(entry["bundle"])
            found = changes(entry["fingerprint"], cur.for_run(entry["fingerprint"]))
            return {**result, "saved": {"savedAt": entry["savedAt"], "fingerprint": entry["fingerprint"], **_with_currency(entry, found)}}
        except WorkspaceError as exc:
            return _error(exc)

    @router.get("/proposals/{proposal_id}")
    def proposal(job_id: str, proposal_id: str):
        """A saved mapping proposal (the generated mapping and the proposal record, exactly as generated) with its saved
        reviews (decisions, reviewer, the reviewed mapping), newest first."""
        try:
            cur = _current(job_id)
            entry = cur.ws.entry("proposals", proposal_id)
            bundle = cur.ws.get_json(entry["bundle"])
            reviews = [{**{k: v for k, v in r.items() if k != "bundle"}, **cur.ws.get_json(r["bundle"])}
                       for r in cur.ws.state()["reviews"] if r["proposalId"] == proposal_id]
            found = changes(entry["fingerprint"], cur.for_proposal(entry["fingerprint"]))
            return {**bundle, "saved": {"id": proposal_id, "savedAt": entry["savedAt"], "fingerprint": entry["fingerprint"],
                                        **_with_currency(entry, found)}, "reviews": reviews}
        except WorkspaceError as exc:
            return _error(exc)

    return router
