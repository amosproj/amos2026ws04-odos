"""Regression tests for the SHACL audit of 2026-12-28 (finding numbers S-xx in the comments).

Three promises: a verdict (`pass`, `fail`) needs a verified shape, and a `pass` complete data as well; a generated shape
never causes a network request; and a shape that cannot be used is never used again. Each case reproduced the defect on the code before the safety baseline.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from rdflib import Graph

from odos.validation.shacl.completeness import check_completeness
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult
from odos.validation.shacl.pipeline import run_validation_pipeline
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule
from odos.validation.shacl.shacl_generator import run_technical_gate
from odos.validation.shacl.shape_cache import InMemoryShapeCache
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shared.models import ValidationFinding
from odos.validation.shared.twin_explorer import build_twin_explorer_snapshot
from validation_fixtures import SAMPLE_WINDOW_RULE

PREFIXES = """@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <http://ex.org/> .
"""
RULE = {**SAMPLE_WINDOW_RULE, "id": "r-1"}
GOOD, LOW = "ex:a a ex:Room ; ex:height 2.5 .", "ex:b a ex:Room ; ex:height 2.3 ."


def _graph(turtle: str) -> Graph:
    return Graph().parse(data=PREFIXES + turtle, format="turtle")


def _core(constraints: str = "sh:minInclusive 2.4", extra: str = "") -> str:
    return f"{PREFIXES}ex:S a sh:NodeShape ; sh:targetClass ex:Room ; {extra} sh:property [ sh:path ex:height ; {constraints} ] ."


def _sparql(where: str, *, select: str = "$this ?value", tail: str = "", target: str = "sh:targetClass ex:Room") -> str:
    return (f'{PREFIXES}ex:S a sh:NodeShape ; {target} ; sh:sparql [ a sh:SPARQLConstraint ; sh:message "too low" ; '
            f'sh:select """PREFIX ex: <http://ex.org/> SELECT {select} WHERE {{ {where} }} {tail}""" ] .')


def _sparql_target(query: str) -> str:
    return (f'{PREFIXES}ex:S a sh:NodeShape ; sh:target [ a sh:SPARQLTarget ; sh:select """{query}""" ] ; '
            "sh:property [ sh:path ex:height ; sh:minInclusive 2.4 ] .")


HEIGHT_QUERY = _sparql("$this ex:height ?value . FILTER(?value < 2.4)")


def _run(twin: str, shape: str, *, verified: bool = True) -> list[ValidationFinding]:
    return execute_shacl_for_rule(_graph(twin), shape, RULE, shape_id="s", shape_verified=verified)


def _reasons(finding: ValidationFinding) -> list[str]:
    assert finding.provenance is not None
    return list(finding.provenance.undecidedReasons)


# ── a shape nobody reviewed (S-02) ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shape", [_core(), HEIGHT_QUERY])
def test_an_unreviewed_shape_never_passes_but_keeps_what_it_evaluated(shape: str) -> None:
    (finding,) = _run(GOOD, shape, verified=False)
    assert finding.status == "needs_data" and _reasons(finding) == ["unverified_shape"]
    assert "has not been verified" in finding.explanation
    provenance = finding.provenance
    assert provenance is not None
    assert provenance.targetCount == 1 and provenance.matchedEntityIris == ["http://ex.org/a"]
    assert provenance.shaclTurtle == shape and provenance.shapeVerified is False

    (approved,) = _run(GOOD, shape)
    assert approved.status == "pass" and _reasons(approved) == []


@pytest.mark.parametrize("verified", [True, False])
def test_a_violation_is_non_compliance_only_when_the_shape_is_verified(verified: bool) -> None:
    (finding,) = _run(GOOD + LOW, HEIGHT_QUERY, verified=verified)
    assert finding.status == ("fail" if verified else "needs_data") and finding.observed == "2.3"
    assert finding.provenance is not None and finding.provenance.unverifiedViolation is not verified
    assert finding.provenance is not None and finding.provenance.focusNodeIri == "http://ex.org/b"
    assert finding.provenance.shapeVerified is verified


