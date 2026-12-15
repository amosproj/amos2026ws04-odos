"""Values for the explanation of a RUML result: what the leaves of a rule read and computed for one twin object.

The engine reports a status per node (true / false / undefined), not the numbers a comparison used. To show them, the
converter records for every leaf the terms it reads or computes (`convert.Term`: facts, constants of the rule,
arithmetic, `min` / `max`, aggregates) and the comparisons it makes. After the evaluation, the pipeline sends the same
engine one more request per evaluated object, the *explain request*: a document with the same datapoints and the same
inputs whose leaves are those terms, each `guard ? value : null`. The engine evaluates them like any leaf, and reports
the non-boolean value it got in the node's reason (`the expression yielded a non-boolean value: <JSON>`), which is read
here. A value the engine could not compute (a guard failed: missing input) is `null` and shown as unknown.

Nothing here decides a status: the explain request runs after the result is fixed, its answer is never compared with
or used for it, and a failed explain request only leaves the values out. Values are never computed in Python: a
number is the engine's integer, divided by the term's exact denominator and shown in the unit of its resolution."""

from __future__ import annotations

import datetime
import json
from decimal import Decimal, localcontext
from fractions import Fraction

from pydantic import BaseModel, Field

from odos.validation.ruml.convert import Comparison, Conversion, Term, uuid4_from
from odos.validation.ruml.engine import EngineRequest, EngineResponse
from odos.validation.ruml.numeric import ANGLE, AREA, DATE, DAYS, DIMENSIONLESS, LENGTH, TIME, Resolution

NON_BOOLEAN = "the expression yielded a non-boolean value: "
EXPLAIN_SUFFIX = "#explain"


class TermValue(BaseModel):
    """One term of a leaf with the value the engine computed for this object."""

    id: str
    label: str
    kind: str  # number | text
    source: str  # engine (computed in the explain request) | rule (a constant of the rule) | none (not asked)
    value: str | None = None  # exact decimal (number) or the text; None: unknown
    approximate: bool = False  # the exact value has no finite decimal; `value` is rounded to 6 decimals
    unit: str | None = None  # m, m², °, s, d, date; None: a plain number or a text


class ComparisonView(BaseModel):
    op: str
    left: str
    right: str


class LeafExplanation(BaseModel):
    """The terms (by id into `RumlEvaluationRecord.terms`) and comparisons of one leaf, by node path."""

    path: str
    terms: list[str] = Field(default_factory=list)
    comparisons: list[ComparisonView] = Field(default_factory=list)


def _unit(res: Resolution | None) -> str | None:
    if res is None:
        return None
    if res is DATE:
        return "date"
    if res is DAYS:
        return "d"
    return {LENGTH: "m", AREA: "m²", ANGLE: "°", TIME: "s"}.get(res.dim, None if res.dim == DIMENSIONLESS else res.label)


def _decimal(q: Fraction) -> tuple[str, bool]:
    """The exact decimal of q if it has one, else q rounded to 6 decimals (approximate)."""
    d = q.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    with localcontext() as ctx:
        ctx.prec = 50
        if d == 1:
            text = format(Decimal(q.numerator) / Decimal(q.denominator), "f")
            approx = False
        else:
            text = format((Decimal(q.numerator) / Decimal(q.denominator)).quantize(Decimal("0.000001")), "f")
            approx = True
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0", approx


def number_display(steps: Fraction, res: Resolution | None) -> tuple[str, bool, str | None]:
    """A value of `steps` resolution steps as (decimal text, approximate, unit)."""
    if res is DATE and steps.denominator == 1:
        day = datetime.date(1970, 1, 1) + datetime.timedelta(days=int(steps))
        return day.isoformat(), False, "date"
    if res is DAYS:
        text, approx = _decimal(steps)
        return text, approx, "d"
    q = steps * res.step if res is not None else steps
    text, approx = _decimal(q)
    return text, approx, _unit(res)


def explained_terms(conv: Conversion) -> list[Term]:
    """The distinct terms of the document's leaves that the engine can be asked for, in document order."""
    seen: dict[str, Term] = {}
    for info in conv.nodes.values():
        for t in info.terms:
            if t.expression is not None and t.expression not in seen:
                seen[t.expression] = t
    return list(seen.values())


