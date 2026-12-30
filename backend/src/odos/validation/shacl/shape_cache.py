"""Stage 3 & 5 (S5): cache of generated SHACL shapes and the decision whether one may be used again.

A shape is used again only for exactly what it was written for: the same rule with its context and definitions, a twin of the
same structure, and the same generator. All three are in `patternHash` (`structure_key`) and `ruleSha256`. The structure of a
twin (`TwinCatalog.fingerprint`) covers classes, properties, data types, links, listed texts and the order of magnitude of
numbers, not single values: a corrected value uses the shape again, a new class or metres turned into millimetres do not.

An earlier version compared only the names of the paths a shape requires. It used shapes again after a change of unit or data
type and with classes the shape had never seen, and a half-matching old shape kept a new one from being written.

"The twin cannot answer this rule" depends on the same three things and is kept as well (`find_refusal`). Without that, every run would
ask the model again for each such rule. A failed call, an exhausted quota or an unusable answer is no such decision and is not kept, and
neither is a refusal the model contradicted itself (`GeneratedShapeResult.refusalFinal`). A shape stored later replaces the refusal.

The cache holds shapes and refusals, never entity values.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Protocol

from psycopg import DataError, IntegrityError
from pydantic import ValidationError

from odos.validation.shacl.models import CachedShape, CacheLookupResult, ShapeEvidence
from odos.validation.shared.models import RuleScoutBundle, TriagedRule


logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS shape_cache (
    shape_id        TEXT PRIMARY KEY,
    rule_id         TEXT NOT NULL,
    rule_sha256     TEXT NOT NULL,
    required_paths  TEXT[] NOT NULL DEFAULT '{}',
    pattern_hash    TEXT NOT NULL,
    shacl_ttl       TEXT NOT NULL,
    review_status   TEXT NOT NULL DEFAULT 'pending_review'
                    CHECK (review_status IN ('pending_review', 'approved', 'rejected')),
    reviewer        TEXT CHECK (reviewer IS NULL OR char_length(reviewer) BETWEEN 1 AND 100),
    notes           TEXT CHECK (notes IS NULL OR char_length(notes) <= 2000),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_shape_cache_rule_status ON shape_cache (rule_sha256, review_status);
CREATE INDEX IF NOT EXISTS idx_shape_cache_required_paths_gin ON shape_cache USING GIN (required_paths);
ALTER TABLE shape_cache ADD COLUMN IF NOT EXISTS evidence JSONB;
"""
"""`db/004_shape_cache.sql` and `006_shape_evidence.sql`: PostgreSQL applies these files to a new volume only, not to a database that exists."""


def ensure_shape_cache() -> None:
    """Gives an existing database the table of the shapes (additive, idempotent)."""
    from odos.database import connect

    with connect() as conn:
        conn.execute(SCHEMA_SQL)


class ShapeCacheBackend(Protocol):
    """Persistence contract for approved and pending per-rule SHACL shapes."""

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]: ...

    def find(self, rule_sha256: str, pattern_hash: str) -> list[CachedShape]:
        """The shapes for this rule and structure that were not rejected, newest first."""
        ...

    def store(self, shape: CachedShape) -> CachedShape:
        """Also forgets that the rule was not checkable for the same structure."""
        ...

    def store_evidence(self, shape_id: str, evidence: ShapeEvidence) -> None:
        """Keeps what the automatic check of a shape found."""
        ...

    def find_refusal(self, rule_sha256: str, pattern_hash: str) -> str | None:
        """Why a twin of this structure cannot answer the rule, if the model decided that before."""
        ...

    def store_refusal(self, rule_id: str, rule_sha256: str, pattern_hash: str, reason: str) -> None: ...

    def set_review_status(
        self,
        shape_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        notes: str | None = None,
    ) -> CachedShape | None:
        """The changed shape. None: the change is kept, but where the shape is stored does not answer at the moment. Raises `KeyError` for an unknown shape."""
        ...


