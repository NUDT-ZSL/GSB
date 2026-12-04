# 艺术品多曝光区域可辨性评估

本工具在本机按固定种子生成同一件作品的欠曝、正常、过曝三档图像，按预先标出的题记/印记矩形掩码逐块计算局部清晰度与曝光偏离，输出逐像素评分、逐区域评分表、超限清单、可辨结论与重拍建议。整个流程不访问外部服务，也不读取额外数据集。

生成结果中的 `clarity_truth` 只用于验收比对，评估器不会把它作为判定输入。判定只使用三档图像、曝光参数、区域掩码和 `thresholds.json`。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

需要 Python 3、NumPy 与 Pillow。项目入口为 `main.py`，默认阈值为根目录的 `thresholds.json`。

## 快速运行

不传子命令时直接运行完整验收链，依次检查真值对齐、重复运行、断点恢复、阈值增量和单图替换增量：

```bash
python3 main.py
```

也可以逐步运行：

```bash
# 1. 生成固定种子的三档图像、矩形掩码、曝光参数、真值和标记区
python3 main.py generate --out samples/artwork --seed 20261205

# 2. 全量评估
python3 main.py evaluate \
  --session samples/artwork \
  --config thresholds.json \
  --out runs/full

# 3. 模拟中断：完成 2 个区域后持久化快照
python3 main.py evaluate \
  --session samples/artwork \
  --config thresholds.json \
  --out runs/resumed \
  --interrupt-after-regions 2

# 4. 从快照续算剩余区域
python3 main.py resume \
  --session samples/artwork \
  --config thresholds.json \
  --out runs/resumed

# 5. 降低曝光适宜性阈值，只复用原始度量并重算判定/建议
python3 main.py incremental \
  --session samples/artwork \
  --baseline runs/full \
  --config thresholds.json \
  --out runs/incremental_threshold \
  --threshold-delta -0.20

# 6. 替换单张曝光图像，只重算掩码内实际变化的区域档位
python3 main.py incremental \
  --session samples/artwork \
  --baseline runs/full \
  --config thresholds.json \
  --out runs/incremental_image \
  --replace-over path/to/replacement_over.png

# 7. 一键验收并写出 verification_report.json
python3 main.py verify \
  --workdir runs/verification \
  --config thresholds.json
```

单图替换也可使用 `--replace-under` 或 `--replace-normal`；一次增量运行只允许替换一档图像。新图尺寸必须与生成清单一致，像素可以只在一个标记区域内变化。

## 默认样本与真值

生成器固定种子默认 `20261205`，图像尺寸 `900×600`。样本包含 6 个区域：

| 区域 | 类型 | 清晰度真值 | 构造含义 |
|---|---|---:|---|
| `inscription_main` | 题记 | 0.86 | 清晰笔画，正常档可辨 |
| `inscription_edge_faded` | 题记 | 0.18 | 磨损失真，正常档局部模糊、过曝档发白 |
| `stamp_main` | 印记 | 0.78 | 完整印泥，正常档可辨 |
| `stamp_edge_faded` | 印记 | 0.24 | 印记边角磨损，清晰度不足 |
| `all_dark_marker` | 标记 | 0.00 | 全暗标记区，必须给出可辨结论 |
| `local_highlight_marker` | 标记 | 0.20 | 局部高光截断标记，必须给出可辨结论 |

默认阈值下，前两个清晰区域判为可辨，两个磨损区域和两个标记区判为不可辨；`all_dark_marker` 主要受曝光限制，`local_highlight_marker` 主要受局部高光/曝光限制。实际输出以生成的图像度量为准，验收报告会逐项比对真值方向与超限落点。

## 判定口径

### 逐像素度量

对每档图像在整幅画面上计算以下数组，再按矩形掩码裁剪聚合：

- `laplacian_energy`：灰度图 4 邻域拉普拉斯平方的 5×5 局部均值。
- `brightness_deviation`：像素亮度相对目标中值 0.5 的绝对偏离。
- `sharpness_component`：`clip(laplacian_energy / sharpness_reference_energy, 0, 1)`。
- `exposure_suitability_component`：`clip(1 - brightness_deviation, 0, 1)`。
- `pixel_risk_score`：`1 - (0.45 * sharpness + 0.55 * exposure_suitability)`。
- `pixel_exposure_deviation`：供覆盖率计算使用的原始亮度偏离。

最终 `scores/<band>/<metric>.npy` 与图像同尺寸，只在标记区域掩码内写值，区域外为 0，可直接与 `scores/masks/<region>.npy` 对齐。每块区域档位的原始裁剪数组同时保存在 `state/regions/<region>/<band>/`。

### 区域聚合

每个“区域×曝光档”计算：

- 区域清晰度分数：掩码内 `sharpness_component` 均值。
- 亮度直方图中值及其相对目标中值的偏离，64 档直方图。
- 低光/高光截断比例；直方图偏离综合了中值偏离与截断比例。
- `exposure_deviation = max(histogram_deviation, 像素亮度偏离均值)`。
- 超限幅度：`max(0, exposure_deviation - exposure_suitability_threshold)`。
- 覆盖比例：掩码内 `pixel_exposure_deviation` 超过像素覆盖率阈值的像素占比。

