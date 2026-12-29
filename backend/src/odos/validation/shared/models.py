"""Pydantic data contracts for the ODOS 08C validation layer.

Output report types (`ValidationReport`, `ValidationFinding`, `ValidationStatus`)
deliberately mirror `frontend/src/demo/RuleValidationResults.tsx` so backend
validation results plug directly into the existing UI without translation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TriageCategory = Literal["shacl_candidate", "qualitative_review", "skip"]
CacheStatus = Literal["exact_hit", "near_match", "miss"]
ValidationStatus = Literal["pass", "fail", "needs_data", "not_applicable"]
UndecidedReason = Literal[
    "unverified_shape", "missing_value", "unusable_value", "not_evaluated", "condition_not_recorded",
    "refused_shape", "execution_failed", "target_query_failed", "rule_open", "recommendation", "shape_contradicts_rule"]
"""Why a SHACL run gave no verdict (see `shacl.shacl_executor`)."""


class PropertyPathSummary(BaseModel):
    """One distinct 1..3-hop predicate path observed from a Twin class."""

    path: str
    hopCount: int = Field(ge=1, le=3)
    datatypes: list[str] = Field(default_factory=list)
    sampleValues: list[str] = Field(default_factory=list)


class PatternCard(BaseModel):
    """Collapsed structural signature of one RDF/IFC entity group (Stage 0 / S1)."""

    classIri: str
    classLabel: str
    instanceCount: int = Field(ge=1)
    paths: list[PropertyPathSummary] = Field(default_factory=list)
    sampleEntityIri: str
    sampleTurtle: str
    patternHash: str


class TwinIndex(BaseModel):
    """Complete structural pattern index of one uploaded Digital Twin."""

    twinName: str
    sourceFormat: Literal["turtle", "json-ld", "json"]
    tripleCount: int = Field(ge=0)
    patternCards: list[PatternCard] = Field(default_factory=list)
    allPaths: list[str] = Field(default_factory=list)


class AttachedDefinition(BaseModel):
    """Normative definition (e.g. MBO § 2) attached to referencing rules."""

    ruleId: str
    term: str
    text: str
    citation: str | None = None


class TriagedRule(BaseModel):
    """One Rule JSON 2.0 record after Stage 1 triage and definition lookup."""

    ruleId: str
    ruleSha256: str
    category: TriageCategory
    reason: str
    citation: str | None = None
    summary: str
    attachedDefinitions: list[AttachedDefinition] = Field(default_factory=list)
    queryTerms: list[str] = Field(default_factory=list)
    rawRule: dict


class ScoutMatch(BaseModel):
    """Ranked PatternCard match returned by Stage 2 Hybrid RAG Scout."""

    patternCard: PatternCard
    score: float
    matchedTerms: list[str] = Field(default_factory=list)


class RuleScoutBundle(BaseModel):
    """Compact rule + Top-k PatternCard bundle passed to Cache Judge / LLM Generator."""

    triagedRule: TriagedRule
    matches: list[ScoutMatch] = Field(default_factory=list)
    candidatePaths: list[str] = Field(default_factory=list)
    combinedPatternHash: str


class FactReading(BaseModel):
    """Where the twin records a fact of the rule, as the check of the shape took it."""

    fact: str
    records: str = ""  # what the properties literally say
    recorded: bool = False  # exactly this fact, not only something similar
    difference: str = ""  # a case in which the recorded values and the fact differ


class ShapeVerification(BaseModel):
    """How a generated shape was compared with the logic of its rule (`shacl.shape_verification`)."""

    verified: bool
    tests: int = 0
    violations: int = 0
    reasons: list[str] = Field(default_factory=list)  # why it is not verified
    facts: list[FactReading] = Field(default_factory=list)


class FindingProvenance(BaseModel):
    """Dual provenance linking a validation finding back to PDF + BIM entity IRI."""

    pdfPages: list[int] = Field(default_factory=list)
    elementIds: list[str] = Field(default_factory=list)
    focusNodeIri: str | None = None
    resultPath: str | None = None
    shapeId: str | None = None
    cacheStatus: CacheStatus | None = None
    targetCount: int | None = None
    matchedEntityIris: list[str] = Field(default_factory=list)
    shaclTurtle: str | None = None
    shapeVerified: bool | None = None  # `CachedShape.verified` when the shape ran; None: no shape was run
    unverifiedViolation: bool = False  # an unverified shape reported a violation: a hint to check, not non-compliance
    undecidedReasons: list[UndecidedReason] = Field(default_factory=list)
    undecidedEntityIris: list[str] = Field(default_factory=list)  # targets whose data did not allow a decision
    notApplicableEntityIris: list[str] = Field(default_factory=list)  # objects the rule certainly does not apply to
    verification: ShapeVerification | None = None


class ValidationFinding(BaseModel):
    """Single compliance finding compatible with `frontend/src/demo/RuleValidationResults.tsx`."""

    id: str
    ruleId: str
    title: str
    citation: str | None = None
    status: ValidationStatus
    explanation: str
    observed: str | None = None
    expected: str | None = None
    provenance: FindingProvenance | None = None


class ValidationSummary(BaseModel):
    """Aggregate rule-level counts for one compliance validation run."""

    totalRules: int = 0
    totalFindings: int = 0
    passed: int = Field(default=0, alias="pass")
    failed: int = Field(default=0, alias="fail")
    needsData: int = Field(default=0, alias="needs_data")
    notApplicable: int = Field(default=0, alias="not_applicable")
    cacheHits: int = 0
    llmGenerated: int = 0
    unverifiedViolations: int = 0  # of `needs_data`: rules for which an unverified shape reported a violation

    model_config = {"populate_by_name": True}


class ValidationReport(BaseModel):
    """Top-level report returned by the 08C validation pipeline."""

    schemaVersion: Literal["1.0"] = "1.0"
    source: Literal["demo", "evaluator"] = "evaluator"
    twinName: str
    ruleSourceName: str
    summary: ValidationSummary = Field(default_factory=ValidationSummary)
    findings: list[ValidationFinding] = Field(default_factory=list)
