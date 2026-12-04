# 风电叶片巡检路径形变诊断

本项目在 WSL/Linux 上用 Python + NumPy 重建检测路径中心线，在气动载荷形变后的叶片表面上生成可变宽度描边带，定位自交、宽度跳变与覆盖缺口，输出逐区段贴附性核验报告、三维诊断视图以及可局部重算的版本化快照。

除 NumPy 外不依赖绘图或数据库库；诊断视图为可保存的 SVG 和自包含 HTML。

## 安装与快速运行

```bash
cd /home/liang/feedback/uid42a8691e-default-949
python3 -m pip install -r requirements.txt

# 1. 生成固定种子样本（默认 critical）
python3 -m blade_inspection generate \
  --out samples/critical \
  --seed 42 \
  --scenario critical

# 2. 首次全量分析与快照 v1
python3 -m blade_inspection run \
  --sample samples/critical \
  --out output/critical \
  --version 1

# 3. 局部调整并生成快照 v2
python3 -m blade_inspection run \
  --sample samples/critical \
  --out output/critical \
  --version 2 \
  --adjust examples/adjustments.json

# 4. 仅装载校验
python3 -m blade_inspection validate --sample samples/critical

# 5. 回归测试
python3 -m pytest -q
```

可选样本族：

- `critical`：固定含回折路径、宽度突变和低覆盖段的临界样本。
- `severe`：与 `critical` 相同的临界路径，并放大主梁气动形变。
- `smooth`：平滑路径和较弱形变，用于对照。

CLI 还支持 `--max-step`、`--curvature-tolerance`、`--max-projection-depth`、`--projection-tolerance-ratio` 和 `--miter-limit` 覆盖采样及拐角参数。

## 样本契约

`generate` 输出 `sample.json`。装载时严格校验必需字段、路径索引/连接拓扑、位移数量、宽度分层和解析圆柱真值。

```text
{
  "schema_version": "1.0",
  "sample_id": "blade-seed-42-critical",
  "seed": 42,
  "scenario": "critical",
  "mesh": {
    "vertices": [[x, y, z], ...],
    "triangles": [[i, j, k], ...],
    "parameters": {...},
    "regions": [
      {"region": "root", "x_range": [0.0, 1.6]},
      {"region": "main", "x_range": [1.6, 6.6]},
      {"region": "tip", "x_range": [6.6, 8.0]}
    ],
    "vertex_param": [[s, u], ...]
  },
  "deformation": {
    "model": {"regions": {...}},
    "vertex_displacements": [[dx, dy, dz], ...],
    "vertex_region": ["root", ...]
  },
  "path": {
    "points": [
      {"index": 0, "position": [x, y, z], "region": "root", ...},
      ...
    ],
    "connections": [[0, 1], [1, 2], ...]
  },
  "stroke": {
    "layers": [
      {"layer_id": "outer", "half_width": 0.145, "design_width": 0.290, ...},
      ...
    ],
    "corner_join_rule": {
      "type": "miter",
      "miter_limit": 2.0,
      "fallback": "bevel",
      "inner_join": "trim"
    },
    "width_profile": {"segments": [
      {"segment_index": 0, "start_scale": 1.0, "end_scale": 1.0},
      ...
    ]},
    "detection": {...},
    "analysis": {...}
  },
  "cylinder_truth": {
    "radius": 0.65,
    "cylinder_range": [0.0, 1.6],
    "turn_angle_rad": 0.8726646260,
    "analytic_widths": [...],
    "analytic_joins": [...]
  }
}
```

样本不要求文件外另存 `.npy`；所有数组均使用 JSON，便于复核与差异比较。

## 几何处理

1. 路径点按连接关系重建为无环开放链，并按形变后表面的投影弧长采样。
2. 根部圆柱区使用连续解析圆柱投影，消除三角面离散化对解析真值的影响；主梁和叶尖使用最近三角面片投影。
3. 每段输出中心线采样点、切向、曲面法向、左向标架和弧长区间。切线方向用前向连续约束阻止投影噪声造成方向翻转。
4. 描边带宽为 `2 * half_width * width_scale`，左右点沿切平面法向后投影回曲面；同时输出投影后的几何弦宽 `projected_chord_width`。
5. 外角按 `miter_limit` 应用斜接；内角优先应用可裁剪斜接，防止偏移边界倒退成环；斜接比超限时退化为斜切。每层、每个拐角保存左右侧的接合方式、理论斜接比、斜接量和实际偏移距离。
6. 路径段无法投影时保留段落编号和失败原因，不进入描边带或偏差计算，并形成 `coverage_gap` 检测项。

## 输出文件

每次 `run` 在当前输出目录写入：

