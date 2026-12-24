"""Shared extraction-hygiene layer (profile-independent).

Runs between the Docling reader and any structure parser and only *derives* data:

* splits Docling items that contain several numbered legal paragraphs, a run of list items ("a)", "aa)", "1."),
  a terminological entry and its labelled notes ("Note 1 to entry:"), or EU preamble formulas, into segments,
  each an exact slice of the item's `orig` with its character range;
* adds a normalised `search_text` (soft hyphens, spacing, letter-spacing, "( 3 )" references);
* flags running headers/footers, including ones Docling labelled as body text;
* labels as page footnotes the footnotes Docling read as body text, where the PDF's type sizes and marks prove them;
* flags body items whose boxes overlap on the page: Docling then moved lines of one text region into
  another item, so the reading order there is unreliable (e.g. the last lines of three paragraphs
  collected in one stray item). The items are kept as they are and marked for review, unless the PDF
  text layer proves the order (``reading_order``): then the segments are cut and re-ordered accordingly.

The Docling items themselves are never modified or dropped.
"""

from __future__ import annotations

import re
from collections import defaultdict

from pydantic import BaseModel, Field

from odos.normalization.docling_reader import ItemLine, SourceItem
from odos.normalization.lang_de import CITATION_WORDS, ORDINAL_STEMS, REPEALED_MARKER, TITLE_WRAP_START
from odos.document_model import Provenance
from odos.normalization.source_text import revert

SPLITTABLE_LABELS = {"text", "list_item"}
SENTENCE_END = ".;:!?"
# "(2)" after a sentence end, followed by text: a paragraph that Docling merged into the previous one
EMBEDDED_PARAGRAPH = re.compile(r"(?<=[.;:!?])(\s+)\((\d+)([a-z]?)\)\s+(?=\S)")
LEADING_PARAGRAPH = re.compile(r"^\((\d+)([a-z]?)\)\s")
# an embedded list item: lettered "b)", double-lettered "bb)", Roman "ii)" or numbered "2." (the family's first item: FIRST)
EMBEDDED_ITEM = re.compile(r"(?<!\S)(?:(?P<mark>[a-z]{1,4})\)|(?P<number>[1-9]\d?)\.)\s+(?=\S)")
ROMAN = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii")
FAMILY = {"letter": lambda m: len(m) == 1, "double": lambda m: len(m) == 2 and m[0] == m[1], "roman": ROMAN.__contains__}
FIRST = {"letter": "a", "double": "aa", "roman": "i", "number": "1"}
CONJUNCTION = re.compile(r"\b(?:und|oder|sowie|and|or)$")
CITING = re.compile(r"(?:\b(?:Nummer|Nr|Absatz|Abs|Satz|Artikel|Art|Buchstaben?|Anhang|Anlage|Teil|Kapitel|Abschnitt|Gleichung|Tabelle|"
                    r"Bild|Abbildung|Number|No|Article|Clause|Section|Table|Figure|Equation|point|paragraph)\.?|[§\d])$", re.I)
# the labelled note of a terminological entry (ISO/IEC Directives Part 2), merged into the definition before it
NOTE_LABEL = re.compile(r"(?:Note|NOTE)\s+\d+\s+to\s+entry\s*:|(?:Anmerkung|ANMERKUNG)\s+\d+\s+zum\s+(?:Begriff|Eintrag)\s*:")
EMBEDDED_NOTE = re.compile(rf"(?<=\S)\s+(?={NOTE_LABEL.pattern})")
# the recitals intro or the enacting formula of an EU act, merged into the preamble text before it
EMBEDDED_FORMULA = re.compile(r"(?<=\S)\s+(?=in\s+Erwägung\s+(?:nachstehender|folgender)\s+Gründe\b|(?:HABEN|HAT)\s+FOLGENDE\s+(?:\S+\s+)+?ERLASSEN\b)")
HEADER_BAND = 0.08  # top/bottom share of the page height scanned for running headers/footers
FOOTNOTE_START = re.compile(r"^(\d{1,3}|\*{1,3}\)?)\s+\S")  # "1 nach Landesrecht", "*) nach Landesrecht"
FOOTNOTE_FLAG = "footnote_recognised_from_pdf_type_size"
HEADING_MOVED_FLAG = "reading_order_repaired_heading_moved_before_lower_page_items"
OVERLAP_MIN_PT = 2.0  # body boxes overlapping by more than this in both directions share lines


class Segment(BaseModel):
    start: int
    end: int
    marker: str | None = None
    kind: str = "whole"  # whole | paragraph | point | intro
    boundary_flags: list[str] = Field(default_factory=list)


class HygieneResult(BaseModel):
    items: list[SourceItem]
    report: dict


# ---- search text ----------------------------------------------------------------------------------------
def search_normalize(text: str) -> tuple[str, list[str]]:
    """Derived text for search and comparison. Never used as legal text."""
    flags: list[str] = []
    s = text
    if "\xad" in s:
        s = re.sub("\xad\\s*", "", s)  # soft hyphen (+ the line-break space Docling keeps after it)
        flags.append("soft_hyphen_removed")
    s2 = re.sub(r"\(\s+(\d+)\s+\)", r"(\1)", s)  # "( 3 )" -> "(3)" (EU footnote references)
    if s2 != s:
        flags.append("spaced_reference_compacted")
        s = s2

    def join_run(m: re.Match) -> str:
        return m.group(0).replace(" ", "")

    s2 = re.sub(r"(?<!\S)(?:\w ){4,}\w(?!\S)", join_run, s)  # "N o r m a l e s" -> "Normales"
    if s2 != s:
        flags.append("letter_spacing_collapsed")  # word boundaries inside the run are lost
        s = s2
    s2 = re.sub(r"\s+", " ", s.replace(" ", " ")).strip()
    if s2 != s and "whitespace_normalised" not in flags:
        flags.append("whitespace_normalised")
    return s2, flags


