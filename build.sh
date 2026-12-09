#!/usr/bin/env bash
# Build the gsb-ledger binary and library in release mode.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if ! command -v cargo >/dev/null 2>&1; then
  for candidate in \
    /home/liang/.feedback/runtime-home/*/.rustup/toolchains/stable-*/bin \
    /home/liang/.cargo/bin \
    /usr/local/cargo/bin \
    /root/.cargo/bin; do
    if [ -x "$candidate/cargo" ]; then
      export PATH="$candidate:$PATH"
      break
    fi
  done
fi

cargo --version
cargo build --release
echo "built: $ROOT/target/release/gsb-ledger"
