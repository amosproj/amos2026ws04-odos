"""Reuse of reviewed definition mappings for the entities and facts of an extracted Rule JSON 3.0 rule set.

A legal definition fixes what a term means within its scope. A Rule JSON entity or fact named after a defined term
therefore means that term, and the mappings a reviewer accepted for the definition carry over to it without a second
review, as far as they are sound for evaluating rules:

* `skos:exactMatch` to a class or concept: the class is the entity (`reuse: equivalent`);
* `skos:narrowMatch` to a class or concept: every object of the class is one of the entity's objects
  (`reuse: subset`), so the entity's rules can be evaluated for those objects; other kinds of the entity are not
  covered. The relation stays narrowMatch: nothing is promoted to equivalence;
* every other case is a hint for the binding review and is never a binding:
  - a broader class (`skos:broadMatch`) also holds objects that the legal term excludes; a restriction is needed;
  - close and related matches are not the same thing;
  - a property or enumeration does not name the objects of an entity;
  - for a fact, even an exact match says nothing about the path, unit or value table. Those come from the binding
    step, which checks them against the twin.

A link needs a definition that applies to the whole document and has no doubt about its meaning
(`llm_context.MEANING_UNCERTAINTY`). The link is made by name (same stemmed words), or by a `definition` rule of the
rule set that cites the definition's element. Rejected, pending, unmappable and outdated decisions never get this far:
the input is `llm_context.applicable_entries`.

Contradictions are reported, and the reuse is then withheld:
* one entity reaches different terms through several definitions;
* the entity's `concept` names another term;
* `is` says that an entity is a kind of another, but the ontology does not place its term below the other's.

Two entities reusing one term are reported too, because a twin binding has to share the term between them explicitly.

The result names ontology terms. The consumer (`validation/shared/anchors.py`, used by the twin-mapping generator) turns
the reusable ones into twin classes (the term's class and its subclasses); paths, units, filters and aggregations are not
decided here. The contract with the consumer is Documentation/ontology-mapping.md, section 9.

Identity (version 0.2). The document names the rule set it was computed for, so that the consumer can confirm the
reviewed anchors instead of only proposing them (conventions fixed by the consumer, `validation/shared/anchors.py` of the
RUML work):
* `ruleSet.document`: the rule set's `document.id` (`rule_set_document`);
* `ruleSet.sha256`: SHA-256 of the rule set exactly as given to `align`, as canonical JSON: sorted keys, separators `,`
  and `:` without spaces, UTF-8 without ASCII escaping (`canonical_sha256`). The rule set is hashed as a whole,
  `_generation` included: another export of the rules is another rule set;
* `mappingSetId`: the mapping set the reviewed decisions belong to, as the SSSOM export and
  `_generation.ontologyMapping.mappingSetId` of the rules name it. The consumer compares it with the one the rules were
  extracted with.
A rule set without a document id has no identity and is refused; a mapping set that does not belong to the ontology is
refused too (`RuleSetIdentityError`).

`alignment_for` computes the alignment of a job's reviewed mappings for a rule set the caller gives, from one read of
the mapping state: the twin-mapping step calls it with exactly the rule set it uses, so the identity always matches.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from pathlib import Path

from odos.ontology_mapping import store
from odos.ontology_mapping.llm_context import MEANING_UNCERTAINTY, _defined_by, _same_name, applicable_entries, stored_definitions
from odos.ontology_mapping.model import Decision, Ontology

FORMAT, VERSION = "odos-rule-alignment", "0.2"  # 0.2 adds `ruleSet` and `mappingSetId` to 0.1; the contract is in Documentation/ontology-mapping.md, section 9
REUSABLE = {"skos:exactMatch": "equivalent", "skos:narrowMatch": "subset"}
CLASS_KINDS = ("class", "concept")
FACT_KINDS = ("property", "enum", "enum_value")
MAPPING_SET_PREFIX = "urn:odos:mapping-set:"  # `store._mapping_set_id`: urn:odos:mapping-set:<job>:<first 16 hex of the ontology sha256>


class RuleSetIdentityError(ValueError):
    """The rule set or the mapping set cannot be named consistently, so no alignment is made for them."""


def canonical_sha256(value: object) -> str:
    """SHA-256 of a JSON value in the canonical form the consumer expects for `ruleSet.sha256`."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def rule_set_document(rules: dict) -> str | None:
    """The rule set's document id (`document.id`, or `document` when it is a plain string)."""
    document = rules.get("document")
    value = document.get("id") if isinstance(document, dict) else document
    return str(value) if isinstance(value, str) and value.strip() else None


def rule_set_identity(rules: dict) -> dict:
    """`{document, sha256}` of `rules`: what the consumer compares with the rule set it is given. Raises
    RuleSetIdentityError when the rule set names no document."""
    document = rule_set_document(rules)
    if document is None:
        raise RuleSetIdentityError("the rule set names no document (document.id); an alignment can only be confirmed for a "
                                   "rule set it identifies")
    return {"document": document, "sha256": canonical_sha256(rules)}


