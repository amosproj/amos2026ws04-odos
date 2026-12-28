"""Object references of plain-JSON twins (`odos.validation.shared.twin_indexer`): a string that is the id of another object
of the twin is lifted as an edge to that object, so that SHACL shapes and the twin index can follow relationships.

All twins here are invented (a small storage depot); none of the data comes from a real asset.
"""

from __future__ import annotations

import json
from typing import Any

from rdflib import BNode, Graph, Literal, RDF, URIRef

from odos.validation import (
    GeneratedShapeResult,
    RuleScoutBundle,
    execute_shacl_for_rule,
    index_twin,
    load_twin_graph,
    run_technical_gate,
    run_validation_pipeline,
)
from odos.validation.shared.twin_indexer import ODOS_TWIN_NS as TWIN


def _depot(*, heavy_load_kg: float = 480.0, loose_text: str = "see bay plan") -> list[dict[str, Any]]:
    """TerminusDB-style documents: `@id` is `Class/identifier`, a reference is the id of the target as a plain string."""
    return [
        # The bays are referenced before they are defined: resolution must not depend on the order of the documents.
        {
            "@id": "Depot/north",
            "@type": "Depot",
            "identifier": "north",
            "name": "Depot Nord (invented)",
            "zone": "cold",
            "bays": ["Bay/a", "Bay/b"],
            "keeper": "Keeper/ines",
            "remark": loose_text,
            "overflow": "Bay/unknown",
            "bay_count": 2,
            "staffed": True,
        },
        {"@id": "Keeper/ines", "@type": "Keeper", "identifier": "ines", "badge": "K-17"},
        {"@id": "Bay/a", "@type": "Bay", "identifier": "a", "depot": "Depot/north", "shelves": ["Shelf/a1", "Shelf/a2"]},
        {"@id": "Bay/b", "@type": "Bay", "identifier": "b", "depot": "Depot/north", "shelves": ["Shelf/b1"]},
        {"@id": "Shelf/a1", "@type": "Shelf", "identifier": "a1", "load_kg": 120.0},
        {"@id": "Shelf/a2", "@type": "Shelf", "identifier": "a2", "load_kg": 310.5},
        {"@id": "Shelf/b1", "@type": "Shelf", "identifier": "b1", "load_kg": heavy_load_kg},
    ]


def _lift(twin: Any) -> Graph:
    graph, fmt = load_twin_graph(json.dumps(twin).encode("utf-8"), filename="depot.json")
    assert fmt == "json"
    return graph


def _index(twin: Any, **limits: int):
    return index_twin(json.dumps(twin).encode("utf-8"), twin_name="depot.json", **limits)


SHAPE_PREFIXES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix twin: <urn:odos:twin:> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""

# Depot -> bays -> shelves -> load_kg: three hops, two of them object references.
SHELF_LOAD_PATH_SHAPE = SHAPE_PREFIXES + """
twin:DepotShelfLoadShape a sh:NodeShape ;
    sh:targetClass twin:Depot ;
    sh:property [
        sh:path ( twin:bays twin:shelves twin:load_kg ) ;
        sh:minCount 1 ;
        sh:maxInclusive 500.0 ;
        sh:message "No shelf of a depot may carry more than 500 kg." ;
    ] .
"""

KEEPER_NODE_SHAPE = SHAPE_PREFIXES + """
twin:DepotKeeperShape a sh:NodeShape ;
    sh:targetClass twin:Depot ;
    sh:property [
        sh:path twin:keeper ;
        sh:minCount 1 ;
        sh:class twin:Keeper ;
        sh:node [ sh:property [ sh:path twin:badge ; sh:minCount 1 ] ] ;
        sh:message "A depot names a keeper who holds a badge." ;
    ] .
"""

SHELF_LOAD_RULE = {
    "schemaVersion": "2.0",
    "id": "depot-shelf-load",
    "source": {"documentId": "depot-code", "citation": "Depot code 4.2 (invented)"},
    "classification": {
        "type": "obligation",
        "normativeCategory": "substantive",
        "summary": "No shelf of a depot may carry more than 500 kg.",
    },
    "applicability": {"targets": [{"entity": "depot", "entityType": "Depot", "description": "shelf load"}]},
    "requirements": [{"kind": "numeric", "fact": "load_kg", "operator": "<=", "value": 500, "unit": "kg"}],
    "review": {"status": "approved", "machineCheckable": True},
}


