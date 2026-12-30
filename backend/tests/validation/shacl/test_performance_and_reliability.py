"""Processes, time limits, cancellation, parallel rules, model requests and the stored shapes of the SHACL validation.

No test calls a model. All twins and rules are invented."""

from __future__ import annotations

import json
import os
import threading
import time
from contextvars import copy_context
from types import SimpleNamespace
from typing import Any

import pytest
from rdflib import Graph
from rdflib.plugins.sparql.parser import parseQuery

from odos.llm.bedrock import BedrockQuotaError, BedrockThrottledError
from odos.validation import run_validation_pipeline
from odos.validation.shacl import isolated, model_requests, pipeline, shape_run
from odos.validation.shacl.cancellation import RunStopped, check_stopped, stop_when
from odos.validation.shacl.isolated import Overloaded, close_idle_workers, run_isolated
from odos.validation.shacl.model_requests import AnswerMemory, ModelRequests
from odos.validation.shacl.models import CachedShape, GeneratedShapeResult, ShapeEvidence, TechnicalGateResult
from odos.validation.shacl.pipeline import ValidationCancelled
from odos.validation.shacl.shape_cache import FallbackShapeCache, InMemoryShapeCache, PostgresShapeCache, ensure_shape_cache
from odos.validation.shacl.sparql_semantics import prepare_query

PREFIXES = """@prefix ex: <http://example.org/> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
"""
TWIN = (PREFIXES + "ex:t a ex:Tank ; ex:h 3.0 . ex:u a ex:Tank ; ex:h 2.0 .").encode()
ENDLESS = "$this ex:h ?h . " + " ".join(f"?a{i} ?p{i} ?o{i} ." for i in range(14)) + " FILTER(?o1 = ?o2 && ?o3 = 5)"


def shape(where: str = "$this ex:h ?h FILTER(?h < 2.4)") -> str:
    return PREFIXES + f'''ex:S a sh:NodeShape ; sh:targetClass ex:Tank ;
        sh:sparql [ sh:message "too low" ; sh:select """PREFIX ex: <http://example.org/> SELECT $this WHERE {{ {where} }}""" ] .'''


def rule(name: str, value: float = 2.4) -> dict[str, Any]:
    return {"schemaVersion": "2.0", "id": name, "classification": {"type": "obligation", "summary": f"Tanks are at least {value} m high."},
            "requirements": [{"kind": "numeric", "fact": "height", "operator": ">=", "value": value, "unit": "m"}]}


class Generator:
    """Answers with a shape, after `wait` seconds for the rules named there. An exception is raised."""

    version = "test"

    def __init__(self, wait: dict[str, float] | None = None, errors: dict[str, Exception] | None = None) -> None:
        self.wait, self.errors, self.asked = wait or {}, errors or {}, []
        self.active = self.most_active = 0
        self._lock = threading.Lock()

    def generate(self, bundle: Any, _twin: Graph) -> GeneratedShapeResult:
        name = bundle.triagedRule.ruleId
        with self._lock:
            self.asked.append(name)
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            time.sleep(self.wait.get(name, 0))
            if name in self.errors:
                raise self.errors[name]
        finally:
            with self._lock:
                self.active -= 1
        return GeneratedShapeResult(success=True, checkable=True, shaclTurtle=shape(), gateResult=TechnicalGateResult(passed=True, syntaxValid=True, metaShaclValid=True, targetCount=2))


# ── processes ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _pid(_payload: Any) -> int:
    return os.getpid()


def _spin(_payload: Any) -> None:
    while True:
        pass


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _die(_payload: Any) -> None:
    os._exit(3)


def _print(text: str) -> str:
    print(text, flush=True)
    return text


