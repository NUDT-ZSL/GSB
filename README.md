# 职位技能增量排名与滑动分位

本项目在 WSL Ubuntu Linux / Python 3 上实现职位技能的分区排名、窗口分位、
批次增量维护、SQLite 断点恢复、审计回溯和全量基准比对。固定种子样本全部在
仓库内生成，不依赖外部招聘账号或在线站点。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 run.py demo --output artifacts/demo_summary.json
python3 -m unittest discover -s tests -v
python3 run.py recovery-drill --output artifacts/recovery_drill.json
```

`demo` 会重建 `data/state.db`，依次处理 8 个固定种子批次，并生成：

- `artifacts/initial_rankings.json`：首批后的分区有序索引、ROW_NUMBER、RANK 与窗口。
- `artifacts/incremental_updates.json`：每批受影响分区、重排序范围、序号偏移和逐技能位移。
- `artifacts/sliding_windows.json`：各分区每行的窗口起止序号、大小、分位值和尾窗标记。
- `artifacts/audit_ledger.json`：逐批次、逐分区审计账目及可回溯位移明细。
- `artifacts/baseline_comparison.json`：增量状态与全量重算的逐分区逐技能核对结果。

正常退出码为 `0`；基准不一致为 `1`；可恢复中断为 `130`；输入或状态错误为 `2`。

## 数据与口径

### 配置和词表

- `config/default.json`：固定种子、类别、窗口宽度、分位、合并策略和批次数。
- `config/skill_vocabulary.json`：技能词表。默认拒绝批次中的未知技能，可用
  `--allow-unknown-skills` 放宽。
- `data/batches/`：生成的批次与 `manifest.json`。单批为 JSONL，每行一条职位记录。

记录支持两种等价写法：

```json
{
  "job_id": "J000001",
  "category": "backend",
  "skill_names": ["Python", "Redis"],
  "heat_counts": [5, 3],
  "updated_at": "2026-11-01T08:00:00Z"
}
```

```json
{
  "job_id": "J000001",
  "category": "backend",
  "skills": {"Python": 5, "Redis": 3},
  "updated_at": "2026-11-01T08:00:00Z"
}
```

同一份记录内重复技能先求和。批次内先按 `(category, skill)` 汇总，再按
`merge_policy=sum` 累加到分区历史热度；也支持 `replace` 用本批汇总覆盖旧值。

### 排名与窗口

分区有序索引的排序键为：

1. 热度计数降序。
2. 热度相同时，技能名升序。

`ROW_NUMBER` 是连续行号 `1..n`。`RANK` 使用并列竞赛规则：并列技能共享该组
起始行号，下一组按并列数量跳跃。例如热度 `[10, 8, 8, 5]` 的 RANK 为
`[1, 2, 2, 4]`。索引还保存 `tie_start`、`tie_size`、`tie_ordinal` 以便核对并列序位。

每个技能行按有序索引开启一个前向滑动窗口：`start=当前行`，
`end=min(start+window_width-1, n)`。窗口热度序列用 NumPy
`quantile(method="linear")` 计算。窗口触及分区末尾且不足完整宽度时，
`is_tail_window=true`，并按实际元素计算。默认配置为 4 行窗口、0.5 分位。

## 增量维护

批次只触碰包含该批次记录的分区。受影响分区将批次汇总合并进旧热度，
重新构建该分区有序索引，并按同一 RANK 规则重标全部并列组；其他分区不重排，
继续使用既有索引和排名映射。

每次分区重排记录以下审计量：

- `resorted_element_count`：行号、RANK 或并列序位实际发生变化的技能数，包含被连带的并列技能。
- `reorder_old_start/end`、`reorder_new_start/end`：被移动技能在旧序与新序中的起止位置，1 基。
- `sequence_offset`：分区末位序号偏移，即 `new_size - old_size`。
- `max_abs_row_number_delta`、`max_abs_rank_delta`：最大行号位移和最大 RANK 位移。
- `moves`：逐技能的旧/新热度、行号、RANK、并列组大小及位移值。

未受影响分区不产生 `audit_partitions` 行；`audit --category` 查询会返回
`touched=false`，因此可以按分区判断该批次是否触发重算。

## SQLite 持久化与恢复

主要表：

- `partition_state`：类别、状态版本、配置哈希、逻辑水位、分区大小。
- `skill_state`：有序索引、ROW_NUMBER、RANK、并列信息和窗口分位。
- `batches` 与 `raw_records`：已登记批次和可重放原始观测。
- `audit_runs`、`audit_partitions`、`audit_moves`：批次审计账目。
- `recovery_log`：版本或水位不匹配导致的整分区重建记录。

处理一个批次时，批次头和原始记录先单独提交；随后每个受影响分区在独立事务中
提交“分区状态 + 审计范围 + 位移明细 + 完成标记”。因此：

- 收到 `SIGINT`/`SIGTERM` 时，当前分区事务完成后停止，最后一整块分区状态落盘。
- 强制终止或断电时，SQLite 回滚未提交事务，已提交分区保留。
- 重启时若存在 `processing` 批次，只允许先续跑该批次；已完成分区通过审计标记跳过。
- 每次打开状态前核对分区 `state_version`、配置哈希、逻辑水位和行数。不匹配时从
  `raw_records` 对相应分区整段重建，其他匹配分区保留。
- 完成全部受影响分区后才推进全局逻辑水位；中断批次不会提前推进水位。

`recovery-drill` 会在第一个分区提交后直接以退出码 `137` 终止子进程，重新打开
数据库续跑全部批次，再执行全量基准比对，以验证上述行为。

## 基准比对

`compare` 从已完成批次的 `raw_records` 独立全量重放各分区，逐分区逐技能比较：

- ROW_NUMBER、RANK、并列组起点、组大小和组内序位；
- 窗口起止、窗口大小和尾窗标记；
- 窗口分位值。

不一致项输出 `category`、`skill_name`、期望/实际字段，并分类为：

- `rank_offset`：名次偏移。
- `tie_rule`：并列规则。
- `window_boundary`：窗口边界。
- `quantile_value`：分位取值。

该命令不信任已存排名，只把增量状态作为被检对象，因此可直接用于验收。

## 固定种子边界样本

`generate` 生成的 8 个批次覆盖：

- 首批多分区并存及初始并列组；
- 单分区热点追加；
- 同一热度并列成组；
- 滑动窗口跨越分区末尾并产生尾窗；
- 连续多批次跨分区叠加；
- 旧区间插入新技能、并列组重标和尾部并列组。

重复执行以下命令会得到逐字节相同的批次：

```bash
python3 run.py generate --overwrite
# 等价入口
python3 generate_batches.py --overwrite
```

## 常用命令

```bash
# 初始化或校验并修复分区状态
python3 run.py init

# 处理目录内全部批次，并立即与全量重算比对
python3 run.py process --compare

# 处理指定批次
python3 run.py process --batches data/batches/batch_002.jsonl

# 查看当前水位、未完成批次和恢复事件
python3 run.py status

# 输出当前有序索引、排名和窗口
python3 run.py report --category backend

# 回溯批次审计；指定分区可查看是否被触发
python3 run.py audit --batch batch_004
python3 run.py audit --batch batch_004 --category backend

# 与全量重算逐项核对，不一致时退出码为 1
python3 run.py compare
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖 ROW_NUMBER/RANK 与尾窗、热度和技能名排序、并列组增量重标、
8 批增量与全量一致性、审计范围、差异分类、版本不匹配整分区重建，
以及可恢复中断后的续跑。