def test_a_string_holding_an_object_id_becomes_an_edge_to_that_object() -> None:
    graph = _lift(_depot())
    depot, keeper = TWIN["Depot_north"], TWIN["Keeper_ines"]

    # The edge ends at the very node the referenced object is lifted to (the one carrying its type and attributes).
    assert (keeper, RDF.type, TWIN["Keeper"]) in graph
    assert (keeper, TWIN["badge"], Literal("K-17")) in graph
    assert set(graph.objects(depot, TWIN["keeper"])) == {keeper}
    assert (TWIN["Bay_a"], TWIN["depot"], depot) in graph  # back reference, target defined earlier in the file

    # Nothing of the reference is left behind as text.
    assert not any(isinstance(o, Literal) and "/" in str(o) and str(o) != "Bay/unknown" for o in graph.objects())


def test_a_list_of_object_ids_becomes_one_edge_per_element() -> None:
    graph = _lift(_depot())

    assert set(graph.objects(TWIN["Depot_north"], TWIN["bays"])) == {TWIN["Bay_a"], TWIN["Bay_b"]}
    assert set(graph.objects(TWIN["Bay_a"], TWIN["shelves"])) == {TWIN["Shelf_a1"], TWIN["Shelf_a2"]}
    for bay in (TWIN["Bay_a"], TWIN["Bay_b"]):
        assert (bay, RDF.type, TWIN["Bay"]) in graph


def test_no_reference_points_at_a_node_that_is_not_an_object_of_the_twin() -> None:
    graph = _lift(_depot())
    objects = set(graph.subjects(RDF.type, None))

    edges = [(s, p, o) for s, p, o in graph if p != RDF.type and isinstance(o, URIRef)]
    assert len(edges) == 8  # bays 2, keeper 1, depot 2, shelves 3
    assert all(o in objects for _, _, o in edges)


def test_strings_that_name_no_object_stay_literals() -> None:
    graph = _lift(_depot())
    depot = TWIN["Depot_north"]

    assert (depot, TWIN["name"], Literal("Depot Nord (invented)")) in graph  # free text
    assert (depot, TWIN["zone"], Literal("cold")) in graph  # enum value
    assert (depot, TWIN["remark"], Literal("see bay plan")) in graph
    assert (depot, TWIN["overflow"], Literal("Bay/unknown")) in graph  # looks like an id, names nothing: no dangling edge
    assert (depot, TWIN["identifier"], Literal("north")) in graph
    assert (depot, TWIN["bay_count"], Literal(2)) in graph
    assert (depot, TWIN["staffed"], Literal(True)) in graph
    assert (TWIN["Shelf_b1"], TWIN["load_kg"], Literal(480.0)) in graph


def test_only_an_exact_object_id_is_a_reference() -> None:
    # Documented limit of the generic rule: free text that is exactly an object id cannot be told from a reference.
    exact = _lift(_depot(loose_text="Bay/a"))
    assert (TWIN["Depot_north"], TWIN["remark"], TWIN["Bay_a"]) in exact

    for near_miss in ("bay/a", "Bay/a ", "see Bay/a", "Bay_a", "a"):
        graph = _lift(_depot(loose_text=near_miss))
        assert (TWIN["Depot_north"], TWIN["remark"], Literal(near_miss)) in graph, near_miss


def test_an_object_repeating_its_own_id_keeps_it_as_a_literal() -> None:
    twin = {
        "id": "site-1",
        "nodes": [
            {"id": "pump-1", "type": "Pump", "key": "pump-1", "feeds": "tank-1"},
            {"id": "tank-1", "type": "Tank", "volume_l": 900},
        ],
        "edges": [{"source": "pump-1", "target": "tank-1", "type": "feeds"}],
    }
    graph = _lift(twin)
    pump, tank = TWIN["pump-1"], TWIN["tank-1"]

    # `id` is an attribute of plain twins: it must not turn into a loop from the object to itself.
    assert (pump, TWIN["id"], Literal("pump-1")) in graph
    assert (pump, TWIN["key"], Literal("pump-1")) in graph
    assert (pump, None, pump) not in graph
    assert (pump, TWIN["feeds"], tank) in graph

    # Node/edge twins: the endpoints of an edge record are the nodes themselves.
    (edge,) = graph.subjects(RDF.type, TWIN["feeds"])
    assert (edge, TWIN["source"], pump) in graph
    assert (edge, TWIN["target"], tank) in graph


