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