```text
centerline_after.json        形变后逐段中心线、弧长、标架、失败投影段
centerline_before.json       形变前对照中心线
stroke_geometry.json         形变前后逐层描边带顶点、三角形、拐角接合及宽度
detection_list.json          自交、宽度跳变、覆盖缺口及形变前后差异
region_deviation_report.json 根部/主梁/叶尖的弧长加权偏差
verification_report.json     解析真值、弧长求和、区段偏差、增量一致性结论
diagnostic.svg               可保存三维诊断视图
diagnostic_view.html         自包含诊断视图，可下载 SVG
run_result.json              本次运行摘要与文件索引
snapshots/vNNNN/snapshot.json
snapshots/vNNNN/manifest.json
```

局部调整运行时还会写出：

```text
adjusted_sample.json    应用调整后的完整样本状态
incremental_vs_full.json 局部重算与全量重算的逐段顶点/宽度/区段积分比较
```

诊断视图颜色：

- 灰色虚线：形变前描边带。
- 红色：自交路径段及自交交点。
- 橙色：宽度跳变段及跳变前后宽度。
- 紫色虚线框：覆盖缺口。
- 品红色钉标：区段偏差超限路径段。

## 检测清单

自交项包含：

```text
kind, layer_id, segment_indices, segment_ids, intersection,
boundary_sides, distance, arc_length_a, arc_length_b
```

宽度跳变项包含：

```text
kind, layer_id, path_segment_before, path_segment_after,
before_width, after_width, delta, threshold, position, region
```

覆盖缺口项包含：

```text
kind, layer_id, reason, arc_length_start, arc_length_end,
arc_length, segment_indices, segment_ids
```

`detection_list.json` 的 `difference` 对形变前后同类异常按段匹配，输出 `new_after_deformation`、`resolved_after_deformation`、`unchanged` 三种关系。

## 区段偏差

对每个叶片区段与每个宽度层，按弧长积分计算：

```text
weighted_rms = sqrt(∫(actual-design)^2 ds / ∫ds)
weighted_mean_deviation = ∫(actual-design) ds / ∫ds
max_abs_deviation = max(|actual-design|)
```

`region_deviation_report.json` 同时给出 `combined` 汇总、各层统计、最大偏差路径段和超限路径段编号。默认超限阈值为 `0.020`。弧长直接累加与逐段聚合两套计算的差异必须不超过 `1e-9`。

## 版本化局部重算

快照必须从 v1 开始连续编号。请求旧版本、跳版本或已有版本序列缺失时返回 `E_VERSION`：

```json
{
  "ok": false,
  "error": {
    "code": "E_VERSION",
    "message": "snapshot versions cannot be skipped",
    "missing_versions": [2],
    "details": {"requested_version": 3, "available_versions": [1]}
  }
}
```

局部调整 JSON 支持：

```json
{
  "path_point_updates": [
    {"index": 12, "position": [4.72, 0.13, 0.17]}
  ],
  "deformation_region_updates": [
    {"region": "tip", "set": {"fold": 0.10, "twist": 0.09}}
  ],
  "vertex_displacement_updates": [
    {"index": 7, "delta": [0.0, 0.01, 0.02]}
  ],
  "width_segment_updates": [
    {"segment_index": 12, "start_scale": 0.52, "end_scale": 0.66}
  ]
}
```

局部重算流程：

1. 装载上一版本快照及其 `input_state`。
2. 合并调整并重新执行完整字段校验。
3. 由路径点、宽度段、形变区及受影响顶点邻域定位受影响路径段；为完整性额外纳入相邻接合段。
4. 仅重算受影响段的描边带和接合，其余段复用上一版本逐段几何。
5. 另执行一次全量重算作为对照，逐层逐段比较顶点、宽度、区段弧长积分和 RMS；不一致项写入 `incremental_vs_full.json` 与快照核验报告。

测试固定验证：修改宽度第 13 段、叶尖形变、路径第 13 个点后，局部与全量结果的最大顶点差和最大宽度差均为 `0.0`。

## 错误码

- `E_SCHEMA`：字段缺失、字段类型错误，带 `field_path`。
- `E_GEOM`：几何或参数不符，带 `region`、`path_segment_index`、`path_segment_id`。
- `E_VERSION`：快照版本错序、缺失或本地调整无前序版本，带 `missing_versions`。

错误同时写入输出目录的 `error.json`，CLI 退出码分别为 `2`、`3`、`4`。

## 测试覆盖

`tests/test_pipeline.py` 覆盖：

- 固定种子生成器的确定性。
- 缺字段、位移数量、路径索引、连接成环、宽度递减、未知区段的错误码与定位字段。
- 根部圆柱解析宽度与斜接真值。
- 临界样本自交、宽度跳变、覆盖缺口及形变前后差异。
- 区段弧长加权 RMS、最大偏差、超限段和积分一致性。
- 无法投影路径段的编号标记。
- SVG/HTML 诊断视图和输出文件。
- 宽度、区段形变、路径点三类局部调整的增量/全量逐段一致性。
- 快照错序、跳版本、前序缺失和已有版本序列缺口。
- 剧烈形变样本的临界异常与解析圆柱核验。

