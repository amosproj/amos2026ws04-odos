"""Refinement E: dependency-aware review of Rule JSON 3.0.

A change to a shared fact, entity, scope, definition, referenced rule or derogation invalidates exactly the approvals
that depend on it; the event history stays intact; a historical 2.0 job asks for a new extraction; the approved export is self-contained.
The expected sets below were read off the fixture by hand (which rule uses which fact, scope or rule), not computed
with the code under test. The review storage is an in-memory stand-in for `odos.rule_review_repository`."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from odos import rule_reviews as rv
from odos.artifact_names import LEGAL_JSON, RULE_JSON
from odos.rule_json import review
from odos.rule_json.schemas import rule_set_validator
from odos.rule_json.validate import validate

FIX = Path(__file__).parent / "fixtures"
SPEC = json.loads((FIX / "spec.rules-3.0.json").read_text(encoding="utf-8"))
LEGAL = json.loads((FIX / "spec.legal.json").read_text(encoding="utf-8"))
DE = json.loads((FIX / "de-law.rules-3.0.json").read_text(encoding="utf-8"))


def changed(before: dict, after: dict) -> set[str]:
    a, b = review.dependency_hashes(before), review.dependency_hashes(after)
    return {rid for rid in a if a[rid] != b.get(rid)}


def rule(ruleset, rule_id):
    return next(r for r in ruleset["rules"] if r["id"] == rule_id)


def edited(ruleset, fn):
    out = copy.deepcopy(ruleset)
    fn(out)
    return out


# ── which approvals a change invalidates ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, change, expected", [
    ("fact used by one rule", lambda d: d["facts"]["stair.clear_width"].update(unit="cm"), {"r-5.1.1"}),
    ("fact read through $step of two collections",
     lambda d: d["facts"]["step.riser_height"].update(label="Steighöhe (neu)"), {"r-5.2.1", "r-5.2.2", "r-5.2.3", "r-6.1.3"}),
    ("scope of one clause", lambda d: next(s for s in d["scopes"] if s["id"] == "scope-c6").update(unless=True),
     {"r-6.1.1", "r-6.1.3", "d-6.1.3", "r-6.2.1", "r-6.2.3"}),
    ("definition of a derived fact", lambda d: rule(d, "def-g_min").update(means={"value": 400, "unit": "mm"}),
     {"def-g_min", "r-7.3.1"}),
    ("referenced rule", lambda d: rule(d, "r-7.1.1").update(modality="should"), {"r-7.1.1", "r-7.2.1", "r-8.1.1"}),
    ("wording of a referenced rule only", lambda d: rule(d, "r-7.1.1").update(text="Neu formuliert."), {"r-7.1.1"}),
    ("review notes only", lambda d: rule(d, "r-7.1.1").setdefault("review", {}).update(notes=["x"]), set()),
    ("unrelated rule", lambda d: rule(d, "r-9.3.1").update(title="Anders"), {"r-9.3.1"}),
])
def test_a_change_invalidates_exactly_the_dependent_approvals(name, change, expected):
    assert changed(SPEC, edited(SPEC, change)) == expected


def test_a_changed_derogation_invalidates_its_target_and_not_the_rules_citing_the_element_as_context():
    after = edited(DE, lambda d: rule(d, "d-9").update(effect="review"))
    assert changed(DE, after) == {"d-9", "r-7"}


def test_a_derogation_that_starts_to_reach_a_rule_changes_that_rule_only():
    # d-6.1.3 (subject stair_ladder) targets equation (1) of r-5.2.2 (subject stair): siblings, so it has no effect.
    # Widened to the common supertype it reaches r-5.2.2, which must lose its approval; nothing else may.
    after = edited(SPEC, lambda d: rule(d, "d-6.1.3").update(subject="access_component"))
    assert "d-6.1.3" not in review.closure(SPEC, "r-5.2.2").rules
    assert "d-6.1.3" in review.closure(after, "r-5.2.2").rules
    assert changed(SPEC, after) == {"d-6.1.3", "r-5.2.2"}


def test_an_entity_change_reaches_the_rules_of_that_entity_and_its_subtypes_only():
    after = edited(SPEC, lambda d: d["entities"]["edge"].update(label="Absturzkante (neu)"))
    assert changed(SPEC, after) == {"r-7.1.1", "r-7.2.1", "r-8.1.1"}


def test_hashes_do_not_depend_on_rule_or_key_order():
    shuffled = copy.deepcopy(SPEC)
    shuffled["rules"].reverse()
    shuffled["facts"] = dict(reversed(list(shuffled["facts"].items())))
    assert review.dependency_hashes(shuffled) == review.dependency_hashes(SPEC)


# ── the review state of a job (in-memory storage) ─────────────────────────────────────────────────────────────────────
class Storage:
    def __init__(self):
        self.events: list[dict] = []

    def latest_events(self, document_id, extraction_id):
        out = {}
        for e in self.events:
            if e["document_id"] == document_id and e["extraction_id"] == extraction_id:
                out[e["rule_id"]] = e
        return out

    def earlier_event_count(self, document_id, extraction_id):
        return sum(e["document_id"] == document_id and e["extraction_id"] != extraction_id for e in self.events)

    def history(self, document_id, rule_id):
        return [e for e in self.events if e["document_id"] == document_id and e["rule_id"] == rule_id]

    def append_event(self, document_id, extraction_id, rule_id, rule_sha256, expected_last_event_id, action, decision,
                     reviewer, reason, edited_rule, rejection=None):
        last = max((e["id"] for e in self.events if (e["document_id"], e["extraction_id"], e["rule_id"]) ==
                    (document_id, extraction_id, rule_id)), default=0)
        if last != expected_last_event_id:
            raise rv.repo.StaleReview
        event = {"id": len(self.events) + 1, "document_id": document_id, "extraction_id": extraction_id, "rule_id": rule_id,
                 "rule_sha256": rule_sha256, "action": action, "decision": decision, "reviewer": reviewer, "reason": reason,
                 "edited_rule": copy.deepcopy(edited_rule), "rejection": rejection,
                 "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc)}
        self.events.append(event)
        return event


@pytest.fixture
def job(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    data = copy.deepcopy(SPEC)
    data["_generation"] = {"generatedAt": "2026-12-03T10:00:00+00:00", "origin": "handwritten"}
    (tmp_path / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (tmp_path / LEGAL_JSON).write_text(json.dumps(LEGAL, ensure_ascii=False), encoding="utf-8")
    return tmp_path, storage


def act(directory, rule_id, action, reason=None, edited_rule=None):
    state = rv.review_state("doc", directory)
    entry = (state["scopes"] if rule_id.startswith("scope:") else state["rules"])[rule_id]
    request = rv.ReviewRequest(ruleId=rule_id, extractionId=state["extractionId"], expectedRuleSha256=entry["ruleSha256"],
                               expectedLastEventId=entry["lastEventId"], action=action, reviewer="Tester", reason=reason,
                               editedRule=edited_rule)
    return rv.record_review("doc", directory, request)


def test_a_rejection_says_whether_the_extraction_was_wrong_or_the_exception_does_not_apply(job):
    directory, storage = job
    data = copy.deepcopy(DE)
    data["_generation"] = {"generatedAt": "2026-12-03T11:00:00+00:00"}
    (directory / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (directory / LEGAL_JSON).unlink()
    with pytest.raises(ValueError):
        rv.ReviewRequest(ruleId="d-9", extractionId="x", expectedRuleSha256="0" * 64, expectedLastEventId=0, action="accept",
                         reviewer="T", rejection="not_applicable")  # only a rejection says what it rejects
    state = rv.review_state("doc", directory)
    for sid in state["scopes"]:
        act(directory, sid, "accept", reason="geprüft")
    act(directory, "r-7", "accept")
    entry = act(directory, "d-9", "reject", reason="falsch extrahiert")
    assert entry["rejection"] == "extraction_error" and storage.events[-1]["rejection"] == "extraction_error"  # the default
    export = rv.review_state("doc", directory)["export"]
    assert "r-7" not in export["exportable"]
    assert [r["code"] for e in export["excluded"] if e["id"] == "r-7" for r in e["reasons"]] == ["derogation_rejected"]
    # a requirement or definition cannot be "not applicable": that is a decision about an exception only
    state = rv.review_state("doc", directory)["rules"]["r-8"]
    with pytest.raises(HTTPException) as refused:
        rv.record_review("doc", directory, rv.ReviewRequest(
            ruleId="r-8", extractionId="2026-12-03T11:00:00+00:00", expectedRuleSha256=state["ruleSha256"],
            expectedLastEventId=state["lastEventId"], action="reject", reviewer="T", reason="x", rejection="not_applicable"))
    assert refused.value.status_code == 422
    d9 = rv.review_state("doc", directory)["rules"]["d-9"]
    entry = rv.record_review("doc", directory, rv.ReviewRequest(
        ruleId="d-9", extractionId="2026-12-03T11:00:00+00:00", expectedRuleSha256=d9["ruleSha256"],
        expectedLastEventId=d9["lastEventId"], action="reject", reviewer="T", reason="gilt nur für Altbauten",
        rejection="not_applicable"))
    assert entry["rejection"] == "not_applicable"
    export = rv.review_state("doc", directory)["export"]
    assert "r-7" in export["exportable"]
    assert [(o["rule"], o["derogation"], o["justification"]) for o in export["omittedDerogations"]] == [("r-7", "d-9", "gilt nur für Altbauten")]
    assert [e["rejection"] for e in rv.rule_history("doc", directory, "d-9")] == ["extraction_error", "not_applicable"]


def test_editing_a_definition_makes_only_the_dependent_acceptance_stale_and_keeps_the_history(job):
    directory, storage = job
    for rule_id in ("def-g_min", "r-7.3.1", "r-5.1.2"):
        assert act(directory, rule_id, "accept")["state"] == "accepted"
    definition = copy.deepcopy(rule(SPEC, "def-g_min"))
    definition["means"]["args"][0] = {"value": 400, "unit": "mm"}  # g_min = max(400 mm; 0,15 × H_P)
    entry = act(directory, "def-g_min", "edit", edited_rule=definition)
    assert entry["state"] == "pending" and entry["edited"]
    state = rv.review_state("doc", directory)["rules"]
    assert state["r-7.3.1"]["state"] == "pending" and state["r-7.3.1"]["stale"] and state["r-7.3.1"]["staleDecision"] == "accepted"
    assert state["r-5.1.2"]["state"] == "accepted" and not state["r-5.1.2"]["stale"]
    assert [e["action"] for e in rv.rule_history("doc", directory, "r-7.3.1")] == ["accept"]  # nothing rewritten
    assert len(storage.events) == 4
    # accepting again binds the decision to the new dependency hash
    assert act(directory, "r-7.3.1", "accept")["state"] == "accepted"
    assert rv.review_state("doc", directory)["rules"]["r-7.3.1"]["stale"] is False


def test_a_rejection_of_changed_content_is_stale_too(job):
    directory, _ = job
    act(directory, "r-7.2.1", "reject", reason="falsch")
    changed_rule = copy.deepcopy(rule(SPEC, "r-7.1.1"))
    changed_rule["modality"] = "should"
    act(directory, "r-7.1.1", "edit", edited_rule=changed_rule)
    entry = rv.review_state("doc", directory)["rules"]["r-7.2.1"]
    assert entry["state"] == "pending" and entry["staleDecision"] == "rejected"


def test_an_edit_is_validated_in_its_rule_set(job):
    directory, _ = job
    bad = copy.deepcopy(rule(SPEC, "r-5.1.2"))
    bad["require"]["args"][1] = {"fact": "stair.not_declared"}
    with pytest.raises(HTTPException) as e:
        act(directory, "r-5.1.2", "edit", edited_rule=bad)
    assert e.value.status_code == 422 and "not consistent with its rule set" in e.value.detail
    moved = copy.deepcopy(rule(SPEC, "r-5.1.2"))
    moved["src"] = ["doc/c-9"]
    with pytest.raises(HTTPException, match="'src' cannot be changed"):
        act(directory, "r-5.1.2", "edit", edited_rule=moved)
    invalid = copy.deepcopy(rule(SPEC, "r-5.1.2"))
    invalid["require"]["op"] = "approx"
    with pytest.raises(HTTPException, match="not valid Rule JSON 3.0"):
        act(directory, "r-5.1.2", "edit", edited_rule=invalid)
    relabelled = copy.deepcopy(rule(SPEC, "r-5.1.2"))
    relabelled.setdefault("review", {})["origin"] = "llm"
    with pytest.raises(HTTPException, match="review.origin cannot be changed"):
        act(directory, "r-5.1.2", "edit", edited_rule=relabelled)


def test_reset_restores_the_original_and_its_hash(job):
    directory, _ = job
    original = rv.review_state("doc", directory)["rules"]["r-5.1.2"]["dependencySha256"]
    retitled = copy.deepcopy(rule(SPEC, "r-5.1.2"))
    retitled["title"] = "Neigung"
    assert act(directory, "r-5.1.2", "edit", edited_rule=retitled)["dependencySha256"] != original
    assert act(directory, "r-5.1.2", "reset")["dependencySha256"] == original


# ── the approved export ───────────────────────────────────────────────────────────────────────────────────────────────
def accept_scopes(directory):
    for key in rv.review_state("doc", directory)["scopes"]:
        act(directory, key, "accept", reason="exclusions checked")


def test_export_needs_every_dependency_accepted(job):
    directory, _ = job
    accept_scopes(directory)
    act(directory, "r-7.3.1", "accept")
    with pytest.raises(rv.ExportBlocked) as blocked:
        rv.approved_export("doc", directory)
    assert blocked.value.invalid == [{"id": "r-7.3.1", "issues": ["depends on rule def-g_min, which is not accepted"]}]
    act(directory, "def-g_min", "accept")
    out = rv.approved_export("doc", directory)
    assert [r["id"] for r in out["rules"]] == ["def-g_min", "r-7.3.1"]
    assert all(r["review"]["status"] == "approved" for r in out["rules"])
    assert list(rule_set_validator().iter_errors(out)) == []
    assert [f for f in validate(out).findings if f["category"] == "invalid_logic"] == []
    assert set(out["facts"]) < set(SPEC["facts"]) and "stair.clear_width" not in out["facts"]  # only what is needed
    assert out["_generation"]["review"]["dependencySha256"].keys() == {"def-g_min", "r-7.3.1"}


def test_a_stale_acceptance_is_not_exported(job):
    directory, _ = job
    accept_scopes(directory)
    act(directory, "def-g_min", "accept")
    act(directory, "r-7.3.1", "accept")
    act(directory, "r-5.1.2", "accept")
    changed_def = copy.deepcopy(rule(SPEC, "def-g_min"))
    changed_def["title"] = "geändert"
    act(directory, "def-g_min", "accept", edited_rule=changed_def)  # wording only: r-7.3.1 stays valid
    assert rv.review_state("doc", directory)["rules"]["r-7.3.1"]["stale"] is False
    stricter = copy.deepcopy(changed_def)
    stricter["means"] = {"value": 999, "unit": "mm"}
    act(directory, "def-g_min", "edit", edited_rule=stricter)
    out = rv.approved_export("doc", directory)
    assert [r["id"] for r in out["rules"]] == ["r-5.1.2"]


def test_references_to_rules_outside_the_export_keep_only_their_citation():
    data = copy.deepcopy(SPEC)
    rule(data, "r-5.1.2").setdefault("references", []).append({"citation": "7.1", "rule": "r-7.1.1", "relationship": "related_to"})
    built = review.export(data, {"r-5.1.2": rule(data, "r-5.1.2")})
    assert built["ruleset"]["rules"][0]["references"][-1] == {"citation": "7.1", "relationship": "related_to"}
    assert built["droppedReferences"] == [{"id": "r-5.1.2", "rule": "r-7.1.1"}]
    assert rule(data, "r-5.1.2")["references"][-1]["rule"] == "r-7.1.1"  # the input is not changed


def test_a_waived_derogation_is_left_out_but_any_other_blocks():
    accepted = {"r-7": rule(DE, "r-7")}
    with pytest.raises(review.Incomplete):
        review.export(DE, accepted)
    out = review.export(DE, accepted, waived={"d-9"})  # a reviewer decided that the exception does not apply
    assert [r["id"] for r in out["ruleset"]["rules"]] == ["r-7"]


def test_a_derogation_with_an_unresolved_target_is_not_exported():
    data = copy.deepcopy(DE)
    rule(data, "d-9")["target"] = {"element": "doc/does-not-exist"}
    with pytest.raises(review.Incomplete) as e:
        review.export(data, {"d-9": rule(data, "d-9")})
    assert "unresolved" in json.dumps(e.value.problems)


# ── historical Rule JSON 2.0 jobs ─────────────────────────────────────────────────────────────────────────────────────
def test_a_historical_2_0_job_asks_for_a_new_extraction_and_keeps_its_decisions(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    old = {"rules": [{"id": "r-1", "type": "obligation", "text": "x", "source": {"documentId": "d", "elements": ["a"]}}]}
    (tmp_path / RULE_JSON).write_text(json.dumps(old), encoding="utf-8")
    storage.append_event("doc", "sha256:old", "r-1", "sha256:x", 0, "accept", "accepted", "T", None, None)
    for call in (lambda: rv.review_state("doc", tmp_path), lambda: rv.approved_export("doc", tmp_path),
                 lambda: rv.rule_history("doc", tmp_path, "r-1")):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 409 and e.value.detail == rv.LEGACY_RULES
        assert e.value.headers == {"X-ODOS-Error": "legacy_rule_json"}
    assert len(storage.events) == 1 and json.loads((tmp_path / RULE_JSON).read_text()) == old  # nothing migrated or deleted


def test_carried_decisions_of_a_new_revision_lapse_when_their_dependencies_changed(tmp_path, monkeypatch):
    storage = Storage()
    for name in ("latest_events", "earlier_event_count", "history", "append_event"):
        monkeypatch.setattr(rv.repo, name, getattr(storage, name))
    before = review.dependency_hashes(SPEC)
    data = edited(SPEC, lambda d: d["facts"]["stair.clear_width"].update(unit="cm"))
    carried = {rid: {"ruleSha256": rv.canonical_sha256(rule(SPEC, rid)), "dependencySha256": before[rid], "state": "accepted",
                     "at": "2026-12-01T00:00:00+00:00", "reviewer": "T", "reason": None, "effectiveRule": None}
               for rid in ("r-5.1.1", "r-5.1.2")}
    data["_generation"] = {"generatedAt": "2026-12-03T11:00:00+00:00", "carriedReviews": carried}
    (tmp_path / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    state = rv.review_state("doc", tmp_path)["rules"]
    assert state["r-5.1.2"]["state"] == "accepted"
    assert state["r-5.1.1"]["state"] == "pending" and state["r-5.1.1"]["stale"]


# ── scopes are reviewed with the rules (since 2026-12-04) ─────────────────────────────────────────────────────────────
def test_every_scope_has_a_review_entry_with_the_rules_it_governs(job):
    directory, _ = job
    state = rv.review_state("doc", directory)
    assert set(state["scopes"]) == {f"scope:{s['id']}" for s in SPEC["scopes"]}
    for key, entry in state["scopes"].items():
        assert entry["kind"] == "scope" and entry["state"] == "pending" and entry["affectedRules"]
        assert set(entry["affectedRules"]) <= {r["id"] for r in SPEC["rules"]}
    assert state["scopeCounts"]["pending"] == len(SPEC["scopes"])
    assert "scope:" not in "".join(state["rules"])  # the rule counts stay rule counts


def test_an_accepted_rule_is_not_exported_while_a_scope_that_governs_it_is_not_accepted(job):
    directory, _ = job
    act(directory, "r-5.1.2", "accept")
    state = rv.review_state("doc", directory)
    governing = [k for k, e in state["scopes"].items() if "r-5.1.2" in e["affectedRules"]]
    assert governing and state["export"]["ready"] is False and set(state["export"]["blockedByScopes"]) == set(governing)
    with pytest.raises(rv.ExportBlocked) as blocked:
        rv.approved_export("doc", directory)
    assert {b["id"] for b in blocked.value.invalid} == set(governing)
    assert "is not reviewed" in blocked.value.invalid[0]["issues"][0]
    act(directory, governing[0], "reject", reason="exclusions incomplete")
    with pytest.raises(rv.ExportBlocked, match="cannot be exported") as blocked:
        rv.approved_export("doc", directory)
    assert any("was rejected" in i for b in blocked.value.invalid for i in b["issues"])
    for key in governing:
        act(directory, key, "accept", reason="checked")
    out = rv.approved_export("doc", directory)
    assert [r["id"] for r in out["rules"]] == ["r-5.1.2"]
    assert set(out["_generation"]["review"]["scopes"]) == {k[len("scope:"):] for k in governing}
    assert all(s["state"] == "accepted" for s in out["_generation"]["review"]["scopes"].values())


def test_editing_a_scope_makes_the_acceptance_of_the_rules_it_governs_stale(job):
    directory, _ = job
    accept_scopes(directory)
    act(directory, "r-5.1.2", "accept")
    key = next(k for k, e in rv.review_state("doc", directory)["scopes"].items() if "r-5.1.2" in e["affectedRules"])
    scope = copy.deepcopy(next(s for s in SPEC["scopes"] if f"scope:{s['id']}" == key))
    scope["unless"] = [*(scope.get("unless") or []), {"unresolved": "Geräte für Versuchszwecke", "reason": "kein Fakt deklariert"}]
    entry = act(directory, key, "edit", edited_rule=scope)
    assert entry["edited"] and entry["state"] == "pending"
    state = rv.review_state("doc", directory)
    assert state["rules"]["r-5.1.2"]["stale"] is True and state["rules"]["r-5.1.2"]["state"] == "pending"
    with pytest.raises(HTTPException, match="cannot be changed"):
        act(directory, key, "edit", edited_rule={**scope, "governs": "doc/c-99"})
    assert act(directory, key, "reset")["edited"] is False
    assert rv.review_state("doc", directory)["rules"]["r-5.1.2"]["stale"] is False


def test_a_scope_with_unresolved_exclusions_is_accepted_only_with_a_reason(job):
    directory, _ = job
    key, entry = next(iter(rv.review_state("doc", directory)["scopes"].items()))
    scope = copy.deepcopy(next(s for s in SPEC["scopes"] if f"scope:{s['id']}" == key))
    scope["unless"] = [*(scope.get("unless") or []), {"unresolved": "Geräte für Versuchszwecke", "reason": "kein Fakt deklariert"}]
    edited = act(directory, key, "edit", edited_rule=scope)
    assert edited["unresolvedExclusions"] == [len(scope["unless"])]
    with pytest.raises(HTTPException, match="unresolved exclusion"):
        act(directory, key, "accept")
    assert act(directory, key, "accept", reason="Versuchsgeräte kommen in diesem Projekt nicht vor")["state"] == "accepted"