def _check_mapping_set(mapping_set_id: str, ontology: Ontology) -> None:
    if not isinstance(mapping_set_id, str) or not mapping_set_id.strip():
        raise RuleSetIdentityError("mapping_set_id must be a non-empty string")
    if mapping_set_id.startswith(MAPPING_SET_PREFIX) and mapping_set_id.rsplit(":", 1)[-1] != ontology.sha256[:16]:
        raise RuleSetIdentityError(
            f"the mapping set {mapping_set_id} was made for another ontology file than the one given "
            f"(sha256 {ontology.sha256[:16]}…): its decisions do not belong to this ontology")


def _facts_in(node, out: set[str]) -> set[str]:
    if isinstance(node, dict):
        if isinstance(node.get("fact"), str):
            out.add(node["fact"].lstrip("$"))
        for value in node.values():
            _facts_in(value, out)
    elif isinstance(node, list):
        for value in node:
            _facts_in(value, out)
    return out


def _doubt(entry: dict) -> str | None:
    if entry["scope"].get("governsElementId") is not None:
        return "the definition applies to a part of the document only"
    if set(entry.get("uncertainty") or ()) & MEANING_UNCERTAINTY or entry.get("validation") == "ambiguous":
        return "the definition is marked as uncertain"
    return None


def _link(names: list[str], rules: dict, defines: str, entries: list[dict]) -> list[tuple[dict, str]]:
    found: dict[str, tuple[dict, str]] = {}
    for entry in entries:
        if any(_same_name(n, entry["names"]) for n in names if n):
            found[entry["definitionId"]] = (entry, "same name")
    for rule in rules.get("rules") or []:
        if rule.get("type") == "definition" and rule.get("defines") == defines:
            for entry in _defined_by(rule, entries):
                found.setdefault(entry["definitionId"], (entry, f"definition rule {rule['id']}"))
    return list(found.values())


def _ancestors(ontology: Ontology) -> dict[str, set[str]]:
    parents = {t.id: set(t.parents) for t in ontology.terms}
    memo: dict[str, set[str]] = {}

    def up(term_id: str, seen: frozenset = frozenset()) -> set[str]:
        if term_id not in memo:
            out: set[str] = set()
            for p in parents.get(term_id, ()):
                if p not in seen:
                    out |= {p, *up(p, seen | {term_id})}
            memo[term_id] = out
        return memo[term_id]

    return {t: up(t) for t in parents}


