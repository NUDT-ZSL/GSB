# 古建彩绘修复评审流水线

本项目在纯 Python + NumPy 环境中完成古建彩绘三层 RGB 数据的确定性生成、校验、融合、CIELAB 损伤量化、无损区色相约束色域映射、局部对比度评估、增量重算、快照续算和结构化评审报告输出。程序不依赖网络或外部素材。

## 运行

```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

默认命令等价于 `python3 main.py all`，会在 `sample_output/` 生成固定种子样本，在 `output/` 生成全部结果。主要参数：

```bash
python3 main.py all \
  --seed 20260517 \
  --width 160 --height 112 \
  --opacity 0.62 \
  --emphasis 1.45 --levels 7 \
  --hue-shift-limit 0.5 \
  --window 5 --low-contrast-threshold 8.0 \
  --target-l-min 18 --target-l-max 91 --target-chroma-max 42
```

也可单独执行：

```bash
python3 main.py generate
python3 main.py run --stop-after-quantization
python3 main.py resume
python3 main.py verify
python3 main.py all
```

`run --stop-after-quantization` 在量化阶段提交快照后停止；`resume` 从已提交快照继续计算色域映射、对比度和报告。快照版本由算法版本、种子、图层尺寸和全部映射参数共同哈希，参数失效时抛出 `E_SNAPSHOT_STALE`。

## 输出

```text
sample_output/
  base_layer.npy / .png
  retouch_layer.npy / .png
  damage_layer.npy / .png
  damage_mask.npy / .png
  category_labels.npy
  damage_mask_classes.png
  region_truth.npz
  sample_manifest.json
output/
  fusion/         融合图、边界叠加图、区域类别图和像素计数
  quantization/   量化图、增强图、级图、边界数组和逐像素边界判定 CSV
  gamut/          映射后无损图、色相偏移、色域外记录和超限清单
  contrast/       量化前后局部对比度、低对比度掩码、区域和坐标清单
  incremental/    掩码改动、强调系数改动的增量结果与全量逐像素对照
  snapshot/       已提交参数、量化数组、量化色阶图和续算校验
  verification/   参数相关生成真值数组与核对结果
  diagnostics/    诊断 JSON、HTML 视图和并列诊断拼图
  report/         结构化 JSON、Markdown 和 HTML 评审报告
```

优先查看：

- `output/diagnostics/diagnostic_view.html`
- `output/report/review_report.json`
- `output/report/review_report.md`
- `output/fusion/fused_boundary_overlay.png`
- `output/quantization/level_map.png`

## 逐像素口径

### 多层融合

无损像素：

```text
fused = round((1 - opacity) * base + opacity * retouch)
```

损伤像素：

```text
fused = damage_layer
region_class = damage_mask
```

掩码类别固定为 `0=lossless`、`1=blistering/起甲`、`2=peeling/剥落`、`3=hollowing/空鼓`。同一输入的融合顺序不影响结果。

### 损伤量化

1. sRGB 转 CIELAB。
2. 对损伤像素做亮度拉伸：

```text
L_stretched = clip(50 + emphasis * (L - 50), 0, 100)
```

3. 量化边界为 `0, 100/levels, ..., 100`，归属规则为 `lower <= L_stretched < upper`，`L=100` 归入最后一级。
4. 每级保留原 `a*、b*`，把 `L*` 设为级中心，再转回 sRGB。`boundary_decision_records.csv` 逐像素记录边界与归属。

`levels=0` 或 `emphasis` 不在 `[0.5, 3.0]` 时抛出 `E_PARAM`，错误对象包含参数名。

### 色相约束色域映射

目标色域由 CIELAB 亮度上下界和最大彩度组成。色域外无损像素被拉回亮度/彩度边界；Lab 映射本身保持原色相，转回 sRGB 后计算实际色相偏移：

```text
shift = abs(wrap_180(mapped_hue - original_hue))
```

超过 `hue_shift_limit_deg` 的像素不会被静默删除，完整记录在 `gamut/hue_violations.json` 与 `.csv`，含坐标、原色相角、映射色相角与实际偏移。

### 局部对比度

对增强图与量化图的 CIELAB `L*`，在损伤像素中心取 `window × window` 奇数窗口，边界采用边缘复制：

```text
contrast(x,y) = max(L*) - min(L*) in local window
identifiability_index = mean(contrast_after over damage pixels) / 100
```

任一损伤像素的量化后局部对比度低于阈值即标记。`contrast_before.npy`、`contrast_after.npy` 与 CSV 可供手工独立复算。

### 局部重算

- 掩码改动只重算改动像素、其色域映射结果和受窗口影响的邻域。
- 强调系数改动只重算全部损伤像素及其窗口邻域；无损区域的融合与色域映射数组保持不变。
- `recomputed_scope.npy` 给出实际重算范围。
- `diff_index.json` 对融合、类别、量化、级图、映射、色相偏移、局部对比度和低对比度掩码逐像素比较；若存在差异，会列出坐标与所在类别。验收场景中差异计数为 0。

## 输入校验

- 三层 RGB 必须为 `HxWx3` 整数数组且尺寸一致。
- 掩码和类别标注只允许 `0..3`。
- 尺寸不一致或掩码越界抛出 `E_MASK`，包含 `layer`、首个越界坐标和最多 32 个越界坐标。
- 类别标注必须与掩码逐像素一致。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖样本确定性、E_MASK 图层与坐标、融合可重复性、E_PARAM 参数名、生成真值量化核对、色相超限清单、手工复算对比度、掩码/强调系数增量重算、快照续算与失效识别，以及端到端报告和中断恢复。
