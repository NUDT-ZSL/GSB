# ELT1 建筑能耗台账与诊断协议

本工程在题面未提供既有文本格式时定义自包含协议 `energy-ledger-text/v1`。
`src/generator.cpp` 生成符合该协议的确定性台账，`src/ledger.cpp` 解析，
`src/engine.cpp` 执行全部诊断，`tools/verify_acceptance.py` 不共享 C++ 归约代码，
直接解析原始文本和 `ground_truth.json` 做独立验收。

## 1. 文本格式

文件为 UTF-8 文本，每行一个指令或注释。空行和以 `#` 开头的行忽略。指令以 `@`
开头，后跟指令名和空格分隔的 `key=value` 属性；含空格的值可用单/双引号包裹。

### 元数据

```text
@meta schema=energy-ledger-text/v1 seed=20261211 quarter=2026Q3 \
  quarter_start=2026-07-01 period_days=92 slots_per_day=4 \
  error_model=interval_signed_coefficient \
  levels=0.005,0.010,0.020,0.040,0.060,0.080
```

误差档是绝对放大比例；每条计量登记的 `error_bias` 位于 `[-1,1]`，表示该计量点
系统性抄录误差的方向和系数。实际时段扰动为 `base_energy × level × error_bias`，
因此单时段误差不超过该档绝对值。

### 楼栋与分项

```text
@building id=B01 name=总部办公楼 floors=12
@category code=AC name=空调
@category code=LIGHT name=照明
@category code=SOCKET name=插座
@category code=ELEV name=电梯
@category code=POWER name=动力
```

解析器同时接受中文分项名和英文代码：空调/AC、照明/LIGHT、插座/SOCKET、
电梯/ELEV、动力/POWER。

### 计量登记

同一规范计量点 `meter` 可以有多个 `registration`。重复登记通常具有不同来源、
乘率、铭牌乘率和序列：

```text
@meter registration=REG-M-B01-DUP-SOCKET-A meter=M-B01-DUP-SOCKET \
  building=B01 category=SOCKET floor=10 name=旧口径登记 \
  multiplier=2 nameplate_multiplier=10 source=MANUAL shift=SHIFT_A \
  error_bias=0.24 calibrated=false

@meter registration=REG-M-B01-DUP-SOCKET-B meter=M-B01-DUP-SOCKET \
  building=B01 category=SOCKET floor=10 name=校表口径登记 \
  multiplier=10 nameplate_multiplier=10 source=REMOTE shift=SHIFT_B \
  error_bias=0.24 calibrated=true
```

### 时段读数

```text
@reading building=B01 meter=M-B01-AC-01 registration=REG-M-B01-AC-01 \
  category=AC floor=2 period=D001-P1 slot=P1 \
  start=2026-07-01T00:00 end=2026-07-01T07:00 index=0 \
  prev=1101000 reading=1101010 multiplier=20 recorded_kwh=200 \
  shift=SHIFT_C crew=CREW-B source=MANUAL quality=ok
```

字段含义：

- `prev`：上一表底值或本计费时段起始表底；
- `reading`：本时段结束表底；
- `multiplier`：CT/PT 等综合乘率；
- `recorded_kwh`：台账记录的时段用电量；
- `period`：`D<三位日序号>-P<时段序号>`，`index` 为从零开始的网格序号；
- `source=MANUAL|REMOTE|MIXED`：人工抄表或远传读数；
- `shift`/`crew`：抄录班次和班组；
- `quality`：可选质量标记。

非有限表底可写 `reading=nan`；解析器保留其非有限状态，内核必须隔离并补正，
不得在报告中输出 `NaN`/`Inf`。

### 校表对照、人工合并和跳变事件

```text
@calibration quarter=2026Q3 source=field_calibration total_kwh=...
@calibration-share category=AC share=0.399350... direction=up
@manual-merge meter=M-B01-DUP-SOCKET adopted=REG-M-B01-DUP-SOCKET-B \
  energy_kwh=71270 source=REMOTE reason=field_calibrated_nameplate...
@error-event id=EV-JUMP-POWER meter=M-B01-POWER-JUMP category=POWER \
  start_period=D060-P1 end_period=D062-P4 trigger_level=0.040 \
  magnitude_kwh=496927 direction=up correction_id=CAL-JUMP-POWER
@field-correction id=CAL-JUMP-POWER meter=M-B01-POWER-JUMP \
  start_period=D060-P1 end_period=D062-P4 measured_kwh=0 \
  adjustment_kwh=496927 source=field_calibration
```

`direction` 取 `up`、`down` 或 `flat`，表示现场校表核算给出的误差档响应方向。

## 2. 复算与一致性

内核使用 `__int128` 定点十进制解析和运算，时段电量为：

```text
E_exact = (Decimal(reading) - Decimal(prev)) * Decimal(multiplier)
```

当 `recorded_kwh` 存在且数值相等时计入精确匹配。标准语料中所有正常、回退和
冲突源记录的自身 `recorded_kwh` 均由同一公式生成，因此 `mismatches=0`。

对同一 `(building, meter, period)` 的多个来源记录：

1. 计算各来源独立时段电量；
2. 用同计量点、同时段的稳健中位数预测选择 canonical observation；
3. 以候选值相对候选中位数的最大相对偏差计算 `discrepancy_ratio`；
4. 当来源数 ≥ 2 且差异率 `> 0.002` 时输出 `SourceConflict`。

固定种子语料包含 65 个同源多记录时段，其中 43 个为实际不一致冲突、22 个为
完全一致对照；独立验收器得到召回率 1.000、对照误报 0。

