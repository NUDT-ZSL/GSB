#!/bin/bash
# 一键复现验收：构建 -> 单元测试 -> 构造基准/放大批次 -> 独立核对 -> 多轮资源观测
set -euo pipefail
cd "$(dirname "$0")/.."

export TMPDIR="$PWD/.tmp"
mkdir -p "$TMPDIR" build

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release > /dev/null
cmake --build build -j "$(nproc)"
ctest --test-dir build --output-on-failure

if [ ! -f data_base/pack.wxp ]; then
  ./build/wxgen --dir data_base --bulletins 200000 --max-segs 32 --deliveries 20 --seed 42 --skew 4
fi
if [ ! -f data_scale/pack.wxp ]; then
  ./build/wxgen --dir data_scale --bulletins 500000 --max-segs 64 --deliveries 60 --seed 77 --skew 4
fi

echo "===== 基准批次：独立逐条核对 ====="
./build/wxcheck --dir data_base
echo "===== 基准批次：10 轮资源观测 ====="
./build/wxbench --dir data_base --rounds 10 --label base
echo "===== 放大批次：独立逐条核对 ====="
./build/wxcheck --dir data_scale
echo "===== 放大批次：10 轮资源观测 ====="
./build/wxbench --dir data_scale --rounds 10 --label scale
