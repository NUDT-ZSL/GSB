# 衬砌纹理全景拼接质量复核工具

本仓库提供一个不重跑归档拼接程序的离线复核流程：读取既有拼接全景、源帧分块扫描、里程标定、缝线记录与源帧索引，先做几何/位深/覆盖一致性校验，再完成多尺度局部画质评估、四类失真分区、逐缝段错位与亮度阶跃计量、源帧归因、三档返工分档，以及带里程刻度的热力图和返工优先级清单。

样本由固定种子脚本生成，无需联网或外部数据。

## 环境准备

WSL Ubuntu 下：

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

依赖仅为 NumPy 与 Pillow。

## 快速运行

```bash
# 1. 生成固定种子样本（已有 data/ 时可跳过）
python -m tunnel_qc.cli generate --out data

# 2. 校验并执行完整复核，输出到 outputs/
python -m tunnel_qc.cli inspect \
  --data data \
  --out outputs \
  --thresholds config/thresholds.json

# 3. 重复执行两次并比对全部输出哈希
python -m tunnel_qc.cli verify \
  --data data \
  --thresholds config/thresholds.json \
  --out-manifest outputs/repeatability_manifest.json

# 4. 测试
python -m pytest -q tests
```

`inspect` 在输入不合法时返回业务拒绝码并停止统计；在验收自检失败时返回码 3；正常完成返回 0。

## 输入契约

```text
data/
  panorama.png                 8-bit 单通道灰度，既有拼接全景
  blocks/frame_00.png ...      8-bit 单通道灰度源帧
  source_index.json            源帧索引：x0、尺寸、覆盖列、左右重叠、stitch 边界
  mileage_calibration.csv      里程标定：mileage_m, pixel_column
  seams.csv                    缝段记录：seam_id, segment_id, x_column, y_start/y_end
  reference_nominal.png        可选：样本生成器附带的干净参考图
  ground_truth.json            样本真值（验收用，复核流程不作为输入）
```

复核时不会重新运行归档拼接器。流程只按源帧索引将源帧硬切复合成一张“名义参考全景”，用于计算既有全景的局部差异。这样既能定位拼接引入的失真，又不需要重跑整幅拼接。

### 拒绝码

输入校验失败时写出 `outputs/validation.json`，其中 `statistics_run: false`，并返回首个主业务码和全部问题明细：

| 业务码 | 含义 |
|---|---|
| `E_INPUT_MISSING` | 缺少全景、索引、里程表或缝线表 |
| `E_INPUT_INVALID` | CSV/JSON 无法解析，或缝段记录非法 |
| `E_GEOMETRY_MISMATCH` | 全景/源帧尺寸与索引不一致 |
| `E_BITDEPTH_MISMATCH` | 图像不是声明的 8-bit 单通道灰度 |
| `E_INDEX_SCHEMA` | 源索引结构错误或帧 ID 重复 |
| `E_INDEX_COVERAGE_GAP` | 源帧覆盖存在空洞或未覆盖全景尾部 |
| `E_INDEX_OVERLAP_MISMATCH` | 重叠列、stitch 边界或 coverage 自相矛盾 |
| `E_MISSING_SOURCE_FRAME` | 索引引用但文件缺失 |
| `E_SEAM_OUT_OF_BOUNDS` | 缝线 x/y 坐标越界 |
| `E_SEAM_FRAME_REFERENCE` | 缝段引用了不存在的源帧 |
| `E_MILEAGE_PIXEL_MISMATCH` | 里程-像素列不满足同一线性映射，或标定未覆盖全宽 |
| `E_CALIBRATION_INVALID` | 标定点不足或行列不单调 |

## 指标与尺度

每个尺度都在整幅全景上滑动取窗，窗口重叠 50%，末窗贴边以保证全图覆盖：

| 尺度 | 窗口/步长 | 主要捕捉 |
|---|---|---|
| `fine` | 16 / 8 px | 局部纹理发虚、短尺度错位细节 |
| `medium` | 32 / 16 px | 拼缝错位与边缘重影 |
| `coarse` | 64 / 32 px | 低频亮度阶跃、照明漂移 |

每个窗口输出：

- 局部 PSNR（与名义参考比较，60 dB 封顶）
- 窗口级 SSIM（均值/方差/协方差公式）
- MAE、平均亮度差 `mean_delta`
- 结构残差 `structural_residual`（梯度幅值差均值）
- 高频能量比 `hf_ratio`（全景/参考 Laplacian 能量比的开方）

逐窗指标写入 `window_metrics.csv`；各尺度画质图和尺度加权合图分别写为 `heatmap_*.png` 与 `heatmap_multiscale.png`，均带里程刻度与缝线标记。

## 分区与冲突归并

四类：`clear`、`blur`、`misalignment`、`brightness`。

