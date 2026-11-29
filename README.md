# ParkPhoto 本地合成抓拍分离与批量出片工具

本工具面向主题乐园现场抓拍照片的离线处理：固定种子生成带像素级解析真值的合成素材，完成透明罩、玻璃、水面反射与水花估计，发丝与水花前景透明度、遮挡补全、主题背景合成、增量批处理、全量一致性核验和返工建议。全部流程仅依赖 Python、NumPy 与 Pillow，不使用外部服务、账号、模型或网络资源。

## 环境

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

当前验证环境：Linux/WSL Ubuntu、Python 3.14、NumPy 2.5、Pillow 13。

## 快速开始

生成六图（morning、afternoon、evening 各两张）并运行完整验收流程：

```bash
python3 parkphoto.py acceptance --output artifacts/parkphoto_acceptance
```

也可以分步执行：

```bash
python3 parkphoto.py generate \
  --output artifacts/demo_dataset \
  --seed 20261129 \
  --groups morning afternoon evening \
  --per-group 2

python3 parkphoto.py run \
  --dataset artifacts/demo_dataset \
  --output artifacts/demo_output \
  --full

python3 parkphoto.py run \
  --dataset artifacts/demo_dataset \
  --output artifacts/demo_output \
  --groups morning \
  --override semi_threshold=0.52

python3 parkphoto.py verify --output artifacts/demo_output
python3 parkphoto.py report --output artifacts/demo_output
python3 parkphoto.py diagnose \
  --dataset artifacts/demo_dataset \
  --output artifacts/demo_output
```

`main.py`、`run.py` 与 `python3 -m parkphoto` 是等价的命令行入口。

## 命令说明

### `generate`

```bash
python3 parkphoto.py generate --output DIR --seed 20261129 \
  --groups morning afternoon evening --per-group 2 \
  --width 512 --height 384 --supersample 2
```

生成：

- `data/images/*.png`
- `data/backgrounds/theme_*.png`
- `data/truth/<image_id>/`：半透明、玻璃、水面、防护罩、水花、主体、前景、发丝、遮挡掩码，以及透明层厚度、折射偏移和连续透明度真值。
- `data/manifest.json`：生成参数、分组区间、场景标定信息与真值索引。

同一 `seed`、分组、数量和尺寸参数下，所有文件逐字节一致。相对路径、排序 JSON、固定 PNG 压缩级别均用于消除非确定性。

### `run`

```bash
python3 parkphoto.py run --dataset DIR --output OUT [--full]
```

- 默认增量模式；`--full` 全量重算。
- `--group morning --group evening` 或 `--groups morning evening` 指定分组；`--groups all` 表示全部。
- `--override key=value` 可重复；也支持 `--override morning:semi_threshold=0.54`、`--override morning_001@fg_threshold=0.50`。
- `--params '{"semi_threshold":0.52}'` 或 `--params @params.json` 提供参数对象。
- `--overrides '{"morning":{"semi_threshold":0.52}}'` 支持分组嵌套覆盖。
- 参数覆盖只写入运行状态和有效参数文件，不修改数据集的 `truth/`。

每次运行会写出受影响图像区间、受影响处理阶段、增量成品图、全量参考图和逐像素核验结果。

### `verify`

```bash
python3 parkphoto.py verify --output OUT
# 或显式指定
python3 parkphoto.py verify \
  --full OUT/verification/full \
  --incremental OUT/incremental/<run_id>
```

比较增量成品 PNG 与同参数全量重算 PNG，检查 RGB 逐像素相等和文件逐字节相等。

### `report`

```bash
python3 parkphoto.py report --output OUT
```

生成 `inspection_report.json` 和 `inspection_report.md`。返工标记直接读取每张图的 `checklists/<image_id>.json`，并对发丝断裂、水花误删、透明罩残留、补全异常等缺陷给出明确参数字段和调整方向。

### `diagnose`

```bash
python3 parkphoto.py diagnose \
  --dataset artifacts/demo_dataset \
  --output artifacts/demo_output \
  --host 127.0.0.1 --port 8765
```

启动本地交互诊断页。页面可切换分组与图像，查看掩码、透明度、补全图和成品图；修改参数后点击“增量重算”，服务端调用同一 `run_batch` 流程并刷新视图。

- 图像直接从批处理输出目录读取，因此诊断页与批处理同名文件内容完全一致。
- 默认自动打开浏览器；无桌面环境时使用 `--no-browser`，页面仍可通过打印的 URL 访问。
- `--port 0` 可让操作系统自动分配端口，便于自动化测试。

### `demo`

```bash
python3 parkphoto.py demo --output artifacts/parkphoto_demo
```

