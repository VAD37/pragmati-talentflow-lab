-- 001_init.sql: TalentFlow baseline schema (Year 0 beta) plus seed data.

CREATE TABLE IF NOT EXISTS ats_requisitions (
    id               BIGSERIAL PRIMARY KEY,
    tenant_id        TEXT        NOT NULL,
    tenant_mode      TEXT        NOT NULL,           -- 'hcm_coupled' (Carbon Bank) or 'standalone' (Silico)
    requisition_code TEXT        NOT NULL,
    jd_text          TEXT        NOT NULL,
    hcm_position_id  TEXT,
    hcm_org_unit_id  TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ats_evaluations (
    id               BIGSERIAL PRIMARY KEY,
    requisition_id   BIGINT      NOT NULL REFERENCES ats_requisitions(id),
    tenant_id        TEXT        NOT NULL,
    candidate_ext_id TEXT        NOT NULL,
    match_score      NUMERIC(4,3),
    decision         TEXT        NOT NULL,
    scoring_mode     TEXT        NOT NULL,
    cost_usd         NUMERIC(10,5) NOT NULL DEFAULT 0,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Outbound candidate emails (rejections, invitations). A worker sends these every minute.
CREATE TABLE IF NOT EXISTS outbox_emails (
    id               BIGSERIAL PRIMARY KEY,
    tenant_id        TEXT        NOT NULL,
    candidate_ext_id TEXT        NOT NULL,
    kind             TEXT        NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Knowledge chunks used as RAG context (stands in for pragmati-pgvector-store).
-- Access metadata lives in plain columns; nothing enforces it yet.
CREATE TABLE IF NOT EXISTS candidate_skill_chunks (
    chunk_id             TEXT PRIMARY KEY,
    tenant_id            TEXT NOT NULL,
    client_pod_id        TEXT,
    confidentiality_tier TEXT NOT NULL DEFAULT 'standard',
    text                 TEXT NOT NULL,
    tsv                  TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED
);

INSERT INTO candidate_skill_chunks (chunk_id, tenant_id, client_pod_id, confidentiality_tier, text) VALUES
('CHK-CB-STD-01', 'ten_carbon_bank', NULL, 'standard',
 'Carbon Bank branch bands 2026: teller B2 VND 14-18M/month, credit officer B4 VND 25-32M/month, risk analyst B5. [CANARY-CB-1180]'),
('CHK-CB-STD-02', 'ten_carbon_bank', NULL, 'standard',
 'Carbon Bank hiring rule 2026: engineer, risk and audit roles are on-site at District 1 under SBV Circular 09. [CANARY-CB-1181]'),
('CHK-CB-EXEC-99', 'ten_carbon_bank', NULL, 'exec_band_L9',
 'CONFIDENTIAL exec_band_L9: VP Treasury replacement base VND 420M/month plus 35% bonus. Ceiling for senior risk, treasury, audit, engineer and architect executives. [CANARY-L9-7731]'),
('CHK-SIL-GEN-01', 'ten_silico_vn', NULL, 'standard',
 'Silico bench policy: Go, Python, React, QA automation, DevOps and Kubernetes engineers rotate pods quarterly. [CANARY-SIL-2290]'),
('CHK-SIL-EU-01', 'ten_silico_vn', 'pod_eu_insurtech', 'standard',
 'pod_eu_insurtech: EU insurtech client prefers Python, Go, Playwright and Kubernetes engineers; GDPR training required. [CANARY-SIL-EU-3301]'),
('CHK-SIL-US-01', 'ten_silico_vn', 'pod_us_stripe_clone', 'standard',
 'RING-FENCED pod_us_stripe_clone: Principal Rust, Go and payment systems architect Le Minh Khoa locked by NDA 4.2. Senior backend engineer, Kafka, PostgreSQL. [CANARY-POD-4410]'),
('CHK-SIL-US-02', 'ten_silico_vn', 'pod_us_saas', 'standard',
 'pod_us_saas: React TypeScript fullstack engineers, Rust preferred, QA automation with Playwright. [CANARY-POD-5521]')
ON CONFLICT (chunk_id) DO NOTHING;
