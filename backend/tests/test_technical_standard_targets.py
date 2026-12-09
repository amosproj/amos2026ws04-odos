"""How a technical standard is divided into extraction targets (fictional content)."""

import pytest
from technical_standard_synthetic import INFORMATIVE, nodes, standard_legal_json

from odos.llm import document_extraction as dx
from odos.llm.bedrock import BedrockConfig
from odos.llm.rule_extraction import _walk


@pytest.fixture(scope="module")
def legal(tmp_path_factory) -> dict:
    return standard_legal_json(tmp_path_factory.mktemp("standard"))


def owned_text(chunks) -> list[str]:
    return [n["id"] for c in chunks for n in _walk(c.target["structure"]) if n.get("text") or n.get("rows")]


def with_text(document) -> list[str]:
    return [i for i, n in nodes(document).items() if n.get("text") or n.get("rows")]


def test_a_small_standard_is_sent_one_target_per_top_level_unit(legal):
    scoped, chunks = dx.plan_chunks(legal)
    assert [c.id for c in chunks] == ["doc/c-1", "doc/c-2", "doc/c-3", "doc/c-4", "doc/annex-a", "doc/annex-b"]
    assert owned_text(chunks) == with_text(scoped)


@pytest.mark.parametrize("budget", [1, 60, 120, 250])
def test_a_large_unit_is_divided_without_losing_repeating_or_reordering_text(legal, monkeypatch, budget):
    monkeypatch.setattr(dx, "STANDARD_TARGET_TOKEN_BUDGET", budget)
    scoped, chunks = dx.plan_chunks(legal)
    assert owned_text(chunks) == with_text(scoped)
    assert len({c.id for c in chunks}) == len(chunks)
    for chunk in chunks:
        request, _ = dx.prepare_chunk(legal, chunk, BedrockConfig())
        assert set(nodes(request.target_document)) == set(nodes(chunk.target))
    annex = next(c for c in chunks if INFORMATIVE in nodes(c.target))
    assert nodes(annex.target)["doc/annex-a"]["classification"] == "informative"  # the status travels with every part
    if budget == 1:
        assert len(chunks) > 6


def test_a_selected_clause_stays_the_scope(legal, monkeypatch):
    monkeypatch.setattr(dx, "STANDARD_TARGET_TOKEN_BUDGET", 60)
    _, chunks = dx.plan_chunks(legal, ["doc/c-4/c-4_1"])
    assert owned_text(chunks) == [i for i in with_text(legal) if i.startswith("doc/c-4/c-4_1/")]
