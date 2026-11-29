# 民族乐器录音批次声学分析器

面向二胡、琵琶、笙等独奏乐器改良前后对照录音的本地分析工具。输入为单声道
16-bit PCM WAV、逐音符标注和改良前后配对清单；输出逐音符起音/谐波/衰减特征、
配对偏移清单、弓法/琴体归因、批次统计和可再次读取的增量档案。

样本、分析和归档全部在本机完成，不依赖网络服务或外部录音资产。

## 环境与快速开始

```bash
python -m pip install -r requirements.txt
python generate_samples.py
python analyzer.py --batch samples/demo_batch --output archives
python analyzer.py --batch samples/validation_batch --output archives
python -m unittest -v tests.test_analysis
```

`generate_samples.py` 使用固定随机种子生成 21 对正常样本和 1 个坏输入校验批次。
正常批次包含纯控制、纯弓法、纯琴体、弓法+琴体四类对照，并在 `truth.json` 中
保存解析谐波结构、理论衰减常数、共振参数和预期归因。

常用命令：

```bash
# 默认增量运行；已有指纹不变时直接复用
python analyzer.py --batch samples/demo_batch --output archives

# 忽略缓存，全量重算
python analyzer.py --batch samples/demo_batch --output archives --full

# 覆盖分析参数或容差
python analyzer.py --batch samples/demo_batch --output archives --config my_config.json

# 读取已归档批次
python analyzer.py --show-archive archives/demo_batch
```

## 输入约定

批次目录可包含：

```text
my_batch/
  manifest.json
  notes.json          # 也支持 notes.csv
  pairs.json          # 也支持 pairs.csv
  audio/
    note_001.wav
```

`manifest.json` 示例：

```json
{
  "batch_id": "batch_2026_01",
  "expected_sample_rate": 48000,
  "expected_channels": 1,
  "audio_dir": "audio",
  "notes_file": "notes.json",
  "pairs_file": "pairs.json",
  "config": {}
}
```

`notes.json` 示例：

```json
{
  "notes": [
    {
      "note_id": "n001",
      "audio_file": "audio/n001.wav",
      "start_sample": 0,
      "end_sample": 79200,
      "pitch_hz": 293.6648,
      "performer": "P1",
      "instrument": "erhu",
      "pair_id": "pair_001",
      "variant": "before"
    },
    {
      "note_id": "n002",
      "audio_file": "audio/n002.wav",
      "start_sample": 0,
      "end_sample": 79200,
      "pitch_hz": 293.6648,
      "performer": "P1",
      "instrument": "erhu",
      "pair_id": "pair_001",
      "variant": "after"
    }
  ]
}
```

`pairs.json` 示例：

```json
{
  "pairs": [
    {
      "pair_id": "pair_001",
      "before_note_id": "n001",
      "after_note_id": "n002"
    }
  ]
}
```

标注读取兼容常用别名，例如 `audio`、`start`、`end`、`pitch`、`midi_note`、
`performer_id`。如果没有配对清单，程序会按 `pair_id + variant` 推断并在报告中
给出警告；正式研究批次建议显式提供配对清单。

音频合同：WAV 必须是采样率与 manifest 一致的 16-bit PCM 单声道文件。采样率、
声道数、格式、标注越界、重复编号、缺失配对等问题会逐条写入
`run_report.json`/`analysis_report.json`，可分析的其他音符仍继续处理。

## 输出档案

每次运行写入 `archives/<batch_id>/`：

- `notes_features.json/csv`：逐音符起音、谐波分布、频段能量、共振峰、衰减常数、
  早期反射能量占比与残差超限谐波。
- `pair_differences.json/csv`：所有有效配对的起音斜率差、逐谐波能量差、
  逐谐波衰减常数差、共振峰偏移、显著频段与归因。
- `offset_notes.json/csv`：显著偏移音符清单，含前后角色、样本位置、所属配对、
  显著频段和建议复查项。
- `batch_summary.json`：按乐器/演奏者的显著比例与归因分布、异常位置和复查建议。
- `run_report.json`：业务错误、警告、分析数量及增量复用/重算清单。
- `archive_state.json`：音符/配对依赖指纹与缓存结果，供下一次增量运行。
- `analysis_report.json`：以上内容的完整可回读组合。
- `config_snapshot.json`、`input_snapshot.json`：实际参数与输入哈希快照。

Python 中可直接回读：

```python
from music_analyzer import load_archive

report = load_archive("archives/demo_batch")
print(report["summary"]["attribution_distribution"])
```

## 特征口径

### 起音

