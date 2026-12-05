# 道路巡检接缝处理内核

本项目实现一套可本地、可重复运行的道路图像序列处理链路：固定种子生成样本，逐段光照校正，跨缝配准与羽化融合，损伤检测，逐缝质量指标与结论，并将结果按路段写入 SQLite。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

只依赖 NumPy。PNG 读写、CSV、JSON、SQLite 均使用 Python 标准库实现，不依赖 OpenCV、SciPy 或 Pillow。

## 快速运行

```bash
python3 main.py --seed 42 --output-dir outputs --section-id road-001
```

也可以用以下等价入口：

```bash
python3 run_pipeline.py --seed 42 --output-dir outputs --section-id road-001
python3 -m pavement_pipeline --seed 42 --output-dir outputs --section-id road-001
```

加载已生成的样本而不重新生成：

```bash
python3 main.py --sample outputs/sample.npz --output-dir outputs_check --section-id road-001
```

核验重复运行的逐项一致性：

```bash
python3 main.py --seed 42 --output-dir outputs --section-id road-001 --check-repeat
```

`--check-repeat` 会在内存中再次跑完整算法，并核对校正图、融合图、掩码、配准、分段参数、接缝指标和边界梯度点是否逐项一致。

## 输出

默认输出目录包含：

| 文件 | 内容 |
| --- | --- |
| `sample.npz` | 可复用的输入样本，含纹理块、接缝、曲线、重复纹理区与损伤真值 |
| `sample_manifest.json` | 样本清单及输入序列图对应关系 |
| `input_sequence/block_XX.png` | 确定性生成的道路纹理块序列 |
| `generated_raw.png` | 未校正的横向排列原图 |
| `illumination_corrected.png` | 按接缝分段后的光照校正图 |
| `fused_mosaic.png` | 配准并沿缝羽化融合后的拼接图 |
| `damage_mask.png` | 疑似损伤二值掩码 |
| `damage_truth.png` | 生成器内嵌的损伤标注真值 |
| `diagnostic.png` | 融合图叠加亮度/方差热力、预测掩码、真值边界和接缝线 |
| `artifact_statistics.json` | 损伤边界梯度差分的均值、标准差和分位数 |
| `mask_metrics.json` | 全局检出率、误检率、精确率和 IoU |
| `detection_statistics.json` | 检测阈值与连通域统计 |
| `segment_parameters.csv` | 各段估计增益、伽马、校正中位数及参数方向核验 |
| `registration_displacements.csv` | 逐缝 `(dx, dy)`、真值、误差和互相关置信度 |
| `seam_metrics.csv` | 逐缝亮度差、局部方差差、容差与局部损伤核对指标 |
| `seam_conclusions.csv` | 逐缝合格结论、中英文问题标签和依据字段 |
| `unqualified_seams.csv` | 仅不合格接缝清单 |
| `artifact_boundary_points.csv` | 损伤真值边界法向梯度差分，按绝对值降序 |
| `artifact_outliers.csv` | 超过 `--artifact-threshold` 的边界点 |
| `suspected_damage.csv` | 检测连通域清单 |
| `damage_regions.csv` | 生成器损伤区域标注 |
| `repeat_texture_regions.csv` | 注入的重复纹理区段 |
| `summary.json` | 全链路摘要、哈希、结论与数据库回读状态 |
| `comparison.json` | 本次运行与已提交结论库的对照结果 |
| `conclusions.sqlite` | 按路段和参数指纹持久化的结论库 |

## 处理流程

