#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

candidates=("${CXX:-}" /usr/bin/g++ /usr/bin/c++ g++ c++)
selected=""
for candidate in "${candidates[@]}"; do
  [[ -n "$candidate" ]] || continue
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" --version >/dev/null 2>&1; then
    selected="$candidate"
    break
  fi
done

if [[ -z "$selected" ]]; then
  echo "error: no working C++17 compiler found" >&2
  exit 1
fi

echo "Using C++ compiler: $selected ($("$selected" --version | head -1))"
make CXX="$selected" clean all
echo "Built: build/wasteassign"
build/wasteassign version
