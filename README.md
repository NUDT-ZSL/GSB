# 市政设施巡检台账内核

本项目从设施台账重新锁定巡检上报的设施与路格，计算高发路格、逐单逾期、
两段数量守恒、辖区时效摘要和设施当前状态。程序在本地运行，只使用 Python
标准库，不依赖第三方包、数据库或外部服务。

## 快速运行

已在 Linux/WSL Ubuntu 的 Python 3.14 环境验证，代码使用 Python 3.10+ 语法。

```bash
# 生成固定种子样本，跑基线与变更，并做幂等和全量重建一致性校验
python3 main.py demo --seed 20261130 --input-dir sample_inputs --output-dir output

# 只用标准库测试
python3 -m unittest discover -s tests -v

# 仅生成样本
python3 generate_samples.py --seed 20261130 --input-dir sample_inputs

# 单独分析
python3 main.py analyze --input-dir sample_inputs --output-dir output/base
python3 main.py analyze \
  --input-dir sample_inputs \
  --changes-file sample_inputs/changes.json \
  --output-dir output/changed \
  --verify-full
```

`demo` 会先写 `sample_inputs/`，再分别写 `output/base/` 与
`output/changed/`，并写 `output/demo_manifest.json`、
`output/change_application_log.json` 和 `output/change_verification.json`。

## 文件与数据契约

核心文件：

- `main.py`：程序入口。
- `generate_samples.py`：独立样本生成入口。
- `ledger_engine/model.py`：输入模型、时间解析与严格校验。
- `ledger_engine/analysis.py`：匹配、排序、逾期、守恒、辖区和设施状态。
- `ledger_engine/changes.py`：幂等局部变更及全量重建校验。
- `ledger_engine/generator.py`：固定种子样本生成器。
- `tests/test_ledger.py`：手工小账本与固定种子回归测试。

样本按集合拆分为 `road_grids.json`、`facilities.json`、`reports.json`、
`dispatches.json`、`disposals.json`、`policy.json` 和 `changes.json`。
时间均为带时区的 ISO-8601 字符串，计算时统一转为 UTC。也支持将这些数据
合并为一个 `ledger.json` 后读取。

关键字段：

- 路格：`grid_id`、`district_id`、`district_name`、`historical_hazard_count`。
- 设施：`facility_id`、`grid_id`、`facility_type`、`initial_status`。
- 上报：`report_id`、`facility_id`、`reported_grid_id`、`hazard_type`、
  `severity`、`reported_at`。`hazard_type` 为 `damaged`、`missing` 或
  `settled`，`severity` 为 1 到 4。
- 派单：`dispatch_id`、`source_record_id`、`report_id`、`team_id`、
  `team_name`、`dispatched_at`。
- 回填：`disposal_id`、`source_record_id`、`dispatch_id`、`completed_at`、
  `result`。`repaired`、`replaced`、`restored`、`resolved`、`normal`、
  `false_alarm` 视为已恢复；`unresolved`、`monitoring`、`temporary`、
  `pending` 保留缺陷状态。

## 计算口径

### 1. 设施归格与未匹配

只有同时满足以下条件的上报进入后续统计：设施编号存在、设施存在于设施台账、
设施所属路格存在于路格台账、上报所填路格与设施台账路格一致。

未匹配原因码：

- `FACILITY_ID_MISSING`：设施编号缺失或为空。
- `FACILITY_NOT_FOUND`：设施编号不在设施台账。
- `FACILITY_GRID_UNKNOWN`：设施台账中的路格不在路格台账。
- `GRID_MISMATCH`：上报路格与设施台账路格不一致。

未匹配上报逐条写入 `unmatched_reports.json`，不进入高发统计、逾期判定、
辖区摘要或守恒的“应到数”。若某派单引用了未匹配上报，该派单仍会作为
来源异常出现在守恒账目中。

### 2. 高发路格

按有效上报的路格与隐患类型分别聚合上报数和严重度总分。路格排序分为：

```text
high_incidence_score
  = 3 × valid_report_count
  + 2 × sum(severity)
  + 1 × historical_hazard_count
```

权重来自 `policy.high_incidence_weights`，可按输入调整。排序键固定为
`high_incidence_score DESC, grid_id ASC`，因此同分时按路格编号升序稳定排列，
不依赖上报、派单或回填流的输入先后顺序。输出同时保留各隐患类型的计数和
严重度总分。

### 3. 逾期

`policy.sla_hours_by_severity` 定义各严重等级的处置时限。每张派单的截止时刻为：

```text
due_at = dispatched_at + SLA(report.severity)
```

已完成派单以该派单最早的回填完成时刻判定；未回填派单以固定
`policy.settlement_at` 判定；没有派单的有效上报也视为待处置，其截止时刻为
`reported_at + SLA(report.severity)`。

逾期时长：

```text
已完成：completed_at - due_at
未完成：settlement_at - due_at
```

