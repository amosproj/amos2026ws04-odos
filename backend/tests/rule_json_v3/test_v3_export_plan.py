"""The export plan (F-4, F-5, F-6a, F-6b of the upstream audit of 11 December 2026).

One plan, computed by the server, says which accepted rules the approved export contains and which it leaves out, and
why; the review state shows that plan and the export makes it. These tests use small invented rule sets of several
domains (a building ordinance, a machine-guard standard, a records-retention act, a food-hygiene code, and the
fixtures of the other 3.0 tests). The expected sets were read off the rule sets by hand, not computed with the code
under test. Nothing here calls a model or needs the database."""

from __future__ import annotations

import copy
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest

from odos import rule_reviews as rv
from odos.artifact_names import RULE_JSON
from odos.rule_json import export_plan, model, review
from odos.rule_json.schemas import rule_set_validator
from odos.rule_json.validate import validate

FIX = Path(__file__).parent / "fixtures"
AT = datetime(2026, 12, 11, tzinfo=timezone.utc)


def q(fact: str, op: str, value: float, unit: str) -> dict:
    return {"op": op, "args": [{"fact": fact}, {"value": value, "unit": unit}]}


# ── invented rule sets ────────────────────────────────────────────────────────────────────────────────────────────────
def hall_ordinance() -> dict:
    """A building ordinance (German, invented): a definition of a derived fact and two requirements that read it."""
    return {"schemaVersion": "3.0", "document": {"id": "ehallv-2061", "title": "Erfundene Hallenverordnung (fiktiv)", "language": "de"},
            "entities": {"flur": {"label": "Flur"}},
            "facts": {"flur.breite": {"label": "lichte Breite", "type": "quantity", "unit": "m"},
                      "flur.laenge": {"label": "Länge", "type": "quantity", "unit": "m"},
                      "flur.fuehrt_zu_ausgang": {"label": "führt zu einem Ausgang ins Freie", "type": "boolean"},
                      "flur.ist_notwendig": {"label": "notwendiger Flur", "type": "boolean"}},
            "rules": [
                {"id": "def-1", "type": "definition", "defines": "flur.ist_notwendig", "text": "Notwendig ist ein Flur, der zu einem Ausgang ins Freie führt.",
                 "means": {"fact": "flur.fuehrt_zu_ausgang"}, "src": ["doc/par-1/abs-1"]},
                {"id": "r-2-1", "type": "requirement", "modality": "must", "subject": "flur", "text": "Notwendige Flure müssen mindestens 1,20 m breit sein.",
                 "when": {"fact": "flur.ist_notwendig"}, "require": q("flur.breite", ">=", 1.2, "m"), "src": ["doc/par-2/abs-1"]},
                {"id": "r-2-2", "type": "requirement", "modality": "must", "subject": "flur", "text": "Notwendige Flure dürfen höchstens 30 m lang sein.",
                 "when": {"fact": "flur.ist_notwendig"}, "require": q("flur.laenge", "<=", 30, "m"), "src": ["doc/par-2/abs-2"]},
                {"id": "r-3", "type": "requirement", "modality": "must", "subject": "flur", "text": "Jeder Flur muss mindestens 0,90 m breit sein.",
                 "require": q("flur.breite", ">=", 0.9, "m"), "src": ["doc/par-3"]},
            ]}


def machine_standard(effect: str = "not_applicable") -> dict:
    """A machine-guard standard (English, invented): one derogation of clause 4 reaches the requirements of 4.1 and 4.2."""
    derogation = {"id": "d-6", "type": "derogation", "subject": "machine", "text": "Clause 4 does not apply to prototypes on a test bench.",
                  "target": {"element": "doc/c-4"}, "when": {"fact": "machine.is_prototype"}, "effect": effect, "src": ["doc/c-6"]}
    if effect == "replace":
        derogation["text"] = "For prototypes, a fence of at least 1000 mm replaces clause 4."
        derogation["require"] = q("machine.fence_height", ">=", 1000, "mm")
    return {"schemaVersion": "3.0", "document": {"id": "fmg-1", "title": "Fictional machine guard standard FMG-1", "language": "en"},
            "entities": {"machine": {"label": "Machine"}},
            "facts": {"machine.guard_height": {"label": "guard height", "type": "quantity", "unit": "mm"},
                      "machine.fence_height": {"label": "fence height", "type": "quantity", "unit": "mm"},
                      "machine.interlock": {"label": "guard interlocked", "type": "boolean"},
                      "machine.emergency_stop": {"label": "emergency stop fitted", "type": "boolean"},
                      "machine.is_prototype": {"label": "prototype on a test bench", "type": "boolean"}},
            "rules": [
                {"id": "r-4.1", "type": "requirement", "modality": "must", "subject": "machine", "text": "Guards shall be at least 1400 mm high.",
                 "require": q("machine.guard_height", ">=", 1400, "mm"), "src": ["doc/c-4/c-4_1"]},
                {"id": "r-4.2", "type": "requirement", "modality": "must", "subject": "machine", "text": "Guards shall be interlocked.",
                 "require": {"fact": "machine.interlock"}, "src": ["doc/c-4/c-4_2"]},
                {"id": "r-5.1", "type": "requirement", "modality": "must", "subject": "machine", "text": "Every machine shall have an emergency stop.",
                 "require": {"fact": "machine.emergency_stop"}, "src": ["doc/c-5/c-5_1"]},
                derogation,
            ]}


