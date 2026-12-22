"""The mapping state of one job, kept in its directory (`ontology_mapping/`), like the structure review and the
definitions: it needs no database and is restored with the job.

Files:
- `ontologies/<sha256>.source`: an uploaded file as received, `ontologies/<sha256>.json`: the parsed `Ontology`; the
  current and the previous version are kept, so a reader that loaded the previous state still finds its ontology;
- `state.json`: the mapping set: which ontology version it uses, the definitions it was matched against, the
  candidates and the current decisions. It is written last, atomically (temporary file, fsync, rename), and is the
  commit point: a write that is interrupted leaves the previous state in force;
- `events.jsonl`: every decision and every change of ontology, appended and never rewritten (the audit trail; a line
  cut off by a crash is skipped when it is read).

Writes are serialised by the API's lock (one worker process). A decision may name the revision of the definition's
decisions it was made on (`expectedRevision`): when another reviewer changed them meanwhile it is refused (409)
instead of silently replacing their decision.

A decision is bound to the ontology term's fingerprint and the definition's fingerprint. When a new ontology version is
uploaded, a decision is carried over only if its term still exists unchanged; when the legal text changes, a decision
whose definition changed or disappeared no longer applies. Only accepted decisions that still apply reach rule extraction
(`classify`).

The suggestions belong to one legal text, extractor and matcher version. When any of them changed, `refresh` matches again
(`refresh.up_to_date` calls it before every use):
- decisions of people are kept. One whose definition is the same passage of the same legal text, now only cut differently
  by a newer extractor, goes on applying; any other changed or missing definition needs a new look;
- automatic decisions are judged again by the current matcher and withdrawn when they no longer qualify;
- `update` in the state says what happened and which mappings can no longer be used, until somebody dismisses it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from odos.ontology_mapping.matching import AUTO_MEASURES, MATCHER_VERSION, auto_acceptable, suggest_all
from odos.ontology_mapping.model import PREDICATE_MEANING, Decision, DecisionRequest, Ontology, OntologyTerm, Suggestion
from odos.ontology_mapping.parsers import OntologyError, parse_ontology
from odos.ontology_mapping.text import fold, language

DIRECTORY = "ontology_mapping"
STATE = "state.json"
VERSIONS = "ontologies"
EVENTS = "events.jsonl"
STATE_VERSION = "1.1"
XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema#"


class MappingError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message



def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def term_fingerprint(term: OntologyTerm) -> str:
    return _hash(term.model_dump(include={"iri", "kind", "label", "labels", "synonyms", "description", "parents", "owner", "range"}))[:16]


def definition_fingerprint(definition: dict) -> str:
    scope = definition.get("scope") or {}
    return _hash({"term": (definition.get("term") or {}).get("original"), "text": definition.get("text"),
                  "anchor": (definition.get("provenance") or {}).get("anchorElementId"),
                  "scope": [scope.get("kind"), scope.get("governsElementId")]})[:16]


def definitions_key(definitions: dict) -> list:
    """What the suggestions were computed from: the Legal JSON and the definition extractor version."""
    return [definitions.get("legalJsonSha256"), (definitions.get("extractor") or {}).get("version")]


def revision(decisions: list[Decision], definition: dict) -> str:
    """The revision of one definition and its decisions (sent with a decision to detect a change since it was shown)."""
    return _hash([definition_fingerprint(definition), sorted((d.model_dump() for d in decisions), key=lambda d: d["objectId"] or "")])[:12]


def _write(path: Path, data: bytes) -> None:
    """Replace `path` atomically: a reader sees the old or the new content, never a part."""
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


def write_json(path: Path, value) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=2).encode())


def _event(directory: Path, event: dict) -> None:
    path = directory / DIRECTORY / EVENTS
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"at": _now(), **event}, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def read(directory: Path) -> tuple[dict, Ontology] | tuple[None, None]:
    """(state, the ontology version it names), or (None, None) without an uploaded ontology."""
    target = Path(directory) / DIRECTORY
    path = target / STATE
    if not path.is_file():
        return None, None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        ontology = Ontology.model_validate_json((target / VERSIONS / f"{state['ontology']['sha256']}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        raise MappingError(500, "state_unreadable", "The stored ontology mapping cannot be read.") from None
    return state, ontology


def current_file(directory: Path) -> tuple[bytes, Ontology] | None:
    """The current ontology file exactly as it was uploaded (its SHA-256 is `ontology.sha256`) and its parsed form, or
    None without an uploaded ontology. Raises MappingError when the stored state cannot be read."""
    state, ontology = read(directory)
    if state is None or ontology is None:
        return None
    try:
        return (Path(directory) / DIRECTORY / VERSIONS / f"{ontology.sha256}.source").read_bytes(), ontology
    except OSError:
        raise MappingError(500, "state_unreadable", "The stored ontology file cannot be read.") from None


def _require(directory: Path) -> tuple[dict, Ontology]:
    state, ontology = read(directory)
    if state is None or ontology is None:
        raise MappingError(404, "no_ontology", "No ontology has been uploaded for this document.")
    return state, ontology


def _summary(ontology: Ontology) -> dict:
    kinds: dict[str, int] = {}
    for t in ontology.terms:
        kinds[t.kind] = kinds.get(t.kind, 0) + 1
    return {**ontology.model_dump(exclude={"terms"}), "termCount": len(ontology.terms), "termKinds": dict(sorted(kinds.items()))}


def _mapping_set_id(directory: Path, ontology: Ontology) -> str:
    return f"urn:odos:mapping-set:{Path(directory).name}:{ontology.sha256[:16]}"


def parse(data: bytes, filename: str | None) -> Ontology:
    """Read an uploaded ontology (needs no lock). Raises MappingError (422 for an unreadable or unsupported file)."""
    try:
        return parse_ontology(data, filename)
    except OntologyError as error:
        raise MappingError(422, error.code, error.message) from None


def upload(directory: Path, ontology: Ontology, data: bytes, source: str, definitions: dict) -> dict:
    """Store a new ontology (version) read by `parse`, match the current definitions, and carry over the decisions
    whose ontology term is unchanged."""
    directory = Path(directory)
    filename = ontology.filename
    previous_state, previous_ontology = read(directory)
    decisions, carried, dropped = [], 0, []
    if previous_state and previous_ontology:
        terms = ontology.by_id()
        for raw in previous_state.get("decisions", []):
            d = Decision.model_validate(raw)
            if d.objectId is None:
                decisions.append(d)
                continue
            term = terms.get(d.objectId)
            if term is not None and term_fingerprint(term) == d.objectFingerprint:
                if d.ontologySha256 != ontology.sha256:
                    d = d.model_copy(update={"carriedFrom": d.carriedFrom or d.ontologySha256, "ontologySha256": ontology.sha256})
                    carried += 1
                decisions.append(d)
            else:
                dropped.append(d)
    target = directory / DIRECTORY
    versions = target / VERSIONS
    _write(versions / f"{ontology.sha256}.source", data)
    write_json(versions / f"{ontology.sha256}.json", ontology.model_dump())
    history = list((previous_state or {}).get("ontologyHistory", []))
    if previous_state and previous_state.get("ontology", {}).get("sha256") != ontology.sha256:
        old = previous_state["ontology"]
        history.append({"sha256": old["sha256"], "version": old.get("version"), "filename": old.get("filename"), "replacedAt": _now()})
    # a person has decided on these before: what they refused or corrected is not accepted automatically in another version
    declined = {*(previous_state or {}).get("autoDeclined", []), *(d.definitionId for d in dropped if d.approval == "human")}
    state = {"stateVersion": STATE_VERSION, "mappingSetId": _mapping_set_id(directory, ontology), "ontologySource": source,
             "ontology": _summary(ontology), "ontologyHistory": history, "autoDeclined": sorted(declined),
             "decisions": [d.model_dump() for d in _sorted(decisions)]}
    state = auto_accept(_match(state, ontology, definitions), ontology, definitions)
    if previous_state and previous_ontology:
        state["update"] = _notice(previous_state, previous_ontology, definitions, state, ontology, definitions, ["ontology"])
    write_json(target / STATE, state)  # the commit point
    keep = {ontology.sha256, (previous_state or {}).get("ontology", {}).get("sha256")}
    for path in versions.iterdir():
        if path.name.split(".", 1)[0] not in keep:
            path.unlink(missing_ok=True)
    for d in dropped:
        _event(directory, {"type": "decision_invalidated", "reason": "ontology_term_changed_or_removed", "definitionId": d.definitionId,
                           "objectId": d.objectId, "status": d.status, "fromOntology": d.ontologySha256, "toOntology": ontology.sha256})
    automatic = sum(d["approval"] == "automatic" for d in state["decisions"])
    if automatic:
        _event(directory, {"type": "automatic_acceptance", "accepted": automatic})
    _event(directory, {"type": "ontology_uploaded", "sha256": ontology.sha256, "version": ontology.version, "format": ontology.format,
                       "filename": filename, "terms": len(ontology.terms), "decisionsCarried": carried, "decisionsInvalidated": len(dropped)})
    return state


def refresh(directory: Path, definitions: dict, earlier: dict | None = None) -> bool:
    """Match again when the stored suggestions were made for another legal text or by another extractor or matcher version.
    `earlier`: the stored definitions before they were extracted again. False when there was nothing to do."""
    state, ontology = read(directory)
    if state is None or ontology is None or not suggestions_stale(state, definitions):
        return False
    _update(Path(directory), state, ontology, definitions, earlier)
    return True


def regenerate(directory: Path, definitions: dict) -> dict:
    """Match the current definitions again in any case; decisions are kept."""
    state, ontology = _require(directory)
    return _update(Path(directory), state, ontology, definitions, None)


def _read_again(directory: Path, ontology: Ontology) -> Ontology:
    """The ontology as this version reads its file: an earlier one may have kept less of it (the languages of a description).
    The stored form when the file is gone or cannot be read any more."""
    versions = directory / DIRECTORY / VERSIONS
    try:
        found = parse((versions / f"{ontology.sha256}.source").read_bytes(), ontology.filename)
    except (OSError, MappingError):
        return ontology
    if found.sha256 != ontology.sha256:
        return ontology
    if found != ontology:
        write_json(versions / f"{ontology.sha256}.json", found.model_dump())
    return found


def _update(directory: Path, state: dict, ontology: Ontology, definitions: dict, earlier: dict | None) -> dict:
    causes, before, stored = _causes(state, definitions), state, ontology
    ontology = _read_again(directory, stored)
    decisions = [Decision.model_validate(d) for d in before.get("decisions", [])]
    moved = [_follow(d, definitions, earlier) for d in decisions]
    state = auto_accept(_match({**before, "ontology": _summary(ontology), "decisions": [d.model_dump() for d in moved]}, ontology, definitions), ontology, definitions)
    state["update"] = _notice(before, stored, earlier, state, ontology, definitions, causes)
    write_json(directory / DIRECTORY / STATE, state)
    was, now = ({(d["definitionId"], d["objectId"]) for d in x.get("decisions", []) if d.get("approval") == "automatic"} for x in (before, state))
    _event(directory, {"type": "suggestions_regenerated", "causes": causes, "legalJsonSha256": definitions.get("legalJsonSha256"),
                       "extractorVersion": definitions_key(definitions)[1], "matcherVersion": MATCHER_VERSION,
                       "automaticAccepted": len(now - was), "automaticWithdrawn": len(was - now),
                       "decisionsFollowed": [[d.definitionId, d.objectId] for old, d in zip(decisions, moved) if d != old],
                       "attention": state["update"]["attention"]})
    return state


def _notice(before: dict, old_ontology: Ontology, old_definitions: dict | None, after: dict, ontology: Ontology, definitions: dict,
            causes: list[str]) -> dict:
    """What an update has to tell the reviewer: every mapping that was used before and is not any more, and the entries of an
    earlier update that nobody has read yet."""
    unread, names = before.get("update") or {}, {s["definitionId"]: s["term"] for s in before.get("suggestions", [])}
    kept = {(d.definitionId, d.objectId): d for d in map(Decision.model_validate, after["decisions"])}
    attention = []
    for old in map(Decision.model_validate, before.get("decisions", [])):
        now = kept.get((old.definitionId, old.objectId))
        if old.approval == "automatic":
            reason = "automatic_match_withdrawn" if now is None else None
        else:
            reason = "ontology_term_changed" if now is None else outdated(now, ontology, definitions)
        # already unusable before this update and reported then: not reported again
        if reason and not (unread and old_definitions is not None and outdated(old, old_ontology, old_definitions)):
            attention.append(_attention(old, reason, names, old_ontology))
    known = {(a["definitionId"], a["objectId"]) for a in attention}
    waiting = [a for a in unread.get("attention", []) if (a["definitionId"], a["objectId"]) not in known]
    at = datetime.now(timezone.utc).isoformat()  # to the microsecond: it identifies the notice when it is dismissed
    return {"at": at, "causes": [c for c in unread.get("causes", []) if waiting and c not in causes] + causes, "attention": waiting + attention}


def _causes(state: dict, definitions: dict) -> list[str]:
    """Why the stored suggestions are out of date; empty while they are current."""
    stored, (legal_sha, extractor) = state.get("definitions") or {}, definitions_key(definitions)
    return [cause for cause, changed in (
        ("legal_text", stored.get("legalJsonSha256") != legal_sha), ("definition_extractor", stored.get("extractorVersion") != extractor),
        ("matcher", (state.get("matcher") or {}).get("version") != MATCHER_VERSION)) if changed]


def _follow(d: Decision, definitions: dict, earlier: dict | None) -> Decision:
    """The decision bound to the current form of its definition, when only the extraction changed: the same legal text, the
    same term at the same place, and one form of the text contains the other. Otherwise the decision as it is."""
    if d.approval != "human" or not earlier or earlier.get("legalJsonSha256") != definitions.get("legalJsonSha256"):
        return d
    old, new = (next((x for x in ds.get("definitions", []) if x.get("id") == d.definitionId), None) for ds in (earlier, definitions))
    if old is None or new is None or definition_fingerprint(old) != d.definitionFingerprint:
        return d
    a, b = (" ".join((x.get("text") or "").split()) for x in (old, new))
    if not a or not b or (a not in b and b not in a):
        return d
    return d.model_copy(update={"definitionFingerprint": definition_fingerprint(new)})


def _attention(d: Decision, reason: str, names: dict[str, str], ontology: Ontology) -> dict:
    """One mapping that cannot be used any more, in words that stay readable when its definition or term is gone."""
    term = ontology.by_id().get(d.objectId) if d.objectId else None
    return {"definitionId": d.definitionId, "term": names.get(d.definitionId), "objectId": d.objectId,
            "objectLabel": term.label if term else None, "status": d.status, "approval": d.approval, "reason": reason}


def update_notice(state: dict, ontology: Ontology, definitions: dict) -> dict | None:
    """What the last updates of the mapping returned to the reviewer and nobody has looked at since (`_settle`), or None. An
    entry is also done when its decision applies again, and an automatic one when the definition has a mapping that is used."""
    current = [d for d in map(Decision.model_validate, state.get("decisions", [])) if outdated(d, ontology, definitions) is None]
    pairs, mapped = {(d.definitionId, d.objectId) for d in current}, {d.definitionId for d in current if d.status != "rejected"}
    update = state.get("update") or {}
    attention = [a for a in update.get("attention", []) if (a["definitionId"], a["objectId"]) not in pairs
                 and not (a["approval"] == "automatic" and a["definitionId"] in mapped)]
    return {**update, "attention": attention} if attention else None


def _settle(state: dict, request: DecisionRequest) -> dict:
    """The state without the entries of the update notice that this decision answers: all of the definition when it has no
    fitting term, one when a mapping is rejected or reset. A new mapping answers all but the other approvals of a person:
    a definition can have several mappings, and those are still not used."""
    update = state.get("update")
    if not update:
        return state

    def answered(a: dict) -> bool:
        approved = a["status"] == "accepted" and a["approval"] != "automatic"
        return a["definitionId"] == request.definitionId and (
            a["objectId"] == request.objectId or request.action == "unmappable" or request.action == "accept" and not approved)
    return {**state, "update": {**update, "attention": [a for a in update["attention"] if not answered(a)]}}


def dismiss_update(directory: Path, at: str) -> None:
    """The reviewer has read the notice of the update made `at`; one made since then stays. The decisions themselves stay as
    they are."""
    state, _ = _require(directory)
    update = state.get("update") or {}
    if update.get("attention") and update["at"] == at:
        write_json(Path(directory) / DIRECTORY / STATE, {**state, "update": {**update, "attention": []}})
        _event(Path(directory), {"type": "update_notice_dismissed"})


def remove(directory: Path) -> None:
    """Forget the ontology and its decisions (the event log is kept)."""
    target = Path(directory) / DIRECTORY
    if not (target / STATE).is_file():
        return
    (target / STATE).unlink()  # first: without the state nothing reads the ontology files
    shutil.rmtree(target / VERSIONS, ignore_errors=True)
    _event(Path(directory), {"type": "ontology_removed"})


def _match(state: dict, ontology: Ontology, definitions: dict) -> dict:
    suggestions = suggest_all(definitions.get("definitions", []), ontology)
    legal_sha, extractor = definitions_key(definitions)
    return {**state, "definitions": {"legalJsonSha256": legal_sha, "legalJsonSource": definitions.get("legalJsonSource"),
                                     "extractorVersion": extractor,
                                     "count": len(definitions.get("definitions", []))},
            "matcher": {"name": "odos.ontology_mapping.matching", "version": MATCHER_VERSION, "semantic": None},
            "generatedAt": _now(), "suggestions": [s.model_dump() for s in suggestions]}


AUTO_REVIEWER = "automatic matching"


def auto_choice(suggestion: dict, definition: dict, terms: dict[str, OntologyTerm]) -> dict | None:
    """The candidate of a suggestion that is accepted automatically for this definition, else None."""
    top = terms.get((suggestion.get("candidates") or [{}])[0].get("objectId", ""))
    is_symbol = definition.get("category") == "symbol" or any(
        d.get("type") == "symbol" for d in (definition.get("term") or {}).get("designations") or [])
    return auto_acceptable(suggestion, top.kind if top else None, is_symbol)


def auto_accept(state: dict, ontology: Ontology, definitions: dict) -> dict:
    """Accept reliable, unambiguous suggestions as `approval="automatic"` decisions (see `matching.auto_acceptable`).
    Automatic decisions that no longer qualify or no longer apply are dropped; a human decision always stands, a definition
    with any human decision or whose automatic decision was reset is left to the reviewer."""
    current = {d["id"]: d for d in definitions.get("definitions", [])}
    suggestions = {s["definitionId"]: s for s in state.get("suggestions", [])}
    declined = set(state.get("autoDeclined", []))
    terms = ontology.by_id()

    def qualifies(d: Decision) -> bool:
        choice = auto_choice(suggestions.get(d.definitionId) or {}, current.get(d.definitionId) or {}, terms)
        return choice is not None and (choice["objectId"], choice["suggestedPredicate"]) == (d.objectId, d.predicate)

    kept, fresh = [], []
    for raw in state.get("decisions", []):
        d = Decision.model_validate(raw)
        if d.approval == "automatic" and (outdated(d, ontology, definitions) or d.definitionId in declined or not qualifies(d)):
            continue
        kept.append(d)
    having = {d.definitionId for d in kept}
    for definition_id, definition in current.items():
        if definition_id in having or definition_id in declined:
            continue
        candidate = auto_choice(suggestions.get(definition_id) or {}, definition, terms)
        if candidate is None or candidate["objectId"] not in terms:
            continue
        term = terms[candidate["objectId"]]
        fresh.append(Decision(definitionId=definition_id, objectId=term.id, status="accepted", predicate=candidate["suggestedPredicate"],
                              reviewer=AUTO_REVIEWER, decidedAt=_now(), ontologySha256=ontology.sha256,
                              objectFingerprint=term_fingerprint(term), definitionFingerprint=definition_fingerprint(definition),
                              origin="suggestion", score=candidate["score"], approval="automatic"))
    return {**state, "decisions": [d.model_dump() for d in _sorted(kept + fresh)]}


def _sorted(decisions: list[Decision]) -> list[Decision]:
    return sorted(decisions, key=lambda d: (d.definitionId, d.objectId or ""))


def made_for(state: dict, definitions: dict) -> bool:
    """Whether the stored suggestions and decisions belong to these definitions (whatever the matcher version)."""
    return not {"legal_text", "definition_extractor"} & set(_causes(state, definitions))


def suggestions_stale(state: dict, definitions: dict) -> bool:
    return bool(_causes(state, definitions))


def decide(directory: Path, request: DecisionRequest, definitions: dict) -> None:
    """Record one review decision (accept, reject, unmappable) or reset one."""
    directory = Path(directory)
    state, ontology = _require(directory)
    current = {d["id"]: d for d in definitions.get("definitions", [])}
    definition = current.get(request.definitionId)
    if definition is None:
        raise MappingError(409, "definition_unknown", "This definition is not part of the document's current definitions. "
                                                      "Reload the mapping.")
    if suggestions_stale(state, definitions):
        raise MappingError(409, "definitions_changed", "The definitions changed since the suggestions were made. "
                                                       "Match again first.")
    decisions = [Decision.model_validate(d) for d in state.get("decisions", [])]
    mine = [d for d in decisions if d.definitionId == request.definitionId]
    others = [d for d in decisions if d.definitionId != request.definitionId]
    if request.expectedRevision is not None and request.expectedRevision != revision(mine, definition):
        raise MappingError(409, "decision_conflict", "This definition or its decisions were changed meanwhile (in another "
                                                     "tab or by another reviewer). Check them again before deciding.")
    suggestion: dict = next((s for s in state.get("suggestions", []) if s["definitionId"] == request.definitionId), {})
    candidates = {c["objectId"]: c for c in suggestion.get("candidates", [])}
    if request.action == "reset":
        kept = [d for d in mine if d.objectId != request.objectId]
        if len(kept) == len(mine):
            raise MappingError(404, "no_decision", "There is no decision to reset for this pair.")
        # whoever made it: a person has taken it back, so the matcher does not accept it on its own again
        state = {**state, "autoDeclined": sorted({*state.get("autoDeclined", []), request.definitionId})}
        _save_decisions(directory, _settle(state, request), others + kept)
        _event(directory, {"type": "decision_reset", "definitionId": request.definitionId, "objectId": request.objectId,
                           "reviewer": request.reviewer.strip() or None})
        return

    reviewer = request.reviewer.strip() or "reviewer"  # a name and a comment are optional
    comment = request.comment.strip()
    term = None
    if request.action in ("accept", "reject"):
        if not request.objectId:
            raise MappingError(422, "object_required", "Choose an ontology term.")
        term = ontology.by_id().get(request.objectId)
        if term is None:
            raise MappingError(422, "object_unknown", "The chosen term is not part of the current ontology.")
    if request.action == "accept":
        if any(d.status == "unmappable" for d in mine):
            mine = [d for d in mine if d.status != "unmappable"]
    elif request.action == "unmappable":
        if any(d.status == "accepted" and outdated(d, ontology, definitions) is None for d in mine):
            raise MappingError(409, "accepted_mappings_exist", "Reset the accepted mappings of this definition first.")
        mine = [d for d in mine if d.status != "accepted"]  # the rest were made on another form of the definition or the term
    status = {"accept": "accepted", "reject": "rejected", "unmappable": "unmappable"}[request.action]
    predicate = request.predicate
    if request.action in ("accept", "reject") and predicate is None:  # the relation that was proposed; a manual term: close
        predicate = candidates.get(request.objectId, {}).get("suggestedPredicate") or (
            "skos:relatedMatch" if request.action == "reject" else "skos:closeMatch")
    object_id = request.objectId if request.action != "unmappable" else None
    decision = Decision(definitionId=request.definitionId, objectId=object_id, status=status,  # type: ignore[arg-type]
                        predicate=predicate if request.action != "unmappable" else None, comment=comment,
                        reviewer=reviewer, decidedAt=_now(), ontologySha256=ontology.sha256,
                        objectFingerprint=term_fingerprint(term) if term else None,
                        definitionFingerprint=definition_fingerprint(definition),
                        origin="suggestion" if object_id in candidates or object_id is None else "manual",
                        score=candidates.get(object_id, {}).get("score") if object_id else None)
    mine = [d for d in mine if d.objectId != object_id] + [decision]
    _save_decisions(directory, _settle(state, request), others + mine)
    _event(directory, {"type": "decision", **decision.model_dump()})


def _save_decisions(directory: Path, state: dict, decisions: list[Decision]) -> None:
    state = {**state, "decisions": [d.model_dump() for d in _sorted(decisions)]}
    write_json(Path(directory) / DIRECTORY / STATE, state)


def history(directory: Path) -> list[dict]:
    path = Path(directory) / DIRECTORY / EVENTS
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:  # an append cut off by a crash
            continue
    return events


# ── what applies ──────────────────────────────────────────────────────────────────────────────────────────────────────


def outdated(decision: Decision, ontology: Ontology, definitions: dict) -> str | None:
    """None when a decision was made on the current ontology term and definition, else what changed since."""
    if decision.ontologySha256 != ontology.sha256:
        return "other_ontology_version"
    if decision.objectId is not None:
        term = ontology.by_id().get(decision.objectId)
        if term is None or term_fingerprint(term) != decision.objectFingerprint:
            return "ontology_term_changed"
    definition = next((d for d in definitions.get("definitions", []) if d["id"] == decision.definitionId), None)
    if definition is None:
        return "definition_removed"
    if definition_fingerprint(definition) != decision.definitionFingerprint:
        return "definition_changed"
    return None


def classify(decision: Decision, ontology: Ontology, definitions: dict) -> str | None:
    """None when an accepted decision applies to the current ontology and definitions, else the reason it does not."""
    if decision.status != "accepted" or decision.objectId is None:
        return "not_accepted"
    return outdated(decision, ontology, definitions)


def language_gap(definitions: dict, ontology: Ontology, suggestions: Iterable[dict]) -> dict | None:
    """The languages of the document and of the ontology when the ontology says nothing in that of the document and no term
    bears one of its names: matching compares words, so terms can hardly be found and have to be chosen by hand."""
    if any(e["measure"] in AUTO_MEASURES for s in suggestions for c in s["candidates"] for e in c["evidence"]):
        return None
    read_as = Counter(found for d in definitions.get("definitions", []) if (found := language((d.get("definiens") or {}).get("text") or d.get("text") or "")))
    spoken = {(x.lang or language(x.value) or "")[:2].lower() for t in ontology.terms for x in (*t.labels, *t.descriptions)} - {""}
    if not read_as or not spoken or read_as.most_common(1)[0][0] in spoken:
        return None
    return {"document": read_as.most_common(1)[0][0], "ontology": sorted(spoken)}


def view(directory: Path, definitions: dict) -> dict:
    """The state with every definition as a review row: candidates (with their ontology terms), decisions, warnings
    and whether its accepted mappings apply. Without an ontology: `{"ontology": null}`."""
    state, ontology = read(directory)
    if state is None or ontology is None:
        return {"ontology": None, "definitionsCount": len(definitions.get("definitions", []))}
    terms = ontology.by_id()
    suggestions = {s["definitionId"]: s for s in state.get("suggestions", [])}
    decisions = [Decision.model_validate(d) for d in state.get("decisions", [])]
    notice = update_notice(state, ontology, definitions)
    returned = {a["definitionId"]: a["reason"] for a in (notice or {}).get("attention", [])}
    rows, counts = [], {"accepted": 0, "rejected": 0, "pending": 0, "unmappable": 0, "noCandidates": 0, "applicable": 0,
                        "auto": 0, "approved": 0, "review": 0, "unmatched": 0}
    for definition in definitions.get("definitions", []):
        suggestion = suggestions.get(definition["id"]) or Suggestion(definitionId=definition["id"], term=definition["term"]["original"],
                                                                     status="no_match", candidates=[]).model_dump()
        mine = [d for d in decisions if d.definitionId == definition["id"]]
        objects = sorted({c["objectId"] for c in suggestion["candidates"]} | {d.objectId for d in mine if d.objectId})
        row_decisions, current = [], []  # current: made on this definition and term; the others are shown, but need a new look
        for d in mine:
            reason = outdated(d, ontology, definitions)
            current += [d] if reason is None else []
            row_decisions.append({**d.model_dump(), "applies": d.status == "accepted" and reason is None, "notApplicableReason": reason})
            counts["applicable"] += d.status == "accepted" and reason is None
        decided = {d.objectId for d in current}
        if any(d.status == "accepted" for d in current):
            status = "accepted"
        elif any(d.status == "unmappable" for d in current):
            status = "unmappable"
        elif suggestion["candidates"] and all(c["objectId"] in decided for c in suggestion["candidates"]):
            status = "rejected"
        else:
            status = "pending"
        counts[status] += 1
        counts["noCandidates"] += not suggestion["candidates"]
        # the reviewer's view of the row: matched by the matcher, approved by a human, to review, or without any candidate
        if status == "accepted":
            lane = "approved" if any(d.status == "accepted" and d.approval == "human" for d in current) else "auto"
        elif status == "pending":
            lane = "review" if suggestion["candidates"] else "unmatched"
        else:
            lane = status
        if lane != status:  # rejected and unmappable are both a status and a lane: count them once
            counts[lane] += 1
        rows.append({"definition": _definition_summary(definition), "status": status, "lane": lane, "revision": revision(mine, definition),
                     "suggestionStatus": suggestion["status"], "returned": returned.get(definition["id"]),
                     "warnings": suggestion.get("warnings", []), "candidates": suggestion["candidates"],
                     "decisions": row_decisions, "terms": {i: _term_summary(terms[i], terms) for i in objects if i in terms}})
    return {"ontology": state["ontology"], "ontologySource": state.get("ontologySource"), "ontologyHistory": state.get("ontologyHistory", []),
            "mappingSetId": state["mappingSetId"], "matcher": state.get("matcher"), "generatedAt": state.get("generatedAt"),
            "definitions": state.get("definitions"), "suggestionsStale": suggestions_stale(state, definitions), "update": notice,
            "languageGap": language_gap(definitions, ontology, suggestions.values()), "counts": counts, "rows": rows,
            "predicates": [{"id": p, "meaning": m} for p, m in PREDICATE_MEANING.items()]}


def _definition_summary(d: dict) -> dict:
    return {"id": d["id"], "term": d["term"]["original"], "citationForm": d["term"].get("citationForm"),
            "aliases": d["term"].get("aliases", []), "text": d.get("text"), "citation": d["provenance"].get("citation"),
            "anchorElementId": d["provenance"]["anchorElementId"], "pages": d["provenance"].get("pages", []),
            "scope": {k: d["scope"].get(k) for k in ("kind", "governsElementId", "status", "phrase")},
            "uncertainty": d.get("uncertainty", []), "validation": d.get("validation", {}), "category": d.get("category")}


def _term_summary(term: OntologyTerm, terms: dict[str, OntologyTerm]) -> dict:
    name = lambda i: terms[i].label if i in terms else _short_iri(i)
    return {"id": term.id, "iri": term.iri, "curie": term.curie, "kind": term.kind, "label": term.label,
            "description": term.description, "synonyms": term.synonyms, "parents": [{"id": p, "label": name(p)} for p in term.parents],
            "owner": {"id": term.owner, "label": name(term.owner)} if term.owner else None,
            "range": {"id": term.range, "label": name(term.range)} if term.range else None, "sourceKey": term.sourceKey}


def _short_iri(iri: str) -> str:
    """A datatype or other IRI outside the ontology, shortened for display (`xsd:boolean`)."""
    if iri.startswith(XSD_NAMESPACE):
        return "xsd:" + iri[len(XSD_NAMESPACE):]
    return re.split(r"[#/]", iri.rstrip("#/"))[-1] or iri


def search_terms(directory: Path, query: str, limit: int = 25) -> list[dict]:
    """Ontology terms for a manual choice: label, local name, synonym or description contains the query."""
    _, ontology = _require(directory)
    q = fold(query)
    terms = ontology.by_id()
    hits = []
    for t in ontology.terms:
        names = fold(" ".join([t.label, t.localName, *t.synonyms]))
        rank = 0 if q and q in names else 1 if q and q in fold(t.description or "") else None
        if not q:
            rank = 2
        if rank is not None:
            hits.append((rank, t.label.casefold(), t.id))
    return [_term_summary(terms[i], terms) for _, _, i in sorted(hits)[:max(1, min(limit, 100))]]
