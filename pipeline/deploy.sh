#!/usr/bin/env bash
# TalentFlow production deploy: progressive, tenant-by-tenant canary with automatic rollback.
# Usage: pipeline/deploy.sh <git-ref>
#
#   1. know the live slot and refuse to start if it is down (FORCE=1 overrides); never touch it until the
#      new build has proven itself
#   2. lint the ref's migrations (expand-only, pipeline/migration_lint.py) BEFORE anything touches the database,
#      migrate, then prove the LIVE version still serves both tenants on the new schema (N-1)
#   3. build the ref into the idle slot, wait for a deep health check
#   4. synthetic smoke against the idle slot directly (no user sees it yet): HTTP 200 for both tenants AND the
#      share of fallback (manual_review) scores no worse than the live slot's (pipeline/smoke.py)
#   5. canary: Silico 25% -> Silico 100% + Carbon Bank 25% -> everyone 100%, each step gated on
#      ./lab/stack stats --slot <idle> (failed, client errors, success %, P99, leaks, auto-rejects, and per-tenant
#      fallback % against the live slot's baseline). A stage never passes on zero evidence: if real traffic is too
#      thin by its deadline, synthetic rounds are driven at the idle slot and must pass instead.
#   6. any failed gate, error or Ctrl-C/TERM -> all traffic back to the live slot, stop the idle one, exit 1
#   7. promote, watch, then retire the old slot
# See docs/DEPLOY.md for why this order suits Carbon Bank and Silico.
set -euo pipefail
set -E  # ERR trap also fires inside functions (and command substitutions: see the guard in rollback)
cd "$(dirname "$0")/.."
. pipeline/lib.sh

REF=${1:-main}
MAX_FAILED=${MAX_FAILED:-0}
MAX_CLIENT_ERRORS=${MAX_CLIENT_ERRORS:-0}
MIN_SUCCESS_PCT=${MIN_SUCCESS_PCT:-99.5}
MAX_P99_MS=${MAX_P99_MS:-1200}
MAX_LEAKS=${MAX_LEAKS:-0}
MAX_AUTO_REJECTED=${MAX_AUTO_REJECTED:-0}
export FALLBACK_MARGIN=${FALLBACK_MARGIN:-20}   # idle fallback % may exceed the live baseline by this much...
export FALLBACK_FLOOR=${FALLBACK_FLOOR:-20}     # ...and is never held to less than this (ops/alerts.json: > 20%)
FALLBACK_MIN_REQUESTS=${FALLBACK_MIN_REQUESTS:-5}
SMOKE_ROUNDS=${SMOKE_ROUNDS:-3}
SYNTH_ROUNDS=${SYNTH_ROUNDS:-2}
TENANTS=${TENANTS:-"ten_silico_vn ten_carbon_bank"}
FORCE=${FORCE:-0}

MAIN_PID=$BASHPID
ROLLING_BACK=0
SHA=$(git rev-parse --verify --quiet "$REF^{commit}") || { log "unknown ref $REF"; exit 1; }
LIVE=$(live_slot)
IDLE=$(other_slot "$LIVE")
EXPOSED=0      # 1 once any user traffic can reach IDLE
EXPOSED_AT=$SECONDS
log "deploying $REF (${SHA:0:7}): $LIVE is live, the new build goes to $IDLE"

rollback() {
  # set -E makes the ERR trap fire inside $(...) subshells too. Only the main shell may roll back: a subshell
  # just fails, and the main shell (which sees that failure) rolls back exactly once.
  if [ "$BASHPID" != "$MAIN_PID" ]; then exit 1; fi
  [ "$ROLLING_BACK" = 1 ] && exit 1
  ROLLING_BACK=1
  trap - ERR
  trap '' INT TERM                         # a second Ctrl-C must not interrupt putting production back
  log "ROLLBACK: $1"
  route_all "$LIVE" || route_all "$LIVE" || true
  sleep 2                                  # the router re-reads routes every second
  $STACK slot stop "$IDLE" >/dev/null 2>&1 || true
  log "all traffic back on $LIVE; $IDLE stopped; $REF NOT deployed"
  exit 1
}

