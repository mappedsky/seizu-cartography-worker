#!/usr/bin/env bash
# Check a built image as Seizu will use it: the registry against the image's own
# cartography, then the protocol against a disposable Temporal server.
#
#   scripts/check-image.sh <image>
set -euo pipefail

image="${1:?usage: scripts/check-image.sh <image>}"
root="$(cd "$(dirname "$0")/.." && pwd)"
# Temporal CLI, whose dev server keeps everything in memory.
temporal="temporalio/temporal:1.7.2@sha256:a715f1978c4d7d9b36fe6ef6e8aa414428f018a35f8e0f2b0c40c3cff9a9e634"
name="seizu-cartography-check-$$"

cleanup() {
  docker rm --force "${name}-worker" "${name}-temporal" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "== runs as a non-root user"
test "$(docker run --rm --network none "$image" id -u)" = 10001

echo "== registry matches the image's cartography"
docker run --rm --network none "$image" python -m seizu_cartography_worker.contract_check

echo "== seizu-cartography/1"
docker network create "$name" >/dev/null
docker run --detach --name "${name}-temporal" --network "$name" --publish 127.0.0.1::7233 \
  "$temporal" server start-dev --headless --ip 0.0.0.0 >/dev/null
docker run --detach --name "${name}-worker" --network "$name" \
  --volume "${root}/conformance/cartography_stub.sh:/opt/cartography_stub.sh:ro" \
  --env CARTOGRAPHY_BIN=/opt/cartography_stub.sh \
  --env CARTOGRAPHY_NEO4J_URI=bolt://neo4j.invalid:7687 \
  --env TEMPORAL_ADDRESS="${name}-temporal:7233" \
  "$image" >/dev/null
for _ in $(seq 60); do
  if docker logs "${name}-worker" 2>&1 | grep -q "Cartography worker started"; then
    started=1
    break
  fi
  sleep 1
done
if [[ -z "${started:-}" ]]; then
  echo "the worker did not start" >&2
  docker logs "${name}-worker" >&2
  exit 1
fi
address="$(docker port "${name}-temporal" 7233/tcp | head -n 1)"
if ! uv run --project "$root" --frozen --no-sync python \
  "${root}/conformance/cartography_worker_conformance.py" --address "$address"; then
  docker logs "${name}-worker" >&2
  exit 1
fi
