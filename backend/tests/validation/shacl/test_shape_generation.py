"""Retrieval, generation and reuse of SHACL shapes. No test calls a model: `Client` answers from a list.

All twins and rules are invented. The defect numbers (S-..) are those of the audit of 28 December 2026."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rdflib import Graph

from odos.validation import load_twin_graph, run_validation_pipeline
from odos.validation.shacl import shacl_generator
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult
from odos.validation.shacl.query_checks import query_mistakes
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule
from odos.validation.shacl.shacl_generator import BedrockShaclGenerator, run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shacl.shape_examples import Example, read_examples, run_examples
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


def test_a_missing_value_matters_only_where_it_decides() -> None:
    """S-17: "unknown and false" is false. rdflib made it an error, and the violation of `a` was lost."""
    data = """ex:a a ex:Tank ; ex:marked false ; ex:exempt false . ex:b a ex:Tank ; ex:marked true .
              ex:c a ex:Tank ; ex:marked false . ex:d a ex:Tank ; ex:exempt true ."""
    query = """OPTIONAL { $this ex:marked ?m } OPTIONAL { $this ex:exempt ?e } OPTIONAL { $this ex:note ?n }
               FILTER(?m = false && ?e = false && !(?n = "x" && ?e = true))"""
    assert outcome(data, shape(query)) == {"fail": ["a"], "open": ["c"]}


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
        run_isolated(shacl_generator._dry_run, {}, 20)


# ── independent examples ─────────────────────────────────────────────────────────────────────────────────────────────

def example(expected: str, turtle: str, number: int = 1) -> Example:
    return Example(number, "case", "sample:a", expected, turtle)


def test_the_examples_tell_the_three_results_apart() -> None:
    shacl = shape("$this ex:h ?h FILTER(?h < 2.4)")
    cases = [example("", t) for t in ("sample:a a ex:Tank ; ex:h 2.3 .", "sample:a a ex:Tank ; ex:h 2.4e0 .", "sample:a a ex:Tank .",
                                      "sample:a a ex:Tank ; ex:h", "sample:b a ex:Tank ; ex:h 1 .")]
    assert run_examples(shacl, cases, {"ex": "http://example.org/"}) == [
        "violation", "no violation", "undecided", "unusable", "unusable"]


def test_unusable_examples_of_an_answer_are_left_out() -> None:
    good = {"about": "low", "object": "sample:a", "expected": "violation", "turtle": "sample:a a ex:Tank ."}
    found = read_examples({"examples": [good, {**good, "expected": "maybe"}, {**good, "turtle": ""}, "text", good]})
    assert [e.number for e in found] == [1, 2]


class Client:
    """Answers with the given objects, one per request, and keeps the requests. An exception is raised."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.requests = list(answers), []

    def converse(self, system: str, user: str, *, max_tokens: int | None = None, temperature: float | None = None,
                 history: list[tuple[str, str]] | None = None, cache_until: int | None = None) -> Any:
        self.requests.append(SimpleNamespace(system=system, user=user, history=history, cache_until=cache_until))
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
    assert "ex:Tank" in examples.user and "Not recorded in the twin: pressure" in examples.user
    assert "expected for sample:a: no violation; your shape: violation" in correction.user and correction.history
    assert (result.attempts, result.inputTokens, result.outputTokens) == (2, 30, 3)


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


@pytest.mark.parametrize("answer", [RuntimeError("no connection"), "no JSON", {"examples": []}])
def test_a_shape_is_usable_without_examples(answer: Any) -> None:
    assert generate(Client(answered(RIGHT), answer)).success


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


def test_the_database_finds_the_same_shapes_as_the_memory(db: Any) -> None:
    from odos.database import connect
    from odos.validation.shacl.shape_cache import PostgresShapeCache

    with connect() as connection:
        connection.execute((Path(__file__).resolve().parents[3] / "db" / "004_shape_cache.sql").read_text(encoding="utf-8"))
        connection.execute("TRUNCATE shape_cache")
    memory, stored = InMemoryShapeCache(), PostgresShapeCache()
    for cache in (memory, stored):
        for number, (key, status) in enumerate([("k", "pending_review"), ("k", "pending_review"), ("other", "pending_review"), ("k", "rejected")]):
            cache.store(CachedShape(shapeId=f"s{number}", ruleId="r-1", ruleSha256="h", requiredPaths=[], patternHash=key, shaclTurtle="t",
                                    reviewStatus=status))  # type: ignore[arg-type]
    for key, expected in (("k", ["s1", "s0"]), ("other", ["s2"]), ("unknown", [])):
        assert [s.shapeId for s in stored.find("h", key)] == [s.shapeId for s in memory.find("h", key)] == expected
