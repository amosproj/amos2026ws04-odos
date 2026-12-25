"""The mapping generator (Issue #145): proposals only, valid mappings, deterministic gates, missing data vs unresolved,
and the review step. No model and no engine needed (the semantic layer is tested with a fake embedder)."""

from __future__ import annotations

import copy
import json
import sys

import numpy as np
from odos.validation.ruml.mapping import check_mapping, compile_mapping, parse_mapping
from odos.validation.twin_mapping import ClassConflict, generate, semantic, Settings
from odos.validation.twin_mapping.demand import analyse
from .evaluation import evaluate, simulate_review
from odos.validation.twin_mapping.profile import infer_schema, TwinProfile
from odos.validation.twin_mapping.review import apply_review, ReviewError
from odos.validation.twin_mapping.text import cues, dimension, lexical, unit_from_doc, unit_from_name
import pytest

from .conftest import BLIND2, case, CASES, CROSS_DOMAIN, gold_entities


ALL = sorted(CASES)


def _strip_timing(p: dict) -> dict:
    p = copy.deepcopy(p)
    p.pop("timing", None)
    return p


@pytest.mark.parametrize("name", ALL)
@pytest.mark.parametrize("with_schema", [True, False])
def test_every_generated_entry_is_proposed_and_valid(name, with_schema):
    rules, twin, schema, _ = case(name)
    mapping, proposal = generate(rules, twin, schema if with_schema else None, created="2026-12-11")
    parse_mapping(mapping)
    blocks = [e["mapping"] for e in mapping["entities"].values()] + [f["mapping"] for f in mapping["facts"].values()]
    if not blocks:  # nothing found (no model, other language): every needed fact is listed as unmapped
        assert set(mapping["unmapped"]) == set(proposal["facts"])
    assert {b["status"] for b in blocks} <= {"proposed"}
    assert not mapping["reviews"] and all("review" not in b for b in blocks)
    assert not [i for i in proposal["checks"] if i["severity"] == "error"], proposal["checks"]
    assert not [i for i in check_mapping(mapping, proposal["schemaDocuments"], rules) if i.severity == "error"]
    assert proposal["inputs"]["schemaInferred"] is (not with_schema)


@pytest.mark.parametrize("name", ALL)
def test_a_generated_mapping_alone_compiles_to_no_readings(name):
    rules, twin, schema, _ = case(name)
    mapping, _ = generate(rules, twin, schema)
    binding = compile_mapping(mapping)
    assert not binding.entities and not binding.facts
    assert set(binding.unconfirmed) >= set(mapping["facts"])


@pytest.mark.parametrize("name", ALL)
def test_generation_is_deterministic(name):
    rules, twin, schema, _ = case(name)
    a = generate(rules, twin, schema, created="2026-12-11")
    b = generate(copy.deepcopy(rules), copy.deepcopy(twin), copy.deepcopy(schema), created="2026-12-11")
    assert a[0] == b[0]
    assert json.dumps(_strip_timing(a[1]), sort_keys=True, default=str) == json.dumps(_strip_timing(b[1]), sort_keys=True, default=str)


def test_without_the_optional_packages_the_proposal_is_unchanged(monkeypatch):
    """numpy, tokenizers and huggingface_hub are optional (extra `semantic`): without them the recommended model is
    simply off, and the proposal is the deterministic lexical, type, unit and structural one."""
    rules, twin, schema, _ = case("electrical-de")
    monkeypatch.delenv(semantic.ENV_MODEL, raising=False)
    monkeypatch.setattr(semantic, "_LOADED", {})
    with_packages = generate(rules, twin, schema, created="2026-12-11")
    for package in ("numpy", "tokenizers", "huggingface_hub"):
        monkeypatch.setitem(sys.modules, package, None)  # `import <package>` now raises ImportError
    assert semantic.state()["state"] == "off"
    without = generate(rules, twin, schema, created="2026-12-11")
    assert without[0] == with_packages[0]
    assert json.dumps(_strip_timing(without[1]), sort_keys=True, default=str) == json.dumps(_strip_timing(with_packages[1]), sort_keys=True, default=str)


def test_inputs_are_not_modified():
    rules, twin, schema, _ = case("electrical-de")
    before = copy.deepcopy((rules, twin, schema))
    generate(rules, twin, schema)
    assert (rules, twin, schema) == before


@pytest.mark.parametrize("name", CROSS_DOMAIN)
def test_with_confirmed_entities_no_suggestion_is_wrong(name):
    """The generator's calibration target: once a person fixed the entities, every suggested fact reading is right."""
    rules, twin, schema, gold = case(name)
    _, proposal = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    ev = evaluate(proposal, gold)
    assert ev["facts"]["wrongSuggestion"] == 0 and ev["absent"]["falseProposal"] == 0, ev["details"]
    assert ev["facts"]["topK"] == ev["facts"]["gold"] or ev["facts"]["topK"] >= ev["facts"]["gold"] - 1


def test_missing_data_is_decided_by_gates_not_by_scores():
    rules, twin, schema, gold = case("electrical-de")
    _, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    facts = p["facts"]
    # the twin documents only a breaking capacity in kA: no boolean is offered as "breaking capacity ok"
    assert facts["protective_device.breaking_capacity_ok"]["chosen"] is None
    # the front area property exists but no object records it
    assert facts["enclosure.front_area"]["status"] == "not_recorded"
    # two properties in ampere: the generator must not choose by elimination
    assert facts["circuit.rated_current"]["status"] in ("unresolved", "ambiguous", "proposed")
    for f in facts.values():
        if f["status"] == "not_in_twin":
            assert not f["candidates"]


def test_a_fact_of_an_unresolved_entity_is_never_declared_missing():
    rules, twin, schema, _ = case("electrical-de")
    _, p = generate(rules, twin, schema)
    for name, f in p["facts"].items():
        entity = name.split(".")[0]
        if p["entities"][entity]["status"] in ("unresolved", "ambiguous") and not p["entities"][entity]["classes"]:
            assert f["status"] == "entity_unresolved"


def test_a_unit_conflict_is_a_gate_failure():
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"room": {"label": "room"}},
             "facts": {"room.width": {"label": "width", "type": "quantity", "unit": "m"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "room", "src": ["t"],
                        "require": {"op": ">=", "args": [{"fact": "room.width"}, {"q": "2", "unit": "m"}]}}]}
    twin = [{"@type": "Room", "@id": "Room/1", "width_kg": 3}]
    _, p = generate(rules, twin, None, entity_classes={"room": ["Room"]})
    assert p["facts"]["room.width"]["status"] == "not_in_twin"
    twin = [{"@type": "Room", "@id": "Room/1", "width_mm": 3000}]
    mapping, p = generate(rules, twin, None, entity_classes={"room": ["Room"]})
    assert p["facts"]["room.width"]["status"] == "proposed"
    assert mapping["facts"]["room.width"]["value"] == {"path": ["width_mm"], "unit": "mm"}


def _one_fact(fact: dict, rule_arg: object) -> dict:
    return {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"site": {"label": "site"}},
            "facts": {"site.x": fact},
            "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "site", "src": ["t"],
                       "require": {"op": "==", "args": [{"fact": "site.x"}, rule_arg]}}]}


def test_an_unknown_unit_or_unmatched_values_never_prove_data_missing():
    """A number whose unit is not known, or a categorical value whose values cannot be matched, may hold the fact: the
    fact is unresolved (a person decides), never declared missing. A clearly different unit or type still excludes."""
    quantity = _one_fact({"label": "dose", "type": "quantity", "unit": "mg/L"}, {"value": 1, "unit": "mg/L"})
    for twin, expected in (([{"@type": "Site", "@id": "Site/1", "menge": 3}], "unresolved"),  # no unit anywhere
                           ([{"@type": "Site", "@id": "Site/1", "menge_kg": 3}], "not_in_twin"),  # a mass, not a concentration
                           ([{"@type": "Site", "@id": "Site/1", "menge_mg_l": 3}], "proposed")):  # mg per litre by name
        _, p = generate(quantity, twin, None, entity_classes={"site": ["Site"]})
        assert p["facts"]["site.x"]["status"] in ((expected,) if expected != "proposed" else ("proposed", "unresolved")), twin
        if expected == "proposed":
            assert p["facts"]["site.x"]["candidates"][0]["value"] == {"path": ["menge_mg_l"], "unit": "mg/l"}
    enum = _one_fact({"label": "exposure", "type": "enum", "values": ["dry", "wet"]}, "wet")
    twin = [{"@type": "Site", "@id": f"Site/{i}", "lage": v} for i, v in enumerate(["qwx", "zvy", "qwx", "zvy"])]
    _, p = generate(enum, twin, None, entity_classes={"site": ["Site"]})
    assert p["facts"]["site.x"]["status"] == "unresolved"
    assert any(m.get("undetermined") for m in p["facts"]["site.x"]["nearMisses"])
    # identifiers (every value different) are no categorical value: still excluded
    twin = [{"@type": "Site", "@id": f"Site/{i}", "kennung": f"k-{i}"} for i in range(4)]
    _, p = generate(enum, twin, None, entity_classes={"site": ["Site"]})
    assert p["facts"]["site.x"]["status"] == "not_in_twin"

