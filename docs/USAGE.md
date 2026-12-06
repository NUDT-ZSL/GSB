# 浮游生物显微视野计数组件使用指南

`plankton_counter` 是一套纯离线的近岸断面浮游生物显微计数与密度统计组件，仅依赖 Python 3 + NumPy + Pillow（其余为标准库），运行期不访问网络、不依赖外部图像；样本由内置确定性生成器按固定种子合成，同一参数下图像与真值完全可复现（`tests/test_pipeline.py` 校验图像数组与 SHA-256）。

## 快速开始（WSL Ubuntu）

```bash
# 准备环境：创建 .venv 并安装 NumPy/Pillow（脚本含 ensurepip 缺失时的引导/回退）
bash setup_env.sh

# 一键运行：生成样本 -> 检测/切分/分类/去重/密度/栅格 -> 真值验收
.venv/bin/python run_demo.py --strict
# 已具备依赖的解释器也可直接：python3 run_demo.py --strict
```

分步 CLI：

```bash
python -m plankton_counter.cli generate --data-dir data/plankton_demo --seed 20260518
python -m plankton_counter.cli run      --data-dir data/plankton_demo --out-dir outputs/demo
python -m plankton_counter.cli evaluate --data-dir data/plankton_demo --out-dir outputs/demo
python -m unittest discover -s tests -v
```

## 目录结构

- `plankton_counter/generator.py`：确定性显微样本生成器（桡足类/枝角类/轮虫/硅藻四种形态，含重叠、低对比、边缘裁切、离焦、重复调焦、尺寸不符、16bit 位深不符、严重光照不均），写出 `manifest.csv` 与 `ground_truth.json`。
- `plankton_counter/records.py`：视野记录模型、manifest 加载、结构化拒收异常（`size_mismatch / bitdepth_mismatch / illumination_uneven / unreadable`）。
- `plankton_counter/detector.py`：记录校验、灰度归一、背景光照校正、Otsu+背景补偿阈值、形态闭运算、连通域、面积先验门控的距离峰/分水岭切分、分类与复核标记、分块质量。
- `plankton_counter/cvops.py`：连通域标记、3-4 Chamfer 距离变换、距离峰 NMS、标记控制分水岭、PCA 伸长率/圆形度/凸性/细边比例、Hu 不变矩、块级模糊度量、NCC+MAD 相似度与框匹配。
- `plankton_counter/classify.py`：标定形状原型加权高斯证据 + Hu 矩模板证据融合；类无关检测置信度；桡足类/枝角类相近形态候选排序与歧义标记。
- `plankton_counter/density.py`：计数体积与浓缩倍数折算密度、泊松区间、待复核上下界；按水层×类别汇总。
- `plankton_counter/dedup.py`：同水层 + 时间近邻 + 内容相似度 + 检测框重叠比例判定；并查集成组；按置信度+清晰度选保留视野并记录合并证据。
- `plankton_counter/raster.py`：64px 分块置信度均值/低置信块统计、边缘/模糊块标记，输出 CSV、NPY 与热力 PNG。
- `plankton_counter/report.py`：CSV/JSON、标注图与中文 Markdown 报告。
- `plankton_counter/evaluate.py`：真值匹配与 P/R、分类准确率、分层密度误差、去重/拒收/复核核对与验收门槛。
- `tests/test_pipeline.py`：10 个测试（可复现性、CV 算子、密度公式、端到端验收、产物完整性）。

## 输入记录格式（`manifest.csv`）

必需列：`field_id, image_file, scene_id, depth_m, captured_at, field_area_mm2, chamber_depth_mm, count_volume_ml, concentration_factor, expected_width, expected_height, expected_bit_depth`。

密度折算链（视野级中间量见 `field_density.csv`）：

```text
视野计数体积 V_count(mL) = field_area_mm2 × chamber_depth_mm / 1000
等效原水样体积 V_eq(mL) = V_count × concentration_factor（沉降浓缩倍数）
密度 ρ(ind/L) = 类别计数 N × 1000 / V_eq
```

