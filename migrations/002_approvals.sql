-- 002_approvals.sql: Carbon Bank dual approvals (branch manager + operational risk committee).
--
-- EXPAND-ONLY. Blue/green slots share one database, so v1 keeps running against this schema
-- while v2 rolls out (and after a rollback). Rules for this file:
--   * no DROP, no RENAME, no type change of an existing column;
--   * every new column on an existing table is nullable or has a DEFAULT, so v1 INSERTs still work;
--   * every statement is idempotent (IF NOT EXISTS / OR REPLACE / WHERE ... IS NULL), so a retry is safe.
--
-- The data team's rename jd_text -> job_description is done as expand/contract:
--   this release (expand): add job_description, backfill it, keep both columns in sync with a trigger,
--     v2 writes BOTH columns, v1 keeps writing jd_text only.
--   a later release (contract), once no running version or rollback target reads or writes jd_text:
--     drop the sync trigger, then drop jd_text.

ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS job_description TEXT;

-- Overlap sync. The one-off backfill below only covers rows that exist when 002 runs. v1 keeps inserting
-- (canary, or after a rollback) with jd_text only, so without this trigger those rows would keep
-- job_description NULL and the contract step (drop jd_text) would lose their job descriptions.
-- Both directions: v1 writers fill jd_text only; a future v3 writer may fill job_description only.
CREATE OR REPLACE FUNCTION ats_requisitions_sync_jd() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- An old writer changed only jd_text (or a new writer only job_description): follow it.
        IF NEW.jd_text IS DISTINCT FROM OLD.jd_text
           AND NEW.job_description IS NOT DISTINCT FROM OLD.job_description THEN
            NEW.job_description := NEW.jd_text;
        ELSIF NEW.job_description IS DISTINCT FROM OLD.job_description
           AND NEW.jd_text IS NOT DISTINCT FROM OLD.jd_text THEN
            NEW.jd_text := NEW.job_description;
        END IF;
    END IF;
    IF NEW.job_description IS NULL THEN
        NEW.job_description := NEW.jd_text;
    END IF;
    IF NEW.jd_text IS NULL THEN
        NEW.jd_text := NEW.job_description;
    END IF;
    RETURN NEW;
END
$$;
-- CREATE OR REPLACE TRIGGER needs Postgres 14+ (the stack runs 16); it avoids a DROP TRIGGER on re-run.
CREATE OR REPLACE TRIGGER ats_requisitions_sync_jd
    BEFORE INSERT OR UPDATE ON ats_requisitions
    FOR EACH ROW EXECUTE FUNCTION ats_requisitions_sync_jd();

UPDATE ats_requisitions SET job_description = jd_text WHERE job_description IS NULL;

-- Nullable on purpose: rows written by v1 have no policy. The app derives the policy from the
-- tenant when it is NULL, so a Carbon Bank requisition created by v1 still needs both approvals.
ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS approval_policy TEXT;
UPDATE ats_requisitions SET approval_policy = 'dual'
 WHERE lower(btrim(tenant_id)) = 'ten_carbon_bank' AND approval_policy IS NULL;

-- New table: v1 never reads or writes it, so its constraints cannot break v1.
CREATE TABLE IF NOT EXISTS ats_approvals (
    id             BIGSERIAL PRIMARY KEY,
    requisition_id BIGINT      NOT NULL REFERENCES ats_requisitions(id),
    tenant_id      TEXT        NOT NULL,
    approver_role  TEXT        NOT NULL,
    approved_by    TEXT        NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ats_approvals_requisition_idx ON ats_approvals (requisition_id);
-- Dual control in the database, not only in the app: one approval per role per requisition, and one person
-- can approve a requisition only once, so the two dual roles always come from two distinct people.
-- Expression indexes so 'BM01' and ' bm01' count as the same person whichever code path writes the row.
CREATE UNIQUE INDEX IF NOT EXISTS ats_approvals_one_per_role_uq
    ON ats_approvals (requisition_id, lower(btrim(approver_role)));
CREATE UNIQUE INDEX IF NOT EXISTS ats_approvals_one_per_person_uq
    ON ats_approvals (requisition_id, lower(btrim(approved_by)));
