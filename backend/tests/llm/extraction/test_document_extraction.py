"""Provision ownership, reference isolation, failure retention and the run report of a Rule JSON 3.0 extraction.
Merging, renaming and the correction budget are tested in `rule_json_v3`."""

import copy
import json
import threading
from dataclasses import replace

import pytest

from odos.llm.bedrock import BedrockConfig, BedrockUnavailableError
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.inputs.common import walk
from odos.llm.extraction.runner import extract_document, finalize
from test_rule_extraction import ABS1, LEGAL, answer, model_rule

PAR1 = "doc/teil-1/par-1"
PAR2 = "doc/teil-1/par-2"


class SequenceClient:
    """Answers in order (an exception is raised); records every request."""

    def __init__(self, *answers):
        self.config, self.answers, self.calls = BedrockConfig(), list(answers), []

    def converse(self, system, user, **kwargs):
        self.calls.append(user)
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def other_rule():
    return model_rule("par-2-abs-1", PAR2 + "/abs-1", None)


def test_plan_is_ordered_collapses_overlap_and_preserves_a_narrow_selection():
    _, chunks = plan_chunks(LEGAL, ["doc/teil-1", PAR1])
    assert [c.id for c in chunks] == [PAR1, PAR2]
    _, narrow = plan_chunks(LEGAL, [ABS1])
    assert [c.id for c in narrow] == [PAR1]
    assert ABS1 in {n["id"] for n in walk(narrow[0].target["structure"])}
    assert PAR1 + "/abs-2" not in {n["id"] for n in walk(narrow[0].target["structure"])}


def test_annex_and_container_text_are_not_silently_skipped():
    legal = copy.deepcopy(LEGAL)
    legal["structure"][0]["text"] = "Scope outside a provision."
    legal["structure"].append({"id": "doc/annex", "type": "annex", "text": "Annex text."})
    _, chunks = plan_chunks(legal)
    assert [c.id for c in chunks] == ["doc/teil-1", PAR1, PAR2, "doc/annex"]
    assert chunks[0].kind == chunks[-1].kind == "non_provision"
    assert len(list(walk(chunks[0].target["structure"]))) == 1


def referenced_legal():
    legal = copy.deepcopy(LEGAL)
    legal["structure"][0]["children"][0]["children"][0]["text"] += " Siehe § 2 Abs. 1 und § 99."
    legal["structure"][0]["children"][1]["children"][0]["text"] += " Siehe § 88."
    return legal


def test_only_direct_references_are_context_not_extraction_targets():
    legal = referenced_legal()
    _, chunks = plan_chunks(legal, [PAR1])
    req, findings = prepare_chunk(legal, chunks[0], BedrockConfig())
    payload = json.loads(req.user.split("\n", 1)[1])
    refs = payload["context"]["referencedProvisions"]
    assert [r["elementId"] for r in refs] == [PAR2 + "/abs-1"]
    assert any(f["citation"] == "§ 99" and f["status"] == "unresolved" for f in findings)
    assert not any("88" in f.get("citation", "") for f in findings)
    assert PAR2 not in {n["id"] for n in walk(req.target_document["structure"])}


def test_external_references_and_context_over_budget_are_reported(monkeypatch):
    legal = referenced_legal()
    legal["structure"][0]["children"][0]["children"][0]["text"] += " Nach § 2 BGB."
    _, chunks = plan_chunks(legal, [PAR1])
    monkeypatch.setattr("odos.llm.extraction.request_context.CONTEXT_TOKEN_BUDGET", 1)
    monkeypatch.setattr("odos.llm.extraction.request_context.OUTLINE_RESERVE", 0)
    req, findings = prepare_chunk(legal, chunks[0], BedrockConfig())
    assert not json.loads(req.user.split("\n", 1)[1])["context"]["referencedProvisions"]
    assert any("budget" in f.get("reason", "") for f in findings)
    assert any("External" in f.get("reason", "") for f in findings)