def test_prefixed_numeric_enum_is_offered_for_review_only():
    rules = _one_fact(
        {
            "label": "building class",
            "type": "enum",
            "values": ["1", "2", "3", "4", "5"],
        },
        "2",
    )

    schema = [
        {
            "@type": "@context",
            "@base": "b/",
            "@schema": "s#",
        },
        {
            "@type": "Class",
            "@id": "Site",
            "building_class": {
                "@type": "Optional",
                "@class": "BuildingClass",
            },
        },
        {
            "@type": "Enum",
            "@id": "BuildingClass",
            "@value": ["GK1", "GK2", "GK3", "GK4", "GK5"],
        },
    ]

    twin = [
        {
            "@type": "Site",
            "@id": "Site/1",
            "building_class": "GK2",
        },
        {
            "@type": "Site",
            "@id": "Site/2",
            "building_class": "GK3",
        },
    ]

    mapping, proposal = generate(
        rules,
        twin,
        schema,
        entity_classes={"site": ["Site"]},
    )

    fact = proposal["facts"]["site.x"]

    # A coding pattern is not proof of semantic equivalence.
    assert fact["status"] == "unresolved"
    assert fact["chosen"] is None
    assert "site.x" not in mapping["facts"]

    candidates = fact["candidates"] + fact.get("moreCandidates", [])

    expected_table = {
        "GK1": "1",
        "GK2": "2",
        "GK3": "3",
        "GK4": "4",
        "GK5": "5",
    }

    matches = [
        candidate
        for candidate in candidates
        if candidate["value"].get("path") == ["building_class"]
        and candidate["value"].get("values") == expected_table
    ]

    assert len(matches) == 1

    assert matches[0]["gates"]["values"].startswith("choose")

    binding = compile_mapping(mapping)
    assert "site.x" not in binding.facts


    # A review without a decision must not confirm the candidate.
    untouched = apply_review(
        mapping,
        proposal,
        [],
        reviewer="Test Reviewer",
        date="2026-12-14",
        ruleset=rules,
    )

    assert "site.x" not in untouched.mapping["facts"]

    # An unresolved candidate cannot be confirmed without choosing it.
    with pytest.raises(ReviewError):
        apply_review(
            mapping,
            proposal,
            [
                {
                    "kind": "fact",
                    "name": "site.x",
                    "decision": "confirm",
                }
            ],
            reviewer="Test Reviewer",
            date="2026-12-14",
            ruleset=rules,
        )

    # Explicit human selection makes the translation usable.
    reviewed = apply_review(
        mapping,
        proposal,
        [
            {
                "kind": "entity",
                "name": "site",
                "decision": "confirm",
            },
            {
                "kind": "fact",
                "name": "site.x",
                "decision": "choose",
                "candidate": matches[0]["id"],
            },
        ],
        reviewer="Test Reviewer",
        date="2026-12-14",
        ruleset=rules,
    )

    confirmed = reviewed.mapping["facts"]["site.x"]

    assert confirmed["mapping"]["status"] == "confirmed"

    assert confirmed["mapping"]["mapping_justification"] == (
        "semapv:ManualMappingCuration"
    )

    assert confirmed["value"]["values"] == expected_table
    assert "site.x" not in reviewed.mapping["unmapped"]

    assert reviewed.coverage["factsConfirmed"] == 1

    assert not [
        issue for issue in reviewed.issues
        if issue["severity"] == "error"
    ], reviewed.issues

    confirmed_binding = compile_mapping(reviewed.mapping)

    assert "site.x" in confirmed_binding.facts

    # Reviewing must not mutate the original generated mapping.
    assert "site.x" not in mapping["facts"]
    assert mapping["reviews"] == {}



