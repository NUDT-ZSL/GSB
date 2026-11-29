# 机械钟轮系交互演示推演内核

本工程把钟表轮系、擒纵振荡、观众操作、走时偏差归因和修订影响闭包放进同一条可重复运行的推演链路。入口读取演示工程与修订条目，输出：

- 逐轴累计传动比、带符号转向、转速和啮合分支；
- 摆轮周期、逐次擒纵释放记录和逐段表针快照；
- 同段内“齿轮比偏差 / 擒纵参数偏差”成因排序及闭合校验；
- 修订影响的轴、轮系分支、演示段闭包；
- 局部重算合并视图与全量重算的逐段逐轴一致性结论；
- 可直接按演示段和轴查询的本地诊断视图。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 tools/generate_project.py
python3 tools/generate_reference.py
python3 run_demo.py \
  --project data/clock_project.json \
  --revisions data/revisions.json \
  --output-dir results
```

默认无子命令时等价于 `run`。成功输出示例：

```text
status: PASS
output_dir: /path/to/project/results
consistency: PASS
```

运行验收：

```bash
python3 -m unittest discover -v
```

按段、按轴查看本地诊断：

```bash
python3 run_demo.py diagnose \
  --results-dir results \
  --segment S05 \
  --axis axis_hour

python3 run_demo.py diagnose \
  --results-dir results \
  --segment S05 \
  --axis axis_hour \
  --json
```

`diagnose` 会校验 `diagnostics.json` 中记录的结果 SHA-256，防止读取与推演结果不一致的陈旧诊断。

## 样例数据

- `data/clock_project.json`：固定种子 `20261130` 生成的演示工程。
- `data/revisions.json`：默认修订，将时轮从 120 齿恢复到设计值 144 齿，并同步调整中心距。该修订只影响 `branch_motion_works` 和 `axis_hour`。
- `data/revisions_escapement.json`：擒纵惯量、刚度修订示例，会影响全部轴的速度和后续运行段。
- `reference/independent_reference.json`：不导入推演包的独立解析参考，给出基线与修订后两组传动比、转向、释放次数和表针角度。

样例的默认局部修订结果：

- 受影响轴：`axis_hour`
- 受影响分支：`branch_motion_works`
- 受影响段：`S03` 至 `S07`
- 沿用基线段：`S01`、`S02`

## 工程结构

```text
clockwork_demo/
  parser.py       输入解析、单位归一、业务校验、修订应用
  train.py        有向轮系树、NumPy 邻接矩阵、带符号齿数比求解
  simulation.py   振荡周期、擒纵释放、操作时序、表针和偏差分摊
  revisions.py    轴—分支—段依赖闭包、局部合并
  consistency.py  局部/全量逐段逐轴比对和首个不一致定位
  diagnostics.py  与主结果同源的诊断投影和查询
  engine.py       一次性运行与结果文件写出
  cli.py          命令行入口
