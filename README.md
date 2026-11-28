# 数字展馆实时漫游时域抗锯齿实验链

本项目是可在本地反复运行的确定性时域抗锯齿（TAA）实验工程。它不依赖真实渲染服务、账号或 GPU：生成器用解析射线/平面求交产生展馆帧、相机与模型矩阵、深度、法线、颜色、历史帧、高采样参考帧和独立真值；处理链完成运动重投影、有效性判定、空间 AA 回退、拖影抑制、质量评估、原子快照与局部增量重算。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

python3 -m taa_lab generate --config configs/default.json --out scene/demo
python3 -m taa_lab run --scene scene/demo --out runs/full
python3 -m taa_lab verify --scene scene/demo --run runs/full
python3 -m taa_lab incremental \
  --scene scene/demo \
  --run runs/full \
  --change examples/local_change.json \
  --out runs/incremental
```

也可用 `--patched-config changed.json` 传入相对原场景配置的局部覆盖；该 JSON 会深度合并到基线配置后执行同一增量算法。

`run` 结束后会自动调用独立验证器，并生成：

- `runs/full/quality_report.json`
- `runs/full/verification_report.json`
- `runs/full/frames/000000/...` 逐帧缓冲与 PPM 预览
- `runs/full/snapshot/` 可恢复的磁盘快照

也可以运行小型端到端自检：

```bash
python3 -m taa_lab selftest
python3 -m unittest discover -s tests -v
```

## 项目结构

```text
taa_lab/
  config.py       默认参数、版本号、配置合并
  math3d.py       相机、投影、反投影、运动反算
  generator.py    确定性展馆与解析真值生成器
  scene.py        场景加载、形状/深度/历史/输入边界校验
  pipeline.py     单帧 TAA、空间 AA、有效性、拖影归因、质量指标
  artifacts.py    逐帧数组与诊断预览落盘
  snapshot.py     原子提交、版本检查、断点恢复
  runner.py       完整运行、续算、报告
  incremental.py  局部变更检测、局部重算、全量一致性比对
  verify.py       独立运动/掩码/指标/标注复核
  cli.py          命令行入口
