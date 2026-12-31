"""Model-independent measurement reference-frame regressions."""

from types import SimpleNamespace

import pytest

from odos.validation.twin_mapping.demand import FactNeed
from odos.validation.twin_mapping.generate import (
    Candidate,
    Generator,
)


def quantity(name, label):
    return FactNeed(
        name=f"sample.{name}",
        entity="sample",
        label=label,
        type="quantity",
        unit="mm",
    )


def candidate(path, *, evidence=0.9, derive=None):
    value = {"path": [path], "unit": "mm"}

    if derive is not None:
        value["derive"] = derive

    return Candidate(
        id=path,
        kind="derived" if derive else "direct",
        value=value,
        object_ids=[f"Sample.{path}"],
        score=0.95,
        evidence=evidence,
        filled=3,
        features={},
        gates={},
        instances={},
        by_class={},
    )


def classify(need, options, *, semantic_enabled=True):
    """Test the real frame safeguard without loading an AI model."""

    generator = object.__new__(Generator)

    # Exercise both lexical-only and semantic-assisted classification
    # without downloading or invoking an embedding model.
    generator.scorer = SimpleNamespace(
        sim=object() if semantic_enabled else None
    )

    # Isolate reference-frame behavior from candidate ranking.
    generator._classify = lambda need, cands: (
        "proposed",
        "one candidate leads",
        cands[0],
    )

    generator.other_property = lambda need, best: None

    return generator.classify(need, options)


def test_existing_height_reference_safety_is_preserved():
    status, reason, chosen = classify(
        quantity("height", "Guard height"),
        [
            candidate("top_elevation_mm"),
            candidate("standing_surface_elevation_mm", evidence=0.85),
        ],
    )

    assert status != "proposed"
    assert chosen is None


@pytest.mark.parametrize(
    "name,label,first,second",
    [
        (
            "clearance",
            "Vertical clearance",
            "roof_elevation_mm",
            "floor_elevation_mm",
        ),
        (
            "depth",
            "Excavation depth",
            "ground_level_mm",
            "foundation_level_mm",
        ),
    ],
)
def test_relative_measurement_requires_frame_review(
    name, label, first, second
):
    """Two competing absolute references may require a difference."""

    status, reason, chosen = classify(
        quantity(name, label),
        [
            candidate(first),
            candidate(second, evidence=0.85),
        ],
    )

    assert status != "proposed", (
        f"{name}: an absolute reference was auto-selected"
    )
    assert chosen is None


def test_explicit_absolute_elevation_is_not_blocked():
    status, reason, chosen = classify(
        quantity(
            "absolute_elevation",
            "Absolute elevation above datum",
        ),
        [
            candidate("roof_elevation_mm"),
            candidate("floor_elevation_mm", evidence=0.85),
        ],
    )

    assert status == "proposed"
    assert chosen is not None
    assert chosen.value["path"] == ["roof_elevation_mm"]


def test_direct_relative_measurement_is_not_blocked():
    """A property already recording clearance is not an elevation."""

    status, reason, chosen = classify(
        quantity("clearance", "Vertical clearance"),
        [
            candidate("measured_clearance_mm"),
            candidate("roof_elevation_mm", evidence=0.85),
        ],
    )

    assert status == "proposed"
    assert chosen.value["path"] == ["measured_clearance_mm"]


def test_weak_alternative_does_not_make_absolute_elevation_relative():
    """A weak second reading cannot validate one absolute elevation."""
    status, reason, chosen = classify(
        quantity("height", "Guard height"),
        [
            candidate("top_elevation_mm"),
            candidate("base_elevation_mm", evidence=0.1),
        ],
    )

    assert status != "proposed"
    assert chosen is None
    assert "reference" in reason.lower()


def test_existing_derived_reading_is_not_blocked():
    """A candidate explicitly deriving the measure is not a
    direct absolute reference reading.
    """

    status, reason, chosen = classify(
        quantity("height", "Guard height"),
        [
            candidate(
                "top_elevation_mm",
                derive="difference",
            ),
            candidate("base_elevation_mm", evidence=0.85),
        ],
    )

    assert status == "proposed"
    assert chosen is not None

@pytest.mark.parametrize("semantic_enabled", [False, True])
@pytest.mark.parametrize(
    "name,label,property_name",
    [
        (
            "height",
            "Guard height",
            "top_elevation_mm",
        ),
        (
            "clearance",
            "Vertical clearance",
            "roof_elevation_mm",
        ),
        (
            "depth",
            "Excavation depth",
            "ground_level_mm",
        ),
        (
            "distance",
            "Distance to property boundary",
            "boundary_coordinate_mm",
        ),
        (
            "distance",
            "Distance from reference point",
            "reference_coordinate_mm",
        ),
    ],
)
def test_single_absolute_reference_never_auto_maps_relative_measure(
    semantic_enabled, name, label, property_name
):
    """One absolute reading is not itself a relative measurement."""
    status, reason, chosen = classify(
        quantity(name, label),
        [candidate(property_name)],
        semantic_enabled=semantic_enabled,
    )

    assert status != "proposed", (
        f"{name}: {property_name} was automatically selected "
        f"(semantic_enabled={semantic_enabled})"
    )
    assert chosen is None
    assert "reference" in reason.lower()
