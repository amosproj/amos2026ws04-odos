"""Backward-compatible import path: `odos.validation.models` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.models import (
    SemanticReviewStatus,
    CachedShape,
    CacheLookupResult,
    TechnicalGateResult,
    GeneratedShapeResult,
)

from odos.validation.shared.models import (
    TriageCategory,
    CacheStatus,
    ValidationStatus,
    PropertyPathSummary,
    PatternCard,
    TwinIndex,
    AttachedDefinition,
    TriagedRule,
    ScoutMatch,
    RuleScoutBundle,
    FindingProvenance,
    ValidationFinding,
    ValidationSummary,
    ValidationReport,
)

__all__ = [
    "SemanticReviewStatus",
    "CachedShape",
    "CacheLookupResult",
    "TechnicalGateResult",
    "GeneratedShapeResult",
    "TriageCategory",
    "CacheStatus",
    "ValidationStatus",
    "PropertyPathSummary",
    "PatternCard",
    "TwinIndex",
    "AttachedDefinition",
    "TriagedRule",
    "ScoutMatch",
    "RuleScoutBundle",
    "FindingProvenance",
    "ValidationFinding",
    "ValidationSummary",
    "ValidationReport",
]
