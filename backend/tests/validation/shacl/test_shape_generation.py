"""Retrieval, generation and reuse of SHACL shapes. No test calls a model: `Client` answers from a list.

All twins and rules are invented. The defect numbers (S-..) are those of the audit of 28 December 2026."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rdflib import RDF, Graph

from odos.validation import load_twin_graph, run_validation_pipeline
from odos.validation.shacl import missing_values, shape_examples, shape_run
from odos.validation.shacl.completeness import _OutOfTime
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult, ShapeEvidence
from odos.validation.shacl.query_checks import query_mistakes, unknown_terms
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule, with_forbidden_classes, unrecorded_conditions, with_unrecorded_conditions
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shacl.shape_examples import Example, agrees, confirmations, log_entry, read_examples, run_examples
from odos.validation.shacl.twin_catalog import build_twin_catalog
from odos.validation.shared.triage_scout import load_rule_json, scout_patterns, triage_rules
from odos.validation.shared.twin_indexer import index_twin

PREFIXES = """@prefix ex: <http://example.org/> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""
RULE = {
    "schemaVersion": "2.0", "id": "r-1", "classification": {"type": "obligation", "summary": "Tanks are at least 2.4 m high."},
    "requirements": [{"kind": "numeric", "fact": "height", "operator": ">=", "value": 2.4, "unit": "m"}]}
TANKS = [{"@id": f"Tank/{i}", "@type": "Tank", "height_m": 2.5 + i / 10} for i in range(4)]


def graph(turtle: str) -> Graph:
    return Graph().parse(data=PREFIXES + turtle, format="turtle")


def shape(where: str, *, cls: str = "ex:Tank") -> str:
    return PREFIXES + f'''ex:S a sh:NodeShape ; sh:targetClass {cls} ;
        sh:sparql [ sh:message "m" ; sh:select """PREFIX ex: <http://example.org/>
        PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> SELECT $this WHERE {{ {where} }}""" ] .'''


def outcome(data: str, shacl: str) -> dict[str, Any]:
    """What a verified shape would say: the reported objects and those left open."""
    found = execute_shacl_for_rule(graph(data), shacl, {"id": "r-1"}, shape_verified=True)
    name = lambda iri: str(iri).rsplit("/", 1)[-1]  # noqa: E731
    return {"fail": sorted(name(f.provenance.focusNodeIri) for f in found if f.status == "fail" and f.provenance),
            "open": sorted({name(i) for f in found if f.provenance for i in f.provenance.undecidedEntityIris})}


# ── retrieval ────────────────────────────────────────────────────────────────────────────────────────────────────────

def catalog(twin: Any) -> Any:
    return build_twin_catalog(load_twin_graph(json.dumps(twin).encode(), "twin.json")[0])


def test_the_catalogue_shows_every_class_with_types_ranges_values_and_links() -> None:
    text = catalog([
        {"@id": "Halle/1", "@type": "Halle", "maschinen": ["Presse/1", "Presse/2"], "nutzung": "Lager"},
        {"@id": "Presse/1", "@type": "Presse", "kraft_kn": 120.5}, {"@id": "Presse/2", "@type": "Presse", "kraft_kn": 80.0},
        {"@id": "Presse/3", "@type": "Presse"}]).text()
    assert "## odos:Halle — 1 object" in text and 'odos:nutzung: text; values "Lager"' in text
    assert "odos:maschinen: → odos:Presse; up to 2 per object" in text and "reached by odos:Halle odos:maschinen" in text
    assert "odos:kraft_kn: xsd:double; 80 … 120.5; 2 of 3 objects" in text


def test_the_catalogue_reads_all_objects_and_not_only_the_first() -> None:
    """S-25: a property that only the last of many objects has was invisible to the model."""
    twin = [{"@id": f"Tank/{i:03d}", "@type": "Tank", "height_m": 3.0} for i in range(60)]
    assert "odos:exempt: xsd:boolean; 1 of 61 objects" in catalog([*twin, {"@id": "Tank/zzz", "@type": "Tank", "exempt": True}]).text()


def test_the_names_of_name_value_properties_are_listed() -> None:
    """S-19: such a twin has two properties, and everything it says is in the names."""
    pairs = " , ".join(f'[ a ex:Pair ; ex:name "{n}" ; ex:value "{v}" ]' for n, v in (
        ("Schutzart", "IP 67"), ("CE-Kennzeichnung", "ja"), ("Gewicht", "35 g"), ("Bauform", "M12"), ("Farbe", "blau")))
    text = build_twin_catalog(graph(f"ex:p a ex:Product ; ex:property {pairs} .")).text()
    assert 'ex:name → ex:value: "Bauform" → "M12"; "CE-Kennzeichnung" → "ja"' in text


def test_the_catalogue_does_not_depend_on_the_order_of_the_data() -> None:
    """Texts that are equally frequent were shown in the order of the triples: another prompt for the same twin after a restart."""
    names = [f'"tower {n:02d}"' for n in range(20)]
    texts = {build_twin_catalog(graph(f"ex:a a ex:Tower ; ex:name {', '.join(order)} .")).text() for order in (names, names[::-1])}
    assert len(texts) == 1


CHANGES: dict[str, Any] = {
    "unit": lambda t: [{**o, "height_m": o["height_m"] * 1000} for o in t],
    "data type": lambda t: [{**o, "height_m": f"{o['height_m']} m"} for o in t],
    "new property": lambda t: [{**t[0], "exempt": True}, *t[1:]],
    "new class": lambda t: [*t, {"@id": "Silo/1", "@type": "Silo", "height_m": 2.0}],
}


@pytest.mark.parametrize("change", CHANGES)
def test_the_fingerprint_changes_with_the_structure(change: str) -> None:
    assert catalog(TANKS).fingerprint != catalog(CHANGES[change](TANKS)).fingerprint


def test_the_fingerprint_does_not_change_with_single_values_or_the_order() -> None:
    corrected = [{**TANKS[0], "height_m": 2.3}, *TANKS[1:], {"@id": "Tank/9", "@type": "Tank", "height_m": 2.8}]
    assert catalog(TANKS).fingerprint == catalog(corrected).fingerprint == catalog(TANKS[::-1]).fingerprint


def _pairs(weight: str) -> str:
    rows = (("Weight", weight), ("Form", '"M12"'), ("Colour", '"blue"'), ("Marked", '"yes"'))
    return "ex:p a ex:Part ; ex:has " + ", ".join(f'[ a ex:Pair ; ex:name "{n}" ; ex:value {v} ]' for n, v in rows) + " ."


def _quantities(unit: str) -> str:
    """The other unit stays in use for another kind of quantity."""
    return f"""ex:a a ex:Tank ; ex:h ex:q1 ; ex:w ex:q2 . ex:b a ex:Tank ; ex:w ex:q3 .
        ex:q1 a ex:Q ; ex:v 2.4 ; ex:u "{unit}" . ex:q2 a ex:Q ; ex:v 5 ; ex:u "mm" . ex:q3 a ex:Q ; ex:v 6 ; ex:u "m" ."""


UNITS = {
    "one text": ('ex:a a ex:Tank ; ex:h 2.4 ; ex:unit "m" .', 'ex:a a ex:Tank ; ex:h 2.4 ; ex:unit "mm" .'),
    "IRI outside of the twin": ("ex:a a ex:Tank ; ex:h [ ex:v 2.4 ; ex:u <urn:unit:M> ] .", "ex:a a ex:Tank ; ex:h [ ex:v 2.4 ; ex:u <urn:unit:MM> ] ."),
    "number with unit": ('ex:a a ex:Tank ; ex:h "2.4 m" .', 'ex:a a ex:Tank ; ex:h "2.4 mm" .'),
    "text datatype": ('ex:a a ex:Tank ; ex:h "2.4 m"^^<urn:ucum> .', 'ex:a a ex:Tank ; ex:h "2.4 mm"^^<urn:ucum> .'),
    "quantity node": (_quantities("m"), _quantities("mm")),
    "name and value": (_pairs('"35 g"'), _pairs('"35 kg"')),
    "name, value and unit": (_pairs('35 ; ex:unit "g"'), _pairs('35 ; ex:unit "kg"')),
    "stated about the property": ('ex:a a ex:Tank ; ex:h 2.4 . ex:h ex:unit "m" .', 'ex:a a ex:Tank ; ex:h 2.4 . ex:h ex:unit "mm" .'),
}


