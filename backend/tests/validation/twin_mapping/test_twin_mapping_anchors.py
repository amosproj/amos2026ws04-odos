"""Reviewed ontology anchors in the mapping generator (`odos.validation.shared.anchors`).

The contract fixture `fixtures/fts1.alignment.json` was written by the real producer of the semantic ontology
mapping work (see `make_fts1_alignment.py` there) for the fictional FTS-1 rules, the twin 03 ontology and decisions of a
simulated reviewer. It covers exact class matches, a narrower class (`step` -> StairStep), a close match and a scoped
definition (hints), two producer conflicts (`edge`, `guard`) and exact property matches (fact path hints).
Fictional data only. The engine test at the end is skipped without a RUML engine."""

from __future__ import annotations

import copy
import hashlib
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from odos.validation.ruml.errors import InvalidBinding
from odos.validation.ruml.mapping import check_mapping, compile_mapping, parse_mapping
from odos.validation.shared.anchors import AnchorContractError, canonical_sha256, resolve, summarize_mapping
from odos.validation.shared.twin_schema import MANY, ONE, OPTIONAL, Schema, cardinality
from odos.validation.twin_mapping import ClassConflict, generate
from .evaluation import simulate_review
from odos.validation.twin_mapping.review import apply_review, review_coverage
from odos.validation.twin_mapping.router import create_router

from .conftest import CASES, FIX, case, real_engine

ALIGNMENT_FILE = FIX / "fts1.alignment.json"
SCHEMA_FILE = CASES["fts1-twin03"][2]
SCHEMA_SHA = hashlib.sha256(SCHEMA_FILE.read_bytes()).hexdigest()
NS = "https://example.invalid/odos/fixtures/fictional-technical-equipment/schema#"
CONFIRMED = {"access_component", "gate", "stair", "stair_ladder", "step"}


@pytest.fixture
def fts1():
    rules, twin, schema, gold = case("fts1-twin03")
    return rules, twin, schema, gold, json.loads(ALIGNMENT_FILE.read_text(encoding="utf-8"))


def run(fts1, alignment=None, *, sha=SCHEMA_SHA, schema=True, **options):
    rules, twin, schema_docs, _, fixture = fts1
    return generate(rules, twin, schema_docs if schema else None, created="2026-12-11",
                    alignment=fixture if alignment is None else alignment, schema_sha256=sha, **options)


def states(proposal: dict) -> dict[str, str]:
    return {n: a["state"] for n, a in proposal["anchors"]["entities"].items()}


# ── the contract fixture is what the producer hands over ─────────────────────────────────────────────────────────────

def test_the_fixture_is_bound_to_this_rule_set_and_this_ontology_file(fts1):
    rules, _, _, _, alignment = fts1
    assert alignment["format"] == "odos-rule-alignment" and alignment["version"] == "0.2"
    assert alignment["ontology"]["sha256"] == SCHEMA_SHA
    assert alignment["ruleSet"] == {"document": rules["document"]["id"], "sha256": canonical_sha256(rules)}


# ── verified anchors preselect classes with the person's ontology review as provenance; they never confirm ──────────

def test_a_verified_exact_anchor_preselects_the_class_and_keeps_the_review_as_provenance(fts1):
    mapping, proposal = run(fts1)
    assert {n for n, s in states(proposal).items() if s == "confirmed"} == CONFIRMED
    entry = mapping["entities"]["stair"]
    block = entry["mapping"]
    assert entry["classes"] == ["ModelStair"]
    assert block["status"] == "proposed" and "review" not in block and block["predicate_id"] == "skos:exactMatch"
    assert block["subject_concept"] == NS + "ModelStair" and block["mapping_justification"] == "semapv:MappingReview"
    assert all(e["mapping"]["status"] == "proposed" for e in mapping["entities"].values())
    review = mapping["reviews"][mapping["provenance"]["anchors"]["stair"]]
    assert review["reviewer"] == "Simulated reviewer (fixture)" and review["date"] == "2026-12-11"
    assert review["source"] == "odos-rule-alignment" and review["definitionId"] == "def-fts1-3-1"
    assert review["ontologySha256"] == SCHEMA_SHA and len(review["objectFingerprint"]) == 16
    assert review["relation"] == "skos:exactMatch" and review["termId"] == NS + "ModelStair"
    anchor = proposal["entities"]["stair"]["anchor"]
    for key in ("reuse", "relation", "termId", "definitionId", "elementId", "citation", "scope", "link", "review"):
        assert key in anchor, key
    assert anchor["elementId"] == "doc/c-3/c-3_1" and anchor["link"] == "same name" and anchor["coverage"] == "full"
    parse_mapping(mapping)
    assert not [i for i in check_mapping(mapping, fts1[2], fts1[0]) if i.severity == "error"]


