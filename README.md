# 城市照明消息服务容量评估工具

本工具面向城市照明运维值班场景，在本机离线读取灯具终端上报流、实例规格、
扩容阈值和变更窗口配置，完成：

- 逐终端上报校验、重复合并、离线上报/越界记录标记与逐分钟聚合；
- 连接数、消息速率、指令下发速率三个维度的吞吐-耗时/吞吐-错误率曲线拟合；
- 分段线性 + 指数趋近模型的连续拐点、饱和点、置信区间与缺口影响判断；
- 当前负载余量、扩容触发、建议副本数、变更窗口否决与风险分级；
- 以生成器内嵌真值为基准的独立核对视图；
- 可回查的 JSON/CSV/Markdown 记录和逐裁决证据链。

运行不依赖外部网络、真实消息服务或数据库。

## 环境

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

要求 Python 3.10+，仅依赖 NumPy。当前工作区已验证 Python 3.14 与 NumPy 2.5。

## 快速运行

在项目根目录执行：

```bash
python3 -m lighting_capacity run --config config/default.json
```

首次运行会自动生成确定性样本，之后若配置指纹未变化则复用已有资料。需要重建样本时：

```bash
python3 -m lighting_capacity run --config config/default.json --regenerate
```

也可以单独生成资料或查看核对视图：

```bash
python3 -m lighting_capacity generate --config config/default.json
python3 -m lighting_capacity audit --run-dir output/gap-at-knee
```

默认输出目录为 `output/<scenario>/`。可用 `--data-dir`、`--out`、`--seed`
覆盖资料目录、输出目录和随机种子。

## 预置样本

| 配置 | 用途 | 预期验收分支 |
|---|---|---|
| `config/default.json` | 三个维度跨越饱和点；消息速率在候选拐点附近存在维度遥测缺口 | 连接数/指令速率批准扩容，消息速率低置信暂缓，风险为高 |
| `config/low-risk.json` | 无维度拐点缺口、无近期重大故障、风险边界下移 | 三维度高置信，整体风险为低 |
| `config/medium-risk.json` | 无维度拐点缺口、一条近期告警且余量落在中风险边界 | 三维度高置信，整体风险为中 |
| `config/window-closed.json` | 当前时刻不在允许变更窗口 | 已触发的扩容计划被窗口否决，不输出建议副本数 |

运行三个样本：

```bash
python3 -m lighting_capacity run --config config/default.json --regenerate
python3 -m lighting_capacity run --config config/low-risk.json --regenerate
python3 -m lighting_capacity run --config config/medium-risk.json --regenerate
python3 -m lighting_capacity run --config config/window-closed.json --regenerate
```

## 生成资料

生成器使用固定种子、固定参数和逐终端确定性随机流。相同种子与参数下，同一终端标识
产生相同记录。资料写入以下文件：

| 文件 | 内容 |
|---|---|
| `report_stream.csv` | 逐终端上报记录，包含字节数、处理耗时、连接数、指令数、状态、来源和 ingest 序号 |
| `minute_series.csv` | 按分钟聚合的独立资料，用于与原始记录派生序列交叉核对 |
| `instance_spec.json` | 实例规格、当前/最小/最大副本数、每副本容量 |
| `incidents.json` | 近期故障状态记录 |
| `ground_truth.json` | 生成器内嵌的各维度饱和点真值、真实曲线参数和分钟期望值 |
| `dimension_telemetry_gaps.json` | 仅影响指定维度的遥测缺口 |
| `config_snapshot.json` | 本次资料对应的配置快照 |
| `dataset_manifest.json` | 资料指纹与文件清单 |

样本覆盖低负载爬升、次饱和平台期、峰值平台期、整分钟断报、终端离线、恢复补传、
乱序到达、重复到达、离线上报和明显越界单条记录。

## 清洗与聚合规则

1. 必填字段缺失、时间不可解析、字节数/耗时/连接数/指令数越界的单条记录直接拒绝。
2. `event_status=offline` 的记录保留为校验证据，但不计入在线容量负载。
3. 去重键为 `(terminal_id, reported_at)`；同一终端同一秒级时刻只保留
   `ingest_sequence` 最小的一条。
4. 连接负载先在“终端-分钟”内取一次连接状态，再跨终端求和，避免同一终端多条消息
   重复放大连接数。
5. 消息速率按去重后的在线上报条数计算；指令速率按去重后的 `command_count` 求和。
6. 分钟耗时按消息数加权平均，错误率按记录错误数/记录数计算。
7. 期望窗口内没有任何有效记录的分钟标记为缺口，并形成连续缺口区间。

`validation_report.json` 同时输出全局汇总、逐终端剔除/合并条数、涉及的分钟区间、
被拒异常、离线上报、重复组、补传乱序记录，以及与提供分钟序列的交叉核对结果。

## 拟合与饱和点

每个容量维度分别拟合两条曲线：

- 吞吐-处理耗时；
- 吞吐-错误率。

模型为：

```text
x <= knee:  y = a + b * x
x >  knee:  y = a + b * knee + A * (1 - exp(-(x - knee) / tau))
```