@pytest.mark.parametrize("where", UNITS)
def test_the_fingerprint_changes_with_a_unit_that_is_stated_once(where: str) -> None:
    before, after = (build_twin_catalog(graph(t)).fingerprint for t in UNITS[where])
    assert before != after


def test_the_fingerprint_does_not_change_with_the_number_before_a_unit() -> None:
    for before, after in (('ex:a a ex:Tank ; ex:h "2.4 m" .', 'ex:a a ex:Tank ; ex:h "2.35 m" .'), (_pairs('"35 g"'), _pairs('"38 g"')),
                          ('ex:a a ex:Tank ; ex:made "2025-03-01" .', 'ex:a a ex:Tank ; ex:made "2024-11-30" .')):
        assert build_twin_catalog(graph(before)).fingerprint == build_twin_catalog(graph(after)).fingerprint


V3: dict[str, Any] = {
    "schemaVersion": "3.0", "entities": {"site": {"label": "site"}, "tank": {"label": "tank"}, "pump": {"label": "pump"}},
    "facts": {"tank.site": {"type": "relation", "items": "site"}, "tank.height": {"type": "quantity", "unit": "m"},
              "site.coastal": {"type": "boolean", "label": "on the coast"}, "tank.buried": {"type": "boolean", "label": "below ground"},
              "tank.cover": {"type": "quantity", "unit": "m"}},
    "scopes": [{"id": "s", "subject": "site", "governs": "document", "when": {"fact": "site.coastal"}}],
    "rules": [
        {"id": "r-1", "type": "requirement", "subject": "tank", "text": "t", "src": ["doc/p-1/a-1"],
         "require": {"op": ">=", "args": [{"fact": "tank.height"}, {"value": 2.4, "unit": "m"}]}},
        {"id": "d-1", "type": "derogation", "subject": "tank", "effect": "replace", "target": {"rule": "r-1"}, "src": ["doc/p-1/a-2"],
         "when": {"fact": "tank.buried"}, "require": {"op": ">=", "args": [{"fact": "tank.cover"}, {"value": 1, "unit": "m"}]}},
        {"id": "d-2", "type": "derogation", "subject": "pump", "effect": "not_applicable", "target": {"element": "doc/p-1"}, "src": ["doc/p-2"]}]}


def test_the_rule_reaches_the_model_with_its_scope_and_what_changes_it() -> None:
    """S-15: a scope linked by a relation, the requirement that replaces the rule, and no derogation about something else."""
    context = next(r for r in load_rule_json(V3) if r["id"] == "r-1")["_v3Context"]
    assert [s["id"] for s in context["scopes"]] == ["s"]
    (changed,) = context["derogations"]
    assert changed["id"] == "d-1" and changed["require"]["args"][0] == {"fact": "tank.cover"}
    assert {"site.coastal", "tank.buried", "tank.cover"} <= set(context["facts"]) and set(context["entities"]) == {"tank", "site"}


# ── SPARQL as the standard defines it ────────────────────────────────────────────────────────────────────────────────

def test_a_value_exactly_at_the_limit_fulfils_it() -> None:
    """S-13: the double nearest to 2.4 is smaller than the decimal 2.4."""
    data = "ex:a a ex:Tank ; ex:h 2.4e0 . ex:b a ex:Tank ; ex:h 2.39e0 . ex:c a ex:Tank ; ex:h 2.4 ."
    core = PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:h ; sh:minInclusive LIMIT ] ."
    for limit in ("2.4", "2.40", '"2.4"^^xsd:double', '"2.4"^^xsd:float'):
        assert outcome(data, core.replace("LIMIT", limit))["fail"] == ["b"]
    for query in ("$this ex:h ?h FILTER(?h < 2.40)", "$this ex:h ?h FILTER(xsd:double(?h) < 2.40)"):
        assert outcome(data, shape(query))["fail"] == ["b"]
    parts = "ex:a a ex:Tank ; ex:x 0.1e0 ; ex:y 0.2e0 ."
    assert outcome(parts, shape("$this ex:x ?x ; ex:y ?y FILTER(?x + ?y > 0.3)"))["fail"] == []


def test_dates_stored_as_text_can_be_compared() -> None:
    """rdflib has no cast to xsd:date: every such comparison ended in an error, and nothing was reported."""
    data = 'ex:a a ex:Tank ; ex:made "2025-03-01" ; ex:sold "2025-02-01"^^xsd:date . ex:b a ex:Tank ; ex:made "2025-01-01" ; ex:sold "2025-02-01"^^xsd:date . ex:c a ex:Tank ; ex:made "soon" ; ex:sold "2025-02-01"^^xsd:date .'
    assert outcome(data, shape("$this ex:made ?m ; ex:sold ?s FILTER(xsd:date(?m) > ?s)")) == {"fail": ["a"], "open": ["c"]}


@pytest.mark.parametrize("text", ["2025-03-01garbage", "2025-03-0199", "2025-03-01T99:00:00", "2025-02-30", "2025-3-1", "2025-03-01 or later", "20250301"])
def test_a_malformed_date_is_not_shortened_to_a_valid_one(text: str) -> None:
    query = shape('$this ex:made ?m FILTER(xsd:date(?m) > "2025-01-01"^^xsd:date)')
    assert outcome(f'ex:a a ex:Tank ; ex:made "{text}" .', query) == {"fail": [], "open": ["a"]}


@pytest.mark.parametrize("value", ['"2025-03-01"', '"2025-03-01T10:00:00"', '"2025-03-01T10:00:00.5+02:00"', '"2025-03-01T10:00:00Z"^^xsd:dateTime'])
def test_a_complete_date_or_date_time_can_be_read(value: str) -> None:
    query = shape('$this ex:made ?m FILTER(xsd:date(?m) = "2025-03-01"^^xsd:date)')
    assert outcome(f"ex:a a ex:Tank ; ex:made {value} .", query) == {"fail": ["a"], "open": []}


def test_exact_numbers_keep_their_datatype() -> None:
    data = 'ex:a a ex:Tank ; ex:h 2.4e0 . ex:b a ex:Tank ; ex:h 2.4 . ex:c a ex:Tank ; ex:h "2.4"^^xsd:float .'
    core = PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:h ; sh:datatype TYPE ] ."
    for datatype, others in (("xsd:double", ["b", "c"]), ("xsd:decimal", ["a", "c"]), ("xsd:float", ["a", "b"])):
        assert outcome(data, core.replace("TYPE", datatype))["fail"] == others
        assert outcome(data, shape(f"$this ex:h ?h FILTER(datatype(?h) != {datatype})"))["fail"] == others


def test_the_text_of_a_query_is_not_changed() -> None:
    data = 'ex:a a ex:Tank ; ex:h 2.4e0 ; ex:kind "xsd:double" .'
    assert outcome(data, shape('$this ex:kind ?k FILTER(?k = "xsd:double")'))["fail"] == ["a"]


def test_a_missing_value_matters_only_where_it_decides() -> None:
    """S-17: "unknown and false" is false. rdflib made it an error, and the violation of `a` was lost."""
    data = """ex:a a ex:Tank ; ex:marked false ; ex:exempt false . ex:b a ex:Tank ; ex:marked true .
              ex:c a ex:Tank ; ex:marked false . ex:d a ex:Tank ; ex:exempt true ."""
    query = """OPTIONAL { $this ex:marked ?m } OPTIONAL { $this ex:exempt ?e } OPTIONAL { $this ex:note ?n }
               FILTER(?m = false && ?e = false && !(?n = "x" && ?e = true))"""
    assert outcome(data, shape(query)) == {"fail": ["a"], "open": ["c"]}


@pytest.mark.parametrize(("text", "datatype"), [
    ("2025-03-01+99:99", "date"), ("2025-03-01+14:01", "date"), ("2025-03-01-05:60", "date"), ("2025-03-01T10:00:00", "date"),
    ("2025-03-01T10:00:00+15:00", "dateTime"), ("2025-03-01T10:00:00+05:75", "dateTime"), ("2025-03-01", "dateTime"),
])
def test_an_invalid_typed_date_has_no_value(text: str, datatype: str) -> None:
    """rdflib shortened "2025-03-01+99:99"^^xsd:date to a valid date when the twin was loaded."""
    data = f'ex:a a ex:Tank ; ex:made "{text}"^^xsd:{datatype} .'
    assert outcome(data, shape("$this ex:made ?m FILTER(xsd:date(?m) < '2030-01-01'^^xsd:date)")) == {"fail": [], "open": ["a"]}
    typed = PREFIXES + f"ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:made ; sh:datatype xsd:{datatype} ] ."
    assert outcome(data, typed)["fail"] == ["a"]