def test_facts_stay_proposed_so_a_generated_mapping_with_anchors_still_decides_no_rule(fts1):
    mapping, _ = run(fts1)
    assert all(f["mapping"]["status"] == "proposed" for f in mapping["facts"].values())
    binding = compile_mapping(mapping)
    assert binding.unconfirmed_types["ModelStair"] == "stair"  # the preselected class is withheld until confirmed ...
    assert not binding.facts  # ... and so is every reading
    assert "Every entry is proposed" in mapping["note"]


def test_the_proposal_records_the_alignment_ontology_and_schema(fts1):
    mapping, proposal = run(fts1)
    conf = proposal["configuration"]["anchors"]
    assert conf["ontology"]["sha256"] == SCHEMA_SHA and conf["schemaSha256"] == SCHEMA_SHA
    assert conf["alignmentSha256"] == canonical_sha256(fts1[4]) and conf["ruleSet"]["document"] == fts1[0]["document"]["id"]
    assert conf["counts"]["confirmed"] == 5 and conf["counts"]["partial"] == 1
    assert proposal["inputs"]["alignmentSha256"] == conf["alignmentSha256"]
    assert mapping["id"].endswith(conf["alignmentSha256"][:8])  # another mapping than the one generated without anchors
    cov = proposal["coverage"]
    assert (cov["entitiesAnchored"], cov["entitiesAnchorVerified"], cov["entitiesPartial"]) == (5, 5, 1)
    assert not proposal["checks"] or all(c["where"] != "anchors" for c in proposal["checks"])


# ── equivalent and subset: the same mechanics, different meaning ─────────────────────────────────────────────────────

def test_a_narrower_class_is_partial_and_never_the_entitys_whole_extension(fts1):
    mapping, proposal = run(fts1)
    entry = mapping["entities"]["step"]
    assert entry["classes"] == ["StairStep"]  # ladder rungs are steps too, but the review says nothing about them
    assert entry["mapping"]["predicate_id"] == "skos:narrowMatch" and entry["mapping"]["status"] == "proposed"
    assert "subject_concept" not in entry["mapping"]  # a subset never writes a concept
    assert "not covered" in entry["note"] and "narrower" in entry["note"]
    info = proposal["entities"]["step"]
    assert info["partial"] is True and info["anchor"]["coverage"] == "partial" and info["anchor"]["reuse"] == "subset"
    assert "not covered" in info["note"]
    stair = proposal["entities"]["stair"]
    assert "partial" not in stair and stair["anchor"]["coverage"] == "full"
    assert review_coverage(mapping)["entitiesPartial"] == 0  # nothing is confirmed yet
    confirmed = apply_review(mapping, proposal, [{"kind": "entity", "name": "step", "decision": "confirm"}],
                             reviewer="Test Reviewer", date="2026-12-12").mapping
    assert review_coverage(confirmed)["entitiesPartial"] == 1
    assert summarize_mapping(confirmed)["partialEntities"] == {"step": entry["note"]}