def test_one_failed_chunk_does_not_prevent_later_chunks_from_running(tmp_path):
    client = SequenceClient(BedrockUnavailableError("offline"), answer(other_rule()))
    result = extract_document(LEGAL, client=client, max_workers=1, runs_dir=tmp_path)
    assert len(result.rules) == 1
    assert result.report["partial"]
    assert result.report["integration"]["failedChunks"] == [PAR1]
    assert result.report["chunks"][1]["status"] == "completed"


def test_all_transport_failures_raise_and_progress_remains_available(tmp_path):
    client = SequenceClient(BedrockUnavailableError("offline"), BedrockUnavailableError("offline"))
    with pytest.raises(BedrockUnavailableError):
        extract_document(LEGAL, client=client, max_workers=1, runs_dir=tmp_path)
    progress = json.loads(next(tmp_path.glob("*/progress.json")).read_text())
    assert len(progress["chunks"]) == 2
    assert all(c["status"] == "failed" for c in progress["chunks"])


def test_a_rule_about_text_given_only_as_context_is_set_aside_with_its_reason_and_does_not_cover_the_target():
    result = extract_document(referenced_legal(), client=SequenceClient(answer(other_rule())), element_ids=[PAR1])
    assert result.rules == [] and result.report["integration"]["contextOnlyRules"] == [{"chunkIndex": 0, "ruleIds": ["par-2-abs-1"]}]
    [aside] = result.rejected
    assert aside["kind"] == "context" and aside["candidate"]["id"] == "par-2-abs-1" and "only given as background" in aside["reasons"][0]
    counts = result.generation["counts"]
    assert (counts["proposed"], counts["rejected"], counts["setAside"]) == (1, 0, 1)  # it is valid, only not this part's
    assert result.generation["coverage"]["sentencesCited"] == 0


def test_only_a_rule_whose_wording_stands_in_the_background_is_set_aside():
    facts = {"pruefer.beauftragt": {"label": "vom Betreiber beauftragt", "type": "boolean"}}
    record = {"id": "r-1", "type": "requirement", "modality": "must", "subject": "pruefer", "text": "Prüfer handeln im Auftrag des Betreibers.",
              "require": {"fact": "pruefer.beauftragt"}, "src": ["doc/teil-1/par-1/abs-3"]}
    target = {"doc/teil-2/par-3", "doc/teil-2/par-3/abs-1"}
    def kept(src):
        data = {"entities": {"pruefer": {"label": "Prüfer"}}, "facts": facts, "scopes": [], "rules": [{**record, "src": src}]}
        part, rejected, _ = finalize(data, data["rules"], "doc/teil-2/par-3", 0, target, None, {"doc/teil-1/par-1/abs-3"})
        return [r["id"] for r in part.rules], [r["id"] for r in rejected]
    assert kept(["doc/teil-1/par-1/abs-3"]) == ([], ["r-1"])
    assert kept(["doc/teil-2/par-3/abs-1", {"element": "doc/teil-1/par-1/abs-3", "role": "definition"}]) == (["r-1"], [])
    # an element the document does not have is a wrong citation, which the source check of the rule reports
    assert kept(["doc/teil-2/par-33/abs-1"]) == (["r-1"], [])


def test_a_rule_set_aside_is_no_reason_for_a_second_request():
    client = SequenceClient(answer(model_rule(), other_rule()))
    result = extract_document(LEGAL, client=client, element_ids=[ABS1], max_model_calls=2)
    assert len(result.rules) == 1 and [(r["id"], r["kind"]) for r in result.rejected] == [("par-2-abs-1", "context")]
    assert len(client.calls) == 1 and result.generation["counts"]["setAside"] == 1


def test_a_truncated_answer_of_an_element_without_parts_marks_its_part_partial_and_asks_to_select_less():
    client = SequenceClient(replace(answer(model_rule()), stop_reason="max_tokens"))
    result = extract_document(LEGAL, client=client, element_ids=[ABS1])
    assert len(client.calls) == 1  # one element without children: nothing to divide, no second request
    assert result.report["integration"]["partialChunks"] == [PAR1]
    assert "smaller part" in result.report["chunks"][0]["actionRequired"]
    assert result.report["chunks"][0]["recovery"]["status"] == "not_possible"
    assert result.report["partial"] is True


