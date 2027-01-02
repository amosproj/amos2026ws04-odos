"""Structure of .github/workflows/ci.yml: the job graph that the change detection and the CI gate rely on."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
if not WORKFLOW.is_file():
    pytest.skip("the workflows are not part of this copy of the backend", allow_module_level=True)


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github" / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = load("ci_gate")
CI = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
JOBS = CI["jobs"]
SKIP_UNLESS_DELIVERABLES = "needs.changes.outputs.deliverables_only != 'true'"


def needs_of(job) -> list[str]:
    value = JOBS[job].get("needs", [])
    return [value] if isinstance(value, str) else list(value)


def test_the_gate_knows_every_job_of_the_workflow_and_no_other():
    assert set(JOBS) - {"ci-gate"} == set(gate.ALL_JOBS)
    assert set(needs_of("ci-gate")) == set(gate.ALL_JOBS)
    assert JOBS["ci-gate"]["name"] == "CI gate" and JOBS["ci-gate"]["if"].strip("${} ") == "always()"


def test_the_gate_runs_the_script_with_the_results_of_all_jobs():
    steps = JOBS["ci-gate"]["steps"]
    run = next(s for s in steps if "ci_gate.py" in s.get("run", ""))
    assert run["env"]["NEEDS"] == "${{ toJSON(needs) }}"
    assert not any("continue-on-error" in s for s in steps)


def test_the_workflow_is_filtered_per_job_never_per_path():
    triggers = CI[True] if True in CI else CI["on"]  # YAML 1.1 reads a bare `on` as true
    assert set(triggers) == {"push", "pull_request", "workflow_dispatch"}
    for event in ("push", "pull_request"):
        assert triggers[event] == {"branches": ["main", "develop"]}  # no `paths` or `paths-ignore`


@pytest.mark.parametrize("job", gate.APPLICATION_JOBS)
def test_every_application_job_waits_for_change_detection_and_is_skipped_only_for_a_proven_deliverables_run(job):
    condition = JOBS[job]["if"]
    assert "changes" in needs_of(job)
    assert "!cancelled()" in condition and SKIP_UNLESS_DELIVERABLES in condition
    assert "deliverables_only == " not in condition  # skipping is never decided by an equals-true test on a maybe-empty output


@pytest.mark.parametrize("job", ["secret-scan", "sbom-validate", "dependency-security", "changes"])
def test_the_checks_that_always_run_have_no_condition_and_do_not_wait_for_change_detection(job):
    assert "if" not in JOBS[job] and "changes" not in needs_of(job)


def test_the_smoke_test_still_follows_the_docker_build():
    assert {"changes", "docker-build"} <= set(needs_of("smoke-test"))
    assert "needs.docker-build.result == 'success'" in JOBS["smoke-test"]["if"]


@pytest.mark.parametrize("docker, pipx, code, warned", [
    ("echo pip==1.0", "exit 0", 0, False),
    ("echo pip==1.0", "exit 1", 0, True),  # a finding is reported and does not block
    ("exit 1", "exit 0", 1, False),  # without the packages of the image there is nothing to call clean
], ids=["clean", "finding", "unreadable image"])
def test_the_smoke_test_audits_the_packages_installed_in_the_backend_image(tmp_path, docker, pipx, code, warned):
    step = next(step for step in JOBS["smoke-test"]["steps"] if "pip-audit" in step.get("run", ""))
    for name, command in {"docker": docker, "pipx": pipx}.items():
        (tmp_path / name).write_text(f"#!/bin/bash\n{command}\n")
        (tmp_path / name).chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path)}
    assert step["shell"] == "bash"  # which GitHub runs as below
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)
    assert (result.returncode, "::warning " in result.stdout) == (code, warned)


def test_the_only_job_that_may_fail_without_failing_the_run_is_the_informational_dependency_check():
    allowed = {"dependency-security"}
    assert {name for name, job in JOBS.items() if job.get("continue-on-error")} == allowed
    for name, job in JOBS.items():
        assert not any(step.get("continue-on-error") for step in job.get("steps", [])), name
    assert set(gate.INFORMATIONAL_JOBS) == allowed


def test_both_dependency_audits_run_whatever_the_other_one_finds():
    """Without a condition of its own, GitHub skips a step once an earlier one has failed."""
    steps = JOBS["dependency-security"]["steps"]
    audits = [[i for i, step in enumerate(steps) if command in step.get("run", "")] for command in ("pip-audit -r ", "npm audit ")]
    assert [len(found) for found in audits] == [1, 1] and audits[0] != audits[1]  # one step each
    for (index,) in audits:
        assert steps[index]["if"].strip("${} ") == "!cancelled()", steps[index]["name"]


def test_the_job_graph_has_no_cycle_and_no_unknown_dependency():
    state = {}

    def visit(job, path=()):
        assert job in JOBS, f"{path[-1] if path else '?'} needs the unknown job {job}"
        assert job not in path, f"cycle: {' -> '.join(path + (job,))}"
        if state.get(job):
            return
        for dependency in needs_of(job):
            visit(dependency, path + (job,))
        state[job] = True

    for job in JOBS:
        visit(job)


def test_the_change_detection_job_hands_over_everything_the_script_reads_and_its_answer():
    job = JOBS["changes"]
    assert job["outputs"] == {"deliverables_only": "${{ steps.detect.outputs.deliverables_only }}"}
    checkout = job["steps"][0]
    assert checkout["with"]["fetch-depth"] == 0  # the previous commit of a push, whatever the number of commits
    step = next(s for s in job["steps"] if s.get("id") == "detect")
    assert step["run"] == "python3 .github/scripts/detect_changes.py"
    source = (ROOT / ".github" / "scripts" / "detect_changes.py").read_text(encoding="utf-8")
    read_by_script = set(re.findall(r'"([A-Z_]+)"', source[source.index("def main"):]))
    assert set(step["env"]) == read_by_script - {"GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"}
    assert step["env"]["SHA"] == "${{ github.sha }}" and step["env"]["EVENT_BEFORE"] == "${{ github.event.before }}"


def test_untrusted_values_reach_the_scripts_only_through_the_environment():
    """A branch name or a pull request title in `run:` would be a shell injection."""
    for name in ("changes", "ci-gate"):
        for step in JOBS[name]["steps"]:
            assert "${{" not in step.get("run", ""), (name, step)