def retention_act() -> dict:
    """A records-retention act (English, invented): a chain of definitions (archivable <- sensitive) and a requirement."""
    return {"schemaVersion": "3.0", "document": {"id": "frra-2061", "title": "Fictional Records Retention Act", "language": "en"},
            "entities": {"record": {"label": "Record"}},
            "facts": {"record.is_personal": {"label": "contains personal data", "type": "boolean"},
                      "record.is_sensitive": {"label": "sensitive record", "type": "boolean"},
                      "record.is_archivable": {"label": "archivable record", "type": "boolean"},
                      "record.encrypted": {"label": "stored encrypted", "type": "boolean"},
                      "record.indexed": {"label": "listed in the index", "type": "boolean"}},
            "rules": [
                {"id": "def-s", "type": "definition", "defines": "record.is_sensitive", "text": "A record is sensitive if it contains personal data.",
                 "means": {"fact": "record.is_personal"}, "src": ["doc/s-1/a"]},
                {"id": "def-a", "type": "definition", "defines": "record.is_archivable", "text": "A record is archivable unless it is sensitive.",
                 "means": {"op": "not", "args": [{"fact": "record.is_sensitive"}]}, "src": ["doc/s-1/b"]},
                {"id": "r-2", "type": "requirement", "modality": "must", "subject": "record", "text": "Archivable records shall be stored encrypted.",
                 "when": {"fact": "record.is_archivable"}, "require": {"fact": "record.encrypted"}, "src": ["doc/s-2"]},
                {"id": "r-3", "type": "requirement", "modality": "must", "subject": "record", "text": "Every record shall be listed in the index.",
                 "require": {"fact": "record.indexed"}, "src": ["doc/s-3"]},
            ]}


def hygiene_code(cycle: bool = False) -> dict:
    """A food-hygiene code (English, invented): a requirement that applies where another one applies."""
    rules = [
        {"id": "r-1", "type": "requirement", "modality": "must", "subject": "kitchen", "text": "Kitchens handling raw meat shall have a separate sink.",
         "when": {"fact": "kitchen.handles_raw_meat"}, "require": {"fact": "kitchen.separate_sink"}, "src": ["doc/p-1"]},
        {"id": "r-2", "type": "requirement", "modality": "must", "subject": "kitchen", "text": "Where paragraph 1 applies, the sink shall have hot water.",
         "when": {"rule": "r-1", "is": "applicable"}, "require": {"fact": "kitchen.hot_water"}, "src": ["doc/p-2"]},
        {"id": "r-3", "type": "requirement", "modality": "must", "subject": "kitchen", "text": "Kitchens shall be cleaned daily.",
         "require": {"fact": "kitchen.cleaned_daily"}, "src": ["doc/p-3"]},
    ]
    if cycle:  # paragraph 1 now also applies only where paragraph 2 applies: a circular reference
        rules[0]["when"] = {"op": "and", "args": [{"fact": "kitchen.handles_raw_meat"}, {"rule": "r-2", "is": "applicable"}]}
    return {"schemaVersion": "3.0", "document": {"id": "fhc-2061", "title": "Fictional food hygiene code", "language": "en"},
            "entities": {"kitchen": {"label": "Kitchen"}},
            "facts": {f"kitchen.{n}": {"label": n.replace("_", " "), "type": "boolean"}
                      for n in ("handles_raw_meat", "separate_sink", "hot_water", "cleaned_daily")},
            "rules": rules}


@pytest.mark.parametrize("build", [hall_ordinance, machine_standard, lambda: machine_standard("replace"), retention_act, hygiene_code])
def test_the_invented_rule_sets_are_valid(build):
    data = build()
    assert list(rule_set_validator().iter_errors(data)) == []
    assert [f for f in validate(data).findings if f["category"] == "invalid_logic"] == []


# ── a review state without the database ──────────────────────────────────────────────────────────────────────────────
def decide(data: dict, accepted=(), rejected=(), stale=(), scopes=None, not_applicable=(), stale_not_applicable=()):
    """The export plan of `data` with these decisions, through the review state's own code (`rv._RuleSet`, `rv._plan`).
    `rejected`: rejected as incorrectly extracted; `not_applicable`: derogations a reviewer decided do not apply.
    `stale`, `stale_not_applicable`: such decisions made on content that changed since. `scopes`: the scopes accepted
    (default all)."""
    hashes = review.dependency_hashes(data)
    events = {}
    for sid in (review.scopes_by_id(data) if scopes is None else scopes):
        events[review.scope_key(sid)] = {"id": len(events) + 1, "decision": "accepted", "edited_rule": None, "reviewer": "T",
                                         "reason": "checked", "created_at": AT, "rule_sha256": review.scope_dependency_sha256(data, sid)}
    for decision, ids, kind in (("accepted", accepted, None), ("rejected", rejected, "extraction_error"), ("accepted", stale, None),
                                ("rejected", not_applicable, "not_applicable"), ("rejected", stale_not_applicable, "not_applicable")):
        for rid in ids:
            events[rid] = {"id": len(events) + 1, "decision": decision, "edited_rule": None, "reviewer": "T",
                           "reason": "the exception concerns another kind of machine" if kind == "not_applicable" else "r",
                           "rejection": kind, "created_at": AT,
                           "rule_sha256": "outdated" if rid in stale or rid in stale_not_applicable else hashes[rid]}
    rules = model.rules_by_id(data)
    ruleset = rv._RuleSet(data, events, None)
    entries = {rid: ruleset.entry(rule, events.get(rid)) for rid, rule in rules.items()}
    scopes = ruleset.scope_entries(data, events)
    plan = rv._plan(ruleset, entries, scopes, events, "x")
    ruleset.annotate_dependents(entries, plan)
    return plan, entries


def reasons(plan) -> dict[str, list[tuple]]:
    return {e["id"]: sorted((r["code"], r.get("rule") or r.get("scope") or "") for r in e["reasons"]) for e in plan.excluded}


def exported_ids(plan) -> list[str]:
    return [r["id"] for r in plan.built["ruleset"]["rules"]] if plan.built else []


