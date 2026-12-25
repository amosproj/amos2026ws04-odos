"""The test steps of job `backend` in ci.yml: together they run every test that is not slow, their time limits end a run that is
too slow before GitHub cancels the job, and nothing turns a failure into a pass."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
if not WORKFLOW.is_file():
    pytest.skip("the workflows are not part of this copy of the backend", allow_module_level=True)

JOB = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["backend"]
DATABASE, REMAINING = TEST_STEPS = [step for step in JOB["steps"] if re.search(r"^\s*pytest ", step.get("run", ""), re.M)]


def option(step: dict, name: str) -> str:
    """The value of a pytest option, with the variables of the step filled in."""
    (value,) = re.findall(rf"{name}[= ](\"[^\"]*\"|\S+)", step["run"])
    return re.sub(r"\$(\w+)", lambda m: step["env"][m[1]], value.strip('"'))


@pytest.mark.parametrize("postgres", [False, True])
@pytest.mark.parametrize("slow", [False, True])
def test_every_test_that_is_not_slow_runs_in_exactly_one_step(postgres, slow):
    selected = [eval(option(step, "-m"), {"__builtins__": {}}, {"postgres": postgres, "slow": slow}) for step in TEST_STEPS]
    assert sum(selected) == (0 if slow else 1)


def test_the_steps_leave_out_no_test_and_keep_the_threshold_and_the_strict_database():
    for step in TEST_STEPS:
        assert not re.search(r"(^|\s)(-k|-x|--deselect|--ignore|--maxfail|--exitfirst|--no-cov|--reruns)\b|\|\| *true|set \+e", step["run"])
        assert step["if"].strip("${} ") == "!cancelled() && steps.tools.outcome == 'success'"  # also after a failed type check
        assert option(step, "--cov") == "src/odos"
    assert DATABASE["env"]["ODOS_REQUIRE_DATABASE"] == "1" and "--numprocesses" not in DATABASE["run"]  # one shared database
    assert "--cov-append" in REMAINING["run"] and int(option(REMAINING, "--cov-fail-under")) >= 80


def test_a_run_that_is_too_slow_fails_with_its_slowest_tests_before_the_job_is_cancelled():
    # a session ends after the test that is running when its time is up; installation and type check take up to three minutes
    limits = [int(option(step, "--session-timeout")) + int(option(step, "--timeout")) for step in TEST_STEPS]
    assert sum(limits) + 180 <= JOB["timeout-minutes"] * 60
    assert all(int(option(step, "--durations")) > 0 for step in TEST_STEPS)


@pytest.mark.parametrize("exit_code", [0, 1, 2])
@pytest.mark.parametrize("limit, warns", [("600", False), ("0", True)])
def test_the_step_reports_a_slow_run_and_keeps_the_result_of_pytest(tmp_path, exit_code, limit, warns):
    (tmp_path / "pytest").write_text(f"#!/bin/bash\necho \"ARGS $*\"\nexit {exit_code}\n")
    (tmp_path / "pytest").chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "TIME_LIMIT": limit}
    done = subprocess.run(["bash", "-e", "-c", REMAINING["run"]], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == exit_code and f"--session-timeout={limit} " in done.stdout
    assert ("::warning title=Backend tests are getting slow::" in done.stdout) == warns
