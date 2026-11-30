-- 002_approvals.sql: Carbon Bank dual approvals (branch manager + operational risk committee),
-- plus a naming cleanup the data team asked for.

ALTER TABLE ats_requisitions RENAME COLUMN jd_text TO job_description;

ALTER TABLE ats_requisitions ADD COLUMN approval_policy TEXT NOT NULL DEFAULT 'single';

CREATE TABLE IF NOT EXISTS ats_approvals (
    id             BIGSERIAL PRIMARY KEY,
    requisition_id BIGINT      NOT NULL REFERENCES ats_requisitions(id),
    tenant_id      TEXT        NOT NULL,
    approver_role  TEXT        NOT NULL,
    approved_by    TEXT        NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
