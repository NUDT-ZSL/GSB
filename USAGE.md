# GSB 边缘观测终端分层抽样重建内核 — 使用说明

面向“野外观测终端 → 断续链路 → 边缘汇聚节点”场景的离线重建内核：
固定种子生成含内嵌真值的五类输入，完成装载校验、逐终端逐层级事件总量重建、
链路可观测状态切分、中断缺口外推与补传诊断、观测任务迁移裁决、
链路恢复事件的作用域增量重算与全量比对，并把账目写入 SQLite 诊断视图。

仅依赖 Python 标准库（`sqlite3`/`csv`/`json`/`argparse`）与 NumPy（确定性随机生成）。
当前验证环境：Python 3.14.4 + NumPy 2.5.5 + SQLite 3.46.1。

## 一键运行

```bash
# 可选：检查/安装 NumPy
bash setup_env.sh

# 端到端：生成样本 -> 全量重建 -> 增量比对 -> SQLite 账目 -> 验收
python3 run.py
# 或
bash run.sh
```

`python3 run.py` 退出码 0 表示 16 项验收全部通过；否则为 1。
最近一次固定种子（`20261208`）基线结果：**16/16 验收通过、7/7 回归测试通过**，
裁决分布 保留 26 / 迁移 9 / 暂缓 2；28 次状态切换、8 条同时刻冲突、
26 条缺口-层级记录、5 个不可恢复区间，全部与内嵌真值一致。

## 命令行子命令

```bash
python3 -m gsb_recon generate --seed 20261208   # 只生成 data/ 输入与 ground_truth.json
python3 -m gsb_recon run                         # 等价于 run.py all（完整流水线+验收）
python3 -m gsb_recon verify                      # 重新独立执行验收核对
python3 tests/test_kernel.py                     # 7 项内核回归测试
```

## 目录与产物

- `data/`：生成器写出的确定性输入（同一 seed 字节级可复现）
  - `terminals.csv` 终端能力清单：支持层级、`capacity_units` 承载上限、
    `max_tasks` 任务上限、`report_duty` 电量策略占空比、`backfill_capacity` 逐层级补传缓冲、
    `activity_factor` 活动强度。
  - `sampling_config.csv` 分层采样配置：`task_id=终端:层级`，每任务 4 个覆盖窗口
    （全天 4×6 小时），含窗口起止、`sample_rate∈(0,1]`、`load_units`。
  - `events.csv` 测量事件日志：`event_time`（事件发生时刻）与 `arrival_time`（边缘到达时刻）。
  - `link_samples.csv` 10 分钟栅格链路采样：`available/intermittent/lost`。
  - `topology.csv` 终端无向拓扑边。
  - `seed_config.json` 种子与模型参数；`ground_truth.json` 内嵌真值（不参与判定）。
- `results/`：全部诊断产物
  - `load_errors.csv` 装载错误清单（带终端/层级/字段/错误码）。
  - `normalized_events.csv` 终端—层级—事件规范化视图（含 `window_seq`）。
  - `estimates.csv` / `window_synthesis.csv` 逐终端逐层级估计、窗口加权合成与置信区间。
  - `state_switches.csv` / `link_segments.csv` 状态切换时刻与区间到达标注。
  - `conflicts.csv` 同一时刻链路/到达冲突（链路为主）。
  - `gap_diagnostics.csv` / `unrecoverable_intervals.csv` 缺口上下界、相邻速率、
    采样率下限、补传窗口与不可恢复清单。
  - `task_decisions.csv` / `capacity_margins.csv` 逐任务裁决、候选逐项约束与承载余量。
  - `incremental_consistency.json` 事件流增量重放 vs 全量：37 层级/37 任务一致性。
  - `incremental_recovery.json` T07 `intermittent→available` 恢复事件的作用域
    `{T07}∪邻居{T01,T08,T12}` 重算与首个不一致项（本次为 CONSISTENT）。
  - `config_staleness.json` 配置 v2（`T07:L1` 窗口1 采样率 0.85→0.95）后
    旧摘要 74 行账目标记 `stale`、新摘要账目生效、采样率校验 0 差异。
  - `gsb_accounts.sqlite3` SQLite 账目库；`view_*.csv` 为诊断视图导出。
  - `verification_report.json` / `验收报告.md` 16 项验收明细。
  - `config_evolution/` 配置变更版本及其独立重算产物。

## 方法与业务要求映射

1. **装载校验**（`gsb_recon/inputs.py`）：按 `terminal_id` 对齐三输入；校验层级是否在
   能力范围、`sample_rate∈(0,1]`、窗口起止不倒置、必填字段缺失、未知终端；
   错误产出 `LoadError(source_file, terminal_id, level, field_name, code, message)`，
   错误行不进入规范化视图。生成器刻意植入 9 条坏记录，验收要求全部捕获。
