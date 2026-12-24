"""SSSOM (Simple Standard for Sharing Ontological Mappings, https://mapping-commons.github.io/sssom/) export of a job's
mapping set: a TSV file with an embedded YAML metadata block (`#`-prefixed lines), and a structural validator.

Subject: the legal definition (`odosdef:<definition id>`); object: the ontology term (its CURIE in the ontology's
namespace). The predicate says how the ontology term relates to the legal term: `skos:broadMatch` the ontology term is
broader, `skos:narrowMatch` it is narrower. `mapping_justification` says who established a pair: a person who chose the term
or its relation (`semapv:ManualMappingCuration`), a person who approved or rejected a suggestion as it was
(`semapv:MappingReview`), both with the reviewer, or the matcher alone (`semapv:LexicalMatching`, without a reviewer); a
rejected pair is a negated mapping (`predicate_modifier: Not`); a definition the reviewer found no fitting term for is
mapped to `sssom:NoTermFound` (with `skos:relatedMatch`, the weakest relation: not even a related term). Decisions
made on an earlier version of the definition or of the ontology term are left out: they are not part of the current
set. Pending machine candidates are exported only on request, with their score and how it was computed:
`semapv:LexicalSimilarityThresholdMatching`, or `semapv:CompositeMatching` when the ontology structure contributed. `confidence` is never written: the
scores are not calibrated probabilities. ODOS-specific facts (legal citation, scope, ambiguity, review history) stay
in the internal JSON export; SSSOM carries what the standard defines.

SSSOM records which terms correspond. It is neither a rule language nor a digital twin data binding.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date

from odos.ontology_mapping.matching import MATCHER_VERSION
from odos.ontology_mapping.model import Decision, Ontology, OntologyTerm
from odos.ontology_mapping.store import outdated, suggestions_stale

SSSOM_VERSION = "1.0"
LICENSE_ENV = "ODOS_SSSOM_LICENSE"
UNSPECIFIED_LICENSE = "https://w3id.org/sssom/license/unspecified"
BUILTIN = {"skos": "http://www.w3.org/2004/02/skos/core#", "semapv": "https://w3id.org/semapv/vocab/",
           "owl": "http://www.w3.org/2002/07/owl#", "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
           "xsd": "http://www.w3.org/2001/XMLSchema#", "sssom": "https://w3id.org/sssom/"}
NO_TERM_FOUND = "sssom:NoTermFound"
PREDICATES = {"skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "skos:relatedMatch"}
JUSTIFICATIONS = {"semapv:ManualMappingCuration", "semapv:MappingReview", "semapv:LexicalMatching", "semapv:LexicalSimilarityThresholdMatching",
                  "semapv:CompositeMatching", "semapv:StructuralMatching", "semapv:UnspecifiedMatching"}
# the sources and the tool are the same for every mapping of a set: they are written once, in the metadata block
COLUMNS = ["subject_id", "subject_label", "predicate_id", "predicate_modifier", "object_id", "object_label", "object_type",
           "mapping_justification", "mapping_date", "reviewer_label", "similarity_score", "similarity_measure",
           "subject_match_field", "object_match_field", "match_string", "comment"]
REQUIRED = ("subject_id", "predicate_id", "object_id", "mapping_justification")
SIMILARITY_MEASURE = ("ODOS staged matcher: max(normalized label equality, token/character-trigram Dice, documented names, description, "
                      "definition text) + structural evidence")
AUTOMATIC = "Accepted automatically: equal names, supported by the description or the structure of the ontology; not reviewed by a person."
_CURIE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*:[^\s]*$")
_MATCH_FIELDS = {"label": "rdfs:label", "local_name": "rdfs:label", "synonym": "skos:altLabel",
                 "description_lead_term": "rdfs:comment", "description_gloss": "rdfs:comment", "description": "rdfs:comment"}
_SUBJECT_FIELDS = {"term": "rdfs:label", "citation_form": "rdfs:label", "alias": "skos:altLabel", "definition_text": "skos:definition"}


def _object_type(term: OntologyTerm, ontology: Ontology) -> str:
    if term.kind == "class":
        return "owl class"
    if term.kind == "concept":
        return "skos concept"
    if term.kind == "enum":
        return "rdfs datatype"
    if term.kind == "enum_value":
        return "owl named individual"
    ranges = ontology.by_id()
    return "owl object property" if term.range in ranges else "owl data property" if term.range else "rdf property"


def _clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return re.sub(r"[\t\r\n]+", " ", str(value)).strip()


def records(state: dict, ontology: Ontology, definitions: dict, *, include_candidates: bool = False) -> tuple[list[dict], dict]:
    """(rows, curie map) of the mapping set: every accepted and rejected decision, and on request the pending
    candidates. Rows are sorted by subject, object and predicate."""
    terms = ontology.by_id()
    legal_sha = _legal_sha(definitions)
    by_definition = {d["id"]: d for d in definitions.get("definitions", [])}
    curie_map = {"odosdef": f"urn:odos:definitions:{legal_sha[:16]}:", "odosdoc": "urn:odos:legal-json:",
                 "odosonto": "urn:odos:ontology:", "skos": BUILTIN["skos"], "semapv": BUILTIN["semapv"]}
    namespaces = dict(ontology.namespaces)
    rows: list[dict] = []
    suggestions = {s["definitionId"]: s for s in state.get("suggestions", [])}

    def obj(object_id: str) -> dict:
        term = terms[object_id]
        prefix = term.curie.split(":", 1)[0]
        if prefix in namespaces:
            curie_map[prefix] = namespaces[prefix]
        return {"object_id": term.curie, "object_label": term.label, "object_type": _object_type(term, ontology)}

    decided: set[tuple[str, str]] = set()
    for raw in state.get("decisions", []):
        d = Decision.model_validate(raw)
        if outdated(d, ontology, definitions):
            continue  # made on another version of the definition or term: not part of the current set
        candidate = next((c for c in suggestions.get(d.definitionId, {}).get("candidates", []) if c["objectId"] == d.objectId), None)
        automatic = d.approval == "automatic"
        as_suggested = d.origin == "suggestion" and candidate is not None and candidate["suggestedPredicate"] == d.predicate
        subject = {"subject_id": f"odosdef:{d.definitionId}", "subject_label": by_definition[d.definitionId]["term"]["original"],
                   "mapping_justification": "semapv:LexicalMatching" if automatic else "semapv:MappingReview" if as_suggested
                   else "semapv:ManualMappingCuration", "mapping_date": d.decidedAt[:10], "reviewer_label": "" if automatic else d.reviewer,
                   "comment": " ".join(x for x in (AUTOMATIC if automatic else d.comment, _scope_note(by_definition[d.definitionId])) if x)}
        if d.objectId is None:  # the reviewer found no fitting term
            curie_map["sssom"] = BUILTIN["sssom"]
            rows.append({**subject, "predicate_id": "skos:relatedMatch", "object_id": NO_TERM_FOUND})
            continue
        decided.add((d.definitionId, d.objectId))
        rows.append({**subject, "predicate_id": d.predicate or "skos:relatedMatch", "predicate_modifier": "Not" if d.status == "rejected" else "",
                     **obj(d.objectId), "similarity_score": candidate["score"] if candidate else None,
                     "similarity_measure": SIMILARITY_MEASURE if candidate else ""})
    if include_candidates and not suggestions_stale(state, definitions):  # candidates of other definitions are not offered
        for definition_id, suggestion in suggestions.items():
            if definition_id not in by_definition:
                continue
            for c in suggestion.get("candidates", []):
                if (definition_id, c["objectId"]) in decided or c["objectId"] not in terms:
                    continue
                best = max(c["evidence"], key=lambda e: e["score"])
                structural = any(e["stage"] == "structural" for e in c["evidence"])
                rows.append({"subject_id": f"odosdef:{definition_id}", "subject_label": by_definition[definition_id]["term"]["original"],
                             "predicate_id": c["suggestedPredicate"], "predicate_modifier": "", **obj(c["objectId"]),
                             "mapping_justification": "semapv:CompositeMatching" if structural else "semapv:LexicalSimilarityThresholdMatching",
                             "mapping_date": (state.get("generatedAt") or "")[:10], "similarity_score": c["score"],
                             "similarity_measure": SIMILARITY_MEASURE,
                             "subject_match_field": _SUBJECT_FIELDS.get(best.get("subjectField") or "", ""),
                             "object_match_field": _MATCH_FIELDS.get(best.get("objectField") or "", ""),
                             "match_string": best.get("matched") or "",
                             "comment": " ".join(x for x in ("Machine candidate, not reviewed. Evidence: " + "; ".join(
                                 sorted({e["measure"] for e in c["evidence"]})) + ".", _scope_note(by_definition[definition_id])) if x)})
    rows.sort(key=lambda r: (r["subject_id"], r["object_id"], r["predicate_id"], r.get("predicate_modifier", "")))
    return rows, dict(sorted(curie_map.items()))


def _scope_note(definition: dict) -> str:
    """A definition for a part of the document only: the mapping holds for the term in that part."""
    governs = (definition.get("scope") or {}).get("governsElementId")
    return f"The definition applies only to {governs}." if governs else ""


def _legal_sha(definitions: dict) -> str:
    return definitions.get("legalJsonSha256") or "unknown"


def metadata(state: dict, ontology: Ontology, definitions: dict, curie_map: dict, rows: list[dict]) -> dict:
    legal_sha = _legal_sha(definitions)
    version = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return {"curie_map": curie_map, "mapping_set_id": state["mappingSetId"], "mapping_set_version": version,
            "mapping_set_title": f"Legal definitions to {ontology.title}",
            "mapping_set_description": "Correspondences between the definitions of one legal document (subject) and the terms of one "
                                       "ontology (object), created with ODOS. mapping_justification tells mappings a person "
                                       "established or reviewed from those accepted automatically. A mapping is not a legal "
                                       "interpretation and not an executable rule.",
            "license": os.environ.get(LICENSE_ENV, "").strip() or UNSPECIFIED_LICENSE, "sssom_version": SSSOM_VERSION,
            "mapping_tool": "odos.ontology_mapping", "mapping_tool_version": MATCHER_VERSION,
            "subject_source": f"odosdoc:{legal_sha}", "subject_source_version": legal_sha,
            "object_source": f"odosonto:{ontology.sha256}", "object_source_version": ontology.version,
            "publication_date": date.today().isoformat()}


def to_tsv(meta: dict, rows: list[dict]) -> str:
    lines = []
    for key, value in meta.items():
        if value is None:
            continue
        if isinstance(value, dict):
            lines.append(f"#{key}:")
            lines += [f"#  {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in value.items()]
        else:
            lines.append(f"#{key}: {json.dumps(value, ensure_ascii=False)}")
    used = [c for c in COLUMNS if c in REQUIRED or any(_clean(r.get(c)) for r in rows)]
    lines.append("\t".join(used))
    lines += ["\t".join(_clean(r.get(c)) for c in used) for r in rows]
    return "\n".join(lines) + "\n"


def export(state: dict, ontology: Ontology, definitions: dict, *, include_candidates: bool = False) -> str:
    rows, curie_map = records(state, ontology, definitions, include_candidates=include_candidates)
    text = to_tsv(metadata(state, ontology, definitions, curie_map, rows), rows)
    problems = validate(text)
    if problems:  # an export that does not meet the checks is a bug, never a file for the user
        raise ValueError("SSSOM export failed validation: " + "; ".join(problems[:5]))
    return text


def validate(text: str) -> list[str]:
    """Structural checks of an SSSOM TSV: metadata block (YAML), required mapping set slots, required columns, CURIEs
    with declared prefixes, the SKOS predicates, semapv justifications, `Not` as the only modifier, scores in [0, 1]."""
    import yaml  # type: ignore[import-untyped]  # PyYAML ships no stubs; types-PyYAML is not a dependency
    problems: list[str] = []
    lines = text.splitlines()
    meta_lines = [line[1:] for line in lines if line.startswith("#")]
    body = [line for line in lines if not line.startswith("#") and line.strip()]
    try:
        meta = yaml.safe_load("\n".join(meta_lines)) or {}
    except yaml.YAMLError as error:
        return [f"metadata block is not YAML: {error}"]
    for slot in ("mapping_set_id", "license", "curie_map"):
        if not meta.get(slot):
            problems.append(f"missing mapping set slot {slot}")
    prefixes = {**BUILTIN, **(meta.get("curie_map") or {})}
    for slot in ("subject_source", "object_source"):
        value = meta.get(slot)
        if value and (not _CURIE.match(value) or value.split(":", 1)[0] not in prefixes):
            problems.append(f"{slot} is not a CURIE with a declared prefix")
    if not body:
        return problems + ["missing header row"]
    header = body[0].split("\t")
    for column in REQUIRED:
        if column not in header:
            problems.append(f"missing column {column}")
    if len(set(header)) != len(header):
        problems.append("duplicate column")
    for n, line in enumerate(body[1:], start=2):
        cells = line.split("\t")
        if len(cells) != len(header):
            problems.append(f"row {n}: {len(cells)} cells for {len(header)} columns")
            continue
        row = dict(zip(header, cells))
        for column in REQUIRED:
            if not row.get(column):
                problems.append(f"row {n}: empty {column}")
        for column in ("subject_id", "predicate_id", "object_id", "mapping_justification"):
            value = row.get(column)
            if value:
                if not _CURIE.match(value):
                    problems.append(f"row {n}: {column} is not a CURIE")
                elif value.split(":", 1)[0] not in prefixes:
                    problems.append(f"row {n}: prefix of {column} is not declared in curie_map")
        if row.get("predicate_id") and row["predicate_id"] not in PREDICATES:
            problems.append(f"row {n}: predicate {row['predicate_id']} is not a SKOS mapping relation")
        if row.get("mapping_justification") and row["mapping_justification"] not in JUSTIFICATIONS:
            problems.append(f"row {n}: unknown mapping_justification")
        if row.get("predicate_modifier") not in (None, "", "Not"):
            problems.append(f"row {n}: predicate_modifier must be Not or empty")
        if row.get("similarity_score"):
            try:
                if not 0 <= float(row["similarity_score"]) <= 1:
                    problems.append(f"row {n}: similarity_score outside [0, 1]")
            except ValueError:
                problems.append(f"row {n}: similarity_score is not a number")
        if row.get("confidence"):
            problems.append(f"row {n}: confidence is not written by ODOS")
    return problems
