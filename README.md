机场地面保障调度员在早高峰时常面对除冰保障、机位关闭与普通状态事件同时涌入的局面：各班组订阅关注的机位与事件类型不同，而每个投递窗口能容纳的通知条数有限，关键保障事件很容易被普通状态事件挤压到窗口之后。调度员手里只有一份按固定种子生成的保障事件流、各班组订阅规则与窗口容量配置，以及按逻辑时刻到达的班组确认回执和订阅变更事件，无法凭现有分发判断哪条事件该先投给哪个班组、被插队事件推迟了多久，也说不清某班组究竟是订阅没配上还是回执没回来。为此需要从零构建一套可在本机反复运行的裁决内核，按班组订阅与紧急度完成匹配、排队与确认账目输出，供调度员决定补发或改由电话通知。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，仅使用标准库完成实现，不安装额外第三方包。
在工作区放置固定种子的保障事件流、班组订阅规则与窗口容量配置文件作为输入样本。
提供命令行入口读取输入路径并输出投递批次、确认缺口与重复归因账目文件，错误码以整数形式写入 JSON 结果。

业务要求：
1. 读取保障事件流与班组订阅规则，事件包含事件ID、关联航班与机位、事件类型、发生逻辑时刻与上报班组，订阅规则包含关注机位、关注事件类型与优先级下界，为其建立事件到班组的匹配集合，并拒绝机位未知或事件类型未在清册中的事件，记录拒绝原因与来源行号。
2. 对每条事件按事件类型基础权重与关联航班放行时刻距离计算紧急度分值，分值随放行时刻临近单调增长，并据此对同一班组内待投事件排出优先级次序，输出逐事件紧急度定量与排序依据字段，使调度员可解释某事件为何排在另一事件之前。
3. 按逻辑时刻推进各班组投递窗口，每个窗口容量取自班组配置，在容量约束下生成逐窗口按优先级排序的投递批次并记录每条事件的投递位点，容量不足而被推出窗口的事件须带延后标记留待下一窗口，禁止同一窗口内超出容量投递。
4. 在除冰保障、机位关闭等最高优先级事件到达时执行插队重排，将已在排队中的低优先级事件后移，输出重排前后的投递顺序对照以及每个被推迟事件的延后窗口数与延后条数，插队后仍须核对班组容量不被突破。
5. 维护逐事件逐班组的确认状态，接收班组回执回填确认位点，未在对应窗口期限前收到回执的班组与事件组合进入确认缺口清单，缺口须区分已投未确认与因延后未投两类，不得把未投事件计为确认缺口。
6. 按业务事件ID对同一班组重复收到的通知去重，重复来源须归因为订阅规则重叠覆盖或确认超时重发两类之一，同一事件同时具备两种来源时以触发时刻较早者为准并顺带记录另一来源，输出重复投递归因清单。
7. 处理逻辑时刻上到达的班组订阅变更事件，变更生效后的新事件按新订阅匹配，变更生效前已排队的通知不得被新规则撤销，须输出订阅变更前后的匹配差异与受影响的排队事件清单。
8. 汇总输出逐窗口投递批次、确认缺口清单、重复归因清单与订阅变更差异的完整账目，账目中每条投递须能回溯到源事件ID与命中订阅规则，使调度员据此决定补发渠道。

验收：
以构造的事件流核对匹配、插队顺序与延后量，按窗口容量推算缺口，确认去重后每事件每班组仅剩一条且归因正确。

---

# 实现：GSB 机场地面保障调度裁决内核

上述题面已从零实现为一套**仅依赖 Python 3 标准库**、可本机反复运行的裁决内核。
固定种子样本、CLI、账目输出、独立验收脚本与单元测试均在工作区中，重复运行字节级一致。

## 快速开始

```bash
# 环境：WSL Ubuntu + Python 3.10+（开发验证 Python 3.14），无需 pip 安装任何包
python3 --version

# 一键：重新生成样本 -> 裁决 -> 独立核对 -> 单元测试
bash run.sh

# 或分步执行
python3 -m gsb_kernel generate --out data/sample --seed 20261206
python3 -m gsb_kernel run --input data/sample --output output/sample
python3 scripts/acceptance_check.py --input data/sample --output output/sample
python3 -m unittest discover -s tests -p "test_*.py"

# 根目录便捷入口等价写法
python3 main.py run --input data/sample --output output/sample
python3 main.py --input data/sample --output output/sample   # 省略子命令也可
```

`run` 成功时进程退出码为 `0`；任何失败都会在输出目录写入 `result.json`，其中
`error_code` 为整数：`0` 成功、`2` 输入路径不存在、`3` JSON/JSONL 解析失败、
`4` 输入校验失败（缺字段、未知班组、重复 ID、非法枚举等）、`5` 账目写出失败、
`1` 内核内部错误；进程退出码与 `error_code` 相同。

## 目录结构

