#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

compiler_candidates=("${CC:-}" /usr/bin/gcc /usr/bin/clang gcc clang cc)
selected=""
for candidate in "${compiler_candidates[@]}"; do
  [[ -n "$candidate" ]] || continue
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" --version >/dev/null 2>&1; then
    selected="$candidate"
    break
  fi
done

if [[ -z "$selected" ]]; then
  echo "No working C compiler found (gcc or clang required)." >&2
  exit 1
fi

echo "Using C compiler: $selected"
make CC="$selected" clean all
