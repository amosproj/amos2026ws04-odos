"""The ODOS API for the offline browser tests (frontend/e2e/), started by Playwright (frontend/playwright.config.ts).

Everything is the real application (API, parser, Legal JSON export, rule extraction workflow, review, PostgreSQL) except
the two parts that need the outside world:

* the Docling conversion (downloads layout models) is replaced by synthetic Docling JSON of an invented law;
* the Bedrock model is a fake that answers with invented rules.

Nothing can be billed or leave the machine: AWS settings and .env are ignored, botocore's send is replaced
(aws_guard) and connections to anything but this machine are refused. The database is the `_test` database of the test
suite (see conftest.py); it is emptied at the start.
"""

import io
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "src")]

import botocore.endpoint  # noqa: E402
from aws_guard import isolated_aws_environment, refuse_send  # noqa: E402

PORT = int(os.environ.get("ODOS_E2E_API_PORT", "8765"))
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def isolate(work: Path) -> None:
    values, removed = isolated_aws_environment(work)
    for name in removed:
        os.environ.pop(name, None)
    os.environ.update(values)
    os.environ.update(
        ODOS_LLM_RUNS_DIR=str(work / "runs"),
        ODOS_RULE_EXTRACTION_ARCHIVE_DIR=str(work / "archive"),
        ODOS_RULE_EXTRACTION_REPORT_DIR=str(work / "reports"),
        ODOS_STORAGE_DIR=str(work / "storage"),
        ODOS_DATABASE_ENABLED="1",
        POSTGRES_DB=os.environ.get("ODOS_TEST_DATABASE", "odos_test"),
        AWS_BEARER_TOKEN_BEDROCK="e2e-key-not-real",  # the API only offers extraction with a configured key
    )
    botocore.endpoint.Endpoint._send = refuse_send
    connect = socket.socket.connect

    def local_connect(self, address):
        if isinstance(address, tuple) and address[0] not in LOOPBACK:
            raise OSError(f"the browser tests run offline: connection to {address[0]} refused")
        return connect(self, address)

    socket.socket.connect = local_connect


def empty_database() -> None:
    from conftest import SCHEMAS, require_test_database

    from odos.database import connect

    require_test_database(os.environ["POSTGRES_DB"])
    with connect() as conn:
        require_test_database(conn.execute("SELECT current_database()").fetchone()[0])
        for schema in SCHEMAS:
            conn.execute(schema.read_text(encoding="utf-8"))
        conn.execute("TRUNCATE documents CASCADE")


# ── the invented law ──────────────────────────────────────────────────────────────────────────────────────────────────

SCOPE_TEXT = "(1) Dieses erfundene Gesetz gilt für Quirlophone."
WIDTH_TEXT = "(1) Das Glimmrad muss mindestens 37 mm breit sein."
POCKET_TEXT = "(2) Für Taschenquirlophone genügen 20 mm."
LINES = [("section_header", "§ 1 Anwendungsbereich"), ("text", SCOPE_TEXT),
         ("section_header", "§ 2 Glimmrad"), ("text", WIDTH_TEXT), ("text", POCKET_TEXT)]


# a second invented law, for the definitions view: its definitions stand on the second page
DEFINITIONS_TITLE = "Erfundenes Nebelharfengesetz"
DEFINITIONS_PAGES = (
    [("section_header", "§ 1 Anwendungsbereich"), ("text", "(1) Dieses erfundene Gesetz gilt für Nebelharfen.")],
    [("section_header", "§ 2 Begriffsbestimmungen"), ("text", "(1) Im Sinne dieses Gesetzes ist"),
     ("list_item", "1. „Nebelharfe“ ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas;"),
     ("list_item", "2. „Summkapsel“ ein Resonanzkörper nach DIN 99071."),
     ("section_header", "§ 3 Aufsicht"), ("text", "(1) Die für die Prüfung zuständige Stelle (Prüfstelle) überwacht die Instrumente."),
     ("text", "(2) Im Sinne dieses Absatzes ist Nebelharfe auch ein Instrument, das bei Nebel klingt."),
     ("text", "(3) Glocken gelten nicht als Nebelharfen.")],
)


