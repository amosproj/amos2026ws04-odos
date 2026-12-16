"""Decides whether a CI run may skip the checks of the application code (job `changes` of ci.yml).

The answer is `deliverables_only=true` only when the run is certain that it changes nothing but the Product Owners'
deliverables under `Deliverables/`. In every other case, and whenever anything is unclear (unknown event, missing or
unrelated base commit, git failure, empty diff), it answers `false`: the complete pipeline runs. Skipping needs proof;
running does not.

Standard library only (the job runs on the runner's own Python, before any setup step). The decision is a pure function
of the event and the repository, so tests/ci/ tests it against real throw-away repositories.

    python .github/scripts/detect_changes.py        reads the GitHub Actions environment, writes $GITHUB_OUTPUT
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

DELIVERABLES = "Deliverables/"

# Parts of Deliverables/ that a test of the application reads. Changing them can change a test result, so they never
# count as "deliverables only". tests/ci/test_detect_changes.py fails when another test file starts to read
# Deliverables/ without being listed here.
TEST_INPUTS = {"Deliverables/sprint-05/issue-36-standard-evaluation/": "backend/tests/test_digital_twins.py"}

RELEASE_BASE, RELEASE_HEAD = "main", "develop"  # the release merge: develop is merged into main
NO_COMMIT = "0" * 40  # `before` of a push that creates a branch


@dataclass
class Decision:
    deliverables_only: bool
    reason: str
    files: list[str] = field(default_factory=list)


def full(reason: str, files: list[str] | None = None) -> Decision:
    return Decision(False, reason, files or [])


class Uncertain(Exception):
    """Something needed for a safe decision is missing or invalid: the answer is `full`."""


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise Uncertain(f"git {' '.join(args[:3])} failed: {done.stderr.strip() or done.returncode}")
    return done.stdout


def is_commit(repo: Path, sha: str) -> bool:
    return bool(sha) and sha != NO_COMMIT and subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True).returncode == 0


def parents(repo: Path, rev: str) -> list[str]:
    return git(repo, "rev-list", "--parents", "-n", "1", rev).split()[1:]


def paths(output: str) -> set[str]:
    return {p for p in output.split("\0") if p}


def diff_files(repo: Path, old: str, new: str) -> set[str]:
    """Every path that differs between two commits. Without rename detection a rename is a deletion plus an addition, so
    both the old and the new path are listed: moving a file out of or into Deliverables/ is seen from both sides."""
    return paths(git(repo, "diff", "--name-only", "-z", "--no-renames", old, new))


def commit_files(repo: Path, old: str, new: str) -> set[str]:
    """Every path touched by any single commit in old..new (a merge commit against its first parent: what it brings in).
    This catches a change that a later commit of the same push undid, which the net difference no longer shows."""
    return paths(git(repo, "log", "--diff-merges=first-parent", "--name-only", "-z", "--no-renames", "--format=",
                      f"{old}..{new}"))


def classify(files: set[str]) -> Decision:
    ordered = sorted(files)
    if not ordered:
        return full("no changed files found (nothing to prove)")
    odd = [f for f in ordered if f.startswith("/") or ".." in f.split("/")]
    if odd:
        return full(f"unexpected path {odd[0]!r}", ordered)
    outside = [f for f in ordered if not f.startswith(DELIVERABLES)]
    if outside:
        return full(f"{len(outside)} file(s) outside Deliverables/, e.g. {outside[0]}", ordered)
    tested = [f for f in ordered if f.startswith(tuple(TEST_INPUTS))]
    if tested:
        return full(f"{tested[0]} is read by {TEST_INPUTS[next(p for p in TEST_INPUTS if tested[0].startswith(p))]}", ordered)
    return Decision(True, f"only Deliverables/ changed ({len(ordered)} file(s))", ordered)


def decide(env: dict[str, str], repo: Path) -> Decision:
    """`env` holds EVENT_NAME, SHA, EVENT_BEFORE, REF_NAME, BASE_REF, HEAD_REF, PR_BASE_SHA and PR_HEAD_SHA, the values
    of the github context of the same names."""
    event, sha = env.get("EVENT_NAME", ""), env.get("SHA", "")
    if event not in ("push", "pull_request"):
        return full(f"event {event or '(unknown)'!r}: manual and other runs always check everything")
    if not is_commit(repo, sha):
        return full("the commit under test is not available")
    head_parents = parents(repo, sha)

    if event == "pull_request":
        if env.get("BASE_REF") == RELEASE_BASE and env.get("HEAD_REF") == RELEASE_HEAD:
            return full(f"release merge ({RELEASE_HEAD} into {RELEASE_BASE}): everything is checked")
        # The checked-out commit is GitHub's merge of the PR head into the current base: its first parent is the base,
        # its second the PR head, and old..new is exactly what the PR adds.
        if len(head_parents) != 2:
            return full("the checked-out commit is not the merge commit of the pull request")
        if env.get("PR_HEAD_SHA") and env["PR_HEAD_SHA"] != head_parents[1]:
            return full("the merge commit does not belong to the head commit of the pull request")
        return classify(diff_files(repo, head_parents[0], sha) | commit_files(repo, head_parents[0], sha))

    if env.get("REF_NAME") == RELEASE_BASE and len(head_parents) > 1:
        return full(f"merge commit on {RELEASE_BASE} (possibly a release merge): everything is checked")
    before = env.get("EVENT_BEFORE", "")
    if not is_commit(repo, before):
        return full("no usable previous commit (new branch, or history was rewritten)")
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", before, sha], capture_output=True).returncode != 0:
        return full("the previous commit is not an ancestor of the pushed one (forced push)")
    return classify(diff_files(repo, before, sha) | commit_files(repo, before, sha))


def one_line(text: str) -> str:
    """File names are chosen by whoever pushes: a line break in one must never become a second output variable."""
    return "".join(c if c.isprintable() else "?" for c in text)[:300]


def write_outputs(decision: Decision, output_file: str | None, summary_file: str | None) -> None:
    flag = "true" if decision.deliverables_only else "false"
    if output_file:
        with open(output_file, "a", encoding="utf-8") as f:  # the flag last: the last value of a name wins
            f.write(f"reason={one_line(decision.reason)}\ndeliverables_only={flag}\n")
    if summary_file:
        shown = decision.files[:40]
        lines = [f"### Change detection: `deliverables_only={flag}`", "", one_line(decision.reason), ""]
        if shown:
            lines += ["Changed files:", *[f"- `{one_line(f)}`" for f in shown]]
            lines += [f"- … and {len(decision.files) - len(shown)} more"] if len(decision.files) > len(shown) else []
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main() -> int:
    env = {k: os.environ.get(k, "") for k in ("EVENT_NAME", "SHA", "EVENT_BEFORE", "REF_NAME", "BASE_REF", "HEAD_REF",
                                                "PR_BASE_SHA", "PR_HEAD_SHA")}
    try:
        decision = decide(env, Path.cwd())
    except Exception as e:  # noqa: BLE001 - whatever goes wrong, the answer is "check everything"
        decision = full(f"change detection failed ({type(e).__name__}: {e}): everything is checked")
        print(f"::warning::{one_line(decision.reason)}")
    print(f"deliverables_only={str(decision.deliverables_only).lower()} - {one_line(decision.reason)}")
    write_outputs(decision, os.environ.get("GITHUB_OUTPUT"), os.environ.get("GITHUB_STEP_SUMMARY"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
