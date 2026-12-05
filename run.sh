#!/usr/bin/env bash
# 程序入口：在工作目录内运行地热隔行素材修复流程
# 用法：
#   ./run.sh all          # 生成固定种子素材 -> 首轮修复+快照 -> 标记修订+增量重算 -> 全量对照 -> 诊断视图 -> 核验
#   ./run.sh generate     # 仅生成/刷新固定种子隔行素材与清单
#   ./run.sh run           # 按当前 markers 运行全量修复并写首轮快照
#   ./run.sh revise        # 应用 marker_revision.json，局部增量重算并与全量重算对照
#   ./run.sh compare       # 局部重算 vs 全量重算逐帧比对与归因
#   ./run.sh diagnostic    # 导出合并诊断视图（CSV/HTML/接触图）
#   ./run.sh verify        # 按真值执行验收核验
#   ./run.sh determinism   # 两次计算逐元素一致性自检
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${PYTHON:-}" ]; then
  if [ -x .venv/bin/python ]; then
    PYTHON=.venv/bin/python
  else
    PYTHON=python3
  fi
fi

CMD="${1:-all}"
shift || true
exec "$PYTHON" run_pipeline.py "$CMD" "$@"
