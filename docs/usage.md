# 使用指南

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++-15
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

`scripts/run_acceptance.sh` 会自动完成构建、单元测试、语料生成和端到端验收。

## 生成语料

```bash
./build/segment_ledger gen-corpus artifacts/corpus 20261210
```

固定种子下重复生成会覆盖同名确定性文件。语料包括边缘边界集、4k/300k 规模集
和 30k 切分/声明顺序矩阵。

## 一次性汇总一个封口批次集合

```bash
./build/segment_ledger aggregate \
  --declaration artifacts/corpus/scale_300k/declaration.json \
  --manifest artifacts/corpus/scale_300k/manifest_continuous.json \
  --out artifacts/runs/example-scale300.json \
  --batch-summary artifacts/runs/example-scale300-batches.jsonl \
  --summary-out artifacts/runs/example-scale300-summary.json
```

`--manifest` 中每个批次是一次调用边界；所有批次共享同一个分段账本。若只给
一个包含全部记录的文件，使用 `manifest_whole.json`。

## 高频连续调用与状态合并

```bash
STATE=/tmp/segment-edge.state
rm -f "$STATE"

python3 - <<'PY'
import json, subprocess
from pathlib import Path
root = Path.cwd()
manifest = json.loads((root/'artifacts/corpus/edge/cross_batch/manifest.json').read_text())
for index, batch in enumerate(manifest['batches']):
    input_path = (root/'artifacts/corpus/edge/cross_batch'/batch['path']).resolve()
    subprocess.run([
        str(root/'build/segment_ledger'), 'process',
        '--declaration', str(root/'artifacts/corpus/edge/declaration.json'),
        '--batch-id', batch['id'], '--batch-sequence', str(index),
        '--input', str(input_path), '--state', '/tmp/segment-edge.state',
        '--out', f'/tmp/edge-process-{index}.json',
    ], check=True)
PY

./build/segment_ledger seal \
  --declaration artifacts/corpus/edge/declaration.json \
  --state /tmp/segment-edge.state \
  --out /tmp/edge-sealed.json
```

每个 `process` 输出当前累计账本；`seal` 输出封口后的完整结果。状态文件只随
声明分段数增长。

## 差异定位

准备一个候选结果 JSON（可由旧系统导出为 `segments[]`），然后运行：

```bash
./build/segment_ledger reconcile \
  --declaration artifacts/corpus/edge/declaration.json \
  --manifest artifacts/corpus/edge/manifest_whole.json \
  --candidate /tmp/candidate.json \
  --out artifacts/runs/diffs.json
```

退出码：`0` 完全一致；`3` 发现差异；`2` 参数、输入或格式错误。每条差异的
`location.path`、`batch_id`、`record_index` 和 `byte_offset` 可直接在原始
`.bin` 中按 28 字节步长回查。

## 基准

```bash
./build/segment_bench \
  --manifest artifacts/corpus/scale_300k/manifest_whole.json \
  --rounds 31 --warmup 5 \
  --out artifacts/runs/bench-scale300.json
```

报告包含每轮耗时、mean/p95/max、逐轮吞吐、合计吞吐、CV 和进程 `VmHWM`。
正式 r3/r4/r5 门限由 `tools/verify_acceptance.py` 自动测量和断言，避免手工
挑选单次结果。

## 退出码

| 命令 | 退出码 | 含义 |
|---|---:|---|
| `gen-corpus` / `aggregate` / `process` / `seal` | 0 | 成功 |
| `reconcile` | 0 | 候选与权威账目一致 |
| `reconcile` | 3 | 存在分段差异 |
| 任意 CLI | 2 | 参数、文件、协议或语义错误 |
| `segment_tests` | 0/1 | 单元测试全部通过/存在失败 |
| `verify_acceptance.py` | 0/1 | 全部验收检查通过/存在失败 |