# ---- segmentation -----------------------------------------------------------------------------------------
def _paragraph_cuts(orig: str, open_number: int | None = None) -> list[tuple[int, str, list[str]]]:
    """(start offset, marker, boundary flags) of embedded paragraph markers that continue the numbering.
    `open_number`: the number of the paragraph that is open when an item without a leading marker starts (its text
    continues that paragraph), where the items before and after the item prove it (see `_open_paragraphs`)."""
    lead = LEADING_PARAGRAPH.match(orig)
    expected = int(lead.group(1)) + 1 if lead else None
    found = [(m.start(2) - 1, int(m.group(2)), f"({m.group(2)}{m.group(3)})", m) for m in EMBEDDED_PARAGRAPH.finditer(orig)]  # fmt: skip
    cuts: list[tuple[int, str, list[str]]] = []
    if expected is None:
        # no leading marker: a run of >= 2 consecutive embedded markers counts, and it stays uncertain
        nums = [n for _, n, _, _ in found]
        if len(nums) >= 2 and nums == list(range(nums[0], nums[0] + len(nums))):
            cuts = [(pos, mk, ["item_has_no_leading_paragraph_marker"]) for pos, _, mk, _ in found]
        elif open_number is not None:
            # "... erfordern. (4) Wasch- und ..." in the text that continues paragraph (3): the embedded markers
            # must continue that numbering without a gap, each before a capitalised sentence
            want = open_number + 1
            for pos, n, mk, m in found:
                nxt = orig[m.end() : m.end() + 1]
                if n != want or m.group(3) or not (nxt.isupper() or nxt in "„\"") or pos == 0:
                    continue
                cuts.append((pos, mk, ["item_has_no_leading_paragraph_marker"]))
                want += 1
        return cuts
    for pos, n, mk, m in found:
        if n != expected:
            continue  # e.g. a quoted "(5)" that does not continue the numbering: not a boundary
        flags = []
        nxt = orig[m.end() : m.end() + 1]
        if nxt and not (nxt.isupper() or nxt.isdigit()):
            flags.append("text_after_marker_not_capitalised")
        cuts.append((pos, mk, flags))
        expected += 1
    return cuts


def _next_label(label: str, family: str) -> str | None:
    if family == "roman":
        return ROMAN[ROMAN.index(label) + 1] if label in ROMAN[:-1] else None
    return str(int(label) + 1) if label.isdigit() else chr(ord(label[0]) + 1) * len(label)  # "3", "b", "bb"


def _label(m: re.Match | None, family: str) -> str | None:
    """The marker of an embedded item as one of `family` ("ii)" is a double letter after "hh)", Roman after "i)")."""
    if m is None:
        return None
    if family == "number":
        return m.group("number")
    mark = m.group("mark")
    return mark if mark and FAMILY[family](mark) else None


def _list_cuts(orig: str, start: int, end: int) -> list[tuple[int, str, list[str]]]:
    """Embedded list items inside one segment. Per marker family a run of >= 2 items that continue each other, starting
    with the family's first item or with the segment's own leading marker ("bb) ... oder cc) ..."). A later item follows
    a ";", "," or ":", or a conjunction after an item text of several words ("... speist oder bb) ..."); so "Buchstabe a)
    und b)" stays a reference, and an item after a citing word ("Nummer 1.", "§ 2.") never starts a run."""
    seg = orig[start:end]
    found: dict[int, tuple[int, str, list[str]]] = {}
    for family, first in FIRST.items():
        run: list[tuple[int, int, str, list[str]]] = []  # (start, end of the marker, label, flags)
        for m in [*EMBEDDED_ITEM.finditer(seg), None]:
            label = _label(m, family)
            if m and label is None:
                continue
            accepted = None
            if m and run and label == _next_label(run[-1][2], family):
                text = seg[run[-1][1] : m.start()].rstrip()
                if text[-1:] in ";,:":
                    accepted = []
                elif CONJUNCTION.search(text) and len(text.split()) > 3:
                    accepted = ["point_marker_after_conjunction"]
            if accepted is not None:
                run.append((m.start(), m.end(), label, accepted))  # type: ignore[union-attr,arg-type]
                continue
            if len(run) >= 2:
                found.update({start + a: (start + a, seg[a:e].rstrip(), flags) for a, e, _, flags in run if a > 0})
            run = []
            if m and (m.start() == 0 or (label == first and not CITING.search(seg[: m.start()].rstrip()))):
                run = [(m.start(), m.end(), label, [] if m.start() == 0 or seg[: m.start()].rstrip().endswith(":")
                        else ["point_marker_without_preceding_punctuation"])]  # type: ignore[list-item]
    return sorted(found.values())


# Printed lines that open a German legal heading: "§ 10 Rauchabschnitte", the bare "§ 10" (its title on the line below),
# "Art. 6 Abstandsflächen" (an act numbered in articles; the abbreviation is German statutory usage, an EU act prints
# "Artikel"), "Abschnitt 2", "Teil 1 Allgemeine Vorschriften", "Erster Teil". Not a citation that a line break put at
# the start of a line: "§ 10 Abs. 2", "Art. 10 Satz 1", "§ 10 gilt" (lowercase).
_ORDINALS = "|".join(sorted([*ORDINAL_STEMS, *(s.upper() for s in ORDINAL_STEMS)], key=len, reverse=True))
_DIVISIONS = "Teil|Kapitel|Abschnitt|Unterabschnitt|TEIL|KAPITEL|ABSCHNITT|UNTERABSCHNITT"
PARAGRAPH_LINE = re.compile(rf"^(?:§|Art\.)\s*\d+[a-z]?(?:\s+(?!{CITATION_WORDS})[A-ZÄÖÜ(„\"].*)?$")
DIVISION_LINE = re.compile(rf"^(?:(?:{_DIVISIONS})\s+(?:\d+[a-z]?|[IVXLC]+\b)|(?:{_ORDINALS})(?:er|es|e|en|ER|ES|E|EN)\s+"
                           rf"(?:{_DIVISIONS}))(?:\s+[A-ZÄÖÜ(„\"].*)?$")
CONTENTS_HEADING = re.compile(r"^(?:Inhaltsübersicht|Inhaltsverzeichnis|Inhalt)$")
BARE_PARAGRAPH_LINE = re.compile(r"^(?:§|Art\.)\s*\d+[a-z]?$")
REPEALED_LINE = re.compile(rf"^[-–—(]\s*{REPEALED_MARKER}\s*[-–—)]?\.?$")  # "- aufgehoben -" below "§ 48"
HEADING_CUT_FLAG = "heading_line_cut_from_merged_item_by_pdf_text_layer"


def _squeeze(text: str) -> tuple[str, list[int]]:
    """`text` without whitespace and soft hyphens, and the offset in `text` of every character kept."""
    keep = [(i, c) for i, c in enumerate(text) if not c.isspace() and c != "\xad"]
    return "".join(c for _, c in keep), [i for i, _ in keep]


def _heading_like(line: str) -> bool:
    return len(line) <= 120 and not line.endswith((".", ",", ";", ":")) and re.match(r"[A-ZÄÖÜ(„\"§]", line) is not None


def _title_line(lines: list[str], k: int) -> bool:
    """Line k can be part of a heading: heading-like, or a title wrapped after a comma ("Nichtüberbaute Flächen der
    bebauten Grundstücke," above "Kinderspielplätze") whose next line is heading-like and no provision text, or the
    wrapped rest of a title that starts with a joining word ("für Veranstaltungstechnik") above an Absatz "(1) "."""
    line = lines[k]
    if _heading_like(line) or _repealed_title(lines, k):
        return True
    if (k > 0 and len(line) <= 80 and TITLE_WRAP_START.match(line) and not line.endswith((".", ",", ";", ":"))
            and _heading_like(lines[k - 1]) and k + 1 < len(lines) and re.match(r"\(1\)\s", lines[k + 1])):  # fmt: skip
        return True
    return (line.endswith(",") and _heading_like(line[:-1]) and k + 1 < len(lines) and _heading_like(lines[k + 1])
            and not _content_line(lines[k + 1]))  # fmt: skip


