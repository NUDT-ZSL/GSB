# 吉他工坊音素混淆诊断账本

本仓库实现了一套可完全离线、可重复运行的单声道发音诊断流程。它把固定种子的合成试奏、双门限端点检测、成对模板强制对齐、共振峰与倍频程谱特征判定、追加式诊断账本、重练建议和自动验收串成一条可核对流水线。

核心约束：

- 只依赖 Python 3 标准库与 NumPy。
- 所有录音、真值、测量记录和人工标注都由固定种子在本地生成。
- WAV 为单声道 `PCM_S16LE`，同配置和种子重跑时音频及元数据逐字节一致。
- 不可判定样本不会被强行归入任一类。
- 重诊记录按轮次与判定依据追加修订，不覆盖旧记录。
- 异常输入先被拒绝，不进入诊断账本。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 run_demo.py
```

`run_demo.py` 会执行 `demo --fresh`：重建本地模板与固定种子数据，生成 33 段录音，完成诊断，写入账本与建议，并生成自动验收报告。

也可以分步运行：

```bash
python3 -m guitar_diagnostics.cli --root . init
python3 -m guitar_diagnostics.cli --root . generate --force
python3 -m guitar_diagnostics.cli --root . generate --check-determinism
python3 -m guitar_diagnostics.cli --root . diagnose --all
python3 -m guitar_diagnostics.cli --root . recommend
python3 -m guitar_diagnostics.cli --root . verify
```

注意 `--root` 是主命令参数，放在子命令之前。

## 目录与产物

准备数据：

- `data/templates.json`：四组成对模板库，覆盖清浊、送气、圆唇、前后位。
- `data/rounds.json`：固定种子的轮次、目标音素序列、腔体与录音位置配置。
- `data/cavity_measurements.csv`：面板厚度、腔体深度、材料与音梁测量记录。
- `data/manual_annotations.csv`：制琴师人工听辨标注；刻意留有一组缺失样本用于验证未校准路径。

生成与诊断：

- `artifacts/generated/wav/*.wav`：单声道 16-bit PCM 试奏录音。
- `artifacts/generated/metadata/*.json`：每段录音的真实边界、混淆真值、所用模板编号和插值轨迹。
- `artifacts/generated/manifest.json`：全部录音与元数据的 SHA-256。
- `artifacts/ledger/diagnostic_ledger.jsonl`：追加式诊断账本，每行一个不可变修订事件。
- `artifacts/ledger/training_recommendations.json`：按制琴师与全局汇总的重练建议，也是精确回读源。
- `artifacts/ledger/training_recommendations.csv`：同内容的便于人工查看表格。
- `artifacts/reports/verification.json`：自动验收统计与异常拒绝结果。
- `artifacts/reports/rejected_inputs.jsonl`：CLI 运行中被拒绝或未通过端点门的输入说明。

## 1. 确定性生成器

`guitar_diagnostics.generator` 根据每个音素的以下输入合成整数 PCM：

- 目标音素、意图侧、实际产出侧与模板编号；
- 基频起止值；
- 三段共振峰目标；
- 时长、信噪比与录音位置；
- 可选 `ambiguity_mix`，使产出轨迹落在两侧模板之间；
- 腔体深度与面板厚度带来的共同共振峰偏移。

合成采用确定性谐波源、模板共振峰包络、成形气流噪声和位置相关频率响应。随机数统一由 `PCG64(seed)` 产生。元数据使用排序键、紧凑分隔符和固定换行写入，不包含运行时间，因此同配置重跑可逐字节比较。

每个音素元数据包含：

```json
{
  "true_start_sample": 1280,
  "true_end_sample": 4431,
  "true_side": "A",
  "true_confusion_category": null,
  "template_id": "voicing_qz_A",
  "alternative_template_id": "voicing_qz_B"
}
```

`manifest.json` 同时记录 WAV 与元数据的 SHA-256，便于外部复核。

## 2. 双门限端点检测

`guitar_diagnostics.endpoint` 仅使用因果历史，不读取未来帧：

1. 以 25 ms 帧、10 ms 跳步计算短时能量与过零率。
2. 用滑动历史安静帧的第 20 百分位估计噪声底。
3. 联合使用能量高门限、能量低门限和过零率上界进入/维持判活。
4. 以起音/释放帧滞回和最短静音间隔合并有效发声段。
5. 对帧级区域再以 5 ms 子帧能量做样本级回裁。

结果输出 `valid_segments`、段间 `gaps`、静音占比和噪声底摘要。错误均有 `code`、`location` 和可定位的采样区间：

- `NO_VALID_SEGMENT`
- `SHORT_SEGMENT`
- `EXCESSIVE_SILENCE`
- `EMPTY_AUDIO` / `AUDIO_TOO_SHORT`

有效段及间隙只会使用非负、范围内的整数索引。

## 3. 成对模板强制对齐

对齐在端点有效段内运行。对音素序列中每个音素分别考察 A/B 两个模板，形成 `2^音素数` 条候选路线，并用动态规划在窗口约束下求累计代价最小路径。代价同时包含：

- 倍频程谱包络距离；
- 逐帧共振峰轨迹偏差；
- 片段时长与模板时长的对数比惩罚。

输出逐音素边界、全局 `candidate_paths` 与 `feasible_routes`、对齐置信度、每条 phone 的置信度和 `needs_review` 标记。边界会校验严格递增、正时长和有效段范围内不溢出。

## 4. 音素特征与区分裕度

对每个对齐片段：

- 在 80 Hz 至 4500 Hz 范围逐帧取谱峰，得到前三共振峰并做 5 帧中值平滑；
- 在 `[125, 250, 500, 1000, 2000, 4000] Hz` 六个倍频程带聚合谱包络；
- 计算片段时长与模板期望时长的相对比。

随后分别计算片段到 A、B 两侧模板的加权距离。区分裕度定义为：

```text
signed_margin = (distance_B - distance_A) / (distance_A + distance_B)
```

正值偏向 A，负值偏向 B。`absolute_margin` 为判定所依据的最小区分裕度。每个谱、共振峰、时长特征都输出 `distance_a`、`distance_b`、`delta_a_minus_b` 与偏向方向，并选出偏离最大的特征项。

## 5. 判定与拒识

默认门限：

- `min_distinguishing_margin = 0.12`
- `min_distance_gap = 0.004`

低于任一门限即输出 `status = "undecidable"`，原因代码为 `MARGIN_BELOW_REJECT_THRESHOLD` 或 `SIDE_DISTANCES_TOO_CLOSE`。此时 `detected_side`、`detected_phoneme`、`confusion_category` 一律为 `null`，不会强行归类。

可判定样本输出检测侧、命中的模板、是否构成混淆、所属混淆类别、所用最小裕度与最大偏离特征。对齐置信度低于门限的 phone 另标为 `needs_review`，不会被伪装成强结论。

## 6. 账本、聚合与建议

账本是 `JSONL` 追加文件。每个事件包含：

- `diagnosis_key`：制琴师、轮次、录音、位置的组合；
- `revision`：同一键的递增修订号；
- `basis_hash`：模板库、元数据、门限与端点配置哈希；
- `previous_record_id` 与 `is_rediagnosis`；
- 完整诊断对象。

相同轮次再次诊断会追加新 revision，不静默覆盖旧行。聚合时只取每个 `diagnosis_key` 的最高 revision，因此重诊不会重复累计同一轮次的音素对。

按制琴师和全局汇总以下字段：

- `occurrences`
- `judgeable_count`
- `undecidable_count`
- `average_distinguishing_margin`
- `confusion_frequency`
- `calibrated_occurrences`
- `uncalibrated_occurrences`
- `calibration_status`

排序优先使用校准完整的配对，然后按：

```text
priority_score = confusion_frequency * max(0.05, 1 - average_distinguishing_margin)
```

降序排列；同分依次比较混淆频次、平均裕度和 `pair_id`。建议行同时保存全部排序依据取值。人工标注缺失的配对会显示 `uncalibrated` 或 `partially_uncalibrated`、非零出现次数与未校准次数，并标记 `ranking_eligible = false`，不会按零频次静默处理。

## 7. 检索与回读

```bash
python3 -m guitar_diagnostics.cli --root . search --luthier L01 --latest
python3 -m guitar_diagnostics.cli --root . search --luthier L01 --round R02
python3 -m guitar_diagnostics.cli --root . search --luthier L02 --position near_panel --latest
```

检索返回账本事件原文。`read_ledger()` 重读后保持所有字段与嵌套值一致；账本事件不依赖进程内对象补全。

## 8. 自动验收

```bash
python3 -m guitar_diagnostics.cli --root . verify
python3 -m unittest discover -s tests -v
```

`verification.json` 自动核对：

- 端点外边界与生成器 `speech_start_sample` / `speech_end_sample`；
- 逐音素对齐边界与真值边界的误差中位数、P90、P95；
- 边界单调性与有效段溢出；
- 可判定侧的准确率、混淆布尔准确率、拒识率、分四类的统计；
- 以人工标注混淆频次构造期望重练顺序，与实际建议顺序做精确匹配和 Kendall τ；
- 插值越界、采样率不符、模板编号缺失三类异常是否被拒绝；
- 异常检查前后账本事件数是否保持不变。

当前固定种子演示的结果：

- 33 段录音、34 个音素真值全部完成处理；
- 可判定 32 个，不可判定 2 个，覆盖全部四类；
- 可判定侧准确率 `1.0`，混淆布尔准确率 `1.0`，拒识率约 `0.0588`；
- 对齐边界绝对误差中位数 `60` 个采样点，P95 `68.3` 个采样点；
- 单调失败 `0`，越界失败 `0`；
- 三个制琴师/全局范围的人工标注期望排序全部精确匹配；
- 三类异常均出现预期错误码，账本事件数前后不变。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子 WAV/元数据逐字节一致；
- 多音素对齐边界单调、不溢出、输出候选路径数与置信度；
- 完整验收报告通过；
- 同轮重诊追加 revision 且聚合不重复计数；
- 缺失人工标注显式保持未校准；
- 异常输入不写账本；
- 无语音、短段、静音过多三类端点错误均有可定位代码。

## 关键输入校验

录音处理前会核验：

- WAV 为单声道 16-bit PCM，且实际采样率与模板库、轮次配置、元数据一致；
- `total_samples`、声道声明与实际 WAV 一致；
- 每个 phone 的 `template_id` 存在且属于对应音素对；
- `intended_side` 为 A/B；
- 真实边界严格递增且在 `[0, 总采样点]`；
- `render_trace.formant_interpolation` 的 `sample_bounds`、`index_bounds` 和 `normalized_bounds` 均在范围内。

违反上述规则时返回 `status = "rejected"` 与结构化 `errors`；CLI 不会把该结果写入 `diagnostic_ledger.jsonl`。

