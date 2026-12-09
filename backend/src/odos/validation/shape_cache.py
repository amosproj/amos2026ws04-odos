"""Backward-compatible import path: `odos.validation.shape_cache` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.shape_cache import (
    ShapeCacheBackend,
    InMemoryShapeCache,
    PostgresShapeCache,
    judge_cache_reuse,
)

__all__ = [
    "ShapeCacheBackend",
    "InMemoryShapeCache",
    "PostgresShapeCache",
    "judge_cache_reuse",
]
