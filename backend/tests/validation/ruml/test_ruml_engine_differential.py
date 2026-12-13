"""The REAL engine against the Rule JSON 3.0 oracle: every FTS-1 requirement on random objects, exceptions, derogations
(also nested and subtype-scoped), exact boundaries, aggregates and rule references. Skipped without an engine;
fails with ODOS_RUML_ENGINE_TESTS=required."""

from __future__ import annotations

from collections import Counter
import copy
from decimal import Decimal
import json
import re

from odos.validation.ruml.binding import bind_object, TwinIndex, validate_inputs
from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.engine import EngineRequest
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.report import derive_status
import pytest
from rule_json_v3 import oracle

from .differential import encode, q, sample, with_synthetic_changes
from .test_ruml_mapping import FTS_MAPPING
from .twin_oracle import Builder


EVAL_ID = "00000000-0000-4000-8000-000000000000"


def requirements(ruleset: dict) -> list[str]:
    return [r["id"] for r in ruleset["rules"] if r.get("type") == "requirement"]


def differential(ruleset: dict, rule_ids: list[str], engine, n: int, seed: int) -> tuple[Counter, list]:
    """(status pairs (oracle, RUML), disagreements) over `n` sampled oracle objects per rule, one engine batch."""
    rs = oracle.RuleSet(ruleset)
    cases, requests = [], []
    for rid in rule_ids:
        conv = convert_rule(ruleset, rid)
        assert conv.supported, (rid, conv.unsupported)
        for i, (obj, expected) in enumerate(sample(ruleset, rid, n, seed, lambda o, r=rid: oracle.evaluate(rs, rs.rules[r], o)["status"])):
            inputs = encode(conv, obj)
            validate_inputs(conv, inputs)
            requests.append(EngineRequest(f"{rid}@{i}", EVAL_ID, conv.document, inputs))
            cases.append((conv, expected, obj, inputs))
    pairs: Counter = Counter()
    wrong = []
    for (conv, expected, obj, inputs), response in zip(cases, engine.evaluate(requests)):
        assert response.valid, response.issues
        got = derive_status(conv, response)[0]
        pairs[(expected, got)] += 1
        if got != expected:
            wrong.append((conv.rule_id, expected, got, inputs))
    return pairs, wrong


def test_every_fts1_requirement_agrees_with_the_oracle(spec_rules, engine):
    pairs, wrong = differential(spec_rules, requirements(spec_rules), engine, n=40, seed=2026)
    assert not wrong, wrong[:5]
    statuses = {e for e, _ in pairs}
    assert statuses >= {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY", "UNKNOWN", "REVIEW",
                        "RECOMMENDATION_MET", "RECOMMENDATION_NOT_MET"}
    assert sum(pairs.values()) == 40 * len(requirements(spec_rules))


SYNTHETIC = ["r-4.2.1", "r-5.1.2", "r-5.2.1", "r-5.2.2", "r-6.1.1", "r-6.1.3", "r-7.1.1", "r-7.2.1", "r-8.1.1", "r-8.1.2"]


def test_exceptions_and_derogations_agree_with_the_oracle(spec_rules, engine):
    ruleset = with_synthetic_changes(spec_rules)
    pairs, wrong = differential(ruleset, SYNTHETIC, engine, n=40, seed=7)
    assert not wrong, wrong[:5]
    assert {"REVIEW", "NOT_APPLICABLE", "COMPLIANT", "NON_COMPLIANT", "UNKNOWN"} <= {e for e, _ in pairs}


def shelves(scope: dict | None = None) -> dict:
    """An invented rule set: a shelf belongs to one depot, and the document applies to heated depots that are not mobile."""
    scope = scope or {"when": {"fact": "depot.heated"}, "unless": [{"fact": "depot.mobile", "src": "doc/a"}]}
    return {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
            "entities": {"shelf": {"label": "shelf"}, "depot": {"label": "depot"}},
            "facts": {"shelf.depot": {"label": "depot", "type": "relation", "items": "depot"},
                      "shelf.height": {"label": "height", "type": "quantity", "unit": "m"},
                      "depot.heated": {"label": "heated", "type": "boolean"}, "depot.mobile": {"label": "mobile", "type": "boolean"}},
            "scopes": [{"id": "s-1", "governs": "document", "subject": "depot", "src": ["doc/a"], "text": "heated depots", **scope}],
            "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "shelf", "src": ["doc/b"], "text": "height",
                       "require": {"op": "<=", "args": [{"fact": "shelf.height"}, q(2, "m")]}}]}


