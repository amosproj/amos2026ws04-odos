"""Reprocessing a stored Rule JSON 3.0 extraction offline: the raw model answers kept in its report go through the
current parsing, checks, correction guards and merge again. No request is sent and nothing is paid. A stored Rule JSON
2.0 run is refused (`StoredRunMismatch`): its answers are in a format ODOS no longer reads.

The result is a new artifact, marked as such (`_generation.reprocessing`): it keeps the model, prompt version and token
counts of the stored answers, which were generated with that prompt, and names the run they come from. The original
`rules.json` and report are only read.
"""

from __future__ import annotations

import json

from odos.llm.bedrock import BedrockConfig, BedrockRequestError, BedrockResponse
from odos.llm.document_extraction import plan_chunks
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
        self.started: set[int] = set()
        self.mismatch: str | None = None  # a failed part is isolated by `extract_document`; this ends the reprocessing

    # which stored answer a request may get: an answer is replayed only for the kind of request it was given for
    MODES = {"initial": {"initial"}, "json_repair": {"json_repair"}, "verify": {"verify"}, "correction": {"correction", "feedback"}}

    @staticmethod
    def kind(user: str, history) -> str:
        from odos.rule_json import prompt as prompt3
        from odos.rule_json import verification
        if user.startswith(verification.HEADER):
            return "verify"
        if not history:
            return "initial"
        return "correction" if user.startswith(prompt3.CORRECTION_HEADER) or user.startswith("The rule set you returned") else "json_repair"

    def converse(self, system: str, user: str, *, history=None, **_) -> BedrockResponse:
        kind = self.kind(user, history)
        if kind == "initial":  # a new part: the one whose target the request carries (parts may be requested in another order)
            structure = _target_structure(user) or [{}]
            root = structure[0].get("id") if isinstance(structure[0], dict) else None
            known = [i for i, (target, _) in enumerate(self.parts) if target == root and i not in self.started]
            self.part = known[0] if known else next((i for i in range(len(self.parts)) if i not in self.started), self.part + 1)
            self.started.add(self.part)
            self.round = 0
        if not 0 <= self.part < len(self.parts):
            raise StoredRunMismatch("more parts were requested than the stored run has")
        target, rounds = self.parts[self.part]
        if kind == "initial":
            if f'"{target}"' not in user:
                self.mismatch = f"the request does not belong to the stored part {target}"
            elif self.inputs[self.part] is not None and not _texts(_target_structure(user)) <= self.inputs[self.part]:
                self.mismatch = f"the text of part {target} is not the text its stored answer was given for"
        if self.mismatch:
            raise StoredRunMismatch(self.mismatch)
        # the next stored answer of this part, if it was given for this kind of request (a run stored before the source
        # check existed has none for it)
        if self.round >= len(rounds) or rounds[self.round].get("mode", kind) not in self.MODES[kind]:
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


def _selected_groups(scoped: dict, report: dict) -> dict:
    """The groups of selected (or sampled) provisions of a stored run, built again from the selection the run recorded.
    Their IDs are hashes of the provisions they hold, so a group is found again only if it holds the same provisions."""
    selection = report.get("selection") if isinstance(report.get("selection"), dict) else {}
    ids = [a["id"] for a in selection.get("sampleArticles") or [] if isinstance(a, dict) and isinstance(a.get("id"), str)]
    if not ids:
        return {}
    from odos.llm.sampling import sample_groups
    try:
        groups = sample_groups(scoped, {}, {}, max(1, (len(ids) + 3) // 4), selected_ids=ids)[0]
    except Exception:  # noqa: BLE001 - a selection the document no longer holds: the caller reports the mismatch
        return {}
    if selection.get("articleIds"):
        for index, group in enumerate(groups):
            group.kind = "selected_provisions"
            group.path[0]["title"] = f"Selected provisions, group {index + 1}"
    return {g.id: g for g in groups}


def reprocess(report: dict, legal_json: dict, generation: dict | None = None) -> ExtractionResult:
    """The extraction of `report` (a `rule_extraction_report.json` of `extract_document`) computed again from its stored
    answers. `generation` is the `_generation` of the original `rules.json`, for its model and generation time."""
    if report.get("ruleJsonVersion") != "3.0":
        raise StoredRunMismatch("the stored run is not a Rule JSON 3.0 extraction; Rule JSON 2.0 runs can no longer be reprocessed")
    stored = [c["targetId"] for c in report.get("chunks", [])]
    scoped, planned = plan_chunks(legal_json, None)
    by_id = {c.id: c for c in planned}
    if any(t not in by_id for t in stored):  # a run of selected provisions: its parts are groups of them
        groups = _selected_groups(scoped, report)
        by_id.update(groups)
        planned = [*planned, *groups.values()]
    if not stored or any(t not in by_id for t in stored) or len(set(stored)) < len(stored):
        raise StoredRunMismatch("the Legal JSON does not contain the parts of the stored run")
    generation = generation or {}
    first = next((c["report"] for c in report["chunks"] if "report" in c), {})
    config = BedrockConfig(model_id=first.get("modelId") or generation.get("modelId") or BedrockConfig.model_id,
                           region=first.get("region") or generation.get("region") or BedrockConfig.region)
    calls = report.get("maxModelCallsPerChunk", 1)
    client = StoredAnswers(report, config)
    from odos.rule_json.extraction import extract_document
    from odos.rule_json.vocabulary import Vocabulary
    given = report.get("vocabularyDeclarations") or {}
    vocabulary = Vocabulary(given.get("entities") or {}, given.get("facts") or {}, ["stored run"])
    # in document order, whatever order the run stored its parts in: the stored answers are found by their target
    result = extract_document(legal_json, client=client, max_workers=1, vocabulary=vocabulary,
                              max_model_calls=calls if calls in (1, 3) else 1, planned_chunks=[c for c in planned if c.id in set(stored)])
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
    if isinstance(report.get("selection"), dict):  # what the run was asked to extract stays with the result
        result.generation["selection"] = result.report["selection"] = report["selection"]
    return result
