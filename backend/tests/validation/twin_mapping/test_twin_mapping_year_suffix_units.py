import pytest

from odos.validation.twin_mapping.text import unit_from_name
from odos.validation.twin_mapping.profile import TwinProfile, infer_schema


@pytest.mark.parametrize(
    "name",
    [
        "technicalFileAndDeclarationRetentionYears",
        "declarationCopyRetentionYears",
        "serviceYears",
        "retention_years",
    ],
)
def test_explicit_plural_year_suffix(name):
    assert unit_from_name(name) == "year"


@pytest.mark.parametrize(
    "name",
    [
        "manufactureYear",
        "modelYear",
        "yearlyBudget",
        "YearsSinceProduction",
    ],
)
def test_non_duration_year_names_are_not_inferred(name):
    assert unit_from_name(name) is None


def test_inferred_ped_retention_unit_has_name_provenance():
    objects = [
        {
            "@id": "Manufacturer/m",
            "@type": "Manufacturer",
            "technicalFileAndDeclarationRetentionYears": 10,
        },
        {
            "@id": "Importer/i",
            "@type": "Importer",
            "declarationCopyRetentionYears": 10,
        },
    ]

    profile = TwinProfile(objects, infer_schema(objects))

    for cls, prop in [
        ("Manufacturer", "technicalFileAndDeclarationRetentionYears"),
        ("Importer", "declarationCopyRetentionYears"),
    ]:
        info = profile.props(cls)[prop]
        assert info.unit == "year"
        assert info.unit_source == "name"
