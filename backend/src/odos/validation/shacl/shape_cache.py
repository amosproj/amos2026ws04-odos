"""Stage 3 & 5 (S5): Per-Rule SHACL Shape Cache & Reuse Judge (`S_required ⊆ S_incoming`).

Caches ONLY verified SHACL shapes and structural path signatures — never entity
values. Lookup is strictly per-rule (`rule_sha256`) using subset inclusion
(`required_paths <@ incoming_paths`) without brute-force trial execution.

TODO (Future): Support cross-regulation reuse via a normalized `logic_fingerprint`
index (hash of target + requirement semantics independent of state/document ID).
"""

from __future__ import annotations

import uuid
from typing import Any, Callable, Protocol

from odos.validation.shacl.models import CachedShape, CacheLookupResult
from odos.validation.shared.models import RuleScoutBundle, TwinIndex


class ShapeCacheBackend(Protocol):
    """Persistence contract for approved and pending per-rule SHACL shapes."""

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]: ...

    def find_exact_subset(
        self,
        rule_sha256: str,
        incoming_paths: list[str],
        pattern_hashes: list[str],
    ) -> CachedShape | None: ...

    def store(self, shape: CachedShape) -> CachedShape: ...

    def set_review_status(
        self,
        shape_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        notes: str | None = None,
    ) -> CachedShape: ...


class InMemoryShapeCache:
    """Offline / test implementation of `ShapeCacheBackend` with exact per-rule subset lookup."""

    def __init__(self) -> None:
        self._shapes: dict[str, CachedShape] = {}

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]:
        return [s for s in self._shapes.values() if s.ruleSha256 == rule_sha256]

    def find_exact_subset(
        self,
        rule_sha256: str,
        incoming_paths: list[str],
        pattern_hashes: list[str],
    ) -> CachedShape | None:
        incoming_set = set(incoming_paths)
        hash_set = set(pattern_hashes)
        matches: list[CachedShape] = []
        for s in self.find_by_rule(rule_sha256):
            if s.reviewStatus != "approved":
                continue
            req = set(s.requiredPaths)
            if (req and req.issubset(incoming_set)) or s.patternHash in hash_set:
                matches.append(s)
        if not matches:
            return None
        matches.sort(key=lambda s: len(s.requiredPaths), reverse=True)
        return matches[0]

    def store(self, shape: CachedShape) -> CachedShape:
        if not shape.shapeId:
            shape = shape.model_copy(update={"shapeId": f"shape-{uuid.uuid4().hex[:12]}"})
        self._shapes[shape.shapeId] = shape
        return shape

    def set_review_status(
        self,
        shape_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        notes: str | None = None,
    ) -> CachedShape:
        if shape_id not in self._shapes:
            raise KeyError(f"Unknown shape_id: {shape_id}")
        updated = self._shapes[shape_id].model_copy(
            update={"reviewStatus": status, "reviewer": reviewer, "notes": notes}
        )
        self._shapes[shape_id] = updated
        return updated


