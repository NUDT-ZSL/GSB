# 油气管线低比特量化推理网关离线核定内核

本项目从零实现一套仅依赖 Python 标准库、可本地重复运行的离线核定流程。它生成固定种子的管线请求与三版推理工程描述，完成 schema 归一、逐管段校准、整数定点推理、独立浮点参考、偏差判定、归因、事件闭包增量重算、精度汇总和独立验收。

## 快速运行

环境要求：Linux/WSL Ubuntu、Python 3.10 及以上，无第三方依赖。

```bash
python3 main.py all --seed 20261130 --out out
```

其他命令：

```bash
# 仅生成数据
python3 main.py generate --seed 20261130 --out out

# 读取 out/data 并执行归一、推理、归因与验收
python3 main.py audit --out out

# 重新执行全流程并验收，效果与 all 相同
python3 main.py verify --seed 20261130 --out out

# 无介质切换/校准更新事件，验证增量与全量逐请求恒等
python3 main.py all --seed 20261130 --out out_noevents --no-events

# 自动化测试
python3 -m unittest discover -s tests -v
```

命令成功时退出码为 `0`。若独立验收失败，退出码为 `1` 并打印首批失败原因。同一 `--seed`、同一选项下，数据与产物均为字节级一致；产物中不写入运行时间戳。

## 产物

`out/` 下的主要文件：

| 文件 | 内容 |
| --- | --- |
| `data/sections.json` | 管线区段清单 |
| `data/stations.json` | 站场清单 |
| `data/requests.json` | 含到达逻辑时刻、管段、介质批次、容差等级的请求流 |
| `data/inference_v1.json`、`inference_v2.json`、`inference_v3.json` | 三个独立 schema 的推理工程描述 |
| `data/calibration_sets.json` | 校准集、样本、特征分布摘要、校准批次 |
| `data/events.json` | 介质批次切换与校准样本更新事件 |
| `normalized_model.json` | 统一量化口径模型、逐字段来源矩阵、三版等价报告 |
| `normalized_fields.json` | 扁平化后的逐字段归一记录 |
| `calibration_plan.json` | 每个校准集的逐层缩放、零点、截断边界与统计来源 |
| `request_results.json` | 逐请求浮点/量化输出、逐层缩放、偏差、饱和位置与截断量 |
| `failed_requests.json` | 未达到请求容差的清单 |
| `attributions.json` | 未达标请求到校准批次、校准样本、层和管段的归因链 |
| `incremental_report.json` | 事件闭包、增量重算集合、与全量逐请求比对 |
| `accuracy_summary.json` | 按管段与容差等级汇总的达标率、最大偏差和饱和占比 |
| `diagnostics.json` | 归一、校准、推理阶段的诊断及跳过记录 |
| `verification_report.json` | 独立重算验收结果 |
| `audit_manifest.json` | 产物哈希、计数、增量一致性和验收状态 |

## 统一量化口径

三个 schema 分别使用十进制字符串、有理数和二次幂表达缩放参数，并使用对称/非对称激活描述。归一后统一为：

- 权重：8 bit、有符号 `int8`、对称量化、零点 `0`、范围 `[-127, 127]`。
- 激活：8 bit、无符号 `uint8`、非对称量化、范围 `[0, 255]`，零点按管段校准统计推导。
- 缩放：统一为 `physical_units_per_integer`，即一个整数码对应的物理量。
- 权重单位：无量纲；激活单位：层原生单位；输出：`MPa`。

`normalized_model.json.field_provenance` 对每个归一字段记录三版来源路径、原始值和变换方式。`normalized_fields.json` 同时提供便于逐项核对的扁平记录。

## 校准与推理口径

每个请求按管段与事件时刻解析校准集。对校准样本执行浮点前向，收集输入层及每一层激活值。对激活值 `v` 采用零点锚定的 min/max：

```text
zero_min = min(min(v), 0)
zero_max = max(max(v), 0)
scale    = (zero_max - zero_min) / 253
zp       = ceil(-zero_min / scale)
clip_lo  = (0   - zp) * scale
clip_hi  = (255 - zp) * scale
```

