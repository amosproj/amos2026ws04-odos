"""A successful model response must remain publishable with standalone source reviews."""
import json
import tempfile
import unittest
from pathlib import Path

from odos import legal_structure_reviews as reviews
from odos import rule_extraction_jobs as jobs
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.definitions import artifacts
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.inputs.common import walk


def legal():
    return {"id": "eu-2023-1230", "title": "VERORDNUNG (EU) 2023/1230", "documentType": "eu_regulation", "language": "de",
            "frontMatter": [], "tableOfContents": [], "sentences": [], "footnotes": [],
            "structure": [{"id": f"doc/art-{n}", "type": "article", "number": str(n), "pages": [2],
                           "germanType": "Artikel", "marker": f"Artikel {n}",
                           "text": "Die lichte Breite muss mindestens 3 m betragen."} for n in (2, 6)]}


class Model:
    config = BedrockConfig()

    def __init__(self):
        self.calls = []

    def converse(self, system, user, **kwargs):
        body = json.loads(user.split("\n", 1)[1]); self.calls.append(body)
        nodes = [node for node in walk(body["target"]["structure"]) if node.get("text")]
        rules = [{"id": node["id"].replace("/", "-"), "type": "requirement", "modality": "must", "subject": "door",
                  "text": "Die lichte Breite muss mindestens 3 m betragen.", "src": [node["id"]],
                  "require": {"op": ">=", "args": [{"fact": "door.clear_width"}, {"value": 3, "unit": "m"}]}} for node in nodes]
        element = nodes[0]["id"]
        answer = {"entities": {"door": {"label": "Tür", "src": element}},
                  "facts": {"door.clear_width": {"label": "Lichte Breite", "type": "quantity", "unit": "m", "src": element}},
                  "rules": rules}
        return BedrockResponse(json.dumps(answer), "end_turn", 100, 50, 1, self.config.model_id)


class ReviewOnlyExtractionCompatibilityTests(unittest.TestCase):
    def run_selected(self, directory):
        model = Model()
        request = jobs.RuleExtractionRequest(articleIds=["doc/art-2", "doc/art-6"], maxModelCalls=1)
        state = jobs.RuleExtraction.queued(request)
        result = jobs.run(directory, request, state, client=model)
        self.assertIsNotNone(result, state.model_dump())
        self.assertEqual(state.status, "completed")
        self.assertEqual(len(result.rules), 2)
        jobs.save_rules(result, directory)
        stored = json.loads((directory / RULE_JSON).read_text())
        self.assertEqual(len(stored["rules"]), 2)
        self.assertEqual(stored["_generation"]["inputView"], "llm_applicability_input_v2.json")
        return model

    def test_selected_articles_2_and_6_complete_and_save_after_model_response(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / LEGAL_JSON).write_text(json.dumps(legal()), encoding="utf-8")
            model = self.run_selected(directory)
            ids = {node["id"] for call in model.calls for node in walk(call["target"]["structure"]) if node.get("text")}
            self.assertEqual(ids, {"doc/art-2", "doc/art-6"})

    def test_source_review_edits_stay_separate_from_extraction_and_do_not_break_saving(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp); original = json.dumps(legal()).encode()
            (directory / LEGAL_JSON).write_bytes(original)
            initial = reviews.review_view(directory)
            reviews.record_decision(directory, reviews.StructureDecision(elementId="doc/art-2", action="edit",
                reviewer="Reviewer", expectedRevision=initial["revision"], sourceSha256=initial["sourceSha256"],
                text="Standalone correction: at least 99 m."))
            review_before = (directory / reviews.STATE_FILE).read_bytes()
            model = self.run_selected(directory)
            self.assertNotIn("Standalone correction", json.dumps(model.calls))
            self.assertNotIn('"germanType"', json.dumps(model.calls))
            self.assertNotIn('"marker"', json.dumps(model.calls))
            self.assertEqual((directory / LEGAL_JSON).read_bytes(), original)
            self.assertEqual((directory / reviews.STATE_FILE).read_bytes(), review_before)

    def test_what_a_term_means_comes_from_the_text_the_rules_are_read_from(self):
        """A reviewer corrects the definition of a term; the rules are still read from the original. Definitions stored from
        the corrected text beside them would give one request two meanings of the term."""
        document = legal()
        document["structure"].insert(0, {"id": "doc/art-1", "type": "article", "number": "1", "title": "Begriffsbestimmungen", "pages": [1],
                                         "germanType": "Artikel", "marker": "Artikel 1",
                                         "text": "Lichte Breite ist das Maß zwischen den Pfosten, höchstens 5 m."})
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / LEGAL_JSON).write_text(json.dumps(document), encoding="utf-8")
            initial = reviews.review_view(directory)
            reviews.record_decision(directory, reviews.StructureDecision(
                elementId="doc/art-1", action="edit", reviewer="Reviewer", expectedRevision=initial["revision"], sourceSha256=initial["sourceSha256"],
                text="Lichte Breite ist das Maß zwischen den Pfosten, höchstens 9 m."))
            self.assertEqual(artifacts.current_definitions(directory)["legalJsonSource"], "reviewed")
            given = [d for call in self.run_selected(directory).calls for d in call["context"]["definitions"]]
            self.assertTrue(given and all("höchstens 5 m" in d["means"] for d in given))


if __name__ == "__main__":
    unittest.main()