def test_a_truncated_answer_is_never_used_and_its_part_is_extracted_again_divided_once():
    client = SequenceClient(replace(answer(model_rule()), stop_reason="max_tokens"), answer(model_rule()),
                            answer(model_rule("par-1-abs-2", PAR1 + "/abs-2", None)))
    result = extract_document(LEGAL, client=client, element_ids=[PAR1])
    assert len(client.calls) == 3
    cut, *replacements = result.report["chunks"]
    assert (cut["targetId"], cut["status"], cut["ruleCount"]) == (PAR1, "superseded", 0)
    assert cut["recovery"]["replacedBy"] == [c["targetId"] for c in replacements] and len(replacements) == 2
    assert [c["recoveryOf"] for c in replacements] == [PAR1, PAR1]
    assert [c["status"] for c in replacements] == ["completed", "completed"]
    # the parts own disjoint text: the first § 1 with Absatz 1, the second Absatz 2
    assert [(c["plan"]["roots"], c["plan"]["exclude"]) for c in replacements] == [([PAR1], [PAR1 + "/abs-2"]), ([PAR1 + "/abs-2"], [])]
    targets = [{n["id"] for n in walk(json.loads(call.split("\n", 1)[1])["target"]["structure"])} for call in client.calls[1:]]
    assert ABS1 in targets[0] and PAR1 + "/abs-2" not in targets[0] and ABS1 not in targets[1]
    assert sorted(r["id"] for r in result.rules) == ["par-1-abs-1", "par-1-abs-2"]  # the cut-off answer added nothing
    integration = result.report["integration"]
    assert integration["partialChunks"] == [] and integration["recovery"]["targets"] == 2
    assert result.report["sourceCoverage"]["processed"]["notProcessed"] == []
    assert result.report["sourceCoverage"]["semanticCompletenessVerified"] is False
    assert result.generation["extractionStatus"]["complete"] is True


def test_four_workers_overlap_wait_for_every_chunk_and_report_in_source_order(tmp_path):
    legal = copy.deepcopy(LEGAL)
    legal["structure"] = [{"id": "doc/part", "type": "part", "children": [
        {"id": f"doc/part/par-{i+1}", "type": "section", "marker": f"§ {i+1}", "children": [
            {"id": f"doc/part/par-{i+1}/abs-1", "type": "subsection", "text": "Abstand mindestens 3 m."}]}
        for i in range(5)]}]
    legal["sentences"] = []
    legal["footnotes"] = []

    class ConcurrentClient:
        config = BedrockConfig()

        def __init__(self):
            self.barrier = threading.Barrier(4)
            self.fifth_finished = threading.Event()
            self.lock = threading.Lock()
            self.active = self.peak = 0
            self.finished = []

        def converse(self, system, user, **kwargs):
            target = json.loads(user.split("\n", 1)[1])["target"]["structure"][0]["children"][0]["id"]
            index = int(target.rsplit("-", 1)[-1]) - 1
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
            try:
                if index < 4:
                    self.barrier.wait(timeout=5)  # A serial implementation cannot pass.
                if index == 0:
                    assert self.fifth_finished.wait(5)
                return answer(model_rule("same-local-id", target + "/abs-1", None))
            finally:
                with self.lock:
                    self.active -= 1
                    self.finished.append(index)
                if index == 4:
                    self.fifth_finished.set()

    client = ConcurrentClient()
    result = extract_document(legal, client=client, max_workers=4, runs_dir=tmp_path)
    assert client.peak == 4 and client.finished[0] != 0
    assert [e["index"] for e in result.report["chunks"]] == list(range(5))
    assert len({r["id"] for r in result.rules}) == 5  # the same local ID five times, made unique
    assert result.generation["workflow"]["maxWorkers"] == 4
    assert all(e["elapsedSeconds"] >= 0 and e["queueSeconds"] >= 0 for e in result.report["chunks"])
    assert len(list((tmp_path / result.report["runDirectory"].split("/", 1)[1]).glob("chunks/*/rules.json"))) == 5
