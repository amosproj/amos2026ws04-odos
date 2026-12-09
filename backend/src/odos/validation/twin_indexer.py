"""Backward-compatible import path: `odos.validation.twin_indexer` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shared.twin_indexer import (
    ODOS_TWIN_NS,
    load_twin_graph,
    compute_pattern_hash,
    index_twin,
)

__all__ = [
    "ODOS_TWIN_NS",
    "load_twin_graph",
    "compute_pattern_hash",
    "index_twin",
]