@pytest.mark.parametrize(
    "twin_values, rule_values, expected",
    [
        (
            ["GK1", "GK2", "GK3"],
            ["1", "2", "3"],
            {"GK1": "1", "GK2": "2", "GK3": "3"},
        ),
        (
            ["Class1", "Class2", "Class3"],
            ["1", "2", "3"],
            {"Class1": "1", "Class2": "2", "Class3": "3"},
        ),
        (
            ["A1", "B2", "C3"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["GK1", "GK2", "GK4"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["GK1", "GK01", "GK2"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["GK1", "GK1", "GK2"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["GK1", "GK2"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["Dry", "Wet"],
            ["1", "2"],
            {},
        ),
        (
            ["GK1"],
            ["1"],
            {},
        ),
        (
            ["1", "2", "3"],
            ["1", "2", "3"],
            {},
        ),
        (
            ["GK1", "GK2"],
            [1, 2],
            {},
        ),
        (
            ["GK1", "GK2"],
            ["1", "1"],
            {},
        ),
    ],
)
def test_prefixed_numeric_enum_pattern_safety(
    twin_values, rule_values, expected
):
    from types import SimpleNamespace
    from odos.validation.twin_mapping.generate import Generator

    need = SimpleNamespace(values=rule_values)

    assert Generator._prefixed_numeric_table(
        need, twin_values
    ) == expected

def test_competing_prefixed_numeric_enums_require_review():
    rules = _one_fact(
        {
            "label": "building class",
            "type": "enum",
            "values": ["1", "2", "3"],
        },
        "2",
    )

    schema = [
        {
            "@type": "@context",
            "@base": "b/",
            "@schema": "s#",
        },
        {
            "@type": "Class",
            "@id": "Site",
            "building_class": {
                "@type": "Optional",
                "@class": "BuildingClass",
            },
            "alternative_class": {
                "@type": "Optional",
                "@class": "AlternativeClass",
            },
        },
        {
            "@type": "Enum",
            "@id": "BuildingClass",
            "@value": ["GK1", "GK2", "GK3"],
        },
        {
            "@type": "Enum",
            "@id": "AlternativeClass",
            "@value": ["AC1", "AC2", "AC3"],
        },
    ]

    twin = [
        {
            "@type": "Site",
            "@id": "Site/1",
            "building_class": "GK2",
            "alternative_class": "AC3",
        },
        {
            "@type": "Site",
            "@id": "Site/2",
            "building_class": "GK3",
            "alternative_class": "AC1",
        },
    ]

    mapping, proposal = generate(
        rules,
        twin,
        schema,
        entity_classes={"site": ["Site"]},
    )

    fact = proposal["facts"]["site.x"]
    candidates = fact["candidates"] + fact.get(
        "moreCandidates", []
    )

    paths = {
        tuple(candidate["value"]["path"])
        for candidate in candidates
        if candidate["gates"].get(
            "values", ""
        ).startswith("choose")
    }

    assert ("building_class",) in paths
    assert ("alternative_class",) in paths

    assert fact["status"] == "unresolved"
    assert fact["chosen"] is None
    assert "site.x" not in mapping["facts"]

    binding = compile_mapping(mapping)
    assert "site.x" not in binding.facts

def test_an_inverse_reading_equal_to_a_forward_reference_is_dropped():
    rules = {"schemaVersion": "3.0", "document": {"id": "t"},
             "entities": {"part": {"label": "part"}, "unit": {"label": "assembly"}},
             "facts": {"part.unit": {"label": "assembly of the part", "type": "relation", "items": "unit"},
                       "unit.mass": {"label": "mass", "type": "quantity", "unit": "kg"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "part", "src": ["t"],
                        "require": {"op": ">=", "args": [{"fact": "part.unit.mass"}, {"value": 1, "unit": "kg"}]}}]}
    twin = [{"@type": "Baugruppe", "@id": "Baugruppe/a", "teile": ["Teil/1", "Teil/2"], "masse_kg": 4},
            {"@type": "Teil", "@id": "Teil/1", "baugruppe": "Baugruppe/a"},
            {"@type": "Teil", "@id": "Teil/2", "baugruppe": "Baugruppe/a"}]
    _, p = generate(rules, twin, None, entity_classes={"part": ["Teil"], "unit": ["Baugruppe"]})
    paths = [c["value"].get("path") for c in p["facts"]["part.unit"]["candidates"]]
    assert ["baugruppe"] in paths and ["^teile"] not in paths
    # when the data differ (one part is not listed), both readings stay: they are not the same
    twin[0]["teile"] = ["Teil/1"]
    _, p = generate(rules, twin, None, entity_classes={"part": ["Teil"], "unit": ["Baugruppe"]})
    paths = [c["value"].get("path") for c in p["facts"]["part.unit"]["candidates"]]
    assert ["baugruppe"] in paths and ["^teile"] in paths


def test_names_are_not_hardcoded():
    """Renaming every twin class and property consistently changes no decision that rests on types and units."""
    rules, twin, schema, gold = case("electrical-de")
    ents = gold_entities(gold)
    _, p1 = generate(rules, twin, schema, entity_classes=ents)

    def rn(s: str) -> str:
        return "Zz" + s if s[:1].isupper() else "zz_" + s

    text = json.dumps(schema)
    for d in schema:
        if d.get("@type") in ("Class", "Enum"):
            text = text.replace(f'"{d["@id"]}"', f'"{rn(d["@id"])}"')
    schema2 = json.loads(text)
    twin2 = []
    for o in twin:
        o2 = {}
        for k, v in o.items():
            if k == "@type":
                o2[k] = rn(v)
            elif k == "@id":
                cls, _, rest = v.partition("/")
                o2[k] = f"{rn(cls)}/{rest}"
            else:
                o2[k] = v
        twin2.append(o2)
    # references keep pointing to renamed ids
    ids = {o["@id"]: o2["@id"] for o, o2 in zip(twin, twin2)}
    twin2 = [{k: (ids.get(v, v) if isinstance(v, str) else [ids.get(x, x) for x in v] if isinstance(v, list) else v)
              for k, v in o.items()} for o in twin2]
    _, p2 = generate(rules, twin2, schema2, entity_classes={e: [rn(c) for c in cs] for e, cs in ents.items()})
    assert {n: f["status"] for n, f in p1["facts"].items()} == {n: f["status"] for n, f in p2["facts"].items()}


def test_demand_resolves_aggregate_items_and_relation_paths():
    rules, *_ = case("electrical-de")
    d = analyse(rules)
    assert "protective_device.breaking_capacity_ok" in d.facts and "circuit.protective_device" in d.facts
    assert "protective_device.kind" not in d.facts  # declared, read by no rule
    assert d.derived


def test_profile_infers_a_schema_from_instances():
    _, twin, _, _ = case("records-fr")
    docs = infer_schema(twin)
    prof = TwinProfile(twin)
    assert prof.inferred and {d["@id"] for d in docs if d.get("@type") == "Class"} == set(prof.by_type)


def test_text_units_and_lexical():
    assert unit_from_name("laenge_m") == "m" and unit_from_name("strom_ka") == "kA" and unit_from_name("name") is None
    assert unit_from_name("cloro_libre_mg_l") == "mg/l" and unit_from_name("tempo_km_h") == "km/h"  # per-unit names
    assert unit_from_doc("Breite in mm.") == "mm" and unit_from_doc("Door(s) of the room") is None
    assert dimension("mm") == dimension("km") != dimension("kg")
    assert lexical(["net area"], ["net_area_m2"]) == 1.0 and lexical(["cable"], ["Leitung"]) < 0.3


@pytest.mark.parametrize("name", ALL)
def test_review_confirms_only_what_a_person_decided(name):
    rules, twin, schema, gold = case(name)
    mapping, proposal = generate(rules, twin, schema)
    decisions = simulate_review(proposal, gold)
    out = apply_review(mapping, proposal, decisions, reviewer="Test Reviewer", date="2026-12-11", ruleset=rules)
    parse_mapping(out.mapping)
    rid = next(iter(out.mapping["reviews"]), None)
    decided = {(d["kind"], d["name"]) for d in decisions if d["decision"] in ("confirm", "choose", "correct")}
    for kind, section in (("entity", "entities"), ("fact", "facts")):
        for n, e in out.mapping[section].items():
            if e["mapping"]["status"] == "confirmed":
                assert (kind, n) in decided and e["mapping"]["review"] == rid
    assert out.coverage["factsConfirmed"] == sum(1 for k, _ in decided if k == "fact")
    assert mapping["reviews"] == {}  # the input is unchanged


def test_review_decisions():
    rules, twin, schema, gold = case("records-fr")
    mapping, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    fact = next(n for n, f in p["facts"].items() if f["candidates"])
    cand = p["facts"][fact]["candidates"][0]["id"]
    out = apply_review(mapping, p, [{"kind": "fact", "name": fact, "decision": "choose", "candidate": cand},
                                    {"kind": "fact", "name": "controller.certified", "decision": "missing"}],
                       reviewer="R", date="2026-12-11")
    assert out.mapping["facts"][fact]["mapping"]["status"] == "confirmed"
    assert out.mapping["facts"][fact]["mapping"]["mapping_justification"] == "semapv:ManualMappingCuration"
    assert "controller.certified" in out.mapping["unmapped"] and "controller.certified" not in out.mapping["facts"]
    binding = compile_mapping(out.mapping)
    assert fact in binding.facts
    with pytest.raises(ReviewError):
        apply_review(mapping, p, [{"kind": "fact", "name": fact, "decision": "choose", "candidate": "c-nope"}], reviewer="R", date="2026-12-11")
    with pytest.raises(ReviewError):
        apply_review(mapping, p, [], reviewer=" ", date="2026-12-11")
    with pytest.raises(ReviewError):
        apply_review(mapping, {**p, "mappingId": "other"}, [], reviewer="R", date="2026-12-11")


def test_a_wrong_correction_is_reported_by_the_checks():
    rules, twin, schema, gold = case("records-fr")
    mapping, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    out = apply_review(mapping, p, [{"kind": "entity", "name": "record", "decision": "confirm"},
                                    {"kind": "fact", "name": "record.age_days", "decision": "correct",
                                     "value": {"path": ["no_such_property"]}}], reviewer="R", date="2026-12-11", ruleset=rules)
    assert any(i["severity"] == "error" and "record.age_days" in i["where"] for i in out.issues), out.issues


class FakeEmbedder:
    """Deterministic toy embedder: texts that share a word in the same row of SYN get close vectors."""

    SYN = [("cable", "leitung"), ("circuit", "stromkreis", "endstromkreis"), ("protective", "schutzorgan"),
           ("enclosure", "gehaeuse", "gehäuse"), ("installation", "anlage")]
    spec = semantic.ModelSpec("fake", "fake/fake", "0" * 40, "0" * 64, "static", "none")

    def embed(self, texts):
        out = np.zeros((len(texts), len(self.SYN) + 8), dtype="float32")
        for i, t in enumerate(texts):
            low = t.lower()
            for j, row in enumerate(self.SYN):
                if any(w in low for w in row):
                    out[i, j] = 1.0
            out[i, len(self.SYN) + (sum(map(ord, low)) % 8)] += 0.3
            out[i] /= np.linalg.norm(out[i])
        return out


def test_semantic_evidence_is_optional_and_only_ranks():
    rules, twin, schema, _ = case("electrical-de")
    m0, p0 = generate(rules, twin, schema)
    m1, p1 = generate(rules, twin, schema, similarity=semantic.Similarity(FakeEmbedder()))
    assert {b["mapping"]["status"] for b in [*m1["entities"].values(), *m1["facts"].values()]} <= {"proposed"}
    assert p1["coverage"]["entitiesProposed"] >= p0["coverage"]["entitiesProposed"]


def test_the_recommended_model_is_the_default_and_its_absence_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.delenv(semantic.ENV_MODEL, raising=False)
    monkeypatch.setenv(semantic.ENV_MODEL_DIR, str(tmp_path))  # an empty directory: nothing is installed there
    assert semantic.configured() == (semantic.RECOMMENDED, str(tmp_path)) and semantic.is_default()
    state = semantic.state()
    assert state["state"] == "off" and "not installed" in state["reason"] and state["recommended"] == semantic.RECOMMENDED
    monkeypatch.setenv(semantic.ENV_MODEL, semantic.RECOMMENDED)  # named explicitly, the same absence is an error
    assert semantic.state()["state"] == "unavailable" and not semantic.is_default()
    monkeypatch.delenv(semantic.ENV_MODEL)
    monkeypatch.delenv(semantic.ENV_MODEL_DIR)
    assert semantic.state()["state"] in ("available", "off")  # whichever the machine has, never a failure


def test_semantic_models_are_pinned_and_never_downloaded(monkeypatch, tmp_path):
    for spec in semantic.MODELS.values():
        assert len(spec.revision) == 40 and len(spec.weights_sha256) == 64
    monkeypatch.setenv(semantic.ENV_MODEL, "off")
    assert semantic.state()["state"] == "off" and semantic.configured()[0] is None
    monkeypatch.setenv(semantic.ENV_MODEL, "no-such-model")
    assert semantic.state()["state"] == "unavailable"
    (tmp_path / "model.safetensors").write_bytes(b"not the pinned weights")
    (tmp_path / "tokenizer.json").write_text("{}")
    with pytest.raises(semantic.ModelUnavailable, match="SHA-256"):
        semantic.load("potion-multilingual-128M", str(tmp_path))


def test_settings_are_recorded():
    rules, twin, schema, _ = case("records-fr")
    _, p = generate(rules, twin, schema, settings=Settings(max_hops=1))
    assert p["configuration"]["settings"]["maxHops"] == 1


def test_aggregate_values_are_checked_against_the_schema():
    rules, _, schema, gold = case("rack-it")
    assert not [i for i in check_mapping(gold, schema, rules) if i.severity == "error"]
    broken = copy.deepcopy(gold)
    name = next(n for n, f in broken["facts"].items() if f["value"].get("derive") == "sum")
    broken["facts"][name]["value"]["item"] = ["no_such_property"]
    assert [i for i in check_mapping(broken, schema, rules) if i.severity == "error"]


def test_a_reference_to_several_classes_gets_a_union_class():
    objects = [{"@id": "s", "@type": "Holder", "things": ["a", "b"]},
               {"@id": "a", "@type": "Apple", "w": 1}, {"@id": "b", "@type": "Brick", "w": 2}]
    docs = {d["@id"]: d for d in infer_schema(objects) if d.get("@type") == "Class"}
    union = next(c for c in docs if c.startswith("Union_"))
    assert docs["Holder"]["things"]["@class"] == union and "@abstract" in docs[union]
    assert union in docs["Apple"].get("@inherits", []) and union in docs["Brick"].get("@inherits", [])
    assert "w" in docs[union]  # declared identically by every member


def test_cues_are_grammatical_and_multilingual():
    assert cues(["total load on all levels"]) == {"sum", "all"}
    assert "max" in cues(["höchste Ebene"]) and "count" in cues(["numero di montanti"])
    assert cues(["Handlauf fest"]) == set()


@pytest.mark.parametrize("name", BLIND2)
def test_blind_fixtures_get_derivations_and_no_wrong_suggestion(name):
    rules, twin, schema, gold = case(name)
    _, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    ev = evaluate(p, gold)
    assert ev["facts"]["wrongSuggestion"] == 0 and ev["absent"]["falseProposal"] == 0, ev["details"]
    derived = [c for f in p["facts"].values() for c in f["candidates"] if c["value"].get("derive")]
    assert {c["value"]["derive"] for c in derived} & {"count", "sum", "max", "min", "any", "every"}


def test_derived_readings_never_assume_a_closed_world():
    rules, twin, schema, gold = case("clinic-nl")
    _, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    for f in p["facts"].values():
        for c in f["candidates"] + f.get("moreCandidates", []):
            if c["value"].get("derive") in ("count", "sum", "min", "max", "any", "every"):
                assert "open world" in c["gates"]["type"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_further_candidates_pass_the_gates_and_can_be_chosen(name):
    rules, twin, schema, _ = case(name)
    mapping, p = generate(rules, twin, schema, created="2026-12-11")
    for fact, f in p["facts"].items():
        shown = {c["id"] for c in f["candidates"]}
        more = f.get("moreCandidates", [])
        assert not shown & {c["id"] for c in more}
        assert f.get("candidateCount", 0) >= len(shown) + len(more)
        for c in more:  # the type, unit, path and cardinality gates; coverage may be partial, as for shown ones
            assert not any(c["gates"].get(g, "").startswith("fail") for g in ("type", "unit", "path", "cardinality"))
    fact, f = next(((n, f) for n, f in p["facts"].items() if f.get("moreCandidates")), (None, None))
    if fact:
        reviewed = apply_review(mapping, p, [{"kind": "fact", "name": fact, "decision": "choose",
                                              "candidate": f["moreCandidates"][-1]["id"]}], reviewer="t", date="2026-12-11")
        assert reviewed.mapping["facts"][fact]["mapping"]["status"] == "confirmed"


def test_an_exact_tie_shows_no_suggestion_first():
    rules, twin, schema, gold = case("rack-it")
    _, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    for f in p["facts"].values():
        if f["status"] == "ambiguous" and f["chosen"] is None:
            assert "equally supported" in f["reason"]


def test_a_product_of_two_properties_is_unsupported_not_missing():
    rules, twin, schema, gold = case("rack-it")
    _, p = generate(rules, twin, schema, entity_classes=gold_entities(gold))
    statuses = {n: f["status"] for n, f in p["facts"].items()}
    unsupported = [n for n, s in statuses.items() if s == "unsupported"]
    assert unsupported, statuses
    for n in unsupported:
        assert "product" in p["facts"][n]["reason"] and not p["facts"][n]["chosen"]


def test_overlapping_chosen_classes_need_a_declared_share():
    rules, twin, schema, gold = case("clinic-nl")
    chosen = gold_entities(gold)
    a, b = sorted(chosen)[:2]
    chosen[b] = list(chosen[a])
    with pytest.raises(ClassConflict) as refused:
        generate(rules, twin, schema, entity_classes=chosen)
    assert refused.value.conflicts == [{"class": chosen[a][0], "entities": sorted([a, b])}]
    mapping, p = generate(rules, twin, schema, entity_classes=chosen, shared_classes=True)
    assert mapping["entities"][a]["sharedWith"] == [b] and mapping["entities"][b]["sharedWith"] == [a]
    assert mapping["entities"][a]["mapping"]["status"] == "proposed"  # a declared share is still only a proposal
    assert p["configuration"]["sharedClasses"] is True


def test_entity_alternatives_beyond_the_first_five_are_offered():
    rules, twin, schema, _ = case("fts1-twin03")
    _, p = generate(rules, twin, schema)
    assert any(e.get("moreAlternatives") for e in p["entities"].values())


def test_unknown_chosen_classes_are_refused():
    rules, twin, schema, _ = case("rack-it")
    with pytest.raises(ValueError, match="does not have"):
        generate(rules, twin, schema, entity_classes={"rack": ["NoSuchClass"]})


# ── per-list totals, enum values that state a boolean, and elimination (invented data) ───────────────────────────────

DEPOT_SCHEMA = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
                {"@type": "Class", "@id": "Depot", "tours": {"@type": "Set", "@class": "Tour"}, "gate_width_m": "xsd:decimal",
                 "gate_kind": {"@type": "Optional", "@class": "GateKind"}},
                {"@type": "Enum", "@id": "GateKind", "@value": ["qorv", "zmel", "tyxa"]},
                {"@type": "Class", "@id": "Tour", "legs": {"@type": "Set", "@class": "Leg"}},
                {"@type": "Class", "@id": "Leg", "leg_length_m": {"@type": "Optional", "@class": "xsd:decimal"}}]
DEPOT_TWIN = [{"@type": "Depot", "@id": "Depot/d", "tours": ["Tour/a", "Tour/b"], "gate_width_m": 4, "gate_kind": "qorv"},
              {"@type": "Tour", "@id": "Tour/a", "legs": ["Leg/1", "Leg/2"]}, {"@type": "Tour", "@id": "Tour/b", "legs": ["Leg/3"]},
              {"@type": "Leg", "@id": "Leg/1", "leg_length_m": 10.5}, {"@type": "Leg", "@id": "Leg/2", "leg_length_m": 30},
              {"@type": "Leg", "@id": "Leg/3", "leg_length_m": 12}]


def _depot(fact: dict, arg: object) -> dict:
    return {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"depot": {"label": "depot"}}, "facts": {"depot.x": fact},
            "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "depot", "src": ["t"],
                       "require": {"op": "<=", "args": [{"fact": "depot.x"}, arg]}}]}


def test_a_per_list_total_is_offered_beside_the_total_of_all_lists_and_never_substituted():
    rules = _depot({"label": "shortest tour leg length", "type": "quantity", "unit": "m"}, {"q": "35", "unit": "m"})
    mapping, p = generate(rules, DEPOT_TWIN, DEPOT_SCHEMA, entity_classes={"depot": ["Depot"]})
    f = p["facts"]["depot.x"]
    values = [c["value"] for c in f["candidates"] + f.get("moreCandidates", [])]
    per_tour = {"path": ["tours"], "derive": "min", "unit": "m", "item": {"path": ["legs"], "derive": "sum", "item": ["leg_length_m"]}}
    flat_total = {"path": ["tours[]", "legs"], "derive": "sum", "item": ["leg_length_m"], "unit": "m"}
    flat_min = {"path": ["tours[]", "legs"], "derive": "min", "item": ["leg_length_m"], "unit": "m"}
    assert per_tour in values and flat_total in values and flat_min in values
    assert {**per_tour, "derive": "max"} in values
    # which of them the rule means is a person's choice: a value derived from other objects is never the suggestion
    assert f["status"] in ("unresolved", "ambiguous") and f["chosen"] is None and "depot.x" not in mapping["facts"]
    by_value = {json.dumps(c["value"], sort_keys=True): c for c in f["candidates"] + f.get("moreCandidates", [])}
    told = by_value[json.dumps(per_tour, sort_keys=True)]["gates"]["type"]
    assert "per item of tours" in told and "smallest of these totals" in told and "not one total across tours" in told
    assert "all lists together" in by_value[json.dumps(flat_total, sort_keys=True)]["gates"]["type"]
    # the cue "shortest" ranks the two smallest readings above the totals, and equally
    assert by_value[json.dumps(per_tour, sort_keys=True)]["score"] > by_value[json.dumps(flat_total, sort_keys=True)]["score"]
    # a person's choice of the per-tour reading gives a mapping that passes every check
    chosen = by_value[json.dumps(per_tour, sort_keys=True)]["id"]
    reviewed = apply_review(mapping, p, [{"kind": "entity", "name": "depot", "decision": "confirm"},
                                         {"kind": "fact", "name": "depot.x", "decision": "choose", "candidate": chosen}],
                            reviewer="t", date="2026-12-12")
    assert reviewed.mapping["facts"]["depot.x"]["value"] == per_tour
    assert not [i for i in check_mapping(reviewed.mapping, p["schemaDocuments"], rules) if i.severity == "error"]


def test_an_enum_can_state_a_boolean_although_no_value_is_worded_like_it():
    rules = _depot({"label": "opens straight to the yard", "type": "boolean"}, True)
    rules["rules"][0]["require"] = {"op": "==", "args": [{"fact": "depot.x"}, True]}
    mapping, p = generate(rules, DEPOT_TWIN, DEPOT_SCHEMA, entity_classes={"depot": ["Depot"]})
    f = p["facts"]["depot.x"]
    tables = [c["value"]["values"] for c in f["candidates"] + f.get("moreCandidates", []) if c["value"].get("path") == ["gate_kind"]]
    assert sorted(next(k for k, v in t.items() if v) for t in tables) == ["qorv", "tyxa", "zmel"]  # one candidate per value
    assert all(sum(t.values()) == 1 for t in tables)
    assert f["chosen"] is None and "depot.x" not in mapping["facts"]  # offered, never proposed on a name alone


def test_a_qualifier_that_several_classes_share_does_not_outweigh_the_word_that_names_the_object():
    """'Grenda vlok' (a qualified kind of vlok): two classes are described as 'Grenda …', one as a vlok. The qualifier
    is in the texts of several classes, so it tells them apart less than the noun: the vlok class leads (without the
    weighting all three had the same name evidence, one matching word of two each)."""
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Zarb", "@documentation": {"@comment": "Vlok or walkway: a horizontal passage between two rooms of one level."}, "open": "xsd:boolean"},
              {"@type": "Class", "@id": "Mulk", "@documentation": {"@comment": "Grenda shaft: a vertical duct for cables and pipes through every level."}, "open": "xsd:boolean"},
              {"@type": "Class", "@id": "Tirn", "@documentation": {"@comment": "Grenda hoist: a lifting device for loads, fixed to the ceiling."}, "open": "xsd:boolean"}]
    twin = [{"@type": "Zarb", "@id": "Zarb/1", "open": True}, {"@type": "Mulk", "@id": "Mulk/1", "open": True},
            {"@type": "Tirn", "@id": "Tirn/1", "open": False}]
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"grenda_vlok": {"label": "Grenda vlok"}},
             "facts": {"grenda_vlok.open": {"label": "open", "type": "boolean"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "grenda_vlok", "src": ["t"],
                        "require": {"fact": "grenda_vlok.open"}}]}
    _, p = generate(rules, twin, schema)
    e = p["entities"]["grenda_vlok"]
    by_class = {a["via"]: a["features"]["lexical"] for a in e["alternatives"]}
    assert e["alternatives"][0]["via"] == "Zarb" and by_class["Zarb"] > 1.5 * by_class["Mulk"] and by_class["Mulk"] == by_class["Tirn"]