def assert_self_contained(plan, data):
    """The final guard of every exported plan: valid on its own, nothing dangling, only approvals."""
    out = plan.built["ruleset"]
    assert list(rule_set_validator().iter_errors(out)) == []
    assert [f for f in validate(out).findings if f["category"] == "invalid_logic"] == []
    assert all(r["review"]["status"] == "approved" for r in out["rules"])
    graph = review.needs_graph(data)
    kept = {r["id"] for r in out["rules"]}
    assert all(not graph[r].unmet(kept, {o["derogation"] for o in plan.omitted_derogations}) for r in kept)


# ── F-4: the largest self-contained subset, with every exclusion named ───────────────────────────────────────────────
def test_a_rejected_definition_excludes_exactly_its_readers():
    data = hall_ordinance()
    plan, _ = decide(data, accepted=["r-2-1", "r-2-2", "r-3"], rejected=["def-1"])
    assert plan.status == "partial" and plan.needs_acknowledgement and not plan.ready
    assert plan.exportable == exported_ids(plan) == ["r-3"]
    assert reasons(plan) == {"r-2-1": [("dependency_rejected", "def-1")], "r-2-2": [("dependency_rejected", "def-1")]}
    assert all(e["rootCauses"] == ["def-1"] for e in plan.excluded)
    assert plan.message == "1 of 3 accepted rules will be exported; 2 will not: 2 are waiting for rejected rule def-1."
    assert_self_contained(plan, data)


def test_a_pending_definition_is_named_as_not_accepted_and_accepting_it_completes_the_export():
    data = hall_ordinance()
    plan, _ = decide(data, accepted=["r-2-1", "r-3"])
    assert reasons(plan) == {"r-2-1": [("dependency_not_accepted", "def-1")]}
    plan, _ = decide(data, accepted=["def-1", "r-2-1", "r-3"])
    assert (plan.status, plan.ready, plan.excluded, plan.exportable) == ("complete", True, [], ["def-1", "r-2-1", "r-3"])
    assert plan.message == "All 3 accepted rules will be exported."


def test_nothing_exportable_is_blocked_not_partial():
    plan, _ = decide(hall_ordinance(), accepted=["r-2-1"], rejected=["def-1"])
    assert (plan.status, plan.exportable, plan.built) == ("blocked", [], None)
    assert plan.problems() == [{"id": "r-2-1", "issues": ["depends on rule def-1, which was rejected"]}]
    assert plan.message.startswith("The accepted rule cannot be exported: it is waiting for rejected rule def-1")


def test_rejected_and_pending_rules_are_never_exported_as_approved():
    plan, entries = decide(retention_act(), accepted=["r-3", "def-s"], rejected=["r-2"])
    assert plan.exportable == ["def-s", "r-3"]
    assert {r["id"]: r["review"]["status"] for r in plan.built["ruleset"]["rules"]} == {"def-s": "approved", "r-3": "approved"}
    assert entries["def-a"]["state"] == "pending" and "def-a" not in exported_ids(plan)


def test_transitive_dependencies_name_the_root_cause():
    data = retention_act()
    plan, entries = decide(data, accepted=["def-a", "r-2", "r-3"], rejected=["def-s"])
    assert plan.exportable == ["r-3"]
    assert reasons(plan) == {"def-a": [("dependency_rejected", "def-s")], "r-2": [("dependency_excluded", "def-a")]}
    assert {e["id"]: e["rootCauses"] for e in plan.excluded} == {"def-a": ["def-s"], "r-2": ["def-s"]}
    assert "2 are waiting for rejected rule def-s" in plan.message


def test_an_accepted_but_invalid_dependency_excludes_its_dependents_and_marks_them_blocked_by_dependency():
    data = retention_act()
    review_rule = next(r for r in data["rules"] if r["id"] == "def-s")
    review_rule["means"] = q("record.is_personal", ">=", 3, "mm")  # a boolean compared with a length: not valid
    assert any(f["rule"] == "def-s" and f["category"] == "invalid_logic" for f in validate(data).findings)
    plan, entries = decide(data, accepted=["def-s", "def-a", "r-2", "r-3"])
    assert plan.exportable == ["r-3"]
    assert reasons(plan)["def-s"][0][0] == "invalid"
    assert reasons(plan)["def-a"] == [("dependency_excluded", "def-s")]
    # F-6a: valid rules whose meaning depends on an invalid one say so in the review state, decided or not
    assert entries["def-a"]["blockedByDependency"] == ["def-s"] and entries["r-2"]["blockedByDependency"] == ["def-s"]
    assert entries["r-3"]["blockedByDependency"] == [] and entries["def-s"]["blockedByDependency"] == []
    assert entries["def-a"]["validity"]["valid"] is True  # a review state, not a finding of the rule itself


def test_a_missing_dependency_is_named():
    data = hygiene_code()
    data["rules"][1]["when"] = {"rule": "r-9", "is": "applicable"}  # refers to a rule the set does not contain
    plan, _ = decide(data, accepted=["r-2", "r-3"])
    assert "r-2" not in plan.exportable and "r-3" in plan.exportable
    assert reasons(plan)["r-2"][0][0] in ("invalid", "dependency_missing")  # the validator reports an unknown rule as invalid


def test_rule_references_are_dependencies_and_a_cycle_goes_out_as_a_whole():
    plan, _ = decide(hygiene_code(), accepted=["r-2", "r-3"])
    assert plan.exportable == ["r-3"] and reasons(plan) == {"r-2": [("dependency_not_accepted", "r-1")]}
    data = hygiene_code(cycle=True)
    assert any(f["code"] == "cycle" for f in validate(data).findings)
    plan, entries = decide(data, accepted=["r-1", "r-2", "r-3"])
    assert plan.exportable == ["r-3"] and {e["id"] for e in plan.excluded} == {"r-1", "r-2"}
    assert set().union(*(set(e["rootCauses"]) for e in plan.excluded)) <= {"r-1", "r-2"}


