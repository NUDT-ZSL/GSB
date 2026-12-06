# 假肢适配训练逐时刻推演规格（可复核账目）

本系统仅使用 Python 3 标准库。所有物理量采用整数定点：全局缩放 `Q=1000`，
配置与账目里的 `*_fp` 字段均为整数定点值（力矩单位 mN·m、角度单位 mdeg、疲劳为千分比）。
例如 `torque_limit_fp=60000` 表示 60.000 N·m；`angle_delta_fp=16000` 表示每时刻 16.000°。
全部运算为整数加减与整除（向下取整），不使用浮点。

## 1. 参数文件与校验

参数目录包含三个 JSON 文件：

- `joints.json`：关节列表。每个关节有 `id`、`parent`（null 表示层级根）、
  `torque_limit_fp`（力矩上限，正整数定点，训练师可调旋钮）、
  `safety_torque_fp`（目标受力安全阈值）、`angle_min/max/init_fp`、
  `fatigue_coeff_fp`（单位疲劳对应的附加力矩系数）、`recovery_rate_fp`（无动作时刻疲劳恢复量）。
- `actions.json`：动作指令序列。字段含 `id`、`joint`（必须引用存在的关节）、
  `torque_fp`（正整数定点力矩幅值）、`torque_sign`（±1，力矩方向）、
  `angle_delta_fp`（每时刻带符号角度增量）、`start`/`duration`（生效窗口 `[start, start+duration)`）、
  `priority`（全局唯一整数，**数值越小优先级越高**）、`fatigue_gain_fp`（每执行一个实例的疲劳增量）。
- `rules.json`：`horizon`（逻辑时刻数）、`fixed_point_scale`、疲劳模型、
  `mutex_rules`（互斥规则：显式成员动作列表、`on_conflict=suppress|defer`、`max_defer`）、
  `protection_policies`（按关节派生层级 0/1/2 的保护策略）。

校验项：JSON 与字段类型；关节 id 唯一；parent 存在；沿 parent 链 DFS 检测环；
力矩上限等为真正的 int（排除 bool/float）且为正；角度区间与初值合法；
动作 id 唯一、引用关节存在、`priority` 全局唯一；动作窗口不超出 `horizon`；
互斥规则 id 唯一、成员动作存在、策略与顺延预算合法。错误进入“非法参数清单”，
存在错误时 `run` 拒绝执行（`validate` 退出码 2）。

关节层级深度由 parent 链派生：根为 L0（髋），膝为 L1，踝为 L2。

## 2. 时刻推进与状态账目

逻辑时刻 `t = 0 .. horizon-1`。每个时刻：

1. 收集候选实例：当前时刻落在动作窗口内的**自然实例** `action@t`，以及上一时刻顺延队列中的
   **重试实例** `action@origin->@t`（携带已顺延次数 `retries`）。
2. 按关节分组，组内按 `(priority, action_id, uid)` 确定性排序。
3. 互斥裁决（见第 3 节）得到本时刻通过裁决的实例集合。
4. 跨关节把通过实例按优先级统一排序，形成该时刻**唯一执行序列**（`order` 从 1 开始）。
5. 对每个关节（即使本时刻无动作）做整数记账：

   ```
   action_torque_fp   = Σ 已执行实例 torque_fp            # 同关节多动作幅值叠加
   fatigue_contrib_fp = floor(fatigue_start_fp * fatigue_coeff_fp / Q)
   demand_fp          = action_torque_fp + fatigue_contrib_fp   # 受力需求/越限判定值
   angle_raw_fp       = angle_start_fp + Σ angle_delta_fp
   angle_end_fp       = clamp(angle_raw_fp, angle_min_fp, angle_max_fp)
   applied_fp         = min(demand_fp, torque_limit_fp, 保护上限)
   有已执行实例: fatigue_end = min(max_fatigue_fp, fatigue_start + Σ fatigue_gain_fp)
   无已执行实例: fatigue_end = max(0, fatigue_start - recovery_rate_fp)
   ```

逐时刻账目（记录文件 `ticks[*].joints[*]` 与 `ledger.csv`）包含角度（含是否钳位）、
疲劳起止与阶段（accumulate/recover/steady）、动作叠加力矩、疲劳附加力矩、需求受力、
力矩上限/安全阈值、保护后实际输出与保护编码。

## 3. 冲突裁决：唯一序列、顺延与压制

按优先级升序逐个处理候选；若与**已接受**实例同属一条互斥规则的成员，则命中冲突：

- `on_conflict=suppress`：该实例本时刻 `suppressed`，不执行、不产生力矩/角度/疲劳，
  裁决依据写明规则 id、双方优先级与“高优先级优先”。
- `on_conflict=defer` 且 `retries < max_defer`：该实例 `deferred`，进入下一时刻重试队列，
  记录 `deferred_from=origin` 与顺延次数；下一时刻作为重试候选重新参与裁决。
  若再次冲突且预算耗尽，则转为 `suppressed`（依据含预算耗尽说明）。
- 无冲突：`executed`，进入唯一执行序列。

每个候选都在 `decisions`/`arbitration.csv` 留有一条裁决记录（结果、顺序、来源、依据规则、
人类可读理由）。

## 4. 越限事件、层级保护与归因

