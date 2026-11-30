# 油气管线 SQLite 统计刷新内核

本项目是一个只依赖 Python 3.10+ 标准库的本地 SQLite 统计采集与计划刷新内核。它根据变更率触发采样，生成等深直方图和不同值数量（NDV）摘要，比较新旧摘要的陈旧程度，并在保持查询结果不变的前提下输出访问路径和代价变化。

## 快速开始

```bash
# 1. 生成固定种子的表、基线数据、漂移后数据、基线与变更计数
python3 prepare_data.py --force

# 2. 执行采集、陈旧判定、刷新、计划比较与一致性核对
python3 -m pipeline_stats run --output report.json

# 3. 按表和版本追溯摘要及账目
python3 -m pipeline_stats ledger \
  --table measurement_readings \
  --version 2

# 4. 运行验收测试
python3 -m unittest discover -s tests -v
```

默认生成文件：

- `pipeline_config.json`：表定义、待采集列、索引、采样上限、桶数、阈值和查询负载。
- `pipeline.db`：SQLite 数据库，包含业务表、`stats_summary_versions` 和 `stats_refresh_ledger`。
- `change_counts.json`：每张表的当前行数及自基线以来的变更行数。
- `report.json`：`run` 的 JSON 报告（可选，同时仍输出到标准输出）。

`prepare_data.py` 默认拒绝覆盖已有数据库；重复构造确定性样本时显式使用 `--force`。

## 命令与参数

```bash
# 自定义路径
python3 prepare_data.py \
  --db /tmp/pipeline.db \
  --config pipeline_config.json \
  --changes /tmp/change_counts.json \
  --seed 20261130 \
  --force

python3 -m pipeline_stats run \
  --db /tmp/pipeline.db \
  --config pipeline_config.json \
  --changes /tmp/change_counts.json \
  --output /tmp/report.json

python3 stats_kernel.py run --db /tmp/pipeline.db
```

`run` 还支持以下临时覆盖项：

- `--sample-budget N`：每表采样行上限。
- `--buckets N`：直方图桶数。
- `--change-threshold X`：相对变更率阈值，范围 `[0, 1]`。
- `--stale-threshold X`：陈旧度阈值，范围 `[0, 1]`。
- `--low-cardinality-threshold N`：低基数精确计数阈值。
- `--seed N`：确定性采样种子。

## 处理规则

### 1. 采集触发

对每张表读取 `change_counts.json` 中的 `changed_rows` 和 `row_count`：

```text
change_rate = changed_rows / row_count
```

当 `change_rate >= change_threshold` 时触发表级采集。未达阈值时不访问数据表采样，直接复用活动摘要，并输出 `trigger_reason = CHANGE_RATE_BELOW_THRESHOLD` 与 `collect_reason_not_triggered`。

采样预算为零时拒绝该表并写入 `E_ZERO_SAMPLE_BUDGET`。单表错误不会阻塞其他表。

### 2. 采样与等深直方图

每张表只抽取一次共享样本行集合，所有采集列复用该集合。采样 SQL 使用固定种子和 `rowid` 的确定性伪随机排序，并通过 `LIMIT` 控制采样上限。

直方图按样本排序后的分位秩切桶：

```text
start_rank(i) = floor(i * sample_rows / effective_buckets)
end_rank(i)   = floor((i + 1) * sample_rows / effective_buckets)
effective_buckets = min(requested_buckets, sample_rows)
```

桶上下界均包含，样本按排序秩唯一归属。样本量小于请求桶数时自动退化为每桶一个样本。输出中的 `counts_sum` 必须等于 `sample_rows`。

### 3. NDV

同一采集列的样本值用于估计不同值数量：

- 低基数（样例不同值数不超过阈值）或全量样本：输出 `exact = true`，并附样例内精确频次 `value_frequencies`。
- 高基数：按 `sample_distinct / sample_coverage` 外推，输出 `exact = false`、`method = sample_ratio_extrapolation` 及 `uncertainty_interval`。

估计值限制在 `[sample_distinct, population_rows]` 内。

### 4. 陈旧度与刷新决策

旧摘要保留在 `stats_summary_versions` 中。新旧摘要逐列比较：

- 分位秩 `p = 0.0, 0.1, ..., 1.0` 上的值位移，默认权重 `0.65`。
- NDV 相对变化幅度，默认权重 `0.35`。

综合陈旧度严格大于 `stale_threshold` 时写入新活动版本；否则候选版本标记为 `rejected`，旧活动版本保持不变。两种情况下候选摘要、采样行数、触发原因和判定依据都会入账。

### 5. 访问路径与代价

查询负载使用结构化谓词配置。内核对每条查询枚举：

- `table_scan`。
- 每个 SQLite 索引的最长可用前缀对应的 `index_scan`。

直方图用于范围与等值选择性估计；低基数精确频次用于等值估计。候选按 `estimated_rows`、`estimated_cost`、访问路径名依次排序，选择估算访问行数最小的路径。报告同时给出全部候选、原生 `EXPLAIN QUERY PLAN`、选中原因和刷新前后代价差。