`exposure_deviation > exposure_suitability_threshold` 时该区域档位写入 `over_limit_regions.csv`，并记录曝光档、越限幅度和覆盖比例。

### 可辨结论

某个区域只要存在一个曝光档同时满足：

```text
sharpness_score >= sharpness_discernible_threshold
exposure_deviation <= exposure_suitability_threshold
```

就判为可辨。否则判为不可辨，并根据以下证据说明主要限制：

- 最大清晰度距下限的归一化缺口；
- 最小曝光偏离距阈值的归一化缺口；
- 亮度直方图中值偏离方向、低光/高光截断比例；
- 不同曝光档的局部拉普拉斯能量差异。

不可辨区域会给出建议重拍曝光档和采集调整方向。降低 `exposure_suitability_threshold` 后，可接受档位集合会变化，建议档位、调整方向或建议文本会同步更新。全暗标记区与局部高光标记区也走同一结论流程，不会被跳过。

## 阈值配置

`thresholds.json` 的关键字段：

| 字段 | 含义 |
|---|---|
| `exposure_suitability_threshold` | 区域档位曝光偏离超限阈值，默认 0.55 |
| `pixel_exposure_deviation_threshold` | 覆盖率统计的单像素偏离阈值，默认 0.72 |
| `sharpness_discernible_threshold` | 区域可辨所需最低清晰度，默认 0.60 |
| `sharpness_reference_energy` | 拉普拉斯能量归一化参考值 |
| `target_mid_luminance` | 亮度中值目标，默认 0.5 |
| `score_weights` | 像素风险中清晰度/曝光权重 |
| `recommendation.*` | 方向判断边距与各类调整文案 |

直接修改配置文件后重新运行 `evaluate` 即可生成一套全量结果；增量命令的 `--threshold-delta` 会在内存中调整 `exposure_suitability_threshold`，并把新旧建议写入 `incremental_report.json`。

## 增量重算与回退

增量命令以一次已完成的全量结果作为基线：

1. 单图替换时，比较新旧图像在每块区域掩码内的像素差异。只有真实变化的“区域×曝光档”会重算度量与数组，其余区域档位直接复用快照。
2. 仅修改曝光阈值或判定阈值时，不重算拉普拉斯/亮度度量，只复用原始数组、刷新超限字段和结论建议。
3. 如果修改了会影响度量的配置字段，则所有区域档位重算。
4. 增量结果随后与独立全量重算逐区域、逐曝光档、逐结论、逐原始数组哈希比对。
5. 差异列表非空时，`accepted=false`、`rejected=true`、`fallback_to_full=true`，程序拒绝增量结果并自动回退全量重算；回退提示与差异记录仍保留在输出目录。

默认实现是确定性的，因此正常增量运行应满足 `full_compare.match=true`。

## 中断恢复

`evaluate --interrupt-after-regions N` 在完成 N 个区域后写出原子快照 `state/snapshot.json`，并退出为 `interrupted` 状态。每个区域的度量数组、评分行、直方图和结论都已持久化。

`resume` 会校验：

- 清单 SHA256；
- 三档图像 SHA256；
- 阈值配置指纹；
- 快照 schema。

校验通过后加载已完成区域，只计算 `pending_regions`，最终装配结果与未中断全量运行逐文件一致。

## 输出

| 路径 | 内容 |
|---|---|
| `report.json` | 完整报告、来源哈希、阈值、评分、结论、建议、一致性结果、真值对齐结果 |
| `report.md` | 面向研究员的可读报告 |
| `region_scores.csv` | 每个区域×曝光档的评分与超限字段 |
| `over_limit_regions.csv` | 超限区域档位、越限幅度、覆盖比例 |
| `region_conclusions.csv` | 每个标记区的可辨结论、主要限制、建议档与调整方向 |
| `region_histograms.json` | 每个区域档位的直方图、中值和截断比例 |
| `scores/<band>/*.npy` | 逐图像逐像素评分与原始度量数组 |
| `scores/masks/*.npy` | 与评分数组对齐的区域掩码 |
| `consistency_report.json` | 超限清单、结论、建议、标记区和掩码的一致性检查 |
| `truth_alignment.json` | 与生成器清晰度真值/构造期望的独立验收比对 |
| `state/snapshot.json` | 可恢复的区域评分与结论快照 |
| `incremental_report.json` | 受影响区域、复用数量、差异列表、回退提示、建议变化 |
| `verification_report.json` | 一键验收的逐项结果 |

输出中的 JSON、CSV 和数组不含运行时间戳；固定种子、固定配置和同一输入图像的重复运行内容一致。报告使用 SHA256 标识源图像、区域数组和全图评分数组，便于复核。

## 自检

```bash
python3 -m unittest discover -s tests -v
python3 main.py verify --workdir runs/verification
```

`verify` 会验证：

- 生成清单、图像与掩码可重复；
- 默认结论与清晰度真值、主要限制方向、超限曝光档一致；
- 全暗/高光标记区均有明确可辨结论；
- 重复全量运行逐文件一致；
- 中断后恢复与未中断运行一致；
- 降阈值增量复用度量、更新建议，并与全量结果一致；
- 单图替换只重算实际受影响的 1 个区域档位，并与全量结果一致。
