# 潜水训练路线能见度与修订失效范围推演器

本项目是一个可直接在 WSL Ubuntu 终端运行的确定性训练工程工具：

- 固定种子生成潜点地形网格、分区浑浊参数、浑浊事件表、路线分段与动作节点；
- 按深度时间计划逐时刻插值地形与浑浊场，计算浑浊浓度、衰减系数、可视距离和浑浊等级；
- 按动作朝向、参照位置与最低能见度要求判定是否放行；
- 对未达标动作分摊「浑浊不足 / 深度超限 / 朝向背向」成因；
- 将路线、浑浊参数、动作阈值修订映射为受影响分段与动作闭包；
- 对失效范围局部重算、范围外复用旧判定，并逐节点与全量重算比对；
- 输出授课用标注路线图 JSON、SVG、训练提示和失效报告。

所有样本由仓库内固定种子生成器产出，不依赖外部数据源。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-579
python3 -m pip install -r requirements.txt
python3 run.py demo --out-dir outputs
python3 -m pytest -q
```

`python3 main.py` 与 `python3 -m diveplan` 是 `run.py` 的等价入口。
不带子命令直接运行 `python3 run.py` 等价于 `python3 run.py demo`。

`demo` 会同时完成生成、全量推演、修订、失效范围核验和局部/全量一致性核验。
重复执行同一命令会得到逐字节一致的 JSON 与 SVG；输出中不写入当前时间戳。

## 命令与输出路径

| 命令 | 作用 | 默认输出 |
|---|---|---|
| `python3 run.py generate --seed 20251130 --out outputs/project.json` | 生成工程与修订条目 | `outputs/project.json`、`outputs/revisions.json` |
| `python3 run.py validate --project outputs/project.json` | 只校验工程 | stdout JSON |
| `python3 run.py simulate --project outputs/project.json --out-dir outputs/baseline` | 全量推演 | `simulation.json`、`report.json`、`route_map.json`、`route_map.svg` |
| `python3 run.py revise --project outputs/project.json --revisions outputs/revisions.json --out-dir outputs/revised` | 修订、失效映射、局部/全量核验 | `revised_project.json`、`simulation.json`、`report.json`、`route_map.json`、`route_map.svg`、`revision_report.json` |
| `python3 run.py demo --seed 20251130 --out-dir outputs` | 一键运行全部流程 | 上述文件全部写入 `outputs/`，并生成 `validation.json`、`error_codes.json`、`manifest.json` |
| `python3 run.py codes` | 打印业务错误码口径 | stdout JSON |

`outputs/` 中已经附带本次固定种子的一整套结果，可直接查看：

- `outputs/project.json`：固定种子工程；
- `outputs/revisions.json`：四条局部修订；
- `outputs/baseline/simulation.json`：逐段曲线与逐动作判定；
- `outputs/baseline/report.json`：未达标清单、成因分布与训练提示；
- `outputs/baseline/route_map.json` / `.svg`：标注路线图数据与授课图；
- `outputs/revised/revision_report.json`：每条修订影响范围、闭包、独立核验、局部/全量逐节点比对；
- `outputs/manifest.json`：文件哈希、状态与一致性摘要；
- `outputs/error_codes.json`：业务错误码机器可读口径。

## 数据模型

工程 `project.json` 的主要节点：

- `terrain.grid`：`x_m`、`y_m` 一维坐标与 `depth_m` 二维地形水深矩阵，双线性插值；
- `water`：本底浑浊、清水衰减、浑浊衰减系数、深度光照衰减、对比度阈值、浑浊等级与能见度区段；
- `turbidity.zones`：矩形浑浊区，含空间/深度范围、本底 NTU、垂向与横向梯度；
- `events`：按浑浊区生效的时间窗、额外 NTU 与倍率；
- `route.segments`：连续路线分段，每段含严格递增的 `(t_s, x_m, y_m, depth_m)` 采样点；
- `actions`：动作所属分段、计划时刻、学员朝向、参照目标绝对位置、最低能见度与最大参照夹角；
- `cause_rules`：浑浊、深度、朝向的成因边界与次要成因份额；
- `revisions`：路线分段、浑浊参数、浑浊事件、动作阈值等局部修订条目。

校验会拒绝以下情况：维度不一致、重复 id、缺失引用、深度为负/超过训练上限/超过地形水深、路线时间不单调、分段重叠或断裂、事件区间非法或同区重叠、动作时刻不在所属分段内。

## 物理口径

浑浊浓度：

```text
C = background + Σ zone_contribution
zone_contribution = clamp(base + vertical_gradient * (depth - depth_min)
                          + lateral_gradient * (x - x_min), 0, +∞)