## 输出产物（`outputs/demo/`）

- `report.md`：中文总报告（概览、拒收、去重、分层统计、复核列表、栅格汇总、验收）。
- `evaluation.md` / `evaluation.json`：真值核对与验收门槛。
- `detections.csv` / `detections.json`：边界框、类别、检测得分、形状/联合得分、候选类别、切分标记、复核原因。
- `review_list.csv`：可疑个体（视野编号、位置、类别候选、置信度、面积、触发原因）。
- `rejections.csv`：结构化拒收记录与指标明细。
- `dedup_groups.csv` / `dedup_pairs.csv`：合并组与逐对相似度/重叠/时间差证据。
- `field_density.csv`：视野级密度、泊松 95% 区间与待复核区间。
- `layer_report.csv`：水层×类别总计数、平均/合并密度、视野间波动、两类不确定区间。
- `annotated/annotated_<field>.png`：检测框标注图（红框=待复核；标签含类别与置信度）。
- `rasters/blocks_<field>.csv`、`rasters/confidence_grid_<field>.npy`、`rasters/confidence_<field>.png`：分块统计、栅格与热力图（黄框=边缘块，蓝框=模糊块，红框=低置信块）。

## 固定样本验收结果（seed=20260518，确定性）

示例场景：3 个水层（0.5/10/25 m）、14 个视野、86 个真值个体；含 9 个标准场景、2 张调焦重复图（`F10`=`F07`、`F11`=`F08`）、3 张异常记录（`F12` 尺寸不符、`F13` 16bit 位深不符、`F14` 严重光照不均），并预置低对比个体（`F03-O03`、`F06-O05`）、拆分面积异常（`F05-O02`）与边缘裁切（`F08-O01`、`F11-O01`）。

最近一次在仅安装 NumPy/Pillow 的干净 `.venv` 中运行 `run_demo.py --strict`：

- 逐视野检测 Precision **1.0000**、Recall **0.9859**（TP=70、FP=0、FN=1；唯一漏检为与大个体深度重叠的设计性小幼体，已被标记复核）。
- 匹配个体类别准确率 **0.9286**；桡足类 20/20、硅藻 11/11 全对；桡足类与枝角类的形态分歧由“检测得分 + 形状证据（特征似然 + Hu 模板）”共同判定，并对接近类别生成候选与复核项。
- 去重 2 组与真值完全一致：保留 `F07`/`F08`、合并 `F10`/`F11`；逐对内容相似度 0.989/0.993，检测框重叠比例 0.857/1.000，时间差 90s/150s。
- 拒收代码与真值完全匹配：`F12=size_mismatch`、`F13=bitdepth_mismatch`、`F14=illumination_uneven`（光照不均指标 0.360 > 阈值 0.30）。
- 预置复核项召回 **5/5**，全流程恰好标记 5 项，位置/原因与真值设计一致。
- 去重后分层密度：类别×水层平均绝对相对误差 **9.06%**，总计数相对误差 **1.75%**（真值 57 vs 预测 56，差额即待复核小幼体）；少量枝角类/轮虫边界误判的影响通过 `layer_report.csv` 的“待复核不确定区间”显式给出。
- `--strict` 7 项门槛全部通过（退出码 0）；`python -m unittest` 10 个测试全部通过。

以上数值由固定种子与固定参数决定，重复运行逐位一致；调整 `plankton_counter/config.py` 阈值或 `generator.build_scenario()` 场景后，可用 `evaluation.json` 回归核对。

## 接入真实视野

将真实图像与符合上述列的 `manifest.csv` 放入同一数据目录（图像路径相对该目录），按相同 CLI 运行即可；真实数据无需生成器。建议先在 `review_list.csv` 与 `annotated/` 上人工复核，再依据 `layer_report.csv` 的区间解读群落垂直分布。
