#!/usr/bin/env bash
# 一键验收：样本生成 -> 全量流水线 -> 增量一致性 -> 低置信场景 -> 错误码
set -euo pipefail
cd "$(dirname "$0")"

echo "=== [1/6] 生成多分辨率样本 ==="
python3 main.py generate --config configs/default.json \
    --outdir out/data --resolutions 256x256 192x192

echo "=== [2/6] 全量流水线（256x256 / 192x192） ==="
python3 main.py run --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json --outdir out/run1
python3 main.py run --config out/data/config_192x192.json \
    --image out/data/map_192x192.png --gt out/data/gt_192x192.json --outdir out/run_192

echo "=== [3/6] 增量重算一致性（补丁 / 残差阈值 / 滞后阈值） ==="
python3 main.py incremental --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json \
    --cache-dir out/run1/cache --outdir out/inc_patch --patch 60,60,24,24,255
python3 main.py incremental --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json \
    --cache-dir out/run1/cache --outdir out/inc_res --set residual_threshold=0.5
python3 main.py incremental --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json \
    --cache-dir out/run1/cache --outdir out/inc_thr --set low_threshold=18.0

echo "=== [4/6] 低置信场景（模糊 + 椒盐噪声） ==="
python3 main.py generate --config configs/default.json \
    --outdir out/degraded --resolution 256x256 \
    --blur 1.2 --salt-pepper 150,150,80,80,0.15
python3 main.py run --config out/degraded/config_256x256.json \
    --image out/degraded/map_256x256.png --gt out/degraded/gt_256x256.json \
    --outdir out/run_degraded

echo "=== [5/6] 错误码核验 ==="
printf 'not a png' > out/data/broken.png
if python3 main.py run --config out/data/config_256x256.json \
    --image out/data/broken.png --gt out/data/gt_256x256.json --outdir out/bad 2>err.log; then
    echo "FAIL: expected E_DECODE"; exit 1
fi
grep -q "E_DECODE file=out/data/broken.png" err.log || { echo "FAIL: E_DECODE message"; exit 1; }
echo "E_DECODE ok"
python3 - <<'PY'
import json
cfg = json.load(open('out/data/config_256x256.json'))
cfg['sigma'] = 99.0
json.dump(cfg, open('out/data/config_bad.json', 'w'))
PY
if python3 main.py run --config out/data/config_bad.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json --outdir out/bad2 2>err.log; then
    echo "FAIL: expected E_PARA"; exit 1
fi
grep -q "E_PARA field=sigma" err.log || { echo "FAIL: E_PARA message"; exit 1; }
echo "E_PARA ok"
rm -f err.log

echo "=== [6/6] 完成，产物见 out/ 目录 ==="
