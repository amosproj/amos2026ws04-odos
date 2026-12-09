"""ODOS 08C Digital Twin Validation Layer (`odos.validation`)."""

from odos.validation.shacl.llm_evaluator import (
    BedrockRuleEvaluator,
    CitedEntity,
    LlmEvaluationResult,
    RuleEvaluator,
    extract_entity_evidence,
    llm_eval_to_finding,
)
from odos.validation.shacl.models import (
    CachedShape,
    CacheLookupResult,
    GeneratedShapeResult,
    TechnicalGateResult,
)
from odos.validation.shared.models import (
    AttachedDefinition,
    FindingProvenance,
    PatternCard,
    PropertyPathSummary,
    RuleScoutBundle,
    ScoutMatch,
    TriagedRule,
    TwinIndex,
    ValidationFinding,
    ValidationReport,
    ValidationSummary,
)
from odos.validation.shacl.pipeline import run_validation_pipeline
from odos.validation.shacl.shacl_executor import count_shape_targets, execute_shacl_for_rule
from odos.validation.shacl.shacl_generator import (
    BedrockShaclGenerator,
    ConverseClient,
    ShaclGenerator,
    UnconfiguredShaclGenerator,
    build_shacl_user_prompt,
    run_technical_gate,
)
from odos.validation.shacl.shape_cache import (
    InMemoryShapeCache,
    PostgresShapeCache,
    ShapeCacheBackend,
    judge_cache_reuse,
)
from odos.validation.shared.report import build_validation_report
from odos.validation.shared.triage_scout import (
    canonical_rule_sha256,
    extract_definitions,
    load_rule_json,
    scout_patterns,
    triage_rule,
    triage_rules,
)
from odos.validation.shared.twin_indexer import compute_pattern_hash, index_twin, load_twin_graph

__all__ = [
    "AttachedDefinition",
    "BedrockRuleEvaluator",
    "BedrockShaclGenerator",
    "CachedShape",
    "CacheLookupResult",
    "CitedEntity",
    "ConverseClient",
    "FindingProvenance",
    "GeneratedShapeResult",
    "InMemoryShapeCache",
    "LlmEvaluationResult",
    "PatternCard",
    "PostgresShapeCache",
    "PropertyPathSummary",
    "RuleEvaluator",
    "RuleScoutBundle",
    "ScoutMatch",
    "ShaclGenerator",
    "ShapeCacheBackend",
    "TechnicalGateResult",
    "TriagedRule",
    "TwinIndex",
    "UnconfiguredShaclGenerator",
    "ValidationFinding",
    "ValidationReport",
    "ValidationSummary",
    "build_shacl_user_prompt",
    "build_validation_report",
    "canonical_rule_sha256",
    "compute_pattern_hash",
    "count_shape_targets",
    "execute_shacl_for_rule",
    "extract_definitions",
    "extract_entity_evidence",
    "index_twin",
    "judge_cache_reuse",
    "llm_eval_to_finding",
    "load_rule_json",
    "load_twin_graph",
    "run_technical_gate",
    "run_validation_pipeline",
    "scout_patterns",
    "triage_rule",
    "triage_rules",
]
