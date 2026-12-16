"""Reuse of reviewed definition mappings for the entities and facts of an extracted rule set (`rule_alignment`).
Fictional ontology and rule set: a reviewed exact or narrower match is reused without a second review; nothing else
becomes a binding, and contradictions withhold the reuse."""

import json

import pytest
from test_ontology_mapping_api import BASE, accept, api, decide, put_ontology, row  # noqa: F401 (fixture)

from odos.ontology_mapping import store
from odos.ontology_mapping.llm_context import applicable_entries
from odos.ontology_mapping.model import Decision
from odos.ontology_mapping.parsers import parse_ontology
from odos.ontology_mapping.rule_alignment import align
from odos.validation.shared import anchors

NS = "https://example.invalid/odos/tests/plant#"
SCHEMA = [
    {"@type": "@context", "@base": "https://example.invalid/odos/tests/plant/data/", "@schema": NS},
    {"@type": "Class", "@id": "Asset", "@abstract": []},
    {"@type": "Class", "@id": "Space", "@inherits": "Asset", "@abstract": [], "clear_height_m": "xsd:decimal",
     "@documentation": {"@comment": "An enclosed space.", "@properties": {"clear_height_m": "Clear height in metres."}}},
    {"@type": "Class", "@id": "WorkRoom", "@inherits": "Space", "headcount": "xsd:nonNegativeInteger"},
    {"@type": "Class", "@id": "Laboratory", "@inherits": "WorkRoom"},
    {"@type": "Class", "@id": "StoreRoom", "@inherits": "Space"},
    {"@type": "Class", "@id": "Hall", "@inherits": "Asset", "declared_category": "xsd:boolean",
     "spaces": {"@type": "Set", "@class": "Space"}},
    {"@type": "Class", "@id": "Shed", "@inherits": "Asset"},
]
ONTOLOGY = parse_ontology(json.dumps(SCHEMA).encode(), "plant.json")
TERMS = ONTOLOGY.by_id()


def entry(term, *mappings, governs=None, uncertainty=None, validation=None, element="doc/s-2/p-1", names=None):
    return {"definitionId": f"def-{term.lower().replace(' ', '-')}", "term": term, "names": names or [term],
            "elementId": element, "elementIds": [element], "citation": "§ 2", "definitionText": "…",
            "scope": {"kind": "document" if governs is None else "part", "governsElementId": governs},
            **({"uncertainty": uncertainty} if uncertainty else {}), **({"validation": validation} if validation else {}),
            "mappings": [{"relation": rel, "ontologyTerm": {"id": NS + local, "curie": f"plant:{local}",
                                                            "kind": TERMS[NS + local].kind, "label": local}}
                         for local, rel in mappings]}


def rules(entities, facts=None, rule_list=None):
    return {"schemaVersion": "3.0", "document": {"id": "plant-doc-2026"}, "entities": entities, "facts": facts or {},
            "rules": rule_list or []}


def twin_classes(ruleset, result):
    """The twin classes the consumer (`validation.shared.anchors`) gives each reusable entity once its mappings carry a
    complete review on this ontology file: the term's class and subclasses, without subtrees claimed more specifically."""
    reviewed = json.loads(json.dumps(result))
    for record in reviewed["entities"].values():
        for m in (m for d in record["definitions"] for m in d["mappings"] if m["reuse"] != "hint"):
            m["review"] = {"reviewer": "R", "decidedAt": "2026-12-12T10:00:00+00:00", "ontologySha256": ONTOLOGY.sha256,
                           "objectFingerprint": "0" * 16, "definitionFingerprint": "1" * 16}
    found = anchors.resolve(reviewed, ruleset, SCHEMA, schema_sha256=ONTOLOGY.sha256)
    return {n: list(a.classes) for n, a in found.accepted().items()}


def test_an_exact_match_is_reused_and_names_the_instantiated_subclasses():
    ruleset = rules({"work_room": {"label": "Work room"}})
    result = align(ruleset, [entry("Work rooms", ("WorkRoom", "skos:exactMatch"))], ONTOLOGY)
    record = result["entities"]["work_room"]
    assert record["reuse"] == {"termId": NS + "WorkRoom", "reuse": "equivalent", "relation": "skos:exactMatch"}
    assert record["definitions"][0]["link"] == "same name"
    assert twin_classes(ruleset, result) == {"work_room": ["Laboratory", "WorkRoom"]}


def test_a_narrower_class_is_reused_as_a_subset_and_stays_narrow():
    result = align(rules({"building": {"label": "Building"}}), [entry("Buildings", ("Hall", "skos:narrowMatch"))], ONTOLOGY)
    assert result["entities"]["building"]["reuse"] == {"termId": NS + "Hall", "reuse": "subset", "relation": "skos:narrowMatch"}


