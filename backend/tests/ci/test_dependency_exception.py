"""The temporary exception for CVE-2026-137940 in job `dependency-security` of ci.yml (Documentation/security-cve-2026-137940.md).

Runs the real script of the step with stand-ins for `date`, `pip` and `pip-audit`. Remove this file together with the exception.
"""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci.yml"
if not WORKFLOW.is_file():
    pytest.skip("the workflows are not part of this copy of the backend", allow_module_level=True)

CVE = "CVE-2026-137940"
STEPS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["dependency-security"]["steps"]
AUDIT = next(step for step in STEPS if "pip-audit" in step.get("run", ""))

# answers like pip-audit: fails when a finding is left that no --ignore-vuln names
PIP_AUDIT = """#!/bin/bash
echo "ARGS $*"
for finding in $FINDINGS; do
  case " $* " in *" --ignore-vuln $finding "*) ;; *) echo "FOUND $finding"; exit 1 ;; esac
done
"""


@pytest.fixture
def audit(tmp_path):
    """Runs the step on a UTC day with the given findings; `today=None` is a `date` that fails."""

    def run(today, *findings):
        # only the UTC day in this format is answered, so a step that asks for the local date gets none
        date = f'[ "$*" = "-u +%Y%m%d" ] && echo {today}' if today else "exit 1"
        for name, text in {"date": f"#!/bin/bash\n{date}\n", "pip": "#!/bin/bash\n", "pip-audit": PIP_AUDIT}.items():
            (tmp_path / name).write_text(text)
            (tmp_path / name).chmod(0o755)
        env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "FINDINGS": " ".join(findings)}
        # `bash -e` is the shell GitHub runs a step with
        return subprocess.run(["bash", "-e", "-c", AUDIT["run"]], env=env, capture_output=True, text=True, check=False)

    return run


@pytest.mark.parametrize("today", ["20261222", "20270101"])
def test_before_the_end_date_exactly_this_finding_is_excluded_and_a_warning_says_so(audit, today):
    result = audit(today, CVE)
    assert result.returncode == 0
    assert f"ARGS -r backend/requirements.lock --ignore-vuln {CVE}\n" in result.stdout
    warning = next(line for line in result.stdout.splitlines() if line.startswith("::warning "))
    for part in (CVE, "2027-01-02", "Documentation/security-cve-2026-137940.md", "https://github.com/python-pillow/Pillow/pull/10641"):
        assert part in warning


@pytest.mark.parametrize("today", ["20270102", "20270103", "20280101", None])
def test_from_the_end_date_on_or_without_a_readable_date_the_finding_fails_the_step_again(audit, today):
    result = audit(today, CVE)
    assert result.returncode == 1
    assert "ARGS -r backend/requirements.lock\n" in result.stdout and f"FOUND {CVE}" in result.stdout
    assert "::warning" not in result.stdout


@pytest.mark.parametrize("today", ["20261222", "20270102"])
def test_any_other_finding_fails_the_step_with_and_without_the_exception(audit, today):
    assert audit(today, "CVE-2099-0001").returncode == 1
    assert audit(today, CVE, "CVE-2099-0001").returncode == 1


def test_the_exception_is_the_only_one_and_the_npm_audit_has_none():
    assert WORKFLOW.read_text(encoding="utf-8").count("--ignore-vuln") == 1
    assert [step["run"] for step in STEPS if "npm audit" in step.get("run", "")] == ["npm audit --package-lock-only"]
