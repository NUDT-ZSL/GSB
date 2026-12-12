# 夜间岩芯分片汇聚容量评估与配置求解组件

`shardflow` 是一个完全本地、确定性、可重复运行的夜间岩芯图像分片汇聚评估工具。它读入营地终端的重传/重复上报清单和中心汇聚入口的能力声明，按业务限期重算 FIFO 排队、并发占用与完成情况，并给出推荐并发额度、限流准入参数、容量余量与超期缺口清单。

组件只依赖 Python 3 与 NumPy，不访问网络、账号或外部服务；同一输入与同一参数重复运行得到相同结果。

## 快速开始

```bash
# 生成 20 万与 60 万两档可复现资料，分别评估，并另做一次公共额度复核
python3 main.py demo

# 单独评估一档
python3 main.py run --input data/scale-600k --out output/scale-600k

# 重新从输出文件复算硬性不变量
python3 main.py validate --result output/scale-600k/result.json

# 单元测试
python3 -m unittest -v tests.test_pipeline
```

`demo` 默认生成到 `data/scale-200k`、`data/scale-600k`，结果写到 `output/scale-200k`、`output/scale-600k`；若两档都通过，再在 `output/combined_plan.json` 留存一个同时满足两档的入口公共额度。`output/result.json` 与 `artifacts/acceptance_summary.json` 是两档验收摘要。

## 输入契约

一个输入目录可以直接放清单与能力声明，也可以用 `manifest.json` 指定：

```json
{
  "dataset_id": "600k-shards",
  "shards": "shards.csv",
  "capacity": "capacity.json"
}
```

没有 manifest 时，程序会按文件名自动发现 `*shard*` / `*fragment*` / `*upload*` / `*arrival*` 以及 `*.csv`、`*.jsonl`、`*.ndjson`、`*.json`、`*.txt`、`*.npz` 资料；含 `capacity` / `declaration` / `spec` / `能力` / `额度` 的文件优先作为能力声明。

### 分片清单

CSV 表头可直接使用下列英文或中文列名：

| 字段 | 含义 |
|---|---|
| `core_id` / `core` / `岩芯编号` | 岩芯编号 |
| `shard_no` / `fragment_no` / `分片号` | 分片号 |
| `shard_bytes` / `bytes` / `分片字节数` | 分片字节数 |
| `upload_time` / `upload_time_s` / `上传发起逻辑时刻` | 逻辑时刻，秒或可解析的 ISO 时间 |
| `terminal_location` / `terminal` / `终端位置` | 终端或营地位置 |
| `retransmit` / `is_retransmit` / `重传标记` | 是否重传 |

也支持 JSONL/NDJSON 的逐行对象、JSON 数组、对象中 `shards` / `fragments` / `uploads` / `records` 数组，以及 NPZ 列式数组。字段名大小写、空格、下划线、连字符和中文别名会统一归一化。

去重口径：

- 同一 `(core_id, shard_no)` 视为同一分片的多次上报；
- 保留**最后发起时刻**的一份进入本次夜间到达量；
- `duplicate_reports` 记录被合并的重复条数，`retransmit_reports` 记录其中带重传标记的条数；
- 输出 `shard_index.csv`（按岩芯编号、分片号排序）与 `core_summary.csv`（逐岩芯到达量、字节、重复与缺口摘要）。

### 能力声明

推荐使用 JSON；文本键值文件也会做尽力解析。示例：

