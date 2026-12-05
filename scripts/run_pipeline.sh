#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ -x "$ROOT_DIR/.venv/bin/python" ]; then
  PY="$ROOT_DIR/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi

V1="v001_balanced_mis_depth4"
V2="v002_bsdf_heavy_depth2"

echo "[1/6] 生成固定种子场景与配置"
"$PY" generate_scene.py --output generated

echo "[2/6] 运行平衡 MIS / 深度4 主版本"
"$PY" run_render_check.py run \
  --scene generated/street_scene.json \
  --config "generated/config_${V1}.json" \
  --version "$V1" --force \
  --controlled-samples 64

echo "[3/6] 运行 BSDF 偏重 / 深度2 对照版本"
"$PY" run_render_check.py run \
  --scene generated/street_scene.json \
  --config "generated/config_${V2}.json" \
  --version "$V2" --force \
  --controlled-samples 64

echo "[4/6] 重放主版本并逐像素比对"
"$PY" run_render_check.py replay --version "$V1"

echo "[5/6] 比较两个采样占比/深度版本"
"$PY" run_render_check.py compare --a "$V1" --b "$V2"

echo "[6/6] 运行单元与验收测试"
"$PY" -m unittest discover -s tests -v

echo "全链路完成。报告: records/versions/${V1}/render_report.md"