- 固定 5 ms 窗、1 ms 步长计算短时能量，电平以该音符峰值归一化为 dB。
- 在相对峰值 -25 dB 至 -3 dB 的上升区做线性回归，得到 dB/s 起音斜率。
- 瞬态质心为起音到峰值区间内按短时能量加权的时间，单位为相对音符标注起点的 ms。
- 不同演奏者、乐器均使用相同窗长、步长和归一化口径。

### 谐波与频段

- 以标注音高为约束，通过谐波和搜索细化基频，再逐个谐波在预期频率附近
  搜索谱峰并做抛物线插值。
- 每个谐波输出频率、相对能量、SNR、跟踪状态和所属频段。
- 乐器频段可配置。默认二胡琴体 180–1800 Hz、弓噪 3000–10000 Hz；
  琵琶琴体 160–1500 Hz、弓噪 4000–12000 Hz；笙琴体 220–2200 Hz、
  气流噪声 2500–12000 Hz。
- 弓噪能量比定义为噪声频段总能量减去该频段内谐波簇能量后的残差，
  再除以全部有效谐波能量。
- 共振峰轨迹由谐波能量去除源谱倾斜后得到的谱包络局部峰给出；同时输出
  共振峰邻域能量，避免宽带能量比稀释局部峰移动。

### 衰减与早期反射

- 用复数解调短时包络跟踪每条谐波，避免长 STFT 窗把早期反射抹平。
- 衰减段中跳过前段反射影响区，对 `ln(A)` 与时间做最小二乘指数拟合，
  得到衰减时间常数、拟合残差和拟合优度。
- 早期反射能量占比为反射窗内观测能量相对拟合衰减指数外推能量的超出部分，
  再除以衰减段观测总能量。
- 拟合残差超过阈值时会逐谐波标记，并进入批次复查建议。

### 配对归因

配对按谐波序号对齐，所有差值均为“改良后减改良前”：

- 弓法证据：弓噪能量比显著偏移，或起音斜率与瞬态质心同时显著且弓噪比同向增加。
- 琴体证据：共振峰显著偏移，且宽频琴体能量或共振峰邻域能量至少一项显著偏移。
- 两类证据同时成立输出 `bow+body`，否则输出 `bow`、`body`、`unclassified` 或 `none`。

琴体判据采用“峰轨迹 + 频段能量”的双条件，因此人工构造的纯弓法样本不会仅因
起音变化被归为琴体变化。默认容差可在 `config_snapshot.json` 查看，也可通过
`--config` 覆盖：

```json
{
  "tolerances": {
    "onset_slope_db_per_s": 25.0,
    "onset_centroid_ms": 6.0,
    "harmonic_energy_db": 1.5,
    "decay_relative": 0.12,
    "decay_absolute_s": 0.015,
    "resonance_peak_hz": 30.0,
    "body_energy_db": 1.2,
    "bow_noise_ratio_db": 1.5,
    "fit_residual_db": 3.0
  }
}
```

## 增量重算闭包

音符特征指纹只依赖：

1. WAV 内容 SHA-256；
2. 起止采样点、音高、乐器；
3. 分析参数与乐器频段参数。

演奏者、配对编号、variant 或配对清单变化不会触发声学特征重算，只会刷新输出元数据
并重算受影响配对。配对差值的依赖指纹包含前后音符特征指纹、演奏者/乐器及比较容差；
批次汇总始终由当前特征与有效配对重新生成。

重跑后在 `run_report.json` 的 `incremental` 中可查看：

```json
{
  "reused_notes": ["n002"],
  "recomputed_notes": ["n001"],
  "reused_pairs": ["pair_002"],
  "recomputed_pairs": ["pair_001"],
  "invalidation_reasons": {
    "n001": "annotation_audio_or_analysis_parameter_changed"
  }
}
```

回归测试会修改一个音符标注，分别执行增量与全量分析，并逐一比较逐音符特征、
配对差值和偏移清单，要求数值完全一致；同时验证仅修改配对清单时所有音符特征均复用。

## 参考样本验收

`truth.json` 给出每个音符的解析谐波频率、理论衰减时间常数、共振峰、早期反射
抽头及预期配对归因。验收测试检查：

- 前 24 个谐波频率误差小于 1 Hz；
- 衰减时间常数相对误差小于 5%；
- 纯控制、纯弓法、纯琴体、组合归因与构造真值一致；
- 纯弓法配对不得出现琴体归因；
- 坏采样率、坏声道、越界标注和缺失配对逐条报错，有效音符仍被分析；
- 音符修订和配对清单修订后的增量结果与全量结果一致。
