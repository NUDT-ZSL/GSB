# 向导决策模型与审计说明

本文档对应 `star_guide/model.py` 中的 `MODEL_SPEC`。所有时间差单位均为逻辑秒，所有角度单位为度。

## 1. 输入数据

### 1.1 `catalog.json`

- `constellations[]`：星座 ID、中文名、季节、代表性强度、中心赤经/赤纬。
- `stars[]`：恒星 ID、星座归属、赤经、赤纬、视星等。
- `visible_magnitude_limit`：可见星等上限，样本为 `5.0`。
- `minimum_altitude_deg`：地平高度下限，样本为 `5.0`。
- `body_association_radius_deg`：行星/月亮与星座中心的关联半径，样本为 `18.0`。

恒星缺失 `constellation` 时立即触发 `E_MISSING_MEMBERSHIP`；引用未知星座触发 `E_UNKNOWN_CONSTELLATION`。

### 1.2 `positions.json`

按 UTC 日期给出月球、水星、金星、火星、木星、土星的位置和视星等。样本覆盖 `2026-01-01` 至 `2026-12-31`，日期端点为闭区间。某步墙钟日期超出范围时触发 `E_TIME_OUT_OF_RANGE`。

### 1.3 `interactions.json`

会话字段：

- `season`
- `latitude_deg`
- `longitude_deg`
- `observation_time_utc`

交互字段：

- `logical_t_s`：相对观测开始时刻的逻辑秒数，必须非递减。
- `action`：`dwell`、`select`、`zoom`、`drag`。
- `duration_s`
- `view.ra_deg`、`view.dec_deg`、`view.fov_deg`
- `select_constellation`：点选目标，可为空。

交互时间倒序触发 `E_TIME_REVERSED`；显式点选未知星座触发 `E_UNKNOWN_CONSTELLATION`。

## 2. 当季可观测候选

对每一步的墙钟时刻和会话经纬度，计算星座中心与所有成员星的地平高度：

```
sin(h) = sin(dec) * sin(lat)
       + cos(dec) * cos(lat) * cos(H)
```

其中 `H` 为地方恒星时与赤经之差。样本使用标准库实现的 GMST 近似。

候选判定按以下顺序：

1. 星座的季节与当前季节一致；
2. 星座中心地平高度不小于 `minimum_altitude_deg`；
3. 至少两颗成员星同时满足：
   - `mag <= visible_magnitude_limit`
   - `altitude >= minimum_altitude_deg`

任一条件不满足即排除，原因写入该步 `visibility_audit[].reason`：

- `not_seasonal_representative`
- `constellation_center_below_horizon`
- `no_visible_star`
- `insufficient_visible_stars`

每一步还读取逐日位置表，把高于地平线、满足星等限制且位于星座中心关联半径内的行星/月亮记录到 `visible_bodies`。这些记录是候选可见性的补充证据，但不会让全体恒星过暗的星座绕过星等限制。

## 3. 视角目标

- `select_constellation` 非空时直接作为目标。
- 否则在视场半径 `fov_deg / 2` 内选择角距最近且不超过可见星等上限的恒星；其星座作为注视目标。
- 视场内没有可见恒星时，目标为 `null`。

## 4. 注意度与兴趣度

每个星座维护：

- `credit`：按动作权重和停留时长累积的注视信用；
- `switch_pressure`：切换进入该星座的累计频率压力。

动作权重：

| 动作 | 权重 |
| --- | ---: |
| `dwell` | 1.00 |
| `select` | 1.20 |
| `zoom` | 0.60 |
| `drag` | 0.25 |

每一步先用相邻交互逻辑时间差 `Δt = t_k - t_{k-1}` 衰减：

```
attention_factor = 0.5 ** (Δt / 120)
switch_factor    = 0.5 ** (Δt / 45)

credit[c]          *= attention_factor
switch_pressure[c] *= switch_factor
```

第一交互没有前序时刻，`Δt = 0`。快速切换会提高 `switch_pressure`：

```
若当前目标 != 上一步目标:
    switch_pressure[current] += 1
```

当前目标获得：

```
credit[current] += duration_s * action_weight
```

兴趣度：

```
interest_score[c] = 100 * (1 - exp(-(credit[c] / (1 + switch_pressure[c])) / 12))
```

每步 `attention_decay` 字段显式保留 `delta_t_s`、衰减因子、衰减前后总信用、当前目标加权增益和切换压力。`interests` 字段保留当季全部星座的信用、切换压力和兴趣度。

## 5. 警觉值与状态机

仅对当前可观测、且观众尚未实际注视的候选累积警觉值。兴趣缺口：

```
gap[c] = max(0, representative_strength[c] - interest_score[c] / 100)
```

警觉增益：

```
alert[c] += gap[c] * Δt * 0.018 * memory_multiplier
```

其中 `memory_multiplier` 在星座已进入记忆时为 `0.15`，否则为 `1.0`。

状态：

