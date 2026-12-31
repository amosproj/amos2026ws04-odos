"""Model-independent tests for globally compatible entity assignments."""

from types import SimpleNamespace

from odos.validation.twin_mapping.generate import Generator, Settings


def make_generator(options, *, overrides=None):
    """Use real assignment logic with controlled candidate scores."""

    generator = object.__new__(Generator)

    generator.settings = Settings()
    generator.overrides = overrides or {}
    generator.anchors = None
    generator.shared_classes = set()

    classes = {
        class_name
        for candidates in options.values()
        for class_name, _ in candidates
    }

    generator.profile = SimpleNamespace(
        schema=SimpleNamespace(
            classes={name: {} for name in classes}
        ),
        concrete_classes=lambda: set(classes),
        by_type={},
    )

    generator.demand = SimpleNamespace(
        entities={
            name: SimpleNamespace(subtypes=set())
            for name in options
        }
    )

    generator.related = lambda left, right: False

    def entity_candidates(assigned=None):
        return {
            entity: [
                {
                    "classes": [class_name],
                    "via": class_name,
                    "score": score,
                    "features": {
                        "lexical": score,
                    },
                }
                for class_name, score in candidates
            ]
            for entity, candidates in options.items()
        }

    generator.entity_candidates = entity_candidates

    return generator


def test_global_assignment_avoids_greedy_class_capture():
    """Choose compatible alternatives when their combined
    evidence is clearly stronger than the greedy assignment.
    """

    generator = make_generator(
        {
            "asset": [
                ("X", 0.93),
                ("Y", 0.82),
            ],
            "device": [
                ("X", 0.91),
                ("Z", 0.52),
            ],
        }
    )

    assigned, info = generator.assign()

    assert assigned["asset"] == ["Y"]
    assert assigned["device"] == ["X"]

    assert info["asset"]["status"] == "proposed"
    assert info["device"]["status"] == "proposed"


def test_reviewer_override_is_never_reassigned():
    """A global optimizer must not replace a reviewed class."""

    generator = make_generator(
        {
            "asset": [
                ("X", 0.93),
                ("Y", 0.82),
            ],
            "device": [
                ("X", 0.91),
                ("Z", 0.52),
            ],
        },
        overrides={"asset": ["X"]},
    )

    assigned, info = generator.assign()

    assert assigned["asset"] == ["X"]
    assert assigned["device"] == ["Z"]
    assert info["asset"]["reviewed"] is True


def test_unrelated_entities_cannot_claim_same_class():
    """Class uniqueness remains a hard assignment constraint."""

    generator = make_generator(
        {
            "asset": [("X", 0.93)],
            "device": [("X", 0.91)],
        }
    )

    assigned, info = generator.assign()

    owners = [
        entity
        for entity, classes in assigned.items()
        if "X" in classes
    ]

    assert len(owners) == 1

    unassigned = (
        {"asset", "device"} - set(assigned)
    )

    assert len(unassigned) == 1

    for entity in unassigned:
        assert info[entity]["status"] != "proposed"


def test_global_assignment_resolves_three_entity_cycle():
    """Global reasoning must handle a cycle that cannot be
    resolved by a single pairwise swap.

    Greedy:
        asset  -> X (0.96)
        device -> Y (0.95)
        sensor -> Z (0.50)
        total  = 2.41

    Globally compatible:
        asset  -> Y (0.84)
        device -> Z (0.91)
        sensor -> X (0.94)
        total  = 2.69
    """

    generator = make_generator(
        {
            "asset": [
                ("X", 0.96),
                ("Y", 0.84),
            ],
            "device": [
                ("Y", 0.95),
                ("Z", 0.91),
            ],
            "sensor": [
                ("X", 0.94),
                ("Z", 0.50),
            ],
        }
    )

    assigned, info = generator.assign()

    assert assigned["asset"] == ["Y"]
    assert assigned["device"] == ["Z"]
    assert assigned["sensor"] == ["X"]

    for entity in ("asset", "device", "sensor"):
        assert info[entity]["status"] == "proposed"

    assert len({
        tuple(assigned[entity])
        for entity in ("asset", "device", "sensor")
    }) == 3


def test_near_equal_global_solutions_require_review():
    """When two globally compatible assignments are almost
    equally supported, do not automatically approve either
    side of the unresolved class exchange.

    Solution 1: asset -> X, device -> Y = 1.80
    Solution 2: asset -> Y, device -> X = 1.78

    Difference 0.02 is below entity_margin = 0.06.
    """

    generator = make_generator(
        {
            "asset": [
                ("X", 0.91),
                ("Y", 0.88),
            ],
            "device": [
                ("X", 0.90),
                ("Y", 0.89),
            ],
        }
    )

    assigned, info = generator.assign()

    assert info["asset"]["status"] in (
        "ambiguous",
        "unresolved",
    )

    assert info["device"]["status"] in (
        "ambiguous",
        "unresolved",
    )

    # Globally ambiguous choices must not occupy classes or support later assignments.
    assert "asset" not in assigned
    assert "device" not in assigned

    # Any tentative class choices must remain compatible.
    claimed = {}

    for entity, classes in assigned.items():
        for cls in classes:
            assert cls not in claimed, (
                f"{cls} assigned to both {claimed[cls]} and {entity}"
            )
            claimed[cls] = entity


def test_global_planner_defers_multiclass_candidates():
    """A multi-class proposal must use existing hierarchy-aware logic."""

    generator = make_generator(
        {
            "asset": [
                ("X", 0.93),
                ("Y", 0.82),
            ],
            "device": [
                ("X", 0.91),
                ("Z", 0.52),
            ],
        }
    )

    original_candidates = generator.entity_candidates

    def multiclass_candidates(assigned=None):
        options = original_candidates(assigned)
        options["asset"][0]["classes"] = ["X", "Y"]
        return options

    generator.entity_candidates = multiclass_candidates

    assigned = {}
    info = {}
    taken = {}

    held = generator._plan_global_entities(
        assigned, info, taken
    )

    assert held == set()
    assert assigned == {}
    assert info == {}
    assert taken == {}


def test_global_planner_defers_relationship_dependent_entities():
    """Relationship evidence must be evaluated by iterative rounds."""

    generator = make_generator(
        {
            "asset": [
                ("X", 0.93),
                ("Y", 0.82),
            ],
            "device": [
                ("X", 0.91),
                ("Z", 0.52),
            ],
        }
    )

    from types import SimpleNamespace

    generator.demand.facts = {
        "asset.device": SimpleNamespace(
            type="relation",
            entity="asset",
            items="device",
        )
    }

    assigned = {}
    info = {}
    taken = {}

    held = generator._plan_global_entities(
        assigned, info, taken
    )

    assert held == set()
    assert assigned == {}
    assert info == {}
    assert taken == {}


def test_global_planner_defers_oversized_components():
    """More than four mutually competing entities must not
    trigger unbounded global assignment search.
    """

    options = {
        f"entity_{index}": [
            ("Shared", 0.90 - index * 0.01),
            (f"Alternative_{index}", 0.70),
        ]
        for index in range(5)
    }

    generator = make_generator(options)

    assigned = {}
    info = {}
    taken = {}

    held = generator._plan_global_entities(
        assigned, info, taken
    )

    assert held == set()
    assert assigned == {}
    assert info == {}
    assert taken == {}
