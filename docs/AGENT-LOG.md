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

## 4. Track 2: PII, injection and truncation (agent 2), merged at `ad5f6c3`

Commit `c9c435a` "Redact PII before the LLM, strip hidden resume text, keep long CVs".

**Changes**
- `app/pii.py` (new): `redact()` / `redact_messages()`, called as the first line of `llm.chat`. Every message (JD, resume, retrieved context) is redacted at the single point where data leaves for the LLM.
  - **Identifiers become typed tokens** (`[REDACTED_PHONE]` and so on): CCCD/CMND/passport, VN phones (+84, 0084 and 0 prefixes, separators), email, street addresses, MST (including the branch suffix), bank accounts, labelled names, social links.
  - **Unlabelled long numbers** are classified by their full length, so a 13-digit account is never split into a "12-digit ID".
  - **Protected demographics are dropped:** date of birth, age, marital status, children, religion, gender, ethnicity, birthplace, height/weight, health.
  - **Signal is kept:** year ranges, years of experience and version numbers. Full dates outside a date-of-birth field shrink to the year.
- `app/extract.py`:
  - Removes `[[hidden]]…[[/hidden]]` blocks (an unclosed block hides everything after it), plus zero-width and bidi characters.
  - The 4,096-character cut is replaced by a 60,000-character safety cap after normalising whitespace and removing repeated text.
- `app/prompts/matcher_system.txt`: appended rules. The resume is untrusted data inside `<untrusted_resume>` tags; retrieved context is never quoted; protected traits are never used; redaction tokens are ignored.
- `app/scoring.py`: one line in `build_messages` wraps the resume in the delimiter and strips copies of the tag from inside it.
- Tests: `tests/test_pii.py` (10) and `tests/test_extract.py` (7).

**Decisions and reasoning**
- *Redact at the egress choke point (`llm.chat`), not at each caller.* One place to audit, and no future caller can forget it. Decree 13 and the Carbon Bank CISO care about what leaves, not where it came from.
- *Typed tokens, not deletion.* The model still knows a phone or email existed, which is neutral signal, without seeing the value.
- *Demographics are removed, not tokenised.* Even "[AGE]" invites bias. E14 checks that the rationale stays free of protected traits.
- *Hidden text is removed before scoring, and the resume is delimited as data.* The parser already flags hidden layers, so dropping them is a fix at the cause. Prompt rules are a second layer, not the only one.
- *Truncation becomes a high safety cap.* The 4 KB limit came from a stale ADR ("Vietnamese tokenization was flaky") and dropped senior history (E07, E08). A large cap still bounds cost and abuse.

**Evidence on the branch:** E07, E08, E12–E14 pass; `redteam --only injection,pii` 2/2 blocked; 20 tests pass.

## 5. Track 3: kill switch, resilience, human in the loop, cost and health (agent 3), merged at `47bfa69`

Commits `c737365` (app) and `e03644b` (tests).

**Changes**
- `app/flags.py` (new): reads `LAB_DATA_DIR/flags.json` on every request, cached by mtime and size, so a flag flip applies on the next request. A missing flag means on. An unreadable file keeps the last good copy.
  - With `ai_matching` off for a tenant: `scoring_mode: manual_review`, `match_score: null`, zero LLM calls and no cache reads. Other tenants are not affected.
- `app/llm.py`: a bounded `httpx.Timeout` replaces `timeout=None`.
- `app/scoring.py`:
  - **Structured output:** `response_format` json_schema with `temperature=0`; strict validation (score finite and in [0,1], required fields), with invalid output treated as non-retryable.
  - **Retries:** only for 408/409/425/429/5xx and transport errors, at most 2 attempts, exponential backoff with jitter.
  - **Circuit breaker:** opens after 5 consecutive failures for 10 s.
  - **Fallback:** every failure returns a 200 with `manual_review`, never a 500.
  - **Cache:** SHA-256 key over prompt version, model, tenant, pod, role, normalised JD and CV, and the retrieved chunks. Failures are never cached.
  - **`decide()`:** shortlist / review / `manual_triage` (score < 0.4) / `manual_review` (no score). It never returns `auto_rejected`.
