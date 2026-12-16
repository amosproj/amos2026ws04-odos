"""Change detection of ci.yml (.github/scripts/detect_changes.py), tested against real throw-away git repositories.

The decision must be `deliverables_only=true` only for a run that provably changes nothing but Deliverables/. Every
other case, and every doubt, must answer `false` (the complete pipeline runs)."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from ci_git_repo import ENV, Repo

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / ".github" / "scripts" / "detect_changes.py"
if not SCRIPT.is_file():
    pytest.skip("the CI scripts are not part of this copy of the backend", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("detect_changes", SCRIPT)
dc = importlib.util.module_from_spec(_spec)
sys.modules["detect_changes"] = dc
_spec.loader.exec_module(dc)

@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo", dc)


def push(repo, before, **extra):
    return repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="main", **extra)


def pull_request(repo, base, head, *, base_ref="develop", head_ref="feature/x", **extra):
    merged = repo.merge_ref(base, head)
    return repo.decide(EVENT_NAME="pull_request", SHA=merged, PR_HEAD_SHA=head, BASE_REF=base_ref, HEAD_REF=head_ref, **extra)


DELIVERABLE = {"Deliverables/sprint-02/slides.pptx": "binary"}


# ── pushes ────────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_push_that_only_adds_deliverables_skips_the_application_checks(repo):
    before = repo.head()
    repo.commit(DELIVERABLE)
    decision = push(repo, before)
    assert decision.deliverables_only and decision.files == ["Deliverables/sprint-02/slides.pptx"]


def test_a_push_of_several_deliverables_commits_skips(repo):
    before = repo.head()
    repo.commit({"Deliverables/sprint-02/a.pdf": "a"})
    repo.commit({"Deliverables/sprint-02/b.pdf": "b", "Deliverables/sprint-02/notes.md": "n"})
    assert push(repo, before).deliverables_only


def test_deleting_a_deliverable_skips(repo):
    before = repo.head()
    repo.commit({"Deliverables/sprint-01/plan.md": None})
    assert push(repo, before).deliverables_only


@pytest.mark.parametrize("path", ["backend/src/odos/a.py", "backend/requirements.lock"])
def test_a_backend_change_runs_everything(repo, path):
    before = repo.head()
    repo.commit({path: "changed"})
    decision = push(repo, before)
    assert not decision.deliverables_only and path in decision.reason


@pytest.mark.parametrize("path", ["frontend/src/App.tsx", "frontend/package-lock.json"])
def test_a_frontend_change_runs_everything(repo, path):
    before = repo.head()
    repo.commit({path: "changed"})
    assert not push(repo, before).deliverables_only


def test_deliverables_together_with_code_run_everything(repo):
    before = repo.head()
    repo.commit({**DELIVERABLE, "backend/src/odos/a.py": "a = 2\n"})
    decision = push(repo, before)
    assert not decision.deliverables_only and "backend/src/odos/a.py" in decision.reason


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", ".github/scripts/detect_changes.py", "compose.yaml", "sbom.spdx.json", "README.md"])
def test_a_change_of_the_ci_or_of_anything_outside_deliverables_runs_everything(repo, path):
    before = repo.head()
    repo.commit({path: "changed"})
    assert not push(repo, before).deliverables_only


def test_one_code_commit_among_several_runs_everything_even_when_the_last_one_undoes_it(repo):
    before = repo.head()
    repo.commit({"backend/src/odos/a.py": "a = 2\n"})  # tested by nobody if the last commit hides it
    repo.commit({"backend/src/odos/a.py": "a = 1\n", **DELIVERABLE})
    decision = push(repo, before)
    assert not decision.deliverables_only


def test_moving_code_into_deliverables_runs_everything(repo):
    before = repo.head()
    (repo.path / "Deliverables/sprint-02").mkdir(parents=True)
    repo.git("mv", "backend/src/odos/a.py", "Deliverables/sprint-02/a.py")
    repo.git("commit", "-q", "-m", "move")
    decision = push(repo, before)
    assert not decision.deliverables_only and "backend/src/odos/a.py" in decision.files  # the deleted path is listed


def test_moving_a_deliverable_out_of_deliverables_runs_everything(repo):
    before = repo.head()
    repo.git("mv", "Deliverables/sprint-01/plan.md", "Documentation-plan.md")
    repo.git("commit", "-q", "-m", "move")
    assert not push(repo, before).deliverables_only


def test_renaming_inside_deliverables_skips(repo):
    before = repo.head()
    repo.git("mv", "Deliverables/sprint-01/plan.md", "Deliverables/sprint-01/plan-final.md")
    repo.git("commit", "-q", "-m", "rename")
    assert push(repo, before).deliverables_only


def test_deliverables_that_a_test_reads_run_everything(repo):
    before = repo.head()
    repo.commit({"Deliverables/sprint-05/issue-36-standard-evaluation/fixtures/mbo-6-5.rules.json": "{}"})
    decision = push(repo, before)
    assert not decision.deliverables_only and "test_digital_twins.py" in decision.reason


@pytest.mark.parametrize("path", ["deliverables/plan.md", "DELIVERABLES/plan.md", "DeliverablesX/plan.md", "Deliverables.md",
                                  "backend/Deliverables/plan.md", "Deliverables/../backend/a.py", "/Deliverables/plan.md"])
def test_only_the_exact_folder_counts(path):
    # (not committed: a case-insensitive file system would turn `deliverables/` into `Deliverables/`)
    assert not dc.classify({path}).deliverables_only
    assert dc.classify({path, "Deliverables/plan.md"}).deliverables_only is False


def test_an_empty_change_runs_everything(repo):
    before = repo.head()
    repo.commit({}, allow_empty=True)
    decision = push(repo, before)
    assert not decision.deliverables_only and "nothing to prove" in decision.reason


# ── missing or invalid information ────────────────────────────────────────────────────────────────────────────────────


def test_a_new_branch_has_no_previous_commit_and_runs_everything(repo):
    repo.commit(DELIVERABLE)
    assert not push(repo, "0" * 40).deliverables_only


@pytest.mark.parametrize("before", ["", "not-a-sha", "1234567890123456789012345678901234567890"])
def test_a_missing_or_invalid_previous_commit_runs_everything(repo, before):
    repo.commit(DELIVERABLE)
    assert not push(repo, before).deliverables_only


def test_a_forced_push_runs_everything(repo):
    base = repo.head()
    repo.commit({"Deliverables/sprint-02/old.pdf": "old"})
    rewritten_from = repo.head()
    repo.git("reset", "-q", "--hard", base)
    repo.commit({"Deliverables/sprint-02/new.pdf": "new"})  # not a descendant of `rewritten_from`
    assert not push(repo, rewritten_from).deliverables_only


def test_a_missing_commit_under_test_runs_everything(repo):
    assert not repo.decide(EVENT_NAME="push", SHA="f" * 40, EVENT_BEFORE=repo.head(), REF_NAME="main").deliverables_only


@pytest.mark.parametrize("event", ["workflow_dispatch", "schedule", ""])
def test_manual_and_other_events_run_everything(repo, event):
    before = repo.head()
    repo.commit(DELIVERABLE)
    decision = repo.decide(EVENT_NAME=event, SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="main")
    assert not decision.deliverables_only


def test_an_unusable_repository_runs_everything_and_main_still_writes_an_answer(tmp_path, monkeypatch):
    out, summary = tmp_path / "output", tmp_path / "summary"
    monkeypatch.chdir(tmp_path)  # not a git repository
    for name, value in {"EVENT_NAME": "push", "SHA": "abc", "EVENT_BEFORE": "def", "GITHUB_OUTPUT": str(out),
                        "GITHUB_STEP_SUMMARY": str(summary)}.items():
        monkeypatch.setenv(name, value)
    assert dc.main() == 0
    assert "deliverables_only=false" in out.read_text()


# ── merge commits and pull requests ───────────────────────────────────────────────────────────────────────────────────


def test_a_deliverables_pull_request_skips(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "po-upload")
    head = repo.commit(DELIVERABLE)
    decision = pull_request(repo, base, head)
    assert decision.deliverables_only and decision.files == ["Deliverables/sprint-02/slides.pptx"]


def test_a_pull_request_with_code_runs_everything(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({"backend/src/odos/a.py": "a = 2\n"})
    assert not pull_request(repo, base, head).deliverables_only


def test_a_mixed_pull_request_runs_everything(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "feature")
    repo.commit(DELIVERABLE)
    head = repo.commit({"frontend/src/App.tsx": "y\n"})
    assert not pull_request(repo, base, head).deliverables_only


def test_changes_that_arrived_on_the_base_after_the_branch_was_cut_do_not_count(repo):
    fork = repo.head()
    repo.git("checkout", "-q", "-b", "po-upload")
    head = repo.commit(DELIVERABLE)
    repo.git("checkout", "-q", "main")
    new_base = repo.commit({"backend/src/odos/a.py": "a = 3\n"})  # a developer's merge: not part of this pull request
    assert fork != new_base
    assert pull_request(repo, new_base, head).deliverables_only


def test_a_pull_request_whose_checked_out_commit_is_no_merge_commit_runs_everything(repo):
    before = repo.head()
    head = repo.commit(DELIVERABLE)
    decision = repo.decide(EVENT_NAME="pull_request", SHA=head, PR_HEAD_SHA=head, BASE_REF="develop", HEAD_REF="x")
    assert not decision.deliverables_only and before


def test_a_merge_commit_that_does_not_match_the_pull_request_head_runs_everything(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "po-upload")
    head = repo.commit(DELIVERABLE)
    merged = repo.merge_ref(base, head)
    decision = repo.decide(EVENT_NAME="pull_request", SHA=merged, PR_HEAD_SHA=base, BASE_REF="develop", HEAD_REF="po-upload")
    assert not decision.deliverables_only


def test_the_release_pull_request_runs_everything_even_if_its_diff_is_only_deliverables(repo):
    base = repo.head()
    repo.git("checkout", "-q", "-b", "develop")
    head = repo.commit(DELIVERABLE)
    decision = pull_request(repo, base, head, base_ref="main", head_ref="develop")
    assert not decision.deliverables_only and "release merge" in decision.reason


def test_a_merge_commit_on_main_is_a_possible_release_and_runs_everything(repo):
    before = repo.head()
    repo.git("checkout", "-q", "-b", "develop")
    head = repo.commit(DELIVERABLE)
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request from develop", head)
    decision = push(repo, before)
    assert not decision.deliverables_only and "merge commit on main" in decision.reason


def test_a_merge_commit_on_develop_with_deliverables_only_skips(repo):
    before = repo.head()
    repo.git("checkout", "-q", "-b", "po-upload")
    head = repo.commit(DELIVERABLE)
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request", head)
    decision = repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="develop")
    assert decision.deliverables_only


def test_a_merge_commit_on_develop_with_code_runs_everything(repo):
    before = repo.head()
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({**DELIVERABLE, "backend/src/odos/a.py": "a = 5\n"})
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request", head)
    assert not repo.decide(EVENT_NAME="push", SHA=repo.head(), EVENT_BEFORE=before, REF_NAME="develop").deliverables_only


# ── what is written for the workflow ──────────────────────────────────────────────────────────────────────────────────


def test_a_file_name_cannot_forge_the_output_of_the_job(repo, tmp_path):
    """File names come from whoever pushes: a line break in one must not add `deliverables_only=true` to GITHUB_OUTPUT."""
    before = repo.head()
    repo.commit({"evil\ndeliverables_only=true": "x", **DELIVERABLE})
    decision = push(repo, before)
    out = tmp_path / "output"
    dc.write_outputs(decision, str(out), None)
    lines = out.read_text().splitlines()
    assert [line for line in lines if line.startswith("deliverables_only=")] == ["deliverables_only=false"]
    assert lines[-1] == "deliverables_only=false" and len(lines) == 2


def test_the_script_runs_as_the_job_does(repo, tmp_path):
    before = repo.head()
    repo.commit(DELIVERABLE)
    out = tmp_path / "output"
    env = {**os.environ, "EVENT_NAME": "push", "SHA": repo.head(), "EVENT_BEFORE": before, "REF_NAME": "main",
           "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    done = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo.path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert out.read_text().splitlines()[-1] == "deliverables_only=true"
    assert "Deliverables/sprint-02/slides.pptx" in (tmp_path / "summary").read_text()


def test_a_partial_clone_without_file_contents_gives_the_same_answer(repo, tmp_path, monkeypatch):
    """The job checks out with `filter: blob:none`: names and trees are enough (a fetch of file contents is refused)."""
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "1")
    before = repo.head()
    repo.commit(DELIVERABLE)
    repo.git("config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-checkout", "--filter=blob:none", f"file://{repo.path}", str(clone)],
                   check=True, capture_output=True, env={**os.environ, **ENV})
    assert dc.decide({"EVENT_NAME": "push", "SHA": repo.head(), "EVENT_BEFORE": before, "REF_NAME": "main"}, clone).deliverables_only


# ── the list of deliverables that tests read ──────────────────────────────────────────────────────────────────────────


def test_every_test_that_reads_deliverables_is_registered_in_the_script():
    """A test that starts to read Deliverables/ makes those files part of the application: they must not be skipped."""
    folders = ["backend/tests", "backend/src", "backend/scripts", "frontend/src", "frontend/e2e", "contracts", "dev-fixtures"]
    own = {"backend/tests/ci/"}
    found = set()
    for folder in folders:
        for path in (REPO_ROOT / folder).rglob("*"):
            relative = path.relative_to(REPO_ROOT).as_posix()
            if (path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".json", ".js", ".mjs"}
                    and "node_modules" not in relative and not relative.startswith(tuple(own))):
                if "Deliverables" in path.read_text(encoding="utf-8", errors="ignore"):
                    found.add(relative)
    for config in ("compose.yaml", "compose.smoke.yml", "backend/Dockerfile", "frontend/Dockerfile", "frontend/vite.config.ts"):
        if (REPO_ROOT / config).is_file() and "Deliverables" in (REPO_ROOT / config).read_text(encoding="utf-8"):
            found.add(config)
    assert found <= set(dc.TEST_INPUTS.values()), (
        f"{sorted(found - set(dc.TEST_INPUTS.values()))} read Deliverables/: add the folder to TEST_INPUTS in "
        ".github/scripts/detect_changes.py (a change there must run the tests)")
    for folder, reader in dc.TEST_INPUTS.items():
        assert (REPO_ROOT / folder).is_dir() and (REPO_ROOT / reader).is_file()
