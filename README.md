# 国际广播多语种字幕编排与增量重排

本仓库提供一个完全离线、固定种子的 Python 实现，用于多语种广播节目的字幕双向解析、阿拉伯语/希伯来语塑形、安全区断行、逐字形 Pillow 绘制、节目单变更后的增量重排、全量一致性校验与异常诊断。

## 环境与快速运行

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
python3 -m broadcast_subtitle demo --out artifacts/demo
```

`demo` 会依次生成样本工程、初始状态、6 次插播/语种变更、全量对照、真值、诊断图和校验报告。成功时输出中的 `ok` 为 `true`，退出码为 0。

其他入口：

```bash
# 只生成固定种子工程
python3 -m broadcast_subtitle generate --seed 20261129 --out artifacts/sample

# 对已有工程执行初始生产、增量重排、全量对照和诊断
python3 -m broadcast_subtitle run \
  --project artifacts/sample/project.json \
  --out artifacts/run

# 从工程和 ground_truth.json 重新逐条核对
python3 -m broadcast_subtitle verify --workspace artifacts/run
```

运行环境需要 Python 3.11+、NumPy 和 Pillow。字体默认使用 DejaVu Sans；可通过样式中的 `font_path` 指向其他 TTF/OTF 字体，或用 `BROADCAST_FONT_DIR` 增加字体搜索目录。

## 数据模型

`project.json` 包含：

- `timeline.scenes`：分镜段落及其起止时间。
- `timeline.voiceovers`：口播区间，字幕通过 `voiceover_id` 关联。
- `timeline.sfx_points`：音效点。
- `timeline.inserts`：初始插播广告时段。
- `versions`：`ar`、`he`、`en`、`zh` 等语种版本；每个版本有独立的字幕文本、样式与稳定 `cue_id`。
- `styles`：字体族/字体文件、字号、行距、安全区 `[x, y, width, height]`、对齐、颜色和描边。
- `changes`：按顺序执行的 `insert_add`、`insert_remove`、`insert_modify`、`version_switch`。

插播时段使用素材时间线时间。字幕实际播出时间由所有位于其开始时间之前的启用插播累计顺延，跨插播区间的字幕结束时间也会同步顺延。

## 处理链路

1. **双向解析**（`bidi.py`）
   - 段落方向 P2/P3，显式嵌入/覆盖/隔离 X1-X10。
   - 弱类型 W1-W7、括号 N0、中性类型 N1/N2、隐式层级 I1/I2、行尾重置 L1、视觉重排 L2。
   - 输出每个码点的原始/解析类型、强/弱/中性归类、嵌入层级、逻辑到视觉映射、视觉字符序列、括号配对和异常。
   - 数字区间保持内部 LTR；嵌套括号、`RLE/LRE/RLO/LRO/PDF` 与 `LRI/RLI/FSI/PDI` 均纳入处理。

2. **字形塑形**（`shaping.py`）
   - 从 Unicode 阿拉伯语展示形式区块构造字母的孤立、词首、词中、词末形式表。
   - 按阿拉伯语连接类型与相邻上下文选择形式，输出逐字形前进宽度。
   - `ZWNJ` 中断连接，`ZWJ` 保持连接；组合附加符透明传递连接上下文。
   - 希伯来语仅做双向重排，不替换字形。
   - 使用字体 cmap 检测缺字，缺字输出 `□` 标记并保留原码点/逻辑位置。

3. **安全区断行与排版**（`layout.py`）
   - 以塑形后的字体前进宽度累计，按词贪心装入安全区。
   - 优先在空白处断行；超长词按字素簇回退，并避开仍处于连接上下文的字符边界。
   - 每行做行级 L2 重排，计算基线、行宽、起止坐标和每个字形的 cell/ink 边界。
   - 支持 `start/end/left/right/center` 对齐；RTL 的 `start` 自动落右。

4. **逐字形绘制**（`render.py`、`marks.py`）
   - Pillow 逐字形绘制并合成为 RGBA 字幕叠加图。
   - 阿拉伯语组合附加符使用确定性 Pillow 掩膜，按所属基字形居中，避免孤立组合符出现虚线圆。
   - 每个字形记录逻辑位置、视觉位置、行号、绘制坐标、基线、前进宽度、cell bbox、ink bbox、局部位图尺寸、位图 SHA-256 和相对内容边界。
   - 同时输出 PNG SHA-256 与 NumPy 像素 SHA-256，用于文件级和像素级一致性验证。

5. **增量重排与对照**（`incremental.py`、`pipeline.py`、`verify.py`）
   - 插播增删改通过旧/新字幕实际区间与变更窗口计算受影响集合；语种切换使当前可见版本全部失效。
   - 未受影响字幕沿用先前塑形、排版、图片路径和像素摘要。
   - 每个变更状态另做一次全量重排，仅用于一致性验证。
   - 逐字幕比较语种/时间/文本、塑形字形序列、双向视觉顺序、断行位置、行级视觉顺序、逐字形坐标、cell/ink 边界、位图摘要和整体像素摘要；不一致项定位到 `cue_id` 与具体字段。

6. **异常归因**（`diagnostics.py`）
   - `bidi_bracket_unmatched`、`bidi_bracket_crossing`、`bidi_bracket_level_mismatch`。
   - `missing_glyph`。
   - `orphan_line_start`、`orphan_line_end`。
   - `orphan_forced_join_break`（超长连接词无法避免时的强制断行）。
   - 每条记录包含字幕编号、起止时间码、字符位置、字符、归因类别、说明及可选关联字符。

## 输出目录

```text
run/
  project.json
  ground_truth.json
  consistency_report.json
  verification_report.json
  run_report.json
  timeline.json
  final_image_sequence.json
  states/
    state_000_initial/
      state.json
      anomalies.json
      diagnostic.json
      image_sequence.json
      images/cue_01.png ...
      diagnostics/cue_01.png ...
      diagnostics/index.html
    state_001_chg_001/ ...
```

- `ground_truth.json`：每个变更状态的逐字幕塑形字形序列、双向重排顺序、视觉字符、断行位置、逐行坐标、字形位图边界、PNG 和像素摘要。
- `consistency_report.json`：增量结果与全量重排的逐字段差异。
- `verification_report.json`：重新从工程计算后，对真值、增量/全量、图片文件和像素确定性的综合校验。
- `diagnostics/index.html`：可直接打开的逐行视觉顺序、断行坐标、安全区、基线和异常叠加视图。
- 未受影响字幕的 `image_path` 指向其首次生成的图片，体现产物沿用。

## 确定性约定

- 样本仅使用固定种子 `random.Random(seed)`；同一种子生成完全相同工程 JSON。
- 字体、字号、安全区、对齐、塑形表、断行规则、绘制顺序和 PNG 压缩参数均固定。
- 不对运行时间、主机名或随机临时值编码；同一字幕重复渲染的 PNG 字节、NumPy 像素数组和字形映射完全一致。

## 测试覆盖

`tests/test_core.py` 覆盖数字方向、嵌套括号/显式隔离、阿拉伯四形、ZWNJ/ZWJ、希伯来只重排、缺字标记、安全区断行、附加符边界、逐像素确定性和异常归因。

`tests/test_end_to_end.py` 覆盖固定种子、插播变更影响范围、语种切换、真值生成、增量/全量逐条一致和最终图片序列可访问性。
