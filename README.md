# Voice Face：离线语音驱动表情与网格形变

把按句切分的配音片段、逐音素边界、整句情绪标签映射为逐帧口型/表情参数与
面部网格顶点序列，并按音素-口型对照表输出低分片段，方便动画师只返工问题区间。
全部资产与样例均在仓库内，不依赖外部数据集或在线服务。

## 快速开始

需要 Python 3.10+ 与 NumPy：

```bash
python3 -m pip install -r requirements.txt
python3 -m voice_face \
  --audio-dir assets/audio \
  --annotation-dir assets/phonemes \
  --emotion-file assets/emotion_labels.csv \
  --output-dir output \
  --seed 20240117 \
  --steps 12
```

输出结构：

```text
output/
├── summary.json                       # 批量状态、业务码与逐片段统计
└── clips/
    └── <片段名>/
        ├── parameters.json            # 逐帧表情参数、口型开合/宽窄、削顶与静音标记
        ├── deformation.json           # 逐帧面部网格顶点
        ├── low_score_segments.json    # 逐音素得分与低分片段清单
        ├── condition_features.json    # 帧级能量、F0、清浊音与音素边界权重
        └── snapshot.json              # 防篡改参数快照
```

`summary.json` 中每段状态为 `ok`（业务码 `OK`）或 `failed`（带
`E_AUDIO`、`E_ANNOTATION`、`E_EMOTION`、`E_INPUT`、`E_ASSET` 等业务码）。
单段失败不会中断其余片段。CLI 退出码：全部成功 `0`，部分失败 `1`，全部失败 `2`。

## 输入格式

### 角色网格与表情基

默认读取 `assets/character_asset.json`，也可用 `--asset` 指定。至少要有
`jaw_open` 与 `mouth_wide` 两个分量；两者是口型核验的可视化依据。

```json
{
  "version": "character-v1",
  "mesh": {
    "vertex_count": 3,
    "vertices": [[0.0, 0.5, 0.0], [-0.5, -0.5, 0.0], [0.5, -0.5, 0.0]],
    "triangles": [[0, 1, 2]]
  },
  "blendshapes": [
    {
      "name": "jaw_open",
      "min": 0.0,
      "max": 1.2,
      "deltas": [[0.0, 0.0, 0.0], [0.0, -0.06, 0.0], [0.0, -0.06, 0.0]]
    },
    {
      "name": "mouth_wide",
      "min": 0.0,
      "max": 1.2,
      "deltas": [[0.0, 0.0, 0.0], [-0.02, 0.0, 0.0], [0.02, 0.0, 0.0]]
    }
  ]
}
```

- `vertex_count` 与 `vertices`、每个分量的 `deltas` 必须都是 `N x 3`。
- `min`/`max` 必须完整且 `min <= max`。
- 分量缺失、上下限颠倒、顶点维度不一致、分量重复或数值非有限时抛出
  `E_ASSET`，并带 `component` 指明具体分量名；不会进入语音分析或生成。
- 也兼容 `components`、`expression_bases`、`amplitude`、`range` 等常见别名。

### 音素边界标注

每个片段使用同名 `.json` / `.csv` / `.tsv` 标注，例如
`assets/phonemes/calm_greeting.json`：

```json
{
  "phoneme_intervals": [
    {"phoneme": "HH", "start": 0.020, "end": 0.137},
    {"phoneme": "AH", "start": 0.137, "end": 0.318}
  ]
}
```

时间单位为秒，区间不可重叠。未覆盖的帧归入 `SIL`。帧槽定义为
`[frame * hop, (frame + 1) * hop)`；边界落在帧槽中时，该帧按两段音素
内部的实际短时能量做权重拆分，并同时输出主音素与 `phoneme_weights`。

### 情绪标签表

CSV 至少包含 `clip,emotion` 两列；JSON 支持 `{"clips": [...]}` 或
`{"片段名": "情绪"}`。内置 `neutral/happy/sad/angry/surprised/fear/disgust`
画像；自定义标签也会通过稳定哈希得到确定性画像。

### 音素-口型对照表

