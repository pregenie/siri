#!/usr/bin/env bash
# Export a committed build without local state or the independent relay entry point.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
dest=${1:?Choose a new staging directory outside of the checkout}
revision=$(git rev-parse HEAD)
mkdir -m 700 "$dest"
git archive --format=tar "$revision" -- \
    pyproject.toml uv.lock README.md CHARTER.md LICENSE src configs benchmarks \
    docs/app.html docs/index.html docs/site docs/live docs/sw.js deploy/public/Dockerfile \
    deploy/public/railway.toml | tar -xf - -C "$dest"
cp "$dest/deploy/public/Dockerfile" "$dest/Dockerfile"
cp "$dest/deploy/public/railway.toml" "$dest/railway.toml"
printf '%s\n' "$revision" > "$dest/REVISION"
