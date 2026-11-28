# 宠物互动教学标注工作台

一个确定性、可审计的命令行工作台，用于从宠物与主人的教学视频工程中判定互动回合。项目使用 Python 3.11、NumPy 三维向量运算与 `jsonschema` 结构校验，不依赖图形界面。

## 快速开始

```bash
uv python install 3.11
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e '.[dev]'

.venv/bin/pet-workbench validate samples/interaction_seed_20261129.json
.venv/bin/pet-workbench summary samples/interaction_seed_20261129.json
.venv/bin/pet-workbench diagnose samples/interaction_seed_20261129.json
.venv/bin/pet-workbench incremental \
  --project samples/interaction_seed_20261129.json \
  --patch samples/patch_round2.json
.venv/bin/pytest
```

固定种子样本可直接重新生成，结果逐字节稳定：

```bash
.venv/bin/pet-workbench generate \
  --seed 20261129 \
  --out /tmp/interaction.json
```

异常样本：

```bash
.venv/bin/pet-workbench validate samples/invalid_unknown_prop.json
# stderr: E_PROP_UNKNOWN, frame=30, path=events[1].prop_id

.venv/bin/pet-workbench validate samples/invalid_missing_keypoint.json
# stderr: E_KEYPOINT_MISSING, frame=40,
#         path=skeletons.pet.frames[40].keypoints.nose
```

## 工程数据

工程是单个 JSON 文件，主要字段如下：

```text
video       fps、frame_count、逐帧 timecodes_ms
camera      焦距与主点，用于把 u/v/depth 反投影为三维关键点
skeletons   pet/owner 的 joint_names 与逐帧 keypoints
props       道具标识 -> 三维 AABB（min/max）
events      gesture/snack_present/lean/avoid 等事件，含起止帧、强度
config      视线权重、趋势窗口、回应时限与摘要阈值
```

每个 `skeletons.<actor>.frames[]` 的 `frame` 必须与视频帧号一致，`timecode_ms` 必须与 `video.timecodes_ms[frame]` 对齐。每帧的关键点集合必须与声明的 `joint_names` 完全一致，不允许缺失或多余。事件引用 `prop_id` 时必须存在于 `props`。

## 判定语义

### 三维注视选择

宠物头部方向取 `nose - head_center`，身体方向取前爪中点到后爪中点。逐帧构造加权射线：

```text
direction = normalize(0.65 * head_forward + 0.35 * body_forward)
```

对每个道具 AABB 做 slab 三维射线求交，只保留前方命中。命中道具的评分：

```text
score = 0.65 * cos(head_forward, to_prop_center)
      + 0.35 * cos(body_forward, to_prop_center)
```

排序规则为评分降序、视线夹角升序、道具标识字典序升序，因此结果唯一。无命中时目标为 `null`。

### 回合状态机

- 发起：同一帧满足手势指向道具、宠物注视同一道具、与主人距离趋势下降。
- 回应：发起后 15 帧内，连续 3 帧注视目标保持该道具且距离趋势不上升。示例中回应延迟为 2 帧。
- 结束：注视目标离开该道具且距离趋势上升。
- 距离趋势：最近 3 帧位移方向的严格多数票，输出 `decreasing`、`increasing` 或 `flat`。
- 重叠候选：按发起帧更早、发起评分更高裁决。同道具重叠候选合并为同一回合链；被压制的候选仍保留在 `candidates` 中并附理由。

每个回合输出：

- `status_trajectory`：回合跨度内逐帧 `initiated` / `engaged` / `ended` 状态。
- `key_frames`：发起、回应、结束，以及注视切换、手势变化、趋势转折。
- `evidence`：面向训练员的中文判定依据。
- `merged_candidate_ids`：组成该回合链的候选来源。

### 互动质量摘要

- 回合完整度：发起、回应、结束三段是否齐全，另给出整体完成比例。
- 注视保持时长：回合跨度内 `gaze_target == 回合道具` 的帧数 × 帧时长。
- 回应延迟：`response_frame - initiation_frame` 对应的毫秒数。

固定样本在 30 fps 下的手算真值：

