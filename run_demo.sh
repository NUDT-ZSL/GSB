#!/usr/bin/env bash
# 工作区入口：转调项目目录内的一键演示脚本。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${ROOT}/rowing-resume-kernel/run_demo.sh" "$@"
