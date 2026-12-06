# 口述历史采访录音修复与字幕对齐工具

仅使用 Python 标准库实现的本地 CLI。输入固定种子生成的 16-bit PCM 访谈录音、逐轮次说话人记录、脉冲/边界/信噪比真值与配置；输出修复音频、逐轮质量账目、字幕条目、增量一致性核对和逐轮 SVG 诊断视图。程序不访问网络或外部服务。

## 快速开始

要求 Python 3.10+。

```bash
# 1. 固定种子生成 3 个访谈录音、清洁参考、真值、轮次记录与配置
python3 main.py generate --out-dir data --config-out config/config.json \
  --seed 20261206 --files 3 --sample-rate 16000

# 2. 全量处理
python3 main.py run --data-dir data --config config/config.json \
  --output artifacts/acceptance_full

# 3. 调整检测门限后，从上次结果增量处理并与全量重算逐样本核对
python3 main.py run --data-dir data --config config/config.json \
  --output artifacts/acceptance_incremental \
  --previous artifacts/acceptance_full/result.json \
  --threshold 1000.0 --verify-full

# 4. 查看或再次确认诊断视图
python3 main.py diagnose --result artifacts/acceptance_incremental/result.json

# 5. 标准库验收测试
python3 -m unittest discover -s tests -v
```

也可以使用 `python3 -m oral_history ...` 作为等价入口。

## 数据与目录

`generate` 生成：

- `data/interview_001.wav`：噪声、访谈语音与内嵌脉冲混合后的 16-bit PCM。
- `data/interview_001_clean.wav`：无噪声、无脉冲的清洁参考，用于计算 SNR 真值。
- `data/interview_001.turns.json`：逐轮次起止时刻与说话人归属，轮次记录连续覆盖整段录音。
- `data/interview_001.truth.json`：内嵌脉冲区间、峰值、词尾标记、字幕边界真值与逐轮次 SNR 真值。
- `data/dataset.json`：固定种子数据集清单。
- `config/config.json`：检测、修复、切分、质量与音频格式范围配置。

采样率与声道数白名单、门限和插值参数全部来自配置或 CLI `--set` 覆盖。

## 处理流程

1. **轮次基准**：校验 PCM 格式，将 `start_time_sec` / `end_time_sec` 统一换算为采样索引；逐个检查轮次起始为 0、结束为录音末尾、相邻轮次无重叠且无未说明空档。输出 `round_samples.csv` 和逐轮初始 SNR。
2. **脉冲检测**：逐轮次计算短窗能量、邻域中值突增比值和过零密度；连续候选样本合并为干扰区间。幅度下限只用于排除语音瞬态，不取代能量与过零双条件。逐条与内嵌真值做一对一重叠匹配，输出命中、漏检、虚警、精确率与召回率。
3. **两种修复**：每个检测区间分别执行邻域线性插值和前后样本两侧线性预测；两种候选都在独立的左/右 AR 预测残差下评分，选局部平均残差更小者。所有上下文严格裁剪在轮次边界内。输出修复后全段 WAV、逐轮 WAV、所选方法、区间总残差与平均残差。
4. **字幕切分**：逐轮次按帧能量谷提取活动片段；同归属停顿小于合并门限时合并，停顿过长时保留为独立条目；相邻说话人归属变化时强制分条。输出字幕起止采样点、时长、归属，并与字幕边界真值逐条比对起止偏差、缺失与多余条目。
5. **质量账目**：逐轮计算修复前后 SNR、提升值、边界偏差；若脉冲漏检/虚警、SNR 提升低于门限、字幕边界超出容差或字幕缺失/拆并，则标记 `未达标`，并列出触发的脉冲区间编号与偏差数值。
6. **增量复用**：读取上次 `result.json`，快速重扫每轮检测特征判断受影响集合。脉冲区间不变且修复参数未变的轮次，直接从上次修复 WAV 复制对应样本，不重跑修复、SNR 与质量账目；仅受影响轮次重算。
7. **一致性核对**：`--verify-full` 会在同一输入和参数下再做一次全量重算。逐声道逐样本比较修复音频，逐字幕条比较归属和起止采样点，并比较逐区间所选方法；输出首个不一致位置及两侧结果，全部一致时给出明确确认。
8. **诊断视图**：`diagnostics/index.html` 为逐轮索引；每轮 SVG 同时显示原始与修复后波形、红色脉冲区间、绿色生成字幕边界、黑色虚线真值边界及边界偏差。未达标轮次以红色高亮并关联触发原因。

