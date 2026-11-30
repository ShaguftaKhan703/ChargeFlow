#!/usr/bin/env bash
# Build a service image and load it into the Docker Desktop Kubernetes node.
#
#   scripts/load-image.sh reservation v1
#
# Docker Desktop's "kind" cluster mode does not see images in the local
# Docker image store, so manifests using imagePullPolicy: Never need the
# image imported into the node's containerd.
set -euo pipefail

SERVICE=${1:?usage: load-image.sh <station|reservation|queue> <tag>}
TAG=${2:?usage: load-image.sh <station|reservation|queue> <tag>}
NODE=${KIND_NODE:-desktop-control-plane}
IMAGE="chargeflow-${SERVICE}:${TAG}"
ROOT=$(cd "$(dirname "$0")/.." && pwd)

docker build -q -t "$IMAGE" "$ROOT/${SERVICE}-service" >/dev/null
docker save "$IMAGE" | docker exec -i "$NODE" ctr -n k8s.io images import - >/dev/null
echo "Loaded docker.io/library/$IMAGE into $NODE"
