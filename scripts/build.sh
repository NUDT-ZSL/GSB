#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX_BIN="${CXX:-}"
if [[ -z "$CXX_BIN" ]]; then
  if /usr/bin/g++ -std=c++20 -x c++ - -o /tmp/dfk-cxx-probe <<'EOF' >/dev/null 2>&1
int main() { return 0; }
EOF
  then
    CXX_BIN=/usr/bin/g++
  elif command -v g++ >/dev/null 2>&1 && g++ -std=c++20 -x c++ - -o /tmp/dfk-cxx-probe <<'EOF' >/dev/null 2>&1
int main() { return 0; }
EOF
  then
    CXX_BIN=g++
  elif command -v clang++ >/dev/null 2>&1 && clang++ -std=c++20 -x c++ - -o /tmp/dfk-cxx-probe <<'EOF' >/dev/null 2>&1
int main() { return 0; }
EOF
  then
    CXX_BIN=clang++
  else
    echo "No working C++20 compiler found" >&2
    exit 127
  fi
fi

echo "Using CXX=$CXX_BIN"
"$CXX_BIN" -std=c++20 -O3 -DNDEBUG -Wall -Wextra -Wpedantic -Iinclude \
  src/main.cpp src/io.cpp src/distance_kernel.cpp src/stream_probe.cpp \
  -o build/dfkctl

"$CXX_BIN" -std=c++20 -O2 -Wall -Wextra -Wpedantic -Iinclude \
  tests/test_kernel.cpp src/distance_kernel.cpp \
  -o build/test_kernel

echo "Built build/dfkctl and build/test_kernel"