def test_only_a_named_reviewer_verifies_a_shape() -> None:
    def shape(**fields: Any) -> CachedShape:
        return CachedShape(shapeId="s", ruleId="r", ruleSha256="0", patternHash="h", requiredPaths=[], shaclTurtle="", **fields)

    assert shape(reviewStatus="approved", reviewer="A. Person").verified
    assert not shape(reviewStatus="approved").verified  # as the automatic approval used to store it
    assert not shape(reviewStatus="approved", reviewer=" ").verified
    assert not shape(reviewStatus="pending_review", reviewer="A. Person").verified
    assert not shape(reviewStatus="rejected", reviewer="A. Person").verified


class _Generator:
    """Answers with one shape per rule id, without a language model."""

    def __init__(self, shapes: dict[str, str]) -> None:
        self.shapes, self.calls = shapes, 0

    def generate(self, bundle: Any, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
        self.calls += 1
        turtle = self.shapes[bundle.triagedRule.ruleId]
        gate = run_technical_gate(data_graph, turtle)
        return GeneratedShapeResult(success=gate.passed, shaclTurtle=turtle, requiredPaths=bundle.candidatePaths,
                                    attempts=1, gateResult=gate)


def test_the_pipeline_reuses_an_unreviewed_shape_but_passes_only_after_a_persons_approval() -> None:
    cache, generator = InMemoryShapeCache(), _Generator({"r-1": _core()})

    def run() -> ValidationFinding:
        (finding,) = run_validation_pipeline((PREFIXES + GOOD).encode(), [RULE], cache=cache, generator=generator).findings
        return finding

    first, second = run(), run()
    assert (first.status, second.status) == ("needs_data", "needs_data")
    assert generator.calls == 1, "an unreviewed shape is reused without a new model call"
    assert second.provenance is not None and second.provenance.cacheStatus == "exact_hit"

    shape_id = second.provenance.shapeId
    assert shape_id is not None
    cache.set_review_status(shape_id, "approved", reviewer="A. Person")
    assert run().status == "pass" and generator.calls == 1
    cache.set_review_status(shape_id, "rejected", reviewer="A. Person")
    assert run().status != "pass"


# ── reviewed shapes on incomplete data (S-01, S-03) ──────────────────────────────────────────────────────────────────

NO_VALUE, TEXT_VALUE = " ex:b a ex:Room .", ' ex:b a ex:Room ; ex:height "2.3 m" .'
AVERAGE = _sparql("$this ex:window/ex:area ?area", select="$this (SUM(?area) AS ?value)", tail="GROUP BY $this HAVING(SUM(?area) < 1)")


@pytest.mark.parametrize(("twin", "shape", "reason"), [
    (GOOD + NO_VALUE, _core(), "missing_value"),
    (GOOD + NO_VALUE, HEIGHT_QUERY, "missing_value"),
    (GOOD + NO_VALUE, _sparql("$this a ex:Room . OPTIONAL { $this ex:height ?value } FILTER(?value < 2.4)"), "unusable_value"),
    (GOOD + NO_VALUE, _core("sh:not [ sh:maxExclusive 2.4 ]"), "missing_value"),
    (GOOD + NO_VALUE, _sparql("$this a ex:Room . FILTER EXISTS { $this ex:height ?h . FILTER(?h < 2.4) }", select="$this"),
     "missing_value"),
    (GOOD + TEXT_VALUE, HEIGHT_QUERY, "unusable_value"),
    (GOOD + TEXT_VALUE, _sparql("$this ex:height ?value . FILTER(<http://www.w3.org/2001/XMLSchema#double>(?value) < 2.4)"), "unusable_value"),
    (GOOD + TEXT_VALUE, _sparql("$this a ex:Room . FILTER NOT EXISTS { $this ex:height ?h . FILTER(?h >= 2.4) }", select="$this"),
     "unusable_value"),
    (GOOD[:-1] + "; ex:width 2 ; ex:depth 2 . ex:b a ex:Room ; ex:height 2.6 .", _sparql(
        "$this ex:height ?value . OPTIONAL { $this ex:width ?w } OPTIONAL { $this ex:depth ?d } FILTER(?w < 1) FILTER(?d < 1)"),
     "unusable_value"),
    (GOOD + TEXT_VALUE, _sparql("$this a ex:Room . OPTIONAL { $this ex:height ?value FILTER(?value < 2.4) } FILTER(bound(?value))"),
     "unusable_value"),
    ("ex:a a ex:Room ; ex:window ex:w . ex:w ex:area 2.0 . ex:b a ex:Room ; ex:window ex:v .", AVERAGE, "missing_value"),
])
def test_an_object_without_a_usable_value_prevents_a_pass(twin: str, shape: str, reason: str) -> None:
    (finding,) = _run(twin, shape)
    assert finding.status == "needs_data" and _reasons(finding) == [reason]
    assert finding.provenance is not None and finding.provenance.undecidedEntityIris == ["http://ex.org/b"]
    assert "1 of 2 objects" in finding.explanation


@pytest.mark.parametrize(("twin", "shape"), [
    (GOOD, _core("sh:minInclusive 2.4 ; sh:maxInclusive 9.0 ; sh:datatype xsd:decimal")),
    (GOOD, _core("sh:maxCount 0").replace("ex:height", "ex:defect")),  # absence is the requirement
    (GOOD, _sparql("$this ex:height ?value . FILTER NOT EXISTS { $this ex:approved true } FILTER(?value < 2.4)")),
    (GOOD, _sparql("{ $this ex:height ?value . FILTER(?value < 2.4) } UNION { $this ex:height ?value . FILTER(?value > 9) }")),
    (GOOD + " ex:b a ex:Room ; ex:kind 'attic' .",
     _sparql("$this ex:kind 'office' ; ex:height ?value . FILTER(?value < 2.4)")),
    ("ex:a a ex:Room ; ex:window ex:w . ex:w ex:area 2.0 .", AVERAGE),
    (GOOD, _sparql("$this a ex:Room . BIND(EXISTS { $this ex:height ?h . FILTER(?h >= 2.4) } AS ?ok) "
                   "BIND(EXISTS { $this ex:waiver true } AS ?free) FILTER(!?ok && !?free)", select="$this")),
    (GOOD, _core("sh:or ( [ sh:minInclusive 2.4 ] [ sh:hasValue 2.2 ] )")),
])
def test_complete_data_still_passes(twin: str, shape: str) -> None:
    """The check must not turn everything into "undecided": rules with exceptions, alternatives and sums stay decidable."""
    if "'office'" in shape:
        twin = twin.replace("ex:height 2.5 .", "ex:height 2.5 ; ex:kind 'office' .", 1)
    assert [f.status for f in _run(twin, shape)] == ["pass"]


@pytest.mark.parametrize("shape", [
    _core(extra="sh:deactivated true ;"),
    f"{PREFIXES}ex:S a sh:NodeShape ; sh:targetClass ex:Room .",
    _core() + " ex:T a sh:NodeShape ; sh:targetClass ex:Hall ; sh:property [ sh:path ex:height ; sh:minInclusive 3.0 ] .",
    _sparql("$this ex:height ?height . FILTER(?height < 2.4)", select="?height"),
])
def test_a_constraint_that_was_not_evaluated_prevents_a_pass(shape: str) -> None:
    (finding,) = _run(GOOD, shape)
    assert finding.status == "needs_data" and _reasons(finding) == ["not_evaluated"]


def test_a_completeness_check_that_fails_or_runs_out_of_time_is_not_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    twin, shape = _graph(GOOD), Graph().parse(data=HEIGHT_QUERY, format="turtle")
    assert check_completeness(twin, shape).complete
    assert "took longer" in check_completeness(twin, shape, time_limit_s=-1).not_evaluated[0]
    monkeypatch.setattr("odos.validation.shacl.completeness._check", lambda *_: 1 / 0)
    assert "ZeroDivisionError" in check_completeness(twin, shape).not_evaluated[0]


# ── failures (S-08) ──────────────────────────────────────────────────────────────────────────────────────────────────

# pySHACL returns a ValidationFailure for this query instead of raising it; reading it as a graph ended the whole run
FAILING = _sparql("{ SELECT ?value WHERE { ?room ex:height ?value } } FILTER(?value < 2.4)")


@pytest.mark.parametrize("shape", [
    FAILING,
    _sparql("$this a ex:Room . MINUS { $this ex:height ?h . FILTER(?h >= 2.4) }", select="$this"),  # not allowed by SHACL
])
def test_a_shape_that_cannot_be_executed_is_undecided_and_rejected_by_the_gate(shape: str) -> None:
    (finding,) = _run(GOOD, shape)
    assert finding.status == "needs_data" and _reasons(finding) == ["execution_failed"]
    gate = run_technical_gate(_graph(GOOD), shape)
    assert not gate.passed and "Gate 4" in gate.errors[0]


def test_an_exception_during_validation_is_undecided(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("engine stopped")

    monkeypatch.setattr("odos.validation.shacl.shacl_executor.pyshacl.validate", broken)
    (finding,) = _run(GOOD, _core())
    assert finding.status == "needs_data" and "engine stopped" in finding.explanation


def test_one_failing_shape_does_not_end_the_run_of_the_other_rules() -> None:
    cache = InMemoryShapeCache()
    rules = [{**RULE, "id": "r-1"}, {**RULE, "id": "r-2"}]
    generator = _Generator({"r-1": FAILING, "r-2": _core()})
    report = run_validation_pipeline((PREFIXES + GOOD + LOW).encode(), rules, cache=cache, generator=generator)
    assert {f.ruleId: f.observed for f in report.findings} == {"r-1": None, "r-2": "2.3"}


# ── network access (S-10) and terms that are not evaluated (S-22) ────────────────────────────────────────────────────

@pytest.fixture
def endpoint() -> Iterator[tuple[str, list[str]]]:
    """A local HTTP server and the requests it received."""
    received: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received.append(f"{self.command} {self.path}")
            body = b'{"head": {"vars": ["this"]}, "results": {"bindings": []}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/sparql-results+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/sparql", received
    server.shutdown()
    server.server_close()


NETWORK_SHAPES = {
    "service in a target": lambda url: _sparql_target(f"SELECT ?this WHERE {{ SERVICE <{url}> {{ ?this ?p ?o }} }}"),
    "silent service in lower case": lambda url: _sparql_target(
        f"SELECT ?this WHERE {{ ?this a <http://ex.org/Room> . service silent <{url}> {{ ?this ?p ?o }} }}"),
    "service in a constraint": lambda url: _sparql(f"$this ex:height ?value . SERVICE <{url}> {{ ?s ?p ?o }}"),
    "service in NOT EXISTS": lambda url: _sparql(
        f"$this ex:height ?value . FILTER NOT EXISTS {{ SERVICE <{url}> {{ ?s ?p ?o }} }}"),
    "from": lambda url: _sparql_target(f"SELECT ?this FROM <{url}> WHERE {{ ?this ?p ?o }}"),
    "from named": lambda url: _sparql_target(f"SELECT ?this FROM NAMED <{url}> WHERE {{ GRAPH ?g {{ ?this ?p ?o }} }}"),
}


@pytest.mark.parametrize("case", NETWORK_SHAPES)
def test_a_shape_with_network_access_is_refused_without_a_request(case: str, endpoint: tuple[str, list[str]]) -> None:
    url, received = endpoint
    shape = NETWORK_SHAPES[case](url)
    gate = run_technical_gate(_graph(GOOD), shape)
    assert not gate.passed and gate.errors[0].startswith("Refused construct:")
    (finding,) = _run(GOOD, shape)  # a shape from the cache does not go through the gate again
    assert finding.status == "needs_data" and _reasons(finding) == ["refused_shape"]
    assert received == []


def test_a_query_hidden_in_a_namespace_declaration_sends_no_request(endpoint: tuple[str, list[str]]) -> None:
    """pySHACL writes `sh:namespace` into the query unescaped, so the text the shape shows is not the text that runs."""
    url, received = endpoint
    namespace = f"http://x> SELECT ?this WHERE {{ SERVICE <{url}> {{ ?this ?p ?o }} BIND('''"
    shape = (f'{PREFIXES}ex:S a sh:NodeShape ; sh:property [ sh:path ex:height ; sh:minInclusive 2.4 ] ; '
             f'sh:target [ a sh:SPARQLTarget ; sh:prefixes [ sh:declare [ sh:prefix "p" ; sh:namespace "{namespace}" ] ] ; '
             "sh:select \"\"\"SELECT ?this WHERE { ?this a ?c } # ''' AS ?z) }\"\"\" ] .")
    assert refused_constructs(Graph().parse(data=shape, format="turtle")) == []  # the query alone looks harmless
    assert not run_technical_gate(_graph(GOOD), shape).passed
    assert _run(GOOD, shape)[0].status == "needs_data"
    assert received == []


def test_the_word_service_in_a_comment_or_string_is_no_network_access() -> None:
    shape = _sparql("$this ex:height ?value . # SERVICE <http://ex.org/x> { }\n FILTER(?value < 2.4 && 'FROM' != 'SERVICE')")
    assert refused_constructs(Graph().parse(data=shape, format="turtle")) == []
    assert _run(GOOD, shape)[0].status == "pass"


@pytest.mark.parametrize(("extra", "term"), [
    ('sh:js [ sh:jsFunctionName "check" ] ;', "sh:js"),
    ("sh:rule [ a sh:TripleRule ; sh:subject sh:this ; sh:predicate ex:height ; sh:object 3.0 ] ;", "sh:rule"),
    ("sh:minInclusiv 9 ;", "sh:minInclusiv"),
])
def test_terms_that_would_be_ignored_or_change_the_data_are_refused(extra: str, term: str) -> None:
    (finding,) = _run(GOOD, _core(extra=extra))
    assert finding.status == "needs_data" and term in finding.explanation


# ── the Digital Twin Explorer (S-24) ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("verified", "twin", "expected"), [
    (True, GOOD, {"a": "pass"}),
    (False, GOOD, {"a": "needs_data"}),
    (True, GOOD + NO_VALUE, {"a": "pass", "b": "needs_data"}),
    (True, GOOD + LOW + " ex:c a ex:Room .", {"a": "pass", "b": "fail", "c": "needs_data"}),
    (False, GOOD + LOW, {"a": "needs_data", "b": "needs_data"}),
])
def test_the_explorer_shows_an_object_as_compliant_only_when_the_run_confirmed_it(
    verified: bool, twin: str, expected: dict[str, str]
) -> None:
    findings = [f.model_dump(by_alias=True) for f in _run(twin, _core(), verified=verified)]
    snapshot = build_twin_explorer_snapshot(_graph(twin), {"findings": findings})
    assert {e["shortId"]: e["status"] for e in snapshot["entities"] if e["ruleChecks"]} == expected
    assert {e["shortId"] for e in snapshot["entities"] if e["unverifiedViolation"]} == ({"b"} if LOW in twin and not verified else set())
    (rule,) = snapshot["checkedRules"]
    assert (rule["passCount"], rule["failCount"], rule["openCount"]) == tuple(
        list(expected.values()).count(s) for s in ("pass", "fail", "needs_data"))


