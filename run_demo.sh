#!/usr/bin/env bash
# 端到端演示：生成样本 -> 全量判定 -> 两次增量重判 -> 旧快照回读 -> 非法输入退出码
set -euo pipefail

python3 generate_samples.py --out data

python3 -m walrecycle.cli judge --scenario data/handcrafted      --output out/demo --mode full
python3 -m walrecycle.cli judge --scenario data/handcrafted_m1   --output out/demo --mode incremental
python3 -m walrecycle.cli judge --scenario data/handcrafted_m2   --output out/demo --mode incremental
python3 -m walrecycle.cli readback --output out/demo --version v001 --scenario data/handcrafted_m2

python3 -m walrecycle.cli judge --scenario data/boundary        --output out/boundary --mode full
python3 -m walrecycle.cli judge --scenario data/replica_rules   --output out/replica_rules --mode full

set +e
for c in e1001_start_gt_end e1002_overlap e1003_checkpoint_outside e1004_window_too_low; do
  python3 -m walrecycle.cli judge --scenario "data/malformed_${c}" --output "out/mal_${c}" --mode full
  echo "malformed_${c} exit=$?"
done
set -e

python3 acceptance_test.py
