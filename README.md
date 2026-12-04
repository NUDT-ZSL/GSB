# 多通道超声检测聚合裁决内核

本项目是一个仅依赖 Python 3 标准库的本地裁决工具，用于比较多通道检测记录上的两条分组聚合路径：

- 外部排序聚合：按分组键切分有界有序段，再多路归并、顺序扫描聚合。
- 分区哈希聚合：按稳定哈希划入分区，在固定记录预算内构建聚合桶，超限时写溢出链。

工具会先计算分组统计摘要，用纯整数代价模型选择算子，然后仍然执行两条路径，以生成器内嵌真值逐组核验，并输出两路径差异、落盘明细、估算/实测偏差和持久化账目。

## 快速运行

```bash
# 默认执行 data/detection_config.json + data/aggregation_spec.json，输出完整 JSON
python3 run.py

# 人类可读摘要
python3 run.py --format text

# 分部键分布变化后重新计算摘要、重选算子、重新实测
python3 run.py compare --format text

# 按聚合规格标识回看持久化结果
python3 run.py replay \
  --spec-id component-channel-count-sum-v1 \
  --format text

# 仅校验配置
python3 run.py check-config

# 标准库测试
python3 -m unittest discover -s tests -v
```

默认持久化目录是仓库内的 `storage/`。`run` 会覆盖同一规格标识对应的目录，因此同一输入重复执行会产生完全相同的账目、段清单和逐组结果。

## 目录

```text
data/
  generator_seed.json         固定随机种子
  detection_config.json       基线记录分布
  detection_config_shift.json 单一超大倾斜键分布
  aggregation_spec.json       分组键、计数/求和目标、内存预算
adjudicator/
  config.py                   配置装载与 E_CONFIG 字段校验
  generator.py                确定性记录生成与内嵌真值
  summary.py                  整数统计摘要
  sort_path.py                有界外部排序聚合
  hash_path.py                分区哈希聚合与溢出链
  planner.py                  整数代价估算与算子选择
  consistency.py              两路径及真值逐组比对
  storage.py                  清单、校验和、回看
  pipeline.py                 端到端运行与分布切换
run.py                        CLI 入口
tests/test_kernel.py          标准库单元/集成测试
storage/                      运行后生成的本地持久化目录
```

## 输入配置

### 检测记录配置

`data/detection_config.json` 的主要字段如下：

| 字段 | 含义 |
| --- | --- |
| `dataset_id` | 数据集标识 |
| `generator_seed_file` | 相对配置文件目录的种子文件，也可改用内联整数 `seed` |
| `record_count` | 记录总数 |
| `component_count` | 构件数 |
| `channels_per_component` | 全唯一键模式的构件内键容量；也作为默认通道数 |
| `channel_count_min/max` | 每个构件实际选取的通道数范围，用于制造构件间通道数量差异 |
| `max_channel_no` | 通道号上限 |
| `amplitude_min/max` | 整数幅值范围 |
| `defect_rate_permille` | 缺陷标记概率，取值 0..1000 |
| `timestamp_start` | ISO-8601 起始检测时刻 |
| `timestamp_step_seconds` | 相邻记录的确定性时间步长 |
| `head_group_fraction_percent` | 倾斜度摘要中“头部组”的百分比 |
| `distribution` | 分布形态与倾斜参数 |

记录字段为 `component_id`、`channel_no`、`detected_at`、`amplitude`、`defect_flag`。

### 分布形态

`distribution.mode` 支持：

- `balanced`：构件和通道均匀抽取。
- `channel_concentration`：构件内先抽取少量热通道，热构件和热通道按给定百分比集中记录。参数为 `concentrated_component_count`、`concentrated_component_share_percent`、`concentrated_channels_per_component`、`concentrated_channel_share_percent`。
- `all_unique`：每一条记录使用唯一的分量-通道组合，适合验证“键基数等于记录数”。要求 `record_count <= component_count * channels_per_component`。
- `single_skewed_key`：指定分量和通道获得 `skew_ratio_percent` 的记录，形成单一超大键。参数为 `skew_component_index`、`skew_channel_no`、`skew_ratio_percent`。

