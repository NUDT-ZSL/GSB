# 天文馆夜间观星导览推演内核

这是一个只使用 Python 标准库的确定性推演项目。它按固定种子生成站点工程、天体目录、时刻表、步行耗时与观众操作序列，并逐步计算观众所在站点、观测时刻、天体地平坐标、望远镜指向偏差、可见性、时序可行性和失败归因。

项目同时执行一次“策划修改后的全量重算”和一次“只重算依赖闭包的增量重算”，逐站点逐字段比对，报告是否一致以及首个不一致站点。

## 快速开始

```bash
python3 main.py --seed 20261130 --out outputs/seed_20261130
```

默认行为等价于：

```bash
python3 main.py
```

默认输出目录为 `outputs/seed_<seed>`。程序成功运行后会打印基线完成性、受影响站点闭包、复用/重算步骤和增量审计结果。

常用参数：

```text
--seed N              固定随机种子，默认 20261130
--out DIR             输出目录
--input FILE          读取已有场景 JSON，而不是生成新样本
--modify-station ID   覆盖策划修改站点
--modify-field FIELD  修改字段：base_azimuth_deg / open_minute / close_minute 等
--modify-delta N      角度修改用度，时段修改用分钟
--quiet               只保留必要输出
```

示例：把山脊点开放时刻推迟 10 分钟并审计：

```bash
python3 main.py --seed 20261130 \
  --modify-station RIDGE-C \
  --modify-field open_minute \
  --modify-delta 10 \
  --out outputs/schedule-change
```

## 依赖与结构

运行环境为 Python 3，核心算法只使用 `math`、`json`、`random`。命令行和文件落盘另外只使用标准库 `sys`、`os`；没有第三方包，也不调用外部服务。

```text
main.py                         程序入口
observatory/astronomy.py        UTC/恒星时、赤道—地平坐标、可见阈值
observatory/simulator.py        操作推进、视场判定、归因、站点汇总
observatory/generator.py        固定种子样本生成
observatory/incremental.py      修改应用、依赖闭包、全量/增量比对
observatory/reporting.py        结构化 JSON 与文本报告
observatory/cli.py              CLI 与输出编排
tests/test_observatory.py       标准库 unittest 验收测试
```

## 输入模型

生成的 `input.json` 包含以下字段：

- `stations`：站点编号、名称、类型、基准方位角、基准地平高度角、望远镜视场半角、必需目标。
- `catalog`：目标天体编号、赤经 `ra_deg`/`ra_hours`、赤纬 `dec_deg`、视星等、星座。
- `timetable`：各站开放/关闭分钟、纬度、经度、依赖站点。
- `walk_times`：站点间有向步行耗时。
- `initial_state`：初始站点与本地时刻（午夜后的分钟）。
- `actions`：操作序列，支持 `walk`、`turn`、`observe`。
- `modification`：一次策划修改，包含站点、字段、增量与新值。

时间统一使用“本地民用日午夜后的分钟”，例如 `18:30` 为 `1110`。经纬度采用东经/北纬为正。

## 推演规则

### 1. 操作推进

- `walk`：校验起点是否为当前站点、终点是否存在、步行耗时是否存在；到达后写入当前站点和时刻。
- `turn`：校验目标站点是否为当前站点；把方位和高度转向增量累加到观众实际指向。
- `observe`：校验站点和天体；按当前时刻计算天体位置、可见性、视场误差和命中。
- 未定义站点、未定义天体、未定义步行路径、操作指向非当前站点、未知操作类型都会产生步骤级 `error`；该步 `advanced=false`，不改变状态，后续步骤仍可继续执行。

### 2. 时刻与开放窗口

步行到达时刻为出发时刻加步行耗时。若早于开放时间，则等待到开放时刻；等待时长超过开放窗口长度时产生 `wait_exceeds_window` 时间冲突。若到达晚于关闭时间，则产生 `late_arrival`，时间差额为 `arrival - close`。

观测时若当前时刻晚于关闭时刻，则产生 `late_observation`。所有差额都保留分钟原值，并在轨迹和报告中输出。

### 3. 天体地平坐标

本地时刻先按 `utc_offset_hours` 转为 UTC，再计算儒略日和格林尼治平恒星时：

```text
JD = GregorianToJD(local_minute - utc_offset)
GMST = 280.46061837 + 360.98564736629 * (JD - 2451545.0) + ...
LST = GMST + longitude
```

由赤经、赤纬、纬度和地方恒星时计算：

```text
sin(alt) = sin(dec) sin(lat) + cos(dec) cos(lat) cos(LST - RA)
az = atan2(-cos(dec) sin(H), sin(dec) cos(lat) - cos(dec) sin(lat) cos(H))
```

方位角以正北为 0°、顺时针增加。方位偏差使用最短有向角差，范围 `[-180, 180)`。

