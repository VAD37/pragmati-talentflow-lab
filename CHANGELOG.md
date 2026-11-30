# Changelog

## v2.0.0 (release candidate)

- Carbon Bank dual approvals: offers need a branch manager and the Operational Risk Committee
  (`POST/GET /api/v1/ats/requisitions/{id}/approvals`). Retires `Carbon_Matrix_Hire_Tracker_v14.xlsm`.
  Carbon Bank requisitions created by v1 (approval_policy NULL) are still treated as dual.
- Friendlier, plain-language rationale summaries for recruiters, grounded in resume evidence only
  (the "persuasive, highlight leadership" instruction was removed: it made the model invent strengths).
- Migration 002 is expand-only so v1 and v2 can share the database during blue/green and rollback:
  `job_description` is added and backfilled next to `jd_text` (v2 writes both); dropping `jd_text`
  waits for a later contract release. `approval_policy` is nullable.
- Validation keeps the per-tenant contract: only `hcm_coupled` tenants (Carbon Bank) need HCM ids;
  standalone Silico requisitions never carry them.

## v1.0.0

- TalentFlow beta: AI-assisted screening for Carbon Bank and Silico.
