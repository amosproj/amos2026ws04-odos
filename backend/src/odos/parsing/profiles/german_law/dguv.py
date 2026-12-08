"""Conservative DGUV cover/imprint support; the German provision grammar is unchanged.

Only a cover containing both a DGUV Vorschrift identifier and
Unfallverhütungsvorschrift activates these additions. No source text is deleted.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from odos.document_model import DocumentMetadata
from odos.normalization.docling_reader import SourceItem, read_docling_json
from odos.normalization.lang_de import MONTHS_UPPER

IDENTIFIER = re.compile(r"\bDGUV\s+Vorschrift\s+(\d+)\b", re.I)
DATE = r"(\d{1,2})\.\s*([A-Za-zÄÖÜäöüß]+)\s+(\d{4})"
PUBLISHER = re.compile(r"Deutsche\s+Gesetzliche\s+Unfallversicherung\s+e\.\s*V\.", re.I)
SECTION = re.compile(r"^§\s*\d+[a-z]?\b", re.I)


def is_dguv(items: list[SourceItem]) -> bool:
    cover_items = []
    for it in items:
        if it.is_page_furniture:
            continue
        if it.label == "section_header" and (SECTION.match(it.orig.strip())
                or it.orig.strip().lower() in {"inhaltsverzeichnis", "inhaltsübersicht"}):
            break
        if it.pages and max(it.pages) <= 2:
            cover_items.append(it.orig)
    cover = "\n".join(cover_items)
    return bool(re.search(r"^\s*DGUV\s+Vorschrift\s+\d+\s*$", cover, re.I | re.M)
                and re.search(r"Unfallverhütungsvorschrift", cover, re.I))


def cover_end(items: list[SourceItem]) -> int:
    """For a cover without TOC: keep material before the first confirmed § header."""
    return next((i for i, it in enumerate(items)
                 if not it.is_page_furniture and it.label == "section_header" and SECTION.match(it.orig.strip())), 0)


def publisher_start(items: list[SourceItem], body_start: int) -> int | None:
    """Only a separate final publisher/contact page, never a body mention or legal appendix.

    Require publisher + DGUV domain + contact label, no section/list/table or
    normative wording, and an earlier provision on an earlier page. A picture
    is accepted only with its already-extracted contact text on the same page. Otherwise
    leave everything in the original structure for review.
    """
    body = [(i, it) for i, it in enumerate(items) if i >= body_start and not it.is_page_furniture]
    sections = [(i, it) for i, it in body if it.label == "section_header" and SECTION.match(it.orig.strip())]
    if not sections:
        return None
    last_section_i, last_section = sections[-1]
    for i, it in body:
        if i <= last_section_i or not it.pages or not last_section.pages or min(it.pages) <= max(last_section.pages):
            continue
        tail = [(j, x) for j, x in body if j >= i]
        if any(not x.pages or x.pages != it.pages for _, x in tail):
            continue
        # Must start at the first non-furniture item on this page.
        if any(j < i and set(x.pages) & set(it.pages) for j, x in body):
            continue
        text = " ".join(x.orig for _, x in tail)
        if (PUBLISHER.search(text) and re.search(r"(?:www\.|@)dguv\.de\b", text, re.I)
                and re.search(r"\b(?:Telefon|Fax|E-Mail|Internet)\s*:", text, re.I)
                and not re.search(r"\b(?:muss|müssen|darf|dürfen|hat|haben|sind|ist|soll|sollen)\b", text, re.I)
                and not any(SECTION.match(x.orig.strip()) or x.table is not None
                            or x.label in {"list_item", "table"}
                            or (x.label == "picture" and not any(
                                child.nested_in == x.ref and child.pages == x.pages
                                and _contact_details(child.orig) for _, child in tail))
                            or re.match(r"^(?:Anlage|Anhang|\(\d+\)|\d+[.)])", x.orig.strip(), re.I)
                            for _, x in tail)):
            return i
    return None


def _contact_details(text: str) -> bool:
    return bool(re.search(r"(?:www\.|@)dguv\.de\b", text, re.I)
                and re.search(r"\b(?:Telefon|Fax|E-Mail|Internet)\s*:", text, re.I))


def include_contact_text(path: Path, items: list[SourceItem]) -> list[SourceItem]:
    """Recover only already-extracted contact text inside a confirmed DGUV final-page picture.

    No OCR and no general nested-item switch: non-DGUV and uncertain pages return
    the original list. Other pictures/tables and legal provisions are untouched.
    """
    if not is_dguv(items):
        return items
    last_page = max((p for it in items for p in it.pages), default=0)
    pictures = {it.ref for it in items if it.label == "picture" and it.pages == [last_page]}
    if not pictures:
        return items
    _, expanded = read_docling_json(path, include_nested=True)
    existing = {it.ref for it in items}
    children = [it for it in expanded if it.ref not in existing and it.nested_in in pictures
                and it.pages == [last_page]]
    if not children:
        return items
    merged = []
    for it in items:
        merged.append(it)
        merged.extend(child for child in children if child.nested_in == it.ref)
    # The full page still must pass publisher/contact and no-legal-content guards.
    return merged if publisher_start(merged, 0) is not None else items


def _valid_date(match: re.Match | None) -> str | None:
    if match is None or match[2].upper() not in MONTHS_UPPER:
        return None
    try:
        return date(int(match[3]), MONTHS_UPPER[match[2].upper()], int(match[1])).isoformat()
    except ValueError:
        return None


def finish_metadata(meta: DocumentMetadata, front: list[SourceItem]) -> DocumentMetadata:
    text = " ".join(it.orig for it in front)
    text = re.sub(r"\s+", " ", text).strip()
    identifier = IDENTIFIER.search(text)
    if identifier is None:
        return meta
    meta.short_title = f"DGUV Vorschrift {identifier[1]}"
    meta.document_number = identifier[1]
    meta.document_type = "Unfallverhütungsvorschrift"
    title = re.search(r"Unfallverhütungsvorschrift\s+(.+?)(?=\s+vom\s+\d|\s+in der Fassung|$)", text, re.I)
    meta.title = f"{meta.short_title} – {title[1].strip()}" if title else meta.short_title
    original = re.search(r"(?<!Fassung )\bvom\s+" + DATE, text, re.I)
    if original and (original_date := _valid_date(original)):
        meta.ausfertigungsdatum = date.fromisoformat(original_date).strftime("%d.%m.%Y")
    edition = re.search(r"in der Fassung vom\s+" + DATE, text, re.I)
    if edition and (iso_date := _valid_date(edition)):
        meta.stated_version_text = edition[0]
        meta.version_year_month = iso_date[:7]
    return meta