def _repealed_title(lines: list[str], k: int) -> bool:
    """Line k is the "- aufgehoben -" of the bare "§ n" line above it: a repealed provision has no other title."""
    return k > 0 and REPEALED_LINE.match(lines[k]) is not None and BARE_PARAGRAPH_LINE.match(lines[k - 1]) is not None


def _content_line(line: str) -> bool:
    """A line of provision text: an Absatz or Nummer marker, a full line or a line that ends a sentence."""
    return (re.match(r"\(\d+[a-z]?\)|\d+\.\s", line) is not None or len(line) >= 50
            or line.endswith((".", ";", ":")))  # fmt: skip


def _provision_text(items: list[SourceItem]) -> bool:
    """The first item is provision text, not a heading or a line of a contents list: a line of text, or the short
    lead-in of a numbered list ("Marktüberwachungsbehörden sind" above "1. die oberste Bauaufsichtsbehörde")."""
    if not items:
        return False
    item = items[0]
    text = item.orig.strip()
    first = text.splitlines()[0] if text else ""
    if item.label not in ("text", "list_item") or PARAGRAPH_LINE.match(first) or DIVISION_LINE.match(first):
        return False
    return _content_line(text) or (item.label == "text" and len(items) > 1 and items[1].label == "list_item"
                                   and re.match(r"(?:\d+\.|[a-z]\))\s", items[1].orig.lstrip()) is not None)  # fmt: skip


def heading_line_spans(item: SourceItem, evidence, following: list[SourceItem] | None = None) -> list[tuple[int, int]]:
    """[start, end) offsets in `item.orig` of the headings that Docling merged into a larger text item, one span per
    heading ("Erster Teil Allgemeine Vorschriften", "§ 1 Anwendungsbereich"), each with the title lines below it.

    The PDF text layer inside the item's box decides; without it, or when anything does not match, nothing is cut.
    A heading block starts with a line that opens a heading (a § or a Teil/Kapitel/Abschnitt line) at the start of the
    box or after a line that ends a sentence or unit; it runs over the following short capitalised lines that end no
    sentence (or a title wrapped after a comma) and holds at most one § line (several are a contents list). Provision
    text must follow it in the same item (a line of it and a sentence end somewhere after the block: the wrapped rest of
    a long contents entry has none); only a block that ends the item with a bare "§ n" and its title may be followed by
    the next item. Each block must occur exactly once in the item's text (compared without whitespace).

    A section header is cut only when provision text follows it (`following`: the next items of the body, after a bare
    "§ n" at its end its title first): a header of several headings followed by another heading or a contents line is a
    line of a table of contents ("Kapitel 6 … § 82 Gegenseitige Amtshilfe" above "Kapitel 7"). A header that holds
    provision text after its first heading (an Absatz or a full sentence) is a whole region Docling labelled a header
    and is cut like a text item."""
    boxes = (getattr(evidence, "item_text", None) or {}).get(item.ref) if evidence is not None else None
    header = item.label == "section_header"
    if not boxes or (item.label not in SPLITTABLE_LABELS and not header) or item.is_furniture or item.table is not None or item.parts:
        return []
    flat, where = _squeeze(item.orig)
    # a short line the item's own text does not hold is a fragment of an overlapping neighbour box ("rgänzende")
    lines = [ln.strip() for box in boxes for ln in re.split(r"\r?\n", box)
             if ln.strip() and (len(ln.strip()) > 30 or _squeeze(ln)[0] in flat)]  # fmt: skip
    opens = [bool(PARAGRAPH_LINE.match(ln) or DIVISION_LINE.match(ln)) and _title_line(lines, k) for k, ln in enumerate(lines)]
    if not any(opens):
        return []
    first = opens.index(True)
    if header and not any(re.match(r"\(\d+[a-z]?\)\s", ln) or len(ln) >= 50 and ln.endswith(".") for ln in lines[first + 1 :]):
        nxt = list(following or [])
        if nxt and BARE_PARAGRAPH_LINE.match(lines[-1]) and (
                nxt[0].label == "section_header" and not PARAGRAPH_LINE.match(nxt[0].orig.strip())
                or nxt[0].label == "text" and _heading_like(nxt[0].orig.strip()) and not _content_line(nxt[0].orig.strip())):  # fmt: skip
            nxt = nxt[1:]  # the title of the bare "§ n" at the end of the header
        repealed = _repealed_title(lines, len(lines) - 1)  # a repealed provision has no provision text after it
        if not _provision_text(nxt) and not CONTENTS_HEADING.match(lines[0]) and not repealed:
            return []  # (the contents heading above the first contents line, "Inhaltsübersicht" / "Teil 1 …", is cut)
        return _header_spans(item, lines, opens, flat, where)
    spans: list[tuple[int, int]] = []
    pos, n = 0, 0  # pos: in `flat` (blocks are found in reading order)
    while n < len(lines):
        # the body starts in the item that holds the end of the contents list: after its last line ("§ 48 Inkrafttreten")
        after_contents = n > 0 and PARAGRAPH_LINE.match(lines[n - 1]) is not None and not BARE_PARAGRAPH_LINE.match(lines[n - 1])
        unclosed = n > 0 and not lines[n - 1].endswith((".", ";", ":", ")"))  # the line above ends no sentence
        if not opens[n] or (unclosed and not after_contents):
            n += 1
            continue
        end = n + 1
        while end < len(lines) and _title_line(lines, end) and (
                opens[end] or not _content_line(lines[end]) or BARE_PARAGRAPH_LINE.match(lines[end - 1])):  # fmt: skip
            end += 1  # a heading line below a heading ("Abschnitt IV …" above "Art. 24 …"), a title below "§ 1", however long
        block = range(n, end)
        provisions = [k for k in block if PARAGRAPH_LINE.match(lines[k])]
        bare = [k for k in block if BARE_PARAGRAPH_LINE.match(lines[k])]
        if unclosed and not (len(provisions) == 1 and provisions == bare and end < len(lines)
                             and (re.match(r"\(1\)\s", lines[end]) or lines[end].endswith("."))):  # fmt: skip
            n += 1  # only the body's printed form, one bare "§ n" above "(1) …", ends a contents list
            continue
        # at the end of the item, only the printed form "§ n" with its title on the lines below (the provision text
        # starts in the next item); a one-line "§ n Title" there may as well be the last line of a contents list
        # (after provision text: an item that is only "§ 13" / "Schutz gegen …" is one contents entry or one heading)
        trailing = n > 0 and end == len(lines) and bare != [] and (bare[-1] < end - 1 or _title_follows(following))
        # provision text ends a sentence somewhere; the wrapped rest of a long contents entry does not
        # (not needed for a block with a bare "§ n" line: the printed form of a body heading, not of a contents entry)
        sentence = bare != [] or any(
            ln.endswith((".", ";", ":")) or re.match(r"\(\d+[a-z]?\)", ln) for ln in lines[end:])
        if len(provisions) > 1:
            n += 1  # a contents list; the body may start inside it (after its last line)
            continue
        if not trailing and (end >= len(lines) or not _content_line(lines[end]) or lines[end][:1].islower() or not sentence):
            n = end
            continue  # no provision text follows in this item
        if found := _locate_headings(lines, [k for k in block if opens[k]], end, flat, where, pos):
            spans += found[0]
            pos = found[1]
        n = end
    return spans


