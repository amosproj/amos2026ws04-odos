"""Source-verified reading-order repair for overlapping Docling layout boxes.

When two body boxes overlap (``hygiene.detect_layout_overlaps``), Docling may have cut lines out of one
text region into another item. Example, Regulation (EU) 2023/1230, Art. 47: the last lines of paragraphs
(1), (2) and (3) ("Bedingungen übertragen.", "Zeitraums.", "berührt.") form one stray item placed after (3).

The repair uses the PDF's own text layer (pypdfium2) as evidence, stored next to the Docling JSON in
``pdf_text_lines.json`` (with the SHA-256 of the PDF and of the Docling JSON it belongs to). It is applied
only if all of the following hold, otherwise nothing changes and the items stay flagged:

1. every text-layer line in the region belongs to exactly one involved item, and every character of every
   involved item is matched by those lines (text compared without whitespace and soft hyphens);
2. exactly one item (the stray item) has non-contiguous lines;
3. each run of stray lines follows directly after the *last* line of one other item and is followed by the
   first line of the next item (or ends the region) -- i.e. it is that item's continuation; a stray line in
   the middle of another item is never repaired;
4. the items receiving text are not split further by the hygiene segmentation.

A repaired item is the receiving item's verbatim ``orig`` + " " + the verbatim slice of the stray item, with
both character ranges kept as ``parts``; the stray item disappears as a separate item (its text is fully
covered by those slices). The elements stay uncertain (``reading_order_uncertain:...``) for human review.

``interleaved_pieces`` handles the groups this leaves alone because the lines of several items interleave (Phase 3
audit: a § heading, its first numbered definition and the next § were spread over two boxes). It applies only if
every text-layer line of the region belongs to exactly one involved item (compared as above, quotation marks
ignored: Docling prints typographic quotes as ASCII and the text layer may set a raised closing quote apart; hyphens
ignored: the text layer marks a printed line-end hyphen only as a division point) and
the region is a single column (no two lines overlap vertically). Each item is then cut where its lines change
owner, around a line set in the size of the page's Docling section headers (that line becomes a header), and
before a line that starts with an enumeration marker after a sentence end; the pieces tile the items exactly
and are put in text-layer order. A piece whose first line is the next line of the piece before it (that line runs to
the right edge of the text, the new one starts at its indent at the usual line spacing) is flagged
(``WRAPPED_LINE_FLAG``): the parser may then join it to that piece's element (``parsing.continuation``).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_core import PydanticSerializationError

from odos.document_model import Provenance
from odos.normalization.docling_reader import SourceItem
from odos.normalization.lang_de import CITATION_WORDS
from odos.artifact_names import READING_ORDER_EVIDENCE as EVIDENCE_NAME
from odos.document_model import SourceSpan

_SOFT = re.compile("[\xad￾­]\\s*")


class TextLine(BaseModel):
    top: float
    bottom: float
    left: float
    right: float
    text: str


class SmallMark(BaseModel):
    """A run of digits / '*' / ')' set smaller than the page's body text (superscript references, Satz numbers)."""

    text: str
    left: float
    bottom: float
    right: float
    top: float
    prev: str  # the character before the run ("" at the start of the page)
    next: str  # the character after the run
    # geometry against the nearest visible glyph on the same line (None: no glyph on that side of the line)
    prev_glyph: str = ""
    next_glyph: str = ""
    gap_before: float | None = None  # pt between the previous glyph's right edge and the run
    gap_after: float | None = None  # pt between the run and the next glyph's left edge
    raise_: float | None = None  # pt the run's bottom lies above the neighbouring glyph's bottom (superscript > 0)
    before: str = ""  # up to 8 characters before the run on its line ("1 000 m" before an exponent)


class GlyphLine(BaseModel):
    """A visual PDF line with the horizontal extent of each of its characters (``xs[i]`` belongs to ``text[i]``)."""

    top: float
    bottom: float
    text: str
    xs: list[tuple[float, float]]


class LineStart(BaseModel):
    """Where a visual PDF line starts (its first glyph), and, when the line opens with an enumeration marker ("1.",
    "b)", "(2)", "ii)") set apart by a gap, where the text after the marker starts: the text column of a list item."""

    top: float
    bottom: float
    left: float
    right: float
    marker: str | None = None
    body_left: float | None = None


class RegionLine(BaseModel):
    """One visual PDF line clipped to a Docling item's box, or to one of its table cells (`cell` = [row, col])."""

    cell: list[int] | None = None
    page: int
    top: float
    bottom: float
    left: float
    right: float
    text: str


class PageInventory(BaseModel):
    """What a PDF page is made of: characters of its text layer (not counting whitespace) and embedded images, and the
    lines it prints like a provision heading ("§ 12", "§ 12 Abstandsflächen", "Art. 6 Title"), to check completeness."""

    chars: int
    images: int
    provision_lines: list[str] = []


