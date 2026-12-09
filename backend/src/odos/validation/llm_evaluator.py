"""Backward-compatible import path: `odos.validation.llm_evaluator` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.llm_evaluator import (
    LlmVerdict,
    LlmConfidence,
    LLM_EVAL_SYSTEM_PROMPT,
    CitedEntity,
    LlmEvaluationResult,
    RuleEvaluator,
    extract_entity_evidence,
    BedrockRuleEvaluator,
    llm_eval_to_finding,
)

__all__ = [
    "LlmVerdict",
    "LlmConfidence",
    "LLM_EVAL_SYSTEM_PROMPT",
    "CitedEntity",
    "LlmEvaluationResult",
    "RuleEvaluator",
    "extract_entity_evidence",
    "BedrockRuleEvaluator",
    "llm_eval_to_finding",
]
