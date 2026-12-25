from pathlib import Path

import pytest
from rdflib import Graph, Literal, RDF, URIRef

from odos.validation.twin_mapping import generate
from odos.validation.twin_mapping.profile import (
    TwinProfile,
    infer_schema,
)


ROOT = Path(__file__).resolve().parents[4]
FIXTURES = ROOT / "dev-fixtures/digital-twins/PED-DT"
PED = "https://example.org/odos/ped-test#"

EXPECTED = {
    "hersteller.retention": (
        "Manufacturer",
        "technicalFileAndDeclarationRetentionYears",
    ),
    "einfuehrer.retention": (
        "Importer",
        "declarationCopyRetentionYears",
    ),
}


def local(uri):
    return str(uri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def load_objects(filename):
    graph = Graph()
    graph.parse(str(FIXTURES / filename), format="turtle")

    subjects = {
        subject: local(cls)
        for subject, cls in graph.subject_objects(RDF.type)
        if str(cls).startswith(PED)
    }

    ids = {
        subject: f"{cls}/{local(subject)}"
        for subject, cls in subjects.items()
    }

    objects = []

    for subject, cls in subjects.items():
        obj = {"@id": ids[subject], "@type": cls}

        for predicate, value in graph.predicate_objects(subject):
            if predicate == RDF.type:
                continue

            key = local(predicate)

            if isinstance(value, URIRef):
                converted = ids.get(value, str(value))
            elif isinstance(value, Literal):
                converted = value.toPython()
            else:
                converted = str(value)

            if key not in obj:
                obj[key] = converted
            elif isinstance(obj[key], list):
                obj[key].append(converted)
            else:
                obj[key] = [obj[key], converted]

        objects.append(obj)

    return objects


RULESET = {
    "schemaVersion": "3.0",
    "document": {"id": "ped-retention-regression"},
    "entities": {
        "hersteller": {"label": "Hersteller"},
        "einfuehrer": {"label": "Einf\u00fchrer"},
    },
    "facts": {
        "hersteller.retention": {
            "label": (
                "Aufbewahrungsdauer technischer Unterlagen "
                "und EU-Konformit\u00e4tserkl\u00e4rung in Jahren"
            ),
            "type": "quantity",
            "unit": "year",
        },
        "einfuehrer.retention": {
            "label": (
                "Aufbewahrungsdauer der "
                "EU-Konformit\u00e4tserkl\u00e4rung in Jahren"
            ),
            "type": "quantity",
            "unit": "year",
        },
    },
    "rules": [
        {
            "id": f"ped-retention-{entity}",
            "type": "requirement",
            "modality": "must",
            "subject": entity,
            "text": "Retention period of at least ten years.",
            "require": {
                "op": ">=",
                "args": [
                    {"fact": f"{entity}.retention"},
                    10,
                ],
            },
        }
        for entity in ("hersteller", "einfuehrer")
    ],
}


@pytest.mark.parametrize(
    "filename",
    [
        "PED-Huldra-10-rules-all-pass.ttl",
        "PED-Huldra-10-rules-half-fail.ttl",
    ],
)
def test_ped_year_retention_mapping_candidates(filename):
    objects = load_objects(filename)
    profile = TwinProfile(objects, infer_schema(objects))

    for cls, prop in EXPECTED.values():
        info = profile.props(cls)[prop]

        assert info.unit == "year"
        assert info.unit_source == "name"

    _, proposal = generate(
        RULESET,
        objects,
        entity_classes={
            "hersteller": ["Manufacturer"],
            "einfuehrer": ["Importer"],
        },
        created="2026-12-26",
    )

    for fact_id, (cls, prop) in EXPECTED.items():
        result = proposal["facts"][fact_id]

        candidates = (
            result.get("candidates", [])
            + result.get("moreCandidates", [])
        )

        expected_value = {
            "path": [prop],
            "unit": "year",
        }

        # The correct direct property must be available
        # without manually supplied unit documentation.
        assert any(
            candidate.get("value") == expected_value
            for candidate in candidates
        ), (filename, fact_id, result)

        # A proposed mapping must never point to a different
        # property just because it has the same numeric unit.
        if result["status"] == "proposed":
            chosen = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.get("id") == result.get("chosen")
                ),
                None,
            )
            assert chosen is not None
            assert chosen["value"] == expected_value
