"""Reviewed ontology anchors for twin mappings (engine-independent).

An anchor says: for this Rule JSON entity, a person reviewed the mapping of the legal definition of the same term to an
ontology class (SSSOM, subject = the legal term, object = the ontology term). The anchor contract is the
`odos-rule-alignment` document (format version 0.x), produced from the reviewed SSSOM decisions by
`odos.ontology_mapping.rule_alignment` (semantic ontology mapping work; contract: ontology-anchor-handover.md there,
consumer side: Documentation/ruml-validation.md §5.5). This module does not import the producer: it reads the document.

`resolve` checks every anchor against the rule set and the twin schema and sorts it into one state:

* `confirmed` (a verified anchor): everything is verified, so the entity's classes are preselected with the person's
  ontology review as their provenance. The twin-mapping entry still stays `proposed`: an anchor settles what a term
  means, not how the twin records it, and only a person's review of the twin mapping confirms it. Verifying needs:
  - the twin schema file is the ontology file the person reviewed on (`ontology.sha256` equals the SHA-256 of the
    schema file's bytes). Identical bytes mean identical terms, so the decision's term and definition fingerprints are
    still the ones the person saw, and so is every property cardinality;
  - the alignment names the rule set it was computed for (`ruleSet.document`, optionally `ruleSet.sha256`), and it is
    this one (anchors are never reused for another document);
  - the relation is reusable and read in its own direction: `skos:exactMatch` -> `equivalent`, `skos:narrowMatch` ->
    `subset`; nothing else, and never the other way round;
  - every backing mapping has its review (reviewer, decision time, fingerprints) on this ontology version, comes from a
    definition that applies to the whole document, and agrees with the others and with the entity's `concept`;
  - the class exists in the twin schema's namespace.
* `proposed`: reusable and consistent, but not verifiable here (the schema file's hash is not known, the alignment does
  not name its rule set, or the rules were extracted with another mapping set): the classes are preselected without the
  review as provenance. A warning in `checks` says why.
* rejected, with a `code` and a reason, and the class shown to the reviewer as a pointer only:
  `not_in_rule_set`, `conflict` (the producer found several terms, a disagreeing `concept` or a hierarchy contradiction),
  `contradictory` (the record contradicts itself, a scoped definition was promoted, or `concept` names another term),
  `unconfirmed` (no complete review), `stale` (reviewed on another ontology version or for another rule set version),
  `ontology_version` (the twin schema is another file than the reviewed ontology), `wrong_document`,
  `unknown_class` (the class is not in the twin schema), `invalid` (malformed record).
* `overridden`: a person chose classes for the entity in this request (`entity_classes`); their choice wins.

Hints (`skos:broadMatch`, `closeMatch`, `relatedMatch`, a scoped or uncertain definition, a non-class term) are pointers
for the reviewer and never become classes. A `subset` anchor never claims the entity's whole extension: the objects of
the class are evaluated, other kinds of the entity are not covered, and every consumer must say so (`partial`).

Fact records (`facts.*.mappings[].path`) are hints for the property step only: a property's semantic match says nothing
about its path, unit, cardinality or value table, which the binding step checks against the twin as for any candidate.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from odos.validation.shared.twin_schema import Schema

FORMAT = "odos-rule-alignment"
SUPPORTED_MAJOR = "0"
REUSABLE = {"skos:exactMatch": "equivalent", "skos:narrowMatch": "subset"}
RELATIONS = ("skos:exactMatch", "skos:narrowMatch", "skos:broadMatch", "skos:closeMatch", "skos:relatedMatch")
CLASS_KINDS = ("class", "concept")
FINGERPRINT = re.compile(r"^[0-9a-f]{16}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
DECIDED_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T")
ACCEPTED = ("confirmed", "proposed")


class AnchorContractError(ValueError):
    """The alignment document is not a usable `odos-rule-alignment` document (format, version or structure)."""


def canonical_sha256(value: object) -> str:
    """SHA-256 of a JSON value in canonical form (sorted keys, no spaces, UTF-8): the hash `ruleSet.sha256` names."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def rule_set_document(ruleset: dict) -> str | None:
    doc = ruleset.get("document")
    value = doc.get("id") if isinstance(doc, dict) else doc
    return str(value) if value else None


