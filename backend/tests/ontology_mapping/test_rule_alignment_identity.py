"""Identity of the rule set in an `odos-rule-alignment` document (version 0.2): `ruleSet.document`, `ruleSet.sha256`
and `mappingSetId`.

The conventions come from the consumer, `odos.validation.shared.anchors` of the RUML work (it hashes the rule set as
canonical JSON and compares document id, hash and mapping set before it confirms an anchor). This file pins them in two
ways:

* golden hashes that were computed with the consumer's own `canonical_sha256` (always run);
* the real consumer, run in a subprocess from the RUML worktree on authentic producer output for the fictional FTS-1
  fixtures (skipped when that worktree is not next to this one; set ODOS_RUML_WORKTREE to point at it). The RUML worktree
  is only read, never written (no bytecode, no output there).

All data is fictional."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from odos.ontology_mapping.llm_context import applicable_entries
from odos.ontology_mapping.model import Decision
from odos.ontology_mapping.parsers import parse_ontology
from odos.ontology_mapping.rule_alignment import (
    VERSION,
    RuleSetIdentityError,
    align,
    canonical_sha256,
    rule_set_document,
    rule_set_identity,
)
from odos.ontology_mapping.store import definition_fingerprint, term_fingerprint

NS = "https://example.invalid/odos/tests/plant#"
SCHEMA = [
    {"@type": "@context", "@base": "https://example.invalid/odos/tests/plant/data/", "@schema": NS},
    {"@type": "Class", "@id": "Space", "@abstract": []},
    {"@type": "Class", "@id": "WorkRoom", "@inherits": "Space", "headcount": "xsd:nonNegativeInteger"},
]
ONTOLOGY = parse_ontology(json.dumps(SCHEMA).encode(), "plant.json")
MAPPING_SET = f"urn:odos:mapping-set:job-1:{ONTOLOGY.sha256[:16]}"


def entry(term, local, relation):
    t = next(t for t in ONTOLOGY.terms if t.id == NS + local)
    return {"definitionId": "def-1", "term": term, "names": [term], "elementId": "doc/s-2/p-1", "elementIds": ["doc/s-2/p-1"],
            "citation": "§ 2", "definitionText": "…", "scope": {"kind": "document", "governsElementId": None},
            "mappings": [{"relation": relation, "ontologyTerm": {"id": t.id, "curie": f"plant:{local}", "kind": t.kind,
                                                                  "label": local}}]}


def rules(document=None, **extra):
    return {"schemaVersion": "3.0", "document": {"id": "plant-doc-2026"} if document is None else document,
            "entities": {"work_room": {"label": "Work room"}}, "facts": {}, "rules": [], **extra}


def make(rule_set=None, **kwargs):
    return align(rules() if rule_set is None else rule_set, [entry("Work rooms", "WorkRoom", "skos:exactMatch")], ONTOLOGY, **kwargs)


# ── the hash convention: golden values computed with the consumer's `canonical_sha256` ───────────────────────────────

GOLDEN = [
    ({"b": 1, "a": [1, 2, {"z": None, "y": True}]}, "d6ae48f46655f67e859afc5c997311f8d21e10c126c66dddd2b6a5bc49dfe25e"),
    ({"document": {"id": "mbo-§1"}, "text": "Nutzungsklasse – Gebäude ‚äöüß‘ 😀"},
     "2f23ceb987d574b524404343c86f7cb0f00a481df2a9e0cdfca88fcb3e8337f4"),
    ({"x": 1.0, "y": 2.5e-3, "z": 10, "w": -0.0}, "ac3e44d2d809c18090aa65ab29abf6ed69de91a4a1eba4a9de057c9ee7f70c54"),
    ({"rules": [{"id": "r2", "b": 1, "a": 2}, {"id": "r1"}], "document": {"id": "d"}},
     "06c0c846ef71bd1f1b756d6052ec3a01397211d9630cb41d1cecf571c969703a"),
]


@pytest.mark.parametrize("value, expected", GOLDEN)
def test_the_hash_is_the_consumers_canonical_sha256(value, expected):
    assert canonical_sha256(value) == expected


def test_the_document_id_is_read_as_the_consumer_reads_it():
    assert rule_set_document({"document": {"id": "d"}}) == "d" and rule_set_document({"document": "plain"}) == "plain"
    assert rule_set_document({"document": {}}) is None and rule_set_document({}) is None
    assert rule_set_document({"document": {"id": "  "}}) is None


# ── the document names its rule set ──────────────────────────────────────────────────────────────────────────────────

def test_the_alignment_names_the_rule_set_and_the_mapping_set():
    ruleset = rules()
    result = make(ruleset, mapping_set_id=MAPPING_SET)
    assert VERSION == "0.2" and result["version"] == "0.2" and result["format"] == "odos-rule-alignment"
    assert result["ruleSet"] == {"document": "plant-doc-2026", "sha256": canonical_sha256(ruleset)}
    assert result["mappingSetId"] == MAPPING_SET
    assert rule_set_identity(ruleset) == result["ruleSet"]


def test_the_rule_set_is_hashed_as_given_and_not_changed():
    ruleset = rules(_generation={"runId": "r1", "ontologyMapping": {"mappingSetId": MAPPING_SET}})
    before = copy.deepcopy(ruleset)
    result = make(ruleset)
    assert ruleset == before and result["ruleSet"]["sha256"] == canonical_sha256(before)  # `_generation` is part of it


def test_the_hash_is_deterministic_and_follows_the_content_not_the_key_order():
    one = make(rules(), mapping_set_id=MAPPING_SET)
    reordered = dict(reversed(list(rules().items())))
    assert json.dumps(one, sort_keys=True) == json.dumps(make(reordered, mapping_set_id=MAPPING_SET), sort_keys=True)
    assert make(rules(), mapping_set_id=MAPPING_SET) == one
    changed = rules()
    changed["entities"]["work_room"]["label"] = "Work room (changed)"
    assert make(changed)["ruleSet"]["sha256"] != one["ruleSet"]["sha256"]
    assert make(rules(document={"id": "another"}))["ruleSet"]["document"] == "another"


def test_identity_does_not_change_what_is_reused_or_reviewed():
    with_identity = make(mapping_set_id=MAPPING_SET)
    without = make()
    strip = lambda a: {k: v for k, v in a.items() if k not in ("ruleSet", "mappingSetId", "version")}  # noqa: E731
    assert strip(with_identity) == strip(without)
    assert "mappingSetId" not in without and without["ruleSet"]["document"] == "plant-doc-2026"  # optional, as before


def test_review_provenance_is_kept(tmp_path):
    term = next(t for t in ONTOLOGY.terms if t.id == NS + "WorkRoom")
    definition = {"id": "def-1", "term": {"original": "Work rooms"}, "text": "…",
                  "provenance": {"anchorElementId": "doc/s-2/p-1", "elementIds": ["doc/s-2/p-1"], "citation": "§ 2"},
                  "scope": {"kind": "document", "governsElementId": None}}
    decision = Decision(definitionId="def-1", objectId=term.id, status="accepted", predicate="skos:exactMatch", reviewer="R",
                        decidedAt="2026-12-11T10:00:00+00:00", ontologySha256=ONTOLOGY.sha256,
                        objectFingerprint=term_fingerprint(term), definitionFingerprint=definition_fingerprint(definition),
                        carriedFrom="a" * 64)
    entries = applicable_entries([decision], ONTOLOGY, {"definitions": [definition]})
    result = align(rules(), entries, ONTOLOGY, [decision], mapping_set_id=MAPPING_SET)
    review = result["entities"]["work_room"]["definitions"][0]["mappings"][0]["review"]
    assert review == {"reviewer": "R", "decidedAt": "2026-12-11T10:00:00+00:00", "ontologySha256": ONTOLOGY.sha256,
                      "objectFingerprint": term_fingerprint(term), "definitionFingerprint": definition_fingerprint(definition),
                      "carriedFrom": "a" * 64}


# ── inconsistent identities are refused ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("document", [{}, {"id": ""}, {"id": "  "}, {"id": 7}, "", None])
def test_a_rule_set_without_a_document_id_is_refused(document):
    ruleset = rules()
    ruleset["document"] = document
    with pytest.raises(RuleSetIdentityError, match="document"):
        make(ruleset)
    ruleset.pop("document")
    with pytest.raises(RuleSetIdentityError):
        make(ruleset)


def test_a_mapping_set_of_another_ontology_is_refused():
    with pytest.raises(RuleSetIdentityError, match="another ontology"):
        make(mapping_set_id="urn:odos:mapping-set:job-1:" + "0" * 16)
    with pytest.raises(RuleSetIdentityError):
        make(mapping_set_id="  ")


def test_a_mapping_set_of_another_scheme_is_kept_as_given():
    assert make(mapping_set_id="urn:example:set-1")["mappingSetId"] == "urn:example:set-1"


# ── the real consumer confirms authentic producer output ─────────────────────────────────────────────────────────────

RUML = Path(os.environ.get("ODOS_RUML_WORKTREE", Path(__file__).resolve().parents[3].parent / "amos2026ws04-odos-next"))
RULES_FILE = RUML / "backend" / "tests" / "rule_json_v3" / "fixtures" / "spec.rules-3.0.json"
ONTOLOGY_FILE = RUML / "dev-fixtures" / "validation-test-suite" / "03-fictional-technical-equipment" / "ontology.json"
PYTHON = next((p for p in (RUML / "backend" / ".venv" / "bin" / "python", Path(sys.executable)) if p.is_file()), Path(sys.executable))
CONSUMER_MODULE = RUML / "backend" / "src" / "odos" / "validation" / "shared" / "anchors.py"
FTS1_NS = "https://example.invalid/odos/fixtures/fictional-technical-equipment/schema#"
REVIEWER, DECIDED = "Simulated reviewer (fixture)", "2026-12-11T18:00:00+00:00"
# (definition id, term, citation, element, scope governs, object, predicate): the fictional FTS-1 definitions, as in the
# consumer's contract fixture (one relation of each kind: exact, narrower, close, scoped)
FTS1 = [
    ("def-fts1-3-1", "Modelltreppe", "3 3.1", "doc/c-3/c-3_1", None, "ModelStair", "skos:exactMatch"),
    ("def-fts1-3-2", "Modell-Stufenleiter", "3 3.2", "doc/c-3/c-3_2", None, "ModelLadder", "skos:exactMatch"),
    ("def-fts1-3-3", "Zugangsbauteil", "3 3.3", "doc/c-3/c-3_3", None, "AccessComponent", "skos:exactMatch"),
    ("def-fts1-3-4", "Umwehrung", "3 3.4", "doc/c-3/c-3_4", None, "Guardrail", "skos:exactMatch"),
    ("def-fts1-3-5", "Zugängliche Plattformkante", "3 3.5", "doc/c-3/c-3_5", None, "PlatformEdge", "skos:exactMatch"),
    ("def-fts1-3-6", "Stufe", "3 3.6", "doc/c-3/c-3_6", None, "StairStep", "skos:narrowMatch"),
    ("def-fts1-3-7", "Selbstschließender Flügel", "3 3.7", "doc/c-3/c-3_7", None, "SelfClosingLeaf", "skos:exactMatch"),
    ("def-fts1-3-8", "Durchgang", "3 3.8", "doc/c-3/c-3_8", None, "GuardrailPassage", "skos:closeMatch"),
    ("def-fts1-8-1", "Schaden", "8 8.1", "doc/c-8/c-8_1", "doc/c-8", "DamageRecord", "skos:exactMatch"),
]
CONSUMER = """
import hashlib, json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from odos.validation.shared.anchors import canonical_sha256, resolve
alignment, ruleset = (json.load(open(p, encoding="utf-8")) for p in sys.argv[2:4])
schema_bytes = open(sys.argv[4], "rb").read()
found = resolve(alignment, ruleset, json.loads(schema_bytes), schema_sha256=hashlib.sha256(schema_bytes).hexdigest())
print(json.dumps({"states": {n: a.state for n, a in found.anchors.items()}, "checks": found.checks,
                  "ruleSetHash": canonical_sha256(ruleset)}))
