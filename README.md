# 花车巡游体验工程预演器

仅使用 Python 3 标准库，从固定种子生成一辆花车的巡游路线、触发点、观众密度时间片、灯光场景与车载设备能力，输出可复算的逐帧体验报告，并验证局部修订后的增量结果与全量重算完全一致。

## 快速运行

```bash
python3 run_demo.py
```

默认行为：

- 使用种子 `42` 生成工程。
- 将完整逐帧报告写入 `artifacts/demo_report.json`。
- 在 stdout 输出摘要、验收检查结果与局部修订一致性结果。

常用命令：

```bash
# 完整 JSON 直接打印到 stdout
python3 run_demo.py --print full

# 指定种子与报告路径
python3 run_demo.py --seed 7 --output artifacts/seed7.json

# 只校验生成工程
python3 -m parade_engine validate --seed 42

# 只输出局部修订与增量/全量比对
python3 -m parade_engine revisions --seed 42 --output artifacts/revisions.json

# 运行全部标准库单元测试
python3 -m unittest discover -s tests -v
```

`run_demo.py`、`python3 -m parade_engine` 和 `python3 -m parade_engine demo` 都可用。

## 逐帧语义

### 1. 里程与段归属

- 第 `f` 帧请求里程为 `f * speed_m_per_frame`。
- 每一帧的里程会映射到各巡游段的折线长度，输出全局里程、段内里程、二维坐标和段编号。
- 内部段采用 `[start_m, end_m)`。精确落在两段重合边界时归入后一段，并输出 `W_SEGMENT_BOUNDARY_OVERLAP`。
- 末段采用 `[start_m, end_m]`。精确到达终点输出 `W_ROUTE_END_BOUNDARY`。
- 请求里程越过总长时，逐帧有效里程截断到总长，并输出 `W_ROUTE_OVERSHOOT`。请求里程仍保留在 `requested_mileage_m`。

### 2. 候选事件

每个触发点有全局里程命中窗口 `[at-before, at+after]`。车辆第一次进入窗口的整数帧生成一次候选事件，避免同一触发点在窗口内反复触发。

每个候选事件包含：

- `source_trigger_id`：来源触发点编号。
- `trigger_frame`、`effective_frame`、`active_to_frame_exclusive`。
- `delay_frames`：`effective_frame - trigger_frame`。
- 触发类型、事件类型、优先级、设备、音频通道、灯组数量、灯光场景和响应区。

`empty_candidate_frames` 汇总所有未产生候选事件的帧。

### 3. 并发裁决

只有显式 `conflict_declarations` 声明冲突的事件才会互相压制；未声明冲突的事件即使同帧也允许共存。

- `higher_priority`：比较优先级，高优先级事件生效，低优先级事件被压制。
- `explicit_winner`：由冲突声明中的 `winner_trigger_id` 显式决定胜者。
- 同优先级且策略为 `higher_priority` 时报告 `E038_CONFLICT_PRIORITY_TIE`，不静默挑选。
- 每个被压制事件逐条记录 `basis_kind`、`conflict_key`、胜者/败者、双方优先级和重叠帧范围。

裁决按整数帧执行：逐帧输出 `effective_events` 与 `suppressed_events`。同一长事件可以在一段冲突帧内被压制，并在压制方结束后的后续帧恢复为生效。

### 4. 灯光投射覆盖

每个灯光场景根据灯组数量、投射角、安装高度、灯组间距和安装里程构造路面脚点：

- 单个灯组脚点半径：`height * tan(beam_angle / 2)`。
- 每个脚点用 32 边正多边形表示。
- 多个脚点先求并集，再与响应区凸多边形求交。
- 输出重叠面积、响应区面积、覆盖比例、未覆盖面积、质心距离、感知半径和错位量。
- `overlap_area_m2 == 0` 时输出 `fully_uncovered: true`。

错位量定义为：

```text
max(0, 灯光覆盖质心到响应区质心的距离 - 感知半径)
```

### 5. 设备超限

每帧只统计 `effective_events`，按设备汇总：

- 音频通道使用量与该设备 `max_audio_channels` 比较。
- 灯组使用量与该设备 `max_light_fixtures` 比较。
- 事件响应延迟 `effective_frame - trigger_frame` 与该设备 `max_response_latency_frames` 比较。

`over_limit_devices` 逐项给出通道超量、灯组超量、延迟超量、原始用量、上限和延迟依据。

### 6. 互动不可感知归因

对每个互动事件的有效区间逐帧判断。原因按照固定顺序分摊：

