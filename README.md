# 工业零件多相机尺寸测量站离线标定工具

本项目从按相机分组的平面标定板角点观测和跨相机同名像点出发，完成：

- 逐帧角点完整性、重复编号、未知编号、像素越界检查；
- 每台相机独立的内参、主点、径向畸变 `k1/k2` 初始化与非线性优化；
- 基于同步标定板位姿建立统一世界坐标系；
- 相机外参、相机间相对位姿和全局光束法平差；
- 同名像点的确定性 RANSAC 三角化、误匹配剔除和逐点不确定度；
- 覆盖不足、退化姿态、畸变异常、相对位姿退化和异常同名点检测；
- 可被独立复核器重新读取和比对的 JSON 质量报告。

实现只依赖 Python 3 标准库和 NumPy，不依赖 OpenCV/SciPy。

## 环境准备

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m multicam_calib --version
```

本仓库已在 Python 3.14 + NumPy 2.5.5 下运行。NumPy 的矩阵运算、SVD 和最小二乘结果在相同输入、相同参数和相同平台下可复现；流程不含未播种随机数。

## 快速运行

仓库已包含确定性合成样本 `data/synthetic` 和示例报告 `reports/calibration_report.json`。

```bash
./run_sample.sh
```

等价的分步命令：

```bash
python3 -m multicam_calib generate \
  --output data/synthetic \
  --seed 20261130 \
  --noise-px 0.05

python3 -m multicam_calib calibrate \
  --input data/synthetic \
  --board data/synthetic/board.json \
  --thresholds configs/default_thresholds.json \
  --max-iter 50 \
  --convergence 1e-8 \
  --report reports/calibration_report.json

python3 -m multicam_calib verify \
  --report reports/calibration_report.json \
  --input data/synthetic \
  --board data/synthetic/board.json
```

`generate` 会写出 `board.json`、`observations.json` 和 `ground_truth.json`。`calibrate` 在输入目录存在 `ground_truth.json` 时会自动加入真值精度核验；也可用 `--ground-truth` 显式指定。

## 命令行

```text
python3 -m multicam_calib generate --output DIR [--seed N] [--noise-px PX]

python3 -m multicam_calib calibrate \
  --input INPUT \
  [--board BOARD.json] \
  [--thresholds THRESHOLDS.json] \
  [--max-iter N] \
  [--convergence FLOAT] \
  [--camera-max-iter N] \
  [--seed N] \
  [--ground-truth GROUND_TRUTH.json] \
  --report REPORT.json

python3 -m multicam_calib verify \
  --report REPORT.json \
  --input INPUT \
  [--board BOARD.json]
