# 育苗池监测数据自适应压缩内核

仅使用 Python 3 标准库实现的本地可重复内核。它把监测记录按池号和时间窗分配到交换分区，依据数据特征、候选压缩算法采样、链路带宽和 CPU 预算为每个分区选择算法与分块大小，并完成：

- 分块压缩、模拟传输、解压、按原分区键归并和分组聚合；
- 独立未压缩参考执行与逐组逐行一致性核对；
- 压缩比、吞吐、CPU 占用、预算余量和未达标原因统计；
- 批量追加/补传到达后的受影响分区推导与局部重算；
- 决策依据、分区指标和历史快照持久化。

## 快速开始

要求 Python 3.10+，无需安装第三方包。

```bash
# 运行全部测试
python3 -m unittest discover -v

# 一条命令完成样本构造、全量执行、参考核对和增量批次比对
python3 -m seedbed_kernel demo --output-dir artifacts/demo

# 固定种子生成样本
python3 -m seedbed_kernel generate \
  --seed 20261202 --scenario mixed --pools 6 --records-per-pool 80 \
  --window-seconds 600 --append-batches 2 \
  --output artifacts/sample_data.json

# 全量压缩执行；--fail-on-check 可在验收失败时返回非零退出码
python3 -m seedbed_kernel run \
  --input artifacts/sample_data.json \
  --output-dir artifacts/full \
  --bandwidth-mbps 20 --cpu-budget-ms 5000 \
  --min-compression-ratio 1.0 --min-throughput-rps 0 \
  --fail-on-check

# 应用追加/补传批次，并和同输入全量重算比较
python3 -m seedbed_kernel incremental \
  --input artifacts/sample_data.json \
  --output-dir artifacts/incremental \
  --all-batches \
  --bandwidth-mbps 20 --cpu-budget-ms 5000 \
  --fail-on-check

# 回看历史运行和最新诊断
python3 -m seedbed_kernel history --output-dir artifacts/full
```

`python3 main.py ...` 与 `python3 -m seedbed_kernel ...` 等价。

## 项目结构

| 文件 | 职责 |
| --- | --- |
| `seedbed_kernel/models.py` | 记录、查询、分区键、配置和数据集模型 |
| `seedbed_kernel/generator.py` | 固定种子样本与追加批次生成 |
| `seedbed_kernel/partitioning.py` | 分区分配、行级记录清单、重复度和数值分布统计 |
| `seedbed_kernel/compression.py` | `store`、zlib、bz2、lzma 标准库编解码器 |
| `seedbed_kernel/planner.py` | 候选采样、压缩比/耗时估计、预算决策 |
| `seedbed_kernel/executor.py` | 压缩执行路径与未压缩参考路径 |
| `seedbed_kernel/aggregation.py` | 补传解析、分组均值和极值 |
| `seedbed_kernel/consistency.py` | 压缩结果与参考结果逐组逐字段比对 |
| `seedbed_kernel/kernel.py` | 全量执行编排、预算/吞吐判定和报告 |
| `seedbed_kernel/incremental.py` | 受影响分区局部重算与全量重算比对 |
| `seedbed_kernel/persistence.py` | JSON/CSV/history 持久化与失败归因 |
| `seedbed_kernel/cli.py` | 命令行入口 |
| `tests/` | 标准库 `unittest` 测试 |

## 输入语义

输入是一个 JSON 数据集：

```json
{
  "seed": 20261202,
  "scenario": "mixed",
  "query": {
    "query_id": "q1",
    "window_seconds": 600,
    "start_ts": 1767225600,
    "end_ts": 1767229200,
    "pool_ids": ["P01", "P02"]
  },
  "records": [
    {
      "record_id": "P01-R00001",
      "pool_id": "P01",
      "timestamp": 1767225601,
      "dissolved_oxygen": 7.2,
      "temperature": 23.4,
      "ph": 7.1,
      "resend": false,
      "arrival_order": 0
    }
  ],
  "append_batches": [
    {
      "batch_id": "append-1",
      "records": []
    }
  ]
}
```

