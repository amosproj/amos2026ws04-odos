"""End-to-end with the REAL third-party engine (ruml-parser 0.3.0 behind the JSON-lines CLI wrapper).

Ordinary runs: skipped with a visible reason when no engine is configured. The separate invocation

    ODOS_RUML_ENGINE_TESTS=required ODOS_RUML_CLI=/path/to/ruml-cli python -m pytest tests/validation/ruml/test_ruml_engine_integration.py

FAILS (never skips) when the engine is missing or unusable. Results are compared with an exact-arithmetic expectation
written here and with the Rule JSON 3.0 oracle (tests/rule_json_v3/oracle.py), both independent of the RUML code."""

from __future__ import annotations

import copy
from decimal import Decimal
from fractions import Fraction
import json
import subprocess

from odos.validation.ruml.convert import convert_rule
from odos.validation.ruml.pipeline import run_ruml_validation
from rule_json_v3 import oracle


RULE = "r-5.2.2"


PURPOSE = {"maintenance_access": "Wartungszugang", "escape_route": "Fluchtweg", "other_access": "sonstiger Zugang"}


CATEGORY = {"permanent_access": "dauerhafter Zugang", "temporary_transport": "temporärer Transport"}


def oracle_object(twin: list[dict], stair_id: str) -> dict:
    """The oracle's object for one stair, read from the twin by this test (not by the binding code)."""
    by_id = {o["@id"]: o for o in twin}
    stair = by_id[stair_id]
    facts: dict = {}
    cls = by_id.get(stair.get("classification"), {})
    if cls.get("purpose") in PURPOSE:
        facts["access_component.purpose"] = PURPOSE[cls["purpose"]]
        facts["access_component.escape_route"] = cls["purpose"] == "escape_route"
    if cls.get("drive") in ("powered", "non_powered"):
        facts["access_component.powered"] = cls["drive"] == "powered"
    if cls.get("model_category") in CATEGORY:
        facts["access_component.model_category"] = CATEGORY[cls["model_category"]]
    if isinstance(stair.get("steps"), list):
        items = []
        for ref in stair["steps"]:
            step = by_id.get(ref, {})
            f = {}
            for key, fact in (("rise_mm", "step.riser_height"), ("tread_mm", "step.tread_depth")):
                if isinstance(step.get(key), (int, Decimal)) and not isinstance(step.get(key), bool):
                    f[fact] = {"value": step[key], "unit": "mm"}
            items.append({"entity": "step", "facts": f})
        facts["stair.steps"] = items
    return {"entity": "stair", "facts": facts}


def oracle_status(ruleset: dict, twin: list[dict], stair_id: str) -> str:
    rs = oracle.RuleSet(ruleset)
    return oracle.evaluate(rs, rs.rules[RULE], oracle_object(twin, stair_id))["status"]


def exact_requirement(steps, lo=790, hi=850, factor=3, closed=True) -> str:
    """Kleene `all` of lo <= factor*h + a <= hi in exact decimal arithmetic (Fractions)."""
    if not isinstance(steps, list):
        return "UNKNOWN"
    violated = unknown = False
    for h, a in steps:
        if h is None or a is None or isinstance(h, str) and not h.replace(".", "").isdigit() or isinstance(a, str) and not a.replace(".", "").isdigit():
            unknown = True
            continue
        v = factor * Fraction(str(h)) + Fraction(str(a))
        ok = lo <= v <= hi if closed else lo < v < hi
        violated |= not ok
    return "NON_COMPLIANT" if violated else "UNKNOWN" if unknown else "COMPLIANT"


# (case, steps, classification overrides, expected status, why)
CASES = [
    ("T06", [(180, 250)], {}, "COMPLIANT", "exactly 790 mm"),
    ("T07", [(200, 250)], {}, "COMPLIANT", "exactly 850 mm"),
    ("T08", [(180, 249), (200, 251)], {}, "NON_COMPLIANT", "789 and 851"),
    ("T09", [(172, 310), (171, None)], {}, "UNKNOWN", "one tread missing, no violation"),
    ("T10", [(172, None), (173, 260)], {}, "NON_COMPLIANT", "a violation beats missing data (Kleene)"),
    ("T11", [], {}, "COMPLIANT", "recorded empty list: vacuous all"),
    ("T12", None, {}, "UNKNOWN", "no step list recorded"),
    ("T13", [("170.7", "277.9")], {}, "COMPLIANT", "exactly 790 in decimals, 789.9999999999999 in doubles"),
    ("T13b", [("180.3", "309.1")], {}, "COMPLIANT", "exactly 850 in decimals, 850.0000000000001 in doubles"),
    ("X01", [(180, 249)], {}, "NON_COMPLIANT", "789"),
    ("X02", [(200, 251)], {}, "NON_COMPLIANT", "851"),
    ("S01", [(173, 260)], {"purpose": None}, "UNKNOWN_APPLICABILITY", "scope unknown, requirement violated"),
    ("S02", [(173, 260)], {"purpose": "escape_route"}, "NOT_APPLICABLE", "excluded: escape route"),
    ("S03", [(172, 300)], {"model_category": "temporary_transport"}, "NOT_APPLICABLE", "excluded: temporary transport"),
    ("S04", [(172, 300)], {"drive": "powered"}, "NOT_APPLICABLE", "powered: `when` false"),
    ("S05", [(172, 300)], {"drive": None, "model_category": "temporary_transport"}, "NOT_APPLICABLE",
     "unknown `when` but excluded by `unless` (optimized mode said undefined here)"),
]


