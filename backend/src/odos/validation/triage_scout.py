"""Backward-compatible import path: `odos.validation.triage_scout` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shared.triage_scout import (
    SemanticScorer,
    canonical_rule_sha256,
    load_rule_json,
    extract_definitions,
    triage_rule,
    triage_rules,
    scout_patterns,
)

__all__ = [
    "SemanticScorer",
    "canonical_rule_sha256",
    "load_rule_json",
    "extract_definitions",
    "triage_rule",
    "triage_rules",
    "scout_patterns",
]