configs/default.json
examples/local_change.json
tests/
```

## 数据与坐标契约

### 相机

- 世界和相机均为右手系。
- 相机看向局部 `-Z`。
- `view.npy` 为 `4x4` world → camera 矩阵。
- `projection.npy` 为 `4x4` OpenGL 风格 camera → clip 矩阵。
- 深度 `depth.npy` 是正线性视距，即 `-camera_z`。
- 像素坐标为 0 基；主点为 `((W-1)/2, (H-1)/2)`。
- 生成、反投影和独立验证都从同一个投影矩阵导出像素焦距，避免口径分叉。

### 帧目录

`scene/demo/frames/NNNNNN/` 包含：

| 文件 | 形状 | 含义 |
| --- | --- | --- |
| `view.npy` | `4x4` | world → camera |
| `projection.npy` | `4x4` | camera → clip |
| `models.npz` | `model_0..model_N`，每个 `4x4` | 各物体 local → world 变换 |
| `depth.npy` | `HxW` float32 | 正线性视距 |
| `normals.npy` | `HxWx3` float32 | 世界空间法线 |
| `color.npy` | `HxWx3` float32 | 当前帧单采样颜色，范围 `[0,1]` |
| `history_color.npy` | `HxWx3` float32 | 生成器附带的历史源色 |
| `history_depth.npy` | `HxW` | 历史深度源 |
| `history_normals.npy` | `HxWx3` | 历史法线源 |
| `reference.npy` | `HxWx3` float32 | `SxS` 盒式高采样参考颜色 |
| `object_id.npy` | `HxW` int16 | 当前像素物体编号 |
| `motion_truth.npy` | `HxWx2` float32 | 解析运动真值 |
| `motion_confidence_truth.npy` | `HxW` float32 | 解析置信度 |
| `fast_motion_labels.npy` | `HxW` uint8 | 快速运动人工标注 |
| `annotations.json` | JSON | 标注连通域、阈值、像素数 |
| `frame.json` | JSON | 相机、光照与物体名 |

`scene/demo/scene.json` 保存完整配置与约定；`scene_manifest.json` 保存配置哈希、逐帧文件 SHA-256 和整体 `scene_signature`。快照使用该签名检测场景变化。

### 运动矢量

运动场定义：

```text
previous_pixel = current_pixel + motion[current_pixel]
motion = previous_uv - current_uv        # 单位为像素
```

计算步骤：

1. 用当前深度反投影当前像素到世界坐标 `x_world`。
2. 用当前物体模型求局部坐标：`x_local = inverse(M_current) * x_world`。
3. 用上一帧物体模型得到上一帧世界位置：`x_prev = M_previous * x_local`。
4. 用上一帧 `view/projection` 投影得到 `previous_uv`。
5. 计算像素差并输出置信度。重投影坐标在图像内且运动有限时为 1，否则为 0。

首帧以自身作为上一帧，因此运动为零。快速运动导致的出界是正常遮挡/去遮挡，处理链将其标为无效并回退，不视为输入错误。

## 处理算法口径

### 1. 历史重投影

- 历史颜色用双线性采样。
- 上一帧深度与法线用最近邻采样。
- 图像边界使用 edge clamp 仅用于诊断采样，越界样本不会进入有效历史。
- 输出 `reprojected_color.npy`、`motion_vectors.npy`、`motion_confidence.npy`。

### 2. 联合有效性

有效性严格按以下四项组合：

1. 重投影坐标与三种采样均在图像内。
2. 颜色邻域相似度通过阈值。
3. 深度差通过阈值。
4. 法线夹角通过阈值。

颜色邻域窗口：

- 当前帧：以当前像素为中心的 `3x3` 均值，边界 `reflect`。
- 历史帧：以圆整后的上一帧坐标为中心的 `3x3` 双线性采样均值，边界 `edge clamp`。
- 颜色差：两个窗口均值的 RGB **最大绝对通道差**，默认阈值 `0.085`。

深度差：

- 在重投影坐标处采样上一帧深度；
- 以该坐标和深度反投影到上一帧世界空间；
- 变换到当前相机得到 `predicted_current_depth`；
- 计算 `abs(current_depth - predicted_current_depth) / current_depth`，默认阈值 `0.025`。

这一口径避免把相机前移导致的正常视距变化误判为重投影错误。

法线差：

- 对当前世界法线和上一帧重投影世界法线求夹角；
- 默认阈值 `18°`。

判定公式：

```text
valid =
    coordinate_inside
    AND color_window_max_abs_diff <= color_threshold
    AND relative_depth_error <= depth_threshold
    AND normal_angle_deg <= normal_threshold
```

逐像素颜色差、深度差、法线角也会落盘，便于独立复核。

### 3. 形态学空间 AA

`morphological_spatial_aa()` 的口径：

1. 对亮度求 Sobel 梯度 `gx, gy`，边界 `reflect`。
2. 取边缘切线方向 `(-gy, gx) / |gradient|`。
3. 在切线正反方向各取约 2 像素处的邻域颜色候选。
4. 依据中心亮度在两个候选亮度之间的位置计算覆盖率，生成方向候选色。
5. 仅当梯度超过 `spatial_edge_threshold` 时，按 `spatial_strength` 与中心颜色混合。

输出 `spatial_aa.npy` 与回退色 `fallback_color.npy`。

### 4. 自适应历史、钳制与最终混合

运动幅值越大，历史长度越短：

```text
history_length = clip(
    round(base_history_length / (1 + |motion| / motion_reference_px)),
    min_history_length,
    base_history_length
)
history_weight = (history_length - 1) / history_length
```

无效历史像素的 `history_weight` 强制为 0。历史颜色被钳制在当前帧 `3x3` 邻域 `min/max ± clamp_margin` 内。

最终合成完全可追溯：

```text
final =
    history_weight * clamped_history_color
    + spatial_weight * fallback_color
