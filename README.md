# 鱼道配置订阅分发编排内核

面向河流鱼类传输断面的声学采集终端，提供一套仅依赖 Python 标准库、可在本机反复运行的配置版本谱系、差异通知、墓碑清理、账目持久化与诊断视图内核。

它把“版本提交 → 订阅/读版本差异 → 通知裁决 → 墓碑引用计数 → 安全清理 → 快照归因 → 账目回查”串成可复算链路，并由固定种子生成器同时产出样本和内嵌真值。

## 快速运行

```bash
# 生成 data/sample_input.json 与 data/ground_truth.json（固定种子 20261208）
python3 -m fishway_orchestrator.cli generate

# 从零运行完整编排、写出报告和 state/tombstone_ledger.json，并执行真值核对
python3 -m fishway_orchestrator.cli run --reset-state

# 不重置账目再次运行：已清理墓碑不会重复清理
python3 -m fishway_orchestrator.cli run

# 显式真值验收
python3 -m fishway_orchestrator.cli verify

# 查看单个断面诊断视图；不加 --section 会写 output/diagnostic_view.md
python3 -m fishway_orchestrator.cli diagnose --section S01

# 回查某个撤回项、终端或逻辑时刻
python3 -m fishway_orchestrator.cli query --config S03.enable_flag
python3 -m fishway_orchestrator.cli query --terminal T-S02-C --at-time 180

# 一键生成、首跑验收、二次幂等运行和单元测试
./run_demo.sh

# 单元测试
python3 -m unittest discover -s tests -v
```

也可以使用根目录入口：`python3 main.py run --reset-state`。

环境要求：Python 3.9+（开发验证使用 Python 3.14.4），无需 `pip install`、第三方包、数据库或外部服务。

## 目录结构

- `fishway_orchestrator/generator.py`：固定种子确定性样本与内嵌真值生成器。
- `fishway_orchestrator/lineage.py`：版本序列解析、沿用链、当前有效版本和拒绝码。
- `fishway_orchestrator/subscriptions.py`：订阅/续期/退订事件派生与存活期判定。
- `fishway_orchestrator/notifications.py`：按终端读版本计算新增、修改、撤回及撤回后恢复裁决。
- `fishway_orchestrator/tombstones.py`：墓碑、引用计数、保护依据、替代检查与清理记录。
- `fishway_orchestrator/ledger.py`：JSON 账目原子持久化、观察历史和逻辑时刻回查。
- `fishway_orchestrator/reconcile.py`：谱系快照、送达记录、终端生效快照交叉核验与三因归因。
- `fishway_orchestrator/diagnostics.py`：按断面聚合的 JSON 诊断报告和 Markdown 视图。
- `fishway_orchestrator/verify.py`：使用生成器真值核对全部关键结果。
- `fishway_orchestrator/engine.py`：单次完整编排入口。
- `fishway_orchestrator/cli.py`：命令行入口。
- `tests/test_orchestrator.py`：拒绝码、通知裁决、墓碑分支、重启幂等和端到端真值测试。
- `data/sample_input.json`：随项目生成的本地样本。
- `data/ground_truth.json`：随项目生成的版本谱系、通知、墓碑和归因真值。
- `output/`：运行后生成的 JSON/Markdown 报告。
- `state/tombstone_ledger.json`：运行后生成的持久化墓碑账目。

## 核心裁决规则

### 版本谱系

- 每条版本记录包含 `event_id`、`config_id`、`version`、`logical_time`、`value`、`parent_version`。
- 到达数组可以乱序；解析以父版本关系和逻辑时刻为准，不依赖数组位置。
- 当前有效状态按逻辑时刻排序后的生命周期事件裁决：最后一个事件是接受的提交则为 `active`，最后一个是撤回则为 `withdrawn`。
- 当前有效版本输出 `current_version`、`source_version`（直接父版本）和 `inheritance_chain`（根到当前版本）。
- 三类要求的拒绝码分别为：
  - `DUPLICATE_VERSION`：同一配置项出现重复版本号，保留规范记录，其余拒绝。
  - `PARENT_UNRESOLVABLE`：父版本不存在、不是整数或父版本未通过校验。
  - `LOGICAL_TIME_REGRESSION`：子版本提交逻辑时刻不晚于直接父版本。
- 单条记录被拒绝不会中断其他配置项或版本的解析。

### 差异通知

- 对每个存活订阅，以终端 `read_versions[config_id]` 为读基线，找出基线逻辑时刻之后的提交与撤回事件。
- 无读版本且当前为活跃版本时生成 `add`；已有读版本的普通更新生成 `modify`；最终状态为撤回时生成 `withdraw`。
- 同一终端同一配置同时命中撤回和恢复提交时，比较二者的逻辑时刻：
  - 恢复提交晚于撤回：最终裁决为 `modify/add` 到恢复版本，依据是“后续逻辑时刻覆盖先前撤回”。
  - 撤回晚于恢复提交：最终裁决为 `withdraw`，依据是“撤回为最后生命周期动作”。
- 每条主通知保留 `candidate_transitions`、`decision_event_id`、`decision_logical_time` 和中文 `decision_basis`，可复算裁决过程。

### 墓碑与清理

- 每个撤回事件生成一个墓碑：`TMB:{config_id}:{withdrawal_event_id}`。
- 引用计数只统计“订阅在核算时刻仍存活，且终端读版本命中墓碑覆盖版本”的引用。
- 保护清单逐条给出终端、断面、读版本、订阅 ID 和有效期。
- 即使订阅已过期或已退订，只要终端读版本仍指向旧版本，也会进入清理前的 `residual_references` 安全扫描。
- 清理必须同时满足：
  1. 存活引用计数为 0；
  2. `核算逻辑时刻 - 撤回时刻 >= policy.tombstone_window_ticks`；
  3. 所有残留旧读引用都能从谱系当前活跃版本取得替代配置。
