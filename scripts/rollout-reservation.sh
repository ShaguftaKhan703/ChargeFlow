#!/usr/bin/env bash
# Rolling update of the Reservation Service, and rollback.
#
#   scripts/rollout-reservation.sh v2      # build, load, and roll out tag v2
#   scripts/rollout-reservation.sh undo    # roll back to the previous version
#
# The Deployment adds one new pod at a time and removes an old one only after
# the new one is ready (maxSurge 1, maxUnavailable 0). Old pods leave the
# Service before they stop (preStop) and finish in-flight requests, so a
# rollout under load should not fail requests. Run the load generator and
# scripts/dashboard.py alongside; events go to results/events.log.
set -euo pipefail

TARGET=${1:?usage: rollout-reservation.sh <tag>|undo}
NS=chargeflow
DEPLOY=reservation-service
ROOT=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$ROOT/results"
EVENTS="$ROOT/results/events.log"

log() {
    local line
    line="$(date '+%Y-%m-%dT%H:%M:%S') $*"
    echo "$line"
    echo "$line" >>"$EVENTS"
}

current=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}')

if [ "$TARGET" = undo ]; then
    log "rollback-start from=$current"
    start=$(date +%s)
    kubectl -n "$NS" rollout undo deploy "$DEPLOY" >/dev/null
else
    "$ROOT/scripts/load-image.sh" reservation "$TARGET"
    log "rollout-start from=$current to=chargeflow-reservation:$TARGET"
    start=$(date +%s)
    kubectl -n "$NS" set image deploy "$DEPLOY" \
        "$DEPLOY=docker.io/library/chargeflow-reservation:$TARGET" >/dev/null
fi

kubectl -n "$NS" rollout status deploy "$DEPLOY" --timeout=180s >/dev/null
now=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}')
log "rollout-done image=$now seconds=$(($(date +%s) - start))"
