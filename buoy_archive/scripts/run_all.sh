#!/usr/bin/env bash
# 一键完成：工具链准备 -> 构建三个程序与自测 -> 固定种子生成全部归档/真值
# -> 正确性/切分/性能验收 -> 汇总报告。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJ_DIR"

SEED="${SEED:-20261209}"
ROOT="out/campaign"
REPORT="out/reports"

echo "=========================================================="
echo " 浮标遥测归档任务 · 端到端构建与验收"
echo " 项目目录: $PROJ_DIR  固定种子: $SEED"
echo "=========================================================="

echo "[1/5] 准备 g++ / make 工具链..."
bash scripts/prepare_toolchain.sh
# shellcheck disable=SC1091
source ./build_env.sh

echo "[2/5] 构建 buoy-gen / buoy-kernel / buoy-measure 并运行编解码自测..."
"$BA_MAKE" CXX="$BA_CXX" -j"$(nproc)" all test

mkdir -p "$REPORT"
{
  echo "# 工具链与运行环境（由 run_all.sh 生成）"
  echo
  echo "- 时间(UTC): $(date -u '+%Y-%m-%d %H:%M:%S')"
  echo "- 内核: $(uname -srm)"
  echo "- g++: $("$BA_CXX" --version | head -1)"
  echo "- make: $("$BA_MAKE" --version | head -1)"
  echo "- CPU 核数: $(nproc)"
  echo "- 内存:"
  free -h | sed 's/^/    /'
  echo "- 磁盘(项目所在分区):"
  df -h . | tail -1 | sed 's/^/    /'
} > "$REPORT/env.txt"

echo "[3/5] 固定种子生成归档卷与真值（4 个畸形方案 + 2 规模 x 3 档性能矩阵）..."
./build/buoy-gen campaign --root "$ROOT" --seed "$SEED"

echo "[4/5] 运行对照测量与全部门槛验收（verify + split + bench）..."
set +e
./build/buoy-measure all --root "$ROOT" --kernel "$PROJ_DIR/build/buoy-kernel" \
    --report "$REPORT" --env "$REPORT/env.txt" 2>&1 | tee "$REPORT/measure_console.log"
MEASURE_RC="${PIPESTATUS[0]}"
set -e

echo "[5/5] 汇总产物..."
echo
echo "=========================================================="
echo " 验收报告: $PROJ_DIR/$REPORT/VERIFICATION_REPORT.md"
echo " 正确性:   $PROJ_DIR/$REPORT/gate_report.md"
echo " 切分一致: $PROJ_DIR/$REPORT/split_report.md"
echo " 性能对照: $PROJ_DIR/$REPORT/perf_report.md"
echo " 持久账目: $PROJ_DIR/$ROOT/accounts/<scheme>/"
echo "=========================================================="

if [ "$MEASURE_RC" -ne 0 ]; then
  echo "!! 存在未通过门槛，详见上述报告与 $REPORT/measure_console.log" >&2
  exit "$MEASURE_RC"
fi
echo "ALL GATES PASS"