def align(rules: dict, entries: list[dict], ontology: Ontology, decisions: list[Decision] | None = None, *,
          mapping_set_id: str | None = None) -> dict:
    """The reviewed definition mappings each entity and fact of `rules` can reuse (see the module docstring).
    `rules` is hashed as given (it is not changed): pass exactly the rule set the consumer will receive. `mapping_set_id`:
    the mapping set of the decisions (`OntologyContext.mappingSetId`); without it the document has no `mappingSetId`.
    Raises RuleSetIdentityError for a rule set without a document id and for a mapping set of another ontology."""
    identity = rule_set_identity(rules)
    if mapping_set_id is not None:
        _check_mapping_set(mapping_set_id, ontology)
    terms = ontology.by_id()
    above = _ancestors(ontology)
    reviewed = {(d.definitionId, d.objectId): d for d in decisions or [] if d.status == "accepted"}
    entities = rules.get("entities") or {}

    def mapping(entry: dict, m: dict, wanted: tuple[str, ...], doubt: str | None) -> dict:
        term, relation = m["ontologyTerm"], m["relation"]
        why: str | None
        if doubt:
            reuse, why = "hint", doubt
        elif term["kind"] not in wanted:
            reuse, why = "hint", f"a {term['kind']} term"
        else:
            reuse = REUSABLE.get(relation, "hint")
            why = None if reuse != "hint" else f"{relation} is not the same thing"
        d = reviewed.get((entry["definitionId"], term["id"]))
        return {"relation": relation, "termId": term["id"], "curie": term["curie"], "kind": term["kind"],
                "label": term["label"], "reuse": reuse, **({"why": why} if why else {}),
                **({"review": {"reviewer": d.reviewer, **({"approval": "automatic"} if d.approval == "automatic" else {}), "decidedAt": d.decidedAt, "ontologySha256": d.ontologySha256,
                               "objectFingerprint": d.objectFingerprint, "definitionFingerprint": d.definitionFingerprint,
                               **({"carriedFrom": d.carriedFrom} if d.carriedFrom else {})}} if d else {})}

    def linked(names: list[str], defines: str, wanted: tuple[str, ...]) -> list[dict]:
        out = []
        for entry, how in _link(names, rules, defines, entries):
            doubt = _doubt(entry)
            out.append({"definitionId": entry["definitionId"], "term": entry["term"], "citation": entry.get("citation"),
                        "elementId": entry["elementId"], "scope": entry["scope"], "link": how,
                        "mappings": [mapping(entry, m, wanted, doubt) for m in entry["mappings"]]})
        return out

    result: dict = {"format": FORMAT, "version": VERSION,
                    "ontology": {"id": ontology.id, "version": ontology.version, "sha256": ontology.sha256},
                    "ruleSet": identity, **({"mappingSetId": mapping_set_id} if mapping_set_id is not None else {}),
                    "entities": {}, "facts": {}}
    for name, entity in sorted(entities.items()):
        definitions = linked([name, entity.get("label", "")], name, CLASS_KINDS)
        reusable = {(m["termId"], m["reuse"], m["relation"]) for d in definitions for m in d["mappings"] if m["reuse"] != "hint"}
        record: dict = {"definitions": definitions, "reuse": None, "conflicts": []}
        if len({t for t, _, _ in reusable}) > 1:
            record["conflicts"].append({"kind": "several_terms", "terms": sorted({t for t, _, _ in reusable})})
        elif reusable:
            term_id, reuse, relation = next(iter(reusable))
            record["reuse"] = {"termId": term_id, "reuse": reuse, "relation": relation}
        concept = entity.get("concept")
        if concept and record["reuse"] and concept != record["reuse"]["termId"]:
            record["conflicts"].append({"kind": "concept_disagrees", "concept": concept})
        if definitions or concept:
            result["entities"][name] = record

    for name, record in result["entities"].items():  # the `is` hierarchy against the ontology's
        parent = entities[name].get("is")
        mine, theirs = record["reuse"], (result["entities"].get(parent) or {}).get("reuse")
        if mine and theirs and mine["termId"] != theirs["termId"] and theirs["termId"] not in above.get(mine["termId"], set()):
            record["conflicts"].append({"kind": "hierarchy", "parent": parent, "parentTerm": theirs["termId"]})
    for record in result["entities"].values():
        if record["conflicts"]:
            record["reuse"] = None
    users = defaultdict(list)
    for name, record in result["entities"].items():
        if record["reuse"]:
            users[record["reuse"]["termId"]].append(name)
    for term_id, names in users.items():
        for name in names if len(names) > 1 else ():
            result["entities"][name]["sharedWith"] = sorted(set(names) - {name})

    used = _facts_in(rules.get("rules") or [], set()) | _facts_in(rules.get("scopes") or [], set())
    for name, fact in sorted((rules.get("facts") or {}).items()):
        owner, _, prop = name.rpartition(".")
        definitions = linked([prop, fact.get("label", "")], name, FACT_KINDS)
        if not definitions:
            continue
        cls = (result["entities"].get(owner) or {}).get("reuse")
        for d in definitions:
            for m in d["mappings"]:
                term = terms.get(m["termId"])
                if m["reuse"] != "hint" and cls and term and term.owner and term.owner in {cls["termId"], *above.get(cls["termId"], set())}:
                    m["path"] = [term.localName.rsplit("/", 1)[-1]]  # a property of the class (own or inherited)
        result["facts"][name] = {"definitions": definitions, "readByRules": name in used}

    entity_records = result["entities"].values()
    result["summary"] = {
        "entities": len(entities), "facts": len(rules.get("facts") or {}),
        "entitiesLinked": sum(bool(r["definitions"]) for r in entity_records),
        "entitiesReusable": sum(bool(r["reuse"]) for r in entity_records),
        "entitiesWithConflicts": sum(bool(r["conflicts"]) for r in entity_records),
        "factsLinked": len(result["facts"]),
        "factsWithReusableSemantics": sum(any(m["reuse"] != "hint" for d in f["definitions"] for m in d["mappings"])
                                          for f in result["facts"].values())}
    return result


def alignment_for(directory: Path, rules: dict) -> dict | None:
    """The alignment of a job's reviewed ontology mappings for exactly `rules` (pass the rule set the consumer receives),
    from one read of the mapping state, with its mapping set. None when the job has no ontology. Only accepted decisions
    that still apply are reused (none while the definitions are not current; `summary.definitionsState` says why).
    Raises store.MappingError when the stored mapping cannot be read and RuleSetIdentityError for rules without a
    document id. Reads only: no extraction, no write, no model."""
    state, ontology = store.read(Path(directory))
    if state is None or ontology is None:
        return None
    decisions = [Decision.model_validate(d) for d in state.get("decisions", [])]
    definitions, definitions_state = stored_definitions(Path(directory))
    accepted = [d for d in decisions if d.status == "accepted"]
    entries = applicable_entries(accepted, ontology, definitions) if definitions is not None else []
    result = align(rules, entries, ontology, decisions, mapping_set_id=state["mappingSetId"])
    result["summary"]["definitionsState"] = definitions_state
    return result
