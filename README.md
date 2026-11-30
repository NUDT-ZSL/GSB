# 积木装配样张分层与质量核验

这是一个无图形界面、固定种子的玩具装配样张生成与逐件 RGBA 抠取工具。它面向积木结构演示动画，输出可直接用于高亮、替换和归档的分层素材及结构化质量报告。

## 快速开始

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
# 可选：安装 console script（toy-assembly ...）
pip install -e .

# 生成 3 个视角、6 个零件、固定种子 20261130，并完成全量核验
python3 -m toy_assembly run --seed 20261130 --output .
```

也可以拆成两步：

```bash
python3 -m toy_assembly generate --seed 20261130 --output generated
python3 -m toy_assembly process --dataset generated --output results
```

使用默认目录时可省略参数：

```bash
python3 main.py generate
python3 main.py process
python3 main.py reproduce
```

## 生成数据

`generated/dataset.json` 是唯一数据契约，包含：

- 固定种子 `seed=20261130`、画布尺寸和 3 个视角（正视、左斜视、右斜视）。
- 每个零件的粗定位矩形 `bbox`、颜色提示 `color_hint`、装配步骤、材质、透明度与依赖关系。
- 每个视角的 `sample.png` 和含纸张纹理、褶皱、阴影的 `background.png`。
- 每件零件解析构造得到的 `mask.png`（可见轮廓）、`contour.png`（完整构造轮廓）、`alpha.npy` 与真值 `rgba.png`。

样张包含蓝色底板、红/黄/绿不透明积木、半透明卡扣和贴纸高光。零件之间有遮挡与接触缝；背景具有低频褶皱渐变、纹理噪声和柔和投影。

## 抠取流程

1. **初始概率**：在粗框内，对颜色提示与本地背景估计构造颜色线模型，计算像素前景概率。
2. **区域生长与清理**：高概率像素作种子，沿候选区域连通生长；随后做小孔填充、开闭运算和连通域筛选。
3. **遮挡与黏连处理**：不透明零件重叠像素按颜色残差判定归属；低层零件删除被更高层不透明零件占用的区域。
4. **掩码验收**：逐件对齐解析真值，统计面积偏差、漏检、误检、IoU、precision、recall 与 Dice。
5. **Alpha 联合估计**：沿真值轮廓外扩 3 像素构造边缘带，结合本地前景色、背景色和颜色投影求解 alpha；在与其他零件支撑区重叠的位置使用几何 alpha，确保替换零件时邻层边缘不受颜色耦合影响。
6. **半透明约束**：卡扣与贴纸高光的前景颜色约束到颜色提示，抑制背景色渗入；质量报告同时给出未约束估计值，便于判断污染来源。
7. **合成回验**：按装配步骤把 RGBA 层叠回原始背景，统计 MAE、RMSE、PSNR、最大误差，并核验背景核心区 alpha 泄漏与颜色污染。

真值轮廓用于边缘带构造和验收，不参与初始前景概率与区域生长。

## 产物

主要文件位于 `results/`：

- `views/<view>/parts/<part>/layer.png`：逐件 RGBA 分层素材。
- `views/<view>/parts/<part>/mask.png`：区域生长清理后的零件掩码。
- `views/<view>/parts/<part>/foreground_estimate.png`：未约束前景色估计。
- `views/<view>/parts/<part>/alpha_residual.png`：边缘带 alpha 残差热图。
- `views/<view>/parts/<part>/metrics.json`：该零件轮廓、alpha、污染指标。
- `views/<view>/composite.png`、`composite_absdiff.png`：合成回验图与误差图。
- `quality_report.json` / `report.json`：完整结构化质量核验报告。
- `contamination.json`：半透明材质内部与边缘过渡带的污染归因清单。
- `seams.json`：相邻零件缝隙位置、接触长度、黏连与双向侵占像素、人工复核列表。
- `parts.csv`、`seams.csv`、`contamination.csv`：便于表格归档的摘要。
- `state.json`：增量处理输入指纹和输出摘要，不应手工修改。

报告中的 `quality_digest` 只覆盖数据与质量结论，不包含输出目录或时间，可用于比较不同机器上的复现结果。

## 单步替换

替换第 3 步零件颜色，执行“仅重算目标零件 + 全量重算对照”：

```bash
python3 -m toy_assembly replace-step \
  --step 3 \
  --color '#18B87A' \
  --output results/replacement_step_03
```

该命令会：

1. 用同一种子重新生成仅该零件颜色变化的替换样张。
2. 在 `incremental_results/` 中复用其余零件层，只重算目标零件。
3. 在 `full_results/` 中做全量重算并逐像素对照。
4. 写出 `replacement_validation.json`，检查：
   - 其余零件层相对基础结果逐像素不变；
   - 其余零件层相对替换样张全量重算逐像素不变；
   - 目标零件层与全量重算逐像素一致；
   - 三视角合成图逐像素一致。

## 增量与业务错误

再次执行 `process` 时，程序比较 `state.json` 中每个视角/零件的 bbox、颜色提示、材质、步骤序和真值文件指纹：

- 修改某零件 `bbox` 或 `color_hint`：只重算该零件。
- 修改步骤表导致层序变化：重算发生相对层序变化且粗框重叠的零件。
- 未变化零件：复用既有掩码与图层。
- 背景/样张文件变化：该视角全量重算，避免过期缓存。

输入问题写入 `business_errors` 和 `business_error_codes`，单件失败不会中断其他零件：

- `E_BBOX_OUT_OF_BOUNDS`：粗框越界；越界部分裁剪后继续处理。
- `E_MISSING_COLOR_HINT`：缺失或非法颜色提示；跳过该零件，其余零件继续。
- `E_DUPLICATE_STEP`：步骤号重复；按步骤表稳定顺序继续处理。
- `E_MISSING_TRUTH`：缺少解析真值；跳过该零件。
- `E_UNKNOWN_PART`、`E_MISSING_STEP`、`E_INVALID_MANIFEST`：其他清单错误。

## 固定种子复现

```bash
python3 -m toy_assembly reproduce
```

该命令会：

- 对当前 `generated/` 再跑一次处理，比较 `quality_digest`；
- 用 `dataset.json` 记录的同一种子与颜色覆盖重新生成数据，再比较数据集摘要与质量摘要；
- 写出 `results/reproducibility.json`。

失败时命令返回非零退出码，便于归档流水线拦截。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子确定性、全量质量阈值、单步替换隔离、全量与增量一致性、复现核验，以及越界框、缺失提示、重复步骤的错误码与局部重算行为。

## 参考结果

在默认种子与当前生成器下，三视角共 18 个零件视图的典型结果：

- 掩码 IoU 均值约 `0.992`，最低约 `0.977`。
- 边缘带 alpha 残差 MAE 最大约 `0.042`。
- 合成 PSNR 最低约 `42.4 dB`。
- 背景核心区 alpha 泄漏为 `0`，背景颜色污染为 `0`。
- 每视角 5 条不透明接触缝，共 15 条；其中 3 条因局部互侵像素进入人工复核清单。
- 两种半透明材质在每视角各生成“材质内部”和“边缘过渡带”归因项，共 12 条。

