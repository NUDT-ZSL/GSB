# 共享实验仪器预约高峰准入调度系统

面向“多台仪器任务同时提交、可用时段不足”的预约高峰场景，提供可解释的
准入顺序与排队位置、跨 schema 配额归一与账目、变更后的闭包增量重算，
以及独立参考排队器的逐任务逐时刻核对。**仅使用 Python 3 标准库**
（`sqlite3` / `random` / `json` / `dataclasses` / `heapq` / `unittest` 等），
无第三方依赖、无外部服务、无网络。

最近一次本机运行（`python run.py`，种子 `20261203`）的内置验收：
**10 项检查全部 PASS，退出码 0**；`python -m unittest discover -s tests`
4 个测试全部 OK（含种子 1/42/999 的参考器一致性）。

## 快速开始

```bash
# 仓库根目录直接运行：生成确定性样本 -> 归一 -> 主调度 -> 参考核对 ->
# 17 个变更场景增量比对 -> SQLite 持久化 -> 写出全部报告 -> 内置验收
python3 run.py

# 指定固定整数种子与输出目录
python3 run.py --seed 42 --out outputs_seed42

# 按任务标识与逻辑时刻回查裁决依据（含排队依据与配额账本）
python3 run.py query --task T-A03 --at 60
python3 run.py query --task T-Q02 --json

# 运行标准库单元测试
python3 -m unittest discover -s tests -v
```

运行后产物在 `outputs/`：`acceptance_report.md`（验收总览）、
`normalization_report.md`、`schedule_report.md`、`quota_report.md`、
`reference_report.md`、`incremental_report.md` 及同名 JSON/CSV，
数据库为 `outputs/lab_scheduler.db`。重复运行会重建数据库与报告；
同一种子的文本产物逐字节一致（验收摘要中的绝对路径随 `--out` 变化）。

## 目录结构

```
run.py                  仓库根程序入口（薄封装，调用 lab_sched.cli）
requirements.txt        仅声明标准库依赖
lab_sched/
  model.py              统一任务模型、能力目录、优先级映射、逻辑时钟、事件排序
  generator.py          固定种子确定性生成器（脚本锚点 + RNG 填充任务 + 事件流）
  normalize.py          解析仪器/预约/任务原始记录与 quota schema v1/v2/v3，
                        输出字段映射表与跨版本字段级差异清单
  quota.py              事件溯源配额账本（config/hold/debit/release + 任意时刻余额重放）
  engine.py             主流程事件驱动调度器（逐时刻裁决、队列位置、仪器分配）
  reference.py          独立参考排队器（独立循环/排序/记账，作为真值；可按种子重建输入）
  incremental.py        交互图闭包、检查点后缀重算、合并账目、全量比对与首差异定位
  compare.py            trace 比对器（逐任务逐时刻 + 首差异定位 + 故障注入）
  storage.py            SQLite schema、写入与按任务/时刻回查
  reports.py            Markdown/JSON/CSV 报告渲染
  acceptance.py         端到端流水线与 10 项验收核对
  cli.py                run / query 命令行
tests/test_pipeline.py  端到端、多种子一致性、确定性重建、SQLite 回查测试
outputs/                最近一次运行的全部产物（含 SQLite 数据库）
```

## 确定性样本（固定整数种子）

`lab_sched/generator.py` 的 `generate(seed)` 产出原始样本包：7 台仪器能力声明、
4 个预约时段、38 个测量任务、12 份覆盖三种 schema 方言的多版本配额声明、
6 条背景占用完成事件、5 条容量变化事件与 61 条规范事件。脚本化锚点保证
验收边界与种子无关，`random.Random(seed)` 只驱动 22–28 个晚段填充任务
（`t≥140`）的属性，因此同一种子任意次生成、或由参考排队器独立重建，
得到完全相同的输入（验收第 1、4 项）。

