"""LLM input V2 (the reduced Legal JSON view) on the actual chunked Rule JSON 3.0 extraction path; no AWS calls."""
import copy
import json
import unittest
from unittest.mock import patch
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.extraction.request_context import check_document_request, prepare_chunk
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.errors import InvalidScopeError
from odos.llm.inputs.common import walk
from odos.llm.inputs.artifacts import build_inputs
from odos.llm.extraction.runner import extract_document


def document():
    return {"id": "mbo", "title": "MUSTERBAUORDNUNG", "documentType": "de_legislation", "language": "de",
            "frontMatter": [{"id": "cover", "type": "frontMatter", "text": "Cover"}], "tableOfContents": [],
            "structure": [{"id": f"doc/par-{n}", "type": "section", "number": str(n), "germanType": "Paragraph",
                           "marker": f"§ {n}", "pages": [2], "text": "Abstand mindestens 3 m. Siehe § 24 und § 7."}
                          for n in [6, 7, 24]], "sentences": [], "footnotes": []}


class V2DocumentTests(unittest.TestCase):
    def test_chunk_plan_and_preflight_use_v2_without_changing_original(self):
        d = document(); original = copy.deepcopy(d)
        scoped, chunks = plan_chunks(d)
        self.assertEqual(scoped, build_inputs(d)[1])
        self.assertEqual([c.id for c in chunks], ["doc/par-6", "doc/par-7", "doc/par-24"])
        check_document_request(d, BedrockConfig())
        self.assertEqual(d, original)
        self.assertEqual([c.id for c in plan_chunks(d, ["doc/par-24"])[1]], ["doc/par-24"])

    def test_context_and_target_are_reduced_and_formerly_excluded_context_is_available(self):
        d = document(); _, chunks = plan_chunks(d)
        req, findings = prepare_chunk(d, chunks[0], BedrockConfig())
        body = json.loads(req.user.split("\n", 1)[1]); refs = body["context"]["referencedProvisions"]
        self.assertEqual({c["elementId"] for c in refs}, {"doc/par-7", "doc/par-24"})
        self.assertFalse(any(f["citation"] == "§ 24" and f["status"] == "unresolved" for f in findings))
        for doc in [body["target"], *[c["document"] for c in refs]]:
            self.assertEqual(doc.get("frontMatter", []), [])
            for n in walk(doc["structure"]):
                self.assertNotIn("germanType", n); self.assertNotIn("marker", n)

    @patch("odos.llm.inputs.applicability.MBO_SECTIONS", {"24"})
    def test_explicit_exclusions_still_limit_targets_and_context(self):
        d = document()
        _, chunks = plan_chunks(d)
        self.assertEqual([c.id for c in chunks], ["doc/par-6", "doc/par-7"])
        with self.assertRaises(InvalidScopeError):
            plan_chunks(d, ["doc/par-24"])
        req, findings = prepare_chunk(d, chunks[0], BedrockConfig())
        self.assertNotIn("doc/par-24", req.user)
        self.assertTrue(any(f["citation"] == "§ 24" and f["status"] == "unresolved" for f in findings))

    def test_whole_extraction_uses_v2_payloads_and_retains_schema_valid_rules(self):
        class Model:
            config = BedrockConfig()
            def __init__(self): self.calls = []
            def converse(self, system, user, **kwargs):
                body = json.loads(user.split("\n", 1)[1]); self.calls.append(body)
                n = next(n for n in walk(body["target"]["structure"]) if n.get("text"))
                rule = {"id": n["id"].replace("/", "-"), "type": "requirement", "modality": "must", "subject": "building",
                        "text": "Abstand mindestens 3 m.", "src": [n["id"]],
                        "require": {"op": ">=", "args": [{"fact": "building.clearance"}, {"value": 3, "unit": "m"}]}}
                answer = {"entities": {"building": {"label": "Gebäude", "src": n["id"]}},
                          "facts": {"building.clearance": {"label": "Abstand", "type": "quantity", "unit": "m", "src": n["id"]}},
                          "rules": [rule]}
                return BedrockResponse(json.dumps(answer), "end_turn", 100, 50, 1, self.config.model_id)
        model = Model(); result = extract_document(document(), client=model, max_workers=1)
        self.assertEqual(len(model.calls), 3); self.assertEqual(len(result.rules), 3)
        self.assertEqual(result.generation["inputView"], "llm_applicability_input_v2.json")
        self.assertFalse(result.report["integration"]["failedChunks"])
        self.assertFalse(result.rejected)
