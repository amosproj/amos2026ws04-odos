"""The part of the system prompt every document shares, which Bedrock's prompt cache keeps, and the tokens a cached prompt costs
(`prompt.shared_length`, `BedrockClient.converse`)."""

from __future__ import annotations

from dataclasses import replace

from odos.llm.extraction import prompt, verification
from odos.llm.extraction.replay import reprocess
from odos.llm.extraction.runner import extract_document

from .test_v3_extraction import LEGAL, Fake, answers_by_part


# ── the shared part ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_everything_before_the_vocabulary_is_the_same_for_every_document_of_a_kind():
    other = {**LEGAL, "id": "another", "title": "Another standard"}
    first, second = prompt.system_prompt(LEGAL, "entities: seil"), prompt.system_prompt(other, "entities: matte, halle")
    at = prompt.shared_length(first)
    assert at == prompt.shared_length(second) and first[:at] == second[:at] and first[at:] != second[at:]
    assert first[at:].startswith(prompt.VOCABULARY_HEADER) and "seil" not in first[:at]
    assert at > 0.75 * len(first)  # most of it: what the runs of all documents share
    assert prompt.shared_length(verification.SYSTEM) == len(verification.SYSTEM)  # the source check has no vocabulary


def test_every_request_of_a_run_says_what_it_shares():
    seen = []

    class Recording(Fake):
        def converse(self, system, user, history=None, cache_until=None, **more):
            seen.append(system[:cache_until])
            return super().converse(system, user, history, **more)
    extract_document(LEGAL, client=Recording(answers_by_part()), max_workers=1)
    assert len(seen) > 1 and len(set(seen)) == 1 and seen[0]


# ── cost ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_report_says_what_came_from_the_cache_and_a_replay_keeps_it():
    class Cached(Fake):
        def converse(self, *args, **more):
            return replace(super().converse(*args, **more), input_tokens=1000, cache_read_tokens=700, cache_write_tokens=100)
    result = extract_document(LEGAL, client=Cached(answers_by_part()), max_workers=1)
    calls = result.report["modelCalls"]
    for place in (result.report, result.generation):
        assert (place["inputTokens"], place["cacheReadTokens"], place["cacheWriteTokens"]) == (1000 * calls, 700 * calls, 100 * calls)
    again = reprocess(result.report, LEGAL, result.generation)
    assert (again.report["inputTokens"], again.report["cacheReadTokens"]) == (1000 * calls, 700 * calls)
