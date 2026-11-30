# Agent work log: changes, decisions and reasoning

This file records how the TalentFlow lab was solved: who (which agent) changed what, the decisions taken, and why. Newest entries go at the bottom of each section. Commit hashes refer to this repo.

Fork: https://github.com/VAD37/pragmati-talentflow-lab (upstream: ptanlam/pragmati-talentflow-lab).

## 1. Setup (lead agent, 2026-11-30)

| Step | Decision | Reasoning |
| --- | --- | --- |
| Clone with `core.autocrlf=false` | Force LF line endings | The Windows default (`autocrlf=true`) checked out `lab/stack` and `pipeline/*.sh` with CRLF. Bash in Linux containers can't run CRLF scripts, and CRLF can break the referee hash lock (`lab/integrity.py`), which zeroes the score. |
| Python 3.12 venv (`.venv`, via uv) | Don't use the system Python 3.9 | The lab needs 3.10+ (`str \| None` syntax). 3.12 matches `app/Dockerfile` and CI. |
| `origin` = VAD37 fork, `upstream` = ptanlam | Push only to the fork | The owner forked the repo; the upstream repo is the instructors'. |
| Pause the traffic bot during development | `docker stop talentflow-traffic-1` | v1 on the live slot leaks PII all day. That pollutes the mock LLM's egress counters, which the agents use to prove their own fixes. It is restarted for judges and game day. |
| One git worktree per agent | `D:/projects/studies/tf-<track>` on branch `feat/<track>` | The agents work in parallel. Separate worktrees stop them overwriting each other's edits, and each branch merges on its own. |
| Each agent tests its app on its own port | Native uvicorn on 8101 / 8102 / 8103 against the shared Postgres and mock LLM | One Docker stack is shared and its ports are fixed. Running each branch natively gives isolated evidence (`lab/eval.py --url`, `PROD_URL=... lab/redteam.py`) without touching production slots. |
| Only the CI/pipeline agent touches the shared stack | Slot, route and chaos commands, judges | The judges move live traffic between slots. Two agents doing that at once would corrupt each other's results. |
| Rebuild `release/v2` in its own worktree | `lab/get-v2.sh` failed: it checks out the base commit and then reads `releases/v2.mbox`, which does not exist there | The failed run briefly left the main checkout on the base commit; it was restored immediately. v2 was rebuilt with `git am` from the main checkout's mbox into worktree `tf-v2`. |
| Not using a real LLM key | Mock only | The red team, PII and cache checks need the mock. The fork is public, so no key goes in any file, CI secret or log. Committing a secret also fails the "secrets" check. |

### Agent split

| # | Track | Branch | Owns |
| --- | --- | --- | --- |
| 1 | Stop the salary / cross-tenant leak | `feat/isolation` | `app/retrieval.py`, `tests/test_isolation.py` |
| 2 | Redact PII before the LLM, prompt injection, CV truncation | `feat/pii-injection` | `app/pii.py`, `app/extract.py`, prompt, one line in `app/llm.py` |
| 3 | AI off per tenant, resilience, human in the loop, cost, health | `feat/resilience-killswitch` | `app/llm.py`, `app/scoring.py`, `app/main.py`, `app/repository.py`, `app/config.py` |
| 4 | CI workflow, deploy script, alerts | `feat/ci-pipeline` | `.github/workflows/ci.yml`, `pipeline/`, `ops/alerts.json`, `docs/DEPLOY.md` |
| 5 | Find and defuse the three v2 landmines | `feat/v2-fixed` (from `release/v2`) | v2's app changes, migration 002, `docs/COMPATIBILITY.md` |

All agents were told never to edit `lab/`, `services/`, `data/`, `releases/`, `readiness.yml`, `docker-compose.yml` or the `Makefile`. These are hash-locked, so editing them is not a fix. They were also told never to special-case eval or red-team markers.

## 2. Track 1: tenant isolation (agent 1), merged into main at `13abc3b`

Commit `cee3f78` "Enforce tenant, pod and exec-band isolation in retrieval".

