# 露营装备教学课件可见性工程

本项目读取固定种子生成的露营教学工程 JSON，完成：

- 工程结构与几何自洽性校验；
- 按步骤时长权重生成整数帧教学时段与时长预算判定；
- 地形高度场、装备三角网格、障碍物三角网格的精确射线求交；
- 逐步骤、逐机位、逐帧的手部轨迹与操作区可见性判定；
- 遮挡成因与超时成因的定序分摊；
- 学员手臂可达与装备握持关系检查；
- 动作时长、装备位姿、机位参数修订的依赖闭包与增量重算；
- 增量结果与全量结果的逐项一致性比对。

所有样本由 `camp_teaching.sample.generate_project()` 的固定种子生成，不依赖网络或外部数据。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 -m camp_teaching generate-sample
python3 -m camp_teaching validate --project data/camp_teaching_project.json
python3 -m camp_teaching frames --project data/camp_teaching_project.json
python3 -m camp_teaching visibility --project data/camp_teaching_project.json
python3 -m camp_teaching evaluate --project data/camp_teaching_project.json
```

所有命令只向标准输出打印 JSON。成功退出码为 `0`，校验失败或业务失败为 `2`。

也可以用 `python3 main.py ...` 或安装后使用 `camp-teaching ...`。

## 固定样本

```bash
python3 -m camp_teaching generate-sample
```

默认生成：

- `data/camp_teaching_project.json`：固定种子 `20261130` 的教学工程；
- `data/camp_teaching_revisions.json`：同时包含时长、装备位姿和机位修订；
- `data/revisions/duration_only.json`：仅时长修订；
- `data/revisions/equipment_pose_only.json`：仅装备位姿修订；
- `data/revisions/camera_only.json`：仅机位修订。

生成器使用 NumPy 固定 RNG，重复运行得到相同工程。

## 输入格式

根对象关键字段：

```json
{
  "schema_version": 1,
  "project_id": "camp-teaching-seed-20261130",
  "seed": 20261130,
  "fps": 30,
  "action_range": {"start_seconds": 0.0, "end_seconds": 14.0},
  "thresholds": {
    "visible_frame_ratio": 0.8,
    "partial_frame_ratio": 0.2,
    "ray_epsilon": 1e-6,
    "reach_tolerance_m": 1e-5,
    "bounds_tolerance_m": 1e-3
  },
  "terrain": {
    "origin": [-6.0, 0.0, -5.0],
    "cell_size": [1.0, 1.0],
    "heights": [[0.5, 0.6], [0.7, 0.8]],
    "diagonal": "p00_p11"
  },
  "equipment": [],
  "obstacles": [],
  "steps": [],
  "cameras": []
}
```

### 地形

`heights[row][column]` 是规则高度场；`origin` 是世界坐标原点，`cell_size` 是 X、Z 方向格距。每个栅格沿 `diagonal` 指定的对角线拆成两个三角形，遮挡求交与高度查询使用同一套三角化规则。

### 装备与障碍物

装备类别为 `tent_body`、`support_pole`、`sleeping_bag`、`stove`。每条记录包含：

- `mesh.vertices`、`mesh.triangles`：局部三角网格；
- `pose.position`、`pose.rotation_deg`：世界位姿，旋转顺序为 `Rz * Ry * Rx`；
- `bounds.min`、`bounds.max`：包围盒；
- `bounds_space`：`local` 或 `world`，用于校验包围盒与网格是否一致；
- `grip_points`：装备局部握持点；
- `blocks_view`：是否作为视线阻挡体。未提供时帐篷本体与支架杆默认为 `true`。

障碍物使用 `obstacle_id` 与类别 `tree_rock_obstacle`，网格字段与装备相同。

### 教学步骤

每一步提供 `step_id`、标题、`duration_seconds` 或 `duration_weight`、`budget_seconds`、手部轨迹和操作点：

```json
{
  "step_id": 4,
  "duration_seconds": 3.2,
  "budget_seconds": 3.0,
  "equipment_id": "stove_a",
  "hand_trajectory": [
    {"time_ratio": 0.0, "position": [-0.55, 1.0, -0.2]},
    {"time_ratio": 1.0, "position": [-1.08, 0.62, -0.42]}
  ],
  "operation_points": [
    {"equipment_id": "stove_a", "local_position": [0.18, 0.1, 0.0]}
  ],
  "grip_time_ratio": 1.0
}
```

若所有步骤都使用 `duration_weight`，则按权重分配 `action_range` 的总时长。若提供 `start_seconds`，步骤仍必须按顺序单调且不重叠。

### 机位

```json
{
  "camera_id": "cam_side",
  "position": [-2.9, 1.45, -3.0],
  "target": [0.2, 1.05, 0.2],
  "up": [0.0, 1.0, 0.0],
  "fov_deg": 72.0,
  "aspect": 1.7777777778,
  "student_pose": {
    "reach_origin": [-0.65, 1.1, -0.9],
    "arm_reach_m": 0.9,
    "grip_reach_m": 0.13
  }
}
```

`fov_deg` 是垂直视场角，必须位于 `(0, 180)`。

## 判定规则

### 整数帧

每个时间边界使用 `round_half_up(seconds * fps)` 转为整数帧。输出同时给出相对于动作起点的 `start_frame/end_frame` 和绝对时间轴的 `global_start_frame/global_end_frame`。`end_frame` 为开区间端点。

时长预算：

- `frame_count > budget_frames`：`over_budget`，输出 `over_budget_frames`；
- `frame_count == budget_frames`：`on_budget`；
- `frame_count < budget_frames`：`surplus`，输出 `surplus_frames`。

### 逐帧采样

每个步骤在其整数帧区间内逐帧取帧中心和手部轨迹插值点，并加入该步全部装备操作区采样点。采样点同时检查是否落在机位视锥内；若在视锥内，则使用射线与全部三角网格及地形求第一个交点。

阻挡类别为：

- `tent_body`；
- `support_pole`；
- `campground_slope`；
- `tree_rock_obstacle`；
- 视锥外时额外记录 `outside_field_of_view`。

一个采样帧只有在全部手部与操作区采样点都无遮挡且位于视锥内时才算可见。按可见帧比例分类：

- `visible_frame_ratio >= visible_frame_ratio`：`visible`；
- `partial_frame_ratio <= visible_frame_ratio < visible threshold`：`partially_visible`；
- 低于部分可见阈值：`invisible`。

### 成因

仅对 `partially_visible` 和 `invisible` 输出成因。成因权重等于该类阻挡帧数占步骤总帧数的比例；存在时长超出时加入 `duration_over_budget`，权重为 `over_budget_frames / total_frames`。按权重降序排序，权重相同按类别固定顺序，再按 `duration_over_budget`。因此可见机位不会产生虚假成因。

### 可达性

- 手部越界量：轨迹点到 `reach_origin` 的最大距离减去 `arm_reach_m`；
- 握持越界量：握持时刻手部点到装备世界握持点的最近距离减去 `grip_reach_m`；
- 两者都失效时，主因顺序固定为 `hand_out_of_reach`、`grip_unreachable`。

## 射线查询

```bash
python3 -m camp_teaching query \
  --project data/camp_teaching_project.json \
  --camera-id cam_low \
  --target 0.2 1.05 0.35