# ── "not recorded" is not "no" ───────────────────────────────────────────────────────────────────────────────────────

HOLDS = """ex:none a ex:Tank ; ex:valve ex:v . ex:yes a ex:Tank ; ex:hold true ; ex:valve ex:v . ex:no a ex:Tank ; ex:hold false ; ex:valve ex:v .
    ex:v a ex:Valve ; ex:tested true ."""


@pytest.mark.parametrize("where", [
    "OPTIONAL { $this ex:hold ?h } FILTER(!BOUND(?h) || ?h = false)",
    "OPTIONAL { $this ex:hold ?h } FILTER(COALESCE(?h, false) = false)",
    "FILTER NOT EXISTS { $this ex:hold true }",
    "FILTER NOT EXISTS { $this ex:hold ?h FILTER(?h = true) }",
    "OPTIONAL { $this ex:hold ?h } BIND(IF(BOUND(?h), ?h, false) AS ?x) FILTER(?x = false)"])
def test_a_missing_value_is_never_reported_as_a_violation(where: str) -> None:
    """However the query turns "not recorded" into "no", the object is undecided; one that says "no" is still reported."""
    assert outcome(HOLDS, shape(where)) == {"fail": ["no"], "open": ["none"]}


def test_a_missing_value_is_never_reported_by_a_core_constraint() -> None:
    core = PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:hold ; CONSTRAINT ] ."
    for constraint in ("sh:hasValue true", "sh:minCount 1 ; sh:in ( true )"):
        assert outcome(HOLDS, core.replace("CONSTRAINT", constraint)) == {"fail": ["no"], "open": ["none"]}


def test_a_missing_link_is_still_a_violation() -> None:
    """The twin records such things as objects: a tank without one has none."""
    data = HOLDS + " ex:bare a ex:Tank ; ex:hold true ."
    assert outcome(data, shape("FILTER NOT EXISTS { $this ex:valve ?v }")) == {"fail": ["bare"], "open": []}
    assert outcome(data, shape("OPTIONAL { $this ex:valve ?v } FILTER(!BOUND(?v))")) == {"fail": ["bare"], "open": []}
    core = PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:valve ; sh:minCount 1 ] ."
    assert outcome(data, core) == {"fail": ["bare"], "open": []}


def test_an_object_with_a_certain_finding_is_not_listed_as_undecided_too() -> None:
    data = "ex:a a ex:Tank ; ex:valve ex:v . ex:b a ex:Tank . ex:c a ex:Tank ; ex:valve ex:w . ex:v a ex:Valve ; ex:h 1 . ex:w a ex:Valve ; ex:h 9 ."
    where = "{ FILTER NOT EXISTS { $this ex:valve ?v } } UNION { $this ex:valve ?v . ?v ex:h ?h FILTER(?h > 5) }"
    assert outcome(data, shape(where)) == {"fail": ["b", "c"], "open": []}


@pytest.mark.parametrize("where", [
    "{ OPTIONAL { $this ex:x ?x } FILTER(?x = false) } UNION { OPTIONAL { $this ex:y ?y } FILTER(?y = false) }",
    "{ $this ex:x ?x FILTER(?x = false) } UNION { $this ex:y ?y FILTER(?y = false) }",
    "OPTIONAL { $this ex:y ?y } OPTIONAL { $this ex:x ?x } FILTER(?y = false || ?x = false)"])
def test_a_missing_value_is_noticed_in_a_query_that_starts_with_optional(where: str) -> None:
    """Run for the whole twin, such a group returns only the objects with a value: the one without passed the check."""
    data = "ex:a a ex:Tank ; ex:x true ; ex:y true . ex:b a ex:Tank ; ex:x true . ex:c a ex:Tank ; ex:x false ; ex:y true ."
    assert outcome(data, shape(where)) == {"fail": ["c"], "open": ["b"]}
    found = execute_shacl_for_rule(graph(data), shape(where), {"id": "r-1"}, shape_verified=True)
    assert "1 of 3 objects lack a value the shape reads (y)" in found[0].explanation


PLATED = """ex:s ex:h 1 . ex:p a ex:Pipe ; ex:dn 80 . ex:t a ex:Tank ; ex:plate ex:n . ex:u a ex:Tank ; ex:h 1 . ex:n a ex:Plate ."""


@pytest.mark.parametrize("target", ["sh:targetClass ex:Pipe , ex:Tank", """sh:target [ a sh:SPARQLTarget ; sh:select
    "PREFIX ex: <http://example.org/> SELECT ?this WHERE { { ?this a ex:Pipe } UNION { ?this a ex:Tank } }" ]"""])
@pytest.mark.parametrize("where", ["$this a ex:Pipe", '$this a ex:Pipe BIND("no plate in the twin" AS ?value)'])
def test_a_query_that_reads_nothing_about_its_objects_finds_no_violation(target: str, where: str) -> None:
    """The model wrote such a query for a class without the property: every pipe of a plant was a possible violation."""
    both = shape("$this a ex:Tank FILTER NOT EXISTS { $this ex:plate ?p }")
    both = both.replace("sh:targetClass ex:Tank", target).replace("] .", '] ; sh:sparql [ sh:message "p" ; sh:select ' + '"""PREFIX ex: '
                        f'<http://example.org/> SELECT $this WHERE {{ {where} }}""" ] .')
    assert outcome(PLATED, both) == {"fail": ["u"], "open": ["p"]}


def test_objects_that_the_rule_forbids_as_such_are_violations() -> None:
    """The class is the whole requirement then. The shape has to say so, and only for the classes it names."""
    banned = shape("$this a ex:Pipe", cls="ex:Pipe")
    assert outcome(PLATED, banned) == {"fail": [], "open": ["p"]}
    assert outcome(PLATED, with_forbidden_classes(banned, ["http://example.org/Pipe"])) == {"fail": ["p"], "open": []}
    assert outcome(PLATED, with_forbidden_classes(banned, ["http://example.org/Tank"])) == {"fail": [], "open": ["p"]}


def test_a_query_that_looks_for_other_objects_or_a_target_that_reads_values_still_reports() -> None:
    assert outcome(PLATED, shape("FILTER NOT EXISTS { ?x a ex:Alarm }", cls="ex:Pipe"))["fail"] == ["p"]
    assert outcome(PLATED, shape("$this a ex:Pipe . ?x a ex:Tank", cls="ex:Pipe"))["fail"] == ["p"]
    wide = """sh:target [ a sh:SPARQLTarget ; sh:select
        "PREFIX ex: <http://example.org/> SELECT ?this WHERE { ?this a ex:Pipe ; ex:dn ?d FILTER(?d > 50) }" ]"""
    assert outcome(PLATED, shape("$this a ex:Pipe").replace("sh:targetClass ex:Tank", wide))["fail"] == ["p"]


def test_a_property_the_twin_uses_nowhere_says_nothing() -> None:
    data = "ex:a a ex:Tank ; ex:h 3.0 ."
    for where in ("FILTER NOT EXISTS { $this ex:valve ?v }", "OPTIONAL { $this ex:hold ?h } FILTER(!BOUND(?h))"):
        assert outcome(data, shape(where)) == {"fail": [], "open": ["a"]}


def test_another_reason_keeps_the_violation() -> None:
    query = "OPTIONAL { $this ex:hold ?h } OPTIONAL { $this ex:h ?x } FILTER(!BOUND(?h) || ?x < 2.4)"
    data = "ex:a a ex:Tank ; ex:h 2.0 . ex:b a ex:Tank ; ex:h 3.0 . ex:c a ex:Tank ; ex:h 3.0 ; ex:hold true ."
    assert outcome(data, shape(query)) == {"fail": ["a"], "open": ["b"]}


