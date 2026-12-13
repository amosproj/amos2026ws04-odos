-- What a rejection says about the law (see Documentation/review-state-design.md, "Rejecting a derogation").
-- Additive and idempotent: one nullable column and one CHECK constraint on `rule_reviews`; no row is changed.
--   extraction_error  the record is wrong (the default, and what every earlier rejection means). For a derogation the
--                     exception it states still applies in the law: the requirements it changes are not exported
--                     without a corrected derogation.
--   not_applicable    a reviewer decided, with a reason, that the exception does not apply (only for a derogation).
--                     The requirements it changes are exported without it, and the export names the decision.
-- NULL (rows made before this file) reads as extraction_error. Until the file is applied, a rejection can only be
-- recorded as extraction_error; the API answers 503 for not_applicable. Rollback: ALTER TABLE rule_reviews
-- DROP CONSTRAINT IF EXISTS rule_reviews_rejection_check, DROP COLUMN IF EXISTS rejection;

ALTER TABLE rule_reviews ADD COLUMN IF NOT EXISTS rejection TEXT;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rule_reviews_rejection_check') THEN
        ALTER TABLE rule_reviews ADD CONSTRAINT rule_reviews_rejection_check
            CHECK (rejection IS NULL OR (action = 'reject' AND rejection IN ('extraction_error', 'not_applicable')));
    END IF;
END
$$;