def test_equivalent_and_subset_differ_only_in_relation_and_coverage(fts1):
    alignment = copy.deepcopy(fts1[4])
    record = alignment["entities"]["step"]
    record["reuse"].update(reuse="equivalent", relation="skos:exactMatch")
    record["definitions"][0]["mappings"][0].update(reuse="equivalent", relation="skos:exactMatch")
    m_eq, p_eq = run(fts1, alignment)
    m_sub, p_sub = run(fts1)
    assert m_eq["entities"]["step"]["classes"] == m_sub["entities"]["step"]["classes"] == ["StairStep"]
    assert m_eq["entities"]["step"]["mapping"]["predicate_id"] == "skos:exactMatch"
    assert "note" not in m_eq["entities"]["step"] and p_eq["coverage"]["entitiesPartial"] == 0
    assert p_eq["entities"]["step"]["anchor"]["coverage"] == "full" != p_sub["entities"]["step"]["anchor"]["coverage"]


# ── hints, scope and conflicts never become classes ──────────────────────────────────────────────────────────────────

def test_a_scoped_definition_a_close_match_and_producer_conflicts_give_no_anchor(fts1):
    mapping, proposal = run(fts1)
    s = states(proposal)
    assert s["damage"] == "no_reuse" and s["passage"] == "no_reuse"  # scoped definition; closeMatch
    assert s["edge"] == s["guard"] == "conflict"  # the ontology does not place them below AccessComponent
    hints = proposal["anchors"]["hints"]
    assert hints["damage"][0]["why"] == "the definition applies to a part of the document only"
    assert hints["passage"][0]["relation"] == "skos:closeMatch" and hints["passage"][0]["class"] == "GuardrailPassage"
    for name in ("damage", "passage", "edge", "guard"):
        assert "anchor" not in proposal["entities"][name]  # the generator's own scoring decides, as without anchors
        assert mapping["entities"].get(name, {}).get("mapping", {}).get("status") != "confirmed"


def test_a_reviewed_close_match_is_evidence_for_its_class_and_never_a_preselection(fts1):
    """`passage` has a reviewed closeMatch to GuardrailPassage: no anchor, but the class is ranked with full name
    evidence, the note names the reviewed mapping, and the entry is proposed like any other (a person confirms it)."""
    mapping, proposal = run(fts1)
    entity = proposal["entities"]["passage"]
    assert entity["classes"] == ["GuardrailPassage"] and "anchor" not in entity and not entity.get("reviewed")
    assert entity["features"]["ontologyHint"] == 1.0 and "skos:closeMatch" in entity["note"] and "no equivalence" in entity["note"]
    assert mapping["entities"]["passage"]["mapping"]["status"] == "proposed"
    # without the alignment the class has no such evidence
    _, plain = generate(fts1[0], fts1[1], fts1[2], created="2026-12-11")
    assert "ontologyHint" not in plain["entities"]["passage"]["features"]
    # a hint for a class that the twin does not have changes nothing
    alignment = copy.deepcopy(fts1[4])
    alignment["entities"]["passage"]["definitions"][0]["mappings"][0]["termId"] += "Missing"
    _, other = run(fts1, alignment)
    assert "ontologyHint" not in other["entities"]["passage"]["features"]


def test_a_broad_match_is_never_promoted(fts1):
    alignment = copy.deepcopy(fts1[4])
    record = alignment["entities"]["gate"]
    record["reuse"].update(relation="skos:broadMatch")  # claims reuse for a broader class: contradictory
    record["definitions"][0]["mappings"][0]["relation"] = "skos:broadMatch"
    _, proposal = run(fts1, alignment)
    assert states(proposal)["gate"] == "contradictory" and "anchor" not in proposal["entities"]["gate"]
    record["reuse"] = None  # as the producer writes it: a hint
    record["definitions"][0]["mappings"][0].update(reuse="hint", why="skos:broadMatch is not the same thing")
    _, proposal = run(fts1, alignment)
    assert states(proposal)["gate"] == "no_reuse" and proposal["anchors"]["hints"]["gate"][0]["relation"] == "skos:broadMatch"


