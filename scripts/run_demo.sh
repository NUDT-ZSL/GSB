#!/usr/bin/env bash
# 一键：生成固定种子样本 → 运行全部批次 → 运行验收自检 → 查看批次记录。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 若存在虚拟环境则优先使用
if [ -x ".venv/bin/python" ]; then
  export PATH="$ROOT/.venv/bin:$PATH"
  PY=".venv/bin/python"
else
  PY="python3"
fi

export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

echo "== 1/4 生成全部合成样本（固定种子，重复运行逐字节一致） =="
"$PY" -m dairy_lab.cli generate-all --configs-dir configs/samples --data-root data/batches

echo "== 2/4 运行全部批次流水线 =="
"$PY" -m dairy_lab.cli run-all --data-root data/batches -v

echo "== 3/4 验收自检（真值核对 / 错误码 / 字节一致性 / SQLite / JS） =="
"$PY" -m dairy_lab.cli verify --workdir verify_work

echo "== 4/4 SQLite 批次回看 =="
"$PY" -m dairy_lab.cli list --db output/lab_analysis.db

echo "全部完成。诊断视图见 output/batches/<批次号>/diagnostic.html"
