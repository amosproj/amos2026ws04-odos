"""DGUV contact-page recovery and precise technical-standard letter references."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docling_synthetic import build, item
from test_dguv_parser import body, cover
from odos.document_model import ElementType as T
from odos.legal_json.artifacts import build_legal_json_artifacts
from odos.legal_json.exporter import to_legal_json
from odos.parsing import parse_document
from odos.parsing.profiles.technical_standard.references import find_references

CONTACT = 'Teststraße 1, 12345 Teststadt Telefon: 000 1234 E-Mail: test@dguv.de Internet: www.dguv.de'


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'docling_raw.json'


class ContactPageTests(SourceTest):
    def source(self, *, dguv=True, text=CONTACT, contact_page=8, extra=None):
        rows = [*(cover() if dguv else [item('section_header', 'Fiktives Gesetz', 1)]), *body()]
        rows += [item('section_header', 'Deutsche Gesetzliche Unfallversicherung e.V. (DGUV)', contact_page)]
        build(self.path, 8, rows)
        raw = json.loads(self.path.read_text())
        picture_ref = '#/pictures/0'
        child_ref = f"#/texts/{len(raw['texts'])}"
        prov = [{'page_no': contact_page, 'bbox': {'l': 57, 'r': 538, 't': 400, 'b': 200, 'coord_origin': 'BOTTOMLEFT'}, 'charspan': [0, len(text)]}]
        raw['pictures'].append({'self_ref': picture_ref, 'label': 'picture', 'content_layer': 'body', 'orig': '',
                                'prov': prov, 'children': [{'$ref': child_ref}]})
        raw['texts'].append({'self_ref': child_ref, 'label': 'code', 'content_layer': 'body', 'orig': text, 'text': text, 'prov': prov})
        raw['body']['children'].append({'$ref': picture_ref})
        if extra:
            ref = f"#/texts/{len(raw['texts'])}"
            raw['texts'].append({'self_ref': ref, 'label': 'text', 'content_layer': 'body', 'orig': extra, 'text': extra, 'prov': prov})
            raw['body']['children'].append({'$ref': ref})
        self.path.write_text(json.dumps(raw, ensure_ascii=False))

    def parse(self):
        return parse_document(self.path, 'german_law')

    def test_confirmed_contact_page_is_detached_and_nested_text_and_picture_kept(self):
        self.source()
        model = self.parse()
        contact = next(e for e in model.elements if e.original_text == CONTACT)
        self.assertEqual((contact.parent_id, contact.region), ('doc', 'conclusions'))
        picture = next(e for e in model.elements if '#/pictures/0' in e.source_refs)
        self.assertEqual((picture.type, picture.region), (T.PICTURE, 'conclusions'))
        self.assertTrue(contact.provenance)
        self.assertEqual(len(model.of_type(T.PARAGRAPH)), 10)
        built = build_legal_json_artifacts(model, self.path, self.path.parent)
        self.assertTrue(built['valid'], built['report'])

    def test_legal_provisions_are_unchanged(self):
        self.source()
        actual = self.parse()
        with patch('odos.parsing.profiles.german_law.dguv.include_contact_text', side_effect=lambda path, items: items):
            previous = self.parse()
        def provisions(model):
            return [e.model_dump(exclude={'children_ids'}) for e in model.elements
                    if e.region == 'body' and not any(p == 8 for p in e.pages)]
        self.assertEqual(provisions(actual), provisions(previous))

    def test_non_dguv_law_never_reads_nested_picture_text(self):
        self.source(dguv=False)
        with patch('odos.parsing.profiles.german_law.dguv.read_docling_json', side_effect=AssertionError('must not reread non-DGUV')):
            actual = self.parse()
        with patch('odos.parsing.profiles.german_law.dguv.include_contact_text', side_effect=lambda path, items: items):
            previous = self.parse()
        self.assertEqual(actual.model_dump(), previous.model_dump())

    def test_uncertain_contact_or_normative_content_is_not_detached(self):
        for text, extra in [('Nur ein Bild ohne Kontaktangaben.', None),
                            (CONTACT, 'Der Betreiber muss die Anlage prüfen.'),
                            (CONTACT, 'Anhang 1 Prüfanforderungen'),
                            (CONTACT + ' Die Anlage muss sicher sein.', None)]:
            with self.subTest(text=text, extra=extra):
                self.source(text=text, extra=extra)
                actual = self.parse()
                with patch('odos.parsing.profiles.german_law.dguv.include_contact_text', side_effect=lambda path, items: items):
                    previous = self.parse()
                self.assertEqual(actual.model_dump(), previous.model_dump())

    def test_contact_on_same_page_as_last_provision_is_not_detached(self):
        self.source(contact_page=6)
        actual = self.parse()
        with patch('odos.parsing.profiles.german_law.dguv.include_contact_text', side_effect=lambda path, items: items):
            previous = self.parse()
        self.assertEqual(actual.model_dump(), previous.model_dump())


class LetterReferenceTests(SourceTest):
    def parse(self, reference='Siehe 6.2 a). Siehe 6.2 b).', letters=('a', 'b'), second=False):
        rows = [item('section_header', 'DIN EN 9900010:2090-01', 1),
                item('section_header', 'Erfundene Modellgeräte', 1),
                item('section_header', '1 Anwendungsbereich', 1),
                item('text', 'Dieses Dokument gilt für erfundene Modellgeräte.', 1),
                item('section_header', '6 Verschlüsse', 2),
                item('section_header', '6.2 Einrichtungen', 2)]
        rows += [item('list_item', f'{letter}) Fiktive Anforderung.', 2) for letter in letters]
        if second:
            rows += [item('section_header', '6.3 Weitere Einrichtungen', 2),
                     item('list_item', 'a) Eine andere fiktive Anforderung.', 2)]
        rows += [item('section_header', '7 Prüfung', 2), item('text', reference, 2)]
        build(self.path, 2, rows)
        return parse_document(self.path, 'technical_standard')

    def test_distinct_letter_targets_and_exact_source_spans(self):
        model = self.parse()
        index = {e.id: e for e in model.elements}
        refs = model.cross_references
        self.assertEqual([x.number for x in refs], ['6.2 a)', '6.2 b)'])
        self.assertNotEqual(refs[0].target_id, refs[1].target_id)
        for ref, letter in zip(refs, ('a)', 'b)')):
            self.assertEqual(ref.status, 'resolved')
            self.assertEqual(index[ref.target_id].marker, letter)
            self.assertEqual(index[ref.target_id].type, T.LIST_ITEM)
            self.assertEqual(ref.text, index[ref.source_element_id].content_text[ref.start:ref.end])
        built = build_legal_json_artifacts(model, self.path, self.path.parent)
        self.assertTrue(built['valid'], built['report'])
        self.assertIn('6.2 a)', to_legal_json(model).model_dump_json())

    def test_missing_letter_does_not_fall_back_to_whole_clause(self):
        model = self.parse('Siehe 6.2 c).')
        ref = model.cross_references[0]
        self.assertEqual((ref.number, ref.status, ref.target_id), ('6.2 c)', 'unresolved', None))

    def test_duplicate_letter_stays_ambiguous(self):
        model = self.parse('Siehe 6.2 a).', letters=('a', 'a'))
        ref = model.cross_references[0]
        self.assertEqual(ref.status, 'ambiguous')
        self.assertIsNone(ref.target_id)
        self.assertEqual(len(ref.candidate_ids), 2)

    def test_same_letter_in_other_clause_is_not_a_candidate(self):
        model = self.parse('Siehe 6.2 a).', second=True)
        ref = model.cross_references[0]
        self.assertEqual(ref.status, 'resolved')
        self.assertIn('c-6_2', ref.target_id)

    def test_unqualified_reference_still_targets_clause(self):
        model = self.parse('Siehe Abschnitt 6.2.')
        ref = model.cross_references[0]
        self.assertEqual((ref.number, ref.target_type, ref.status), ('6.2', 'clause', 'resolved'))

    def test_external_qualified_reference_is_not_linked_locally(self):
        for text in ('nach 6.2 a) der ODOS-TEST-MESS-002:2026-12',
                     'Abschnitt 6.2 b) der DIN EN 9900011:2090-01',
                     'Clause 6.2 a) of ISO 9900011'):
            self.assertEqual(find_references(text), [], text)


if __name__ == '__main__':
    unittest.main()
