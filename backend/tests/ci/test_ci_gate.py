"""The verdict of the `CI gate` job (.github/scripts/ci_gate.py): what may be skipped, and what can never be green."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / ".github" / "scripts" / "ci_gate.py"
if not SCRIPT.is_file():
    pytest.skip("the CI scripts are not part of this copy of the backend", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("ci_gate", SCRIPT)
gate = importlib.util.module_from_spec(_spec)
sys.modules["ci_gate"] = gate
_spec.loader.exec_module(gate)


def needs(deliverables_only="false", **results) -> dict:
    """`toJSON(needs)`: every job succeeded unless a result says otherwise."""
    jobs = {job: {"result": "success", "outputs": {}} for job in gate.ALL_JOBS}
    jobs["changes"]["outputs"] = {} if deliverables_only is None else {"deliverables_only": deliverables_only}
    for job, result in results.items():
        jobs[job.replace("_", "-")]["result"] = result
    return jobs


def skipped_application(**results) -> dict:
    """A run that changes nothing but Deliverables/: the application jobs are skipped."""
    return needs("true", **({job: "skipped" for job in gate.APPLICATION_JOBS} | {k.replace("-", "_"): v for k, v in results.items()}))


# ── passing ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_complete_green_run_passes():
    assert gate.verdict(needs()) == []


def test_a_deliverables_only_run_passes_with_the_application_jobs_skipped():
    assert gate.verdict(skipped_application()) == []


def test_a_deliverables_only_run_passes_when_the_application_jobs_ran_anyway():
    assert gate.verdict(needs("true")) == []


def test_a_finding_of_the_informational_dependency_check_does_not_fail_the_gate():
    assert gate.verdict(needs(dependency_security="failure")) == []
    assert gate.verdict(skipped_application(dependency_security="failure")) == []


# ── failing ───────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("job", [j for j in gate.ALL_JOBS if j not in gate.INFORMATIONAL_JOBS])
@pytest.mark.parametrize("result", ["failure", "cancelled"])
def test_a_failed_or_cancelled_job_fails_the_gate(job, result):
    assert gate.verdict(needs(**{job: result})), job
    assert gate.verdict(skipped_application(**{job: result})), job  # also in a run that was allowed to skip the application


@pytest.mark.parametrize("job", gate.APPLICATION_JOBS)
def test_an_application_job_cannot_silently_disappear_from_a_run_that_changes_code(job):
    problems = gate.verdict(needs(**{job: "skipped"}))
    assert problems and "must check the application" in problems[0]


@pytest.mark.parametrize("job", ["secret-scan", "sbom-validate", "dependency-security"])
def test_the_checks_that_always_run_cannot_be_skipped_even_for_deliverables(job):
    assert gate.verdict(skipped_application(**{job.replace("-", "_"): "skipped"}))


def test_a_cancelled_dependency_check_fails_the_gate():
    assert gate.verdict(needs(dependency_security="cancelled"))
    assert gate.verdict(needs(dependency_security="skipped"))


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_a_failed_change_detection_never_gives_a_green_result(result):
    """Even with the application jobs green, and even with a `true` left in its output."""
    assert gate.verdict(needs("true", changes=result))
    assert gate.verdict(skipped_application(changes=result))
    assert gate.verdict(needs(None, changes=result))


@pytest.mark.parametrize("answer", [None, "", "True", "yes", "1", "maybe"])
def test_an_unreadable_answer_of_change_detection_fails_the_gate(answer):
    assert gate.verdict(needs(answer))
    assert gate.verdict(skipped_application() | {"changes": {"result": "success", "outputs": {"deliverables_only": answer}}})


def test_skipped_application_jobs_need_the_explicit_true():
    jobs = skipped_application()
    jobs["changes"]["outputs"] = {"deliverables_only": "false"}
    assert gate.verdict(jobs)


@pytest.mark.parametrize("job", gate.ALL_JOBS)
def test_a_job_missing_from_the_needs_of_the_gate_fails_it(job):
    jobs = needs()
    del jobs[job]
    assert gate.verdict(jobs) == [f"{job}: missing from the gate's needs"]


def test_a_new_job_must_be_classified():
    jobs = needs() | {"deploy": {"result": "success", "outputs": {}}}
    assert gate.verdict(jobs) == ["deploy: not classified in .github/scripts/ci_gate.py"]


@pytest.mark.parametrize("value", [None, [], "success", 3])
def test_unusable_input_fails(value):
    assert gate.verdict(value)


# ── as the job runs it ────────────────────────────────────────────────────────────────────────────────────────────────


def run(payload: str | None):
    env = {k: v for k, v in os.environ.items() if k != "NEEDS"} | ({} if payload is None else {"NEEDS": payload})
    return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)


def test_the_script_exits_zero_for_a_green_deliverables_run_and_one_otherwise():
    green = run(json.dumps(skipped_application()))
    assert green.returncode == 0 and "intentionally skipped" in green.stdout
    red = run(json.dumps(needs(backend="failure")))
    assert red.returncode == 1 and "::error::backend: 'failure'" in red.stdout
    assert run("not json").returncode == 1 and run(None).returncode == 1 and run("").returncode == 1