逻辑时刻为整数分钟，以场景时钟 `08:00` 为 `t=0`；`t=45` 即 08:45。

两个强制边界锚点：

- **容量恰好不足**：`t=45` 同刻提交 `T-A01/T-A02/T-A03`（同为 P2/MS/30 分钟），
  当时 MS 可用槽位恰为 2（`INST-MS-A` 两槽中背景任务已于 t=40 释放；
  `INST-MS-B` 背景任务到 t=55 才释放）。规则选出 `T-A01/T-A02` 上
  `INST-MS-A`，`T-A03` 记录 `no_free_slot:CAP-MS` 排队；t=55
  `BASE-MS-B1` 完成释放 `INST-MS-B`，`T-A03` 当轮准入（等待 10 分钟）。
- **同优先级等待时长接近**：`t=118/119` 提交 `T-G04/T-G05`（同为 P2/GC/30 分钟），
  t=125 `BASE-GC-B1` 完成释放 `INST-GC-B` 唯一空闲槽；同能力竞争组内
  `T-G04` 等待 7 分钟、`T-G05` 等待 6 分钟（差 1），更长等待的 `T-G04`
  凭组合键优先准入，`T-G05` 排队。同刻全局队列还含跨能力的 `T-Q03`，
  检测器按“同能力竞争组”核验相对次序与释放因果。

另有 `t=60` `INST-MS-A` 2→3 扩容（增量主场景）、`t=95` `QD-RC-R3`
把 `R-CHEM` 的 NMR 配额由 180 分钟上调到 360 分钟（配额变更主场景），
以及 `t=128` P0 高优先级任务插入、t=130 GC 扩容后凭优先级先准入等竞争序列。

## 归一化模型与跨版本差异

三种配额 schema 全部归一为 `QuotaSpec`：统一计量单位 **占用分钟**
（v1 的 `budget_hours`/v3 的 `amount(hour)` ×60；v2 的 `quota_min`
按 `uom` 系数归一）、统一逻辑时刻（v1/v3 的 `HH:MM` 时钟减去 08:00
原点 480 分钟；v2 的 `start_min/end_min/effective_time` 直通）、
统一能力标识 `CAP-MS/CAP-GC/CAP-NMR/CAP-SEM`（原始别名如 `MS/LC-MS/
质谱/NMR/SEM` 经能力目录解析，`*` 表示全部能力）。任务优先级原始值
（`P0..P3`、`critical/high/normal/low`、数字）归一为 0..4 等级。

- 字段映射：`outputs/normalization_report.md` 的“字段映射总表”
  （39 行，覆盖仪器/预约/任务与三种配额 schema 的每个原始路径 → 统一字段、
  转换规则与示例），机读版见 `outputs/normalized_model.json`。
- 跨版本差异：按预约版本链逐对比较相邻 revision，输出 40 条字段级差异，
  每条含 `diff_id`、定位 `预约.窗口.字段`、变更类型
  （`schema_migration/quota_value_change/scope_change/window_change/
  version_bump`）、新旧来源的 schema 版本/marker/revision/doc_id/原始路径
  与归一值；同时写入 SQLite 表 `normalization_diffs`。

## 调度规则（主流程与参考器共同遵守的唯一规格）

每个逻辑时刻 `t` 按固定相位处理：

1. 配额声明生效（`quota_decl`，按事件 seq）；
2. 容量变化（`capacity_change` 更新仪器槽位数）；
3. 外部背景完成事件释放槽位（流中的 `complete`）；
4. 提交事件入队（`submit`，记录 `submit_time`）；
5. 到期的派生任务完成（准入时按 `admit_time + duration_min` 排入最小堆）释放槽位；
6. 运行准入轮。

准入轮对全部等待任务按组合键升序排序：

```
rank_key = (-priority_level, -(t - submit_time), submit_time, task_id)
```

即 **优先级等级优先（大者先），同级按已等待时长降序（久者先），
再以提交时刻、任务标识兜底**，结果完全确定。贪心扫描排序后的候选：