当 `demand_fp > safety_torque_fp`（严格越过安全阈值）时产生事件 `E{t:02d}-{joint}`，记录：
时刻、关节与层级、需求/安全/上限值、超出量、是否同时突破硬力矩上限、动作叠加分量、
疲劳分量与疲劳水平、来源动作清单（含顺延来源）、归因结论、触发的保护动作与保护后输出。

保护策略按关节层级选取，保护上限 `cap_mode`：

- L0 `EMERGENCY_STOP`（`zero`）：触发关节本时刻实际输出置 0（急停），冷却 0；
- L1 `LOCK_JOINT`（`hard_limit`）：输出钳到该关节 `torque_limit_fp`，并记录锁定冷却；
- L2 `CLAMP_JOINT`（`safety_limit`）：输出钳到 `safety_torque_fp`，短时冷却；
- 冷却期内同一策略继续作为输出上限并在账目标记 `protection_active`。

归因采用**反事实分解**（可复核）：

- 若存在单个已执行动作 `torque_fp > safety`：`action_setting_over_limit`
  （某动作力矩设定本身越限，给出 `culprit_action_id`）；
- 否则若去掉疲劳后动作叠加值 `action_torque ≤ safety < demand`：疲劳是越限的边际原因，
  单动作来源记 `fatigue_assisted`，多动作来源记 `overlay_plus_fatigue`；
- 否则若 ≥2 个动作叠加且每个单动作都不越限：`multi_action_overlay`（叠加冲突所致，
  疲劳份额作为加重因素量化给出 `fatigue_share_bp`）；
- 无动作而越限：`fatigue_only`。

内置样本的预期结论：t=4–7 膝为 `multi_action_overlay`（蹲起+踏步叠加，单动作均低于
46 N·m 安全阈值）；t=14–15 踝为 `fatigue_assisted`（连续踏步疲劳把 18 N·m 动作推过
24 N·m）；t=19 髋为 `action_setting_over_limit` 并触发 L0 急停。

## 5. 参数修订、依赖闭包与局部重算

修订 `joint:<J>:torque_limit_fp` 后构建动作依赖闭包：

1. 直接依赖：所有 `joint == J` 的动作；
2. 规则依赖：与闭包动作同属一条 `mutex_rules` 的其它动作；
3. 时刻展开：闭包动作的自然窗口时刻集合 `action_closure_ticks`，最早时刻 `t0`。

由于角度/疲劳/保护锁存/顺延队列沿时刻递推，实际重放区间为 `[t0, horizon)`
（时间展开闭包）。局部重算把基线账目 `t0-1` 的关节状态与 `runtime` 快照
（顺延队列、保护到期表）恢复为边界，仅重放该区间；`t<t0` 前缀沿用基线
（新上限在该前缀不参与任何计算）。输出 `revision_report.json` 含闭包动作、
每条受影响时刻及原因、重算集合。

## 6. 局部 vs 全量比对

`compare_accounts` 对局部结果与“修订后全量重算”逐时刻、逐关节比较 7 个状态字段
（角度、疲劳、动作力矩、疲劳附加、需求、实际输出、保护编码）以及事件签名；
返回一致性结论、分歧数、**首个分歧时刻/关节/字段**与中文因果说明
（定位该时刻生效动作、优先级、顺延来源与疲劳积累/恢复阶段）。
验收路径下结论必须为 `consistent=true, diff_count=0`。

## 7. 确定性样本生成器

`python3 generate_sample.py --seed <整数> --out <目录>` 使用纯整数 LCG
（MMIX 常数，`state>>32` 取数）按固定配方生成三个参数文件、独立参考真值
`truth.json`（由 `truth_ref.py` 过程式独立实现产出）与 `manifest.json`
（文件 sha256 与场景契约核对）。同一种子重复生成的全部产物逐字节相同
（文件不含时间戳/绝对路径）。样本内置越限叠加、疲劳临界、互斥压制/顺延、
L0 急停、角度钳位等情形，`manifest.contract_passed` 必须为真。

## 8. 记录文件与重启续算

`run --output <path>/record.json` 写入完整记录（结构摘要、逐时刻账目、唯一执行序列、
裁决日志、事件、配置指纹），并在同目录导出 `ledger.csv`、`events.csv`、
`arbitration.csv`；每个时刻完成后原子写 `<record>.checkpoint.json`，内含最后完整时刻、
关节状态、保护表、顺延队列与已产生账目。`run --resume --output <同一记录>`
从检查点 `last_complete_tick+1` 续算，最终账目与一次性全量重放逐时刻、逐关节相等
（`tests/test_core_model.py::CheckpointResumeTests` 与验收 C07 覆盖）。

## 常用命令

```bash
bash run_acceptance.sh                 # 一键全量验收（测试+流程+报告）
python3 -m prosthetic_train.cli validate --config params
python3 generate_sample.py --seed 20261206 --out samples/seed_20261206
python3 -m prosthetic_train.cli run --config params --output records/canonical/record.json
python3 -m prosthetic_train.cli report --record records/canonical/record.json
python3 -m prosthetic_train.cli verify-truth --truth samples/seed_20261206/truth.json \
    --record records/sample/record.json
python3 -m prosthetic_train.cli revise --config samples/seed_20261206 --joint knee \
    --limit-fp 48000 --baseline records/sample/record.json --out-dir records/revise_sample
python3 -m unittest discover -s tests -v
python3 scripts/acceptance_checks.py
```
