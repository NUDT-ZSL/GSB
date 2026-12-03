# 水产循环水车间播报口令重定时工具

本工具完全本机离线运行，读取单声道播报 WAV，检测静音与语音段，按策略压缩停顿，并在目标播报窗口内求解语音时间尺度，输出完整播放的 PCM 音频和可核对的 JSON 报告。

## 环境

需要 Python 3.11 或更高版本。

```bash
python3 -m pip install -r requirements.txt
```

## 快速跑通

### 1. 生成固定种子样本

```bash
python3 main.py synth --output-dir samples --seed 20261204
```

默认同时生成以下两类极端样本：

- `long_pause.wav`：长停顿样本，内部停顿约 0.8 至 2.1 秒。
- `fast_speech.wav`：快语速样本，音节率约 7.2 音节/秒、语音段更短。

每个样本旁写出 `*.truth.json`，其中包含真实语音段、真实静音区间、样本边界和语速特征。`synth_report.json` 内也嵌入了全部真值，聚合真值另存为 `truth.json`。

### 2. 重定时长停顿样本

```bash
python3 main.py retime samples/long_pause.wav \
  --truth samples/long_pause.truth.json \
  --output-dir output/long_pause \
  --window 8 \
  --scale-min 0.8 \
  --scale-max 1.3 \
  --silence-policy adaptive \
  --retain-ms 220 \
  --preserve-upto-ms 320
```

### 3. 核对检测偏差

```bash
python3 main.py evaluate \
  --report output/long_pause/report.json \
  --truth samples/long_pause.truth.json \
  --max-boundary-error-ms 50
```

`evaluate` 优先读取 `retime --truth` 已写入报告的真值核对结果；若报告未内嵌核对结果，则从 `detection.json` 对应的检测段重建静音/语音区间，再按允许边界误差返回成功或失败。

## 配置

命令行参数可覆盖 JSON 配置。示例：

```bash
python3 main.py retime \
  --input samples/fast_speech.wav \
  --config config.example.json
```

示例配置位于 `config.example.json`。主要字段如下：

| 字段 | 含义 | 默认值 |
| --- | --- | --- |
| `frame_ms` | 分析帧长 | `25` |
| `hop_ms` | 帧移 | `10` |
| `noise_quantile` | 底噪能量低分位 | `0.20` |
| `energy_margin_db` | 底噪门限余量 | `6` |
| `flatness_threshold` | 静音帧谱平坦度下限 | `0.30` |
| `min_silence_ms` | 最短独立静音时长 | `250` |
| `target_window_seconds` | 目标播报窗口 | 必须提供 |
| `scale_min` / `scale_max` | 语音时间尺度上下限 | `0.8` / `1.3` |
| `expected_sample_rate` | 可选期望采样率 | 不校验 |
| `alignment_band_ms` | 包络对齐带宽 | `180` |

`scale` 的语义是 **输出语音时长 / 输入语音时长**。例如 `1.2` 表示语音段放慢到原时长的 1.2 倍，`0.8` 表示加速到原时长的 0.8 倍。报告同时给出倒数形式的 `playback_speed_factor`。

## 静音策略

`silence_policy` 可写成字符串或对象：

- `preserve`：所有静音原样保留。
- `compress`：所有静音压缩至 `retain_ms`，但不会增加任何静音。
- `delete`：删除所有静音。
- `adaptive`：短于 `preserve_upto_ms` 的静音保留，长静音按 `long_action` 处理。
- `delete_long`：短静音保留，长静音删除。

对象形式支持逐类规则：

```json
{
  "mode": "custom",
  "retain_ms": 220,
  "rules": [
    {"min_ms": 0, "max_ms": 320, "action": "preserve"},
    {"min_ms": 320, "max_ms": 1000, "action": "compress", "retain_ms": 220},
    {"min_ms": 1000, "max_ms": 999999, "action": "delete"}
  ]
}
```

所有压缩目标都会被该静音段自身时长截断，无法产生负压缩量。

## 输出文件

`retime` 在输出目录写出：

| 文件 | 内容 |
| --- | --- |
| `retimed.wav` | 单声道 PCM_16 重定时音频，采样率与输入一致 |
| `report.json` | 汇总报告、错误、配置、检测、时长账目、对齐和真值核对 |
| `detection.json` | 底噪门限、逐帧能量/平坦度、语音与静音段 |
| `silence_decisions.json` | 每个静音段的保留/压缩/删除决策和时长差额 |
| `timing_report.json` | 伸缩因子、窗口可行性、最近可达时长和逐段时间轴 |
| `alignment_report.json` | 逐帧包络对齐、语音段映射、吞并与重叠检查 |

输出音频总时长按整数样本核算。`timing.accounted_output_samples` 与 WAV 实际样本数一致；在窗口可行时，输出长度精确等于目标窗口。

报告中的段区间约定：`start_frame` 与 `end_frame` 为闭区间；`sample_start` 与 `sample_end` 为左闭右开样本区间，并同时提供明确的 `sample_end_exclusive`。

## 不可达窗口

若目标窗口短于 `scale_min` 可达时长，工具仍按 `scale_min` 生成完整音频，不会截断末尾投饵提示，同时：

- 进程返回退出码 `6`。
- `report.json` 的 `error.marker` 为 `target_window_shorter_than_minimum_reachable`。
- `timing.unreachable`、`timing.window_infeasible` 为 `true`。
- `timing.closest_reachable_seconds` 给出最接近可达时长。

若目标窗口长于 `scale_max` 可达时长，工具使用 `scale_max` 完整播完并输出告警，不会为了填满窗口继续加速。

## 检测与对齐

检测流程：

1. 按固定帧长和帧移分帧。
2. 计算短时能量 `dBFS` 与谱平坦度。
3. 以能量低分位加余量估计底噪门限。
4. 仅当能量低于门限且谱平坦度高于阈值时判为静音。
5. 将内部短于 `min_silence_ms` 的瞬时凹陷并入两侧语音。

对齐流程使用原音频与重定时音频的同一帧长能量包络，在时间轴带内执行单调动态时间规整。每个原始帧映射到重定时帧，报告包括包络差、映射偏移、语音段映射区间、吞并段和重叠段。

## 退出码

| 退出码 | 标记 | 情形 |
| --- | --- | --- |
| `0` | - | 成功 |
| `2` | `invalid_configuration` / `missing_*` | 配置越界或缺少必要参数 |
| `3` | `unreadable_audio` / `unsupported_channels` | 音频不可读或不是单声道 |
| `4` | `sample_rate_mismatch` | 采样率与期望值不一致 |
| `5` | `empty_speech_segments` | 未检测到语音段 |
| `6` | `target_window_shorter_than_minimum_reachable` | 窗口短于伸缩下限可达时长 |
| `7` | `processing_failed` 等 | 处理或对齐失败 |

所有运行期失败都会把结构化 `error`、`errors` 记录写入 `report.json`；失败前已经写出的音频或中间报告不会被删除或截断。

## 模块入口

以下三种方式等价：

```bash
python3 main.py retime ...
python3 -m broadcast_retimer retime ...
python3 main.py --input samples/long_pause.wav --window 8 ...
```
