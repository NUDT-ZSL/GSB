#!/usr/bin/env bash
# artguard 端到端验收脚本：
# 环境自检 -> 内置自检 -> 单元测试 -> 固定种子生成两批数据 ->
# 逐字节确定性比对 -> 基准/当前批次处理 -> 真值独立验收 ->
# CLI 局部重算 -> HTTP 接口冒烟。
set -euo pipefail

cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
STORE="runs/store"
PORT="${PORT:-8765}"

echo "== 0. Python 依赖检查 =="
$PY - <<'PYCHECK'
import sys
import numpy
import PIL
print("python", sys.version.split()[0], "| numpy", numpy.__version__, "| Pillow", PIL.__version__)
PYCHECK

echo "== 1. 内置合成自检 =="
$PY -m artguard selftest

echo "== 2. 单元/集成测试 =="
$PY -m unittest discover -s tests -v

echo "== 3. 固定种子生成基准批次（无损伤）与当前批次（含损伤/遮挡） =="
$PY -m artguard generate --seed 20250101 --out datasets/baseline --scenario baseline
$PY -m artguard generate --seed 20261202 --out datasets/current --scenario current

echo "== 4. 同种子两次生成逐字节一致性（小分辨率快速对拍） =="
$PY -m artguard generate --seed 777 --out runs/det_a --scenario current \
  --views 3 --no-blocked --width 640 --height 480 --supersample 1 >/dev/null
$PY -m artguard generate --seed 777 --out runs/det_b --scenario current \
  --views 3 --no-blocked --width 640 --height 480 --supersample 1 >/dev/null
if diff -r runs/det_a runs/det_b >/dev/null; then
  echo "DETERMINISM_OK: 两次生成的图像与真值逐字节一致"
else
  echo "DETERMINISM_FAIL" >&2
  diff -r runs/det_a runs/det_b | head -20 >&2 || true
  exit 1
fi

echo "== 5. 全量处理：先建立基准，再处理当前巡检 =="
$PY -m artguard run --inspection datasets/baseline --store "$STORE" \
  --batch-id baseline --role baseline > runs/run_baseline.json 2> runs/run_baseline.log
$PY -m artguard run --inspection datasets/current --store "$STORE" \
  --batch-id current --role auto > runs/run_current.json 2> runs/run_current.log

echo "== 6. 基于真值的独立验收（位姿/重投影/偏差/超差/掩码/局部重算） =="
$PY -m artguard verify --current datasets/current --baseline datasets/baseline \
  --store "$STORE" --batch current | tee runs/verify.log

echo "== 7. CLI 局部重算 =="
$PY -m artguard recompute --store "$STORE" --batch current \
  --keypoints KP-001,KP-002,KP-003 > runs/recompute_kp.json
$PY -m artguard recompute --store "$STORE" --batch current \
  --parts P03 > runs/recompute_part.json
$PY - <<'PYCHECK'
import json
for f in ("runs/recompute_kp.json", "runs/recompute_part.json"):
    d = json.load(open(f, encoding="utf-8"))["result"]
    assert d["comparison"]["consistent"], (f, d["comparison"]["mismatches"])
    print("RECOMPUTE_OK", f, "checked", d["comparison"]["checked_keypoints"])
PYCHECK

echo "== 8. HTTP 接口冒烟 =="
$PY -m artguard serve --store "$STORE" --host 127.0.0.1 --port "$PORT" > runs/server.log 2>&1 &
SRV_PID=$!
trap 'kill "$SRV_PID" 2>/dev/null || true' EXIT
for i in $(seq 1 30); do
  if $PY - <<PYHEALTH
import urllib.request,sys
try:
    urllib.request.urlopen("http://127.0.0.1:$PORT/health", timeout=2)
except Exception:
    sys.exit(1)
PYHEALTH
  then break; fi
  sleep 1
done
$PY scripts/http_smoke.py "http://127.0.0.1:$PORT" current "$(pwd)"

echo ""
echo "========================================================"
echo "ACCEPTANCE_OK: 全部验收步骤通过。产物见 runs/ 与 datasets/。"
echo "========================================================"