@pytest.fixture(autouse=True)
def _workers(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The processes find the functions of this file."""
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([os.path.dirname(__file__), os.environ.get("PYTHONPATH", "")]))
    close_idle_workers()
    yield
    close_idle_workers()


def test_a_process_is_used_again_and_ended_after_the_run() -> None:
    first = run_isolated(_pid, None, 20)
    assert first != os.getpid() and run_isolated(_pid, None, 20) == first
    close_idle_workers()
    assert run_isolated(_pid, None, 20) != first


def test_a_function_that_uses_up_its_processor_time_is_stopped_and_the_next_one_works() -> None:
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        run_isolated(_spin, None, 0.5)
    assert time.monotonic() - started < 10
    assert run_isolated(_pid, None, 20)


def test_waiting_is_no_use_of_processor_time_but_has_an_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy machine says nothing about a shape, so it is not reported as a shape that is too slow."""
    run_isolated(_sleep, 0.6, 0.3)
    monkeypatch.setattr(isolated, "_PATIENCE", -20)  # the end of the patience is already reached
    with pytest.raises(Overloaded):
        run_isolated(_sleep, 5, 0.3)


def test_a_process_that_dies_or_prints_does_not_spoil_the_next_answer() -> None:
    with pytest.raises(RuntimeError, match="code 3"):
        run_isolated(_die, None, 20)
    assert run_isolated(_print, "not an answer", 20) == "not an answer"
    assert run_isolated(_print, "again", 20) == "again"


def test_a_cancelled_run_does_not_wait_for_a_process() -> None:
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    with stop_when(stop.is_set), pytest.raises(RunStopped):
        run_isolated(_sleep, 30, 60)
    assert time.monotonic() - started < 5
    check_stopped()  # outside of the run nothing is stopped


def test_a_stored_shape_that_never_ends_costs_its_rule_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate saw it on another twin of the same structure. It used to run in the process of the server, without an end."""
    monkeypatch.setattr(shape_run, "TIME_LIMIT_S", 1.0)
    cache, generator = InMemoryShapeCache(), Generator()
    run_validation_pipeline(TWIN, [rule("r-1"), rule("r-2", 2.5)], cache=cache, generator=generator)
    slow = next(s for s in cache._shapes.values() if s.ruleId == "r-1")
    cache._shapes[slow.shapeId] = slow.model_copy(update={"shaclTurtle": shape(ENDLESS)})
    report = run_validation_pipeline(TWIN, [rule("r-1"), rule("r-2", 2.5)], cache=cache, generator=generator)
    stopped = [f for f in report.findings if f.ruleId == "r-1"]
    assert [f.status for f in stopped] == ["needs_data"] and "needed more than 1 s" in stopped[0].explanation
    assert any(f.provenance and f.provenance.unverifiedViolation for f in report.findings if f.ruleId == "r-2")
    assert report.summary.passed == 0 and generator.asked == ["r-1", "r-2"]
    assert cache._shapes[slow.shapeId].reviewStatus == "pending_review"  # too slow for this twin, not wrong


# ── parsed queries ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_prepared_query_can_be_changed_without_changing_the_next_one() -> None:
    text = "PREFIX ex: <http://example.org/> SELECT ?s WHERE { ?s ex:h ?h FILTER(?h < 2.4 || NOT EXISTS { ?s ex:x ?h }) }"
    first = prepare_query(text, {})
    unchanged = repr(prepare_query(text, {}).algebra)
    first.algebra["p"] = None
    assert repr(prepare_query(text, {}).algebra) == unchanged != repr(first.algebra)
    assert parseQuery(text)  # the parser itself still works beside it


def test_queries_are_parsed_correctly_by_several_threads() -> None:
    texts = [f"PREFIX ex: <http://example.org/> SELECT ?s WHERE {{ ?s ex:p{i} ?h FILTER(?h < {i}) }}" for i in range(40)]
    results: dict[int, str] = {}
    threads = [threading.Thread(target=lambda n=n: results.__setitem__(n, repr(prepare_query(texts[n], {}).algebra))) for n in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(f"example.org/p{n}'" in results[n] for n in range(40))


# ── several rules at the same time ───────────────────────────────────────────────────────────────────────────────────

def test_rules_are_checked_side_by_side_and_reported_in_their_order() -> None:
    rules = [rule(f"r-{i}", 2 + i / 10) for i in range(4)]
    said: list[str] = []
    generator = Generator(wait={"r-0": 0.8, "r-1": 0.5, "r-2": 0.5, "r-3": 0.5})
    parallel = run_validation_pipeline(TWIN, rules, generator=generator, workers=4, on_progress=said.append)
    assert generator.most_active > 1
    one_by_one = Generator()
    assert [f.id for f in run_validation_pipeline(TWIN, rules, generator=one_by_one).findings] == [f.id for f in parallel.findings]
    assert one_by_one.most_active == 1 and one_by_one.asked == ["r-0", "r-1", "r-2", "r-3"]
    assert said[-1] == "4 of 4 rules checked"


def test_an_unexpected_error_concerns_its_rule_only() -> None:
    generator = Generator(errors={"r-1": KeyError("oops")})
    cache = InMemoryShapeCache()
    report = run_validation_pipeline(TWIN, [rule("r-0"), rule("r-1", 2.5), rule("r-2", 2.6)], cache=cache, generator=generator, workers=2)
    assert {f.ruleId for f in report.findings} == {"r-0", "r-1", "r-2"}
    (broken,) = [f for f in report.findings if f.ruleId == "r-1"]
    assert broken.status == "needs_data" and "KeyError" in broken.explanation and "oops" not in broken.explanation
    assert {s.ruleId for s in cache._shapes.values()} == {"r-0", "r-2"} and not cache._refusals


def test_a_rule_that_occurs_twice_is_written_once() -> None:
    generator = Generator(wait={"r-1": 0.3})
    report = run_validation_pipeline(TWIN, [rule("r-1"), rule("r-1")], generator=generator, workers=2)
    assert generator.asked == ["r-1"] and report.summary.totalRules == 2 and report.summary.cacheHits == 1


def test_a_cancelled_run_ends_at_once_and_starts_no_further_rule() -> None:
    generator = Generator(wait={f"r-{i}": 4 for i in range(6)})
    started = time.monotonic()
    with pytest.raises(ValidationCancelled):
        run_validation_pipeline(TWIN, [rule(f"r-{i}", 2 + i / 10) for i in range(6)], generator=generator, workers=2,
                                should_cancel=lambda: time.monotonic() - started > 0.6)
    assert time.monotonic() - started < 3 and len(generator.asked) == 2


# ── model requests ───────────────────────────────────────────────────────────────────────────────────────────────────

LONG = "catalogue " * 1000


class Model:
    def __init__(self, *answers: Any, seconds: float = 0) -> None:
        self.config, self.answers, self.seconds = SimpleNamespace(model_id="m"), list(answers), seconds
        self.log: list[tuple[str, str]] = []

    def converse(self, system: str, user: str, **_options: Any) -> Any:
        self.log.append(("start", user))
        time.sleep(self.seconds)
        answer = self.answers.pop(0) if self.answers else user.upper()
        self.log.append(("end", user))
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer, input_tokens=10, output_tokens=1)


def ask_together(requests: ModelRequests, *questions: str) -> list[Any]:
    answers: list[Any] = [None] * len(questions)

    def ask(n: int) -> None:
        try:
            answers[n] = requests.converse(LONG, questions[n], cache_until=len(LONG)).text
        except Exception as exc:
            answers[n] = exc

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(len(questions))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return answers


@pytest.mark.parametrize("first", ["A", BedrockThrottledError("busy")])
def test_the_first_request_with_a_shared_prompt_goes_alone(first: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """It writes the prompt cache, the others read it."""
    monkeypatch.setattr(model_requests, "_WAITS_S", ())
    model = Model(first, seconds=0.2)
    ask_together(ModelRequests(model), "a", "b", "c")
    events = [kind for kind, _ in model.log]
    assert events[:2] == ["start", "end"] and events[2:4] == ["start", "start"]


def test_no_request_follows_a_used_up_quota() -> None:
    model = Model(BedrockQuotaError("tokens per day"))
    answers = ask_together(ModelRequests(model), "a", "b", "c")
    assert len(model.log) == 2 and all(isinstance(a, BedrockQuotaError) for a in answers)


def test_a_refused_request_is_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_requests, "_WAITS_S", (0.0, 0.0))
    busy = BedrockThrottledError("busy")
    assert ModelRequests(Model(busy, busy, "yes")).converse("s", "q").text == "yes"
    with pytest.raises(BedrockThrottledError):
        ModelRequests(Model(busy, busy, busy)).converse("s", "q")


def test_an_answer_is_paid_once_unless_new_shapes_are_wanted() -> None:
    model, answers = Model("one", "two"), AnswerMemory()
    first = ModelRequests(model, answers).converse("s", "q", temperature=0)
    again = ModelRequests(model, answers).converse("s", "q", temperature=0)
    assert (first.text, again.text, again.input_tokens) == ("one", "one", 0)
    assert ModelRequests(model, answers, reuse=False).converse("s", "q", temperature=0).text == "two"
    assert ModelRequests(model, answers).converse("s", "q", temperature=0).text == "two"  # the newest answer
    assert ModelRequests(model, answers).converse("s", "q", temperature=1).text == "Q"  # another request


def test_a_completed_run_asks_again_for_what_it_could_not_settle_and_an_interrupted_rule_goes_on() -> None:
    """A rule without a usable shape gets a new chance in every run. One that lost its connection does not pay for its first answers again."""
    model, answers = Model("a1", "b1", OSError("no connection"), "a2", "b2"), AnswerMemory()

    def rule_asks(*questions: str) -> list[str]:
        requests = ModelRequests(model, answers)
        return copy_context().run(lambda: [requests.converse("s", q).text for q in questions])

    assert rule_asks("a") == ["a1"]
    with pytest.raises(OSError):
        rule_asks("b", "c")
    assert rule_asks("a") == ["a1"]  # the run was stopped here: nothing is settled yet
    answers.run_completed()
    assert rule_asks("b", "a") == ["b1", "a2"]
    answers.run_completed()
    assert rule_asks("b") == ["b2"]


def test_answers_are_forgotten() -> None:
    memory = AnswerMemory(max_answers=2)
    for key in "abc":
        memory.put(key, key)
    assert [memory.get(k) for k in "abc"] == [None, "b", "c"]
    old = AnswerMemory(max_age_s=0)
    old.put("a", "a")
    assert old.get("a") is None


def test_a_stopped_run_asks_nothing() -> None:
    model = Model()
    with stop_when(lambda: True), pytest.raises(RunStopped):
        ModelRequests(model).converse("s", "q")
    assert not model.log


# ── stored shapes ────────────────────────────────────────────────────────────────────────────────────────────────────

def cached(**more: Any) -> CachedShape:
    return CachedShape(**{"shapeId": "", "ruleId": "r-1", "ruleSha256": "a" * 64, "requiredPaths": ["ex:Tank|ex:h"], "patternHash": "p", "shaclTurtle": shape(),
                          "reviewStatus": "pending_review", **more})


class Unreachable:
    def __getattr__(self, _name: str) -> Any:
        def fail(*_args: Any, **_options: Any) -> Any:
            raise OSError("connection refused")
        return fail


def test_a_run_goes_on_without_the_database() -> None:
    cache, generator = FallbackShapeCache(Unreachable()), Generator()
    first = run_validation_pipeline(TWIN, [rule("r-1")], cache=cache, generator=generator)
    second = run_validation_pipeline(TWIN, [rule("r-1")], cache=cache, generator=generator)
    assert generator.asked == ["r-1"] and second.summary.cacheHits == 1
    assert [f.status for f in first.findings] == [f.status for f in second.findings]
    cache.store_refusal("r-2", "b" * 64, "p", "not recorded")
    assert cache.find_refusal("b" * 64, "p") == "not recorded"


def test_the_shape_cache_of_the_memory_can_be_used_by_several_threads() -> None:
    cache, errors = InMemoryShapeCache(), []

    def work(n: int) -> None:
        try:
            for i in range(200):
                cache.store(cached(ruleSha256=f"{n:02}{i:062}"))
                cache.find_by_rule("a" * 64)
        except RuntimeError as exc:  # "dictionary changed size during iteration"
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(cache._shapes) == 800


@pytest.fixture
def shapes(db: str) -> Any:
    from odos.database import connect

    with connect() as conn:
        conn.execute("DROP TABLE IF EXISTS shape_cache")
    ensure_shape_cache()
    ensure_shape_cache()  # at every start of the server
    yield connect
    with connect() as conn:
        conn.execute("TRUNCATE shape_cache")


def test_shapes_and_refusals_outlive_the_server(shapes: Any) -> None:
    generator = Generator()
    first = run_validation_pipeline(TWIN, [rule("r-1"), rule("r-2", 2.5)], cache=FallbackShapeCache(PostgresShapeCache()), generator=generator, workers=2)
    second = run_validation_pipeline(TWIN, [rule("r-1"), rule("r-2", 2.5)], cache=FallbackShapeCache(PostgresShapeCache()), generator=generator, workers=2)
    assert sorted(generator.asked) == ["r-1", "r-2"] and second.summary.cacheHits == 2
    assert [(f.id, f.status, f.explanation) for f in first.findings] == [(f.id, f.status, f.explanation) for f in second.findings]
    evidence = ShapeEvidence(checked=True, reasons=["r"])
    stored = PostgresShapeCache().store(cached(evidence=evidence))
    PostgresShapeCache().store_refusal("r-3", "c" * 64, "p", "not recorded")
    assert PostgresShapeCache().find("a" * 64, "p")[0].evidence == evidence and PostgresShapeCache().find_refusal("c" * 64, "p") == "not recorded"
    with shapes() as conn:  # written by a version with other fields
        conn.execute("UPDATE shape_cache SET evidence = %s WHERE shape_id = %s", (json.dumps({"checked": {"no": "boolean"}}), stored.shapeId))
    assert PostgresShapeCache().find("a" * 64, "p")[0].evidence is None


def test_the_table_of_an_existing_database_is_the_one_of_the_schema_files(shapes: Any) -> None:
    from pathlib import Path

    query = ("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_name = 'shape_cache' ORDER BY 1",
             "SELECT indexdef FROM pg_indexes WHERE tablename = 'shape_cache' ORDER BY 1")
    with shapes() as conn:
        made = [conn.execute(q).fetchall() for q in query]
        conn.execute("DROP TABLE shape_cache")
        for name in ("004_shape_cache.sql", "006_shape_evidence.sql"):
            conn.execute((Path(__file__).parents[3] / "db" / name).read_text(encoding="utf-8"))
        assert [conn.execute(q).fetchall() for q in query] == made


def test_the_pipeline_ends_its_processes() -> None:
    run_validation_pipeline(TWIN, [rule("r-1")], generator=Generator())
    assert not isolated._idle and pipeline.close_idle_workers is close_idle_workers