# 0. the live slot must be up: with it down there is nothing to roll back to
if ! wait_healthy "$LIVE" 10; then
  if [ "$FORCE" = 1 ]; then
    log "WARNING: live slot $LIVE is not healthy; FORCE=1 so deploying anyway (no safe rollback target)"
  else
    log "ABORT: live slot $LIVE is not answering /healthz, so a failed canary would have nowhere to go back to."
    log "Restore $LIVE first, or rerun with FORCE=1 if you accept deploying without a rollback target."
    exit 1
  fi
fi

# 2a. migrations must be expand-only. Lint the REF's files (not the working tree's) before anything runs.
lint_dir=$(mktemp -d)
if ! git archive "$SHA" migrations | tar -x -C "$lint_dir"; then
  rm -rf "$lint_dir"; log "ABORT: cannot read migrations/ at $REF"; exit 1
fi
if ! $PY pipeline/migration_lint.py "$lint_dir/migrations"; then
  rm -rf "$lint_dir"
  log "ABORT: $REF has migrations that are not expand-only; nothing was migrated or deployed"
  exit 1
fi
rm -rf "$lint_dir"

trap 'rollback "unexpected error on line $LINENO"' ERR
trap 'rollback "deploy cancelled (SIGINT)"' INT
trap 'rollback "deploy cancelled (SIGTERM)"' TERM

# make the live routing explicit, so the canary only ever moves what we tell it to
route_all "$LIVE"

# fallback baseline: per tenant, the share of scores the LIVE slot served from the fallback path recently.
# A kill switch (Carbon Bank ai_matching off) or a provider outage shows up here too, so the gate only
# rejects a build that falls back where the live one does not.
BASELINE=""
for t in $TENANTS; do
  BASELINE+="$t=$($STACK stats --slot "$LIVE" --tenant "$t" --window 120 --json | $PY -c 'import json,sys; print(json.load(sys.stdin)["fallback_pct"])') "
done
log "fallback baseline on $LIVE: ${BASELINE:-none}"

# 2b. migrate, then N-1: the live version must keep serving on the new schema
$STACK migrate --ref "$REF"
if ! $PY lab/compat.py --url "http://localhost:$(slot_port "$LIVE")" && ! $PY lab/compat.py --url "http://localhost:$(slot_port "$LIVE")"; then
  trap - ERR INT TERM
  log "N-1 FAILED: the live version ($LIVE) cannot serve both tenants on $REF's schema. Page the on-call; do not deploy."
  exit 1
fi

# 3. build into the idle slot, deep health
$STACK slot start "$IDLE" --ref "$REF"
wait_healthy "$IDLE" 90 || rollback "$IDLE never became healthy"
for _ in 1 2 3 4 5 6 7 8 9 10; do deep_healthy "$IDLE" && break; sleep 1; done
deep_healthy "$IDLE" || rollback "$IDLE health checks report a failing dependency"

# smoke <rounds>: both tenants straight at the idle slot; HTTP 200 and fallback share vs the live slot
smoke() {
  $PY pipeline/smoke.py --url "http://localhost:$(slot_port "$IDLE")" \
    --baseline-url "http://localhost:$(slot_port "$LIVE")" --rounds "$1"
}

# 4. synthetic smoke: no real user exposed
smoke "$SMOKE_ROUNDS" || rollback "smoke failed on $IDLE"
log "smoke passed on $IDLE ($SMOKE_ROUNDS rounds)"