def test_a_scoped_definition_offered_for_reuse_is_rejected(fts1):
    alignment = copy.deepcopy(fts1[4])
    alignment["entities"]["gate"]["definitions"][0]["scope"] = {"kind": "part", "governsElementId": "doc/c-7"}
    _, proposal = run(fts1, alignment)
    assert states(proposal)["gate"] == "contradictory"


def test_a_concept_that_names_another_term_contradicts_the_anchor(fts1):
    rules = copy.deepcopy(fts1[0])
    rules["entities"]["gate"]["concept"] = NS + "MonitoredSlidingLock"
    alignment = copy.deepcopy(fts1[4])
    alignment["ruleSet"]["sha256"] = canonical_sha256(rules)
    mapping, proposal = generate(rules, fts1[1], fts1[2], created="2026-12-11", alignment=alignment, schema_sha256=SCHEMA_SHA)
    assert states(proposal)["gate"] == "contradictory"


# ── stale, unconfirmed and unverifiable anchors ──────────────────────────────────────────────────────────────────────

def test_another_ontology_file_blocks_every_anchor_with_a_warning(fts1):
    mapping, proposal = run(fts1, sha="0" * 64)
    assert set(states(proposal).values()) <= {"ontology_version", "conflict", "no_reuse"}
    assert not mapping["reviews"] and all(e["mapping"]["status"] == "proposed" for e in mapping["entities"].values())
    assert any(c["where"] == "anchors" and "not the ontology file" in c["message"] for c in proposal["checks"])
    assert any("not applied (ontology_version)" in h["why"] for h in proposal["anchors"]["hints"]["stair"])


@pytest.mark.parametrize("variant", ["unknown schema hash", "inferred schema", "no rule set named"])
def test_an_unverifiable_anchor_is_preselected_but_not_confirmed(fts1, variant):
    alignment = copy.deepcopy(fts1[4])
    if variant == "no rule set named":
        alignment.pop("ruleSet")
    mapping, proposal = run(fts1, alignment, sha=None if variant == "unknown schema hash" else SCHEMA_SHA,
                            schema=variant != "inferred schema")
    # an inferred schema knows only the classes that have objects: the abstract AccessComponent is not among them
    expected = CONFIRMED - {"access_component"} if variant == "inferred schema" else CONFIRMED
    assert {n for n, s in states(proposal).items() if s == "proposed"} == expected
    assert not mapping["reviews"]
    assert mapping["entities"]["stair"]["classes"] == ["ModelStair"]
    assert mapping["entities"]["stair"]["mapping"]["status"] == "proposed"
    assert proposal["entities"]["stair"]["reviewed"] is False and "not confirmed here" in proposal["entities"]["stair"]["note"]
    assert any(c["where"] == "anchors" and "proposed, not confirmed" in c["message"] for c in proposal["checks"])


@pytest.mark.parametrize("change, state", [
    (lambda a: a["ruleSet"].update(document="another-document"), "wrong_document"),
    (lambda a: a["ruleSet"].update(sha256="1" * 64), "stale"),
])
def test_an_alignment_for_another_rule_set_is_not_applied(fts1, change, state):
    alignment = copy.deepcopy(fts1[4])
    change(alignment)
    mapping, proposal = run(fts1, alignment)
    assert states(proposal)["stair"] == state and not mapping["reviews"]


@pytest.mark.parametrize("change, state", [
    (lambda m: m["review"].update(ontologySha256="2" * 64), "stale"),
    (lambda m: m["review"].pop("objectFingerprint"), "unconfirmed"),
    (lambda m: m["review"].update(reviewer=" "), "unconfirmed"),
    (lambda m: m.pop("review"), "unconfirmed"),
    (lambda m: m.update(kind="property"), "invalid"),
])
def test_a_mapping_without_a_complete_current_review_is_rejected(fts1, change, state):
    alignment = copy.deepcopy(fts1[4])
    change(alignment["entities"]["stair"]["definitions"][0]["mappings"][0])
    mapping, proposal = run(fts1, alignment)
    assert states(proposal)["stair"] == state
    assert "anchor" not in proposal["entities"]["stair"] and "anchor-def-fts1-3-1" not in mapping["reviews"]
    assert states(proposal)["gate"] == "confirmed"  # one bad anchor never affects the others


