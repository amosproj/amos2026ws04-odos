"""Ontology import: TerminusDB, the earlier ODOS schema, and RDF (Turtle, RDF/XML, JSON-LD) through rdflib."""

import json

import pytest
from ontology_samples import JSONLD, JSONLD_REMOTE, ODOS_SCHEMA, RDFXML, TURTLE, XML_ENTITY, terminus
from synthetic_domains import EQUIPMENT_ONTOLOGY, ROBOT_ONTOLOGY, SCHOOL_ONTOLOGY

from odos.ontology_mapping.parsers import OntologyError, parse_ontology
from odos.ontology_mapping.store import term_fingerprint


@pytest.mark.parametrize("path", [SCHOOL_ONTOLOGY, ROBOT_ONTOLOGY, EQUIPMENT_ONTOLOGY], ids=["school", "robot", "equipment"])
def test_the_terminusdb_fixtures_are_read_with_inheritance_properties_and_enums(path):
    ontology = parse_ontology(path.read_bytes(), "ontology.json")
    terms = ontology.by_id()
    kinds = {t.kind for t in ontology.terms}
    assert ontology.format == "terminusdb" and kinds == {"class", "property", "enum", "enum_value"}
    schema = json.loads(path.read_text())[0]["@schema"]
    asset = terms[schema + "Asset"]
    assert asset.abstract and asset.description
    children = [t for t in ontology.terms if schema + "Asset" in t.parents]
    assert children, "@inherits becomes parents"
    identifier = terms[schema + "Asset/identifier"]
    assert identifier.kind == "property" and identifier.owner == asset.id and identifier.iri == schema + "identifier"
    assert identifier.range == "http://www.w3.org/2001/XMLSchema#string"
    assert all(t.curie.split(":", 1)[0] in ontology.namespaces for t in ontology.terms)
    assert [t.id for t in ontology.terms] == sorted(t.id for t in ontology.terms)


def test_the_same_file_always_gives_the_same_ontology():
    data = SCHOOL_ONTOLOGY.read_bytes()
    assert parse_ontology(data, "a.json").model_dump(exclude={"filename"}) == parse_ontology(data, "b.json").model_dump(exclude={"filename"})


def test_terminusdb_keeps_the_cardinality_of_a_property_and_it_does_not_change_a_decision_fingerprint():
    def read(**properties):
        return parse_ontology(json.dumps(terminus({"@type": "Class", "@id": "Stair", **properties},
                                                  {"@type": "Class", "@id": "Flight"})).encode(), "s.json").by_id()

    terms = read(code="xsd:string", note={"@type": "Optional", "@class": "xsd:string"}, flights={"@type": "Set", "@class": "Flight"},
                 order={"@type": "List", "@class": "Flight"}, grid={"@type": "Array", "@class": "Flight"},
                 pair={"@type": "Cardinality", "@class": "Flight", "@min": 1, "@max": 2})
    found = {name: terms[f"https://example.invalid/t#Stair/{name}"].cardinality for name in ("code", "note", "flights", "order", "grid", "pair")}
    assert found == {"code": "one", "note": "optional", "flights": "many", "order": "many", "grid": "many", "pair": "many"}
    assert terms["https://example.invalid/t#Stair"].cardinality is None  # only properties have one
    # a format that does not state it leaves it unknown, and a change of cardinality alone is not a change of meaning
    assert all(t.cardinality is None for t in parse_ontology(TURTLE.encode(), "o.ttl").terms)
    assert term_fingerprint(read(flights={"@type": "Set", "@class": "Flight"})["https://example.invalid/t#Stair/flights"]) == term_fingerprint(
        read(flights={"@type": "Optional", "@class": "Flight"})["https://example.invalid/t#Stair/flights"])


