"""Phase 3 with the REAL third-party engine: the external mapping on twin 03 (per-measurement closing times, arithmetic
in the document), series and difference boundaries on small fictional twins, gating of unconfirmed entries, and the
synthetic robot rules (dates, durations, flattened lists, inverse references, conjunctions) on the robot twin.

Skipped with a visible reason when no engine is configured; FAILS (never skips) with

    ODOS_RUML_ENGINE_TESTS=required ODOS_RUML_CLI=/path/to/ruml-cli python -m pytest tests/validation/ruml

Expected results come from independent readings: the Rule JSON 3.0 oracle (tests/rule_json_v3/oracle.py) over
`twin_oracle.Builder(series=True)` for FTS-1, and the hand-written `robot_expected` below for the robot rules."""

from __future__ import annotations

import calendar
import copy
import datetime
from decimal import Decimal
import json
import os

from odos.validation.ruml.binding import load_twin, parse_binding
from odos.validation.ruml.engine import ENV_REQUIRE_PROVENANCE
from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
import pytest
from rule_json_v3 import oracle

from .test_ruml_mapping import accept_proposed_readings, FTS_MAPPING, ROBOT_DIR, ROBOT_MAPPING, ROBOT_RULES
from .twin_oracle import Builder


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def mapping() -> dict:
    """The fixture with the open readings A-4 / A-5 assumed (test only), as the oracle reads them."""
    return accept_proposed_readings(_json(FTS_MAPPING))


def statuses(ruleset, rule_id, twin, binding, engine) -> dict[str, str]:
    result = run_ruml_validation(ruleset, rule_id, twin, binding, engine, twin_name="test", rule_source_name="test")
    assert result.conversion.supported, result.conversion.unsupported
    return {r.objectId: r.status for r in result.records}


def add(ruleset: dict, rule_id: str, **rule) -> dict:
    ruleset["rules"].append({"id": rule_id, "type": "requirement", "modality": "must", "src": ["synthetic"], **rule})
    return ruleset


LEAF_1 = "SelfClosingLeaf/plt-1-edge-w-guardrail-1-passage-1-leaf"  # runs 2.1, 5.0, 2.2 s


LEAF_2 = "SelfClosingLeaf/plt-2-edge-s-guardrail-1-passage-1-leaf"  # runs that differ, all within (0, 4.5] s


PASSAGE_1 = "GuardrailPassage/plt-1-edge-w-guardrail-1-passage-1"


# the only results that change from binding 1.1 (phase 2, closing time unknown when the runs differ) to the mapping
CHANGED = {("r-8.1.2", LEAF_1): ("UNKNOWN", "NON_COMPLIANT"),   # the 5.0 s run violates t_C <= 4.5 s
           ("r-8.1.2", LEAF_2): ("UNKNOWN", "COMPLIANT"),       # every run meets it
           ("r-8.1.1", PASSAGE_1): ("UNKNOWN", "NON_COMPLIANT")}  # its leaf fails r-8.1.2, it has no sliding lock


def test_twin03_mapping_agrees_with_the_per_measurement_oracle(spec_rules, twin03, mapping, engine):
    rs = oracle.RuleSet(spec_rules)
    builder = Builder([dict(o) for o in twin03], series=True)
    old, new = parse_binding(json.loads(FTS_MAPPING.with_name("fts1-twin03.binding.json").read_text())), compile_mapping(mapping)
    changed, seen = {}, 0
    for rule in spec_rules["rules"]:
        if rule["type"] != "requirement":
            continue
        rid = rule["id"]
        result = run_ruml_validation(spec_rules, rid, twin03, new, engine, twin_name="twin 03", rule_source_name="spec")
        before = statuses(spec_rules, rid, twin03, old, engine)
        for rec in result.records:
            expected = builder.status(lambda o, r=rid: oracle.evaluate(rs, rs.rules[r], o)["status"], builder.by[rec.objectId])
            assert rec.status == expected, (rid, rec.objectId, rec.explanation)
            assert (rec.mappingId, len(rec.mappingSha256 or "")) == ("fts1-twin03", 64)
            if before[rec.objectId] != rec.status:
                changed[(rid, rec.objectId)] = (before[rec.objectId], rec.status)
            seen += 1
    assert seen == 249
    assert changed == CHANGED