# Cases whose RUML result deliberately differs from exact arithmetic and the oracle (documented, never a pass):
DEVIATIONS = {
    "N01": ([("170.7", "277.8999999")], {}, "UNKNOWN", "NON_COMPLIANT",
            "0.1 µm is finer than the 1 µm resolution: the value is withheld (needs data), not rounded"),
}


def synthetic_twin(make_stair, cases) -> list[dict]:
    twin: list[dict] = []
    for cid, steps, cls, *_ in cases:
        kw = {"purpose": "maintenance_access", "drive": "non_powered", "category": "permanent_access"}
        kw.update({("category" if k == "model_category" else k): v for k, v in cls.items()})
        twin += make_stair(cid, steps, **kw)
    return twin


def statuses(result) -> dict[str, str]:
    return {r.objectId.split("/", 1)[1]: r.status for r in result.records}


def run(ruleset, twin, binding, engine):
    return run_ruml_validation(ruleset, RULE, twin, binding, engine, twin_name="twin", rule_source_name="FTS-1 spec fixture")


def test_engine_handshake(engine):
    info = engine.describe()
    assert info["mode"] == "complete" and len(info["binarySha256"]) == 64


def test_the_real_twin_matches_the_oracle_and_exact_arithmetic(engine, spec_rules, binding, twin03):
    result = run(spec_rules, twin03, binding, engine)
    got = statuses(result)
    assert got == {"stair-1": "COMPLIANT", "stair-2": "NON_COMPLIANT", "stair-3": "NON_COMPLIANT", "stair-4": "COMPLIANT",
                   "stair-5": "NOT_APPLICABLE"}
    for sid, status in got.items():
        assert oracle_status(spec_rules, twin03, f"ModelStair/{sid}") == status, sid
    by_id = {o["@id"]: o for o in twin03}
    for sid in ("stair-1", "stair-2", "stair-3", "stair-4"):
        steps = [(by_id[s]["rise_mm"], by_id[s]["tread_mm"]) for s in by_id[f"ModelStair/{sid}"]["steps"]]
        assert exact_requirement(steps) == got[sid], sid
    assert [f.status for f in result.report.findings] == ["pass", "fail", "fail", "pass", "not_applicable"]
    assert result.report.summary.failed == 1 and result.report.summary.totalRules == 1


def test_feasibility_cases_match_the_oracle_and_exact_arithmetic(engine, spec_rules, binding, make_stair):
    twin = synthetic_twin(make_stair, CASES)
    got = statuses(run(spec_rules, twin, binding, engine))
    for cid, steps, cls, expected, why in CASES:
        assert got[cid] == expected, f"{cid} ({why}): RUML {got[cid]}"
        assert oracle_status(spec_rules, twin, f"ModelStair/{cid}") == expected, f"{cid}: oracle"
        if not cls:
            assert exact_requirement(steps) == expected, f"{cid}: exact"


def test_documented_deviation_is_needs_data_never_a_pass(engine, spec_rules, binding, make_stair):
    cases = [(cid, steps, cls) for cid, (steps, cls, *_) in DEVIATIONS.items()]
    twin = synthetic_twin(make_stair, cases)
    result = run(spec_rules, twin, binding, engine)
    for cid, (steps, _, ours, reference, why) in DEVIATIONS.items():
        rec = next(r for r in result.records if r.objectId.endswith(cid))
        assert rec.status == ours and rec.validationStatus == "needs_data", why
        assert oracle_status(spec_rules, twin, f"ModelStair/{cid}") == reference == exact_requirement(steps)
        assert [i.code for i in rec.inputIssues] == ["refused_number"]


