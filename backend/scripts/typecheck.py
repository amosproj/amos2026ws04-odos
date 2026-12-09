"""mypy with a baseline: the findings recorded in mypy-baseline.txt are tolerated, every other one fails.

    python scripts/typecheck.py             check (CI)
    python scripts/typecheck.py --update    rewrite the baseline after fixing findings

A finding is identified by its file, message and code, not its line, so that unrelated edits do not move it. The
baseline may only shrink: fix a new finding instead of recording it."""

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "mypy-baseline.txt"
FINDING = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+): error: (?P<what>.+)$")


def run_mypy() -> list[tuple[str, str]]:
    """The findings as (identity, readable line)."""
    done = subprocess.run([sys.executable, "-m", "mypy", "--no-error-summary", "--no-pretty", "--no-color-output"],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    found = []
    for line in done.stdout.splitlines():
        if match := FINDING.match(line):
            what = re.sub(r"\bline \d+", "line N", match["what"])
            found.append((f"{match['file'].replace(chr(92), '/')}: {what}", line))
    # 0: clean, 1: findings; anything else (or findings that cannot be read) means mypy did not check the code
    if done.returncode not in (0, 1) or (done.returncode == 1 and not found):
        sys.exit(f"mypy did not run properly (exit code {done.returncode}):\n{done.stdout}{done.stderr}")
    return found


def main() -> int:
    found = run_mypy()
    if sys.argv[1:] == ["--update"]:
        BASELINE.write_text("".join(f"{identity}\n" for identity in sorted(i for i, _ in found)), encoding="utf-8")
        print(f"baseline written: {len(found)} findings")
        return 0
    known = Counter(BASELINE.read_text(encoding="utf-8").splitlines())
    current = Counter(identity for identity, _ in found)
    new = current - known
    fixed = sum((known - current).values())
    if new:
        print(f"{sum(new.values())} new type error(s):\n")
        for identity, line in found:  # all lines of an identity: which of the equal ones is new cannot be told
            if identity in new:
                print(line)
        return 1
    print(f"no new type errors ({sum(current.values())} known findings in mypy-baseline.txt)")
    if fixed:
        print(f"{fixed} recorded finding(s) no longer occur: run `python scripts/typecheck.py --update` and commit the baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
