"""DGUV additions, on invented text; no PDF, AWS or database required.

Can also run independently: python -m unittest discover -s tests -p test_dguv_parser.py -v
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docling_synthetic import build, item

from odos.artifact_names import LEGAL_JSON, LLM_INPUT_V1, LLM_INPUT_V2
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.legal_json.exporter import to_legal_json
from odos.legal_json.verify import verify_export
from odos.parsing import parse_document
from odos.parsing.accounting import content_accounting
from odos.normalization.docling_reader import read_docling_json


MODULE = "odos.parsing.profiles.german_law.dguv"


def cover(toc=True):
    out = [item("section_header", "DGUV Vorschrift 999", 1),
           item("text", "Unfallverhütungsvorschrift", 1),
           item("text", "Fiktive Prüfstände und Betriebsmittel", 1),
           item("text", "vom 2. April 1980", 1),
           item("text", "in der Fassung vom 3. Januar 1998", 1)]
    if toc:
        out += [item("section_header", "Inhaltsverzeichnis", 2),
                *[item("text", f"§ {n} Testabschnitt {n}", 2) for n in range(1, 11)]]
    return out


def body():
    out = []
    for n in range(1, 11):
        page = 3 + (n - 1) // 3
        out += [item("section_header", f"§ {n} Testabschnitt {n}", page),
                item("text", "(1) Fiktive Prüfstände müssen geprüft werden.", page)]
        if n == 8:
            out += [item("text", "(2) Von den Forderungen der §§ 6 und 7 darf abgewichen werden, wenn", page),
                    item("text", "1. die Versorgung abgeschaltet ist oder", page),
                    item("text", "2. die Gefahr ausgeschlossen ist und weitere Maßnahmen getroffen werden.", page)]
    return out


def imprint():
    return [item("text", "Deutsche Gesetzliche", 8),
            item("text", "Unfallversicherung e.V. (DGUV)", 8),
            item("text", "Teststraße 123, 12345 Teststadt", 8),
            item("text", "Telefon: 000 1234", 8),
            item("text", "Internet: www.dguv.de", 8)]


class DguvParserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "docling_raw.json"

    def parse(self, rows):
        build(self.path, 8, rows)
        return parse_document(self.path, "german_law")

    def test_cover_metadata_uses_printed_edition(self):
        model = self.parse([*cover(), *body(), *imprint()])
        self.assertEqual(model.metadata.title, "DGUV Vorschrift 999 – Fiktive Prüfstände und Betriebsmittel")
        self.assertEqual(model.metadata.short_title, "DGUV Vorschrift 999")
        self.assertEqual(model.metadata.document_number, "999")
        self.assertEqual(model.metadata.document_type, "Unfallverhütungsvorschrift")
        self.assertEqual(model.metadata.ausfertigungsdatum, "02.04.1980")
        self.assertEqual(model.metadata.version_year_month, "1998-01")
        doc = to_legal_json(model)
        self.assertEqual(doc.enactmentDate, "1980-04-02")
        self.assertEqual(doc.version.date, "1998-01")

    def test_sections_lists_and_source_items_are_preserved(self):
        model = self.parse([*cover(), *body(), *imprint()])
        self.assertEqual([x.number for x in model.of_type(T.PARAGRAPH)], [str(n) for n in range(1, 11)])
        self.assertEqual(len(model.of_type(T.ABSATZ)), 11)
        numbers = model.of_type(T.NUMMER)
        self.assertEqual([x.number for x in numbers], ["1", "2"])
        self.assertTrue(numbers[0].content_text.endswith("oder"))
        self.assertIn("und weitere", numbers[1].content_text)
        _, items = read_docling_json(self.path)
        acc = content_accounting(model, items)
        self.assertEqual(acc["missing"], [])
        self.assertEqual(acc["duplicated"], [])
        self.assertEqual(acc["text_mismatches"], [])
        self.assertTrue(verify_export(model, to_legal_json(model))["identical_to_model"])

    def test_legal_json_and_both_llm_inputs_remain_valid_and_keep_all_sections(self):
        model = self.parse([*cover(), *body(), *imprint()])
        built = build_legal_json_artifacts(model, self.path, self.path.parent)
        self.assertTrue(built["valid"], built["report"])
        for name in (LEGAL_JSON, LLM_INPUT_V1, LLM_INPUT_V2):
            value = json.loads((self.path.parent / name).read_text(encoding="utf-8"))
            sections = [n for n in value["structure"] if n["type"] == "section"]
            self.assertEqual([n["number"] for n in sections], [str(n) for n in range(1, 11)])

    def test_contact_page_is_not_part_of_the_last_section(self):
        model = self.parse([*cover(), *body(), *imprint()])
        contacts = [e for e in model.elements if "dguv_publisher_contact_block" in e.hygiene_flags]
        self.assertEqual(len(contacts), 5)
        for el in contacts:
            self.assertEqual(el.parent_id, model.root_id)
            self.assertEqual(el.region, "conclusions")
            self.assertTrue(el.source_refs and el.provenance)
        self.assertFalse(any("Teststraße" in e.original_text for e in model.elements if e.id.startswith("doc/par-10/")))

    def test_missing_toc_does_not_make_cover_part_of_section_one(self):
        model = self.parse([*cover(toc=False), *body()])
        self.assertEqual(model.metadata.short_title, "DGUV Vorschrift 999")
        self.assertEqual(len(model.of_type(T.FRONT_MATTER)), 5)
        self.assertEqual(len(model.of_type(T.PARAGRAPH)), 10)

    def test_body_mention_alone_does_not_activate_the_extension(self):
        rows = [item("section_header", "Testgesetz", 1),
                item("section_header", "Inhaltsverzeichnis", 1),
                item("text", "§ 1 Regeln", 1),
                item("section_header", "§ 1 Regeln", 1),
                item("text", "(1) DGUV Vorschrift 3 ist eine Unfallverhütungsvorschrift.", 1), *imprint()]
        with patch(MODULE + ".finish_metadata", side_effect=AssertionError("DGUV-only metadata called")), \
             patch(MODULE + ".publisher_start", side_effect=AssertionError("DGUV-only imprint called")):
            actual = self.parse(rows).model_dump()
        with patch(MODULE + ".is_dguv", return_value=False):
            expected = parse_document(self.path, "german_law").model_dump()
        self.assertEqual(actual, expected)

    def test_non_dguv_german_law_output_is_identical_with_extension_disabled(self):
        rows = [item("section_header", "Fiktive Musterbauordnung", 1),
                item("section_header", "FASSUNG NOVEMBER 2002", 1),
                item("section_header", "Inhaltsübersicht", 1),
                item("text", "§ 1 Anwendungsbereich", 1),
                item("section_header", "Erster Teil Allgemeines", 3),
                item("section_header", "§ 1 Anwendungsbereich", 3),
                item("text", "(1) Diese Ordnung gilt für Testgebäude.", 3),
                item("text", "(2) Es gelten die folgenden Anforderungen:", 3),
                item("text", "1. Testgebäude müssen sicher sein.", 3)]
        actual = self.parse(rows)
        with patch(MODULE + ".is_dguv", return_value=False):
            expected = parse_document(self.path, "german_law")
        self.assertEqual(actual.model_dump(), expected.model_dump())
        self.assertEqual(to_legal_json(actual).model_dump(), to_legal_json(expected).model_dump())

    def test_a_cover_with_only_one_dguv_signal_is_unchanged(self):
        for title in ("DGUV Vorschrift 999", "Unfallverhütungsvorschrift"):
            with self.subTest(title=title):
                rows = [item("section_header", title, 1), *body(), *imprint()]
                actual = self.parse(rows).model_dump()
                with patch(MODULE + ".is_dguv", return_value=False):
                    expected = parse_document(self.path, "german_law").model_dump()
                self.assertEqual(actual, expected)

    def test_uncertain_imprint_stays_in_original_structure(self):
        for extra in (item("text", "(1) Prüfstände müssen geprüft werden.", 8),
                      item("section_header", "Anlage Prüfbedingungen", 8),
                      item("text", "Der Betreiber hat Prüfungen zu dokumentieren.", 8)):
            with self.subTest(extra=extra["text"]):
                model = self.parse([*cover(), *body(), *imprint(), extra])
                self.assertFalse(any("dguv_publisher_contact_block" in e.hygiene_flags for e in model.elements))
                self.assertTrue(any("Teststraße" in e.original_text for e in model.elements))

    def test_contacts_on_the_last_legal_page_are_not_detached(self):
        model = self.parse([*cover(), *body(), *[{**it, "page": 6} for it in imprint()]])
        self.assertFalse(any("dguv_publisher_contact_block" in e.hygiene_flags for e in model.elements))

    def test_an_invalid_edition_date_is_not_invented(self):
        rows = [{**it, "text": it["text"].replace("3. Januar 1998", "32. Januar 1998")} for it in cover()]
        model = self.parse([*rows, *body()])
        self.assertIsNone(model.metadata.version_year_month)


if __name__ == "__main__":
    unittest.main()