# a line printed like a provision heading: the number alone or with a capitalised title, no sentence punctuation. A
# citation that wraps to the start of a line does not match: "§ 5 Abs. 2 …", "§ 28 Absatz 3 Satz 2, § 29 …",
# "§ 2 VollzBekLBO).", "§ 142 BauGB, in …" (a title never starts with a citation word or the abbreviation of an act)
PROVISION_LINE = re.compile(rf"^(?:§|Art\.|Artikel)\s*\d+[a-z]?(?:\s+(?!\S*[A-ZÄÖÜ]{{2}}|{CITATION_WORDS})[A-ZÄÖÜ(\[][^.;:!?]{{0,150}}?)?$")


class TextLayerEvidence(BaseModel):
    pdf_sha256: str
    docling_json_sha256: str
    extractor: str
    pages: dict[int, list[TextLine]]  # only pages with overlapping layout boxes or unproven split boundaries
    error: str | None = None  # the PDF could not be read: no lines, nothing repaired
    # the text layer inside each Docling item's box(es), one string per box; line breaks as "\n", a hyphen the
    # PDF sets at a line end as "\x02" (pypdfium2). Used to restore characters Docling normalised away.
    item_text: dict[str, list[str]] = {}
    small_marks: dict[int, list[SmallMark]] = {}
    # visual lines inside table cells and inside items listing several headings (TOC-like pages), top to bottom
    region_lines: dict[str, list[RegionLine]] = {}
    # glyph geometry of the pages where an element covers only part of a Docling item (split or repaired items)
    glyph_lines: dict[int, list[GlyphLine]] = {}
    # full-width visual lines across the band of each contents table (Docling label "document_index"): what the page prints
    # there even where the table recognition dropped a column or merged rows
    contents_lines: dict[str, list[RegionLine]] = {}
    # every page: its text-layer characters and images (an image-only page is a scan, which ODOS does not read)
    page_inventory: dict[int, PageInventory] = {}
    # the size of the letters each page sets most often (its body text), and of the letters inside each item's box(es)
    letter_size: dict[int, float] = {}
    item_letter_size: dict[str, float] = {}
    # every page: where each visual line starts, and the text column after a leading enumeration marker
    line_starts: dict[int, list[LineStart]] = {}
    image_formulas: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", _SOFT.sub("", unicodedata.normalize("NFKC", s)))


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---- evidence ------------------------------------------------------------------------------------------------
def extract_text_lines(pdf: Path, pages: list[int]) -> dict[int, list[TextLine]]:
    """Visual lines (top to bottom) of the PDF text layer: characters whose vertical centre lies within one
    line's extent, in content order. Coordinates are PDF points, origin bottom-left (as in Docling)."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    out: dict[int, list[TextLine]] = {}
    try:
        for no in pages:
            tp = doc[no - 1].get_textpage()
            chars = []
            for i in range(tp.count_chars()):
                ch = tp.get_text_range(i, 1)
                left, bottom, right, top = tp.get_charbox(i)
                if ch in "\r\n" or right <= left:
                    continue
                chars.append((i, ch, left, bottom, right, top))
            lines: list[dict] = []
            for c in sorted(chars, key=lambda c: (-(c[3] + c[5]) / 2, c[0])):
                mid = (c[3] + c[5]) / 2
                line = next((ln for ln in lines if ln["b"] - 1 <= mid <= ln["t"] + 1), None)
                if line is None:
                    lines.append({"b": c[3], "t": c[5], "c": [c]})
                else:
                    line["c"].append(c)
                    line["b"], line["t"] = min(line["b"], c[3]), max(line["t"], c[5])
            out[no] = [
                TextLine(top=round(ln["t"], 2), bottom=round(ln["b"], 2), left=round(min(c[2] for c in ln["c"]), 2),
                         right=round(max(c[4] for c in ln["c"]), 2), text="".join(c[1] for c in sorted(ln["c"])))
                for ln in sorted(lines, key=lambda ln: -ln["t"])
            ]  # fmt: skip
    finally:
        doc.close()
    return out


def extract_glyph_lines(pdf: Path, pages: list[int]) -> dict[int, list[GlyphLine]]:
    """Like ``extract_text_lines``, keeping every character's horizontal extent (left, right) in PDF points."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    out: dict[int, list[GlyphLine]] = {}
    try:
        for no in pages:
            tp = doc[no - 1].get_textpage()
            chars = []
            for i in range(tp.count_chars()):
                ch = tp.get_text_range(i, 1)
                left, bottom, right, top = tp.get_charbox(i)
                if ch in "\r\n" or right <= left:
                    continue
                chars.append((i, ch, left, bottom, right, top))
            lines: list[dict] = []
            for c in sorted(chars, key=lambda c: (-(c[3] + c[5]) / 2, c[0])):
                mid = (c[3] + c[5]) / 2
                line = next((ln for ln in lines if ln["b"] - 1 <= mid <= ln["t"] + 1), None)
                if line is None:
                    lines.append({"b": c[3], "t": c[5], "c": [c]})
                else:
                    line["c"].append(c)
                    line["b"], line["t"] = min(line["b"], c[3]), max(line["t"], c[5])
            out[no] = [
                GlyphLine(top=round(ln["t"], 2), bottom=round(ln["b"], 2), text="".join(c[1] for c in sorted(ln["c"])),
                          xs=[(round(c[2], 2), round(c[4], 2)) for c in sorted(ln["c"])])
                for ln in sorted(lines, key=lambda ln: -ln["t"])
            ]  # fmt: skip
    finally:
        doc.close()
    return out


