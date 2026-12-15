"""The CLI adapter and its build provenance: a missing, slow or misbehaving engine fails explicitly, a binary that does not
match its provenance never evaluates, and the golden request set is answered deterministically (real engine for the
last one)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import textwrap

from odos.validation.ruml.binding import load_twin
from odos.validation.ruml.convert import canonical_sha256
from odos.validation.ruml.engine import EngineRequest, ENV_BINARY, ENV_PROVENANCE, ENV_REQUIRE_PROVENANCE, ENV_TIMEOUT, parse_response, PROVENANCE_SCHEMA, RumlCliEngine
from odos.validation.ruml.errors import EngineProtocolError, EngineTimeout, EngineUnavailable, RumlError
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.report import EngineProvenance
import pytest

from .conftest import SPEC_RULES, TWIN_03
from .test_ruml_mapping import FTS_MAPPING
from .test_ruml_report import CannedEngine, RULE


@pytest.fixture(autouse=True)
def _fake_engines_have_no_build_provenance(monkeypatch):
    """These tests run fake engines; the build provenance settings of the environment (the backend-ruml image sets
    ODOS_RUML_REQUIRE_PROVENANCE=1) belong to the real engine and are tested in test_ruml_engine_provenance.py."""
    monkeypatch.delenv(ENV_REQUIRE_PROVENANCE, raising=False)
    monkeypatch.delenv(ENV_PROVENANCE, raising=False)


REQUESTS = [EngineRequest("c1", "00000000-0000-4000-8000-000000000001", {"$format": "RUML"}, {"x": 1}),
            EngineRequest("c2", "00000000-0000-4000-8000-000000000002", {"$format": "RUML"}, {})]


def result(case_id, statuses, mode="complete"):
    return {"$format": "RUML-Result", "evaluation": {"mode": mode, "caseId": case_id,
            "results": {p: {"status": s, "reason": f"{p} is {s}"} for p, s in statuses.items()}}}


def line(case_id, statuses=None, **override):
    statuses = statuses or {"1": "true", "1.1": "true", "1.2": "true"}
    data = {"caseId": case_id, "op": "evaluate", "valid": True, "issues": [], "status": statuses["1"],
            "result": result(case_id, statuses), "inputIssues": [], "error": None}
    data.update(override)
    return json.dumps(data)


def fake(tmp_path, body: str):
    """An executable that runs `body` with `requests` (parsed stdin lines) and `log` (a dict written to log.json)."""
    path = tmp_path / "fake-ruml-cli"
    path.write_text(f"#!{sys.executable}\n" + textwrap.dedent("""
        import json, sys, time
        requests = [json.loads(l) for l in sys.stdin.read().splitlines() if l.strip()]
        log = {"argv": sys.argv[1:], "requests": requests}
        json.dump(log, open(__file__ + ".log.json", "w"))
    """) + textwrap.dedent(body), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


ECHO = """
    for r in requests:
        s = {"1": "true", "1.1": "true", "1.2": "true"}
        print(json.dumps({"caseId": r["caseId"], "op": "evaluate", "valid": True, "issues": [], "status": "true",
              "result": {"$format": "RUML-Result", "evaluation": {"mode": r["mode"], "results": {p: {"status": v} for p, v in s.items()}}},
              "inputIssues": [], "error": None}))
