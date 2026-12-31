"""Word-by-word evidence of the mapping generator: compounds read as their parts, a fact text that only repeats a part
of another one, and the guard for a fact word that another property carries. Invented vocabulary; a fake embedder that
knows which words of two languages mean the same (no model needed)."""

from __future__ import annotations

import hashlib

import numpy as np
from odos.validation.twin_mapping import generate, semantic
from odos.validation.twin_mapping.demand import FactNeed
from odos.validation.twin_mapping.generate import Scorer

CONCEPTS = [("regal", "shelf"), ("tiefe", "depth"), ("breite", "width"), ("lampen", "lamps", "beleuchtung", "lighting", "beleuchten"),
            ("luke", "hatch", "hatches"), ("halle", "hall"), ("fach", "compartment"), ("anzahl", "count")]


class ConceptEmbedder:
    """Words of one concept share a vector, every other word has a vector of its own; a text is the sum of its words."""

    spec = semantic.ModelSpec("fake", "fake/fake", "0" * 40, "0" * 64, "static", "none")
    index = {w: i for i, row in enumerate(CONCEPTS) for w in row}

    def is_word(self, text: str) -> bool:
        return text.lower() in self.index

    def embed(self, texts):
        out = np.zeros((len(texts), 64), dtype="float32")
        for i, text in enumerate(texts):
            for word in text.lower().replace("_", " ").split():
                slot = self.index.get(word)
                if slot is None:
                    slot = len(CONCEPTS) + int(hashlib.sha256(word.encode()).hexdigest(), 16) % (64 - len(CONCEPTS))
                out[i, slot] += 1.0
            out[i] /= max(float(np.linalg.norm(out[i])), 1e-9)
        return out


def similarity() -> semantic.Similarity:
    sim = semantic.Similarity(ConceptEmbedder())
    sim._cal = sim._aligned_cal = semantic.Calibration(0.1, 0.7)  # the fake has no calibration texts of its own
    return sim


def test_a_compound_is_read_as_the_words_the_model_knows():
    sim = similarity()
    assert sim.parts("regalbreite") == ("regal", "breite")
    assert sim.parts("beleuchtung") == ("beleuchtung",)  # a known word is not split
    assert sim.parts("regalxyzbreite") == ("regalxyzbreite",)  # no split into known words: left as it is
    assert semantic.Similarity(type("Plain", (), {"embed": ConceptEmbedder().embed, "spec": ConceptEmbedder.spec})()).parts(
        "regalbreite") == ("regalbreite",)  # a model that cannot say what a word is splits nothing


def test_words_are_paired_across_languages_where_the_phrases_are_far_apart():
    sim = similarity()
    assert sim.cosine("Regalbreite", "shelf width") < 0.1  # the compound is one unknown word to the phrase vector
    assert sim.aligned("Regalbreite", "shelf width") > 0.95
    assert sim.aligned("Regalbreite", "shelf depth") < sim.aligned("Regalbreite", "shelf width") - 0.3
    # a text that shares one word with a longer one scores low in both directions
    assert sim.aligned("Breite", "shelf width of the hall compartment") < 0.75
    assert sim.aligned("", "shelf width") == 0.0


def test_a_fact_text_that_repeats_a_part_of_another_one_is_left_out():
    need = FactNeed(name="halle.hat_luke_zur_beleuchtung", entity="halle", type="boolean", label="zur Beleuchtung")
    assert Scorer.fact_texts(need) == ["hat luke zur beleuchtung"]
    both = FactNeed(name="halle.fachanzahl", entity="halle", type="quantity", label="Breite des Regals")
    assert Scorer.fact_texts(both) == ["fachanzahl", "Breite des Regals"]  # two texts that say different things stay


RULES = {"format": "odos-rule-json", "version": "3.0", "entities": {"halle": {"label": "Halle"}},
         "facts": {"halle.hat_luke_zur_beleuchtung": {"label": "Luke zur Beleuchtung", "type": "boolean"},
                   "halle.hat_beleuchtung": {"label": "Beleuchtung", "type": "boolean"}},
         "scopes": [], "rules": [
             {"id": "r-1", "kind": "requirement", "subject": "halle", "require": {"fact": "halle.hat_luke_zur_beleuchtung"}},
             {"id": "r-2", "kind": "requirement", "subject": "halle", "require": {"fact": "halle.hat_beleuchtung"}}]}
TWIN = [{"@type": "Hall", "@id": f"Hall/{i}", "lamps": [f"Lamp/{i}"], "hatch_count": i} for i in range(1, 4)] + \
       [{"@type": "Lamp", "@id": f"Lamp/{i}", "watt": 10 * i} for i in range(1, 4)]