- 满足条件后在核算逻辑时刻写入 `cleanup_records`，记录清理时刻和残留引用及替代版本。
- 若残留旧读引用没有替代配置，墓碑转为 `delayed` 并记录 `ALTERNATIVE_CONFIG_MISSING` 和具体终端。
- 已清理墓碑在后续运行中只从账目恢复状态，不会追加第二条清理记录。

### 快照核验与归因

核验同时使用三类事实：

- 版本谱系：版本是否被接受、当前有效版本是什么。
- 预期通知与送达账目：`delivery_records` 中是否存在匹配 `decision_event_id`/目标版本的送达和确认。
- 终端快照：`terminal_snapshots` 中实际生效版本、状态和适配错误。

不一致归因代码：

- `VERSION_SUBMISSION_MISSING`：终端生效或最近投递目标版本无法在已接受谱系中解析，说明提交缺失、重复/校验拒绝或提交错误。
- `NOTIFICATION_MISSED`：预期通知已裁决，但没有匹配送达记录，或送达后未确认目标版本。
- `READ_VERSION_ADAPTATION_FAILED`：目标通知已送达并确认，但终端生效快照仍为旧版本或报告适配错误。

## 内置确定性场景

默认种子 `20261208`，核算逻辑时刻 `180`，墓碑保留窗口 `40` ticks。

| 配置/终端 | 覆盖情形 | 编排结果 |
| --- | --- | --- |
| `S01.trigger_threshold` | W101@70 撤回 v3，V104@110 沿 v2 恢复；事件数组按种子打乱 | T-S01-A、T-S01-C 裁决收到 v4 `modify`；墓碑有 2 个存活读引用，保护 |
| `T-S01-A` | 恢复通知无匹配送达 | 归因 `NOTIFICATION_MISSED` |
| `T-S01-C` | v4 已送达确认但校准适配失败 | 归因 `READ_VERSION_ADAPTATION_FAILED` |
| `S02.sampling_rate` | W201@45 撤回 v2，V203@85 恢复 v3；T-S02-B@95 中途订阅 | 存活引用计数 0；过期终端 T-S02-C 残留 v2，谱系提供 v3，T=180 清理并保留残留说明 |
| `S03.enable_flag` | 唯一 v1 撤回且无恢复；T-S03-A 订阅过期、T-S03-B 退订 | 两个残留读引用均无替代，墓碑延迟并记录原因 |
| `S04.trigger_threshold` | 重复 v2/v3、父版本 99、时刻倒退 | 输出 4 条拒绝且继续解析出 v1/v2/v3；W401 被 T-S04-A/B 的存活 v3 引用保护 |
| `S05.enable_flag` | T-S05-B@30 中途订阅且无读版本 | 生成 v2 `add`；无送达记录，归因通知遗漏 |
| `S06.trigger_threshold` | V603 v3 父版本不可解析被拒绝，但投递记录指向 v3 | T-S06-A 实际生效 v3 不在谱系，归因 `VERSION_SUBMISSION_MISSING` |
| `S07.enable_flag` | W701@70 撤回；T-S07-A@100 撤回后订阅且无旧读引用 | 无引用、窗口已过、无残留，T=180 清理 |

生成器使用固定 `random.Random(seed)` 打乱版本到达顺序；同一种子重新生成的样本完全一致，单元测试会直接比较重新生成对象与已加载样本。

## 输出与回查

`run` 默认写出：

- `output/lineage_report.json`：全部配置谱系、时间线、当前版本、拒绝码。
- `output/notification_report.json`：主通知、三类分组、已一致项、异常读版本和全部终端检查。
- `output/tombstone_report.json`：墓碑、引用、保护/延迟依据、清理记录。
- `output/reconciliation_report.json`：终端核验明细和三因归因。
- `output/diagnostic_report.json` 与 `output/diagnostic_view.md`：按断面聚合的诊断视图。
- `output/verification_report.json`：与 `data/ground_truth.json` 的逐项核对结果。
- `output/pipeline_summary.json`：关键计数摘要。
- `state/tombstone_ledger.json`：墓碑观察历史、清理记录和运行序列。

回查示例：

```bash
python3 -m fishway_orchestrator.cli query --config S03.enable_flag
python3 -m fishway_orchestrator.cli query --terminal T-S01-C
python3 -m fishway_orchestrator.cli query --config S02.sampling_rate --at-time 180
```

`query --at-time` 会只返回该逻辑时刻之前可见的观察与清理记录；不带 `--at-time` 时返回完整账目。

## 验收结果

当前内置样例的 `verify` 结果为 `88/88` 项检查通过，覆盖：

- 固定种子复现；
- 7 个配置项的当前状态、版本、来源、沿用链和拒绝码；
- 6 条主差异通知的终端、类别、版本、裁决事件、时刻和依据；
- 5 个墓碑的引用计数、保护终端、残留终端、替代完备性、状态和清理时刻；
- 4 个不一致终端的三类归因和 7 个活跃一致关系；
- 账目中不存在重复清理记录。

`python3 -m unittest discover -s tests -v` 当前包含 6 个测试用例，全部通过。

## 扩展说明

样本中的 `delivery_records` 与 `terminal_snapshots` 是诊断核验所需的运行事实；编排内核不会伪造送达或自动修改终端快照。接入真实平台时，只需保持 `data/sample_input.json` 的 schema，将真实版本事件、订阅事件、送达账目和终端快照替换为同结构输入，即可复用同一套解析、裁决、账目和诊断逻辑。