一键生成六图、全量出片、morning 组增量重算、全量一致性核验与抽检报告。

## 输出目录契约

```text
OUT/
  images/<id>.png
  transmission/<id>_estimate.png
  transmission/<id>_alpha.png
  masks/<id>_semi.png
  masks/<id>_glass.png
  masks/<id>_water.png
  masks/<id>_hood.png
  masks/<id>_splash.png
  masks/<id>_foreground.png
  masks/<id>_hair_hint.png
  masks/<id>_occlusion.png
  alpha/<id>_semi.png
  alpha/<id>_foreground.png
  completion/<id>_subject.png
  completion/<id>_subject_cutout.png
  completion/<id>_record.json
  composite/<id>.png
  checklists/<id>.json
  quality/<id>.json
  effective_params.json
  batch_summary.json
  state.json
  inspection_report.json
  inspection_report.md
  incremental/<run_id>/images/*.png
  incremental/<run_id>/run.json
  verification/full/
  verification/result.json
```

`completion/<id>_record.json` 的每条记录包含补全连通域 bbox、源纹理 bbox、纹理偏移、源区域清洁率、可信度与局部颜色钳制状态。

## 默认质量阈值

| 指标 | 阈值 |
| --- | --- |
| 半透明掩码一致率 | ≥ 0.90 |
| 半透明掩码 IoU | ≥ 0.68 |
| 发丝/水花边缘带一致率 | ≥ 0.85 |
| 发丝/水花边缘带 IoU | ≥ 0.75 |
| 前景透明度 MAE | ≤ 0.06 |
| 补全异常色块占比 | ≤ 0.005 |
| 补全最低可信度 | ≥ 0.42 |
| 透明罩残留面积占比 | ≤ 0.006 |
| 水花误删面积占比 | ≤ 0.025 |
| 发丝断裂计数 | ≤ 2 |

阈值集中在 `parkphoto/constants.py` 的 `QUALITY_LIMITS`，便于验收审阅。

## 主要参数

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `semi_threshold` | 0.50 | 半透明区域概率阈值 |
| `reflection_floor` | 0.055 | 弱反射下限 |
| `semi_morph_radius` | 0 | 半透明掩码形态学调整 |
| `fg_threshold` | 0.48 | 前景掩码阈值 |
| `fg_alpha_gain` | 1.0 | 前景透明度增益 |
| `hair_alpha_boost` | 1.0 | 发丝透明度增强 |
| `splash_alpha_boost` | 1.0 | 水花透明度增强 |
| `edge_band` | 6 | 边缘带检查宽度 |
| `decontaminate_edges` | true | 透明层颜色去污 |
| `completion_radius` | 5 | 邻域补全搜索半径 |
| `completion_texture_offset` | 34 | 默认纹理供体偏移 |
| `completion_blend` | 0.72 | 补全扩散混合权重 |
| `hood_fill_radius` | 7 | 防护罩补全辅助半径 |
| `residue_suppression` | 0.92 | 透明罩残留抑制强度 |
| `preserve_hair` / `preserve_splash` | true | 显式保留细发丝、水花边缘 |

参数依赖表位于 `parkphoto/constants.py`，增量运行据此记录受影响阶段。

## 实现要点

- 确定性生成器：固定 PRNG、固定绘制顺序、固定 PNG 编码与排序 JSON；真值包含透明度、厚度、折射和各类像素掩码。
- 反射带估计：颜色、亮度置信种子 + 主方向 PCA + 周期反射族重建；对低可见度条带利用已检出条带的周期和相位补全。
- 前景透明度：暖色主体分割、发丝颜色与背景差分、水花高亮核心及局部扩张；透明层下方主体采用材料感知去污。
- 遮挡补全：连通域级邻域纹理供体选择、短距离扩散、局部均值与标准差钳制及逐区域可信度记录。
- 合成：按前景 alpha 替换主题背景，并针对透明罩区域进行残余冷色抑制。
- 增量一致性：增量与全量共用同一 `process_image` 路径、同一参数对象和同一 PNG 编码器，因此可做到逐字节一致。
- 真值保护：批处理前后计算全部真值文件 SHA-256 指纹；若变化立即报错。

## Python API

```python
from parkphoto import (
    ProcessingParameters,
    generate_dataset,
    process_image,
    run_batch,
    verify_runs,
)
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 同 seed 数据集逐字节确定性；
- 掩码、边缘带、透明度、透明罩残留、水花误删等质量阈值；
- 全量与增量成品逐像素、逐字节一致；
- 真值文件指纹不变；
- 返工标记与核验清单缺陷一致，缺陷均带参数建议。
