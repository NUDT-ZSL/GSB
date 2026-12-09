#!/usr/bin/env bash
# 构建 glacier-reduce C11 内核。优先使用环境 CC，其次系统 /usr/bin/gcc，
# 以避开用户 PATH 中可能失效的 gcc 包装脚本。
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
  echo "error: no working C compiler found (gcc or clang required)" >&2
  exit 1
fi

echo "Using C compiler: $selected ($("$selected" --version | head -1))"
make CC="$selected" clean all
echo "Built: build/glacier"
"$PWD/build/glacier" version