## 主要输出

每次 `run` 在输出目录生成：

- `result.json`：完整机器可读账目，包括配置、轮次、检测区间、修复方法/残差、SNR、字幕、质量状态、增量复用/重算轮次和一致性结果。
- `summary.txt`：人工摘要与未达标轮次清单。
- `round_samples.csv`：逐轮样本范围、说话人与初始 SNR。
- `pulses.csv`：脉冲位置、峰值幅度、区间长度、检测特征、所选修复方法与残差。
- `cues.csv`：字幕条目起止采样点、时长和归属。
- `quality_ledger.csv`、`failed_rounds.csv`：逐轮质量账目与返工清单。
- `repaired/<recording>_repaired.wav`：逐样本修复后整段音频。
- `repaired/rounds/`：逐轮修复后音频。
- `diagnostics/index.html`、`diagnostics/diagnostics.json`、`diagnostics/rounds/*.svg`：逐轮诊断视图。
- `errors.json`：批量处理中保留的业务错误明细。

## 错误码与退出码

| 业务错误码 | 类别 | 退出码 | 含义 |
| --- | --- | ---: | --- |
| `E1000_CONFIG_INVALID` | parameter | 2 | 配置缺失、类型或取值非法 |
| `E1001_UNSUPPORTED_AUDIO_FORMAT` | parameter | 2 | 采样率/声道数超出白名单，或非 16-bit PCM |
| `E1002_INVALID_DETECTOR_THRESHOLD` | parameter | 2 | 能量门限不大于 0 |
| `E1003_DETECTOR_ALL_SAMPLES` | parameter | 2 | 检测门限使轮次内几乎所有样本都被判为脉冲 |
| `E1004_INVALID_REPAIR_PARAMETER` | parameter | 2 | 插值/预测参数非法 |
| `E2001_TURN_COVERAGE_MISMATCH` | data | 3 | 轮次重叠、空档、越界或未覆盖录音首尾 |
| `E2002_TURN_RECORD_INVALID` | data | 3 | 轮次记录结构、时刻、说话人字段无效 |
| `E2003_WAV_UNREADABLE` | data | 3 | WAV 损坏或 PCM 帧不完整 |
| `E2004_TRUTH_INCONSISTENT` | data | 3 | 真值文件或清洁参考与录音矛盾 |
| `E2005_OUTPUT_FAILED` | data | 3 | 输出文件写入失败 |

退出码 `0` 表示没有参数/数据错误；`2` 表示参数错误；`3` 表示数据不一致。参数错误优先于数据错误汇总。质量低于门限会进入 `未达标` 清单并令文件状态为 `partial`，但不改变参数/数据退出码。

处理按文件、按轮次隔离：某个文件或轮次失败时，已完成轮次仍写入结果，批次继续处理后续文件。退化检测等轮次级错误也会保留其之前完成的轮次。

## 常用参数覆盖

```bash
--threshold 8.0                  # detector.energy_ratio_threshold
--zcr 0.18                       # detector.zero_crossing_density_threshold
--peak-floor 2500                # detector.min_peak_amplitude
--interp-context 20              # repair.interpolation_context_samples
--prediction-order 8             # repair.prediction_order
--prediction-context 64          # repair.prediction_context_samples
--set segmentation.merge_gap_ms=90
```

`--set` 可覆盖任意存在的配置键，值按 JSON 解析。

## 固定种子样例验收

当前工作目录已生成 `--seed 20261206 --files 3 --sample-rate 16000` 的样例数据。最终全量结果：

- 脉冲：真值 11、命中 11、漏检 0、虚警 0。
- 字幕：生成 19 条，缺失 0、多余 0；最大边界偏差 277 样本（17.312 ms），低于 30 ms 容差。
- 修复：19 个轮次中 11 个脉冲区间完成两种方法评分；两种方法均实际被选中，残差均大于 0。
- SNR：以清洁参考逐轮核对，初始 SNR 与生成真值误差为 0 dB；所有含脉冲轮次 SNR 提升均达标。

增量验收使用 `--threshold 1000.0 --previous artifacts/acceptance_full/result.json --verify-full`：复用 14 轮、重算 5 轮，3 个文件均输出“逐样本、逐字幕条完全一致”。
