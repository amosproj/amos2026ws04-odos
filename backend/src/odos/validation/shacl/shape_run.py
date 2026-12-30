"""One run of a cached or new shape on the twin, in a process of its own.

A shape that was harmless when it was written can still run forever on another twin of the same structure, so the technical gate alone does not
protect the server. The processor time of a run is limited. When it is used up, the rule stays undecided and the run goes on. The shape is
kept: that it was too slow for this twin says nothing against its meaning.
"""

from __future__ import annotations

import logging
from typing import Any

from rdflib import Graph

from odos.validation.shacl.isolated import Overloaded, run_isolated
from odos.validation.shacl.models import CachedShape
from odos.validation.shacl.rule_reading import NotReadable
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule, undecided_run
from odos.validation.shacl.shape_verification import expected_results
from odos.validation.shacl.twin_transfer import as_payload, from_payload
from odos.validation.shared.models import CacheStatus, ValidationFinding

logger = logging.getLogger(__name__)

TIME_LIMIT_S = 60.0


def run_shape(shape: CachedShape, rule: dict[str, Any], twin: Graph, cache_status: CacheStatus) -> list[ValidationFinding]:
    """Every result of an automatically verified shape is compared with the rule."""
    payload = {"twin": as_payload(twin), "shape": shape.model_dump(mode="json"), "rule": rule, "cacheStatus": cache_status}
    try:
        return [ValidationFinding.model_validate(f) for f in run_isolated(_run, payload, TIME_LIMIT_S)]
    except TimeoutError:
        why = f"The SHACL shape needed more than {TIME_LIMIT_S:.0f} s on this twin and was stopped, so the rule was not checked."
    except Overloaded:
        why = "The server was too busy to finish the check of this rule. Start the validation again."
    except RuntimeError as exc:
        why = f"The check of this rule ended unexpectedly ({exc}). Start the validation again."
    logger.warning("shape %s of rule %s: %s", shape.shapeId, shape.ruleId, why)
    return [undecided_run(rule, why, shape.shaclTurtle, shape_id=shape.shapeId, cache_status=cache_status)]


def _run(payload: dict[str, Any]) -> list[dict[str, Any]]:
    twin, shape, rule = from_payload(payload["twin"]), CachedShape.model_validate(payload["shape"]), payload["rule"]
    verified, expected, evidence = shape.verified, None, shape.evidence
    summary = evidence.summary() if evidence and not shape.approved else None
    if verified and not shape.approved and evidence is not None:
        try:
            expected = expected_results(rule, evidence.reading or {}, evidence.prefixes, evidence.classes, twin)
        except NotReadable as exc:
            verified, summary = False, summary and summary.model_copy(update={"verified": False, "reasons": [f"The logic of the rule could not be evaluated on this twin: {exc}."]})
    findings = execute_shacl_for_rule(twin, shape.shaclTurtle, rule, shape_id=shape.shapeId, cache_status=payload["cacheStatus"], shape_verified=verified,
                                      expected=expected, verification=summary, settled_conditions=evidence.conditions if evidence else None)
    return [f.model_dump(mode="json") for f in findings]