def test_a_sum_without_one_of_its_values_is_only_reported_if_that_value_changes_nothing() -> None:
    data = """ex:a a ex:Tank ; ex:win ex:w1 , ex:w2 . ex:b a ex:Tank ; ex:win ex:w1 , ex:w3 . ex:w1 a ex:Win ; ex:w 1.0 .
              ex:w2 a ex:Win . ex:w3 a ex:Win ; ex:w 0.5 ."""
    total = "{{ SELECT $this (SUM(?w) AS ?sum) WHERE {{ $this ex:win ?x . OPTIONAL {{ ?x ex:w ?w }} }} GROUP BY $this }} FILTER(?sum {0})"
    assert outcome(data, shape(total.format("< 2"))) == {"fail": ["b"], "open": ["a"]}
    assert outcome(data, shape(total.format("> 0.8")))["fail"] == ["a", "b"]


def test_a_shape_with_a_condition_the_twin_does_not_record_reports_possible_violations_only() -> None:
    shacl = with_unrecorded_conditions(shape("$this ex:h ?h FILTER(?h < 2.4)"), ['only "new" tanks'])
    (low,) = execute_shacl_for_rule(graph("ex:a a ex:Tank ; ex:h 2.0 ."), shacl, {"id": "r-1"}, shape_verified=True)
    assert low.status == "needs_data" and low.provenance and low.provenance.unverifiedViolation
    assert low.provenance.undecidedReasons == ["condition_not_recorded"] and 'only "new" tanks' in low.explanation
    (high,) = execute_shacl_for_rule(graph("ex:a a ex:Tank ; ex:h 3.0 ."), shacl, {"id": "r-1"}, shape_verified=True)
    assert high.status == "pass"  # fulfilled whether the rule applies or not


ANCHORS = """ex:gap a ex:Tank ; ex:anchor ex:good , ex:open . ex:only a ex:Tank ; ex:anchor ex:open . ex:bad a ex:Tank ; ex:anchor ex:loose .
    ex:good a ex:Anchor ; ex:tested true . ex:loose a ex:Anchor ; ex:tested false . ex:open a ex:Anchor ."""


@pytest.mark.parametrize(("where", "fail", "undecided"), [
    ("$this ex:anchor ?a . ?a ex:tested false", ["bad"], ["gap", "only"]),
    ("$this ex:anchor ?x FILTER NOT EXISTS { $this ex:anchor ?a . ?a ex:tested true }", ["bad"], ["only"]),
])
def test_a_missing_value_of_a_linked_object_is_noticed_if_the_query_names_the_value(where: str, fail: list[str], undecided: list[str]) -> None:
    """Followed from the value back, the linked object without one was never seen: `only` was compliant, or a violation."""
    assert outcome(ANCHORS, shape(where)) == {"fail": fail, "open": undecided}


def test_a_count_over_missing_values_is_not_certain() -> None:
    query = shape("{ SELECT $this (COUNT(?a) AS ?n) WHERE { $this ex:anchor ?a . ?a ex:tested true } GROUP BY $this } FILTER(?n < 2)")
    found = outcome(ANCHORS, query)
    assert "gap" not in found["fail"] and "gap" in found["open"]


LINKED = "sh:property [ sh:path ex:anchor ; sh:node [ sh:property [ sh:path ex:tested ; sh:hasValue true ] ] ]"


@pytest.mark.parametrize("constraint", [
    LINKED,
    "sh:property [ sh:path ex:anchor ; sh:qualifiedMinCount 1 ; sh:qualifiedValueShape [ sh:property [ sh:path ex:tested ; sh:hasValue true ] ] ]",
])
def test_a_core_violation_that_may_rest_on_a_missing_value_is_not_certain(constraint: str) -> None:
    node = PREFIXES + f"ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; {constraint} ."
    fail = outcome(ANCHORS, node)["fail"]
    assert "bad" in fail and "only" not in fail
    # another constraint without a missing value decides
    also = PREFIXES + f"ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; {constraint} ; sh:property [ sh:path ex:h ; sh:minInclusive 2 ] ."
    assert "only" in outcome(ANCHORS + " ex:only ex:h 1 .", also)["fail"]


# ── Technical Gate ───────────────────────────────────────────────────────────────────────────────────────────────────

UNBOUND = {
    "branches of a union": "$this ex:drop ?d ; ex:h ?h { FILTER(?d <= 12 && ?h < 0.8) } UNION { FILTER(?d > 12 && ?h < 0.9) }",
    "one branch": "{ $this ex:drop ?d FILTER(?d > 12) } UNION { $this ex:h ?h FILTER(?d < 12) }",
    "misspelled": "$this ex:drop ?drop FILTER(?dorp > 12)",
    "bind": "$this ex:drop ?d { BIND(?d * 2 AS ?x) } FILTER(?x > 12)",
}
BOUND = {
    "every branch binds": "{ $this ex:drop ?d FILTER(?d <= 12) } UNION { $this ex:drop ?d FILTER(?d > 12) }",
    "from outside of a NOT EXISTS": "$this ex:drop ?d FILTER NOT EXISTS { $this ex:rail ?r . ?r ex:h ?h FILTER(?h >= ?d) }",
    "optional": "$this ex:drop ?d OPTIONAL { $this ex:h ?h FILTER(?h > ?d) } FILTER(!BOUND(?h))",
    "sum": "$this ex:area ?a { SELECT $this (SUM(?w) AS ?sum) WHERE { $this ex:win/ex:w ?w } GROUP BY $this } FILTER(?sum < ?a / 8)",
    "having": "{ SELECT $this WHERE { $this ex:win ?w } GROUP BY $this HAVING(COUNT(?w) < 2) }",
    "values": "VALUES ?k { 1 2 } $this ex:drop ?d FILTER(?d = ?k)",
    "coalesce": "FILTER(COALESCE(?never, 1) = 1) $this ex:h ?h",
}


@pytest.mark.parametrize("case", UNBOUND)
def test_a_filter_on_a_variable_its_group_does_not_bind_is_refused_with_the_reason(case: str) -> None:
    data = graph("ex:a a ex:Tank ; ex:drop 13 ; ex:h 0.5 .")
    gate = run_technical_gate(data, shape(UNBOUND[case]))
    assert not gate.passed and "does not bind it" in gate.errors[0] and "?d" in gate.errors[0]


@pytest.mark.parametrize("case", BOUND)
def test_correct_queries_are_not_refused(case: str) -> None:
    assert query_mistakes(Graph().parse(data=shape(BOUND[case]), format="turtle")) == []


PER_CLASS = """PREFIX ex: <http://example.org/> SELECT $this WHERE { %s }"""


@pytest.mark.parametrize(("query", "left_out"), [
    ("{ $this a ex:Tank } UNION { $this a ex:Pump } $this ex:h ?h FILTER(?h < 1)", "Pipe"), ("$this a ex:Tank ; ex:h ?h FILTER(?h < 1)", "Pipe"),
    ("$this ex:h ?h FILTER(?h < 1)", None), ("{ $this a ex:Tank } UNION { $this a ex:Pump } UNION { $this a ex:Pipe } $this ex:h 1", None),
    ("$this a ex:Machine ; ex:h 1", None), ("{ $this a ex:Tank ; ex:h 1 } UNION { $this ex:h 2 }", None),  # a general class; another way in
    ("$this ex:h 1 FILTER NOT EXISTS { $this a ex:Tank }", None), ("$this ex:h 1 OPTIONAL { $this a ex:Tank ; ex:marked ?m }", None)])
@pytest.mark.parametrize("target", [
    "sh:targetClass ex:Tank, ex:Pump, ex:Pipe", """sh:target [ a sh:SPARQLTarget ; sh:select \"\"\"PREFIX ex: <http://example.org/>
    SELECT ?this WHERE { { ?this a ex:Tank } UNION { ?this a ex:Pump } UNION { ?this a ex:Pipe } }\"\"\" ]"""])
def test_a_query_that_forgets_a_targeted_class_is_named(target: str, query: str, left_out: str | None) -> None:
    other = f'ex:Other a sh:NodeShape ; sh:targetClass ex:Room ; sh:sparql [ sh:select """{PER_CLASS % "$this a ex:Room"}""" ] .'  # has a target of its own
    turtle = f"""@prefix ex: <http://example.org/> . @prefix sh: <http://www.w3.org/ns/shacl#> .
        ex:S a sh:NodeShape ; {target} ; sh:sparql [ sh:select \"\"\"{PER_CLASS % query}\"\"\" ] . {other}"""
    found = query_mistakes(Graph().parse(data=turtle, format="turtle"))
    assert (len(found) == 1 and left_out in found[0]) if left_out else found == []


