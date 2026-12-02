"""Rule JSON from a technical standard: validity, traceability and informative sources (fictional content; the model is faked)."""

import pytest
from technical_standard_synthetic import (EDITION, IDENTIFIER, INFORMATIVE, NORMATIVE_ANNEX, NOTE, REQUIREMENT, RULES, TABLE, FakeModel,
                                          nodes, rule, standard_legal_json)

from odos.llm import document_extraction as dx
from odos.llm.rule_extraction import rule_validator


@pytest.fixture(scope="module")
def legal(tmp_path_factory) -> dict:
    return standard_legal_json(tmp_path_factory.mktemp("standard"))


@pytest.mark.parametrize("budget", [60, 4_000])
def test_extracted_rules_are_valid_traceable_and_informative_sources_are_flagged(legal, monkeypatch, budget):
    monkeypatch.setattr(dx, "STANDARD_TARGET_TOKEN_BUDGET", budget)
    result = dx.extract_document(legal, client=FakeModel(*RULES), max_workers=1)
    by_element = {r["source"]["elements"][0]["elementId"]: r for r in result.rules}
    assert set(by_element) == {REQUIREMENT, TABLE, NOTE, INFORMATIVE, NORMATIVE_ANNEX}
    for element, record in by_element.items():
        assert not list(rule_validator().iter_errors(record))
        source = record["source"]
        assert source["documentId"] == legal["id"] and source["documentTitle"] == IDENTIFIER
        assert source["documentVersion"] == EDITION  # from the Legal JSON, not from the model
        assert source["citation"] and source["elements"][0]["pdfPages"] == nodes(legal)[element]["pages"]
        assert record["review"]["status"] == "draft"
    flagged = {e for e, r in by_element.items() if any("informative text" in a for a in r["review"].get("ambiguities", []))}
    assert flagged == {NOTE, INFORMATIVE}


def test_informative_context_is_not_flagged(legal):
    record = rule("context", REQUIREMENT, 37)
    record["source"]["elements"].append({"elementId": NOTE, "role": "context"})
    result = dx.extract_document(legal, client=FakeModel(record), max_workers=1)
    assert not any("informative text" in a for a in result.rules[0]["review"].get("ambiguities", []))
