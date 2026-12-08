-- Per-rule approved SHACL shape cache (08C validation layer, Stage 3 & 5).
-- Caches ONLY verified SHACL/SHACL-SPARQL shapes and structural path signatures (S_required),
-- NEVER Digital Twin entity values.
-- Additive and idempotent: safe to apply repeatedly on an existing ODOS database.
-- Rollback: DROP TABLE IF EXISTS shape_cache;
--
-- TODO (Future): Add a normalized `logic_fingerprint TEXT` column (hash of target + requirement
-- semantics independent of documentId/citation) to enable cross-regulation shape reuse across
-- different state building codes (e.g. Berlin vs. Bavaria LBO).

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

-- Fast per-rule lookup (narrows thousands of cached shapes down to 1-5 candidates for one rule).
CREATE INDEX IF NOT EXISTS idx_shape_cache_rule_status
    ON shape_cache (rule_sha256, review_status);

-- Zero-brute-force subset inclusion lookup: `required_paths <@ $incoming_paths::text[]`
-- and near-match overlap lookup: `required_paths && $incoming_paths::text[]`.
CREATE INDEX IF NOT EXISTS idx_shape_cache_required_paths_gin
    ON shape_cache USING GIN (required_paths);