def test_open_readings_only_ever_withhold_a_decision(spec_rules, twin03, mapping, engine):
    """The fixture as it is (A-4 / A-5 open) against the same mapping with them assumed: a result may only become
    undecided, never another decision; and the guardrail rules lose their decisions on twin 03."""
    raw = compile_mapping(_json(FTS_MAPPING))
    undecided = {"UNKNOWN", "UNKNOWN_APPLICABILITY", "REVIEW", "NEEDS_REVIEW"}
    lost = 0
    for rid in ("r-7.1.1", "r-7.2.1", "r-7.3.1"):
        held = statuses(spec_rules, rid, twin03, raw, engine)
        assumed = statuses(spec_rules, rid, twin03, compile_mapping(mapping), engine)
        assert held.keys() == assumed.keys()
        for oid, st in held.items():
            assert st == assumed[oid] or st in undecided, (rid, oid, st, assumed[oid])
            lost += st != assumed[oid]
    assert lost > 0


def test_results_record_the_engine_build(spec_rules, twin03, mapping, engine):
    """Phase 4: every engine result names the binary that produced it; with ODOS_RUML_REQUIRE_PROVENANCE=1 (the
    backend-ruml image, CI) that binary is verified against its build provenance."""
    result = run_ruml_validation(spec_rules, "r-8.1.2", twin03, compile_mapping(mapping), engine, twin_name="t", rule_source_name="s")
    built = engine.provenance()
    evaluated = [r for r in result.records if r.engineResponseSha256]
    assert evaluated and all(r.engine is not None and r.engine.binarySha256 == built["binarySha256"] for r in evaluated)
    if os.environ.get(ENV_REQUIRE_PROVENANCE) == "1":
        assert built["status"] == "verified"
        assert (built["engineCrate"], built["engineVersion"]) == ("ruml-parser", "0.3.0")
        assert built["toolchainImageDigest"].startswith("sha256:")


def test_an_unconfirmed_mapping_entry_never_decides(spec_rules, twin03, mapping, engine):
    entry = mapping["facts"]["gate.closing_time"]["mapping"]
    entry.update(status="proposed", confidence=0.99, comment="suggested by a matcher")
    entry.pop("review")
    result = run_ruml_validation(spec_rules, "r-8.1.2", twin03, compile_mapping(mapping), engine, twin_name="t", rule_source_name="s")
    assert result.records and {r.status for r in result.records} == {"UNKNOWN"}
    assert all(i.code == "unconfirmed_mapping" for r in result.records for i in r.inputIssues)
    mapping["entities"]["gate"]["mapping"]["status"] = "proposed"
    result = run_ruml_validation(spec_rules, "r-8.1.2", twin03, compile_mapping(mapping), engine, twin_name="t", rule_source_name="s")
    assert {r.status for r in result.records} == {"UNKNOWN_APPLICABILITY"}
    assert all("is not confirmed" in r.explanation for r in result.records)


def gates(cases: dict) -> list[dict]:
    """Twin objects: one self-closing leaf per case with one test run per closing time (None: a run without a time;
    the case value None: no `test_runs` recorded at all)."""
    out = []
    for name, times in cases.items():
        leaf = {"@type": "SelfClosingLeaf", "@id": f"SelfClosingLeaf/{name}"}
        if times is not None:
            leaf["test_runs"] = []
            for i, t in enumerate(times):
                run = {"@type": "ClosingTestRun", "@id": f"ClosingTestRun/{name}-{i}"}
                if t is not None:
                    run["closing_time_s"] = Decimal(t)
                leaf["test_runs"].append(run["@id"])
                out.append(run)
        out.append(leaf)
    return out