def test_terminusdb_multilingual_documentation_and_relations():
    ontology = parse_ontology(json.dumps(terminus(
        {"@type": "Class", "@id": "Stair", "@documentation": [{"@language": "en", "@label": "Stair", "@comment": "A stair."},
                                                              {"@language": "de", "@label": "Treppe"}],
         "flights": {"@type": "Set", "@class": "Flight"}},
        {"@type": "Class", "@id": "Flight"})).encode(), "s.json")
    terms = ontology.by_id()
    stair = terms["https://example.invalid/t#Stair"]
    assert stair.label == "Stair" and {(l.value, l.lang) for l in stair.labels} == {("Stair", "en"), ("Treppe", "de")}
    assert terms["https://example.invalid/t#Stair/flights"].range == "https://example.invalid/t#Flight"


def test_turtle_with_skos_labels_inheritance_domains_and_a_namespace_collision():
    ontology = parse_ontology(TURTLE.encode(), "vocabulary.ttl")
    terms = ontology.by_id()
    assert ontology.format == "turtle" and ontology.version == "2.1" and ontology.title == "Fictional machinery vocabulary"
    cell = terms["https://example.invalid/fictional-machinery#RobotCell"]
    assert cell.label == "robot cell" and "robot workstation" in cell.synonyms and "Roboterzelle" in {l.value for l in cell.labels}
    assert cell.parents == ["https://example.invalid/fictional-machinery#Installation"]
    assert cell.description.startswith("An installation")
    prop = terms["https://example.invalid/fictional-machinery#hasEmergencyStop"]
    assert (prop.kind, prop.owner, prop.range) == ("property", cell.id, "https://example.invalid/fictional-machinery#EmergencyStopDevice")
    # two classes named Guard in two namespaces stay two terms with their own identifiers and prefixes
    guards = sorted(t.curie for t in ontology.terms if t.localName == "Guard")
    assert guards == ["fm:Guard", "safety:Guard"]
    assert terms["https://example.invalid/fictional-machinery#Undocumented"].description is None  # missing descriptions are fine


def test_rdfxml_and_jsonld_are_read():
    xml = parse_ontology(RDFXML.encode(), "onto.owl")
    assert xml.format == "rdfxml" and xml.by_id()["https://example.invalid/xml-onto#Guardrail"].parents == ["https://example.invalid/xml-onto#Component"]
    jsonld = parse_ontology(JSONLD.encode(), "onto.jsonld")
    terms = jsonld.by_id()
    assert jsonld.format == "json-ld" and terms["https://example.invalid/jsonld#Concept1"].kind == "concept"
    assert terms["https://example.invalid/jsonld#Concept1"].parents == ["https://example.invalid/jsonld#Concept0"]
    assert {l.value for l in terms["https://example.invalid/jsonld#Stair"].labels} == {"Treppe", "stair"}


def test_the_earlier_odos_schema_format_is_still_read_and_parent_id_is_not_inheritance():
    ontology = parse_ontology(json.dumps(ODOS_SCHEMA).encode(), "plant.json")
    cell = ontology.by_id()["urn:odos:uploaded:plant:Cell"]
    assert ontology.format == "odos-schema" and cell.parents == [] and cell.label == "Robot cell"
    assert ontology.by_id()["urn:odos:uploaded:plant:Cell/height"].owner == cell.id


@pytest.mark.parametrize("data, name, code", [
    (b"", "x.json", "empty"),
    (b"{not json", "x.json", "invalid_json"),
    (b'{"hello": 1}', "x.json", "unsupported_format"),
    (JSONLD_REMOTE.encode(), "x.jsonld", "remote_context"),
    (XML_ENTITY.encode(), "x.owl", "unsupported_xml"),
    (b"this is not an ontology at all", "x.ttl", "unsupported_format"),
    (json.dumps(terminus({"@type": "Class", "@id": "A"}, {"@type": "Class", "@id": "A"})).encode(), "x.json", "duplicate_id"),
    (json.dumps([{"@type": "@context"}, {"@type": "Class", "@id": "A"}]).encode(), "x.json", "invalid_ontology"),
    (json.dumps({"id": "x", "classes": []}).encode(), "x.json", "no_terms"),
    ("￾".encode("utf-16"), "x.json", "encoding"),
])
def test_invalid_input_is_refused_with_a_reason(data, name, code):
    with pytest.raises(OntologyError) as error:
        parse_ontology(data, name)
    assert error.value.code == code and error.value.message
