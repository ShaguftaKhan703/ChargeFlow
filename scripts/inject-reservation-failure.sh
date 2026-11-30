#!/usr/bin/env bash
# Failure injection: take down one Reservation Service instance under load,
# then report how long until every replica is ready again.
#
#   scripts/inject-reservation-failure.sh crash     # SIGKILL the container (default)
#   scripts/inject-reservation-failure.sh delete    # graceful pod delete (like docker stop)
#
# crash: the process dies with no shutdown, so connections in flight are
#   dropped and the pod stays in the Service until its readiness probe fails.
#   The kubelet restarts the container in the same pod (RESTARTS goes up).
# delete: Kubernetes removes the pod from the Service, runs preStop, and
#   uvicorn finishes in-flight requests; the Deployment creates a new pod.
#
# Run scripts/dashboard.py --csv ... and the load generator alongside; the
# timeline is appended to results/events.log to line up with the CSV.
set -euo pipefail

MODE=${1:-crash}
NS=chargeflow
DEPLOY=reservation-service
NODE=${KIND_NODE:-desktop-control-plane}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$ROOT/results"
EVENTS="$ROOT/results/events.log"

log() {
    local line
    line="$(date '+%Y-%m-%dT%H:%M:%S') $*"
    echo "$line"
    echo "$line" >>"$EVENTS"
}

wanted=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.spec.replicas}')
ready=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.status.readyReplicas}')
if [ "${ready:-0}" -lt 2 ]; then
    echo "Need at least 2 ready replicas to show failover (have ${ready:-0})." >&2
    exit 1
fi

pod=$(kubectl -n "$NS" get pods -l app="$DEPLOY" \
    -o jsonpath='{.items[0].metadata.name}')
log "failure-start mode=$MODE pod=$pod ready=$ready/$wanted"
start=$(date +%s)

case "$MODE" in
crash)
    container=$(docker exec "$NODE" crictl ps -q --name "$DEPLOY" --label "io.kubernetes.pod.name=$pod")
    docker exec "$NODE" crictl stop --timeout 0 "$container" >/dev/null
    ;;
delete)
    kubectl -n "$NS" delete pod "$pod" --wait=false >/dev/null
    ;;
*)
    echo "usage: $0 [crash|delete]" >&2
    exit 2
    ;;
esac
log "failure-injected mode=$MODE pod=$pod"

# Wait for the loss to register, then for full strength again.
sleep 2
until [ "$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.status.readyReplicas}')" = "$wanted" ]; do
    sleep 1
done
log "recovered ready=$wanted/$wanted seconds=$(($(date +%s) - start))"
kubectl -n "$NS" get pods -l app="$DEPLOY"