def _locate_headings(lines: list[str], heads: list[int], end: int, flat: str, where: list[int],
                     pos: int) -> tuple[list[tuple[int, int]], int] | None:
    """One span in the item's text per heading line of `heads`, each with the title lines below it (up to the next heading
    or `end`), and the position after the last. Every heading must occur exactly once after `pos`, else None."""
    spans = []
    for a, k in enumerate(heads):
        last = (heads[a + 1] if a + 1 < len(heads) else end) - 1
        want, _ = _squeeze(" ".join(lines[k : last + 1]))
        at = flat.find(want, pos)
        if at < 0 or flat.find(want, at + 1) >= 0:
            return None
        spans.append((where[at], where[at + len(want) - 1] + 1))
        pos = at + len(want)
    return spans, pos


def _title_follows(following: list[SourceItem] | None) -> bool:
    """The next items are the title of a bare "§ n" that ends an item (a short header, not itself a heading line) and
    then provision text: "§ 51" at the foot of a page, "Sonderbauten" and "(1) …" on the next."""
    nxt = list(following or [])
    if len(nxt) < 2 or nxt[0].label != "section_header":
        return False
    title = nxt[0].orig.strip()
    return (_heading_like(title) and not _content_line(title) and not PARAGRAPH_LINE.match(title)
            and not DIVISION_LINE.match(title) and _provision_text(nxt[1:]))  # fmt: skip


def _header_spans(item: SourceItem, lines: list[str], opens: list[bool], flat: str, where: list[int]) -> list[tuple[int, int]]:
    """A section header that holds several headings ("Teil 2 Allgemeine Bauvorschriften Abschnitt 1 Höhenlage § 3
    Versammlungsräume in Kellergeschossen"), each starting a printed line: one span per heading line with the title lines
    below it. Lines before the first heading (the end of a provision that Docling put into the header) stay outside every
    span. Nothing is cut for a single heading at the start, or when the header holds more than one § line (a contents
    list) or a heading's text does not occur exactly once."""
    heads = [k for k, o in enumerate(opens) if o]
    if (heads == [0] or sum(bool(PARAGRAPH_LINE.match(ln)) for ln in lines) > 1
            or any(not _title_line(lines, k) for k in range(heads[0], len(lines)))):  # fmt: skip
        return []
    located = _locate_headings(lines, heads, len(lines), flat, where, 0)
    return located[0] if located else []


def segment_item(item: SourceItem, open_number: int | None = None, headings: list[tuple[int, int]] | None = None) -> list[Segment]:
    """The segments of a Docling item. `headings`: spans of heading lines inside it (`heading_line_spans`); the text
    between them is segmented as if each piece were an item of its own (a piece after a heading starts a new provision)."""
    orig = item.orig
    whole = [Segment(start=0, end=len(orig))]
    if headings:
        out: list[Segment] = []
        edges = [0, *(x for span in headings for x in span), len(orig)]
        for k, (a, b) in enumerate(zip(edges, edges[1:])):
            while a < b and orig[a].isspace():
                a += 1
            b = len(orig[:b].rstrip())
            if a >= b:
                continue
            if k % 2:  # a heading line
                out.append(Segment(start=a, end=b, kind="heading"))
                continue
            piece = item.model_copy(update={"orig": orig[a:b], "marker": item.marker if a == 0 else None})
            out += [sg.model_copy(update={"start": sg.start + a, "end": sg.end + a})
                    for sg in segment_item(piece, open_number if a == 0 else None)]
        return out
    if item.label not in SPLITTABLE_LABELS or item.is_furniture or item.table is not None:
        return whole
    cuts = _paragraph_cuts(orig, open_number)
    labelled = sorted(m.end() for rx in (EMBEDDED_NOTE, EMBEDDED_FORMULA) for m in rx.finditer(orig))
    if not cuts and labelled:
        edges = [0, *labelled, len(orig)]
        return [Segment(start=a, end=len(orig[:b].rstrip()), kind=("note" if NOTE_LABEL.match(orig, a) else "formula") if k else "whole")
                for k, (a, b) in enumerate(zip(edges, edges[1:]))]  # fmt: skip
    if not cuts and not _list_cuts(orig, 0, len(orig)):
        return whole
    lead = LEADING_PARAGRAPH.match(orig)
    # the text before the first cut of an item without a leading marker continues the open paragraph: kind "intro"
    bounds: list[tuple[int, str | None, list[str]]] = [(0, f"({lead.group(1)}{lead.group(2)})" if lead else None, []), *cuts]
    kind = "paragraph" if cuts else "whole"
    segs: list[Segment] = []
    for i, (s, mk, flags) in enumerate(bounds):
        e = bounds[i + 1][0] if i + 1 < len(bounds) else len(orig)
        e = len(orig[:e].rstrip())  # the separating whitespace belongs to no segment
        if i == 0 and mk is None and cuts:  # unmarked text before the first embedded paragraph: it is not a paragraph itself
            segs.append(Segment(start=s, end=e, kind="intro", boundary_flags=flags))
            continue
        points = _list_cuts(orig, s, e)
        segs.append(Segment(start=s, end=len(orig[: points[0][0]].rstrip()) if points else e, marker=mk, kind=kind, boundary_flags=flags))  # fmt: skip
        for j, (ps, pmk, pflags) in enumerate(points):
            pe = points[j + 1][0] if j + 1 < len(points) else e
            segs.append(Segment(start=ps, end=len(orig[:pe].rstrip()), marker=pmk, kind="point", boundary_flags=pflags))
    return segs


def _segment_provenance(item: SourceItem, s: int, e: int) -> list[Provenance]:
    out = []
    for p in item.provenance:
        cs = p.charspan or (0, len(item.orig))
        lo, hi = max(s, cs[0]), min(e, cs[1])
        if lo < hi or (s == e == lo):
            out.append(Provenance(page_no=p.page_no, bbox=p.bbox, charspan=(lo, hi)))
    return out or [Provenance(page_no=p.page_no, bbox=p.bbox, charspan=(s, e)) for p in item.provenance[:1]]


