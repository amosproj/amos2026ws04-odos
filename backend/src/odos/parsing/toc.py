"""Table-of-contents normalization: logical TOC entries rebuilt from Docling's raw TOC items.

Docling splits or merges TOC lines ("§ 1 Anwendungsbereich § 2 Begriffe" in one item; "§", "46" and
"Blitzschutzanlagen" in different table rows of one visual line; "§ 3 § 4" in one cell). The raw TOC elements stay
untouched (ids, text, accounting); ``model.toc_entries`` adds one entry per printed TOC line:

1. lines: each table cell and each multi-heading item is cut into its visual PDF lines (``region_lines`` evidence:
   the text layer clipped to the cell/item box); cells on the same visual line are joined left to right. The
   characters always come from the canonical text (Docling + recorded repairs); the PDF lines only give the
   boundaries. Without evidence, a cell or item is one line.
2. entries: a line starting with a heading marker of the document's profile (German: §, Teil/Kapitel/Abschnitt/
   Unterabschnitt incl. ordinal and letter-spaced forms, Anlage, Artikel) starts an entry; further inline markers
   ("§ n") in the same line start further entries unless they are citations ("nach § 65 Absatz 2"); lines without
   a marker continue the current title.
3. links: ``target_id`` only when kind and number occur exactly once in the body, the titles are equal (letter
   spacing, whitespace and case ignored) and the TOC's enclosing container numbers (Teil/Kapitel/Abschnitt) equal
   the body element's ancestors. Anything less is a ``candidate`` (for review) or ``unmatched``; nothing is invented.

The vocabulary (kinds, levels, containers, markers) is the profile's ``TocVocabulary``; the steps are shared.
TOC entries are navigation, not legal provisions: they never enter the legal structure or the sentences.
"""

from __future__ import annotations

import re

from odos.document_model import BoundingBox, DocumentModel, Element, ParserWarning, TocEntry, TocSpan
from odos.document_model import ElementType as T
from odos.parsing.profiles import TocVocabulary, for_model

TOC_HEADING_REPEATED = "toc_heading_repeated"  # set by a recognizer on a contents heading printed again on the next page


# Docling's ASCII normalisation of printed characters, folded 1:1 so offsets stay exact (cells are not restored)
_FOLD = str.maketrans({**dict.fromkeys("„“”‟″", '"'), **dict.fromkeys("‘’‚‛′", "'"), **dict.fromkeys("–—‑‒−", "-"), "⁄": "/", "•": "·"})


def _compact(s: str) -> str:
    return re.sub(r"[\s\x02￾\xad]", "", s).translate(_FOLD)


def _norm_title(s: str | None) -> str:
    return re.sub(r"[\W_]", "", (s or "")).casefold()


# ---- page numbers ---------------------------------------------------------------------------------------------------
_PAGE_HEADINGS = {"seite", "seiten", "page", "pages", "s.", "p."}
_PAGE_VALUE_RX = re.compile(r"^(?:\d{1,4}|[ivxl]+)$")
_TRAILING_PAGE = re.compile(r"\s+(\d{1,4})$")
_LETTER = re.compile(r"[^\W\d_]")


def _trailing_page(title: str) -> tuple[str, int] | None:
    """("Title", page) for a title that ends in a page number set off by white space, the title holding a letter.
    Linear in the title's length: a backtracking pattern for the same took minutes on a page-long text."""
    m = _TRAILING_PAGE.search(title)
    if m is None or not _LETTER.search(title, 0, m.start()):
        return None
    return title[: m.start()], int(m.group(1))
_PLACEHOLDERS = {"-", "–", "—"}  # "no number" in a numbering column
MIN_PAGE_SHARE = 0.8


def _is_page_cell(value: str) -> bool:
    return bool(value) and len(value.split()) <= 3 and all(_PAGE_VALUE_RX.match(x) for x in value.split())


def _rising(values: list[int]) -> bool:
    return all(a <= b for a, b in zip(values, values[1:]))


