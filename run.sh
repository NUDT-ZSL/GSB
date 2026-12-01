#!/usr/bin/env bash
# 一键运行发酵批次主动选样组件（默认工作目录 ferment_workspace）。
set -euo pipefail

WORKDIR="${1:-ferment_workspace}"
RUN_NAME="${2:-default}"

python3 -m ferment_sampler run --workdir "$WORKDIR" --run-name "$RUN_NAME"