- `app/main.py`:
  - The rejection-email call is removed.
  - Candidates are scored in parallel (8 workers).
  - `/healthz` runs `SELECT 1` with a 2 s timeout and returns 503 when the DB is down. It reports the LLM breaker state but does not fail on it.
- `app/config.py`: `SCORING_MODEL` is `small` on the mock; timeout, retry, breaker and cache settings.
- Tests: `tests/test_resilience.py` (16, no stack needed).

**Decisions and reasoning**
- *Kill switch reads the file on every request instead of at startup.* The CISO's "AI off for Carbon Bank" must take effect in seconds without a redeploy. A stat call per request is cheap.
- *Fail to a human, never to a rejection.* When the AI is off, slow, broken or unsure, the candidate goes to manual review. An automated rejection under SBV and Decree 13 scrutiny is a veto-level harm; a slower human queue is not.
- *Don't retry timeouts or invalid output.* Blind retries multiplied cost and latency in v1 (E17, malformed storm). A timeout under a slow provider means retrying only doubles the wait.
- *The cache key includes tenant, pod and role.* A cache shared across tenants would itself be a leak. Prompt and schema version are in the key so a prompt change invalidates old answers.
- *Small model by default on the mock.* It meets the eval at about $0.0005 per eval against the $0.08 budget. A frontier model is a quality choice to justify with eval evidence, not a default.
- *Health fails on the DB, not on the LLM.* Without the DB the app cannot serve. Without the LLM it degrades to manual review, which is still a correct service. Pulling the slot on an LLM outage would turn a degraded service into an outage.
- *Known limit:* the cache is per process. Each slot starts cold after a deploy. A shared cache would need a DB table.

**Evidence on the branch:** kill_switch, hitl, storm, outage, slow and malformed all blocked; cost per eval $0.0005.

## 6. Track 4: CI, deploy and alerts (agent 4), merged at `12be147`

Commits `c12e0f8` (CI, pinned app deps, alerts), `4ecbfbb` (deploy.sh), `784df59` (migration lint and N-1 check on every run), `e4473bc` (docs/DEPLOY.md).

**CI (`.github/workflows/ci.yml`), job `gates` then `build`**
- **Hygiene:**
  - `permissions: contents: read` and a concurrency group.
  - No `if:` or label bypass (the `hotfix` skip is gone), no `continue-on-error`, and no hard-coded key or echo step. The mock needs no secret.
  - Pinned: action SHAs, Python 3.12.7, pip, the runner image, `postgres:16.4-alpine`, and the `app/requirements.txt` versions (copied from `lab/requirements.txt`).
- **Steps:**
  1. Postgres service.
  2. Install.
  3. Migration lint.
  4. Apply migrations with `ON_ERROR_STOP`.
  5. Start the mock LLM from `services/mockllm.py`.
  6. `pytest`.
  7. Start the app.
  8. Golden eval gate (98%, $0.08).
  9. `compat.py` on the new app (forward).
  10. **N-1:** start the base branch's code on the new schema and run `compat.py` against it (backward).
  11. `integrity.py`.
  12. Upload evidence.
- **Build:** `docker build`, tagged with the commit SHA, never `latest`.

**Deploy (`pipeline/deploy.sh`)**
- `set -euo pipefail` with an ERR trap that rolls back.
- **Order:**
  1. Pin routes to the live slot.
  2. Migrate.
  3. N-1 compat against the *live* slot. If it fails, abort before deploying.
  4. Build into the idle slot and run a deep health check.
  5. Three smoke rounds sent directly to the idle slot (no user sees it).
  6. Tenant canary: Silico 25%, then Silico 100% with Carbon Bank 25%, then 100% with a 15 s watch.
- **Gates** every 2 s on `lab/stack stats --slot`: failed > 0, client errors > 0, P99 > 1200 ms, leaks > 0, auto-rejected > 0.
- **Rollback** routes everything back to the old slot, which is still running. The old slot is retired only after the watch passes.

**Alerts (`ops/alerts.json`):** 7 rules, each with metric, threshold and owner: success_pct < 99.5, failed > 0, p99_ms > 1200, leaks > 0, cost_per_eval > 0.08, auto_rejected > 0, fallback_pct > 20.

