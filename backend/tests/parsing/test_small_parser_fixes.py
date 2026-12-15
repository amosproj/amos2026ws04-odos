"""Narrow parser regressions; no Docling conversion, database or LLM required."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docling_synthetic import build, item
from test_eu_directive_titles import TITLES, rows
from odos.legal_json.exporter import to_legal_json
from odos.parsing import parse_document
from odos.parsing.profiles.technical_standard.references import find_references

EU = 'odos.parsing.profiles.eu_legislation.recognizer'
REF = 'odos.parsing.profiles.technical_standard.references'
NEVER = re.compile(r'(?!)')


class FictionalReferenceTests(unittest.TestCase):
    def test_external_odos_references_are_not_internal(self):
        for text in (
            'Die Verriegelung muss nach Abschnitt 4 der ODOS-TEST-MESS-002:2026-12 geprüft werden.',
            'ODOS-TEST-MESS-002:2026-12, Abschnitt 4',
            'Clause 4 of ODOS-TEST-MESS-002:2026-12',
            'Abschnitt 5.1.1 der ODOS-TEST-ZUGANG-001:2026-11',
            'Tabelle 1 der ODOS-TEST-PLATTFORM-002:2026-12',
            'Anhang A der ODOS-TEST-ZUGANG-001:2026-11',
            'Abschnitt 4 der ODOS-TEST-MESS-002',
        ):
            with self.subTest(text=text):
                self.assertEqual(find_references(text), [])

    def test_internal_reference_in_same_text_remains(self):
        text = 'Abschnitt 4 der ODOS-TEST-MESS-002:2026-12 gilt; siehe Abschnitt 5.'
        self.assertEqual([f.number for f in find_references(text)], ['5'])

    def test_unrelated_odos_mention_does_not_hide_internal_reference(self):
        text = 'ODOS-TEST-MESS-002:2026-12 beschreibt Messungen. Siehe Abschnitt 4.'
        self.assertEqual([f.number for f in find_references(text)], ['4'])

    def test_existing_real_standard_and_internal_cases_unchanged(self):
        for text in ('Abschnitt 4 der DIN EN ISO 12100:2010', 'DIN EN 60204-1:2006, Abschnitt 4',
                     'Clause 4 of ISO 12100', 'siehe Abschnitt 4', 'siehe 6.2', 'Anhang A', 'Tabelle 1',
                     'nach 2.5 mm', 'abweichend von 5.3', 'siehe Abschnitte 4 bis 6'):
            actual = find_references(text)
            with patch(REF + '._ODOS_BEFORE_RX', NEVER), patch(REF + '._ODOS_AFTER_RX', NEVER):
                previous = find_references(text)
            self.assertEqual(actual, previous, text)


class JoinedAdoptionDateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'docling_raw.json'

    def parse(self, source):
        build(self.path, 3, source)
        return parse_document(self.path, 'eu_legislation')

    def combined(self, text='vom 17. Mai 2006 über fiktive Testgeräte'):
        source = rows(TITLES[1][0], '17. Mai 2006')
        source[1:3] = [item('text', text, 1)]
        return source

    def test_combined_date_subject_provenance_and_source(self):
        model = self.parse(self.combined())
        self.assertEqual(model.metadata.adoption_date, '2006-05-17')
        self.assertEqual(model.metadata.adoption_date_text, 'vom 17. Mai 2006')
        self.assertEqual(model.metadata.subject, 'über fiktive Testgeräte')
        self.assertTrue(any(e.original_text == 'vom 17. Mai 2006 über fiktive Testgeräte' for e in model.elements))
        self.assertEqual(to_legal_json(model).adoptionDate, '2006-05-17')
        for name in ('adoption_date', 'adoption_date_text', 'subject'):
            self.assertIn(name, model.metadata.metadata_provenance)

    def test_newline_between_date_and_subject(self):
        model = self.parse(self.combined('vom 17. Mai 2006\nüber fiktive Testgeräte'))
        self.assertEqual(model.metadata.adoption_date, '2006-05-17')
        self.assertEqual(model.metadata.subject, 'über fiktive Testgeräte')

    def test_body_annexes_and_references_are_unchanged(self):
        actual = self.parse(self.combined())
        with patch(EU + '.JOINED_DATE_RX', NEVER):
            previous = parse_document(self.path, 'eu_legislation')
        for name in ('elements', 'furniture', 'sentences', 'cross_references', 'warnings', 'structure_notes'):
            self.assertEqual(getattr(actual, name), getattr(previous, name), name)

    def test_separate_dates_including_machinery_regulation_unchanged(self):
        cases = [('VERORDNUNG (EU) 2023/1230 DES EUROPÄISCHEN PARLAMENTS UND DES RATES', '14. Juni 2023', False)]
        cases += [(title, day, True) for title, _, day, _ in TITLES]
        for title, day, directive in cases:
            actual = self.parse(rows(title, day, directive))
            with patch(EU + '.JOINED_DATE_RX', NEVER):
                previous = parse_document(self.path, 'eu_legislation')
            self.assertEqual(actual.model_dump(), previous.model_dump())
            self.assertEqual(to_legal_json(actual).model_dump(), to_legal_json(previous).model_dump())

    def test_invalid_or_unrelated_dates_remain_unset(self):
        for text in ('vom 31. Februar 2006 über Testgeräte', 'vom 17. Unbekannt 2006 über Testgeräte',
                     'geändert am 17. Mai 2006 über Testgeräte'):
            model = self.parse(self.combined(text))
            self.assertIsNone(model.metadata.adoption_date)
            self.assertIsNone(model.metadata.subject)

    def test_existing_date_is_never_overwritten(self):
        source = rows(TITLES[1][0], '17. Mai 2006')
        source.insert(3, item('text', 'vom 18. Mai 2006 über andere Testgeräte', 1))
        model = self.parse(source)
        self.assertEqual(model.metadata.adoption_date, '2006-05-17')
        self.assertEqual(model.metadata.subject, 'über fiktive Testgeräte')


if __name__ == '__main__':
    unittest.main()
