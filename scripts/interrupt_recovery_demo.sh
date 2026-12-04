#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"
INPUT="$ROOT/samples/generated"
WORK="$ROOT/runtime/interrupt-demo"
LOG="$ROOT/runtime/interrupt-demo.log"
CHECKPOINT="$WORK/checkpoints/checkpoint.json"

mkdir -p "$ROOT/runtime"
if [[ -e "$WORK" ]]; then
  echo "清理上一次中断演示工作区：$WORK"
  rm -rf "$WORK"
fi
mkdir -p "$WORK"

echo "启动带分片延迟的回填进程，用于人工/脚本注入 SIGINT：$WORK"
"$PYTHON_BIN" -m retail_backfill.cli run \
  --input "$INPUT" \
  --workdir "$WORK" \
  --restart \
  --shard-delay 0.08 \
  >"$LOG" 2>&1 &
PID=$!

LAST_SEQ=0
for _ in $(seq 1 300); do
  if [[ -f "$CHECKPOINT" ]]; then
    LAST_SEQ=$("$PYTHON_BIN" -c 'import json,sys; print(int(json.load(open(sys.argv[1])).get("last_committed_batch_seq", 0)))' "$CHECKPOINT" 2>/dev/null || echo 0)
    if [[ "$LAST_SEQ" -ge 1 ]]; then
      break
    fi
  fi
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "进程在注入信号前已退出，日志：$LOG" >&2
    cat "$LOG" >&2 || true
    wait "$PID" || true
    exit 1
  fi
  sleep 0.05
done

if [[ "$LAST_SEQ" -lt 1 ]]; then
  echo "未观察到完整提交批次，无法复现中断恢复" >&2
  kill -TERM "$PID" 2>/dev/null || true
  exit 1
fi

echo "已观察到最后完整批次序号 $LAST_SEQ，向 PID $PID 发送 SIGINT"
kill -INT "$PID"

set +e
wait "$PID"
INTERRUPT_RC=$?
set -e

echo "SIGINT 后退出码：$INTERRUPT_RC（预期 130）"
test "$INTERRUPT_RC" -eq 130
test -f "$WORK/reports/recovery_summary.json"
"$PYTHON_BIN" - <<'PY'
import json
from pathlib import Path
path = Path("runtime/interrupt-demo/reports/recovery_summary.json")
summary = json.loads(path.read_text(encoding="utf-8"))
assert summary["status"] == "INTERRUPTED_AT_SAFE_COMMIT_POINT"
assert summary["last_complete_batch_seq"] >= 1
print("recovery summary:", summary["last_complete_batch_seq"], summary["last_complete_batch_id"])
PY

echo "从最后完整提交点恢复运行"
"$PYTHON_BIN" -m retail_backfill.cli run --input "$INPUT" --workdir "$WORK"
"$PYTHON_BIN" -m retail_backfill.cli diagnose --workdir "$WORK" --validate

echo "INTERRUPT_RECOVERY_DEMO_OK"
