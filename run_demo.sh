#!/usr/bin/env bash
# 一键运行：固定种子生成样本 -> 第一轮参数 -> 归因 -> 调参后局部重算 -> 全量对比 -> 验收。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi

"$PY" -c "import numpy, PIL" 2>/dev/null || {
  echo "[run] 缺少依赖，先执行 ./setup_env.sh" >&2
  exit 2
}

echo "==> [1/3] 内置自检（链路恒等、双边确定性、差异定位、快照版本拒绝）"
"$PY" -m cavity_bench selftest

echo "==> [2/3] 端到端演示（生成数据 / 两轮处理 / 增量等价 / 快照审计）"
"$PY" -m cavity_bench demo

echo "==> [3/3] 验收核对"
"$PY" -m cavity_bench verify