SERIES_CASES = {
    "all-within": (["2", "3", "4.5"], "COMPLIANT", "COMPLIANT"),
    "one-just-over": (["2", "4.500001"], "NON_COMPLIANT", "NON_COMPLIANT"),
    "one-zero": (["0", "2"], "NON_COMPLIANT", "COMPLIANT"),        # (0, 4.5]: 0 s fails 8.1.2, is not "slow"
    "equal-runs": (["2.1", "2.10"], "COMPLIANT", "COMPLIANT"),
    "no-runs": ([], "UNKNOWN", "UNKNOWN"),                          # an empty series decides nothing
    "not-recorded": (None, "UNKNOWN", "UNKNOWN"),
    "one-missing": (["2", None], "UNKNOWN", "UNKNOWN"),
    "missing-and-slow": (["5", None], "NON_COMPLIANT", "NON_COMPLIANT"),  # one known violation decides
}


def test_a_series_is_decided_per_measurement(spec_rules, mapping, engine):
    ruleset = add(spec_rules, "t-slow", modality="must_not", subject="gate",
                  require={"op": ">", "args": [{"fact": "gate.closing_time"}, {"value": 4.5, "unit": "s"}]})
    twin = gates({k: v[0] for k, v in SERIES_CASES.items()})
    binding = compile_mapping(mapping)
    must, must_not = statuses(ruleset, "r-8.1.2", twin, binding, engine), statuses(ruleset, "t-slow", twin, binding, engine)
    rs, builder = oracle.RuleSet(ruleset), Builder(twin, series=True)
    for name, (_, expected_must, expected_not) in SERIES_CASES.items():
        oid = f"SelfClosingLeaf/{name}"
        assert (must[oid], must_not[oid]) == (expected_must, expected_not), name
        for rid, got in (("r-8.1.2", must[oid]), ("t-slow", must_not[oid])):
            assert builder.status(lambda o, r=rid: oracle.evaluate(rs, rs.rules[r], o)["status"], builder.by[oid]) == got, (name, rid)


PLATFORM = [  # edges and guardrails take the document scope (FTS-1 1.1) from their platform: a proven maintenance access
    {"@type": "AccessClassification", "@id": "AccessClassification/c", "purpose": "maintenance_access", "drive": "non_powered",
     "model_category": "permanent_access", "use_class": "T2", "evidence_id": "ev-c"},
    {"@type": "MaintenancePlatform", "@id": "MaintenancePlatform/p", "classification": "AccessClassification/c"}]


def test_a_difference_in_the_document_is_exact(spec_rules, mapping, engine):
    ruleset = add(spec_rules, "t-height", subject="guard",
                  require={"op": ">=", "args": [{"fact": "guard.height"}, {"value": 1270, "unit": "mm"}]})
    cases = {"exact": ("3600.1", "2330.1", "COMPLIANT"), "below": ("3600.1", "2330.101", "NON_COMPLIANT"),
             "large": ("999999999.999", "999998729.999", "COMPLIANT"),  # 10^12 um bound: 2 * 10^12 < 2^53 in the subtraction
             "out-of-bounds": ("1000001270", "1000000000", "UNKNOWN"),  # beyond the declared bound: refused
             "negative": ("-10", "-1280", "COMPLIANT"),
             "no-base": ("3600", None, "UNKNOWN"),
             "too-precise": ("3600.1", "2330.1000001", "UNKNOWN")}  # finer than the exact resolution: refused, not rounded
    twin = PLATFORM + [{"@type": "PlatformEdge", "@id": "PlatformEdge/e", "platform": "MaintenancePlatform/p"}]
    for name, (top, base, _) in cases.items():
        g = {"@type": "Guardrail", "@id": f"Guardrail/{name}", "edge": "PlatformEdge/e", "top_elevation_mm": Decimal(top)}
        if base is not None:
            g["standing_surface_elevation_mm"] = Decimal(base)
        twin.append(g)
    result = run_ruml_validation(ruleset, "t-height", twin, compile_mapping(mapping), engine, twin_name="t", rule_source_name="s")
    got = {r.objectId: r.status for r in result.records}
    assert got == {f"Guardrail/{n}": c[2] for n, c in cases.items()}
    assert {r.objectId: [i.code for i in r.inputIssues] for r in result.records if r.inputIssues} == {
        "Guardrail/too-precise": ["refused_number"], "Guardrail/out-of-bounds": ["refused_number"]}  # 10^9 mm itself is the bound
    # the phase 2 binding computed the same difference in Python (Decimal): same results, except that it checked only
    # the difference against the declared bound, so an operand beyond the bound (1000 km above datum) was accepted
    legacy = statuses(ruleset, "t-height", twin, parse_binding(json.loads(FTS_MAPPING.with_name("fts1-twin03.binding.json").read_text())), engine)
    assert {k: v for k, v in legacy.items() if legacy[k] != got[k]} == {"Guardrail/out-of-bounds": "COMPLIANT"}


