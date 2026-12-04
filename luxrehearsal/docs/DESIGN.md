# 设计与判定语义（luxeval）

本文档定义数据契约、传播图、状态机、风险公式、归因模型、审批矩阵与回滚/基准比对语义。
内核实现位于 `luxeval/`，独立参考推演位于 `luxeval/oracle.py`，样本场景脚本位于
`luxeval/generate.py`。所有阈值以 `change.json#policy` 为准，`rules.DEFAULT_POLICY`
仅用于生成器与测试。

## 1. 逻辑时钟与样本时间线

- 时间单位为整数逻辑刻 `tick`（与真实秒/分钟解耦，便于手工推演）。
- 变更下发 `issued_at_tick = 3600`；终端状态评估截止 `state_horizon_tick = 8800`；
  回滚窗口截止 `rollback.horizon_tick = 15600`；回滚确认超时 `rollback.confirm_timeout_ticks = 900`。
- `events.json` 是统一事件流，三类事件 `terminal_confirm`（含 `phase=forward|rollback`）、
  `terminal_status`（周期回报）、`exhibit_measurement`；装载要求 `time` 全局严格递增。
  生成器对同刻碰撞做稳定的逐刻 +1 归一，归一后仍严格单调且确定性。

## 2. 照度物理与归因模型

每条展项依赖绑定 `(展项 E, 终端 T, 通道 C, 权重 w)` 中，`w` 是该绑定在**变更前基准档位**
对照度基准 `baseline_lux(E)` 的贡献权重，同一展项权重和为 1。

- 变更给通道 C 的新档相对基准档比例 `r_C`（`change.targets[].level_ratio`；
  下游中继通道取 `channel_dependencies[].level_ratio_after`）。
- 终端当前实际档位比例 `e(T,C)`：收到时限内 `applied` 新档确认则 `e=r_C`；
  未确认/失败/回滚到基准则 `e=1`；回滚成功恢复 `baseline_version` 亦为 1。
- 当前模拟照度：`L = baseline_lux(E) · Σ w·e`。
- 新方案设计照度（全部正确生效目标）：`design_lux(E) = baseline_lux(E) · Σ w·r_C`
  （生成器据此写入 `exhibits.json`，内核直接读取）。
- 相对设计偏差：`d = (L − design_lux)/design_lux`。
- 归因分解：`d_model = Σ w·(e − r_C) / R`，其中 `R = Σ w·r_C = design_lux/baseline_lux`；
  第 i 条绑定的归因值 `a_i = w_i·(e_i − r_i)/R`，Σa_i = d_model。
  内核以末次照度采样时刻的实际档位计算归因，`residual = d_last − d_model`
  （对应观测噪声与采样时刻错位），并单独统计“确认前采样点”数量与说明。

该模型把用户的三类疑问分离：终端未生效 → `e=1≠r` 的归因项；依赖传导 → 传播路径上的
下游通道/中继终端状态；采样错位 → 确认时刻之前的采样点与残差/短时峰值。

## 3. 传播图与影响划分

有向边（配置下发方向）：

- `channel_relay`：`from_channel → to_channel`（下游通道派生/中继）；
- `subscription`：`channel → terminal`；
- `terminal_relay`：`from_terminal → to_terminal`（总线/网关中继）；
- `exhibit_dep`：`terminal → exhibit`（终端-通道组合供光，边上带 `channel_id`）。

种子集 = 变更声明涉及的目标通道与目标终端。从种子沿设备边（不含展项边）BFS 得可达
终端/通道；沿含展项边求每条展项绑定的最短路径并追加展项节点，形成 `path_text`。

- **直接受影响终端**：本身是终端目标，或订阅了直接目标通道。
- **间接受影响终端**：可达但非直接（本样本为经 `CH_A2 → CH_AUX-A → LT-A06` 的 LT-A06）。
- 展项只要存在可达绑定即受影响；`impact_class` 按是否含直接绑定标注 direct/indirect。
- 拓扑环检测覆盖 `channel_dependencies` 图与 `terminal_links` 图（DFS 三色），
  回滚依赖图单独检测；命中分别报 `E_CYCLE_TOPO` / `E_ROLLBACK_CYCLE` 并返回环路径。

## 4. 终端传播状态机

每台终端生成若干传播义务（终端级目标或其订阅通道目标；下游通道义务带 `expected_version`）。
确认时限 `deadline(T) = issued_at + confirm_timeout_periods(=3) · report_period_ticks(T)`；
过期窗 `stale_window(T) = stale_after_periods(=2) · report_period_ticks(T)`。
终端按中继拓扑序处理，以便上游状态先定。最终状态优先级：

1. `propagation_failed / FAIL_CHANNEL_MISSING`：义务通道在下发时刻无有效实例
   （目录中不存在，或 `active=false` 且 `retired_at_tick ≤ issued_at`）。判定时刻 = 下发时刻。
2. 全部义务在时限内收到版本匹配的 `applied` 确认 → `confirmed`，判定时刻 = 最早确认时刻；
   若最近回报（状态事件与确认事件的最大时刻）距评估截止超过 `stale_window`，
   改判 `stale / STALE_REPORT_EXPIRED`，判定时刻 = `最近回报 + stale_window`。