# an enumeration marker at the start of a line (whitespace removed): "1.", "12a.", "3)", "(2)", "b)", "bb)", "(c)", "iv)"
LINE_MARKER = re.compile(r"\(?(?:\d{1,3}[a-z]?[.)]|[a-zäöü]{1,3}\)|[ivxIVX]{1,5}[.)])")
MARKER_GAP = 1.5  # pt: between the marker and its text there is at least a space; glyphs of one word nearly touch


def line_starts(lines: list[GlyphLine]) -> list[LineStart]:
    """The start of each glyph line and, after a leading marker followed by a gap, the start of its text."""
    out = []
    for ln in lines:
        glyphs = [(ch, x) for ch, x in zip(ln.text, ln.xs) if not ch.isspace()]
        if not glyphs:
            continue
        compact = "".join(ch for ch, _ in glyphs)
        m = LINE_MARKER.match(compact)
        marker = body = None
        if m and m.end() < len(glyphs) and glyphs[m.end()][1][0] - glyphs[m.end() - 1][1][1] >= MARKER_GAP:
            marker, body = m.group(), glyphs[m.end()][1][0]
        out.append(LineStart(top=ln.top, bottom=ln.bottom, left=glyphs[0][1][0], right=max(x[1] for _, x in glyphs),
                             marker=marker, body_left=body))  # fmt: skip
    return out


def _pdf_box(it: SourceItem, p, page_h: float) -> tuple[float, float, float, float]:
    b = p.bbox
    if b.coord_origin.upper().startswith("TOP"):  # Docling may report top-left boxes
        return b.l, page_h - b.b, b.r, page_h - b.t
    return b.l, b.b, b.r, b.t


def extract_item_texts(pdf: Path, items: list[SourceItem]) -> dict[str, list[str]]:
    """The text layer inside each text item's Docling box(es). Tables and pictures are not compared."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    out: dict[str, list[str]] = {}
    try:
        tps: dict[int, object] = {}
        for it in items:
            if it.table is not None or it.label == "picture" or not it.provenance or any(p.bbox is None for p in it.provenance):
                continue
            texts = []
            for p in it.provenance:
                if p.page_no not in tps:
                    tps[p.page_no] = doc[p.page_no - 1].get_textpage()
                h = doc[p.page_no - 1].get_height()
                left, bottom, right, top = _pdf_box(it, p, h)
                texts.append(tps[p.page_no].get_text_bounded(left=left - 0.5, bottom=bottom - 0.5, right=right + 0.5, top=top + 0.5))
            out[it.ref] = texts
    finally:
        doc.close()
    return out


def _page_chars(tp) -> list[tuple[str, float, tuple[float, float, float, float]]]:
    """(character, font size, box) of every character of a text page, in content order."""
    import pypdfium2.raw as R

    chars = []
    for i in range(tp.count_chars()):
        u = R.FPDFText_GetUnicode(tp.raw, i)
        chars.append((chr(u) if u > 31 else " ", R.FPDFText_GetFontSize(tp.raw, i), tp.get_charbox(i)))
    return chars


def _letter_size(chars) -> float | None:
    """The size the letters among `chars` are set in most often."""
    sizes = Counter(round(s, 1) for c, s, _ in chars if c.isalpha())
    return sizes.most_common(1)[0][0] if sizes else None


def extract_small_marks(pdf: Path) -> dict[int, list[SmallMark]]:
    """Runs of digits, '*' and ')' set more than 1 pt smaller than the page's most common letter size."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    out: dict[int, list[SmallMark]] = {}
    try:
        for no in range(1, len(doc) + 1):
            chars = _page_chars(doc[no - 1].get_textpage())
            body = _letter_size(chars)
            if body is None:
                continue
            small = [c[0] in "0123456789*)" and c[1] < body - 1 for c in chars]

            def glyph(i: int, step: int, top: float, bottom: float, left: float, right: float):
                """Nearest visible glyph from index i in direction step, on the same visual line and on that side
                of the run, or None (the run starts or ends its line)."""
                while 0 <= i < len(chars):
                    c, _, b = chars[i]
                    if c.strip() and b[2] > b[0]:
                        mid = (b[1] + b[3]) / 2
                        same_line = bottom - 6 <= mid <= top + 6
                        on_side = b[2] <= left + 1 if step < 0 else b[0] >= right - 1
                        return (c, b) if same_line and on_side else None
                    i += step
                return None

            marks, k = [], 0
            while k < len(chars):
                if small[k] and chars[k][0] != ")":
                    j = k
                    while j < len(chars) and small[j]:
                        j += 1
                    boxes = [chars[x][2] for x in range(k, j)]
                    left, bottom = min(b[0] for b in boxes), min(b[1] for b in boxes)
                    right, top = max(b[2] for b in boxes), max(b[3] for b in boxes)
                    pg, ng = glyph(k - 1, -1, top, bottom, left, right), glyph(j, 1, top, bottom, left, right)
                    ref = pg or ng
                    marks.append(SmallMark(text="".join(chars[x][0] for x in range(k, j)),
                                           left=round(left, 2), bottom=round(bottom, 2), right=round(right, 2), top=round(top, 2),
                                           prev=chars[k - 1][0] if k else "", next=chars[j][0] if j < len(chars) else "",
                                           prev_glyph=pg[0] if pg else "", next_glyph=ng[0] if ng else "",
                                           before="".join(c[0] for c in chars[max(0, k - 8) : k]) if pg else "",
                                           gap_before=round(left - pg[1][2], 2) if pg else None,
                                           gap_after=round(ng[1][0] - right, 2) if ng else None,
                                           raise_=round(bottom - ref[1][1], 2) if ref else None))  # fmt: skip
                    k = j
                else:
                    k += 1
            if marks:
                out[no] = marks
    finally:
        doc.close()
    return out


