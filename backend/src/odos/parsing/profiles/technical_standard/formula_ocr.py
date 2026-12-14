"""Read a raster formula when Docling found its box but supplied no expression."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
from pathlib import Path
import shutil
import subprocess

from PIL import Image, ImageChops

from odos.normalization.docling_reader import SourceItem
from odos.parsing.profiles.technical_standard.expressions import EQUATION_NUMBER_RX, is_formula


def read_image_formulas(pdf: Path, items: list[SourceItem]) -> dict[str, str]:
    candidates = [
        item for item in items
        if item.label == "formula" and not item.is_furniture
        and not EQUATION_NUMBER_RX.sub("", item.orig).strip() and len(item.provenance) == 1
        and item.provenance[0].bbox is not None
    ]
    executable = shutil.which("tesseract") if candidates else None
    if not executable:
        return {}

    import pypdfium2 as pdfium  # type: ignore[import-untyped]
    from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE  # type: ignore[import-untyped]

    results = {}
    with pdfium.PdfDocument(pdf) as doc:
        for item in candidates:
            source = item.provenance[0]
            box = source.bbox
            if box is None or not 1 <= source.page_no <= len(doc):
                continue
            with closing(doc[source.page_no - 1]) as page:
                width, height = page.get_size()
                left, bottom, right, top = box.l, box.b, box.r, box.t
                if box.coord_origin.upper().startswith("TOP"):
                    bottom, top = height - bottom, height - top
                if not any(
                    min(right, r) > max(left, l) and min(top, t) > max(bottom, b)
                    for l, b, r, t in (
                        obj.get_bounds() for obj in page.get_objects(filter=(FPDF_PAGEOBJ_IMAGE,), max_depth=3)
                    )
                ):
                    continue
                left, bottom = max(0.0, left - 3), max(0.0, bottom - 3)
                right, top = min(width, right + 3), min(height, top + 3)
                if right <= left or top <= bottom or (right - left) * (top - bottom) > 40000:
                    continue
                with closing(page.render(scale=3, crop=(left, bottom, width - right, height - top))) as bitmap:
                    image = bitmap.to_pil().convert("L")
                if expression := _read_line(executable, image):
                    results[item.ref] = expression
    return results


def _read_line(executable: str, image: Image.Image) -> str:
    ink = ImageChops.invert(image).point(lambda value: 255 if value > 100 else 0)
    if (bounds := ink.getbbox()) is None:
        return ""
    image = image.crop(bounds)
    if image.height < 3 or image.width > 40 * image.height:
        return ""
    height = 26
    image = image.resize((round(image.width * height / image.height), height), Image.Resampling.LANCZOS)
    projection, _ = ImageChops.invert(image).point(lambda value: 255 if value > 100 else 0).getprojection()
    # Add a little space between separated glyphs. This helps the OCR engine
    # distinguish short operands and operators in an isolated equation.
    padded = Image.new("L", (int(image.width * 1.4) + 60, height + 60), 255)
    offset = 20
    gap = 0
    for column, marked in enumerate(projection):
        if marked:
            offset += round(gap * 1.35)
            gap = 0
            padded.paste(image.crop((column, 0, column + 1, height)), (offset, 30))
            offset += 1
        else:
            gap += 1

    with BytesIO() as data:
        padded.save(data, format="PNG")
        try:
            result = subprocess.run(
                [executable, "stdin", "stdout", "-l", "eng", "--psm", "7", "makebox"],
                input=data.getvalue(), capture_output=True, timeout=5, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
    glyphs: list[tuple[str, int, int]] = []
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        try:
            char, left_text, _, right_text, _, _ = line.rsplit(maxsplit=5)
            glyphs.append((char, int(left_text), int(right_text)))
        except ValueError:
            return ""
    text = ""
    for i, (char, left, right) in enumerate(glyphs):
        if i and left - glyphs[i - 1][2] >= height / 3:
            text += " "
        if char in ("x", "X") and 0 < i < len(glyphs) - 1:
            before, after = glyphs[i - 1], glyphs[i + 1]
            if before[0].isalnum() and after[0].isalnum() and min(left - before[2], after[1] - right) >= height / 3:
                char = "×"  # isolated cross between operands, rather than a letter in a name
        text += char
    return text if is_formula(text) else ""