3. 评估截止早于 deadline 且仍有待定义务 → `unconfirmed / PENDING_CONFIRM`，判定时刻 = 截止时刻。
4. 时限已到且未全部确认：若存在经 `terminal_links` 可达的上游终端最终状态为
   `propagation_failed` 或 `unconfirmed` → `propagation_failed / FAIL_UPSTREAM_UNCONFIRMED`
   （判定时刻 = deadline）；否则 `propagation_failed / FAIL_CONFIRM_TIMEOUT`（判定时刻 = deadline）。
   超过时限才到达的确认记录为迟到事件，不改变超时判定。

状态迁移写入每行 `transition_log`；`checks` 给出通道可解析、上游状态、窗口是否未闭等证据。

## 5. 风险评分

对每个受影响展项的测量序列 `d_i`：

- `max_abs_rel_deviation = max |d_i|`；
- 超阈样本：`|d_i| > breach_ratio(=0.08)`；连续超阈样本按采样间隔（相邻时间差中位数）
  聚成偏离段，`breach_duration_ticks = Σ 段内样本数 × 间隔`；
- `amplitude_points = min(max_dev / amplitude_full_scale(=0.30), 1) × 50`；
- `duration_points = min(duration / duration_full_ticks(=3600), 1) × 50`；
- `risk_score = amplitude_points + duration_points`（保留 6 位小数）；
- 等级：`score ≥ high_score(=70)` → high；`≥ medium_score(=40)` → medium；否则 low。

该公式刻意让“短时巨大峰值”（采样错位）与“持续中等偏差”（终端未生效）在分项上可区分：
例如 EX-B1 单段 2 点峰值 +81.8% 但时长仅 1200 tick，得分 66.67 为中风险；
EX-A2 稳态 −10% 持续 7200 tick，得分 83.52 为高风险。

## 6. 历史统计与审批矩阵

- 筛选：`history.records` 中 `change_type` 相同且 `zone` 属于本次涉及展区
  （种子节点与可达终端/通道所在展区）。
- 池化率：`unconfirmed_rate = Σ(nonconfirm_count + failed_count) / Σ terminal_total`；
  `illuminance_deviation_rate = Σ deviated_exhibit_count / Σ affected_exhibit_count`；
  另输出分区统计与排除记录原因。
- 审批 9 条规则按严重度取最高（block > conditional_approve > approve），每条留
  `fired/evidence` 轨迹：R1 通道缺失、R2 高风险数≥3、R3 回滚不可容忍差异≥1、
  R4 历史双高且本次有失败/高风险、R5 存在高风险、R6 传播异常、R7 历史任一指标偏高、
  R8 回滚部分异常、R9 全清。结论由当前风险面、生效链、历史基线、回滚可恢复性共同决定，
  不依赖单一指标。
- 监控清单评分（0–100，阈值 `watch_score_min=20`）：状态严重度（失败 45，
  通道缺失 +10/上游 +6/超时 +4；未确认 28；过期 22；已确认 4）+ 归因暴露
  （Σ|归因值|×100，封顶 25）+ 高风险展项绑定（每个 +5）+ 回滚失败（+18）
  + 回滚残留差异（max|diff_ratio|×100，封顶 25）+ 展区历史未确认率×20；
  按分数降序、终端号升序排列，每条附中文入选理由。

## 7. 回滚模拟与基准比对

- 步骤按 `depends_on` 拓扑序执行（同层按 `step_no` 稳定）；装载阶段已校验依赖无环。
- 每绑定维护当前生效版本：初始取前向评估截止前最后一条匹配的前向 `applied` 确认版本，
  无则通道 `baseline_version`；步骤执行时在 `[at_tick, min(at_tick+timeout, horizon)]`
  内寻找版本等于 `restore_version` 的回滚 `applied` 确认：
  - 找到 → `rollback_confirmed`，版本恢复；
  - 通道在回滚时刻无效 → `rollback_failed_channel_missing`；
  - 超时无确认 → `rollback_failed_timeout`（判定时刻 `at_tick+timeout`），版本保持不变。
- 每步后用第 2 节模型对全部受影响展项计算 `predicted_lux` 与对设计/基准偏差及
  `ok/alert` 核对状态；每绑定与每终端传播状态变化写入 `state_changes`。
- 全部步骤后逐展项计算 `post_rollback_lux`，与基准快照 `baseline_lux` 比较：
  `diff_ratio = (post − baseline)/baseline`；`|diff_ratio| ≤ tolerance_ratio(=0.05)`
  为 `within_tolerance`，否则 `intolerable`。差异可归因到
  `Σ w·(e−1)` 最大的未恢复绑定（`root_terminal_id/root_channel_id`）并附传播路径。
- `first_difference` = 展项文件序中第一个 `|diff_ratio|>1e-9` 的展项；
  `first_intolerable` = 第一个不可容忍展项。
- 基准快照由 `generate._build_baseline()` 用独立 RNG 流、不注入变更目标/事件，
  仅按台账基准档位推演 6 个基线采样并给出 `baseline_lux` 结论。

## 8. 确定性

- 生成器固定种子 `20261205`；噪声使用按 `(种子, 展项)` 派生的独立 `random.Random` 流，
  调用顺序固定；场景表为仓库内常量。
- 写出统一走 `jsonio.canonical_dumps`（`ensure_ascii=False, indent=2, allow_nan=False`，
  末尾单个换行，原子 `os.replace`）；所有列表按显式键排序；报告不包含时间戳/主机/进程信息。
- `verify.py` 验证：两次生成与库内文件逐字节相同；两次评估报告逐字节相同；
  且在 CPython 3.11 与 3.14 下产物字节一致。
