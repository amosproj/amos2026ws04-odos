"""The whole decision chain of ci.yml for the situations of the branching workflow: a real git history goes through the
change detection, GitHub's rules for `needs` and `if` are applied to the conditions written in ci.yml, and the verdict
of the CI gate is taken. Only the jobs themselves are not run: their results are given by the scenario."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml
from ci_git_repo import Repo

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


gate, detect = load("ci_gate"), load("detect_changes")
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
APPLICATION = set(gate.APPLICATION_JOBS)


def needs_of(job):
    value = JOBS[job].get("needs", [])
    return [value] if isinstance(value, str) else list(value)


def condition(job, results, outputs, cancelled=False) -> bool:
    """GitHub's rule: a job runs when its `if` holds; without a status function in it, `success()` is implied, which
    requires every job in `needs` to have succeeded. Only the expression forms of ci.yml are understood."""
    expression = JOBS[job].get("if")
    if expression is None:
        return not cancelled and all(results[n] == "success" for n in needs_of(job))
    text = expression.strip()
    text = text[3:-2].strip() if text.startswith("${{") else text
    status_function = "!cancelled()" in text or "always()" in text
    python = text.replace("!cancelled()", "(not CANCELLED)").replace("always()", "True").replace("&&", " and ")
    python = re.sub(r"needs\.([\w-]+)\.outputs\.(\w+)", lambda m: f"OUT({m[1]!r}, {m[2]!r})", python)
    python = re.sub(r"needs\.([\w-]+)\.result", lambda m: f"RES({m[1]!r})", python)
    assert not re.search(r"[a-z]\.[a-z]", python.replace("not CANCELLED", "")), f"expression not understood: {text}"
    holds = eval(python, {"__builtins__": {}}, {"CANCELLED": cancelled, "OUT": lambda j, k: outputs.get(j, {}).get(k, ""),
                                                "RES": lambda j: results[j]})
    return bool(holds) and (status_function or all(results[n] == "success" for n in needs_of(job)))


def run_workflow(deliverables_only: str | None, job_results: dict[str, str] | None = None, changes: str = "success"):
    """The results of all jobs, and the gate's problems. `deliverables_only` is the output of `changes`; `job_results`
    says how a job ends when it runs (default: success)."""
    job_results = job_results or {}
    outputs = {"changes": {} if deliverables_only is None else {"deliverables_only": deliverables_only}}
    results: dict[str, str] = {}
    pending = set(JOBS)
    while pending:
        job = next(j for j in sorted(pending) if all(n in results for n in needs_of(j)))
        pending.remove(job)
        if job == "changes":
            results[job] = changes
            continue
        results[job] = job_results.get(job, "success") if condition(job, results, outputs) else "skipped"
    payload = {job: {"result": results[job], "outputs": outputs.get(job, {})} for job in needs_of("ci-gate")}
    return results, gate.verdict(payload)


def ran(results):
    return {job for job, result in results.items() if result != "skipped"}


# ── the change detection feeds the workflow ───────────────────────────────────────────────────────────────────────────


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo", detect)


def answer(decision) -> str:
    return "true" if decision.deliverables_only else "false"


def test_a_product_owner_upload_to_main_checks_only_what_cannot_be_skipped(repo):
    before = repo.head()
    repo.commit({"Deliverables/sprint-09/planning.pdf": "pdf", "Deliverables/sprint-09/board.png": "png"})
    decision = repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="main")
    results, problems = run_workflow(answer(decision))
    assert ran(results) == {"changes", "secret-scan", "sbom-validate", "dependency-security", "ci-gate"} and problems == []
    assert {j for j in results if results[j] == "skipped"} == APPLICATION


def test_a_deliverables_pull_request_is_handled_the_same_way(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "po-upload")
    head = repo.commit({"Deliverables/sprint-09/planning.pdf": "pdf"})
    merged = repo.merge_ref(base, head)
    decision = repo.decide(EVENT_NAME="pull_request", SHA=merged, PR_HEAD_SHA=head, BASE_REF="main", HEAD_REF="po-upload")
    results, problems = run_workflow(answer(decision))
    assert ran(results).isdisjoint(APPLICATION) and problems == []


@pytest.mark.parametrize("path", ["backend/src/odos/a.py", "frontend/src/App.tsx", ".github/workflows/ci.yml", "sbom.spdx.json"])
def test_any_change_of_the_application_runs_every_job(repo, path):
    before = repo.head()
    repo.commit({path: "changed"})
    decision = repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="develop")
    results, problems = run_workflow(answer(decision))
    assert ran(results) == set(JOBS) and problems == []


def test_deliverables_mixed_with_code_run_every_job(repo):
    before = repo.head()
    repo.commit({"Deliverables/sprint-09/a.pdf": "x", "backend/src/odos/a.py": "a = 2\n"})
    decision = repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="main")
    assert ran(run_workflow(answer(decision))[0]) == set(JOBS)


def test_the_release_merge_runs_every_job(repo):
    before = repo.head()
    repo.git("checkout", "-q", "-b", "develop")
    head = repo.commit({"Deliverables/sprint-09/a.pdf": "x"})  # even a release whose diff is only deliverables
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from amosproj/develop", head)
    decision = repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="main")
    results, problems = run_workflow(answer(decision))
    assert ran(results) == set(JOBS) and problems == []


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_missing_diff_information_runs_every_job(repo, event):
    repo.commit({"Deliverables/sprint-09/a.pdf": "x"})
    decision = repo.decide(EVENT_NAME=event, SHA=repo.head(), EVENT_BEFORE="0" * 40, REF_NAME="main")
    results, problems = run_workflow(answer(decision))
    assert ran(results) == set(JOBS) and problems == []


# ── jobs that fail or cannot run (the gate's rules themselves are in test_ci_gate.py) ─────────────────────────────────


def test_a_failed_docker_build_skips_the_smoke_test_and_fails_the_gate():
    results, problems = run_workflow("false", {"docker-build": "failure"})
    assert results["smoke-test"] == "skipped" and any(p.startswith("docker-build") for p in problems)


@pytest.mark.parametrize("answer_of_changes", [None, "false"])
def test_a_failed_change_detection_runs_everything_and_still_fails_the_gate(answer_of_changes):
    """The jobs after it run (its output is empty, not `true`), so nothing is skipped on a guess, and the gate is red."""
    results, problems = run_workflow(answer_of_changes, changes="failure")
    assert ran(results) == set(JOBS) and any(p.startswith("changes") for p in problems)


def test_a_failed_change_detection_cannot_hide_behind_a_stale_true():
    results, problems = run_workflow("true", changes="failure")
    assert problems and results["backend"] == "skipped"  # the output of a failed job is not trusted by the gate
