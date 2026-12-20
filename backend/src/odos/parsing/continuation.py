"""Text that runs on over a page break: one decision rule for every legal profile.

A page break is a layout event, not a legal boundary. When the text of a unit (Absatz, Nummer, Buchstabe, EU
paragraph or point, an unnumbered text block, ...) is cut by the page end, Docling delivers its tail as a separate
item on the next page. A recognizer that finds such an item without a legal marker asks `assess` whether it is
the continuation of the element that was open at the end of the previous page, and `StructureBuilder.extend`
then appends it to that element: one element with its complete own text and every page that carries it.

No single signal decides. A continuation needs all of the following, and a veto from any one keeps the item
a separate (flagged) element:

* structure: the open element is a text-bearing unit or text block that has no child yet, and nothing structural
  stands between it and the item (the caller checks the builder's stack);
* page boundary: the item starts on a later page than the open element ends on, or at the head of the next column
  of a two-column page while the open element ends at the foot of the column before (`_column_break`), or Docling
  split one text block on a page: the item is the unmarked start of a merged item (the hygiene layer found later paragraphs in it) and its box
  starts right under the open element's box, which does not end like a list item before a closing clause, or the PDF
  text layer prints the item's first line as the next line of the open element (a re-ordered piece,
  `reading_order.WRAPPED_LINE_FLAG`; its re-ordered source is then no doubt about its order), or the item starts in
  lowercase (or the open element breaks off in an unfinished phrase) right below the open element on its page, at
  its left edge, nearer than half the document's own spacing between two blocks (`block_gap`: line spacing, not a
  new block);
* no legal marker: the item is plain text (no "(2)", "3.", "b)", heading, Satz number ...; the profile's
  `is_marker` decides) and not a table, picture or footnote;
* intact source: the item's own segmentation and reading order are not in doubt (`boundary_flags`, `order_flags`);
* geometry (where the PDF page sizes are known): the open element ends in the lower part of its page (column) and the
  item starts in the upper part of the next one;
* text: the open element is not closed (no sentence end, colon or semicolon; abbreviations like "Abs." do not
  close it) AND the item either starts in lowercase, or the open element ends in a clearly unfinished phrase
  (comma, hyphen, dangling article/preposition/conjunction) or is a sentence-sized text that stops without any
  sentence end, and the geometry confirms the page boundary (or the text layer the next line).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field

from odos.document_model import Element
from odos.normalization.docling_reader import SourceItem
from odos.normalization.reading_order import WRAPPED_LINE_FLAG

FLAG = "page_break_continuation_merged_confirmed"  # on the element that received the continuation
SPLIT_FLAG = "block_split_on_page_merged_confirmed"  # ... of a text block that Docling split on one page
COLUMN_FLAG = "column_break_continuation_merged_confirmed"  # ... cut at the foot of a column of a two-column page
HYPHEN_FLAG = "page_break_line_end_hyphen_kept"
NOTE_FLAG = "page_foot_note_labelled_as_body_by_docling"  # a note left separate between a text and its continuation

# an item with one of these Docling labels is never body text that continues a sentence
NOT_RUNNING_TEXT = {"section_header", "title", "table", "picture", "footnote", "caption", "formula", "code", "page_header", "page_footer"}  # fmt: skip

# geometry: the open element's box ends within this share of the page height from the bottom edge, the next
# item's box starts within this share from the top edge (MBO, BDSG: the foot ends at <= 15 %, the head starts at >= 92 %)
BOTTOM_SHARE = 0.30
TOP_SHARE = 0.20

MAX_SPLIT_GAP = 6.0  # points between the two boxes of one text block that Docling split on a page
# a block split on a page without a merged-item segment: its pieces stand at most this share of the document's own
# gap between two blocks apart (line spacing, not block spacing)
SPLIT_SHARE_OF_BLOCK_GAP = 0.5
MIN_BLOCK_GAPS = 3  # block gaps the document must show before its block spacing is taken as known
SAME_LEFT = 1.5  # points: boxes that start this close start at the same left edge
COLUMN_WIDTH_SHARE = 0.15  # two columns of one page differ in width by at most this share
FILL_IN_LEADER = re.compile(r"\.{4,}|…{2,}|_{4,}")  # the blank of a form field
# a printed bullet ("■ …", "− …", "• …", a symbol-font glyph) or an item label ("II) …", "b. …") opens a line of its own
LIST_LINE_START = re.compile(r"^\s*(?:[–—−\-■▪•·●◦*\uf000-\uf0ff]\s|\(?(?:[a-z]{1,3}|[IVX]{1,5}|[ivx]{1,5}|\d{1,3})[.)](?:\s|$|(?=[A-ZÄÖÜ])))")
LIST_CLOSING = re.compile(r"[,;]\s*(?:und|oder|sowie|and|or)$")  # "..., und" may be followed by a closing clause
MIN_WORDS_UNTERMINATED = 5  # a text this long that stops without any sentence end was cut off, not finished
CLOSING = ".!?:;"
QUOTES = "\"'“”„‚‘’»«)]"
# a final "." that does not end the sentence
ABBREVIATIONS = frozenset({
    "abs", "art", "nr", "nrn", "bzw", "ggf", "vgl", "ca", "usw", "etc", "evtl", "inkl", "sog", "bspw", "ff", "str",
    "dr", "prof", "bes", "insb", "ggfs", "max", "min", "mind", "lfd", "gem", "zzgl", "abschn", "anh", "anl", "buchst",
    "s", "u", "a", "b", "h", "m", "o", "ä", "v", "z", "t", "i", "d", "e", "g", "k", "l", "w",
})  # fmt: skip
# words that cannot end a sentence: articles, prepositions, conjunctions, auxiliaries ("... und", "... von")
DANGLING = frozenset({
    "und", "oder", "sowie", "bzw", "sondern", "aber", "denn", "als", "wie", "wenn", "dass", "ob", "weil", "soweit",
    "sofern", "falls", "während", "bevor", "nachdem", "damit", "indem", "von", "vom", "zu", "zum", "zur", "bei",
    "beim", "mit", "nach", "aus", "auf", "an", "am", "in", "im", "für", "über", "unter", "vor", "durch", "gegen",
    "ohne", "um", "bis", "seit", "neben", "zwischen", "gemäß", "nach", "entsprechend", "der", "die", "das", "des",
    "dem", "den", "ein", "eine", "einer", "eines", "einem", "einen", "diese", "dieser", "dieses", "diesem",
    "diesen", "jede", "jeder", "jedes", "jedem", "jeden", "nicht", "auch", "nur", "sich", "ist", "sind", "wird",
    "werden", "kann", "können", "muss", "müssen", "darf", "dürfen", "soll", "sollen", "hat", "haben", "sein",
    "je", "so", "zwar", "et", "and", "or", "of", "the", "to", "in",
})  # fmt: skip
# a page-bottom note that Docling labelled as body text ("2 nach Landesrecht", "* ...", "¹ ..."): not running text
FOOTNOTE_LIKE = re.compile(r"^(?:\d{1,2}|\*{1,3}|[¹²³⁴⁵⁶⁷⁸⁹⁰]+)\)?\s+[a-zäöüß]")
NOTE_MARK = re.compile(r"^(\d{1,2}|\*{1,3})\)?\s+\S")  # a note's own leading mark (a number, or asterisks)
MAX_NOTE_CHARS = 160  # a lone note this short
NOTE_TYPES = ("text", "unmarked_list_item")  # element types a note Docling labelled as body text becomes
LAST_WORD = re.compile(r"([^\W\d_]+)[\s,;]*$", re.U)


@dataclass
class Verdict:
    merge: bool
    evidence: list[str] = field(default_factory=list)  # why it is a continuation
    vetoes: list[str] = field(default_factory=list)  # why it is not (or may not be treated as one)

    @property
    def flag(self) -> str:
        if "geometry_column_foot_to_next_column_head" in self.evidence:
            return COLUMN_FLAG
        return SPLIT_FLAG if {"block_split_on_page", "next_line_in_pdf_text_layer"} & {*self.evidence} else FLAG


def _tail(text: str) -> str:
    """The text without trailing whitespace and closing quotes/brackets."""
    return text.rstrip().rstrip(QUOTES).rstrip()


def _first_letter(text: str) -> str:
    for ch in text.lstrip(" \t\n\"'“„‚‘»«([-–"):
        return ch
    return ""


def starts_lowercase(text: str) -> bool:
    ch = _first_letter(text)
    return ch.isalpha() and ch.islower()


def _is_closed(text: str) -> bool:
    """The text ends its sentence (or introduces a list): ". ! ? : ;", not counting abbreviations."""
    t = _tail(text)
    if not t:
        return True
    last = t[-1]
    if last not in CLOSING:
        return False
    if last == ".":
        m = re.search(r"([^\W\d_]+)\.$", t, re.U)
        if m and (m.group(1).lower() in ABBREVIATIONS or len(m.group(1)) == 1):
            return False
    return True


def _open_phrase(text: str) -> str | None:
    """Why the text ends in an unfinished phrase: 'comma', 'hyphen' or 'dangling_word'."""
    t = _tail(text)
    if t.endswith(","):
        return "comma"
    if t.endswith(("-", "‐", "–", "\xad")):
        return "hyphen"
    m = LAST_WORD.search(t)
    if m and m.group(1).lower() in DANGLING and not t.endswith(tuple(CLOSING)):
        return "dangling_word"
    return None


def _edge(prov, page_sizes: dict[int, tuple[float, float]]) -> tuple[float, float] | None:
    """(top, bottom) of a box as the distance in points from the page's bottom edge, or None if unknown."""
    if prov is None or prov.bbox is None or prov.page_no not in page_sizes:
        return None
    b, h = prov.bbox, page_sizes[prov.page_no][1]
    top, bottom = (b.t, b.b) if b.coord_origin.upper().startswith("BOTTOM") else (h - b.t, h - b.b)
    return max(top, bottom), min(top, bottom)


