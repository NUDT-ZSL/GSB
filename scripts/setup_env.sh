#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# The relay shell may put a broken local g++ wrapper first. Prefer the
# distribution compiler when it is available, while keeping the local CMake.
export PATH="/usr/bin:/bin:/usr/local/bin:$HOME/.local/bin:${PATH:-}"

CXX_BIN="${CXX:-}"
if [[ -z "$CXX_BIN" ]]; then
  if [[ -x /usr/bin/g++ ]] && /usr/bin/g++ --version >/dev/null 2>&1; then
    CXX_BIN="/usr/bin/g++"
  elif command -v g++ >/dev/null 2>&1 && g++ --version >/dev/null 2>&1; then
    CXX_BIN="$(command -v g++)"
  else
    echo "No working g++ found. Install g++, CMake, libc6-dev and pthread support." >&2
    if command -v apt-get >/dev/null 2>&1; then
      sudo apt-get update
      sudo apt-get install -y g++ cmake build-essential libc6-dev \
        libpthread-stubs0-dev python3
      CXX_BIN="$(command -v g++)"
    else
      exit 1
    fi
  fi
fi

mkdir -p reports
python3 scripts/collect_env.py --out reports/environment.json --cxx "$CXX_BIN"

cmake -S "$ROOT" -B "$ROOT/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX_BIN"
cmake --build "$ROOT/build" --parallel "$(nproc)"
ctest --test-dir "$ROOT/build" --output-on-failure

echo "Setup and build complete: $ROOT/build"
