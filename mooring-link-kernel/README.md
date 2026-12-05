# 港口系泊船岸双向链路劣化内核

本项目是一个仅依赖 Python 3 标准库（`json`、`sqlite3`、`unittest`、`random`、`statistics` 等）的本机离线内核。它按固定种子生成船岸双向探测、潮位和缆绳事件样本，完成记录校验、周期对齐、滑窗指标、跨段分级、劣化区间归因、维护优先级合并，并把结论写入 SQLite，支持按链路与探测周期回溯。

## 快速运行

```bash
cd mooring-link-kernel

# 1. 生成确定性输入与真值文件
python3 main.py generate \
  --config config/sample_config.json \
  --output data/generated

# 2. 执行完整处理流水线
python3 main.py run \
  --config config/sample_config.json \
  --input data/generated \
  --output output/run

# 3. 运行全部 unittest 验收
python3 -m unittest discover -s tests -v

# 4. 按链路和周期回溯 C03 双向共因区间
python3 main.py query-cycle \
  --db output/run/mooring_link_kernel.sqlite3 \
  --link MOOR-C03 \
  --cycle C0078
```

也可以直接执行：

```bash
bash scripts/run_demo.sh
bash scripts/run_tests.sh
```

不需要安装第三方包、启动数据库服务或访问网络。SQLite 数据库由流水线直接创建在输出目录。

## 目录结构

- `main.py`：程序入口，转发到 `mooring_kernel.cli`。
- `config/sample_config.json`：固定种子、生成参数、窗口、潮位分带、阈值版本、作业段规则、归因和维护排序配置。
- `mooring_kernel/generator.py`：固定种子生成器与三类真值场景。
- `mooring_kernel/validation.py`：记录校验、拒绝清单和方向/来源分布。
- `mooring_kernel/alignment.py`：周期对齐、重复到达裁定和不成对周期标记。
- `mooring_kernel/segments.py`：潮位带与缆绳状态联合划分作业段。
- `mooring_kernel/windows.py`：滑动窗口、跨边界分段统计和分级。
- `mooring_kernel/metrics.py`：双向指标聚合与阈值判定。
- `mooring_kernel/attribution.py`：连续劣化窗口聚合和方向归因评分。
- `mooring_kernel/maintenance.py`：同链路区间合并、维护动作和优先级排序。
- `mooring_kernel/database.py`：SQLite 写入与周期/区间回溯查询。
- `mooring_kernel/pipeline.py`：端到端编排和 JSON/Markdown 报告输出。
- `tests/`：13 个可重复执行的 unittest 用例。
- `data/generated/`：已用样例种子生成的一组输入与真值产物。
- `output/run/`：本次样例运行产生的报告和 SQLite 数据库。

## 生成数据与真值

生成目录包含：

- `probes.jsonl`：723 条原始双向探测记录，包含正常样本、重复到达、非法方向、缺失逻辑时刻、来源序号回退和一个缺失下行方向周期。
- `tide.jsonl`：3 条链路 × 120 个周期的潮位高度序列。
- `rope_events.jsonl`：8 条缆绳解系/收紧事件。
- `truth.json`：种子、参数、输入文件 SHA-256、四类注入场景、数据质量真值和期望归因。

样例内嵌的已知场景为：

| 场景 | 链路 | 周期 | 真值归因 | 验收含义 |
|---|---|---:|---|---|
| `A07-UPLINK-EARLY` | `MOOR-A07` | C0011–C0030 | `uplink_bottleneck` | 早期解系 + 高潮/潮位过渡期间上行瓶颈 |
| `B12-DOWNLINK-MID` | `MOOR-B12` | C0040–C0054 | `downlink_bottleneck` | 低潮转过渡、解系期间下行瓶颈 |
| `C03-BIDIRECTIONAL-LATE` | `MOOR-C03` | C0070–C0084 | `bidirectional_common_cause` | 解系 + 高潮后回落期间双向共因 |
| `A07-UPLINK-REPEAT` | `MOOR-A07` | C0096–C0108 | `uplink_bottleneck` | 同一 A07 链路第二次上行劣化，用于验证同链路合并 |