def _non_title_cells(table) -> set[tuple[int, int]]:
    """Cells of a contents table that are no part of an entry: the page column, its header row and "no number" dashes.
    A page column holds page numbers beside a column of text; it is named "Seite"/"Page", or it is the last column and its
    numbers never decrease."""
    rows = table.rows
    width = max((len(r) for r in rows), default=0)
    out = {(r, 0) for r, row in enumerate(rows) if row and row[0].strip() in _PLACEHOLDERS}
    for col in range(2 if width > 2 else 1, width):
        values = [(r, row[col].strip()) for r, row in enumerate(rows) if col < len(row) and row[col].strip()]
        header = bool(values) and values[0][1].lower() in _PAGE_HEADINGS
        body = values[1:] if header else values
        pages = [(r, v) for r, v in body if _is_page_cell(v)]  # "24 25": two merged rows of the page column
        if not pages or len(pages) < MIN_PAGE_SHARE * len(body):
            continue
        beside = [row[col - 1].strip() for row in rows if col - 1 < len(row) and row[col - 1].strip()]
        titled = sum(bool(re.search(r"[^\W\d_]{3,}", v)) for v in beside) >= MIN_PAGE_SHARE * len(beside)
        numbers = [int(x) for _, v in pages for x in v.split() if x.isdigit()]
        if not titled or not (header or (col == width - 1 and len(pages) >= 3 and _rising(numbers))):
            continue
        out |= {(r, col) for r, _ in pages}
        if header:
            out |= {(values[0][0], c) for c in range(width)}
    return out


def _without_page_numbers(titles: list[str | None], headings: set[str]) -> list[str | None]:
    """Titles of a contents list that prints the page right after each title, without leaders: when most titles end in a
    number and these never decrease, the numbers are pages. A title a body heading prints in full keeps its number."""
    found = [(k, m) for k, t in enumerate(titles) if t and _norm_title(t) not in headings and (m := _trailing_page(t))]
    present = sum(1 for t in titles if t)
    if len(found) < 3 or len(found) < MIN_PAGE_SHARE * present or not _rising([page for _, (_, page) in found]):
        return titles
    out = list(titles)
    for k, (title, _) in found:
        out[k] = title.strip()
    return out


# ---- 1. lines --------------------------------------------------------------------------------------------------------
class _Line:
    def __init__(self):
        self.chars: list[tuple[str, int | None, int | None]] = []  # (char, span index, offset in the span's source)
        self.spans: list[TocSpan] = []
        self.texts: list[str] = []  # source text of each span
        self.paged = False  # the line ends with its page number (in a page column): the entry it ends is complete
        self.printed = ""  # the whole printed line, page number included, when the line was read from the text layer

    def add(self, span: TocSpan, source: str) -> None:
        if self.chars:
            self.chars.append((" ", None, None))
        k = len(self.spans)
        self.spans.append(span)
        self.texts.append(source)
        for o in range(span.start, span.end):
            self.chars.append((source[o], k, o))


def _cut(text: str, lines) -> list[tuple[int, int, object]] | None:
    """Offsets of each PDF line in `text`, or None. A line matches where its non-whitespace characters occur in
    the text; lines not found belong to neighbouring text (a centred heading crossing a cell) and are skipped.
    Docling's text order may differ from the printed order ("§ 52 … § 56 Bauleiter Siebenter Abschnitt …" while the
    page prints the Abschnitt heading first), so a line may match anywhere, but each position only once and all
    of the text must be covered by exactly one line."""
    idx = [i for i, c in enumerate(text) if not c.isspace() and c != "\xad"]
    compact = "".join(text[i] for i in idx).translate(_FOLD)
    used = [False] * len(compact)
    out, cursor = [], 0
    for ln in lines:
        part = _compact(ln.text)
        if not part:
            continue
        hits = [m.start() for m in re.finditer(re.escape(part), compact) if not any(used[m.start() : m.start() + len(part)])]
        if not hits:
            continue
        nxt = [h for h in hits if h >= cursor]
        if nxt and nxt[0] == cursor:
            p = cursor  # the printed order continues Docling's text: the usual case
        elif len(hits) == 1:
            p = hits[0]  # printed elsewhere in Docling's text (Docling's item order differs from the page)
        else:
            return None  # the same line text at several places: its position is not proven
        cursor = p + len(part)
        for k in range(p, p + len(part)):
            used[k] = True
        out.append((idx[p], idx[p + len(part) - 1] + 1, ln))
    return out if out and all(used) else None


