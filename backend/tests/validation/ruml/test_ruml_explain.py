"""Values for the explanation of a result (explain.py): the converter's record of what each leaf reads and computes, the
explain request, the parsing of the engine's answer, and the deciding node when an exception is undecided."""

from __future__ import annotations

import json
from fractions import Fraction

from odos.validation.ruml.convert import APPLICABILITY_PATH, convert_rule
from odos.validation.ruml.engine import EngineRequest, parse_response
from odos.validation.ruml.explain import (
    engine_values,
    explain_document,
    explain_requests,
    explained_terms,
    leaf_explanations,
    number_display,
)
from odos.validation.ruml.numeric import AREA, DATE, DEFAULT_POLICY, DIMENSIONLESS, LENGTH
from odos.validation.ruml.report import derive_status

from .test_ruml_engine_integration import RULE, run
from .test_ruml_report import respond, with_exception, WHEN


def test_numbers_are_shown_exactly_in_readable_units():
    assert number_display(Fraction(4_190_000), DEFAULT_POLICY[LENGTH]) == ("4.19", False, "m")
    assert number_display(Fraction(64_400_000_000), DEFAULT_POLICY[AREA]) == ("644", False, "m²")
    assert number_display(Fraction(7), DEFAULT_POLICY[DIMENSIONLESS]) == ("7", False, None)
    assert number_display(Fraction(10, 3), DEFAULT_POLICY[DIMENSIONLESS]) == ("3.333333", True, None)  # no finite decimal
    assert number_display(Fraction(0), DATE) == ("1970-01-01", False, "date")


def test_the_converter_records_terms_and_comparisons_but_not_in_the_document(spec_rules):
    conv = convert_rule(spec_rules, RULE)
    leaves = [n for n in conv.nodes.values() if n.comparisons]
    assert leaves, "a numeric rule has comparisons"
    terms = explained_terms(conv)
    assert terms and all(t.expression and t.expression.endswith(": null)") for t in terms)
    # the document the status is computed from is unchanged by the explanation: nothing of it is in the document
    assert "terms" not in json.dumps(conv.document) and "comparisons" not in json.dumps(conv.document)


def test_the_explain_request_reads_the_engines_values_from_its_node_reasons(spec_rules):
    conv = convert_rule(spec_rules, RULE)
    terms = explained_terms(conv)
    doc = explain_document(conv, terms)
    assert doc is not None and doc["rulemap"]["nodes"]["1"]["children"] == [str(i + 2) for i in range(len(terms))]
    (probe,) = explain_requests(conv, terms, [EngineRequest("r@o", "00000000-0000-4000-8000-000000000000", conv.document, {})])
    assert probe.case_id == "r@o#explain" and probe.document is doc or probe.document == doc
    results = {"1": {"status": "undefined", "reason": "AND"}}
    for i, _ in enumerate(terms):
        reason = "the expression yielded a non-boolean value: " + ("null" if i == 0 else str(1_000_000 * (i + 1)))
        results[f"1.{i + 1}"] = {"status": "undefined", "reason": reason}
    line = json.dumps({"caseId": "r@o#explain", "op": "evaluate", "valid": True, "error": None, "issues": [], "inputIssues": [],
                       "status": "undefined", "result": {"$format": "RUML-Result", "evaluation": {"mode": "complete", "results": results}}})
    values = engine_values(terms, parse_response(line, "r@o#explain"))
    assert values[terms[0].expression] is None  # the engine could not compute it: unknown, never 0
    assert all(values[t.expression] == 1_000_000 * (i + 1) for i, t in enumerate(terms) if i)
    shown, leaves = leaf_explanations(conv, values)
    assert any(v.source == "engine" and v.value is None for v in shown.values())
    assert leaves and all(set(leaf.terms) <= set(shown) for leaf in leaves)
    # without an answer, nothing is invented
    shown, _ = leaf_explanations(conv, None)
    assert all(v.value is None for v in shown.values() if v.source != "rule")


def test_an_undecided_exception_is_never_named_as_the_reason(spec_rules):
    """Applicability is false and a not_applicable exception is undecided: NOT_APPLICABLE either way. The deciding node
    is the applicability, not the exception (which might not apply at all)."""
    conv = with_exception(spec_rules, "r-5.2.2", {"when": WHEN, "effect": "not_applicable"})
    (ch,) = conv.plan["changes"]
    own = [p for p in conv.plan["applicability"] if p != ch["applies"] and not ch["applies"].startswith(p + ".")]
    if not own:
        import pytest
        pytest.skip("the rule has no applicability condition of its own")
    status, path, explanation = derive_status(conv, respond(conv, {ch["applies"]: "undefined", own[0]: "false"}))
    assert status == "NOT_APPLICABLE"
    assert path == APPLICABILITY_PATH and "applicability is false" in explanation


def test_the_real_engine_reports_the_values_of_a_calculation(engine, spec_rules, binding, twin03):
    result = run(spec_rules, twin03, binding, engine)
    evaluated = [r for r in result.records if r.engineResponseSha256]
    assert evaluated and all(r.explainResponseSha256 for r in evaluated)
    values = [t for r in evaluated for t in r.terms.values() if t.source == "engine" and t.value is not None]
    assert values, "the engine computed term values"