相同种子和参数在不同工作目录重复生成时，文件集合与每个文件的字节内容一致。生成文件不写入绝对路径、运行时间或随机目录名；`tests/test_determinism_cli.py` 会在两个独立临时工作目录中通过 CLI 生成并逐字节比较。

## 处理规则

### 1. 校验与拒绝

每条探测记录检查：

- `record_id` 唯一且非空；
- `business_key` 为 `link_id|cycle_id|direction`，并与字段一致；
- `logical_time` 可解析为完整逻辑时刻；
- `direction` 只能是 `uplink` 或 `downlink`；
- `source_seq` 为正整数，并按 `source_id` 的文件到达顺序严格递增；
- `cycle_index`、`cycle_id` 和指标字段完整合法。

拒绝清单写入 `output/run/validation_report.json` 的 `rejections`，并同步到 SQLite `rejection_records` 表。报告同时给出接收总数、按方向和来源的接收/接受分布、拒绝原因计数。

生成数据中的预期拒绝为：

- `PRB-BAD-DIRECTION-001`：非法方向；
- `PRB-BAD-TIME-001`：逻辑时刻缺失；
- `PRB-BAD-SEQ-001`：来源序号非递增；
- `MOOR-A07 C0110`：缺少下行样本，登记为 `cycle_not_paired`，保留缺失方向标记但不参与窗口统计。

### 2. 周期对齐

按 `(link_id, cycle_index)` 对齐。同一周期同一方向存在多个到达时，选择 `source_seq` 最大的记录；序号相同按 `record_id` 确定性裁定。被替换样本登记在 `alignment_report.json` 的 `replaced_samples` 和周期 `duplicate_resolution` 中。

不成对周期保留 `pair_state=missing_uplink|missing_downlink`、`missing_direction` 和可用记录 ID，并设置 `included_in_window_stats=false`，供窗口统计识别。

### 3. 窗口与跨边界分段

样例配置使用窗口长度 10 个周期、滑动步长 5 个周期，每条链路产生 23 个窗口，共 69 个窗口。

每个窗口输出：

- 窗口起止周期和逻辑时间；
- 上行/下行时延均值、丢包率（按 `lost_packets/packet_count` 加权）、抖动均值及最大值；
- 窗口内不成对周期和配对比例；
- 所有配置版本/作业段切分点；
- 每个分段的双向指标、阈值判定和分级证据。

若窗口包含阈值版本生效周期（样例为 C0056 的 `THR-V2-OPERATION`）或作业段边界（缆绳状态变化或潮位带变化），窗口会在边界处拆分为多个 partition，分别统计，并设置 `cross_config_change`、`cross_segment_window` 和 `partition_method`。

### 4. 分级与作业段

阈值按指标给出 `normal_max` 和 `degraded_max`：

- 所有指标不超过 `normal_max`：`normal`；
- 任一指标超过 `normal_max` 但未超过 `degraded_max`：`degraded`；
- 任一指标超过 `degraded_max`：`interrupted`。

作业段由缆绳状态（`secured/released/tightened`）和潮位带（`low/mid/high`）联合切分。`segment_rules` 为每种组合配置 `threshold_scale`，实际判定使用“阈值版本阈值 × 作业段缩放系数”。每个 partition 输出配置阈值、缩放后有效阈值、越限指标和作业段。

跨段窗口的最终分级取所有 partition 中最严重等级；劣化方向取所有分段异常方向的并集。

### 5. 区间归因

相邻的非 `normal` 窗口聚合为劣化区间。归因评分按分段周期单元加权，综合：

- 异常分段占比；
- 分级严重度；
- 指标相对正常/降级阈值的压力。

规则为：

