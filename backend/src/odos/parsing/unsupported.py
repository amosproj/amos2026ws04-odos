"""Content ODOS does not read, reported instead of silently missing.

ODOS reads digitally generated PDFs through their text layer. A page that the PDF prints only as an image (a scanned page)
has no text layer; Docling, run without OCR, extracts nothing or an empty picture from it. Such a page is reported with a
warning of the category ``unsupported_content``; nothing is guessed about what it shows.

A provision heading the text layer prints ("§ 24 Title") without a provision of that number in the model was lost or
merged by the extraction in a way the parser could not undo. It is reported (``PROVISION_NOT_EXTRACTED``) instead of
silently missing; nothing is inserted.
"""

from __future__ import annotations

import re

from odos.document_model import DocumentModel, ElementType, ParserWarning

IMAGE_ONLY_PAGE = "IMAGE_ONLY_PAGE_NOT_SUPPORTED"
PROVISION_NOT_EXTRACTED = "PROVISION_NOT_EXTRACTED"
_PRINTED = re.compile(r"^(§|Art\.|Artikel)\s*((\d+)([a-z]?))")
MIN_TEXT_CHARS = 1  # a page with fewer text-layer characters than this has no text layer


def report_image_only_pages(model: DocumentModel, items, evidence) -> list[int]:
    """Warn for every page whose text layer is empty while the page holds an image. Needs the PDF evidence (page inventory);
    without it nothing is reported. Returns the pages."""
    inventory = getattr(evidence, "page_inventory", None) or {}
    pages = sorted(no for no, inv in inventory.items() if inv.chars < MIN_TEXT_CHARS and inv.images > 0)
    for no in pages:
        read = sum(1 for it in items or [] if no in it.pages and not it.is_furniture and it.orig.strip())
        model.warnings.append(ParserWarning(
            code=IMAGE_ONLY_PAGE, severity="warning", category="unsupported_content",
            message=f"Page {no} is printed as an image only (no text layer, e.g. a scanned page). ODOS reads digitally generated "
                    f"PDFs through their text layer and does not run OCR, so this page is not part of the structure"
                    + (f" ({read} item(s) Docling extracted from it are kept as they are)." if read else "."),
        ))  # fmt: skip
    return pages


def report_unextracted_provisions(model: DocumentModel, evidence) -> list[str]:
    """Warn for every provision number the PDF text layer prints as a heading line (`PageInventory.provision_lines`) that
    no provision element of the model carries. Only for the provision sign the model uses ("§" or articles): an act
    numbered in § may quote article headings and the other way round. Without evidence nothing is reported; returns the
    numbers."""
    if evidence is None:
        return []
    signs = {ElementType.PARAGRAPH: "§", ElementType.ARTICLE: "Art."}
    present = {(signs[e.type], (e.number or "").lower()) for e in model.elements if e.type in signs and e.region == "body"}
    used = {sign for sign, _ in present}
    missing: dict[tuple[str, int, str], tuple[int, str]] = {}  # (sign, number, letter) -> first page and line printing it
    for no, page in sorted(evidence.page_inventory.items()):
        for line in page.provision_lines:
            m = _PRINTED.match(line)
            assert m is not None  # every provision line starts like one
            sign = "§" if m.group(1) == "§" else "Art."
            if sign in used and (sign, m.group(2).lower()) not in present:
                missing.setdefault((sign, int(m.group(3)), m.group(4)), (no, line))  # (a contents line or the heading)
    for (sign, digits, letter), (no, line) in sorted(missing.items()):
        number = f"{digits}{letter}"
        model.warnings.append(ParserWarning(
            code=PROVISION_NOT_EXTRACTED, severity="warning", category="extraction_uncertainty",
            message=f"{sign} {number} is printed in the PDF (page {no}: {line[:80]!r}) but no provision {sign} {number} was "
                    f"recognised: the extraction lost or merged its heading. Its text may sit in a neighbouring element; "
                    f"check the source.",
        ))  # fmt: skip
    return [f"{sign} {digits}{letter}" for sign, digits, letter in missing]
