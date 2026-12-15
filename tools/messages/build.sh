#!/bin/sh
# Run from the repo root with the pinned wasm-bindgen CLI on PATH.
set -eu
cd "$(dirname "$0")/../.."
test "$(wasm-bindgen --version)" = "wasm-bindgen 0.2.130"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$PWD/build/messages}"
export RUSTFLAGS="--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo --remap-path-prefix=$PWD=/siri"
cargo build --locked --release --manifest-path tools/messages/Cargo.toml --target wasm32-unknown-unknown
wasm-bindgen --target web --no-typescript --remove-name-section --out-dir docs/live \
  "$CARGO_TARGET_DIR/wasm32-unknown-unknown/release/siri_olm.wasm"
# Ship the same notices in the node, wheel and static export.
sed 's/^/\/\/ /;s/ *$//' tools/messages/NOTICE >> docs/live/siri_olm.js
