"""The verdict of job `CI gate` of ci.yml: the one check that a branch protection rule can require.

A skipped job counts as a pass for GitHub, which is why a required check on each job would be wrong (a skipped job
cannot be told from a job that vanished) and why a workflow-level `paths-ignore` would leave required checks pending
for ever. This gate looks at the result of every job instead:

* The jobs that guard the application (`APPLICATION_JOBS`) may be skipped only when change detection answered, as a
  success, that the run changes nothing but `Deliverables/`. In every other case they must have succeeded.
* The jobs that always run (`ALWAYS_JOBS`) must have succeeded, change detection itself included.
* `dependency-security` is informational (`continue-on-error: true` in ci.yml): it must have run, but a finding does not
  fail the gate.
* A failed or cancelled job always fails the gate, a job that is missing from `needs` fails it, and so does a job that
  nobody has classified here (tests/ci/test_ci_gate.py keeps this list and ci.yml in step).

    NEEDS='<toJSON(needs)>' python .github/scripts/ci_gate.py
"""

from __future__ import annotations

import json
import os
import sys

ALWAYS_JOBS = ("changes", "secret-scan", "sbom-validate")
APPLICATION_JOBS = ("frontend", "lint", "backend", "e2e", "docker-build", "smoke-test")
INFORMATIONAL_JOBS = ("dependency-security",)
ALL_JOBS = ALWAYS_JOBS + APPLICATION_JOBS + INFORMATIONAL_JOBS


def verdict(needs: object) -> list[str]:
    """The reasons why the gate fails; an empty list means it passes. `needs` is `toJSON(needs)` of the gate job."""
    if not isinstance(needs, dict):
        return ["the results of the jobs are not available"]
    problems = [f"{job}: missing from the gate's needs" for job in ALL_JOBS if job not in needs]
    problems += [f"{job}: not classified in .github/scripts/ci_gate.py" for job in needs if job not in ALL_JOBS]
    if problems:
        return problems

    result = {job: (needs[job] or {}).get("result") for job in ALL_JOBS}
    flag = ((needs["changes"] or {}).get("outputs") or {}).get("deliverables_only")
    if result["changes"] == "success" and flag not in ("true", "false"):
        problems.append(f"changes: no valid answer (deliverables_only={flag!r})")
    # skipping is allowed only on a proven answer: change detection succeeded and said "Deliverables/ only"
    may_skip = result["changes"] == "success" and flag == "true"

    for job in ALWAYS_JOBS:
        if result[job] != "success":
            problems.append(f"{job}: {result[job]!r}, expected 'success'")
    for job in APPLICATION_JOBS:
        if result[job] == "success" or (result[job] == "skipped" and may_skip):
            continue
        problems.append(f"{job}: {result[job]!r}" + (", but this run must check the application" if result[job] == "skipped" else ""))
    for job in INFORMATIONAL_JOBS:  # a finding (failure) is reported, not blocking; not running at all is not acceptable
        if result[job] not in ("success", "failure"):
            problems.append(f"{job}: {result[job]!r}, it must always run")
    return problems


def main() -> int:
    try:
        needs = json.loads(os.environ.get("NEEDS", ""))
    except json.JSONDecodeError:
        needs = None
    problems = verdict(needs)
    if isinstance(needs, dict):
        for job in sorted(needs):
            print(f"{job:22s} {(needs[job] or {}).get('result')}")
    flag = ((needs or {}).get("changes") or {}).get("outputs", {}).get("deliverables_only") if isinstance(needs, dict) else None
    print(f"\ndeliverables_only={flag}")
    if problems:
        print("\nCI gate FAILED:")
        for p in problems:
            print(f"::error::{p}")
        return 1
    print("\nCI gate passed" + (" (application checks intentionally skipped: Deliverables/ only)" if flag == "true" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
