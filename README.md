# 分发实例增长归因工具

本工具用于新章节集中发布前后的离线容量排查。它从逐实例、逐度量的遥测序列估计稳健增长斜率，使用同角色横向 MAD 基线定位异常实例，关联发布/阅读状态事件，外推容量耗尽时刻，并输出与输入顺序无关的处置动作排序。

实现只使用 Python 标准库，不需要安装第三方包。时间单位为整数逻辑秒，度量值单位为整数。

## 快速开始

```bash
# 一键生成固定种子样本、分析并核对内嵌真值
python3 main.py

# 显式指定目录
python3 main.py demo \
  --seed 20261207 \
  --data-dir samples/demo \
  --report-dir reports/demo

# 只生成样本
python3 main.py generate --seed 20261207 --output-dir samples/demo

# 只分析已有样本
python3 main.py analyze \
  --input-dir samples/demo \
  --output-dir reports/demo

# 包入口也可以直接运行
python3 -m dist_growth demo
```

`demo` 默认写出 `samples/demo` 和 `reports/demo`。分析输出包括完整的 `report.json`，以及便于逐项检查的 `load_report.json`、`slopes.json`、`baselines.json`、`anomalies.json`、`event_associations.json`、`forecasts.json`、`actions.json`、`truth_validation.json` 和 `summary.txt`。

## 输入格式

默认输入目录包含 `telemetry.json`、`events.json`、`roles.json`。存在 `truth.json` 时会自动核对内嵌真值。三类数据也接受根节点直接为数组。

### telemetry.json

```json
{
  "records": [
    {
      "instance_id": "edge-07",
      "role": "edge",
      "metric": "memory",
      "timestamp": 1000000,
      "value": 6181
    },
    {
      "instance_id": "edge-07",
      "role": "edge",
      "metric": "memory",
      "timestamp": 1000060,
      "value": 6301
    }
  ]
}
```

约束：

- `instance_id`、`role` 必须是非空字符串。
- `metric` 必须是 `memory` 或 `connections`。
- `timestamp` 与 `value` 必须是整数，布尔值不算整数。
- 同一实例同一度量的采样时刻按排序后必须严格递增；重复时刻会导致该序列不进入合法序列清单，并在 `load_report.json` 输出带路径错误。
- 遥测中的实例必须能在角色声明中解析到角色，且遥测 `role` 与角色声明一致。

### events.json

```json
{
  "events": [
    {
      "event_id": "evt-001",
      "event_type": "chapter_release",
      "logical_time": 1000310,
      "instances": ["cache-01", "cache-06", "edge-01"]
    }
  ]
}
```

支持的事件类型为 `chapter_release` 与 `reading_status`。也接受 `chapter_publish`、`resource_release`、`read_status`、`reading_callback` 等别名，内部归一化。事件引用未知实例会输出 warning，不阻断合法事件。

### roles.json

```json
{
  "deviation_threshold": 3.0,
  "roles": [
    {
      "role": "edge",
      "instances": ["edge-01", "edge-02", "edge-03", "edge-07"],
      "quotas": {
        "memory": 12000,
        "connections": 1800
      },
      "deviation_threshold": 3.0
    }
  ]
}
```

- `instances` 声明该角色成员；一个实例不能同时属于多个角色。
- `quotas` 按度量给出正整数容量上界。也可用 `quota`/`capacity` 单个正整数，表示两个度量共用同一上界。
- `deviation_threshold` 用有限非负数；角色级值覆盖文件级默认值，缺省值为 `3.0`。
- 角色级配额缺失或非法时，错误项携带 `role` 和 `instance_ids`；实例归属冲突携带 `role` 和 `instance_id`。

为便于集成，装载器也接受常见字段别名，例如 `metric_type`、`sample_time`、`affected_instances`、`instanceIds` 等。报告中的字段和错误路径使用规范化名称。

## 计算口径

默认配置：

| 参数 | 默认值 | 含义 |
|---|---:|---|
| `quantile` | `0.75` | 滑动窗口分位数 |
| `window_size` | `5` | 尾部滑动窗口点数 |
| `growth_threshold_ratio` | `0.01` | 增长证据累计增量配额比例 |
| `event_pre_window_seconds` | `900` | 证据区间起点之前的关联窗 |
| `mad_scale` | `1.4826` | MAD 到稳健标准差的缩放 |
| `priority.horizon_seconds` | `3600` | 紧急性归一化与扩容规划时长 |

### 1. 稳健斜率

每个实例每个度量先按时刻排序，再构造尾部滑动窗口的线性插值分位数曲线：

```text
q[i] = quantile(values[max(0, i-window_size+1) .. i], quantile)
```

随后取分位曲线一阶差分的中位数，并除以相邻采样间隔的中位数：

```text
robust_slope = median(q[i] - q[i-1]) / median(timestamp[i] - timestamp[i-1])
```

`slopes.json` 同时保留 `slope`、`slope_per_second`、`robust_slope`、`raw_median_slope`、完整 `quantile_curve` 和计算依据。斜率确实同时依赖滑动分位聚合曲线及其差分中位数。

### 2. 增长证据区间

