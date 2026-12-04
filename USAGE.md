# 矿石分选视觉校正与边缘残差量化系统

面向输送带在线灰度相机的合成基准项目：用固定种子生成矿石颗粒灰度帧序列，
随帧提供**相机偏心径向暗角增益场真值**、**标定板辐照测量点（位置+照度真值）**、
**颗粒轮廓与质心真值**，作为平场除法、照度补偿与边缘残差量化的唯一基准。

全流程仅依赖 `NumPy` + `Pillow` + 标准库 `tkinter`（测试用 `pytest`）。

## 1. 环境准备

```bash
bash scripts/setup_env.sh          # 安装/校验 numpy、Pillow、tkinter
```

- Ubuntu 系统 Python 若缺少 Tk 运行库：`sudo apt-get update && sudo apt-get install -y python3-tk`。
- 本机验证环境：Ubuntu 26.04 / Python 3.14 / NumPy 2.5 / Pillow 13 / Tk 8.6（WSLg 显示 `:0`）。
- 所有入口脚本优先使用 `PATH` 中的 `python3`，并自动回退到预置的
  `/home/liang/.feedback/python-base/bin/python3`（已含全部依赖）；
  也可用 `PYTHON=/path/to/python bash run_batch.sh` 覆盖。

## 2. 快速开始

```bash
bash run_batch.sh     # 一键：环境检查 → 生成数据 → 样例批处理 → 故障集批处理
                      #       → 暗角参数变更事件局部/全量比对 → 验收核对
bash run_gui.sh       # 启动 Tkinter 交互界面（无结果时自动先生成并批处理）
bash run_tests.sh     # 运行 pytest 测试套件
```

或分步执行：

```bash
python3 -m orevision.cli generate                      # 生成 data/sample 与 data/faulty
python3 -m orevision.cli batch --dataset sample       # 合法样例批处理 → output/sample_batch
python3 -m orevision.cli batch --dataset faulty      # 故障注入集 → output/faulty_batch
python3 -m orevision.cli event --event events/vignette_change_demo.json
python3 -m orevision.cli verify                      # 验收核对（含事件一致性）
python3 -m orevision.cli gui                         # 交互界面（--smoke 自检后自动退出）
```

同一 `config/default.json` 同时驱动批处理与 GUI，批处理结果即界面数据源。

## 3. 固定种子数据集

`python3 -m orevision.cli generate` 输出：

```
data/sample/
  dataset.json                         # 序列清单（30 帧：cam_main 24 + cam_side 6）
  cameras.json                         # 两台相机的暗角/照度真值参数 + gain_peak
  calibration/calibration_<cam>.json   # 6×4 标定板辐照测量点 id,x,y,illuminance
  frames/frame_0000.png ...            # 8-bit 灰度帧（640×480，固定种子）
  frames/frame_0000.json ...          # 随帧参数：帧号/相机/标定点点位/真值路径
  truth/contours/frame_0000.json       # 每颗粒：48 点轮廓、质心、面积等效直径、Feret
  truth/vignette_<cam>.npz             # gain_radial / attenuation_radial /
                                       # light_atten / illuminance / combined_attenuation
data/faulty/                           # 10 帧，注入各类故障（见第 7 节）
```

成像模型（`orevision/optics.py`，生成器与校正算法共用口径）：

- 偏心径向暗角：`A_rad = 1/(1 + p2·ρ² + p4·ρ⁴)`，`ρ` 以偏心中心
  `(cx_ratio·W, cy_ratio·H)` 为原点、`R0=0.5·hypot(W,H)` 归一化；
  中心相对画面右下方偏移，使左上角最远最暗。校正增益 `G_rad = 1/A_rad`。
- 输送方向照度衰减：沿图像 y 轴（远端在 y=0）的线性/二次渐变 + 横向灯照曲率，
  即标定板照度真值场 `E(x,y)`。
- 渲染顺序：皮带/矿石反射率场景（颗粒为平滑随机多边形 + 内部纹理，SSAA 抗锯齿）
  → 乘性 `A_rad·E_light` → 随暗区增强的低照噪声 + 少量泊松噪声 → 量化 uint8。

相同种子重复生成的全部文件字节一致（有测试覆盖）。

## 4. 处理流水线

1. **输入校验**（`io_data.py`）：帧文件存在性、PNG 尺寸 = 配置期望、
   帧号连续性（按清单位置）、标定点点位在 `[0,W]×[0,H]` 内。
   不合格帧在 **stderr** 输出 `E_INPUT ...`（含帧号/点号/原因）并跳过，
   同时写入 `reports/input_errors.csv|json`。
