#!/usr/bin/env bash
# Configure and build the GSB gauge comparability adjudication component.
# Works around PATH shims that point at removed relay toolchains by probing
# candidate C++ compilers with a real compile test.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

CANDIDATES=()
if [ -n "${GSB_CXX_COMPILER:-}" ]; then
  CANDIDATES+=("$GSB_CXX_COMPILER")
fi
CANDIDATES+=("/usr/bin/g++" "/usr/local/bin/g++" "g++" "c++")

CXX=""
for candidate in "${CANDIDATES[@]}"; do
  [ -n "$candidate" ] || continue
  if command -v "$candidate" >/dev/null 2>&1; then
    if printf 'int main(){return 0;}\n' | "$candidate" -std=c++17 -x c++ -o /dev/null - \
        >/dev/null 2>&1; then
      CXX="$candidate"
      break
    fi
  fi
done

if [ -z "$CXX" ]; then
  echo "build.sh: no working C++17 compiler found (tried: ${CANDIDATES[*]})" >&2
  exit 1
fi

CMAKE_BIN="${CMAKE:-cmake}"
echo "build.sh: using compiler $CXX"
"$CMAKE_BIN" -S "$ROOT" -B "$ROOT/build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX"
"$CMAKE_BIN" --build "$ROOT/build" -j "$(nproc)"
echo "build.sh: build complete in $ROOT/build"