def parse_alignment(data: object) -> dict:
    """Check the document's frame. Raises AnchorContractError for another format, another major version or a broken
    structure; a malformed single anchor is not an error here (it is rejected by `resolve`)."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise AnchorContractError(f"not an {FORMAT} document")
    version = data.get("version")
    if not isinstance(version, str) or version.split(".")[0] != SUPPORTED_MAJOR:
        raise AnchorContractError(f"{FORMAT} version {version!r} is not supported (major version {SUPPORTED_MAJOR})")
    ontology = data.get("ontology")
    if not isinstance(ontology, dict) or not isinstance(ontology.get("id"), str) or not SHA256.match(str(ontology.get("sha256"))):
        raise AnchorContractError("ontology needs an id and the sha256 of the reviewed ontology file")
    for section in ("entities", "facts"):
        records = data.get(section, {})
        if not isinstance(records, dict) or not all(isinstance(r, dict) for r in records.values()):
            raise AnchorContractError(f"{section} must map names to records")
    rule_set = data.get("ruleSet")
    if rule_set is not None and (not isinstance(rule_set, dict) or not isinstance(rule_set.get("document"), str)
                                 or ("sha256" in rule_set and not SHA256.match(str(rule_set["sha256"])))):
        raise AnchorContractError("ruleSet must name the document (and may give the rule set's canonical sha256)")
    return data


@dataclass(frozen=True)
class Anchor:
    entity: str
    state: str  # confirmed | proposed (accepted) | overridden | a rejection code
    reason: str | None = None
    reuse: str | None = None  # equivalent | subset
    relation: str | None = None
    term_id: str | None = None
    root_class: str | None = None
    classes: tuple[str, ...] = ()
    definitions: tuple[dict, ...] = ()  # provenance: definitionId, term, citation, elementId, scope, link, review
    unverified: tuple[str, ...] = ()  # why an accepted anchor is only proposed

    @property
    def accepted(self) -> bool:
        return self.state in ACCEPTED

    @property
    def partial(self) -> bool:
        return self.reuse == "subset"

    @property
    def review_id(self) -> str | None:
        return f"anchor-{self.definitions[0]['definitionId']}" if self.definitions else None

    def review_entry(self) -> dict:
        """The `reviews` entry of an `odos-twin-mapping` that carries this anchor's review (reviewer and date as the
        contract requires; the rest keeps the decision traceable to the SSSOM mapping set)."""
        d = self.definitions[0]
        r = d["review"]
        return {"reviewer": r["reviewer"], "date": r["decidedAt"][:10],
                "scope": (f"reviewed ontology mapping of the legal definition {d['term']!r} ({d.get('citation') or d['elementId']}): "
                          f"{self.relation} {self.term_id}"),
                "source": FORMAT, "definitionId": d["definitionId"], "termId": self.term_id, "relation": self.relation,
                "decidedAt": r["decidedAt"], "ontologySha256": r["ontologySha256"],
                "objectFingerprint": r["objectFingerprint"], "definitionFingerprint": r["definitionFingerprint"],
                **({"carriedFrom": r["carriedFrom"]} if r.get("carriedFrom") else {})}

    def coverage_note(self) -> str | None:
        if not self.partial:
            return None
        return (f"{self.relation}: the twin class {self.root_class} is narrower than {self.entity}; only its objects are "
                f"evaluated, other kinds of {self.entity} are not covered")

    def as_json(self) -> dict:
        out: dict = {"state": self.state, **({"reason": self.reason} if self.reason else {})}
        if self.reuse:
            out.update(reuse=self.reuse, relation=self.relation, termId=self.term_id, rootClass=self.root_class,
                       classes=list(self.classes), coverage="partial" if self.partial else "full")
        if self.definitions:
            first = self.definitions[0]
            out.update({k: first.get(k) for k in ("definitionId", "elementId", "citation", "scope", "link", "review")},
                       definitions=[dict(d) for d in self.definitions])
        if self.unverified:
            out["unverified"] = list(self.unverified)
        if self.accepted and self.review_id:
            out["reviewId"] = self.review_id if self.state == "confirmed" else None
        return out


@dataclass
class AnchorSet:
    alignment_sha256: str
    ontology: dict
    rule_set: dict | None
    schema_sha256: str | None
    anchors: dict[str, Anchor] = field(default_factory=dict)  # every entity record, by state
    hints: dict[str, list[dict]] = field(default_factory=dict)  # entity -> pointers for the reviewer (never classes)
    fact_hints: dict[str, list[dict]] = field(default_factory=dict)  # fact -> property paths of reviewed mappings
    checks: list[dict] = field(default_factory=list)

    def accepted(self) -> dict[str, Anchor]:
        return {n: a for n, a in sorted(self.anchors.items()) if a.accepted}

    def counts(self) -> dict:
        states: dict[str, int] = {}
        for a in self.anchors.values():
            states[a.state] = states.get(a.state, 0) + 1
        return {"entities": len(self.anchors), **dict(sorted(states.items())),
                "partial": sum(1 for a in self.anchors.values() if a.accepted and a.partial),
                "hints": sum(len(v) for v in self.hints.values()), "factHints": sum(len(v) for v in self.fact_hints.values())}

    def configuration(self) -> dict:
        return {"format": FORMAT, "alignmentSha256": self.alignment_sha256, "ontology": self.ontology,
                "ruleSet": self.rule_set, "schemaSha256": self.schema_sha256, "counts": self.counts()}

    def as_json(self) -> dict:
        return {"entities": {n: a.as_json() for n, a in sorted(self.anchors.items())},
                "hints": self.hints, "factHints": self.fact_hints}


def _local(term_id: str) -> str:
    return re.split(r"[#/]", term_id.rstrip("/#"))[-1]


def _review_problem(review: object, sha: str) -> tuple[str, str] | None:
    if not isinstance(review, dict):
        return "unconfirmed", "the mapping has no review"
    if not (isinstance(review.get("reviewer"), str) and review["reviewer"].strip()
            and isinstance(review.get("decidedAt"), str) and DECIDED_AT.match(review["decidedAt"])):
        return "unconfirmed", "the review has no reviewer or decision time"
    if not all(isinstance(review.get(k), str) and FINGERPRINT.match(review[k]) for k in ("objectFingerprint", "definitionFingerprint")):
        return "unconfirmed", "the review has no term and definition fingerprints"
    if review.get("ontologySha256") != sha:
        return "stale", "the decision was made on another ontology version than the one this alignment names"
    return None


def _hint(entity_record: dict, m: dict, d: dict, schema: Schema, why: str | None = None) -> dict:
    term = m.get("termId") or ""
    return {"relation": m.get("relation"), "termId": term, "curie": m.get("curie"), "label": m.get("label"),
            "class": schema.local_name(term) if isinstance(term, str) else None, "why": why or m.get("why"),
            "definitionId": d.get("definitionId"), "citation": d.get("citation"), "link": d.get("link")}


def _check_entity(name: str, record: dict, ruleset_entities: dict, sha: str, schema: Schema,
                  local_names: bool = False) -> tuple[Anchor, list[dict]]:
    """The anchor of one entity record (state, classes not yet carved) and its hint pointers."""
    definitions = record.get("definitions")
    if not isinstance(definitions, list) or not all(isinstance(d, dict) and isinstance(d.get("mappings"), list) for d in definitions):
        return Anchor(name, "invalid", "the record has no list of definitions with mappings"), []
    hints = [_hint(record, m, d, schema) for d in definitions for m in d["mappings"]
             if isinstance(m, dict) and m.get("reuse") == "hint"]
    if name not in ruleset_entities:
        return Anchor(name, "not_in_rule_set", "the rule set has no such entity"), hints
    if record.get("conflicts"):
        kinds = sorted({str(c.get("kind")) for c in record["conflicts"] if isinstance(c, dict)})
        return Anchor(name, "conflict", f"the alignment reports a conflict ({', '.join(kinds) or 'unspecified'})"), hints
    reuse = record.get("reuse")
    if reuse is None:
        return Anchor(name, "no_reuse", "no reviewed mapping can be reused for this entity" + ("; see the hints" if hints else "")), hints
    if not isinstance(reuse, dict) or reuse.get("relation") not in RELATIONS or not isinstance(reuse.get("termId"), str):
        return Anchor(name, "invalid", "reuse needs a relation and a termId"), hints
    relation, term_id = reuse["relation"], reuse["termId"]
    if REUSABLE.get(relation) != reuse.get("reuse"):
        return Anchor(name, "contradictory", f"{relation} cannot be reused as {reuse.get('reuse')!r} "
                                             f"(exactMatch is equivalent, narrowMatch is a subset, everything else a hint)"), hints
    backing: list[dict] = []
    for d in definitions:
        for m in d["mappings"]:
            if not isinstance(m, dict) or m.get("reuse") == "hint":
                continue
            if (m.get("termId"), m.get("relation"), m.get("reuse")) != (term_id, relation, reuse["reuse"]):
                return Anchor(name, "contradictory", "the definitions' reusable mappings disagree with the entity's reuse"), hints
            scope = d.get("scope") or {}
            if scope.get("governsElementId") is not None or scope.get("kind") not in (None, "document"):
                return Anchor(name, "contradictory", "a definition that governs part of the document only is offered for reuse"), hints
            if m.get("kind") not in CLASS_KINDS:
                return Anchor(name, "invalid", f"a {m.get('kind')} term does not name the objects of an entity"), hints
            if problem := _review_problem(m.get("review"), sha):
                return Anchor(name, problem[0], problem[1]), hints
            backing.append({"definitionId": d.get("definitionId"), "term": d.get("term"), "citation": d.get("citation"),
                            "elementId": d.get("elementId"), "scope": d.get("scope"), "link": d.get("link"),
                            "review": dict(m["review"])})
    if not backing or not all(isinstance(b["definitionId"], str) and b["definitionId"] and isinstance(b["elementId"], str)
                              for b in backing):
        return Anchor(name, "contradictory" if not backing else "invalid",
                      "reuse is not backed by a reviewed mapping" if not backing else "a definition lacks its id or element"), hints
    backing.sort(key=lambda b: b["definitionId"])
    concept = (ruleset_entities.get(name) or {}).get("concept")
    if concept and (concept != term_id or relation != "skos:exactMatch"):
        return Anchor(name, "contradictory", f"the entity's concept {concept} disagrees with the reviewed {relation} {term_id}"), hints
    root = schema.local_name(term_id) or (_local(term_id) if local_names else None)
    if root is None or root not in schema.classes:
        why = (f"{term_id} is not in the twin schema's namespace {schema.namespace}"
               if not local_names and not term_id.startswith(schema.namespace) else f"{_local(term_id)} is not a class of the twin schema")
        return Anchor(name, "unknown_class", why, reuse["reuse"], relation, term_id, None, (), tuple(backing)), hints
    return Anchor(name, "confirmed", None, reuse["reuse"], relation, term_id, root, (), tuple(backing)), hints


def resolve(alignment: object, ruleset: dict, schema_documents: list[dict], *, schema_sha256: str | None = None,
            entity_classes: dict[str, list[str]] | None = None, inferred: bool = False) -> AnchorSet:
    """The anchors of `alignment` for `ruleset` on the twin schema (see the module docstring). `schema_sha256`: the
    SHA-256 of the schema file's bytes as received (None when it is not known, e.g. a schema inferred from the
    instances: then no anchor is confirmed). `entity_classes`: the classes a person chose in this request (they win).
    `inferred`: the schema was inferred from the instances; it has no namespace of its own, so classes are found by their
    local names (such anchors are never confirmed: there is no schema file to compare)."""
    data = parse_alignment(alignment)
    schema = Schema(schema_documents)
    ontology = {k: data["ontology"].get(k) for k in ("id", "version", "sha256")}
    sha = ontology["sha256"]
    out = AnchorSet(canonical_sha256(data), ontology, data.get("ruleSet"), schema_sha256)

    def check(message: str, severity: str = "warning") -> None:
        out.checks.append({"severity": severity, "where": "anchors", "message": message})

    # what holds for every anchor of the document
    blocked: tuple[str, str] | None = None
    unverified: list[str] = []
    if inferred:
        schema_sha256 = None
    if schema_sha256 is None:
        unverified.append("the twin schema file's hash is not known, so it cannot be compared with the reviewed ontology")
    elif schema_sha256 != sha:
        blocked = ("ontology_version", f"the twin schema (sha256 {schema_sha256[:12]}…) is not the ontology file the "
                                       f"mappings were reviewed on (sha256 {sha[:12]}…); a person decides")
    document = rule_set_document(ruleset)
    rule_set = data.get("ruleSet")
    if rule_set is None:
        unverified.append("the alignment does not name the rule set it was computed for")
    elif rule_set["document"] != document:
        blocked = blocked or ("wrong_document", f"the alignment belongs to the document {rule_set['document']!r}, not {document!r}")
    elif "sha256" in rule_set and rule_set["sha256"] != canonical_sha256(ruleset):
        blocked = blocked or ("stale", "the alignment was computed for another version of this rule set")
    theirs = data.get("mappingSetId") or (rule_set or {}).get("mappingSetId")
    ours = ((ruleset.get("_generation") or {}).get("ontologyMapping") or {}).get("mappingSetId") if isinstance(ruleset.get("_generation"), dict) else None
    if theirs and ours and theirs != ours:
        unverified.append(f"the rules were extracted with the mapping set {ours}, the alignment uses {theirs}")
    if blocked:
        check(f"Reviewed anchors are not applied: {blocked[1]}.")
    for reason in unverified:
        check(f"Reviewed anchors are proposed, not confirmed: {reason}.")

    entities = ruleset.get("entities") or {}
    chosen = entity_classes or {}
    for name, record in sorted(data.get("entities", {}).items()):
        anchor, hints = _check_entity(name, record, entities, sha, schema, inferred)
        if anchor.state == "confirmed":
            if blocked:
                anchor = Anchor(name, blocked[0], blocked[1], anchor.reuse, anchor.relation, anchor.term_id, anchor.root_class,
                                (), anchor.definitions)
            elif name in chosen:
                anchor = Anchor(name, "overridden", "a person chose the classes for this entity in this request",
                                anchor.reuse, anchor.relation, anchor.term_id, anchor.root_class, (), anchor.definitions)
            elif unverified:
                anchor = Anchor(name, "proposed", None, anchor.reuse, anchor.relation, anchor.term_id, anchor.root_class,
                                (), anchor.definitions, tuple(unverified))
        if not anchor.accepted and anchor.term_id and anchor.state not in ("no_reuse", "overridden"):
            m = {"relation": anchor.relation, "termId": anchor.term_id}
            hints = [*hints, _hint(record, m, anchor.definitions[0] if anchor.definitions else {}, schema,
                                   f"not applied ({anchor.state}): {anchor.reason}")]
        out.anchors[name] = anchor
        if hints:
            out.hints[name] = hints

    # class sets: the anchored class and its subclasses, without the subtrees another anchor claims more specifically
    roots = {n: a.root_class for n, a in out.anchors.items() if a.accepted and a.root_class}
    for name, root in roots.items():
        mine = {root} | schema.subclasses(root)
        for other_name, other in roots.items():
            if other_name != name and other != root and other in mine:
                mine -= {other} | schema.subclasses(other)
        a = out.anchors[name]
        out.anchors[name] = Anchor(a.entity, a.state, a.reason, a.reuse, a.relation, a.term_id, a.root_class,
                                   tuple(sorted(mine)), a.definitions, a.unverified)

    for fact, record in sorted(data.get("facts", {}).items()):
        owner = out.anchors.get(fact.split(".", 1)[0])
        if owner is None or not owner.accepted:
            continue
        found: list[dict] = []
        for d in record.get("definitions") or []:
            for m in (d.get("mappings") or []) if isinstance(d, dict) else []:
                path = m.get("path") if isinstance(m, dict) else None
                if (m.get("reuse") in ("equivalent", "subset") and isinstance(path, list) and path
                        and all(isinstance(p, str) and p for p in path) and not _review_problem(m.get("review"), sha)):
                    found.append({"path": list(path), "relation": m.get("relation"), "termId": m.get("termId"),
                                  "definitionId": d.get("definitionId"), "citation": d.get("citation"),
                                  "reviewer": m["review"]["reviewer"]})
        if found:
            out.fact_hints[fact] = found
    return out


def summarize_mapping(mapping: dict) -> dict:
    """For a validation result (any engine): the entities a reviewed ontology anchor preselected and a person then
    confirmed in the twin mapping (`provenance.anchors`: entity -> the anchor's review; the confirming review is the
    person's), and the partial ones (narrower class: other kinds of the entity are not evaluated)."""
    reviews = mapping.get("reviews") or {}
    provenance = mapping.get("provenance")
    found = provenance.get("anchors") if isinstance(provenance, dict) else None
    preselected: dict = found if isinstance(found, dict) else {}
    anchored, partial = {}, {}
    for name, entry in sorted((mapping.get("entities") or {}).items()):
        block = entry.get("mapping") or {} if isinstance(entry, dict) else {}
        confirmed = block.get("status") == "confirmed"
        anchor = reviews.get(preselected.get(name))
        if confirmed and isinstance(anchor, dict) and anchor.get("source") == FORMAT:
            by = reviews.get(block.get("review")) or {}
            anchored[name] = {"review": preselected[name], "reviewer": anchor.get("reviewer"), "date": anchor.get("date"),
                              "relation": anchor.get("relation"), "termId": anchor.get("termId"),
                              "definitionId": anchor.get("definitionId"), "ontologySha256": anchor.get("ontologySha256"),
                              "confirmedBy": by.get("reviewer"), "confirmedOn": by.get("date")}
        if confirmed and block.get("predicate_id") == "skos:narrowMatch":
            partial[name] = entry.get("note") or "narrower class: other kinds of this entity are not evaluated"
    return {"anchoredEntities": anchored, "partialEntities": partial}