# ── target queries that fail ─────────────────────────────────────────────────────────────────────────────────────────

ROOMS = "SELECT ?this WHERE { ?this a <http://ex.org/Room> }"
BROKEN_TARGETS = {
    "unknown prefix": "SELECT ?this WHERE { ?this a nowhere:Room }",
    "without this": "SELECT ?room WHERE { ?room a <http://ex.org/Room> }",
}


@pytest.mark.parametrize("verified", [True, False])
@pytest.mark.parametrize("case", BROKEN_TARGETS)
def test_a_failed_target_query_is_named_and_not_taken_for_no_targets(case: str, verified: bool) -> None:
    shape = _sparql_target(BROKEN_TARGETS[case])
    (finding,) = _run(GOOD, shape, verified=verified)
    assert finding.status == "needs_data" and _reasons(finding) == ["target_query_failed"]
    assert "target query" in finding.explanation and "matched 0" not in finding.explanation
    gate = run_technical_gate(_graph(GOOD), shape)
    (error,) = [e for e in gate.errors if e.startswith("Gate 3")]
    assert not gate.passed and "Target query failed" in error


def test_one_failed_target_query_leaves_the_whole_rule_open() -> None:
    """The class target alone would have found a conforming object, and the rule would have passed on part of its objects."""
    shape = _sparql_target(BROKEN_TARGETS["unknown prefix"]).replace("a sh:NodeShape ;", "a sh:NodeShape ; sh:targetClass ex:Room ;", 1)
    (finding,) = _run(GOOD, shape)
    assert finding.status == "needs_data" and _reasons(finding) == ["target_query_failed"]


