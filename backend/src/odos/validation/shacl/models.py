"""SHACL-specific data contracts of the ODOS 08C validation layer (shape cache, SHACL generation, technical gate).

Engine-independent contracts (twin index, triage, findings, report) live in `odos.validation.shared.models`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from odos.validation.shared.models import CacheStatus

SemanticReviewStatus = Literal["pending_review", "approved", "rejected"]


class CachedShape(BaseModel):
    """Approved or pending SHACL shape stored in the shape cache (never entity values)."""

    shapeId: str
    ruleId: str
    ruleSha256: str
    requiredPaths: list[str] = Field(default_factory=list)
    patternHash: str
    shaclTurtle: str
    reviewStatus: SemanticReviewStatus = "pending_review"
    reviewer: str | None = None
    notes: str | None = None

    @property
    def verified(self) -> bool:
        """Whether a result of this shape may count as a verdict. The Technical Gate alone never verifies a shape: it cannot
        see the rule. Temporary baseline: today only the approval of a named person counts. An automatic semantic
        verification is meant to take over here; nothing else in the pipeline asks for a person."""
        return self.reviewStatus == "approved" and bool(self.reviewer and self.reviewer.strip())


class CacheLookupResult(BaseModel):
    """Routing decision returned by Stage 3 Cache & Reuse Judge."""

    status: CacheStatus
    matchedShape: CachedShape | None = None
    overlapRatio: float = 0.0
    reason: str


class TechnicalGateResult(BaseModel):
    """Outcome of automated Stage 4 Technical Gate checks."""

    passed: bool
    syntaxValid: bool
    metaShaclValid: bool
    dryRunValid: bool = False
    targetCount: int = 0
    errors: list[str] = Field(default_factory=list)


class GeneratedShapeResult(BaseModel):
    """Outcome of Stage 4 LLM SHACL synthesis + Technical Gate retry loop."""

    success: bool
    checkable: bool = True
    shaclTurtle: str | None = None
    requiredPaths: list[str] = Field(default_factory=list)
    reasoning: str | None = None
    unitCheck: str | None = None
    attempts: int = 0
    inputTokens: int = 0
    outputTokens: int = 0
    gateResult: TechnicalGateResult | None = None
    attemptLogs: list[dict] = Field(default_factory=list)
    error: str | None = None
