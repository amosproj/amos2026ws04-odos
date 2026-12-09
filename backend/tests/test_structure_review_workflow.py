"""Standalone source review and explicit save-and-accept regressions; no external services."""
import copy
from datetime import datetime, timezone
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
from odos.llm.chunking.scope import _walk
from odos.llm.inputs.artifacts import write_input_artifacts


def legal():
    return {"id": "mbo", "title": "MUSTERBAUORDNUNG", "language": "de", "documentType": "de_legislation",
            "frontMatter": [], "tableOfContents": [],
            "structure": [{"id": "par-6", "type": "section", "number": "6", "children": [
                {"id": "par-6/abs-1", "type": "subsection", "text": "Abstand mindestens 3 m.", "pages": [10]},
                {"id": "par-6/abs-2", "type": "subsection", "text": "Zugang mindestens 2 m.", "pages": [10]}]}],
            "sentences": [{"id": f"s{n}", "ranges": [{"elementId": f"par-6/abs-{n}", "start": 0, "end": 20}]} for n in (1, 2)]}


def candidate():
    return {"id": "distance", "type": "requirement", "modality": "must", "subject": "building", "src": ["par-6/abs-1"],
            "text": "Abstand mindestens 4 m.",
            "require": {"op": ">=", "args": [{"fact": "building.clearance"}, {"value": 4, "unit": "m"}]}}


DECLARATIONS = {"entities": {"building": {"label": "Gebäude", "src": "par-6/abs-1"}},
                "facts": {"building.clearance": {"label": "Abstand", "type": "quantity", "unit": "m", "src": "par-6/abs-1"}}}


def ruleset(*rules, **generation):
    """A stored Rule JSON 3.0 rule set."""
    out = {"schemaVersion": "3.0", "document": {"id": "mbo"}, **copy.deepcopy(DECLARATIONS), "rules": list(rules)}
    return {**out, "_generation": generation} if generation else out