| 回合 | 道具 | 发起 | 回应 | 结束 | 注视保持 |
| --- | --- | ---: | ---: | ---: | ---: |
| `turn_0001` | `ball_blue` | 15 | 17 | 42 | 27 帧 = 900 ms |
| `turn_0002` | `treat_pouch` | 65 | 67 | 92 | 27 帧 = 900 ms |
| `turn_0003` | `ball_blue` | 110 | 112 | 缺失 | 40 帧 = 1333.333 ms |

整体结果：完整度 `2/3`，平均注视保持 `1044.444 ms`，平均回应延迟 `66.667 ms`。`turn_0003` 标记为缺少结束阶段。

## 增量重算

修订文件支持显式业务字段，也支持 RFC 6902 风格操作：

```json
{
  "keypoint_updates": [
    {"actor": "pet", "frame": 70, "joint": "nose", "v": 300.0}
  ],
  "event_updates": [
    {"id": "gesture_treat_r2", "start_frame": 70}
  ],
  "prop_updates": [
    {"id": "ball_blue", "min": [-1, -1, 4.8], "max": [0, 2, 5.5]}
  ]
}
```

```json
{
  "operations": [
    {"op": "replace", "path": "/events/2/start_frame", "value": 70}
  ]
}
```

引擎从变更路径反推受影响帧，并将最早受影响回合及其全部后续依赖回合作为重算后缀；更早且已闭合的回合直接复用。道具包围体变更会影响所有帧的视线命中，因此执行全局重算。

结果中的 `incremental` 字段给出：

```text
affected_frames         原始受影响帧区间
recomputed_frame_range  实际带上下文重算的帧区间
recomputed_turn_ids     被重算的回合
reused_turn_ids         直接复用的前缀回合
consistent              是否与全量重算一致
first_mismatch          首个不一致的回合、帧号、字段与两边值
```

即使增量路径只装配前缀与受影响后缀，验收时仍会执行独立的全量重算并逐回合、逐帧、逐关键帧、逐摘要字段比对。

## 命令行

```text
pet-workbench generate   --seed --frames --fps --anomaly --out
pet-workbench validate   PROJECT
pet-workbench analyze    PROJECT [--out]
pet-workbench diagnose   PROJECT [--turn] [--start-frame] [--end-frame]
pet-workbench summary    PROJECT [--json]
pet-workbench incremental --project PROJECT --patch PATCH [--out]
```

`diagnose` 仅分析并打印到标准输出，不写入或修改工程文件。错误以 JSON 输出到标准错误并返回退出码 `2`；增量一致性比对失败时 `incremental` 返回退出码 `1`。

## 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_PROP_UNKNOWN` | 事件引用了不存在的道具 |
| `E_KEYPOINT_MISSING` | 声明关节在某帧缺失 |
| `E_KEYPOINT_EXTRA` | 出现未声明关节 |
| `E_KEYPOINT_FRAME_MISSING` | 视频帧没有对应关键点帧 |
| `E_KEYPOINT_FRAME_DUPLICATE` | 关键点帧重复 |
| `E_FRAME_OUT_OF_RANGE` | 关键点帧号越界 |
| `E_TIMECODE_MISMATCH` | 关键点时间码与视频帧不对齐 |
| `E_VIDEO_TIMECODE` | 视频时间码不能由 fps 和帧号导出 |
| `E_EVENT_RANGE` | 事件起止越界或逆序 |
| `E_EVENT_DUPLICATE` | 事件标识重复 |
| `E_EVENT_PROP_REQUIRED` | 手势/零食事件缺少道具引用 |
| `E_PROP_BOUNDS` | AABB 最小值不小于最大值 |
| `E_KEYPOINT_INVALID` | 三维化参数无效 |
| `E_SCHEMA` | 工程结构不符合 JSON Schema |
| `E_PATCH_INVALID` | 局部修订路径或字段无效 |

## 项目结构

```text
src/pet_interaction/
  generator.py    固定种子工程与异常注入
  loader.py       Schema、帧/时间码、关节、事件、道具校验
  gaze.py         NumPy 三维反投影视线、评分与 AABB 求交
  analysis.py     候选状态机、重叠裁决、轨迹与关键帧
  summary.py      互动质量摘要
  incremental.py  修订应用、依赖反推、增量装配与全量比对
  diagnostics.py  纯标准输出诊断视图
  cli.py          命令行入口
samples/          固定样本、两条异常样本、增量修订样例
tests/            生成、校验、视线、回合、摘要、增量与 CLI 验收
```