def test_a_target_query_with_declared_prefixes_works() -> None:
    declared = ('ex:P a <http://www.w3.org/2002/07/owl#Ontology> ; '
                'sh:declare [ sh:prefix "room" ; sh:namespace "http://ex.org/"^^xsd:anyURI ] .')
    shape = _sparql_target("SELECT ?this WHERE { ?this a room:Room }").replace("a sh:SPARQLTarget ;", "a sh:SPARQLTarget ; sh:prefixes ex:P ;", 1)
    assert [f.status for f in _run(GOOD, f"{shape} {declared}")] == ["pass"]
    assert [f.status for f in _run(GOOD + LOW, _sparql_target(ROOMS))] == ["fail"]


# ── cached shapes that cannot be used ────────────────────────────────────────────────────────────────────────────────

UNUSABLE = {
    "not Turtle": ("this is no Turtle", "refused_shape"),
    "network access": (_sparql("SERVICE <http://127.0.0.1:9/> { $this ex:height ?value }"), "refused_shape"),
    "not executable": (FAILING, "execution_failed"),
    "target query": (_sparql_target(BROKEN_TARGETS["unknown prefix"]), "target_query_failed"),
}


def _cached(turtle: str, **fields: Any) -> InMemoryShapeCache:
    """A cache with one shape for RULE, as an earlier run stored it."""
    cache = InMemoryShapeCache()
    run_validation_pipeline((PREFIXES + GOOD).encode(), [RULE], cache=cache, generator=_Generator({"r-1": _core()}))
    (stored,) = cache._shapes.values()
    cache.store(stored.model_copy(update={"shaclTurtle": turtle, **fields}))
    return cache