@pytest.mark.parametrize("query", [
    "$this ex:marked false", "FILTER NOT EXISTS { $this ex:part ex:p }", "$this ex:h ?h FILTER((?h * (1 + 1)) < 2)"])
def test_the_gate_accepts_a_correct_shape_on_a_twin_without_violations(query: str) -> None:
    """S-16: a violation written as a pattern matches nothing on a compliant twin, which is no mistake."""
    assert run_technical_gate(graph("ex:a a ex:Tank ; ex:marked true ; ex:part ex:p ; ex:h 2 ."), shape(query)).passed


def test_an_endless_query_is_stopped_also_on_a_small_twin() -> None:
    """S-09: below 100 triples the query ran in the process of the server, without any limit."""
    small = graph(" ".join(f"ex:t{i} a ex:Tank ; ex:h {i} ." for i in range(24)))
    endless = " ".join(f"?a{i} ex:h ?b{i} ." for i in range(9))
    started = time.monotonic()
    gate = run_technical_gate(small, shape(f"{endless} FILTER(?b0 + ?b8 > 900)"), dry_run_timeout_s=3)
    assert time.monotonic() - started < 10 and not gate.passed and "Timeout" in gate.errors[0]


def test_an_error_in_the_other_process_is_reported() -> None:
    with pytest.raises(RuntimeError, match="KeyError"):
        run_isolated(shape_run._run, {}, 20)


# ── independent examples ─────────────────────────────────────────────────────────────────────────────────────────────

def example(expected: str, turtle: str, number: int = 1) -> Example:
    return Example(number, "case", "sample:a", expected, turtle)


EXAMPLE_TWIN = """ex:t a ex:Tank ; ex:h 2.4 ; ex:old true ; ex:valve ex:v . ex:v a ex:Valve ; ex:tested true ."""


def results(shacl: str, *turtles: str) -> list[str]:
    twin = graph(EXAMPLE_TWIN)
    return run_examples(shacl, [example("", t) for t in turtles], build_twin_catalog(twin), twin)


def test_the_examples_tell_the_results_apart() -> None:
    shacl = shape("$this ex:h ?h FILTER(?h < 2.4)")
    low, limit, without = "sample:a a ex:Tank ; ex:h 2.3 .", "sample:a a ex:Tank ; ex:h 2.4e0 .", "sample:a a ex:Tank ."
    assert results(shacl, low, limit, without) == ["violation", "no violation", "undecided"]
    assert results(with_unrecorded_conditions(shacl, ["new buildings"]), low, limit) == ["possible violation", "no violation"]


@pytest.mark.parametrize("turtle", [
    "sample:a a ex:Tank ; ex:h", "sample:b a ex:Tank ; ex:h 1 .",
    "sample:a a ex:Tank ; ex:h 1 ; ex:invented true .", "sample:a a ex:Tank ; ex:h 1 . sample:b a ex:Invented ."])
def test_an_example_that_does_not_fit_the_twin_is_unusable(turtle: str) -> None:
    assert results(shape("$this ex:h ?h FILTER(?h < 2.4)"), turtle) == ["unusable"]


def test_a_violation_that_rests_on_a_missing_value_is_not_put_to_the_model() -> None:
    (result,) = results(shape("OPTIONAL { $this ex:old ?o } FILTER(!BOUND(?o))"), "sample:a a ex:Tank ; ex:h 3 .")
    assert result == "value missing"
    assert [agrees(example(e, ""), result) for e in ("violation", "possible violation", "undecided", "no violation")] == [None, None, True, False]


INCONCLUSIVE = {
    "linked object": PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; "
                     "sh:property [ sh:path ex:valve ; sh:node [ sh:property [ sh:path ex:tested ; sh:hasValue true ] ] ] .",
    "nested query": PREFIXES + "ex:S a sh:NodeShape ; sh:targetClass ex:Tank ; sh:property [ sh:path ex:valve ; sh:sparql [ "
                    'sh:message "m" ; sh:select "SELECT $this WHERE { FILTER NOT EXISTS { $this <http://example.org/x> 1 } }" ] ] .',
}


@pytest.mark.parametrize("shacl", INCONCLUSIVE.values(), ids=INCONCLUSIVE)
def test_an_inconclusive_recheck_confirms_no_example(shacl: str) -> None:
    (result,) = results(shacl, "sample:a a ex:Tank ; ex:valve sample:v . sample:v a ex:Valve .")
    assert result == "violation not confirmed"
    given = [example(e, "") for e in ("violation", "possible violation", "undecided", "no violation")]
    assert [agrees(e, result) for e in given] == [None, None, None, False]
    assert confirmations(given, [result] * 4) == 0


@pytest.mark.parametrize("stopped", [_OutOfTime(), ValueError("m")])
def test_an_incomplete_recheck_confirms_no_example(monkeypatch: pytest.MonkeyPatch, stopped: Exception) -> None:
    def stop(*_: Any) -> None:
        raise stopped

    case, prefixes = {"object": "ex:a", "turtle": "ex:a a ex:Tank ; ex:h 1 ."}, {"ex": "http://example.org/"}
    terms = {str(RDF.type), "http://example.org/Tank", "http://example.org/h"}
    query = shape("$this ex:h ?h FILTER(?h < 2)")
    assert shape_examples._result(query, case, prefixes, terms, [], frozenset()) == "violation"
    monkeypatch.setattr(missing_values, "_recheck", stop)
    assert shape_examples._result(query, case, prefixes, terms, [], frozenset()) == "violation not confirmed"


def test_names_the_twin_does_not_use_are_found_in_examples_and_shapes() -> None:
    twin = graph(_pairs('"35 g"'))
    known = build_twin_catalog(twin)
    part = "sample:a a ex:Part ; ex:has [ a ex:Pair ; ex:name NAME ; ex:value 'yes' ] ."
    query = shape("$this ex:has ?p . ?p ex:name 'Marked' ; ex:value 'yes'", cls="ex:Part")
    given = [example("", part.replace("NAME", n)) for n in ("'Marked'", "'sold'")]
    assert run_examples(query, given, known, twin) == ["violation", "unusable"]
    asks = lambda text: unknown_terms(Graph().parse(data=text, format="turtle"), known)  # noqa: E731
    assert asks(query) == []
    assert '"sold"' in asks(query.replace("Marked", "sold"))[0]
    (property_, class_) = asks(shape("$this ex:has ?p FILTER NOT EXISTS { ?p ex:checked true }", cls="ex:Pump"))
    assert "ex" in property_ and "Pump" in property_ and "checked" in class_


def test_an_object_the_shape_did_not_look_at_confirms_nothing() -> None:
    shacl = shape("$this ex:old true ; ex:h ?h FILTER(?h < 2.4)")
    applicable = "sample:b a ex:Tank ; ex:old true ; ex:h 3 ."  # another object that the query applies to changes nothing
    found = results(shacl, "sample:a a ex:Tank ; ex:old false ; ex:h 3 .", "sample:a a ex:Tank ; ex:old false ; ex:h 3 . " + applicable,
                    "sample:a a ex:Valve . " + applicable)
    assert found == ["not evaluated", "not evaluated", "not targeted"]
    for result in found:
        assert agrees(example("no violation", ""), result) is None
        assert agrees(example("violation", ""), result) is False and agrees(example("undecided", ""), result) is False
    counted = log_entry([example("no violation", "")] * 3, ["no violation", "not targeted", "violation"])
    assert (counted["confirmed"], counted["contradicted"], counted["notChecked"]) == (1, 1, 1)


def test_unusable_examples_of_an_answer_are_left_out() -> None:
    good = {"about": "low", "object": "sample:a", "expected": "violation", "turtle": "sample:a a ex:Tank ."}
    found = read_examples({"examples": [good, {**good, "expected": "maybe"}, {**good, "turtle": ""}, "text", good]})
    assert [e.number for e in found] == [1, 2]