```json
{
  "entry_id": "core-archive-hub-01",
  "night_window": {
    "deadline_offset_s": 36000
  },
  "queue_capacity": 200000,
  "admission": {
    "max_rate_per_s": 1000,
    "max_burst": 5000
  },
  "concurrency_levels": [8, 12, 16, 24, 32, 48, 64, 96, 128, 160, 192],
  "max_concurrency": 192,
  "service_time": {
    "size_curve": [
      {"bytes": 1048576, "seconds": 0.045},
      {"bytes": 8388608, "seconds": 0.360},
      {"bytes": 33554432, "seconds": 1.440}
    ],
    "concurrency_curve": [
      {"concurrency": 8, "multiplier": 1.00},
      {"concurrency": 64, "multiplier": 1.45},
      {"concurrency": 96, "multiplier": 1.54},
      {"concurrency": 192, "multiplier": 1.70}
    ],
    "jitter": 0.08
  },
  "bucket_s": 60,
  "stages": [
    {"name": "ingress_network", "capacity": 30000, "unit": "Mbit/s"},
    {"name": "commit_disk", "capacity": 4000, "unit": "MiB/s"},
    {"name": "cpu_slots", "capacity": 192, "unit": "workers"}
  ]
}
```

服务时长按分片字节在 `size_curve` 上做对数插值；并发倍率按 `log2(concurrency)` 插值，因此额度提高时单片处理会变慢，用来体现入口争用。未提供曲线时使用 `seconds_per_mib`（默认 0.05 s/MiB）和温和争用曲线。抖动是按分片序号生成的确定性 ±8% 因子，均值保持 1。

## 重算模型

- 到达按去重后的最后一个发起时刻排序；
- 入口采用 `c` 个同构服务位、FIFO、工作保持的服务模型；
- 每个分片服务时长为 `字节曲线 × 并发倍率 × 确定性抖动`；
- 限流准入使用令牌桶；超出令牌的到达不丢弃，而是顺延到下一令牌或下一空闲服务位（队列背压）；
- 等待时长定义为“上传发起时刻 → 开始处理时刻”，包含令牌等待与队列等待；
- 基线完成率为 `completion <= deadline` 的分片占比；
- “峰值 1.5x”通过把到达时刻相对首片到达压缩 `1/1.5` 实现，即到达强度上浮 1.5 倍；
- “额度 1.5x”取 `ceil(1.5 × 推荐额度)`，仍按声明的并发服务曲线计算单分片时长。

逐时段默认按 60 秒分桶，输出到达量、开始量、完成量、等待中数量、在服务数量、积压、最大并发、等待 p50/p95/p99/最长。每个桶都带守恒复核：

```text
waiting_end = waiting_start + arrivals - starts
in_service_end = in_service_start + starts - completions
```

复核差额与越限时段数写入结果；`max_concurrency` 在每个桶内独立检查不得大于方案额度。

## 输出文件

每个输入目录对应一个输出目录：

| 文件 | 内容 |
|---|---|
| `result.json` | 完整机器可读结果、四组情景、验收结论、资源表现 |
| `plan_record.json` | 可回查方案记录：输入指纹、输入范围、推荐值、四组情景指标、容量余量与资源 |
| `shard_index.csv` | 去重后的分片索引（按岩芯编号、分片号排序） |
| `core_summary.csv` | 逐岩芯到达量、字节、首末时刻、重复/重传、缺口摘要 |
| `buckets.csv` | 基线逐时段账目 |
| `buckets_peak_1_5x.csv` | 峰值 1.5x 逐时段账目 |
| `buckets_all.csv` | 四组情景逐时段账目（含 scenario 列） |
| `deadline_gaps.csv` | 未在限期前完成的分片逐条清单（岩芯、分片、到达/开始/完成、迟到秒数） |
| `queue_peak.json` | 各组情景排队最长时段 |
| `validation.json` | 从输出文件独立复算的硬检查 |
| `report.md` | 交班用中文说明与缺口摘要 |

`output/combined_plan.json` 汇总两档的公共入口额度；`output/result.json` 汇总两档验收状态。
`output/report.md` 是两档对照的交班摘要，`artifacts/result.json` 与 `artifacts/report.md` 保留同一份验收副本。

## 本次两档验收结果

本次生成资料：上传跨度 10 小时、限期在首片到达后 10 小时；20 万档 300 个岩芯，60 万档 500 个岩芯；每档约 8% 重传上报并另含少量完全重复上报。

