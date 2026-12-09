#!/usr/bin/env bash
# 仓库根入口：转调 buoy_archive/scripts/run_all.sh（工具链准备/构建/生成/验收）
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$ROOT/buoy_archive/scripts/run_all.sh" "$@"