def test_a_carried_decision_keeps_its_origin_in_the_review(fts1):
    alignment = copy.deepcopy(fts1[4])
    alignment["entities"]["stair"]["definitions"][0]["mappings"][0]["review"]["carriedFrom"] = "3" * 64
    mapping, _ = run(fts1, alignment)
    assert mapping["reviews"]["anchor-def-fts1-3-1"]["carriedFrom"] == "3" * 64


# ── format, unknown classes, shared classes, a person's own choice ──────────────────────────────────────────────────

@pytest.mark.parametrize("change", [
    lambda a: a.update(format="odos-rule-alignment-x"), lambda a: a.update(version="1.0"),
    lambda a: a.update(ontology={"id": "x"}), lambda a: a.update(entities=[]),
])
def test_another_format_or_major_version_is_refused(fts1, change):
    alignment = copy.deepcopy(fts1[4])
    change(alignment)
    with pytest.raises(AnchorContractError):
        run(fts1, alignment)


def test_a_newer_minor_version_is_read(fts1):
    alignment = copy.deepcopy(fts1[4])
    alignment["version"] = "0.2"
    _, proposal = run(fts1, alignment)
    assert states(proposal)["stair"] == "confirmed"


def test_an_unknown_class_fails_that_entity_only(fts1):
    alignment = copy.deepcopy(fts1[4])
    for record in (alignment["entities"]["gate"]["reuse"], alignment["entities"]["gate"]["definitions"][0]["mappings"][0]):
        record["termId"] = NS + "RevolvingDoor"
    mapping, proposal = run(fts1, alignment)
    assert states(proposal)["gate"] == "unknown_class"
    assert "RevolvingDoor is not a class" in proposal["anchors"]["entities"]["gate"]["reason"]
    assert proposal["entities"]["gate"]["classes"] == ["SelfClosingLeaf"]  # the generator's own proposal, unconfirmed
    assert mapping["entities"]["gate"]["mapping"]["status"] == "proposed"
    assert states(proposal)["stair"] == "confirmed"


def test_a_class_of_another_ontology_is_unknown(fts1):
    alignment = copy.deepcopy(fts1[4])
    for record in (alignment["entities"]["gate"]["reuse"], alignment["entities"]["gate"]["definitions"][0]["mappings"][0]):
        record["termId"] = "https://example.invalid/other#SelfClosingLeaf"
    _, proposal = run(fts1, alignment)
    assert states(proposal)["gate"] == "unknown_class" and "namespace" in proposal["anchors"]["entities"]["gate"]["reason"]


def test_two_entities_anchored_to_one_class_need_a_declared_share(fts1):
    alignment = copy.deepcopy(fts1[4])
    sliding = copy.deepcopy(alignment["entities"]["gate"])
    sliding["definitions"][0]["definitionId"] = "def-fts1-3-7b"
    alignment["entities"]["sliding_lock"] = sliding
    with pytest.raises(ClassConflict):
        run(fts1, alignment)
    mapping, _ = run(fts1, alignment, shared_classes=True)
    assert mapping["entities"]["gate"]["sharedWith"] == ["sliding_lock"]
    assert mapping["entities"]["sliding_lock"]["mapping"]["status"] == "proposed"
    assert mapping["provenance"]["anchors"]["sliding_lock"] == "anchor-def-fts1-3-7b"


def test_a_persons_own_class_choice_wins_over_an_anchor(fts1):
    mapping, proposal = run(fts1, entity_classes={"stair": ["ModelStair"]})
    assert states(proposal)["stair"] == "overridden"
    assert proposal["entities"]["stair"]["note"] == "classes chosen by the reviewer"
    assert "anchor-def-fts1-3-1" not in mapping["reviews"]


