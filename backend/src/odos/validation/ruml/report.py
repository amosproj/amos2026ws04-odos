"""RUML results -> ODOS statuses, evaluation evidence and the shared `ValidationReport` (Issue #145, phases 1 and 2).

The status of a rule for an object is derived from the engine-evaluated child nodes of the rulemap, never from the root
alone (feasibility condition C1). `derive_status` reads the node results named in `Conversion.plan` and combines them in
the order Rule JSON 3.0 (proposal §4.6) gives the effects of exceptions:

    1. an applying `not_applicable` exception             -> NOT_APPLICABLE
    2. applicability (scopes, `when`) false / unknown     -> NOT_APPLICABLE / UNKNOWN_APPLICABILITY
    3. an applying `review` exception                      -> REVIEW
    4. the requirement in force (`require`, or an applying `replace`), OR an applying `alternative`
       -> must: COMPLIANT / NON_COMPLIANT; must_not: NON_COMPLIANT / COMPLIANT (true means the forbidden state);
          should(_not): RECOMMENDATION_MET / NOT_MET; may: PERMITTED_USED / NOT_USED; unknown -> UNKNOWN, REVIEW

When every exception's condition is decided, the status is read directly from engine nodes: the decided exception
flags, 1.1 (applicability) and 1.2 (requirement; for must_not / should_not its child, the forbidden state). No Kleene
operator is recomputed in Python. Only when an exception's condition node is undefined is it taken both ways (every
combination of undecided exceptions, the §4.6 rule and the oracle's `_outcome` enumeration, which RUML's Kleene
operators cannot express): the status stands if all combinations agree, otherwise it is UNKNOWN_APPLICABILITY (only
NOT_APPLICABLE vs an unknown applicability) or UNKNOWN. That enumeration recombines engine node values with Kleene
AND / OR; it evaluates no expression. Exceptions on single nodes (derogations with a `node` target) are encoded in Kleene logic
inside the tree instead: sound, but a correlated case may be UNKNOWN where the oracle decides.

REVIEW ("a person must decide") is not a RUML value: a node is REVIEW if the engine left it `undefined` and it is a
`judgement`/`unresolved` leaf or has a REVIEW child, the Kleene reading of REVIEW in Rule JSON 3.0 (REVIEW beats unknown,
`false` in AND and `true` in OR beat REVIEW). A reference to another rule's applicability passes REVIEW on as unknown.

ODOS statuses (the shared four-value contract is unchanged; only statuses it can state faithfully are projected):

    COMPLIANT -> pass;  NON_COMPLIANT -> fail;  NOT_APPLICABLE -> not_applicable
    UNKNOWN_APPLICABILITY, UNKNOWN -> needs_data
    REVIEW, NEEDS_REVIEW (unsupported construct) -> needs_data, explanation starting with "Needs review" (undecided,
        never a pass, a failure or not applicable)
    RECOMMENDATION_MET / NOT_MET, PERMITTED_USED / NOT_USED -> no shared status (None). The rule applies, so
        not_applicable would be false, and a `should` / `may` is neither a pass nor a failure of a mandatory requirement.
        These records keep their RUML status and are reported separately (`RumlValidationResult.advisory`), as Rule JSON
        3.0 §4.6 requires ("reported separately"), until the shared contract has a status for them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

import itertools

from odos.validation.ruml.convert import APPLICABILITY_PATH, REQUIREMENT_PATH, Conversion
from odos.validation.ruml.engine import EngineResponse
from odos.validation.ruml.errors import EngineProtocolError
from odos.validation.ruml.explain import LeafExplanation, TermValue
from odos.validation.shared.models import FindingProvenance, ValidationFinding, ValidationStatus

RumlStatus = Literal["COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY", "UNKNOWN", "REVIEW",
                     "RECOMMENDATION_MET", "RECOMMENDATION_NOT_MET", "PERMITTED_USED", "PERMITTED_NOT_USED", "NEEDS_REVIEW"]

TO_VALIDATION_STATUS: dict[str, ValidationStatus | None] = {
    "COMPLIANT": "pass",
    "NON_COMPLIANT": "fail",
    "NOT_APPLICABLE": "not_applicable",
    "UNKNOWN_APPLICABILITY": "needs_data",
    "UNKNOWN": "needs_data",
    "REVIEW": "needs_data",
    "RECOMMENDATION_MET": None,  # advisory: no faithful shared status; reported separately
    "RECOMMENDATION_NOT_MET": None,
    "PERMITTED_USED": None,
    "PERMITTED_NOT_USED": None,
    "NEEDS_REVIEW": "needs_data",
}

MODAL = {"must": ("COMPLIANT", "NON_COMPLIANT"), "must_not": ("NON_COMPLIANT", "COMPLIANT"),
         "should": ("RECOMMENDATION_MET", "RECOMMENDATION_NOT_MET"),
         "should_not": ("RECOMMENDATION_NOT_MET", "RECOMMENDATION_MET"),
         "may": ("PERMITTED_USED", "PERMITTED_NOT_USED")}

EXPLANATIONS = {
    "COMPLIANT": "The requirement holds.",
    "NON_COMPLIANT": "The requirement is violated.",
    "UNKNOWN": "Needs data: the requirement cannot be decided from the twin.",
    "UNKNOWN_APPLICABILITY": "Needs data: whether the rule applies cannot be decided from the twin.",
    "REVIEW": "Needs review: a person must decide (judgement, unresolved wording, a review exception or an ambiguous "
              "derogation).",
    "RECOMMENDATION_MET": "Recommendation (should) met. Advisory: not a pass of a mandatory requirement; reported "
                          "separately from the mandatory findings.",
    "RECOMMENDATION_NOT_MET": "Recommendation (should) not met. Advisory: not a failure of a mandatory requirement; "
                              "reported separately from the mandatory findings.",
    "PERMITTED_USED": "Permission (may) used. Advisory: a permission is never a failure; reported separately.",
    "PERMITTED_NOT_USED": "Permission (may) not used. Advisory: a permission is never a failure; reported separately.",
}


class NodeTrace(BaseModel):
    path: str
    role: str
    label: str
    status: str
    reason: str | None = None
    pointer: str | None = None
    src: list[str] = Field(default_factory=list)
    expression: str | None = None
    operator: str | None = None  # AND / OR / NOT_AND / NOT_OR of an operator node; None for a leaf


class InputIssue(BaseModel):
    source: Literal["binding", "engine"]
    datapoint: str | None = None
    fact: str | None = None
    code: str | None = None
    message: str
    item: int | None = None


class EngineProvenance(BaseModel):
    """The engine build that produced a result (phase 4). `verified`: the binary's SHA-256 matched its build provenance
    file; `unverified`: no provenance file (local development) -- then only the binary hash is known."""

    status: Literal["verified", "unverified"]
    reason: str | None = None
    binarySha256: str
    cliVersion: str | None = None
    cliSourceSha256: str | None = None
    cargoLockSha256: str | None = None
    engineCrate: str | None = None
    engineVersion: str | None = None
    engineChecksum: str | None = None
    rustc: str | None = None
    target: str | None = None
    toolchainImage: str | None = None
    toolchainImageDigest: str | None = None


class RumlEvaluationRecord(BaseModel):
    """Everything needed to audit one rule-object result: rule, document, inputs, node trace and engine evidence."""

    ruleId: str
    objectId: str
    twinType: str | None = None
    entity: str | None = None
    status: RumlStatus
    validationStatus: ValidationStatus | None  # None: advisory, no faithful status in the shared contract
    decidingNodePath: str | None = None
    explanation: str
    src: list[str] = Field(default_factory=list)
    ruleSha256: str
    rumlDocumentId: str | None = None
    rumlDocumentSha256: str | None = None
    evaluationMode: Literal["complete"] = "complete"
    evaluationId: str | None = None
    rootStatus: str | None = None
    nodes: list[NodeTrace] = Field(default_factory=list)
    inputs: dict = Field(default_factory=dict)
    inputEvidence: dict = Field(default_factory=dict)
    inputIssues: list[InputIssue] = Field(default_factory=list)
    unsupported: list[dict] = Field(default_factory=list)
    engineResponseSha256: str | None = None
    converterVersion: str
    mappingId: str | None = None  # the external twin mapping the inputs were read with (phase 3)
    mappingSha256: str | None = None
    engine: EngineProvenance | None = None  # set on results the engine produced (phase 4)
    # explanation only, never used for the status (explain.py): the twin object's name, the inputs as the engine received
    # them in readable units, the terms of the leaves with the values the engine computed in a separate explain request
    objectName: str | None = None
    inputValues: dict = Field(default_factory=dict)
    terms: dict[str, TermValue] = Field(default_factory=dict)
    leaves: list[LeafExplanation] = Field(default_factory=list)
    explainResponseSha256: str | None = None
    explainNote: str | None = None


def check_operators(conv: Conversion, nodes: dict[str, str], case_id: str) -> None:
    """Verification only, deliberately redundant: every operator node must be the Kleene AND / OR / NOT_AND / NOT_OR
    of its children, as the engine reported them. The status is read from engine nodes; this check makes sure those
    nodes are internally consistent (an engine or transport defect otherwise). It evaluates no leaf."""
    for path, info in conv.nodes.items():
        if info.operator is None:
            continue
        kids = [nodes[c] for c in info.children]
        value = kleene_and(kids) if info.operator in ("AND", "NOT_AND") else kleene_or(kids)
        if info.operator.startswith("NOT_"):
            value = {"true": "false", "false": "true"}.get(value, value)
        if nodes[path] != value:
            raise EngineProtocolError(f"{case_id}: node {path} {nodes[path]!r} is not {info.operator}({', '.join(kids)})")


def kleene_or(values: list[str]) -> str:
    if "true" in values:
        return "true"
    if "undefined" in values:
        return "undefined"
    return "false"


def kleene_and(values: list[str]) -> str:
    if "false" in values:
        return "false"
    if "undefined" in values:
        return "undefined"
    return "true"


T, F, U, R = "T", "F", "U", "R"  # true, false, unknown, REVIEW


def _k_and(vals: list[str]) -> str:
    return F if F in vals else R if R in vals else U if U in vals else T


def _k_or(vals: list[str]) -> str:
    return T if T in vals else R if R in vals else U if U in vals else F


def node_values(conv: Conversion, statuses: dict[str, str]) -> dict[str, str]:
    """Engine status per node path -> T / F / U / R, with REVIEW derived bottom-up from the review leaves."""
    out: dict[str, str] = {}
    for path in sorted(conv.nodes, key=lambda p: -p.count(".")):
        st = statuses[path]
        if st == "true":
            out[path] = T
        elif st == "false":
            out[path] = F
        else:
            info = conv.nodes[path]
            if any(conv.nodes[c].role == "cases-undecided" and out[c] in (U, R) for c in info.children):
                out[path] = U  # a `cases` whose case is undecided is unknown (Rule JSON 3.0), never REVIEW
                continue
            review = info.review is not None or any(out[c] == R for c in info.children)
            out[path] = R if review and info.role != "ref-applicability" else U
    return out


def derive_status(conv: Conversion, response: EngineResponse) -> tuple[RumlStatus, str, str]:
    """(status, deciding node path, explanation) from the child nodes; checks that the engine result is consistent."""
    nodes = response.node_statuses
    missing = set(conv.nodes) - set(nodes)
    if missing:
        raise EngineProtocolError(f"{response.case_id}: complete mode must evaluate every node; no result for {sorted(missing)}")
    if any(nodes[p] not in ("true", "false", "undefined") for p in conv.nodes):
        raise EngineProtocolError(f"{response.case_id}: a node status other than true/false/undefined")
    check_operators(conv, nodes, response.case_id)
    val = node_values(conv, nodes)
    plan = conv.plan
    changes = plan["changes"]
    applies = [val[ch["applies"]] for ch in changes]
    open_ = [i for i, a in enumerate(applies) if a in (U, R)]
    outcomes: dict[str, tuple[str, str]] = {}
    if not open_:
        status, path = _direct(conv, val, [ch for ch, a in zip(changes, applies) if a == T])
        outcomes[status] = (status, path)
    for combo in itertools.product([True, False], repeat=len(open_)) if open_ else ():
        flags = [a == T for a in applies]
        for i, v in zip(open_, combo):
            flags[i] = v
        status, path = _outcome(plan, val, [ch for ch, f in zip(changes, flags) if f])
        # the deciding node of a status is the one of the combination in which no undecided exception applies (the last
        # one): it holds without assuming any of them, so "an exception makes it not applicable" is never said of an
        # exception that is undecided
        if status not in outcomes or not any(combo):
            outcomes[status] = (status, path)
    if len(outcomes) == 1:
        status, path = next(iter(outcomes.values()))
        explanation = EXPLANATIONS.get(status, "")
        if status == "NOT_APPLICABLE":
            explanation = ("The rule does not apply to this object (an exception makes it not applicable)."
                           if path != APPLICABILITY_PATH else "The rule does not apply to this object (applicability is false).")
        if status == "REVIEW" and path != REQUIREMENT_PATH:
            origin = next((ch["origin"] for ch in changes if ch["applies"] == path), None)
            explanation = f"Needs review: {origin} applies; a person must decide." if origin else explanation
    else:
        undecided = ", ".join(changes[i]["origin"] for i in open_)
        names = ", ".join(sorted(outcomes))
        if set(outcomes) <= {"NOT_APPLICABLE", "UNKNOWN_APPLICABILITY"} or (
                "NOT_APPLICABLE" in outcomes and len(outcomes) == 2 and any(s.startswith("UNKNOWN") for s in outcomes)):
            status, path = "UNKNOWN_APPLICABILITY", APPLICABILITY_PATH
            explanation = f"Needs data: whether the rule applies depends on undecided exceptions ({undecided}): {names}."
        else:
            status, path = "UNKNOWN", REQUIREMENT_PATH
            explanation = f"Needs data: the result depends on undecided exceptions ({undecided}): {names}."
    _check_consistent(conv, nodes, status, response.case_id)
    return status, path, explanation  # type: ignore[return-value]


def _direct(conv: Conversion, val: dict[str, str], active: list[dict]) -> tuple[str, str]:
    """Every exception decided: the engine's own nodes give the status. 1.1 contains NOT_OR(the not_applicable
    exceptions), which is true here; 1.2 contains the replacement and the alternatives with their decided conditions."""
    plan = conv.plan
    na = next((ch for ch in active if ch["effect"] == "not_applicable"), None)
    if na:
        return "NOT_APPLICABLE", na["applies"]
    applicable = val[APPLICABILITY_PATH]
    if applicable == F:
        return "NOT_APPLICABLE", APPLICABILITY_PATH
    if applicable in (U, R):
        return "UNKNOWN_APPLICABILITY", APPLICABILITY_PATH
    review = next((ch for ch in active if ch["effect"] == "review"), None)
    if review:
        return "REVIEW", review["applies"]
    if plan["modality"] in ("must_not", "should_not"):
        (state,) = conv.nodes[REQUIREMENT_PATH].children  # 1.2 = NOT_AND(forbidden state)
        value = val[state]
    else:
        value = val[REQUIREMENT_PATH]
    yes, no = MODAL[plan["modality"]]
    if value == T:
        return yes, REQUIREMENT_PATH
    if value == F:
        return no, REQUIREMENT_PATH
    return ("REVIEW" if value == R else "UNKNOWN"), REQUIREMENT_PATH


def _outcome(plan: dict, val: dict[str, str], active: list[dict]) -> tuple[str, str]:
    """One combination of applying exceptions -> (status, deciding node path); §4.6 order."""
    na = next((ch for ch in active if ch["effect"] == "not_applicable"), None)
    if na:
        return "NOT_APPLICABLE", na["applies"]
    applicable = _k_and([val[p] for p in plan["applicability"]])
    if applicable == F:
        return "NOT_APPLICABLE", APPLICABILITY_PATH
    if applicable in (U, R):
        return "UNKNOWN_APPLICABILITY", APPLICABILITY_PATH
    replaced = [ch for ch in active if ch["effect"] == "replace"]
    review = next((ch for ch in active if ch["effect"] == "review"), None)
    if review or len(replaced) > 1:
        return "REVIEW", review["applies"] if review else REQUIREMENT_PATH
    require = val[replaced[0]["require"]] if replaced else val[plan["base"]]
    value = _k_or([require] + [val[ch["require"]] for ch in active if ch["effect"] == "alternative"])
    yes, no = MODAL[plan["modality"]]
    if value == T:
        return yes, REQUIREMENT_PATH
    if value == F:
        return no, REQUIREMENT_PATH
    return ("REVIEW" if value == R else "UNKNOWN"), REQUIREMENT_PATH


def _check_consistent(conv: Conversion, nodes: dict[str, str], status: str, case_id: str) -> None:
    """The Kleene nodes 1.1 / 1.2 must not contradict the assembled status (a converter or engine defect otherwise)."""
    app, req = nodes[APPLICABILITY_PATH], nodes[REQUIREMENT_PATH]
    negative = conv.plan["modality"] in ("must_not", "should_not")
    if app == "false" and status != "NOT_APPLICABLE":
        raise EngineProtocolError(f"{case_id}: applicability is false but the status is {status}")
    if app == "true" and status in ("NOT_APPLICABLE", "UNKNOWN_APPLICABILITY"):
        raise EngineProtocolError(f"{case_id}: applicability is true but the status is {status}")
    if app == "true" and status in MODAL[conv.plan["modality"]]:
        holds = (status == MODAL[conv.plan["modality"]][0]) != negative
        # 1.2 is the Kleene reading; the §4.6 enumeration may decide where it is undefined, never the opposite way
        if req != "undefined" and req != ("true" if holds else "false"):
            raise EngineProtocolError(f"{case_id}: requirement node is {req} but the status is {status}")


def node_traces(conv: Conversion, response: EngineResponse | None) -> list[NodeTrace]:
    out = []
    for path, info in sorted(conv.nodes.items(), key=lambda kv: [int(p) for p in kv[0].split(".")]):
        out.append(NodeTrace(path=path, role=info.role, label=info.label,
                             status=response.node_statuses.get(path, "missing") if response else "not_evaluated",
                             reason=response.node_reasons.get(path) if response else None,
                             pointer=info.pointer, src=list(info.src), expression=info.expression, operator=info.operator))
    return out


def to_finding(record: RumlEvaluationRecord, rule_text: str | None) -> ValidationFinding:
    if record.validationStatus is None:
        raise ValueError(f"{record.status} has no status in the shared report contract; report it as advisory")
    observed = None
    if record.nodes:
        by_path = {n.path: n.status for n in record.nodes}
        observed = f"applicability (1.1) = {by_path.get(APPLICABILITY_PATH)}, requirement (1.2) = {by_path.get(REQUIREMENT_PATH)}"
        if "1.3" in by_path:
            observed += f", no person needed (1.3) = {by_path['1.3']}"
        if record.inputIssues:
            messages = list(dict.fromkeys(i.message for i in record.inputIssues))  # one fact read by several datapoints
            observed += f"; {len(messages)} input issue(s): " + "; ".join(messages[:3])
    elif record.unsupported:
        observed = "not evaluated: " + "; ".join(u["reason"] for u in record.unsupported[:3])
    return ValidationFinding(
        id=f"ruml:{record.ruleId}:{record.objectId}",
        ruleId=record.ruleId,
        title=(rule_text or record.ruleId)[:160],
        citation=None,
        status=record.validationStatus,
        explanation=record.explanation,
        observed=observed,
        expected=rule_text,
        provenance=FindingProvenance(elementIds=list(record.src), focusNodeIri=record.objectId,
                                     resultPath=record.decidingNodePath, shapeId=record.rumlDocumentId),
    )