```

也可用视线方向：

```bash
python3 -m camp_teaching query \
  --project data/camp_teaching_project.json \
  --camera-id cam_low \
  --direction 1 0 0 \
  --max-distance 20
```

输出 `first_blocker.category`、`object_id`、`t`、`point`、`distance_m`。`t` 是 `[0,1]` 的连续射线参数，`distance_m` 是米制距离。

## 增量重算

```bash
python3 -m camp_teaching evaluate \
  --project data/camp_teaching_project.json > data/base_result.json

python3 -m camp_teaching incremental \
  --project data/camp_teaching_project.json \
  --revision data/camp_teaching_revisions.json \
  --base-result data/base_result.json
```

修订文档可为数组，或形如：

```json
{
  "name": "局部修订",
  "revisions": [
    {"kind": "step_duration", "step_id": 4, "duration_seconds": 3.6},
    {"kind": "equipment_pose", "equipment_id": "tent_a", "pose": {
      "position": [0.43, 0.914464, 0.03],
      "rotation_deg": [0.0, 31.0, 0.0]
    }},
    {"kind": "camera", "camera_id": "cam_side", "position": [-2.5, 1.6, -2.6]}
  ]
}
```

依赖闭包规则：

- 时长修订影响该步及累计时间边界发生变化的后续步骤，影响这些步骤的全部机位；
- 机位修订影响该机位的全部步骤；
- 装备位姿修订影响引用该装备的步骤、握持点，以及旧位姿或新位姿三角网格穿过采样视线的步骤—机位对。

闭包外的步骤时间轴、可见性、成因与可达性结果直接复用 `base-result`。输出 `closure.steps`、`closure.cameras`、`closure.pairs` 和 `reuse` 统计。

## 一致性比对

```bash
python3 -m camp_teaching verify \
  --project data/camp_teaching_project.json \
  --revision data/camp_teaching_revisions.json
```

一致时输出：

```json
{
  "ok": true,
  "mode": "verify",
  "consistent": true,
  "conclusion": "incremental results match full recomputation",
  "first_divergence": null
}
```

不一致时 `first_divergence` 给出首个 `step_id`、`camera_id`、字段路径、全量值与增量值。

## 业务错误码

校验失败统一输出：

```json
{
  "ok": false,
  "valid": false,
  "computed": false,
  "errors": [
    {"code": 1005, "message": "step time ranges must be monotonic and non-overlapping", "path": "steps[1].start_seconds"}
  ]
}
```

| 错误码 | 含义 |
| --- | --- |
| 1001 | JSON 读取或解析失败 |
| 1002 | 工程根结构或字段类型非法 |
| 1003 | ID 重复 |
| 1004 | 动作区间非法 |
| 1005 | 步骤时间单调性、重叠或预算非法 |
| 1006 | 机位或学员位姿非法 |
| 1007 | 阈值非法 |
| 1008 | 网格为空 |
| 1009 | 网格索引、顶点或退化三角形非法 |
| 1010 | 包围盒缺失、空间非法或与网格不一致 |
| 1011 | 高度场栅格非法 |
| 1012 | 步骤动作、轨迹或操作点非法 |
| 1013 | 装备引用不存在 |
| 1014 | 位姿非法 |
| 1015 | 整数帧调度非法 |
| 1016 | 局部修订非法 |
| 1017 | 结果缓存或指纹非法 |

校验失败时不会进入可见性或增量计算。

## 测试

```bash
python3 -m unittest discover -v
```

测试包含一个独立于 Möller-Trumbore 实现的解析射线真值器，逐帧核对可见帧数、判定状态与阻挡类别计数；同时覆盖整数帧、错误码、三类修订闭包、缓存指纹及增量/全量一致性。

一键验收：

```bash
bash scripts/run_acceptance.sh
```
