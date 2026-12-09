"""Backward-compatible import path: `odos.validation.run_live_eval` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.run_live_eval import (
    REPO_ROOT,
    DEFAULT_TWIN,
    DEFAULT_RULES,
    DEFAULT_OUT_ROOT,
    MBO_WINDOW_RULE,
    main,
)

__all__ = [
    "REPO_ROOT",
    "DEFAULT_TWIN",
    "DEFAULT_RULES",
    "DEFAULT_OUT_ROOT",
    "MBO_WINDOW_RULE",
    "main",
]


if __name__ == "__main__":
    main()
