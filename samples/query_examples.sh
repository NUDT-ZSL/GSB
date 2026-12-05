#!/usr/bin/env bash
# 按包裹条码查询最新可见扫描状态的命令行调用示例。
# 用法：先在仓库根目录执行 `python3 run.py run` 生成 var/kernel.sqlite3 与 output/ 账目，
# 然后运行本脚本；也可以逐条复制下面的命令。
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"
DB="${DB:-var/kernel.sqlite3}"

echo "== 示例1：PKG-1001 最新可见版本 v3（依据 M006 @分区0位点6，由 B004 确认事件支撑；B005 重投同版本被抑制） =="
"$PY" run.py query --db "$DB" --barcode PKG-1001
echo "退出码=$?"

echo
echo "== 示例2：PKG-4001 可见 v1（M209 @2:9）且带 v2 待补发条目（M210 @2:10，确认丢失） =="
"$PY" run.py query --db "$DB" --barcode PKG-4001 --json
echo "退出码=$?"

echo
echo "== 示例3：PKG-3002 版本被重平衡重投，旧 v1 被 v2 覆盖且重投计为重复版本抑制 =="
"$PY" run.py query --db "$DB" --barcode PKG-3002
echo "退出码=$?"

echo
echo "== 示例4：PKG-2003 命中条码墓碑，无可见状态 -> E_NO_VISIBLE_STATE，退出码 2 =="
"$PY" run.py query --db "$DB" --barcode PKG-2003
echo "退出码=$?"

echo
echo "== 示例5：PKG-2004 无成功确认故无可见状态，但存在失败回执置撤销的补发计划（JSON 中可见） =="
"$PY" run.py query --db "$DB" --barcode PKG-2004 --json
echo "退出码=$?"

echo
echo "== 示例6：直接查看全部账目与核验报告 =="
ls -1 output/
echo "--- verification_report.json ---"
"$PY" -c "import json;print(json.dumps(json.load(open('output/verification_report.json',encoding='utf-8')),ensure_ascii=False,indent=2))"
