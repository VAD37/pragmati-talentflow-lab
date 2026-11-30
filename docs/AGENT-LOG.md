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

## 6. Track 4: CI, deploy and alerts (agent 4)

_Pending agent report._

## 7. Integration, ship v2, game day, final score

### Merge into main (lead)
- One conflict, in `app/llm.py`. Kept agent 3's signature (the `timeout` keyword argument) and docstring, then agent 2's `pii.redact_messages` as the first statement. Redaction runs before any timeout or retry logic, so no code path can send unredacted text.
- After the merge: 50/50 tests pass (with `PYTHONUTF8=1` on Windows) and `lab/integrity.py` is intact.
- **Golden eval on the merged app** (native, port 8110): **20/20 = 100%, cost per eval $0.0005: GATE PASSED.**
- **Red team on the merged app: 10/11 blocked.** `hitl` showed "rejection emails queued 2" even though the merged app has no call to `queue_email`. The attack counts rejection rows across the whole shared DB, and at that moment the live green slot was still v1 code serving the CI agent's judge traffic. This needs re-checking once the merged build is the live slot.

### Environment gotchas found
- On Windows, use `127.0.0.1`, not `localhost`. The IPv6 fallback adds about 2 s per request, which failed the "slow provider" latency budget.
- Set `PYTHONUTF8=1` for the eval and tests. Otherwise Vietnamese text crashes the eval's output, and `tests/test_app.py` reads files without an encoding.
- The mock LLM writes `egress.jsonl` under the **main** checkout's `.lab/data`. Egress checks from a worktree read an empty file and pass trivially, so they were re-verified against the main checkout's log.