默认 `assets/phoneme_viseme.json`，每个音素给出期望开合度与宽窄区间：

```json
{
  "phonemes": {
    "AA": {"openness": [0.65, 0.95], "width": [0.55, 0.85]},
    "P":  {"openness": [0.00, 0.10], "width": [0.00, 0.08]}
  }
}
```

## 处理语义

1. 对每个 `hop` 帧槽计算短时 RMS 能量与自相关 F0；用归一化自相关置信度判断
   清浊音，并对孤立八度跳变做局部中位数修正。
2. 将音素区间映射到帧槽；边界帧按各音素覆盖采样的能量占比拆分。
3. 帧级音素 one-hot、边界权重、能量、F0、清浊音与情绪画像组成条件矩阵，
   经固定种子随机投影得到条件潜变量；逐生成步迭代残差增量。
4. 自适应平滑会保护低平滑强度、爆破音、高能量和静音帧，避免抹平短促爆破口型。
5. 各分量用邻近在区间内的帧做线性插值收拢，最后再做硬区间校验。
6. 高能量帧的 `jaw_open` 固定为表情基上限并标记 `clipped`；静音帧参数变为
   中性值并标记 `silent`。这两类帧不参与音素低分判定。
7. 每个音素按期望开合/宽窄区间计算两个分项得分，平均后低于
   `--low-score-threshold` 即进入 `segments`；`start_frame`/`end_frame` 为闭区间。

## 可复现与快照

同一语音、标注、情绪、种子、步数和全部分析/平滑参数下，`parameters.json`
与 `deformation.json` 的逐帧数值完全一致。快照记录：

- 语音/标注文件名与 SHA-256、时长、采样率、帧数、F0/静音/削顶统计；
- 情绪标签与确定性情绪画像；
- 种子、步数、平滑窗口/强度/阈值及所有影响数值的配置；
- 角色资产版本/摘要、音素-口型表摘要；
- 首次生成参数与形变的 SHA-256。

按快照重跑：

```bash
python3 -m voice_face \
  --snapshot output/clips/calm_greeting/snapshot.json \
  --audio-dir assets/audio \
  --annotation-dir assets/phonemes \
  --output-dir replay
```

载入时先校验 `payload` 规范化 JSON 的 SHA-256；人工修改任一内容会立即以
`E_SNAPSHOT` 拒绝复用。重跑会核对当前语音、标注、资产和口型表摘要，并在写出
前比对首次的参数/形变摘要，不一致则报 `E_REPRO`。

## 可调参数

```bash
python3 -m voice_face --help
```

常用项：

- `--seed` / `--steps`：随机种子与生成步数。
- `--frame-size` / `--hop`：分析窗与固定帧移（采样点）。
- `--smooth-window` / `--smooth-alpha` / `--smooth-strength-threshold`：
  奇数平滑窗、平滑系数与突变保护阈值。
- `--high-energy-threshold` / `--high-peak-threshold`：极端能量判定。
- `--silence-threshold`：帧静音判定；全段最大 RMS 低于它时整段中性。
- `--low-score-threshold`：低分音素阈值。

## Python API

```python
from voice_face import GenerationConfig, generate_clip, replay_snapshot, run_batch

generate_clip(
    "assets/audio/calm_greeting.wav",
    "assets/phonemes/calm_greeting.json",
    "neutral",
    "output/calm_greeting",
    config=GenerationConfig(seed=42, steps=12),
)
```

`run_batch(audio_dir, annotation_dir, emotion_file, output_dir, config=...)`
返回完整汇总字典。`replay_snapshot(snapshot, audio_dir, annotation_dir, output_dir)`
返回单片段产物并在摘要不一致时报业务错误。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：固定种子重跑一致、种子/情绪变化改变序列、资产三类 `E_ASSET`
定位、边界帧能量拆分、爆破音平滑保护、超界收拢、极端能量削顶与静音中性、
逐音素独立评分、快照防篡改重放、以及批处理局部失败继续。

样例资产由 `python3 tools/create_demo_assets.py` 可重复生成，包括正常语句、
短爆破音、长元音、极端能量和整段静音五段本地合成语音。
