#!/usr/bin/env bash
# 一键验收：一致性、截止零翻转、确定性、吞吐/尾耗时与内存扩展。
# 用法: scripts/acceptance.sh [规模档 per-cell，默认 200]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PER_CELL="${1:-200}"
SCALE4X=$((PER_CELL * 4))

echo "== 1. 构建 =="
cmake -S . -B build -DCMAKE_CXX_COMPILER=/usr/bin/g++-15 \
      -DCMAKE_BUILD_TYPE=Release >/dev/null
cmake --build build -j >/dev/null

echo "== 2. 生成语料（含难度/宽度/深度档位标注）与人工标注 =="
python3 tools/gen_corpus.py --out data/corpus.txt --per-cell "$PER_CELL"
python3 tools/oracle.py data/corpus.txt data/annotations.txt
./build/endgame compile data/corpus.txt data/corpus.egkb

echo "== 3. 逐题逐着法零差异（文本路径 + 二进制路径）=="
./build/endgame verify data/corpus.txt data/annotations.txt
./build/endgame verifybin data/corpus.egkb data/annotations.txt

echo "== 4. 分批/乱序字段级确定性（9 种配置）=="
./build/endgame determinism data/corpus.txt

echo "== 5. 连续 3000 批吞吐 / 95 分位 / 内存（full 逐着法渲染）=="
./build/endgame loadbin data/corpus.egkb --batch 64 --batches 3000 \
      --shuffle 1 --render full --mem-cap-mib 128

echo "== 6. 四倍规模内存扩展 =="
python3 tools/gen_corpus.py --out data/corpus_4x.txt --per-cell "$SCALE4X"
python3 tools/oracle.py data/corpus_4x.txt data/annotations_4x.txt
./build/endgame compile data/corpus_4x.txt data/corpus_4x.egkb
./build/endgame verifybin data/corpus_4x.egkb data/annotations_4x.txt
./build/endgame loadbin data/corpus_4x.egkb --batch 64 --batches 3000 \
      --shuffle 1 --render full --mem-cap-mib 128

echo "== 验收完成 =="