# gate: judge everything $IDLE has served since exposure began. Prints the request count; returns 1 with a
# reason on stderr on regression.
gate() {
  local window=$(( SECONDS - EXPOSED_AT + 2 )) per_tenant="" t
  for t in $TENANTS; do
    per_tenant+="$t=$($STACK stats --slot "$IDLE" --tenant "$t" --window "$window" --json | $PY -c 'import json,sys; s=json.load(sys.stdin); print(s["requests"], s["fallback_pct"], sep=":")') "
  done
  slot_stats "$IDLE" "$window" | $PY -c "
import json, sys
s = json.load(sys.stdin)
lim = dict(failed=$MAX_FAILED, client_errors=$MAX_CLIENT_ERRORS, leaks=$MAX_LEAKS, auto_rejected=$MAX_AUTO_REJECTED)
bad = [f'{k}={s[k]} > {v}' for k, v in lim.items() if s[k] > v]
if s['requests'] and s['success_pct'] < $MIN_SUCCESS_PCT:
    bad.append(f\"success_pct={s['success_pct']} < $MIN_SUCCESS_PCT\")
if s['requests'] >= 5 and s['p99_ms'] > $MAX_P99_MS:
    bad.append(f\"p99_ms={s['p99_ms']} > $MAX_P99_MS\")
base = dict(kv.split('=') for kv in '$BASELINE'.split())
for kv in '$per_tenant'.split():
    t, v = kv.split('=')
    n, fb = v.split(':')
    limit = max(float(base.get(t, 0)) + $FALLBACK_MARGIN, $FALLBACK_FLOOR)
    if int(n) >= $FALLBACK_MIN_REQUESTS and float(fb) > limit:
        bad.append(f'{t} fallback_pct={fb} > {limit} (live baseline {base.get(t, 0)})')
print(s['requests'])
if bad:
    print('; '.join(bad), file=sys.stderr)
    sys.exit(1)"
}

# stage <min_new_requests> <min_s> <max_s>: hold the current routes, polling the gate every 2 s.
# Passes once it has seen min_s seconds and enough requests; fails fast on the first regression.
# At max_s without enough real requests it never passes on zero evidence: it drives SYNTH_ROUNDS synthetic
# rounds at the idle slot, which must pass, then re-checks the gate.
stage() {
  local need=$1 min_s=$2 max_s=$3 start=$SECONDS base n
  base=$(gate) || rollback "gate failed on $IDLE"
  while :; do
    sleep 2
    n=$(gate) || rollback "gate failed on $IDLE"
    if [ $((SECONDS - start)) -ge "$min_s" ] && [ $((n - base)) -ge "$need" ]; then
      log "  stage passed: $((n - base)) requests on $IDLE in $((SECONDS - start))s"
      return 0
    fi
    if [ $((SECONDS - start)) -ge "$max_s" ]; then
      log "  only $((n - base)) of $need user requests on $IDLE after ${max_s}s: driving $SYNTH_ROUNDS synthetic rounds"
      smoke "$SYNTH_ROUNDS" || rollback "synthetic traffic failed on $IDLE (low-traffic stage)"
      n=$(gate) || rollback "gate failed on $IDLE"
      log "  stage passed on synthetic evidence ($((n - base)) user requests)"
      return 0
    fi
  done
}

# 5. canary, tenant by tenant: Silico (no regulator, pods) first, Carbon Bank (SBV, CISO veto) second
EXPOSED=1; EXPOSED_AT=$SECONDS
log "canary 1: ten_silico_vn 25% on $IDLE"
route_tenant ten_silico_vn "$IDLE" 25
stage 3 10 45

log "canary 2: ten_silico_vn 100%, ten_carbon_bank 25% on $IDLE"
route_tenant ten_silico_vn "$IDLE" 100
route_tenant ten_carbon_bank "$IDLE" 25
stage 6 10 40

# 7. promote and watch with the old slot still warm for an instant rollback
log "promote: all traffic on $IDLE"
route_all "$IDLE"
stage 10 15 40

trap - ERR INT TERM
$STACK slot stop "$LIVE"
log "deployed $REF to $IDLE; $LIVE retired"
