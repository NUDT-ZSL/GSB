#!/usr/bin/env bash
# 一键自检：环境 -> 生成 -> 全量分析 -> 修订重算 -> 验收 -> 双跑确定性 -> HTTP 冒烟。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "== 使用解释器: $($PYTHON_BIN -c 'import sys;print(sys.executable)') =="
"$PYTHON_BIN" -c "import numpy, flask; print('numpy', numpy.__version__, 'flask', flask.__version__)"

echo "== 单元测试 =="
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "== 一键流水线（生成/分析/修订/验收/确定性） =="
"$PYTHON_BIN" -m dance_workbench.cli all

echo "== Flask HTTP 冒烟 =="
"$PYTHON_BIN" -m dance_workbench.cli serve --host 127.0.0.1 --port 8765 >/tmp/dance_flask.log 2>&1 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8765/api/health >/tmp/dance_health.json; then break; fi
  sleep 1
done
echo "--- /api/health ---"
cat /tmp/dance_health.json; echo
curl -sf http://127.0.0.1:8765/api/diagnosis -o /tmp/dance_diag.json
"$PYTHON_BIN" - <<'PY'
import json
d = json.load(open('/tmp/dance_diag.json'))
print('diagnosis events:', len(d['timeline_events']), '| switches:', len(d['switch_list']),
      '| conflicts:', len(d['conflict_list']), '| localization:', len(d['conflict_localization']))
a = json.load(open('output/acceptance_report.json'))
print('acceptance:', a['passed_count'], '/', a['check_count'], 'all_passed =', a['all_passed'])
assert a['all_passed'], '验收未全部通过'
PY

echo "== 全部自检通过 =="