def _box(ln) -> BoundingBox:
    return BoundingBox(l=ln.left, t=ln.top, r=ln.right, b=ln.bottom, coord_origin="BOTTOMLEFT")


def _published_cell_text(table, cell) -> str:
    """The cell's text as `table.rows` (the published grid) holds it; Docling's `table_cells` text can differ in length for
    merged cells with long dot leaders. Falls back to the cell's own text when the grid has no such position."""
    if cell.row < len(table.rows) and cell.col < len(table.rows[cell.row]):
        return table.rows[cell.row][cell.col]
    return cell.text


def _whole_marker(token: str, voc: TocVocabulary) -> tuple[str, str | None] | None:
    """(kind, number) when the whole token is one heading marker. Markers are matched with the title that follows them, so a
    sentinel letter stands in for it."""
    ms = _markers(token + "x", voc)
    return (ms[0][2], ms[0][3]) if len(ms) == 1 and ms[0][0] == 0 and ms[0][1] == len(token) else None


def _piece(st) -> str:
    """The text a strip stands for: its span of the cell text."""
    return st[4][st[3].start : st[3].end].strip()


def _parallel_segments(cells: list, voc: TocVocabulary) -> list[list]:
    """A contents table that prints two languages side by side repeats the entry number in the middle of the row
    ("1 | Anwendungsbereich ... | 17 | 1 | Scope ... | 17"). Where the first cell is a bare entry number and a later cell is
    the same number again, the row is two entries."""
    first = _compact(_piece(cells[0])) if cells else ""
    if not first or _whole_marker(first, voc) is None:
        return [cells]
    cuts = [k for k in range(1, len(cells)) if _compact(_piece(cells[k])) == first]
    if not cuts:
        return [cells]
    bounds = [0, *cuts, len(cells)]
    return [cells[a:b] for a, b in zip(bounds, bounds[1:])]


_LINE_PAGE_RX = re.compile(r"^.*?[^\W\d_].*?(?:\s|\.{2,}|\u2026)\s*(\d{1,4})\s*$")  # a title, then its page number


def _text_layer_lines(el: Element, evidence) -> list[_Line] | None:
    """The lines of a contents table as the PDF text layer prints them, when the table recognition lost entries: nearly every
    printed line across the table's band ends with a page number, and the table holds fewer rows with a page number than the
    page prints such lines (a lost page column, or rows merged into one cell). None otherwise. The page number is left out
    of the line: it is no part of the title."""
    band = (getattr(evidence, "contents_lines", None) or {}).get(el.source_refs[0]) or []
    paged = [(ln, m) for ln in band if (m := _LINE_PAGE_RX.match(ln.text.rstrip()))]
    if len(paged) < 3 or len(paged) < MIN_PAGE_SHARE * len(band):
        return None
    rows = el.table.rows
    pages = {r for r, c in _non_title_cells(el.table) if 0 < c < len(rows[r]) and _is_page_cell(rows[r][c].strip())}
    if len(pages) >= len(paged):
        return None  # the table has every entry the page prints
    out = []
    for ln, m in paged:
        title = ln.text[: m.start(1)].rstrip(" .\u2026")
        line = _Line()
        line.add(TocSpan(element_id=el.id, start=0, end=len(title), page=ln.page, bbox=_box(ln), bbox_scope="text_line", pdf_text=title), title)
        line.paged, line.printed = True, ln.text
        out.append(line)
    return out


