"""A throw-away git repository for the tests of the CI scripts (shared by test_detect_changes.py and test_ci_scenarios.py)."""

import os
import subprocess
from pathlib import Path

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


class Repo:
    def __init__(self, path: Path, detect):
        self.path, self.detect = path, detect
        path.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.commit({"README.md": "x", "backend/src/odos/a.py": "a = 1\n", "frontend/src/App.tsx": "x\n",
                     "Deliverables/sprint-01/plan.md": "plan\n", ".github/workflows/ci.yml": "name: CI\n"})

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True, env={**os.environ, **ENV})
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def commit(self, files: dict[str, str | None], message: str = "c", allow_empty: bool = False) -> str:
        """Writes the files (None deletes one) and commits; returns the SHA."""
        for name, content in files.items():
            target = self.path / name
            if content is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message, *(["--allow-empty"] if allow_empty else []))
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def merge_ref(self, base: str, head: str) -> str:
        """What actions/checkout gets for a pull request: a merge commit of the head into the base (first parent: base)."""
        self.git("checkout", "-q", "--detach", base)
        self.git("merge", "-q", "--no-ff", "-m", "merge", head)
        return self.head()

    def decide(self, **env: str):
        return self.detect.decide(env, self.path)
