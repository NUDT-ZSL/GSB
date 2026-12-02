# 木偶剧场 25fps 对齐与核验视图

- 工程：`puppet_theater_deterministic_demo`；种子：`20261203`
- 目标时间基：`25 fps`；容差：`0.02 s`
- 镜头数：4；机位轨迹数：8；插帧资产：148

## 逐镜头时间基（主机位）

| 镜头 | 主机位 | 目标帧区间 | 时刻区间(s) | 时长(s) | 转换 | 插帧比例 | 最大节拍偏差(s) | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1 | C1 | 0–50 | 0.00–2.00 | 2.00 | nearest | 0.0% | 0.0100 | 通过 |
| S2 | C2 | 50–100 | 2.00–4.00 | 2.00 | nearest | 0.0% | 0.0200 | 通过 |
| S3 | C3 | 100–150 | 4.00–6.00 | 2.00 | interpolate | 100.0% | 0.0100 | 超阈值 |
| S4 | C4 | 150–200 | 6.00–8.00 | 2.00 | interpolate | 96.0% | 0.0100 | 超阈值 |

## 超阈值镜头与归因

### S3 / C3
- canonical interpolation ratio 1.000 > 0.60
- 归因计数：`{"frame_rate_ratio_non_integer": 2, "record_start_timestamp_offset": 2, "target_25fps_grid_quantization": 1}`
- 建议：RESHOOT_OR_MOVE_EDIT_POINT: high synthetic-frame ratio; reshoot at 25 fps or align cut points to source cadence
### S4 / C4
- canonical interpolation ratio 0.960 > 0.60
- 归因计数：`{"frame_rate_ratio_non_integer": 2, "record_start_timestamp_offset": 2, "beat_near_shot_boundary": 1, "target_25fps_grid_quantization": 1}`
- 建议：RESHOOT_OR_MOVE_EDIT_POINT: high synthetic-frame ratio; reshoot at 25 fps or align cut points to source cadence
- 质量不达标插帧：S4|C4|T0161, S4|C4|T0164, S4|C4|T0181, S4|C4|T0182, S4|C4|T0183, S4|C3|T0182

## 低于质量下限的插帧

| 插帧编号 | 镜头/机位 | PSNR(dB) | SSIM | 遮挡比例 | ME失败比例 | 主因 |
| --- | --- | --- | --- | --- | --- | --- |
| S4|C4|T0161 | S4/C4 | 23.58 | 0.8742 | 0.046 | 0.281 | motion_estimation_failed |
| S4|C4|T0164 | S4/C4 | 26.13 | 0.9348 | 0.004 | 0.083 | quality_metric_below_limits |
| S4|C4|T0181 | S4/C4 | 23.83 | 0.9428 | 0.047 | 0.104 | quality_metric_below_limits |
| S4|C4|T0182 | S4/C4 | 24.99 | 0.9304 | 0.053 | 0.156 | quality_metric_below_limits |
| S4|C4|T0183 | S4/C4 | 18.64 | 0.8584 | 0.168 | 0.281 | motion_and_occlusion |
| S4|C3|T0182 | S4/C3 | 26.50 | 0.9120 | 0.160 | 0.250 | occlusion_too_large |

## 持久化文件
- `shot_timebase.csv`：逐镜头起止帧号、时刻与时长。
- `shot_frame_table.csv`：全部机位轨迹的转换方式、依据、偏移与插帧比例。
- `frame_mapping.csv`：逐目标帧的源帧位置、左右帧、权重与哈希。
- `interpolation_frames.csv` 与 `artifacts/interpolated_frames.npz`：插帧清单、像素、运动统计和掩码。
- `beat_diagnostics.csv`：节拍偏差、归因代码和可追溯中间量。
- `quality_report.csv` / `quality_failures.csv`：逐帧 PSNR/SSIM 与失败原因。
- `over_threshold_shots.csv`：重拍或调整剪辑点候选。
- `baseline/mapping_baseline.json`：历史映射基线，供修订后局部重算读取。