def _covered_by(el: Element, fallbacks: dict[str, list[_Line]]) -> bool:
    """A loose item of a contents page (a title or page number Docling split off the table) whose text stands on one of the
    lines read from the text layer, at the same height."""
    box = next((p.bbox for p in el.provenance if p.bbox is not None), None)
    text = _compact(el.content_text)
    if box is None or not text:
        return False
    for lines in fallbacks.values():
        for ln in lines:
            sp = ln.spans[0]
            if sp.page in el.pages and sp.bbox is not None and sp.bbox.b - 1 <= (box.t + box.b) / 2 <= sp.bbox.t + 1 and text in _compact(ln.printed):
                return True
    return False


def _lines(model: DocumentModel, toc: Element, evidence) -> tuple[list[_Line], list[str]]:
    index = model.by_id()
    voc = for_model(model).toc
    region = getattr(evidence, "region_lines", None) or {}
    out: list[_Line] = []
    notes: list[str] = []
    fallbacks: dict[str, list[_Line]] = {}  # contents tables read from the text layer
    if voc.pdf_line_fallback:
        for cid in toc.children_ids:
            el = index[cid]
            if el.type == T.TABLE and el.table is not None and el.source_refs and (lines := _text_layer_lines(el, evidence)):
                fallbacks[cid] = lines
    for cid in toc.children_ids:
        el = index[cid]
        if el.type not in (T.TOC_ENTRY, T.TABLE) or not el.source_refs or TOC_HEADING_REPEATED in el.hygiene_flags:
            continue
        ref = el.source_refs[0]
        page = el.pages[0] if el.pages else None
        if cid in fallbacks:
            out.extend(fallbacks[cid])
            notes.append(f"{el.id}: the contents table lacks the page column the PDF prints; its lines were read from the text layer")
            continue
        if el.type == T.TOC_ENTRY and _covered_by(el, fallbacks):
            notes.append(f"{el.id}: part of a contents line read from the text layer; not read again")
            continue
        if el.type == T.TABLE and el.table is not None:
            strips = []  # (top, bottom, left, TocSpan, source text)
            by_cell: dict[tuple[int, int], list] = {}
            for ln in region.get(ref, []):
                if ln.cell is not None:
                    by_cell.setdefault((ln.cell[0], ln.cell[1]), []).append(ln)
            skipped = _non_title_cells(el.table) if voc.page_numbers else set()
            rows = el.table.rows
            paged_rows = {r for r, c in skipped if 0 < c < len(rows[r]) and _is_page_cell(rows[r][c].strip())}
            for c in el.table.cells or []:
                text = _published_cell_text(el.table, c)  # spans index the text the Legal JSON publishes (the grid)
                if not text.strip() or (c.row, c.col) in skipped:
                    continue
                cut = _cut(text, by_cell.get((c.row, c.col), [])) if by_cell.get((c.row, c.col)) else None
                if cut:
                    for s, e, ln in cut:
                        strips.append((ln.top, ln.bottom, ln.left, TocSpan(element_id=el.id, cell=[c.row, c.col], start=s, end=e,
                                       page=ln.page, bbox=_box(ln), bbox_scope="text_line"), text))  # fmt: skip
                elif c.bbox is not None:
                    strips.append((c.bbox.t, c.bbox.b, c.bbox.l, TocSpan(element_id=el.id, cell=[c.row, c.col], start=0,
                                   end=len(text), page=c.page_no, bbox=c.bbox, bbox_scope="table_cell"), text))  # fmt: skip
                else:
                    notes.append(f"{el.id}: cell {c.row},{c.col} has no box; not placed")
            rows: list[list] = []
            for st in sorted(strips, key=lambda s: (-s[0], s[2])):
                top, bottom = st[0], st[1]
                row = next((r for r in rows if min(top, r[0][0]) - max(bottom, r[0][1]) > 0.5 * min(top - bottom, r[0][0] - r[0][1])), None)  # fmt: skip
                if row is None:
                    rows.append([st])
                else:
                    row.append(st)
            for row in rows:
                cells = sorted(row, key=lambda s: s[2])
                for seg in _parallel_segments(cells, voc) if voc.split_toc_rows else [cells]:
                    line = _Line()
                    for st in seg:
                        line.add(st[3], st[4])
                    line.paged = any(st[3].cell is not None and st[3].cell[0] in paged_rows for st in seg)
                    out.append(line)
            continue
        text = el.content_text
        cut = _cut(text, region[ref]) if region.get(ref) else None
        prov = el.provenance[0].bbox if el.provenance else None
        for s, e, ln in cut or [(0, len(text), None)]:
            line = _Line()
            line.add(TocSpan(element_id=el.id, start=s, end=e, page=ln.page if ln else page, bbox=_box(ln) if ln else prov,
                             bbox_scope="text_line" if ln else "docling_item"), text)  # fmt: skip
            out.append(line)
    return out, notes