可见阈值由视星等生成：

```text
threshold_altitude = min(80, max(5, 10 + 3 * magnitude))
visible = altitude >= threshold_altitude
```

不可见步骤会输出 `altitude_basis`，包含实际高度、阈值、差额、星等和可读说明。

### 4. 视场命中

实际指向为：

```text
pointing_az = station.base_azimuth + cumulative_turn_az
pointing_alt = station.base_altitude + cumulative_turn_alt
```

命中要求：

```text
abs(target_az - pointing_az) <= fov_half_angle
and
abs(target_alt - pointing_alt) <= fov_half_angle
```

否则记录 `azimuth`、`altitude` 或两个超界分量，并给出带符号误差。命中还要求该时刻处于站点窗口且天体可见。

### 5. 互斥归因与复合阻断

每个失败步骤只产生一个主归因，同时保留去重后的候选类别。优先级固定为：

```text
时序冲突 > 天体不可见 > 视场偏离
```

例如某一步同时晚于关闭时刻、天体低于阈值且指向超界，仍只输出主归因 `time_conflict`，候选列表为 `time_conflict / invisible / field_miss`。站点阻断分为：

- `single`：只有一个失败类别，且没有单步多重候选冲突。
- `composite`：存在单步归因冲突，或多个失败类别共同阻断。`composite_cause` 会说明是 `same_step_attribution_conflict` 还是 `multiple_failure_categories`。

## 样本验收结果

默认种子 `20261130` 的基线轨迹：

| 步骤 | 操作 | 站点 | 时刻 | 结果 |
|---:|---|---|---|---|
| 1 | turn | DOME-A | 18:30 | ok |
| 2 | observe T01 | DOME-A | 18:30 | hit |
| 3 | walk | PLAZA-B | 19:10 | ok（等待 20 分钟） |
| 4 | observe T02 | PLAZA-B | 19:10 | invisible |
| 5 | walk | RIDGE-C | 20:30 | time_conflict（等待超窗 10 分钟） |
| 6 | turn | RIDGE-C | 20:30 | ok |
| 7 | observe T03 | RIDGE-C | 20:30 | field_miss（方位、高度均超界） |
| 8 | walk | GARDEN-D | 21:45 | time_conflict（晚到 15 分钟） |
| 9 | observe T04 | GARDEN-D | 21:45 | time_conflict（同时有另外两类候选） |
| 10 | walk | TERRACE-E | 22:00 | ok |
| 11 | observe T05 | TERRACE-E | 22:00 | hit |

基线整体不可完成，阻断站点为 `PLAZA-B`、`RIDGE-C`、`GARDEN-D`。其中 `PLAZA-B` 是单一归因阻断，`RIDGE-C` 是多步骤多类别复合阻断，`GARDEN-D` 是同一步归因冲突导致的复合阻断。

默认修改把 `RIDGE-C` 基准方位向东调整。朝向修改不改变步行与等待时间，因此使用“本站点局部闭包”：

```text
affected_stations = [RIDGE-C]
```

增量执行复用步骤 `1,2,3,4,8,9,10,11`，只重算 `RIDGE-C` 上的步骤 `5,6,7`。如果改为修改开放时段，则沿时间依赖闭包传播：

```text
RIDGE-C -> GARDEN-D -> TERRACE-E
```

全量与增量对 5 个站点逐字段比对一致，`first_inconsistent_station` 为 `null`。不一致定位器也有测试覆盖：篡改任一站点字段后会报告按站点顺序出现的首个不一致站点与字段。

## 输出文件

| 文件 | 内容 |
|---|---|
| `input.json` | 完整确定性输入 |
| `stations.json` | 站点工程 |
| `catalog.json` | 天体目录 |
| `timetable.json` | 时刻表与依赖 |
| `walk_times.json` | 步行耗时 |
| `operations.json` | 观众操作序列 |
| `modified_input.json` | 应用策划修改后的输入 |
| `trajectory.json` | 基线逐步骤站点、时刻、指向、判定 |
| `summary.json` | 站点完成情况、整体阻断、失败与错误 |
| `attribution.json` | 三类归因与阻断详情 |
| `incremental_report.json` | 依赖闭包、复用/重算步骤、逐站点逐字段一致性 |
| `modified_full_trajectory.json` | 修改后全量重算轨迹 |
| `modified_incremental_trajectory.json` | 修改后增量重算轨迹 |
| `result.json` | 输入、基线、修改后全量/增量与审计的组合结果 |
| `report.txt` | 可人工复核的中文报告 |

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖坐标往返、可见阈值、确定性生成、逐步时刻、三类失败、视场双分量、归因去重、复合阻断、错误步不推进、依赖闭包、增量复用、逐字段一致性、首个不一致定位，以及 CLI 产物落盘。
