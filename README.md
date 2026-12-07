# 双站流星配对与三角化重建

本工程实现一条可复现的双站流星数据处理链路：

1. 固定种子渲染两站灰度帧序列，并注入指定帧段漏检和毫秒级时间标记偏差；
2. 逐帧检测亮点，输出亚像素质心、灰度峰值与信噪比，并串成候选轨迹；
3. 按相机内参和 ENU 位姿把像点反投影为单位视线；
4. 校正两站时钟偏差后，用时间重叠、视线夹角和空间射线一致性进行跨站配对；
5. 对同名像点做射线三角化，输出三维轨迹、视差角、重投影误差和深度不确定度；
6. 拟合三维直线，解算运动方向、辐射点方位/高度角及大气入射方向；
7. 用样本内嵌已知轨迹评估逐点误差、方向偏差和低质量原因；
8. 用独立的 SciPy 重投影最优化三角化逐点复算；
9. 将全部结果写入稳定 JSON/CSV 文件，可按配对编号回看。

## 环境

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

当前环境已验证：Linux/WSL Ubuntu、Python 3.14、NumPy 2.5、SciPy 1.18。

## 快速验收

默认样本包含两站、一颗已知流星、B 站 8 个漏检帧和 B 站 `+37 ms` 时间标记偏差。

```bash
python -m meteor_recon validate \
  --output /tmp/meteor_acceptance \
  --overwrite
```

命令会：

- 用同一配置生成 `run_a`、`run_b` 两份样本，逐文件 SHA-256 比较，要求逐字节一致；
- 对 `run_a` 运行完整分析；
- 检查候选漏检帧是否与注入帧段一致；
- 检查配对、时间偏差修正、真值逐点误差、方向偏差和低质量清单；
- 检查独立三角化逐点与主实现一致；
- 写出 `/tmp/meteor_acceptance/acceptance_report.json`，任一项失败时返回非零退出码。

默认样本的验收结果：

```text
配对数量                         1
估计 B 站时钟偏差                37.000 ms
主三角化逐点真值 RMS             15.38 m
主三角化逐点真值最大误差         39.55 m
拟合方向相对真值偏差             0.00018 deg
轨迹直线拟合残差 RMS             12.59 m
独立三角化逐点最大坐标差          0.149 m
双跑输出逐字节一致               true
```

## 分步使用

### 1. 生成已知真值样本

```bash
python -m meteor_recon generate \
  --output /tmp/meteor_sample \
  --overwrite \
  --seed 20261208
```

可在命令行临时覆盖站点注入参数：

```bash
python -m meteor_recon generate \
  --output /tmp/meteor_injected \
  --overwrite \
  --inject-missing B:12:15 \
  --inject-missing B:27:30 \
  --set-time-offset-ms B:37
```

`--inject-missing STATION:START:STOP` 中 `STOP` 为开区间上界，可重复；同一站点的多次参数会合并。注入设置也可直接写入配置文件的 `missing_frame_ranges` 和 `timestamp_offset_ms`。

生成目录结构：

```text
sample/
  manifest.json
  config.json
  truth.json
  checksums.json
  stations/A/frames.npy
  stations/A/camera.json
  stations/B/frames.npy
  stations/B/camera.json
```

`frames.npy` 为 `uint16`，形状 `(帧数, 高, 宽)`。生成器逐站使用由全局种子派生的独立 RNG；每个帧先独立生成背景噪声，再叠加高斯 PSF 或应用漏检。JSON 使用固定排序、固定缩进和 UTF-8 编码，不写墙钟时间，因此同一配置和种子重跑时所有文件逐字节一致。

### 2. 运行分析

```bash
python -m meteor_recon analyze \
  --sample /tmp/meteor_sample \
  --output /tmp/meteor_results \
  --overwrite
```

主要结果：

```text
results/
  analysis.json
  detections.json
  candidates.json
  ray_candidates.json
  pairing_evaluations.json
  pairings.json
  unpaired.json
  truth_validation.json
  independent_verification.json
  low_quality_pairs.json
  pairs/pair-001.json
  pairs/pair-001_points.csv
```

### 3. 按配对回看

```bash
python -m meteor_recon inspect --results /tmp/meteor_results
python -m meteor_recon inspect --results /tmp/meteor_results --pair pair-001
```

单配对 JSON 包含：

- 两站候选编号、相机位姿引用、时钟偏差及修正口径；
- 时间修正后的视线夹角、角速度诊断和几何一致性；
- 逐帧同名像点、插值标记与最近帧号；
- 每点三维坐标、视差角、重投影误差、深度范围和深度不确定度；
- 拒收点及原因；
- 直线拟合、速度方向、大气入射方向、辐射点方位/高度角；
- 与已知真值的逐点误差、方向偏差和归因；
- 独立三角化逐点复算结果。

### 4. 独立复算

```bash
python -m meteor_recon recompute \
  --sample /tmp/meteor_sample \
  --results /tmp/meteor_results \
  --pair pair-001 \
  --tolerance-m 1.0 \
  --output /tmp/meteor_results/recomputed.json
```

主三角化采用双射线异面最近点闭式解；独立实现先用双视图投影矩阵 DLT 线性初始化，再用 `scipy.optimize.least_squares` 最小化两站像素重投影残差。两者只共享相机投影模型，不共享三角化求解代码。