- `gsb_kernel/`：内核包（`loader.py` 装载校验与拒绝行号、`urgency.py` 紧急度、
  `matching.py` 匹配、`engine.py` 推演/批次/插队/缺口/归因/变更、`generator.py` 种子样本、
  `cli.py` 入口、`io_utils.py` 读写）。
- `data/sample/`：固定种子 `20261206` 的输入样本（77 条事件行，其中 3 条业务拒绝）。
- `output/sample/`：已生成的全套账目（可删除后重跑）。
- `scripts/acceptance_check.py`：不调用内核、重读输入输出的独立验收核对（445 项断言）。
- `tests/test_kernel.py`：10 个 unittest，含手工可算的最小构造场景。
- `run.sh`：一键生成/裁决/核对/测试；`requirements.txt` 标注零第三方依赖。

## 输入契约（`--input` 目录，文件名自动发现）

| 文件 | 格式 | 内容 |
| --- | --- | --- |
| `catalog.json` | JSON 对象 | `event_types` 清册（`base_weight`、`priority` 1–4、`preempt`）、已知 `stands`、航班 `flights.<flight>.release_time`（逻辑分钟） |
| `config.json` | JSON 对象 | `window_origin`、`cadence_minutes`、`horizon_time`、`ack_timeout_minutes`、`resend_max`、紧急度参数 |
| `teams.json` | JSON `{"teams":[...]}` | 班组 `team_id/name/capacity`（每窗口容量）、可选 `ack_timeout_minutes` |
| `subscriptions.jsonl` | 每行一条规则 | `rule_id, team_id, stands[], event_types[], min_priority` |
| `events.jsonl` | 每行一条事件 | `event_id, flight_id, stand, event_type, occur_time, report_team` |
| `receipts.jsonl` | 每行一条回执 | `receipt_id, team_id, event_id, ack_time`（可缺省） |
| `subscription_changes.jsonl` | 每行一条变更 | `change_id, change_time, team_id, action`；动作 `ADD_RULE/UPDATE_RULE/DISABLE_RULE/ENABLE_RULE/REPLACE_RULES`，规则以内联 `rule` 或 `rules` 给出（可缺省） |

也支持 `python3 main.py run --scenario scenario.json` 单一合并文件（上述集合为数组），
以及 `--events/--subscriptions/--catalog/--teams/--receipts/--changes/--config` 显式指定路径。
JSONL 的 `source_line` 即物理行号；JSON 数组按主键文本定位行号。

## 裁决语义（与业务要求一一对应）

- **匹配与拒绝（要求 1）**：事件同时满足「机位 ∈ 规则机位（`"*"` 通配）」
  「类型优先级 ≥ `min_priority` 且类型在 `event_types` 内（`"*"` 通配）」才命中。
  未知机位 `UNKNOWN_STAND`、未知事件类型 `UNKNOWN_EVENT_TYPE`、未知航班/无放行时刻
  `UNKNOWN_FLIGHT` 记入 `rejections.json`，含原因码与 `source_file:source_line`；
  合法但无任何规则命中的事件进入 `matching.json` 与 `audit_summary.unmatched_events`，
  供调度员判断“订阅没配上”。
- **紧急度（要求 2）**：`distance = release_time - occur_time`，
  `proximity = clamp((W - distance) / W, 0, 1)`，
  `urgency = base_weight * (1 + boost * proximity)`；放行越临近分值单调不减，
  放行后取满因子。排序键为 `(-urgency, occur_time, event_id)`，全序确定。
  `urgency_ranking.json` 给出每条班组-事件的分量、公式、`team_rank`、批内位次与
  排序依据文本，可解释某事件为何排在另一事件之前。
- **窗口与容量（要求 3）**：窗口 `k` 覆盖 `[origin+(k-1)*cadence, origin+k*cadence)`，
  在右端点 `close_k` 投递（半开区间，恰在边界的事件归入下一窗口）。同刻相位顺序为
  订阅变更 → 窗口投递 → 事件准入。每班组每窗口按优先级排序取前 `capacity` 条，
  批次记录 `delivery_position`；落选事件写 `defer_trace`（`CAPACITY_OVERFLOW`、
  排序位次、容量）并带 `delay_windows` 留待下一窗口；每个批次 `delivered_count <= capacity`
  由内核不变量与独立脚本双重核对，禁止超容投递。
- **插队重排（要求 4）**：清册中 `preempt=true`（除冰保障 `DEICE`、机位关闭
  `STAND_CLOSE`）事件准入时，对该班组当前排队队列生成 `preemption_reorders`：
  `before_order/after_order`（含位次与分值）、`pushed_back_events`（位次移动）、
  `deferred_by_preemption`（原来在容量内、重排后被挤出本窗口的事件，每条记
  `delay_windows_due_to_preemption=1` 与 `deferred_event_count` 条数），以及
  `capacity_check`。样本锚点 `EV-GC1/T_GATE` 在 380 分钟插队，快照中
  `[EV-GL1, EV-GL2] → [EV-GC1, EV-GL1, EV-GL2]`，`EV-GL2` 被位移出 W2 容量。