def test_nested_inline_objects_are_lifted_as_before_and_can_be_referenced() -> None:
    twin = [
        {
            "@id": "Depot/south",
            "@type": "Depot",
            "address": {"street": "Hafenweg 3", "city": "Beispielstadt"},  # no id: blank node
            "gate": {"id": "gate-7", "type": "Gate", "width_m": 3.5, "opens_to": "Depot/south"},  # id: named node
            "cameras": [{"id": "cam-1", "type": "Camera", "watches": "gate-7"}, {"type": "Camera", "model": "C2"}],
        },
        {"@id": "Patrol/night", "@type": "Patrol", "checks": ["gate-7", "cam-1"]},
    ]
    graph = _lift(twin)
    depot, gate, cam = TWIN["Depot_south"], TWIN["gate-7"], TWIN["cam-1"]

    (address,) = graph.objects(depot, TWIN["address"])
    assert isinstance(address, BNode)
    assert (address, TWIN["street"], Literal("Hafenweg 3")) in graph
    assert (address, RDF.type, TWIN["address"]) in graph

    assert (depot, TWIN["gate"], gate) in graph
    assert (gate, RDF.type, TWIN["Gate"]) in graph
    assert (gate, TWIN["width_m"], Literal(3.5)) in graph
    assert (gate, TWIN["opens_to"], depot) in graph  # reference from a nested object to a top-level one

    cameras = set(graph.objects(depot, TWIN["cameras"]))
    assert cam in cameras and len(cameras) == 2
    assert sum(isinstance(c, BNode) for c in cameras) == 1
    assert (cam, TWIN["watches"], gate) in graph  # reference between two nested objects

    assert set(graph.objects(TWIN["Patrol_night"], TWIN["checks"])) == {gate, cam}  # top-level -> nested


def test_json_ld_and_turtle_twins_are_parsed_as_before() -> None:
    json_ld = {
        "@context": {"@vocab": "http://example.org/depot#", "ex": "http://example.org/depot#"},
        "@graph": [
            {"@id": "ex:bay-a", "@type": "Bay", "label": "ex:shelf-a1", "holds": {"@id": "ex:shelf-a1"}},
            {"@id": "ex:shelf-a1", "@type": "Shelf", "loadKg": 120},
        ],
    }
    graph, fmt = load_twin_graph(json.dumps(json_ld).encode("utf-8"), filename="depot.jsonld")
    bay, shelf = URIRef("http://example.org/depot#bay-a"), URIRef("http://example.org/depot#shelf-a1")
    assert fmt == "json-ld"
    assert (bay, URIRef("http://example.org/depot#holds"), shelf) in graph
    assert (bay, URIRef("http://example.org/depot#label"), Literal("ex:shelf-a1")) in graph  # JSON-LD says: a string

    turtle = """
    @prefix ex: <http://example.org/depot#> .
    ex:bay-a a ex:Bay ; ex:label "shelf-a1" ; ex:holds ex:shelf-a1 .
    ex:shelf-a1 a ex:Shelf ; ex:loadKg 120 .
    """
    graph, fmt = load_twin_graph(turtle, filename="depot.ttl")
    assert fmt == "turtle"
    assert (bay, URIRef("http://example.org/depot#label"), Literal("shelf-a1")) in graph
    assert (bay, URIRef("http://example.org/depot#holds"), shelf) in graph
    assert len(graph) == 5


def test_two_hop_traversal_with_sparql() -> None:
    graph = _lift(_depot())
    rows = graph.query(
        """
        PREFIX twin: <urn:odos:twin:>
        SELECT ?depot (SUM(?load) AS ?total) (COUNT(?shelf) AS ?shelves)
        WHERE { ?depot a twin:Depot ; twin:bays ?bay . ?bay twin:shelves ?shelf . ?shelf twin:load_kg ?load }
        GROUP BY ?depot
        """
    )
    assert [(row[0], float(row[1]), int(row[2])) for row in rows] == [(TWIN["Depot_north"], 910.5, 3)]