def value(rule):
    return rule["require"]["args"][1]["value"]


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

    def test_edit_preserves_original_inputs_and_drops_only_affected_working_sentence_ranges(self):
        write_input_artifacts(legal(), self.path)
        inputs_before = {name: (self.path / name).read_bytes() for name in
                         ("llm_input_v1.json", "llm_applicability_input_v2.json", "llm_input_report.json")}
        state = self.decide("edit", text="Abstand mindestens 4 m.", comment="Corrected extraction")
        working = source.working_document(self.path)
        self.assertEqual(working["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")
        self.assertEqual([s["id"] for s in working["sentences"]], ["s2"])
        self.assertEqual(state["entries"]["par-6/abs-1"]["status"], "pending")
        self.assertEqual((self.path / LEGAL_JSON).read_bytes(), self.original)
        v1 = json.loads((self.path / "llm_input_v1.json").read_text())
        v2 = json.loads((self.path / "llm_applicability_input_v2.json").read_text())
        self.assertEqual(v1, v2)
        self.assertEqual(v2["structure"][0]["children"][0]["text"], "Abstand mindestens 3 m.")
        for name, raw in inputs_before.items():
            with self.subTest(artifact=name):
                self.assertEqual((self.path / name).read_bytes(), raw)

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

    def test_source_edit_preserves_saved_rules_and_accepted_target_protection(self):
        old = ruleset(candidate(), generatedAt="previous")
        raw = json.dumps(old).encode()
        (self.path / RULE_JSON).write_bytes(raw)
        self.decide("edit", text="Abstand mindestens 4 m.")
        decisions = {"rules": {"distance": {"state": "accepted", "edited": False}}}
        with patch.object(review, "review_state", return_value=decisions) as get_reviews:
            original = jobs.load_legal_json(self.path)
            plan = jobs.plan_request(original, jobs.RuleExtractionRequest(), self.path)
        self.assertEqual(original, legal())
        self.assertEqual(plan["previous"], old)
        self.assertEqual(plan["reviews"], decisions)
        self.assertEqual(plan["chunks"], [])
        self.assertEqual(plan["skipped"], ["par-6"])
        get_reviews.assert_called_once_with(self.path.name, self.path)
        self.assertEqual((self.path / RULE_JSON).read_bytes(), raw)

    def test_new_extraction_uses_original_v2_and_preserves_separate_review(self):
        self.decide("edit", text="Abstand mindestens 4 m.")
        review_before = (self.path / source.STATE_FILE).read_bytes()
        calls = []
        proposed = candidate()
        proposed["text"] = "Abstand mindestens 3 m."
        proposed["require"]["args"][1]["value"] = 3
        class Model:
            config = BedrockConfig()
            def converse(self, system, user, **kwargs):
                calls.append(user)
                return BedrockResponse(json.dumps({**DECLARATIONS, "rules": [proposed]}), "end_turn", 100, 50, 1, self.config.model_id)
        request = jobs.RuleExtractionRequest(articleIds=["par-6"])
        request._context = jobs.plan_request(jobs.load_legal_json(self.path), request, self.path)
        state = jobs.RuleExtraction.queued(request)
        result = jobs.run(self.path, request, state, client=Model())
        self.assertIsNotNone(result, state)
        self.assertEqual(state.status, "completed")
        self.assertEqual(result.generation["inputView"], "llm_applicability_input_v2.json")
        payload = json.loads(calls[0].split("\n", 1)[1])
        texts = [n.get("text") for n in _walk(payload["target"]["structure"])]
        self.assertIn("Abstand mindestens 3 m.", texts)
        self.assertNotIn("Abstand mindestens 4 m.", texts)
        jobs.save_rules(result, self.path)
        saved = json.loads((self.path / RULE_JSON).read_text())
        self.assertEqual(len(saved["rules"]), 1)
        self.assertEqual(value(saved["rules"][0]), 3)
        self.assertEqual((self.path / source.STATE_FILE).read_bytes(), review_before)
        self.assertEqual(source.working_document(self.path)["structure"][0]["children"][0]["text"], "Abstand mindestens 4 m.")
        self.assertEqual((self.path / LEGAL_JSON).read_bytes(), self.original)


class SaveAndAcceptTests(unittest.TestCase):
    def test_one_validated_event_saves_the_edited_content_as_accepted(self):
        original = candidate(); edited = copy.deepcopy(original)
        edited["require"]["args"][1]["value"] = 5
        stored = ruleset(original, generatedAt="test-run")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp); raw = json.dumps(stored).encode(); (path / RULE_JSON).write_bytes(raw)
            request = review.ReviewRequest(ruleId=original["id"], extractionId="test-run", expectedRuleSha256=review.canonical_sha256(original), expectedLastEventId=0,
                                         action="accept", reviewer="Reviewer", editedRule=edited)
            events = []
            def append(*args):
                events.append(args)
                return {"id": 1, "decision": args[6], "edited_rule": args[-1], "reviewer": args[7], "reason": args[8], "rule_sha256": args[3], "created_at": __import__('datetime').datetime.now(__import__('datetime').timezone.utc)}
            with patch.object(review, "effective_events", return_value={}), patch.object(review.repo, "append_event", side_effect=append):
                entry = review.record_review("job", path, request)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0][5:7], ("accept", "accepted"))
            self.assertEqual(entry["state"], "accepted")
            self.assertEqual(value(entry["effectiveRule"]), 5)
            self.assertEqual((path / RULE_JSON).read_bytes(), raw)

    def test_invalid_save_and_accept_never_writes_an_event(self):
        original = candidate(); wrong = copy.deepcopy(original); wrong["id"] = "changed"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp); (path / RULE_JSON).write_text(json.dumps(ruleset(original, generatedAt="run")))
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

    def test_api_reviewed_download_is_corrected_while_original_and_llm_inputs_stay_unchanged(self):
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
        self.assertEqual(v2["structure"][0]["children"][0]["text"], "Abstand mindestens 3 m.")
        self.assertEqual(self.client.get("/api/jobs/job/files/document.json").json(), legal())

    def test_api_allows_separate_reviews_during_extraction_but_refuses_stale_revisions(self):
        old = self.body(action="accept")
        self.job.ruleExtraction = jobs.RuleExtraction.queued(jobs.RuleExtractionRequest())
        extraction_before = self.job.ruleExtraction.model_dump()
        source_before = (self.directory / LEGAL_JSON).read_bytes()
        response = self.client.post(self.url, json=old)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.job.ruleExtraction.model_dump(), extraction_before)
        self.assertEqual((self.directory / LEGAL_JSON).read_bytes(), source_before)
        self.assertEqual(self.client.post(self.url, json=old).status_code, 409)
        self.assertEqual(self.client.post(self.url, json=self.body(action="comment", comment="Check numbering")).status_code, 200)
        self.assertEqual(self.client.get("/api/jobs/missing/legal-structure-review").status_code, 404)

    def test_api_source_edit_preserves_existing_rule_review_and_approved_export(self):
        original = candidate()
        raw = json.dumps(ruleset(original)).encode()
        (self.directory / RULE_JSON).write_bytes(raw)
        event = {"id": 1, "decision": "accepted", "edited_rule": None, "reviewer": "Reviewer", "reason": None,
                 "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
                 "rule_sha256": review._RuleSet(ruleset(original), {}, legal()).hashes["distance"]}  # bound to its dependencies
        # Stub only database repository calls, keeping real review/export/schema logic.
        with patch.object(review, "require_storage"), patch.object(review.repo, "latest_events", return_value={"distance": event}), \
             patch.object(review.repo, "earlier_event_count", return_value=0):
            before = self.client.get("/api/jobs/job/rule-reviews")
            export_before = self.client.get("/api/jobs/job/rule-reviews/approved-export")
            self.assertEqual(before.status_code, 200, before.text)
            self.assertEqual(export_before.status_code, 200, export_before.text)
            edited = self.client.post(self.url, json=self.body(text="Abstand mindestens 5 m."))
            self.assertEqual(edited.status_code, 200, edited.text)
            after = self.client.get("/api/jobs/job/rule-reviews")
            export_after = self.client.get("/api/jobs/job/rule-reviews/approved-export")
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(export_after.status_code, 200, export_after.text)
        self.assertEqual(after.json(), before.json())
        self.assertEqual(after.json()["counts"]["accepted"], 1)
        self.assertEqual(export_after.json()["rules"], export_before.json()["rules"])
        self.assertEqual(export_after.json()["rules"][0]["review"]["status"], "approved")
        self.assertEqual(value(export_after.json()["rules"][0]), 4)
        self.assertEqual(source.working_document(self.directory)["structure"][0]["children"][0]["text"], "Abstand mindestens 5 m.")
        self.assertEqual((self.directory / RULE_JSON).read_bytes(), raw)

    def test_api_explains_a_missing_original_instead_of_failing_with_a_server_error(self):
        (self.directory / LEGAL_JSON).unlink()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)
        self.assertIn("no longer available", response.json()["detail"])
