"""Optional source reviews saved separately; extraction and its inputs stay unchanged."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator
from odos.artifact_names import LEGAL_JSON
from odos.llm.inputs.artifacts import _write

STATE_FILE = "legal_structure_review.json"
WORKING_FILE = "reviewed_legal.json"


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def nodes(document):
    def walk(items):
        for item in items:
            if isinstance(item, dict):
                yield item
                yield from walk(item.get("children", []))
    for key in ("structure", "frontMatter", "tableOfContents"):
        yield from walk(document.get(key, []))


def original_document(directory):
    path = Path(directory) / LEGAL_JSON
    if not path.is_file():
        raise HTTPException(404, "The original Legal JSON is no longer available.")
    try:
        legal = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(legal, dict):
            raise ValueError()
        return legal
    except (ValueError, OSError):
        raise HTTPException(422, "The original Legal JSON cannot be read.") from None


def read_state(directory, legal=None):
    legal = original_document(directory) if legal is None else legal
    source = digest(legal)
    path = Path(directory) / STATE_FILE
    if not path.exists():
        return {"sourceSha256": source, "revision": 0, "textRevision": 0, "entries": {}, "history": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["sourceSha256"] != source:
            raise HTTPException(409, "The extracted document has changed. Its structure review must be reviewed separately.")
        if not isinstance(state["entries"], dict) or not isinstance(state["history"], list):
            raise ValueError()
        return state
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, "The saved legal structure review cannot be read. It was left unchanged.") from None


def working_document(directory, legal=None, state=None):
    legal = original_document(directory) if legal is None else legal
    state = read_state(directory, legal) if state is None else state
    result, changed = copy.deepcopy(legal), set()
    for node in nodes(result):
        entry = state["entries"].get(node.get("id"), {})
        if entry.get("editedText") is not None and entry["editedText"] != node.get("text", ""):
            node["text"] = entry["editedText"]
            changed.add(node.get("id"))
    # Offsets into corrected text cannot be reused as though it were the original.
    if changed and "sentences" in result:
        result["sentences"] = [s for s in result["sentences"]
                               if not any(r.get("elementId") in changed for r in s.get("ranges", []))
                               and (s.get("marker") or {}).get("elementId") not in changed]
    for reference in (r for f in result.get("footnotes", []) for r in f.get("references", [])):
        if reference.get("elementId") in changed:
            reference.pop("offset", None)
    return result


class StructureDecision(BaseModel):
    elementId: str = Field(min_length=1, max_length=1000)
    expectedRevision: int = Field(ge=0)
    sourceSha256: str = Field(min_length=64, max_length=64)
    action: Literal["accept", "reject", "edit", "comment", "reset"]
    reviewer: str = Field(min_length=1, max_length=100)
    text: str | None = Field(default=None, max_length=100_000)
    comment: str = Field(default="", max_length=2000)

    @field_validator("reviewer")
    @classmethod
    def name(cls, value):
        if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Enter a reviewer name without control characters.")
        return value.strip()


def review_view(directory):
    legal = original_document(directory)
    state = read_state(directory, legal)
    ids = {n.get("id") for n in nodes(legal) if n.get("id")}
    counts = {status: sum(state["entries"].get(i, {}).get("status", "pending") == status for i in ids)
              for status in ("pending", "accepted", "rejected")}
    return {**state, "counts": counts, "total": len(ids), "workingFile": WORKING_FILE}


def record_decision(directory, request):
    directory = Path(directory)
    legal = original_document(directory)
    state = read_state(directory, legal)
    if request.sourceSha256 != state["sourceSha256"] or request.expectedRevision != state["revision"]:
        raise HTTPException(409, "This structure review changed in another view. Reload it before saving.")
    by_id = {n.get("id"): n for n in nodes(legal)}
    if request.elementId not in by_id:
        raise HTTPException(404, "Unknown legal structure element.")
    if request.action == "edit" and request.text is None:
        raise HTTPException(422, "An edit requires the element's text.")
    if request.action != "edit" and request.text is not None:
        raise HTTPException(422, "Only an edit may change text.")
    if request.action == "reject" and not request.comment.strip():
        raise HTTPException(422, "Explain what is wrong before rejecting this element.")
    previous = state["entries"].get(request.elementId, {})
    entry = {"status": previous.get("status", "pending"), "editedText": previous.get("editedText"),
             "comment": request.comment, "reviewer": request.reviewer, "at": datetime.now(timezone.utc).isoformat()}
    if request.action in ("accept", "reject"):
        entry["status"] = "accepted" if request.action == "accept" else "rejected"
    elif request.action == "edit":
        entry.update(status="pending", editedText=request.text)
    elif request.action == "reset":
        entry.update(status="pending", editedText=None)
    own = by_id[request.elementId].get("text", "")
    before = previous.get("editedText") if previous.get("editedText") is not None else own
    after = entry["editedText"] if entry["editedText"] is not None else own
    state = copy.deepcopy(state)
    state["revision"] += 1
    if before != after:
        state["textRevision"] += 1
    state["entries"][request.elementId] = entry
    state["history"].append({"elementId": request.elementId, "action": request.action, **entry,
                             "revision": state["revision"], "textRevision": state["textRevision"]})
    _write(directory / STATE_FILE, state)
    return review_view(directory)