def test_a_scope_decided_for_the_related_object_agrees_with_the_oracle(engine):
    """A rule about shelves under a scope about depots: the scope is read through `shelf.depot`. Unknown while the depot is
    not recorded, not restricting for a shelf known to have none, decided by the depot's facts otherwise."""
    ruleset = shelves()
    conv = convert_rule(ruleset, "r1")
    assert conv.supported, conv.unsupported
    assert any("heated" in d for d in conv.datapoints) and conv.relation_targets == {"shelf.depot": "depot"}
    pairs, wrong = differential(ruleset, ["r1"], engine, n=120, seed=11)
    assert not wrong, wrong[:5]
    assert {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN_APPLICABILITY"} <= {e for e, _ in pairs}, pairs
    # pinned by hand, each a single object
    rs = oracle.RuleSet(ruleset)

    def shelf(depot=None) -> dict:
        facts: dict = {"shelf.height": q(3, "m")}  # above the 2 m the rule allows
        if depot is not None:
            facts["shelf.depot"] = depot if isinstance(depot, list) else {"entity": "depot", "facts": depot}
        return {"entity": "shelf", "facts": facts}

    for obj, expected in [
        (shelf({"depot.heated": True, "depot.mobile": False}), "NON_COMPLIANT"),
        (shelf({"depot.heated": False, "depot.mobile": False}), "NOT_APPLICABLE"),
        (shelf({"depot.heated": True, "depot.mobile": True}), "NOT_APPLICABLE"),
        (shelf({"depot.heated": True}), "UNKNOWN_APPLICABILITY"),  # whether the depot is mobile: not recorded
        (shelf(), "UNKNOWN_APPLICABILITY"),  # which depot: not recorded
        (shelf([]), "NON_COMPLIANT"),  # known to belong to no depot: the scope does not restrict it
    ]:
        assert oracle.evaluate(rs, rs.rules["r1"], obj)["status"] == expected, obj
        response = engine.evaluate([EngineRequest("pin", EVAL_ID, conv.document, encode(conv, obj))])[0]
        assert response.valid and derive_status(conv, response)[0] == expected, (obj, derive_status(conv, response))


PINNED = {  # independent readings of twin 03 (non_compliant variant of the FTS suite); see the RUML phase 2 report
    ("r-4.2.1", "ModelStair/stair-2"): "NON_COMPLIANT",  # an open damage "zugangssperrend"
    ("r-5.1.1", "ModelStair/stair-5"): "NOT_APPLICABLE",  # an escape route: outside the document's scope
    ("r-7.2.1", "Guardrail/plt-2-edge-e-guardrail-1"): "NON_COMPLIANT",  # 3600 - 2400 = 1200 mm < 1270 mm
    # runs of 2.1, 5.0 and 2.2 s give no single closing time t_C: unknown (taking the slowest run would hide a 0 s run);
    # the 5.0 s run is reported by r-9.2.1, which checks every run
    ("r-8.1.2", "SelfClosingLeaf/plt-1-edge-w-guardrail-1-passage-1-leaf"): "UNKNOWN",
    ("r-9.2.1", "SelfClosingLeaf/plt-1-edge-w-guardrail-1-passage-1-leaf"): "NON_COMPLIANT",
    ("r-8.1.3", "MonitoredSlidingLock/plt-2-edge-w-guardrail-1-passage-1-lock"): "NON_COMPLIANT",  # no function test
    ("r-8.1.1", "GuardrailPassage/plt-2-edge-s-guardrail-1-passage-1"): "COMPLIANT",  # its sliding lock meets r-8.1.3
    ("r-8.1.1", "GuardrailPassage/plt-4-edge-e-guardrail-1-passage-1"): "NON_COMPLIANT",  # generic interlock proof
    ("r-9.2.2", "MonitoredSlidingLock/plt-2-edge-s-guardrail-1-passage-1-lock"): "REVIEW",  # judgement
    ("r-4.3.1", "MaintenancePlatform/plt-2"): "RECOMMENDATION_NOT_MET",  # colour code only
}


def test_twin03_every_rule_agrees_with_an_independent_reading(spec_rules, binding, twin03, engine):
    rs = oracle.RuleSet(spec_rules)
    builder = Builder([dict(o) for o in twin03])
    seen: dict = {}
    for rid in requirements(spec_rules):
        result = run_ruml_validation(spec_rules, rid, twin03, binding, engine, twin_name="twin 03", rule_source_name="spec")
        assert result.conversion.supported
        for rec in result.records:
            expected = oracle.evaluate(rs, rs.rules[rid], builder.obj(builder.by[rec.objectId]))["status"]
            assert rec.status == expected, (rid, rec.objectId, rec.explanation)
            seen[(rid, rec.objectId)] = rec.status
    assert {k: seen.get(k) for k in PINNED} == PINNED
    assert len(seen) == 249


SCOPE = {"access_component.purpose": "Wartungszugang", "access_component.powered": False,
         "access_component.escape_route": False, "access_component.model_category": "dauerhafter Zugang"}


def dq(value, unit):
    return {"value": Decimal(str(value)), "unit": unit}


def run_objects(ruleset: dict, rule_id: str, objects: list[dict], engine) -> list[tuple[str, str]]:
    """(oracle status, RUML status) per object."""
    rs = oracle.RuleSet(ruleset)
    conv = convert_rule(ruleset, rule_id)
    assert conv.supported, conv.unsupported
    requests = [EngineRequest(f"{rule_id}@{i}", EVAL_ID, conv.document, encode(conv, o)) for i, o in enumerate(objects)]
    return [(oracle.evaluate(rs, rs.rules[rule_id], o)["status"], derive_status(conv, r)[0])
            for o, r in zip(objects, engine.evaluate(requests))]


def obj(entity, **facts):
    return {"entity": entity, "facts": {**SCOPE, **facts}, "evidence": {}, "actions": {}}


@pytest.mark.parametrize(("rule_id", "entity", "fact", "unit", "values", "expected"), [
    ("r-5.1.2", "stair", "stair.pitch_angle", "deg", ["23.999999", "24", "37", "37.000001"],
     ["NON_COMPLIANT", "COMPLIANT", "COMPLIANT", "NON_COMPLIANT"]),
    ("r-8.1.2", "gate", "gate.closing_time", "s", ["0", "0.000001", "4.5", "4.500001"],
     ["NON_COMPLIANT", "COMPLIANT", "COMPLIANT", "NON_COMPLIANT"]),
])
def test_angle_and_time_boundaries_are_exact(spec_rules, engine, rule_id, entity, fact, unit, values, expected):
    objects = [obj(entity, **{fact: dq(v, unit)}) for v in values]
    assert run_objects(spec_rules, rule_id, objects, engine) == list(zip(expected, expected))


@pytest.mark.parametrize(("height", "clearance", "expected"), [
    (2400, "360", "COMPLIANT"),        # 0.15 * 2400 = 360 = max(360, 360)
    (2400, "359.999", "NON_COMPLIANT"),
    (3000, "450", "COMPLIANT"),        # 0.15 * 3000 = 450 > 360
    (3000, "449.999", "NON_COMPLIANT"),
    (1000, "360", "COMPLIANT"),        # 0.15 * 1000 = 150 < 360
])
def test_a_derived_rational_threshold_is_exact(spec_rules, engine, height, clearance, expected):
    o = obj("guard", **{"access_component.usage_class": "T3", "guard.obstacle_present": True,
                        "guard.platform_height": dq(height, "mm"), "guard.obstacle_clearance": dq(clearance, "mm")})
    assert run_objects(spec_rules, "r-7.3.1", [o], engine) == [(expected, expected)]


def step(h=None, a=None):
    facts = {}
    if h is not None:
        facts["step.riser_height"] = dq(h, "mm")
    if a is not None:
        facts["step.tread_depth"] = dq(a, "mm")
    return {"entity": "step", "facts": facts}


def test_aggregates_distinguish_empty_from_missing(spec_rules, engine):
    empty, missing = obj("stair", **{"stair.steps": []}), obj("stair")
    # all over no steps holds; max - min over no steps is unknown; an unrecorded list is unknown for both
    assert run_objects(spec_rules, "r-5.2.2", [empty, missing], engine) == [("COMPLIANT", "COMPLIANT"), ("UNKNOWN", "UNKNOWN")]
    assert run_objects(spec_rules, "r-5.2.3", [empty, missing], engine) == [("UNKNOWN", "UNKNOWN"), ("UNKNOWN", "UNKNOWN")]
    spread = [obj("stair", **{"stair.steps": [step(170), step(176)]}), obj("stair", **{"stair.steps": [step(170), step(176.001)]}),
              obj("stair", **{"stair.steps": [step(170), step()]})]
    assert run_objects(spec_rules, "r-5.2.3", spread, engine) == [("COMPLIANT", "COMPLIANT"), ("NON_COMPLIANT", "NON_COMPLIANT"),
                                                                  ("UNKNOWN", "UNKNOWN")]


def test_count_needs_every_item_and_counts_known_empty_lists(spec_rules, engine):
    def gate(*times):
        return {"entity": "gate", "facts": {"gate.test_repetitions": [
            {"entity": "repetition", "facts": {} if t is None else {"repetition.closing_time": dq(t, "s")}} for t in times]}}
    cases = [gate(), gate(1, 2, 3), gate(1, 2), gate(1, 2, None), gate(1, 2, 5)]
    assert run_objects(spec_rules, "r-9.2.1", cases, engine) == [
        ("NON_COMPLIANT", "NON_COMPLIANT"), ("COMPLIANT", "COMPLIANT"), ("NON_COMPLIANT", "NON_COMPLIANT"),
        ("UNKNOWN", "UNKNOWN"), ("NON_COMPLIANT", "NON_COMPLIANT")]


def test_items_with_missing_fields_are_decided_where_the_rule_allows(spec_rules, engine):
    """Phase 1 left an item undecided unless all its fields were recorded. Now each condition is decided per item
    (Kleene), as Rule JSON 3.0 does: a riser of 200 mm violates `h <= 195 mm and a >= 250 mm` whatever the tread."""
    rule = next(r for r in spec_rules["rules"] if r["id"] == "r-5.2.2")
    rule["require"]["args"] = [{"op": "and", "args": [
        {"op": "<=", "args": [{"fact": "$s.riser_height"}, {"value": 195, "unit": "mm"}]},
        {"op": ">=", "args": [{"fact": "$s.tread_depth"}, {"value": 250, "unit": "mm"}]}]}]
    cases = [obj("stair", **{"stair.steps": [step(200), step(170, 300)]}),
             obj("stair", **{"stair.steps": [step(170), step(170, 300)]}),
             obj("stair", **{"stair.steps": [step(170, 300)]})]
    assert run_objects(spec_rules, "r-5.2.2", cases, engine) == [
        ("NON_COMPLIANT", "NON_COMPLIANT"), ("UNKNOWN", "UNKNOWN"), ("COMPLIANT", "COMPLIANT")]
    rule["require"]["op"] = "any"
    assert run_objects(spec_rules, "r-5.2.2", cases, engine) == [
        ("COMPLIANT", "COMPLIANT"), ("COMPLIANT", "COMPLIANT"), ("COMPLIANT", "COMPLIANT")]


def test_rule_references_follow_the_related_object(spec_rules, engine):
    edge = {"entity": "edge", "facts": {**SCOPE, "edge.platform_height": dq(2400, "mm"), "edge.closed_wall": False}}
    low_edge = {"entity": "edge", "facts": {**SCOPE, "edge.platform_height": dq(400, "mm"), "edge.closed_wall": False}}
    guards = [obj("guard", **{"guard.edge": edge, "guard.height": dq(1270, "mm")}),
              obj("guard", **{"guard.edge": edge, "guard.height": dq("1269.999", "mm")}),
              obj("guard", **{"guard.edge": low_edge, "guard.height": dq(900, "mm")}),  # r-7.1.1 not applicable there
              obj("guard", **{"guard.edge": [], "guard.height": dq(900, "mm")}),        # no edge: not applicable
              obj("guard", **{"guard.height": dq(900, "mm")})]                          # edge not recorded
    assert run_objects(spec_rules, "r-7.2.1", guards, engine) == [
        ("COMPLIANT", "COMPLIANT"), ("NON_COMPLIANT", "NON_COMPLIANT"), ("NOT_APPLICABLE", "NOT_APPLICABLE"),
        ("NOT_APPLICABLE", "NOT_APPLICABLE"), ("UNKNOWN_APPLICABILITY", "UNKNOWN_APPLICABILITY")]


def evaluate_both(ruleset: dict, rule_id: str, objects: list[dict], engine) -> list[tuple[str, str]]:
    """(oracle status, RUML status) per object."""
    rs = oracle.RuleSet(ruleset)
    conv = convert_rule(ruleset, rule_id)
    assert conv.supported, conv.unsupported
    requests = [EngineRequest(f"{rule_id}@{i}", EVAL_ID, conv.document, encode(conv, o)) for i, o in enumerate(objects)]
    return [(oracle.evaluate(rs, rs.rules[rule_id], o)["status"], derive_status(conv, r)[0])
            for o, r in zip(objects, engine.evaluate(requests))]


EDGE = {"entity": "edge", "facts": {**SCOPE, "edge.platform_height": q(2400, "mm"), "edge.closed_wall": False}}


GUARD = {"entity": "guard", "facts": {**SCOPE, "guard.edge": EDGE}}


GATE_OK = {"entity": "gate", "facts": {"gate.closing_time": q(3, "s")}}


GATE_SLOW = {"entity": "gate", "facts": {"gate.closing_time": q(5, "s")}}


LOCK_OK = {"entity": "sliding_lock", "facts": {},
           "evidence": {"dokumentierter_verriegelungszustand": True, "dokumentierter_funktionstest": True}}


LOCK_NO_TEST = {"entity": "sliding_lock", "facts": {},
                "evidence": {"dokumentierter_verriegelungszustand": True, "dokumentierter_funktionstest": False}}


PAIR_PROOF = {"present": True, "states": ["betreffendes Sperrenpaar"]}


GENERIC_PROOF = {"present": True, "states": []}


def passage(gate=False, lock=False, material=False, person=True, double=False, proof=None, guard=GUARD):
    facts = {**SCOPE, "passage.guard": guard, "passage.gate": gate, "passage.sliding_lock": lock,
             "passage.double_barrier": double}
    if material is not None:
        facts["passage.material_transfer"] = material
    if person is not None:
        facts["passage.person_passage"] = person
    evidence = {"nachweis_gegenseitigen_sperrung": proof} if proof is not None else {}
    return {"entity": "passage", "facts": facts, "evidence": evidence}


R811_CASES = [
    ("gate within 4.5 s", passage(gate=GATE_OK), "COMPLIANT"),
    ("sliding lock with both records", passage(lock=LOCK_OK), "COMPLIANT"),
    ("slow gate, no lock", passage(gate=GATE_SLOW), "NON_COMPLIANT"),
    ("lock without function test, no gate", passage(lock=LOCK_NO_TEST), "NON_COMPLIANT"),
    ("slow gate, but a good lock", passage(gate=GATE_SLOW, lock=LOCK_OK), "COMPLIANT"),
    ("no barrier at all", passage(), "NON_COMPLIANT"),
    # the alternative (8.2.1): pure material transfer with a double barrier and a pair-specific interlock proof
    ("material transfer, proven double barrier", passage(material=True, person=False, double=True, proof=PAIR_PROOF), "COMPLIANT"),
    ("material transfer, generic interlock proof", passage(material=True, person=False, double=True, proof=GENERIC_PROOF),
     "NON_COMPLIANT"),
    # the nested cancel (8.2.2): not for openings that are also a personnel passage
    ("material and personnel passage", passage(material=True, person=True, double=True, proof=PAIR_PROOF), "NON_COMPLIANT"),
    # undecided alternative condition, taken both ways (§4.6)
    ("material unknown, gate met anyway", passage(gate=GATE_OK, material=None, person=False), "COMPLIANT"),
    ("material unknown, alternative would hold", passage(material=None, person=False, double=True, proof=PAIR_PROOF), "UNKNOWN"),
    ("material unknown, nothing would hold", passage(material=None, person=False), "NON_COMPLIANT"),
    # applicability through two relations (r-7.1.1 for passage.guard.edge)
    ("low platform: no guard required", passage(guard={**GUARD, "facts": {**SCOPE, "guard.edge": {
        **EDGE, "facts": {**EDGE["facts"], "edge.platform_height": q(480, "mm")}}}}), "NOT_APPLICABLE"),
    ("edge height not recorded", passage(gate=GATE_OK, guard={**GUARD, "facts": {**SCOPE, "guard.edge": {
        **EDGE, "facts": {k: v for k, v in EDGE["facts"].items() if k != "edge.platform_height"}}}}), "UNKNOWN_APPLICABILITY"),
]


def test_r811_decides_every_outcome_like_the_oracle(spec_rules, engine):
    got = evaluate_both(spec_rules, "r-8.1.1", [o for _, o, _ in R811_CASES], engine)
    table = [(name, oracle_status, ruml) for (name, _, _), (oracle_status, ruml) in zip(R811_CASES, got)]
    assert [(n, o) for n, o, _ in table] == [(n, e) for n, _, e in R811_CASES], "the expectations must match the oracle"
    assert [(n, r) for n, _, r in table] == [(n, e) for n, _, e in R811_CASES]


def test_r811_sampled_decided_outcomes(spec_rules, engine):
    """The plain differential run reached r-8.1.1 mostly as unknown applicability; this sample is filtered to objects
    whose oracle status is decided."""
    rs = oracle.RuleSet(spec_rules)
    conv = convert_rule(spec_rules, "r-8.1.1")
    pairs = sample(spec_rules, "r-8.1.1", 400, 811, lambda o: oracle.evaluate(rs, rs.rules["r-8.1.1"], o)["status"])
    decided = [(o, s) for o, s in pairs if s in ("COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE")]
    requests = [EngineRequest(f"r-8.1.1@{i}", EVAL_ID, conv.document, encode(conv, o)) for i, (o, _) in enumerate(decided)]
    got = Counter((s, derive_status(conv, r)[0]) for (_, s), r in zip(decided, engine.evaluate(requests)))
    assert all(a == b for a, b in got), got
    assert {s for s, _ in got} >= {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE"}, got


def correlated_node_derogations(spec_rules: dict) -> dict:
    """r-9.2.1 = count >= 3 AND every run within (0, 4.5] s. Two fictional derogations switch off one part each, under
    complementary conditions on the same (possibly unknown) fact. Test data only."""
    rs = copy.deepcopy(spec_rules)
    rule = next(r for r in rs["rules"] if r["id"] == "r-9.2.1")
    rule["require"]["args"][0]["id"] = "n-count"
    rule["require"]["args"][1]["id"] = "n-each"
    fast = {"op": "<=", "args": [{"fact": "gate.closing_time"}, q(3, "s")]}
    for did, node, when in (("d-a1", "n-count", fast), ("d-a2", "n-each", {"op": "not", "args": [fast]})):
        rs["rules"].append({"id": did, "type": "derogation", "subject": "gate", "target": {"rule": "r-9.2.1", "node": node},
                            "effect": "not_applicable", "when": when, "text": f"Fiktive Abweichung {did}.", "src": ["doc/c-9"]})
    return rs


def gate(times, closing=None):
    facts = {"gate.test_repetitions": [{"entity": "repetition", "facts": {"repetition.closing_time": q(t, "s")}} for t in times]}
    if closing is not None:
        facts["gate.closing_time"] = q(closing, "s")
    return {"entity": "gate", "facts": facts}


def test_node_derogations_with_an_unknown_condition_match_the_oracle(spec_rules, engine):
    """Each node derogation's condition occurs once in the tree (the converter refuses targets inside quantifier
    bodies), so the Kleene value of OR(condition, node) equals taking the condition both ways. The oracle takes every
    derogation flag independently, also when two conditions are correlated (here: complementary)."""
    ruleset = correlated_node_derogations(spec_rules)
    cases = [gate([5, 5], closing=2), gate([5, 5], closing=4), gate([1, 1, 1]), gate([5, 5]), gate([1, 1, 1, 1])]
    assert evaluate_both(ruleset, "r-9.2.1", cases, engine) == [
        ("NON_COMPLIANT", "NON_COMPLIANT"),  # d-a1 applies: count switched off, a run is too slow
        ("NON_COMPLIANT", "NON_COMPLIANT"),  # d-a2 applies: time check switched off, only 2 runs
        ("COMPLIANT", "COMPLIANT"),          # both parts hold, whatever the derogations say
        # closing time unknown: both flags are undecided; with both taken as applying the rule would hold, so the
        # oracle cannot decide either (it does not know that the two conditions exclude each other)
        ("UNKNOWN", "UNKNOWN"),
        ("COMPLIANT", "COMPLIANT"),
    ]


def test_a_node_derogation_inside_a_quantifier_is_refused_not_ignored(spec_rules):
    """Inside `all` the same derogation condition would occur once per item; Kleene evaluation of such a repeated
    condition can be less decisive than taking it both ways, so the converter refuses it explicitly."""
    rs = copy.deepcopy(spec_rules)
    rule = next(r for r in rs["rules"] if r["id"] == "r-5.2.2")
    rule["require"]["args"][0]["id"] = "n-body"
    rs["rules"].append({"id": "d-x", "type": "derogation", "subject": "stair", "target": {"rule": "r-5.2.2", "node": "n-body"},
                        "effect": "not_applicable", "when": {"fact": "stair.single_person_access"}, "text": "x", "src": ["doc/c-9"]})
    conv = convert_rule(rs, "r-5.2.2")
    assert not conv.supported and conv.document is None
    assert [u.construct for u in conv.unsupported] == ["derogation"] and "refused, not ignored" in conv.unsupported[0].reason


def test_node_derogations_never_contradict_the_oracle(spec_rules, engine):
    """Random objects: RUML either agrees with the oracle or is undecided where the oracle decides; it never decides
    differently."""
    ruleset = correlated_node_derogations(spec_rules)
    rs = oracle.RuleSet(ruleset)
    conv = convert_rule(ruleset, "r-9.2.1")
    pairs = sample(ruleset, "r-9.2.1", 300, 921, lambda o: oracle.evaluate(rs, rs.rules["r-9.2.1"], o)["status"])
    requests = [EngineRequest(f"r-9.2.1@{i}", EVAL_ID, conv.document, encode(conv, o)) for i, (o, _) in enumerate(pairs)]
    got = Counter((s, derive_status(conv, r)[0]) for (_, s), r in zip(pairs, engine.evaluate(requests)))
    contradictions = {k: n for k, n in got.items() if k[0] != k[1] and k[1] not in ("UNKNOWN", "UNKNOWN_APPLICABILITY")}
    assert not contradictions, got
    assert sum(n for (a, b), n in got.items() if a == b) > 0.8 * sum(got.values()), got


T3 = {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T3"]}


def with_stair_derogation(ruleset: dict, effect: str = "not_applicable", when: object = T3) -> dict:
    rs = copy.deepcopy(ruleset)
    rs["rules"].append({"id": "d-stair", "type": "derogation", "subject": "stair", "target": {"rule": "r-4.1.2"},
                        "effect": effect, "when": when, "src": ["synthetic"]})
    return rs


def test_the_change_is_guarded_by_the_object_type(spec_rules):
    conv = convert_rule(with_stair_derogation(spec_rules), "r-4.1.2")
    assert conv.supported, conv.unsupported
    leaf = next(n for n in conv.nodes.values() if n.label == "Objekt ist Modelltreppe")
    assert leaf.expression == "(($exists(is_stair)) ? (is_stair = true) : null)"


def test_an_unrelated_subtype_still_leaves_the_rule_unchanged(spec_rules):
    rs = with_stair_derogation(spec_rules)
    rs["rules"][-1]["target"] = {"rule": "r-5.2.2"}
    rs["rules"][-1]["subject"] = "stair_ladder"
    assert convert_rule(rs, "r-5.2.2").plan["changes"] == []


@pytest.fixture
def twin() -> list[dict]:
    return [{"@type": "ModelStair", "@id": "ModelStair/s"}, {"@type": "ModelLadder", "@id": "ModelLadder/l"},
            {"@type": "MaintenancePlatform", "@id": "MaintenancePlatform/p"}]


def is_stair(ruleset, mapping, twin, oid):
    binding = compile_mapping(mapping)
    conv = convert_rule(ruleset, "r-4.1.2", realisations=binding.realisations())
    bound = bind_object(conv, binding, TwinIndex(twin), next(o for o in twin if o["@id"] == oid), ruleset["entities"])
    return bound.inputs.get("is_stair", "unknown"), [i.code for i in bound.issues if i.datapoint == "is_stair"]


def test_the_binding_classifies_from_the_confirmed_mapping(spec_rules, twin):
    rs, mapping = with_stair_derogation(spec_rules), json.loads(FTS_MAPPING.read_text())
    assert is_stair(rs, mapping, twin, "ModelStair/s") == (True, [])
    assert is_stair(rs, mapping, twin, "ModelLadder/l") == (False, [])  # unrelated entity
    assert is_stair(rs, mapping, twin, "MaintenancePlatform/p") == (False, [])  # access_component, class declared exact
    mapping["entities"]["access_component"].pop("exact")
    assert is_stair(rs, mapping, twin, "MaintenancePlatform/p") == ("unknown", [])  # only known to be an access component
    mapping["entities"]["stair"]["mapping"]["status"] = "proposed"
    assert is_stair(rs, mapping, twin, "ModelStair/s") == ("unknown", ["unconfirmed_mapping"])


def merge(statuses: set[str]) -> str:
    """The oracle's merge of the outcomes of an undecided change (`oracle.evaluate`)."""
    if len(statuses) == 1:
        return next(iter(statuses))
    if "NOT_APPLICABLE" in statuses and len(statuses) == 2 and any(s.startswith("UNKNOWN") for s in statuses):
        return "UNKNOWN_APPLICABILITY"
    return "UNKNOWN"


def expected_coarse(rs, obj) -> str:
    """Status of an object classified only as `access_component`: the derogation applies iff it is a stair (unknown)
    and its condition holds, so the outcomes are those of the object as a stair and as a non-stair, unless the
    condition is known to be false."""
    rule = rs.rules["r-4.1.2"]
    as_stair = oracle.evaluate(rs, rule, {**obj, "entity": "stair"})["status"]
    as_other = oracle.evaluate(rs, rule, {**obj, "entity": "stair_ladder"})["status"]
    if as_stair == as_other:
        return as_stair
    return merge({as_stair, as_other})


@pytest.mark.parametrize("effect", ["not_applicable", "review"])
def test_subtype_changes_agree_with_the_oracle(spec_rules, engine, effect):  # noqa: F811
    ruleset = with_stair_derogation(spec_rules, effect)
    rs = oracle.RuleSet(ruleset)
    conv = convert_rule(ruleset, "r-4.1.2")
    assert conv.supported
    objects = []
    for i, (obj, _) in enumerate(sample(ruleset, "r-4.1.2", 60, 31, lambda o: oracle.evaluate(rs, rs.rules["r-4.1.2"], o)["status"])):
        kind = ("stair", "stair_ladder", "access_component")[i % 3]
        objects.append({**obj, "entity": kind})
    expected = [expected_coarse(rs, o) if o["entity"] == "access_component" else oracle.evaluate(rs, rs.rules["r-4.1.2"], o)["status"]
                for o in objects]
    requests = [EngineRequest(f"o{i}", EVAL_ID, conv.document, encode(conv, o, ruleset["entities"])) for i, o in enumerate(objects)]
    got = [derive_status(conv, r)[0] for r in engine.evaluate(requests)]
    assert got == expected
    differs = [(o["entity"], s) for o, s in zip(objects, got) if s != oracle.evaluate(rs, rs.rules["r-4.1.2"], o)["status"]]
    assert {k for k, _ in differs} <= {"access_component"}  # differences only for coarse objects (see the next test)


def test_where_the_oracle_over_applies_a_subtype_change(spec_rules):
    """Documented difference: for an object classified only as `access_component`, a T3 one, the oracle applies the
    stair derogation (NOT_APPLICABLE) although the object may not be a stair. Under the RUML reading it is NOT_APPLICABLE
    if it is a stair and COMPLIANT otherwise: UNKNOWN."""
    ruleset = with_stair_derogation(spec_rules)
    rs = oracle.RuleSet(ruleset)
    obj = {"entity": "access_component", "facts": {"access_component.usage_class": "T3", "access_component.purpose": "Wartungszugang",
                                                   "access_component.powered": False, "access_component.escape_route": False,
                                                   "access_component.model_category": "dauerhafter Zugang"}}
    assert oracle.evaluate(rs, rs.rules["r-4.1.2"], obj)["status"] == "NOT_APPLICABLE"
    assert expected_coarse(rs, obj) == "UNKNOWN"


def racks() -> dict:
    """An invented rule set: the floor areas of the crates on a rack must together stay within 400 m2."""
    total = {"op": "sum", "over": "rack.crates", "as": "$c", "args": [{"fact": "$c.area"}]}
    return {"schemaVersion": "3.0", "document": {"id": "t", "language": "en"},
            "entities": {"rack": {"label": "rack"}, "crate": {"label": "crate"}},
            "facts": {"rack.crates": {"label": "crates", "type": "collection", "items": "crate"},
                      "crate.area": {"label": "floor area", "type": "quantity", "unit": "m2"}},
            "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "rack", "src": ["doc/a"], "text": "area",
                       "require": {"op": "<=", "args": [total, q(400, "m2")]}}]}


def test_a_total_over_a_list_agrees_with_the_oracle(engine):
    """`sum` over a collection under the default numeric policy: the document sums whole steps, and the exactness of the
    total is checked on the values read (binding), not refused for the largest values a list could hold."""
    ruleset = racks()
    conv = convert_rule(ruleset, "r1")
    assert conv.supported, conv.unsupported
    assert conv.datapoints["rack__crates"].exact_totals == {"area"}
    pairs, wrong = differential(ruleset, ["r1"], engine, n=150, seed=5)
    assert not wrong, wrong[:5]
    assert {"COMPLIANT", "NON_COMPLIANT", "UNKNOWN"} <= {e for e, _ in pairs}, pairs
    rs = oracle.RuleSet(ruleset)

    def rack(*areas) -> dict:
        crates = [{"entity": "crate", "facts": {} if a is None else {"crate.area": q(a, "m2")}} for a in areas]
        return {"entity": "rack", "facts": {"rack.crates": crates}}

    for obj, expected in [
        (rack(150, 250), "COMPLIANT"),            # exactly 400 m2
        (rack(150, Decimal("250.00000001")), "NON_COMPLIANT"),  # one step (0.01 mm2) above
        (rack(400), "COMPLIANT"),
        (rack(150, None), "UNKNOWN"),             # one crate without an area: the total is not known
        (rack(), "UNKNOWN"),                      # no crate: nothing to total (Rule JSON 3.0: unknown)
        ({"entity": "rack", "facts": {}}, "UNKNOWN"),  # the crates are not recorded
    ]:
        assert oracle.evaluate(rs, rs.rules["r1"], obj)["status"] == expected, obj
        response = engine.evaluate([EngineRequest("pin", EVAL_ID, conv.document, encode(conv, obj))])[0]
        assert response.valid and derive_status(conv, response)[0] == expected, (obj, derive_status(conv, response))


def test_a_fact_of_the_one_related_object_reads_like_the_written_path():
    """`depot.heated` in a rule about a shelf with the single relation `shelf.depot` is read as `shelf.depot.heated`:
    both spellings give the same document, so the agreement of the written path with the oracle carries over. Two
    relations to depots: which depot is meant is not decided, and the rule stays refused."""
    def ruleset(fact: str) -> dict:
        rs = shelves()
        rs.pop("scopes")
        rs["rules"][0]["exceptions"] = [{"when": {"fact": fact}, "effect": "not_applicable", "text": "heated", "src": "doc/b"}]
        return rs

    implied, written = convert_rule(ruleset("depot.heated"), "r1"), convert_rule(ruleset("shelf.depot.heated"), "r1")
    assert implied.supported and written.supported, (implied.unsupported, written.unsupported)
    assert next(dp for dp in implied.datapoints.values() if dp.fact == "depot.heated").via == ("shelf.depot",)
    # identifiers are derived from the rule as written (a hash): everything else is the same document
    def shape(conv) -> str:
        text = json.dumps(conv.document, sort_keys=True).replace("shelf.depot.heated", "depot.heated")  # the label quotes the rule
        return re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{64}", "#", text)

    assert shape(implied) == shape(written) and "via_shelf__depot__depot__heated" in shape(implied)
    twice = ruleset("depot.heated")
    twice["facts"]["shelf.former_depot"] = {"label": "former depot", "type": "relation", "items": "depot"}
    conv = convert_rule(twice, "r1")
    assert not conv.supported and "2 relations or collections lead to 'depot'" in conv.unsupported[0].reason