@pytest.mark.parametrize("review", [{}, {"reviewStatus": "approved", "reviewer": "A. Person", "notes": "Read by hand."}])
@pytest.mark.parametrize("case", UNUSABLE)
def test_an_unusable_cached_shape_is_discarded_and_replaced(case: str, review: dict[str, str]) -> None:
    turtle, _ = UNUSABLE[case]
    cache, generator = _cached(turtle, **review), _Generator({"r-1": _core()})
    ((old_id, _),) = cache._shapes.items()

    def run() -> Any:
        return run_validation_pipeline((PREFIXES + GOOD + LOW).encode(), [RULE], cache=cache, generator=generator)

    first, second = run(), run()
    for report in (first, second):  # the new shape is used, and used again
        (finding,) = report.findings
        assert finding.observed == "2.3" and finding.provenance.shapeId != old_id
    assert generator.calls == 1
    assert (first.summary.cacheHits, first.summary.llmGenerated, second.summary.cacheHits) == (0, 1, 1)
    old = cache._shapes[old_id]
    assert old.reviewStatus == "rejected" and old.reviewer == review.get("reviewer") and not old.verified
    assert old.notes is not None and old.notes.startswith("Discarded automatically: ") and ("Read by hand." in old.notes) == bool(review)


@pytest.mark.parametrize("case", UNUSABLE)
def test_an_unusable_cached_shape_without_replacement_is_not_run_again(case: str) -> None:
    turtle, _ = UNUSABLE[case]
    cache = _cached(turtle)
    first, second = (run_validation_pipeline((PREFIXES + GOOD).encode(), [RULE], cache=cache).findings for _ in range(2))
    assert first[0].status == second[0].status == "needs_data"
    assert first[0].explanation.startswith("A cached SHACL shape was discarded: ")
    assert "discarded" not in second[0].explanation  # nothing is left to discard


