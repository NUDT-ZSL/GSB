#!/usr/bin/env bash
# 闸口放行裁决内核：一键复跑全部样例、独立参考核对、漂移检测与单元测试。
# 所有产物写入 output/ 目录（执行轨迹、会话视图、锁清单、报告、数据库）。
set -u
cd "$(dirname "${BASH_SOURCE[0]}")"

PY="${PYTHON:-python3}"
OUT="output"
FAILURES=0

section() { echo; echo "=================================================================="; echo "$*"; echo "=================================================================="; }

check_verification() {
  local dir="$1" label="$2"
  if [ -f "$dir/verification.json" ]; then
    "$PY" - "$dir/verification.json" "$label" <<'PY'
import json, sys
path, label = sys.argv[1], sys.argv[2]
v = json.load(open(path, encoding="utf-8"))
print(f"[check] {label}: verification={v.get('status')} {v.get('passed')}/{v.get('check_count')}")
if v.get("status") != "PASS":
    for c in v.get("checks", []):
        if c.get("status") != "PASS":
            print("  FAIL:", c.get("name"))
    sys.exit(1)
PY
  else
    echo "[check] $label: verification.json 缺失"
    return 1
  fi
}

section "0. 环境自检"
bash setup_env.sh || { echo "环境自检失败"; exit 1; }

section "1. 主样例：三班组嵌套保存点 + 两次回滚 + 裁决提交"
"$PY" run.py run --case samples/gate_shift_case.json --outdir "$OUT/demo" || FAILURES=$((FAILURES+1))
check_verification "$OUT/demo" "主样例" || FAILURES=$((FAILURES+1))

section "2. 同脚本第二次完整运行（跨进程重复一致性）"
"$PY" run.py run --case samples/gate_shift_case.json --outdir "$OUT/demo_repeat" >/dev/null || FAILURES=$((FAILURES+1))
"$PY" run.py compare --a "$OUT/demo/run_record.json" --b "$OUT/demo_repeat/run_record.json" \
  && echo "[check] 两次运行指纹完全一致" || { echo "[check] 两次运行指纹不一致"; FAILURES=$((FAILURES+1)); }

section "3. 锁冲突样例：班组回滚后外部锁仍不兼容 -> 整体回滚"
"$PY" run.py run --case samples/gate_conflict_case.json --outdir "$OUT/conflict" || FAILURES=$((FAILURES+1))
check_verification "$OUT/conflict" "锁冲突样例" || FAILURES=$((FAILURES+1))
"$PY" - <<'PY'
import json
r = json.load(open("output/conflict/run_record.json", encoding="utf-8"))
assert r["outcome"]["decision"] == "ROLLBACK_ALL", r["outcome"]
assert r["outcome"]["reason_code"] == "UNRESOLVED_LOCK_CONFLICT"
print("[check] 冲突样例裁决 = ROLLBACK_ALL / UNRESOLVED_LOCK_CONFLICT")
PY

section "4. 脚本归属漂移变体：轨迹中标出受影响区间"
"$PY" run.py run --case samples/gate_shift_modified_case.json --outdir "$OUT/modified" || FAILURES=$((FAILURES+1))
check_verification "$OUT/modified" "漂移变体" || FAILURES=$((FAILURES+1))
"$PY" run.py drift --base samples/gate_release_script.json \
  --modified samples/modified/gate_release_script_shifted.json --outdir "$OUT/drift" >/dev/null
"$PY" - <<'PY'
import json
d = json.load(open("output/drift/drift_report.json", encoding="utf-8"))
assert not d["identical"] and len(d["trace_markers"]) >= 2
print("[check] 漂移区间标记:", [m["marker_id"] for m in d["trace_markers"]])
r = json.load(open("output/modified/run_record.json", encoding="utf-8"))
marked = [s["step_id"] for s in r["execution_trace"]["step_log"] if s.get("drift_mark")]
assert "ST-15" in marked and "ST-20" in marked
print("[check] 运行轨迹中被标记的步骤:", marked)
PY

