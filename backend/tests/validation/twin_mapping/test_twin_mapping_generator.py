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