def _reading_order(lines: list[_Line]) -> list[_Line]:
    """The printed order: by page, then column, then top to bottom. Docling's item order inside a TOC page is not
    reliable (observed on a German law: "Kapitel 6" comes after § 25 although it is printed between § 19 and § 20).
    Two columns are assumed only when at least three lines lie entirely left of the middle at the same height as a
    line entirely right of it; otherwise the page is one column (centred headings included)."""

    def geo(line: _Line):
        b = next((s.bbox for s in line.spans if s.bbox is not None), None)
        p = next((s.page for s in line.spans if s.page is not None), 0)
        return p, b

    by_page: dict[int, list[tuple[_Line, object]]] = {}
    for ln in lines:
        p, b = geo(ln)
        by_page.setdefault(p, []).append((ln, b))
    out: list[_Line] = []
    for page in sorted(by_page):
        rows = by_page[page]
        boxes = [b for _, b in rows if b is not None]
        if len(boxes) != len(rows):  # a line without a box: keep Docling's order on this page
            out.extend(ln for ln, _ in rows)
            continue
        mid = (min(b.l for b in boxes) + max(b.r for b in boxes)) / 2
        left = [b for b in boxes if b.r < mid]
        right = [b for b in boxes if b.l > mid]
        pairs = sum(1 for a in left if any(min(a.t, c.t) - max(a.b, c.b) > 0 for c in right))
        two = pairs >= 3

        def key(row):
            b = row[1]
            return (1 if two and b.l > mid else 0, -b.t, b.l)

        out.extend(ln for ln, _ in sorted(rows, key=key))
    return out


# ---- 2. entries -------------------------------------------------------------------------------------------------------
def _markers(compact: str, voc: TocVocabulary) -> list[tuple[int, int, str, str | None]]:
    """(start, end, kind, number) of every heading marker that starts an entry in a compact line (markers are
    matched on the whitespace-free line: robust to letter spacing "Ka p i t e l 1" and lost spaces)."""
    found = []
    m = voc.ordinal.match(compact) if voc.ordinal else None
    if m:
        found.append((0, m.end(), m.group(2).lower(), str(voc.ordinal_numbers[m.group(1)])))
    else:
        for kind, rx, number in voc.markers:
            m = rx.match(compact)
            if m:
                found.append((0, m.end(), kind, number(m.group(1))))
                break
    inline = next(((rx, number) for kind, rx, number in voc.markers if kind == voc.inline_marker), None)
    for m in inline[0].finditer(compact) if inline else ():  # further "§ n" in the same line
        if m.start() == 0 or (found and m.start() < found[0][1]):
            continue
        if (voc.inline_citation and voc.inline_citation.match(compact[m.end() :])) or compact[m.start() - 1] == compact[m.start()]:
            continue  # a citation ("§ 65 Absatz 2") or a plural marker ("§§ 3 und 4")
        found.append((m.start(), m.end(), voc.inline_marker, inline[1](m.group(1))))
    return found


