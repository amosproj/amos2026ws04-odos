"""The LLM input of a technical standard (fictional content)."""

import pytest
from technical_standard_synthetic import (NOTE, REFERENCE_TEXT, REQUIREMENT, REQUIREMENT_TEXT, TABLE, TABLE_ROWS, TERM, TERM_ID, nodes,
                                          standard_legal_json)

from odos.llm.inputs.artifacts import build_inputs


@pytest.fixture(scope="module")
def legal(tmp_path_factory) -> dict:
    return standard_legal_json(tmp_path_factory.mktemp("standard"))


def test_the_llm_input_keeps_everything_a_requirement_can_come_from(legal):
    _, effective, report = build_inputs(legal)
    kept = nodes(effective)
    assert kept[REQUIREMENT]["text"] == REQUIREMENT_TEXT
    assert kept[TABLE]["rows"] == TABLE_ROWS
    assert kept[TERM_ID]["type"] == "definition" and kept[TERM_ID]["title"] == TERM
    assert kept["doc/c-2/txt-2"]["text"] == REFERENCE_TEXT  # the normative reference
    assert kept["doc/annex-a"]["classification"] == "informative" and kept["doc/annex-b"]["classification"] == "normative"
    assert NOTE in kept and kept[REQUIREMENT]["pages"] == [5]
    assert not {"doc/foreword", "doc/bibliography", "doc/index"} & set(kept)
    assert {"doc/foreword", "doc/bibliography", "doc/index"} <= {r["id"] for r in report["reduction"]["removed"]}
    assert "doc/foreword" in nodes(legal)  # the Legal JSON itself is unchanged


def test_other_document_types_keep_units_with_these_type_names():
    law = {"schemaVersion": "2.0", "id": "law", "documentType": "de_legislation",
           "structure": [{"id": "law/introduction", "type": "introduction", "text": "Text."}]}
    assert nodes(build_inputs(law)[1]).keys() == {"law/introduction"}