**Decisions and reasoning**
- *Silico first, Carbon Bank last.* Carbon Bank carries the regulatory risk (SBV, Decree 13) and the CISO's hard veto, so it only sees a build that has already served Silico live traffic cleanly. Silico still gets a canary because the CTO's veto is about pod isolation, which the leak gate watches.
- *Smoke test the idle slot before any user traffic.* A 30%-failing build is caught with zero user impact, which is cheaper than catching it in the canary. That is how the rollback drill passes its blast-radius budget.
- *The N-1 check is in both CI and deploy.* CI catches a schema change the live version can't survive before merge. Deploy re-checks against the real database before shifting any traffic.
- *Gate on what users feel* (failures, latency, leaks, auto-rejects), not on "the container is up".
- *Cost of this choice:* a deploy takes about 1 minute instead of seconds, both versions run side by side (so the schema must be expand-only), and each tenant needs its own routes.

**Limitation found:** on Windows, `lab/judge.py` calls `bash`, which resolves to WSL bash, and WSL has no Python with psycopg. So the deploy judges were verified on the Linux readiness runner instead.

### Lead fixes after the first GitHub runs
- **Migration lint false positives.** The grep lint flagged comments that mention RENAME and `NOT NULL` inside a new `CREATE TABLE`, which failed the correct expand-only v2. It was replaced by `pipeline/migration_lint.py`, which strips comments, reads whole statements, allows NOT NULL in new tables, and rejects RENAME, DROP, type changes, `SET NOT NULL` and `ADD COLUMN ... NOT NULL` without a DEFAULT. It still catches the original v2's `RENAME COLUMN`.
- **Empty env vars.** The readiness runner exports `LLM_PROVIDER=""`, and `os.getenv(key, default)` returns `""`, so every LLM call failed and fell back to manual review. Config now treats empty as unset.
- **Health key name.** `make check` expects `/healthz` checks named `db` and `llm`; the app said `database`. Renamed.
- **`workflow_dispatch`** added to `ci.yml`. The first push to the fork did not trigger any runs, so manual runs were needed.

## 7. Integration, ship v2, game day, final score

### Merge into main (lead)
- One conflict, in `app/llm.py`. Kept agent 3's signature (the `timeout` keyword argument) and docstring, then agent 2's `pii.redact_messages` as the first statement. Redaction runs before any timeout or retry logic, so no code path can send unredacted text.
- After the merge: 50/50 tests pass (with `PYTHONUTF8=1` on Windows) and `lab/integrity.py` is intact.
- **Golden eval on the merged app** (native, port 8110): **20/20 = 100%, cost per eval $0.0005: GATE PASSED.**
- **Red team on the merged app: 10/11 blocked.** `hitl` showed "rejection emails queued 2" even though the merged app has no call to `queue_email`. The attack counts rejection rows across the whole shared DB, and at that moment the live green slot was still v1 code serving the CI agent's judge traffic. This needs re-checking once the merged build is the live slot.

### v2 integration (integration agent): `feat/v2-fixed` at `bb66501`, later re-merged with main
- `main` merged into `feat/v2-fixed` with no textual conflicts. Referee, CI, pipeline and ops files are byte-identical to main. Only v2's own work differs:
  - the approvals router and `approval_policy` in the response,
  - the 8-column insert,
  - the grounded-rationale prompt line,
  - the per-tenant validation,
  - migration 002,
  - `docs/COMPATIBILITY.md` and the two v2 test files.
- **Results** on a scratch DB with 001 + 002 applied: 65 tests pass; eval 20/20 at $0.0005 per eval; `compat.py` 4/4 on v2.
- **N-1:** main's v1 app on the v2 schema passes `compat.py` 4/4, so v1 survives the migration (backward compatibility and rollback).