def _marker_of(line: _Line, a: int, b: int) -> str:
    return re.sub(r"\s+", " ", "".join(c[0] for c in line.chars[a:b])).strip()


def _number_tokens(line: _Line, ls: int, me: int, kind: str, voc: TocVocabulary) -> list[tuple[str, int, int]] | None:
    """[(number, start, end)] when the marker text is several whitespace-separated tokens that each are a complete marker of
    the same kind; None for a single marker ("§ 1" is one marker: its parts are not markers on their own)."""
    spans, start = [], None
    for k in range(ls, me):
        space = line.chars[k][0].isspace()
        if not space and start is None:
            start = k
        if space and start is not None:
            spans.append((start, k))
            start = None
    if start is not None:
        spans.append((start, me))
    if len(spans) < 2:
        return None
    out = []
    for a, b in spans:
        whole = _whole_marker(_compact("".join(c[0] for c in line.chars[a:b])), voc)
        if whole is None or whole[0] != kind or not whole[1]:
            return None
        out.append((whole[1], a, b))
    return out


def _unnumbered_kind(line: _Line, voc: TocVocabulary) -> str:
    text = re.sub(r"\s+", " ", "".join(c[0] for c in line.chars)).strip()
    return next((kind for kind, rx in voc.unnumbered_kinds if rx.match(text)), "heading")


def _ends_with_page(line: _Line, voc: TocVocabulary) -> bool:
    text = "".join(c[0] for c in line.chars).rstrip()
    return line.paged or bool(voc.title_trailer and re.search(r"\d\s*$", text) and voc.title_trailer.search(text))


def _entries(lines: list[_Line], voc: TocVocabulary) -> list[dict]:
    entries: list[dict] = []
    closed = True  # the entry before ended with its page number: an unmarked line starts a new one
    for line in lines:
        keep = [(i, c) for i, c in enumerate(line.chars) if not (c[0].isspace() or c[0] in "\x02￾\xad")]
        compact = "".join(c[0] for _, c in keep)
        marks = _markers(compact, voc)
        was_closed, closed = closed, _ends_with_page(line, voc)
        if not marks and voc.unnumbered_entries and keep and (was_closed or not entries):
            entries.append({"kind": _unnumbered_kind(line, voc), "number": None, "marker": None, "parts": [(line, keep[0][0], len(line.chars))],
                            "title_from": keep[0][0]})  # fmt: skip
            continue
        if not marks:
            if entries:
                entries[-1]["parts"].append((line, keep[0][0] if keep else 0, len(line.chars)))
            else:
                entries.append({"kind": None, "number": None, "marker": None, "parts": [(line, 0, len(line.chars))]})
            continue
        bounds = [*marks, (len(compact), len(compact), None, None)]
        if marks[0][0] > 0 and entries:  # text before the first marker continues the previous entry
            entries[-1]["parts"].append((line, keep[0][0], keep[marks[0][0]][0]))
        for (s, e, kind, number), nxt in zip(marks, bounds[1:]):
            ls, me = keep[s][0], keep[e - 1][0] + 1
            le = keep[nxt[0]][0] if nxt[0] < len(keep) else len(line.chars)
            marker = "".join(c[0] for c in line.chars[ls:me])
            if voc.split_toc_rows and (toks := _number_tokens(line, ls, me, kind, voc)):
                # "7.4 7.5": the compact line would read one number "7.47.5". Each number is an entry; the title that follows
                # belongs to the first, and the others are kept without one (the extraction holds no title for them).
                (n0, a0, b0), rest = toks[0], toks[1:]
                entries.append({"kind": kind, "number": n0, "marker": _marker_of(line, a0, b0),
                                "parts": [(line, a0, b0), (line, me, le)], "title_from": b0})  # fmt: skip
                for n, a, b in rest:
                    entries.append({"kind": kind, "number": n, "marker": _marker_of(line, a, b), "parts": [(line, a, b)], "title_from": b})
                continue
            named = voc.unnumbered_entries and number is None  # "Literaturhinweise": the word is the title
            entries.append({"kind": kind, "number": number, "marker": "" if named else re.sub(r"\s+", " ", marker).strip(),
                            "parts": [(line, ls, le)], "title_from": ls if named else me})  # fmt: skip
    return entries


