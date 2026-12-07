# 温室番茄延时视频确定性编辑内核

这是一个完全本机离线、仅依赖 Python 3 与 NumPy 的编辑/检测内核。它读取固定
种子生成的温室延时帧、逐帧果实掩码、编辑指令、时间戳和同步标记，在掩码约束
下逐步生成编辑后果实外观，回填到原背景，并输出可回读的编辑一致性账目。

核心保证：

- 掩码外像素逐通道逐字节保持原值，账目中的 `fidelity`（掩码外变化率）恒为 0。
- 同一输入、同一种子重跑时，帧、掩码、真值、编辑视频、步日志和账目逐字节一致。
- `ground_truth/` 不参与对齐、编辑或漂移检测；只有 `verify` 命令读取真值。
- 支持按帧号回看漂移判据、边界坐标、闪烁坐标和保真度；支持只重生成指定帧区间。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

入口为模块命令行，无需安装即可运行：

```bash
python3 -m tomato_edit --help
```

也可以 `pip install -e .` 后使用 `tomato-edit` 命令。

## 快速开始

```bash
# 1. 生成内置慢生长、快生长与对齐异常样本
python3 -m tomato_edit generate --out data --overwrite
# 等价入口：python3 generate_samples.py --out data --overwrite

# 2. 对齐、编辑、回填、漂移检测并写账目
python3 -m tomato_edit run --data data/slow --out runs/slow --overwrite
python3 -m tomato_edit run --data data/fast --out runs/fast --overwrite
python3 -m tomato_edit run --data data/alignment_broken --out runs/alignment_broken --overwrite

# 3. 回看漂移帧、单帧依据、真值校验
python3 -m tomato_edit drift --run runs/slow
python3 -m tomato_edit inspect --run runs/slow --frame 10
python3 -m tomato_edit verify --run runs/slow --data data/slow

# 4. 只重生成第 5..10 帧，并核对与原编辑结果逐字节一致
python3 -m tomato_edit regen --run runs/slow --start 5 --end 10

# 5. 固定种子重跑逐字节比对
python3 -m tomato_edit run --data data/slow --out runs/slow_repeat --overwrite
python3 -m tomato_edit compare --a runs/slow --b runs/slow_repeat

# 6. 内置端到端验收
python3 -m tomato_edit selftest
```

`make samples`、`make runs`、`make test`、`make selftest` 提供同样入口。

## 数据布局

生成器写入的样本目录：

```text
data/<name>/
  dataset.json          # 种子、尺寸、帧数、异常帧元数据（不含真值）
  frames/               # 延时 RGB PNG 帧
  masks/                # 逐帧果实对象掩码（0/255 灰度 PNG）
  ground_truth/         # 果实中心、半径、边界、轨迹真值，仅 verify 读取
  timestamps.tsv        # frame_id <TAB> timestamp_seconds
  sync_markers.tsv      # frame_id <TAB> sync_marker
  instructions.txt      # frame_id <TAB> instruction_timestamp <TAB> instruction
  manifest.json         # 样本文件 SHA-256
```

编辑指令是 UTF-8 文本，动作关键词支持：

- 高亮：`高亮`、`提亮`、`highlight`、`brighten`
- 去遮挡：`去遮挡`、`去遮`、`去除遮挡`、`deocclude`、`unocclude`
- 换色：`换色`、`变色`、`改色`、`recolor`、`hue`

`slow`、`fast`、`alignment_broken` 三个内置样本分别覆盖高亮、去遮挡、换色分支。

## 运行输出

```text
runs/<name>/
  alignment.json        # 按时间戳排序、可编辑性、跳过原因、同步标记
  aligned/fruit/        # 果实 bbox 裁剪
  aligned/fruit_mask/   # 裁剪掩码
  aligned/background/   # 完整背景视图（掩码内填 0）
  edited/               # 编辑后完整帧
  object/               # 编辑后对象 bbox 裁剪
  object_mask/          # 对象 bbox 掩码
  logs/                 # 每帧逐步生成日志
  ledger/frame_XXXX.json# 每帧账目
  ledger/index.json     # 帧号/帧 ID 到账目文件的索引
  ledger.json           # 汇总账目、漂移清单、逐帧记录
  manifest.json         # 编辑结果与账目文件 SHA-256
  run_config.json       # 种子、阈值、数据路径等重生成配置
  regenerated/          # 区间重生成结果（按 range_start_end 分目录）
```

## 关键算法

### 1. 时间戳对齐

按 `(timestamp, 源文件行号)` 稳定排序。以下情况将帧标记为不可编辑并跳过
生成：

- 缺少掩码、缺少帧、缺少指令；
- 时间戳与排序后前一帧重复；
- 掩码为空或无效。

同步标记用于核对指令时间戳与帧时间戳；不一致会记录 `sync_ok=false`，但不
改变掩码/重复时间戳的硬性跳过规则。

### 2. 条件潜变量

关键词按出现顺序抽取并做 SHA-256 哈希，动作与外观条件共同决定潜变量序列。
维度公式：

```text
dim = 12 + (hash(keywords) % 8) + round(mask_area_ratio * 10)
```

