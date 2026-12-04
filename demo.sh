#!/usr/bin/env bash
# 端到端演示：固定种子生成 -> 反复启动同一入口（注入点终止后重启重放恢复）
# -> 独立参考实现核对 -> 样本条码查询
set -euo pipefail

WORKDIR="${1:-$(pwd)/demo_workspace}"
SEED="${2:-42}"
PY="${PYTHON:-python3}"

echo "== 1. 清理并生成固定种子输入 =="
rm -rf "$WORKDIR"
"$PY" run.py --workdir "$WORKDIR" generate --seed "$SEED"

echo
echo "== 2. 反复启动同一入口，直到全部动作处理完成 =="
attempt=0
while true; do
  attempt=$((attempt + 1))
  echo "-- 第 ${attempt} 次启动 --"
  set +e
  "$PY" run.py --workdir "$WORKDIR" run
  code=$?
  set -e
  if [ "$code" -eq 0 ]; then
    echo "全部动作处理完成，退出码 0"
    break
  fi
  if [ "$code" -ne 143 ] && [ "$code" -ne 2 ]; then
    echo "意外退出码 $code" >&2
    exit "$code"
  fi
  echo "进程在注入点中断（退出码 ${code}），重新启动同一入口重放恢复……"
  if [ "$attempt" -gt 10 ]; then
    echo "重启次数超限" >&2
    exit 1
  fi
done

echo
echo "== 3. 以恢复模式再启动一次，验证幂等（无新增修复） =="
"$PY" run.py --workdir "$WORKDIR" recover

echo
echo "== 4. 独立参考实现逐动作核对 =="
"$PY" run.py --workdir "$WORKDIR" verify

echo
echo "== 5. 样本 S01 交接路径查询 =="
"$PY" run.py --workdir "$WORKDIR" query S01

echo
echo "演示完成，报告位于 $WORKDIR/reports，数据库位于 $WORKDIR/handoff.db"

