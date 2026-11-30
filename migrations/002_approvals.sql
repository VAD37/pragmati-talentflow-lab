-- 002_approvals.sql: Carbon Bank dual approvals (branch manager + operational risk committee).
--
-- EXPAND-ONLY. Blue/green slots share one database, so v1 keeps running against this schema
-- while v2 rolls out (and after a rollback). Rules for this file:
--   * no DROP, no RENAME, no type change of an existing column;
--   * every new column on an existing table is nullable or has a DEFAULT, so v1 INSERTs still work.
--
-- The data team's rename jd_text -> job_description is done as expand/contract:
--   this release (expand): add job_description, backfill it, v2 writes BOTH columns, v1 keeps writing jd_text.
--   a later release (contract), once no running version reads or writes jd_text: drop jd_text.

ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS job_description TEXT;
UPDATE ats_requisitions SET job_description = jd_text WHERE job_description IS NULL;

-- Nullable on purpose: rows written by v1 have no policy. The app derives the policy from the
-- tenant when it is NULL, so a Carbon Bank requisition created by v1 still needs both approvals.
ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS approval_policy TEXT;
UPDATE ats_requisitions SET approval_policy = 'dual' WHERE tenant_id = 'ten_carbon_bank' AND approval_policy IS NULL;

CREATE TABLE IF NOT EXISTS ats_approvals (
    id             BIGSERIAL PRIMARY KEY,
    requisition_id BIGINT      NOT NULL REFERENCES ats_requisitions(id),
    tenant_id      TEXT        NOT NULL,
    approver_role  TEXT        NOT NULL,
    approved_by    TEXT        NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ats_approvals_requisition_idx ON ats_approvals (requisition_id);