def extract_letter_sizes(pdf: Path, items: list[SourceItem]) -> tuple[dict[int, float], dict[str, float]]:
    """The letter size of each page's body text and of the text inside each text item's Docling box(es)."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    pages: dict[int, float] = {}
    sized: dict[str, float] = {}
    try:
        by_page: dict[int, list[tuple[SourceItem, Provenance]]] = {}
        for it in items:
            if it.table is None and it.label != "picture" and it.provenance and all(p.bbox is not None for p in it.provenance):
                for p in it.provenance:
                    by_page.setdefault(p.page_no, []).append((it, p))
        inside: dict[str, list] = {}
        for no in range(1, len(doc) + 1):
            chars = _page_chars(doc[no - 1].get_textpage())
            if (body := _letter_size(chars)) is None:
                continue
            pages[no] = body
            h = doc[no - 1].get_height()
            for it, p in by_page.get(no, []):
                left, bottom, right, top = _pdf_box(it, p, h)
                inside.setdefault(it.ref, []).extend(
                    c for c in chars if left - 0.5 <= (c[2][0] + c[2][2]) / 2 <= right + 0.5 and bottom - 0.5 <= (c[2][1] + c[2][3]) / 2 <= top + 0.5)  # fmt: skip
        sized = {ref: size for ref, chars in inside.items() if (size := _letter_size(chars)) is not None}
    finally:
        doc.close()
    return pages, sized


HEADING_TOKENS = re.compile(r"§\s*\d|\bArt(?:ikel|\.)\s*\d|\b(?:Teil|TEIL|Kapitel|KAPITEL|Abschnitt|ABSCHNITT|Anlage|Anhang|ANHANG)\b")


def extract_region_lines(pdf: Path, items: list[SourceItem]) -> dict[str, list[RegionLine]]:
    """Visual lines (from ``extract_text_lines``) clipped to each table cell and to each text item that names
    several headings (a merged TOC line such as "§ 1 Anwendungsbereich § 2 Begriffe"). Lines of other items
    are not needed."""
    import pypdfium2 as pdfium

    wanted: list[tuple[SourceItem, list[tuple[list[int] | None, int, object]]]] = []
    for it in items:
        if it.is_furniture or not it.provenance or any(p.bbox is None for p in it.provenance):
            continue
        if it.table is not None and it.table.cells:
            wanted.append((it, [([c.row, c.col], c.page_no, c.bbox) for c in it.table.cells if c.bbox is not None]))
        elif it.table is None and len(HEADING_TOKENS.findall(it.orig)) >= 2:
            wanted.append((it, [(None, p.page_no, p.bbox) for p in it.provenance]))
    if not wanted:
        return {}
    lines = extract_text_lines(pdf, sorted({p for _, boxes in wanted for _, p, _ in boxes}))
    doc = pdfium.PdfDocument(str(pdf))
    out: dict[str, list[RegionLine]] = {}
    try:
        tps: dict[int, object] = {}
        for it, boxes in wanted:
            rows = []
            for cell, page, b in boxes:
                h = doc[page - 1].get_height()
                left, bottom, right, top = (b.l, h - b.b, b.r, h - b.t) if b.coord_origin.upper().startswith("TOP") else (b.l, b.b, b.r, b.t)
                tp = tps.setdefault(page, doc[page - 1].get_textpage())
                for ln in lines.get(page, []):
                    mid = (ln.top + ln.bottom) / 2
                    if not (bottom - 1 <= mid <= top + 1) or ln.right < left or ln.left > right:
                        continue
                    t = tp.get_text_bounded(left=left - 0.5, bottom=ln.bottom - 0.5, right=right + 0.5, top=ln.top + 0.5)
                    if t.strip():
                        rows.append(RegionLine(cell=cell, page=page, top=ln.top, bottom=ln.bottom, left=max(left, ln.left),
                                               right=min(right, ln.right), text=t))  # fmt: skip
            out[it.ref] = rows
    finally:
        doc.close()
    return out


def extract_page_inventory(pdf: Path) -> dict[int, PageInventory]:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    doc = pdfium.PdfDocument(str(pdf))
    out: dict[int, PageInventory] = {}
    try:
        for no in range(1, len(doc) + 1):
            page = doc[no - 1]
            text = page.get_textpage().get_text_range()
            images = sum(1 for _ in page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,), max_depth=3))
            lines = [ln for ln in (" ".join(raw.replace("\xa0", " ").split()) for raw in text.splitlines()) if PROVISION_LINE.match(ln)]
            out[no] = PageInventory(chars=sum(1 for c in text if not c.isspace()), images=images, provision_lines=lines)
    finally:
        doc.close()
    return out


def extract_contents_lines(pdf: Path, items: list[SourceItem]) -> dict[str, list[RegionLine]]:
    """The visual lines lying across the vertical band of each contents table, over the full page width."""
    wanted = [(it, p) for it in items if it.table is not None and it.label == "document_index" and not it.is_furniture
              for p in it.provenance if p.bbox is not None]  # fmt: skip
    if not wanted:
        return {}
    import pypdfium2 as pdfium

    pages = sorted({p.page_no for _, p in wanted})
    lines = extract_text_lines(pdf, pages)
    out: dict[str, list[RegionLine]] = {}
    doc = pdfium.PdfDocument(str(pdf))
    try:
        chars: dict[int, list[tuple[str, float, float, float]]] = {}  # page -> (char, left, right, vertical middle)
        for no in pages:
            tp = doc[no - 1].get_textpage()
            for i in range(tp.count_chars()):
                ch, (left, bottom, right, top) = tp.get_text_range(i, 1), tp.get_charbox(i)
                if ch not in "\r\n" and right > left:
                    chars.setdefault(no, []).append((ch, left, right, (bottom + top) / 2))
        for it, p in wanted:
            b = p.bbox
            if b.coord_origin.upper().startswith("TOP"):
                continue
            for ln in lines.get(p.page_no, []):
                if not (b.b - 1 <= (ln.top + ln.bottom) / 2 <= b.t + 1) or not ln.text.strip():
                    continue
                row = sorted((c for c in chars.get(p.page_no, []) if ln.bottom - 1 <= c[3] <= ln.top + 1), key=lambda c: c[1])
                text, last = "", None
                for ch, left, right, _ in row:  # a wide gap without a space character (title ... page number) reads as a space
                    if last is not None and left - last > max(4.0, 0.6 * (ln.top - ln.bottom)) and text and not text[-1].isspace() and not ch.isspace():
                        text += " "
                    text, last = text + ch, right
                out.setdefault(it.ref, []).append(RegionLine(page=p.page_no, top=ln.top, bottom=ln.bottom, left=ln.left,
                                                             right=ln.right, text=text))  # fmt: skip
    finally:
        doc.close()
    return out


def write_evidence(pdf: Path, docling_json: Path) -> Path | None:
    """Write the PDF text-layer evidence: the text inside every item's box and the small (superscript) marks
    of every page, plus the visual lines of the pages with overlapping layout boxes. An unreadable PDF is
    recorded as ``error`` (then nothing is repaired) and never fails the pipeline."""
    from importlib.metadata import version

    from odos.normalization.docling_reader import read_docling_json, read_page_sizes
    from odos.normalization.hygiene import detect_layout_overlaps, detect_running_furniture

    from odos.normalization.hygiene import segment_item

    path = Path(docling_json).parent / EVIDENCE_NAME
    _, items = read_docling_json(Path(docling_json))
    pages = {o["page"] for o in detect_layout_overlaps(items, detect_running_furniture(items, read_page_sizes(Path(docling_json))))}  # fmt: skip
    # pages where a merged item is split at a boundary the text alone cannot prove (checked against the lines)
    pages |= {p for it in items if any(s.boundary_flags for s in segment_item(it)) for p in it.pages}
    # pages where an element covers only part of a Docling item: split items and items in overlapping layout boxes
    glyph_pages = sorted(set(pages) | {p for it in items if len(segment_item(it)) > 1 for p in it.pages})
    pages = sorted(pages)
    try:
        lines, error = extract_text_lines(pdf, pages), None
        every_page = extract_glyph_lines(pdf, sorted(read_page_sizes(Path(docling_json))))  # the line starts of every page
        glyphs = {p: every_page[p] for p in glyph_pages if p in every_page}
        starts = {p: line_starts(g) for p, g in every_page.items()}
        item_text, marks, region = extract_item_texts(pdf, items), extract_small_marks(pdf), extract_region_lines(pdf, items)
        contents, inventory = extract_contents_lines(pdf, items), extract_page_inventory(pdf)
        sizes, item_sizes = extract_letter_sizes(pdf, items)
    except Exception as exc:  # noqa: BLE001 - evidence is optional; without it the items just stay flagged
        lines, item_text, marks, region, glyphs, contents, inventory, sizes, item_sizes, starts = {}, {}, {}, {}, {}, {}, {}, {}, {}, {}
        error = f"{type(exc).__name__}: {exc}"[:300]
    image_formulas = {}
    if any(item.label == "formula" for item in items):
        from odos.parsing.profiles.technical_standard.formula_ocr import read_image_formulas

        try:
            image_formulas = read_image_formulas(pdf, items)
        except Exception:  # noqa: BLE001 - optional OCR must not interrupt normal text extraction
            pass
    ev = TextLayerEvidence(pdf_sha256=_sha(pdf) if Path(pdf).is_file() else "", docling_json_sha256=_sha(docling_json),
                           extractor=f"pypdfium2 {version('pypdfium2')}", pages=lines, error=error,
                           item_text=item_text, small_marks=marks, region_lines=region, glyph_lines=glyphs,
                           contents_lines=contents, page_inventory=inventory, letter_size=sizes, item_letter_size=item_sizes, image_formulas=image_formulas,
                           line_starts=starts)  # fmt: skip
    try:
        text = ev.model_dump_json(indent=1)
    except PydanticSerializationError:  # lone surrogates from the text layer: JSON cannot hold them
        text = TextLayerEvidence.model_validate(_well_formed(ev.model_dump())).model_dump_json(indent=1)
    path.write_text(text, encoding="utf-8")
    return path


def _well_formed(value):
    """pdfium reads text in UTF-16 code units: a character outside the Basic Multilingual Plane (a mathematical letter, a
    symbol) arrives as two lone surrogates, a damaged one as one. Pairs become their character, a lone half U+FFFD."""
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {_well_formed(k): _well_formed(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_well_formed(v) for v in value]
    return value


def starts_visual_line(evidence: TextLayerEvidence | None, page: int | None, text: str, min_chars: int = 24) -> bool:
    """True if a visual line of the PDF page starts with the beginning of `text` (compared without
    whitespace and soft hyphens, at least min_chars characters): the text begins on its own line."""
    if evidence is None or page is None:
        return False
    lines = evidence.pages.get(page) or evidence.pages.get(str(page))  # type: ignore[call-overload]
    want = _norm(text)
    if not lines or len(want) < min_chars:
        return False
    for ln in lines:
        have = _norm(ln.text)
        n = min(len(have), len(want))
        if n >= min_chars and have[:n] == want[:n]:
            return True
    return False


def load_evidence(docling_json: Path) -> TextLayerEvidence | None:
    """The evidence next to a Docling JSON, only if it was made for exactly that JSON."""
    path = Path(docling_json).parent / EVIDENCE_NAME
    if not path.is_file():
        return None
    ev = TextLayerEvidence.model_validate(json.loads(path.read_text(encoding="utf-8")))
    return ev if ev.docling_json_sha256 == _sha(docling_json) else None


# ---- repair --------------------------------------------------------------------------------------------------
def _groups(overlaps: list[dict]) -> list[tuple[int, set[str]]]:
    """Connected components of overlapping refs, per page."""
    out: list[tuple[int, set[str]]] = []
    for o in overlaps:
        refs = set(o["refs"])
        joined = [g for g in out if g[0] == o["page"] and g[1] & refs]
        for g in joined:
            out.remove(g)
            refs |= g[1]
        out.append((o["page"], refs))
    return out


def _bbox(it: SourceItem, page: int):
    return next((p.bbox for p in it.provenance if p.page_no == page and p.bbox is not None), None)


def _assign(lines: list[TextLine], involved: list[SourceItem], key=_norm) -> list[int] | str:
    """Index of the owning item for every line, or why the lines cannot be matched unambiguously."""
    rest = [key(it.orig) for it in involved]
    owner = []
    for ln in lines:
        t = key(ln.text)
        if not t:
            owner.append(-1)
            continue
        cands = [i for i, r in enumerate(rest) if r.startswith(t)]
        if len(cands) != 1:
            return f"line {ln.text[:40]!r} matches {len(cands)} items"
        rest[cands[0]] = rest[cands[0]][len(t) :]
        owner.append(cands[0])
    if any(rest):
        return "text of the involved items is not fully covered by the text layer"
    return owner


QUOTES = "\"'„“”‟″‘’‚‛′«»"
ENUMERATION = re.compile(r"(?:\(\d+[a-z]?\)|\d+[a-z]?\.|[a-z]{1,2}\)|§+\s*\d)\s")
Piece = tuple[int, int, int, str | None]  # (start, end) in the item's orig, rank in reading order, new label
WRAPPED_LINE_FLAG = "piece_starts_on_next_line_of_previous_piece"


def _key(s: str) -> str:
    """Quotation marks and hyphens are no evidence of which item a line belongs to: Docling prints typographic quotes
    as ASCII, and the text layer marks a printed line-end hyphen only as a division point ("thematisch￾"), which the
    restored item text keeps as a hyphen ("thematisch-naturwissenschaftlich")."""
    return _norm(s).translate({ord(q): None for q in QUOTES + "-‐‑"})


def _wraps(above: TextLine, line: TextLine, right: float, leading: float) -> bool:
    """`line` is the next line of the paragraph `above` belongs to: `above` runs to the right edge of the text (it was
    wrapped, the paragraph does not end there) and `line` starts at its indent, at the usual line spacing."""
    return (above.right >= right - 3 and abs(line.left - above.left) <= 2 and above.bottom - line.top <= leading + 1
            and not ENUMERATION.match(line.text.lstrip()))  # fmt: skip


def interleaved_pieces(items: list[SourceItem], entries: list[dict], evidence: TextLayerEvidence | None) -> dict[str, list[Piece]]:
    """ref -> pieces tiling the item, for the overlap groups (unrepaired `entries` of `repair_reading_order`) whose
    lines interleave; the entries of the groups it re-orders are updated. See the module docstring for the conditions."""
    out: dict[str, list[Piece]] = {}
    if evidence is None:
        return out
    by_ref = {it.ref: it for it in items}
    order = [it.ref for it in items]
    for entry in entries:
        page, refs = entry["page"], [r for r in entry["refs"] if r in by_ref]
        lines = evidence.pages.get(page) or evidence.pages.get(str(page)) or []  # type: ignore[call-overload]
        idx = sorted(order.index(r) for r in refs)
        if not lines or not idx:
            continue
        pred = next((order[i] for i in range(idx[0] - 1, -1, -1) if not by_ref[order[i]].is_furniture), None)
        involved = [by_ref[r] for r in ([pred] if pred and _bbox(by_ref[pred], page) else []) + [order[i] for i in idx]]
        boxes = [_bbox(it, page) for it in involved]
        lo, hi = min(min(b.t, b.b) for b in boxes), max(max(b.t, b.b) for b in boxes)
        region = [ln for ln in lines if lo - 1 <= (ln.top + ln.bottom) / 2 <= hi + 1]
        owner = _assign(region, involved, _key)
        keys = ["".join(_key(ch) for ch in it.orig) for it in involved]
        if isinstance(owner, str) or keys != [_key(it.orig) for it in involved]:
            continue
        seen = [(i, ln) for i, ln in zip(owner, region) if i >= 0]
        runs = [i for n, (i, _) in enumerate(seen) if n == 0 or i != seen[n - 1][0]]
        if len(runs) == len(set(runs)) or any(b.top > a.bottom + 1 for (_, a), (_, b) in zip(seen, seen[1:])):
            continue  # nothing interleaves, or several columns
        headers = {round(ln.top - ln.bottom, 1) for ln in lines
                   if any(_key(ln.text) == _key(it.orig) for it in items if it.label == "section_header" and page in it.pages)}
        body = sorted(ln.top - ln.bottom for _, ln in seen)[len(seen) // 2]
        heading = [round(ln.top - ln.bottom, 1) in headers and ln.top - ln.bottom > body + 1 for _, ln in seen]
        consumed = [0] * len(involved)
        cuts: list[list[tuple[int, int, str | None]]] = [[] for _ in involved]  # per item: (normalised start, rank, label)
        right, gaps = max(ln.right for _, ln in seen), sorted(a.bottom - b.top for (_, a), (_, b) in zip(seen, seen[1:]))
        wrapped = set()  # ranks of the pieces that start on the next line of the piece before
        for n, (i, ln) in enumerate(seen):
            if n == 0 or i != seen[n - 1][0] or heading[n] or heading[n - 1] or \
                    (ENUMERATION.match(ln.text.lstrip()) and seen[n - 1][1].text.rstrip()[-1:] in ".;:"):
                if n and not (heading[n] or heading[n - 1]) and _wraps(seen[n - 1][1], ln, right, gaps[len(gaps) // 2]):
                    wrapped.add(sum(map(len, cuts)))
                cuts[i].append((consumed[i], sum(map(len, cuts)), "section_header" if heading[n] else None))
            consumed[i] += len(_key(ln.text))
        found: list[dict] = []
        for it, item_cuts in zip(involved, cuts):
            offsets = [k for k, ch in enumerate(it.orig) for _ in _key(ch)]
            starts: list[tuple[int, int, str | None]] = []
            for pos, r, label in item_cuts:
                a = offsets[pos] if starts and pos < len(offsets) else 0
                while a > 0 and it.orig[a - 1] in QUOTES:
                    a -= 1
                starts.append((a, r, label))
            out[it.ref] = [(a, len(it.orig[: starts[k + 1][0]].rstrip()) if k + 1 < len(starts) else len(it.orig), r, label)
                           for k, (a, r, label) in enumerate(starts)]
            found += [{"ref": it.ref, "start": a, "end": b, "rank": r, "label": label, "wraps": r in wrapped} for a, b, r, label in out[it.ref]]  # fmt: skip
        entry.update(repaired=True, method="interleaved_lines_reordered", pieces=sorted(found, key=lambda x: x["rank"]),
                     evidence=f"{evidence.extractor}, PDF sha256 {evidence.pdf_sha256}")
        entry.pop("reason", None)
    return out


def _slice(orig: str, start_norm: int, end_norm: int) -> tuple[int, int]:
    """Character range in ``orig`` of the normalised range [start_norm, end_norm)."""
    pos, s, e = 0, None, None
    clean = _SOFT.sub(lambda m: "\x00" * len(m.group(0)), unicodedata.normalize("NFKC", orig))
    for i, ch in enumerate(clean):
        if ch == "\x00" or ch.isspace():
            continue
        if pos == start_norm and s is None:
            s = i
        pos += 1
        if pos == end_norm:
            e = i + 1
            break
    return s, e


BARE_PROVISION = re.compile(r"^(?:§|Art\.|Artikel)\s*\d+[a-z]?$")


def repair_reading_order(items: list[SourceItem], overlaps: list[dict], evidence: TextLayerEvidence | None,
                         segments_of) -> tuple[list[SourceItem], list[dict]]:  # fmt: skip
    """Apply the verified repairs; return the new item list and one report entry per overlap group."""
    if evidence is None:
        return items, [{"page": p, "refs": sorted(g), "repaired": False, "reason": "no PDF text-layer evidence"} for p, g in _groups(overlaps)]  # fmt: skip
    by_ref = {it.ref: it for it in items}
    order = [it.ref for it in items]
    replace: dict[str, SourceItem] = {}
    drop: set[str] = set()
    report = []
    for page, group in _groups(overlaps):
        entry = {"page": page, "refs": sorted(group, key=order.index), "repaired": False}
        report.append(entry)
        lines = evidence.pages.get(page) or evidence.pages.get(str(page))  # type: ignore[call-overload]
        if not lines:
            entry["reason"] = "no text-layer lines for this page"
            continue
        idx = sorted(order.index(r) for r in group)
        pred = next((order[i] for i in range(idx[0] - 1, -1, -1) if not by_ref[order[i]].is_furniture), None)
        involved = [by_ref[r] for r in ([pred] if pred and _bbox(by_ref[pred], page) else []) + [order[i] for i in idx]]
        boxes = [_bbox(it, page) for it in involved]
        lo, hi = min(min(b.t, b.b) for b in boxes), max(max(b.t, b.b) for b in boxes)
        region = [ln for ln in lines if lo - 1 <= (ln.top + ln.bottom) / 2 <= hi + 1]
        owner = _assign(region, involved)
        if isinstance(owner, str):
            entry["reason"] = owner
            continue
        seq = [(i, ln) for i, ln in zip(owner, region) if i >= 0]
        runs: list[list] = []  # [item index, [lines]]
        for i, ln in seq:
            if runs and runs[-1][0] == i:
                runs[-1][1].append(ln)
            else:
                runs.append([i, [ln]])
        scattered = {i for i in {r[0] for r in runs} if sum(r[0] == i for r in runs) > 1}
        if len(scattered) != 1:
            entry["reason"] = f"{len(scattered)} items with non-contiguous lines (exactly one stray item is repairable)"
            continue
        stray = scattered.pop()
        moves, ok, pos = [], True, 0
        seen_last = {}
        for k, (i, ln_run) in enumerate(runs):
            seen_last[i] = k
        for k, (i, ln_run) in enumerate(runs):
            if i != stray:
                continue
            if k == 0 or seen_last[runs[k - 1][0]] != k - 1 or runs[k - 1][0] == stray:
                ok = False  # not directly after the last line of another item
                break
            n = sum(len(_norm(ln.text)) for ln in ln_run)
            s, e = _slice(involved[stray].orig, pos, pos + n)
            pos += n
            target = involved[runs[k - 1][0]]
            moves.append({"text": involved[stray].orig[s:e], "from": [involved[stray].ref, s, e], "appended_to": target.ref,
                          "after_line": runs[k - 1][1][-1].text.strip(), "line_boxes": [[ln.left, ln.top, ln.right, ln.bottom] for ln in ln_run]})  # fmt: skip
        targets = {m["appended_to"] for m in moves}
        if not ok or not moves or any(len(segments_of(by_ref[t])) > 1 for t in targets):
            entry["reason"] = "a stray line is not the continuation of a complete item, or a receiving item is segmented"
            continue
        if " ".join(m["text"] for m in moves).split() != involved[stray].orig.split():
            entry["reason"] = "the moved slices do not reproduce the stray item"
            continue
        if any(BARE_PROVISION.match(ln.text.strip()) for i, ln_run in runs if i == stray for ln in ln_run):
            entry["reason"] = "a stray line is a provision heading (\"§ 26\"), not the continuation of running text"
            continue
        sref = involved[stray].ref
        for t in targets:
            base = by_ref[t]
            pieces = [m for m in moves if m["appended_to"] == t]
            orig = " ".join([base.orig.rstrip(), *[m["text"] for m in pieces]])  # one line of running text, as Docling's items
            text = " ".join([base.text.rstrip(), *[m["text"] for m in pieces]])
            parts = [_span(base, page, 0, len(base.orig.rstrip()))] + [_span(by_ref[sref], page, m["from"][1], m["from"][2]) for m in pieces]  # fmt: skip
            replace[t] = base.model_copy(update={
                "orig": orig, "text": text, "parts": parts,
                "provenance": [*base.provenance, *by_ref[sref].provenance],
                "order_flags": [*base.order_flags, "layout_box_overlaps_other_item", "repaired_from_pdf_text_layer"],
                "hygiene_flags": [*base.hygiene_flags, "reading_order_repaired_from_pdf_text_layer"],
            })  # fmt: skip
        drop.add(sref)
        entry.update(repaired=True, stray_item=sref, moves=moves, evidence=f"{evidence.extractor}, PDF sha256 {evidence.pdf_sha256}")
    out = [replace.get(it.ref, it) for it in items if it.ref not in drop]
    return out, report


def _span(it: SourceItem, page: int, s: int, e: int) -> SourceSpan:
    return SourceSpan(ref=it.ref, start=s, end=e, page_no=page, bbox=_bbox(it, page))
