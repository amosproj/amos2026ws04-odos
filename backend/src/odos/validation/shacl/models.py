"""SHACL-specific data contracts of the ODOS 08C validation layer (shape cache, SHACL generation, technical gate).

Engine-independent contracts (twin index, triage, findings, report) live in `odos.validation.shared.models`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from odos.validation.shared.models import CacheStatus, FactReading, ShapeVerification

SemanticReviewStatus = Literal["pending_review", "approved", "rejected"]


class ShapeEvidence(BaseModel):
    """What the automatic check of a shape rests on (`shape_verification`). It is stored with the shape, because every run compares the
    results with the rule again. No entity values: the examples are invented."""

    examples: list[dict[str, Any]] = Field(default_factory=list)  # written from the text of the rule
    objections: list[str] = Field(default_factory=list)  # examples in which the shape sees a violation and the text none, or the reverse
    disputed: list[int] = Field(default_factory=list)  # the numbers of these examples
    conditions: dict[str, str] = Field(default_factory=dict)  # what the shape notes as not recorded, but does not leave a violation open
    checked: bool = False  # False: the check has not been possible yet (for example no quota) and is tried again
    verified: bool = False
    reasons: list[str] = Field(default_factory=list)
    reading: dict[str, Any] | None = None
    prefixes: dict[str, str] = Field(default_factory=dict)  # of the paths in `reading`
    facts: list[FactReading] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    tests: int = 0
    violations: int = 0

    def summary(self) -> ShapeVerification | None:
        return ShapeVerification(verified=self.verified, tests=self.tests, violations=self.violations, reasons=self.reasons,
                                 facts=self.facts) if self.checked else None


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
    evidence: ShapeEvidence | None = None

    @property
    def approved(self) -> bool:
        """Approved by a named person."""
        return self.reviewStatus == "approved" and bool(self.reviewer and self.reviewer.strip())

    @property
    def verified(self) -> bool:
        """Whether a result of this shape may count as a verdict: a person approved it, or it agreed with the logic of the rule in every
        test (`shape_verification`). In the second case each result is compared with the rule once more (`shacl_executor`). The
        Technical Gate alone never verifies a shape: it cannot see the rule."""
        return self.approved or (self.reviewStatus != "rejected" and self.evidence is not None and self.evidence.verified)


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
    examples: list[dict[str, Any]] = Field(default_factory=list)  # the independent examples, for the check of the shape
    objections: list[str] = Field(default_factory=list)  # `shape_examples.opposites`
    disputed: list[int] = Field(default_factory=list)
    refusalFinal: bool = True
    """Whether "the twin cannot answer this rule" may be kept for later runs. False if it came after a failed or a usable shape, or although
    the model itself had found the data."""