约束和规则：

- 时间窗为半开区间 `[start, end)`，分区窗口从查询 `start_ts` 起按 `window_seconds` 对齐。
- `pool_ids` 为空表示查询所有池；不属于查询范围或池过滤条件不满足的记录进入 `unassigned`，不会被静默丢弃。
- 同一 `(pool_id, timestamp)` 有多条记录时执行“最新到达覆盖”：按 `(arrival_order, record_id)` 选最大者。补传记录因此会替换同键旧记录，但仍保留原始记录累计数 `raw_record_count` 和生效补传数。
- 缺失指标为 `null`，不参与均值、最小值和最大值；仍计入 `missing` 数。
- `timestamp` 支持整数/浮点 epoch 秒或 ISO-8601 字符串。
- 分区报告保存每区 `record_ids`，并通过 `input.assignment_consistent` 校验“基本记录数 = 已分配数 + 未分配数”。

## 样本覆盖

`generate --scenario mixed` 默认按池轮换以下分布：

- `low_repetition`：连续随机溶解氧、温度、pH；
- `high_repetition`：从少量离散值抽取，提高重复度；
- `resend`：生成同池同时间戳的补传修正记录；
- `missing`：三个指标按概率独立置空。

`--scenario` 也可直接指定单一分布。样本由 `random.Random(seed)` 生成，相同版本 Python 和相同参数下可重复得到相同数据。追加批次同时覆盖新窗口数据和已有窗口的补传修正。

## 自适应决策

候选算法默认为 `store`、`zlib-1`、`zlib-6`、`zlib-9`、`bz2-9`、`lzma-6`；候选块大小默认为 4096、8192、16384、32768 字节。

对每个分区：

1. 按固定间隔采样最多 `sample_rows` 条记录，规范序列化为 NDJSON。
2. 对每个“算法 × 块大小”组合按行边界分块，实际压缩并解压验证无损。
3. 用采样压缩字节数按全分区字节数缩放，得到估计压缩比和估计压缩后字节数。
4. 用实测编码/解码耗时按采样字节比例缩放，得到估计 CPU 时间。
5. 估计总代价为：

   ```text
   score_ms = estimated_codec_cpu_ms
              + estimated_compressed_bytes * 8 / bandwidth_bps * 1000
   ```

   决策排序使用 0.5 ms 分桶后的代价，降低计时噪声；同桶时优先更高压缩比，再按算法名和块大小稳定排序。`decision_signature` 只由数据签名、配置和最终算法/块大小组成，可用于核对重复运行是否得到相同决策。

CPU 预算分配：

- 若各区无约束最优决策的保守 CPU 估计总和不超过 `cpu_budget_ms`，直接采用各区最优决策。
- 否则按分区序列化字节数比例分配 CPU 份额，在份额内重新选择。
- 份额内无可行候选时选择代价最低候选并标记 `cpu_budget_share_infeasible`，同时记录全局预算余量变化。

每个分区的完整候选估计、采样字节数、采样行数、预算分配模式和预算前后余量都写入 `run_report.json` 与 `decisions.csv`。

## 执行与核对

压缩路径：

1. 将分区记录规范序列化；
2. 按决策块大小在行边界分块；
3. 逐块压缩、传输压缩字节、解压并验证块内容完全一致；
4. 解析回记录后按原分区键合并；
5. 执行补传覆盖和池号/时间窗分组聚合。

参考路径独立执行“未压缩序列化 → 原样字节传输 → 反序列化 → 同一分组规则聚合”。它不复用压缩路径的解压结果。

一致性核对逐组比较：

- `record_count`、`raw_record_count`、`resend_selected_count`；
- 每个指标的 `count`、`missing`、`mean`、`min`、`max`、`sum`。

浮点默认绝对容差 `1e-9`、相对容差 `1e-12`。任何偏差写入 `consistency.mismatches`，并附带 `source_partitions`；聚合值先按确定顺序和 `math.fsum` 计算，再保留 12 位小数。

