#!/usr/bin/env bash
# 职业转型路径内核 · 一键验收脚本（离线、仅本地文件与 sqlite）。
# 用法：bash run_acceptance.sh
set -u

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

PY="${PYTHON:-python3}"
ART="artifacts"
mkdir -p "$ART" var

echo "== 0. 环境检查 =="
"$PY" --version
"$PY" -c "import numpy, sqlite3; print('numpy', numpy.__version__, '| sqlite', sqlite3.sqlite_version)"

FAIL=0

echo "== 1. 单元/验收测试（38 项，含人工构造样本核对） =="
if "$PY" -m unittest discover -s tests -v > "$ART/unittest.log" 2>&1; then
  tail -3 "$ART/unittest.log"
  echo "[PASS] unittest 全部通过"
else
  echo "[FAIL] unittest 存在失败，详见 $ART/unittest.log"
  tail -30 "$ART/unittest.log"
  FAIL=1
fi

echo "== 2. 导入固定样本快照到 sqlite（v1、v2 形成版本序列） =="
"$PY" -m careerpath import --samples samples/v1 --db var/skillpath.db --json \
  > "$ART/import_v1.json" || FAIL=1
"$PY" -m careerpath import --samples samples/v2 --db var/skillpath.db --json \
  > "$ART/import_v2.json" || FAIL=1
"$PY" -m careerpath inspect --what snapshots --db var/skillpath.db \
  > "$ART/snapshots.txt" || FAIL=1
cat "$ART/snapshots.txt"

echo "== 3. 生成 v1 分析报告与结构化结果 =="
"$PY" -m careerpath analyze \
  --samples samples/v1 \
  --student samples/student/student_demo.json \
  --job JOB_DA --threshold 0.6 \
  > "$ART/report_v1.txt" 2> "$ART/analyze_v1.err" || { echo "[FAIL] analyze v1"; FAIL=1; }
"$PY" -m careerpath analyze \
  --samples samples/v1 \
  --student samples/student/student_demo.json \
  --job JOB_DA --threshold 0.6 --format json \
  --out "$ART/analysis_v1.json" > /dev/null 2>> "$ART/analyze_v1.err" || FAIL=1
# 数据库快照回读一致性（SNAP-V1）
"$PY" -m careerpath analyze --db var/skillpath.db --snapshot-id SNAP-V1 \
  --student samples/student/student_demo.json --job JOB_DA --format json \
  --out "$ART/analysis_v1_db.json" > /dev/null || FAIL=1

echo "== 4. 生成 v1→v2 版本对比 =="
"$PY" -m careerpath compare \
  --old samples/v1 --new samples/v2 \
  --student samples/student/student_demo.json --job JOB_DA --threshold 0.6 \
  > "$ART/version_diff.txt" 2> "$ART/compare.err" || FAIL=1
"$PY" -m careerpath compare \
  --old samples/v1 --new samples/v2 \
  --student samples/student/student_demo.json --job JOB_DA --threshold 0.6 --format json \
  --out "$ART/version_diff.json" > /dev/null || FAIL=1

echo "== 5. 脚本化交互演示（路径/证据/置信度/阈值切换/版本对比） =="
"$PY" -m careerpath demo \
  --samples samples/v1 \
  --student samples/student/student_demo.json \
  --job JOB_DA --threshold 0.6 \
  --script samples/student/demo_session.txt \
  > "$ART/demo_transcript.txt" 2> "$ART/demo.err" || { echo "[FAIL] demo script"; FAIL=1; }

echo "== 6. 异常输入退出码与业务错误码 =="
check_code() {
  local name="$1" expected="$2"; shift 2
  local errfile="$ART/error_${name}.err"
  set +e
  "$PY" -m careerpath "$@" > "$ART/error_${name}.out" 2> "$errfile"
  local code=$?
  set -e
  local biz
  biz="$(grep -o 'E_[A-Z_]*' "$errfile" | head -1 || true)"
  if [ "$code" -eq "$expected" ]; then
    echo "[PASS] $name: exit=$code biz=$biz"
  else
    echo "[FAIL] $name: expected exit=$expected got=$code biz=$biz"
    FAIL=1
  fi
}
set -e
check_code unknown_job 2 analyze --job JOB_UNKNOWN
check_code unknown_skill 3 analyze --student samples/student/student_unknown_skill.json
check_code cycle_unbreakable 4 analyze --samples samples/bad_cycle \
  --student samples/student/student_bad_cycle.json --job JOB_BAD
check_code cycle_import 4 import --samples samples/bad_cycle --db var/bad_cycle.db

echo "== 7. 关键结论快照（供人工核对） =="
"$PY" - <<'PYEOF'
import json
from pathlib import Path
art = Path("artifacts")
a = json.loads((art / "analysis_v1.json").read_text(encoding="utf-8"))["analysis"]
print("v1 路径序列:", " -> ".join(a["path"]["sequence"]))
print("v1 阻塞缺口:", [b["skill_id"] for b in a["path"]["blocked_gaps"]])
print("v1 需复核:", [(i["skill_id"], round(i["confidence"]["confidence_score"], 4))
                     for i in a["path"]["items"] if i["confidence"]["needs_manual_review"]])
d = json.loads((art / "version_diff.json").read_text(encoding="utf-8"))["comparison"]
rd = d["recommendation_diff"]
print("v2 路径序列:", " -> ".join(rd["new_sequence"]))
print("新增:", [e["skill_id"] for e in rd["added_recommendations"]],
      "| 退出:", [e["skill_id"] for e in rd["removed_recommendations"]],
      "| 顺序变动:", [(o["skill_id"], o["old_position"], o["new_position"]) for o in rd["order_changes"]])
PYEOF

echo
if [ "$FAIL" -eq 0 ]; then
  echo "================ ACCEPTANCE PASS ================"
  echo "产物目录: $ART/ （report_v1.txt / analysis_v1.json / version_diff.txt|json / demo_transcript.txt）"
  exit 0
else
  echo "================ ACCEPTANCE FAIL ================"
  exit 1
fi