def explain_document(conv: Conversion, terms: list[Term]) -> dict | None:
    """A RUML document with the datapoints of `conv.document` and one leaf per term under an AND root."""
    if conv.document is None or not terms:
        return None
    seed = f"{conv.document_sha256}:explain"
    nodes: dict[str, dict] = {"1": {"id": uuid4_from(f"{seed}:root"), "label": f"Werte von {conv.rule_id}", "operator": "AND",
                                    "children": [str(i + 2) for i in range(len(terms))]}}
    for i, t in enumerate(terms):
        nodes[str(i + 2)] = {"id": uuid4_from(f"{seed}:{i}"), "label": t.label[:200] or "Wert",
                             "capabilities": [{"id": "ruml:query", "payload": {"expression": t.expression}}]}
    meta = dict(conv.document["metadata"])
    meta.update({"id": uuid4_from(f"{seed}:document"), "title": f"{meta.get('title', conv.rule_id)} (explain)",
                 "comment": "Explain request: the values of the terms of the rule's leaves. Not used for any status."})
    return {**{k: v for k, v in conv.document.items() if k not in ("metadata", "rulemap")}, "metadata": meta,
            "rulemap": {"nodes": nodes}}


def explain_requests(conv: Conversion, terms: list[Term], requests: list[EngineRequest]) -> list[EngineRequest]:
    doc = explain_document(conv, terms)
    if doc is None:
        return []
    return [EngineRequest(r.case_id + EXPLAIN_SUFFIX, uuid4_from(f"{r.evaluation_id}:explain"), doc, r.inputs) for r in requests]


def engine_values(terms: list[Term], response: EngineResponse) -> dict[str, object]:
    """expression -> the value the engine computed (None: unknown). A node whose reason is not a value is left out."""
    out: dict[str, object] = {}
    if not response.valid:
        return out
    for i, t in enumerate(terms):
        reason = response.node_reasons.get(f"1.{i + 1}") or ""
        if response.node_statuses.get(f"1.{i + 1}") != "undefined" or not reason.startswith(NON_BOOLEAN):
            continue
        try:
            out[t.expression] = json.loads(reason[len(NON_BOOLEAN):])  # type: ignore[index]
        except json.JSONDecodeError:
            continue
    return out


def leaf_explanations(conv: Conversion, values: dict[str, object] | None) -> tuple[dict[str, TermValue], list[LeafExplanation]]:
    """The terms of all leaves with their values for one object (`values`: from `engine_values`; None: no explain
    request was answered) and, per leaf, which terms and comparisons it has."""
    terms: dict[tuple, TermValue] = {}
    leaves: list[LeafExplanation] = []
    for path, info in conv.nodes.items():
        if not info.terms and not info.comparisons:
            continue
        ids = []
        for t in info.terms:
            key = (t.label, t.expression, repr(t.constant))
            if key not in terms:
                terms[key] = _term_value(f"t{len(terms) + 1}", t, values)
            ids.append(terms[key].id)
        leaves.append(LeafExplanation(path=path, terms=list(dict.fromkeys(ids)),
                                      comparisons=[ComparisonView(op=c.op, left=c.left, right=c.right) for c in info.comparisons]))
    return {v.id: v for v in terms.values()}, leaves


def _term_value(tid: str, t: Term, values: dict[str, object] | None) -> TermValue:
    if t.expression is None:  # a constant of the rule
        if t.kind == "number" and isinstance(t.constant, Fraction):
            text, approx, unit = number_display(t.constant, t.resolution)
            return TermValue(id=tid, label=t.label, kind=t.kind, source="rule", value=text, approximate=approx, unit=unit)
        return TermValue(id=tid, label=t.label, kind=t.kind, source="rule", value=None if t.constant is None else str(t.constant))
    if values is None or t.expression not in values:
        return TermValue(id=tid, label=t.label, kind=t.kind, source="none", unit=_unit(t.resolution) if t.kind == "number" else None)
    raw = values[t.expression]
    if raw is None:
        return TermValue(id=tid, label=t.label, kind=t.kind, source="engine", unit=_unit(t.resolution) if t.kind == "number" else None)
    if t.kind == "number" and isinstance(raw, int) and not isinstance(raw, bool):
        text, approx, unit = number_display(Fraction(raw, t.den), t.resolution)
        return TermValue(id=tid, label=t.label, kind=t.kind, source="engine", value=text, approximate=approx, unit=unit)
    if t.kind == "text" and isinstance(raw, str):
        return TermValue(id=tid, label=t.label, kind=t.kind, source="engine", value=raw)
    return TermValue(id=tid, label=t.label, kind=t.kind, source="none")


__all__ = ["Comparison", "LeafExplanation", "TermValue", "engine_values", "explain_requests", "explained_terms",
           "leaf_explanations", "number_display"]
