"""The SQL files of backend/db against a real PostgreSQL server (the `odos_test` database, see conftest.py): the
first start of an empty volume, and the upgrade of a database created before documents could be cancelled."""

import threading
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from conftest import SCHEMAS, require_test_database, upload, wait_for
from fastapi.testclient import TestClient
from test_doc_cancellation import slow_pipeline

from odos.api import app
from odos.database import connect
from odos.document_repository import create_document, ensure_cancelled_status, get_document, update_document_status

DB_DIR = Path(__file__).resolve().parents[1] / "db"
MIGRATIONS = sorted(DB_DIR.glob("*.sql"))  # docker-entrypoint-initdb.d runs the mounted folder in this order


def apply(*files: Path) -> None:
    with connect() as conn:
        for file in files:
            conn.execute(file.read_text(encoding="utf-8"))


def drop_tables() -> None:
    with connect() as conn:
        require_test_database(conn.execute("SELECT current_database()").fetchone()[0])
        conn.execute("DROP TABLE IF EXISTS rule_reviews, documents CASCADE")


@pytest.fixture
def empty_database(db):
    """The test database without any ODOS table; the schema the other database tests expect is restored afterwards."""
    drop_tables()
    try:
        yield db
    finally:
        drop_tables()
        apply(*SCHEMAS)


@pytest.fixture
def database_before_cancellation(empty_database):
    """A database as it was created before 003_cancelled_status.sql existed, holding one stored document."""
    apply(*SCHEMAS)
    create_document("old", "old.pdf", "old/source.pdf")
    update_document_status("old", "completed")
    return empty_database


def test_the_migration_files_are_numbered_without_gaps():
    assert [f.name.split("_")[0] for f in MIGRATIONS] == [f"{n:03d}" for n in range(1, len(MIGRATIONS) + 1)]


def test_a_fresh_volume_gets_the_complete_schema(empty_database):
    apply(*MIGRATIONS)
    apply(*MIGRATIONS)  # every file is idempotent
    create_document("doc1", "a.pdf", "doc1/source.pdf")
    update_document_status("doc1", "cancelled")
    assert get_document("doc1")["status"] == "cancelled"
    with connect() as conn:
        tables = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'").fetchall()
    assert {"documents", "rule_reviews"} <= {name for (name,) in tables}


def test_an_existing_database_is_upgraded_without_touching_its_rows(database_before_cancellation):
    before = get_document("old")
    with pytest.raises(psycopg.errors.CheckViolation):
        update_document_status("old", "cancelled")
    ensure_cancelled_status()
    ensure_cancelled_status()  # a second start changes nothing
    assert get_document("old") == before
    create_document("new", "new.pdf", "new/source.pdf")
    update_document_status("new", "cancelled")
    assert get_document("new")["status"] == "cancelled"
    with pytest.raises(psycopg.errors.CheckViolation):
        update_document_status("new", "done")  # the constraint is widened, not removed


def test_the_api_upgrades_an_old_database_at_startup_and_keeps_a_cancelled_document(
        database_before_cancellation, tmp_path, monkeypatch):
    monkeypatch.setenv("ODOS_DATABASE_ENABLED", "1")
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path))
    gate = threading.Event()
    with patch("odos.api.run_pipeline", side_effect=slow_pipeline(gate)):
        with TestClient(app) as client:
            job_id = upload(client).json()["id"]
            assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
            gate.set()
            assert wait_for(client, job_id)["status"] == "cancelled"
        with TestClient(app) as client:  # a restarted server restores it as cancelled, not as interrupted
            assert client.get(f"/api/jobs/{job_id}").json()["status"] == "cancelled"
            assert client.get("/api/jobs/old").json()["status"] == "completed"
    stored = get_document(job_id)
    assert (stored["status"], stored["legal_json"]) == ("cancelled", None)