def test_property_path_shape_across_references_passes_and_fails() -> None:
    compliant, overloaded = _lift(_depot()), _lift(_depot(heavy_load_kg=640.0))

    assert run_technical_gate(compliant, SHELF_LOAD_PATH_SHAPE).passed

    (passed,) = execute_shacl_for_rule(compliant, SHELF_LOAD_PATH_SHAPE, SHELF_LOAD_RULE, shape_verified=True)
    assert passed.status == "pass"
    assert passed.provenance is not None and passed.provenance.targetCount == 1

    (failed,) = execute_shacl_for_rule(overloaded, SHELF_LOAD_PATH_SHAPE, SHELF_LOAD_RULE, shape_verified=True)
    assert failed.status == "fail"
    assert failed.observed == "640.0"
    assert failed.provenance is not None and failed.provenance.focusNodeIri == str(TWIN["Depot_north"])
    assert "500 kg" in failed.explanation


def test_property_path_shape_finds_nothing_to_check_when_a_link_of_the_chain_is_missing() -> None:
    twin = _depot()
    twin[3]["shelves"] = []  # Bay/b
    twin[2]["shelves"] = ["Shelf/gone"]  # Bay/a: names no object, stays text, so no shelf is reached
    (finding,) = execute_shacl_for_rule(_lift(twin), SHELF_LOAD_PATH_SHAPE, SHELF_LOAD_RULE, shape_verified=True)

    assert finding.status == "fail"  # sh:minCount 1 on the path: the depot has no reachable shelf load
    assert finding.observed is None


def test_node_and_class_constraints_hold_on_the_referenced_object() -> None:
    (passed,) = execute_shacl_for_rule(_lift(_depot()), KEEPER_NODE_SHAPE, SHELF_LOAD_RULE, shape_verified=True)
    assert passed.status == "pass"

    wrong_class = _depot()
    wrong_class[0]["keeper"] = "Bay/a"  # an object, but not a Keeper and without a badge
    findings = execute_shacl_for_rule(_lift(wrong_class), KEEPER_NODE_SHAPE, SHELF_LOAD_RULE, shape_verified=True)
    assert findings and {f.status for f in findings} == {"fail"}
    assert str(TWIN["Bay_a"]) in {f.observed for f in findings}

    no_badge = _depot()
    del no_badge[1]["badge"]
    findings = execute_shacl_for_rule(_lift(no_badge), KEEPER_NODE_SHAPE, SHELF_LOAD_RULE, shape_verified=True)
    assert findings and {f.status for f in findings} == {"fail"}


def test_twin_index_describes_relationships_within_its_limits() -> None:
    graph, index = _index(_depot())
    cards = {card.classLabel: card for card in index.patternCards}
    depot_paths = {p.path: p for p in cards["odos:Depot"].paths}

    assert depot_paths["odos:bays"].datatypes == ["iri"]
    assert depot_paths["odos:keeper"].datatypes == ["iri"]
    assert depot_paths["odos:overflow"].datatypes == ["xsd:string"]  # unresolved text is still a string
    assert depot_paths["odos:keeper / odos:badge"].sampleValues == ["K-17"]
    load = depot_paths["odos:bays / odos:shelves / odos:load_kg"]
    assert (load.hopCount, load.datatypes) == (3, ["xsd:double"])
    assert f"{TWIN}Depot|odos:bays / odos:shelves / odos:load_kg" in index.allPaths

    # Depot <-> Bay refer to each other: the walk ends, and no path is longer than `max_hops`.
    assert all(1 <= p.hopCount <= 3 for card in index.patternCards for p in card.paths)
    assert not any(p.path.count(" / ") >= 3 for card in index.patternCards for p in card.paths)
    assert "odos:depot / odos:bays / odos:shelves" in {p.path for p in cards["odos:Bay"].paths}
    assert index.tripleCount == len(graph)

    # The sample of a class shows its neighbours and stays within the triple budget.
    sample = Graph().parse(data=cards["odos:Depot"].sampleTurtle, format="turtle")
    assert (TWIN["Depot_north"], TWIN["bays"], TWIN["Bay_a"]) in sample
    assert (TWIN["Bay_a"], TWIN["shelves"], TWIN["Shelf_a1"]) in sample

    _, shallow = _index(_depot(), max_hops=1, max_sample_triples=5)
    assert all(p.hopCount == 1 for card in shallow.patternCards for p in card.paths)
    for card in shallow.patternCards:
        assert len(Graph().parse(data=card.sampleTurtle, format="turtle")) <= 5