def _yard(fact_label: str, list_name: str = "hoists") -> tuple[dict, list, list]:
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Yard", list_name: {"@type": "Set", "@class": "Hoist"}, "name": "xsd:string"},
              {"@type": "Class", "@id": "Hoist", "cage_width_m": "xsd:decimal", "cage_depth_m": "xsd:decimal"}]
    twin = [{"@type": "Yard", "@id": "Yard/1", "name": "north", list_name: ["Hoist/1"]},
            {"@type": "Hoist", "@id": "Hoist/1", "cage_width_m": 1.2, "cage_depth_m": 2.0}]
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"yard": {"label": "Yard"}},
             "facts": {"yard.x": {"label": fact_label, "type": "quantity", "unit": "m2"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "yard", "src": ["t"],
                        "require": {"op": "<=", "args": [{"fact": "yard.x"}, {"value": 400, "unit": "m2"}]}}]}
    return rules, twin, schema


def test_a_product_over_the_items_of_a_list_is_named_only_when_the_list_is_named_like_the_fact():
    # any two lengths multiply to an area: the cages of a yard's hoists are not "the paved area of its plots" ...
    _, p = generate(*_yard("paved area of all plots"), entity_classes={"yard": ["Yard"]})
    f = p["facts"]["yard.x"]
    assert f["status"] in ("not_in_twin", "unresolved") and "product" not in f["reason"] and "cage" not in f["reason"]
    # ... but they are what "the cage area of its hoists" would be computed from, which the contract does not offer
    _, p = generate(*_yard("cage area of all hoists"), entity_classes={"yard": ["Yard"]})
    f = p["facts"]["yard.x"]
    assert f["status"] == "unsupported" and "hoists[] → cage_depth_m × hoists[] → cage_width_m" in f["reason"] and not f["chosen"]