### 6. 结果一致性

查询在新旧摘要范围内分别执行，比较：

- 返回行数。
- 有序行集合的 SHA-256 摘要。
- 完整有序行序列。

一致时输出 `result_consistent = true`。若不一致，查询标记 `rollback_required = true`、写入 `E_QUERY_RESULT_MISMATCH`，进程退出码为 `4`。刷新只允许改变访问路径和估算代价，不允许改变查询结果。

### 7. 版本账目

`stats_summary_versions` 保存活动、被替换和被拒绝的摘要版本；`stats_refresh_ledger` 保存：

- `baseline_capture`
- `column_statistics_rejected`
- `table_statistics_rejected`
- `collection_skipped`
- `candidate_collected`
- `summary_refreshed`
- `summary_refresh_rejected`

每条账目包含表、版本、涉及列、采样行数、触发原因、决策、陈旧度和业务码。未刷新查询会携带可解释的 `stale_risk`。

## 退出码与业务码

| 退出码 | 含义 |
|---:|---|
| `0` | 全部成功完成 |
| `2` | 参数、配置文件、数据库文件或准备阶段错误 |
| `3` | 至少一张表被拒绝或出现可恢复异常；其他表继续完成 |
| `4` | 查询结果不一致，需要回退 |
| `5` | SQLite 或内部错误 |

业务码写入 JSON 的 `business_codes` 和 `errors[].code`，统一使用 `E_` 前缀。主要业务码：

| 业务码 | 场景 |
|---|---|
| `E_ARGUMENT` | 命令行参数非法 |
| `E_CONFIG_FILE` | 配置或变更计数文件不可读、JSON 非法 |
| `E_CHANGES_FILE` / `E_INVALID_CHANGES` | 变更计数文件不可读或结构非法 |
| `E_INVALID_CONFIG` | 配置结构、表定义、阈值或查询定义非法 |
| `E_INVALID_QUERY` | 查询不是只读 `SELECT`/`WITH` 语句 |
| `E_DATABASE_NOT_FOUND` | 运行数据库不存在 |
| `E_DATABASE_EXISTS` | 准备阶段数据库已存在且未指定 `--force` |
| `E_TABLE_NOT_FOUND` | 配置引用的表不存在 |
| `E_UNKNOWN_COLUMN` | 表定义或采集列引用了不存在的列 |
| `E_NO_VALID_COLUMNS` | 表中已无有效采集列 |
| `E_MISSING_CHANGE_COUNT` | 缺少某表变更计数 |
| `E_INVALID_CHANGE_COUNT` | 变更计数不是非负整数 |
| `E_INVALID_ROW_COUNT` | 行数非法或与变更计数矛盾 |
| `E_ZERO_SAMPLE_BUDGET` | 采样预算为零 |
| `E_INVALID_SAMPLE_BUDGET` | 采样预算非法 |
| `E_INVALID_BUCKET_COUNT` | 桶数非法 |
| `E_NO_ACTIVE_SUMMARY` | 查询所需表没有活动摘要 |
| `E_QUERY_FAILED` | 查询执行失败 |
| `E_QUERY_PLAN_FAILED` | 原生查询计划解释失败 |
| `E_QUERY_RESULT_MISMATCH` | 新旧摘要下结果不一致，需要回退 |
| `E_SQLITE` | 未归类的 SQLite 错误 |
| `E_INTERNAL` | 未归类的内部错误 |

## 默认合成场景

固定种子 `20261130` 构造基线摘要后再注入漂移：

- `measurement_readings`：3000 行基线，更新 2400 行并新增 6000 行，最终 9000 行，变更率约 `93.3%`，触发刷新并产生版本 2。
- `valve_status`：400 行基线，更新 150 行并新增 550 行，最终 950 行，触发刷新。
- `batch_handoffs`：600 行基线，仅新增 40 行，最终 640 行，变更率 `6.25%`，低于阈值并复用旧摘要。
- `Q1` 从 `idx_readings_section` 切换到 `idx_readings_medium`，`Q2` 从 `idx_readings_valve` 切换到 `idx_readings_section`。
- `Q3` 使用未刷新的批次表摘要，因此携带陈旧风险标记。

## 主要文件

- `pipeline_stats/stats.py`：直方图、NDV、陈旧度。
- `pipeline_stats/sampling.py`：确定性共享样本抽取。
- `pipeline_stats/planner.py`：候选路径、代价估算、查询执行与原生计划。
- `pipeline_stats/kernel.py`：采集触发、刷新决策、一致性核对与报告组装。
- `pipeline_stats/ledger.py`：版本和账目存储。
- `pipeline_stats/prepare.py`：表、样本、基线摘要和变更计数生成。
- `pipeline_stats/cli.py`：统一 JSON 命令行入口。
- `tests/`：统计单元测试与端到端验收测试。
