"""Backward-compatible import path: `odos.validation.shacl_executor` moved into `odos.validation.shacl`.

Re-exports only; no logic lives here. `build_validation_report` and the provenance helper now live in
`odos.validation.shared.report`.
"""

from odos.validation.shacl.shacl_executor import (
    SH,
    count_shape_targets,
    execute_shacl_for_rule,
)
from odos.validation.shared.report import build_validation_report, extract_rule_provenance

_extract_rule_provenance = extract_rule_provenance  # the helper's former private name

__all__ = [
    "SH",
    "build_validation_report",
    "count_shape_targets",
    "execute_shacl_for_rule",
]