def test_invalid_inputs_become_needs_data_with_reasons(engine, spec_rules, binding, make_stair):
    twin = make_stair("T14", [(172, "300")]) + make_stair("T14b", "not a list")
    step = next(o for o in twin if o["@id"] == "StairStep/T14-01")
    step["tread_mm"] = "300"  # a text where the ontology declares a number
    result = run(spec_rules, twin, binding, engine)
    recs = {r.objectId.split("/", 1)[1]: r for r in result.records}
    assert recs["T14"].status == "UNKNOWN" and recs["T14"].inputIssues[0].code == "refused_number"
    assert recs["T14b"].status == "UNKNOWN" and recs["T14b"].inputIssues[0].code == "wrong_type"
    req = next(n for n in recs["T14"].nodes if n.path == "1.2")
    assert req.status == "undefined" and req.reason


def test_unsupported_semantics_are_needs_review(engine, spec_rules, binding, twin03):
    """An unsupported requirement is never evaluated: every object stays NEEDS_REVIEW, except where the rule's own
    applicability (the applicability screen) says it does not apply, which the independent oracle confirms on the
    unchanged rule."""
    original = copy.deepcopy(spec_rules)
    next(r for r in spec_rules["rules"] if r["id"] == RULE)["require"]["args"][0]["op"] = "in"
    result = run(spec_rules, twin03, binding, engine)
    assert {r.status for r in result.records} <= {"NEEDS_REVIEW", "NOT_APPLICABLE"}
    for r in result.records:
        assert (r.status == "NOT_APPLICABLE") == (oracle_status(original, twin03, r.objectId) == "NOT_APPLICABLE"), r.objectId
        if r.status == "NEEDS_REVIEW":
            assert r.unsupported[0]["construct"] == "in"
    # the documents the engine saw leave the requirement open: nothing about it was decided
    assert all("unresolved" in json.dumps(q.document) for q in result.requests)


def test_a_changed_rule_changes_the_evaluation(engine, spec_rules, binding, make_stair):
    cases = [("M1", [(180, 260)]), ("M2", [(200, 240)]), ("M3", [(190, 260)]), ("M4", [(180, 250)])]  # 800, 840, 830, 790
    twin = synthetic_twin(make_stair, [(c, s, {}) for c, s in cases])
    before = statuses(run(spec_rules, twin, binding, engine))
    mutated = copy.deepcopy(spec_rules)
    between = next(r for r in mutated["rules"] if r["id"] == RULE)["require"]["args"][0]
    between["args"][0], between["args"][2], between["bounds"] = {"value": 80, "unit": "cm"}, {"value": 0.84, "unit": "m"}, "()"
    after = statuses(run(mutated, twin, binding, engine))
    assert before == {"M1": "COMPLIANT", "M2": "COMPLIANT", "M3": "COMPLIANT", "M4": "COMPLIANT"}
    assert after == {"M1": "NON_COMPLIANT", "M2": "NON_COMPLIANT", "M3": "COMPLIANT", "M4": "NON_COMPLIANT"}
    for cid, steps in cases:
        assert oracle_status(mutated, twin, f"ModelStair/{cid}") == after[cid]
        assert exact_requirement(steps, 800, 840, closed=False) == after[cid]


def test_evaluation_is_reproducible(engine, spec_rules, binding, twin03):
    a = run(spec_rules, twin03, binding, engine)
    b = run(copy.deepcopy(spec_rules), twin03, binding, engine)
    assert [r.raw for r in a.responses] == [r.raw for r in b.responses]
    assert [r.model_dump_json() for r in a.records] == [r.model_dump_json() for r in b.records]


def test_every_supported_fts1_rule_converts_to_a_document_the_engine_accepts(engine, spec_rules):
    docs = {}
    for rule in spec_rules["rules"]:
        if rule["type"] == "requirement":
            conv = convert_rule(spec_rules, rule["id"])
            if conv.supported:
                docs[rule["id"]] = conv.document
    assert RULE in docs and len(docs) >= 3
    payload = "".join(json.dumps({"op": "validate", "caseId": rid, "ruml": doc}) + "\n" for rid, doc in docs.items())
    out = subprocess.run([str(engine.check_available()), "--clock", engine.clock], input=payload.encode(), capture_output=True,
                         timeout=engine.timeout_s, check=True).stdout.decode().splitlines()
    verdicts = {json.loads(line)["caseId"]: json.loads(line) for line in out}
    assert {rid: v["valid"] for rid, v in verdicts.items()} == {rid: True for rid in docs}, \
        {rid: v["issues"] for rid, v in verdicts.items() if not v["valid"]}
    assert all(not [i for i in v["issues"] if i["severity"] == "warning"] for v in verdicts.values())