扫描原始相邻值，连续正增量构成候选区间。若区间累计增量严格大于 `quota * growth_threshold_ratio`，输出 `evidence_intervals`，包含起止时刻、累计增量、阈值与首次跨阈值时刻。等于阈值不算证据。

### 3. 同角色异常

每个 `role + metric` 至少需要 3 个实例。少于 3 个时输出 `sample_insufficient`，不做偏离判定。

对足够的基线：

```text
baseline = median(slopes)
MAD = median(abs(slopes - baseline))
deviation_z = (slope - baseline) / (mad_scale * MAD)
```

判定使用严格的 `deviation_z > role.deviation_threshold`，等于阈值不异常。输出同时包含稳健 `deviation_z`、线性 `deviation_multiple = slope / baseline`、MAD、阈值和边界规则。

当 `MAD=0` 且有效尺度为 0 时，正偏离视为无限稳健分数并超过任何有限非负阈值；输出 `zero_mad_rule` 说明该分支，而不产生 JSON 非标准的 Infinity。

### 4. 事件关联

对异常实例的每个证据区间，检查事件的关联实例列表，并采用闭区间：

```text
event_time ∈ [evidence_start - event_pre_window_seconds, evidence_end]
```

输出事件标识、归一化类型、事件时刻、关联度量、关系（区间内或前置窗）及相对证据起点秒数。没有任何事件命中的异常实例进入 `isolated_growth`，附带全部证据区间。

### 5. 容量耗尽外推

对异常实例的每个度量，以最新值和最新时刻为基准：

```text
predicted_time = current_timestamp + ceil((quota - current_value) / robust_slope)
```

当前值已达到或超过配额时，预测时刻取当前采样时刻。斜率非正时输出 `never_exhausted`，并记录 `remaining_capacity`。异常实例的其他度量作为 `instance_context` 一并输出，便于区分多度量占用；优先级仍只使用异常度量。

### 6. 优先级与动作

默认权重 `exhaustion=0.5`、`affected_metrics=0.25`、`event_strength=0.25`：

```text
exhaustion_urgency = horizon / (horizon + max(0, seconds_until_exhaustion))
metric_score = min(1, affected_metric_count / metric_count_scale)
event_strength = weighted_event_count / (event_strength_scale + weighted_event_count)
priority = 0.5*urgency + 0.25*metric_score + 0.25*event_strength
```

排序键为 `priority_score` 降序、`instance_id` 升序，因此在相同输入和权重下，与输入记录顺序无关且结果稳定。

默认动作策略：

- 有发布/阅读事件关联：先 `cleanup`，目标配额调整量 `0`，保留配额观察清理效果。
- 无事件关联：`expand`，目标覆盖 `current + slope * horizon` 并增加配置的配额储备比例。

动作策略与权重可通过 JSON 配置覆盖，例如：

```json
{
  "quantile": 0.9,
  "window_size": 7,
  "event_pre_window_seconds": 1200,
  "priority": {
    "weights": {
      "exhaustion": 0.6,
      "affected_metrics": 0.25,
      "event_strength": 0.15
    },
    "horizon_seconds": 7200,
    "action_policy": {
      "event_linked_action": "cleanup",
      "unlinked_action": "expand",
      "expansion_ratio": 0.15
    }
  }
}
```

```bash
python3 main.py analyze \
  --input-dir samples/demo \
  --config config.json \
  --quantile 0.8 \
  --output-dir reports/demo
```

命令行覆盖配置中的同名字段。

## 确定性生成器与真值

生成器使用内置 SplitMix64 随机状态，不依赖 Python `hash()` 或进程随机化。相同 `seed`、样本数、采样间隔和起始时刻产生逐字节一致的 JSON。默认样本包含：

- 3 个角色、20 个实例、40 条实例-度量序列；
- 3 个正常预热实例；
- 4 条精确线性已知增长序列：`edge-07.memory`、`cache-06.memory`、`cache-06.connections`、`reader-05.connections`；
- `cache-06` 与两次以上发布/阅读事件关联，`edge-07` 与 `reader-05` 为孤立增长；
- `truth.json` 内嵌每条已知增长序列的真斜率、当前值、配额、余量和耗尽时刻。

分析发现 `truth.json` 时自动输出 `truth_validation`，逐序列核对斜率、异常资格、事件关联和耗尽时刻，并检查正常预热是否误报、是否出现真值未声明的额外异常。CLI 在核对失败时退出码为 `3`；装载错误默认退出码为 `2`，可用 `--allow-partial` 或 `--ignore-truth-failure` 调整。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖同种子字节级确定性、端到端真值、输入乱序下动作稳定、阈值 strict 边界、样本不足分支、正常预热不误报、事件前置窗闭边界、永不耗尽余量、字段路径错误和 CLI 产物。

## 目录

```text
main.py                         # python3 命令行入口
dist_growth/
  cli.py                        # demo/generate/analyze 子命令
  generator.py                  # 固定种子样本与真值
  loader.py                     # 遥测、事件、角色装载校验
  analysis.py                   # 斜率、异常、事件、外推、排序
  reporter.py                   # JSON/文本报告
  models.py                     # 数据模型
  constants.py, util.py         # 默认配置与确定性工具
tests/test_dist_growth.py       # 标准库 unittest
samples/demo/                   # 默认生成样本
reports/demo/                   # 默认分析报告
```

