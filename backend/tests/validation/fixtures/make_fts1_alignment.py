"""Writes fts1.alignment.json: the contract fixture of the reviewed ontology anchors (fictional data only).

The document is made by the real producer, `odos.ontology_mapping.rule_alignment` of the semantic ontology mapping work
(branch feature/semantic-ontology-mapping, `odos-rule-alignment` 0.2), which is not part of this branch. Run it with that branch's
backend on the path, never this one's (both are the package `odos`):

    PYTHONPATH=<semantic-ontology-mapping worktree>/backend/src python make_fts1_alignment.py

Inputs: the FTS-1 Rule JSON 3.0 fixture, the ontology of validation-test-suite/03, and legal definitions of FTS-1
section 3 with decisions of a SIMULATED reviewer, written for this fixture (the terms are fictional). One relation of each
kind is covered: exact class matches, a narrower class (Stufe: only stair steps, not ladder rungs), a close match
(a hint), a definition scoped to one part of the document (a hint), and exact property matches (fact path hints).

The 0.2 document names the rule set it was computed for (`ruleSet`), which the consumer needs to confirm anchors
(Documentation/ruml-validation.md §5.5).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from odos.ontology_mapping.llm_context import applicable_entries
from odos.ontology_mapping.model import Decision
from odos.ontology_mapping.parsers import parse_ontology
from odos.ontology_mapping.rule_alignment import align
from odos.ontology_mapping.store import definition_fingerprint, term_fingerprint

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
RULES = BACKEND / "tests" / "rule_json_v3" / "fixtures" / "spec.rules-3.0.json"
ONTOLOGY = BACKEND.parent / "dev-fixtures" / "validation-test-suite" / "03-fictional-technical-equipment" / "ontology.json"
NS = "https://example.invalid/odos/fixtures/fictional-technical-equipment/schema#"
REVIEWER, DECIDED = "Simulated reviewer (fixture)", "2026-12-11T18:00:00+00:00"

# (definition id, term, citation, element, scope governs, object local name, predicate)
DEFINITIONS = [
    ("def-fts1-3-1", "Modelltreppe", "3 3.1", "doc/c-3/c-3_1", None, "ModelStair", "skos:exactMatch"),
    ("def-fts1-3-2", "Modell-Stufenleiter", "3 3.2", "doc/c-3/c-3_2", None, "ModelLadder", "skos:exactMatch"),
    ("def-fts1-3-3", "Zugangsbauteil", "3 3.3", "doc/c-3/c-3_3", None, "AccessComponent", "skos:exactMatch"),
    ("def-fts1-3-4", "Umwehrung", "3 3.4", "doc/c-3/c-3_4", None, "Guardrail", "skos:exactMatch"),
    ("def-fts1-3-5", "Zugängliche Plattformkante", "3 3.5", "doc/c-3/c-3_5", None, "PlatformEdge", "skos:exactMatch"),
    ("def-fts1-3-6", "Stufe", "3 3.6", "doc/c-3/c-3_6", None, "StairStep", "skos:narrowMatch"),
    ("def-fts1-3-7", "Selbstschließender Flügel", "3 3.7", "doc/c-3/c-3_7", None, "SelfClosingLeaf", "skos:exactMatch"),
    ("def-fts1-3-8", "Durchgang", "3 3.8", "doc/c-3/c-3_8", None, "GuardrailPassage", "skos:closeMatch"),
    ("def-fts1-8-1", "Schaden", "8 8.1", "doc/c-8/c-8_1", "doc/c-8", "DamageRecord", "skos:exactMatch"),
    ("def-fts1-3-9", "Lichte Laufbreite", "3 3.9", "doc/c-3/c-3_9", None, "ModelStair/clear_width_mm", "skos:exactMatch"),
    ("def-fts1-3-10", "Steigungswinkel", "3 3.10", "doc/c-3/c-3_10", None, "ModelStair/pitch_angle_deg", "skos:exactMatch"),
]


def main() -> None:
    rules = json.loads(RULES.read_text(encoding="utf-8"))
    ontology = parse_ontology(ONTOLOGY.read_bytes(), ONTOLOGY.name)
    terms = ontology.by_id()

    def term_of(local: str):
        found = [t for t in ontology.terms if t.id in (NS + local, NS + local.replace("/", "."))
                 or (t.localName.endswith(local.split("/")[-1]) and t.id.startswith(NS + local.split("/")[0]))]
        if len(found) != 1:
            sys.exit(f"{local}: {len(found)} terms")
        return found[0]

    definitions = {"definitions": []}
    decisions = []
    for def_id, term, citation, element, governs, local, predicate in DEFINITIONS:
        d = {"id": def_id, "term": {"original": term}, "text": f"(fictional definition of {term})",
             "provenance": {"anchorElementId": element, "elementIds": [element], "citation": citation},
             "scope": {"kind": "part" if governs else "document", "governsElementId": governs}}
        definitions["definitions"].append(d)
        t = term_of(local)
        decisions.append(Decision(definitionId=def_id, objectId=t.id, status="accepted", predicate=predicate,
                                  reviewer=REVIEWER, decidedAt=DECIDED, ontologySha256=ontology.sha256,
                                  objectFingerprint=term_fingerprint(terms[t.id]), definitionFingerprint=definition_fingerprint(d)))
    entries = applicable_entries(decisions, ontology, definitions)
    alignment = align(rules, entries, ontology, decisions)
    (HERE / "fts1.alignment.json").write_text(json.dumps(alignment, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(alignment["summary"]))


if __name__ == "__main__":
    main()
