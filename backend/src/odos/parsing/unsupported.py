"""Content ODOS does not read, reported instead of silently missing.

ODOS reads digitally generated PDFs through their text layer. A page that the PDF prints only as an image (a scanned page)
has no text layer; Docling, run without OCR, extracts nothing or an empty picture from it. Such a page is reported with a
warning of the category ``unsupported_content``; nothing is guessed about what it shows.
"""

from __future__ import annotations

from odos.document_model import DocumentModel, ParserWarning

IMAGE_ONLY_PAGE = "IMAGE_ONLY_PAGE_NOT_SUPPORTED"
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
