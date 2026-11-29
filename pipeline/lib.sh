# pipeline/lib.sh: helpers the beta team wrote around ./lab/stack. Source it from deploy.sh:
#   . "$(dirname "$0")/lib.sh"
# The plumbing here works. Whether deploy.sh makes good decisions with it is another matter.

STACK=${STACK:-./lab/stack}
PY=${PY:-python3}

log() { echo ">> $(date +%H:%M:%S) $*"; }

# live_slot: the slot with the larger default route weight
live_slot() {
  $STACK route show | $PY -c 'import json,sys; d=json.load(sys.stdin)["default"]; print(max(("blue","green"), key=lambda c: d.get(c, 0)))'
}

# other_slot <slot>: the other one
other_slot() { if [ "$1" = blue ]; then echo green; else echo blue; fi; }

# wait_healthy <slot> [timeout_s]: poll the slot's /healthz until it answers 2xx. Returns 1 on timeout.
# It only knows what /healthz tells it.
wait_healthy() {
  local deadline=$((SECONDS + ${2:-60}))
  until $STACK slot health "$1" >/dev/null 2>&1; do
    [ "$SECONDS" -ge "$deadline" ] && { log "$1 not healthy after ${2:-60}s"; return 1; }
    sleep 1
  done
}

# slot_stat <slot> <field> [window_s]: one number from ./lab/stack stats for traffic served by that slot.
# Fields: requests success_pct failed client_errors p95_ms p99_ms cost_per_eval spend_usd leaks fallback_pct auto_rejected
slot_stat() {
  $STACK stats --slot "$1" --window "${3:-30}" --json | $PY -c "import json,sys; print(json.load(sys.stdin)['$2'])"
}

# route_tenant <default|tenant_id> <slot> <percent>: send that share of the tenant's traffic to <slot>, the rest to the other
route_tenant() {
  $STACK route set "$1" "$2=$3" "$(other_slot "$2")=$((100 - $3))" >/dev/null
}

# route_all <slot>: send every tenant, including ones with their own route, to <slot>
route_all() {
  local scope
  for scope in default $($STACK route show | $PY -c 'import json,sys; print(" ".join(json.load(sys.stdin).get("tenants", {})))'); do
    route_tenant "$scope" "$1" 100
  done
}
