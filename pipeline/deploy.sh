#!/usr/bin/env bash
# TalentFlow production deploy: progressive, tenant-by-tenant canary with automatic rollback.
# Usage: pipeline/deploy.sh <git-ref>
#
#   1. know the live slot; never touch it until the new build has proven itself
#   2. migrate (expand-only), then prove the LIVE version still serves both tenants on the new schema (N-1)
#   3. build the ref into the idle slot, wait for a deep health check
#   4. synthetic smoke against the idle slot directly (no user sees it yet)
#   5. canary: Silico 25% -> Silico 100% + Carbon Bank 25% -> everyone 100%, each step gated on
#      ./lab/stack stats --slot <idle> (failed, client errors, P99, leaks, auto-rejects)
#   6. any failed gate or error -> all traffic back to the live slot, stop the idle one, exit 1
#   7. promote, watch, then retire the old slot
# See docs/DEPLOY.md for why this order suits Carbon Bank and Silico.
set -euo pipefail
set -E  # ERR trap also fires inside functions
cd "$(dirname "$0")/.."
. pipeline/lib.sh

REF=${1:-main}
MAX_FAILED=${MAX_FAILED:-0}
MAX_CLIENT_ERRORS=${MAX_CLIENT_ERRORS:-0}
MAX_P99_MS=${MAX_P99_MS:-1200}
MAX_LEAKS=${MAX_LEAKS:-0}
MAX_AUTO_REJECTED=${MAX_AUTO_REJECTED:-0}
SMOKE_ROUNDS=${SMOKE_ROUNDS:-3}

LIVE=$(live_slot)
IDLE=$(other_slot "$LIVE")
EXPOSED=0      # 1 once any user traffic can reach IDLE
EXPOSED_AT=$SECONDS
log "deploying $REF: $LIVE is live, the new build goes to $IDLE"

rollback() {
  local why=$1
  trap - ERR
  log "ROLLBACK: $why"
  route_all "$LIVE" || true
  sleep 2                                  # the router re-reads routes every second
  $STACK slot stop "$IDLE" >/dev/null 2>&1 || true
  log "all traffic back on $LIVE; $IDLE stopped; $REF NOT deployed"
  exit 1
}
trap 'rollback "unexpected error on line $LINENO"' ERR

# 0. make the live routing explicit, so the canary only ever moves what we tell it to
route_all "$LIVE"
[ -n "$($STACK slot health "$LIVE" 2>/dev/null)" ] || log "warning: live slot $LIVE is not answering /healthz"

# 2. migrations must be expand-only: the live version keeps serving on the new schema while both run
$STACK migrate --ref "$REF"
if ! $PY lab/compat.py --url "http://localhost:$(slot_port "$LIVE")" && ! $PY lab/compat.py --url "http://localhost:$(slot_port "$LIVE")"; then
  trap - ERR
  log "N-1 FAILED: the live version ($LIVE) cannot serve both tenants on $REF's schema. Page the on-call; do not deploy."
  exit 1
fi

# 3. build into the idle slot, deep health
$STACK slot start "$IDLE" --ref "$REF"
wait_healthy "$IDLE" 90 || rollback "$IDLE never became healthy"
for _ in 1 2 3 4 5 6 7 8 9 10; do deep_healthy "$IDLE" && break; sleep 1; done
deep_healthy "$IDLE" || rollback "$IDLE health checks report a failing dependency"

# 4. synthetic smoke straight at the idle slot: both tenants, no real user exposed
for i in $(seq 1 "$SMOKE_ROUNDS"); do
  $PY lab/compat.py --url "http://localhost:$(slot_port "$IDLE")" || rollback "smoke round $i failed on $IDLE"
done
log "smoke passed on $IDLE ($SMOKE_ROUNDS rounds)"

# gate: judge everything $IDLE has served since exposure began. Returns 1 with a reason on regression.
gate() {
  local window=$(( SECONDS - EXPOSED_AT + 2 ))
  slot_stats "$IDLE" "$window" | $PY -c "
import json, sys
s = json.load(sys.stdin)
lim = dict(failed=$MAX_FAILED, client_errors=$MAX_CLIENT_ERRORS, leaks=$MAX_LEAKS, auto_rejected=$MAX_AUTO_REJECTED)
bad = [f'{k}={s[k]} > {v}' for k, v in lim.items() if s[k] > v]
if s['requests'] >= 5 and s['p99_ms'] > $MAX_P99_MS:
    bad.append(f\"p99_ms={s['p99_ms']} > $MAX_P99_MS\")
print(s['requests'])
if bad:
    print('; '.join(bad), file=sys.stderr)
    sys.exit(1)"
}

# stage <min_new_requests> <min_s> <max_s>: hold the current routes, polling the gate every 2 s.
# Passes once it has seen min_s seconds and enough requests; fails fast on the first regression.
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
    [ $((SECONDS - start)) -ge "$max_s" ] && { log "  stage passed on time with $((n - base)) requests (low traffic)"; return 0; }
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

trap - ERR
$STACK slot stop "$LIVE"
log "deployed $REF to $IDLE; $LIVE retired"