"""


def test_requests_are_complete_mode_with_a_fixed_clock(tmp_path):
    exe = fake(tmp_path, ECHO)
    responses = RumlCliEngine(exe, clock="2026-12-10T12:00:00Z").evaluate(REQUESTS)
    log = json.loads((tmp_path / "fake-ruml-cli.log.json").read_text())
    assert log["argv"] == ["--clock", "2026-12-10T12:00:00Z"]
    assert [r["mode"] for r in log["requests"]] == ["complete", "complete"]
    assert [(r["caseId"], r["evaluationId"], r["inputs"]) for r in log["requests"]] == [
        (q.case_id, q.evaluation_id, q.inputs) for q in REQUESTS]
    assert [r.node_statuses for r in responses] == [{"1": "true", "1.1": "true", "1.2": "true"}] * 2
    assert len({r.raw_sha256 for r in responses}) == 2


def test_no_configured_binary_fails_explicitly(monkeypatch):
    monkeypatch.delenv(ENV_BINARY, raising=False)
    with pytest.raises(EngineUnavailable, match=ENV_BINARY):
        RumlCliEngine().evaluate(REQUESTS)


def test_the_binary_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_BINARY, str(fake(tmp_path, ECHO)))
    assert len(RumlCliEngine().evaluate(REQUESTS)) == 2


@pytest.mark.parametrize("kind", ["missing", "directory", "not_executable"])
def test_unusable_binaries_fail_explicitly(tmp_path, kind):
    path = tmp_path / "ruml-cli"
    if kind == "directory":
        path.mkdir()
    elif kind == "not_executable":
        path.write_text("#!/bin/sh\n")
        path.chmod(0o644)
    with pytest.raises(EngineUnavailable):
        RumlCliEngine(path).evaluate(REQUESTS)


def test_a_slow_engine_times_out(tmp_path):
    with pytest.raises(EngineTimeout):
        RumlCliEngine(fake(tmp_path, "time.sleep(10)"), timeout_s=0.5).evaluate(REQUESTS)


def test_timeout_configuration_is_validated(monkeypatch):
    monkeypatch.setenv(ENV_TIMEOUT, "soon")
    with pytest.raises(EngineUnavailable, match=ENV_TIMEOUT):
        RumlCliEngine("x")
    with pytest.raises(EngineUnavailable):
        RumlCliEngine("x", timeout_s=0)


@pytest.mark.parametrize(("body", "message"), [
    ("sys.stderr.write('boom'); sys.exit(3)", "exited with 3"),
    ("print('not json'); print('x')", "not JSON"),
    (f"print({line('c1')!r})", "1 lines for 2 requests"),
    (f"print({line('c2')!r}); print({line('c1')!r})", "does not match"),
    (f"print({line('c1', error='mode missing')!r}); print({line('c2')!r})", "reported an error"),
    (f"print({line('c1', status='maybe')!r}); print({line('c2')!r})", "status 'maybe'"),
    (f"print({line('c1', result=None)!r}); print({line('c2')!r})", "evaluation.results"),
    (f"print({line('c1', result=result('c1', {'1': 'true'}, mode='optimized'))!r}); print({line('c2')!r})", "mode 'optimized'"),
    (f"print({line('c1', status='false')!r}); print({line('c2')!r})", "root node status disagrees"),
    (f"print({line('c1', valid='yes')!r}); print({line('c2')!r})", "boolean `valid`"),
    ("sys.stdout.buffer.write(b'\\xff\\xfe\\n\\n')", "not UTF-8"),
])
def test_invalid_engine_output_is_a_protocol_error(tmp_path, body, message):
    with pytest.raises(EngineProtocolError, match=message):
        RumlCliEngine(fake(tmp_path, body)).evaluate(REQUESTS)


def test_node_status_values_are_checked():
    with pytest.raises(EngineProtocolError, match="node 1.1"):
        parse_response(line("c1", {"1": "true", "1.1": "yes", "1.2": "true"}), "c1")


def test_an_empty_batch_does_not_start_the_engine(monkeypatch):
    monkeypatch.delenv(ENV_BINARY, raising=False)
    assert RumlCliEngine().evaluate([]) == []


def test_describe_records_the_binary_hash(tmp_path):
    exe = fake(tmp_path, ECHO)
    info = RumlCliEngine(exe).describe()
    assert info["mode"] == "complete" and len(info["binarySha256"]) == 64 and os.path.samefile(info["binary"], exe)


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in (ENV_PROVENANCE, ENV_REQUIRE_PROVENANCE):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def binary(tmp_path):
    """An executable that records that it ran (it must not, when verification fails)."""
    path = tmp_path / "ruml-cli"
    path.write_text(f"#!/bin/sh\ntouch {tmp_path / 'RAN'}\nexit 3\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def provenance_for(path, **override) -> dict:
    data = {"schema": PROVENANCE_SCHEMA, "binary": path.name, "binarySha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "cli": {"name": "ruml-cli", "version": "0.0.1", "sourceSha256": "a" * 64, "cargoLockSha256": "b" * 64},
            "engine": {"crate": "ruml-parser", "version": "0.3.0", "checksum": "c" * 64},
            "toolchain": {"image": "rust:1.90-slim-bookworm", "imageDigest": "sha256:" + "d" * 64,
                          "rustc": "rustc 1.90.0 (1159e78c4 2025-09-14)", "cargo": "cargo 1.90.0", "target": "aarch64-unknown-linux-gnu"},
            "build": {"command": "cargo build --release --locked --offline"}, "compiledCrates": 65, "distribution": "not permitted"}
    data.update(override)
    return data


def write_provenance(binary, data) -> None:
    binary.with_name(binary.name + ".provenance.json").write_text(json.dumps(data))


REQUEST = EngineRequest("r@o", "00000000-0000-4000-8000-000000000000", {}, {})


def test_a_matching_provenance_is_verified_and_described(binary):
    write_provenance(binary, provenance_for(binary))
    prov = RumlCliEngine(binary).provenance()
    assert prov["status"] == "verified" and prov["binarySha256"] == hashlib.sha256(binary.read_bytes()).hexdigest()
    assert (prov["engineCrate"], prov["engineVersion"], prov["target"]) == ("ruml-parser", "0.3.0", "aarch64-unknown-linux-gnu")
    assert EngineProvenance(**prov).toolchainImageDigest == "sha256:" + "d" * 64
    assert RumlCliEngine(binary).describe()["provenance"] == prov


def test_a_binary_that_does_not_match_its_provenance_never_runs(binary, tmp_path):
    write_provenance(binary, provenance_for(binary, binarySha256="e" * 64))
    with pytest.raises(EngineUnavailable, match="not the engine the provenance describes"):
        RumlCliEngine(binary).evaluate([REQUEST])
    assert not (tmp_path / "RAN").exists()


def test_a_replaced_binary_is_detected_although_the_result_was_cached(binary, tmp_path):
    write_provenance(binary, provenance_for(binary))
    engine = RumlCliEngine(binary)
    assert engine.provenance()["status"] == "verified"
    binary.write_text(binary.read_text() + "# changed\n")
    os.utime(binary, ns=(binary.stat().st_atime_ns, binary.stat().st_mtime_ns + 1_000_000))
    with pytest.raises(EngineUnavailable, match="not the engine the provenance describes"):
        engine.evaluate([REQUEST])
    assert not (tmp_path / "RAN").exists()


@pytest.mark.parametrize(("data", "match"), [
    ("{not json", "not readable JSON"),
    (lambda b: provenance_for(b, schema="other/1"), "has schema"),
    (lambda b: {k: v for k, v in provenance_for(b).items() if k != "engine"}, "lacks"),
    (lambda b: provenance_for(b, cli={"version": "", "sourceSha256": "a", "cargoLockSha256": "b"}), "empty or non-text"),
])
def test_a_malformed_provenance_is_refused(binary, data, match):
    path = binary.with_name(binary.name + ".provenance.json")
    path.write_text(data if isinstance(data, str) else json.dumps(data(binary)))
    with pytest.raises(EngineUnavailable, match=match):
        RumlCliEngine(binary).provenance()


def test_without_provenance_results_are_unverified_unless_it_is_required(binary, monkeypatch, tmp_path):
    prov = RumlCliEngine(binary).provenance()
    assert prov == {"status": "unverified", "reason": "no build provenance file",
                    "binarySha256": hashlib.sha256(binary.read_bytes()).hexdigest()}
    with pytest.raises(EngineUnavailable, match="no build provenance"):
        RumlCliEngine(binary, require_provenance=True).provenance()
    monkeypatch.setenv(ENV_REQUIRE_PROVENANCE, "1")
    with pytest.raises(EngineUnavailable, match="no build provenance"):
        RumlCliEngine(binary).evaluate([REQUEST])
    assert not (tmp_path / "RAN").exists()


def test_the_provenance_path_can_be_given_explicitly(binary, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(json.dumps(provenance_for(binary)))
    monkeypatch.setenv(ENV_PROVENANCE, str(elsewhere))
    assert RumlCliEngine(binary).provenance()["status"] == "verified"


def test_records_carry_the_engine_build(spec_rules, twin03, binding, binary):
    """Records from an engine with build provenance carry it; engines without it (test doubles) leave it unset."""
    from odos.validation.ruml.convert import convert_rule

    conv = convert_rule(spec_rules, RULE)
    write_provenance(binary, provenance_for(binary))

    class ProvenancedEngine(CannedEngine):
        def provenance(self):
            return RumlCliEngine(binary).provenance()

    with_build = run_ruml_validation(spec_rules, RULE, twin03, binding, ProvenancedEngine(conv, {}), twin_name="t",
                                     rule_source_name="s")
    evaluated = [r for r in with_build.records if r.engineResponseSha256]
    assert evaluated and all(r.engine is not None and r.engine.status == "verified" for r in evaluated)
    without = run_ruml_validation(spec_rules, RULE, twin03, binding, CannedEngine(conv, {}), twin_name="t",
                                  rule_source_name="s")
    assert all(r.engine is None for r in without.records)


GOLDEN_SCHEMA = "odos-ruml-engine-golden/1"


def golden_run(engine) -> dict:  # noqa: F811
    ruleset = json.loads(SPEC_RULES.read_text(encoding="utf-8"))
    binding = compile_mapping(json.loads(FTS_MAPPING.read_text(encoding="utf-8")))
    twin = load_twin(TWIN_03)
    lines, outcomes = [], {}
    for rule_id in sorted(r["id"] for r in ruleset["rules"]):
        try:
            result = run_ruml_validation(ruleset, rule_id, twin, binding, engine, twin_name="golden", rule_source_name="spec")
        except (EngineUnavailable, EngineTimeout, EngineProtocolError):
            raise  # an engine that cannot answer fails the test; it is never part of the golden result
        except RumlError as exc:  # recorded (e.g. a rejected document), so a rule that starts or stops failing changes the digest
            outcomes[type(exc).__name__] = outcomes.get(type(exc).__name__, 0) + 1
            lines.append({"rule": rule_id, "error": type(exc).__name__})
            continue
        outcomes["evaluated" if result.requests else "not evaluated"] = outcomes.get("evaluated" if result.requests else "not evaluated", 0) + 1
        for req, resp in zip(result.requests, result.responses):
            lines.append({"rule": rule_id, "caseId": req.case_id,
                          "request": canonical_sha256({"id": req.evaluation_id, "ruml": req.document, "inputs": req.inputs}),
                          "response": resp.raw})
    blob = "\n".join(json.dumps(line, sort_keys=True, ensure_ascii=False) for line in lines).encode("utf-8")
    return {"rules": len(ruleset["rules"]), "requests": sum(1 for line in lines if "caseId" in line), "outcomes": outcomes,
            "requestsSha256": hashlib.sha256("\n".join(line.get("request", line["rule"]) for line in lines).encode()).hexdigest(),
            "responsesSha256": hashlib.sha256(blob).hexdigest()}


def test_the_engine_answers_the_golden_requests_deterministically(engine):  # noqa: F811
    first, second = golden_run(engine), golden_run(engine)
    assert first == second
    assert first["requests"] >= 20 and first["outcomes"].get("evaluated", 0) >= 5, first  # the set exercises the engine
    out = os.environ.get("ODOS_RUML_GOLDEN_OUT")
    if out:
        built = engine.provenance()
        Path(out).write_text(json.dumps({"schema": GOLDEN_SCHEMA, "target": built.get("target"), "binarySha256": built["binarySha256"],
                                         "provenance": built["status"], **first}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