def _exact_highlights(it: SourceItem, segs, derived: list[SourceItem], by_ref: dict, glyphs, maps: dict) -> None:
    """Set `highlight_boxes` on segments of a split item and on a reading-order-repaired item (see highlight.py)."""
    from odos.normalization.highlight import boxes_for, glyph_map

    def mapping(ref: str, text: str, prov):
        if ref not in maps:
            maps[ref] = glyph_map(text, [(p.page_no, p.bbox) for p in prov], glyphs)
        return maps[ref]

    if it.parts:  # slices of several Docling items (their verbatim Docling text)
        boxes = []
        for p in it.parts:
            src = by_ref.get(p.ref)
            m = mapping(p.ref, src.orig, src.provenance) if src is not None else None
            got = boxes_for(src.orig, p.start, p.end, m, glyphs) if m else None
            if not got:
                return
            boxes += got
        derived[0].highlight_boxes = boxes
        return
    if len(segs) < 2:
        return
    m = mapping(it.ref, it.orig, it.provenance)
    if m is None:
        return
    for d in derived:
        got = boxes_for(it.orig, d.span[0], d.span[1], m, glyphs) if d.span else None
        d.highlight_boxes = got or []


# the item is a piece of an overlap group re-ordered by `reading_order.interleaved_pieces`: every text-layer line of the
# region belongs to exactly one item, the region is one column and the pieces follow the lines top to bottom, so the
# reading order is the PDF's own. Its `order_flags` stay (no continuation merge across the cut, see parsing.continuation)
# but they are no doubt about the order (`parsing.builder.apply_source_fields`).
INTERLEAVED_ORDER_PROVEN = "reading_order_proven_by_pdf_text_layer_lines"


def _attach_lines(items: list[SourceItem], evidence) -> None:
    """Set `lines`: the visual PDF lines (``line_starts`` evidence) inside an item's exact line boxes, or inside its
    Docling box(es) when the item is the whole Docling item and no other item's box overlaps it. Elsewhere nothing is
    set: the lines of a box shared with other items prove nothing about one of them."""
    starts = getattr(evidence, "line_starts", None) or {}
    if not starts:
        return
    for it in items:
        if it.highlight_boxes:
            boxes = it.highlight_boxes
        elif it.segment_count == 1 and not it.parts and not it.order_flags and "layout_box_overlap" not in it.hygiene_flags:
            boxes = it.provenance
        else:
            continue
        got: list[ItemLine] = []
        for p in boxes:
            b = p.bbox
            if b is None or b.coord_origin.upper() != "BOTTOMLEFT":
                got = []
                break
            for ln in starts.get(p.page_no, []):
                if b.b - 1 <= (ln.top + ln.bottom) / 2 <= b.t + 1 and ln.left >= b.l - 2 and ln.right <= b.r + 2:
                    got.append(ItemLine(page=p.page_no, top=ln.top, left=ln.left, marker=ln.marker, body_left=ln.body_left))
        it.lines = got


def _cut(orig: str, segs: list[Segment], pieces) -> tuple[list[Segment], list[tuple[int, str | None]]]:
    """The segments cut at the boundaries of the re-ordered pieces (`reading_order.interleaved_pieces`), and the
    (rank, label) of the piece of each."""
    out, ranks = [], []
    for sg in segs:
        for start, end, rank, label in pieces:
            a, b = max(sg.start, start), min(sg.end, end)
            while a < b and orig[a].isspace():
                a += 1
            b = len(orig[:b].rstrip())
            if a < b:
                first = a == sg.start
                out.append(Segment(start=a, end=b, marker=sg.marker if first else None, kind="heading" if label else sg.kind,
                                   boundary_flags=sg.boundary_flags if first else []))
                ranks.append((rank, label))
    return out, ranks


def _derived_items(item: SourceItem, segs: list[Segment]) -> list[SourceItem]:
    if len(segs) == 1:
        st, fl = search_normalize(item.orig)
        return [item.model_copy(update={"search_text": st if st != item.orig else None, "hygiene_flags": [*item.hygiene_flags, *fl]})]  # fmt: skip
    out = []
    for i, sg in enumerate(segs):
        orig = item.orig[sg.start : sg.end]
        first = i == 0
        text = item.text if first and item.marker is None else orig
        if first and item.marker and orig.startswith(item.marker):
            text = orig[len(item.marker) :].lstrip()
        st, fl = search_normalize(orig)
        flags = ["split_from_merged_docling_item", f"segment_kind_{sg.kind}"] + fl
        if not first:
            flags.append("marker_derived_from_text")
        repairs = [r for r in item.text_repairs if sg.start <= r.start < sg.end]  # item-level offsets, like `span`
        docling = revert(orig, repairs, offset=sg.start) if item.docling_orig is not None else None
        if any(r.restored != r.docling for r in repairs):
            flags.append("text_restored_from_pdf_text_layer")
        out.append(SourceItem(
            ref=item.ref, label=item.label, layer=item.layer, orig=orig, text=text,
            marker=item.marker if first else sg.marker, enumerated=item.enumerated if first else True,
            group_ref=item.group_ref, provenance=_segment_provenance(item, sg.start, sg.end),
            span=(sg.start, sg.end), segment_index=i, segment_count=len(segs),
            boundary_flags=sg.boundary_flags, search_text=st if st != orig else None, hygiene_flags=flags,
            docling_orig=docling if docling != orig else None, text_repairs=repairs,
        ))  # fmt: skip
    return out


