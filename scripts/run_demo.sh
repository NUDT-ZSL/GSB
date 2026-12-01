#!/usr/bin/env bash
# 一键复现验收：环境检查 -> 生成数据 -> CLI 全量产物 -> 单元测试 -> 33 项验收 -> 真实服务冒烟。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON:-python3}"
echo "==> Python: $($PYTHON_BIN --version 2>&1) @ $(command -v "$PYTHON_BIN")"
if ! "$PYTHON_BIN" -c "import numpy" 2>/dev/null; then
  echo "==> 安装 NumPy ..."
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi
"$PYTHON_BIN" -c "import numpy; print('==> NumPy', numpy.__version__)"

echo "==> 1/5 重新生成人工构造样本集"
"$PYTHON_BIN" scripts/make_demo_data.py

echo "==> 2/5 CLI 执行体检并导出 output/ 全部产物"
"$PYTHON_BIN" -m claim_pipeline.cli run \
  --manifest data/samples_claims.json \
  --config data/sampling_config.json \
  --outdir output

echo "==> 3/5 运行单元测试"
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "==> 4/5 运行端到端验收脚本（含进程内 HTTP 与 CLI 复现）"
"$PYTHON_BIN" scripts/acceptance_check.py | tee output/acceptance_run.log

echo "==> 5/5 拉起真实服务子进程并完成 HTTP 冒烟（含重复提交字节一致）"
"$PYTHON_BIN" scripts/live_check.py

echo "==> 全部演示与验收步骤完成。产物见 output/，服务日志 output/live_server.log"
