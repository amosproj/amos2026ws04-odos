"""Offline LLM input V2 -> model request -> Rule JSON 3.0 schema/provenance regressions (no AWS calls)."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.errors import InvalidScopeError
from odos.rule_json.source_text import SourceText
from odos.llm.inputs.artifacts import write_input_artifacts
from odos.llm.extraction.runner import extract_document
from odos.rule_json.schemas import rule_validator


def legal_document(eu):
    kind, kept, removed = ("article", "10", "50") if eu else ("section", "6", "24")
    element = f"doc/{kind}-{kept}"
    text = "1 The clearance must be at least 3 m."
    return {"schemaVersion": "2.0", "id": "verordnung-2023-1230" if eu else "mbo",
            "title": "EU Machinery" if eu else "MUSTERBAUORDNUNG", "language": "en",
            "documentType": "eu_regulation" if eu else "de_legislation", "identifiers": {},
            "pageCount": 5, "frontMatter": [], "tableOfContents": [], "footnotes": [],
            "structure": [{"id": element, "type": kind, "number": kept, "nativeType": "Artikel" if eu else "Paragraph",
                           "marker": "Article " + kept, "text": text, "pages": [2]},
                          {"id": "excluded", "type": kind, "number": removed, "text": "Excluded material", "pages": [3]}],
            "sentences": [{"id": element + "/s1", "unitId": element,
                           "marker": {"elementId": element, "start": 0, "end": 1},
                           "ranges": [{"elementId": element, "start": 0, "end": len(text)}]}]}


class FakeModel:
    config = BedrockConfig()

    def __init__(self, src):
        self.src = src
        self.calls = []

    def converse(self, system, user, **kwargs):
        self.calls.append((system, user))
        answer = {"entities": {"area": {"label": "Area", "src": self.src}},
                  "facts": {"area.clearance": {"label": "Clearance", "type": "quantity", "unit": "m", "src": self.src}},
                  "rules": [{"id": "clearance", "type": "requirement", "modality": "must", "subject": "area",
                             "text": "The clearance must be at least 3 m.", "src": [self.src],
                             "require": {"op": ">=", "args": [{"fact": "area.clearance"}, {"value": 3, "unit": "m"}]}}]}
        return BedrockResponse(json.dumps(answer), "end_turn", 100, 50, 1, self.config.model_id)


def sent_target(user):
    return json.loads(user.split("\n", 1)[1])["target"]


class V2RuleContractTests(unittest.TestCase):
    def test_model_gets_the_saved_v2_view_and_the_rule_keeps_its_sentence_source(self):
        for eu in (False, True):
            with self.subTest(eu=eu), tempfile.TemporaryDirectory() as temp:
                document = legal_document(eu)
                original = copy.deepcopy(document)
                write_input_artifacts(document, temp)
                saved = json.loads((Path(temp) / "llm_applicability_input_v2.json").read_text())
                element = document["structure"][0]["id"]
                model = FakeModel(element + "/s1")
                result = extract_document(document, client=model, max_workers=1)
                self.assertEqual(len(model.calls), 2)  # the formerly excluded provision is a part of its own
                target = sent_target(model.calls[0][1])
                self.assertEqual(target["structure"], [saved["structure"][0]])
                self.assertEqual(target["sentences"], saved["sentences"])
                self.assertNotIn("nativeType", target["structure"][0])
                self.assertNotIn("marker", target["structure"][0])
                self.assertEqual(document, original)
                rule = next(r for r in result.rules if r["src"] == [element + "/s1"])
                self.assertEqual(list(rule_validator().iter_errors(rule)), [])
                self.assertTrue(next(iter(SourceText.of(target).sentences.values())).startswith("The clearance"))
                self.assertEqual(result.generation["inputView"], "llm_applicability_input_v2.json")

    @patch("odos.llm.inputs.applicability.EU_ARTICLES", {"50"})
    def test_an_explicitly_excluded_provision_is_neither_sent_nor_a_target(self):
        model = FakeModel("excluded")
        result = extract_document(legal_document(True), client=model, max_workers=1)
        self.assertEqual(len(model.calls), 1)
        self.assertNotIn("Excluded material", model.calls[0][1])
        # its citation is not in the part that was read: reported as a rule without a target source
        self.assertEqual(result.report["chunks"][0]["rulesWithoutTargetPrimarySource"], ["clearance"])

    def test_formerly_excluded_provision_can_be_selected_by_default(self):
        legal = legal_document(True)
        _, chunks = plan_chunks(legal, ["excluded"])
        self.assertIn("Excluded material", prepare_chunk(legal, chunks[0], BedrockConfig())[0].user)

    @patch("odos.llm.inputs.applicability.EU_ARTICLES", {"50"})
    def test_explicit_scope_cannot_restore_excluded_text(self):
        with self.assertRaises(InvalidScopeError):
            plan_chunks(legal_document(True), ["excluded"])