def test_an_anchored_entity_can_still_be_rejected_in_review(fts1):
    mapping, proposal = run(fts1)
    result = apply_review(mapping, proposal, [{"kind": "entity", "name": "stair", "decision": "reject"}],
                          reviewer="Test Reviewer", date="2026-12-12")
    assert result.mapping["entities"]["stair"]["mapping"]["status"] == "rejected"
    assert "anchor-def-fts1-3-1" in result.mapping["reviews"]  # the original review stays traceable


# ── facts: a reviewed property is a hint for the property step, never a binding ─────────────────────────────────────

def test_a_reviewed_property_mapping_ranks_its_candidate_but_stays_proposed(fts1):
    mapping, proposal = run(fts1)
    fact = proposal["facts"]["stair.clear_width"]
    assert fact["anchorHints"][0]["path"] == ["clear_width_mm"] and fact["anchorHints"][0]["definitionId"] == "def-fts1-3-9"
    chosen = next(c for c in fact["candidates"] if c["id"] == fact["chosen"])
    assert chosen["value"]["path"] == ["clear_width_mm"] and chosen["features"]["anchor"] == 1.0
    assert all(g.startswith("ok") for g in chosen["gates"].values() if isinstance(g, str))
    assert mapping["facts"]["stair.clear_width"]["mapping"]["status"] == "proposed"
    assert "anchorHints" not in proposal["facts"]["stair_ladder.pitch_angle"]  # a property of another class: no path


def test_a_property_hint_never_bypasses_the_gates(fts1):
    rules, twin, schema, _, alignment = fts1
    changed = copy.deepcopy(schema)
    stair = next(d for d in changed if d.get("@id") == "ModelStair")
    stair["clear_width_mm"] = {"@type": "Set", "@class": "xsd:decimal"}  # cardinality changed: several widths
    _, proposal = generate(rules, twin, changed, created="2026-12-11", alignment=alignment, schema_sha256=SCHEMA_SHA)
    fact = proposal["facts"]["stair.clear_width"]
    assert all(c["value"].get("path") != ["clear_width_mm"] or c["value"].get("derive") for c in fact["candidates"])
    assert fact["chosen"] is None or next(c for c in fact["candidates"] if c["id"] == fact["chosen"])["value"].get("path") != ["clear_width_mm"]


# ── cardinality: a change can never silently invalidate a reviewed binding ──────────────────────────────────────────

@pytest.mark.parametrize("decl, expected", [
    ("xsd:decimal", ONE), ({"@type": "Optional", "@class": "xsd:decimal"}, OPTIONAL),
    ({"@type": "Set", "@class": "X"}, MANY), ({"@type": "List", "@class": "X"}, MANY), ({"@type": "Array", "@class": "X"}, MANY),
    ({"@type": "Cardinality", "@class": "X", "@min_cardinality": 1, "@max_cardinality": 3}, MANY),
    ({"@type": "Cardinality", "@class": "X", "@max_cardinality": 1}, OPTIONAL),
    ({"@type": "Cardinality", "@class": "X", "@cardinality": 1}, ONE),
    ({"@type": "Cardinality", "@class": "X", "@min_cardinality": 2}, MANY),
    ({"@type": "Foreign", "@class": "X"}, MANY),
])
def test_property_cardinality(decl, expected):
    assert cardinality(decl) == expected
    schema = Schema([{"@type": "@context", "@schema": "s#"}, {"@type": "Class", "@id": "A", "p": decl}])
    assert schema.target(decl)[1] is (expected == MANY)


@pytest.mark.parametrize("decl, error", [
    ({"@type": "Set", "@class": "xsd:decimal"}, True),
    ({"@type": "Cardinality", "@class": "xsd:decimal", "@max_cardinality": 4}, True),
    ({"@type": "Cardinality", "@class": "xsd:decimal", "@max_cardinality": 1}, False),
    ({"@type": "Optional", "@class": "xsd:decimal"}, False),
])
def test_a_reviewed_scalar_reading_of_a_property_that_became_a_list_is_refused(fts1, decl, error):
    rules, _, schema, gold, _ = fts1
    changed = copy.deepcopy(schema)
    next(d for d in changed if d.get("@id") == "ModelStair")["clear_width_mm"] = decl
    issues = [i for i in check_mapping(gold, changed, rules) if i.severity == "error" and "stair.clear_width" in i.where]
    assert bool(issues) is error, issues
    if error:
        assert "may hold several values" in issues[0].message