def test_twin_index_scans_a_bounded_number_of_objects_per_class() -> None:
    twin = _depot()
    # Only the last shelves carry `tare_kg`; a scan limited to two shelves per class must not see it.
    twin += [{"@id": f"Shelf/x{i}", "@type": "Shelf", "identifier": f"x{i}", "tare_kg": 9.0} for i in range(5)]

    _, bounded = _index(twin, max_entities_per_class_scan=2)
    _, full = _index(twin)
    shelf_paths = {
        name: {p.path for p in next(c for c in idx.patternCards if c.classLabel == "odos:Shelf").paths}
        for name, idx in (("bounded", bounded), ("full", full))
    }

    assert "odos:tare_kg" in shelf_paths["full"]
    assert "odos:tare_kg" not in shelf_paths["bounded"]
    assert next(c for c in bounded.patternCards if c.classLabel == "odos:Shelf").instanceCount == 8


def test_lift_and_index_are_reproducible() -> None:
    first_graph, first = _index(_depot())
    second_graph, second = _index(_depot())

    assert set(first_graph) == set(second_graph)  # no blank nodes in this twin
    assert first.model_dump() == second.model_dump()


class _FixedShapeGenerator:
    """Stands in for the LLM: returns one hand-written shape, checked by the real technical gate."""

    def __init__(self, shacl_turtle: str) -> None:
        self.shacl_turtle = shacl_turtle
        self.bundles: list[RuleScoutBundle] = []

    def generate(self, bundle: RuleScoutBundle, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
        self.bundles.append(bundle)
        gate = run_technical_gate(data_graph, self.shacl_turtle)
        return GeneratedShapeResult(
            success=gate.passed,
            shaclTurtle=self.shacl_turtle,
            requiredPaths=bundle.candidatePaths,
            attempts=1,
            gateResult=gate,
            error="; ".join(gate.errors) or None,
        )


def test_pipeline_runs_a_relationship_shape_on_a_plain_json_twin() -> None:
    generator = _FixedShapeGenerator(SHELF_LOAD_PATH_SHAPE)

    ok = run_validation_pipeline(
        json.dumps(_depot()).encode("utf-8"), [SHELF_LOAD_RULE], twin_name="depot.json", generator=generator
    )
    bad = run_validation_pipeline(
        json.dumps(_depot(heavy_load_kg=640.0)).encode("utf-8"),
        [SHELF_LOAD_RULE],
        twin_name="depot.json",
        generator=generator,
    )

    assert [f.status for f in ok.findings] == ["needs_data"]  # no violation on every target, but the shape is unreviewed
    assert ok.findings[0].provenance is not None
    assert ok.findings[0].provenance.undecidedReasons == ["unverified_shape"]
    assert [(f.status, f.observed) for f in bad.findings] == [("needs_data", "640.0")]
    assert bad.summary.unverifiedViolations == 1
    # The generator is handed the relationship pattern it needs for such a shape.
    offered = generator.bundles[0].candidatePaths
    assert f"{TWIN}Depot|odos:bays / odos:shelves / odos:load_kg" in offered


def test_the_generator_prompt_keeps_an_objects_own_properties_when_references_add_many_longer_paths() -> None:
    """With references followed, a class has far more paths than the prompt window: the own properties must not be the ones cut."""
    from odos.validation.shacl.shacl_generator import build_shacl_user_prompt
    from odos.validation.shared.models import PatternCard, PropertyPathSummary, ScoutMatch, TriagedRule

    far = [PropertyPathSummary(path=f"urn:t:a{i:02d} / urn:t:b", hopCount=2) for i in range(40)]
    own = [PropertyPathSummary(path=f"urn:t:z{i}", hopCount=1) for i in range(3)]  # alphabetically after every longer path
    card = PatternCard(classIri="urn:t:Bay", classLabel="Bay", instanceCount=1, paths=[*far, *own], sampleEntityIri="urn:t:Bay/a",
                       sampleTurtle="", patternHash="h")
    rule = TriagedRule(ruleId="r-1", ruleSha256="0" * 64, category="shacl_candidate", reason="invented", summary="invented", rawRule={})
    bundle = RuleScoutBundle(triagedRule=rule, matches=[ScoutMatch(patternCard=card, score=1.0)], combinedPatternHash="h")
    sent = json.loads(build_shacl_user_prompt(bundle).split("\n\n", 1)[1])["candidateTwinPatternCards"][0]["paths"]
    assert len(sent) == 25 and [p["path"] for p in sent[:3]] == ["urn:t:z0", "urn:t:z1", "urn:t:z2"]
    assert [p["hops"] for p in sent] == sorted(p["hops"] for p in sent)
