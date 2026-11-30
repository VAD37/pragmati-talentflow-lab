# v2 compatibility: backward, forward and rollback

TalentFlow runs two app slots (blue and green) against **one shared Postgres**. During a v2 rollout, v1 and v2 serve live traffic at the same time. After a rollback, v1 runs again on a database that v2 has already migrated and written to. Every v2 change therefore has to hold in all four directions below. This doc lists each landmine we found in `release/v2`, the compatibility rule it broke, the fix, and the reasoning behind the fix.

## The four directions we design for

| Direction | Question | Example in v2 |
| --- | --- | --- |
| **Backward (N-1 code, N schema)** | Can v1 still run once migration 002 is applied? | v1 inserts `jd_text`, so the column must still exist |
| **Forward (N code, N-1 data)** | Can v2 handle rows that v1 wrote, before or during the overlap? | Carbon Bank requisitions created by v1 have `approval_policy = NULL` |
| **Rollback (N → N-1)** | If v2 is pulled mid-rollout, does v1 keep working on data v2 wrote? | v2 rows have the extra columns and `ats_approvals` rows; v1 must ignore them |
| **Contract (API clients)** | Does every tenant's existing request still get the same answer shape and validation? | Silico (standalone) never sends HCM ids |

Rule of thumb: **schema changes are expand/contract**, **API changes are additive**, and **behaviour changes (prompts) go through the same eval gate as code**.

## Landmine 1: schema rename that v1 cannot survive

**Original v2:** `migrations/002_approvals.sql` renamed `ats_requisitions.jd_text` to `job_description`, and v2's insert wrote only `job_description`.

**Why it breaks:** migrations apply to the shared DB *before* traffic moves. The moment 002 runs, every v1 `INSERT ... (jd_text, ...)` fails, so both tenants get 500s from the slot that is still live. Rolling back the app does not help, because the column is gone. It is a one-way door that fails backward compatibility and rollback together.

**Fix (expand phase only):**
- `ADD COLUMN IF NOT EXISTS job_description` (nullable), then backfill from `jd_text`.
- A `BEFORE INSERT OR UPDATE` trigger on `ats_requisitions` (`ats_requisitions_sync_jd`) keeps the two columns in sync for the whole overlap: it fills `job_description` from `jd_text` when only `jd_text` is written (v1), and `jd_text` from `job_description` when only `job_description` is written (a future v3). An update that changes only one of them is copied to the other. It is created with `CREATE OR REPLACE FUNCTION` / `CREATE OR REPLACE TRIGGER` (Postgres 14+, the stack runs 16), so a re-run needs no `DROP`.
- v2 writes **both** `jd_text` and `job_description`. v1 keeps writing `jd_text` only.
- `approval_policy` is added as **nullable**, with no `NOT NULL` and no default that would mislabel old rows. Existing Carbon Bank rows are backfilled to `dual`.
- `ats_approvals` is a new table. v1 never touches it, so it is invisible to v1 on rollback.
- Every statement is `IF NOT EXISTS` or guarded by `WHERE ... IS NULL`, so it is safe to re-run. A deploy that retries the migration does not fail.

**Reasoning:** expand/contract turns a breaking rename into two releases that are each backward compatible.

| Phase | Release | Change | Safe because |
| --- | --- | --- | --- |
| Expand | v2 (this one) | add + backfill `job_description`; sync trigger; dual-write | v1 still has `jd_text`; v2 never *reads* `job_description` yet; the trigger fills `job_description` on every v1 write |
| Migrate readers | v3 | read `job_description` (may write only it; the trigger fills `jd_text` for a v2 rollback) | v1 is gone from all slots |
| Contract | v4 | verify `job_description IS NULL` count is 0 (re-run the backfill as a safety net), drop the sync trigger and function, then `DROP COLUMN jd_text` | no running version and no rollback target uses `jd_text` |

Why the trigger and not only the 002 backfill: the backfill runs once, when 002 is applied. v1 keeps inserting rows with `jd_text` only during the canary and after any rollback, so without the trigger those rows would keep `job_description = NULL` and the contract step would lose their job descriptions. Proven on a throwaway database: a v1-style insert of only `jd_text` after 002 gets `job_description` populated, and an update of only `jd_text` is copied across.

**Forward-compat detail (approvals):** Carbon Bank requisitions created by v1, before 002 or during the overlap, have `approval_policy = NULL`. Without care, v2 would treat them as single approval, and an offer could be released with only the branch manager's sign-off. That breaks the SBV dual-control requirement the CISO vetoes on. `app/approvals.py: effective_policy()` derives the policy from the tenant when the stored value is NULL, and never lets a stored `single` downgrade a tenant that requires `dual`.

## Hardening: dual approval that one person (or another tenant) could satisfy

**Original v2 fix:** `POST /api/v1/ats/requisitions/{id}/approvals` took any `approver_role` string and any `approved_by`. One person posting `branch_hiring_manager` and then `risk_committee` released the offer, and any tenant could approve any other tenant's requisition by walking the sequential ids. Tenant ids were compared exactly, so `" ten_carbon_bank"` was treated as a single-approval tenant.