def test_an_anchor_survives_a_cardinality_change_but_the_binding_does_not(fts1):
    """The semantic mapping (class identity) stays valid when a property's cardinality changes; the reviewed reading
    of that property does not, and the deterministic check says so instead of reading one of several values."""
    rules, twin, schema, gold, alignment = fts1
    changed = copy.deepcopy(schema)
    next(d for d in changed if d.get("@id") == "ModelStair")["clear_width_mm"] = {"@type": "Set", "@class": "xsd:decimal"}
    changed_bytes = json.dumps(changed).encode()
    moved = copy.deepcopy(alignment)
    moved["ontology"]["sha256"] = hashlib.sha256(changed_bytes).hexdigest()
    for record in moved["entities"].values():  # the producer carried the decisions: fingerprints ignore cardinality
        for d in record["definitions"]:
            for m in d["mappings"]:
                if "review" in m:
                    m["review"].update(ontologySha256=moved["ontology"]["sha256"], carriedFrom=SCHEMA_SHA)
    mapping, proposal = generate(rules, twin, changed, created="2026-12-11", alignment=moved,
                                 schema_sha256=moved["ontology"]["sha256"])
    assert states(proposal)["stair"] == "confirmed"
    assert any("may hold several values" in i.message for i in check_mapping(gold, changed, rules) if i.severity == "error")


# ── without anchors nothing changes ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(CASES))
def test_without_an_alignment_the_output_is_unchanged(name):
    rules, twin, schema, _ = case(name)
    before = generate(rules, twin, schema, created="2026-12-11")
    after = generate(rules, twin, schema, created="2026-12-11", alignment=None, schema_sha256="f" * 64)
    strip = lambda p: {k: v for k, v in p.items() if k != "timing"}  # noqa: E731
    assert before[0] == after[0] and strip(before[1]) == strip(after[1])
    assert before[1]["configuration"]["anchors"] is None and "anchors" not in before[1]


def test_anchors_are_deterministic(fts1):
    a, b = run(fts1), run(fts1)
    strip = lambda p: {k: v for k, v in p.items() if k != "timing"}  # noqa: E731
    assert a[0] == b[0] and strip(a[1]) == strip(b[1])


def test_resolve_carves_subtrees_another_anchor_claims(fts1):
    rules, _, schema, _, alignment = fts1
    found = resolve(alignment, rules, schema, schema_sha256=SCHEMA_SHA)
    assert found.anchors["access_component"].classes == ("AccessComponent", "MaintenancePlatform")
    assert found.anchors["stair"].classes == ("ModelStair",)


# ── a simulated review needs fewer decisions, and the RUML result keeps the provenance ──────────────────────────────

def test_anchors_preselect_but_every_entity_still_needs_a_persons_decision(fts1):
    _, _, _, gold, _ = fts1
    mapping, anchored = run(fts1)
    decisions = [d for d in simulate_review(anchored, gold) if d["kind"] == "entity"]
    by_name = {d["name"]: d["decision"] for d in decisions}
    exact = {n for n, a in anchored["anchors"]["entities"].items() if a["state"] == "confirmed" and a.get("reuse") == "equivalent"}
    assert exact and all(by_name[n] == "confirm" for n in exact)  # the exact anchors preselected the gold classes ...
    assert by_name["step"] == "correct"  # ... a narrower one only its subset: the person widens it if the twin allows
    assert summarize_mapping(mapping)["anchoredEntities"] == {}  # nothing counts as reviewed before a decision
    reviewed = apply_review(mapping, anchored, decisions, reviewer="Test Reviewer", date="2026-12-12").mapping
    stair = summarize_mapping(reviewed)["anchoredEntities"]["stair"]
    assert stair["definitionId"] == "def-fts1-3-1" and stair["reviewer"] == "Simulated reviewer (fixture)"
    assert stair["confirmedBy"] == "Test Reviewer" and stair["confirmedOn"] == "2026-12-12"


