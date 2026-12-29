-- What the automatic check of a generated SHACL shape rests on (see Documentation/shacl-semantic-verification.md).
-- Additive and idempotent: one nullable column on `shape_cache`; no row is changed.
-- `evidence` holds the invented examples, the reading of the twin (paths, no values), the result of the comparison with the
-- logic of the rule and its reasons. NULL (rows made before this file): the shape was never checked and gives no verdict
-- without the approval of a person.
-- Rollback: ALTER TABLE shape_cache DROP COLUMN IF EXISTS evidence;

ALTER TABLE shape_cache ADD COLUMN IF NOT EXISTS evidence JSONB;
