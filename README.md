# 驾校训练录像回放分析器

本项目从零实现一套可本地运行的科目二/科目三训练录像分析流水线。输入由固定种子生成器产生，不依赖真实录像。程序只使用 Python 标准库与 NumPy。

流水线依次完成：

1. 逐帧 RGB 颜色直方图、梯度边缘密度和块匹配运动残差提取。
2. 三分量加权联合度量、滑动中位数/MAD 自适应阈值、候选切点与非极大值抑制。
3. 时间戳缺口、运动方向翻转、光照突变等假切点剔除。
4. 短片段与相邻镜头的相似度合并，并保护强真实切点。
5. 起步、转向、换道、停车操作事件划分。
6. 镜头—事件关联、可回溯剪辑点建议和真值验收。
7. 参数修改后的增量分析与同参数全量重算逐帧一致性审计。

## 环境

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

要求 Python 3.10+ 和 NumPy 1.24+。

## 快速运行

```bash
python3 run_analysis.py --output-dir artifacts/analysis
```

等价的模块入口：

```bash
python3 -m driver_analyzer --output-dir artifacts/analysis
```

默认样本包含 360 帧、30 fps，固定种子为 `42`。数据、特征和真值会缓存在输出目录；使用 `--regenerate` 可强制重新生成和提取。

## 参数调整

主分析参数：

所有镜头/事件长度参数均以帧为单位。

```bash
python3 run_analysis.py \
  --output-dir artifacts/analysis \
  --hist-weight 0.45 \
  --edge-weight 0.35 \
  --motion-weight 0.20 \
  --threshold-multiplier 3.0 \
  --min-shot-length 14
```

同一次运行还可指定增量参数：

```bash
python3 run_analysis.py \
  --output-dir artifacts/analysis \
  --updated-hist-weight 0.52 \
  --updated-edge-weight 0.31 \
  --updated-motion-weight 0.17 \
  --updated-threshold-multiplier 3.2 \
  --updated-min-shot-length 16
```

若省略 `--updated-*`，程序会构造一组默认调整值，仍会执行增量与全量一致性审计。

## 输出文件

主分析结果位于 `--output-dir`：

| 文件 | 内容 |
| --- | --- |
| `dataset.npz` | 固定种子帧序列与逐帧时间戳 |
| `dataset_meta.json` | 数据形状、种子和生成器版本 |
| `ground_truth.json` | 解析真值：真实切点、镜头、事件与已知非切点异常 |
| `histograms.csv` | 每帧 RGB 各通道归一化颜色直方图 |
| `features.npz` | 原始特征缓存：直方图、边缘密度、块运动网格、残差等 |
| `metric_schema.json` | 度量公式、文件位置与复算口径 |
| `metrics.csv` | 每帧原始分量、归一化分量、权重、联合度量、阈值和公式校验 |
| `boundaries.json` | 候选、抑制、假切点剔除、合并、最终边界及逐边界依据 |
| `events.json` | 起步、转向、换道、停车区间与事件特征 |
| `associations.json` | 事件跨越的镜头、切换标记、建议剪辑点和逐帧回溯链接 |
| `validation.json` | 边界查全查准、假切点、事件 IoU、合并保护验收 |
| `affected_intervals.json` | 增量重算的依赖范围与影响区间 |
| `consistency.json` | 增量结果与同参数全量重算的逐帧一致性报告 |
| `analysis_report.md` | 面向分析员的可读摘要 |

`incremental/` 下保存更新参数对应的 `metrics.csv`、边界、事件、关联、验收和全量等价报告。

## 度量定义

边界帧 `t` 比较 `t-1` 与 `t`。所有原始分量均只依赖相邻帧，不使用整段视频的拟合参数：

- 颜色直方图距离：RGB 每通道使用归一化直方图，计算 Bhattacharyya 距离，再对三通道取平均。
- 边缘密度：梯度幅值超过阈值的像素占比；其变化为相邻帧密度绝对差。
- 块匹配残差：非重叠块在给定搜索半径内寻找最小中心化 SAD，再取全部块平均。
- 联合度量：`hist_score`、`edge_score`、`motion_score` 按归一化权重线性合成。
- 自适应阈值：`滑动中位数 + multiplier × 1.4826 × 滑动MAD + floor`。
- 置信度：`1 - exp(-超出阈值幅度 / 局部尺度)`。

`metrics.csv` 中的 `formula_check` 可直接核对联合度量。每行的 `trace` 使用方式见 `associations.json`，例如 `metrics.csv#frame=214`。

## 假切点与合并

样本刻意包含：

- 第 100 帧时间戳缺口，但局部运动方向连续；
- 第 320 帧颜色直方图不变但运动方向翻转；
- 第 338 帧进出隧道式亮度突变；
- 第 352 帧开始的短噪声尾段。

`boundaries.json` 会分别记录 `timestamp_gap_with_continuous_local_motion`、`motion_direction_flip_with_nearly_unchanged_histogram`、`abrupt_illumination_change_without_geometry_change` 等剔除原因。短尾段合并在 `merge` 中记录删除边界、度量区间、相似度和边界强度；真实切点受颜色与边缘双强条件保护。

## 增量口径

固定参数下，原始特征缓存可直接复用。权重影响全部联合度量；滑动阈值、非极大值抑制、短片段合并和事件划分具有全局判定依赖，因此当前支持的三类调参会把受影响范围标记为整段视频，但不会重新提取原始特征。`consistency.json` 同时执行一次独立的全量路径，并逐帧比较：

- 联合度量；
- 镜头编号；
- 事件标签；
- 边界清单与事件元数据。

任何分歧会写入 `first_divergence_frame` 和 `first_divergence_reason`；命令返回码为 `2`。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖固定种子确定性前提下的度量复算、真实边界、假切点剔除、短片段保护、四类事件、关联回溯、增量和全量逐帧一致，以及 CLI 输出完整性。