```

## 输入契约

### 工程文件

核心字段：

```json
{
  "schema_version": "1.0",
  "id": "clock-demo-20261130",
  "units": {
    "length": "mm",
    "angle": "deg",
    "inertia": "g_cm2",
    "stiffness": "N_mm_per_rad",
    "time": "s"
  },
  "drive_root_axis_id": "axis_barrel",
  "axes": [],
  "gears": [],
  "meshes": [],
  "escapement": {},
  "hands": [],
  "timeline": {},
  "operations": [],
  "design_reference": {}
}
```

轴条目包含 `id`、`label`、三维 `position` 和 `initial_angle`。位置必须是有限值且不同轴不得重合。齿轮条目包含 `axis_id`、正整数 `teeth`、正数 `module`。啮合边包含 `branch_id`、`driver_gear_id`、`driven_gear_id` 和 `engagement`：

- `external`：转向反转，符号为 `-1`
- `internal`：转向相同，符号为 `+1`

轮系必须是从 `drive_root_axis_id` 可达的单驱动有向树。每个非根轴最多有一条输入啮合边。啮合两侧模数必须一致。

擒纵参数：

```json
{
  "id": "esc_main",
  "axis_id": "axis_escape",
  "wheel_gear_id": "gear_escape_wheel",
  "inertia": 26.0,
  "stiffness": 0.098,
  "wheel_step_angle": 6.0,
  "releases_per_period": 2,
  "release_phases": [90.0, 270.0]
}
```

演示段按 `sequence` 排序。操作按“段序号 + 操作 `sequence`”在段边界执行，支持：

- `wind`：`amount_turns`
- `start_oscillation` / `stop_oscillation`
- `set_oscillation`：`enabled`
- `set_hands`：`target_axis_id`、`target_angle`

`design_reference.mesh_ratios` 给出每个啮合边的设计传动比；`design_reference.escapement` 给出设计擒纵参数；`design_reference.timekeeping_axis_id` 指定偏差归因与表针走时观察轴。

### 单位

输入单位统一归一为 SI 后再计算，输出转换为便于诊断的 `mm / deg / rpm / s`。

支持：

- 长度：`mm`、`cm`、`m`
- 角度：`deg`、`rad`
- 惯量：`kg_m2`、`kg_mm2`、`g_cm2`、`g_mm2`
- 刚度：`N_m_per_rad`、`N_mm_per_rad`、`mN_m_per_rad`
- 时间：`s`、`ms`、`min`

### 修订文件

```json
{
  "schema_version": "1.0",
  "project_id": "clock-demo-20261130",
  "revisions": [
    {
      "id": "REV-001",
      "order": 1,
      "target_type": "gear",
      "target_id": "gear_hour_wheel",
      "field": "teeth",
      "old_value": 120,
      "new_value": 144,
      "unit": "teeth",
      "reason": "恢复设计齿数"
    }
  ]
}
```

支持目标类型：

- `gear`：`teeth`、`module`
- `escapement`：`inertia`、`stiffness`、`wheel_step_angle`、`releases_per_period`、`release_phases`
- `axis`：`initial_angle`、`position_x`、`position_y`、`position_z`

修订按 `order` 应用。`old_value` 必须与当前工程值一致，否则以 `CW6002` 拒绝；修订后的工程会重新执行结构、单位和业务校验。基线工程另校验啮合中心距，因此允许只改齿数做影响分析；样例同时调整时轮轴位置，保持实际装配几何一致。

## 计算约定

### 传动比与转速

单级齿数比：

```text
local_ratio = driver_teeth / driven_teeth
signed_local_ratio = local_ratio * mesh_direction_sign
cumulative_ratio(child) = cumulative_ratio(parent) * signed_local_ratio
```

擒纵轮目标转速由释放频率和步进角确定：

```text
release_rate = releases_per_period / period
escape_wheel_rpm = release_rate * wheel_step_deg / 360 * 60
```

再从擒纵轴反推驱动根轴，并沿树传播：

```text
root_rpm = escape_wheel_rpm / cumulative_ratio(escape_axis)
axis_rpm = root_rpm * cumulative_ratio(axis)
```

因此，位于“根轴到擒纵轴”路径上的齿数修订会改变整条动力链速度；偏支上的齿数修订只改该偏支及其下游。

### 摆轮周期与释放

采用无阻尼扭摆模型：

```text
T = 2*pi*sqrt(inertia / stiffness)
```

每个释放相位按周期求首次跨越时刻，之后每 `T` 释放一次。每条记录包含全局/段内时间、摆轮相位、擒纵轮步进角以及释放前后擒纵轮角位置。

表针角度不直接由释放条数推算，而是由各轴 `rpm * duration` 的角位移独立累计后取模，便于发现释放计数与连续走时之间的差异。

### 拨针

拨针以目标轴的目标角度为锚点：

```text
root_delta = target_delta / cumulative_ratio(target_axis)
axis_delta = root_delta * cumulative_ratio(axis)
```

操作记录给出每根轴拨针前角度、拨针后理论角度和差值。

### 偏差归因

走时偏差以 `design_reference.timekeeping_axis_id` 的段内角位移为观察量。分摊按固定顺序计算并保证闭合：

1. `gear_ratio_mismatch`：实际齿数比 + 设计擒纵参数，与全设计参考的差。
2. `escapement_parameter`：实际总偏差减去齿轮比贡献。

输出按绝对贡献量从大到小标记 `rank`，并给出 `allocation_sum_deg`、`closure_error_deg` 和 `closed`。

### 修订闭包

- 齿数变化映射到所属啮合边、从动轴和下游子树；
- 若变化啮合边位于根轴到擒纵轴路径，则根轴转速改变，轴闭包扩展到全部轴；
- 擒纵参数变化扩展为全部轴；
- 首个发生可观察差异的演示段及其后续段为受影响段；
- 未受影响段保留基线结果，受影响段只替换受影响轴、相关表针、释放记录和归因单元。

每个输出段带 `result_origin`：

- `reused_baseline`
- `local_recomputed`

## 结果文件

`--output-dir` 默认 `results`：

- `clockwork_result.json`：局部合并主结果、轮系分析、偏差归因、修订影响、一致性结论。
- `full_recompute.json`：修订后全量重算结果。
- `local_recompute.json`：局部重算合并视图。
- `consistency.json`：逐段逐轴比对；含 `first_mismatch` 和全部 `mismatches`。
- `diagnostics.json`：按段/轴组织的诊断投影，并记录主结果 SHA-256。
- `diagnostics.txt`：人可读诊断摘要。
- `run_manifest.json`：输入/输出哈希与总体结论。

一致时：

```json
{
  "consistent": true,
  "release_approved": true,
  "conclusion": "PASS",
  "first_mismatch": null,
  "mismatches": []
}
```

不一致时，`first_mismatch` 至少包含 `segment_id`、`segment_sequence`、`axis_id`、`path`、`local` 和 `full`。

## 业务错误码

| 错误码 | 含义 |
|---|---|
| `CW0001` | 输入文件不可读或 JSON 解析失败 |
| `CW1001` | 必填字段、类型或结构错误 |
| `CW1002` | 单位缺失、不支持或与字段类别不一致 |
| `CW2001` | id 重复 |
| `CW2002` | 引用了不存在的轴、齿轮或目标 |
| `CW2003` | 轮系拓扑成环或自环 |
| `CW2004` | 存在从驱动根轴不可达的轴 |
| `CW2005` | 轴被多条啮合边驱动 |
| `CW3001` | 齿数非正整数 |
| `CW3002` | 模数非正数 |
| `CW3003` | 啮合两侧模数不一致或设计比非法 |
| `CW3004` | 啮合/传动方向非法或互相矛盾 |
| `CW3005` | 轴位置重合 |
| `CW3006` | 啮合轴中心距与节圆半径之和不一致 |
| `CW4001` | 擒纵参数或释放相位非法 |
| `CW5001` | 演示段/初始状态非法 |
| `CW5002` | 操作类型、顺序或参数非法 |
| `CW6001` | 修订条目结构或目标非法 |
| `CW6002` | 修订基线值过期 |
| `CW6003` | 修订后工程复核失败 |

校验失败时退出码为 `2`，结果文件写入 `status: "REJECTED"` 和完整 `errors`，不执行推演。

## 验收覆盖

`tests/test_acceptance.py` 覆盖：

- 独立参考中的基线/修订后传动比、转向、释放次数和三针角度；
- SI 单位归一；
- 齿数为零、拓扑成环、模数不一致、未知单位和过期修订的拒绝码；
- 偏支齿数修订的轴/分支/段闭包；
- 擒纵参数修订的全轴闭包；
- 局部/全量逐段逐轴一致性；
- 人为篡改后首个不一致段与轴的准确定位；
- 诊断结果哈希、段/轴过滤和 CLI 端到端运行。
