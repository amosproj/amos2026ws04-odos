"""Backward compatibility and package boundaries of `odos.validation` (structural split into shared/ and shacl/)."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

import odos.validation as validation

PACKAGE_DIR = Path(validation.__file__).parent

PUBLIC_EXPORTS = [
    "AttachedDefinition",
    "BedrockRuleEvaluator",
    "BedrockShaclGenerator",
    "CacheLookupResult",
    "CachedShape",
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

# Former flat modules, now thin re-exports of their new homes in `shared/` and `shacl/`.
LEGACY_MODULES = {
    "models": ['AttachedDefinition', 'CacheLookupResult', 'CacheStatus', 'CachedShape', 'FindingProvenance', 'GeneratedShapeResult', 'PatternCard', 'PropertyPathSummary', 'RuleScoutBundle', 'ScoutMatch', 'SemanticReviewStatus', 'TechnicalGateResult', 'TriageCategory', 'TriagedRule', 'TwinIndex', 'ValidationFinding', 'ValidationReport', 'ValidationStatus', 'ValidationSummary'],
    "twin_indexer": ['ODOS_TWIN_NS', 'compute_pattern_hash', 'index_twin', 'load_twin_graph'],
    "triage_scout": ['SemanticScorer', 'canonical_rule_sha256', 'extract_definitions', 'load_rule_json', 'scout_patterns', 'triage_rule', 'triage_rules'],
    "semantic_review": ['build_needs_review_finding', 'build_qualitative_review_finding', 'build_skipped_finding'],
    "shacl_executor": ['SH', 'build_validation_report', 'count_shape_targets', 'execute_shacl_for_rule'],
    "shacl_generator": ['BedrockShaclGenerator', 'ConverseClient', 'SH', 'SHACL_SYSTEM_PROMPT', 'ShaclGenerator', 'UnconfiguredShaclGenerator', 'build_shacl_user_prompt', 'run_technical_gate'],
    "shape_cache": ['InMemoryShapeCache', 'PostgresShapeCache', 'ShapeCacheBackend', 'judge_cache_reuse'],
    "llm_evaluator": ['BedrockRuleEvaluator', 'CitedEntity', 'LLM_EVAL_SYSTEM_PROMPT', 'LlmConfidence', 'LlmEvaluationResult', 'LlmVerdict', 'RuleEvaluator', 'extract_entity_evidence', 'llm_eval_to_finding'],
    "pipeline": ['run_validation_pipeline'],
    "run_live_eval": ['DEFAULT_OUT_ROOT', 'DEFAULT_RULES', 'DEFAULT_TWIN', 'MBO_WINDOW_RULE', 'REPO_ROOT', 'main'],
}
NEW_HOMES = [
    "shared.models",
    "shared.report",
    "shared.twin_indexer",
    "shared.triage_scout",
    "shared.semantic_review",
    "shacl.models",
    "shacl.shacl_executor",
    "shacl.shacl_generator",
    "shacl.shape_cache",
    "shacl.llm_evaluator",
    "shacl.pipeline",
    "shacl.run_live_eval",
]


def test_package_root_keeps_its_public_exports() -> None:
    assert sorted(validation.__all__) == sorted(PUBLIC_EXPORTS)
    for name in PUBLIC_EXPORTS:
        assert hasattr(validation, name), name


@pytest.mark.parametrize("legacy", sorted(LEGACY_MODULES))
def test_legacy_module_paths_reexport_the_same_objects(legacy: str) -> None:
    module = importlib.import_module(f"odos.validation.{legacy}")
    homes = [importlib.import_module(f"odos.validation.{home}") for home in NEW_HOMES]
    for name in LEGACY_MODULES[legacy]:
        obj = getattr(module, name)
        assert any(getattr(home, name, None) is obj for home in homes), f"{legacy}.{name} is not re-exported"


def test_legacy_private_provenance_alias_and_cli_entry_point() -> None:
    from odos.validation.shacl import run_live_eval as new_cli
    from odos.validation import run_live_eval as old_cli
    from odos.validation.shacl_executor import _extract_rule_provenance
    from odos.validation.shared.report import extract_rule_provenance

    assert _extract_rule_provenance is extract_rule_provenance
    assert old_cli.main is new_cli.main
    assert old_cli.REPO_ROOT == new_cli.REPO_ROOT
    assert (new_cli.REPO_ROOT / "backend" / "src" / "odos").is_dir()


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def test_shared_modules_do_not_depend_on_shacl_ruml_or_legacy_paths() -> None:
    files = sorted((PACKAGE_DIR / "shared").glob("*.py"))
    assert files
    for path in files:
        for module in _imported_modules(path):
            if module == "odos.validation" or module.startswith("odos.validation."):
                assert module.startswith("odos.validation.shared"), f"{path.name} imports {module}"


@pytest.mark.parametrize(("engine", "other"), [("shacl", "ruml"), ("ruml", "shacl")])
def test_engines_do_not_depend_on_each_other(engine: str, other: str) -> None:
    for path in sorted((PACKAGE_DIR / engine).glob("*.py")):
        for module in _imported_modules(path):
            assert not module.startswith(f"odos.validation.{other}"), f"{engine}/{path.name} imports {module}"
