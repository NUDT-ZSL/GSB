# 冰川监测逐区段加权位移速率内核 — 数据契约与裁决口径（SPEC v1）

本文件是 `glacier-reduce` 交付内核与监测站数据包之间的唯一口径约定。
题面只规定了业务目标与指标界限；题面所述“由监测站在本地以文本与结构化配置文件形式提供、可重复取得”的批次包，在本交付中由固定种子生成器 `tools/gen_corpus.py` 按本契约逐字节可重复地产出（与题面“可重复取得”一致），独立参考由 `tools/reference.py` 以最直接的逐条实现给出，不链接、不调用交付内核。

## 1. 数据包布局

一个批次包是一个目录，包含：

| 文件 | 形式 | 说明 |
| --- | --- | --- |
| `config.json` | 结构化配置 | 批次号、固定种子、基准记录数/区段数、连续调用次数、阈值、各文件名 |
| `windows.json` | 结构化配置（JSON） | 观测区段时刻窗口列表 |
| `weight_rules.json` | 结构化配置（JSON） | 权重规则参数（机器可读口径） |
| `weight_rules.txt` | 文本规则说明 | 权重口径的人类可读说明，内容与 `weight_rules.json` 一致 |
| `records.jsonl` | 文本（每行一条 JSON） | 变长位移观测记录批次，行顺序即输入顺序 |
| `edge_expectations.json` | 结构化配置 | 仅 `edge` 剖面：边界/极端权重 curated 样本的生成期预期归属与高精度速率 |

生成的复核产物（不属输入）：`reference_result.json`、`assignments.jsonl`。

所有时刻均为 **Unix 纪元秒（整数，`int64`）**，不使用浮点时间，保证边界相等可精确判定。

## 2. 区段窗口与起始时刻归属规则

`windows.json`：

```json
{
  "schema": "glacier-windows-v1",
  "time_unit": "epoch_seconds",
  "boundary_rule": "half_open_[start,end)",
  "segments": [
    {"index": 0, "id": "SEC-000", "name": "第0区段", "start": 1780272000, "end": 1780396200}
  ]
}
```

归属规则（对每条记录的起始时刻 `t = record.start` 逐条执行）：

- 窗口为半开区间 `[start, end)`：`start <= t < end` 时记录进入该区段；
- `t == window.start`（落在左边界）→ 归属该窗口；
- `t == window.end`（落在右边界）→ 不归属本窗口；若相邻窗口的 `start` 恰好等于该值，则归属相邻（下一）窗口；若它是覆盖范围的最终右端点，则记为 `unassigned`（窗口外）；
- 窗口按 `start` 升序排列、互不重叠；内核加载后另建排序索引做二分定位，输出仍按 `windows.json` 原顺序；
- 任一记录至多进入一个区段；落在所有窗口之外的记录计入 `unassigned_count`，仍计入批记录条数。

该规则在 `tools/validate.py` 中对 `assignments.jsonl` 与内核 `--assignments` 输出逐行比对（`id` 与 `section_id` 逐条一致），并在 `edge_expectations.json` 中对 curated 边界样本有生成期独立预期。

## 3. 变长观测记录 schema（`records.jsonl`）

每行一个扁平 JSON 对象（允许可选字段，行长度随可选元数据与观测跨度变化，即“变长记录”）：

| 字段 | 类型 | 必填 | 含义 |
| --- | --- | --- | --- |
| `id` | string | 是 | 批次内唯一记录号 |
| `start` | int | 是 | 记录起始时刻（纪元秒），归属键 |
| `displacement_m` | number | 是 | 该次观测跨度内的总位移（米） |
| `span_s` | int | 是 | 观测跨度（秒），每条记录可变（分钟级到数十天） |
| `obs_freq` | int ≥ 0 | 是 | 野外观测频次（贡献该记录的野外观测次数） |
| `mismatch` | int ∈ {0,1} | 是 | 失配标志：0 匹配，1 失配 |
| `campaign`/`team`/`note` | string | 否 | 可变长度元数据，内核解析时跳过 |

记录级位移速率（米/天）按固定左结合表达式计算，C 与 Python 参考使用同一表达式与双精度运算顺序：

```
r_i = displacement_m * 86400.0 / span_s
```

（编译开启 `-ffp-contract=off`，不生成融合乘加；Python 与 C 均为 IEEE-754 双精度、同序运算。）

## 4. 权重口径（野外观测频次 × 失配标志）

`weight_rules.json`：

```json
{
  "schema": "glacier-weight-rules-v1",
  "rule_id": "field-freq-mismatch-v1",
  "matched_factor": 1.0,
  "mismatch_factor": 0.0,
  "min_effective_samples": 3,
  "formula": "w = obs_freq * (mismatch == 0 ? matched_factor : mismatch_factor)",
  "effective_weight_condition": "w > 0"
}
```

监测站口径（与随包 `weight_rules.txt` 一致）：

```
w_i = obs_freq_i * q_i
q_i = 1.0                       当 mismatch_i == 0（匹配）
q_i = mismatch_factor (=0.0)    当 mismatch_i == 1（失配，质量门计零）
```

- `obs_freq == 0` 的记录权重为 0（无野外观测）；`mismatch == 1` 的记录权重为 0（失配门）；两类都是“有效权重为零”样本；
- **有效记录**：已归属某区段且 `w_i > 0` 的记录；`effective_count` 即该区段有效样本计数；
- 内核严格按此加权（非等权），权重参数与最小覆盖数均从规则文件读取，不硬编码业务口径。

## 5. 逐区段归约与标记