所有记录、时间、幅值和缺陷标记都由固定种子确定性生成；真值直接由实际生成的记录聚合得到，而不是由理论分布推导。

### 聚合规格

```json
{
  "spec_id": "component-channel-count-sum-v1",
  "group_key_mode": "component_channel",
  "count_target": "record_count",
  "sum_target": "amplitude_sum",
  "memory_budget": {
    "sort_buffer_records": 256,
    "merge_fan_in": 8,
    "hash_partition_count": 8,
    "hash_bucket_records": 256
  }
}
```

`group_key_mode` 支持 `component_channel`、`channel_component`、`component`、`channel`。分组键使用固定的规范字节编码，显示形式如 `COMP-0001/CH-0001`。

`count_target` 固定为 `record_count`，`sum_target` 固定为 `amplitude_sum`；幅值始终使用整数求和，避免浮点误差。

预算字段也可平铺在规格根对象中。非法 JSON、缺字段、类型错误、范围错误、未知模式或唯一键容量不足都会返回：

```json
{
  "ok": false,
  "code": "E_CONFIG",
  "field": "record_count",
  "message": "record_count must be an integer"
}
```

## 摘要定义

摘要全部为整数，并保持固定字段集合：

- `record_count`：记录总数。
- `group_key_cardinality`：非空分组键基数。
- `mean_records_per_group`：记录数整除分组基数。
- `max_records_per_group`：最大组记录数。
- `head_group_fraction_percent`：头部组百分比。
- `head_group_count`：头部组数量，向上取整。
- `head_group_records`：头部组记录数之和。
- `head_group_ratio_ppm`：`head_group_records * 1,000,000 // record_count`。
- `top_group_ratio_ppm`：最大组记录数占全部记录的比例，百万分率。
- `group_key_total_bytes`：所有规范分组键 UTF-8 字节数总和。
- `mean_group_key_bytes`：分组键平均字节数（整数除法）。
- `average_group_size`：与 `mean_records_per_group` 相同的兼容字段。

同一记录集、同一分组模式、同一头部百分比重复计算，摘要逐字段一致。

## 排序聚合路径

1. 按配置的 `sort_buffer_records` 逐块读取并排序，不进行全量预排序。
2. 每个初始有序段写入 `sort/runs/run-*.jsonl`，账目记录段号、首尾分组键、条目数和字节数。
3. 按 `merge_fan_in` 执行一轮或多轮多路归并；每轮输出中间有序段。
4. 最终有序段被顺序扫描，逐组累计计数和整数幅值和。
5. `sort/run_ledger.json` 保存初始段账目，`sort/merge_ledger.json` 保存每轮输入/输出段和条目数。

排序路径的“溢出记录量”定义为：`record_count > sort_buffer_records` 时写入初始有序段的全部记录数，否则为 0。逐组 `sort.landing` 同时记录初始段写入量、归并写入量和涉及的段数。

## 分区哈希路径

1. 对规范分组键做 SHA-256，取前 8 字节对 `hash_partition_count` 取模，得到稳定分区号。
2. 记录先路由到分区输入文件，再逐个分区在内存中聚合。
3. 当前桶累计记录数达到 `hash_bucket_records` 时，将整个桶的部分聚合结果写成有序溢出段。
4. 溢出段账目记录全局段号、分区号、条目数、组数、累计记录数、首尾分组键和文件路径。
5. 分区结束后，将溢出段与内存尾部残留按分组键多路归并，必要时根据 `merge_fan_in` 分轮压缩，最终输出逐组结果。

`hash/segment_manifest.json` 是全局段清单；`hash/partition_ledger.json` 给出每个分区的溢出链长度、段数、溢出记录数、尾段记录数和归并账目。逐组 `hash.landing` 记录路由写入量、溢出段写入量、尾段写入量及涉及的溢出段数。

## 整数代价与算子选择

估算只读取摘要和内存预算，不使用 Python 浮点数。

排序代价包含：