仅正时长进入 `overdue_cases.json`，同时输出秒数与保留三位小数的
`overdue_hours`。清单按 `due_at ASC, case_type ASC, case_id ASC` 排列，
以便先看到最早逾期项。无派单上报的班组归因为“未派单”。

### 4. 三环节守恒

每个路格输出 `report_count`、`dispatch_count`、`disposal_count`，并检查两段
转换：

1. 上报到派单：应到数 = 有效上报数；实到数 = 归属该路格的派单数。
2. 派单到回填：应到数 = 该路格的派单数；实到数 = 归属该路格的回填数。

两段都列出 `expected`、`actual`、`difference`、`missing_records` 和
`extra_records`：

- 缺派单定位到具体 `report_id`。
- 多派单定位到 `dispatch_id` 与 `source_record_id`，并区分重复派单、
  未知上报、未匹配上报等来源原因。
- 缺回填定位到具体 `dispatch_id` 与来源派单记录。
- 多回填定位到具体 `disposal_id` 与来源记录。

`balanced` 要求差额为零且缺失、多余清单都为空。这样即使“缺一条、多一条”
使净差额为零，记录级不一致也不会被掩盖。无法归入任何路格的派单或回填进入
`__UNASSIGNED__` 行，不会静默丢失。

### 5. 辖区摘要

每个有效上报视为一个工单口径：

- `disposed_count`：存在有效派单和完成回填。
- `undisposed_count`：无派单，或派单未回填。
- `avg_disposal_hours`：只对已处置单计算
  `最早 dispatched_at → 最早 completed_at`，未处置单不进入分母。
- `overdue_ratio`：已处置逾期单与未处置逾期单都进入分子，分母为有效上报数。

因此未处置单不会被计入平均时效，但会在结算基准时刻参与逾期判定。

### 6. 设施当前台账

设施状态由初始状态、有效上报事件和回填事件按时间重放得到。较晚事件覆盖
较早事件；同一时刻先应用上报，再应用回填。回填为恢复类结果时状态变为
`normal`，未解决类结果不改变当前缺陷。由此：

- 同一设施多次上报保留最新事件状态。
- 每次有效上报仍计入路格高发统计和历史上报数。
- `pending_facilities.json` 只列当前状态为 `damaged` 或 `missing` 的设施，
  并带路格、最后一次缺陷上报、派单/回填状态。

## 局部变更

`changes.json` 支持：

- `update_grid`：改历史隐患数、路格名称等。
- `update_facility`：改设施归属路格或初始状态。
- `update_dispatch`、`upsert_dispatch`、`delete_dispatch`：改派单时间、
  班组、来源或增删派单。
- `update_disposal`、`upsert_disposal`、`delete_disposal`：回填修正。
- `update_policy`：调整结算基准时刻、SLA 或高发权重。

每条变更必须有唯一 `change_id`。相同 `change_id` 且内容相同的重复执行返回
`replayed`，不再叠加；相同 `change_id` 却内容不同会直接报错。`set` 和
`unset` 是声明式覆盖，不是增量累加。变更日志会标出受影响路格、辖区、
设施和上报。

`--verify-full --changes-file ...` 与 `demo` 都会从原始基线独立重放全部已接受
变更，并对快照和八个结果节逐项比较；`change_verification.json` 给出各节
布尔结果与 SHA-256。固定样本的期望值是两个哈希相同、`mismatch_sections`
为空。

## 固定种子样本与人工复核锚点

默认种子 `20261130`，结算时刻固定为 `2026-11-30T12:00:00Z`。样本包含
12 个路格、24 个设施、59 条上报，其中 5 条未匹配；含 54 条派单和 51 条回填。

可直接复核的关键结果：

- 高发同分：`G01`、`G02`、`G08` 均为 24 分，稳定排在第 10、11、12 位。
- 未匹配：`R048`、`R049` 为设施编号缺失，`R051`、`R058` 为设施不存在，
  `R052` 为设施归格不一致。
- 无派单上报：`R004`、`R012`。`R012` 在结算时刻逾期 59.0 小时。
- 未回填派单：`P005`、`P016`、`P053`。`P005` 在结算时刻逾期 58.0 小时。
- 上报到派单总账：应到 54、实到 54、净差 0，但 `missing_count=2`、
  `extra_count=2`，因此整体仍判为不平衡。
- `G04` 的净差为 0，但仍能定位缺失上报 `R012` 和多出派单来源
  `WORK-20261130-ORPHAN-054`。
- 派单到回填总账：应到 54、实到 51、差额 -3，并列出 4 条缺失回填与
  1 条多余回填来源。
- 变更样本移动 `F009` 的路格、修改 `G03` 历史数、调整一张派单并补派
  `R004`；回放 4 条变更均不叠加，变更结果与全量重建逐节相同。

最终结果分别写入：

- `high_incidence_grids.json`
- `overdue_cases.json`
- `reconciliation.json`
- `district_summary.json`
- `facility_current_ledger.json`
- `pending_facilities.json`
- `unmatched_reports.json`
- `run_summary.json`
- `analysis.json`（上述结果的合并视图）