- 仪器可行性：存在覆盖 `task.required_cap` 且
  `free = slots - 运行中任务数 - 背景占用数 > 0` 的仪器；选择规则为
  `(free_slots 升序, instrument_id 升序)`（尽量填满最忙的适配仪器）；
  准入前做能力覆盖硬断言。
- 配额可行性：选取该任务预约名下、窗口包含其提交时刻且能力范围覆盖
  所需能力的最新生效 `QuotaSpec`，要求 `已用 + 时长 <= 上限`。
- 两者满足即立即调度：写 `admit` 裁决、目标仪器、准入/结束时刻、等待时长，
  扣减配额；否则写 `queue` 裁决与结构化 `blockers`
  （`no_free_slot:CAP-*` / `quota_exceeded:...` / `no_quota_cover` 等），
  任务按同一规则进入下一轮重排。轮后对仍等待任务重算全局队列位置
  （1 基）并记录 `queue_positions` 历史。

所有裁决、队列位置、依据键值同时进入内存 trace 与 SQLite。

## 配额账目（任意逻辑时刻可复核）

账本只追加四类条目：`config`（声明版本生效与新上限）、`hold`
（本轮评估为候选预占时长）、`debit`（准入转扣减，`delta_used=+d,
delta_held=-d`）、`release`（被挤出本轮，释放预占，`delta_held=-d`，
原因含阻塞项）。每轮每个候选都留下 hold→debit/release 成对记录，
因此“每次准入的扣减”与“被挤出任务的额度释放时刻”都有时间戳与任务归属。

`replay_balances(entries, t)` 重放 `time<=t` 的条目得到每个
`预约|窗口` 的 `limit/used/held/remaining`；`outputs/quota_ledger.csv`
为完整流水，`outputs/quota_accounts.json` 含期末账目与关键时刻余额，
`outputs/quota_report.md` 含账目表、扣减明细与边界释放记录。
默认种子期末账目：`R-ANALYTICS 496/1500`、`R-BIO 681/900`、
`R-CHEM 350/360`（变更后紧配额）、`R-MATERIALS 244/900`，期末预占均为 0。

## 增量重算（只重算闭包，不整批重排）

`lab_sched/incremental.py` 构建无向交互图：

```
仪器 --具备--> 能力 --被要求--> 任务 --归属--> 预约 --声明--> 配额窗 --适用--> 能力
```

容量变更种子为目标仪器节点，配额变更种子为预约节点；BFS 求连通分量即
**预约归属/能力/仪器闭包**，输出受影响任务、仪器、预约、能力集合与
每条任务的最短影响路径（见 `incremental_result.json` 的 `closure`）。

对每个变更事件（默认样本共 17 个：5 容量 + 12 配额声明）执行：

1. 在变更时刻 `T` 前运行主引擎得到检查点，深拷贝可变状态
   （槽位/占用/队列/运行表/生效规格/完成堆/账本）；
2. 恢复到新调度器，仅重放 `T` 之后的时间线（检查点-后缀重算），
   与全量重算的后缀 trace 逐任务逐时刻比对；
3. 闭包完备性：闭包外任务在“删除该变更的旧基线”与“全量新世界”中的
   生命周期（状态/准入时刻/仪器/等待/结束）必须不变；
4. 合并账目：前缀取全量、后缀闭包账目取新重算、非闭包账目继承旧基线，
   重放余额并与全量每个检查点核对；
5. 输出闭包任务的新旧前后对比（如 t=60 扩容使 `T-B01` 准入 75→60、
   等待 19→4；t=95 配额上调使 `T-Q02/T-Q03` 从配额阻塞转为准入）。

