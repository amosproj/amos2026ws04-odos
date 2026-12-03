"""Reprocessing a stored extraction offline: the raw model answers kept in its report go through the current parsing,
repair and checks again. No request is sent and nothing is paid.

The result is a new artifact, marked as such (`_generation.reprocessing`): it keeps the model, prompt version and token
counts of the stored answers, which were generated with that prompt, and names the run they come from. The original
`rules.json` and report are only read.
"""

from __future__ import annotations

import json

from odos.llm.bedrock import BedrockConfig, BedrockRequestError, BedrockResponse
from odos.llm.document_extraction import extract_document, plan_chunks
from odos.llm.rule_extraction import ExtractionResult, _walk


class StoredRunMismatch(ValueError):
    """The Legal JSON does not produce the parts of the stored run, so its answers cannot be assigned."""


class StoredAnswers:
    """A client that replays the stored answers of one run, part by part and round by round, in their original order.
    A request without history starts the next part; a correction request gets the part's next stored answer, or fails
    like a request that was never answered."""

    def __init__(self, report: dict, config: BedrockConfig):
        self.config = config
        self.parts = [(c["targetId"], [r for r in c.get("report", {}).get("rounds", []) if "rawResponse" in r])
                      for c in report["chunks"]]
        # the text each stored answer was given for (target and context): an answer is only replayed against it
        self.inputs = [_texts(c.get("report", {}).get("inputDocument", {}).get("structure")) for c in report["chunks"]]
        self.part, self.round = -1, 0
        self.mismatch: str | None = None  # a failed part is isolated by `extract_document`; this ends the reprocessing

    def converse(self, system: str, user: str, *, history=None, **_) -> BedrockResponse:
        if not history:
            self.part, self.round = self.part + 1, 0
        target, rounds = self.parts[self.part]
        if f'"{target}"' not in user:
            self.mismatch = f"the request does not belong to the stored part {target}"
        elif not history and self.inputs[self.part] is not None and not _texts(_target_structure(user)) <= self.inputs[self.part]:
            self.mismatch = f"the text of part {target} is not the text its stored answer was given for"
        if self.mismatch:
            raise StoredRunMismatch(self.mismatch)
        if self.round >= len(rounds):
            raise BedrockRequestError("no stored answer for this request")
        answer = rounds[self.round]
        self.round += 1
        return BedrockResponse(answer["rawResponse"], answer.get("stopReason") or "end_turn", answer.get("inputTokens", 0),
                               answer.get("outputTokens", 0), None, self.config.model_id)


def _texts(structure) -> set[tuple] | None:
    """(element ID, type, text, table rows) of every node of `structure`."""
    if not isinstance(structure, list):
        return None
    return {(n.get("id"), n.get("type"), n.get("text"), json.dumps(n.get("rows"), ensure_ascii=False)) for n in _walk(structure)}


def _target_structure(user: str):
    try:
        return json.loads(user.split("\n", 1)[1])["target"]["structure"]
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def reprocess(report: dict, legal_json: dict, generation: dict | None = None) -> ExtractionResult:
    """The extraction of `report` (a `rule_extraction_report.json` of `extract_document`) computed again from its stored
    answers. `generation` is the `_generation` of the original `rules.json`, for its model and generation time."""
    stored = [c["targetId"] for c in report.get("chunks", [])]
    _, planned = plan_chunks(legal_json, None)
    by_id = {c.id: c for c in planned}
    if not stored or any(t not in by_id for t in stored) or len(set(stored)) < len(stored):
        raise StoredRunMismatch("the Legal JSON does not contain the parts of the stored run")
    generation = generation or {}
    first = next((c["report"] for c in report["chunks"] if "report" in c), {})
    config = BedrockConfig(model_id=first.get("modelId") or generation.get("modelId") or BedrockConfig.model_id,
                           region=first.get("region") or generation.get("region") or BedrockConfig.region)
    calls = report.get("maxModelCallsPerChunk", 1)
    client = StoredAnswers(report, config)
    result = extract_document(legal_json, client=client, max_workers=1,
                              max_model_calls=calls if calls in (1, 3) else 1, planned_chunks=[by_id[t] for t in stored])
    if client.mismatch:
        raise StoredRunMismatch(client.mismatch)
    version = first.get("promptVersion") or generation.get("promptVersion")
    for chunk in result.report["chunks"]:
        if "report" in chunk:
            chunk["report"]["promptVersion"] = version
    marker = {"modelCalls": 0, "note": "Stored answers parsed and checked again; no request was sent. The prompt version, "
                                       "model and token counts are those of the stored answers.",
              "sourceRunId": report.get("runId"), "sourceGeneratedAt": generation.get("generatedAt"),
              "storedAnswers": sum(len(rounds) for _, rounds in client.parts)}
    result.generation.update({"promptVersion": version, "reprocessing": marker})
    result.report["reprocessing"] = marker
    return result
