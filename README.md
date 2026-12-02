# 多机位演出音画同步工具

本地 Python 3 + NumPy 工具，用于多机位、独立起始时钟的视频与多轨
16-bit PCM 录音的统一时间基映射、锚点检测、逐片段偏差量测、校正、
复测、超容差诊断和起始时刻修订后的局部重算。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

程序入口：

```bash
python main.py
```

若 `data/` 不存在，无参数运行会先按固定种子生成默认素材，再执行全量分析。

## 生成确定性素材

```bash
python main.py generate \
  --out data \
  --seed 20261203 \
  --cameras 3 \
  --segments 4 \
  --fps 25,30,24 \
  --offset-range-ms 0,600 \
  --audio-tracks 3 \
  --sample-rate 48000
```

生成内容：

- `data/manifest.json`：机位/音轨起始时刻、帧率、采样率、片段与真值。
- `data/video/camN_frames.jsonl`：逐帧视频时刻、亮度与动作框元数据。
- `data/audio/trackN.wav`：16-bit PCM 单声道 WAV。
- `data/annotations/audio_beats.json`：人工节拍标注。
- `data/annotations/clapper_truth.json`：仅供验收的场记真值，分析器不读取。

同一配置重复生成的 JSON、JSONL 和 WAV 文件逐字节一致。

## 全量分析

```bash
python main.py run --data data --out output --tolerance-ms 20
```

主要输出：

| 文件 | 内容 |
| --- | --- |
| `output/timebase_mapping.json` | 机位、音轨与逐片段整数毫秒对照表 |
| `output/audio_anchors.json` | 每轨包络/谱通量检测出的节拍锚点 |
| `output/visual_anchors.json` | 每机位亮度差分/动作区域变化锚点 |
| `output/visual_anchors_after_correction.json` | 时间线平移后重新检测的画面锚点 |
| `output/correction_offsets.json` | 逐片段逐机位取整后的校正偏移 |
| `output/corrected_timebase.json` | 应用校正后的整数时间线 |
| `output/initial_measurements.json` | 首次互相关与锚点配对量测明细 |
| `output/recheck_measurements.json` | 同链路复测明细 |
| `output/sync_result.json` | 首次量测、复测、容差判断与超差原因 |
| `output/over_tolerance.json` | 超容差片段清单 |
| `output/unmeasurable.json` | 锚点不足、未插值的不可量测条目 |
| `output/timeline_exchange.json` | 可导入剪辑软件的 JSON 时间线 |
| `output/snapshot.json` | 带工具版本与 UTC 生成时间戳的完整快照 |

统一时间基为整数毫秒。机位绝对时刻为
`start_ms + frame_pts_ms`，音轨绝对时刻为
`start_ms + sample_index / sample_rate * 1000`，统一就近取整，误差不超过
0.5 毫秒。

## 锚点与偏差量测

音频按固定帧长、固定步长计算 RMS 能量包络和谱通量；以人工节拍标注为
搜索门限，取能量上升沿作为节拍锚点。视频按亮度一阶差分与动作框中心、
面积的相对变化检测场记锚点，并对高斯亮度包络作子帧中心拟合。

每个片段先构造 1 毫秒事件序列，对音频/画面锚点做高斯核互相关，再做
一对一最近锚点配对和稳健中位数精化。偏差定义为
`画面锚点时刻 - 音频锚点时刻`：正值表示音频超前，负值表示画面超前。
少于 2 个可用锚点时输出 `unmeasurable`，不插值。

校正偏移为量测偏差的反向取整。复测重新执行同一套画面检测链，将校正量
仅作为片段级时间线平移施加，不把校正量代入误差公式。

超容差判断同时考虑：

- 复测系统性误差的绝对值；
- 片段内配对锚点残差的 RMS 离散度。

`recheck_error_ms` 是两者最大值，也是与容差比较的复测误差幅值；
`recheck_bias_ms` 保留带符号中位数，用于判定音频/画面超前方向。
因此超差原因分为 `systematic_offset`、`anchor_discrete` 或二者混合。

## 起始时刻修订与局部重算

先建立一次基线快照，再带修订参数运行：

```bash
python main.py run --data data --out output --revision 'cam0+=6'
python main.py run --data data --out output --revision 'track1=199.533574'
```

支持：

- `SOURCE=VALUE_MS`：绝对新起始时刻；
- `SOURCE+=DELTA_MS` 或 `SOURCE-=DELTA_MS`：相对修订量；
- `camera:cam0` / `audio:track0` 前缀；
- `--revision-json revisions.json`，内容为 `{"cam0": 508.68}`。

局部重算读取兼容的历史快照，依据锚点所属片段和时间基依赖生成受影响
片段与机位/片段对；未受影响片段直接复用历史结果。随后独立执行全量重算，
对每个片段、每个机位逐字段比较时间基、首次偏差、校正量、复测误差、
方向、离散度与容差结论。

输出：

- `output/local_recompute.json`
- `output/local_full_comparison.json`

若历史快照版本或数据集内容指纹变化，程序输出
`output/snapshot_replacement.json` 并整体替换，而不是误用旧快照做局部对照。

## 自检

```bash
python main.py verify --data data --out output --check-determinism
```

自检覆盖：

- 整数时间基与真值误差 ≤ 1 毫秒；
- 首次量测与生成器植入偏差误差 ≤ 10 毫秒；
- 取整后复测残差 ≤ 1 毫秒；
- 局部重算与全量重算逐字段一致；
- 固定种子生成器逐字节一致。