第 `k` 个元素只依赖 `seed`、关键词哈希、动作和 `k`，并以帧序号作平滑相位，
因此相同输入逐元素一致；果实面积变化导致维度变化时，前缀元素仍保持连续。

### 3. 逐步生成

```text
steps = clamp(4 + instruction_word_count + round(mask_area_ratio * 8), 6, 24)
```

从固定种子初始化潜变量，每一步：

```text
weight_s = 1 - 0.62 * (s-1)/(steps-1)
sigma_s  = 0.16 * (1 - (s-1)/(steps-1))^2
z <- z + weight_s * (condition - z) + sigma_s * noise_s
```

即线性引导到条件潜变量，并随步数衰减噪声。`logs/frame_XXXX.json` 记录每一步的
`weight`、`noise_sigma`、`residual_before`、`residual_after`、引导/噪声范数和
潜变量校验和。

### 4. 掩码回填

- 掩码外：原帧像素逐通道直接保留，不做任何滤波或插值。
- 掩码内：由潜变量解码高亮/去遮挡/换色外观。
- 边界：4 像素宽带内用 smoothstep 从背景过渡到编辑对象；记录
  `boundary_gradient_continuity` 与 `background_gradient_change`。
- 回填后强制检查掩码外逐字节相等，否则运行失败。

### 5. 漂移检测

相邻可编辑帧之间：

- 掩码边界位移：当前边界点到前一帧边界点的最近距离，取稳健 p95。
- 光流不一致：在果实边界做确定性块匹配光流，检查预测边界落点与真实边界的
  最近距离。
- 闪烁位置：用块匹配流把前一帧 warp 到当前帧，在边界上统计光流残差超阈值的
  坐标。
- 时间一致性：编辑区内 4 像素网格块匹配流场的总变差，转换为
  `flow_smoothness = 1/(1+flow_tv)`。

慢/快生长阈值由掩码等效半径逐帧增量中位数自动分类，也可用
`run --growth slow|fast` 强制：

| 指标 | 缓慢生长 | 快速生长 |
|---|---|---|
| 边界位移 p95 | > 2.50 px | > 3.50 px |
| 光流不一致均值 | > 0.22 px | > 0.30 px |
| 闪烁像素数 | >= 12 | >= 15 |
| 闪烁像素比例 | >= 0.15 | >= 0.15 |

内置样本的异常帧会在进入和恢复时各触发一次漂移：慢生长为
`9,10,18,19`，快生长为 `7,8,15,16`；正常帧不触发。

## 账目回读

Python API：

```python
from tomato_edit.ledger import (
    read_ledger, read_frame_record, read_step_log,
    inspect_frame, read_drift_frames, regenerate_range,
)
from tomato_edit.verify import verify_run, compare_runs

record = read_frame_record("runs/slow", 10)      # 按 1 基帧号
record = read_frame_record("runs/slow", "frame_0010")
log = read_step_log("runs/slow", 10)
basis = inspect_frame("runs/slow", 10)["drift"]["basis"]
```

每帧账目至少包含：

- `fidelity`、`outside_exact`、`composite.outside_change_rate`
- `drift.flagged`、`drift.reasons`、`drift.basis`
- `drift.boundary_coords`、`drift.flicker_coords`
- `temporal.flow_smoothness`、`temporal.flow_tv`
- `generation.log_ref`、逐步日志校验和
- 编辑帧、对象裁剪、对象掩码和步日志的相对路径与 SHA-256

`regenerate_range(run, start, end)` 只读取所请求帧及其掩码，不重新跑全段
漂移检测；输出与原编辑帧逐字节一致时 `all_match_original=true`。

## 确定性实现

- PNG 使用纯 Python 编码器，固定 zlib 等级、固定滤波类型、无时间戳 ancillary
  chunk；同一数组编码字节固定。
- JSON 使用 `sort_keys=True`、固定分隔符、UTF-8、结尾换行。
- 随机数全部来自固定 `numpy.random.SeedSequence`/`PCG64`，不依赖 Python
  `hash()` 的随机化。
- 数据集输入哈希只覆盖帧、掩码、时间戳、同步标记、指令和 `dataset.json`，
  不覆盖 `ground_truth/`。
- 生成器与编辑结果均不写时间、主机名或绝对输出路径到账目。

## 测试与验收

```bash
python3 -m unittest discover -s tests -t . -v
python3 -m tomato_edit selftest
```

测试覆盖：

- PNG/JSON 字节确定性；
- 同种子生成器重跑逐字节一致（含真值）；
- 修改真值文件不影响编辑结果与账目；
- 缺失掩码/重复时间戳跳过；
- 潜变量维度、步数公式、逐步残差/权重与固定种子；
- 掩码外逐字节不变、边界连续性、三种动作；
- 慢/快生长阈值分支、异常帧命中与正常帧零误报；
- 账目回读、步日志、区间重生成逐字节一致；
- CLI 端到端。

## 说明

本内核用确定性的条件潜变量与外观解码替代重量级扩散模型，目的是在无数值
漂移、无外部依赖的本机离线环境中提供可审计、可复现的编辑与检测流程。所有
“生成”步骤、调度权重、噪声和残差均可在账目中逐帧逐步骤回读。