def test_a_fact_word_that_another_property_carries_keeps_the_candidate_from_being_proposed():
    _, proposal = generate(RULES, TWIN, similarity=similarity(), created="2026-12-12")
    assert proposal["entities"]["halle"]["classes"] == ["Hall"]
    plain, hatch = proposal["facts"]["halle.hat_beleuchtung"], proposal["facts"]["halle.hat_luke_zur_beleuchtung"]
    assert plain["status"] == "proposed" and plain["candidates"][0]["value"]["path"] == ["lamps"]
    # "Luke" is what the fact asks for; the lamps do not carry it and the hatch count does: nothing is proposed
    assert hatch["status"] != "proposed" and hatch["chosen"] is None
    if hatch["candidates"][0]["value"]["path"] == ["lamps"]:
        assert "'luke'" in hatch["reason"] and "hatch count" in hatch["reason"]


def test_classes_a_person_chose_for_a_supertype_are_shared_out_to_its_subtypes():
    """The reviewer says the supertype is all three classes; a subtype entity is proposed for one of them. The class
    goes to the subtype (its objects are still of the supertype), so the mapping keeps one entity per class."""
    from odos.validation.ruml.mapping import parse_mapping
    rules = {"format": "odos-rule-json", "version": "3.0",
             "entities": {"lager": {"label": "Lager"}, "kuehllager": {"label": "Kühllager", "is": "lager"}},
             "facts": {"lager.flaeche": {"label": "Fläche", "type": "quantity", "unit": "m2"},
                       "kuehllager.temperatur": {"label": "Temperatur", "type": "quantity", "unit": "Cel"}},
             "scopes": [], "rules": [
                 {"id": "r-1", "kind": "requirement", "subject": "lager",
                  "require": {"op": ">=", "args": [{"fact": "lager.flaeche"}, {"value": 10, "unit": "m2"}]}},
                 {"id": "r-2", "kind": "requirement", "subject": "kuehllager",
                  "require": {"op": "<=", "args": [{"fact": "kuehllager.temperatur"}, {"value": 8, "unit": "Cel"}]}}]}
    twin = [{"@type": "Store", "@id": "Store/1", "area_m2": 20}, {"@type": "ColdStore", "@id": "ColdStore/1", "area_m2": 12,
                                                                 "temperature_degc": 4}]
    mapping, proposal = generate(rules, twin, entity_classes={"lager": ["Store", "ColdStore"], "kuehllager": ["ColdStore"]},
                                 created="2026-12-12")
    parse_mapping(mapping)  # the contract holds: no class is mapped to two entities
    assert proposal["entities"]["kuehllager"]["classes"] == ["ColdStore"]
    assert proposal["entities"]["lager"]["classes"] == ["Store"] and "left to its subtypes" in proposal["entities"]["lager"]["note"]


def test_a_property_only_a_subtype_class_records_is_offered_for_the_supertypes_fact_and_never_proposed():
    """The rules declare the fact on the supertype, the twin records it on the subtype's class only: the property is
    a candidate a person can choose (rules about the subtype read it there); it is never preselected."""
    rules = {"format": "odos-rule-json", "version": "3.0",
             "entities": {"lager": {"label": "Lager"}, "kuehllager": {"label": "Kühllager", "is": "lager"}},
             "facts": {"lager.flaeche": {"label": "Fläche", "type": "quantity", "unit": "m2"},
                       "lager.tuerbreite": {"label": "Türbreite", "type": "quantity", "unit": "mm"}},
             "scopes": [], "rules": [
                 {"id": "r-1", "kind": "requirement", "subject": "lager",
                  "require": {"op": ">=", "args": [{"fact": "lager.flaeche"}, {"value": 10, "unit": "m2"}]}},
                 {"id": "r-2", "kind": "requirement", "subject": "kuehllager",
                  "require": {"op": ">=", "args": [{"fact": "lager.tuerbreite"}, {"value": 900, "unit": "mm"}]}}]}
    twin = [{"@type": "Store", "@id": "Store/1", "flaeche_m2": 20},
            {"@type": "ColdStore", "@id": "ColdStore/1", "flaeche_m2": 12, "tuerbreite_mm": 1000}]
    mapping, proposal = generate(rules, twin, entity_classes={"lager": ["Store"], "kuehllager": ["ColdStore"]}, created="2026-12-12")
    fact = proposal["facts"]["lager.tuerbreite"]
    offered = [c for c in fact["candidates"] if c["value"].get("path") == ["tuerbreite_mm"]]
    assert offered and "ColdStore only" in offered[0]["gates"]["onlyOn"]
    assert fact["status"] == "unresolved" and fact["chosen"] is None and "lager.tuerbreite" not in mapping["facts"]
    assert "subtype" in fact["reason"]
    # the property both classes record is proposed as before
    assert proposal["facts"]["lager.flaeche"]["status"] == "proposed"