class InMemoryShapeCache:
    """`ShapeCacheBackend` that lives as long as the process. The rules of a run use it from several threads: a new shape replaces its entry as a
    whole, and a search looks at a copy of the list."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._shapes: dict[str, CachedShape] = {}
        self._refusals: dict[tuple[str, str], str] = {}

    def find_refusal(self, rule_sha256: str, pattern_hash: str) -> str | None:
        return self._refusals.get((rule_sha256, pattern_hash))

    def store_refusal(self, rule_id: str, rule_sha256: str, pattern_hash: str, reason: str) -> None:
        self._refusals[rule_sha256, pattern_hash] = reason

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]:
        with self._lock:
            shapes = list(self._shapes.values())
        return [s for s in shapes if s.ruleSha256 == rule_sha256]

    def find(self, rule_sha256: str, pattern_hash: str) -> list[CachedShape]:
        found = [s for s in self.find_by_rule(rule_sha256) if s.patternHash == pattern_hash and s.reviewStatus != "rejected"]
        return found[::-1]  # stored in the order of their creation

    def store(self, shape: CachedShape) -> CachedShape:
        if not shape.shapeId:
            shape = shape.model_copy(update={"shapeId": f"shape-{uuid.uuid4().hex[:12]}"})
        with self._lock:
            self._shapes[shape.shapeId] = shape
            self._refusals.pop((shape.ruleSha256, shape.patternHash), None)
        return shape

    def store_evidence(self, shape_id: str, evidence: ShapeEvidence) -> None:
        with self._lock:  # a rejection by another thread must not be overwritten with the shape as it was before
            if shape_id in self._shapes:
                self._shapes[shape_id] = self._shapes[shape_id].model_copy(update={"evidence": evidence})

    def set_review_status(
        self,
        shape_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        notes: str | None = None,
    ) -> CachedShape:
        with self._lock:
            if shape_id not in self._shapes:
                raise KeyError(f"Unknown shape_id: {shape_id}")
            updated = self._shapes[shape_id].model_copy(
                update={"reviewStatus": status, "reviewer": reviewer, "notes": notes}
            )
            self._shapes[shape_id] = updated
        return updated

    def shapes(self) -> dict[str, CachedShape]:
        with self._lock:
            return dict(self._shapes)

    def discard(self, shape_id: str) -> None:
        with self._lock:
            self._shapes.pop(shape_id, None)


class PostgresShapeCache:
    """PostgreSQL `shape_cache` backend (table of `db/004_shape_cache.sql` and `006_shape_evidence.sql`). A refusal is a row without a shape, its reason in `notes`."""

    def __init__(self, connect_fn: Callable[[], Any] | None = None) -> None:
        self._connect_fn = connect_fn

    def _connect(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn()
        from odos.database import connect

        return connect()

    @staticmethod
    def _row_to_shape(row: tuple[Any, ...]) -> CachedShape:
        try:
            evidence = ShapeEvidence.model_validate(row[9]) if row[9] else None
        except ValidationError:  # written by another version: the shape is checked again
            logger.warning("the evidence of shape %s cannot be read", row[0])
            evidence = None
        return CachedShape(
            shapeId=row[0],
            ruleId=row[1],
            ruleSha256=row[2],
            requiredPaths=list(row[3] or []),
            patternHash=row[4],
            shaclTurtle=row[5],
            reviewStatus=row[6],
            reviewer=row[7],
            notes=row[8],
            evidence=evidence,
        )

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]:
        sql = """
            SELECT shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                   shacl_ttl, review_status, reviewer, notes, evidence
            FROM shape_cache
            WHERE rule_sha256 = %s AND shacl_ttl <> ''
            ORDER BY updated_at DESC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (rule_sha256,))
            return [self._row_to_shape(r) for r in cur.fetchall()]

    def find(self, rule_sha256: str, pattern_hash: str) -> list[CachedShape]:
        sql = """
            SELECT shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                   shacl_ttl, review_status, reviewer, notes, evidence
            FROM shape_cache
            WHERE rule_sha256 = %s AND pattern_hash = %s AND review_status <> 'rejected' AND shacl_ttl <> ''
            ORDER BY created_at DESC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (rule_sha256, pattern_hash))
            return [self._row_to_shape(r) for r in cur.fetchall()]

    def find_refusal(self, rule_sha256: str, pattern_hash: str) -> str | None:
        sql = """
            SELECT notes FROM shape_cache
            WHERE rule_sha256 = %s AND pattern_hash = %s AND shacl_ttl = ''
            ORDER BY updated_at DESC LIMIT 1
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (rule_sha256, pattern_hash))
            row = cur.fetchone()
            return str(row[0]) if row else None

    def store_refusal(self, rule_id: str, rule_sha256: str, pattern_hash: str, reason: str) -> None:
        self.store(CachedShape(shapeId=f"refusal-{pattern_hash[:24]}-{rule_sha256[:24]}", ruleId=rule_id, ruleSha256=rule_sha256, requiredPaths=[],
                               patternHash=pattern_hash, shaclTurtle="", reviewStatus="pending_review", notes=reason[:2000]))

    def store(self, shape: CachedShape) -> CachedShape:
        if not shape.shapeId:
            shape = shape.model_copy(update={"shapeId": f"shape-{uuid.uuid4().hex[:12]}"})
        sql = """
            INSERT INTO shape_cache (
                shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                shacl_ttl, review_status, reviewer, notes, evidence
            )
            VALUES (%s, %s, %s, %s::text[], %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (shape_id) DO UPDATE SET
                required_paths = EXCLUDED.required_paths,
                pattern_hash   = EXCLUDED.pattern_hash,
                shacl_ttl      = EXCLUDED.shacl_ttl,
                review_status  = EXCLUDED.review_status,
                reviewer       = EXCLUDED.reviewer,
                notes          = EXCLUDED.notes,
                evidence       = EXCLUDED.evidence,
                updated_at     = NOW()
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    shape.shapeId,
                    shape.ruleId,
                    shape.ruleSha256,
                    shape.requiredPaths,
                    shape.patternHash,
                    shape.shaclTurtle,
                    shape.reviewStatus,
                    shape.reviewer,
                    shape.notes,
                    shape.evidence.model_dump_json() if shape.evidence else None,
                ),
            )
            if shape.shaclTurtle:
                cur.execute("DELETE FROM shape_cache WHERE rule_sha256 = %s AND pattern_hash = %s AND shacl_ttl = ''",
                            (shape.ruleSha256, shape.patternHash))
            conn.commit()
        return shape

    def store_evidence(self, shape_id: str, evidence: ShapeEvidence) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE shape_cache SET evidence = %s::jsonb, updated_at = NOW() WHERE shape_id = %s",
                        (evidence.model_dump_json(), shape_id))
            conn.commit()

    def set_review_status(
        self,
        shape_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        notes: str | None = None,
    ) -> CachedShape:
        sql = """
            UPDATE shape_cache
            SET review_status = %s, reviewer = %s, notes = %s, updated_at = NOW()
            WHERE shape_id = %s
            RETURNING shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                      shacl_ttl, review_status, reviewer, notes, evidence
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (status, reviewer, notes, shape_id))
            row = cur.fetchone()
            if row is None:
                raise KeyError(f"Unknown shape_id: {shape_id}")
            conn.commit()
            return self._row_to_shape(row)


