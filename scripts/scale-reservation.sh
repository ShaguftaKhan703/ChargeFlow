#!/usr/bin/env bash
# Scaling step: change the number of Reservation Service instances and wait
# until the new ones are ready to take traffic.
#
#   scripts/scale-reservation.sh 3
#
# Watch scripts/dashboard.py while load runs: the new pods should start
# counting requests. Clients that keep one connection open for the whole
# run stay on their old pod, so the load generator must open new
# connections for traffic to move. The event is appended to results/events.log.
set -euo pipefail

REPLICAS=${1:?usage: scale-reservation.sh <replicas>}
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

before=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.spec.replicas}')
log "scale-start $DEPLOY from=$before to=$REPLICAS"
start=$(date +%s)
kubectl -n "$NS" scale deploy "$DEPLOY" --replicas="$REPLICAS" >/dev/null
kubectl -n "$NS" rollout status deploy "$DEPLOY" --timeout=120s >/dev/null
log "scale-done $DEPLOY replicas=$REPLICAS seconds=$(($(date +%s) - start))"
kubectl -n "$NS" get pods -l app="$DEPLOY" -o wide