## 坐标与相机约定

- 世界坐标：ENU，`x=东`、`y=北`、`z=上`，单位米。
- 相机本体坐标：`x=右`、`y=下`、`z=前`。
- 相机朝向：`yaw_deg` 为从北顺时针的方位角，`pitch_deg` 为仰角，`roll_deg` 为绕光轴滚转。
- 像素中心坐标：整数网格，主点默认在 `((width-1)/2, (height-1)/2)`。
- 反投影：像点经内参归一化为相机坐标射线，再乘 `R_world_camera` 得到从光心出发的世界单位向量。
- 时间修正：`corrected_B_time = recorded_B_time - time_delta`；`time_delta > 0` 表示 B 站时钟标记超前。

## 检测、配对与重建规则

- 检测：中位数绝对偏差（MAD）估计背景和噪声，阈值默认 `5 sigma`，连通域面积不少于 2 像素。质心由连通域内背景扣除后的灰度加权得到；输出峰值灰度、峰值 SNR 和积分 SNR。
- 串轨：按帧序进行常速度预测的近邻关联，默认最多跨 8 帧，门限随间隙小幅增大；候选记录起止帧、起止时间、内部漏检帧和关联距离。
- 配对：先由候选端点给出时钟偏差初值，再在 ±200 ms 窗口内以时间对齐后的射线重投影中位数细化；要求时间重叠至少 80 ms、端点残差不超过 80 ms、持续时间相近；同时检查时间修正后视线夹角、射线最近点正深度比例和逐点重投影中位数。
- 拒收：默认视线夹角小于 `0.35 deg` 时标记 `parallax_too_small`；射线参数小于零或点落到相机后方时标记负深度；重投影超过 4 像素也隔离。
- 深度不确定度：按 `r^2 * sigma_angle / b_perp` 估计，其中 `b_perp` 为基线与平均视线垂直的投影，`sigma_angle` 由像素质心角尺度导出。
- 轨迹可信度：三维点直线最小二乘拟合残差 RMS 超过 80 m 时标记 `trusted=false`。
- 方向定义：`velocity_direction` 和 `atmospheric_entry_direction` 为流星运动方向；`radiant_direction = -velocity_direction`。辐射点方位角从北顺时针，高度角相对地平线。

世界坐标中的角速度向量会受有限基线和透视影响，因此只作为配对诊断量；真正决定同源几何的是时间对齐后的射线交会与重投影一致性。

## 真值归因与低质量标记

`truth_validation.json` 逐配对输出：

- `pairing_mismatch`：两站候选与不同真值事件匹配；
- `time_bias`：估计时钟偏差与真值站点偏差的残差超过阈值；
- `missing_frame_interpolation`：使用了漏检帧插值，并同时给出插值点与非插值点的误差 RMS；
- `insufficient_parallax`：出现小视差拒收点、最小视线夹角过低或相对深度不确定度过大；
- `negative_or_inconsistent_depth`：出现负深度、相机后方的点或重投影不一致；
- `trajectory_position_error_exceeds_limit`、`direction_error_exceeds_limit`、`trajectory_fit_untrusted` 等真值或拟合质量问题。

`low_quality_pairs.json` 汇总所有低质量配对编号和原因。默认阈值可通过 `analyze` 的 `--position-rms-limit-m`、`--position-max-limit-m` 和 `--direction-limit-deg` 调整。

## 配置字段

完整默认配置见 `configs/two_station_sample.json`：

```json
{
  "seed": 20261208,
  "frame_sequence": {
    "count": 50,
    "fps": 100.0,
    "width_px": 640,
    "height_px": 480,
    "background_level": 32.0,
    "noise_sigma": 3.2,
    "psf_sigma_px": 1.35,
    "peak_signal_counts": 155.0
  },
  "meteors": [
    {
      "id": "M001",
      "start_time_s": 0.1,
      "duration_s": 0.3,
      "start_position_enu_m": [-1500, -4000, 90000],
      "velocity_enu_mps": [3500, 8000, -110000]
    }
  ],
  "stations": [
    {
      "id": "A",
      "position_enu_m": [-18000, -12000, 1300],
      "timestamp_offset_ms": 0,
      "missing_frame_ranges": [],
      "camera": {
        "yaw_deg": 61.21974086119186,
        "pitch_deg": 74.29788276188263,
        "roll_deg": 0,
        "intrinsics": {
          "fx_px": 780,
          "fy_px": 780,
          "cx_px": 319.5,
          "cy_px": 239.5,
          "width_px": 640,
          "height_px": 480
        }
      }
    }
  ]
}
```

## 测试

```bash
python -m pytest -q
```

测试覆盖：

- 固定种子双跑逐字节一致；
- 指定帧段漏检在候选中的恢复；
- 相机参数下的已知点三角化及独立复算；
- 零视差与负深度拒收；
- 大拟合残差的不可信标记；
- 默认样本端到端验收。

默认样本为两个 `640x480`、50 帧的站序列，原始 `.npy` 数据约 60 MB；建议把生成和验收目录放在 `/tmp` 或可清理的数据盘。
