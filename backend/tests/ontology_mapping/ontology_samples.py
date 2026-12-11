"""Small invented ontologies in every supported serialisation (fictional namespaces under example.invalid)."""

TURTLE = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix fm: <https://example.invalid/fictional-machinery#> .
@prefix safety: <https://example.invalid/fictional-safety#> .

<https://example.invalid/fictional-machinery> a owl:Ontology ; owl:versionInfo "2.1" ; rdfs:label "Fictional machinery vocabulary"@en .

fm:Installation a owl:Class ; rdfs:label "Installation"@en, "Anlage"@de .
fm:RobotCell a owl:Class ; rdfs:subClassOf fm:Installation ;
    skos:prefLabel "robot cell"@en, "Roboterzelle"@de ; skos:altLabel "robot workstation"@en ;
    skos:definition "An installation in which one or more robots work behind safeguarding."@en .
fm:Guard a owl:Class ; rdfs:label "Guard"@en ; rdfs:comment "Physical barrier that separates persons from a hazard."@en .
fm:EmergencyStopDevice a owl:Class ; rdfs:label "emergency stop device"@en .
fm:hasEmergencyStop a owl:ObjectProperty ; rdfs:label "has emergency stop"@en ; rdfs:domain fm:RobotCell ; rdfs:range fm:EmergencyStopDevice .
fm:fenceHeight a owl:DatatypeProperty ; rdfs:label "fence height"@en ; rdfs:domain fm:Guard ; rdfs:range xsd:decimal .
fm:Undocumented a owl:Class .

safety:Guard a owl:Class ; rdfs:label "Guard"@en ; rdfs:comment "Person who watches the entrance of a plant (security staff)."@en .
"""

RDFXML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:owl="http://www.w3.org/2002/07/owl#">
  <owl:Class rdf:about="https://example.invalid/xml-onto#Platform"><rdfs:label xml:lang="en">platform</rdfs:label></owl:Class>
  <owl:Class rdf:about="https://example.invalid/xml-onto#Guardrail">
    <rdfs:label xml:lang="de">Umwehrung</rdfs:label><rdfs:subClassOf rdf:resource="https://example.invalid/xml-onto#Component"/>
  </owl:Class>
  <owl:Class rdf:about="https://example.invalid/xml-onto#Component"/>
</rdf:RDF>
"""

JSONLD = """{
  "@context": {"rdfs": "http://www.w3.org/2000/01/rdf-schema#", "owl": "http://www.w3.org/2002/07/owl#",
               "skos": "http://www.w3.org/2004/02/skos/core#", "ex": "https://example.invalid/jsonld#"},
  "@graph": [
    {"@id": "ex:Stair", "@type": "owl:Class", "rdfs:label": [{"@value": "Treppe", "@language": "de"}, {"@value": "stair", "@language": "en"}]},
    {"@id": "ex:Concept1", "@type": "skos:Concept", "skos:prefLabel": "Wartungsstelle", "skos:broader": {"@id": "ex:Concept0"}},
    {"@id": "ex:Concept0", "@type": "skos:Concept", "skos:prefLabel": "Stelle"}
  ]
}"""

JSONLD_REMOTE = '{"@context": "https://example.invalid/context.jsonld", "@id": "x", "@type": "Class"}'

XML_ENTITY = """<?xml version="1.0"?>
<!DOCTYPE rdf:RDF [<!ENTITY a "aaaaaaaaaaaaaaaa">]>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/>
"""

ODOS_SCHEMA = {"id": "plant", "classes": [{"id": "Cell", "name": "Robot cell", "parentId": "Line",
                                            "properties": [{"id": "height", "name": "height", "type": "decimal"}]}]}


def terminus(*classes: dict, schema: str = "https://example.invalid/t#") -> list[dict]:
    return [{"@type": "@context", "@schema": schema, "@base": "https://example.invalid/data/", "xsd": "http://www.w3.org/2001/XMLSchema#"},
            *classes]