def test_the_fixpoint_keeps_a_complete_cycle_and_drops_it_as_a_whole():
    graph = {"a": review.Needs(all={"b"}), "b": review.Needs(all={"a"}), "c": review.Needs(all={"b"}), "d": review.Needs()}
    assert review.consistent_subset({"a", "b", "c", "d"}, graph)[0] == {"a", "b", "c", "d"}
    keep, unmet = review.consistent_subset({"a", "c", "d"}, graph)
    assert keep == {"d"} and unmet == {"a": {"b"}, "c": {"b"}}


# ── F-6b: a derogation of several requirements does not tie them together ───────────────────────────────────────────
def test_a_shared_derogation_does_not_block_its_other_targets():
    data = machine_standard()
    assert {(r.status, r.rule) for r in model.resolve_targets(data).of("d-6")} == {("resolved", "r-4.1"), ("resolved", "r-4.2")}
    # before the fix, r-4.1 depended on r-4.2 through the derogation, and the whole export was refused
    assert "r-4.2" in review.closure(data, "r-4.1").rules
    plan, _ = decide(data, accepted=["r-4.1", "d-6", "r-5.1"], rejected=["r-4.2"])
    assert (plan.status, plan.exportable, plan.excluded) == ("complete", ["r-4.1", "r-5.1", "d-6"], [])
    assert plan.projected_derogations == [{"derogation": "d-6", "exportedTargets": ["r-4.1"], "notExported": ["r-4.2"]}]
    again = model.resolve_targets(plan.built["ruleset"]).of("d-6")
    assert [(r.status, r.rule) for r in again] == [("resolved", "r-4.1")]  # the exception still applies to 4.1 in the export
    assert_self_contained(plan, data)


def test_a_requirement_is_never_exported_without_a_derogation_that_changes_it():
    data = machine_standard()
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1"])  # d-6 pending
    assert plan.exportable == ["r-5.1"]
    assert reasons(plan) == {"r-4.1": [("dependency_not_accepted", "d-6")], "r-4.2": [("dependency_not_accepted", "d-6")]}
    assert "2 are waiting for pending rule d-6" in plan.message


def test_an_ambiguous_derogation_is_not_made_precise_by_leaving_out_one_of_its_targets():
    data = machine_standard("replace")  # one replacement for two requirements: ambiguous
    assert {r.status for r in model.resolve_targets(data).of("d-6")} == {"ambiguous"}
    plan, _ = decide(data, accepted=["r-4.1", "d-6", "r-5.1"], rejected=["r-4.2"])
    assert plan.exportable == ["r-5.1"]
    assert reasons(plan)["d-6"][0][0] == "derogation_target"
    assert reasons(plan)["r-4.1"] == [("dependency_excluded", "d-6")]  # 4.1 without its (unclear) exception: never


def test_the_export_refuses_a_derogation_whose_target_would_resolve_differently():
    data = machine_standard()
    built = review.export(data, {r: model.rules_by_id(data)[r] for r in ("r-4.1", "d-6")})
    assert built["projectedDerogations"] == [{"derogation": "d-6", "exportedTargets": ["r-4.1"], "notExported": ["r-4.2"]}]
    # a replacement meant for two requirements is ambiguous; with one of them left out it would read as precise
    ambiguous = machine_standard("replace")
    by_id = model.rules_by_id(ambiguous)
    alone = {**ambiguous, "rules": [by_id["r-4.1"], by_id["d-6"]]}
    projected, moved = review._projection(ambiguous, alone, review.Context(ambiguous), model.default_parent)
    assert projected == [] and [m["id"] for m in moved] == ["d-6"]
    assert "r-4.1 (resolved) instead of r-4.1 (ambiguous)" in moved[0]["issues"][0]


def test_a_derogation_whose_targets_are_all_left_out_is_left_out():
    plan, _ = decide(machine_standard(), accepted=["d-6", "r-5.1"], rejected=["r-4.1", "r-4.2"])
    assert plan.exportable == ["r-5.1"] and reasons(plan) == {"d-6": [("no_exported_target", "")]}


def limited_exception() -> dict:
    """The machine standard with a limit of its exception, extracted as a derogation of the derogation (no valid target)."""
    data = machine_standard()
    data["facts"]["machine.public_demonstration"] = {"label": "shown in a public demonstration", "type": "boolean"}
    data["rules"].append({"id": "d-7", "type": "derogation", "subject": "machine", "target": {"rule": "d-6"}, "effect": "not_applicable",
                          "text": "The exception of clause 6 does not apply to prototypes shown in a public demonstration.",
                          "when": {"fact": "machine.public_demonstration"}, "src": ["doc/c-7"]})
    return data


def test_a_rule_is_not_exported_without_the_limit_that_names_it_even_when_that_limit_has_no_valid_target():
    """Exporting d-6 without d-7 would let the exception apply where the text withdraws it (a false compliant result):
    d-6 waits for d-7, and the requirements d-6 changes wait with it. The unrelated requirement is exported."""
    data = limited_exception()
    graph = review.needs_graph(data)
    assert graph["d-6"].derogations == {"d-7"} and graph["r-4.1"].derogations == {"d-6"}
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1", "d-6", "d-7"])
    assert plan.exportable == ["r-5.1"]
    why = reasons(plan)
    assert why["d-7"] == [("derogation_target", "")]
    assert set(why) == {"r-4.1", "r-4.2", "d-6", "d-7"}
    assert "d-7" in next(e for e in plan.excluded if e["id"] == "d-6")["rootCauses"]
    assert "waiting for derogation d-7, whose target is unresolved" in plan.message
    # the reviewer's decision that the limit does not apply releases the rules; rejecting it as an error does not
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1", "d-6"], not_applicable=["d-7"])
    assert plan.exportable == ["r-4.1", "r-4.2", "r-5.1", "d-6"]
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1", "d-6"], rejected=["d-7"])
    assert plan.exportable == ["r-5.1"]