class Client:
    """Answers with the given objects, one per request, and keeps the requests. An exception is raised."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.requests = list(answers), []

    def converse(self, system: str, user: str, *, max_tokens: int | None = None, temperature: float | None = None,
                 history: list[tuple[str, str]] | None = None, cache_until: int | None = None,
                 cache_history: bool = False) -> Any:
        self.requests.append(SimpleNamespace(system=system, user=user, history=history, cache_until=cache_until, cache_history=cache_history))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer if isinstance(answer, str) else json.dumps(answer), input_tokens=10, output_tokens=1)


def answered(where: str, **more: Any) -> dict[str, Any]:
    return {"facts": [{"rule": "height", "twin": "ex:h"}, {"rule": "pressure", "twin": None}], "checkable": True, "reasoning": "r",
            "requiredPaths": ["ex:Tank|ex:h"], "shaclTurtle": shape(where), **more}


RIGHT, WRONG = "$this ex:h ?h FILTER(?h < 2.4)", "$this ex:h ?h FILTER(?h <= 2.4)"
AT_LIMIT = {"about": "at the limit", "object": "sample:a", "expected": "no violation", "turtle": "sample:a a ex:Tank ; ex:h 2.4 ."}
TWIN = "ex:t a ex:Tank ; ex:h 2.4e0 . ex:u a ex:Tank ; ex:h 2.0e0 . ex:x a ex:Other ; ex:unrelatedName 1 ."


def generate(client: Client, turtle: str = TWIN, **options: Any) -> GeneratedShapeResult:
    data, index = index_twin((PREFIXES + turtle).encode(), twin_name="twin.ttl")
    return BedrockShaclGenerator(client, **options).generate(scout_patterns(triage_rules([RULE])[0], index), data)


def decision(right: str) -> list[dict[str, Any]]:
    return [{"example": 1, "right": right, "why": "w"}]


def test_a_shape_that_contradicts_an_example_is_corrected() -> None:
    client = Client(answered(WRONG), {"examples": [AT_LIMIT]}, answered(RIGHT, decisions=decision("example")))
    result = generate(client)
    assert result.success and result.shaclTurtle == shape(RIGHT).strip()
    first, examples, correction = client.requests
    assert "ex:unrelatedName" in first.system and first.cache_until == len(first.system)  # the whole twin, in the cached part
    assert "FILTER(?h <=" not in examples.user + examples.system and not examples.history  # written without seeing the shape
    assert examples.user == first.user  # and without what the first answer concluded about classes and missing data
    assert "expected for sample:a: no violation; your shape: violation" in correction.user and correction.history
    assert (result.attempts, result.inputTokens, result.outputTokens) == (2, 30, 3)


def test_a_condition_the_twin_does_not_record_stays_with_the_shape() -> None:
    low = {**AT_LIMIT, "about": "low", "expected": "possible violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    condition = {"conditions": [{"rule": "only new tanks", "twin": None}, {"rule": "tanks", "twin": "ex:Tank"}]}
    client = Client(answered(RIGHT), {"examples": [low, AT_LIMIT]}, answered(RIGHT, decisions=decision("example"), **condition))
    result = generate(client)
    assert "your shape: violation" in client.requests[2].user  # the first answer took the condition as met without a word
    assert unrecorded_conditions(Graph().parse(data=result.shaclTurtle, format="turtle")) == ["only new tanks"]


def test_a_condition_that_both_calls_name_cannot_be_dropped() -> None:
    low = {**AT_LIMIT, "about": "low", "expected": "violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    condition = {"conditions": [{"rule": "only new tanks", "twin": None}]}
    open_in = lambda result: unrecorded_conditions(Graph().parse(data=result.shaclTurtle, format="turtle"))  # noqa: E731
    client = Client(answered(RIGHT, **condition), {"notRecorded": ["new"], "examples": [low]})
    assert open_in(generate(client)) == ["only new tanks"] and not client.answers  # "violation" is not held against the shape
    client = Client(answered(WRONG, **condition), {"notRecorded": ["new"], "examples": [low, AT_LIMIT]}, answered(RIGHT, decisions=decision("example")))
    assert open_in(generate(client)) == ["only new tanks"]
    client = Client(answered(RIGHT, **condition), {"notRecorded": [], "examples": [low]}, answered(RIGHT, decisions=decision("example")))
    assert open_in(generate(client)) == []  # named by one call only: the model decides


def test_a_correction_that_looks_at_fewer_objects_is_not_kept() -> None:
    low = {**AT_LIMIT, "about": "low", "expected": "violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    wrong = {**AT_LIMIT, "expected": "undecided"}
    blind = answered("$this ex:h 2.0 ; ex:h ?h FILTER(?h < 2.4)", decisions=decision("example"))
    client = Client(answered(RIGHT), {"examples": [wrong, low, {**AT_LIMIT, "about": "limit"}]}, blind, blind)
    assert generate(client).shaclTurtle == shape(RIGHT).strip()


def test_a_wrong_example_does_not_change_the_shape_and_is_not_asked_twice() -> None:
    wrong = {**AT_LIMIT, "expected": "violation"}
    client = Client(answered(RIGHT), {"examples": [wrong]}, {"decisions": decision("shape")})
    assert generate(client).shaclTurtle == shape(RIGHT).strip() and not client.answers
    client = Client(answered(RIGHT), {"examples": [wrong]}, answered(RIGHT, decisions=decision("shape")))
    assert generate(client).success and not client.answers


def test_a_correction_that_makes_it_worse_is_not_kept() -> None:
    low = {**AT_LIMIT, "about": "low", "expected": "violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    worse = answered("$this ex:h ?h FILTER(?h = 2.4)", decisions=decision("example"))
    client = Client(answered(WRONG), {"examples": [AT_LIMIT, low]}, worse, worse)
    assert generate(client).shaclTurtle == shape(WRONG).strip()


def fact(role: str, recorded: str, rule: str = "the vessel meets Annex I") -> dict[str, Any]:
    return {"rule": rule, "role": role, "twin": None if recorded == "no" else "ex:h", "recorded": recorded}


APPLIES = fact("condition", "yes", "height above 2 m")


@pytest.mark.parametrize("recorded", ["no", "related"])
def test_a_rule_whose_requirement_the_twin_does_not_record_is_not_checkable(recorded: str) -> None:
    """The model wrote "meets Annex I: not recorded" and reported every vessel in the scope of the rule, or took something related for it."""
    confused = answered(RIGHT, facts=[APPLIES, fact("requirement", recorded)], conditions=[{"rule": "the vessel meets Annex I", "twin": None}])
    refusal = {"checkable": False, "reasoning": "Annex I is not recorded.", "facts": [], "shaclTurtle": ""}
    client = Client(confused, refusal)
    result = generate(client)
    assert (result.success, result.checkable, result.error) == (False, False, "Annex I is not recorded.")
    assert "the vessel meets Annex I" in client.requests[1].user and "height above" not in client.requests[1].user
    stubborn = generate(Client(confused, confused))  # its own analysis counts, not the claim
    assert not stubborn.success and not stubborn.checkable and "the vessel meets Annex I" in str(stubborn.error)


def test_a_requirement_that_is_recorded_after_all_or_in_part_is_checked() -> None:
    corrected = answered(RIGHT, facts=[APPLIES, fact("requirement", "yes")])
    assert generate(Client(answered(RIGHT, facts=[fact("requirement", "related")]), corrected), use_examples=False).success
    for facts in ([fact("requirement", "breach"), fact("requirement", "yes")], [APPLIES], [], [fact("requirement", "yes (after conversion)")]):
        client = Client(answered(RIGHT, facts=facts))
        assert generate(client, use_examples=False).success and not client.answers


def test_an_open_condition_is_no_violation_of_an_object_that_meets_the_requirement() -> None:
    """A stairwell with working lights was expected to be a possible violation, and the correction made a right shape report it."""
    condition = {"conditions": [{"rule": "only new tanks", "twin": None}]}
    low = {**AT_LIMIT, "about": "low", "expected": "possible violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    confused = {"notRecorded": ["only new tanks"], "examples": [low, {**AT_LIMIT, "expected": "possible violation"}]}
    for second in ({"notRecorded": [], "examples": [low, AT_LIMIT]}, confused):  # corrected, or not used if the mistake stays
        client = Client(answered(RIGHT, **condition), confused, second)
        result = generate(client)
        assert not client.answers and "FILTER(?h < 2.4)" in str(result.shaclTurtle)
        assert client.requests[2].history[0] == ("user", client.requests[1].user) and result.inputTokens == 30
        assert unrecorded_conditions(Graph().parse(data=result.shaclTurtle, format="turtle")) == ["only new tanks"]


OUT_OF_SCOPE = {"another kind of object": "sample:b a ex:Other ; ex:unrelatedName 1 .", "same kind, the rule does not apply": "sample:b a ex:Tank ; ex:h 9.0 ."}


@pytest.mark.parametrize("case", OUT_OF_SCOPE)
def test_an_example_the_rule_does_not_apply_to_does_not_hide_the_mistake(case: str) -> None:
    """Every device with instructions was a possible violation, only a generator was none, and the shape was made to report every device."""
    condition = {"conditions": [{"rule": "only new tanks", "twin": None}]}
    low = {**AT_LIMIT, "about": "low", "expected": "possible violation", "turtle": "sample:a a ex:Tank ; ex:h 2.0 ."}
    outside = {**AT_LIMIT, "about": "outside", "object": "sample:b", "turtle": OUT_OF_SCOPE[case]}
    confused = {"notRecorded": ["only new tanks"], "examples": [low, {**AT_LIMIT, "expected": "possible violation"}, outside]}
    all_possible = {"examples": confused["examples"][:2]}
    for second in ({"examples": [low, AT_LIMIT, outside]}, all_possible):  # corrected, or not used if now nothing complies at all
        client = Client(answered(RIGHT, **condition), confused, second)
        result = generate(client)
        assert not client.answers and "FILTER(?h < 2.4)" in str(result.shaclTurtle) and result.inputTokens == 30
        asked = client.requests[2]
        assert asked.history[0] == ("user", client.requests[1].user) and "FILTER" not in asked.user  # it still does not see the shape
        assert unrecorded_conditions(Graph().parse(data=result.shaclTurtle, format="turtle")) == ["only new tanks"]


def test_a_possible_violation_the_writer_confirms_is_put_to_the_model_once() -> None:
    """The shape can be the one that is wrong. Without a usable second answer the first examples count."""
    condition = {"conditions": [{"rule": "only new tanks", "twin": None}]}
    low = {**AT_LIMIT, "about": "low", "expected": "possible violation", "turtle": "sample:a a ex:Tank ; ex:h 2.3 ."}
    examples = {"notRecorded": ["only new tanks"], "examples": [low, AT_LIMIT]}
    for second in (examples, "no JSON"):
        client = Client(answered("$this ex:h ?h FILTER(?h < 2.2)", **condition), examples, second, answered(RIGHT, decisions=decision("example"), **condition))
        assert "FILTER(?h < 2.4)" in str(generate(client).shaclTurtle) and not client.answers
        assert "expected for sample:a: possible violation; your shape: no violation" in client.requests[3].user


def test_a_breach_that_only_follows_from_the_twin_is_tested_once() -> None:
    """ "The emergency stop reduces the risk" was read as "it replaces other protective measures"."""
    first = answered(RIGHT, facts=[APPLIES, fact("requirement", "breach")])
    client = Client(first, first)
    assert generate(client, use_examples=False).success and not client.answers
    assert "the vessel meets Annex I" in client.requests[1].user and client.requests[1].history
    refuted = answered("", checkable=False, shaclTurtle="", reasoning="It may comply.", facts=[fact("requirement", "related")])
    result = generate(Client(first, refuted))
    assert (result.checkable, result.error) == (False, "It may comply.")


def test_a_condition_that_is_not_recorded_is_no_reason_to_refuse_a_rule() -> None:
    """A stairwell was not checked at all because the twin does not say whether it is a "necessary" one."""
    refusal = answered("", checkable=False, shaclTurtle="", facts=[fact("requirement", "yes")])
    client = Client(refusal, answered(RIGHT, facts=[fact("requirement", "yes")], conditions=[{"rule": "necessary stairwell", "twin": None}]))
    result = generate(client, use_examples=False)
    assert result.success and "necessary stairwell" in str(result.shaclTurtle) and "the vessel meets Annex I" in client.requests[1].user
    client = Client(refusal, refusal)  # asked once, then the model decides
    assert generate(client).checkable is False and not client.answers


def test_a_shape_that_reads_nothing_about_a_class_is_questioned_once() -> None:
    ban, twin = "$this a ex:Tank", TWIN
    forbidden = answered(ban, forbidden=["ex:Tank", "ex:NotInTheTwin"])
    for answers, reported in (((answered(ban), forbidden), 2), ((forbidden,), 2), ((answered(ban), answered(ban)), 0)):
        client = Client(*answers)
        result = generate(client, twin, use_examples=False)
        assert result.success and not client.answers and "NotInTheTwin" not in str(result.shaclTurtle)
        found = execute_shacl_for_rule(graph(twin), str(result.shaclTurtle), {"id": "r-1"}, shape_verified=True)
        assert sum(f.status == "fail" for f in found) == reported
    client = Client(answered(ban), answered(RIGHT))
    assert generate(client, twin, use_examples=False).shaclTurtle == shape(RIGHT).strip()
    assert "http://example.org/Tank" in client.requests[1].user


@pytest.mark.parametrize("answer", ["no JSON", {"examples": []}])
def test_a_shape_is_usable_without_examples(answer: Any) -> None:
    assert generate(Client(answered(RIGHT), answer)).success


def test_only_a_conversation_that_goes_on_is_kept_in_the_prompt_cache() -> None:
    client = Client(answered(WRONG), {"examples": [AT_LIMIT]}, answered(RIGHT), {"decisions": decision("yes")})
    generate(client)
    assert client.requests and all(r.cache_history or r.history is None for r in client.requests)
    assert client.requests[0].cache_history


def test_a_shape_whose_examples_could_not_be_asked_for_is_not_kept() -> None:
    """The examples are its independent check. Once cached, it would be used without them in all later runs."""
    cache = InMemoryShapeCache()
    report = run_validation_pipeline((PREFIXES + "ex:t a ex:Tank ; ex:h 3.0 .").encode(), [RULE], cache=cache,
                                     generator=BedrockShaclGenerator(Client(answered(RIGHT), RuntimeError("no connection"))))
    assert "LLM call failed: no connection" in report.findings[0].explanation and not cache._shapes


def test_examples_never_verify_a_shape() -> None:
    cache = InMemoryShapeCache()
    client = Client(answered(RIGHT), {"examples": [AT_LIMIT]})
    report = run_validation_pipeline((PREFIXES + "ex:t a ex:Tank ; ex:h 3.0 .").encode(), [RULE], cache=cache, generator=BedrockShaclGenerator(client))
    assert [f.status for f in report.findings] == ["needs_data"] and report.summary.passed == 0
    assert not any(s.verified for s in cache._shapes.values())


def test_a_gate_error_and_broken_json_go_back_to_the_model() -> None:
    client = Client("{ broken", answered(UNBOUND["misspelled"]), 'Here it is:\n```json\n' + json.dumps(answered(RIGHT)) + "\n```\nDone. {x}")
    result = generate(client, use_examples=False)
    assert result.success and result.attempts == 3
    assert "not valid JSON" in client.requests[1].user and "?dorp" in client.requests[2].user


def test_a_shape_that_asks_for_what_the_twin_does_not_have_goes_back_to_the_model() -> None:
    client = Client(answered(RIGHT + " FILTER NOT EXISTS { $this ex:exempt true }"), answered(RIGHT))
    assert generate(client, use_examples=False).shaclTurtle == shape(RIGHT).strip()
    assert "no class or property <http://example.org/exempt>" in client.requests[1].user


def test_repairs_are_limited() -> None:
    result = generate(Client(*["no JSON"] * 3), use_examples=False)
    assert not result.success and result.checkable and result.error is not None and "JSON" in result.error


def test_a_very_large_twin_is_reduced_to_the_classes_the_model_selects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("odos.validation.shacl.shacl_generator.MAX_CATALOG_CHARS", 200)
    client = Client({"classes": [2, 99, "x"]}, answered(RIGHT))
    assert generate(client, use_examples=False).success
    select, write = client.requests
    assert "1. ex:Other: ex:unrelatedName\n2. ex:Tank: ex:h" in select.system
    assert "## ex:Tank" in write.system and "ex:Other" not in write.system


def test_the_model_is_asked_although_no_word_of_the_rule_is_in_the_twin() -> None:
    """S-04: without a common word the rule was given up before the model saw it."""
    twin = "ex:t a ex:Vat ; ex:q 2.0 ."
    client = Client({**answered(RIGHT), "shaclTurtle": shape("$this ex:q ?h FILTER(?h < 2.4)", cls="ex:Vat")})
    report = run_validation_pipeline((PREFIXES + twin).encode(), [{**RULE, "classification": {"summary": "Réservoirs"}}],
                                     generator=BedrockShaclGenerator(client, use_examples=False))
    assert report.summary.unverifiedViolations == 1


# ── reuse of cached shapes ───────────────────────────────────────────────────────────────────────────────────────────

class Counting:
    """Writes the same shape for every rule and counts."""

    def __init__(self, version: str = "1") -> None:
        self.version, self.calls = version, 0

    def generate(self, bundle: Any, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
        self.calls += 1
        turtle = ("@prefix sh: <http://www.w3.org/ns/shacl#> . <urn:s> a sh:NodeShape ; sh:targetClass <urn:odos:twin:Tank> ; "
                  f'sh:property [ sh:path <urn:odos:twin:height_m> ; sh:minInclusive 2.4 ; sh:message "shape {self.calls}" ] .')
        return GeneratedShapeResult(success=True, shaclTurtle=turtle, gateResult=run_technical_gate(data_graph, turtle))


def validate(cache: InMemoryShapeCache, generator: Counting, twin: list[dict[str, Any]] = TANKS, rules: Any = None, **options: Any) -> Any:
    return run_validation_pipeline(json.dumps(twin).encode(), rules or [RULE], twin_name="twin.json", cache=cache, generator=generator, **options)


@pytest.mark.parametrize("change", CHANGES)
def test_a_shape_is_not_used_for_a_twin_of_another_structure(change: str) -> None:
    """S-11: the key ignored units and data types, so 2,300 mm were compared with 2.4."""
    cache, generator = InMemoryShapeCache(), Counting()
    validate(cache, generator)
    validate(cache, generator, CHANGES[change](TANKS))
    assert generator.calls == 2


def test_a_shape_is_used_again_for_corrected_values() -> None:
    cache, generator = InMemoryShapeCache(), Counting()
    validate(cache, generator)
    report = validate(cache, generator, [{**TANKS[0], "height_m": 2.3}, *TANKS[1:]])
    assert generator.calls == 1 and report.summary.cacheHits == 1 and report.findings[0].observed == "2.3"


def test_a_shape_is_not_used_after_a_change_of_definition_or_generator() -> None:
    def rules(text: str) -> list[dict[str, Any]]:
        definition = {"schemaVersion": "2.0", "id": "def-1", "classification": {"type": "definition"},
                      "definition": {"term": "tanks", "text": text}}
        return [definition, RULE]

    cache, old, new = InMemoryShapeCache(), Counting("1"), Counting("2")
    assert [len(t.attachedDefinitions) for t in triage_rules(rules("vessels")) if t.ruleId == "r-1"] == [1]
    validate(cache, old, rules=rules("vessels"))
    validate(cache, old, rules=rules("vessels"))
    assert old.calls == 1
    validate(cache, new, rules=rules("vessels"))
    assert new.calls == 1
    validate(cache, old, rules=rules("vessels and silos"))
    assert old.calls == 2


def test_the_version_of_the_generator_covers_prompts_and_model() -> None:
    model = lambda name: SimpleNamespace(config=SimpleNamespace(model_id=name))  # noqa: E731
    versions = {BedrockShaclGenerator(model(m), use_examples=e).version for m in ("a", "b") for e in (True, False)}  # type: ignore[arg-type]
    assert len(versions) == 4


def test_regenerate_writes_a_new_shape_that_later_runs_use() -> None:
    cache, generator = InMemoryShapeCache(), Counting()
    low = [{**TANKS[0], "height_m": 2.3}, *TANKS[1:]]
    validate(cache, generator, low)
    assert validate(cache, generator, low, regenerate=True).findings[0].explanation == "shape 2"
    assert validate(cache, generator, low).findings[0].explanation == "shape 2" and generator.calls == 2


def test_an_approved_shape_comes_first_also_when_regenerating() -> None:
    cache, generator = InMemoryShapeCache(), Counting()
    validate(cache, generator)
    (stored,) = cache._shapes.values()
    cache.set_review_status(stored.shapeId, "approved", reviewer="A. Person")
    cache.store(CachedShape(**{**stored.model_dump(), "shapeId": "newer"}))
    for options in ({}, {"regenerate": True}, {"run_unreviewed_shapes": False}):
        report = validate(cache, generator, **options)
        assert report.findings[0].status == "pass" and report.findings[0].provenance.shapeId == stored.shapeId
    assert generator.calls == 1


class Refusing(Counting):
    """Finds no rule checkable, or fails."""

    def __init__(self, *, checkable: bool = False) -> None:
        super().__init__()
        self.checkable = checkable

    def generate(self, bundle: Any, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
        self.calls += 1
        return GeneratedShapeResult(success=False, checkable=self.checkable, error=f"reason {self.calls}")


def test_a_rule_the_twin_cannot_answer_is_not_asked_again() -> None:
    cache, generator = InMemoryShapeCache(), Refusing()
    first, again = validate(cache, generator).findings[0], validate(cache, generator, [{**TANKS[0], "height_m": 2.3}, *TANKS[1:]]).findings[0]
    assert generator.calls == 1 and (first.status, first.explanation) == (again.status, again.explanation) == ("needs_data", "reason 1")
    assert again.provenance is not None and again.provenance.cacheStatus == "exact_hit"
    assert validate(cache, generator, regenerate=True).findings[0].explanation == "reason 2"
    assert validate(cache, generator).findings[0].explanation == "reason 2" and generator.calls == 2


@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_twin_or_a_new_generator_is_asked_again(change: str) -> None:
    cache, generator, newer = InMemoryShapeCache(), Refusing(), Counting("2")
    validate(cache, generator)
    validate(cache, generator, CHANGES[change](TANKS))
    assert generator.calls == 2
    assert validate(cache, newer).summary.llmGenerated == 1


def test_a_failed_generation_is_tried_again() -> None:
    """An exhausted quota says nothing about the twin."""
    cache, generator = InMemoryShapeCache(), Refusing(checkable=True)
    validate(cache, generator)
    validate(cache, generator)
    assert generator.calls == 2


def test_the_database_finds_the_same_shapes_as_the_memory(db: Any) -> None:
    from odos.database import connect
    from odos.validation.shacl.shape_cache import PostgresShapeCache

    with connect() as connection:
        for name in ("004_shape_cache.sql", "006_shape_evidence.sql", "006_shape_evidence.sql"):  # may be applied again
            connection.execute((Path(__file__).resolve().parents[3] / "db" / name).read_text(encoding="utf-8"))
        connection.execute("TRUNCATE shape_cache")
    memory, stored = InMemoryShapeCache(), PostgresShapeCache()
    for cache in (memory, stored):
        for number, (key, status) in enumerate([("k", "pending_review"), ("k", "pending_review"), ("other", "pending_review"), ("k", "rejected")]):
            cache.store(CachedShape(shapeId=f"s{number}", ruleId="r-1", ruleSha256="h", requiredPaths=[], patternHash=key, shaclTurtle="t",
                                    reviewStatus=status))  # type: ignore[arg-type]
    for key, expected in (("k", ["s1", "s0"]), ("other", ["s2"]), ("unknown", [])):
        assert [s.shapeId for s in stored.find("h", key)] == [s.shapeId for s in memory.find("h", key)] == expected
    for cache in (memory, stored):
        assert cache.find_refusal("h", "k") is None
        cache.store_refusal("r-1", "h", "k", "old")
        cache.store_refusal("r-1", "h", "k", "no pressure")
        assert cache.find_refusal("h", "k") == "no pressure" and cache.find_refusal("h", "other") is cache.find_refusal("x", "k") is None
        assert [s.shapeId for s in cache.find("h", "k")] == ["s1", "s0"] and len(cache.find_by_rule("h")) == 4
    evidence = ShapeEvidence(examples=[{"about": "low"}], checked=True, verified=True, reading={"facts": {"h": {"path": "ex:h"}}}, tests=3)
    for cache in (memory, stored):  # a stored shape ends the refusal for its structure only, and keeps its evidence
        cache.store_refusal("r-1", "h", "other", "kept")
        cache.store(CachedShape(shapeId="s4", ruleId="r-1", ruleSha256="h", requiredPaths=[], patternHash="k", shaclTurtle="t"))
        assert cache.find_refusal("h", "k") is None and cache.find_refusal("h", "other") == "kept"
        assert cache.find("h", "k")[0].evidence is None
        cache.store_evidence("s4", evidence)
        assert cache.find("h", "k")[0].evidence == evidence and cache.find("h", "k")[0].verified
        cache.store_evidence("unknown", evidence)