- 双向评分均达到共因阈值且分差不超过配置余量：`bidirectional_common_cause`；
- 单一方向达到阈值且显著领先：`uplink_bottleneck` 或 `downlink_bottleneck`；
- 双向均强但差距过大时保守判为共因；
- 证据覆盖不足或评分不满足裁定条件：`undetermined`，不强行指定方向。

每个区间输出起止周期、持续时间、双向池化指标、分级计数、评分分量、关联作业段、归因依据和规则快照。

### 6. 维护决策与排序

同一 `link_id` 的所有劣化区间合并为一条 `MA-<LINK>` 维护动作；同一归因类型的区间进一步合并为一个可执行任务，但保留全部区间、周期范围和证据。

优先级得分由四个可复核因子加权：

- 严重度 `severity`：最高分级与中断窗口占比；
- 持续时长 `duration`：合并区间覆盖周期数相对配置目标周期归一化；
- 复发可能性 `recurrence`：同链路同类作业段出现次数、潮汐/缆绳周期模式和合并区间数；
- 方向维度 `direction_asymmetry`：双向影响范围与上下行评分差。

输出按 `priority_score` 降序、同分按 `link_id` 升序排名，并给出与前后动作的分差、因子贡献和排序规则。样例结果顺序为：

1. `MA-MOOR-A07`：两个上行区间合并，持续时间和复发证据最强，`P1-立即处置`；
2. `MA-MOOR-C03`：双向共因且多次中断，`P1-立即处置`；
3. `MA-MOOR-B12`：下行瓶颈，`P2-当日检修`。

## 输出文件

`output/run/` 下主要产物：

- `validation_report.json`：接收统计、分布、拒绝清单；
- `alignment_report.json`：对齐周期、重复替换、不成对标记；
- `segments.json`：作业段及复发注释；
- `windows.json`：69 个窗口、分段指标、分级和阈值证据；
- `degradation_intervals.json`：4 个劣化区间和归因证据；
- `maintenance_decisions.json`：合并维护动作、任务和排序依据；
- `handoff_report.md`：可直接交接的中文 Markdown 报告；
- `run_summary.json`：计数、归因和排名摘要；
- `mooring_link_kernel.sqlite3`：完整关系型回溯库。

SQLite 主要表：`cycle_alignment`、`threshold_versions`、`segments`、`windows`、`window_partitions`、`degradation_intervals`、`maintenance_actions`、`rejection_records`、`run_meta`。

## 数据库回溯

```bash
# 按周期查询：返回该周期命中的窗口、劣化区间、归因证据和关联维护动作
python3 main.py query-cycle \
  --db output/run/mooring_link_kernel.sqlite3 \
  --link MOOR-A07 \
  --cycle C0001

# 按区间查询
python3 main.py query-interval \
  --db output/run/mooring_link_kernel.sqlite3 \
  --interval DI-C03-W013-W017
```

未命中劣化区间的周期返回 `has_degradation=false` 和“无劣化记录”消息；不成对周期仍返回对齐标记。数据库中的 JSON 结论与同一次流水线写出的 JSON 报告一致，`tests/test_database_query.py` 对该一致性做了断言。

## 测试与验收映射

```bash
python3 -m unittest discover -s tests -v
```

- `test_determinism_cli.py`：不同工作目录相同种子的逐字节一致性、CLI 生成/运行/查询、配置和种子留存。
- `test_validation_alignment.py`：723 条接收记录的分布、4 条拒绝、重复裁定、C0110 缺失方向标记和合成规则。
- `test_windows_grading.py`：独立复算全部窗口与分段的均值/丢包率、窗口边界、跨配置/作业段拆分、真值场景窗口分级和方向。
- `test_attribution_maintenance.py`：三类归因、A07 两处上行区间合并、排序依据和证据不足时的保守待定。
- `test_database_query.py`：周期/区间回溯与流水线结论一致、普通周期无劣化标注、SQLite 行数。

测试全程使用临时目录，不依赖仓库中已生成的 `data/generated`，因此可以重复执行。