# ---- running headers / footers --------------------------------------------------------------------------------
def _signature(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip().lower()


# the bare marker of a legal heading whose title is printed on the line below: "§ 7", "Artikel 3", "Art. 12"
BARE_HEADING_MARKER = re.compile(r"^(?:§|Art\.|Artikel|ARTIKEL|Article|ARTICLE)\s*\d+[a-z]?$")


def _bottom_left(it: SourceItem, page_sizes: dict[int, tuple[float, float]]) -> tuple[int, float, float, float, float] | None:
    """(page, top, bottom, left, right) of a one-box item in bottom-left coordinates; None without a box."""
    if len(it.provenance) != 1 or it.provenance[0].bbox is None or it.provenance[0].page_no not in page_sizes:
        return None
    p = it.provenance[0]
    assert p.bbox is not None
    h = page_sizes[p.page_no][1]
    top, bottom = (p.bbox.t, p.bbox.b) if p.bbox.coord_origin.upper().startswith("BOTTOM") else (h - p.bbox.t, h - p.bbox.b)
    return p.page_no, top, bottom, p.bbox.l, p.bbox.r


def titled_heading_markers(items: list[SourceItem], page_sizes: dict[int, tuple[float, float]]) -> set[str]:
    """Refs of bare legal heading markers ("§ 7", "Artikel 3") whose title is set directly below them on the same page:
    the next item in reading order (Docling's own page headers and footers skipped) is a section header that starts
    below the marker within two marker heights and overlaps it horizontally. Such a line opens a provision at the top of
    a page; it is never a running header, although its signature ("§ #") repeats in the top band of many pages."""
    out: set[str] = set()
    for i, it in enumerate(items):
        if it.table is not None or not BARE_HEADING_MARKER.match(it.orig.strip()) or (box := _bottom_left(it, page_sizes)) is None:
            continue
        j = i + 1
        while j < len(items) and items[j].is_furniture:
            j += 1
        if j >= len(items) or items[j].label != "section_header" or (nxt := _bottom_left(items[j], page_sizes)) is None:
            continue
        page, top, bottom, left, right = box
        height = max(top - bottom, 1.0)
        if nxt[0] == page and nxt[1] <= bottom + 1.0 and bottom - nxt[1] <= 2 * height and nxt[3] < right and nxt[4] > left:
            out.add(it.ref)
    return out


def _following(items: list[SourceItem], furniture: dict[str, str], k: int, n: int = 3) -> list[SourceItem]:
    """The next `n` items of the body after item k (page furniture, page headers and footers skipped)."""
    out: list[SourceItem] = []
    for it in items[k + 1 :]:
        if len(out) == n:
            break
        if not (it.is_furniture or it.ref in furniture or it.label in ("page_header", "page_footer")):
            out.append(it)
    return out


def detect_running_furniture(items: list[SourceItem], page_sizes: dict[int, tuple[float, float]]) -> dict[str, str]:
    """ref -> "running_header" | "running_footer" for short lines repeated in the top/bottom band of many pages. A bare
    heading marker with its title directly below it (`titled_heading_markers`) is never one."""
    n_pages = max(len(page_sizes), 1)
    pages_by_sig: dict[tuple[str, str], set[int]] = defaultdict(set)
    where: dict[str, tuple[str, str]] = {}
    titled = titled_heading_markers(items, page_sizes)
    for it in items:
        text = it.orig.strip()
        if not text or len(text) > 200 or it.table is not None or len(it.provenance) != 1 or it.label == "footnote":
            continue
        if it.ref in titled:
            continue
        p = it.provenance[0]
        if p.bbox is None or p.page_no not in page_sizes:
            continue
        h = page_sizes[p.page_no][1]
        top, bottom = (p.bbox.t, p.bbox.b) if p.bbox.coord_origin.upper().startswith("BOTTOM") else (h - p.bbox.t, h - p.bbox.b)  # fmt: skip
        band = "running_header" if top >= h * (1 - HEADER_BAND) else "running_footer" if bottom <= h * HEADER_BAND else None
        if band is None:
            continue
        key = (band, _signature(text))
        pages_by_sig[key].add(p.page_no)
        where[it.ref] = key
    threshold = max(3, int(0.2 * n_pages))
    return {ref: key[0] for ref, key in where.items() if len(pages_by_sig[key]) >= threshold}


def recognise_page_footnotes(items: list[SourceItem], evidence) -> list[SourceItem]:
    """Page footnotes that Docling labelled as body text (it does on some platforms, and then a repeated "1 nach
    Landesrecht" even reads as a running footer). The PDF must prove all of it: the item begins with a footnote mark
    and its letters are set more than 1 pt smaller than the page's body text; nothing below it on its page is set in
    body size; and its mark stands above it as a footnote reference (a raised small mark that is neither a Satz
    number nor an exponent), on its page or on the page before. Such an item is labelled "footnote"."""
    from odos.normalization.source_marks import classify, is_reference

    sizes, body = getattr(evidence, "item_letter_size", None) or {}, getattr(evidence, "letter_size", None) or {}
    if not sizes or not body:
        return items

    def page_box(it: SourceItem):
        p = it.provenance[0] if len(it.provenance) == 1 else None
        return (p.page_no, p.bbox) if p is not None and p.bbox is not None and p.bbox.coord_origin.upper().startswith("BOTTOM") else (None, None)  # fmt: skip

    def small(it: SourceItem) -> bool:
        page, _ = page_box(it)
        return page in body and it.ref in sizes and sizes[it.ref] < body[page] - 1

    def referenced(key: str, page: int, below: float) -> bool:
        marks = [(mk, pg) for pg in (page, page - 1) for mk in (evidence.small_marks or {}).get(pg, [])]
        return any(mk.text.rstrip(")") == key and is_reference(classify(mk)) and (pg < page or mk.bottom > below) for mk, pg in marks)

    out = []
    for it in items:
        page, box = page_box(it)
        m = FOOTNOTE_START.match(it.orig)
        if (it.label in SPLITTABLE_LABELS and not it.is_furniture and it.table is None and m and box is not None and small(it)
                and not any(o is not it and page_box(o)[0] == page and o.ref in sizes and not small(o) and page_box(o)[1].b < box.t
                            for o in items)
                and referenced(m.group(1).rstrip(")"), page, box.t)):  # fmt: skip
            it = it.model_copy(update={"label": "footnote", "hygiene_flags": [*it.hygiene_flags, FOOTNOTE_FLAG]})
        out.append(it)
    return out


# ---- overlapping layout boxes ----------------------------------------------------------------------------------------
def detect_layout_overlaps(items: list[SourceItem], furniture: dict[str, str]) -> list[dict]:
    """Pairs of body items (not furniture, footnotes or tables) on the same page whose boxes overlap by more
    than OVERLAP_MIN_PT in both directions. Lines then belong to two layout regions at once, and Docling's
    reading order between the two items is not reliable."""
    boxes: dict[int, list[tuple[SourceItem, object]]] = defaultdict(list)
    for it in items:
        if it.is_furniture or it.table is not None or it.label == "footnote" or it.ref in furniture:
            continue
        for p in it.provenance:
            if p.bbox is not None:
                boxes[p.page_no].append((it, p.bbox))
    out = []
    for page in sorted(boxes):
        lst = boxes[page]
        for i, (a, x) in enumerate(lst):
            for b, y in lst[i + 1 :]:
                if a.ref == b.ref:
                    continue
                w = min(x.r, y.r) - max(x.l, y.l)
                h = min(max(x.t, x.b), max(y.t, y.b)) - max(min(x.t, x.b), min(y.t, y.b))  # either coordinate origin
                if w > OVERLAP_MIN_PT and h > OVERLAP_MIN_PT:
                    out.append({"page": page, "refs": [a.ref, b.ref], "overlap_pt": [round(w, 1), round(h, 1)]})
    return out


# ---- paragraph numbering context -------------------------------------------------------------------------------
def _open_paragraphs(items: list[SourceItem], furniture: dict[str, str]) -> dict[str, int]:
    """ref -> number n of the paragraph "(n)" that an item without a leading marker continues, where the neighbouring
    items prove it: the nearest preceding marked item ends in paragraph "(n)" (it leads with it, or with an earlier one
    whose numbering its embedded markers continue up to n), nothing but unmarked text lies between them, and no later
    item (before the numbering restarts at "(1)" or runs past n + 1) leads with "(n + 1)" itself.
    Only then can an embedded "(n + 1)" inside the item be the next paragraph, which Docling merged into it."""
    body = [it for it in items if not it.is_furniture and it.ref not in furniture and it.label != "footnote" and it.table is None]
    leads: list[int | None] = []
    for it in body:
        m = LEADING_PARAGRAPH.match(it.orig)
        leads.append(int(m.group(1)) if m and not m.group(2) else None)
    out: dict[str, int] = {}
    last: int | None = None
    since = 0  # unmarked items since the last leading marker
    for i, it in enumerate(body):
        if (lead := leads[i]) is not None:
            last, since = lead + len(_paragraph_cuts(it.orig)), 0  # "(1) … (2) …" in one item: paragraph 2 is open after it
            continue
        if it.label == "section_header":
            last = None  # a heading ends the paragraph sequence
            continue
        since += 1
        if last is None or it.label not in SPLITTABLE_LABELS or since > 6:
            continue
        later = next((n for n in leads[i + 1 : i + 40] if n is not None), None)
        if later == last + 1:
            continue  # the next paragraph is its own item: an embedded "(n + 1)" would be a reference
        out[it.ref] = last
    return out


def _box_top_bottom(p: Provenance, page_sizes: dict[int, tuple[float, float]]) -> tuple[float, float] | None:
    """(top, bottom) of a box as distances from the page's bottom edge (larger = higher on the page)."""
    if p.bbox is None or p.page_no not in page_sizes:
        return None
    h = page_sizes[p.page_no][1]
    if p.bbox.coord_origin.upper().startswith("BOTTOM"):
        return max(p.bbox.t, p.bbox.b), min(p.bbox.t, p.bbox.b)
    return h - min(p.bbox.t, p.bbox.b), h - max(p.bbox.t, p.bbox.b)


# a line that is nothing but a structural marker: a heading also where Docling labels it plain text
STRUCTURAL_MARKER = re.compile(r"(?:ANHANG|Anhang|ANLAGE|Anlage|Artikel|TEIL|Teil|KAPITEL|Kapitel|ABSCHNITT|Abschnitt)"
                               r"\s+(?:[IVXLC]+|\d+)[a-z]?|§\s*\d+[a-z]?")


def _heading_line(it: SourceItem) -> bool:
    return it.label == "section_header" or STRUCTURAL_MARKER.fullmatch(it.orig.strip()) is not None


def restore_page_top_headings(items: list[SourceItem], page_sizes: dict[int, tuple[float, float]],
                              furniture: dict[str, str]) -> tuple[list[SourceItem], list[dict]]:  # fmt: skip
    """Docling sometimes emits the heading block that tops a page ("ANHANG I" and its title line) after the whole
    body text of that page. The page geometry proves the printed order: the last body items Docling emitted for a
    page (at most four short lines, at least one of them a heading: a section header, or a line that is nothing but a
    structural marker such as "ANHANG I", which Docling may label plain text) that lie entirely above the first body
    item it emitted for that page are moved in front of that item. Nothing else is reordered; the moved items are
    flagged."""
    by_page: dict[int, list[int]] = defaultdict(list)
    for i, it in enumerate(items):
        if it.is_furniture or it.ref in furniture or it.label in ("footnote", "picture") or not it.provenance:
            continue
        for pg in it.pages:
            by_page[pg].append(i)
    moves: list[tuple[int, list[int]]] = []  # (index to insert before, indices to move)
    report: list[dict] = []
    for page, idx in sorted(by_page.items()):
        if len(idx) < 2:
            continue
        first = items[idx[0]]
        if first.pages[0] != page or first.table is not None:
            continue  # the page starts with the rest of the previous page's text: nothing stands above it
        box = _box_top_bottom(next(p for p in first.provenance if p.page_no == page), page_sizes)
        if box is None:
            continue
        tail: list[int] = []
        for i in reversed(idx[1:]):
            it = items[i]
            b = _box_top_bottom(it.provenance[0], page_sizes) if len(it.provenance) == 1 else None
            if b is None or it.table is not None or len(it.orig.strip()) > 200 or b[1] < box[0] - 1.0:
                break
            tail.insert(0, i)
        if not tail or len(tail) > 4 or len(tail) == len(idx) - 1 and len(idx) == 2 and not _heading_line(items[tail[0]]):
            continue
        if not any(_heading_line(items[i]) for i in tail):
            continue
        if tail != list(range(tail[0], tail[0] + len(tail))):
            continue  # other items stand between them in Docling's order: not one block
        moves.append((idx[0], tail))
        report.append({"page": page, "moved": [items[i].ref for i in tail], "before": first.ref})
    if not moves:
        return items, report
    moved = {i for _, t in moves for i in t}
    before = {target: t for target, t in moves}
    out: list[SourceItem] = []
    for i, it in enumerate(items):
        for j in before.get(i, []):
            out.append(items[j].model_copy(update={"hygiene_flags": [*items[j].hygiene_flags, HEADING_MOVED_FLAG]}))
        if i not in moved:
            out.append(it)
    return out, report


# ---- entry point ------------------------------------------------------------------------------------------------
def apply_hygiene(items: list[SourceItem], page_sizes: dict[int, tuple[float, float]], evidence=None) -> HygieneResult:
    """``evidence``: the PDF text layer (``reading_order.load_evidence``); without it nothing is repaired."""
    from odos.normalization.reading_order import WRAPPED_LINE_FLAG, interleaved_pieces, repair_reading_order, starts_visual_line
    from odos.normalization.source_text import restore_items

    items = recognise_page_footnotes(items, evidence)
    source = items
    furniture = detect_running_furniture(items, page_sizes)
    items, heading_moves = restore_page_top_headings(items, page_sizes, furniture)
    overlaps = detect_layout_overlaps(items, furniture)
    overlapping = {r for o in overlaps for r in o["refs"]}
    items, repairs = repair_reading_order(items, overlaps, evidence, segment_item)
    items = restore_items(items, evidence)  # characters Docling normalised away, from the PDF text layer
    pieces = interleaved_pieces(items, [r for r in repairs if not r["repaired"]], evidence)
    wrapped = {(p["ref"], p["rank"]) for r in repairs for p in r.get("pieces", []) if p["wraps"]}
    group_of = {ref: min(k for k, it in enumerate(items) if it.ref in {p["ref"] for p in r.get("pieces", [])})
                for r in repairs for ref in {p["ref"] for p in r.get("pieces", [])}}
    restored = {it.ref: it for it in items if it.docling_orig is not None}
    # accounting is against the canonical text: Docling's, plus the recorded repairs (which must undo exactly)
    canonical = [restored[i.ref] if i.ref in restored and revert(restored[i.ref].orig, restored[i.ref].text_repairs) == i.orig else i
                 for i in source]  # fmt: skip
    ranked: list[tuple[tuple, SourceItem]] = []  # (position, item): a re-ordered group sits where its first item was
    split_items = []
    glyphs = getattr(evidence, "glyph_lines", None) or {}
    by_ref = {i.ref: i for i in source}
    maps: dict[str, dict | None] = {}
    open_paragraph = _open_paragraphs(items, furniture)
    for k, it in enumerate(items):
        headings = heading_line_spans(it, evidence, _following(items, furniture, k))  # also inside an item re-ordered into pieces
        segs = [Segment(start=0, end=len(it.orig))] if it.parts else segment_item(it, open_paragraph.get(it.ref), headings)  # repaired: never re-segmented
        ranks: list[tuple[int, str | None]] = []
        if it.ref in pieces:
            segs, ranks = _cut(it.orig, segs, pieces[it.ref])
        derived = _derived_items(it, segs)
        if headings:  # a heading line the text layer proves inside a merged item becomes a header of its own
            for d, sg in zip(derived, segs):
                d.text = d.orig  # Docling's cleaned text is that of the whole item
                if sg.kind == "heading":
                    d.label, d.marker = "section_header", None
                    d.hygiene_flags = [*d.hygiene_flags, HEADING_CUT_FLAG]
                elif it.label == "section_header":  # provision text Docling merged into a header before its headings
                    d.label = "text"
                    d.hygiene_flags = [*d.hygiene_flags, "provision_text_cut_from_merged_header_by_pdf_text_layer"]
        for d, (rank, label) in zip(derived, ranks):  # re-ordered by the text layer: as reliable as a repaired item
            d.order_flags = [*d.order_flags, "layout_box_overlaps_other_item", "repaired_from_pdf_text_layer"]
            d.hygiene_flags = [*d.hygiene_flags, "reading_order_repaired_from_pdf_text_layer", INTERLEAVED_ORDER_PROVEN]
            if (it.ref, rank) in wrapped:  # only the first segment of the piece starts with that line
                wrapped.discard((it.ref, rank))
                d.hygiene_flags.append(WRAPPED_LINE_FLAG)
            if label:
                d.label, d.marker = label, None
                d.hygiene_flags.append(f"{label}_from_pdf_text_layer_line_size")
        if glyphs:  # elements covering only part of an item get exact rectangles, where the glyphs prove them
            _exact_highlights(it, segs, derived, by_ref, glyphs, maps)
        for d in derived:  # an inferred split boundary is proven when the segment starts its own line in the PDF
            if d.boundary_flags and starts_visual_line(evidence, d.pages[0] if d.pages else None, d.orig):
                d.boundary_flags = []
                d.hygiene_flags = [*d.hygiene_flags, "segment_boundary_verified_by_pdf_text_layer"]
        if it.ref in overlapping and it.ref not in pieces and "repaired_from_pdf_text_layer" not in it.order_flags:
            for d in derived:
                d.order_flags = [*d.order_flags, "layout_box_overlaps_other_item"]
                d.hygiene_flags = [*d.hygiene_flags, "layout_box_overlap"]
        if it.ref in furniture:
            leaked = not it.is_furniture
            for d in derived:
                d.hygiene_flags = [*d.hygiene_flags, furniture[it.ref]] + (["furniture_labelled_as_body_by_docling"] if leaked else [])  # fmt: skip
        if len(segs) > 1:
            split_items.append({
                "ref": it.ref, "pages": it.pages, "chars": len(it.orig), "segments": len(segs),
                "markers": [s.marker for s in segs],
                "uncertain_boundaries": [{"marker": s.marker, "flags": s.boundary_flags} for s in segs if s.boundary_flags],
            })  # fmt: skip
        ranked += [((group_of[it.ref], ranks[n][0], 0) if ranks else (k, 0, n), d) for n, d in enumerate(derived)]
    out = [d for _, d in sorted(ranked, key=lambda x: x[0])]
    _attach_lines(out, evidence)
    report = {
        "docling_items": len(source),
        "derived_items": len(out),
        "split_items": split_items,
        "segments_from_split_items": sum(s["segments"] for s in split_items),
        "uncertain_boundaries": sum(len(s["uncertain_boundaries"]) for s in split_items),
        "running_furniture": {
            "flagged_items": len(furniture),
            "labelled_as_body_by_docling": sorted(
                (r for r in furniture if not next(i for i in items if i.ref == r).is_furniture),
                key=lambda r: int(r.rsplit("/", 1)[1]),
            ),
        },
        "layout_overlaps": overlaps,
        "page_top_headings_restored": heading_moves,
        "reading_order_repairs": repairs,
        "search_text_flags": _count_flags(out),
        "accounting": check_accounting(canonical, out),
        "source_text_repairs": {"items": len(restored), "repairs": sum(len(i.text_repairs) for i in restored.values()),
                                "unresolved": sum(r.status == "unresolved" for i in restored.values() for r in i.text_repairs)},  # fmt: skip
    }
    return HygieneResult(items=out, report=report)


def _count_flags(items: list[SourceItem]) -> dict[str, int]:
    c: dict[str, int] = defaultdict(int)
    for it in items:
        for f in it.hygiene_flags:
            if f in ("soft_hyphen_removed", "spaced_reference_compacted", "letter_spacing_collapsed", "whitespace_normalised"):
                c[f] += 1
    return dict(sorted(c.items()))


def check_accounting(original: list[SourceItem], derived: list[SourceItem]) -> dict:
    """Every Docling item is represented; split items are tiled exactly (only whitespace between segments)."""
    by_ref: dict[str, list[tuple[int | None, int | None, str]]] = defaultdict(list)  # (start, end, text) per Docling item
    for d in derived:
        if d.parts:  # reading-order repair: orig is verbatim slices of several items joined by " "
            for p in d.parts:
                src = next(i.orig for i in original if i.ref == p.ref)
                by_ref[p.ref].append((p.start, p.end, src[p.start : p.end]))
        elif d.span is not None:
            by_ref[d.ref].append((d.span[0], d.span[1], d.orig))
        else:
            by_ref[d.ref].append((None, None, d.orig))
    problems = []
    for d in derived:
        if d.parts and " ".join(next(i.orig for i in original if i.ref == p.ref)[p.start : p.end].rstrip() for p in d.parts) != d.orig:  # fmt: skip
            problems.append({"ref": d.ref, "problem": "repaired_text_is_not_its_parts"})
    for it in original:
        parts = by_ref.get(it.ref, [])
        if not parts:
            problems.append({"ref": it.ref, "problem": "missing"})
            continue
        if len(parts) == 1 and parts[0][0] is None:
            if parts[0][2] != it.orig:
                problems.append({"ref": it.ref, "problem": "text_changed"})
            continue
        pos = 0
        for s, e, text in sorted(parts, key=lambda x: x[0] or 0):
            if s is None:
                problems.append({"ref": it.ref, "problem": "covered_twice"})
                continue
            if it.orig[pos:s].strip():
                problems.append({"ref": it.ref, "problem": "uncovered_text", "at": pos})
            if s < pos:
                problems.append({"ref": it.ref, "problem": "overlap", "at": s})
            if text != it.orig[s:e]:
                problems.append({"ref": it.ref, "problem": "segment_text_differs", "at": s})
            pos = e
        if it.orig[pos:].strip():
            problems.append({"ref": it.ref, "problem": "uncovered_text", "at": pos})
    return {"ok": not problems, "problems": problems}