2. **第一级 平场除法**（`correction.py::apply_flat_field`）：
   大尺度高斯低通（σ=22）+ 12×16 粗网格稳健中位数构建低频背景；
   以相机标定偏心中心为先验，迭代稳健加权拟合
   `log B = a0 + a2·ρ² + a4·ρ⁴ + bx·x/W + by·y/H`（线性项吸收输送照度缓变，
   不进入应用增益）；应用 `G = exp(-(a2ρ²+a4ρ⁴))`，并钳制
   `G ≤ cap_factor(1.2) × 暗角真值峰值 gain_peak`。输出中间校正帧、
   `gain/*.png` 伪彩色场、`gain_npy/*.npy` 与 `flat_params.csv`。
   平场后四角/中心稳健亮度偏差超过 `flat_residual_threshold` 或网格残余 RMS 超阈
   → stderr `E_FLAT` 并在报告中记 `FLAT_RESIDUAL`。
3. **第二级 多项式照度补偿**（`correction.py::fit_and_compensate_illumination`）：
   对标定点像素坐标拟合 x、y 次数均 ≤4（默认各 3 次，16 个系数）的二元多项式曲面；
   MAD 稳健剔点（带 0.5% 绝对下限保护）；点数/秩不足 → `E_FIT`（stderr + 帧标记，
   该帧最终图回退为中间帧）；拟合相对 RMSE > 3% → `E_FIT_RESIDUAL`。
   曲面按均值归一化后逐帧除法补偿，输出最终校正图与 `fit_coefficients.csv`。
4. **边缘与形态测量**（`edges.py`）：
   - Sobel 梯度（先 σ=1.1 高斯抑制噪声）；对真值轮廓每点沿外法向 ±6px、
     0.5px 步长采样梯度，亚像素抛物线插值定位峰位，得**法向边缘定位残差**；
     峰强低于 `edge_peak_strength_min` 视为弱边缘（暗区模糊）并按搜索半径计罚。
   - 最终图 Otsu 阈值 + 形态学 + 纯 NumPy 连通域分割颗粒，面积等效直径
     `d=2√(A/π)`，与真值按质心/半径容差贪心匹配；输出逐颗粒
     `per_particle.csv` 与按尺寸分档（S<20 / M[20,32) / L[32,46) / XL≥46 px）
     的直径偏差 `diameter_bias_by_size.csv`。
5. **分区报告**（`regions.py` + `report.py`）：四角 ROI（各 22%W×24%H）与
   中心 ROI（32%W×36%H）；ROI 外颗粒归 `MID` 不污染角区统计。
   输出 `region_stats.csv`（逐帧逐区：校正前后残差、下降率、各阶段角/中心亮度比、
   标记）与 `region_report.json|csv`（跨帧汇总，自动标出
   `residual_drop_insufficient` / `residual_absolute_high` /
   `brightness_ratio_far_from_1`）。
6. **不合格清单**（`report.py::classify_frame`）：按平场残余、照度拟合、
   最终边缘残差（帧池化 RMS / 角区均值 / 最差角区 / 最差颗粒四级阈值）筛帧，
   生成 `failed_frames.csv`、`action_list.csv`、`recheck_list.json`，
   原因码 `FLAT_RESIDUAL` / `ILLUM_FIT` / `DARK_EDGE_RESIDUAL`，
   处置映射：平场/暗区边缘 → `RESHOOT`（重拍），照度拟合 → `RECALIBRATE`（重标定）。
7. **参数变更事件与增量重算**（`events.py`）：事件 JSON 指定相机与参数变更；
   合并进相机参数表并重算 `gain_peak`；仅对目标相机帧跑局部重算
   （`output/event_demo/local`），同时用同一有效参数表全量重算
   （`output/event_demo/full`），对重叠帧的 `raw/mid/final/gain/illum_norm`
   数组逐像素比对，输出 `recompute_diff.json|csv` 差异清单。
8. **交互界面**（`gui.py`）：四图同屏（原始/中间/最终/增益场）、帧号下拉/前后切换、
   关键指标表、分区残差柱状图（前/后）、分区表、本帧判定横幅；
   “不合格清单”窗口含校正不合格帧与 E_INPUT 跳过点两个页签，双击跳转；
   可打开验收报告与真值/检测/分区叠加图；“运行/刷新批处理”后台线程执行。

## 5. 主要产物（`output/<run>/`）

