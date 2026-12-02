#!/usr/bin/env bash
# 工作区根目录便捷入口：运行解剖演示内核的全部校验。
set -euo pipefail
cd "$(dirname "$0")/anatomy_demo"
exec ./verify.sh
