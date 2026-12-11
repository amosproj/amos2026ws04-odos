"""Generated mappings with the REAL RUML engine: a generated mapping decides no rule; after a (simulated) review only
the confirmed readings decide, and they never contradict the gold mapping (a reviewed reading may leave a result
unknown, but never turn COMPLIANT into NON_COMPLIANT or back). Also: an invalid reviewed mapping is refused.

Skipped with a visible reason when no engine is configured; fails with ODOS_RUML_ENGINE_TESTS=required."""

from __future__ import annotations

import json
import os

import pytest

from odos.validation.ruml.mapping import compile_mapping
from odos.validation.ruml.pipeline import run_ruml_validation
from odos.validation.ruml.service import RumlInputError, prepare
from odos.validation.twin_mapping import generate, semantic
from .evaluation import review_in_two_steps, simulate_review
from odos.validation.twin_mapping.review import apply_review

from .conftest import CASES, case, real_engine

REQUIRED = os.environ.get("ODOS_RUML_ENGINE_TESTS") == "required"
DECIDED = {"COMPLIANT", "NON_COMPLIANT"}


@pytest.fixture(scope="module")
def engine():
    return real_engine("2026-12-11T12:00:00Z", 900)


def _statuses(rules: dict, twin: list[dict], mapping: dict, engine) -> dict[tuple[str, str], str]:
    binding = compile_mapping(mapping)
    out = {}
    for rule in rules["rules"]:
        if rule.get("type") != "requirement":
            continue
        result = run_ruml_validation(rules, rule["id"], twin, binding, engine, twin_name="t", rule_source_name="s")
        if not result.conversion.supported:
            continue
        out.update({(rule["id"], r.objectId): r.status for r in result.records})
    return out


@pytest.fixture(scope="module")
def similarity():
    """The semantic model named in ODOS_TWIN_MAPPING_MODEL (weights mounted read-only), or None: lexical only. Only an
    explicit choice counts here, so these tests do not change with what happens to be installed."""
    key, directory = semantic.configured()
    explicit = (os.environ.get(semantic.ENV_MODEL) or "").strip()
    return semantic.Similarity(semantic.load(key, directory)) if key and explicit else None


@pytest.mark.parametrize("name", sorted(CASES))
def test_generated_and_reviewed_mappings_with_the_engine(name, engine, similarity):
    rules, twin, schema, gold = case(name)
    mapping, proposal = generate(rules, twin, schema, similarity=similarity)
    unreviewed = _statuses(rules, twin, mapping, engine)
    assert not [k for k, v in unreviewed.items() if v in DECIDED], "a generated (unreviewed) mapping decided a rule"

    expected = _statuses(rules, twin, gold, engine)
    one_pass = apply_review(mapping, proposal, simulate_review(proposal, gold), reviewer="Test Reviewer", date="2026-12-11",
                            ruleset=rules)
    m2, p2, decisions, _ = review_in_two_steps(rules, twin, schema, gold, similarity=similarity)
    reviewed = apply_review(m2, p2, decisions, reviewer="Test Reviewer", date="2026-12-11", ruleset=rules)
    first = _statuses(rules, twin, one_pass.mapping, engine)
    for result in (one_pass, reviewed):
        assert not [i for i in result.issues if i["severity"] == "error"], result.issues
    for got in (first, _statuses(rules, twin, reviewed.mapping, engine)):
        contradictions = [(k, got[k], expected.get(k)) for k in got
                          if got[k] in DECIDED and expected.get(k) in DECIDED and got[k] != expected[k]]
        assert not contradictions, contradictions
    after = _statuses(rules, twin, reviewed.mapping, engine)
    unexplained = [(k, after[k], expected.get(k)) for k in after if after[k] in DECIDED and expected.get(k) not in DECIDED]
    assert not unexplained, unexplained
    # the risk of a careless reviewer: every pre-selected entity and reading confirmed without looking (measured)
    accept_all = [{"kind": "entity", "name": n, "decision": "confirm"} for n, e in proposal["entities"].items() if e["classes"]]
    accept_all += [{"kind": "fact", "name": n, "decision": "confirm"} for n, f in proposal["facts"].items() if f["chosen"]]
    careless = apply_review(mapping, proposal, accept_all, reviewer="Test Reviewer", date="2026-12-11", ruleset=rules)
    careless_ok = not [i for i in careless.issues if i["severity"] == "error"]
    blind = _statuses(rules, twin, careless.mapping, engine) if careless_ok else {}
    record = {"case": name, "model": semantic.configured()[0], "objectsRules": len(after), "decidedUnreviewed": 0,
              "acceptAllDecided": sum(v in DECIDED for v in blind.values()) if careless_ok else None,
              "acceptAllContradictions": len([k for k in blind if blind[k] in DECIDED and expected.get(k) in DECIDED
                                               and blind[k] != expected[k]]) if careless_ok else None,
              "acceptAllUnsupported": len([k for k in blind if blind[k] in DECIDED and expected.get(k) not in DECIDED])
              if careless_ok else None,
              "decidedOnePass": sum(v in DECIDED for v in first.values()),
              "decidedTwoSteps": sum(v in DECIDED for v in after.values()),
              "decidedGold": sum(v in DECIDED for v in expected.values())}
    print("ENGINE-COVERAGE " + json.dumps(record))


def test_an_invalid_reviewed_mapping_is_refused():
    rules, twin, schema, gold = case("records-fr")
    mapping, proposal = generate(rules, twin, schema, entity_classes={n: e["classes"] for n, e in gold["entities"].items()})
    bad = apply_review(mapping, proposal, [{"kind": "entity", "name": "record", "decision": "confirm"},
                                           {"kind": "fact", "name": "record.age_days", "decision": "correct",
                                            "value": {"path": ["no_such_property"]}}], reviewer="R", date="2026-12-11")
    with pytest.raises(RumlInputError) as exc:
        prepare(rules=json.dumps(rules).encode(), rules_name="r", rule_set="upload", job_id=None,
                twin=json.dumps(twin, default=str).encode(), twin_name="t", mapping=json.dumps(bad.mapping).encode(),
                mapping_name="m", schema=json.dumps(proposal["schemaDocuments"]).encode(), schema_name="s")
    assert exc.value.code == "invalid_mapping"
