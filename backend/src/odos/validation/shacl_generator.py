"""Backward-compatible import path: `odos.validation.shacl_generator` moved into `odos.validation.shared` / `odos.validation.shacl`.

Re-exports only; no logic lives here.
"""

from odos.validation.shacl.shacl_generator import (
    SH,
    SHACL_SYSTEM_PROMPT,
    run_technical_gate,
    build_shacl_user_prompt,
    ConverseClient,
    ShaclGenerator,
    BedrockShaclGenerator,
    UnconfiguredShaclGenerator,
)

__all__ = [
    "SH",
    "SHACL_SYSTEM_PROMPT",
    "run_technical_gate",
    "build_shacl_user_prompt",
    "ConverseClient",
    "ShaclGenerator",
    "BedrockShaclGenerator",
    "UnconfiguredShaclGenerator",
]
