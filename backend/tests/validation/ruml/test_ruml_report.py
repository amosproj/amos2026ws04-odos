"""Status assembly from the engine's node results, evidence records, the shared report and the Data Gap Report (canned
engine answers, no Rust)."""

from __future__ import annotations

import copy
import json

from odos.validation.ruml.convert import convert_rule, REQUIREMENT_PATH
from odos.validation.ruml.engine import parse_response, RumlCliEngine
from odos.validation.ruml.errors import DocumentRejected, EngineProtocolError, EngineUnavailable
from odos.validation.ruml.gaps import CATEGORIES, classify_unmapped
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.report import derive_status, to_finding, TO_VALIDATION_STATUS
import pytest

from .canned import consistent_statuses
from .conftest import TWIN_03
from .test_ruml_api import _run, client_for, FakeEngine, MAPPING, ROBOT_RULES


def respond(conv, leaves: dict[str, str], default: str = "true"):
    """Engine answer with the given leaf (or subtree) statuses; operators above them are computed. The rule's scopes
    hold unless the test says otherwise; other leaves are `default` (review leaves: undefined)."""
    leaves = {**{p: "true" for p, n in conv.nodes.items() if n.role.startswith("scope:")}, **leaves}
    statuses = consistent_statuses(conv, leaves, default)
    data = {"caseId": "r@o", "op": "evaluate", "valid": True, "error": None, "inputIssues": [], "issues": [],
            "status": statuses["1"], "result": {"$format": "RUML-Result", "evaluation": {"mode": "complete", "results": {
                p: {"status": s, "reason": "canned"} for p, s in statuses.items()}}}}
    return parse_response(json.dumps(data), "r@o")


def with_exception(spec_rules, rule_id, exception):
    rule = next(r for r in spec_rules["rules"] if r["id"] == rule_id)
    rule["exceptions"] = [exception]
    conv = convert_rule(spec_rules, rule_id)
    assert conv.supported, conv.unsupported
    return conv


WHEN = {"fact": "stair.single_person_access"}


@pytest.mark.parametrize(("applies", "requirement", "expected"), [
    ("true", "false", "NOT_APPLICABLE"),
    ("false", "false", "NON_COMPLIANT"),
    ("undefined", "true", "UNKNOWN"),               # not applicable or compliant: undecided
    ("undefined", "undefined", "UNKNOWN_APPLICABILITY"),  # not applicable or unknown: only applicability is open
])
def test_not_applicable_exception_is_taken_both_ways(spec_rules, applies, requirement, expected):
    conv = with_exception(spec_rules, "r-5.2.2", {"when": WHEN, "effect": "not_applicable"})
    (ch,) = conv.plan["changes"]
    status, path, explanation = derive_status(conv, respond(conv, {ch["applies"]: applies, conv.plan["base"]: requirement}))
    assert status == expected
    if expected.startswith("UNKNOWN"):
        assert "exception 0" in explanation


