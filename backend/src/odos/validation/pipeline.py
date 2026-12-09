"""Backward-compatible import path: `odos.validation.pipeline` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.pipeline import (
    run_validation_pipeline,
)

__all__ = [
    "run_validation_pipeline",
]