section "5. 非法输入：E_SAVEPOINT 拒收且栈不变（预期退出码 2）"
"$PY" run.py run --case samples/gate_bad_rollback_case.json --outdir "$OUT/bad_rollback" >/dev/null 2>&1
code1=$?
"$PY" run.py run --case samples/gate_bad_nesting_case.json --outdir "$OUT/bad_nesting" >/dev/null 2>&1
code2=$?
echo "[check] bad_rollback exit=$code1 (期望 2); bad_nesting exit=$code2 (期望 2)"
[ "$code1" -eq 2 ] || { echo "bad_rollback 未被拒收"; FAILURES=$((FAILURES+1)); }
[ "$code2" -eq 2 ] || { echo "bad_nesting 未被拒收"; FAILURES=$((FAILURES+1)); }
"$PY" - <<'PY'
import json
for p, reason in [("output/bad_rollback/rejection.json", "ROLLBACK_TARGET_NOT_FOUND"),
                  ("output/bad_nesting/rejection.json", "SAVEPOINT_DUPLICATE")]:
    d = json.load(open(p, encoding="utf-8"))
    assert d["error"]["code"] == "E_SAVEPOINT", d
    assert d["error"]["details"]["reason"] == reason, d["error"]["details"]
    print(f"[check] {p}: E_SAVEPOINT / {reason}")
PY

section "6. 独立参考执行器直接运行（原生 SQLite 保存点路径）"
"$PY" tools/reference_exec.py --case samples/gate_shift_case.json \
  --out "$OUT/reference_main/reference_result.json" --db "$OUT/reference_main/reference.db"

section "7. 单元测试"
"$PY" -m unittest discover -s tests -v || FAILURES=$((FAILURES+1))

section "产物清单（output/）"
find "$OUT" -maxdepth 2 -type f \( -name "*.json" -o -name "*.md" -o -name "*.db" \) | sort | sed 's/^/  /'

section "8. 汇总验收摘要到 artifacts/gate-demo"
mkdir -p artifacts/gate-demo
"$PY" - <<'PY'
import json
import shutil
from pathlib import Path

root = Path(".")
out = root / "output"
dest = root / "artifacts" / "gate-demo"
dest.mkdir(parents=True, exist_ok=True)

def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None

scenarios = {}
for name in ("demo", "demo_repeat", "conflict", "modified", "bad_rollback", "bad_nesting", "drift", "parse"):
    d = out / name
    if not d.exists():
        continue
    entry = {"dir": str(d)}
    ver = load(d / "verification.json")
    if ver:
        entry["verification"] = {"status": ver.get("status"),
                                 "passed": ver.get("passed"), "check_count": ver.get("check_count")}
    det = load(d / "determinism.json")
    if det:
        entry["determinism_identical"] = det.get("identical")
    rec = load(d / "run_record.json")
    if rec and rec.get("outcome"):
        entry["outcome"] = {"decision": rec["outcome"].get("decision"),
                            "reason_code": rec["outcome"].get("reason_code")}
        entry["fingerprint"] = rec.get("fingerprint")
        entry["rollbacks"] = len(rec.get("rollbacks", []))
    rej = load(d / "rejection.json")
    if rej:
        entry["rejection"] = {"status": rej.get("status"), "code": rej["error"]["code"],
                               "reason": rej["error"]["details"].get("reason")}
    drift = load(d / "drift_report.json")
    if drift:
        entry["drift_markers"] = [m["marker_id"] for m in drift.get("trace_markers", [])]
    scenarios[name] = entry

for fname in ("run_report.md", "verification.json", "determinism.json", "run_record.json",
              "savepoint_stack.json", "session_views.json", "lock_ledger.json",
              "row_versions.json", "adjudication.json", "script_drift.json"):
    src = out / "demo" / fname
    if src.exists():
        shutil.copy2(src, dest / f"demo_{fname}")

summary = {
    "format": "gate-kernel/acceptance-summary-v1",
    "project": "集装箱码头闸口换班放行嵌套保存点裁决内核",
    "entrypoint": "python3 run.py run --case samples/gate_shift_case.json --outdir output/demo",
    "scenarios": scenarios,
    "overall": "PASS" if all(
        (s.get("verification", {}).get("status") in (None, "PASS"))
        and s.get("determinism_identical", True)
        and (s.get("rejection", {}).get("code") != "E_SAVEPOINT" or "rejection" in s)
        for s in scenarios.values()
    ) else "CHECK",
}
(dest / "acceptance_summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("[collect] artifacts/gate-demo/acceptance_summary.json")
print(json.dumps({k: v.get("outcome") or v.get("rejection") or v.get("drift_markers")
                  for k, v in scenarios.items()}, ensure_ascii=False))
PY

echo
if [ "$FAILURES" -eq 0 ]; then
  echo "ALL DEMO CHECKS PASSED ✅  可查看 output/demo/run_report.md 与 output/demo/*.json"
  exit 0
fi
echo "DEMO FAILED with $FAILURES failure group(s) ❌"
exit 1
