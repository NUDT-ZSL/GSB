# GSB 梯度桶重叠诊断内核

这是一个可在本机反复运行的事件驱动诊断工具，用于回答：

- 反向计算与梯度 all-reduce 到底重叠了多少；
- GPU 尾等待或通信队列空等发生在哪个训练步、哪个桶；
- 空等由桶未就绪、all-reduce 启动开销堆积、还是可用带宽不足造成；
- 单桶、4 桶、8 桶、逐层一桶等划分方案为何不同；
- 注入带宽骤降或启动开销突增后，主要瓶颈是带宽未恢复还是桶容量太小；
- 同一方案的历次评估是什么版本，时间线与指标如何变化。

实现只依赖 NumPy 和 Python 标准库，历史记录落在 SQLite。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
chmod +x graddiag

./graddiag generate
./graddiag compare
./graddiag diagnose --step 7 --bucket 4
./graddiag inject --bandwidth-step 7 --bandwidth-factor 0.32 \
                  --startup-step 7 --startup-factor 3.5
./graddiag history --scheme-id balanced_8
./graddiag verify-replay
```

也可以使用 `python3 -m overlap_diag ...`。所有默认路径：

- 事件：`samples/events_seed_20261206.json`
- 可重放输入：`samples/replay_seed_20261206.json`
- 桶方案：`samples/buckets/*.json`
- SQLite：`data/overlap_history.sqlite3`

默认样本不存在时，命令行会自动按固定种子生成。显式传入不存在的路径不会被静默替换。

## 事件与桶方案格式

生成的事件文件包含：

```json
{
  "schema": "grad-overlap.events.v1",
  "seed": 20261206,
  "model": {
    "layers": [
      {"layer_id": "L16.heads.cls", "grad_elements": 160000}
    ],
    "total_parameters": 11235000
  },
  "hardware": {
    "bandwidth_gbps": 25.0,
    "allreduce_startup_us": 2800.0,
    "bytes_per_element": 4
  },
  "steps": [
    {
      "step": 1,
      "layers": [
        {
          "layer_id": "L16.heads.cls",
          "backward_us": 1250.4,
          "grad_elements": 160000
        }
      ]
    }
  ],
  "incidents": [
    {"step": 7, "kind": "bandwidth_drop", "factor": 0.32}
  ]
}
```

桶方案包含从 1 起连续的 `bucket_id` 和非重叠层集合：

```json
{
  "schema": "grad-overlap.buckets.v1",
  "scheme_id": "balanced_4",
  "buckets": [
    {
      "bucket_id": 1,
      "layers": ["L16.heads.cls", "L15.heads.aux"],
      "capacity_elements": 250000
    }
  ]
}
```

校验规则：

1. 桶编号必须从 1 起连续；
2. 层不能跨桶重复；
3. 所有桶的并集必须覆盖 `model.layers`；
4. 每桶元素数、所有桶元素数之和必须等于模型参数总量；
5. 每一步必须含全部模型层，且每层 `grad_elements` 不可缺失；
6. `capacity_elements` 若存在，必须与事件中的实际元素数一致。

校验失败时仍会输出已解析的桶清单和各训练步桶就绪时刻，但不会产生任何通信时间线。

## 时间线模型

### 计算区间

每个训练步从局部时间 0 开始。事件中 `steps[].layers` 的顺序就是反向执行顺序，层计算区间为：

```text
layer_start = 前序层计算结束
layer_end   = layer_start + backward_us
compute_end = 每步最后一层计算结束
```

一个桶的梯度在它包含的所有层都结束后才就绪：

```text
ready(bucket) = max(layer_end for layer in bucket)
```

### all-reduce 调度

采用单个 FIFO all-reduce 流：

```text
bytes_per_us = bandwidth_gbps * 1e9 / 8 / 1e6 = bandwidth_gbps * 125
transfer_us  = grad_elements * bytes_per_element / bytes_per_us
duration_us  = allreduce_startup_us + transfer_us
start_us     = max(ready(bucket), 前一个通信结束)
end_us       = start_us + duration_us
```

桶按 `(ready, bucket_id)` 排序调度，因此一个已就绪桶不会被故意阻塞，任何桶也不会早于 `ready` 进入通信批次。相邻无缝的通信任务合并为一个 `communication_batches` 批次；每个桶仍单独支付启动开销，`communication_launches` 记录实际启动次数。

### 指标

- `compute_us`：一步反向计算总时长；
- `communication_busy_us`：一步所有桶 all-reduce 持续时长之和；
- `communication_span_us`：从第一个通信开始到最后一个通信结束；
- `overlap_us`：通信区间与同一步后续层计算区间交集之和；
- `overlap_ratio`：`overlap_us / communication_busy_us`；
- `gpu_tail_wait_us`：反向计算已结束但 all-reduce 尚未结束的 GPU 空等；
- `comm_idle_wait_us`：通信流已启动后，等待下一个桶就绪的空闲区间；
- `communication_wait_us`：上述 GPU 尾等待与通信流空闲等待之和；
- `step_us`：`max(compute_end, last_comm_end)`；
- 汇总中的 `step_total_us` 是全部训练步耗时之和，`avg_step_us` 是平均值。

每一步都输出显式 `overlap_intervals`，以及桶级 `communication_intervals` 与 `communication_batches`。

### 三类等待归因

每个 `wait_records` 都带 `step`、`bucket_id`、`phase`、起止时间、时长与类别：

- `bucket_not_ready`：通信流已经排空，但下一个桶尚未达到 `ready`；
- `startup_overhead`：GPU 尾等待覆盖的桶中，启动时长占桶通信时长达到阈值（默认 35%）；
- `bandwidth_insufficient`：GPU 尾等待覆盖的桶以传输时长为主。

阈值可用 `--startup-share-threshold` 调整。

## 命令行

### 生成与校验

```bash
./graddiag generate --seed 42 --steps 12 --out samples
./graddiag validate --events samples/events_seed_20261206.json \
                    --scheme samples/buckets/balanced_4.json
```

同一种子生成的 `events`、`replay`、桶方案逐字节一致。`replay` 文件包含每个训练步每层计算区间、`compute_end_us` 与所有方案的逐桶就绪时刻，可被独立模拟器核对。

### 单方案重演与自动入库

```bash
./graddiag simulate --scheme samples/buckets/balanced_8.json
./graddiag simulate --scheme samples/buckets/balanced_8.json \
                    --scenario incidents
./graddiag simulate --scheme samples/buckets/balanced_8.json --no-store --json
```

不指定 `--scheme` 时使用基线对照选出的推荐方案。

### 全方案对照与推荐

```bash
./graddiag compare
./graddiag compare --json
```

默认比较 `single_bucket`、`coarse_2`、`balanced_4`、`balanced_8`、`per_layer`。排序键严格为：

1. `overlap_ratio` 降序；
2. `avg_step_us` 升序；
3. 桶数升序。

推荐结果同时输出 runner-up、启动次数、桶容量范围及取舍理由。默认样本的典型结果是 `balanced_8` 重叠最高，但 `balanced_4` 平均单步略快；这就是“重叠优先、单步次优”的直接体现。

### 突发事件注入

```bash
./graddiag inject --bandwidth-step 7 --bandwidth-factor 0.08
./graddiag inject --startup-step 9 --startup-factor 8
./graddiag inject --bandwidth-step 7 --bandwidth-factor 0.32 \
                  --startup-step 7 --startup-factor 3.5
```

多个 step 可以重复参数或用逗号分隔。结果包含：

- 受影响训练步的注入前后硬件、单步耗时和新增等待；
- 每个桶的等待类别变化和分类增量；
- `primary_bottleneck`：`bandwidth_not_recovered`、`small_bucket_startup` 或 `mixed`；
- 可直接复述的 `verdict` 与瓶颈清单。

### 诊断视图

```bash
./graddiag diagnose --step 7 --bucket 4
./graddiag diagnose --step 7 --bucket 4 --scenario incidents
```

文本视图按时间比例绘制：

- `C`：反向计算；
- `R`：all-reduce；
- `W`：已归因等待。

指定 `--bucket` 时，最后的 `ANSWER` 会直接给出该步该桶的等待类别与时长。

### SQLite 历史

```bash
./graddiag history --scheme-id balanced_8 --limit 10
./graddiag history --scheme-id balanced_8 --json
```

每次评估都追加一条记录。`(scheme_id, input_digest)` 相同的重复重演沿用同一 `input_version`，但新增 `run_id`；方案、事件、场景、阈值或注入上下文变化时，`input_digest` 改变并分配下一个版本。历史输出包含完整时间线、归因、推荐结论，以及与上一轮相比的指标增量。

### 独立重放核对

```bash
./graddiag verify-replay
./graddiag verify-replay --events samples/events_seed_20261206.json \
                         --replay samples/replay_seed_20261206.json
```

该命令独立重算计算区间和就绪时刻；任何不一致以退出码 `30` 失败。

## 退出码与业务码

数据错误使用整数退出码，同时 JSON/文本包含非零 `business_code`。失败时不会输出伪时间线。

| 退出码 | 业务码 | 含义 |
|---:|---|---|
| 2 | `E_INPUT_NOT_FOUND` | 输入文件不存在 |
| 3 | `E_INPUT_JSON` | JSON 无法解析 |
| 20 | `E_EVENT_SCHEMA` | 事件结构错误 |
| 21 | `E_BUCKET_ID_GAP` | 桶编号不连续或重复 |
| 22 | `E_BUCKET_UNKNOWN_LAYER` | 桶包含未知层 |
| 23 | `E_BUCKET_OVERLAP` | 层跨桶重复 |
| 24 | `E_BUCKET_COVERAGE` | 桶并集未覆盖全部层 |
| 25 | `E_BUCKET_SIZE_MISMATCH` | 梯度元素数或桶容量不一致 |
| 26 | `E_GRAD_MISSING` | 某步某层缺少梯度元素数 |
| 27 | `E_EVENT_LAYER_SET` | 事件层集合不完整或重复 |
| 28 | `E_INVALID_NUMBER` | 数值非法 |
| 29 | `E_HISTORY` | SQLite 读写失败 |
| 30 | `E_REPLAY_MISMATCH` | 可重放输入核对失败 |
| 31 | `E_SCHEME` | 桶方案结构或方案集合错误 |

例如未知层会以退出码 `22` 失败，JSON 的 `errors[0].affected` 同时列出桶和训练步，并保留 `bucket_partition` 与 `bucket_ready_at_us`：

```bash
./graddiag validate --events samples/events_seed_20261206.json \
                    --scheme samples/invalid/buckets_unknown_layer.json
echo $?  # 22
```

`samples/invalid/` 还包含缺梯度元素数、桶编号断裂、跨桶重叠、覆盖缺失和桶容量不一致的固定样本。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子逐字节一致性、独立重放、全部关键校验码、就绪门控、重叠区间与批次、三类等待归因、推荐排序、带宽/启动注入、SQLite 追加版本和命令行出错路径。

## 目录

```text
graddiag                     # 可执行入口
overlap_diag/
  generator.py               # 固定种子事件、桶方案、重放输入
  validation.py              # 结构/划分/元素数校验
  simulator.py               # 就绪门控 FIFO 调度与归因
  comparison.py              # 多方案重演与推荐
  incidents.py               # 带宽骤降/启动突增注入
  storage.py                 # SQLite 追加式历史
  replay.py                  # 独立重放核对
  render.py                  # 表格与时间条
  cli.py                     # 命令行
samples/                     # 默认固定种子样本
tests/                       # 单元与 CLI 集成测试
```