1. `pavement_pipeline.generator` 用 `numpy.random.default_rng(seed)` 生成纹理、光照增益/伽马曲线、重复纹理、块间位移和损伤标注。
2. `sample.validate_sample` 校验块宽度、块边界、接缝位置、原始块形状和损伤标注边界。失败抛 `SampleError`，错误字典含 `code=E_SAMPLE`、`block_id` 与 `x/y` 坐标。
3. `illumination` 以块为区段，用四分位对数展宽估计伽马，再按目标中位数求增益；校正后每段中位数等于全图目标中位数。相邻段参数变化会与注入曲线方向反向核验。
4. `registration` 在块间共享的重叠区上做归一化灰度互相关搜索，并叠加高频细节互相关，位移限制在 `--search-radius` 内。
5. `fusion` 累计位移对齐各块，并在缝两侧的 `2 * --blend-half-width` 范围内使用平滑距离权重羽化。
6. `damage` 通过局部背景减除的对比响应、鲁棒阈值和 8 邻域连通域过滤生成掩码。
7. `metrics` 以缝两侧等宽邻域计算亮度中位数差与局部方差中位数差，并按容差判定亮度校正不足或纹理融合失配。
8. `artifacts` 沿真值损伤边界法向分别采样融合图与未融合原始纹理块梯度，输出统计量和超差点。
9. `storage` 将运行、逐缝结论和超差边界点写入 SQLite；每次保存后立即回读比对。

## 结论与数据库

每条缝只有在以下条件全部满足时才写为 `qualified`：

- 亮度差不超过 `--brightness-tol`；
- 纹理局部方差差不超过 `--variance-tol`；
- 邻近损伤区域的检出率、误检率和像素数满足相应阈值。

不合格原因使用稳定机器码：

- `illumination_correction_insufficient`
- `texture_fusion_mismatch`
- `damage_verification_mismatch`

SQLite 主要表：

- `pipeline_runs`：路段、批次、种子、参数指纹、掩码/融合图/结论哈希与全局指标。
- `seam_conclusions`：逐缝位移、亮度差、方差差、局部损伤核对、问题码、结论和 `reason_json`。
- `artifact_outliers`：超差损伤边界点。

回读某路段：

```bash
python3 main.py --output-dir outputs --inspect-section road-001
```

也可以直接使用：

```python
from pavement_pipeline import read_section_conclusions
rows = read_section_conclusions("outputs/conclusions.sqlite", "road-001")
```

同一 `section_id + seed + 参数指纹` 会映射到同一个 `run_id`。重复运行先与库中旧行逐字段比较，再覆盖写入并立即回读；`comparison.previous_identical` 与 `comparison.readback_verified` 会写入 `summary.json`。

## 常用参数

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `--search-radius` | `6` | 互相关位移搜索半径 |
| `--blend-half-width` | `10` | 接缝羽化半宽 |
| `--metric-band-width` | `10` | 逐缝指标采样半宽 |
| `--brightness-tol` | `4.5` | 亮度差容差 |
| `--variance-tol` | `8.0` | 局部方差差容差 |
| `--artifact-threshold` | `2.0` | 梯度差分超差阈值 |
| `--detection-threshold` | `24.0` | 损伤局部对比响应下限 |
| `--min-damage-area` | `10` | 损伤连通域最小面积 |
| `--min-seam-damage-recall` | `0.40` | 缝邻域损伤最低检出率 |

## 固定种子验收样例

`--seed 42` 的默认样本包含 5 个纹理块、4 条接缝（`x=144, 280, 432, 576`）、3 个重复纹理区、7 个损伤区域。当前默认参数下：

- 4 条接缝的注入相对位移均被精确恢复，`dx_error=dy_error=0`；
- 5 个区段校正后灰度中位数均等于目标中位数；
- 损伤掩码 IoU 约 `0.92`，召回率约 `0.92`，误发现率约 `0.007`；
- 边界梯度差分点按绝对值稳定降序，超过阈值的点写入清单；
- 接缝 0 因纹理方差超容差不合格，接缝 3 因亮度和纹理双超容差不合格，接缝 1、2 合格。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖确定性生成、样本校验错误定位、光照中位数与方向核验、配准误差、损伤 IoU、超差边界点排序、SQLite 回读及重复运行一致性。