class PostgresShapeCache:
    """PostgreSQL `shape_cache` backend using B-Tree (`rule_sha256`) + GIN (`required_paths <@`)."""

    def __init__(self, connect_fn: Callable[[], Any] | None = None) -> None:
        self._connect_fn = connect_fn

    def _connect(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn()
        from odos.database import connect

        return connect()

    @staticmethod
    def _row_to_shape(row: tuple[Any, ...]) -> CachedShape:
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
        )

    def find_by_rule(self, rule_sha256: str) -> list[CachedShape]:
        sql = """
            SELECT shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                   shacl_ttl, review_status, reviewer, notes
            FROM shape_cache
            WHERE rule_sha256 = %s
            ORDER BY updated_at DESC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (rule_sha256,))
            return [self._row_to_shape(r) for r in cur.fetchall()]

    def find_exact_subset(
        self,
        rule_sha256: str,
        incoming_paths: list[str],
        pattern_hashes: list[str],
    ) -> CachedShape | None:
        """Single-query zero-loop subset lookup (`S_required ⊆ S_incoming`) via PostgreSQL `<@`."""
        sql = """
            SELECT shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                   shacl_ttl, review_status, reviewer, notes
            FROM shape_cache
            WHERE rule_sha256 = %s
              AND review_status = 'approved'
              AND (
                    (cardinality(required_paths) > 0 AND required_paths <@ %s::text[])
                 OR pattern_hash = ANY(%s::text[])
              )
            ORDER BY cardinality(required_paths) DESC, updated_at DESC
            LIMIT 1
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (rule_sha256, incoming_paths, pattern_hashes))
            row = cur.fetchone()
            return self._row_to_shape(row) if row is not None else None

    def store(self, shape: CachedShape) -> CachedShape:
        if not shape.shapeId:
            shape = shape.model_copy(update={"shapeId": f"shape-{uuid.uuid4().hex[:12]}"})
        sql = """
            INSERT INTO shape_cache (
                shape_id, rule_id, rule_sha256, required_paths, pattern_hash,
                shacl_ttl, review_status, reviewer, notes
            )
            VALUES (%s, %s, %s, %s::text[], %s, %s, %s, %s, %s)
            ON CONFLICT (shape_id) DO UPDATE SET
                required_paths = EXCLUDED.required_paths,
                pattern_hash   = EXCLUDED.pattern_hash,
                shacl_ttl      = EXCLUDED.shacl_ttl,
                review_status  = EXCLUDED.review_status,
                reviewer       = EXCLUDED.reviewer,
                notes          = EXCLUDED.notes,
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
                ),
            )
            conn.commit()
        return shape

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
                      shacl_ttl, review_status, reviewer, notes
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (status, reviewer, notes, shape_id))
            row = cur.fetchone()
            if row is None:
                raise KeyError(f"Unknown shape_id: {shape_id}")
            conn.commit()
            return self._row_to_shape(row)


def judge_cache_reuse(
    bundle: RuleScoutBundle,
    twin_index: TwinIndex,
    cache: ShapeCacheBackend,
    *,
    near_match_threshold: float = 0.5,
    allow_unreviewed: bool = False,
) -> CacheLookupResult:
    """Evaluate per-rule `EXACT HIT` (`S_required ⊆ S_incoming`), `NEAR MATCH`, or `MISS`.

    `allow_unreviewed`: a shape waiting for review is an exact hit too, so that a repeated run needs no new model call. It
    stays unverified (`CachedShape.verified`), and an approved shape always comes first."""
    incoming_paths = twin_index.allPaths
    incoming_hashes = sorted({*(c.patternHash for c in twin_index.patternCards), bundle.combinedPatternHash})

    # Fast path: single indexed subset lookup (no brute-force iteration).
    exact = cache.find_exact_subset(bundle.triagedRule.ruleSha256, incoming_paths, incoming_hashes)
    if exact is not None:
        return CacheLookupResult(
            status="exact_hit",
            matchedShape=exact,
            overlapRatio=1.0,
            reason="Approved per-rule SHACL shape satisfies S_required ⊆ S_incoming (0 generation LLM tokens).",
        )

    candidates = cache.find_by_rule(bundle.triagedRule.ruleSha256)
    if not candidates:
        return CacheLookupResult(status="miss", reason="No cached SHACL shape exists for this rule hash.")

    incoming_set = set(incoming_paths)
    hash_set = set(incoming_hashes)
    best_near: tuple[float, CachedShape] | None = None

    if allow_unreviewed:
        for shape in candidates:
            required = set(shape.requiredPaths)
            if shape.reviewStatus == "pending_review" and (
                (required and required <= incoming_set) or shape.patternHash in hash_set
            ):
                return CacheLookupResult(
                    status="exact_hit",
                    matchedShape=shape,
                    overlapRatio=1.0,
                    reason="Unreviewed per-rule SHACL shape satisfies S_required ⊆ S_incoming (0 generation LLM tokens).",
                )

    for shape in candidates:
        if shape.reviewStatus == "rejected":
            continue
        required = set(shape.requiredPaths)
        if required:
            overlap = len(required & incoming_set) / len(required)
        else:
            overlap = 1.0 if shape.patternHash in hash_set else 0.0

        if overlap >= near_match_threshold and (best_near is None or overlap > best_near[0]):
            best_near = (overlap, shape)

    if best_near is not None:
        overlap, shape = best_near
        return CacheLookupResult(
            status="near_match",
            matchedShape=shape,
            overlapRatio=round(overlap, 3),
            reason=f"Candidate shape matched {overlap * 100:.0f}% of required paths or awaits semantic approval; re-verify.",
        )

    return CacheLookupResult(
        status="miss",
        reason="Existing cached shapes do not match the uploaded Twin's structural paths.",
    )