除数为 `253` 预留两个边缘码，避免 `ceil` 舍入使校准边界样本被截断。若校准样本为空，诊断为 `MISSING_CALIBRATION_SAMPLES`；若锚定区间为零，诊断为 `ZERO_SCALE`。对应校准集标记为无效，匹配请求被跳过，其他请求继续执行。

整数路径使用：

```text
acc        = bias_q + Σ w_q * (act_q - act_zero_point)
preact     = acc * input_scale * weight_scale
act_q_raw  = round_half_away(preact / act_scale) + act_zero_point
act_q      = clamp(act_q_raw, 0, 255)
dequant    = (act_q - act_zero_point) * act_scale
```

每个激活张量记录 `scale`、`zero_point`、`qmin/qmax`、`clip_lower/clip_upper`、校准统计量、取得上下界的校准样本编号，以及完整饱和位置列表。截断量按 `|raw_q - clipped_q| * scale` 计算。

浮点参考路径独立使用推理描述中的原始浮点权重和偏置，不读取整数累加结果。请求偏差定义为：

```text
output_deviation = abs(quantized_output - float_output)
tolerance_met    = output_deviation <= tolerance.max_abs_error
```

逐层最大激活偏差与最终输出偏差分别记录。未达标请求的归因优先选择截断总量最大的饱和层；无饱和时选择最大激活偏差层。

## 增量重算

事件处理采用“基线全量 + 事件闭包重算”：

1. 使用各管段初始校准集执行一次基线推理。
2. 对介质批次切换，闭包为同管段、到达时刻不早于事件时刻、且介质批次等于新批次的请求。
3. 对校准样本更新，闭包为同管段、同介质批次、到达时刻不早于事件时刻的请求。
4. 仅重算闭包，其余请求复用基线结果。
5. 将最终增量结果与按事件时间线解析校准集的全量结果逐请求深比较。

报告包含每个事件的闭包编号、重算数量、复用数量、比对结果，以及最终首个不一致请求编号和字段级成因。无事件时闭包为空，增量与全量必须完全一致。

## 精度摘要与异常

`accuracy_summary.json` 按 `section_id + tolerance_level` 及全局汇总以下指标：

- 请求数、已核定数、跳过数、达标数、未达标数。
- 达标率、平均偏差、最大输出偏差及对应请求。
- 饱和请求数、饱和率、各层饱和请求计数、总截断量。
- 建议动作：维持口径、补充校准样本/调整量化口径、补充或修复校准集。

摘要同时给出可复算公式，`verification_report.json` 会从逐请求结果重新计算并比对。

默认数据特意包含以下异常，用于验证跳过与继续执行：

- `PL-06`：校准集为空，触发 `MISSING_CALIBRATION_SAMPLES`。
- `PL-07`：管段不存在校准集，触发 `NO_CALIBRATION_SET`。
- `PL-08`：校准特征恒为零，触发 `ZERO_SCALE`。

单位冲突通过 `UNIT_CONFLICT` 诊断处理：归一阶段会跳过冲突 schema 并继续使用其余有效版本；推理阶段会跳过特征单位冲突请求；校准集特征单位冲突会把该校准集标记为无效并跳过匹配请求。测试会分别构造 `kPa` 输出单位和 `bar` 校准单位冲突。

## 独立验收

`verification_report.json` 不信任推理阶段写入的偏差结论，而是独立完成：

- 校验三版 schema 归一结果等价及字段来源存在。
- 从校准样本和浮点参考模型重新计算每层 min/max、scale、zero point 和截断边界。
- 逐请求重算浮点输出、整数码、反量化值、饱和位置、截断量。
- 重新判定容差达标与偏差，重算精度摘要。
- 校验每个归因的校准集、层、缩放、饱和与样本上下界和逐层记录一致。
- 深比较增量与全量逐请求结果，检查校准集分配一致。

验收通过的必要条件包括：三版归一等价、逐请求浮点输出一致、校准缩放独立复算一致、饱和位置一致、摘要可复算、归因一致、增量与全量逐请求一致。