2. **总量重建**（`reconstruct.py`）：有效采样率 `r_eff = sample_rate × report_duty`；
   窗口扩张 `e_w=k_w/r_eff_w`，窗口波动方差 `v_w=k_w(1-r_eff)/r_eff²`；
   样本量加权合成 `N_hat=Σ k_w/r_eff_w = K·Σ(k_w/K)(1/r_eff_w)`，
   置信区间 `N_hat ± z·sqrt(Σv_w)`（z=2.576，99%）。所有窗口 `r_eff=1` 时方差为 0，
   估计退化为精确计数（基线中 `T01:L1=1481`、`T02:L2=1040` 与真值逐事件相等）。
3. **链路状态**（`linkstate.py`）：对栅格采样游程切分得到三类区间与每次切换时刻；
   逐区间统计 `arrival_time` 落在区间内的事件数；同一采样时刻链路为 `lost` 而有事件
   到达即记冲突，状态类别以链路为准并写 `conflict_events`。
4. **缺口诊断**（`gaps.py`）：对每个失联区间×层级，取两侧最近 `available` 相邻段，
   按泊松抽稀模型估计真实强度 `λ̂=Σk_s/Σ(d_s·r_s)`（相邻段跨窗口速率不同也正确折算），
   外推缺口计数并叠加速率与泊松不确定度；上界用全窗口 `r_floor` 折算锚定；
   缺口预期样本量与终端 `backfill_capacity` 比较，输出主/次补传窗口与不可恢复上下界。
5. **任务裁决**（`tasks.py`）：任务集为全部合法 `终端:层级` 配置。触发迁移/暂缓的条件为
   存在不可恢复缺口、CI 相对半宽 > 0.25 或样本量 < 30。候选仅限拓扑邻居，须同时满足
   能力覆盖层级、目标无该层级不可恢复缺口、迁移后 `已用+load ≤ capacity_units` 且
   `任务数+1 ≤ max_tasks`；按“无失联优先、迁移后余量最大、终端号”排序选优。
   容量按任务确定性顺序做迁移记账（迁出释放、迁入预留），台账恒等式可逐任务累加复现。
6. **增量重算**（`incremental.py`）：事件流 = 每终端初始快照 + 全部状态切换；
   每事件只重算 `终端∪拓扑邻居` 的任务估计与缺口，其余键沿用；`compare_results`
   逐层级字段与逐任务 `(decision,target)` 比对，输出首个不一致项或一致性确认。
   单次恢复演示通过 SQLite `ON CONFLICT DO UPDATE ... row_version+1` 只写作用域行。
7. **确定性生成**（`generator.py`）：单一 `np.random.default_rng(seed)` 按固定顺序生成
   事件数/时刻/抽样/传输/补传，真值含精确总量、逐窗口计数、中断起止、切换、缺口与
   能力标签；验收中的可复现检查会重新生成到临时目录并逐文件比对 SHA-256。
8. **SQLite 账目**（`storage.py`）：15 张表 + 5 个视图；`config_digest` 为
   `terminals.csv + sampling_config.csv + topology.csv` 字节哈希；读取时
   `integrity_check` 比对库存每窗口采样率与当前配置；配置变更注册新摘要并把旧摘要
   估计/裁决行置 `stale`（保留不覆盖）；`v_terminal_observability`、`v_gap_diagnosis`、
   `v_task_board`、`v_unrecoverable_intervals`、`v_stale_accounts` 提供诊断视图。

## 验收口径（`gsb_recon/verify.py`）

- 固定种子重生成字节一致；9 条植入装载错误全捕获；
- 全采任务精确等于真值；27 个无不可恢复缺口任务的 99% CI 覆盖真值；
  37 个任务的缺口修正总量区间全部覆盖内嵌精确总量；
- 9 个失联区间起止、28 次状态切换、8 条冲突与真值逐一对齐；
- 26 条缺口-层级记录的计数上下界覆盖真值且不可恢复分类完全一致；
- 增量重放与全量 37 层级/37 任务零差异；T07 恢复作用域重算与 SQLite 读回均一致；
- 每条迁移满足能力/邻接/容量约束，每条暂缓确无可行候选；9 迁移目标与 2 暂缓
  与生成器内嵌剧情设计一致；SQLite 表/视图/版本递增/过期标记/摘要校验全部通过。

## 重新生成不同种子

```bash
python3 run.py --help          # run.py 透传子命令参数；all 的 --seed 见下
python3 -m gsb_recon all --seed 20261208
```

注意：更换种子会同时改变数据与内嵌真值，验收核对逻辑随之自适应；
默认种子 `20261208` 的全部结论为预先核对通过的基线。