def synthetic_docling(pdf: Path, out_dir: Path) -> dict:
    from docling_synthetic import HEIGHT, build, item

    from odos.artifact_names import DOCLING_RAW

    data = Path(pdf).read_bytes()
    definitions = DEFINITIONS_TITLE.encode() in data
    if SLOW_TITLE.encode() in data:  # the batch upload test watches the queue while this one "converts"
        time.sleep(SLOW_SECONDS)
    pages = DEFINITIONS_PAGES if definitions else (LINES,)
    items = []
    for page, lines in enumerate(pages, 1):
        baseline = HEIGHT - 100  # where standard_pdf sets the page's first line
        for n, (label, text) in enumerate(lines):
            marker = None
            if label == "list_item":  # the printed number is the item's marker, as Docling reports it
                marker, text = text.split(" ", 1)
            entry = item(label, text, page, marker=marker, enumerated=True if marker else None)
            entry["t"], entry["b"] = 760.0 - 40 * n, 744.0 - 40 * n  # one below the other, so that each passage can be highlighted on its own
            if definitions:  # exactly around the printed line of the PDF (write_pdf), for the highlights of the definitions view
                size = 14 if label == "section_header" else 10
                entry["t"], entry["b"] = baseline + size, baseline - 3.0
                baseline -= size + (22 if label == "section_header" else 18)
            items.append(entry)
    build(out_dir / DOCLING_RAW, len(pages), items, footers="page_footer")
    return {"pages": len(pages), "docling_items": len(items), "docling_status": "success", "docling_warnings": [], "extraction_reused": False}


def model_answer(target: str) -> dict:
    """What the fake model answers for the extraction of one section: the scope of § 1, the rules of § 2."""
    src = lambda element: [{"element": element, "sentence": f"{element}/s1"}]  # noqa: E731
    width = lambda value: {"op": ">=", "args": [{"fact": "device.wheel_width"}, {"value": value, "unit": "mm"}]}  # noqa: E731
    entities = {"device": {"label": "Quirlophon", "src": "doc/par-1/abs-1"}}
    if target == "doc/par-1":
        return {"entities": entities,
                "facts": {"device.is_quirlophone": {"label": "Quirlophon", "type": "boolean", "src": "doc/par-1/abs-1"}},
                "scopes": [{"id": "s-law", "governs": "document", "subject": "device", "text": SCOPE_TEXT[4:],
                            "for": {"fact": "device.is_quirlophone"}, "src": src("doc/par-1/abs-1")}],
                "rules": []}
    return {
        "entities": entities,
        "facts": {"device.wheel_width": {"label": "Breite des Glimmrads", "type": "quantity", "unit": "mm", "src": "doc/par-2/abs-1"},
                  "device.pocket": {"label": "Taschenquirlophon", "type": "boolean", "src": "doc/par-2/abs-2"}},
        "rules": [
            {"id": "r-width", "type": "requirement", "modality": "must", "subject": "device", "title": "Breite des Glimmrads",
             "text": WIDTH_TEXT[4:], "src": src("doc/par-2/abs-1"), "require": width(37)},
            {"id": "x-pocket", "type": "derogation", "subject": "device", "title": "Taschenquirlophone", "text": POCKET_TEXT[4:],
             "src": src("doc/par-2/abs-2"), "target": {"rule": "r-width"}, "effect": "replace",
             "when": {"fact": "device.pocket"}, "require": width(20)},
        ],
    }


class FakeModel:
    def __init__(self):
        from odos.llm.bedrock import BedrockConfig

        self.config = BedrockConfig()

    def converse(self, system, user, **kwargs):
        from odos.llm.bedrock import BedrockResponse
        from odos.llm.extraction import verification

        if user.startswith(verification.HEADER):
            body = {"findings": []}
        else:  # the extraction request: an instruction line, then the input view with the target section
            body = model_answer(json.loads(user.split("\n", 1)[1])["target"]["structure"][0]["id"])
        return BedrockResponse(json.dumps(body, ensure_ascii=False), "end_turn", 900, 400, 5, "fake-model")


SLOW_TITLE = "Erfundenes langsames Quirlophongesetz"
SLOW_SECONDS = 8


def write_pdf(path: Path, definitions: bool = False, slow: bool = False) -> None:
    """The PDF the browser uploads: an invented law, so that the viewer shows the text the structure was read from.
    `slow`: its conversion takes SLOW_SECONDS, so that the documents behind it are seen waiting in the queue."""
    from technical_standard_pdf import standard_pdf

    title, law = (DEFINITIONS_TITLE, DEFINITIONS_PAGES) if definitions else (SLOW_TITLE if slow else "Erfundenes Quirlophongesetz", (LINES,))
    pages = tuple([("h1" if label == "section_header" else "text", text) for label, text in lines] for lines in law)
    buffer = io.BytesIO(standard_pdf(title, pages))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buffer.getvalue())


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="odos-e2e-"))
    isolate(work)
    empty_database()

    import uvicorn

    import odos.pipeline
    import odos.rule_extraction_jobs
    from odos.api import app

    odos.pipeline.extract_or_reuse = synthetic_docling
    odos.pipeline.write_evidence = lambda pdf, raw: None  # reads the PDF's text layer to check Docling, which did not run
    odos.rule_extraction_jobs.bedrock_client = FakeModel
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("--write-pdf", "--write-definitions-pdf", "--write-slow-pdf"):
        write_pdf(Path(sys.argv[2]), definitions=sys.argv[1] == "--write-definitions-pdf", slow=sys.argv[1] == "--write-slow-pdf")
    else:
        main()