spatial_weight = 1 - history_weight
```

磁盘上同时保存：

- `history_weight.npy`
- `spatial_weight.npy`
- `clamped_history_color.npy`
- `fallback_color.npy`
- `final_color.npy`

默认在 `frame_index % history_reset_span == 0` 设置历史检查点。检查点重投影上一帧的**原始颜色**而不是累计历史，既保持时域混合，又切断更早帧依赖，使局部重算可以精确截断。

### 5. 拖影/重影检测与归因

默认快速运动阈值为 `2.5 px`，最终检测掩码为超过该幅值的像素，并输出：

- `ghost_mask.npy`、`fast_motion_mask.npy`
- `ghost_list.json` 连通域清单
- 归因计数：
  - `motion_vector_magnitude_exceeds_limit`
  - `history_length_too_long`
  - `clamp_range_insufficient`

检测不使用人工标注。标注仅用于复核。静止区若真实运动低于半个阈值，不应被检测；验证器单独统计该误报。

## 质量指标

### 边缘锐度

使用亮度 Sobel 梯度能量：

```text
gradient_energy(image) = mean(gx^2 + gy^2)
```

Sobel 核按 `1/8` 缩放，边界 `reflect`。逐帧比较：

- `final_color`
- `spatial_aa`
- 高采样 `reference`

报告包含比值与阈值判断。

### 时间稳定性

相邻帧亮度平均绝对差：

```text
adjacent_luma_mad(t) = mean(abs(luma(frame[t]) - luma(frame[t-1])))
```

对最终 TAA 序列与未抗锯齿 `color` 序列分别计算，并输出比值 `ratio_vs_raw`。

默认质量阈值：

```json
{
  "min_sharpness_ratio_vs_spatial": 0.85,
  "min_sharpness_ratio_vs_reference": 0.55,
  "max_temporal_ratio_vs_raw": 1.00
}
```

`quality_report.json` 包含逐帧指标、聚合均值、阈值和 `not_meeting_frames` / `failed_frames`。

## 独立验证

`verify` 不复用处理链的有效性组合，而是重新完成：

- 基于相机、模型、深度重新反投影运动场；
- 与解析 `motion_truth.npy` 及独立反算结果比对；
- 根据保存的历史输入重新计算期望有效性掩码；
- 重算梯度能量和相邻帧差异；
- 对 `fast_motion_labels.npy` 计算检测 IoU、precision、recall；
- 统计静止区误报。

参考数组保存在 `runs/full/verification/expected/NNNNNN/`：

- `motion_independent.npy`
- `validity_expected.npy`
- `reprojected_expected.npy`

## 增量重算

局部变更示例：

```json
{
  "camera_path": {
    "5": {"eye": [0.34, 0.12, 3.45], "target": [0.20, 0.0, -0.20]}
  },
  "showcase": {
    "5": {"open": 0.24, "slide_x": 0.10},
    "6": {"open": 0.34, "slide_x": 0.08}
  }
}
```

也支持：

- `frame_overrides`：`camera_eye`、`camera_target`、`showcase_open`、`showcase_slide_x`、`lighting`
- `camera_delta`：`frames` 加 `eye`/`target` 增量
- `showcase_delta`：`frames` 加 `open`/`slide_x` 增量
- `lighting_overrides`

增量算法：

1. 用变更配置重新生成确定性场景。
2. 逐帧比较相机、模型、深度、法线、颜色和参考，自动识别直接变更帧。
3. 从第一处直接变更帧开始重放。
4. 直到其后第一个历史检查点（含检查点本身）结束；检查点之后输出不再依赖更早累计历史，可以复用。
5. 将局部结果与另一次完整重算逐帧比较 `final_color`、运动、重投影、空间 AA、深度、历史权重、有效性掩码和拖影掩码，容差为 0。

默认 14 帧场景、变更第 5/6 帧时只重算 `5..8` 共 4 帧，复用 10 帧；结果与全量重算逐像素完全一致。

增量输出自身也使用原子帧目录和 `incremental_manifest.json`。若局部重算被终止，重新执行相同变更会从最后已提交的局部帧继续；报告中的 `processed_this_run` 与 `incremental_recovery` 记录本次恢复位置。可用 `TAA_KILL_AFTER_INCREMENTAL_FRAME=6` 模拟中断。

## 快照、版本与断点续算

快照目录：

```text
runs/full/snapshot/
  manifest.json
  frames/000000/
    history_input_color.npy
    motion_vectors.npy
    depth.npy
    final_color.npy
    quality.json
    ...
