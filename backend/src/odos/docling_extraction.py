"""PDF extraction with Docling.

Converts a PDF into a DoclingDocument and writes two artifacts:
``docling_raw.json`` (full structure and provenance) and ``extracted.md``
(for human inspection).

Docling runs in a short-lived child process (``python -m odos.docling_extraction``), one per document:

- When a document needs more memory than the machine or container has, the kernel kills the child, not the
  server. The caller gets :class:`ExtractionOutOfMemory` and the backend keeps serving.
- Everything Docling allocated (models, page buffers, allocator arenas, per-thread PyTorch state) is returned to
  the operating system when the child exits. One long-lived process kept growing from document to document.

The converter bounds how many pages are in flight between Docling's stages (see ``build_converter``). This
changes only buffering: every page is processed exactly as before and the output is byte-identical.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from odos.artifact_names import DOCLING_MARKDOWN, DOCLING_RAW

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter

log = logging.getLogger("odos.docling_extraction")

PARENT_PID_ENV = "ODOS_DOCLING_PARENT_PID"
_PR_SET_PDEATHSIG = 1  # linux/prctl.h

# Pages buffered in front of each Docling stage (Docling's default: 100) and decoded ahead by the PDF parser
# (docling-parse default: 32). Every buffered page holds its parsed text cells and its rendered page image,
# 10-40 MB each. Parsing and rendering are about ten times faster than the layout model, so with the defaults a
# large document soon had about 230 parsed pages waiting in memory, and up to 100 more in front of each later stage
# when a slow table page held the pipeline up: 380 pages of dense tables needed more than 5 GB. These bounds keep
# enough pages ahead of the slowest stage to stay busy (processing time stays close to the defaults, see
# Documentation/large-document-processing.md) while the page buffers no longer grow with the page count.
PAGE_QUEUE_SIZE = 24
PARSER_LOOKAHEAD_PAGES = 8


class ExtractionResult(BaseModel):
    source: Path
    json_path: Path
    markdown_path: Path
    status: str
    pages: int
    text_items: int
    tables: int
    warnings: list[str]


class ExtractionError(RuntimeError):
    """Docling did not finish the document (the child process failed); the details are in the server log."""


class ExtractionOutOfMemory(ExtractionError):
    """The Docling process was killed (SIGKILL), which in practice means the operating system ran out of memory
    for it. Code that stops a child on purpose must use SIGTERM, so that it is not reported as out of memory."""


def build_converter(do_ocr: bool = False) -> DocumentConverter:
    """OCR is off by default: gesetze-im-internet.de PDFs have a text layer."""
    from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(do_ocr=do_ocr, queue_max_size=PAGE_QUEUE_SIZE)
    backend_options = ThreadedDoclingParseBackendOptions(
        max_concurrent_results=PARSER_LOOKAHEAD_PAGES
    )
    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_options=options, backend_options=backend_options
            )
        }
    )


def extract_pdf(
    pdf_path: Path, output_dir: Path, do_ocr: bool = False
) -> ExtractionResult:
    """Run Docling on the PDF in a child process; it writes ``docling_raw.json`` and ``extracted.md`` to
    ``output_dir``. Raises :class:`ExtractionOutOfMemory` when the child was killed, :class:`ExtractionError`
    when it failed otherwise."""
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    fd, result_name = tempfile.mkstemp(prefix="odos-docling-", suffix=".json")
    os.close(fd)
    result_file = Path(result_name)
    try:
        cmd = [
            sys.executable,
            "-m",
            "odos.docling_extraction",
            str(pdf_path),
            str(output_dir),
            str(result_file),
        ]
        if do_ocr:
            cmd.append("--ocr")
        # the child's log lines and Docling's warnings go to this process's stderr, i.e. the server log
        # (if this thread is interrupted while waiting, subprocess.run kills the child before re-raising)
        env = os.environ | {PARENT_PID_ENV: str(os.getpid())}
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, env=env, check=False)
        if proc.returncode == -signal.SIGKILL:
            log.error(
                "Docling was killed while extracting %s (out of memory)", pdf_path.name
            )
            raise ExtractionOutOfMemory(
                f"Docling was killed while extracting {pdf_path.name} (out of memory)."
            )
        if proc.returncode != 0 or result_file.stat().st_size == 0:
            raise ExtractionError(
                f"Docling failed on {pdf_path.name} (exit status {proc.returncode})."
            )
        return ExtractionResult.model_validate_json(
            result_file.read_text(encoding="utf-8")
        )
    finally:
        result_file.unlink(missing_ok=True)


def convert_in_process(
    pdf_path: Path, output_dir: Path, do_ocr: bool = False
) -> ExtractionResult:
    """The conversion itself, in the calling process: what the child process of ``extract_pdf`` runs."""
    result = build_converter(do_ocr).convert(pdf_path)
    doc = result.document

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / DOCLING_RAW
    markdown_path = output_dir / DOCLING_MARKDOWN

    doc.save_as_json(json_path)
    doc.save_as_markdown(markdown_path)

    return ExtractionResult(
        source=Path(pdf_path),
        json_path=json_path,
        markdown_path=markdown_path,
        status=str(result.status.value),
        pages=len(doc.pages),
        text_items=len(doc.texts),
        tables=len(doc.tables),
        warnings=[str(e.error_message) for e in result.errors],
    )


def load_raw_json(json_path: Path) -> dict:
    return json.loads(Path(json_path).read_text(encoding="utf-8"))


def _exit_with_parent() -> None:
    """Never outlive the server: on Linux the kernel kills this process when its parent dies (a crash or a
    development reload would otherwise leave a Docling child running for minutes with gigabytes of memory). A
    parent that is already gone ends the child at once."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(
            _PR_SET_PDEATHSIG, signal.SIGKILL
        )
    except (OSError, AttributeError):
        pass  # not Linux: only the check below
    parent = os.environ.get(PARENT_PID_ENV)
    if parent and os.getppid() != int(parent):
        raise SystemExit(1)


def _child_main(argv: list[str]) -> int:
    """``python -m odos.docling_extraction PDF OUTPUT_DIR RESULT_FILE [--ocr]``: the child process of extract_pdf."""
    pdf, out, result_file = (Path(a) for a in argv[:3])
    _exit_with_parent()
    try:
        # if memory runs out, the kernel should pick this process, never the server that started it
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass  # not Linux, or not permitted: the server is still protected by being much smaller
    res = convert_in_process(pdf, out, do_ocr="--ocr" in argv[3:])
    result_file.write_text(res.model_dump_json(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    try:
        code = _child_main(sys.argv[1:])
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
    except BaseException:  # noqa: BLE001 - reported to the server log; the parent sees the exit status
        import traceback

        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    # Skip the interpreter teardown: Docling's model threads can abort or block it ("terminate called without an
    # active exception"), which would turn a finished extraction into a failure or keep the parent waiting.
    os._exit(code)
