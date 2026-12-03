"""The extraction instructions of a technical standard (fictional content; the model is faked)."""

import pytest
from technical_standard_synthetic import FakeModel, standard_legal_json

from odos.llm.document_extraction import extract_document
from odos.llm.profiles import profile_for


@pytest.fixture(scope="module")
def legal(tmp_path_factory) -> dict:
    return standard_legal_json(tmp_path_factory.mktemp("standard"))


def test_technical_standards_get_their_own_instructions(legal):
    assert profile_for(legal).name == "technical_standard"
    assert profile_for({"legalSystem": "ts"}).name == "technical_standard"
    assert profile_for({"documentType": "something_else"}).name == "generic"
    model = FakeModel()
    extract_document(legal, client=model, max_workers=1)
    system = model.prompts[0][0]
    assert "DOCUMENT TYPE: technical standard" in system
    assert '"sollte"/"should"' in system and 'classification: "informative"' in system and "`rows`" in system
