"""Focused regression checks for the standard-parser port onto develop.
All identifiers and technical examples below are fictional. Also runnable with unittest.
"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from odos.document_model import CellSpan, Element, ElementType as T, SourceInfo, TableCellSource, TableData
from odos.normalization.docling_reader import SourceItem
from odos.normalization.reading_order import BARE_PROVISION, PROVISION_LINE, PageInventory, TextLayerEvidence, _well_formed
from odos.parsing.engine import ParseState, parse_structure
from odos.parsing.profiles.technical_standard import recognizer as R
from odos.parsing.profiles.technical_standard.formula_ocr import _read_line, read_image_formulas
from odos.parsing.profiles.technical_standard.references import find_references


def item(ref, text="", label="text", **kw):
    return SourceItem(ref=ref, label=label, layer="body", orig=text, text=text, **kw)


def grid(rows, page=1):
    return TableData(num_rows=len(rows), num_cols=len(rows[0]), rows=rows,
                     cells=[TableCellSource(row=r, col=c, text=v, page_no=page) for r, row in enumerate(rows) for c,v in enumerate(row)])


class StandardParserPortTests(unittest.TestCase):
    def test_identifiers(self):
        for title, family in [
            ("UNI EN ISO 9900001:2090 (I)", "UNI EN ISO"),
            ("EN 9900001:2090 E", "EN"), ("ISO 9900001:2090", "ISO"),
            ("CEN/TS 9900001:2090", "CEN/TS"), ("CEN/TR 9900001:2090", "CEN/TR"),
            ("CEN Guide 9900001:2090", "CEN Guide"), ("CWA 9900001:2090", "CWA"),
            ("DIN EN ISO 9900001:2090 (D)", "DIN EN ISO"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(R._ident(title)["family"], family)
        self.assertEqual(R._ident("Ref. No. EN 9900001:2090 E")["bare_lang"], "E")
        self.assertIsNone(R._ident("See UNI EN ISO 9900001:2090 for details"))

    def test_uni_citation_is_external_and_internal_reference_still_works(self):
        self.assertFalse(find_references("See Clause 4 of UNI EN ISO 9900001:2090."))
        self.assertTrue(find_references("See Clause 4."))

    def test_split_row_and_cell_provenance(self):
        first = grid([["ID", "Requirement"], ["R3", "The platform shall"]])
        second = grid([["ID", "Requirement"], ["", "remain stable."], ["R4", "Next requirement."]], 2)
        previous = Element(id="doc/t1", type=T.TABLE, region="body", table=first, source_refs=["table1"], pages=[1])
        incoming = item("table2", label="table", table=second, provenance=[{"page_no":2}])
        R._join_segment(previous, incoming, None, "caption_and_marks_continuation")
        self.assertEqual(previous.table.rows, [["ID", "Requirement"], ["R3", "The platform shall remain stable."], ["R4", "Next requirement."]])
        self.assertEqual(previous.table.segments[1].first_row, 1)
        self.assertEqual({c.page_no for c in previous.table.cells if c.row == 1 and c.col == 1}, {1,2})

    def test_ambiguous_or_spanned_rows_are_not_fused(self):
        first = grid([["ID", "Requirement"], ["R3", "The platform shall"]])
        for following, continuation in [("R5", "remain stable."), ("R4", "New sentence.")]:
            second = grid([["ID", "Requirement"], ["", continuation], [following,"Next."]])
            self.assertFalse(R._split_row_at_break(first, second, 1))
        second = grid([["ID", "Requirement"], ["", "remain stable."], ["R4", "Next."]])
        first.spans=[CellSpan(row=1,col=0,row_span=2)]
        self.assertFalse(R._split_row_at_break(first, second, 1))

    def test_unmarked_continuation_does_not_fuse_rows(self):
        previous=Element(id="doc/t1",type=T.TABLE,region="body",table=grid([["ID","Text"],["R3","shall"]]),source_refs=["t1"],pages=[1])
        incoming=item("t2",label="table",table=grid([["ID","Text"],["","remain stable"],["R4","Next."]]),provenance=[{"page_no":2}])
        R._join_segment(previous,incoming,None,"same_edges")
        self.assertEqual(len(previous.table.rows),4)

    def test_repeated_header_can_omit_vertically_spanned_text(self):
        previous=grid([["ID","Values"],["ID","minimum"],["R3","5"]])
        previous.spans=[CellSpan(row=0,col=0,row_span=2)]
        incoming=grid([["ID","Values"],["","minimum"],["R4","6"]])
        self.assertTrue(R._matching_header_row(previous,incoming,1))
        incoming.rows[1][1]="different"
        self.assertFalse(R._matching_header_row(previous,incoming,1))

    def test_evidence_attached_only_for_standard_profile(self):
        for mode, expected in [("technical_standard","F = m + a"),("german_law",None),("eu_legislation",None)]:
            source=item("f1","(1)","formula")
            profile=SimpleNamespace(mode=mode,recognize=lambda *args: "model")
            state=ParseState(Path("none"),profile,items=[source],evidence=SimpleNamespace(image_formulas={"f1":"F = m + a"}))
            parse_structure(state)
            self.assertEqual(source.image_formula_text,expected)

    def test_ocr_formula_is_uncertain_and_keeps_raw_item(self):
        items=[item("header","DIN 9900001:2090","section_header"),item("scope","1 Scope","section_header"),
               item("formula","(1)","formula",image_formula_text="F = m + a")]
        model=R.parse_ts_items(SourceInfo(docling_json_sha256="test",num_pages=1),items,{1:(595,842)})
        formula=next(e for e in model.elements if e.type==T.FORMULA)
        self.assertIn("F = m + a",formula.content_text)
        self.assertIn("formula_ocr_needs_review",formula.uncertainty_reasons)
        self.assertIn("formula_read_from_image",formula.hygiene_flags)
        self.assertEqual(items[-1].orig,"(1)")

    def test_no_tesseract_is_safe(self):
        with patch("shutil.which",return_value=None):
            self.assertEqual(read_image_formulas(Path("missing.pdf"),[]),{})

    def test_ocr_line_accepts_formula_and_rejects_prose(self):
        image=Image.new("L",(200,40),255); ImageDraw.Draw(image).text((5,5),"F = m + a",fill=0)
        def output(text):
            return SimpleNamespace(stdout="\n".join(f"{ch} {i*30} 0 {i*30+10} 20 0" for i,ch in enumerate(text)).encode())
        with patch("subprocess.run",return_value=output("F=m+a")):
            self.assertEqual(_read_line("tesseract",image),"F = m + a")
        with patch("subprocess.run",return_value=output("hello")):
            self.assertEqual(_read_line("tesseract",image),"")

    def test_develop_safeguards_are_kept(self):
        self.assertTrue(R.TOC_RX.match("Inhaltsübersicht"))
        self.assertTrue(PROVISION_LINE.match("§ 26"))
        self.assertTrue(BARE_PROVISION.match("§ 26"))
        self.assertEqual(PageInventory(chars=1,images=0,provision_lines=["§ 26"]).provision_lines,["§ 26"])
        self.assertEqual(_well_formed("\ud835\udc00"),"\U0001d400")
        self.assertEqual(TextLayerEvidence.model_fields["image_formulas"].default_factory(),{})


if __name__ == "__main__":
    unittest.main()