@pytest.mark.parametrize("local, relation, why", [
    ("Space", "skos:broadMatch", "skos:broadMatch is not the same thing"),
    ("Space", "skos:closeMatch", "skos:closeMatch is not the same thing"),
    ("Space", "skos:relatedMatch", "skos:relatedMatch is not the same thing"),
    ("Space/clear_height_m", "skos:exactMatch", "a property term"),
])
def test_approximate_relations_and_property_terms_are_hints_only(local, relation, why):
    ruleset = rules({"work_room": {"label": "Work room"}})
    result = align(ruleset, [entry("Work room", (local, relation))], ONTOLOGY)
    record = result["entities"]["work_room"]
    assert record["reuse"] is None and twin_classes(ruleset, result) == {}
    assert record["definitions"][0]["mappings"][0] | {"why": why} == record["definitions"][0]["mappings"][0]
    assert record["definitions"][0]["mappings"][0]["reuse"] == "hint"


@pytest.mark.parametrize("kwargs", [{"governs": "doc/s-4"}, {"uncertainty": ["deeming"]}, {"uncertainty": ["scope_default"]},
                                    {"validation": "ambiguous"}])
def test_a_scoped_or_uncertain_definition_is_not_reused(kwargs):
    result = align(rules({"work_room": {"label": "Work room"}}), [entry("Work room", ("WorkRoom", "skos:exactMatch"), **kwargs)], ONTOLOGY)
    assert result["entities"]["work_room"]["reuse"] is None


def test_a_layout_flag_is_not_doubt():
    result = align(rules({"work_room": {"label": "Work room"}}),
                   [entry("Work room", ("WorkRoom", "skos:exactMatch"), uncertainty=["spans_pages"])], ONTOLOGY)
    assert result["entities"]["work_room"]["reuse"]["reuse"] == "equivalent"


def test_a_qualified_entity_is_not_the_defined_term():
    ruleset = rules({"work_room_in_basement": {"label": "Work room in the basement", "is": "work_room"},
                     "work_room": {"label": "Work room"}})
    result = align(ruleset, [entry("Work rooms", ("WorkRoom", "skos:exactMatch"))], ONTOLOGY)
    assert "work_room_in_basement" not in result["entities"]
    assert twin_classes(ruleset, result) == {"work_room": ["Laboratory", "WorkRoom"]}


def test_a_definition_rule_links_an_entity_whose_name_differs():
    rule = {"id": "d-wr", "type": "definition", "defines": "wr", "text": "Work rooms are rooms for work.",
            "src": [{"element": "doc/s-2/p-1"}]}
    result = align(rules({"wr": {"label": "WR"}}, rule_list=[rule]), [entry("Work rooms", ("WorkRoom", "skos:exactMatch"))], ONTOLOGY)
    assert result["entities"]["wr"]["definitions"][0]["link"] == "definition rule d-wr"
    assert result["entities"]["wr"]["reuse"]["termId"] == NS + "WorkRoom"


def test_two_definitions_reaching_different_terms_are_a_conflict():
    result = align(rules({"hall": {"label": "Hall"}}),
                   [entry("Hall", ("Hall", "skos:exactMatch")), entry("Halls", ("Shed", "skos:exactMatch"), element="doc/s-3")], ONTOLOGY)
    record = result["entities"]["hall"]
    assert record["reuse"] is None and record["conflicts"][0]["kind"] == "several_terms"


def test_a_concept_naming_another_term_is_a_conflict():
    result = align(rules({"hall": {"label": "Hall", "concept": NS + "Shed"}}), [entry("Hall", ("Hall", "skos:exactMatch"))], ONTOLOGY)
    assert result["entities"]["hall"]["conflicts"] == [{"kind": "concept_disagrees", "concept": NS + "Shed"}]
    assert result["entities"]["hall"]["reuse"] is None


def test_the_rule_hierarchy_must_agree_with_the_ontology():
    entities = {"room": {"label": "Room"}, "store_room": {"label": "Store room", "is": "room"}}
    agreeing = align(rules(entities), [entry("Room", ("Space", "skos:exactMatch")),
                                       entry("Store rooms", ("StoreRoom", "skos:exactMatch"), element="doc/s-3")], ONTOLOGY)
    assert not agreeing["entities"]["store_room"]["conflicts"]
    assert twin_classes(rules(entities), agreeing) == {"room": ["Laboratory", "Space", "WorkRoom"], "store_room": ["StoreRoom"]}
    contradicting = align(rules(entities), [entry("Room", ("WorkRoom", "skos:exactMatch")),
                                            entry("Store rooms", ("StoreRoom", "skos:exactMatch"), element="doc/s-3")], ONTOLOGY)
    assert contradicting["entities"]["store_room"]["conflicts"][0]["kind"] == "hierarchy"
    assert twin_classes(rules(entities), contradicting) == {"room": ["Laboratory", "WorkRoom"]}


