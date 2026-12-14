#!/bin/zsh
# Double-click from Finder. Reuse this checkout, its optional MLX runtime and its adapters.
set -eu
cd "$(dirname "$0")/.."
if [[ ! -x .venv/bin/siri ]]; then
  echo "This checkout needs its SIRI environment. See docs/workspace/README.md."
  exit 1
fi
url="http://127.0.0.1:8421/"
workspace_ready() {
  curl --noproxy '*' --max-time 2 --fail --silent "${url}" | grep -q 'data-desktop="1"'
}
if workspace_ready; then
  open "$url"
  exit 0
fi
(
  for attempt in {1..40}; do
    sleep 0.5
    if workspace_ready; then
      open "$url"
      exit 0
    fi
  done
) &
echo "Keep this window open while using SIRI. Press Control-C to stop it."
exec .venv/bin/siri workspace