def _geometry(prev: Element, item: SourceItem, page_sizes: dict[int, tuple[float, float]] | None) -> bool | None:
    """True: the box of `prev` ends low on its page and the box of `item` starts high on its page; False: it does
    not; None: the boxes or page sizes are unknown (no evidence either way)."""
    if not page_sizes or not prev.provenance or not item.provenance:
        return None
    last = max(prev.provenance, key=lambda p: p.page_no)
    first = min(item.provenance, key=lambda p: p.page_no)
    below, above = _edge(last, page_sizes), _edge(first, page_sizes)
    if below is None or above is None:
        return None
    return below[1] <= BOTTOM_SHARE * page_sizes[last.page_no][1] and above[0] >= (1 - TOP_SHARE) * page_sizes[first.page_no][1]  # fmt: skip


def _column_break(prev: Element, item: SourceItem, page_sizes: dict[int, tuple[float, float]] | None) -> bool:
    """Docling cut the text at the foot of a column: the open element ends low on its page, the item starts high on the
    same page in the next column (its box lies wholly right of the open element's box; the columns are about as wide)."""
    if not page_sizes or not prev.provenance or not item.provenance:
        return False
    last, first = max(prev.provenance, key=lambda p: p.page_no), min(item.provenance, key=lambda p: p.page_no)
    below, above = _edge(last, page_sizes), _edge(first, page_sizes)
    if last.page_no != first.page_no or below is None or above is None or last.bbox is None or first.bbox is None:
        return False
    height = page_sizes[last.page_no][1]
    wa, wb = last.bbox.r - last.bbox.l, first.bbox.r - first.bbox.l
    return (below[1] <= BOTTOM_SHARE * height and above[0] >= (1 - TOP_SHARE) * height
            and first.bbox.l >= last.bbox.r - SAME_LEFT and abs(wa - wb) <= COLUMN_WIDTH_SHARE * max(wa, wb))  # fmt: skip