def test_two_entities_reusing_one_term_are_reported():
    result = align(rules({"building": {"label": "Building"}, "plant": {"label": "Plant"}}),
                   [entry("Building", ("Hall", "skos:narrowMatch")), entry("Plant", ("Hall", "skos:narrowMatch"), element="doc/s-3")], ONTOLOGY)
    assert result["entities"]["building"]["sharedWith"] == ["plant"]
    assert result["entities"]["plant"]["sharedWith"] == ["building"]


def test_a_fact_reuses_semantics_and_gets_a_path_only_on_the_entitys_class():
    facts = {"work_room.clear_height": {"label": "clear height", "type": "quantity", "unit": "m"},
             "hall.category": {"label": "category", "type": "boolean"}}
    rule = {"id": "r-1", "type": "requirement", "text": "…", "src": [{"element": "doc/s-5"}], "subject": "work_room",
            "require": {"op": ">=", "args": [{"fact": "work_room.clear_height"}, {"value": 2.5, "unit": "m"}]}}
    result = align(rules({"work_room": {"label": "Work room"}, "hall": {"label": "Hall"}}, facts, [rule]),
                   [entry("Work room", ("WorkRoom", "skos:exactMatch")),
                    entry("clear height", ("Space/clear_height_m", "skos:exactMatch"), element="doc/s-3"),
                    entry("category", ("Hall/declared_category", "skos:relatedMatch"), element="doc/s-4")], ONTOLOGY)
    height = result["facts"]["work_room.clear_height"]
    assert height["readByRules"] and height["definitions"][0]["mappings"][0]["path"] == ["clear_height_m"]
    category = result["facts"]["hall.category"]["definitions"][0]["mappings"][0]
    assert category["reuse"] == "hint" and "path" not in category and not result["facts"]["hall.category"]["readByRules"]
    assert result["summary"]["factsWithReusableSemantics"] == 1


def test_without_reviewed_mappings_nothing_is_aligned():
    ruleset = rules({"work_room": {"label": "Work room"}})
    result = align(ruleset, [], ONTOLOGY)
    assert result["entities"] == {} and result["facts"] == {} and twin_classes(ruleset, result) == {}


def test_only_accepted_current_decisions_reach_the_alignment(api):  # noqa: F811
    client, job_id, directory = api
    put_ontology(client, job_id)
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    room, building = row(view, "Aufenthaltsräume"), row(view, "Gebäude")
    accept(client, job_id, "Aufenthaltsräume", "OccupiedRoom", "skos:exactMatch", "Same room concept.")
    assert decide(client, job_id, definitionId=building["definition"]["id"], objectId=BASE + "SchoolBuilding", action="reject",
                  comment="tested rejection", reviewer="R").status_code == 200
    state, ontology = store.read(directory)
    definitions = json.loads((directory / "definitions.json").read_text(encoding="utf-8"))
    decisions = [Decision.model_validate(d) for d in state["decisions"]]
    entries = applicable_entries([d for d in decisions if d.status == "accepted"], ontology, definitions)
    ruleset = rules({"aufenthaltsraum": {"label": "Aufenthaltsraum"}, "gebaeude": {"label": "Gebäude"}})
    result = align(ruleset, entries, ontology, decisions)
    assert result["entities"]["aufenthaltsraum"]["reuse"]["termId"] == BASE + "OccupiedRoom"
    anchor = result["entities"]["aufenthaltsraum"]["definitions"][0]
    # the handover keeps who decided what on which ontology version, and where the definition applies
    assert (result["format"], result["version"]) == ("odos-rule-alignment", "0.2")
    assert result["ruleSet"]["document"] == "plant-doc-2026" and "mappingSetId" not in result  # identity: see test_rule_alignment_identity.py
    assert result["ontology"] == {"id": ontology.id, "version": ontology.version, "sha256": ontology.sha256}
    review = anchor["mappings"][0]["review"]
    reviewed = next(d for d in decisions if d.definitionId == anchor["definitionId"] and d.status == "accepted")
    assert review == {"reviewer": reviewed.reviewer, "decidedAt": reviewed.decidedAt, "ontologySha256": ontology.sha256,
                      "objectFingerprint": reviewed.objectFingerprint, "definitionFingerprint": reviewed.definitionFingerprint}
    assert anchor["scope"]["kind"] and "governsElementId" in anchor["scope"] and anchor["mappings"][0]["relation"] == "skos:exactMatch"
    assert "gebaeude" not in result["entities"]  # a rejected mapping is never reused
    assert room["definition"]["id"] == result["entities"]["aufenthaltsraum"]["definitions"][0]["definitionId"]