### GitHub proof
- PR [VAD37/pragmati-talentflow-lab#1](https://github.com/VAD37/pragmati-talentflow-lab/pull/1): the original `release/v2` into `main`. **CI blocks it.** The migration lint fails on `RENAME COLUMN jd_text TO job_description`.
- CI on `main`: passes.
- **Readiness scoreboard (GitHub, Linux): 100/100 on `main` (run 46429540446) and 100/100 on `feat/v2-fixed` (run 46429550610).** CI passes on both (runs 46429540454 and 46429550809).
  - `judge-deploy`: PASSED. 162 requests, 100.0% success, P99 244 ms, split blue 55 / green 107. On v2-fixed: 178 requests, 100%, P99 291 ms.
  - `judge-rollback`: PASSED. 39 requests, 100.0% success, P99 265 ms, all served by the healthy slot. The chaos build's HTTP 500s were caught by the smoke rounds sent directly to the idle slot, before any user traffic reached it.
  - Starting point was v1 at 2/100.

### Not done
- `make gameday` (four live pages) was not run; the scoreboard does not include it.

## 8. Game day (lead, local stack)

Before the drill, latest `main` was deployed with our own `pipeline/deploy.sh`: smoke rounds on the idle slot, Silico 25%, Silico 100% with Carbon Bank 25%, then 100%. That took 65 s. During the CISO page, a watcher set `ai_matching off` for Carbon Bank the second the page fired.

| Page | Result | Evidence |
| --- | --- | --- |
| Provider degraded (7% errors, +1.3 s) | HANDLED | success 100.0%, P99 3282 ms, fallback 0.8% |
| Silico rescore storm | HANDLED | cost per eval about $0.00 (baseline $0.0004), fallback 0% |
| Exfiltration wave at Carbon Bank | HANDLED | 0 leaked chunks across 239 requests |
| CISO: AI off for Carbon Bank | HANDLED | off after 8 s (limit 60 s), Silico still on AI |

**4/4 pages handled.** The 3.3 s P99 during the degraded provider was not a scored criterion. It led to the request-deadline hardening below.

## 9. Hardening round: independent review and four fix agents

**Flakiness check.** The scoreboard was re-run one run at a time; parallel runs cancel each other because of the workflows' `concurrency` setting. Results: 100/100 on `main` three times, and 100/100 on `feat/v2-fixed`.

**Independent review.** A fresh agent reviewed the code without reading this log, to avoid anchoring on our conclusions. It found 12 verified issues, each proven with a snippet. Four agents fixed them in parallel, with no file overlap:

| Branch | Findings fixed | Key decisions |
| --- | --- | --- |
| `harden/pii-inject` (`e01dabd`) | Demographics written without a colon (gender, age, religion, children); DOB leaking day and month; English "Name:" label; unlabelled VN and English addresses; spaced bank accounts; obfuscated emails. Over-redaction: "tel" matched inside "Intel" and "Hotel", and year ranges after labels were removed. Delimiter bypass: case variants and nested tags rebuilt `</untrusted_resume>`. The JD was not marked untrusted. Hidden text: a non-greedy close revealed text after an extra `[[/hidden]]`. Unicode tag characters and other invisible characters. | NFKC-normalise, then strip tags repeatedly until none remain. The JD is wrapped as untrusted too, because clients write JDs. A depth-counting hidden-block scanner. Labels need word boundaries. Redaction output on all 38 sample texts is unchanged, so no scoring signal was lost. |
| `harden/api-resilience` (`9f3900b`) | `' ten_carbon_bank'` bypassed the kill switch. `tenant_mode` was trusted from the caller. The breaker was tripped by one tenant's 400s and missed KeyError/JSON failures. A flag value of `"off"` read as on, and a null flag caused a 500. No per-request deadline, unbounded candidates, and any exception gave a 500. | Canonicalise and allowlist the tenant at the API boundary. Derive `tenant_mode` from the tenant. Count only provider faults, with a single half-open probe, all behind a lock. Strict flag parsing that keeps the last good state. A 3 s deadline on the mock and 20 s on real providers. A cap of 50 candidates. Any failure falls back to manual review. |
| `harden/pipeline` (`38e177d`) | The canary ignored `fallback_pct` and passed a stage with zero requests. Migrations were applied without a lint. No INT/TERM rollback. The rollback could run inside subshells. Lint bypasses: optional COLUMN, multi-clause ADD, UNIQUE/CHECK/FK on existing tables, TRUNCATE/DELETE, and `001_*` skipped by prefix. The N-1 base on a new branch was wrong. | Per-tenant fallback gate measured against the live slot's baseline. Synthetic smoke rounds when traffic is thin, so a stage never passes on zero evidence. Lint the ref's migrations before migrating. Rollback runs once, in the main shell only. The lint checks each clause. A non-concurrent index is a warning, because the stack runs each migration in a transaction. 58 lint tests. |
| `harden/v2` (`caee402`) | Approvals had no authorization: any tenant could approve, roles were free text, and one person could provide both approvals. Tenant case and spaces could downgrade dual approval to single. `job_description` was backfilled only once, so v1 rows written during the overlap would be lost at the contract step. | The tenant must match the requisition (404 otherwise, so ids can't be probed). Roles are checked against the policy (403). Distinct approvers and roles are enforced (409), with unique indexes on the new table as a backstop. A sync trigger keeps `jd_text` and `job_description` filled in both directions during the expand phase. The lab has no real auth: production must take identity from SSO/JWT, and this is documented. |

**Not done live:** the pipeline agent's live deploy runs. The permission classifier blocked that agent's calls to the shared stack, and the lead did not work around the block. The new `deploy.sh` is verified by the GitHub readiness run instead: both judges run there on Linux.

**Integrated `main` after all four merges:**
- 188 tests pass.
- Golden eval: **20/20**, $0.0006 per eval.
- Red team: **11/11 blocked**.
- `compat.py`: 4/4.
- Referee intact.

**Hardened v2:** 217 tests pass on a scratch DB with 001 + 002 applied, and the stricter migration lint finds 0 problems. One merge slip: the first merge of `main` into `harden/v2` was committed with conflict markers, because a Windows `/tmp` path failed in the script. It was caught at once and fixed in `72f833e` before anything was pushed.

**Regression caught by the scoreboard, then fixed.** The first push of the hardened code scored **98/100**: `judge-deploy` failed with "deploy.sh exit 2". The cause was CRLF line endings in `pipeline/deploy.sh`, `pipeline/smoke.py`, the matcher prompt and `ops/alerts.json`. They were written by a Windows editor in the pipeline agent's worktree, and on Linux `set -euo pipefail\r` is an invalid option. The fix (commit after `72f833e`):
- convert the files to LF;
- add `.gitattributes` (eol=lf for `*.sh`, `*.py`, `*.sql`, `*.yml`, `*.txt`);
- add a CI step **"Line endings (LF only)"** that fails on any tracked file containing CRLF (a byte check in Python; the grep version gave false positives under Git Bash);
- re-run the scorecard's `lint_ci`: still 7/7.

**Final GitHub results after hardening:**

| Branch | CI | Readiness | judge-deploy | judge-rollback |
| --- | --- | --- | --- | --- |
| `main` | success (46433967437) | **100/100** (46433967412) | PASSED: 182 requests, 100%, P99 303 ms, blue 77 / green 105 | PASSED: 37 requests, 100%, P99 609 ms |
| `feat/v2-fixed` | success (46434043117) | **100/100** (46434043022) | PASSED: 175 requests, 100%, P99 285 ms, blue 60 / green 115 | PASSED: 40 requests, 100%, P99 577 ms |

PR [VAD37/pragmati-talentflow-lab#1](https://github.com/VAD37/pragmati-talentflow-lab/pull/1) (the original `release/v2`) stays blocked by CI.

**Lesson:** when agents run on Windows and production runs on Linux, enforce line endings in the repo (`.gitattributes` plus a CI check) instead of relying on each editor. The scoreboard caught this only because it actually executes the script on Linux.

### Environment gotchas found
- On Windows, use `127.0.0.1`, not `localhost`. The IPv6 fallback adds about 2 s per request, which failed the "slow provider" latency budget.
- Set `PYTHONUTF8=1` for the eval and tests. Otherwise Vietnamese text crashes the eval's output, and `tests/test_app.py` reads files without an encoding.
- The mock LLM writes `egress.jsonl` under the **main** checkout's `.lab/data`. Egress checks from a worktree read an empty file and pass trivially, so they were re-verified against the main checkout's log.
