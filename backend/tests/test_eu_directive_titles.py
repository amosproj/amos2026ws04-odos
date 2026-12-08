"""Older directive titles: a metadata-only extension, without changing EU body parsing.

Runs without Docling, a database or AWS. Synthetic body requirements are fictional.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docling_synthetic import build, item

from odos.artifact_names import LEGAL_JSON, LLM_INPUT_V1, LLM_INPUT_V2
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.legal_json.exporter import to_legal_json
from odos.parsing import parse_document

MODULE = "odos.parsing.profiles.eu_legislation.recognizer"
NEVER_MATCH = re.compile(r"(?!)")
TITLES = [
    ("RICHTLINIE 2014/30/EU DES EUROPÄISCHEN PARLAMENTS UND DES RATES", "2014/30", "26. Februar 2014", "2014-02-26"),
    ("RICHTLINIE 2006/42/EG DES EUROPÄISCHEN PARLAMENTS UND DES RATES", "2006/42", "17. Mai 2006", "2006-05-17"),
    ("RICHTLINIE 2014/68/EU des Europäischen Parlaments und des Rates", "2014/68", "15. Mai 2014", "2014-05-15"),
]


def rows(title, day="26. Februar 2014", directive=True):
    kind = "RICHTLINIE" if directive else "VERORDNUNG"
    return [
        item("section_header", title, 1),
        item("text", "vom " + day, 1),
        item("text", "über fiktive Testgeräte", 1),
        item("text", "DAS EUROPÄISCHE PARLAMENT UND DER RAT DER EUROPÄISCHEN UNION —", 1),
        item("text", "in Erwägung nachstehender Gründe:", 1),
        item("text", "(1) Fiktive Testgeräte sollen sicher sein.", 1),
        item("text", f"HABEN FOLGENDE {kind} ERLASSEN:", 1),
        item("section_header", "KAPITEL 1", 2),
        item("section_header", "ALLGEMEINES", 2),
        item("section_header", "Artikel 1", 2),
        item("section_header", "Gegenstand", 2),
        item("text", "(1) Diese Vorschriften gelten für fiktive Testgeräte.", 2),
        item("text", "(2) Es gelten die folgenden Bedingungen:", 2),
        item("list_item", "a) Die Öffnung muss mindestens 7 mm breit sein.", 2),
        item("list_item", "b) Eine Abdeckung muss vorhanden sein.", 2),
        item("section_header", "Artikel 2", 2),
        item("section_header", "Verweisung", 2),
        item("text", "(1) Die Prüfbedingungen nach Anhang I gelten zusätzlich.", 2),
        item("text", "Geschehen zu Brüssel am 26. Februar 2014.", 2),
        item("section_header", "ANHANG I", 3),
        item("section_header", "PRÜFBEDINGUNGEN", 3),
        item("section_header", "1. Allgemeines", 3),
        item("text", "Die Prüfung erfolgt vor der ersten Nutzung.", 3),
    ]


class DirectiveTitleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "docling_raw.json"

    def parse(self, title, day="26. Februar 2014", directive=True):
        build(self.path, 3, rows(title, day, directive))
        return parse_document(self.path, "eu_legislation")

    def test_all_three_uploaded_directive_title_formats_are_recognized(self):
        for title, number, day, iso in TITLES:
            with self.subTest(number=number):
                model = self.parse(title, day)
                self.assertEqual(model.metadata.title, title)
                self.assertEqual(model.metadata.document_type, "RICHTLINIE")
                self.assertEqual(model.metadata.document_number, number)
                self.assertEqual(model.metadata.adoption_date, iso)
                self.assertEqual(model.metadata.issuing_bodies, title.split("/" + ("EG" if "2006/42" in title else "EU") + " ", 1)[1])
                self.assertEqual(len(model.of_type(T.DOC_TITLE)), 1)
                self.assertIn("title", model.metadata.metadata_provenance)
                doc = to_legal_json(model)
                self.assertEqual(doc.documentType, "eu_directive")
                self.assertEqual(doc.identifiers.documentNumber, number)
                self.assertEqual(doc.adoptionDate, iso)

    def test_existing_parenthesized_regulation_format_is_exactly_unchanged(self):
        title = "VERORDNUNG (EU) 2023/1230 DES EUROPÄISCHEN PARLAMENTS UND DES RATES"
        actual = self.parse(title, "14. Juni 2023", directive=False)
        with patch(MODULE + ".DIRECTIVE_TITLE_RX", NEVER_MATCH):
            previous = parse_document(self.path, "eu_legislation")
        self.assertEqual(actual.model_dump(), previous.model_dump())
        self.assertEqual(to_legal_json(actual).model_dump(), to_legal_json(previous).model_dump())
        self.assertEqual(actual.metadata.document_number, "2023/1230")
        self.assertEqual(actual.metadata.adoption_date, "2023-06-14")

    def test_other_previously_supported_title_formats_remain_identical(self):
        for title in (
            "VERORDNUNG (EG) Nr. 765/2008 DES EUROPÄISCHEN PARLAMENTS UND DES RATES",
            "RICHTLINIE (EU) 2020/1234 DES EUROPÄISCHEN PARLAMENTS UND DES RATES",
            "BESCHLUSS (EU) 2020/1234 DES RATES",
            "DELEGIERTE VERORDNUNG (EU) 2020/1234 DER KOMMISSION",
        ):
            with self.subTest(title=title):
                actual = self.parse(title)
                with patch(MODULE + ".DIRECTIVE_TITLE_RX", NEVER_MATCH):
                    previous = parse_document(self.path, "eu_legislation")
                self.assertEqual(actual.model_dump(), previous.model_dump())
                self.assertEqual(to_legal_json(actual).model_dump(), to_legal_json(previous).model_dump())

    def test_directive_body_annexes_sentences_and_warnings_are_unchanged(self):
        for title, _, day, _ in TITLES:
            with self.subTest(title=title):
                actual = self.parse(title, day)
                with patch(MODULE + ".DIRECTIVE_TITLE_RX", NEVER_MATCH):
                    previous = parse_document(self.path, "eu_legislation")
                self.assertEqual([e.model_dump() for e in actual.elements if e.region not in {"front", "document"}],
                                 [e.model_dump() for e in previous.elements if e.region not in {"front", "document"}])
                for name in ("sentences", "cross_references", "warnings", "furniture"):
                    self.assertEqual(getattr(actual, name), getattr(previous, name))
                self.assertEqual([e.number for e in actual.of_type(T.ARTICLE)], ["1", "2"])
                self.assertEqual([e.number for e in actual.of_type(T.ANNEX)], ["I"])

    def test_a_body_reference_does_not_replace_the_document_title(self):
        title = "VERORDNUNG (EU) 2023/1230 DES EUROPÄISCHEN PARLAMENTS UND DES RATES"
        source = rows(title, directive=False)
        source.insert(11, item("text", TITLES[0][0], 2))
        build(self.path, 3, source)
        model = parse_document(self.path, "eu_legislation")
        self.assertEqual(model.metadata.title, title)
        self.assertEqual(model.metadata.document_number, "2023/1230")
        self.assertEqual(len(model.of_type(T.DOC_TITLE)), 1)

    def test_mentions_and_incomplete_titles_do_not_activate_the_new_pattern(self):
        for title in ("Siehe RICHTLINIE 2014/30/EU DES RATES",
                      "RICHTLINIE 2014/30/EU",
                      "RICHTLINIE 2014/30/EU gilt für Testgeräte.",
                      "RICHTLINIE 2014/30/XX DES RATES"):
            with self.subTest(title=title):
                actual = self.parse(title)
                with patch(MODULE + ".DIRECTIVE_TITLE_RX", NEVER_MATCH):
                    previous = parse_document(self.path, "eu_legislation")
                self.assertEqual(actual.model_dump(), previous.model_dump())

    def test_legal_json_and_llm_artifacts_are_valid(self):
        for title, number, day, _ in TITLES:
            with self.subTest(number=number):
                model = self.parse(title, day)
                built = build_legal_json_artifacts(model, self.path, self.path.parent)
                self.assertTrue(built["valid"], built["report"])
                for name in (LEGAL_JSON, LLM_INPUT_V1, LLM_INPUT_V2):
                    value = json.loads((self.path.parent / name).read_text(encoding="utf-8"))
                    self.assertEqual(value["documentType"], "eu_directive")
                    self.assertEqual(value["identifiers"]["documentNumber"], number)
                    self.assertEqual([n["number"] for n in value["structure"] if n["type"] == "annex"], ["I"])


if __name__ == "__main__":
    unittest.main()
