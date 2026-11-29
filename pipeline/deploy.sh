#!/usr/bin/env bash
# TalentFlow production deploy (inherited from the beta team).
# Usage: pipeline/deploy.sh <git-ref>
# "Two slots now, so it's zero downtime. Worked fine the last 3 Fridays." - ops handover note, 2025
. "$(dirname "$0")/lib.sh"

REF=${1:-main}
LIVE=$(live_slot)
IDLE=$(other_slot "$LIVE")
log "deploying $REF: $LIVE is live, the new build goes to $IDLE"

# schema first, so the new build finds its tables
$STACK migrate --ref "$REF"

$STACK slot start "$IDLE" --ref "$REF"
wait_healthy "$IDLE" 60
sleep 5   # warm-up

# never serve two versions at once: retire the old build, then point traffic at the new one
$STACK slot stop "$LIVE"
route_all "$IDLE"

log "deployed $REF to $IDLE"
