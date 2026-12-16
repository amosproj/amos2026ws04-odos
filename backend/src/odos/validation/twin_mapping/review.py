"""Applying a person's decisions to a generated mapping (stateless: the generated mapping and its proposal record go in,
the reviewed mapping comes out; nothing is stored on the server).

Decisions (`kind`, `name`, `decision`):
* entity: `confirm` | `reject` | `reset` | `correct` (with `classes`: the twin classes the entity really is; optional
  `sharedWith`: entities whose classes these objects realise too, declared on both by this decision; optional `exact`:
  the chosen classes whose objects are exactly this entity and none of its subtypes, see the mapping contract);
* fact: `confirm` | `reject` | `reset` | `choose` (with `candidate`: the id of one of the proposal's candidates, shown
  first or found among the further candidates) |
  `correct` (with `value`: a value spec the person wrote) | `missing` (the person confirms the data is not in the twin).

Only `confirm`, `choose` and `correct` make an entry `confirmed`, and each confirmed entry names the review (reviewer and
date) that confirmed it, as the mapping contract requires. A candidate the person did not choose never becomes confirmed;
a fact whose data is missing stays unmapped, so a rule that needs it is not evaluated (its outcome stays unknown)."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

from odos.validation.ruml.mapping import check_mapping, parse_mapping

ENTITY_DECISIONS = ("confirm", "reject", "reset", "correct")
FACT_DECISIONS = ("confirm", "reject", "reset", "choose", "correct", "missing")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ReviewError(ValueError):
    """A decision that cannot be applied (unknown entry, unknown candidate, malformed value)."""


@dataclass
class ReviewResult:
    mapping: dict
    applied: int
    issues: list[dict]
    coverage: dict

    def as_json(self) -> dict:
        return {"mapping": self.mapping, "applied": self.applied, "issues": self.issues, "coverage": self.coverage}


def _review_id(reviews: dict, date: str) -> str:
    n = 1
    while f"review-{date}-{n}" in reviews:
        n += 1
    return f"review-{date}-{n}"


def _confirm(block: dict, rid: str, *, curated: bool = False) -> None:
    block["status"] = "confirmed"
    block["review"] = rid
    if curated:
        block["mapping_justification"] = "semapv:ManualMappingCuration"
        block.pop("confidence", None)


def review_coverage(mapping: dict, needed: list[str] | None = None) -> dict:
    """What a validation with this mapping can read: confirmed entities and facts (only these are ever used)."""
    def count(section: str, status: str) -> int:
        return sum(1 for e in (mapping.get(section) or {}).values()
                   if isinstance(e, dict) and (e.get("mapping") or {}).get("status") == status)

    facts = mapping.get("facts") or {}
    out = {"entitiesConfirmed": count("entities", "confirmed"), "entitiesProposed": count("entities", "proposed"),
           "entitiesRejected": count("entities", "rejected"), "factsConfirmed": count("facts", "confirmed"),
           "factsProposed": count("facts", "proposed"), "factsRejected": count("facts", "rejected"),
           "factsUnmapped": len(mapping.get("unmapped") or {}),
           # confirmed with a narrower class (skos:narrowMatch): other kinds of the entity are not evaluated, so such an
           # entity is never covered in full
           "entitiesPartial": sum(1 for e in (mapping.get("entities") or {}).values() if isinstance(e, dict)
                                  and (e.get("mapping") or {}).get("status") == "confirmed"
                                  and (e.get("mapping") or {}).get("predicate_id") == "skos:narrowMatch")}
    if needed is not None:
        out["factsNeeded"] = len(needed)
        out["factsReadable"] = sum(1 for n in needed if (facts.get(n, {}).get("mapping") or {}).get("status") == "confirmed")
    return out


def apply_review(mapping: dict, proposal: dict, decisions: list[dict], *, reviewer: str, date: str,
                 scope: str | None = None, schema_documents: list[dict] | None = None,
                 ruleset: dict | None = None) -> ReviewResult:
    """The mapping with the decisions applied (the input is not changed). Raises ReviewError for a decision that cannot
    be applied and ValueError (from the contract) if the result is not a valid mapping; deterministic checks against
    the schema (the proposal's, or `schema_documents`) and the rule set are returned as issues."""
    if not reviewer or not reviewer.strip():
        raise ReviewError("a review needs the reviewer's name")
    if not DATE.match(date or ""):
        raise ReviewError("the review date must be YYYY-MM-DD")
    if proposal.get("mappingId") != mapping.get("id"):
        raise ReviewError("the proposal record belongs to another mapping (its mappingId differs from the mapping's id)")
    parse_mapping(mapping)
    out = copy.deepcopy(mapping)
    reviews = out.setdefault("reviews", {})
    rid = _review_id(reviews, date)
    reviews[rid] = {"reviewer": reviewer.strip(), "date": date,
                    **({"scope": scope} if scope else {"scope": "review of generated mapping proposals"})}
    entities, facts = out.setdefault("entities", {}), out.setdefault("facts", {})
    unmapped = out.setdefault("unmapped", {})
    p_facts, p_entities = proposal.get("facts") or {}, proposal.get("entities") or {}
    applied = 0
    for d in decisions:
        kind, name, what = d.get("kind"), d.get("name"), d.get("decision")
        if kind == "entity":
            if what not in ENTITY_DECISIONS:
                raise ReviewError(f"entity {name}: unknown decision {what!r}")
            if what == "correct":
                classes = d.get("classes")
                if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
                    raise ReviewError(f"entity {name}: a correction needs the twin classes")
                if name not in p_entities:
                    raise ReviewError(f"entity {name}: not an entity the rules need")
                shared = d.get("sharedWith") or []
                if not isinstance(shared, list) or not all(isinstance(x, str) and x and x != name for x in shared):
                    raise ReviewError(f"entity {name}: sharedWith must list other entities")
                exact = d.get("exact") or []  # the person's statement: objects of these classes are this entity, no subtype
                if not isinstance(exact, list) or not set(exact) <= set(classes) or not all(isinstance(x, str) for x in exact):
                    raise ReviewError(f"entity {name}: exact must list some of the chosen classes")
                entities[name] = {"classes": list(classes), **({"exact": list(exact)} if exact else {}),
                                  **({"sharedWith": list(shared)} if shared else {}), "mapping": {
                    "predicate_id": "skos:exactMatch", "object_id": list(classes), "status": "proposed",
                    "mapping_justification": "semapv:ManualMappingCuration", **({"comment": d["comment"]} if d.get("comment") else {})}}
                _confirm(entities[name]["mapping"], rid, curated=True)
                for other in shared:  # the person declared the share: it holds for both entities
                    if other in entities and name not in (entities[other].get("sharedWith") or []):
                        entities[other]["sharedWith"] = [*(entities[other].get("sharedWith") or []), name]
            else:
                if name not in entities:
                    raise ReviewError(f"entity {name}: the mapping proposes no classes for it")
                block = entities[name]["mapping"]
                if what == "confirm":
                    _confirm(block, rid)
                elif what == "reject":
                    block.update(status="rejected", review=rid)
                else:
                    block["status"] = "proposed"
                    block.pop("review", None)
        elif kind == "fact":
            if what not in FACT_DECISIONS:
                raise ReviewError(f"fact {name}: unknown decision {what!r}")
            if name not in p_facts and name not in facts:
                raise ReviewError(f"fact {name}: not a fact the rules need")
            if what in ("choose", "correct"):
                if what == "choose":
                    listed = [*((p_facts.get(name) or {}).get("candidates") or []),
                              *((p_facts.get(name) or {}).get("moreCandidates") or [])]
                    cand = next((c for c in listed if c.get("id") == d.get("candidate")), None)
                    if cand is None:
                        raise ReviewError(f"fact {name}: no candidate {d.get('candidate')!r} was proposed")
                    value, object_ids = copy.deepcopy(cand["value"]), list(cand.get("objectIds") or [])
                    by_class = copy.deepcopy(cand.get("byClass") or {})
                else:
                    value = d.get("value")
                    if not isinstance(value, dict) or not value:
                        raise ReviewError(f"fact {name}: a correction needs a value spec (path, unit, values, ...)")
                    value, object_ids = copy.deepcopy(value), [".".join(value.get("path") or []) or name]
                    by_class = copy.deepcopy(d.get("byClass") or {})
                facts[name] = {"mapping": {"predicate_id": "skos:exactMatch", "object_id": object_ids, "status": "proposed",
                                           "mapping_justification": "semapv:ManualMappingCuration",
                                           **({"comment": d["comment"]} if d.get("comment") else {})}, "value": value,
                               **({"byClass": by_class} if by_class else {})}
                _confirm(facts[name]["mapping"], rid, curated=True)
                unmapped.pop(name, None)
            elif what == "missing":
                facts.pop(name, None)
                unmapped[name] = f"missing data, confirmed by {reviewer.strip()} ({rid})" + (f": {d['comment']}" if d.get("comment") else "")
            else:
                if name not in facts:
                    raise ReviewError(f"fact {name}: the mapping proposes no reading for it")
                block = facts[name]["mapping"]
                if what == "confirm":
                    _confirm(block, rid)
                elif what == "reject":
                    block.update(status="rejected", review=rid)
                else:
                    block["status"] = "proposed"
                    block.pop("review", None)
        else:
            raise ReviewError(f"unknown kind {kind!r} (entity or fact)")
        applied += 1
    if not applied:
        reviews.pop(rid)
    prov = out.setdefault("provenance", {})
    if applied:
        prov["method"] = "generated, reviewed"
    parse_mapping(out)
    docs = schema_documents if schema_documents is not None else proposal.get("schemaDocuments")
    issues = []
    if ruleset is None and isinstance(proposal.get("ruleSetDeclarations"), dict):
        ruleset = proposal["ruleSetDeclarations"]  # advisory here: a RUML run checks again against the rule set itself
    if isinstance(docs, list):
        issues = [{"severity": i.severity, "where": i.where, "message": i.message} for i in check_mapping(out, docs, ruleset)]
    return ReviewResult(out, applied, issues, review_coverage(out, sorted(p_facts)))