@dataclass(frozen=True)
class _Change:
    """What a stored shape has yet to be told."""

    status: tuple[str, str | None, str | None] | None = None  # with reviewer and notes
    evidence: ShapeEvidence | None = None

    def on(self, shape: CachedShape) -> CachedShape:
        if self.status is not None:
            shape = shape.model_copy(update=dict(zip(("reviewStatus", "reviewer", "notes"), self.status)))
        return shape if self.evidence is None else shape.model_copy(update={"evidence": self.evidence})


class FallbackShapeCache:
    """The shapes of a database that may be away for a while: a validation costs money and time, and an unreachable cache must not end it.

    What the database did not take waits here, new shapes as well as changes of stored ones, and is delivered before anything else is asked of it. Until then
    every shape that is read is shown with the changes it has not got yet. So a shape that was rejected, or that contradicted its rule, does not come back
    together with the database. `journal`: a file that keeps what is waiting when the server stops before the database is back."""

    def __init__(self, stored: ShapeCacheBackend, journal: Path | None = None) -> None:
        self._stored, self._journal = stored, journal
        self._memory = InMemoryShapeCache()  # the shapes that wait, and refusals
        self._changes: dict[str, _Change] = {}  # by shape, only of shapes that do not wait themselves
        self._lock = threading.RLock()
        self._journaled = False
        self._read_journal()

    # ── what waits ──

    def _deliver(self) -> dict[str, CachedShape | None] | None:
        """The shapes whose status was changed (None: the database does not know the shape). None instead of a result: the database does not answer."""
        changed: dict[str, CachedShape | None] = {}
        with self._lock:
            try:
                for shape_id, shape in self._memory.shapes().items():
                    if self._taken(shape_id, lambda: self._stored.store(shape)):
                        self._memory.discard(shape_id)
                for shape_id, change in list(self._changes.items()):
                    if self._taken(shape_id, lambda: changed.update({shape_id: self._apply(shape_id, change)})):
                        del self._changes[shape_id]
            except Exception as exc:
                self._report(exc)
                return None
            finally:
                self._write_journal()
        return changed

    @staticmethod
    def _taken(shape_id: str, write: Callable[[], Any]) -> bool:
        """False: the database answers, but refuses these values. They stay here and do not hold up the others."""
        try:
            write()
        except (DataError, IntegrityError) as exc:
            logger.warning("the database does not accept what is new about shape %s (%s)", shape_id, type(exc).__name__)
            return False
        return True

    def _apply(self, shape_id: str, change: _Change) -> CachedShape | None:
        shape = None
        if change.status is not None:
            status, reviewer, notes = change.status
            try:
                shape = self._stored.set_review_status(shape_id, status, reviewer=reviewer, notes=notes)
            except KeyError:
                return None
        if change.evidence is not None:
            self._stored.store_evidence(shape_id, change.evidence)
        return shape

    @staticmethod
    def _report(exc: Exception) -> None:
        logger.warning("the shape cache in the database does not answer (%s)", type(exc).__name__)

    def _read_journal(self) -> None:
        if self._journal is None or not self._journal.exists():
            return
        self._journaled = True
        try:
            waiting = json.loads(self._journal.read_text(encoding="utf-8"))
            for shape in waiting["shapes"]:
                self._memory.store(CachedShape.model_validate(shape))
            for shape_id, change in waiting["changes"].items():
                status, evidence = change["status"], change["evidence"]
                self._changes[shape_id] = _Change((status[0], status[1], status[2]) if status else None, ShapeEvidence.model_validate(evidence) if evidence else None)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            logger.exception("%s cannot be read: what is new about shapes since the database was away may be lost", self._journal)

    def _write_journal(self) -> None:
        shapes = self._memory.shapes()
        if self._journal is None or not (shapes or self._changes or self._journaled):
            return
        try:
            if shapes or self._changes:
                part = self._journal.with_suffix(".part")
                part.write_text(json.dumps({
                    "shapes": [s.model_dump(mode="json") for s in shapes.values()],
                    "changes": {i: {"status": c.status, "evidence": c.evidence.model_dump(mode="json") if c.evidence else None} for i, c in self._changes.items()},
                }), encoding="utf-8")
                part.replace(self._journal)
            else:
                self._journal.unlink(missing_ok=True)
            self._journaled = bool(shapes or self._changes)
        except OSError:
            logger.exception("%s cannot be written", self._journal)

    # ── the cache ──

    def _found(self, rule_sha256: str, ask: Callable[[], list[CachedShape]]) -> list[CachedShape]:
        """All shapes of the rule that wait, then those `ask` finds in the database as they should be there."""
        with self._lock:
            reachable = self._deliver() is not None
            waiting, changes = self._memory.shapes(), dict(self._changes)
        stored: list[CachedShape] = []
        if reachable:
            try:
                stored = ask()
            except Exception as exc:
                self._report(exc)
        own = [s for s in waiting.values() if s.ruleSha256 == rule_sha256][::-1]  # the newest first
        return [*own, *(changes.get(s.shapeId, _Change()).on(s) for s in stored if s.shapeId not in waiting)]

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]:
        return self._found(rule_sha256, lambda: self._stored.find_by_rule(rule_sha256))

    def find(self, rule_sha256: str, pattern_hash: str) -> list[CachedShape]:
        found = self._found(rule_sha256, lambda: self._stored.find(rule_sha256, pattern_hash))
        return [s for s in found if s.patternHash == pattern_hash and s.reviewStatus != "rejected"]

    def store(self, shape: CachedShape) -> CachedShape:
        with self._lock:
            shape = self._memory.store(shape)  # its id is known before the database is asked, which may store it and not be able to say so
            self._changes.pop(shape.shapeId, None)
            self._deliver()
        return shape

    def store_evidence(self, shape_id: str, evidence: ShapeEvidence) -> None:
        with self._lock:
            if shape_id in self._memory.shapes():
                self._memory.store_evidence(shape_id, evidence)
            else:
                self._changes[shape_id] = replace(self._changes.get(shape_id, _Change()), evidence=evidence)
            self._deliver()

    def set_review_status(self, shape_id: str, status: str, *, reviewer: str | None = None, notes: str | None = None) -> CachedShape | None:
        with self._lock:
            if shape_id in self._memory.shapes():
                shape = self._memory.set_review_status(shape_id, status, reviewer=reviewer, notes=notes)
                self._deliver()
                return shape
            self._changes[shape_id] = replace(self._changes.get(shape_id, _Change()), status=(status, reviewer, notes))
            changed = self._deliver()
        if changed is None or shape_id not in changed:
            return None
        if changed[shape_id] is None:
            raise KeyError(f"Unknown shape_id: {shape_id}")
        return changed[shape_id]

    def find_refusal(self, rule_sha256: str, pattern_hash: str) -> str | None:
        known = self._memory.find_refusal(rule_sha256, pattern_hash)
        if known is not None:
            return known
        try:
            return self._stored.find_refusal(rule_sha256, pattern_hash)
        except Exception as exc:
            self._report(exc)
            return None

    def store_refusal(self, rule_id: str, rule_sha256: str, pattern_hash: str, reason: str) -> None:
        """One the database did not take is kept as long as the server runs. If it is lost, the model is asked again."""
        try:
            self._stored.store_refusal(rule_id, rule_sha256, pattern_hash, reason)
        except Exception as exc:
            self._report(exc)
            self._memory.store_refusal(rule_id, rule_sha256, pattern_hash, reason)