1. `priority_suppression`：互动事件被高优先级或显式冲突压制。
2. `response_offset`：响应区中心超出感知半径。
3. `lighting_coverage_gap`：灯光覆盖低于随观众密度调整后的门槛。

每个互动片段和每个巡游段都输出：

- 感知/不可感知帧数。
- 三类原因的 `frames`、`share` 与 `raw_severity_sum`。
- `dominant_cause`。
- `cause_order`，用于固定平局顺序。

逐帧另输出 `operator_advice`，给出 `boost_lighting`、`reposition_response_zone`、`raise_interaction_priority` 或 `hold`。

## 局部修订

修订支持：

- `trigger_update`：优先级、延迟、持续时间、设备、音频通道、灯组、场景、响应区、段内里程、命中窗口等。
- `route_update`：替换巡游段折线或修改单个折点。
- `device_update`：修改音频通道、灯组和延迟上限。
- `conflict_update`：修改冲突策略、显式胜者或声明键。
- `route_segment_remove` / `trigger_remove`：仅在没有依赖实体时允许。

影响闭包从“巡游段—触发点—设备、场景、响应区、冲突声明”出发。设备能力修订会反向扩散到所有依赖该设备的触发点；普通触发点修订不会错误扩散到同设备的无关事件。只有当触发点里程或设备能力真正改变时，才重建对应事件缓存。

每个成功修订输出：

- 受影响巡游段、触发点、设备、场景、响应区和冲突声明。
- 实际重算与缓存复用的实体。
- 受影响的逐帧增量结果。
- 全量重算结果的帧哈希。
- 逐段逐帧比对结果，包括 `match` 和第一个不一致位置 `first_mismatch`。

示例报告中的应用修订全部满足 `comparison.match == true`。

## 显式拒绝而不是静默降级

示例包含两个预期的拒绝修订：

- 删除仍有触发点依赖的巡游段：`E042_REVISION_CLIPPED`。
- 修订声明不存在的设备：`E041_REVISION_DEPENDENCY_MISSING`。

其他关键错误码包括：

- `E011_TRIGGER_OUTSIDE_SEGMENT`
- `E018_TRIGGER_UNKNOWN_DEVICE`
- `E035_CONFLICT_MISSING_DEPENDENCY`
- `E038_CONFLICT_PRIORITY_TIE`
- `E045_CONFLICT_CYCLE`
- `E048_REQUIRED_DEPENDENCY_MISSING`

完整错误码目录写入报告的 `business_error_catalog`。

## 报告结构

完整报告的主要字段：

- `project`、`project_fingerprint`、`seed`：输入工程与确定性指纹。
- `route`：速度、总长、段边界规则、段折线与各段帧范围。
- `trigger_points`、`devices`、`response_zones`、`lighting_scenes`：生成数据。
- `frames`：逐帧里程、段归属、告警、候选/生效/被压制事件、覆盖、设备用量、互动感知和操作建议。
- `empty_candidate_frames`：无候选事件帧清单。
- `adjudications`：所有并发压制裁决依据。
- `lighting_coverage_summary`：每个灯光场景的覆盖与错位结果。
- `device_over_limit_summary`：按设备汇总的超限帧范围与通道/灯组/延迟最大超量。
- `interaction_episodes`、`interaction_segments`：互动归因明细与分段汇总。
- `revisions`：局部修订、增量结果与全量比对。
- `acceptance_checks`：确定性复演、边界告警、修订一致性和拒绝错误码检查。
- `business_errors`、`warnings`、`business_error_catalog`：业务诊断。

报告不包含运行时间戳；相同种子与修订输入会产生字节稳定的帧结果。

## 工程结构

```text
run_demo.py                 可执行示例入口
parade_engine/
  models.py                 数据模型与固定归因顺序
  geometry.py               折线、凸多边形裁剪、脚点并集
  generator.py              固定种子工程生成
  validation.py             业务校验与错误码
  engine.py                 逐帧编译、裁决、覆盖、设备与互动
  revision.py               局部修订闭包、增量缓存与全量比对
  cli.py                    命令行入口
tests/test_engine.py        标准库单元测试
```

## 验收重点

运行测试会覆盖：

- 固定种子逐帧结果稳定。
- 段边界重合与路线越界告警。
- 同帧候选、显式冲突与优先级压制。
- 灯光并集/响应区重叠与完全未覆盖标记。
- 音频通道、灯组和延迟超限。
- 三类互动不可感知原因定序分摊。
- 局部修订后的增量结果逐段逐帧等于全量重算。
- 裁剪修订与缺失依赖修订返回明确业务错误码。