## 3. 重复登记合并

按 `meter` 分组所有 `registration`。每条登记计算行数、正电量和、回退数、
恒定数、非法值数，并按以下规则评分：

- `calibrated=true`：+100；
- `multiplier` 与 `nameplate_multiplier` 精确相等：+60，否则 -40；
- 完整序列每行 +0.2，上限 +80；
- 每个回退行 -25；
- 每个非法值行 -100；
- `source=REMOTE`：+5；
- 同分时依次优先校表标记、行数、登记顺序。

选中登记后，只把该登记的规范时段纳入季度账目。报告 `merges[]` 输出唯一
用电量、采用来源、评分、全部备选登记及电量，并与 `@manual-merge` /
`ground_truth.json.manual_merges` 勾稽。

## 4. 边界形态

| 形态 | 检测 | 处置 | 报告类型 |
|---|---|---|---|
| 读数恒定 | `reading == prev` 且差值为 0，连续段 | 保留零贡献，不删点 | `CONSTANT_READING` |
| 读数回退 | `reading < prev` | 同计量点同时段有效中位数补正 | `ROLLBACK_REPAIRED` |
| 整段漏抄 | 预期网格中 ≥3 个连续 `period_index` 缺失且计量点有 ≥20 个观测 | 逐缺失时段按同时段中位数补入 | `MISSING_SEGMENT` |
| 单点计量 | 规范计量点只有一个时段组 | 保留直接复算贡献 | `SINGLE_POINT` |
| 非有限读数 | Decimal 非 finite | 隔离并以稳健中位数补正 | `NONFINITE_REPAIRED` |
| 重复登记 | 同一 meter 多个 registration | 评分合并为唯一来源 | `merges[]` |

所有补正值均为有限非负数；报告汇总阶段若仍出现非有限值会增加
`nonfinite_output_count` 并使内部检查失败。

## 5. 误差档扫描与趋势/跳变

对每个误差档重新执行：

1. 规范时段误差扰动；
2. 台账声明的局部 `ErrorEvent` 台阶；
3. 字段校表校正冲回；
4. 分项能量和占比归一；
5. 偏差、AC-LIGHT 区分度和排序计算；
6. 相邻档跳变与趋势统计。

报告 `sweeps[]` 中：

- `shares`：经校正和归一后的最终分项占比（0–1 小数）；
- `raw_shares`：校正前、含局部台阶的响应占比，用于跳变定位；
- `max_deviation_pp`：相对 `@calibration-share` 的最大绝对偏差（百分点）；
- `ac_light_gap_pp`：空调与照明占比差；
- `top_category`：最高占比分项。

跳变检测先比较 `raw_shares` 相邻档。变化绝对值 > 3 pp 时，若该档区间内存在
带 `FieldCorrection` 的 `ErrorEvent`，标记 `explained=true`，并输出事件中的
计量点和 `period_start/period_end`。最终 `shares` 若仍有 >3 pp 跳变，则计入
`unexplained_jump_count`。标准语料在 2%→4% 的 POWER 原始响应中注入一个
5.98 pp 台阶，内核定位到 `M-B01-POWER-JUMP / D060-P1..D062-P4`，经校表
校正后最终序列无大跳变。

趋势判定对每个分项计算首尾变化方向，并统计与总方向一致的相邻区间。
标准语料五个分项的 25 个相邻转换全部单调，方向与校准元数据全部一致。

## 6. 补采清单一致性

`followups[]` 包含：

- 每个数据源冲突时段；
- 每个边界事件范围；
- 每个跳变位置对应的计量点和时段范围。

每项含稳定 ID、类型、优先级、分项、计量点、起止时段、原因和关联跳变 ID。
独立验收器会检查每个跳变位置都能在 `followups` 中找到同计量点且时段区间
相交的条目，也检查每个源冲突都有对应补采项。

## 7. JSON 报告

`energy-report.json` 顶层主要字段：

```text
schema, input_path, seed, passed_internal_checks, counts,
category_order, category_names, meter_ids, recomputation, resource, metrics,
source_conflicts[], merges[], boundary_events[], trends[], sweeps[],
jumps[], followups[], diagnostics[]
```

`resource.elapsed_ms` 是内核分析耗时；`resource.peak_rss_kib` 读取 Linux
`/proc/self/status` 的 `VmHWM`。端到端墙钟由 Python 验收器另起 CLI 进程
测量，包含进程启动、文件解析、全部档位计算和 JSON 写盘。

## 8. 独立验收口径

`tools/verify_acceptance.py` 自动检查：

1. Python `Decimal` 独立复算全部带 `recorded_kwh` 的行；
2. 语料规模和报告计量点集合；
3. 源冲突召回率 ≥0.90、一致对照误报 ≤2；
4. 每档五分项偏差 ≤1.5 pp、占比和与 100% 偏差 ≤0.1 pp；
5. 最大档 AC-LIGHT 差值 ≥ 最小档差值一半，六档最高项均为 AC；
6. 方向一致且单调转换比例 ≥70%；
7. 最终 >3 pp 未解释跳变 ≤2，且所有跳变有位置和补采项；
8. 五类边界齐备且贡献有限，双删除/非有限计数为 0；
9. 重复登记人工一致率 ≥0.90；
10. 新鲜 CLI 墙钟 ≤6 s、`VmHWM ≤192 MiB`。

验收结果写入 `artifacts/runs/acceptance-report.json`，任何检查失败时进程退出码为 1。
