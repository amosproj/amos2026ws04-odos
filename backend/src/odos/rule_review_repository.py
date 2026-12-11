"""Database operations for human rule review decisions (table `rule_reviews`, backend/db/002_rule_reviews.sql).

Events are only ever inserted: nothing here updates or deletes a row, so the table is the audit trail. All SQL is
parameterized. The stored rules.json files are not touched."""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from odos.database import connect

EVENT_COLUMNS = "id, extraction_id, rule_id, rule_sha256, action, decision, reviewer, reason, edited_rule, created_at"
_REJECTION_COLUMN: list[bool] = []  # cached once the column exists (backend/db/005_rule_review_rejection.sql)


class StaleReview(Exception):
    """Someone else decided the rule since the client read it."""


class RejectionNotStored(Exception):
    """The table has no `rejection` column yet (005_rule_review_rejection.sql not applied): a rejection other than the
    default cannot be recorded."""


def _columns(conn) -> str:
    """The event columns, with `rejection` (NULL, i.e. extraction_error, on a table without the column)."""
    if not _REJECTION_COLUMN:
        found = conn.execute("""SELECT EXISTS (SELECT 1 FROM information_schema.columns
                                WHERE table_schema = current_schema() AND table_name = 'rule_reviews'
                                AND column_name = 'rejection')""").fetchone()[0]
        if not found:
            return f"{EVENT_COLUMNS}, NULL::text AS rejection"
        _REJECTION_COLUMN.append(True)
    return f"{EVENT_COLUMNS}, rejection"


def table_exists() -> bool:
    with connect() as conn:
        return conn.execute("SELECT to_regclass('public.rule_reviews') IS NOT NULL").fetchone()[0]


def latest_events(document_id: str, extraction_id: str) -> dict[str, dict]:
    """The latest event of every decided rule of one extraction, by rule ID."""
    with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""SELECT DISTINCT ON (rule_id) {_columns(conn)}
                FROM rule_reviews WHERE document_id = %s AND extraction_id = %s
                ORDER BY rule_id, id DESC""",
            (document_id, extraction_id),
        )
        return {row["rule_id"]: row for row in cur.fetchall()}


def earlier_event_count(document_id: str, extraction_id: str) -> int:
    """Events of other (earlier or later) extractions of the document: kept as history, never applied."""
    with connect() as conn:
        return conn.execute("SELECT count(*) FROM rule_reviews WHERE document_id = %s AND extraction_id <> %s",
                            (document_id, extraction_id)).fetchone()[0]


def history(document_id: str, rule_id: str) -> list[dict]:
    """Every event of one rule ID across all extractions of the document, oldest first."""
    with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT {_columns(conn)} FROM rule_reviews WHERE document_id = %s AND rule_id = %s ORDER BY id",
                    (document_id, rule_id))
        return cur.fetchall()


def append_event(document_id: str, extraction_id: str, rule_id: str, rule_sha256: str, expected_last_event_id: int,
                 action: str, decision: str, reviewer: str, reason: str | None, edited_rule: dict | None,
                 rejection: str | None = None) -> dict:
    """Insert one event if the rule's latest event of this extraction is still `expected_last_event_id` (0 = none);
    raises StaleReview otherwise. The check and the insert are atomic (advisory lock per document and rule).
    `rejection` (only with action reject): `extraction_error` or `not_applicable`; RejectionNotStored when the table
    cannot hold it (a default rejection is then stored as NULL, which reads the same)."""
    with connect() as conn:
        columns = _columns(conn)
        stored = columns.endswith(", rejection")
        if rejection not in (None, "extraction_error") and not stored:
            raise RejectionNotStored
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{document_id}\x1f{rule_id}",))
        last = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM rule_reviews WHERE document_id = %s AND extraction_id = %s AND rule_id = %s",
            (document_id, extraction_id, rule_id),
        ).fetchone()[0]
        if last != expected_last_event_id:
            raise StaleReview
        with conn.cursor(row_factory=dict_row) as cur:
            values = (document_id, extraction_id, rule_id, rule_sha256, action, decision, reviewer, reason,
                      Jsonb(edited_rule) if edited_rule is not None else None)
            if stored:
                cur.execute(
                    f"""INSERT INTO rule_reviews
                            (document_id, extraction_id, rule_id, rule_sha256, action, decision, reviewer, reason, edited_rule, rejection)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING {columns}""", (*values, rejection))
            else:
                cur.execute(
                    f"""INSERT INTO rule_reviews
                            (document_id, extraction_id, rule_id, rule_sha256, action, decision, reviewer, reason, edited_rule)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING {columns}""", values)
            return cur.fetchone()