- **确认缺口（要求 5）**：每条投递的回执期限 `ack_deadline = dispatch_time + 班组回执期限`；
  回执按 `(team_id, event_id)` 取最早一条并回填 `receipt_id/confirm_site(文件:行)/ack_time`。
  期限前无回执（或回执迟到）记 `DELIVERED_UNACKED`（计入 `confirmation_gap_count`）；
  推演结束仍未投递的排队事件记 `DEFERRED_UNDELIVERED`，
  `counts_as_confirmation_gap=false`，绝不计为确认缺口。
- **去重归因（要求 6）**：以 `(team_id, event_id)` 为业务去重键，批次账目中每对仅一条
  canonical 投递。重复来源分两类：同班组多条规则同时命中 → `SUBSCRIPTION_OVERLAP`
  （每条非主命中规则一个冗余实例，主规则按优先级下界/具体度/rule_id 选择）；
  期限未确认触发 → `ACK_TIMEOUT_RESEND`（记账重发实例，不新增 canonical 投递、不重复占容量，
  供调度员决定补发或改电话）。同一对兼具两类来源时，`sources` 按触发时刻排序，
  最早者为 `primary_attribution`，其余进入 `secondary_attributions`。
- **订阅变更（要求 7）**：`ADD/UPDATE/DISABLE/ENABLE/REPLACE` 在其逻辑时刻先于同刻事件生效；
  每条变更输出 `rules_before/rules_after`、对 `occur_time >= change_time` 事件的
  `match_diff.added_rule_hits/removed_rule_hits`（规则命中粒度），以及变更瞬间
  `affected_queued_events`（锁定准入时规则快照）。已排队通知仍按锁定快照投递，
  内核不变量 `subscription_change_queue_retention` 逐项核对。样本中 `CH-003`
  500 分钟停用 `R_CO1` 后，497 分钟已排队的 `EV-CO-18` 仍按旧 `R_CO1` 在 W10 投递。
- **完整账目与回溯（要求 8）**：`delivery_batches.json` 每条投递含源事件 ID、来源文件行号、
  航班/机位/类型、紧急度分量、`matched_rule_id` 与全部 `matched_rule_ids`、
  `matched_rules_snapshot`、窗口/位点/延后轨迹、回执状态。

## 输出文件（写入 `--output` 目录）

- `result.json`：运行结果与**整数 `error_code`**、计数汇总、账目文件清单；
- `matching.json`：全部已接受事件的事件→班组→规则匹配集合与未匹配事件；
- `rejections.json`：业务拒绝原因与来源行号；
- `urgency_ranking.json`：逐事件紧急度定量、公式分量、班组排名与排序依据；
- `delivery_batches.json`：逐窗口批次、扁平投递台账、插队重排对照；
- `confirmation_gaps.json`：两类缺口清单 + 孤儿/未投回执说明；
- `duplicate_attribution.json`：逐班组-事件归因记录与冗余实例明细；
- `subscription_changes.json`：变更前后规则、匹配差异、受影响排队事件；
- `audit_summary.json`：计数、未匹配事件与 8 项不变量核对结果。

## 样本故事与验收锚点

样本由 `gsb_kernel/generator.py` 以种子 `20261206` 生成：4 个班组
（除冰一班容量 3、机位管制容量 2、地面勤务容量 2、运行协调容量 8）、7 条初始规则、
3 条订阅变更、59 个手工锚点事件 + 18 个种子填充事件、95 条回执。以当前
`output/sample` 为准（重跑稳定）：

- 拒绝 3 条：`EV-REJ-01` 未知机位（`events.jsonl` 第 18 行）、`EV-REJ-02` 未知类型（第 20 行）、
  `EV-REJ-03` 未知航班（第 22 行）；
- 117 条 canonical 投递，`(team,event)` 唯一；48 个班组窗口批次均不超容量；
- 19 次插队重排；`EV-GC1/T_GATE` 将 `EV-GL2` 挤出 W2（快照位移 1 个窗口）；
  `EV-DC-12`、`EV-GS3` 等带 `delay_windows>=1` 顺延；`EV-RP-11` 为推演结束后
  唯一 `DEFERRED_UNDELIVERED`；
- 已投未确认缺口 24 条（含 2 条迟到回执），延后未投 1 条；
- 36 个重复归因对：18 个重叠来源实例、24 个超时重发实例，其中 6 对双来源
  （`T_DEICE/EV-DC-05`、`T_RAMP/EV-RP-02/04/07/09/10`）主因均为触发更早的
  `SUBSCRIPTION_OVERLAP`，次因为 `ACK_TIMEOUT_RESEND`；
- 3 条变更的匹配差异与排队保留全部通过；`EV-CO-19` 在 `CH-003` 后无任何订阅命中。

严格的逐数字验收见 `tests/test_kernel.py` 中 5 个隔离最小场景（手工构造事件流并断言
位次/延后窗口数/缺口集合/归因主因/变更差异/错误码/种子复现），以及
`scripts/acceptance_check.py` 对样本账目的 445 项独立交叉核对。