def test_non_empty_is_counted_in_the_document(spec_rules, mapping, engine):
    ruleset = add(spec_rules, "t-guarded", subject="edge", require={"fact": "edge.guard_assigned"})
    edge = {"@type": "PlatformEdge", "platform": "MaintenancePlatform/p"}
    twin = PLATFORM + [{"@type": "Guardrail", "@id": "Guardrail/g"},
                       {**edge, "@id": "PlatformEdge/one", "guardrails": ["Guardrail/g"]},
                       {**edge, "@id": "PlatformEdge/none", "guardrails": []},
                       {**edge, "@id": "PlatformEdge/omitted"}]
    assert statuses(ruleset, "t-guarded", twin, compile_mapping(mapping), engine) == {
        "PlatformEdge/one": "COMPLIANT", "PlatformEdge/none": "NON_COMPLIANT", "PlatformEdge/omitted": "UNKNOWN"}


def _day(text):
    try:
        return datetime.date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def add_months(day: datetime.date, months: int) -> datetime.date:
    """Calendar months with month-end clamping (2024-01-31 + 1 month = 2024-02-29), written independently of the
    converter, which compares integer month indexes instead of computing dates."""
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return datetime.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def robot_expected(rule_id: str, obj: dict, by: dict) -> str:
    """Independent reading of the synthetic robot rules from the raw twin (no binding, no mapping code)."""
    def verdict(value):
        return {True: "COMPLIANT", False: "NON_COMPLIANT", None: "UNKNOWN"}[value]

    if rule_id == "t-estop-count":
        if obj.get("guidance") in ("hand_held", "hand_guided"):
            return "NOT_APPLICABLE"
        count = sum(len(by[c].get("emergency_stop_devices", [])) for c in obj.get("components", []))
        return verdict(count >= 1)
    if rule_id == "t-estop-recognisable":
        parts = [{"red_on_yellow": True, "red_only": False, "unmarked": False}.get(obj.get("button_marking")),
                 {"unobstructed": True, "partly_obstructed": False}.get(obj.get("visibility")),
                 {"free": True, "obstructed": False}.get(obj.get("reachability"))]
        return verdict(False if False in parts else None if None in parts else True)
    if rule_id == "t-instructions":
        if any(obj["@id"] in o.get("manipulators", []) for o in by.values()):
            return "NOT_APPLICABLE"
        return verdict((by.get(obj.get("assembly_instructions")) or {}).get("enclosed_with_product"))
    market = _day(obj.get("placed_on_market"))
    if rule_id == "t-completed-before-market":
        if market is None:
            return "UNKNOWN_APPLICABILITY"
        if market < datetime.date(2027, 1, 20):
            return "NOT_APPLICABLE"
        done = _day(obj.get("completed_on"))
        return verdict(None if done is None else done < market)
    if rule_id == "t-retention":
        end = _day((by.get(obj.get("dossier")) or {}).get("technical_file_retention_end"))
        return verdict(None if end is None or market is None else (end - market).days >= 520 * 7)
    if rule_id.startswith("t-file"):
        cells = [o for o in by.values() if o.get("dossier") == obj["@id"]]
        start = _day(cells[0].get("completed_on")) if len(cells) == 1 else None
        end = _day(obj.get("technical_file_retention_end"))
        if start is None or end is None:
            return "UNKNOWN"
        if rule_id == "t-file-month":
            return verdict(end >= add_months(start, 1))
        target = add_months(start, 120)
        return verdict(end >= target if rule_id == "t-file-kept" else end == target)
    if rule_id == "t-manipulator-before-cell":
        return verdict(None if market is None else market >= datetime.date(2025, 1, 15))
    raise AssertionError(rule_id)