def test_every_constant_a_fact_is_compared_with_is_part_of_its_demand_also_the_first():
    """`0 < t <= 5`: the lower bound stands in the first comparison of the fact. It was lost (the fact's need did not exist
    yet), so the candidates' plausibility and the assistant never saw that every single value must be above zero."""
    from odos.validation.twin_mapping.demand import analyse
    rules = {"format": "odos-rule-json", "version": "3.0", "entities": {"tor": {"label": "Tor"}},
             "facts": {"tor.schliesszeit": {"label": "Schließzeit", "type": "quantity", "unit": "s"}}, "scopes": [],
             "rules": [{"id": "r-1", "kind": "requirement", "subject": "tor", "require": {"op": "and", "args": [
                 {"op": ">", "args": [{"fact": "tor.schliesszeit"}, {"value": 0, "unit": "s"}]},
                 {"op": "<=", "args": [{"fact": "tor.schliesszeit"}, {"value": 5, "unit": "s"}]}]}}]}
    assert analyse(rules).facts["tor.schliesszeit"].constants == [("0", "s"), ("5", "s")]


def test_other_property_ignores_generic_obligation_modifier():
    """A generic 'required' adjective must not redirect a documentation fact."""
    from types import SimpleNamespace

    from odos.validation.twin_mapping.generate import Generator

    sim = SimpleNamespace(
        aligned_calibration=SimpleNamespace(related=0.7),
        word_cover=lambda phrase, context: [
            (
                "erforderlichen",
                0.95 if "required documents" in context else 0.0,
            )
        ],
    )

    generator = object.__new__(Generator)
    generator.scorer = SimpleNamespace(sim=sim)
    generator._fact_class = {
        "ped.documentation_created": "PressureVessel"
    }
    generator.demand = SimpleNamespace(
        entities={
            "ped": SimpleNamespace(label="Pressure Vessel")
        }
    )
    generator.class_texts = lambda cls: (["Pressure Vessel"], [])
    generator.paths = SimpleNamespace(
        from_class=lambda cls: [
            SimpleNamespace(
                path=[
                    "manufacturer",
                    "technicalDocumentationCreatedPerAnnexIII",
                ]
            ),
            SimpleNamespace(
                path=[
                    "accompanyingDocuments",
                    "requiredDocumentsAccompanyEquipment",
                ]
            ),
        ]
    )
    generator._step_docs = lambda cls, value: []

    need = FactNeed(
        name="ped.documentation_created",
        entity="ped",
        label=(
            "Hersteller erstellen die erforderlichen technischen "
            "Unterlagen gemaess Anhang III"
        ),
        type="boolean",
    )

    best = SimpleNamespace(
        value={
            "path": [
                "manufacturer",
                "technicalDocumentationCreatedPerAnnexIII",
            ]
        }
    )

    assert generator.other_property(need, best) is None


def test_height_reference_frame_is_not_guessed_from_absolute_elevations():
    """Semantic similarity cannot select one elevation as an unspecified relative height."""
    from types import SimpleNamespace
    from odos.validation.twin_mapping.generate import Generator

    generator = object.__new__(Generator)
    generator.scorer = SimpleNamespace(sim=object())
    generator.other_property = lambda need, candidate: None
    generator._classify = lambda need, candidates: (
        "proposed", "one candidate leads", candidates[0]
    )

    top = SimpleNamespace(
        kind="direct", hops=0, evidence=0.901,
        value={"path": ["top_elevation_mm"], "unit": "mm"},
    )
    surface = SimpleNamespace(
        kind="direct", hops=0, evidence=0.7556,
        value={"path": ["standing_surface_elevation_mm"], "unit": "mm"},
    )

    relative = FactNeed(
        name="rail.height", entity="rail",
        label="Guard height", type="quantity", unit="mm",
    )

    status, reason, chosen = generator.classify(relative, [top, surface])
    assert status == "unresolved" and chosen is None
    assert "reference-frame difference" in reason

    # An explicitly datum-referenced fact is not silently suppressed.
    absolute = FactNeed(
        name="rail.top_elevation", entity="rail",
        label="Top elevation above datum", type="quantity", unit="mm",
    )
    status, _, chosen = generator.classify(absolute, [top, surface])
    assert status == "proposed" and chosen is top

    # An unrelated width cannot make a single absolute elevation
    # a valid relative height. No second elevation is required
    # to trigger reference-frame review.
    width = SimpleNamespace(
        kind="direct", hops=0, evidence=0.8,
        value={"path": ["clear_width_mm"], "unit": "mm"},
    )
    status, reason, chosen = generator.classify(relative, [top, width])
    assert status == "unresolved" and chosen is None
    assert "reference-frame difference" in reason

    # Lexical-only matching must also enforce reference-frame safety.
    # An absolute elevation cannot automatically become relative height.
    generator.scorer = SimpleNamespace(sim=None)
    status, reason, chosen = generator.classify(relative, [top, surface])
    assert status == "unresolved" and chosen is None
    assert "reference-frame difference" in reason

    # An ambiguous result should not preselect the wrong reference level.
    generator.scorer = SimpleNamespace(sim=object())
    generator._classify = lambda need, candidates: (
        "ambiguous", "close candidates", candidates[0]
    )
    status, _, chosen = generator.classify(relative, [top, surface])
    assert status == "ambiguous" and chosen is None
