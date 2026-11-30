# Deploy strategy (pipeline/deploy.sh)

**Choice: a tenant-by-tenant weighted canary on the two slots, gated on numbers, with automatic rollback.**

1. Make the live routes explicit, migrate (expand-only), then run `lab/compat.py` against the **live** slot: the
   running version must still serve both tenants on the new schema (N-1). If it cannot, stop and page.
2. Build the ref into the idle slot, wait for `/healthz` and require every dependency it reports (db, llm) to be ok.
3. Synthetic smoke (`lab/compat.py`, 3 rounds) straight at the idle slot. No user sees the new build yet; a bad
   build (the rollback drill's 30% failures) is caught here in about 30 s with zero failed user requests.
4. Canary: Silico 25% -> Silico 100% + Carbon Bank 25% -> everyone 100%. Each stage polls
   `./lab/stack stats --slot <idle> --json` every 2 s over everything the new slot has served and fails on any
   5xx, any 4xx contract regression, P99 > 1200 ms, any leak or any auto-reject. A stage needs a minimum number of
   requests, not just a fixed sleep.
5. Any failed gate or error: all routes back to the old slot (still running), stop the new one, exit 1.
   The old slot is retired only after the promoted build has passed a 15 s watch at 100%.

## Why this order

- **Silico first** (CTO Jason Dang, technical veto, US/EU pods): no regulator, and its standalone contract (no HCM
  ids) is the one a contract change breaks first, so it gives the earliest, cheapest signal.
- **Carbon Bank second, and smaller** (CISO Hoang Le, security veto, SBV / Decree 13): exposed only after the build
  has served real Silico traffic cleanly, and starting at 25%. Its CISO also has the per-tenant AI kill switch
  (`./lab/stack flag set ten_carbon_bank ai_matching off`) independent of the deploy.

## Schema: expand/contract (backward, forward, rollback)

Both versions run side by side during the canary, and rollback means the old code runs on the new schema.
So migrations only add (nullable or defaulted columns, new tables); renames and drops happen in a later release,
once nothing reads the old shape. CI enforces this twice: a migration lint (no RENAME / DROP / type change /
NOT NULL without DEFAULT after 001) and an N-1 job that starts the previous version on the new schema and runs
`lab/compat.py` (backward compatible), plus the new version on the same DB (forward). Migrations are never rolled
back automatically; the old code keeps working on the expanded schema instead.

## Cost

- About 60-90 s per deploy plus the build, against about 15 s for a full cutover.
- Two slots run side by side during the canary (double app capacity for a minute or two).
- Per-tenant routes and per-slot stats to watch; low traffic stages wait longer before their numbers count.
- Expand/contract means every schema change ships in two releases.

## Hardening (harden/pipeline)

- **Live slot down = abort.** With no healthy live slot there is nothing to roll back to, so deploy.sh exits 1
  before touching anything. `FORCE=1` deploys anyway and says so.
- **Lint before migrate.** The ref's own `migrations/` (via `git archive`) go through `pipeline/migration_lint.py`
  before `./lab/stack migrate`; any error aborts with nothing migrated. Only `001_init.sql` is exempt.
- **Lint rules.** Errors: RENAME; DROP of anything (with or without the optional `COLUMN`), except
  `DROP NOT NULL`; type change (`ALTER [COLUMN] c [SET DATA] TYPE`); `SET NOT NULL`; `ADD [COLUMN] ... NOT NULL`
  without a DEFAULT in that same clause; UNIQUE / PRIMARY KEY on an existing table (constraint, column or
  `CREATE UNIQUE INDEX`); CHECK / FOREIGN KEY on an existing table unless `NOT VALID`; TRUNCATE; DELETE.
  UPDATE backfills are allowed. Anything on a table created in the same file is allowed.
  **Decision:** a plain `CREATE INDEX` on an existing table is a *warning*, not an error: `./lab/stack migrate`
  runs each file in a transaction, where `CONCURRENTLY` is not allowed. On a big table, ship the index as its
  own migration outside a transaction.
- **Fallback is a failure signal.** A build whose LLM integration is broken still answers 200 with
  `manual_review`. The smoke (`pipeline/smoke.py`) and every canary gate compare the idle slot's per-tenant
  fallback share with the live slot's: limit `max(baseline + 20, 20)` percent (`FALLBACK_MARGIN`,
  `FALLBACK_FLOOR`). Measuring against the live baseline keeps the Carbon Bank kill switch or a provider outage
  that hits both versions from blocking every deploy. The gate also checks `success_pct >= 99.5`.
  `ops/alerts.json` alerts on fallback_pct > 20 with the same floor.
- **No pass on zero evidence.** A stage that reaches its deadline without enough real requests drives
  `SYNTH_ROUNDS` synthetic rounds at the idle slot (both tenants, fallback-checked); they must pass.
- **Cancel = rollback.** Ctrl-C / SIGTERM routes everything back to the live slot and stops the idle one.
  Rollback runs once, in the main shell only: with `set -E` the ERR trap also fires inside `$(...)`, where it
  now just fails the subshell and lets the main shell roll back.
- **CI N-1 base on a new branch** is the merge-base with the default branch (the version production runs), not
  the branch's own previous commit.
