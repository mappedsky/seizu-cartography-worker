#!/usr/bin/env bash
# Refresh conformance/ from a commit of the plugin repository, which owns the
# protocol: its JSON Schema, its checker and the stub the checker expects.
#
#   scripts/sync-conformance.sh <40-character plugin commit SHA>
#
# PLUGIN_SRC=<path to a checkout> reads that commit from a local clone.
set -euo pipefail

ref="${1:?usage: scripts/sync-conformance.sh <plugin commit SHA>}"
if [[ ! "$ref" =~ ^[0-9a-f]{40}$ ]]; then
  echo "pass a full commit SHA, not a branch or tag: the vendored copy must be reproducible" >&2
  exit 1
fi

repository="https://github.com/mappedsky/seizu-cartography-worker-plugin"
dir="$(cd "$(dirname "$0")/.." && pwd)/conformance"
files=(cartography-worker-protocol-v1.json cartography_stub.sh cartography_worker_conformance.py)
staged="$(mktemp -d)"
trap 'rm -rf "$staged"' EXIT

for file in "${files[@]}"; do
  if [[ -n "${PLUGIN_SRC:-}" ]]; then
    git -C "$PLUGIN_SRC" show "${ref}:protocol/${file}" >"${staged}/${file}"
  else
    curl -fsSL --proto '=https' \
      "https://raw.githubusercontent.com/mappedsky/seizu-cartography-worker-plugin/${ref}/protocol/${file}" \
      -o "${staged}/${file}"
  fi
done
mkdir -p "$dir"
for file in "${files[@]}"; do
  install -m 0644 "${staged}/${file}" "${dir}/${file}"
done
chmod 0755 "${dir}/cartography_stub.sh" "${dir}/cartography_worker_conformance.py"

{
  echo "repository: ${repository}"
  echo "commit: ${ref}"
  printf '%s\n' "${files[@]/#/protocol/}"
} >"${dir}/SOURCE"

echo "conformance/ now matches ${repository}@${ref}; run 'make test check' before committing."