def test_the_contract_refuses_an_entry_confirmed_only_by_an_ontology_anchor(fts1):
    mapping, _ = run(fts1)
    forged = copy.deepcopy(mapping)
    forged["entities"]["stair"]["mapping"].update(status="confirmed", review=mapping["provenance"]["anchors"]["stair"])
    with pytest.raises(InvalidBinding, match="twin-mapping review"):
        parse_mapping(forged)


# ── HTTP ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ODOS_TWIN_MAPPING_MODEL", "off")
    monkeypatch.delenv("ODOS_TWIN_MAPPING_RERANK", raising=False)

    def job_rules(job_id: str, rule_set: str, acknowledge: str | None = None) -> tuple[bytes, str]:
        raise HTTPException(409, "no rules")

    app = FastAPI()
    app.include_router(create_router(job_rules))
    return TestClient(app)


def _files(schema: bool = True, alignment: bytes | None = None) -> dict:
    rules_path, twin_path, schema_path, _ = CASES["fts1-twin03"]
    files = {"rules": ("rules.json", rules_path.read_bytes(), "application/json"),
             "twin": ("twin.json", twin_path.read_bytes(), "application/json"),
             "alignment": ("alignment.json", alignment if alignment is not None else ALIGNMENT_FILE.read_bytes(), "application/json")}
    if schema:
        files["twinSchema"] = ("schema.json", schema_path.read_bytes(), "application/json")
    return files


def test_api_verifies_anchors_when_the_schema_file_is_the_reviewed_ontology(client):
    res = client.post("/api/twin-mapping/proposals", files=_files())
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mapping"]["entities"]["stair"]["mapping"]["status"] == "proposed"
    assert body["mapping"]["provenance"]["anchors"]["stair"] in body["mapping"]["reviews"]
    assert body["proposal"]["anchors"]["entities"]["stair"]["state"] == "confirmed"
    assert body["proposal"]["configuration"]["anchors"]["schemaSha256"] == SCHEMA_SHA


def test_api_without_the_schema_file_only_proposes_anchored_classes(client):
    body = client.post("/api/twin-mapping/proposals", files=_files(schema=False)).json()
    assert body["mapping"]["entities"]["stair"]["mapping"]["status"] == "proposed" and not body["mapping"]["reviews"]


def test_api_refuses_an_alignment_of_another_format(client):
    res = client.post("/api/twin-mapping/proposals", files=_files(alignment=b'{"format": "something-else"}'))
    assert res.status_code == 422 and res.json()["code"] == "invalid_alignment"


# ── with the real engine (skipped without one) ───────────────────────────────────────────────────────────────────────

def test_with_the_engine_anchors_decide_nothing_alone_and_never_contradict_the_gold(fts1):
    from odos.validation.ruml.pipeline import run_ruml_validation

    engine = real_engine("2026-12-11T12:00:00Z", 900)
    rules, twin, _, gold, _ = fts1

    def statuses(mapping: dict) -> dict:
        binding, out = compile_mapping(mapping), {}
        for rule in rules["rules"]:
            if rule.get("type") == "requirement":
                result = run_ruml_validation(rules, rule["id"], twin, binding, engine, twin_name="t", rule_source_name="s")
                if result.conversion.supported:
                    out.update({(rule["id"], r.objectId): r.status for r in result.records})
        return out

    mapping, proposal = run(fts1)
    decided = {"COMPLIANT", "NON_COMPLIANT"}
    assert not [k for k, v in statuses(mapping).items() if v in decided]
    reviewed = apply_review(mapping, proposal, simulate_review(proposal, gold), reviewer="Test Reviewer",
                            date="2026-12-12", ruleset=rules).mapping
    expected, got = statuses(gold), statuses(reviewed)
    assert not [k for k in got if got[k] in decided and expected.get(k) in decided and got[k] != expected[k]]