"""
# The consumer is the RUML branch's code, never imported here: the tests run it in a subprocess when a worktree of that
# branch is available (set ODOS_RUML_WORKTREE; by default the worktree `amos2026ws04-odos-next` next to this one, which
# holds it only while that branch is checked out there) and say so when it is not. With the consumer present they run in full.
consumer = pytest.mark.skipif(not (RULES_FILE.is_file() and ONTOLOGY_FILE.is_file() and CONSUMER_MODULE.is_file()),
                              reason=f"no RUML consumer (odos/validation/shared/anchors.py) in the worktree at {RUML}: set ODOS_RUML_WORKTREE")


def fts1_alignment(ruleset: dict) -> dict:
    ontology = parse_ontology(ONTOLOGY_FILE.read_bytes(), ONTOLOGY_FILE.name)
    terms = ontology.by_id()
    definitions, decisions = {"definitions": []}, []
    for def_id, term, citation, element, governs, local, predicate in FTS1:
        d = {"id": def_id, "term": {"original": term}, "text": f"(fictional definition of {term})",
             "provenance": {"anchorElementId": element, "elementIds": [element], "citation": citation},
             "scope": {"kind": "part" if governs else "document", "governsElementId": governs}}
        definitions["definitions"].append(d)
        t = terms[FTS1_NS + local]
        decisions.append(Decision(definitionId=def_id, objectId=t.id, status="accepted", predicate=predicate, reviewer=REVIEWER,
                                  decidedAt=DECIDED, ontologySha256=ontology.sha256, objectFingerprint=term_fingerprint(t),
                                  definitionFingerprint=definition_fingerprint(d)))
    entries = applicable_entries(decisions, ontology, definitions)
    return align(ruleset, entries, ontology, decisions, mapping_set_id=f"urn:odos:mapping-set:fts1:{ontology.sha256[:16]}")


def ask_consumer(tmp_path: Path, alignment: dict, ruleset: dict) -> dict:
    files = []
    for name, value in (("alignment", alignment), ("rules", ruleset)):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        files.append(str(path))
    out = subprocess.run([str(PYTHON), "-I", "-B", "-c", CONSUMER, str(RUML / "backend" / "src"), *files, str(ONTOLOGY_FILE)],
                         capture_output=True, text=True, check=False, env={"PYTHONDONTWRITEBYTECODE": "1"})
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def states(result: dict) -> dict[str, str]:
    return result["states"]


@consumer
def test_the_consumer_confirms_authentic_producer_output(tmp_path):
    ruleset = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    alignment = fts1_alignment(ruleset)
    assert alignment["ruleSet"]["sha256"] == canonical_sha256(ruleset)
    result = ask_consumer(tmp_path, alignment, ruleset)
    assert result["ruleSetHash"] == alignment["ruleSet"]["sha256"]  # the consumer computes the same hash
    confirmed = {n for n, s in states(result).items() if s == "confirmed"}
    assert confirmed == {"access_component", "gate", "stair", "stair_ladder", "step"}
    assert not [c for c in result["checks"] if "proposed, not confirmed" in c["message"]]
    assert "proposed" not in states(result).values()


@consumer
def test_the_consumer_confirms_with_the_mapping_set_the_rules_were_extracted_with(tmp_path):
    ruleset = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    ontology = parse_ontology(ONTOLOGY_FILE.read_bytes(), ONTOLOGY_FILE.name)
    ruleset["_generation"] = {"ontologyMapping": {"mappingSetId": f"urn:odos:mapping-set:fts1:{ontology.sha256[:16]}"}}
    result = ask_consumer(tmp_path, fts1_alignment(ruleset), ruleset)
    assert {n for n, s in states(result).items() if s == "confirmed"} == {"access_component", "gate", "stair", "stair_ladder", "step"}


@consumer
def test_the_consumer_only_proposes_for_another_mapping_set(tmp_path):
    ruleset = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    ruleset["_generation"] = {"ontologyMapping": {"mappingSetId": "urn:odos:mapping-set:fts1:" + "f" * 16}}
    result = ask_consumer(tmp_path, fts1_alignment(ruleset), ruleset)
    assert "confirmed" not in states(result).values() and "proposed" in states(result).values()
    assert any("mapping set" in c["message"] for c in result["checks"])


@consumer
def test_the_consumer_refuses_an_alignment_of_a_changed_rule_set(tmp_path):
    ruleset = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    alignment = fts1_alignment(ruleset)
    changed = copy.deepcopy(ruleset)
    changed["entities"]["stair"]["label"] = "Stair (edited after the alignment)"
    result = ask_consumer(tmp_path, alignment, changed)
    assert set(states(result).values()) <= {"stale", "no_reuse", "conflict"} and "stale" in states(result).values()
    other = copy.deepcopy(ruleset)
    other["document"] = {**other["document"], "id": "another-document"}
    assert "wrong_document" in states(ask_consumer(tmp_path, alignment, other)).values()