def _bays(bays: dict[str, list[str]]) -> tuple[dict, list, list]:
    """A depot whose rules declare its bays as a relation (one object) and quantify over it; the twin records a list."""
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Depot", "bays": {"@type": "Set", "@class": "Bay"}}, {"@type": "Class", "@id": "Bay", "length_m": "xsd:decimal"}]
    twin = [{"@type": "Depot", "@id": d, "bays": b} for d, b in bays.items()]
    twin += [{"@type": "Bay", "@id": b, "length_m": 4.0} for b in sorted({b for bs in bays.values() for b in bs})]
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"depot": {"label": "Depot"}, "bay": {"label": "Bay"}},
             "facts": {"depot.bays": {"label": "bays", "type": "relation", "items": "bay"},
                       "bay.length": {"label": "length", "type": "quantity", "unit": "m"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "depot", "src": ["t"],
                        "require": {"op": "all", "over": "depot.bays", "as": "$item",
                                    "args": [{"op": "<=", "args": [{"fact": "$item.length"}, {"value": 30, "unit": "m"}]}]}}]}
    return rules, twin, schema


def test_several_objects_for_a_relation_are_no_missing_data_and_the_reason_names_the_declared_type():
    """The twin has the objects; a relation is one object (Rule JSON 3.0), so the reading is refused, never guessed. The
    proposal says so instead of 'not in twin'."""
    rules, twin, schema = _bays({"Depot/a": ["Bay/1", "Bay/2"], "Depot/b": ["Bay/3"]})
    _, p = generate(rules, twin, schema, entity_classes={"depot": ["Depot"], "bay": ["Bay"]}, created="2026-12-11")
    f = p["facts"]["depot.bays"]
    assert f["status"] == "unsupported" and f["chosen"] is None and not f["candidates"]
    assert "several objects" in f["reason"] and "collection" in f["reason"] and "bays" in f["reason"]
    assert f["nearMisses"][0]["path"] == ["bays"] and "relation" in f["nearMisses"][0]["gates"]["cardinality"]