- 初始段数 `ceil(record_count / sort_buffer_records)`。
- 各初始段排序比较次数 `chunk_size * ceil_log2(chunk_size)`。
- 归并轮数和归并比较次数。
- 读写记录量。
- 溢出记录量和近似溢出字节数。

哈希代价包含：

- 哈希探测和分区路由量。
- 根据头部组占比、最大组和分区数估算的最热分区负载。
- 桶预算下估算的完整溢出段数、溢出记录量和末段归并量。
- 段固定开销和分区固定开销。

`operator_selection` 输出 `selected_operator`、`selected_reason`、`sort_cost`、`hash_cost` 和全部整数分项。总代价相同时稳定选择 `sort`。

`operator_comparison` 额外给出两组纯估算对照：

- `record_count_double`：记录数、均值和最大值整体倍增，分组基数和键字节数不变。
- `skew_boost`：在整数百万分率上提升头部组占比，并同步调整头部记录数与最大值。

`estimate_vs_actual` 将两路径的估算溢出量与真实执行后的段账目对照。哈希估算偏差归因到最可能的摘要项，通常是 `max_records_per_group`，因为摘要能看出热点组大小，但看不到热点键具体落入哪个哈希分区。

## 一致性裁决

运行会同时执行两条路径，不做“选一条就跳过另一条”的短路。报告包含：

- `count_mismatches`：两侧都存在但计数不同。
- `amplitude_sum_mismatches`：两侧都存在但幅值和不同。
- `missing_on_sort` / `missing_on_hash`：单侧缺组，附带另一侧数值。
- `difference_total`、`has_differences`、`is_consistent`。
- `truth_verification.sort` / `truth_verification.hash`：分别与生成器真值比对。

所有差异列表均按规范分组键稳定排序。

## 分布切换与重选

```bash
python3 run.py compare \
  --before-config data/detection_config.json \
  --after-config data/detection_config_shift.json \
  --aggregation-spec data/aggregation_spec.json
```

输出包括：

- 切换前后的摘要、选定算子、整数代价和实测溢出。
- `trigger_metrics`：发生变化的摘要项及前后数值。
- `switched` 与 `primary_trigger_summary_item`。
- 若选择未变，`unchanged_basis` 明确给出整数代价排序未跨越的依据。
- 重新执行后的选定路径实测溢出量与估算值，以及偏差对应的摘要项。

默认数据中，基线 `channel_concentration` 选择 `hash`；切换为 `single_skewed_key` 后，热点分区超过桶预算，估算与实测均触发哈希溢出，算子切换为 `sort`。

## 持久化与回看

每次 `run` 在 `storage/<spec_id>/` 下写入：

```text
manifest.json
report.json
truth.json
sort/runs/*.jsonl
sort/merge/**/*.jsonl
sort/run_ledger.json
sort/merge_ledger.json
sort/groups.json
sort/landing.json
hash/partitions/*.jsonl
hash/spills/**/*.jsonl
hash/tails/**/*.jsonl
hash/segment_manifest.json
hash/partition_ledger.json
hash/groups.json
hash/landing.json
```

`manifest.json` 保存聚合规格、检测配置、配置指纹以及关键账目/逐组结果文件的 SHA-256。`replay` 会按 `spec_id` 定位该目录，校验所有清单文件校验和，并返回排序账目、归并账目、哈希段清单、分区账目、逐组结果和报告。

规格标识不存在或目录中没有合法清单时返回：

```json
{
  "ok": false,
  "code": "E_NOT_FOUND",
  "field": "spec_id",
  "message": "aggregation specification not found: missing-spec"
}
```

CLI 退出码：`E_CONFIG` 为 2，`E_NOT_FOUND` 为 3。

## 测试覆盖

`tests/test_kernel.py` 使用 `unittest` 覆盖：

- 配置字段级错误与业务码。
- 确定性生成、全唯一键、构件内集中、单一倾斜键。
- 摘要重复计算稳定性和全整数字段。
- 小预算下的排序多轮归并、哈希溢出链、真值核对。
- 三类一致性差异。
- 持久化重复执行、校验和回看、缺失规格。
- 分布切换后重选与实测溢出对照。
- 整数代价模型确定性与倍增/倾斜估算。