# ── the derogation safety policy: a rejected exception is not an exception that does not apply ──────────────────────
def test_a_derogation_rejected_as_incorrectly_extracted_blocks_the_requirements_it_changes():
    plan, entries = decide(machine_standard(), accepted=["r-4.1", "r-4.2", "r-5.1"], rejected=["d-6"])
    assert entries["d-6"]["rejection"] == "extraction_error"
    assert (plan.status, plan.exportable, plan.omitted_derogations) == ("partial", ["r-5.1"], [])  # 5.1 is unrelated
    assert reasons(plan) == {"r-4.1": [("derogation_rejected", "d-6")], "r-4.2": [("derogation_rejected", "d-6")]}
    assert all(e["rootCauses"] == ["d-6"] for e in plan.excluded)
    assert "still applies" in plan.excluded[0]["reasons"][0]["issues"][0]
    assert plan.message == ("1 of 3 accepted rules will be exported; 2 will not: 2 are waiting for rejected derogation "
                            "(exception unresolved) d-6.")
    assert_self_contained(plan, machine_standard())


def test_an_exception_a_reviewer_decided_does_not_apply_is_left_out_and_named_with_the_decision():
    plan, entries = decide(machine_standard(), accepted=["r-4.1", "r-4.2", "r-5.1"], not_applicable=["d-6"])
    assert entries["d-6"]["rejection"] == "not_applicable"
    assert (plan.status, plan.exportable) == ("complete", ["r-4.1", "r-4.2", "r-5.1"])
    decision = {"reason": "a reviewer decided that the exception does not apply", "reviewer": "T",
                "justification": "the exception concerns another kind of machine", "decidedAt": AT.isoformat()}
    assert plan.omitted_derogations == [{"rule": "r-4.1", "derogation": "d-6", **decision}, {"rule": "r-4.2", "derogation": "d-6", **decision}]
    assert "d-6" not in exported_ids(plan)
    assert_self_contained(plan, machine_standard())


def test_a_rejection_only_waives_the_derogation_it_names_and_leaves_unrelated_requirements_exportable():
    data = machine_standard()
    by_id = model.rules_by_id(data)
    by_id["d-6"]["target"] = {"element": "doc/c-4/c-4_1"}  # the exception reaches 4.1 only
    by_id["d-6"]["text"] = "Clause 4.1 does not apply to prototypes on a test bench."
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1"], rejected=["d-6"])
    assert plan.exportable == ["r-4.2", "r-5.1"] and reasons(plan) == {"r-4.1": [("derogation_rejected", "d-6")]}


def test_a_shared_exception_rejected_as_an_error_blocks_every_requirement_it_reaches_and_only_those():
    data = machine_standard()
    plan, _ = decide(data, accepted=["r-4.1", "r-4.2", "r-5.1"], rejected=["d-6"])
    assert {e["id"] for e in plan.excluded} == {"r-4.1", "r-4.2"}
    # an ambiguous replacement rejected as an error leaves both requirements without a known exception: both out
    plan, _ = decide(machine_standard("replace"), accepted=["r-4.1", "r-4.2", "r-5.1"], rejected=["d-6"])
    assert plan.exportable == ["r-5.1"] and {e["id"] for e in plan.excluded} == {"r-4.1", "r-4.2"}


def test_a_decision_that_an_exception_does_not_apply_lapses_when_what_it_was_made_on_changes():
    plan, entries = decide(machine_standard(), accepted=["r-4.1", "r-4.2", "r-5.1"], stale_not_applicable=["d-6"])
    assert entries["d-6"]["state"] == "pending" and entries["d-6"]["staleDecision"] == "rejected"
    assert plan.exportable == ["r-5.1"] and reasons(plan)["r-4.1"] == [("dependency_stale", "d-6")]


def test_a_requirement_rejected_by_the_reviewer_is_never_a_waiver_for_anything():
    # only a derogation can be waived; a rejected definition or requirement is never "not applicable"
    plan, _ = decide(hall_ordinance(), accepted=["r-2-1", "r-3"], not_applicable=["def-1"])
    assert plan.exportable == ["r-3"] and reasons(plan) == {"r-2-1": [("dependency_rejected", "def-1")]}


def test_an_invalid_derogation_rejected_as_an_error_marks_its_targets_blocked_by_dependency():
    data = machine_standard()
    model.rules_by_id(data)["d-6"]["when"] = q("machine.is_prototype", ">=", 3, "mm")  # a boolean compared with a length
    plan, entries = decide(data, accepted=["r-4.1", "r-5.1"], rejected=["d-6"])
    assert entries["r-4.1"]["blockedByDependency"] == ["d-6"] and plan.exportable == ["r-5.1"]
    plan, entries = decide(data, accepted=["r-4.1", "r-5.1"], not_applicable=["d-6"])
    assert entries["r-4.1"]["blockedByDependency"] == [] and plan.exportable == ["r-4.1", "r-5.1"]