def _spans(parts) -> list[TocSpan]:
    out = []
    for line, a, b in parts:
        by: dict[int, list[int]] = {}
        for ch, k, o in line.chars[a:b]:
            if k is not None and not ch.isspace():
                by.setdefault(k, []).append(o)
        for k, offs in by.items():
            sp = line.spans[k]
            out.append(sp.model_copy(update={"start": min(offs), "end": max(offs) + 1}))
    return out


def _title(entry) -> str | None:
    pieces = []
    for n, (line, a, b) in enumerate(entry["parts"]):
        start = entry.get("title_from", a) if n == 0 else a
        pieces.append("".join(c[0] for c in line.chars[start:b]))
    t = re.sub(r"\s+", " ", " ".join(pieces)).strip()
    return t or None


# ---- 3. links ---------------------------------------------------------------------------------------------------------
def _same_title(printed: str | None, heading: str | None, kind: str, voc: TocVocabulary) -> bool:
    if not printed:
        return False
    if kind == "annex" and voc.title_prefix is not None:
        printed = voc.title_prefix.sub("", printed)
    return _norm_title(printed) == _norm_title(heading)


def _ancestors(model: DocumentModel, el: Element, voc: TocVocabulary) -> dict[str, str]:
    out = {}
    for a in model.path(el.id)[:-1]:
        if a.type in voc.kinds and voc.kinds[a.type] in voc.containers:
            out[voc.kinds[a.type]] = a.number
    return out