def test_a_new_shape_that_fails_in_the_run_is_not_kept_for_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = InMemoryShapeCache()

    class Unchecked(_Generator):
        def generate(self, bundle: Any, data_graph: Graph, *, max_retries: int = 2) -> GeneratedShapeResult:
            result = super().generate(bundle, data_graph)  # as if the gate had missed the defect
            return result.model_copy(update={"success": True, "gateResult": run_technical_gate(data_graph, _core())})

    generator = Unchecked({"r-1": FAILING})
    for calls in (1, 2):
        report = run_validation_pipeline((PREFIXES + GOOD).encode(), [RULE], cache=cache, generator=generator)
        assert _reasons(report.findings[0]) == ["execution_failed"] and generator.calls == calls
        assert {s.reviewStatus for s in cache._shapes.values()} == {"rejected"}


def test_a_cache_that_keeps_returning_a_rejected_shape_does_not_hold_the_run() -> None:
    cache = _cached(FAILING)
    cache.set_review_status = lambda shape_id, *_, **__: cache._shapes[shape_id]  # type: ignore[method-assign]
    report = run_validation_pipeline((PREFIXES + GOOD).encode(), [RULE], cache=cache)
    assert [f.status for f in report.findings] == ["needs_data"]


def test_missing_data_is_no_reason_to_discard_a_shape() -> None:
    cache = _cached(_core(), reviewStatus="approved", reviewer="A. Person")
    for twin in (GOOD + NO_VALUE, GOOD + LOW):
        run_validation_pipeline((PREFIXES + twin).encode(), [RULE], cache=cache)
    assert [s.reviewStatus for s in cache._shapes.values()] == ["approved"]