def test_rejecting_a_rule_tells_the_reviewer_what_the_export_would_lose():
    plan, entries = decide(machine_standard(), accepted=["r-4.1", "r-4.2", "d-6", "r-5.1"])
    assert plan.status == "complete"
    # rejected as an error, the exception still applies: both requirements would leave the export; decided not to
    # apply, both would be exported without it
    assert entries["d-6"]["requiredBy"] == ["r-4.1", "r-4.2"] and entries["d-6"]["exportedWithoutIt"] == ["r-4.1", "r-4.2"]
    assert entries["r-4.1"]["requiredBy"] == [] and "exportedWithoutIt" not in entries["r-4.1"]  # d-6 still has r-4.2
    plan, entries = decide(hall_ordinance(), accepted=["def-1", "r-2-1", "r-2-2", "r-3"])
    assert entries["def-1"]["requiredBy"] == ["r-2-1", "r-2-2"] and "requiredBy" not in entries["r-3"]


# ── stale decisions ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_dependency_whose_acceptance_went_stale_is_named_as_stale():
    plan, entries = decide(hall_ordinance(), accepted=["r-2-1", "r-3"], stale=["def-1"])
    assert entries["def-1"]["state"] == "pending" and entries["def-1"]["staleDecision"] == "accepted"
    assert reasons(plan) == {"r-2-1": [("dependency_stale", "def-1")]}
    assert "stale" in plan.excluded[0]["reasons"][0]["issues"][0]


def test_a_stale_acceptance_is_not_an_acceptance():
    plan, _ = decide(hall_ordinance(), accepted=["def-1", "r-3"], stale=["r-2-1"])
    assert plan.accepted == ["def-1", "r-3"] and plan.status == "complete" and "r-2-1" not in exported_ids(plan)