def test_a_list_that_never_holds_more_than_one_object_can_be_a_relation_with_a_warning():
    rules, twin, schema = _bays({"Depot/a": ["Bay/1"], "Depot/b": ["Bay/3"]})
    mapping, p = generate(rules, twin, schema, entity_classes={"depot": ["Depot"], "bay": ["Bay"]}, created="2026-12-11")
    f = p["facts"]["depot.bays"]
    cand = next(c for c in f["candidates"] if c["value"] == {"path": ["bays"]})
    assert cand["gates"]["cardinality"].startswith("warning: a list in the twin") and f["status"] in ("proposed", "ambiguous", "unresolved")
    review = apply_review(mapping, p, [{"kind": "entity", "name": "depot", "decision": "confirm"}, {"kind": "entity", "name": "bay", "decision": "confirm"},
                                       {"kind": "fact", "name": "depot.bays", "decision": "choose", "candidate": cand["id"]},
                                       *([{"kind": "fact", "name": "bay.length", "decision": "confirm"}] if p["facts"]["bay.length"]["chosen"] else [])],
                          reviewer="t", date="2026-12-11")
    assert not [i for i in review.issues if i["severity"] == "error"], review.issues
    compile_mapping(review.mapping)


def test_a_list_whose_items_record_yes_no_properties_is_not_preselected_as_has_at_least_one():
    """'has a locked and sealed hatch' against hatches that record `locked` and `sealed`: that a hatch exists says less
    than the fact, so 'at least one' is not proposed on its own; with plain items it still is."""
    def run(item_props: dict, label: str):
        schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
                  {"@type": "Class", "@id": "Tank", "hatches": {"@type": "Set", "@class": "Hatch"}},
                  {"@type": "Class", "@id": "Hatch", **item_props}]
        twin = [{"@type": "Tank", "@id": "Tank/1", "hatches": ["Hatch/1"]},
                {"@type": "Hatch", "@id": "Hatch/1", **{k: (True if v == "xsd:boolean" else 1.0) for k, v in item_props.items()}}]
        rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"tank": {"label": "Tank"}},
                 "facts": {"tank.has_hatch": {"label": label, "type": "boolean"}},
                 "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "tank", "src": ["t"],
                            "require": {"fact": "tank.has_hatch"}}]}
        return generate(rules, twin, schema, entity_classes={"tank": ["Tank"]}, created="2026-12-11")[1]["facts"]["tank.has_hatch"]

    plain = run({"width_m": "xsd:decimal"}, "has a hatch")
    assert plain["status"] == "proposed" and plain["candidates"][0]["value"] == {"path": ["hatches"], "derive": "nonEmpty"}
    f = run({"locked": "xsd:boolean", "sealed": "xsd:boolean"}, "has a locked and sealed hatch")
    listed = {json.dumps(c["value"], sort_keys=True): c for c in f["candidates"]}
    weak = listed[json.dumps({"path": ["hatches"], "derive": "nonEmpty"}, sort_keys=True)]
    assert "check them first" in weak["gates"]["type"]
    assert f["chosen"] != weak["id"] and json.dumps({"path": ["hatches"], "derive": "any", "item": ["locked"]}, sort_keys=True) in listed


def _shaft(prop: str, kind: str, values: list, fact: str = "ohne_fenster", label: str = "ohne Fenster") -> tuple[dict, list, list]:
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"}, {"@type": "Class", "@id": "Shaft", prop: kind}]
    twin = [{"@type": "Shaft", "@id": f"Shaft/{k}", prop: v} for k, v in enumerate(values)]
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"shaft": {"label": "Shaft"}},
             "facts": {f"shaft.{fact}": {"label": label, "type": "boolean"}, "shaft.lit": {"label": "lit", "type": "boolean"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "shaft", "src": ["t"],
                        "when": {"fact": f"shaft.{fact}"}, "require": {"fact": "shaft.lit"}}]}
    return rules, twin, schema


def test_a_fact_worded_as_a_negation_is_offered_with_the_opposite_reading_and_never_preselected():
    """'ohne Fenster' against a window count: 'more than zero' states the opposite. Both readings are offered, each says
    which it is, a person chooses; the chosen opposite reads a shaft with three windows as false and one with none as true."""
    from odos.validation.ruml.binding import bind_object, TwinIndex
    from odos.validation.ruml.convert import convert_rule

    rules, twin, schema = _shaft("fenster_anzahl", "xsd:integer", [3, 0])
    mapping, p = generate(rules, twin, schema, entity_classes={"shaft": ["Shaft"]}, created="2026-12-11")
    f = p["facts"]["shaft.ohne_fenster"]
    assert f["status"] == "ambiguous" and f["chosen"] is None and "negation" in f["reason"]
    by_value = {json.dumps(c["value"], sort_keys=True): c for c in f["candidates"]}
    plain = by_value[json.dumps({"path": ["fenster_anzahl"], "derive": "positive"}, sort_keys=True)]
    opposite = by_value[json.dumps({"path": ["fenster_anzahl"], "derive": "positive", "values": {"true": False, "false": True}}, sort_keys=True)]
    assert "opposite" in opposite["gates"]["polarity"] and "right only if" in plain["gates"]["polarity"]
    review = apply_review(mapping, p, [{"kind": "entity", "name": "shaft", "decision": "confirm"},
                                       {"kind": "fact", "name": "shaft.ohne_fenster", "decision": "choose", "candidate": opposite["id"]}],
                          reviewer="t", date="2026-12-11")
    assert not [i for i in review.issues if i["severity"] == "error"]
    binding, conv, index = compile_mapping(review.mapping), convert_rule(rules, "r1"), TwinIndex(copy.deepcopy(twin))
    read = {oid: next(v for k, v in bind_object(conv, binding, index, index.objects[oid], rules["entities"]).inputs.items()
                      if "ohne_fenster" in k) for oid in ("Shaft/0", "Shaft/1")}
    assert read == {"Shaft/0": False, "Shaft/1": True}


def test_a_negated_fact_on_a_property_that_is_itself_the_negation_is_read_as_it_is():
    rules, twin, schema = _shaft("ohne_fenster", "xsd:boolean", [True, False])
    _, p = generate(rules, twin, schema, entity_classes={"shaft": ["Shaft"]}, created="2026-12-11")
    f = p["facts"]["shaft.ohne_fenster"]
    assert f["status"] == "proposed" and [c["value"] for c in f["candidates"]] == [{"path": ["ohne_fenster"]}]


def test_a_reading_the_contract_cannot_turn_round_is_marked_and_not_preselected_for_a_negated_fact():
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Shaft", "fenster": {"@type": "Set", "@class": "Pane"}}, {"@type": "Class", "@id": "Pane", "w": "xsd:decimal"}]
    twin = [{"@type": "Shaft", "@id": "Shaft/0", "fenster": ["Pane/1"]}, {"@type": "Pane", "@id": "Pane/1", "w": 1.0}]
    rules = _shaft("x", "xsd:boolean", [])[0]
    _, p = generate(rules, twin, schema, entity_classes={"shaft": ["Shaft"]}, created="2026-12-11")
    f = p["facts"]["shaft.ohne_fenster"]
    assert f["chosen"] is None and f["status"] != "proposed"
    listed = next(c for c in f["candidates"] if c["value"] == {"path": ["fenster"], "derive": "nonEmpty"})
    assert listed["gates"]["polarity"].startswith("warning") and "no opposite" in listed["gates"]["polarity"]


def test_the_only_direct_property_is_not_proposed_when_a_derived_reading_fits_better():
    rules = _depot({"label": "tour legs total length", "type": "quantity", "unit": "m"}, {"q": "35", "unit": "m"})
    _, p = generate(rules, DEPOT_TWIN, DEPOT_SCHEMA, entity_classes={"depot": ["Depot"]})
    f = p["facts"]["depot.x"]
    assert f["chosen"] is None or p["facts"]["depot.x"]["candidates"][0]["value"] != {"path": ["gate_width_m"], "unit": "m"}
    assert f["status"] != "proposed"