## 指标与预算判定

命令行带宽单位是 Mbps（十进制 `1 Mbps = 1,000,000 bit/s`）。本内核不建立真实网络，也不 sleep，而是传输真实压缩字节缓冲并按解析式计入传输时间，因此可以本地重复验收。

报告中给出：

```text
compression_ratio = raw_bytes / compressed_bytes
transfer_seconds = compressed_bytes * 8 / (bandwidth_mbps * 1_000_000)
actual_throughput_rps = record_count / wall_seconds
effective_throughput_rps = record_count / (wall_seconds + transfer_seconds)
cpu_utilization_percent = process_cpu_seconds / wall_seconds * 100
```

预算判定：

- `budget.within_budget` 要求压缩执行流水线 `pipeline_cpu_ms <= cpu_budget_ms`；
- `throughput.compression_ratio_target_met` 要求整体压缩比达到配置目标；
- `throughput.throughput_target_met` 要求 `effective_throughput_rps >= min_throughput_rps`；
- 每个分区还要求实际压缩比达标、CPU 份额规划可行；未达分区及其原因列在 `budget.unmet_partitions` 和分区 `reasons` 中；
- 只有一致性、CPU、压缩比和吞吐全部达标时 `passed` 才为 `true`。

规划和采样 CPU 单独写入 `budget.planning_cpu_ms`，不混入执行流水线预算；`budget.codec_cpu_ms` 是编码/解码实际 CPU，`budget.pipeline_cpu_ms` 还包含序列化、反序列化和聚合。

## 增量与补传批次

`incremental` 对每个批次：

1. 用批次记录推导 `(pool_id, window_start)` 受影响分区集合；
2. 只对这些分区重新采样和决策；
3. 未受影响分区保留上一轮决策和解码记录；
4. 合并所有分区聚合结果；
5. 对同一合并输入执行一次全量重算，逐分区比较算法/块大小，逐组比较聚合结果。

报告包含 `affected_partition_ids`、`unaffected_partition_count`、`incremental_work`、`plan_comparison` 和 `aggregate_comparison`。局部更新的 `incremental_work.record_count` 只统计实际重新执行的分区记录量，而不是全量记录量。

## 持久化产物

`run --output-dir DIR` 写入：

| 文件 | 内容 |
| --- | --- |
| `run_report.json` | 完整报告：配置、输入核对、分区特征、候选依据、决策、执行、聚合、参考结果、一致性、吞吐和预算 |
| `runs/<run_id>.json` | 每次运行的完整不可覆盖历史快照 |
| `partition_metrics.csv` | 每分区压缩比、CPU、算法、状态和数据签名 |
| `decisions.csv` | 预算、采样、候选最优、决策原因和预算余量 |
| `aggregates.csv` | 各池号各窗口三个指标的均值/极值 |
| `consistency.json` | 逐组逐行核对报告与偏差来源分区 |
| `history.jsonl` | 供后续诊断的轻量历史索引 |
| `latest_summary.json` | 最近一次摘要和诊断 |

历史诊断比较当前分区与上一次同分区快照：

- 数据签名变化 → `data_characteristics_changed`；
- 数据签名相同但算法/块大小或配置变化 → `algorithm_selection_or_budget_changed`；
- 上一轮成功、本轮同决策失败 → `runtime_or_budget_pressure`；
- 连续同决策失败 → `algorithm_selection_under_budget`。

因此管理员可以区分“数据特征漂移”与“算法选择/预算不当”。

## 验收命令

```bash
python3 -m unittest discover -v
python3 -m seedbed_kernel demo --output-dir artifacts/acceptance --fail-on-check
```

测试覆盖固定种子、四类数据分布、无损编解码、补传覆盖、缺失值、分区逐条累计、参考一致性、解析式指标复算、零 CPU 预算未达标标记、增量受影响分区、全量决策/聚合比对以及持久化诊断。