| 状态 | 中文 |
| --- | --- |
| `UNALERTED` | 未警觉 |
| `WATCHING` | 关注 |
| `PROMPTED` | 提示 |

迁移条件：

- `previous_alert < 0.30 <= alert`：`UNALERTED -> WATCHING`
- `previous_alert < 0.80 <= alert`：`WATCHING -> PROMPTED`

不在阈值跨越点不发生状态迁移。若一次大时间差同时跨过两个阈值，会记录两条同步骤迁移。每条记录含触发步骤、前后状态、前后警觉值和跨越阈值。

## 6. 提示预算、优先级与级别

样本参数：

- 总预算：3 条
- 冷却：同一会话两次提示至少间隔 25 逻辑秒
- 每步最多提示一个星座

候选进入 `PROMPTED`、尚未实际注视、尚未提示后进入待提示集合。排序键：

```
(representative_strength DESC, alert DESC, constellation_id ASC)
```

即同一时刻优先当季代表性更强者；代表性相同时优先警觉值更高者。

提示级别按预算位置渐进：

1. 前段：`light` / 轻提示
2. 接近末段：`emphasis` / 重点提示
3. 最后一条：`closing` / 收束提示

样本预算为 3，因此依次生成轻提示、重点提示、收束提示。

未出提示时写入 `deferred_prompts`：

- `budget_exhausted`：总预算已用完
- `cooldown`：仍在提示冷却期
- `same_step_priority`：同一时刻选择了更高优先级目标

预算耗尽后，待提示候选持续保留在推迟清单中，不会被删除或静默忽略。

## 7. 记忆与观测集合

两种来源写入记忆：

- `prompt`：星座实际发出提示时；
- `observed`：观众点选，或单步停留/缩放/拖拽达到至少 3 秒并形成实际注视时。

记忆记录包含首次步骤、首次来源、全部来源、最近步骤和回访次数。观众再次返回已观测星座时更新 `observed` 集合并增加回访计数。

记忆命中时：

- 不把星座移出候选集；
- 只把后续警觉增益乘以 `0.15`；
- 在每步 `memory_hits` 中输出记忆来源、首次步骤、抑制倍数和 `still_in_candidate_set=true`；
- 尚未进入记忆的当季代表星座始终使用 `1.0` 增益，不会被其他星座的记忆命中吞掉。

## 8. 覆盖与遗漏

覆盖统计按 `season|latitude` 分组，包含：

- 当季代表星座数；
- 实际出现过可观测候选的数量；
- 观众实际注视数量；
- 已提示数量；
- 观测或提示至少发生一次的覆盖数量。
- 探索率（实际注视 / 可观测候选）；
- 提示覆盖率（实际提示 / 可观测候选）；
- 综合覆盖率（观测或提示至少一次 / 可观测候选）。

可观测当季代表星座若未实际提示，进入 `unguided_representatives`；其中既未观测也未提示的子集进入 `uncovered_representatives`。原因限定为：

- `budget_exhausted`：提示预算或提示窗口不足；
- `memory_suppressed`：观众已实际注视并写入记忆，或已介绍记忆降低了警觉增长；
- `threshold_not_reached`：结束时仍未跨过提示阈值。

样本中 `AND/CAS/PEG` 因已观测而进入记忆、未再提示；`CYG/PSC` 因预算耗尽未提示。

从未成为可观测候选的星座进入 `excluded_representatives`，附带原始判定原因和最近一次证据，包括恒星高度、星等是否达标、中心高度和行星/月亮关联。

## 9. 增量重算

局部修改支持：

- `insert`
- `delete`
- `modify`（对交互对象递归合并补丁）

执行顺序按 `mutations[]` 数组顺序；`index` 是当前交互列表下标。

最早被修改的步骤之后，注意度、切换压力、警觉值、提示计数、冷却、记忆和状态都存在前向依赖。因此保守依赖区间为：

```
[earliest_affected_step, sequence_end)
```

增量路径从基线运行中该步骤前的状态快照恢复，只执行后缀，不重算前缀。随后再执行全量推演用于正确性核对。

逐步比较覆盖：

- 焦点目标
- 注意度衰减和兴趣度
- 候选警觉增益
- 状态迁移
- 提示与推迟记录
- 记忆命中与新增
- 观测集合
- 状态快照

出现任何差异时：

1. 记录首个不一致步骤和不同字段；
2. `incremental_report.json` 的 `adopted_result` 写为 `null`；
3. 写 `error.json`；
4. 以 `E_INCREMENTAL_MISMATCH` / 退出码 `20` 结束。

## 10. 独立复核

`star_guide/reference.py` 不使用引擎的注意度、警觉、提示、记忆或状态迁移函数，而是按本文档重新实现这些规则。`verify` 命令比较参考回放与 `timeline.json` 的每一步，并核对 `truth.json`：

- 当季可观测候选；
- 实际观测集合；
- 提示数量；
- 提示级别；
- 未引导代表星座。

彻底不一致时以 `E_REFERENCE_MISMATCH` / 退出码 `21` 结束。