def _fence(props: dict, label: str = "Höhe des Zauns über örtlichem Podest") -> tuple[dict, list, list]:
    """An invented fence with numeric properties (name -> documentation) and one rule on its height above the podium."""
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"},
              {"@type": "Class", "@id": "Fence", "@documentation": {"@properties": props},
               **{name: "xsd:decimal" for name in props}}]
    twin = [{"@type": "Fence", "@id": f"Fence/{k}", **{name: 1000 + 10 * k + j for j, name in enumerate(props)}} for k in range(3)]
    rules = {"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"fence": {"label": "Zaun"}},
             "facts": {"fence.hoehe": {"label": label, "type": "quantity", "unit": "mm"}},
             "rules": [{"id": "r1", "type": "requirement", "modality": "must", "subject": "fence", "src": ["t"],
                        "require": {"op": ">=", "args": [{"fact": "fence.hoehe"}, {"value": 1100, "unit": "mm"}]}}]}
    return rules, twin, schema


def test_a_property_worded_like_the_reference_of_a_measure_is_not_preselected():
    """'Höhe … über örtlichem Podest' against the elevation of the podium: the property shares words only with what the
    height is measured from. It is shown with a warning and nothing is preselected; a property that names the measure
    itself is still proposed."""
    rules, twin, schema = _fence({"podium_level_mm": "Elevation of the local podium (örtliches Podest) in millimetres (mm)."})
    _, p = generate(rules, twin, schema, entity_classes={"fence": ["Fence"]}, created="2026-12-12")
    f = p["facts"]["fence.hoehe"]
    assert f["status"] == "ambiguous" and f["chosen"] is None, f
    assert "measured from ('über örtlichem Podest')" in f["reason"]
    assert [c["value"]["path"] for c in f["candidates"] if "reference" in c["gates"]] == [["podium_level_mm"]]
    rules, twin, schema = _fence({"podium_level_mm": "Elevation of the local podium (örtliches Podest) in millimetres (mm).",
                                  "fence_height_mm": "Höhe des Zauns über dem örtlichen Podest in millimetres (mm)."})
    _, p = generate(rules, twin, schema, entity_classes={"fence": ["Fence"]}, created="2026-12-12")
    f = p["facts"]["fence.hoehe"]
    chosen = next(c for c in f["candidates"] if c["id"] == f["chosen"])
    assert f["status"] == "proposed" and chosen["value"]["path"] == ["fence_height_mm"] and "reference" not in chosen["gates"]


def _walkways(stair_inherits: str = "Asset", lift_class: bool = True) -> tuple[dict, list, list]:
    """Invented: platforms, stairs and lifts are access objects; one rule about stairs, one about lifts."""
    schema = [{"@type": "@context", "@base": "b/", "@schema": "s#"}, {"@type": "Class", "@id": "Asset", "width_mm": "xsd:decimal"},
              {"@type": "Class", "@id": "Deck", "@inherits": "Asset"}, {"@type": "Class", "@id": "Stair", "@inherits": stair_inherits},
              *([{"@type": "Class", "@id": "Lift", "@inherits": "Asset"}] if lift_class else [])]
    twin = [{"@type": "Deck", "@id": "Deck/1", "width_mm": 900}, {"@type": "Stair", "@id": "Stair/1", "width_mm": 800},
            *([{"@type": "Lift", "@id": "Lift/1", "width_mm": 1200}] if lift_class else [])]
    rule = lambda rid, subject: {"id": rid, "type": "requirement", "modality": "must", "subject": subject, "src": ["t"],  # noqa: E731
                                 "require": {"op": ">=", "args": [{"fact": "access.width"}, {"value": 700, "unit": "mm"}]}}
    rules = {"schemaVersion": "3.0", "document": {"id": "t"},
             "entities": {"access": {"label": "Access"}, "stair": {"label": "Stair", "is": "access"}, "lift": {"label": "Lift", "is": "access"}},
             "facts": {"access.width": {"label": "width", "type": "quantity", "unit": "mm"}},
             "rules": [rule("r1", "stair"), rule("r2", "lift")]}
    return rules, twin, schema


def test_a_class_the_schema_shows_to_be_of_no_subtype_is_proposed_as_exact():
    """A deck is no stair and no lift where those have classes of their own that do not inherit from it: the mapping
    proposes the deck class as `exact`, so rules about stairs do not ask whether a deck is one. Not while a subtype
    entity has no class, and not for a class the subtype's class inherits from (such an object may still be one)."""
    classes = {"access": ["Deck"], "stair": ["Stair"], "lift": ["Lift"]}
    mapping, _ = generate(*_walkways(), entity_classes=classes, created="2026-12-12")
    assert mapping["entities"]["access"]["exact"] == ["Deck"] and "exact" not in mapping["entities"]["stair"]
    mapping, _ = generate(*_walkways(lift_class=False), entity_classes={"access": ["Deck"], "stair": ["Stair"]}, created="2026-12-12")
    assert "exact" not in mapping["entities"]["access"]  # a deck may be a lift: the twin has no class for lifts
    mapping, _ = generate(*_walkways(stair_inherits="Deck"), entity_classes=classes, created="2026-12-12")
    assert "exact" not in mapping["entities"]["access"]  # a stair is a deck in this schema

def test_prefixed_numeric_enum_competing_with_exact_values():
    rules = _one_fact(
        {
            "label": "building class",
            "type": "enum",
            "values": ["1", "2", "3"],
        },
        "2",
    )

    schema = [
        {
            "@type": "@context",
            "@base": "b/",
            "@schema": "s#",
        },
        {
            "@type": "Class",
            "@id": "Site",
            "building_class": {
                "@type": "Optional",
                "@class": "PrefixedClass",
            },
            "alternative_class": {
                "@type": "Optional",
                "@class": "ExactClass",
            },
        },
        {
            "@type": "Enum",
            "@id": "PrefixedClass",
            "@value": ["GK1", "GK2", "GK3"],
        },
        {
            "@type": "Enum",
            "@id": "ExactClass",
            "@value": ["1", "2", "3"],
        },
    ]

    twin = [
        {
            "@type": "Site",
            "@id": "Site/1",
            "building_class": "GK2",
            "alternative_class": "3",
        },
        {
            "@type": "Site",
            "@id": "Site/2",
            "building_class": "GK3",
            "alternative_class": "1",
        },
    ]

    mapping, proposal = generate(
        rules,
        twin,
        schema,
        entity_classes={"site": ["Site"]},
    )

    fact = proposal["facts"]["site.x"]

    candidates = fact["candidates"] + fact.get(
        "moreCandidates", []
    )

    tentative = next(
        c for c in candidates
        if c["value"].get("path") == ["building_class"]
    )

    exact = next(
        c for c in candidates
        if c["value"].get("path") == ["alternative_class"]
    )

    assert tentative["gates"]["values"].startswith("choose")

    assert not exact["gates"].get(
        "values", ""
    ).startswith("choose")

    assert fact["chosen"] != tentative["id"]

    if "site.x" in mapping["facts"]:
        assert (
            mapping["facts"]["site.x"]["mapping"]["status"]
            == "proposed"
        )
        assert (
            mapping["facts"]["site.x"]["value"]["path"]
            == ["alternative_class"]
        )

    binding = compile_mapping(mapping)
    assert "site.x" not in binding.facts

def test_entity_candidates_explain_direct_and_reachable_support():
    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "t"},
        "entities": {
            "device": {"label": "Device"},
            "guide": {"label": "Guide"},
        },
        "facts": {
            "device.guides": {
                "label": "Guides",
                "type": "collection",
                "items": "guide",
            },
        },
        "rules": [{
            "id": "r1",
            "type": "requirement",
            "modality": "must",
            "subject": "device",
            "src": ["t"],
            "require": {
                "op": ">=",
                "args": [{
                    "op": "count",
                    "over": "device.guides",
                    "as": "$item",
                    "args": [True],
                }, 1],
            },
        }],
    }

    schema = [
        {"@type": "@context", "@base": "b/", "@schema": "s#"},
        {
            "@type": "Class",
            "@id": "Unit",
            "@documentation": {
                "@comment": "Device used for operation",
            },
            "manual": "Guide",
            "certificate": "Certificate",
        },
        {
            "@type": "Class",
            "@id": "Certificate",
            "@documentation": {
                "@comment": "Device certificate",
            },
        },
        {"@type": "Class", "@id": "Guide"},
    ]

    twin = [
        {
            "@type": "Unit",
            "@id": "Unit/1",
            "manual": "Guide/1",
            "certificate": "Certificate/1",
        },
        {
            "@type": "Certificate",
            "@id": "Certificate/1",
        },
        {
            "@type": "Guide",
            "@id": "Guide/1",
        },
    ]

    mapping, proposal = generate(
        rules,
        twin,
        schema,
        entity_classes={"guide": ["Guide"]},
    )

    entity = proposal["entities"]["device"]
    candidates = {
        candidate["via"]: candidate["features"]
        for candidate in entity["alternatives"]
    }

    direct = candidates["Unit"]
    indirect = candidates["Certificate"]

    assert direct["directFactSupport"] > 0
    assert indirect["directFactSupport"] == 0
    assert indirect["reachableFactSupport"] > 0

    assert entity["alternatives"][0]["via"] == "Unit"
    assert entity["status"] == "ambiguous"
    assert not mapping["reviews"]

