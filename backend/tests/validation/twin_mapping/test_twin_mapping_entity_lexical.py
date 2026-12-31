
import pytest

from odos.validation.twin_mapping.generate import generate


@pytest.mark.parametrize("include_distractors", [False, True])
@pytest.mark.parametrize(
    "entity,label,twin_class,expected_match",
    [
        (
            "garage_nebenanlage",
            "Garage oder Geb\u00e4ude ohne Aufenthaltsr\u00e4ume und Feuerst\u00e4tten",
            "Feuerwehrplan",
            False,
        ),
        (
            "stuetzmauer_einfriedung",
            "St\u00fctzmauer oder geschlossene Einfriedung",
            "Geschoss",
            False,
        ),
        (
            "solaranlage_gebaeudeunabhaengig",
            "Geb\u00e4udeunabh\u00e4ngige Solaranlage",
            "Gebaeudeteil",
            False,
        ),
        (
            "gebaeude",
            "Geb\u00e4ude",
            "Gebaeude",
            True,
        ),
        (
            "grundstueck",
            "grundstueck",
            "Grundschule",
            False,
        ),
        (
            "untertunnelung",
            "Untertunnelung",
            "AusgangAusUnterrichtsraum",
            False,
        ),

    ],
)
def test_entity_mapping_does_not_trust_misleading_stems(
    entity, label, twin_class, expected_match, include_distractors
):
    fact_name = f"{entity}.flag"

    rules = {
        "schemaVersion": "3.0",
        "document": {"id": "test"},
        "entities": {entity: {"label": label}},
        "facts": {
            fact_name: {
                "label": "flag",
                "type": "boolean",
            }
        },
        "rules": [
            {
                "id": "r1",
                "type": "requirement",
                "modality": "must",
                "subject": entity,
                "src": ["test"],
                "require": {
                    "op": "==",
                    "args": [{"fact": fact_name}, True],
                },
            }
        ],
    }

    classes = (
        [
            "Feuerwehrplan",
            "Geschoss",
            "Gebaeudeteil",
            "Gebaeude",
            "Freiflaeche",
            "Grundschule",
            "AusgangAusUnterrichtsraum",
        ]
        if include_distractors
        else [twin_class]
    )

    twin = [
        {
            "@type": cls,
            "@id": f"{cls}/one",
            "identifier": "one",
        }
        for cls in classes
    ]

    _, proposal = generate(rules, twin, None)

    selected = proposal["entities"][entity]["classes"]

    if expected_match:
        assert selected == [twin_class]
    else:
        assert selected == [], (
            f"Unrelated class was proposed: {entity} -> {selected}"
        )