@pytest.mark.parametrize(("applies", "base", "alternative", "expected"), [
    ("true", "false", "true", "COMPLIANT"),
    ("false", "false", "true", "NON_COMPLIANT"),
    ("undefined", "true", "false", "COMPLIANT"),     # holds either way
    ("undefined", "false", "true", "UNKNOWN"),
    ("undefined", "false", "false", "NON_COMPLIANT"),
])
def test_alternatives_are_or_ed_with_the_requirement(spec_rules, applies, base, alternative, expected):
    conv = with_exception(spec_rules, "r-5.2.2", {"when": WHEN, "effect": "alternative",
                                                  "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 900, "unit": "mm"}]}})
    (ch,) = conv.plan["changes"]
    leaves = {ch["applies"]: applies, conv.plan["base"]: base, ch["require"]: alternative}
    assert derive_status(conv, respond(conv, leaves))[0] == expected


@pytest.mark.parametrize(("applies", "new", "old", "expected"), [
    ("true", "true", "false", "COMPLIANT"),
    ("false", "true", "false", "NON_COMPLIANT"),
    ("undefined", "true", "true", "COMPLIANT"),
    ("undefined", "true", "false", "UNKNOWN"),
])
def test_a_replacement_applies_only_where_its_condition_holds(spec_rules, applies, new, old, expected):
    conv = with_exception(spec_rules, "r-5.1.2", {"when": WHEN, "effect": "replace",
                                                  "require": {"op": "<=", "args": [{"fact": "stair.pitch_angle"}, {"value": 45, "unit": "deg"}]}})
    (ch,) = conv.plan["changes"]
    copies = [p for p, n in conv.nodes.items() if n.role in ("replacement", "require", "change-applies")]
    leaves = {}
    for p in copies:  # every copy of the condition / of each version gets the same value
        role = conv.nodes[p].role
        leaves[p] = applies if role == "change-applies" else new if role == "replacement" else old
    assert ch["applies"] in leaves and ch["require"] in leaves
    assert derive_status(conv, respond(conv, leaves))[0] == expected


@pytest.mark.parametrize(("applies", "expected"), [("true", "REVIEW"), ("false", "COMPLIANT"), ("undefined", "UNKNOWN")])
def test_review_exceptions_need_a_person(spec_rules, applies, expected):
    conv = with_exception(spec_rules, "r-5.2.2", {"when": WHEN, "effect": "review"})
    (ch,) = conv.plan["changes"]
    status, path, explanation = derive_status(conv, respond(conv, {ch["applies"]: applies}))
    assert status == expected
    if expected == "REVIEW":
        assert path == ch["applies"] and explanation.startswith("Needs review: exception 0 applies")
        assert TO_VALIDATION_STATUS[status] == "needs_data"


def test_a_judgement_makes_the_rule_review_unless_the_rest_decides(spec_rules):
    conv = convert_rule(spec_rules, "r-9.2.2")  # evidence AND judgement
    evidence = REQUIREMENT_PATH + ".1"
    assert derive_status(conv, respond(conv, {evidence: "true"}))[0] == "REVIEW"
    assert derive_status(conv, respond(conv, {evidence: "undefined"}))[0] == "REVIEW"  # REVIEW beats unknown in AND
    assert derive_status(conv, respond(conv, {evidence: "false"}))[0] == "NON_COMPLIANT"  # false beats REVIEW


def test_review_inside_a_referenced_applicability_is_plain_unknown(spec_rules):
    target = next(r for r in spec_rules["rules"] if r["id"] == "r-7.1.1")
    target["when"] = {"judgement": "Ist die Kante zugänglich?"}
    conv = convert_rule(spec_rules, "r-7.2.1")
    assert conv.supported, conv.unsupported
    status, path, _ = derive_status(conv, respond(conv, {}))
    assert (status, path) == ("UNKNOWN_APPLICABILITY", "1.1")  # not REVIEW: the oracle maps it to an unknown reference


@pytest.mark.parametrize(("modality", "state", "status", "validation"), [
    ("should", "true", "RECOMMENDATION_MET", None),
    ("should", "false", "RECOMMENDATION_NOT_MET", None),
    ("should_not", "false", "RECOMMENDATION_MET", None),  # the discouraged state is absent
    ("should_not", "true", "RECOMMENDATION_NOT_MET", None),
    ("may", "true", "PERMITTED_USED", None),
    ("may", "false", "PERMITTED_NOT_USED", None),
    ("must_not", "true", "NON_COMPLIANT", "fail"),  # the forbidden state is present
    ("must_not", "false", "COMPLIANT", "pass"),
])
def test_modalities_map_to_their_statuses(spec_rules, modality, state, status, validation):
    next(r for r in spec_rules["rules"] if r["id"] == "r-5.2.2")["modality"] = modality
    conv = convert_rule(spec_rules, "r-5.2.2")
    got = derive_status(conv, respond(conv, {conv.plan["base"]: state}))[0]
    assert (got, TO_VALIDATION_STATUS[got]) == (status, validation)


def test_a_contradicting_requirement_node_is_a_protocol_error(spec_rules):
    conv = with_exception(spec_rules, "r-5.2.2", {"when": WHEN, "effect": "alternative",
                                                  "require": {"op": ">=", "args": [{"fact": "stair.clear_width"}, {"value": 900, "unit": "mm"}]}})
    (ch,) = conv.plan["changes"]
    response = respond(conv, {ch["applies"]: "false", conv.plan["base"]: "true", ch["require"]: "false"})
    response.node_statuses[REQUIREMENT_PATH] = "false"  # 1.2 says violated, its own parts say it holds
    response.node_statuses["1"] = "false"
    with pytest.raises(EngineProtocolError, match="is not (AND|OR)"):
        derive_status(conv, response)


def test_reading_engine_nodes_directly_equals_the_full_combination(spec_rules):
    """With every exception decided, `derive_status` reads 1.1 / 1.2 from the engine instead of recombining the parts
    in Python. Both must give the same status on any consistent engine answer (random leaves, every FTS-1 rule and the
    synthetic derogations)."""
    import random

    from odos.validation.ruml.report import T, U, R, _direct, _outcome, node_values

    from .differential import with_synthetic_changes

    rng = random.Random(145)
    ruleset = with_synthetic_changes(spec_rules)
    compared = 0
    for rule in ruleset["rules"]:
        if rule.get("type") != "requirement":
            continue
        for modality in ("must", "must_not", "should"):
            rule_copy = json.loads(json.dumps(ruleset))
            next(r for r in rule_copy["rules"] if r["id"] == rule["id"])["modality"] = modality
            conv = convert_rule(rule_copy, rule["id"])
            if not conv.supported:
                continue
            leaves = [p for p, n in conv.nodes.items() if n.operator is None]
            for _ in range(60):
                given = {p: conv.nodes[p].expression if conv.nodes[p].expression in ("true", "false")  # constants stay
                         else rng.choice(["true", "false", "undefined"]) for p in leaves if not conv.nodes[p].review}
                statuses = consistent_statuses(conv, given)
                val = node_values(conv, statuses)
                applies = [val[ch["applies"]] for ch in conv.plan["changes"]]
                if any(a in (U, R) for a in applies):
                    continue
                active = [ch for ch, a in zip(conv.plan["changes"], applies) if a == T]
                assert _direct(conv, val, active) == _outcome(conv.plan, val, active), (rule["id"], modality, given)
                compared += 1
    assert compared > 2000


RULE = "r-5.2.2"


class CannedEngine:
    """Answers every request with consistent node statuses: those of `plan[object id]`, everything else as complete
    mode would compute it from `true` leaves. `tamper[object id]` is applied afterwards (to plant an inconsistency)."""

    def __init__(self, conv, plan, valid=True, drop=None, tamper=None, input_issues=None):
        self.conv, self.plan, self.valid, self.drop, self.tamper, self.calls = conv, plan, valid, drop, tamper or {}, 0
        self.input_issues = input_issues or []

    def evaluate(self, requests):
        self.calls += 1
        out = []
        for r in requests:
            oid = r.case_id.split("@", 1)[1]
            scopes = {p: "true" for p, n in self.conv.nodes.items() if n.role.startswith("scope:")}  # the scopes hold
            statuses = consistent_statuses(self.conv, {**scopes, **self.plan.get(oid, {})})
            statuses.update(self.tamper.get(oid, {}))
            if self.drop:
                statuses.pop(self.drop)
            data = {"caseId": r.case_id, "op": "evaluate", "valid": self.valid, "error": None, "inputIssues": self.input_issues,
                    "issues": [] if self.valid else [{"severity": "error", "rule": "NODE-06", "path": "/rulemap", "message": "x"}],
                    "status": statuses.get("1") if self.valid else None,
                    "result": {"$format": "RUML-Result", "evaluation": {"mode": "complete", "results": {
                        p: {"status": s, "reason": "canned"} for p, s in statuses.items()}}} if self.valid else None}
            out.append(parse_response(json.dumps(data), r.case_id))
        return out

    def describe(self):
        return {"engine": "canned"}


class NoEngine:
    def evaluate(self, requests):
        raise AssertionError("the engine must not be called")


def run(spec_rules, twin, binding, engine):
    return run_ruml_validation(spec_rules, RULE, twin, binding, engine, twin_name="test twin", rule_source_name="spec")


@pytest.mark.parametrize(("app", "req", "status", "validation", "path"), [
    ("true", "true", "COMPLIANT", "pass", "1.2"),
    ("true", "false", "NON_COMPLIANT", "fail", "1.2"),
    ("true", "undefined", "UNKNOWN", "needs_data", "1.2"),
    ("false", "false", "NOT_APPLICABLE", "not_applicable", "1.1"),
    ("false", "undefined", "NOT_APPLICABLE", "not_applicable", "1.1"),
    ("undefined", "true", "UNKNOWN_APPLICABILITY", "needs_data", "1.1"),
    ("undefined", "false", "UNKNOWN_APPLICABILITY", "needs_data", "1.1"),  # the root (Kleene AND) is false here
])
def test_status_comes_from_the_child_nodes(spec_rules, binding, make_stair, app, req, status, validation, path):
    conv = convert_rule(spec_rules, RULE)
    root = "false" if "false" in (app, req) else "undefined" if "undefined" in (app, req) else "true"
    # the status is assembled from the applicability parts (here: the governing scopes) and the requirement node
    statuses = {"1": root, "1.1": app, "1.2": req, **{p: app for p in conv.plan["applicability"]}}
    engine = CannedEngine(conv, {"ModelStair/s": statuses})
    result = run(spec_rules, make_stair("s", [(172, 300)]), binding, engine)
    (rec,) = result.records
    assert (rec.status, rec.validationStatus, rec.decidingNodePath, rec.rootStatus) == (status, validation, path, root)
    (finding,) = result.report.findings
    assert finding.status == validation and finding.ruleId == RULE and finding.id == f"ruml:{RULE}:ModelStair/s"
    assert finding.provenance.elementIds == conv.src and finding.provenance.focusNodeIri == "ModelStair/s"
    assert finding.provenance.resultPath == path and finding.provenance.shapeId == conv.document["metadata"]["id"]


@pytest.mark.parametrize(("severity", "status"), [("error", "UNKNOWN"), ("warning", "COMPLIANT")])
def test_an_input_the_engine_refused_never_decides(spec_rules, binding, make_stair, severity, status):
    # the engine drops an input it refuses and evaluates without it; such a result is never used
    conv = convert_rule(spec_rules, RULE)
    statuses = {"1": "true", "1.1": "true", "1.2": "true", **{p: "true" for p in conv.plan["applicability"]}}
    issue = {"severity": severity, "rule": None, "path": "/stair__steps", "message": 'is not of type "array"'}
    engine = CannedEngine(conv, {"ModelStair/s": statuses}, input_issues=[issue])
    (rec,) = run(spec_rules, make_stair("s", [(172, 300)]), binding, engine).records
    assert rec.status == status
    if severity == "error":
        assert rec.validationStatus == "needs_data" and rec.decidingNodePath is None
        assert "stair__steps" in rec.explanation and [i.source for i in rec.inputIssues] == ["engine"]


def test_records_keep_rule_document_inputs_and_trace(spec_rules, binding, twin03):
    conv = convert_rule(spec_rules, RULE)
    result = run(spec_rules, twin03, binding, CannedEngine(conv, {}))
    rec = result.records[0]
    assert rec.ruleSha256 == conv.rule_sha256 and rec.rumlDocumentSha256 == conv.document_sha256
    assert rec.evaluationMode == "complete" and rec.evaluationId and rec.engineResponseSha256
    assert rec.inputs["stair__steps"][0] == {"riser_height": 172_000, "tread_depth": 310_000}
    assert [n.path for n in rec.nodes][:3] == ["1", "1.1", "1.1.1"] and rec.nodes[0].reason == "canned"
    req = next(n for n in rec.nodes if n.path == "1.2")
    assert req.pointer.endswith("/require") and req.src and req.expression.startswith("(($exists(stair__steps__recorded)")
    assert result.report.summary.totalRules == 1 and result.report.summary.totalFindings == 5


def test_requests_are_reproducible(spec_rules, binding, twin03):
    conv = convert_rule(spec_rules, RULE)
    a = run(spec_rules, twin03, binding, CannedEngine(conv, {}))
    b = run(spec_rules, twin03, binding, CannedEngine(conv, {}))
    assert [(r.case_id, r.evaluation_id, json.dumps(r.inputs, sort_keys=True)) for r in a.requests] == \
           [(r.case_id, r.evaluation_id, json.dumps(r.inputs, sort_keys=True)) for r in b.requests]
    assert len({r.evaluation_id for r in a.requests}) == 5


def test_binding_issues_are_explained(spec_rules, binding, make_stair):
    conv = convert_rule(spec_rules, RULE)
    result = run(spec_rules, make_stair("s", [("172", "300.00001")]), binding,
                 CannedEngine(conv, {"ModelStair/s": {"1": "undefined", "1.2": "undefined"}}))
    (rec,) = result.records
    assert rec.status == "UNKNOWN" and rec.inputIssues[0].code == "refused_number"
    assert "Input issues" in rec.explanation and "not a whole number" in rec.explanation


def test_an_issue_several_datapoints_share_is_shown_once_in_the_finding(spec_rules, binding, make_stair):
    conv = convert_rule(spec_rules, RULE)
    result = run(spec_rules, make_stair("s", [("172", "300.00001")]), binding,
                 CannedEngine(conv, {"ModelStair/s": {"1": "undefined", "1.2": "undefined"}}))
    (rec,) = result.records
    first = rec.inputIssues[0]
    rec.inputIssues = [first, first.model_copy(update={"datapoint": "another"}), first.model_copy(update={"datapoint": "third"})]
    finding = to_finding(rec, None)
    assert "1 input issue(s)" in finding.observed and finding.observed.count(first.message) == 1


def test_a_finding_carries_the_whole_rule_text(spec_rules, binding, make_stair):
    conv = convert_rule(spec_rules, RULE)
    result = run(spec_rules, make_stair("s", [("172", "300")]), binding, CannedEngine(conv, {}))
    text = "The rise of a stair is limited " + "in every flight of the building " * 10 + "to 190 mm."
    assert to_finding(result.records[0], text).title == text  # a cut text could hide the limit itself
    assert to_finding(result.records[0], None).title == RULE


def test_unsupported_rules_are_needs_review_and_never_evaluated(spec_rules, binding, twin03):
    rule = next(r for r in spec_rules["rules"] if r["id"] == RULE)
    rule["require"]["args"][0]["op"] = "in"
    rule["when"] = {"op": "in", "args": [{"value": 1}, {"value": 1}]}  # unsupported applicability too: no screen
    result = run(spec_rules, twin03, binding, NoEngine())
    assert {r.status for r in result.records} == {"NEEDS_REVIEW"}
    assert {f.status for f in result.report.findings} == {"needs_data"}
    assert all(f.explanation.startswith("Needs review") for f in result.report.findings)
    assert result.report.summary.passed == 0 and result.records[0].unsupported[0]["construct"] == "in"


def test_a_coarsely_classified_object_has_unknown_applicability(spec_rules, binding_data, make_stair):
    from odos.validation.ruml.binding import parse_binding
    binding_data["entities"]["access_component"] = ["GenericAccess"]
    binding_data.pop("exactTypes", None)
    conv = convert_rule(spec_rules, RULE)
    twin = make_stair("s", [(172, 300)]) + [{"@type": "GenericAccess", "@id": "GenericAccess/g"}]
    result = run(spec_rules, twin, parse_binding(binding_data), CannedEngine(conv, {}))
    by_id = {r.objectId: r.status for r in result.records}
    assert by_id == {"ModelStair/s": "COMPLIANT", "GenericAccess/g": "UNKNOWN_APPLICABILITY"}


def test_inconsistent_engine_results_are_rejected(spec_rules, binding, make_stair):
    conv = convert_rule(spec_rules, RULE)
    with pytest.raises(EngineProtocolError, match="node 1 'true' is not AND"):
        run(spec_rules, make_stair("s", [(172, 300)]), binding, CannedEngine(conv, {}, tamper={"ModelStair/s": {"1.2": "false"}}))
    with pytest.raises(EngineProtocolError, match="other than true/false/undefined"):
        run(spec_rules, make_stair("s", [(172, 300)]), binding, CannedEngine(conv, {}, tamper={"ModelStair/s": {"1.2": "ignored"}}))
    # 1.1 false while every applicability part is true: an operator node contradicts its children
    with pytest.raises(EngineProtocolError, match="node 1.1 'false' is not AND"):
        run(spec_rules, make_stair("s", [(172, 300)]), binding,
            CannedEngine(conv, {}, tamper={"ModelStair/s": {"1": "false", "1.1": "false"}}))
    with pytest.raises(EngineProtocolError, match="no result for"):
        run(spec_rules, make_stair("s", [(172, 300)]), binding, CannedEngine(conv, {}, drop=sorted(conv.nodes)[-1]))


def test_a_rejected_document_stops_the_run(spec_rules, binding, make_stair):
    conv = convert_rule(spec_rules, RULE)
    with pytest.raises(DocumentRejected) as exc:
        run(spec_rules, make_stair("s", [(172, 300)]), binding, CannedEngine(conv, {}, valid=False))
    assert exc.value.issues[0]["rule"] == "NODE-06"


def test_an_unavailable_engine_stops_the_run(spec_rules, binding, make_stair, monkeypatch):
    monkeypatch.delenv("ODOS_RUML_CLI", raising=False)
    with pytest.raises(EngineUnavailable):
        run(spec_rules, make_stair("s", [(172, 300)]), binding, RumlCliEngine())


@pytest.mark.parametrize(("modality", "requirement", "status"), [
    ("should", "true", "RECOMMENDATION_MET"), ("should", "false", "RECOMMENDATION_NOT_MET"),
    ("may", "true", "PERMITTED_USED"), ("may", "false", "PERMITTED_NOT_USED"),
])
def test_advisory_results_are_reported_separately_never_as_not_applicable(spec_rules, binding, make_stair, modality,
                                                                           requirement, status):
    """A recommendation or permission applies to the object: it is not `not_applicable`, and it is neither a pass nor a
    failure of a mandatory requirement. The shared contract has no status for it, so it stays out of the report."""
    next(r for r in spec_rules["rules"] if r["id"] == RULE)["modality"] = modality
    conv = convert_rule(spec_rules, RULE)
    twin = make_stair("a", [(172, 300)]) + make_stair("b", [(172, 300)])
    plan = {"ModelStair/a": {"1.2": requirement, conv.plan["base"]: requirement, "1": requirement},
            "ModelStair/b": {"1.1": "false", **{p: "false" for p in conv.plan["applicability"]}, "1": "false"}}
    result = run(spec_rules, twin, binding, CannedEngine(conv, plan))
    advisory, not_applicable = result.records
    assert (advisory.status, advisory.validationStatus) == (status, None)
    assert "not_applicable" not in advisory.explanation and "Advisory" in advisory.explanation
    assert result.advisory == [advisory]
    assert [(f.id, f.status) for f in result.report.findings] == [(f"ruml:{RULE}:ModelStair/b", "not_applicable")]
    assert not_applicable.status == "NOT_APPLICABLE"  # really not applicable: applicability is false


def test_a_rule_with_only_advisory_results_is_not_counted_as_a_four_value_rule(spec_rules, binding, make_stair):
    next(r for r in spec_rules["rules"] if r["id"] == RULE)["modality"] = "should"
    conv = convert_rule(spec_rules, RULE)
    result = run(spec_rules, make_stair("a", [(172, 300)]), binding, CannedEngine(conv, {}))
    assert [r.status for r in result.advisory] == ["RECOMMENDATION_MET"]
    assert result.report.findings == [] and result.report.summary.totalRules == 0


def gaps(result: dict) -> dict:
    return {c["id"]: c for c in result["gaps"]["categories"]}


def keys(category: dict) -> set[str]:
    return {i["key"] for i in category["items"]}


def test_the_report_has_every_category_in_a_fixed_order():
    _, result = _run(client_for(FakeEngine), "r-5.2.2")
    assert [c["id"] for c in result["gaps"]["categories"]] == [c[0] for c in CATEGORIES]
    assert "decides nothing about compliance" in result["gaps"]["note"]


def test_confirmed_facts_that_were_read_are_listed_as_readable_with_their_rules():
    _, result = _run(client_for(FakeEngine), "r-5.2.2")
    readable = gaps(result)["readable"]
    assert readable["count"] > 0 and readable["objects"] > 0
    assert all(i["rules"] == ["r-5.2.2"] and "rule evaluations" in i["reason"] for i in readable["items"])


def test_an_unmapped_subject_is_an_unresolved_entity_never_missing_data():
    robot = ROBOT_RULES.read_bytes()
    _, result = _run(client_for(FakeEngine), "t-estop-count", rules_data=robot)
    g = gaps(result)
    assert g["unresolved_entity"]["count"] == 1 and g["unresolved_entity"]["items"][0]["rules"] == ["t-estop-count"]
    assert g["missing_data"]["count"] == 0
    assert "does not mean the twin lacks the data" in g["unresolved_entity"]["description"]


def test_a_subject_without_twin_objects_is_missing_data():
    twin = [o for o in json.loads(TWIN_03.read_bytes()) if o["@type"] != "ModelStair"]
    _, result = _run(client_for(FakeEngine), "r-5.2.2", twin_data=json.dumps(twin).encode())
    missing = gaps(result)["missing_data"]
    assert missing["count"] == 1 and missing["items"][0]["status"] == "no object recorded in the twin"
    assert gaps(result)["unresolved_entity"]["count"] == 0


def test_an_unconfirmed_class_mapping_is_ambiguous_or_unconfirmed_with_the_objects_it_affects():
    mapping = copy.deepcopy(MAPPING)
    mapping["entities"]["stair"]["mapping"]["status"] = "proposed"
    _, result = _run(client_for(FakeEngine), "r-5.2.2", mapping_data=mapping)
    unconfirmed = gaps(result)["unconfirmed"]
    assert unconfirmed["count"] == 1 and unconfirmed["objects"] > 0
    item = unconfirmed["items"][0]
    assert item["rules"] == ["r-5.2.2"] and item["examples"] and "not confirmed" in item["reason"]
    assert gaps(result)["missing_data"]["count"] == 0


def test_an_unsupported_construct_is_listed_with_the_rule_and_where():
    _, result = _run(client_for(FakeEngine), "d-6.1.3")
    unsupported = gaps(result)["unsupported_construct"]
    assert unsupported["count"] >= 1 and unsupported["items"][0]["rules"] == ["d-6.1.3"] and unsupported["items"][0]["reason"]


def test_a_fact_the_mapping_leaves_unmapped_is_classified_by_the_reason_it_gives():
    mapping = copy.deepcopy(MAPPING)
    withheld = next(k for k, v in mapping["facts"].items() if v.get("mapping", {}).get("status") == "confirmed" and k.startswith("stair."))
    facts = mapping["facts"]
    facts.pop(withheld)
    mapping.setdefault("unmapped", {})[withheld] = "missing data, confirmed by Test Reviewer (r-1)"
    _, result = _run(client_for(FakeEngine), "r-5.2.2", mapping_data=mapping)
    missing = {i["key"]: i for i in gaps(result)["missing_data"]["items"]}
    if withheld in missing:  # only when the rule reads that fact
        assert missing[withheld]["status"] == "confirmed as missing by a person"
    assert withheld not in keys(gaps(result)["unresolved_fact"])


def test_classify_unmapped_never_reads_an_open_mapping_as_missing():
    assert classify_unmapped("missing data (not in twin): no such property") == "missing_data"
    assert classify_unmapped("missing data, confirmed by A (r)") == "missing_data"
    assert classify_unmapped("unresolved: several candidates") == "unresolved_fact"
    assert classify_unmapped("unresolved (entity): its class is open") == "unresolved_entity"
    assert classify_unmapped("unsupported derivation: needs a sum") == "unsupported_derivation"
    assert classify_unmapped("not_recorded: the twin has no such value") == "missing_data"
    assert classify_unmapped("obstacles belong to platforms in this twin") == "unresolved_fact"  # a hand-written reason
    assert classify_unmapped("") == "unresolved_fact"


def test_a_fact_is_reported_in_one_category_per_object_not_in_two():
    """edge.guard_assigned is withheld by an open assumption: it is unconfirmed, and is not also called missing data."""
    _, result = _run(client_for(FakeEngine), "r-7.1.1")
    g = gaps(result)
    assert "edge.guard_assigned" in keys(g["unconfirmed"]) and "edge.guard_assigned" not in keys(g["missing_data"])


def test_a_fact_the_mapping_names_as_unmapped_is_an_open_mapping_not_missing_data():
    _, result = _run(client_for(FakeEngine), "r-7.3.1")
    g = gaps(result)
    assert {"guard.obstacle_clearance", "guard.obstacle_present"} <= keys(g["unresolved_fact"])
    assert not keys(g["missing_data"]) & keys(g["unresolved_fact"])


def test_the_report_does_not_change_the_compliance_result():
    run, result = _run(client_for(FakeEngine), "r-5.2.2")
    again, result2 = _run(client_for(FakeEngine), "r-5.2.2")
    strip = lambda r: {k: v for k, v in r.items() if k not in ("gaps", "run")}  # noqa: E731
    assert strip(result)["records"] == strip(result2)["records"] and result["gaps"] == result2["gaps"]


def _draft_gaps(decisions: dict[str, str] | None, rule_ids: list[str]) -> dict:
    from odos.validation.ruml.service import execute, prepare

    from .conftest import SPEC_RULES
    from .test_ruml_api import FTS_MAPPING

    prepared = prepare(rules=SPEC_RULES.read_bytes(), rules_name="d.rules.json", rule_set="draft", job_id="j", twin=TWIN_03.read_bytes(),
                       twin_name="t.json", mapping=FTS_MAPPING.read_bytes(), mapping_name="m.json", rule_ids=rule_ids,
                       review_decisions=decisions)
    *_, report = execute(prepared, FakeEngine())
    return {c.id: c for c in report.categories}


def test_a_draft_rule_that_depends_on_a_rule_review_has_not_accepted_is_an_invalid_dependency():
    g = _draft_gaps({"r-7.3.1": "accepted", "def-g_min": "rejected"}, ["r-7.3.1"])
    item = g["invalid_dependency"].items[0]
    assert (item.key, item.kind, item.rules) == ("def-g_min", "rule", ["r-7.3.1"]) and "rejected" in item.reason
    g = _draft_gaps({"r-7.3.1": "accepted"}, ["r-7.3.1"])  # the definition was never decided: pending
    assert "not yet accepted" in g["invalid_dependency"].items[0].reason


def test_accepted_dependencies_and_approved_runs_report_no_invalid_dependency():
    assert _draft_gaps({"r-7.3.1": "accepted", "def-g_min": "accepted"}, ["r-7.3.1"])["invalid_dependency"].count == 0
    assert _draft_gaps(None, ["r-7.3.1"])["invalid_dependency"].count == 0  # not a draft run: Rule Review's state is not asked
