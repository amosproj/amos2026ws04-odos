"""Database operations for ODOS documents."""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from odos.database import connect


# Same statement as backend/db/003_cancelled_status.sql (the image does not contain backend/db); idempotent.
ALLOW_CANCELLED_SQL = """
DO $$
BEGIN
    IF to_regclass('documents') IS NOT NULL AND EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'documents'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%status%'
          AND pg_get_constraintdef(oid) NOT LIKE '%cancelled%'
    ) THEN
        ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_status_check;
        ALTER TABLE documents ADD CONSTRAINT documents_status_check CHECK (
            status IN ('queued', 'processing', 'completed', 'unsupported', 'failed', 'cancelled')
        );
    END IF;
END $$;
"""


def ensure_cancelled_status():
    """Let an existing database accept status 'cancelled' (additive, idempotent, no row is touched)."""
    with connect() as conn:
        conn.execute(ALLOW_CANCELLED_SQL)


def create_document(
    document_id: str,
    filename: str,
    pdf_storage_key: str,
):
    """Register a new document in PostgreSQL."""
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO documents
                (id, filename, status, pdf_storage_key)
            VALUES (%s, %s, 'queued', %s)
            """,
            (document_id, filename, pdf_storage_key),
        )


def get_document(document_id: str) -> dict | None:
    """Retrieve a stored document, or None."""
    with connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, filename, document_type, status, stage, message,
                       summary, legal_json, pdf_storage_key, created_at, updated_at
                FROM documents
                WHERE id = %s
                """,
                (document_id,),
            )
            return cur.fetchone()


def get_pdf_storage_key(document_id: str) -> str | None:
    """The stored path of the document's original PDF, relative to ODOS_STORAGE_DIR; None for an unknown document."""
    with connect() as conn:
        row = conn.execute("SELECT pdf_storage_key FROM documents WHERE id = %s", (document_id,)).fetchone()
    return row[0] if row else None


def list_documents():
    """Load stored jobs for API startup."""
    with connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT id, filename, status, stage, message, summary
                FROM documents
                ORDER BY created_at
            """)
            return cur.fetchall()


def list_recent_documents(limit: int = 100):
    """The newest stored documents, for display only: no storage keys, summaries or Legal JSON. The limit leaves room
    for several batch uploads; the library has a search field."""
    with connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, filename, status, stage, message, created_at
                FROM documents
                ORDER BY created_at DESC, id
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()


def update_document_status(document_id: str, status: str, stage=None):
    """Update processing status."""
    with connect() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = %s,
                stage = %s,
                updated_at = NOW()
            WHERE id = %s
            """,
            (status, stage, document_id),
        )


def finish_document(document_id, status, summary, legal_json, message):
    """Persist the final processing result."""
    document_type = (legal_json or {}).get("documentType")  # Legal JSON 2.0: "de_legislation", "eu_regulation", ...
    with connect() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = %s,
                stage = NULL,
                summary = %s,
                legal_json = %s,
                document_type = %s,
                message = %s,
                updated_at = NOW()
            WHERE id = %s
            """,
            (
                status,
                Jsonb(summary),
                Jsonb(legal_json) if legal_json is not None else None,
                document_type if isinstance(document_type, str) else None,
                message,
                document_id,
            ),
        )


def delete_document(document_id: str):
    """Remove document metadata from PostgreSQL."""
    with connect() as conn:
        conn.execute(
            "DELETE FROM documents WHERE id = %s",
            (document_id,),
        )


def requeue_document(document_id: str):
    """Put a failed or cancelled document back into the processing queue (retry): its earlier outcome is cleared."""
    with connect() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = 'queued',
                stage = NULL,
                message = NULL,
                summary = '{}'::jsonb,
                legal_json = NULL,
                document_type = NULL,
                updated_at = NOW()
            WHERE id = %s
            """,
            (document_id,),
        )


def mark_interrupted_jobs() -> list[str]:
    """After an API restart: the document that was being processed is marked as interrupted (failed, so it can be
    retried; resuming it automatically could crash the server again in a loop, e.g. when it ran out of memory), or as
    cancelled when a cancellation was already requested. Queued documents stay queued: their ids are returned in queue
    order (when they were queued or retried) to be resumed."""
    with connect() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = CASE WHEN stage = 'cancelling' THEN 'cancelled' ELSE 'failed' END,
                message = CASE WHEN stage = 'cancelling' THEN 'Processing was cancelled.'
                               ELSE 'Processing was interrupted by a server restart.' END,
                stage = NULL,
                updated_at = NOW()
            WHERE status = 'processing'
            """
        )
        rows = conn.execute("SELECT id FROM documents WHERE status = 'queued' ORDER BY updated_at, created_at, id").fetchall()
    return [row[0] for row in rows]