def normalize_toc(model: DocumentModel, evidence=None) -> dict:
    index = model.by_id()
    toc = index.get("doc/toc")
    model.toc_entries = []
    if toc is None:
        return {"toc": False}
    voc = for_model(model).toc
    KIND, LEVEL, CONTAINERS = voc.kinds, voc.levels, voc.containers
    lines, notes = _lines(model, toc, evidence)
    raw = _entries(_reading_order(lines), voc)
    body: dict[tuple[str, str], list[Element]] = {}
    for e in model.elements:
        if e.region in voc.link_regions and e.type in KIND and e.number:
            body.setdefault((KIND[e.type], e.number), []).append(e)
    unnumbered: dict[str, list[Element]] = {}  # kind -> unnumbered headings that a title-only entry may name
    for e in model.elements:
        if e.type in KIND and not e.number and e.title and e.region not in ("toc", "furniture"):
            unnumbered.setdefault(KIND[e.type], []).append(e)
    context: dict[str, str] = {}
    seen: dict[str, int] = {}
    titles = [_title(r) for r in raw]
    if voc.title_trailer is not None:
        titles = [(voc.title_trailer.sub("", t).strip() or None) if t else t for t in titles]
    if voc.page_numbers:
        titles = _without_page_numbers(titles, {_norm_title(e.title) for e in model.elements if e.type in KIND and e.title})
    for r, title in zip(raw, titles):
        kind, number = r["kind"], r["number"]
        spans = _spans(r["parts"])
        src = list(dict.fromkeys(s.element_id for s in spans))
        if kind is None:
            base = "toc/line"
        else:
            base = f"toc/{kind}-{number}" if number else f"toc/{kind}"
        seen[base] = seen.get(base, 0) + 1
        eid = base if seen[base] == 1 else f"{base}~{seen[base]}"
        if kind in CONTAINERS:  # a container entry opens a new scope for the entries below it
            lvl = LEVEL[kind]
            context = {k: v for k, v in context.items() if LEVEL[k] < lvl}
            context[kind] = number
        if kind is None:
            model.toc_entries.append(TocEntry(id=eid, kind="text", marker="", title=title, level=9, source_element_ids=src,
                                              source_spans=spans, status="ambiguous", evidence="a TOC line without a heading marker before the first entry"))  # fmt: skip
            continue
        # a title-only entry; also an unnumbered annex ("Anhang <title>") in a vocabulary whose other entries are numbered
        if number is None and (voc.unnumbered_entries or (kind == KIND.get(T.ANLAGE) and bool(unnumbered.get(kind)))):
            pool = unnumbered.get(kind, []) if kind != "heading" else [e for es in unnumbered.values() for e in es]
            fits = [c for c in pool if _same_title(title, c.title, kind, voc)]
            status, target = ("linked", fits[0].id) if len(fits) == 1 else ("candidate" if fits else "unmatched", None)
            why = {"linked": "kind and title agree with the one unnumbered heading of that title",
                   "candidate": f"{len(fits)} unnumbered headings share kind and title"}.get(status, "no unnumbered heading with this title")
            model.toc_entries.append(TocEntry(id=eid, kind=kind, marker=r["marker"] or "", title=title, level=LEVEL.get(kind, 1),
                                              source_element_ids=src, source_spans=spans, target_id=target,
                                              candidate_ids=[c.id for c in fits] if status == "candidate" else [], status=status, evidence=why))  # fmt: skip
            if status != "linked":
                model.warnings.append(ParserWarning(code="TOC_ENTRY_UNRESOLVED", severity="info", element_id=src[0] if src else None,
                                                    message=f"TOC entry {title!r}: {status}, {why}."))  # fmt: skip
            continue
        cands = body.get((kind, number), []) if number else []
        expect = {k: v for k, v in context.items() if LEVEL[k] < LEVEL[kind]}
        fits = [c for c in cands if all(_ancestors(model, c, voc).get(k) == v for k, v in expect.items())]
        status, target, why = "unmatched", None, "no body element with this kind and number"
        if len(fits) > 1:
            status, why = "candidate", f"{len(fits)} body elements share kind, number and enclosing headings"
        elif len(fits) == 1:
            c = fits[0]
            if voc.page_numbers and title and (tp := _trailing_page(title)) and _same_title(tp[0], c.title, kind, voc):
                title = tp[0].strip()  # the body heading shows that the last number is the page
            if _same_title(title, c.title, kind, voc):
                status, target, why = "linked", c.id, "kind, number, title and enclosing headings agree"
            else:
                status, why = "candidate", f"title differs ({title!r} vs {c.title!r})"
            cands = fits
        elif cands:
            status = "candidate"
            why = f"hierarchy differs (TOC {expect} vs body {[_ancestors(model, c, voc) for c in cands]})"
        entry = TocEntry(id=eid, kind=kind, marker=r["marker"] or "", number=number, title=title, level=LEVEL[kind],
                         source_element_ids=src, source_spans=spans, target_id=target,
                         candidate_ids=[c.id for c in cands] if status == "candidate" else [], status=status, evidence=why)  # fmt: skip
        model.toc_entries.append(entry)
        if status != "linked":
            model.warnings.append(ParserWarning(code="TOC_ENTRY_UNRESOLVED", severity="info", element_id=src[0] if src else None,
                                                message=f"TOC entry {r['marker']!r} {title!r}: {status}, {why}."))  # fmt: skip
    linked = {e.target_id for e in model.toc_entries if e.target_id}
    headings = [e for e in model.elements if e.region == "body" and e.type in voc.provisions]
    return {
        "toc": True,
        "entries": len(model.toc_entries),
        "linked": sum(e.status == "linked" for e in model.toc_entries),
        "candidate": sum(e.status == "candidate" for e in model.toc_entries),
        "unmatched": sum(e.status == "unmatched" for e in model.toc_entries),
        "ambiguous": sum(e.status == "ambiguous" for e in model.toc_entries),
        "body_sections_without_toc_link": [e.id for e in headings if e.id not in linked],
        "notes": notes,
    }