```

`--input` 可以是单个观测 JSON，也可以是包含 `observations.json` 的目录。若目录中没有 `observations.json`，还支持 `cameras/*.json` 的分相机文件布局。

## 输入格式

### 标定板参数

`board.json` 定义规则格点标定板。标记编号按 `marker_ids` 二维数组给定，坐标为标定板局部 `XY` 平面坐标，单位为 mm。

```json
{
  "schema_version": "1.0",
  "cols": 9,
  "rows": 7,
  "spacing_mm": 20.0,
  "origin_mm": [-80.0, -60.0],
  "marker_ids": [[0, 1, 2, 3, 4, 5, 6, 7, 8], "..."],
  "units": "mm"
}
```

### 角点观测与同名点

```json
{
  "schema_version": "1.0",
  "cameras": [
    {
      "id": "cam0",
      "width": 1600,
      "height": 1200,
      "frames": [
        {
          "frame_id": "pose_000",
          "marker_ids": [0, 1, 2],
          "pixels": [[612.4, 501.1], [642.0, 502.3], [671.8, 503.4]]
        }
      ]
    }
  ],
  "tie_points": [
    {
      "point_id": "P000",
      "observations": [
        {"camera_id": "cam0", "frame_id": "pose_004", "pixel": [668.68, 687.34]},
        {"camera_id": "cam1", "frame_id": "pose_004", "pixel": [689.36, 680.08]}
      ]
    }
  ]
}
```

约定：

- `frame_id` 相同的帧表示同一同步时刻的同一标定板位姿，用于跨相机建立外参链路；
- 默认要求每帧包含标定板配置中的全部标记；可在阈值配置中关闭 `require_complete_board` 并设置 `min_markers_per_frame`；
- 每个同名点的每个相机最多保留一个观测，重复观测会被记录并忽略；
- 标定板格点坐标以 `board.json` 为准，图像坐标单位为 pixel。

## 处理流程

1. **输入校验**：逐帧检查缺失、重复、未知标记编号、非有限值、越界像素和可用标记数；坏帧标记为不可用并进入缺陷表。
2. **单相机标定**：平面 DLT 单应估计 + Zhang 约束初始化，再以重投影残差和弱畸变先验联合优化 `fx, fy, cx, cy, k1, k2` 与各帧标定板位姿。倾斜角过小或投影面积过小的帧被剔除；有效帧不足或姿态多样性不足时，该相机明确失败，且绝不借用其他相机内参。
3. **统一世界系**：选择有效标定帧最多的相机为基准。利用同步 `frame_id` 的标定板位姿求取相机间相对变换，再平均得到各相机外参；无同步标定板链路的相机不会被强行赋值。
4. **初始三角化**：对每个同名点枚举两视图最小样本，做 DLT 三角化、正深度检查、全观测重投影一致性检查，选择最大一致集合并用完整畸变模型精化；低视差、观测不足、负深度和误匹配均给出拒收原因。
5. **光束法平差**：以重投影误差为目标，同时优化所有相机内参、非基准相机外参、同步标定板世界位姿、同名点三维坐标和畸变弱先验。迭代上限、收敛阈值、迭代残差历史全部写入报告。
6. **最终复核与质量检测**：使用平差后的相机参数重新三角化，生成三维点表、不确定度、拒收表；检测覆盖、退化位姿、相对基线、畸变范围和异常同名点。
7. **独立复核**：`verify` 重新读取输入和报告，校验输入 SHA-256，并用报告中的参数重算标定板及同名点重投影误差。

## 质量报告结构

报告为 UTF-8 JSON，主要字段如下：

- `input`：输入文件、SHA-256、标定板 SHA-256；
- `configuration`：阈值、平差迭代上限、收敛阈值；
- `validation.cameras[*]`：每台相机的总帧数、可用帧数、不可用帧的稳定错误码、覆盖率和图像象限分布；
- `calibration.cameras[*]`：内参、外参、可用帧、退化帧、逐帧诊断、失败原因；
- `calibration.relative_poses`：相机对相对变换、旋转夹角、光轴夹角、基线和退化判定；
- `calibration.world_board_poses`：统一世界坐标系中的各同步标定板位姿；
- `bundle_adjustment`：平差前后重投影统计、参数数量、每次迭代的残差与代价变化；
- `triangulation.accepted/rejected`：三维点坐标、参与/剔除相机、逐点重投影误差、深度、视差、协方差和拒绝原因；
- `defects`：稳定缺陷码、严重级别、关联相机/帧/点及量化阈值；
- `quality_summary`：总体状态、可用性、失败相机、缺陷计数和平差前后 RMS；
- `ground_truth_verification`：存在真值时给出内参、外参、三角化、误匹配、退化姿态和失败相机的逐项核验。

坐标约定：

- 相机位姿字段 `camera_to_world_R/t_mm` 将相机坐标变换到统一世界坐标；
- `camera_center_mm` 是相机光心在世界坐标中的位置；
- 相对位姿字段 `from_camera -> to_camera` 满足 `X_to = R_from_to @ X_from + t_from_to_mm`；
- 世界坐标系原点位于基准相机光心，坐标轴与基准相机一致。

## 合成验收场景

`data/synthetic` 包含 5 台相机、9×7 标定板、同步多姿态帧、跨相机同名点和真值：

- `cam0`：8 帧有效，基准相机；
- `cam1`：1 帧缺少 2 个标记，帧不可用；
- `cam2`：包含 1 帧近前向退化姿态，其与光轴倾角约 `0.34°`，被剔除；
- `cam3`：1 帧重复标记编号，帧不可用；与 `cam0` 基线约 `52 mm`，触发相对位姿退化告警；
- `cam4`：仅 2 帧有效，有效帧不足，内参标定失败；其余相机不得替代其内参；
- 同名点包含 3 个误匹配、1 个远距离低视差点、1 个单相机观测点。

本次提交的示例报告量化结果：

- 4 台相机成功标定，`cam4` 按有效帧不足被拒绝；
- 标定板重投影 RMS 从 `0.490 px` 降至 `0.070 px`；
- 36 个三维同名点被接受，2 个因低视差/观测不足被拒收；
- `P007/P017/P023` 对应误匹配相机全部被 RANSAC 识别；
- 与真值比较：最大焦距相对误差 `0.276%`，最大主点误差 `4.37 px`，最大相机中心误差 `2.87 mm`，最大旋转误差 `0.150°`，同名点三维坐标平均误差 `0.610 mm`、最大误差 `0.715 mm`；
- `ground_truth_verification.passed = true`，`verify` 独立复核通过。

## 退出码

| 退出码 | 标识 | 含义 |
|---:|---|---|
| 0 | - | 正常完成；可能包含部分相机失败，但至少有 2 台可用相机 |
| 2 | `INPUT_NOT_FOUND` / `BOARD_CONFIG_NOT_FOUND` | 输入路径或标定板文件缺失 |
| 3 | `OBSERVATION_FORMAT_INVALID` / `BOARD_FORMAT_INVALID` / `THRESHOLD_CONFIG_INVALID` | 格式或配置错误 |
| 4 | `ALL_CAMERAS_FAILED` / `INSUFFICIENT_CALIBRATED_CAMERAS` | 全部相机失败或可用相机少于 2 台 |
| 5 | `UNEXPECTED_INTERNAL_ERROR` / `REPORT_WRITE_FAILED` | 内部或报告写入失败 |
| 6 | `REPORT_VERIFICATION_FAILED` | 独立复核失败 |

失败时 stderr 首行固定为 `ERROR <CODE>: <message>`，机器可稳定解析。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖几何三角化、报告独立复核、缺失输入/损坏 JSON 的退出码，以及全部相机失败时的非零退出码和失败报告。

## 目录

```text
multicam_calib/          标定、平差、三角化、报告与复核实现
configs/                 默认阈值配置
data/synthetic/          自带合成观测、标定板和真值
reports/                 示例结构化质量报告
tests/                   自动化测试
run_sample.sh            一键复现脚本
```