def structure_key(twin_fingerprint: str, triaged: TriagedRule, generator_version: str) -> str:
    """What a shape depends on besides the rule itself: structure of the twin, attached definitions, generator."""
    definitions = sorted(f"{d.term}\n{d.text}" for d in triaged.attachedDefinitions)
    return hashlib.sha256("\0".join((twin_fingerprint, generator_version, *definitions)).encode("utf-8")).hexdigest()


def judge_cache_reuse(
    bundle: RuleScoutBundle,
    cache: ShapeCacheBackend,
    *,
    allow_unreviewed: bool = False,
) -> CacheLookupResult:
    """`exact_hit` for a shape of the same rule and the same `combinedPatternHash`, else `miss`: a new shape is written.

    `allow_unreviewed`: a shape waiting for review is a hit too, so that a repeated run needs no new model call. It stays
    unverified (`CachedShape.verified`), and an approved shape always comes first."""
    found = cache.find(bundle.triagedRule.ruleSha256, bundle.combinedPatternHash)
    usable = [s for s in found if s.reviewStatus == "approved"] or (found if allow_unreviewed else [])
    if usable:
        return CacheLookupResult(status="exact_hit", matchedShape=usable[0], overlapRatio=1.0,
                                 reason="A shape of the same rule, twin structure and generator exists.")
    known = bool(cache.find_by_rule(bundle.triagedRule.ruleSha256))
    return CacheLookupResult(status="miss", reason=(
        "The cached shapes of this rule were written for another twin structure, definition or generator, or are not usable."
        if known else "No cached SHACL shape exists for this rule hash."))