比对器 `compare.compare_traces` 按检查点顺序定位**首个差异**：
检查点序号、逻辑时刻、触发事件序号（`trigger_seqs[0]`）、任务标识、
字段与期望/实际值。验收中的故障注入自检把 `T-A03@t=45` 的
`queue_position` 改为 999，定位器准确报出
`task=T-A03, time=45, event_seq=8, field=queue_position`。

## 独立参考排队器与核对报告

`lab_sched/reference.py` 不调用主引擎，独立实现事件分组推进、最小堆
完成事件、排序扫描与配额余额快照，只共享 `model` 的统一模型与
同一份事件流；`rebuild_and_check_seed` 还会用同一种子重新生成输入并复跑。

`outputs/reference_report.md` 逐任务列出主流程/参考器的准入时刻、
等待时长、目标仪器、终态与“一致/差异”结论，并给出 38 个准入位置的
全局顺序对照；机读结果在 `reference_comparison.json`。默认种子
308 个逐任务逐时刻比较点（74 检查点 × 队列顺序/记录字段/配额余额/
准入顺序）**0 差异**；种子 1/42/999 同样 0 差异（单元测试覆盖）。

## SQLite 追溯

`outputs/lab_scheduler.db` 表：`meta`、`dim_instruments`、
`dim_reservations`、`dim_tasks`、`dim_quota_specs`、`events`、
`normalization_diffs`、`decisions`（每任务每裁决时刻的 decision/
rank/position/instrument/依据 JSON）、`queue_positions`、
`ledger_entries`、`admission_order`、`recompute_scenarios`（17 个
增量场景的闭包与三项一致性结论 + 完整 outcome JSON）。

```bash
python3 run.py query --task T-Q02            # 全部裁决与配额流水
python3 run.py query --task T-A03 --at 60    # t<=60 的裁决依据
sqlite3 outputs/lab_scheduler.db \
  "select time,decision,queue_position,instrument_id,reason from decisions where task_id='T-G04' order by time;"
```

## 需求对照

| 任务要求 | 实现与证据 |
|---|---|
| 1. 解析三类声明并归一、字段映射、跨版本差异定位字段与版本 | `normalize.py`、`outputs/normalization_report.md`、`normalized_model.json`、表 `normalization_diffs`（39 映射行/40 差异） |
| 2. 按逻辑时刻推进提交/完成，逐任务裁决，仪器+能力校验，记录提交时刻，可复现 | `engine.py`、`outputs/schedule_report.md`、`decisions` 表；确定性 + 参考器 0 差异 |
| 3. 优先级+等待组合规则选准入，其余同规则重排并记录依据，覆盖两类边界 | `rank_key`、`acceptance.detect_boundaries` 两项 PASS、报告“边界场景核对” |
| 4. 按预约/窗口配额账目、扣减与挤出释放时刻、任意时刻可复核 | `quota.py`、`quota_ledger.csv`、`quota_accounts.json`、`quota_report.md` |
| 5. 变更后预约归属闭包、仅重算受影响集合、与全量逐任务逐时刻比对、首差异定位 | `incremental.py`、`incremental_report.md`（17/17 一致）、故障注入定位自检 |
| 6. 独立参考排队器真值与逐任务等待/准入顺序对照报告 | `reference.py`、`reference_report.md`、`reference_comparison.json` |
| 7. 固定整数种子确定性生成器，含竞争/交错/恰好不足，参考器可重建相同输入 | `generator.py`、验收第 1/4 项、`tests/test_pipeline.py` |
| 8. SQLite 持久化裁决/队列位置/配额消耗，按任务与时刻回查 | `storage.py`、`run.py query`、`acceptance_report.md` 第 10 项 |
| 验收：参考器逐任务逐时刻核对 + 归一/增量与全量一致 | `python3 run.py` 退出码 0；`python3 -m unittest discover -s tests` 全 OK |

> 说明：本仓库初始 `README.md` 曾是任务书原文（提交 `bbcec2f`），
> 可用 `git show HEAD:README.md` 查看原始任务描述；本文件为实现说明。