def _split_on_page(prev: Element, item: SourceItem, page_sizes: dict[int, tuple[float, float]] | None) -> bool:
    """Docling split one text block on a page (see the module docstring)."""
    if "segment_kind_intro" not in item.hygiene_flags or not page_sizes or not prev.provenance or not item.provenance:
        return False
    last, first = max(prev.provenance, key=lambda p: p.page_no), min(item.provenance, key=lambda p: p.page_no)
    below, above = _edge(last, page_sizes), _edge(first, page_sizes)
    return (last.page_no == first.page_no and below is not None and above is not None
            and 0 <= below[1] - above[0] <= MAX_SPLIT_GAP and not LIST_CLOSING.search(_tail(prev.original_text)))  # fmt: skip


def _single_box(prov) -> tuple[int, float, float, float] | None:
    """(page, left, top, bottom) of an item with one box in bottom-left coordinates, else None."""
    if len(prov) != 1 or prov[0].bbox is None or not prov[0].bbox.coord_origin.upper().startswith("BOTTOM"):
        return None
    b = prov[0].bbox
    return prov[0].page_no, b.l, max(b.t, b.b), min(b.t, b.b)


def block_gap(items: list[SourceItem], starts_block: Callable[[str], bool]) -> float | None:
    """The document's own vertical gap between two text blocks: the median gap between consecutive running-text items
    on one page that start at the same left edge where the second opens a new unit (`starts_block`, e.g. "(2) …").
    None when the document shows fewer than MIN_BLOCK_GAPS such pairs."""
    gaps = []
    body = [it for it in items if not it.is_furniture and it.label not in NOT_RUNNING_TEXT]
    for a, b in zip(body, body[1:]):
        x, y = _single_box(a.provenance), _single_box(b.provenance)
        if x and y and x[0] == y[0] and abs(x[1] - y[1]) <= SAME_LEFT and 0 < x[3] - y[2] and starts_block(b.orig.strip()):
            gaps.append(x[3] - y[2])
    if len(gaps) < MIN_BLOCK_GAPS:
        return None
    gaps.sort()
    return gaps[len(gaps) // 2]


def _next_line_on_page(prev: Element, item: SourceItem, gap: float | None) -> bool:
    """The item's box starts right below the open element's last box on the same page, at the same left edge, closer
    than the document's block spacing allows for a new block: Docling split one text block. Lines of a form (dotted
    or ruled fill-in leaders) are each a field of their own, and a bulleted or labelled line starts a list item."""
    if not gap or not prev.provenance or LIST_LINE_START.match(item.orig) or FILL_IN_LEADER.search(item.orig) or FILL_IN_LEADER.search(_tail(prev.original_text)[-80:]):
        return False
    x, y = _single_box(prev.provenance[-1:]), _single_box(item.provenance[:1])
    return bool(x and y and x[0] == y[0] and abs(x[1] - y[1]) <= SAME_LEFT
                and 0 <= x[3] - y[2] <= SPLIT_SHARE_OF_BLOCK_GAP * gap)  # fmt: skip


def trailing_notes(recent: Iterable[Element], page_sizes: dict[int, tuple[float, float]] | None) -> tuple[list[Element], Element | None]:
    """Split off the page-foot notes that Docling labelled as body text from the end of the body.

    `recent` is the body in reverse document order. The notes are the maximal trailing run of unnumbered text
    elements that each start with their own mark (a number, or asterisks), sit within the foot zone of one page, are
    numbered consecutively in document order (or are all asterisk notes), and below a host that ends on that same
    page. Anything less certain is not a note: the run is empty and the host is simply the last element. Returns the
    notes in document order and the host (the element right before them, None if the body ends)."""
    run: list[Element] = []
    first: Element | None = None  # the last body element, whatever it is
    host: Element | None = None
    for el in recent:
        first = first or el
        if (el.type.value in NOTE_TYPES and len(el.pages) == 1 and NOTE_MARK.match(el.original_text.strip())
                and _in_foot_zone(el, page_sizes) and (not run or el.pages == run[-1].pages)):  # fmt: skip
            run.append(el)
            continue
        host = el
        break
    run.reverse()
    marks = [NOTE_MARK.match(e.original_text.strip()).group(1) for e in run]
    consecutive = all(m.isdigit() for m in marks) and all(int(y) == int(x) + 1 for x, y in zip(marks, marks[1:]))
    stars = all(m.startswith("*") for m in marks)
    # one numbered line at a page foot is as likely a Satz-numbered text block ("2 Satz 1 gilt ...") as a note: only a
    # short note that opens the page's notes (mark 1 or asterisks) counts alone, longer runs must be consecutive
    alone = len(run) != 1 or (marks[0] in ("1",) or marks[0].startswith("*")) and len(run[0].original_text) <= MAX_NOTE_CHARS
    if run and alone and (consecutive or stars) and host is not None and host.pages and host.pages[-1] == run[0].pages[0]:
        return run, host
    return [], first


def _in_foot_zone(el: Element, page_sizes: dict[int, tuple[float, float]] | None) -> bool:
    if not page_sizes or not el.provenance:
        return False
    prov = el.provenance[-1]
    edge = _edge(prov, page_sizes)
    return edge is not None and edge[1] <= BOTTOM_SHARE * page_sizes[prov.page_no][1]


def assess(prev: Element, item: SourceItem, page_sizes: dict[int, tuple[float, float]] | None,
           is_marker: Callable[[str], bool], notes: Collection[str] = (), block_spacing: float | None = None) -> Verdict:
    """Whether `item` continues the text of `prev`. The caller has already established that `prev` is the open
    text-bearing element (see the module docstring); this function weighs the evidence in the item and its source.
    `block_spacing` is the document's gap between two blocks (`block_gap`), where the profile knows it."""
    v = Verdict(merge=False)
    text = item.orig.strip()
    # the next line of the same block: lowercase, or the open element breaks off in an unfinished phrase ("Messe- und");
    # a comma alone does not show it before a capital, the items of an unmarked list end so too ("Kleingaragen,")
    next_line = ((starts_lowercase(text) or _open_phrase(prev.original_text) not in (None, "comma"))
                 and _next_line_on_page(prev, item, block_spacing))
    split = _split_on_page(prev, item, page_sizes) or next_line
    wrapped = WRAPPED_LINE_FLAG in item.hygiene_flags
    column = not (split or wrapped) and _column_break(prev, item, page_sizes)
    if not (split or wrapped or column) and (not prev.pages or not item.pages or item.pages[0] <= prev.pages[-1]):
        v.vetoes.append("not_on_a_later_page")
    if any(c not in notes for c in prev.children_ids):  # page-foot notes between the text and the page break are not children of its own text  # fmt: skip
        v.vetoes.append("open_element_has_children")
    if FOOTNOTE_LIKE.match(text):
        v.vetoes.append("item_looks_like_a_footnote")
    if not text or item.label in NOT_RUNNING_TEXT or item.table is not None or item.is_furniture:
        v.vetoes.append("not_running_text")
    if is_marker(text):
        v.vetoes.append("starts_with_legal_marker")
    if item.boundary_flags or (item.order_flags and not wrapped):
        v.vetoes.append("source_segmentation_or_order_uncertain")
    if FOOTNOTE_LIKE.match(prev.original_text.strip()):
        v.vetoes.append("open_element_looks_like_a_footnote")
    if re.fullmatch(r"\W*\d+\W*", prev.original_text):
        v.vetoes.append("open_element_is_a_bare_number")  # a page number no running-furniture rule has caught
    if _is_closed(prev.original_text):
        v.vetoes.append("open_element_ends_its_sentence")
    geometry = True if column else None if split or wrapped else _geometry(prev, item, page_sizes)
    if geometry is False:
        v.vetoes.append("not_at_page_boundary_by_geometry")
    if v.vetoes:
        return v
    lower, phrase = starts_lowercase(text), _open_phrase(prev.original_text)
    unterminated = len(prev.content_text.split()) >= MIN_WORDS_UNTERMINATED  # a sentence-sized text with no end at all
    if column:
        v.evidence.append("geometry_column_foot_to_next_column_head")
    elif geometry:
        v.evidence.append("geometry_page_end_to_page_start")
    if split:
        v.evidence.append("block_split_on_page")
    if wrapped:
        v.evidence.append("next_line_in_pdf_text_layer")
    if lower:
        v.evidence.append("starts_lowercase")
    if phrase:
        v.evidence.append(f"open_end:{phrase}")
    elif unterminated:
        v.evidence.append("no_sentence_end")
    v.merge = lower or next_line or ((bool(geometry) or wrapped) and (phrase is not None or unterminated))
    if not v.merge:
        v.vetoes.append("no_text_evidence")
    return v


def ends_with_hyphen(el: Element) -> bool:
    return _tail(el.content_text).endswith(("-", "‐", "\xad"))