两段在 `knee` 处共享同一函数值，因此连续衔接；斜率跳变量和左右连续值均写入曲线记录。
拟合过程对拐点做网格搜索，在每个候选拐点内部分别最小化线性段与指数段残差，并输出
SSE、RMSE、MAE、最大绝对残差、R² 与残差最大的三个负载区间。

饱和点估计使用两条曲线的主辅组合：耗时曲线权重 0.65，错误率曲线权重 0.35。
每条曲线保留斜率变化诊断值、残差拐点诊断值、主拟合拐点和剖面 SSE 置信区间。

置信判断同时考虑：

- 候选拐点是否邻近整分钟缺口或该维度专用遥测缺口；
- 95% 置信区间宽度；
- 耗时与错误率拐点一致性；
- 曲线 R²；
- 拐点两侧样本数。

若缺口落在候选拐点邻近范围，维度强制标记为 `low`，决策阶段只保留触发方向，
`suggested_replicas` 和候选副本方案均不输出。

## 余量与副本裁决

当前负载取不晚于配置 `current_time` 的最近一个有效分钟。余量公式：

```text
headroom_pct = (saturation_point - current_load) / saturation_point * 100
```

当 `headroom_pct <= headroom_trigger_pct` 时触发扩容。建议副本数按目标余量计算：

```text
required_capacity = current_load / (1 - target_headroom_pct / 100)
suggested_replicas = ceil(required_capacity / capacity_per_replica)
```

并受当前副本数、最小/最大副本数和变更窗口约束。裁决顺序为：

1. 当前负载缺失：暂缓；
2. 低置信且已触发：暂缓并禁止输出副本数；
3. 余量高于阈值：阈值否决；
4. 已触发但当前不在允许窗口或剩余时间不足：窗口否决；
5. 通过上述门槛：输出批准扩容及建议副本数。

`decisions.json` 包含逐维度当前负载、饱和点、余量、阈值、窗口、建议副本数和裁决依据，
并单列 `threshold_vetoes`、`window_vetoes`、`low_confidence_withholds`。

## 风险分级

对每个已触发维度输出高、中、低或待确认等级，风险来源包括：

- 当前余量与高/中风险边界；
- 回看窗口内故障数量及 critical 等级数量；
- 变更窗口是否开放、剩余时间；
- 饱和点估计是否低置信；
- 当前负载与故障状态记录是否齐全。

当关键输入缺失时，等级为 `pending_confirmation`，并在
`missing_input_categories` 中列出缺失类别，例如
`reliable_saturation_estimate`、`recent_incident_status_records`、`current_load`。

## 导出记录

每次运行输出：

| 文件 | 用途 |
|---|---|
| `run_manifest.json` | 运行 ID、输入指纹、曲线/裁决/风险/证据链 ID 和文件索引 |
| `validation_report.json` / `terminal_ledger.csv` | 清洗、缺口、逐终端剔除或合并清单 |
| `capacity_curves.json` / `capacity_curves.csv` | 六条曲线参数、连续性、残差、最大残差区间 |
| `saturation_points.json` | 各维度饱和点、置信区间、缺口影响与置信分支 |
| `decisions.json` / `decisions.csv` | 余量、阈值、窗口、建议副本与否决清单 |
| `risk_report.json` | 各触发裁决的风险等级、来源和缺失输入 |
| `decision_trace.json` | 逐裁决引用具体曲线 ID、饱和点、当前负载、窗口和风险 ID |
| `audit_view.json` | 以真值与配置阈值为基准的独立核对与偏差归属 |
| `summary.md` | 值班员可直接阅读的中文摘要 |

`decision_trace.json` 用于回答“为什么在此时触发、依据哪个维度的哪条曲线”：
每条记录同时给出 `decision_id`、`primary_curve_id`、饱和点、余量、阈值、
窗口判断、风险 ID 和关联文件。

## 独立核对

`audit_view.json` 不参与生产拟合，只读取生成器内嵌真值、拟合结果、配置阈值和裁决结果。
逐维度输出：

- 拟合饱和点相对真值的绝对/百分比偏差与方向；
- 拟合余量与真值余量；
- 配置阈值下的实际触发与真值触发是否一致；
- 建议副本与真值基准期望副本；
- 偏差归属：`curve_fit`、`threshold_rule` 或 `within_tolerance`；
- 裁决实际引用的曲线 ID 与决策 ID。

当实际触发与真值阈值判断不一致且配置阈值未变时，偏差归属为曲线拟合；
当真值余量本身贴近阈值边界时，同时标记阈值规则边界影响。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 越界、离线、重复、缺口、补传乱序及交叉核对；
- 曲线连续性、残差区间与六条曲线完整性；
- 默认样本跨饱和点后的裁决与低置信禁止输出副本数；
- 拐点缺口置信分支；
- 关闭变更窗口否决；
- 阈值否决；
- 高、中、低、待确认四类风险分支；
- 同种子同参数下逐终端生成一致性与持久化证据链。

当前默认样本的独立核对最大饱和点偏差约 3.6%，三个维度触发判断均与真值阈值判断一致。