event_contribution = zone_contribution * scale + delta_ntu
```

水体总衰减系数：

```text
K = k_clear + k_turbidity_per_ntu * C        [1/m]
```

可视距离（Beer-Lambert 对比度预算）：

```text
ln(C_ref / C_threshold) - k_light * depth
R_raw = -------------------------------------   [m]
                       K
R = clamp(R_raw, 0, max_visual_distance)
```

该式量纲为米：分子为无量纲对比度预算减去无量纲深度光照衰减，分母为 `1/m`。
固定浑浊浓度时，深度越大 `R` 不增；固定深度时，浑浊浓度越大 `K` 越大、`R` 不增。
推演同时输出解析单调性检查与逐段曲线检查，违反时返回 `DIVE-E017`。

## 事件边界口径

事件生效区间统一为 **左闭右开**：

```text
[start_s, end_s)
```

- 计划时刻恰等于 `start_s`：事件生效；
- 计划时刻恰等于 `end_s`：事件失效；
- 同一浑浊区事件不得重叠，允许前一事件 `end_s == next.start_s`。

该口径写入 `water.event_interval` 和输出文档的 `event_semantics`，固定种子工程专门在 `t=180/300/360/420s` 设置了边界动作与事件。

## 动作判定与成因

每个动作输出：

- `visual_distance_m`：该时刻、位置、深度下的环境可视距离；
- `reference_distance_m`：动作位置到参照目标的 3D 距离；
- `heading_angle_deg`：学员朝向与参照水平方位的夹角；
- `judgment_basis`：三项判定依据；
- `pass`：环境能见度达标、参照在可视距离内、参照在最大夹角内三项同时满足才为 `true`。

未达标动作分摊三类成因：

- `turbidity`：浑浊不足（浓度损失份额 / 浓度边界）；
- `depth`：深度超限（深度光照损失份额 / 深度边界）；
- `heading`：朝向背向（朝向夹角损失份额 / 夹角边界）。

当三类边界同时满足时，主因严格按 `turbidity > depth > heading` 定序，
并保留全部次要成因；其余情况按命中边界中的最大损失份额确定主因。
每条成因都保留 `losses_m`、`shares`、`boundary_flags`、阈值与观测值。

## 修订与失效闭包

修订类型：

| `type` | `target_id` | 典型 `path` |
|---|---|---|
| `route_segment` | 分段 id | `samples.2.depth_m`、`time_shift_s`、`samples` |
| `turbidity_param` | 浑浊区 id 或 `WATER` | `base_ntu`、`vertical_gradient_ntu_per_m` |
| `turbidity_event` | 事件 id | `delta_ntu`、`start_s`、`end_s` |
| `water_param` | `WATER` | `background_ntu`、衰减系数 |
| `action_threshold` | 动作 id | `min_visibility_m`、`max_reference_angle_deg` |
| `action_reference` | 动作 id | `x_m`、`y_m`、`depth_m`、`heading_deg` |

失效范围由「修订前工程 vs 修订后工程」的独立逐点差异推演得出：

- 分段受影响：路线位置/时间/深度变化，或该段采样点的浑浊、事件、衰减、可视距离发生变化；
- 动作受影响：动作位置、环境、参照、阈值或判定输入发生变化；
- 浑浊区映射：受修订直接影响的浑浊区，以及变化采样点上实际活跃的浑浊区；
- 闭包：每个受影响分段列出段内动作、其中被失效的动作；每条修订输出 `turbidity_segment_mapping`。

局部重算只重算失效分段与动作，范围外复用基线判定；随后逐动作比较
`visual_distance_m`、`pass`、主因，并逐采样点比较分段曲线。若出现分歧，
`local_vs_full.first_divergence` 给出首个节点与归因，状态写入 `DIVE-E015`。
独立核验比较声明范围与全量修订后的实际变化集合，差异写入 `DIVE-E014`。

固定种子工程的预期结果：

- 基线 10 个动作：5 达标、5 未达标；
- 四条修订后失效范围：分段 `S2, S3`，动作 `A3, A4, A5, A6, A8`；
- 局部重算与全量重算逐节点完全一致；
- 声明失效范围与独立推演完全一致。

其中 `A4` 同时触发浑浊、深度、朝向三条边界，主因为「浑浊不足」，次要成因为「深度超限、朝向背向」。

## 业务错误码

CLI 失败时向 stderr 输出统一 JSON，退出码固定为 `2`：

```json
{
  "status": "error",
  "error": {
    "code": "DIVE-E006",
    "name": "DEPTH_OUT_OF_BOUNDS",
    "message": "...",
    "details": {"depth_m": 30.0, "max_training_depth_m": 26.0}
  }
}
```

| 错误码 | 名称 | 含义 |
|---|---|---|
| `DIVE-E001` | `INPUT_UNREADABLE` | 输入文件不存在、非法 JSON 或根节点类型不符合预期 |
| `DIVE-E002` | `SCHEMA_VERSION_UNSUPPORTED` | `schema_version` 不受支持 |
| `DIVE-E003` | `DIMENSION_MISMATCH` | 地形网格、时间序列或字段维度不一致 |
| `DIVE-E004` | `MISSING_REFERENCE` | 动作、事件或修订引用不存在节点 |
| `DIVE-E005` | `DUPLICATE_ID` | 同类实体重复 id |
| `DIVE-E006` | `DEPTH_OUT_OF_BOUNDS` | 深度越界、超过地形水深或训练深度上限 |
| `DIVE-E007` | `TIME_NOT_MONOTONIC` | 路线/事件时间不严格单调 |
| `DIVE-E008` | `ROUTE_INTERVAL_INVALID` | 分段重叠、断裂或边界不连续 |
| `DIVE-E009` | `EVENT_INTERVAL_INVALID` | 事件区间非法或同区事件重叠 |
| `DIVE-E010` | `PARAMETER_OUT_OF_RANGE` | 物理参数、阈值或等级边界非法 |
| `DIVE-E011` | `ACTION_OUTSIDE_SEGMENT` | 动作时刻不在所属分段内 |
| `DIVE-E012` | `REVISION_UNKNOWN_TARGET` | 修订目标节点或路径不存在 |
| `DIVE-E013` | `REVISION_INVALID` | 修订值类型或取值使工程失去合法性 |
| `DIVE-E014` | `INVALIDATION_MISMATCH` | 声明失效范围与独立推演不相符 |
| `DIVE-E015` | `LOCAL_FULL_DIVERGENCE` | 局部重算与全量重算出现分歧 |
| `DIVE-E016` | `OUTPUT_WRITE_ERROR` | 输出目录或文件不可写 |
| `DIVE-E017` | `PHYSICS_MONOTONICITY_VIOLATION` | 可视距离单调性检查失败 |

机器可读 registry 也可用 `python3 run.py codes` 或读取 `outputs/error_codes.json`。

## 测试

```bash
python3 -m pytest -q
```

测试覆盖：固定种子确定性、维度/引用/深度/时间/事件错误码、事件左右边界、
深度与浑浊单调性、三类成因优先级、修订失效范围、局部与全量一致、SVG/报告、
CLI 端到端与逐字节复现。
