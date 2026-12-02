# 皮影关节求解与灯幕轮廓校核

本仓库实现平面皮影手臂的正向运动学、循环坐标下降（CCD）逆运动学、
正交投影栅格轮廓检查、局部/全量重解对照以及 SQLite 版本持久化。
系统只接收骨骼层级、关节角度区间、末端目标位置和灯幕投影平面参数，
自动输出肩、肘、腕角度、末端误差、越界清单和影子连通性报告。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

运行环境只需 Python 3、NumPy、Pillow；SQLite 使用 Python 标准库。

## 快速开始

```bash
# 1. 固定种子生成器：骨骼、区间、目标、不可达/受限验收样本
python3 generate_scene.py --seed 20261203

# 2. 求解 + 灯幕轮廓校核，并写入 SQLite 版本库
python3 solve_scene.py \
  --scene data/shadow_puppet.json \
  --out artifacts/solve_report.json \
  --shadow-dir artifacts/shadows \
  --db artifacts/shadow_versions.sqlite

# 3. 微调目标，局部链重解与同参数全量重解逐关节对照
python3 tune_scene.py \
  --scene data/shadow_puppet.json \
  --target prop_handle \
  --position 0.73 0.22 \
  --out artifacts/tune_report.json \
  --db artifacts/shadow_versions.sqlite

# 4. 完整验收检查
python3 verify_acceptance.py
```

`python3 main.py` 在缺少数据时自动生成主场景，然后执行求解入口。
`solve_scene.py`、`tune_scene.py`、`generate_scene.py` 都可直接使用
对应子命令参数。

## 数据模型

场景 JSON 主要字段如下，单位由 `units` 声明，角度以弧度存储：

```json
{
  "seed": 20261203,
  "production": "剧目与排练名称",
  "bones": [
    {
      "name": "shoulder",
      "parent": null,
      "offset": [0.0, 0.0, 0.0],
      "rotation_order": "Z",
      "angle_range": {"min": -2.879793, "max": 2.879793},
      "initial_angle": 0.349066
    }
  ],
  "end_effector_bone": "wrist",
  "tip_offset": [0.16, 0.0, 0.0],
  "targets": [
    {"id": "prop_handle", "position": [0.700634, 0.189941, 0.0]}
  ],
  "projection": {
    "origin": [0.0, 0.0, 0.0],
    "u": [1.0, 0.0, 0.0],
    "v": [0.0, 1.0, 0.0],
    "width": 4.0,
    "height": 2.5,
    "resolution": [960, 600],
    "shadow_width": 0.065,
    "gap_threshold_px": 2.5
  },
  "tolerance": 0.005,
  "max_iterations": 80
}
```

骨骼 `offset` 是相对父关节、在父骨骼局部坐标系中的静止偏移。子关节位置为
`parent_position + parent_world_rotation @ offset`。每个关节的本轮角度是相对
父骨骼的局部 Z 轴角度，`tip_offset` 从末端骨骼沿其局部坐标系延伸。
`rotation_order` 支持常见单轴/欧拉顺序标识（`X/Y/Z/XY/.../ZYX`），数据模型
保留该字段供三维扩展；当前皮影求解器只在屏幕平面内执行 Z 旋转。

固定顺序 CCD 采用**由根到叶**（肩、肘、腕）逐个关节求端点方向对齐增量，
每次叠加后立即钳制到 `angle_range`，并记录 `iteration/joint/attempted/
applied/excess/bound`。选择根到叶是刻意避免短腕链先饱和后把肘关节锁在错误
解支上。

## 输出与业务码

`solve_report.json` 中每个目标包含：

- `initial`：初始姿态、初始末端位置与误差；
- `final_angles_rad` / `final_angles_deg`：每个关节最终角度；
- `end_effector_recomputed`：求解后再次执行正向运动学的位置；
- `position_error`、`tolerance`、`converged`；
- `clamp_events`：每轮钳制记录；
- `out_of_bounds`：最终贴住边界的关节与累计/最大越界尝试量；
- `reachability`：不可达时最大可达方向边界、边界姿态与重算误差；
- `independent_recompute`：不使用求解器运动学函数的独立三角重算；
- `shadow`：求解/初始轮廓的连通块、闭环、断口、投影坐标与像素差异。

不可达样本的 `out_of_bounds` 还包含 `bound_type: "max_reach"` 条目，
其中 `max_reachable_position` 与实际独立重算的
`independent_recomputed_position` 在声明容差内一致。

主要业务码：

- `E_SCHEMA`：骨骼名/字段路径级校验失败，拒绝求解；
- `E_SOLVE`：某目标未在迭代上限/钳制停滞条件前落入容差；
- `E_VERSION`：读取版本不存在或存储摘要与重算摘要/规范化关节表不一致。

JSON 失败报告保留已完成目标的数值结果和轮廓统计，不会丢弃诊断信息。

## 灯幕轮廓

所有关节世界位置和末端点先正交投影到 `projection` 的 `u/v` 平面，
再按 `width/height/resolution` 映射到 Pillow 光栅。骨骼线段以
`shadow_width` 绘成前景，输出：

- `foreground_components`：8 邻接前景连通块数；
- `closed_loops`：被前景包围的背景环数；
- `breaks`：相邻连通块的最近像素对、像素中点、缺口像素/物理宽度及阈值判定；
- `difference`：初始姿态与求解姿态的增删像素、IoU、变化包围盒。

`projected_geometry` 同时给出每个关节的平面 `uv` 与像素坐标，便于独立
复核手算投影和缺口位置。

每目标生成 `shadow_initial.png`、`shadow_solved.png` 和
`shadow_diff.png`，同时生成灯幕底色的 `shadow_*_view.png` 便于直接查看。
`verify_acceptance.py` 会注入一个 24 px 缺口，
用投影后线段中点作为手算断口位置，并核对检测到的缺口中心和宽度。

## 版本库

SQLite 表：

- `solve_versions`：剧目、单调版本号、父版本、求解类型、摘要和时间；
- `joint_states`：按目标持久化每个关节最终角度；
- `out_of_bounds`：持久化关节边界条目。

每次提交保存规范化 JSON 信封和 SHA-256 摘要。读取时重算摘要，并交叉校验
`joint_states`、`out_of_bounds` 与信封内容；任一不一致抛出 `E_VERSION`
且包含具体版本号。微调入口通过 `target_angles()` 从基线版本读取姿态，
仅对目标祖先关节链重解，其他关节沿用基线角度。

## 验收样本

`generate_scene.py` 生成：

- `data/shadow_puppet.json`：正常可达道具目标；
- `data/samples/unreachable_scene.json`：目标超出最大臂展；
- `data/samples/restricted_scene.json`：窄关节区间强制受限目标。

`verify_acceptance.py` 检查：

1. 循环父子关系返回带骨骼名和字段路径的 `E_SCHEMA`；
2. 主目标收敛，独立正向运动学与求解器重算一致；
3. 不可达目标的最大可达位置与独立重算边界一致；
4. 区间受限目标所有最终角度不超出关节区间；
5. 手算投影缺口中心/宽度与光栅断口检测吻合；
6. 闭环统计正确；
7. 局部与全量重解逐关节一致；
8. SQLite 版本单调递增，篡改摘要返回 `E_VERSION`。

验收结果写入 `artifacts/acceptance_report.json`，命令以非零退出码表示失败。