def test_carried_decisions_without_their_hash_lapse_and_name_the_stale_dependency(tmp_path, monkeypatch):
    data = hall_ordinance()
    hashes = review.dependency_hashes(data)
    carried = {rid: {"ruleSha256": rv.canonical_sha256(model.rules_by_id(data)[rid]), "state": "accepted", "at": AT.isoformat(),
                     "reviewer": "T", "reason": None, "effectiveRule": None, **({"dependencySha256": hashes[rid]} if rid != "def-1" else {})}
               for rid in ("def-1", "r-2-1", "r-3")}
    data["_generation"] = {"generatedAt": "2026-12-11T10:00:00+00:00", "carriedReviews": carried}
    (tmp_path / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(rv.repo, "latest_events", lambda document_id, extraction_id: {})
    monkeypatch.setattr(rv.repo, "earlier_event_count", lambda document_id, extraction_id: 0)
    state = rv.review_state("doc", tmp_path)
    assert state["rules"]["def-1"]["stale"] and state["export"]["status"] == "partial"
    assert [(e["id"], [r["code"] for r in e["reasons"]]) for e in state["export"]["excluded"]] == [("r-2-1", ["dependency_stale"])]


# ── one plan for the review state and the export (F-5) ────────────────────────────────────────────────────────────────
@pytest.fixture
def job(tmp_path, monkeypatch):
    events: dict[str, dict] = {}
    monkeypatch.setattr(rv.repo, "latest_events", lambda document_id, extraction_id: copy.deepcopy(events))
    monkeypatch.setattr(rv.repo, "earlier_event_count", lambda document_id, extraction_id: 0)

    def setup(data, accepted=(), rejected=(), not_applicable=(), at=AT):
        (tmp_path / RULE_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        hashes = review.dependency_hashes(data)
        events.clear()
        for sid in review.scopes_by_id(data):
            events[review.scope_key(sid)] = {"id": len(events) + 1, "decision": "accepted", "edited_rule": None, "reviewer": "T",
                                             "reason": "checked", "created_at": at, "rule_sha256": review.scope_dependency_sha256(data, sid)}
        for decision, ids, kind in (("accepted", accepted, None), ("rejected", rejected, "extraction_error"), ("rejected", not_applicable, "not_applicable")):
            for rid in ids:
                events[rid] = {"id": len(events) + 1, "decision": decision, "edited_rule": None, "reviewer": "T", "reason": "r",
                               "rejection": kind, "created_at": at, "rule_sha256": hashes[rid]}
        return tmp_path
    return setup


def test_the_review_state_shows_the_plan_the_export_makes(job):
    directory = job(hall_ordinance(), accepted=["r-2-1", "r-2-2", "r-3"], rejected=["def-1"])
    plan = rv.review_state("doc", directory)["export"]
    assert (plan["status"], plan["ready"], plan["exportableCount"], plan["acceptedCount"]) == ("partial", False, 1, 3)
    with pytest.raises(rv.ExportBlocked) as refused:
        rv.approved_export("doc", directory)  # never silently partial
    assert refused.value.needs_acknowledgement and refused.value.plan.sha256 == plan["planSha256"]
    with pytest.raises(rv.PlanChanged):
        rv.approved_export("doc", directory, "f" * 64)
    out = rv.approved_export("doc", directory, plan["planSha256"])
    assert [r["id"] for r in out["rules"]] == plan["exportable"] == ["r-3"]
    coverage = out["_generation"]["review"]["coverage"]
    assert coverage == {"status": "partial", "acceptedRules": 3, "exportedRules": 1, "planSha256": plan["planSha256"], "acknowledged": True,
                        "excludedRules": [{"id": "r-2-1", "reasons": ["dependency_rejected"], "rootCauses": ["def-1"]},
                                          {"id": "r-2-2", "reasons": ["dependency_rejected"], "rootCauses": ["def-1"]}]}
    assert export_plan.coverage(out)["status"] == "partial"
    assert export_plan.coverage({"rules": []}) == {"status": "unknown"}  # an export from before the plan


def test_an_acknowledgement_does_not_survive_a_change_of_the_plan(job):
    directory = job(hall_ordinance(), accepted=["r-2-1", "r-3"], rejected=["def-1"])
    sha = rv.review_state("doc", directory)["export"]["planSha256"]
    job(hall_ordinance(), accepted=["r-2-1", "r-2-2", "r-3"], rejected=["def-1"])  # one more rule left out
    with pytest.raises(rv.PlanChanged):
        rv.approved_export("doc", directory, sha)


def test_a_complete_export_needs_no_acknowledgement_and_says_it_is_complete(job):
    directory = job(hall_ordinance(), accepted=["def-1", "r-2-1", "r-3"])
    state = rv.review_state("doc", directory)["export"]
    assert (state["status"], state["ready"], state["needsAcknowledgement"]) == ("complete", True, False)
    out = rv.approved_export("doc", directory)
    assert [r["id"] for r in out["rules"]] == state["exportable"]
    assert out["_generation"]["review"]["coverage"]["status"] == "complete"
    assert out["_generation"]["review"]["coverage"]["acknowledged"] is False


# ── full exports are unchanged; the plan is consistent on every fixture (seeded property test) ───────────────────────
def _fixtures() -> list[dict]:
    return [json.loads((FIX / n).read_text(encoding="utf-8")) for n in ("spec.rules-3.0.json", "de-law.rules-3.0.json", "eu.rules-3.0.json", "std.rules-3.0.json")] + [
        hall_ordinance(), machine_standard(), machine_standard("replace"), retention_act(), hygiene_code(), hygiene_code(cycle=True)]


def _old_complete(data: dict, accepted: set[str], waived: set[str], scopes: set[str]) -> bool:
    """The checks of the export before the plan (closure-based dependencies, governing scopes accepted, derogation
    targets resolved): would it have exported these rules?"""
    ctx = review.Context(data)
    if any(set(review.governed_rules(data, sid)) & accepted for sid in set(review.scopes_by_id(data)) - scopes):
        return False
    if any(r.status in ("ambiguous", "unresolved") for rid in accepted for r in ctx.targets.of(rid)):
        return False
    for rid in accepted:
        c = review.closure(data, rid, context=ctx)
        incoming = {r.derogation for r in ctx.targets.incoming(rid)}
        if c.missing or any(d not in accepted and not (d in waived and d in incoming) for d in c.rules):
            return False
    return True


@pytest.mark.parametrize("seed", range(6))
def test_the_plan_is_consistent_and_full_exports_are_unchanged(seed):
    rng = random.Random(seed)
    unchanged = 0
    for data in _fixtures():
        ids = [r["id"] for r in data["rules"]]
        for _ in range(8):
            types = {r["id"]: r.get("type") for r in data["rules"]}
            decision = {rid: rng.choice(["accepted", "accepted", "accepted", "rejected", "pending"]
                                        + (["not_applicable"] if types[rid] == "derogation" else [])) for rid in ids}
            accepted = [r for r in ids if decision[r] == "accepted"]
            rejected = [r for r in ids if decision[r] == "rejected"]
            waived = [r for r in ids if decision[r] == "not_applicable"]
            scopes = {sid for sid in review.scopes_by_id(data) if rng.random() < 0.8}
            plan, entries = decide(data, accepted=accepted, rejected=rejected, scopes=scopes, not_applicable=waived)
            kept = set(plan.exportable)
            current = {r for r, e in entries.items() if e["state"] == "accepted" and e["validity"]["valid"]}
            assert kept <= current and exported_ids(plan) == plan.exportable  # only approvals, and exactly the plan
            assert {e["id"] for e in plan.excluded} == set(plan.accepted) - kept  # nothing left out unnamed
            assert plan.ready == (plan.status == "complete")
            if plan.built:
                assert_self_contained(plan, data)
            graph = review.needs_graph(data)
            for e in plan.excluded:  # the subset is the largest: each excluded rule has a problem of its own or lacks something
                own = {r["code"] for r in e["reasons"]} & {"invalid", "scope_not_accepted", "derogation_target", "export_check", "rule_set"}
                assert own or graph[e["id"]].unmet(kept, set(waived))
                # never a requirement without an exception that was only rejected as incorrectly extracted
            for rid in kept:
                assert not graph[rid].derogations & set(rejected)
            valid_accepted = {r for r in accepted if entries[r]["validity"]["valid"]}
            if set(accepted) == valid_accepted and _old_complete(data, set(accepted), set(waived), scopes) and plan.status != "blocked":
                # what the export carried before the plan: the union of the full closures of the exported rules
                ctx = review.Context(data)
                facts, ents, kept_scopes = set(), set(), set()
                for rid in accepted:
                    c = review.closure(data, rid, context=ctx)
                    facts |= c.facts
                    ents |= c.entities
                    kept_scopes |= c.scopes | {s for s in model.rules_by_id(data)[rid].get("scopes", []) or [] if isinstance(s, str)}
                for name in list(ents):
                    ents |= set(model.lineage(data.get("entities", {}), name))
                out = plan.built["ruleset"] if plan.built else None
                assert plan.status in ("complete", "none") and out is not None
                assert set(out["facts"]) == facts & set(data.get("facts", {}))
                assert set(out["entities"]) == ents & set(data.get("entities", {}))
                assert {s["id"] for s in out.get("scopes", [])} == kept_scopes & {s["id"] for s in data.get("scopes", [])}
                unchanged += 1
    assert unchanged >= 3  # the comparison with the export before the plan was made, not skipped


# ── the identity of the approved export ──────────────────────────────────────────────────────────────────────────────
def canonical(document: dict) -> str:
    """The convention of the rule alignment (`ruleSet.sha256`) and its consumer, written out independently."""
    import hashlib
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def with_provenance(data: dict) -> dict:
    data["_generation"] = {"generatedAt": "2026-12-11T10:00:00+00:00", "runId": "run-1", "modelId": "m",
                           "ontologyMapping": {"mappingSetId": "urn:odos:mapping-set:job-1:0123456789abcdef", "decisions": 3,
                                               "requests": [{"part": 1, "mappings": ["d-1"]}]}}
    return data


def test_repeated_exports_of_an_unchanged_review_are_identical_and_named_in_the_review_state(job):
    directory = job(with_provenance(hall_ordinance()), accepted=["def-1", "r-2-1", "r-2-2", "r-3"])
    first, second = rv.approved_export("doc", directory), rv.approved_export("doc", directory)
    assert canonical(first) == canonical(second) == rv.export_sha256(first)
    assert rv.review_state("doc", directory)["export"]["exportSha256"] == canonical(first)
    review_meta = first["_generation"]["review"]
    assert "exportedAt" not in review_meta and review_meta["reviewedAt"] == AT.isoformat()  # the last decision, not the download
    assert first["document"]["id"] == "ehallv-2061"
    assert first["_generation"]["ontologyMapping"]["mappingSetId"] == "urn:odos:mapping-set:job-1:0123456789abcdef"
    assert first["_generation"]["ontologyMapping"]["requests"] == [{"part": 1, "mappings": ["d-1"]}]


def test_a_partial_export_is_reproducible_after_its_acknowledgement(job):
    directory = job(with_provenance(hall_ordinance()), accepted=["r-2-1", "r-2-2", "r-3"], rejected=["def-1"])
    state = rv.review_state("doc", directory)["export"]
    first = rv.approved_export("doc", directory, state["planSha256"])
    again = rv.approved_export("doc", directory, rv.review_state("doc", directory)["export"]["planSha256"])
    assert canonical(first) == canonical(again) == state["exportSha256"]
    assert first["_generation"]["review"]["coverage"]["status"] == "partial"


def test_every_meaningful_change_gives_another_identity(job):
    base = lambda: with_provenance(hall_ordinance())  # noqa: E731
    identity = lambda d: rv.review_state("doc", d)["export"]["exportSha256"]  # noqa: E731
    seen = {identity(job(base(), accepted=["def-1", "r-2-1", "r-3"]))}
    # a review decision: one more accepted rule, or the same decisions made later
    seen.add(identity(job(base(), accepted=["def-1", "r-2-1", "r-2-2", "r-3"])))
    seen.add(identity(job(base(), accepted=["def-1", "r-2-1", "r-3"], at=datetime(2026, 12, 12, tzinfo=timezone.utc))))
    # coverage: the definition is no longer accepted, so the export is partial
    seen.add(identity(job(base(), accepted=["r-2-1", "r-3"])))
    # the rules: another value in an exported rule
    changed = base()
    model.rules_by_id(changed)["r-3"]["require"] = q("flur.breite", ">=", 1.0, "m")
    seen.add(identity(job(changed, accepted=["def-1", "r-2-1", "r-3"])))
    # provenance: another mapping set
    other = base()
    other["_generation"]["ontologyMapping"]["mappingSetId"] = "urn:odos:mapping-set:job-1:fedcba9876543210"
    seen.add(identity(job(other, accepted=["def-1", "r-2-1", "r-3"])))
    assert len(seen) == 6 and None not in seen


def test_a_rule_set_without_ontology_provenance_carries_none(job):
    directory = job(hall_ordinance(), accepted=["def-1", "r-2-1", "r-3"])
    out = rv.approved_export("doc", directory)
    assert "ontologyMapping" not in out["_generation"]
    blocked = rv.review_state("doc", job(hall_ordinance(), accepted=["r-2-1"], rejected=["def-1"]))["export"]
    assert (blocked["status"], blocked["exportSha256"]) == ("blocked", None)  # nothing can be exported, so there is no identity


# ── what is cached across requests, and what never is ────────────────────────────────────────────────────────────────
def test_derived_data_is_cached_by_content_only_and_every_caller_gets_its_own_copy(tmp_path):
    rv._Derived.clear()
    data = machine_standard()
    events = {"r-4.1": {"id": 1, "decision": "accepted", "edited_rule": None, "reviewer": "T", "reason": None, "created_at": AT,
                        "rule_sha256": review.dependency_hashes(data)["r-4.1"]}}
    fresh = rv._RuleSet(data, events, None)  # no content key: computed, not cached
    first = rv._RuleSet(data, events, None, "none")
    assert (first.findings, first.hashes, first.graph) == (fresh.findings, fresh.hashes, fresh.graph)
    first.findings.append({"rule": "x"})
    first.graph["r-4.1"].all.add("x")
    again = rv._RuleSet(data, {}, None, "none")  # another review state, the same rule set: the same derived data, unmutated
    assert (again.findings, again.hashes, again.graph) == (fresh.findings, fresh.hashes, fresh.graph)
    assert len(rv._Derived._entries) == 1
    # an edit is another rule set in force; another Legal JSON is another key
    edited = copy.deepcopy(model.rules_by_id(data)["r-4.1"])
    edited["require"] = q("machine.guard_height", ">=", 1600, "mm")
    changed = rv._RuleSet(data, {"r-4.1": {**events["r-4.1"], "edited_rule": edited, "decision": "pending"}}, None, "none")
    assert changed.hashes["r-4.1"] != fresh.hashes["r-4.1"]
    rv._RuleSet(data, events, None, "another-legal")
    assert len(rv._Derived._entries) == 3


def test_a_stale_plan_cannot_be_acknowledged_even_when_derived_data_is_cached(job):
    rv._Derived.clear()
    directory = job(hall_ordinance(), accepted=["r-2-1", "r-3"], rejected=["def-1"])
    sha = rv.review_state("doc", directory)["export"]["planSha256"]
    job(hall_ordinance(), accepted=["r-2-1", "r-2-2", "r-3"], rejected=["def-1"])  # same rules (cached), another decision
    with pytest.raises(rv.PlanChanged):
        rv.approved_export("doc", directory, sha)
