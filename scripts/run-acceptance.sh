#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export TMPDIR="$ROOT/.tmp"
mkdir -p "$TMPDIR"

if [ ! -d node_modules ]; then
  echo "==> 安装依赖（node_modules 不存在）"
  npm install --no-audit --no-fund
fi

echo "==> [1/6] TypeScript 类型检查"
npm run typecheck

echo "==> [2/6] 核心单元测试"
npm test

echo "==> [3/6] 编译 TypeScript（dist/）"
npm run build

echo "==> [4/6] 生成确定性声明批次与独立归一参照"
npm run generate

echo "==> [5/6] 构建本地静态预览台（同源样式表发布）"
npm run build-view

echo "==> [6/6] 总验收：参照零差异 / 准入 / 追溯 / 性能 / 三倍规模 / Chromium 对账与绘制时延"
PERF_SAMPLES="${PERF_SAMPLES:-11}" PERF_PIN_CPU="${PERF_PIN_CPU:-20}" node dist/cli/acceptance.js

echo "ACCEPTANCE SCRIPT COMPLETED"
