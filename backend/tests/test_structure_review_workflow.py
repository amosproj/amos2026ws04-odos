"""Source correction and explicit save-and-accept regressions; no external services."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from odos import legal_structure_reviews as source, rule_reviews as review
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos import rule_extraction_jobs as jobs
from odos.llm.rule_extraction import _walk


def legal():
    return {"id": "mbo", "title": "MUSTERBAUORDNUNG", "language": "de", "documentType": "de_legislation",
            "frontMatter": [], "tableOfContents": [],
            "structure": [{"id": "par-6", "type": "section", "number": "6", "children": [
                {"id": "par-6/abs-1", "type": "subsection", "text": "Abstand mindestens 3 m.", "pages": [10]},
                {"id": "par-6/abs-2", "type": "subsection", "text": "Zugang mindestens 2 m.", "pages": [10]}]}],
            "sentences": [{"id": f"s{n}", "ranges": [{"elementId": f"par-6/abs-{n}", "start": 0, "end": 20}]} for n in (1, 2)]}


def candidate():
    return {"schemaVersion": "2.0", "id": "distance", "source": {"documentId": "mbo", "elements": [{"elementId": "par-6/abs-1", "pdfPages": [10]}]},
            "classification": {"type": "obligation", "summary": "Abstand mindestens 4 m."},
            "requirements": [{"kind": "numeric", "fact": "clearance", "operator": ">=", "value": 4, "unit": "m"}],
            "review": {"status": "draft"}}


class SourceReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.original = json.dumps(legal(), ensure_ascii=False, indent=2).encode()
        (self.path / LEGAL_JSON).write_bytes(self.original)

    def decide(self, action, element="par-6/abs-1", **kwargs):
        state = source.review_view(self.path)
        return source.record_decision(self.path, source.StructureDecision(
            elementId=element, expectedRevision=state["revision"], sourceSha256=state["sourceSha256"],
            reviewer="Reviewer", action=action, **kwargs))

    def test_initial_state_does_not_change_source(self):
        state = source.review_view(self.path)
        self.assertEqual(state["counts"], {"pending": 3, "accepted": 0, "rejected": 0})
        self.assertEqual(state["textRevision"], 0)
        self.assertEqual(source.working_document(self.path), legal())
        self.assertEqual((self.path / LEGAL_JSON).read_bytes(), self.original)

    def test_accept_and_comment_are_persistent_but_do_not_change_llm_text(self):
        self.decide("accept")
        state = self.decide("comment", comment="Check numbering separately")
        self.assertEqual(state["entries"]["par-6/abs-1"]["status"], "accepted")
        self.assertEqual(state["textRevision"], 0)
        self.assertEqual(len(state["history"]), 2)
        self.assertEqual(source.working_document(self.path), legal())

    def test_edit_preserves_original_and_drops_only_affected_sentence_ranges(self):
        state = self.decide("edit", text="Abstand mindestens 4 m.", comment="Corrected extraction")
        working = source.working_document(self.path)
        self.assertEqual(working["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")
        self.assertEqual([s["id"] for s in working["sentences"]], ["s2"])
        self.assertEqual(state["entries"]["par-6/abs-1"]["status"], "pending")
        self.assertEqual((self.path / LEGAL_JSON).read_bytes(), self.original)
        v1 = json.loads((self.path / "llm_input_v1.json").read_text())
        v2 = json.loads((self.path / "llm_applicability_input_v2.json").read_text())
        self.assertEqual(v1, v2)
        self.assertEqual(v2["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")

    def test_rejection_flags_an_element_without_deleting_it_or_its_children(self):
        self.decide("reject", element="par-6", comment="Check hierarchy")
        self.assertEqual(source.working_document(self.path), legal())
        self.assertEqual(source.review_view(self.path)["counts"]["rejected"], 1)

    def test_reset_restores_original_text_but_keeps_history(self):
        self.decide("edit", text="Abstand mindestens 4 m.")
        self.decide("accept")
        state = self.decide("reset")
        self.assertEqual(state["textRevision"], 2)
        self.assertEqual(source.working_document(self.path), legal())
        self.assertEqual(len(state["history"]), 3)

    def test_outdated_revision_and_wrong_source_are_rejected(self):
        state = source.review_view(self.path)
        old = source.StructureDecision(elementId="par-6", action="accept", reviewer="A", expectedRevision=0, sourceSha256=state["sourceSha256"])
        self.decide("accept")
        with self.assertRaises(HTTPException) as caught: source.record_decision(self.path, old)
        self.assertEqual(caught.exception.status_code, 409)
        old.expectedRevision = 1; old.sourceSha256 = "f" * 64
        with self.assertRaises(HTTPException): source.record_decision(self.path, old)
        self.assertEqual(source.review_view(self.path)["revision"], 1)

    def test_invalid_actions_store_nothing(self):
        for action, extra in [("edit", {}), ("reject", {}), ("accept", {"text": "wrong"})]:
            with self.assertRaises(HTTPException): self.decide(action, **extra)
        with self.assertRaises(HTTPException): self.decide("accept", element="missing")
        self.assertEqual(source.review_view(self.path)["revision"], 0)
        with self.assertRaises(ValidationError):
            source.StructureDecision(elementId="x", action="accept", reviewer=" ", expectedRevision=0, sourceSha256="a" * 64)

    def test_source_edit_invalidates_old_rules_and_old_accepted_targets_are_not_skipped(self):
        old = {"_generation": {"generatedAt": "previous"}, "rules": [candidate()]}
        (self.path / RULE_JSON).write_text(json.dumps(old))
        self.decide("edit", text="Abstand mindestens 4 m.")
        self.assertTrue(source.rules_stale(self.path))
        with self.assertRaises(HTTPException): source.require_current_rules(self.path)
        with patch.object(review, "review_state", side_effect=AssertionError("Do not reuse obsolete decisions")):
            plan = jobs.plan_request(jobs.load_legal_json(self.path), jobs.RuleExtractionRequest(), self.path)
        self.assertEqual(plan["previous"], {})
        self.assertEqual(plan["superseded"], old)
        self.assertEqual([c.id for c in plan["chunks"]], ["par-6"])

    def test_new_extraction_uses_working_v2_and_stamps_its_revision(self):
        self.decide("edit", text="Abstand mindestens 4 m.")
        calls = []
        class Model:
            config = BedrockConfig()
            def converse(self, system, user, **kwargs):
                calls.append(user)
                return BedrockResponse(json.dumps({"rules": [candidate()]}), "end_turn", 100, 50, 1, self.config.model_id)
        request = jobs.RuleExtractionRequest(articleIds=["par-6"])
        request._context = jobs.plan_request(jobs.load_legal_json(self.path), request, self.path)
        state = jobs.RuleExtraction.queued(request)
        result = jobs.run(self.path, request, state, client=Model())
        self.assertIsNotNone(result, state)
        self.assertEqual(result.generation["sourceTextRevision"], 1)
        payload = json.loads(calls[0].split("\n", 1)[1])
        texts = [n.get("text") for n in _walk(payload["target"]["structure"])]
        self.assertIn("Abstand mindestens 4 m.", texts)
        self.assertNotIn("Abstand mindestens 3 m.", texts)
        jobs.save_rules(result, self.path)
        self.assertFalse(source.rules_stale(self.path))
        self.assertEqual((self.path / LEGAL_JSON).read_bytes(), self.original)


class SaveAndAcceptTests(unittest.TestCase):
    def test_one_validated_event_saves_the_edited_content_as_accepted(self):
        original = candidate(); edited = copy.deepcopy(original)
        edited["requirements"][0]["value"] = 5
        stored = {"_generation": {"generatedAt": "test-run"}, "rules": [original]}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp); raw = json.dumps(stored).encode(); (path / RULE_JSON).write_bytes(raw)
            request = review.ReviewRequest(ruleId=original["id"], extractionId="test-run", expectedRuleSha256=review.canonical_sha256(original), expectedLastEventId=0,
                                         action="accept", reviewer="Reviewer", editedRule=edited)
            events = []
            def append(*args):
                events.append(args)
                return {"id": 1, "decision": args[6], "edited_rule": args[-1], "reviewer": args[7], "reason": args[8], "created_at": __import__('datetime').datetime.now(__import__('datetime').timezone.utc)}
            with patch.object(review, "effective_events", return_value={}), patch.object(review.repo, "append_event", side_effect=append):
                entry = review.record_review("job", path, request)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0][5:7], ("accept", "accepted"))
            self.assertEqual(entry["state"], "accepted")
            self.assertEqual(entry["effectiveRule"]["requirements"][0]["value"], 5)
            self.assertEqual((path / RULE_JSON).read_bytes(), raw)

    def test_invalid_save_and_accept_never_writes_an_event(self):
        original = candidate(); wrong = copy.deepcopy(original); wrong["id"] = "changed"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp); (path / RULE_JSON).write_text(json.dumps({"_generation": {"generatedAt": "run"}, "rules": [original]}))
            request = review.ReviewRequest(ruleId=original["id"], extractionId="run", expectedRuleSha256=review.canonical_sha256(original), expectedLastEventId=0,
                                         action="accept", reviewer="Reviewer", editedRule=wrong)
            with patch.object(review, "effective_events", return_value={}), patch.object(review.repo, "append_event") as append:
                with self.assertRaises(HTTPException): review.record_review("job", path, request)
                append.assert_not_called()


class SourceReviewApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from odos import api
        self.api = api
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.directory = self.root / "job"; self.directory.mkdir()
        (self.directory / LEGAL_JSON).write_text(json.dumps(legal()))
        self.job = api.Job(id="job", filename="example.pdf", status="completed")
        self.addCleanup(patch.stopall)
        patch.object(api, "_storage", self.root).start()
        patch.object(api, "_jobs", {"job": self.job}).start()
        self.client = TestClient(api.app)  # no lifespan: the fixture supplies storage/jobs directly
        self.url = "/api/jobs/job/legal-structure-review"

    def body(self, action="edit", **extra):
        state = self.client.get(self.url).json()
        return {"elementId": "par-6/abs-1", "action": action, "reviewer": "Reviewer", "expectedRevision": state["revision"],
                "sourceSha256": state["sourceSha256"], **extra}

    def test_api_edit_download_and_derived_inputs_match_while_original_stays_unchanged(self):
        response = self.client.post(self.url, json=self.body(text="Abstand mindestens 4 m."))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["textRevision"], 1)
        working = self.client.get("/api/jobs/job/files/reviewed_legal.json?download=true")
        self.assertEqual(working.status_code, 200)
        self.assertIn("reviewed.legal.json", working.headers["content-disposition"])
        self.assertEqual(working.json()["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")
        v1 = self.client.get("/api/jobs/job/files/llm_input_v1.json").json()
        v2 = self.client.get("/api/jobs/job/files/llm_applicability_input_v2.json").json()
        self.assertEqual(v1, v2)
        self.assertEqual(v2["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")
        self.assertEqual(self.client.get("/api/jobs/job/files/document.json").json(), legal())

    def test_api_refuses_changes_during_extraction_and_old_browser_revisions(self):
        old = self.body(action="accept")
        self.job.ruleExtraction = jobs.RuleExtraction.queued(jobs.RuleExtractionRequest())
        self.assertEqual(self.client.post(self.url, json=old).status_code, 409)
        self.job.ruleExtraction = None
        self.assertEqual(self.client.post(self.url, json=old).status_code, 200)
        self.assertEqual(self.client.post(self.url, json=old).status_code, 409)
        self.assertEqual(self.client.get("/api/jobs/missing/legal-structure-review").status_code, 404)

    def test_api_blocks_review_and_export_of_rules_from_edited_source(self):
        (self.directory / RULE_JSON).write_text(json.dumps({"rules": [candidate()]}))
        self.client.post(self.url, json=self.body(text="Abstand mindestens 4 m."))
        with patch.object(review, "require_storage"):
            for path in ["rule-reviews", "rule-reviews/approved-export"]:
                response = self.client.get(f"/api/jobs/job/{path}")
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("source text was edited", response.json()["detail"])

    def test_api_explains_a_missing_original_instead_of_failing_with_a_server_error(self):
        (self.directory / LEGAL_JSON).unlink()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)
        self.assertIn("no longer available", response.json()["detail"])