**Fix:**
- The request carries `tenant_id` (like the ingest API). A requisition of another tenant answers **404**, the same as a missing id, so ids cannot be probed. `GET .../approvals` needs `?tenant_id=` too.
- `approver_role` must be one the requisition's policy allows: `branch_hiring_manager` and `risk_committee` for dual (Carbon Bank); `hiring_manager` or `branch_hiring_manager` for single. Anything else is **403**.
- One person approves a requisition at most once, and each role approves at most once (**409**). So dual approval always needs two distinct people in the two distinct roles. The status check also counts distinct approvers, as defence in depth.
- Database guard in 002: `UNIQUE (requisition_id, lower(btrim(approver_role)))` and `UNIQUE (requisition_id, lower(btrim(approved_by)))` on `ats_approvals`. This is expand-safe because `ats_approvals` is a new table that v1 never writes. It also closes the race between two concurrent requests.
- Tenant ids, roles and approver ids are canonicalised (`strip().lower()`) in `policy_for` / `effective_policy` and in every comparison; the 002 policy backfill uses `lower(btrim(tenant_id))`.

**Limit (lab only):** the lab has no authentication, so tenant, role and identity come from the request body and can only be checked for consistency. A real deployment must take them from an authenticated principal (SSO / JWT claims) and ignore the body. This is written at the top of `app/approvals.py`.

**Contract note:** the approvals endpoint is new in v2 and not yet released, so making `tenant_id` required is not a breaking change for any existing client.

**Guard rails added:** `tests/test_v2_landmines.py` fails the build if any migration after 001:
- renames or drops a column or table,
- tightens an existing column, or
- adds `NOT NULL` without a default.

It also checks that v2's insert still writes `jd_text`, that 002 keeps the two description columns in sync with the trigger, and that `ats_approvals` has the per-role and per-person unique indexes. `tests/test_approvals.py` runs the approval API against a real database: one person in both roles, a repeated role, an unknown role, another tenant and a respelled tenant id are all rejected. For CI, the N-1 check is:
1. Apply the new migrations.
2. Start the *old* release.
3. Run `python lab/compat.py --url <old slot>`.

## Landmine 2: contract change that breaks one tenant

**Original v2:** the validation "cleanup" required `hcm_position_id` and `hcm_org_unit_id` from every tenant.

**Why it breaks:** Silico is `standalone` and has no HCM, so it never sends those ids. Every Silico ingest becomes a 422, and Silico loses screening entirely, while Carbon Bank tests stay green. It is a backward-incompatible API change that only shows up per tenant.

**Fix:** the HCM-id requirement is scoped back to `tenant_mode == "hcm_coupled"`, and the per-tenant contract is written down next to the rule and in tests:
- Silico without ids is valid.
- Carbon Bank needs both ids.
- An empty candidate list is still rejected.

**Reasoning:** an API change must be additive for existing clients. A new required field is a breaking change unless every client already sends it. The v2 response gains `approval_policy`; that is additive, so old clients ignore it.

## Landmine 3: prompt change that makes the model say things the resume does not

**Original v2:** the system prompt asked for a "persuasive" rationale that highlights leadership "so hiring managers say yes faster".

**Why it breaks:** the API shape stays compatible, but its *behaviour* changes. The mock shows the model inflating the score by about 0.08 and inventing evidence ("Led a team of 20 engineers across 3 countries"). The risks:
- Scores can cross the review or shortlist thresholds.
- Recruiters can no longer trust the rationale.
- Ranking becomes unfair to candidates.

This is a semantic compatibility break: same fields, different meaning.

**Fix:** the prompt asks for a clear, friendly, plain-language rationale in which every claim is supported by a resume quote in `evidence`. It forbids inventing skills, leadership or years, and forbids adjusting the score. That keeps v2's "friendlier rationales" goal without the harm.

**Reasoning:** prompts are code. A prompt change has to pass the golden eval (grounded evidence, score stability) before it can ship. Tests also block the banned phrasing from coming back.

## Rollout order this implies

1. **Migrate first (expand).** Apply 002 while v1 is still 100% live. It is safe because 002 is backward compatible.
2. **N-1 check.** v1 on the migrated schema passes `lab/compat.py` for both tenants.
3. **Start v2 in the idle slot.** Health-gate it, then canary (see `docs/DEPLOY.md`). Both versions share one DB during the canary, which the expand-only schema allows.
4. **Rollback at any point** only moves traffic back to v1. No down-migration is needed, because v1 ignores the new columns and table, and v2's rows still have `jd_text`.
5. **Contract later.** Drop the sync trigger, then `jd_text`, only in a release after every slot and every rollback target reads `job_description`.

002 is not released (no shared database has applied it), so the trigger and the unique indexes were added to 002 itself. Once a migration has been applied anywhere, the runner skips it by file name, so any later change must go in a new file (003...).
