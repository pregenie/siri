#!/usr/bin/env bash
# Zero-setup installer & LAN phone-ready launcher for SIRI on a second macOS or Linux machine.
set -euo pipefail

NODE_ID="${SIRI_NODE_ID:-$(hostname -s 2>/dev/null || echo siri-node)}"
OWNER_ID="${SIRI_OWNER_ID:-${USER:-local-member}}"
PORT="${SIRI_PORT:-8420}"

echo "=== SIRI Zero-Setup Remote Machine Installer ==="
echo "Host node: ${NODE_ID} (owner: ${OWNER_ID}, port: ${PORT})"

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv package manager..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="${HOME}/.local/bin:${PATH}"
fi

echo "Syncing SIRI Python environment..."
uv sync --quiet

echo "Running state-machine zero-setup onboarding & conclusive 7-check verification..."
uv run siri node setup --owner-id "${OWNER_ID}" --node-id "${NODE_ID}"

echo "Generating native background daemon manifest..."
uv run siri node daemon-config --node-id "${NODE_ID}" --host 0.0.0.0 --port "${PORT}"

echo ""
echo "Ready! Start SIRI for phone access over Wi-Fi with:"
echo "  uv run siri start --lan --port ${PORT}"
