"""Metadata of a document whose identifier belongs to no known standard family (an association's, a company's or a
project's specification): read from labelled cover fields, the running header and the cover title.

Values are copied as printed. Where the sources disagree, nothing is chosen and the disagreement is reported. Such an
identifier never makes a document a technical standard: recognition relies on the families and the clause structure.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from odos.document_model import DocumentMetadata, Element, ElementType as T
from odos.normalization.lang_de import MONTHS

_ENGLISH_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_MONTHS = {**{k.lower(): v for k, v in MONTHS.items()}, **{m.lower(): i for i, m in enumerate(_ENGLISH_MONTHS, 1)}}
_LANGUAGES = {"deutsch": "de", "german": "de", "englisch": "en", "english": "en", "französisch": "fr", "french": "fr", "français": "fr"}

LABELS = {
    "identifier": ("kennung", "dokumentkennung", "dokumentnummer", "dokumentennummer", "dokument-nr", "dokument-id", "referenznummer",
                   "nummer", "identifier", "document identifier", "document number", "document no", "document id", "reference number",
                   "specification number", "number"),
    "edition": ("ausgabe", "ausgabedatum", "fassung", "edition", "issue", "issue date", "date of issue", "publication date", "stand", "version",
                "revision", "datum", "date"),
    "language": ("sprache", "language"),
    "title": ("titel", "dokumenttitel", "title", "document title"),
}  # fmt: skip
_LABEL = {label: field for field, labels in LABELS.items() for label in labels}
_EDITION_WORD = r"(?:Ausgabe|Fassung|Edition|Issue|Version|Revision|Rev\.?|Stand)"
# letters/digit groups joined by hyphens, slashes, dots or single spaces, starting with a capital and holding a digit
_IDENTIFIER = r"(?=[^:|]{0,60}?\d)[A-Z][A-Za-z0-9]*(?:[-‑–/_. ][A-Z0-9][A-Za-z0-9]*)+"
IDENTIFIER_VALUE_RX = re.compile(rf"^{_IDENTIFIER}$")
RUNNING_ID_RX = re.compile(  # unlabelled, so it must also look like a designation: two capitals in a row ("Part 3" does not)
    rf"^(?=[^:|]*?[A-Z]{{2}})(?P<id>{_IDENTIFIER}?)(?::(?P<issue>(?:19|20)\d{{2}}(?:-\d{{2}}(?:-\d{{2}})?)?))?"
    rf"(?:\s*[/|,;–—]\s*(?P<edition>{_EDITION_WORD}\s*[\w.]+))?$"
)
_FIELD_LINE_RX = re.compile(r"^([^:|]{2,30}?)\s*:\s+(\S.*)$")
# where a further known label starts inside a line: the layout model joins consecutive "Label: value" lines into one item
_NEXT_FIELD_RX = re.compile(rf"\b(?:{'|'.join(re.escape(label) for label in sorted(_LABEL, key=len, reverse=True))})\.?\s*:\s", re.I)


def year_month(text: str) -> str | None:
    """"YYYY-MM" of a printed date: "2091-03-01", "30. November 2091", "November 30, 2091", "March 2091", "01.03.2091"."""
    if m := re.search(r"\b((?:19|20)\d{2})-(0[1-9]|1[0-2])(?:-\d{2})?\b", text):
        return f"{m.group(1)}-{m.group(2)}"
    if m := re.search(r"\b\d{1,2}\.(0?[1-9]|1[0-2])\.((?:19|20)\d{2})\b", text):
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    for m in re.finditer(r"\b([A-Za-zÄä]+)\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?((?:19|20)\d{2})\b", text):
        if month := _MONTHS.get(m.group(1).lower()):
            return f"{m.group(2)}-{month:02d}"
    return None


def _label(text: str) -> str | None:
    return _LABEL.get(re.sub(r"\s+", " ", text).strip().rstrip(".:").lower())


def _field_lines(text: str) -> list[str]:
    out = []
    for line in re.split(r"\n|\s\|\s", text):
        bounds = sorted({0, *(m.start() for m in _NEXT_FIELD_RX.finditer(line)), len(line)})
        out += [line[a:b] for a, b in zip(bounds, bounds[1:])]
    return out


def _fields(cover: list[Element]) -> dict[str, list[tuple[str, Element]]]:
    """Labelled values of the cover: rows of a two-column table, and lines "Label: value" (also between "|")."""
    found: dict[str, list[tuple[str, Element]]] = {}
    for el in cover:
        pairs = []
        if el.table is not None:
            pairs = [(row[0], row[1]) for row in el.table.rows if len(row) >= 2]
        else:
            for line in _field_lines(el.original_text):
                if m := _FIELD_LINE_RX.match(line.strip()):
                    pairs.append((m.group(1), m.group(2)))
        for label, value in pairs:
            value = re.sub(r"\s+", " ", value).strip()
            if value and (field := _label(label)):
                found.setdefault(field, []).append((value, el))
    return found


def _running(furniture: list[Element]) -> dict[str, dict]:
    """Identifiers printed with an issue or edition in a header or footer that repeats on several pages."""
    found: dict[str, dict] = {}
    for el in furniture:
        m = RUNNING_ID_RX.match(el.original_text.strip())
        if not m or not (m["issue"] or m["edition"]):
            continue
        entry = found.setdefault(m["id"].replace("‑", "-"), {"pages": set(), "issue": m["issue"], "edition": m["edition"], "el": el})
        entry["pages"].update(el.pages)
    return {k: v for k, v in found.items() if len(v["pages"]) >= 2}


def _title_element(cover: list[Element]) -> tuple[Element, Element | None] | None:
    """The heading of the first page printed in the tallest box, and the heading directly below it (the subtitle)."""
    headings = [e for e in cover if e.table is None and e.docling_label in ("title", "section_header") and e.pages[:1] == [1]]
    if not headings:
        return None

    def height(e: Element) -> tuple[bool, float]:
        box = next((p.bbox for p in e.provenance if p.bbox is not None), None)
        return e.docling_label == "title", abs(box.t - box.b) if box else 0.0

    best = max(headings, key=height)
    k = cover.index(best)
    below = cover[k + 1] if k + 1 < len(cover) and cover[k + 1] in headings else None
    return best, below


_EDITION_LINE_RX = re.compile(rf"^{_EDITION_WORD}\s*[:]?\s*\S.{{0,60}}$", re.I)
# lines of a cover that are never its title: banners of the issuing level, classification codes, replacement notes
_NOT_A_TITLE_RX = re.compile(r"^(?:(?:EUROPÄISCHE|EUROPEAN|INTERNATIONALE?|INTERNATIONAL|DEUTSCHE|NATIONAL)\s+(?:NORM|STANDARD|SPECIFICATION)\b"
                             r"|ICS\b|Ersatz\s+für|Supersedes|Replaces|Entwurf\b|Draft\b)", re.I)


def _edition_line(cover: list[Element]) -> tuple[str, Element] | None:
    """The one edition statement of the first pages: a short line that starts with an edition word and holds a number or date."""
    found = [(re.sub(r"\s+", " ", e.original_text).strip(), e) for e in cover if e.table is None]
    found = [(t, e) for t, e in found if _EDITION_LINE_RX.match(t) and re.search(r"\d", t) and "\n" not in t]
    return found[0] if len({t for t, _ in found}) == 1 else None


def _titles(cover: list[Element], meta: DocumentMetadata) -> list[Element]:
    """Cover headings that may be the title: no identifier, edition or date line, no banner."""
    out = []
    for e in cover:
        t = re.sub(r"\s+", " ", e.original_text).strip()
        if (not t or (meta.document_number and meta.document_number in t) or _EDITION_LINE_RX.match(t) or _NOT_A_TITLE_RX.match(t)
                or (year_month(t) and len(t) < 40) or not re.search(r"[^\W\d_]{3,}", t)):
            continue
        out.append(e)
    return out


def apply_cover_metadata(meta: DocumentMetadata, elements: list[Element], furniture: list[Element], root_id: str,
                         note_field: Callable[[str, Element], None], report: Callable[[str, str, Element | None], None]) -> None:  # fmt: skip
    """Fills what the identifier line of a known family would have supplied, only where it is still empty."""
    cover = [e for e in elements if e.parent_id == root_id and e.region == "front" and e.type in (T.FRONT_MATTER, T.TABLE)
             and e.pages and e.pages[0] <= 2]  # fmt: skip
    fields = _fields(cover)

    if meta.document_number is None:
        labelled = {v.replace("‑", "-"): el for v, el in fields.get("identifier", []) if IDENTIFIER_VALUE_RX.match(v)}
        running = _running(furniture)
        agreed = [i for i in labelled if i in running] or list(labelled or running)
        if len(agreed) == 1 and (not labelled or not running or agreed[0] in running):
            number = agreed[0]
            head = running.get(number)
            source = labelled.get(number) or head["el"]
            editions = fields.get("edition", [])
            statement = editions[0][0] if editions else (head["edition"] if head else None)
            issue = head["issue"] if head else None
            dated = {d for d in (year_month(v) for v, _ in editions) if d}
            when = issue[:7] if issue and len(issue) >= 7 else (dated.pop() if not issue and len(dated) == 1 else None)
            if issue and dated and when not in dated:
                report("TS_METADATA_CONFLICT", f"The running header states issue {issue}, the cover {', '.join(sorted(dated))}.", source)
            meta.document_number = number
            meta.short_title = f"{number}:{issue}" if issue else number
            note_field("document_number", source)
            note_field("short_title", source)
            if statement or issue:
                meta.stated_version_text = meta.stated_version_text or statement or issue
                note_field("stated_version_text", editions[0][1] if editions else source)
            if when and meta.version_year_month is None:
                meta.version_year_month = when
                note_field("version_year_month", source if issue else editions[0][1])
            report("TS_IDENTIFIER_OUTSIDE_KNOWN_FAMILIES",
                   f"Identifier {number!r} belongs to no known standard family; it was read from the cover or running header.", source)  # fmt: skip
        elif labelled or running:
            names = ", ".join(sorted({*labelled, *running}))
            report("TS_METADATA_CONFLICT", f"Several possible document identifiers ({names}): none was chosen.", None)

    if meta.language is None and meta.document_type is None:  # a known family states its language edition itself
        codes = {_LANGUAGES[v.lower()] for v, _ in fields.get("language", []) if v.lower() in _LANGUAGES}
        if len(codes) == 1:
            meta.language = codes.pop()
            note_field("language", fields["language"][0][1])

    if not fields.get("edition") and (line := _edition_line(cover)) is not None:  # "Ausgabe 1.0 / April 2091", "Edition 7.0 2090-04"
        text, el = line
        when, have = year_month(text), meta.version_year_month or ""
        if when and len(have) >= 7 and when != have[:7]:
            report("TS_METADATA_CONFLICT", f"The identifier states issue {have}, the cover edition line {when}; the identifier's is kept.", el)
        elif when and (not have or when.startswith(have)):  # a year-only identifier ("ISO 9900001:2091") gains the month
            meta.version_year_month = when
            note_field("version_year_month", el)
        meta.stated_version_text = text
        note_field("stated_version_text", el)

    if meta.title is not None and meta.document_number and meta.document_number in meta.title and (found := _title_element(_titles(cover, meta))):
        el, _ = found  # a known family's identifier line is no title: the cover prints the title as a heading of its own
        meta.title = re.sub(r"\s+", " ", el.original_text).strip()
        note_field("title", el)
        report("TS_TITLE_FROM_COVER", "The title is the most prominent heading of the first page beside the identifier.", el)
    if meta.title is None:
        if titles := fields.get("title"):
            meta.title = titles[0][0]
            note_field("title", titles[0][1])
        elif found := _title_element(cover):
            el, below = found
            meta.title = re.sub(r"\s+", " ", el.original_text).strip()
            note_field("title", el)
            if below is not None and meta.subject is None:
                meta.subject = re.sub(r"\s+", " ", below.original_text).strip()
                note_field("subject", below)
            report("TS_TITLE_FROM_COVER", "The title is the most prominent heading of the first page.", el)
