"""Standalone structure reviews must not change extraction inputs or rule results."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from odos import legal_structure_reviews as reviews
from odos.artifact_names import LEGAL_JSON


def document():
    return {
        "id": "mbo", "title": "Example", "frontMatter": [], "tableOfContents": [],
        "structure": [{"id": "par-6", "type": "section", "number": "6", "children": [
            {"id": "par-6/abs-1", "type": "subsection", "text": "At least 3 m.", "pages": [10]},
            {"id": "par-6/abs-2", "type": "subsection", "text": "At least 2 m.", "pages": [10]}]}],
        "sentences": [{"id": "s1", "ranges": [{"elementId": "par-6/abs-1", "start": 0, "end": 13}]},
                      {"id": "s2", "ranges": [{"elementId": "par-6/abs-2", "start": 0, "end": 13}]}],
    }


class StructureReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        (self.directory / LEGAL_JSON).write_text(json.dumps(document()), encoding="utf-8")
        for name in ("llm_input_v1.json", "llm_applicability_input_v2.json", "llm_input_report.json", "rules.json", "docling_raw.json", "document_model.json"):
            (self.directory / name).write_text(json.dumps({"existing": name}), encoding="utf-8")
        self.originals = {p.name: p.read_bytes() for p in self.directory.iterdir()}

    def decide(self, action, element="par-6/abs-1", state=None, **extra):
        state = reviews.review_view(self.directory) if state is None else state
        return reviews.record_decision(self.directory, reviews.StructureDecision(
            elementId=element, reviewer="Reviewer", action=action,
            expectedRevision=state["revision"], sourceSha256=state["sourceSha256"], **extra))

    def test_edit_is_persistent_but_changes_no_existing_artifact(self):
        self.decide("edit", text="At least 4 m.", comment="OCR correction")
        saved = reviews.review_view(Path(str(self.directory)))
        self.assertEqual(saved["entries"]["par-6/abs-1"]["editedText"], "At least 4 m.")
        for name, raw in self.originals.items():
            with self.subTest(name=name):
                self.assertEqual((self.directory / name).read_bytes(), raw)
        # One authoritative state file, no regeneration of V1/V2 or extracted rules.
        self.assertEqual(set(p.name for p in self.directory.iterdir()), set(self.originals) | {reviews.STATE_FILE})

    def test_rejection_flags_but_keeps_element_and_children(self):
        state = self.decide("reject", element="par-6", comment="Check the hierarchy")
        self.assertEqual(state["counts"], {"pending": 2, "accepted": 0, "rejected": 1})
        self.assertEqual(reviews.working_document(self.directory), document())

    def test_accept_comment_and_reset_keep_an_audit_history(self):
        self.decide("edit", text="At least 4 m.")
        self.decide("accept")
        state = self.decide("comment", comment="Verified against PDF")
        self.assertEqual(state["entries"]["par-6/abs-1"]["status"], "accepted")
        state = self.decide("reset", comment="Restore original")
        self.assertEqual(state["counts"]["pending"], 3)
        self.assertEqual(len(state["history"]), 4)
        self.assertEqual(reviews.working_document(self.directory), document())

    def test_working_copy_has_only_edited_text_and_safe_sentence_offsets(self):
        self.decide("edit", text="At least 4 metres.")
        working = reviews.working_document(self.directory)
        self.assertEqual(working["structure"][0]["children"][0]["text"], "At least 4 metres.")
        self.assertEqual(working["structure"][0]["children"][1], document()["structure"][0]["children"][1])
        self.assertEqual([s["id"] for s in working["sentences"]], ["s2"])
        self.assertEqual(json.loads((self.directory / LEGAL_JSON).read_text()), document())

    def test_two_views_cannot_silently_overwrite_each_other(self):
        old = reviews.review_view(self.directory)
        self.decide("accept", state=old)
        with self.assertRaises(HTTPException) as caught:
            self.decide("reject", state=old, comment="Outdated view")
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(reviews.review_view(self.directory)["counts"]["accepted"], 1)

    def test_changed_original_source_is_not_silently_reused(self):
        self.decide("accept")
        old_state = (self.directory / reviews.STATE_FILE).read_bytes()
        changed = copy.deepcopy(document()); changed["title"] = "Different extraction"
        (self.directory / LEGAL_JSON).write_text(json.dumps(changed))
        with self.assertRaises(HTTPException) as caught:
            reviews.review_view(self.directory)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual((self.directory / reviews.STATE_FILE).read_bytes(), old_state)

    def test_invalid_actions_or_unknown_ids_do_not_save(self):
        for action, extra in (("reject", {}), ("edit", {}), ("accept", {"text": "Not an edit"})):
            with self.subTest(action=action):
                with self.assertRaises(HTTPException): self.decide(action, **extra)
        with self.assertRaises(HTTPException): self.decide("accept", element="unknown")
        self.assertFalse((self.directory / reviews.STATE_FILE).exists())

    def test_blank_or_control_character_reviewer_is_refused(self):
        state = reviews.review_view(self.directory)
        for name in (" ", "Test\nReviewer"):
            with self.assertRaises(ValidationError):
                reviews.StructureDecision(elementId="par-6", reviewer=name, action="accept",
                    expectedRevision=0, sourceSha256=state["sourceSha256"])

    def test_missing_original_is_reported_as_not_found(self):
        (self.directory / LEGAL_JSON).unlink()
        with self.assertRaises(HTTPException) as caught: reviews.review_view(self.directory)
        self.assertEqual(caught.exception.status_code, 404)


class StructureReviewApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from odos import api
        self.api = api
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.storage = Path(self.temp.name); self.directory = self.storage / "job"; self.directory.mkdir()
        (self.directory / LEGAL_JSON).write_text(json.dumps(document()))
        self.job = api.Job(id="job", filename="example.pdf", status="completed")
        for name, value in (("_storage", self.storage), ("_jobs", {"job": self.job})):
            patcher = patch.object(api, name, value); patcher.start(); self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)
        self.url = "/api/jobs/job/legal-structure-review"

    def body(self, action="edit", **extra):
        state = self.client.get(self.url).json()
        return {"elementId": "par-6/abs-1", "action": action, "reviewer": "Reviewer",
                "expectedRevision": state["revision"], "sourceSha256": state["sourceSha256"], **extra}

    def test_api_saves_review_and_downloads_a_separate_corrected_copy(self):
        response = self.client.post(self.url, json=self.body(text="At least 4 m."))
        self.assertEqual(response.status_code, 200, response.text)
        download = self.client.get("/api/jobs/job/files/reviewed_legal.json?download=true")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertIn("example.reviewed.legal.json", download.headers["content-disposition"])
        self.assertEqual(download.json()["structure"][0]["children"][0]["text"], "At least 4 m.")
        self.assertEqual(self.client.get("/api/jobs/job/files/document.json").json(), document())
        for name in ("llm_input_v1.json", "llm_applicability_input_v2.json"):
            data = self.client.get("/api/jobs/job/files/" + name).json()
            self.assertEqual(data["structure"][0]["children"][0]["text"], "At least 3 m.")

    def test_api_rejects_stale_saves_unknown_jobs_and_unfinished_documents(self):
        body = self.body("accept")
        self.assertEqual(self.client.post(self.url, json=body).status_code, 200)
        self.assertEqual(self.client.post(self.url, json=body).status_code, 409)
        self.assertEqual(self.client.get("/api/jobs/missing/legal-structure-review").status_code, 404)
        self.job.status = "processing"
        self.assertEqual(self.client.get(self.url).status_code, 409)
        self.assertEqual(self.client.post(self.url, json=body).status_code, 409)

    def test_api_reports_missing_original_without_server_error(self):
        (self.directory / LEGAL_JSON).unlink()
        self.assertEqual(self.client.get(self.url).status_code, 404)


if __name__ == "__main__":
    unittest.main()