def robot_twin_with_gaps() -> list[dict]:
    """The robot twin plus fictional copies with missing dates and an unincorporated manipulator."""
    twin = load_twin(ROBOT_DIR / "twin.json")
    by = {o["@id"]: o for o in twin}
    no_completion = copy.deepcopy(by["PalletisingCell/pal-2"]) | {"@id": "PalletisingCell/pal-x", "identifier": "pal-x"}
    del no_completion["completed_on"]
    no_market = copy.deepcopy(by["MachineTendingCell/mt-2"]) | {"@id": "MachineTendingCell/mt-x", "identifier": "mt-x"}
    del no_market["placed_on_market"]
    boundary = copy.deepcopy(by["PalletisingCell/pal-1"]) | {"@id": "PalletisingCell/pal-b", "identifier": "pal-b",
                                                             "placed_on_market": "2027-01-20", "completed_on": "2027-01-20"}
    spare = {"@type": "RobotManipulator", "@id": "RobotManipulator/spare", "identifier": "spare", "placed_on_market": "2025-01-15",
             "assembly_instructions": "AssemblyInstructions/aurelian-2-asm"}
    early = {"@type": "RobotManipulator", "@id": "RobotManipulator/early", "identifier": "early", "placed_on_market": "2025-01-14"}
    return twin + [no_completion, no_market, boundary, spare, early]