| 路径 | 内容 |
| --- | --- |
| `frames` 等价目录 `mid/ final/ gain/ overlay/` | 中间帧、最终帧、增益伪彩色、核对叠加图 |
| `gain_npy/frame_XXXX_gain.npy` | float32 径向增益场（用于与真值逐像素核对） |
| `metrics/frame_XXXX.json` | 单帧全部参数/系数/残差/分区/颗粒明细 |
| `reports/frame_residual_stats.csv` | 逐帧残差统计与判定 |
| `reports/per_particle.csv` | 逐颗粒残差与直径偏差 |
| `reports/diameter_bias_by_size.csv` | 尺寸分档直径偏差 |
| `reports/region_stats.csv` / `region_report.json` | 分区校正效果报告 |
| `reports/flat_params.csv` / `fit_coefficients.csv` | 径向增益参数 / 照度多项式系数 |
| `reports/failed_frames.csv` / `action_list.csv` / `recheck_list.json` | 重拍/重标定清单 |
| `reports/input_errors.csv|json` | E_INPUT 明细 |
| `reports/run_summary.json` / `acceptance_report.json` | 运行摘要 / 验收结论 |
| `output/event_demo/recompute_diff.json|csv` | 局部 vs 全量逐像素差异清单 |

## 6. 验收结果（固定种子默认配置）

`python3 -m orevision.cli verify` 输出 `ACCEPTED`，关键指标：

- 平场后四角/中心亮度比最大偏差 **0.067**（阈值 0.12），两级校正后 **0.053**（阈值 0.06）；
  估计径向增益场对暗角真值的中位相对 RMSE **≈2.2%**（阈值 10%）。
- 暗角四区颗粒法向边缘 RMS 均值 **2.14 px → 0.79 px，下降 63%**（验收要求 ≥50%）；
  中心亮区 **0.87 → 0.77 px**（无恶化，增长为负且绝对量 <2.2 px）。
- 颗粒形态直径面积等效偏差：各尺寸档平均绝对相对偏差 **0.9%–4.4%**，匹配率 439/443。
- 暗角参数变更事件：局部重算 24 帧 vs 全量 30 帧中 24 个受影响帧，
  5 个数组/帧共 120 组比对 **max_abs_diff = 0、差异像素 = 0（逐像素完全一致）**。
- 故障集覆盖：`missing_image`(frame_0003)、`size_mismatch`(frame_0006, 600×400)、
  `frame_no_gap`(frame_0005 帧号 9)、`point_out_of_range`(frame_0002 点 P_BAD) 四类
  E_INPUT；`E_FIT`(frame_0008 仅 6 点 <16 系数)、`E_FIT_RESIDUAL`(frame_0004 RMSE 7.7%)、
  `E_FLAT`(frame_0009 左上角额外遮挡，残余 0.56)；不合格清单给出
  frame_0004/0008 → 重标定、frame_0009 → 重拍（平场残余+暗区边缘残差）。

> 数值随代码/配置调参可能小幅变化；以本机重新运行 `run_batch.sh` 后生成的
> `output/sample_batch/reports/acceptance_report.json` 为准。

## 7. 故障注入说明（`data/faulty`）

| 帧 | 注入 | 期望行为 |
| --- | --- | --- |
| frame_0002 | 标定点 `P_BAD=(720,120)` 越界 | `E_INPUT point_out_of_range`，跳过该帧 |
| frame_0003 | 图像文件缺失 | `E_INPUT missing_image`，跳过 |
| frame_0004 | 照度值叠加高频失配波形 | `E_FIT_RESIDUAL` → ILLUM_FIT → 重标定 |
| frame_0005 | 随帧帧号改为 9（断号） | `E_INPUT frame_no_gap`，跳过 |
| frame_0006 | 图像写成 600×400 | `E_INPUT size_mismatch`，跳过 |
| frame_0008 | 标定点点位仅 6 个 | `E_FIT`（不足以确定 16 系数）→ 重标定 |
| frame_0009 | 左上角局部遮挡/脏污额外衰减（超出真值参数 + 增益上限钳制） | `E_FLAT` + 暗区边缘残差 → 重拍 |
| frame_0000/0001/0007 | 正常帧 | 正常处理（个别临界残差按阈值标记） |

## 8. 代码结构

```
orevision/
  config.py       配置加载（config/default.json）
  optics.py       径向暗角/照度真值解析模型（生成与校正共用）
  synth.py        固定种子样本生成器 + 故障注入
  io_data.py      数据集读取与 E_INPUT 校验
  correction.py   一级径向平场 + E_FLAT；二级多项式照度拟合 + E_FIT
  edges.py        Sobel 梯度、法向残差、Otsu/连通域分割与直径
  regions.py      四角/中心 ROI 与亮度比
  report.py       聚合 CSV/JSON 报告与不合格清单分类
  events.py       参数变更事件、局部/全量重算逐像素比对
  acceptance.py   三条验收标准自动核对
  pipeline.py     端到端编排与产物落盘
  gui.py          Tkinter 界面
  cli.py          generate/batch/event/verify/gui 入口
tests/test_orevision.py  6 项测试（确定性/校验/管线/事件/验收/GUI 冒烟）
config/default.json      全部阈值与路径（GUI 与批处理共享）
events/vignette_change_demo.json  暗角参数变更事件示例
```