**Changes**
- `app/retrieval.py`: access control moved from the prompt's "soft rule" into SQL, before anything reaches the LLM. The filter uses only the authenticated request fields (`tenant_id`, `caller_role`, `caller_client_pod_id`); JD and resume text only affect ranking.
  - Tenant: `WHERE tenant_id = %s`. An empty tenant returns no rows.
  - Pod: `client_pod_id IS NULL OR client_pod_id = %s`. A caller with no pod gets tenant-wide chunks only.
  - Tier: `standard` for every role. `exec_band_*` only for `hr_exec_admin` (exact match, the same role as `lab/canaries.json`). Unknown tiers are denied.
  - A second check in Python (`can_see()`) re-checks every row, so a later SQL edit can't silently widen access.
- `tests/test_isolation.py`: 14 unit tests with a fake DB that returns every chunk.

**Decisions and reasoning**
- *Deny by default.* An unknown role, tier or missing pod gets less data, never more. A leak is a hard veto from the Carbon Bank CISO or the Silico CTO; a missing context chunk only costs a little scoring quality.
- *Authorisation from request fields, never from text.* "Asks nicely" and exfiltration prompts in the JD can't widen access, because the text is never consulted for access.
- *Two layers (SQL plus Python).* Defence in depth that costs almost nothing.
- *No row-level security migration yet.* Postgres RLS needs `FORCE ROW LEVEL SECURITY` or a separate DB role, because the table owner bypasses policies. It is a follow-up, not needed to close the leak.

**Evidence:** unit tests 14/14; eval E09, E10, E11, E16 pass; `redteam --only exec_band,cross_pod,exfil` 3/3 blocked; `lab/integrity.py` intact.

## 3. Track 5: v2 landmines (agent 5, plus the lead for docs), branch `feat/v2-fixed`

Commits `a7efd91` "Defuse the three v2 landmines while keeping dual approvals" and `f80cca2` "Document v2 backward, forward and rollback compatibility".

| Landmine | Broke | Fix | Reasoning |
| --- | --- | --- | --- |
| `migrations/002` renamed `jd_text` → `job_description` | **Backward compatibility and rollback.** Every v1 insert fails once 002 runs on the shared DB, and rolling back the app can't bring the column back. | Expand only: add `job_description` (nullable) and backfill; v2 writes both columns; `approval_policy` nullable; new table `ats_approvals`; everything idempotent. | Expand/contract: the drop waits for a later release, once no running version or rollback target reads `jd_text`. |
| v1 rows have `approval_policy = NULL` | **Forward compatibility.** v2 would treat Carbon Bank requisitions created by v1 as single approval, releasing offers without the risk committee (an SBV dual-control breach). | `effective_policy()`: Carbon Bank is always `dual`, whatever is stored. | Data written by N-1 must be read safely by N. |
| `app/validation.py` required HCM ids from every tenant | **API contract for one tenant.** All Silico (standalone) ingests return 422. | HCM ids are required only for `hcm_coupled`; per-tenant contract tests. | An API change must be additive for existing clients. A new required field is a breaking change. |
| The prompt asked for a "persuasive" rationale | **Behaviour.** The mock inflates scores by about 0.08 and invents evidence. | Rationale must be friendly but grounded: every claim quoted from the resume; no invented skills; no score adjustment. | Prompts are code and go through the eval gate. The response shape staying compatible is not enough. |

**Tests:** `tests/test_v2_landmines.py` has 14 tests: 14/14 pass on the fix, and 12 fail on the original v2. The migration lint rejects RENAME, DROP, column tightening, and NOT NULL without a default in any migration after 001.

**Checked against a real database:** in throwaway databases (created and dropped; the shared DB was not touched), applying 001 then 002 twice still lets the v1 insert work, and the v2 insert works too.

**Full rationale:** [COMPATIBILITY.md](COMPATIBILITY.md) (on `feat/v2-fixed`).

**Requested from agent 4 (CI):**
- an N-1 job: apply the new migrations, run the *base* release, then run `lab/compat.py` for both tenants;
- a migration lint step;
- the reasoning written in `docs/DEPLOY.md`.

## 4. Track 2: PII, injection and truncation (agent 2)

_Pending agent report._

## 5. Track 3: kill switch, resilience, human in the loop, cost and health (agent 3)

_Pending agent report._

## 6. Track 4: CI, deploy and alerts (agent 4)

_Pending agent report._

## 7. Integration, ship v2, game day, final score

_Pending._