```

提交顺序：

1. 在 `.staging-*` 写完整帧并计算所有文件 SHA-256。
2. 原子重命名帧目录。
3. 原子替换 `manifest.json`，其中提升 `last_committed` / `next_frame`。

只有清单中出现的连续帧才是有效历史。若进程在两阶段之间被杀死，重启会丢弃未进入清单的帧。清单包含：

- `snapshot_version`
- `pipeline_version`
- `scene_signature`
- `config_hash`
- 连续帧列表和逐文件校验和

任一版本、场景或处理配置变化都会使旧快照失效，并写 `snapshot_invalidation.json`，不会把半提交帧当作有效历史。

可用测试钩子模拟强制终止：

```bash
TAA_KILL_AFTER_COMMIT=3 python3 -m taa_lab run --scene scene/demo --out runs/resume
# 进程以 137 退出后：
python3 -m taa_lab run --scene scene/demo --out runs/resume
```

恢复从最后一次已提交帧之后继续，并与无中断全量运行逐像素一致。

## 输入边界与错误码

所有业务错误抛出 `TaaError`，CLI 返回码为 `2`，并在输出目录写 `error_report.json`。

| 错误码 | 触发条件 | 定位信息 |
| --- | --- | --- |
| `E_MISSING_FRAME` | 帧目录或必需文件缺失 | `frame/path` |
| `E_DEPTH_ZERO` | 深度缓冲全为零 | `frame/path` |
| `E_DEPTH_INVALID` | 深度含 NaN/Inf/非正值 | `frame/path/row/col` |
| `E_MOTION_OUT_OF_RANGE` | 外部提供的运动场非有限或超出允许范围 | `frame/path/row/col` |
| `E_HISTORY_SIZE` | 历史颜色分辨率不匹配 | `frame/path` + 两种形状 |
| `E_BUFFER_SIZE` | 其他缓冲形状/数值非法 | `frame/path` |
| `E_METADATA` | 场景/快照元数据缺失或不一致 | `frame/path` |
| `E_CONFIG` | 配置或变更 JSON 非法 | `path` |

`validate` 命令可逐帧强制加载并验证：

```bash
python3 -m taa_lab validate --scene scene/demo
```

## 主要输出

```text
runs/full/
  run_manifest.json
  processing_parameters.json
  quality_report.json
  verification_report.json
  verification/expected/NNNNNN/*.npy
  frames/NNNNNN/
    final_color.npy / final_color.ppm
    spatial_aa.npy / spatial_aa.ppm
    reprojected_color.npy
    validity_mask.npy / validity_mask.ppm
    motion_vectors.npy / motion_vectors.ppm
    motion_confidence.npy / motion_confidence.ppm
    ghost_mask.npy / ghost_mask.ppm
    history_weight.npy / history_weight.ppm
    quality.json
    ghost_list.json
  snapshot/
```

## 实现边界

- 生成器是解析展馆平面场景，目的是提供确定性、可独立反算的真值和可重复实验，不是通用三角网格渲染器。
- 颜色按 `[0,1]` 浮点数组保存；参考帧是同一几何的盒式超采样平均。
- 增量精确截断依赖固定历史检查点。检查点之外仍保留正常时域混合，但检查点帧使用上一帧原始历史颜色。
