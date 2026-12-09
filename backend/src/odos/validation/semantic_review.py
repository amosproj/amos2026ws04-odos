"""Backward-compatible import path: `odos.validation.semantic_review` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shared.semantic_review import (
    build_skipped_finding,
    build_qualitative_review_finding,
    build_needs_review_finding,
)

__all__ = [
    "build_skipped_finding",
    "build_qualitative_review_finding",
    "build_needs_review_finding",
]