对区段 `s`，按记录文件顺序做充分统计量归约（流式单遍，不缓存整批记录）：

```
D_s = Σ_{i∈s, w_i>0} w_i
N_s = Σ_{i∈s, w_i>0} w_i * r_i
R_s = N_s / D_s          （D_s == 0 时 rate 输出 null）
```

标记集合 `flags`（固定顺序输出全部适用标记，`status` 为按优先级的主状态）：

| 标记 | 条件 | 主状态优先级 |
| --- | --- | --- |
| `all_zero_weight`（权重全零） | `D_s == 0`（无任何正权有效记录） | 1（最高） |
| `single_effective`（仅含单条有效记录） | `effective_count == 1` | 2 |
| `insufficient_coverage`（覆盖不足） | `effective_count < min_effective_samples`（默认 3） | 3 |
| （无标记） | `effective_count >= min_effective_samples` 且 `D_s > 0` | `published` |

标记可叠加（例如单条有效同时覆盖不足）；比对时对 `flags` 集合与 `status` 做完全一致比较。

### 批切分不变性（修复“随批切分漂移”的根因）

内核每次外部调用对**整批**做全局充分统计量归约，绝不对各批速率做平均。
`glacier merge` 可将同一批按任意切分得到的分片结果（各含 `D_s`、`N_s` 与计数）按确定顺序相加后重算 `R_s` 与标记；验收中把基准批切成 8 片分别调用再合并，与整批独立参考比对，偏差界与标记必须与整批一致。

## 6. 结果 JSON（`glacier-section-result-v1`）

内核 `glacier process` 与独立参考 `tools/reference.py` 输出同一 schema（数值以 `%.17g`/Python `repr` 全精度写出）：

```json
{
  "schema": "glacier-section-result-v1",
  "batch_id": "glacier-base-v1",
  "kernel": "fast",
  "boundary_rule": "half_open_[start,end)",
  "time_unit": "epoch_seconds",
  "record_count": 100000,
  "assigned_count_total": 100000,
  "unassigned_count": 0,
  "min_effective_samples": 3,
  "sections": [
    {
      "index": 0, "id": "SEC-000", "name": "第0区段",
      "start": 1780272000, "end": 1780396200,
      "assigned_count": 1562, "effective_count": 1431,
      "sum_weight": 1284320.0, "sum_weighted_rate": 10234567.8,
      "rate_m_per_day": 7.968...,
      "flags": [], "status": "published"
    }
  ]
}
```

正确性裁决（`tools/validate.py`）：

- 逐区段 `rate_m_per_day` 相对偏差 `|c-r| / max(|r|, 1e-300) <= 1e-9`（验收内部按 ≤1e-12 留余量观察）；
- `assigned_count`、`effective_count`、`flags`、`status` 逐区段完全一致；
- 逐记录归属 `section_id` 逐条一致；
- `差异区段数 = 0`、归属错误数 = 0。

## 7. 调用审计摘要与留存限额（业务要求 7）

每次 `glacier process` 调用在计时结束后向 `--ledger` 指定的 JSONL 追加一行
`glacier-audit-v1`：

```json
{"schema":"glacier-audit-v1","seq":0,"ts_utc":"2026-12-09T18:00:00Z",
 "batch_id":"glacier-base-v1","kernel":"fast",
 "record_count":100000,"unassigned_count":0,
 "assigned_counts":{"SEC-000":1562},"effective_counts":{"SEC-000":1431},
 "elapsed_ns":21345678,"peak_rss_kb":6840,"result_sha256":"…"}
```

- 耗时只覆盖装载规则/窗口后的流式归约；外部驱动另测整进程墙钟（含启动与写出），用于分位裁决；
- `peak_rss_kb` 取自本进程 `/proc/self/status` 的 `VmHWM`；
- `--ledger-max-entries N`（默认 2048）实现批次次数限额：超过后只保留最新 N 行（临时文件 + 原子改名）；
- 同一输入重复调用时，除 `ts_utc`、`elapsed_ns` 外的字段（条数、各段计数、结果 sha256）逐字段完全一致；耗时分布由验收驱动聚合为 p50/p95/max。

## 8. 性能与资源测量口径

- 朴素基准 `--kernel naive`：与快速内核共用同一行解析与文件读取，仅把定位改为对窗口的逐条线性扫描、逐条做权重判定与标量累加（即题面“仅做逐条权重判定与累加”的朴素实现）；
- 吞吐倍数：同一机器、同一输入顺序、连续外部子进程调用（预热后取足够次数），以中位单次墙钟时间之比（同批条数相同）作为吞吐倍数主判据，并报告聚合记录/秒之比；
- 尾耗时：实测样本排序后取最近秩 p95 与最大值，裁决 `p95/median <= 2.0`、`max/median <= 4.0`；
- 内存：子进程 `VmHWM` 峰值；基准批与 4× 记录批分别测量，裁决 4× 峰值 ≤ 256 MiB（262144 KiB）且 `hwm_4x <= 1.5 * hwm_base`；
- 规模扩展：记录数与区段数同时 ×3 的 `scale3x` 包，快速内核吞吐保留率 `tp_3x / tp_base >= 0.60`（降幅 ≤ 40%），并重复正确性与归属裁决；
- 长驻泄漏探针：`glacier bench --mode fast --count 120` 在同一进程内重复整批处理，报告调用前后 `VmRSS` 与 `VmHWM`，RSS 不随调用次数单调上涨。

所有阈值在 `config.json -> thresholds` 中给出，验收脚本 `tools/acceptance.py` 读取该配置执行；`reports/acceptance.json` 记录每项闸门的实测值、限值与通过与否。