| 分片档 | 推荐额度 | 1.5x 组合 | 准入速率/突发 | 基线完成率 | 基线等待 p95 / 最长 | 峰值 1.5x 等待 p95 | 峰值 1.5x 完成率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 20 万 | 16 | 24 | 77.5/s / 155 | 99.98% | 0.07s / 1.68s | 121.04s | 100% |
| 60 万 | 64 | 96 | 260.0/s / 520 | 99.97% | 0.00s / 1.76s | 120.06s | 100% |

两档在以下四组情景均通过：

1. 基线 / 方案额度 1.0x：完成率 ≥99.5%，等待 p95 ≤90s，最长 ≤600s；
2. 基线 / 方案额度 1.5x：完成率与等待界限仍成立，单分片平均处理时长上升 6.21%（60 万档）/ 9.09%（20 万档），均 ≤25%；
3. 峰值 1.5x / 方案额度 1.0x：完成率 ≥97%，等待 p95 ≤240s；
4. 峰值 1.5x / 方案额度 1.5x：完成率与等待界限仍成立。

两档逐时段复核均满足 `overflow_buckets = 0`、`accounting_error = 0`；每桶最大并发不超过方案额度。

公共入口复核：`output/combined_plan.json` 中推荐公共额度为 **64**（1.5x 组合 96），20 万与 60 万两档同时通过。

## 资源表现

本机（Linux / Python 3.14 / NumPy 2.5）实测，单进程、单次完整评估（读取、去重、四组重算、写入全部结果）：

| 分片档 | 耗时 | 峰值 RSS | 题面上限 | 结论 |
|---|---:|---:|---:|---|
| 20 万 | 4.64s | 171.3 MiB | 180s / 320 MiB | PASS |
| 60 万 | 23.55s | 426.4 MiB | 480s / 640 MiB | PASS |

耗时与内存由进程自身 `perf_counter` 与 `getrusage(RUSAGE_SELF).ru_maxrss` 记录，并在 `result.json.resources` 与 `plan_record.json.resources` 中留存。

## 换季复用与方案比对

每次运行都会写 `plan_record.json`，其中：

- `input.fingerprint` 是输入清单与能力声明的内容指纹；
- `conditions` 记录分片数、上报数、岩芯数、上传跨度、限期、平均/峰值到达强度；
- `recommendation` 记录推荐额度、1.5x 额度、准入速率、突发、排队容量、服务时长变化；
- `scenarios` 记录四组情景的完成率、等待分位、积压、并发与越限账目；
- `capacity_margin` 记录并发、准入、排队与各阶段资源余量；
- `resources` 记录本次评估耗时与峰值内存。

换季后对同一入口再跑一次，逐项比对上述字段即可把额度差异追溯到输入条件差异；`combined_plan.json` 则用于留存跨季必须同时满足的公共额度。

## 目录

```text
main.py                       CLI 入口
shardflow/io.py               输入发现、归一化、去重、时间与能力解析
shardflow/model.py            数据模型与服务时长曲线
shardflow/simulation.py       FIFO 并发/令牌桶/背压与逐时段账目
shardflow/solver.py           四组情景复算、额度搜索、容量余量
shardflow/reporting.py        CSV/JSON/Markdown 输出
shardflow/validation.py       独立复算硬检查
shardflow/generator.py        可复现的两档演示资料生成器
tests/test_pipeline.py        去重、并发账目、端到端测试
data/                         本次生成的两档输入资料
output/                       本次两档结果与公共额度复核
artifacts/acceptance_summary.json  验收摘要
```

## 说明

- 本组件解决的是“按业务限期做容量评估与配置求解”，不是在线调度器；它不修改真实入口配置，只给出可复核的推荐值。
- 队列容量、准入速率和阶段资源不足时，结果会保留负余量并给出失败检查，不会用放宽越限检查换取完成率。
- 若输入规模或字段与题面不同，优先在能力声明中提供明确的 `deadline_offset_s`、服务曲线与并发档位；程序会按输入声明重算，而不是套用固定演示参数。