1. 逐窗按亮度差、结构残差、SSIM 降幅、高频能量比计算可解释的类别置信度。
2. 多尺度窗口按 `fine 0.34 / medium 0.40 / coarse 0.26` 做置信度加权投票，生成全图标签。
3. 小于 `min_component_area` 的孤岛按 4 邻域多数类合并。
4. 每个缝段在 `x ± seam_band_half_width` 的法向带内只允许一个类别：有可信物理缝段特征时以计量结果为准，否则取带内窗口多数类。这样同一缝段不会被同时标成模糊与错位。
5. 输出 `partition_mask.png`、`partition_overlay.png`、`partition_boundaries.json`（类别面积、边界像素数、连通分量与缝段结论）。

## 缝段计量

对每条垂直缝，在左右各 `2 × normal_half_width` 的法向探测带内，把既有全景与其对应源帧比较：

- 分别估计左/右贡献相对源帧的纵向位移，缝两侧位移之差即 `subpixel_displacement_px`；正值表示右侧相对左侧下移。
- 对齐后分别估计左右贡献的亮度偏移，二者之差即 `brightness_delta_luma`。
- 置信度由归一化互相关峰值、峰旁裕度、上下半段稳定性以及亮度行差离散度得到。
- `hf_balance_ratio = min(hf_left_ratio, hf_right_ratio)`，用于判断纹理发虚。
- `cause` 区分 `stitch_misalignment`、`stitch_brightness_step`、`stitch_blur`、`texture_variation_only`、`none`。

原始量保存在 `seam_measurements.csv`。分档阶段只读这些量，不修改位移、亮度或高频比。

## 源帧归因

对每个失真分区/缝段：

1. 候选帧为覆盖列与分区相交的源帧。
2. 在候选帧独占贡献列内计算残差证据：MAE、梯度残差、亮度差、高频损失。
3. 只有重叠带相交的帧按 0.72 权重降级，避免把“相邻帧也看到了异常”误判为主责。
4. 若最高分候选差距在 5% 以内，改用二者重叠带内残差证据决定主责/次责。

结果写入 `attribution.json`；每个缝段的 `primary_frame` / `secondary_frame` 同时进入分档表和优先级清单。

## 三档分档

阈值位于 `config/thresholds.json` 的 `grading`：

| 条目 | 观察阈值 | 返工阈值 |
|---|---|---|
| 位移 | 1.0 px | 2.0 px |
| 亮度阶跃 | 6 luma | 12 luma |
| 高频能量比 | ≤ 0.82 | ≤ 0.62 |

只要任一条目达到返工即判 `rework`；否则任一条目达到观察即判 `observe`；否则 `pass`。阈值变化只会重算 `seam_grades.csv` / `rework_priority.csv` 与分档理由，`seam_measurements.csv` 中的原始量保持逐字节一致。测试对此有专门断言。

## 输出清单

| 文件 | 内容 |
|---|---|
| `validation.json` | 接受/拒绝结果与业务码 |
| `window_metrics.csv` | 29,424 条逐窗多尺度指标 |
| `heatmap_fine/medium/coarse.png` | 分尺度画质热力图，带里程刻度 |
| `heatmap_multiscale.png` | 四联画质图：三个尺度 + 合成 |
| `partition_mask.png` | 四类分区掩码 |
| `partition_overlay.png` | 全景上的彩色分区叠加与缝线 |
| `partition_boundaries.json` | 分区边界、连通分量、缝段归并结论 |
| `seam_measurements.csv` | 逐缝段原始位移/亮度/置信度 |
| `seam_grades.csv` | 分档、理由、依据指标 |
| `rework_priority.csv` | 返工优先级清单（返工在前，观察在后） |
| `attribution.json` | 分区与逐缝段源帧归因排序 |
| `diagnostics.json` | 校验、尺度语义、分区、计量、分档、阈值总报告 |
| `source_index_snapshot.json` | 源索引 + 文件哈希 + 冻结计量 + 诊断结论 |
| `comparison_baseline.json` | 下一轮返工前后按 `segment_id` 比对的稳定基线 |
| `acceptance_report.json` | 独立 SSIM 对照与已知真值验收结果 |
| `repeatability_manifest.json` | 两次完整执行的输出哈希清单 |

## 固定样本与验收

样本全景为 2075 × 700 px，5 px/m，覆盖 K1+000 至 K1+415。12 个源帧、每帧 200 × 700 px、相邻重叠 50 px。

已知缺陷：

- K1+240 至 K1+310：`F07`、`F08` 整体下移 2 px，缝段实测 `+2 / 0 / -2 px`。
- K1+345：`F10` 亮度整体 +16，缝段实测 `+16 / -16 luma`。
- K1+065 附近、K1+100 至 K1+135、K1+170 至 K1+205：不同强度高斯模糊，含一处模糊与 1 px 错位混合缝。

当前样本验收结果：

- 22 个缝段位移误差 ≤ 0.75 px，亮度误差 ≤ 1.0 luma。
- 29,424 个窗口的 SSIM 与独立逐窗实现最大绝对差为 0.0。
- 5 个已知失真区域类别全对，主责帧全对；K1+240 错位区由重叠带残差在 `F07` / `F08` 近分时判 `F07` 主责、`F08` 次责。
- 两次完整执行的全部 18 个输出文件哈希一致。

测试覆盖：输入拒绝码、真值计量、分区与归因、独立 SSIM、阈值只改分档不改原始量、双次运行字节级一致性。