CALENDAR_CASES = [  # (completed on, retained until, >= 10 a, == 10 a, >= 1 month)
    ("2025-02-23", "2035-02-22", "NON_COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),  # suite MD-06 pal-1: one day short
    ("2026-12-03", "2036-12-03", "COMPLIANT", "COMPLIANT", "COMPLIANT"),         # the same day ten years later
    ("2026-03-23", "2036-03-24", "COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),
    ("2024-02-29", "2034-02-28", "COMPLIANT", "COMPLIANT", "COMPLIANT"),         # 29 Feb + 10 years clamps to 28 Feb
    ("2024-02-29", "2034-02-27", "NON_COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),
    ("2024-02-29", "2034-03-01", "COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),
    ("2025-01-31", "2025-02-28", "NON_COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),  # 31 Jan + 1 month clamps to 28 Feb
    ("2025-01-31", "2025-02-27", "NON_COMPLIANT", "NON_COMPLIANT", "NON_COMPLIANT"),
    ("2024-01-31", "2024-02-28", "NON_COMPLIANT", "NON_COMPLIANT", "NON_COMPLIANT"),  # 2024 is a leap year: 29 Feb
    ("2023-12-31", "2034-01-01", "COMPLIANT", "NON_COMPLIANT", "COMPLIANT"),      # across a year boundary
    ("2030-01-01", "2029-12-31", "NON_COMPLIANT", "NON_COMPLIANT", "NON_COMPLIANT"),  # retained until before completion
    (None, "2035-01-01", "UNKNOWN", "UNKNOWN", "UNKNOWN"),
    ("2025-01-01", "2035-02-30", "UNKNOWN", "UNKNOWN", "UNKNOWN"),               # an invalid date is not read
]


def test_calendar_years_and_months_with_month_end_clamping(engine):
    rules, binding = _json(ROBOT_RULES), compile_mapping(_json(ROBOT_MAPPING))
    twin = []
    for i, (start, end, *_ ) in enumerate(CALENDAR_CASES):
        cell = {"@type": "PalletisingCell", "@id": f"PalletisingCell/c{i}", "dossier": f"ConformityDossier/c{i}"}
        if start:
            cell["completed_on"] = start
        twin += [cell, {"@type": "ConformityDossier", "@id": f"ConformityDossier/c{i}", "technical_file_retention_end": end}]
    by = {o["@id"]: o for o in twin}
    for column, rule_id in ((2, "t-file-kept"), (3, "t-file-kept-exactly"), (4, "t-file-month")):
        got = statuses(rules, rule_id, twin, binding, engine)
        assert got == {f"ConformityDossier/c{i}": case[column] for i, case in enumerate(CALENDAR_CASES)}, rule_id
        assert all(robot_expected(rule_id, by[oid], by) == st for oid, st in got.items()), rule_id


def test_a_calendar_span_is_never_compared_with_days(engine):
    rules = _json(ROBOT_RULES)
    rules["rules"].append({"id": "t-days", "type": "requirement", "modality": "must", "subject": "file", "src": ["synthetic"],
                           "require": {"op": ">=", "args": [{"fact": "file.kept_for"}, {"value": 3650, "unit": "d"}]}})
    conv = run_ruml_validation(rules, "t-days", [], compile_mapping(_json(ROBOT_MAPPING)), engine, twin_name="t", rule_source_name="s").conversion
    assert not conv.supported and "never compared with a fixed length of time" in conv.unsupported[0].reason


def test_synthetic_robot_rules_agree_with_an_independent_reading(engine):
    rules, mapping = _json(ROBOT_RULES), _json(ROBOT_MAPPING)
    twin = robot_twin_with_gaps()
    by = {o["@id"]: o for o in twin}
    binding = compile_mapping(mapping)
    seen: dict = {}
    for rule in rules["rules"]:
        for oid, status in statuses(rules, rule["id"], twin, binding, engine).items():
            assert status == robot_expected(rule["id"], by[oid], by), (rule["id"], oid)
            seen[(rule["id"], oid)] = status
    assert {k: seen[k] for k in [("t-completed-before-market", "PalletisingCell/pal-x"),
                                 ("t-completed-before-market", "MachineTendingCell/mt-x"),
                                 ("t-completed-before-market", "PalletisingCell/pal-b"),
                                 ("t-completed-before-market", "PalletisingCell/pal-1"),
                                 ("t-estop-count", "MachineTendingCell/mt-1"),
                                 ("t-estop-count", "LoadAssistStation/assist-1"),
                                 ("t-instructions", "RobotManipulator/spare"),
                                 ("t-manipulator-before-cell", "RobotManipulator/early")]} == {
        ("t-completed-before-market", "PalletisingCell/pal-x"): "UNKNOWN",  # a missing date is unknown, not a violation
        ("t-completed-before-market", "MachineTendingCell/mt-x"): "UNKNOWN_APPLICABILITY",
        ("t-completed-before-market", "PalletisingCell/pal-b"): "NON_COMPLIANT",  # same day is not before
        ("t-completed-before-market", "PalletisingCell/pal-1"): "NOT_APPLICABLE",  # placed on the market before 2027-01-20
        ("t-estop-count", "MachineTendingCell/mt-1"): "NON_COMPLIANT",  # no component lists a device
        ("t-estop-count", "LoadAssistStation/assist-1"): "NOT_APPLICABLE",  # hand-guided
        ("t-instructions", "RobotManipulator/spare"): "NON_COMPLIANT",  # not incorporated, instructions not enclosed
        ("t-manipulator-before-cell", "RobotManipulator/early"): "NON_COMPLIANT"}  # 2025-01-14 < 2025-01-01 + 14 days
    assert set(seen.values()) >= {"COMPLIANT", "NON_COMPLIANT", "NOT_APPLICABLE", "UNKNOWN", "UNKNOWN_APPLICABILITY"}