def test_entity_fact_support_uses_first_class_of_candidate_set():
    """Diagnostics use the same first candidate class as support()."""
    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "test"},
        "entities": {"access": {"label": "Access"}},
        "facts": {
            "access.width": {
                "label": "width",
                "type": "quantity",
                "unit": "mm",
            }
        },
        "rules": [{
            "id": "r1",
            "type": "requirement",
            "modality": "must",
            "subject": "access",
            "src": ["test"],
            "require": {
                "op": ">=",
                "args": [
                    {"fact": "access.width"},
                    {"value": 700, "unit": "mm"},
                ],
            },
        }],
    }

    schema = [
        {"@type": "@context", "@base": "b/", "@schema": "s#"},
        {"@type": "Class", "@id": "Asset"},
        {
            "@type": "Class",
            "@id": "Stair",
            "@inherits": "Asset",
            "width_mm": "xsd:decimal",
        },
    ]

    twin = [
        {
            "@type": "Asset",
            "@id": "Asset/1",
        },
        {
            "@type": "Stair",
            "@id": "Stair/1",
            "width_mm": 800,
        },
    ]

    _, proposal = generate(rules, twin, schema)

    candidates = {
        candidate["via"]: candidate
        for candidate in proposal["entities"]["access"]["alternatives"]
    }

    parent = candidates["Asset"]
    child = candidates["Stair"]

    assert parent["classes"][0] == "Asset"
    assert "Stair" in parent["classes"]

    # The parent candidate must not borrow direct evidence
    # exclusively present on its subclass.
    assert parent["features"]["directFactSupport"] == 0

    # The subclass has the required width property.
    assert child["features"]["directFactSupport"] > 0

def test_entity_without_own_facts_omits_fact_support_diagnostics():
    """An entity with no own facts must not show misleading 0%."""
    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "test"},
        "entities": {
            "device": {"label": "Device"},
            "guide": {"label": "Guide"},
        },
        "facts": {
            "device.guides": {
                "label": "Guides",
                "type": "collection",
                "items": "guide",
            },
        },
        "rules": [{
            "id": "r1",
            "type": "requirement",
            "modality": "must",
            "subject": "device",
            "src": ["test"],
            "require": {
                "op": ">=",
                "args": [{
                    "op": "count",
                    "over": "device.guides",
                    "as": "$item",
                    "args": [True],
                }, 1],
            },
        }],
    }

    schema = [
        {"@type": "@context", "@base": "b/", "@schema": "s#"},
        {
            "@type": "Class",
            "@id": "Device",
            "manual": "Guide",
        },
        {"@type": "Class", "@id": "Guide"},
    ]

    twin = [
        {
            "@type": "Device",
            "@id": "Device/1",
            "manual": "Guide/1",
        },
        {"@type": "Guide", "@id": "Guide/1"},
    ]

    _, proposal = generate(rules, twin, schema)

    guide = proposal["entities"]["guide"]

    assert guide["alternatives"]

    for candidate in guide["alternatives"]:
        features = candidate["features"]
        assert "directFactSupport" not in features
        assert "reachableFactSupport" not in features

def test_additional_entity_candidates_keep_fact_support_diagnostics():
    """Candidates beyond the top five retain their support diagnostics."""
    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "test"},
        "entities": {
            "access": {"label": "Access"},
        },
        "facts": {
            "access.width": {
                "label": "width",
                "type": "quantity",
                "unit": "mm",
            },
        },
        "rules": [{
            "id": "r1",
            "type": "requirement",
            "modality": "must",
            "subject": "access",
            "src": ["test"],
            "require": {
                "op": ">=",
                "args": [
                    {"fact": "access.width"},
                    {"value": 700, "unit": "mm"},
                ],
            },
        }],
    }

    # Seven independent candidate classes force moreAlternatives
    # to contain candidates beyond the first five.
    schema = [
        {"@type": "@context", "@base": "b/", "@schema": "s#"},
        *[
            {
                "@type": "Class",
                "@id": f"AccessType{i}",
                "width_mm": "xsd:decimal",
            }
            for i in range(7)
        ],
    ]

    twin = [
        {
            "@type": f"AccessType{i}",
            "@id": f"AccessType{i}/1",
            "width_mm": 800 + i,
        }
        for i in range(7)
    ]

    mapping, proposal = generate(rules, twin, schema)

    entity = proposal["entities"]["access"]
    ranked = entity["alternatives"]
    additional = entity["moreAlternatives"]

    assert len(ranked) == 5
    assert len(additional) == 2

    # The backend must preserve already calculated diagnostics
    # for candidates outside the first five.
    for candidate in additional:
        features = candidate["features"]

        assert isinstance(features["directFactSupport"], (int, float))
        assert isinstance(features["reachableFactSupport"], (int, float))
        assert features["directFactSupport"] > 0
        assert features["reachableFactSupport"] >= features["directFactSupport"]

    # All available candidates are ordered by ranking score.
    all_candidates = ranked + additional
    assert all_candidates == sorted(
        all_candidates,
        key=lambda c: (
            -round(c["score"], 6),
            -len(c["classes"]),
            c["via"],
        ),
    )

    # Generating proposals must not confirm any mapping.
    assert not mapping["reviews"]

def test_ambiguous_target_entity_withholds_direct_relation_suggestion(monkeypatch):
    """An ambiguous target class must not justify a selected relation fact."""
    from odos.validation.twin_mapping.generate import Generator

    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "ambiguous-target-test"},
        "entities": {
            "part": {"label": "part"},
            "unit": {"label": "unit"},
        },
        "facts": {
            "part.unit": {
                "label": "unit",
                "type": "relation",
                "items": "unit",
            },
            "unit.mass": {
                "label": "mass",
                "type": "quantity",
                "unit": "kg",
            },
        },
        "rules": [
            {
                "id": "r1",
                "type": "requirement",
                "modality": "must",
                "subject": "part",
                "src": ["ambiguous-target-test"],
                "require": {
                    "op": ">=",
                    "args": [
                        {"fact": "part.unit.mass"},
                        {"value": 1, "unit": "kg"},
                    ],
                },
            }
        ],
    }

    twin = [
        {
            "@type": "Part",
            "@id": "Part/1",
            "unit": "Unit/1",
        },
        {
            "@type": "Unit",
            "@id": "Unit/1",
            "mass_kg": 5,
        },
    ]

    entity_classes = {
        "part": ["Part"],
        "unit": ["Unit"],
    }

    # Control: an unambiguous target permits the correct direct relation.
    _, baseline = generate(
        rules, twin, None, entity_classes=entity_classes
    )

    assert baseline["facts"]["part.unit"]["status"] == "proposed"
    assert baseline["facts"]["part.unit"]["chosen"] is not None

    # Simulate the target entity becoming ambiguous while retaining
    # its tentative class assignment.
    original_assign = Generator.assign

    def assign_with_ambiguous_target(self):
        assigned, info = original_assign(self)
        info["unit"] = {
            **info["unit"],
            "status": "ambiguous",
        }
        return assigned, info

    monkeypatch.setattr(
        Generator, "assign", assign_with_ambiguous_target
    )

    _, proposal = generate(
        rules, twin, None, entity_classes=entity_classes
    )

    fact = proposal["facts"]["part.unit"]

    assert proposal["entities"]["unit"]["status"] == "ambiguous"
    assert fact["status"] == "ambiguous"
    assert fact["chosen"] is None
    assert fact["candidateCount"] > 0
    assert "target entity" in fact["reason"]
