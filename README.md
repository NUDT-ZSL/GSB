# 釉料候选呈色关键帧流水线

这是一个完全离线、可复跑的 Python 流水线。它把带配方编号的试片描述和
本地参考釉片 PNG 合成为逐帧条件潜变量，在固定种子下做确定性的加噪/去噪，
生成 RGB 关键帧，并用独立复算的色相直方图指标筛掉越阈候选。核心结果同时
写入 SQLite，可按配方编号与种子完整回放。

## 环境

```bash
python3 -m pip install -r requirements.txt
python3 scripts/make_fixtures.py   # 仅在需要重建参考图库时运行
```

仓库内已包含固定参考图库、试片描述样本和一次基线输出结果。

## 快速运行

```bash
python3 -m glaze_lab generate --output-dir work/output
python3 -m glaze_lab audit --db work/output/glaze_lab.sqlite3
python3 -m glaze_lab incremental \
  --base-output work/output \
  --output-dir work/output_incremental \
  --patch work/patches/local_adjustment.json
python3 -m glaze_lab replay \
  --db work/output/glaze_lab.sqlite3 \
  --recipe-id R-101 \
  --seed 20261208 \
  --output-dir work/replay
python3 -m unittest discover -s tests -v
```

`generate` 会重建指定输出目录。默认种子、分辨率、扩散步数、阈值等都在
`work/config/generation.json` 中固定。

## 固定输入

- `work/config/generation.json`：种子 `20261208`、8 步噪声调度、256×256
  输出、32×32 潜变量、保真阈值等。
- `work/config/glaze_vocabulary.json`：釉色词表、纹样词表、五种氧化物范围。
- `work/gallery/index.json`：参考釉片唯一有效登记表。文件名约定为
  `<配方编号>__<釉色名>.png`，实际索引以索引表三元组为准。
- `work/samples/trial_descriptions.txt`：覆盖缺失釉色名、缺失配比分量、
  配比越界、未知釉色名、同一纹样重复冲突。
- `work/patches/local_adjustment.json`：局部窑温调整和纹样替换示例。

描述行格式：

```text
T-001 | 配方=R-101 | 釉色=天青 | 配比=SiO2:0.46,Al2O3:0.13,Fe2O3:0.02,CaO:0.20,MgO:0.19 | 窑温=1280 | 纹样=冰裂纹:0.55,兔毫:0.25 | 帧数=3
```

未知字段会按固定规则补齐：缺失/越界氧化物使用该帧参考釉片的主色调、
饱和度和明度统计估算；缺失/未知釉色名使用该配方的默认参考片；窑温缺失
使用 `default_kiln_temp`。每个分量的来源、是否缺失、是否越界、是否可信、
参考片编号和实际作用的帧集合都写入 `conditions.jsonl` 与 SQLite
`provenance` 表。

## 生成确定性

- 每个帧种子由 `seed + frame_id` 经 SHA-256 稳定派生。
- 每一步噪声种子由 `seed + frame_id + step` 稳定派生。
- 噪声设置（beta、alpha、alpha 累积积、sigma、epsilon 哈希）逐条记录到
  `noise_schedule.jsonl` 和 SQLite `noise_schedule` 表。
- 前向潜变量与去噪轨迹写入 `trajectories/*.npz` 和 SQLite
  `latent_trajectory` 表。
- 相同输入、相同种子重新生成时，PNG 文件的像素数组逐像素一致。

## 保真指标

`glaze_lab/metrics.py` 直接读取生成 PNG 和参考 PNG，不读取生成侧的潜变量
统计。它按 12 个等宽色相分区计算加权颜色直方图：

- `histogram_total_variation = 0.5 * Σ|p_generated - p_reference|`
- `dominant_hue_distance = 圆周色相差 / 180°`
- `fidelity_score = 0.72 * TV + 0.28 * 主色调距离`

阈值默认 `0.022`。越阈帧在报告和排序中标为 `degraded`，并记录偏离最大的
色相分区、该分区占比和差值。`glaze_lab/audit.py` 用独立代码重新读取两张
PNG 并复算三项指标，同时核对图像 SHA、像素 SHA 和条件来源 SHA。

## 排序与推荐

`ranking.json` 为每个配方选择保真分数最低的稳定关键帧，按
`degraded, fidelity_score, histogram_tv, dominant_hue_distance, recipe_id,
key_frame_id` 排序。只有关键帧不越阈、全部帧不越阈且条件来源可信的配方
才会进入 `recommendations`，并附上每项指标数值。

## 增量重生成

`incremental` 先从 SQLite `provenance` 表查询被修改分量实际参与推导的帧，
复制基准输出后只重跑这些帧。`incremental_manifest.json` 记录：

- 每个条件修改命中的帧集合与组件；
- 重新生成帧列表；
- 每帧修改前后的图像/像素/潜变量 SHA；
- 未涉帧列表及修改前后图像、像素、潜变量、来源 SHA 是否相等的逐帧证据。

未涉帧文件按字节复制，不进入扩散推进。

## SQLite 与回放

`work/output/glaze_lab.sqlite3` 包含运行参数、参考统计、试片抽取、逐帧条件
潜变量、来源记录、噪声调度、完整轨迹、保真指标和告警。`replay` 按
`recipe_id + seed` 查询帧，使用持久化的条件潜变量与噪声设置重算轨迹并解码，
输出 `replay_manifest.json`，逐帧核对像素、轨迹、噪声调度、条件来源哈希。

## 参考图库稳定性

只有 `gallery/index.json` 登记过的参考片参与生成。新增未登记图片不会改变
任何既有帧；新增其他配方/釉色登记项也不会改变既有帧。已生成帧的参考统计
快照保存在帧记录和 SQLite 中，增量与回放使用该快照。若需登记新釉片，运行
`scripts/register_gallery_plate.py`，不要把同名同索引图片直接替换成不同内容。
