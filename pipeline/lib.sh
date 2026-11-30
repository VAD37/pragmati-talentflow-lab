# pipeline/lib.sh: helpers around ./lab/stack. Source it from deploy.sh:
#   . "$(dirname "$0")/lib.sh"

# a python that can run ./lab/stack (needs httpx and psycopg). On Windows, "bash" may be WSL or Git Bash and
# "python3" may be a store stub, so also try the repo's venv and, in a git worktree, the main checkout's venv.
_py_ok() { command -v "$1" >/dev/null 2>&1 && "$1" -c 'import httpx, psycopg' >/dev/null 2>&1; }
if [ -z "${PY:-}" ] || ! _py_ok "$PY"; then
  _main=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || echo .git)")
  for c in python3 python .venv/bin/python .venv/Scripts/python.exe "$_main/.venv/bin/python" "$_main/.venv/Scripts/python.exe"; do
    if _py_ok "$c"; then PY=$c; break; fi
  done
fi
PY=${PY:-python3}
STACK=${STACK:-"$PY lab/stack"}
declare -A SLOT_PORT=([blue]=8001 [green]=8002)

log() { echo ">> $(date +%H:%M:%S) $*"; }

# live_slot: the slot with the larger default route weight
live_slot() {
  $STACK route show | $PY -c 'import json,sys; d=json.load(sys.stdin)["default"]; print(max(("blue","green"), key=lambda c: d.get(c, 0)))'
}

# other_slot <slot>: the other one
other_slot() { if [ "$1" = blue ]; then echo green; else echo blue; fi; }

# slot_port <slot>
slot_port() { echo "${SLOT_PORT[$1]}"; }

# wait_healthy <slot> [timeout_s]: poll the slot's /healthz until it answers 2xx. Returns 1 on timeout.
wait_healthy() {
  local deadline=$((SECONDS + ${2:-60}))
  until $STACK slot health "$1" >/dev/null 2>&1; do
    [ "$SECONDS" -ge "$deadline" ] && { log "$1 not healthy after ${2:-60}s"; return 1; }
    sleep 1
  done
}

# deep_healthy <slot>: /healthz answered, and every dependency it reports (checks: db, llm, ...) is ok.
# A /healthz without checks passes here; CI and make check demand the deep version.
deep_healthy() {
  $STACK slot health "$1" 2>/dev/null | $PY -c '
import json, sys
b = json.load(sys.stdin)
bad = [k for k, v in (b.get("checks") or {}).items() if (v.get("ok", v.get("status") in ("ok", "up")) if isinstance(v, dict) else v in (True, "ok", "up")) is not True]
sys.exit(1 if b.get("status") not in ("ok", "degraded") or bad else 0)'
}

# slot_stats <slot> <window_s>: the JSON ./lab/stack stats prints for traffic served by that slot
slot_stats() { $STACK stats --slot "$1" --window "$2" --json; }

# slot_stat <slot> <field> [window_s]: one number from ./lab/stack stats for traffic served by that slot.
# Fields: requests success_pct failed client_errors p95_ms p99_ms cost_per_eval spend_usd leaks fallback_pct auto_rejected
slot_stat() {
  slot_stats "$1" "${3:-30}" | $PY -c "import json,sys; print(json.load(sys.stdin)['$2'])"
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
