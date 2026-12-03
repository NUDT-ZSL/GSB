# 电梯运行声离线分析工具

面向电梯维保调度员的本地离线工具。程序用固定种子合成带井道风声、启停、门机提示音、稳态电机啸叫与敲击异响的单声道录音，再完成事件检测、稳态/瞬态分离、模板归类、异响证据、独立参考检测核对和噪声档可信范围判定。

运行不访问网络，也不依赖外部音频数据。

## 环境与安装

需要 Python 3.10 及以上版本：

```bash
python3 -m pip install -r requirements.txt
```

## 一次运行

```bash
python3 main.py
```

默认行为是：

1. 读取或创建 `configs/default.json`；
2. 用固定种子生成 `low`、`medium`、`high` 三档噪声录音及真值；
3. 以 `medium` 作为主录音输出事件时间线与证据；
4. 用三档结果形成可信范围和误检分组报告。

其他入口：

```bash
python3 main.py run --config configs/default.json --output-root .
python3 main.py generate --config configs/default.json
python3 main.py analyze --audio samples/elevator_run_medium.wav --truth truth/elevator_truth_medium.json
python3 main.py init-config --config configs/custom.json
python3 -m elevator_acoustic
```

可选 `--templates path/to/templates.json` 覆盖配置内参考模板。`analyze` 可加 `--expected-sample-rate 16000` 检查采样率。

## 配置

`configs/default.json` 的关键字段：

- `seed`、`sample_rate`、`duration_samples`：确定性生成参数。
- `noise_tier`：主分析噪声档；`calibration_noise_tiers`：用于可信范围核对的所有噪声档。
- `events[]`：每类事件的 `event_type`、精确 `start_sample`/`end_sample`、`base_frequency_hz`、`rhythm_period_s`、`snr_db`。
- `analysis.frame_length`/`hop_length`：分帧参数。
- `analysis.noise_window_seconds`、`noise_quantile`：滑动历史噪声底。
- `analysis.onset_margin_db`、`release_margin_db`、`hangover_seconds`：自适应双门限与滞后回退。
- `analysis.transient_fluctuation_rate_hz`、`steady_max_envelope_span_db`：稳态/瞬态分离阈值。
- `templates[]`：参考模板的频段分布、节奏周期、时长、谐波性、峰值因子及其权重。

生成器支持四类事件：`start_stop`、`door_chime`、`motor_whine`、`impact`。真值文件中的 `modulation_type` 为 `steady` 或 `transient`。

同一配置重复运行会生成逐字节一致的 WAV；`results/analysis_summary.json` 记录每个 WAV 的 SHA-256。

## 输出

```text
samples/
  elevator_run.wav                 # 主录音（medium）
  elevator_run_low.wav
  elevator_run_medium.wav
  elevator_run_high.wav
truth/
  elevator_truth.json              # 主真值
  elevator_truth_{tier}.json
results/
  event_timeline.json              # 按时间升序的事件时间线
  detected_events.json             # 检测事件、分类置信度及判定依据
  impact_evidence.json             # 逐条敲击证据与回看区间
  frame_features.csv               # 逐帧能量/平坦度/谐波性/噪声底/双门限/活动标记
  verification_report.json/.md     # 独立参考检测核对、分组漏检误检、可信范围
  calibration_matrix.json          # 事件类型 x 噪声档汇总
  analysis_report.md               # 调度员可读时间线与派单建议
  analysis_summary.json            # 运行摘要与文件哈希
  events.csv                       # 时间线表格
  reference_templates.json         # 本次使用的模板快照
```

每个敲击证据包含：

- 录音回看起止采样点与秒数；
- 占用频段及能量占比；
- 相邻敲击重复周期、重复次数和起伏速率；
- 峰值/高能帧相对稳态背景的能量差；
- 模板与调制置信度，以及“立即派单/先回放复核/暂不派单”的建议。

## 判定方法

1. 以短时能量、谱平坦度、谐波性和四段频段能量构成逐帧特征。
2. 噪声底由最近 `noise_window_seconds` 内非活动帧的滑动历史分位数得到；活动期间冻结进入事件时的底噪，避免长稳态啸叫自我抬升。
3. 使用较高的起始门限、较低的释放门限和迟滞保持实现自适应双门限。短间隔片段按 `event_gap_seconds` 合并为同一节奏事件。
4. 依据包络起伏速率、峰值因子和包络动态范围做稳态/瞬态判定；动态范围超过阈值的段不能判为稳态。
5. 用频段分布、节奏周期、时长、谐波性和峰值因子对模板计算归一化匹配代价，归入最低代价模板。
6. 独立参考检测器使用全段分位底噪和独立包络滞回，与主门限检测器逐事件比对边界。
7. 按“事件类型 + 噪声档”统计漏检率、误检率、类型/调制准确率和边界偏差。只有召回率、精确率、类型/调制准确率和边界误差同时达标的组合才写入可信范围。

## 异常业务码

校验失败时只向标准错误输出 JSON，不提交结果目录，不产生半成品时间线或证据清单。

| 错误码 | 含义 |
|---|---|
| `E_SAMPLE_RATE_MISMATCH` | 录音、真值或期望采样率不一致 |
| `E_FRAME_LONGER_THAN_CLIP` | 帧长大于录音片段长度 |
| `E_TEMPLATE_MISSING` | 参考模板文件/集合缺失或为空 |
| `E_TRUTH_SAMPLES_MISMATCH` | 标注采样点数与录音不一致 |
| `E_INVALID_CONFIG` | 配置字段非法 |
| `E_TEMPLATE_INVALID` | 模板结构非法 |
| `E_AUDIO_READ` / `E_TRUTH_READ` | 录音或标注无法读取 |

所有分析输出采用“临时目录完成后原子提交”的方式；校验失败不会产生半成品时间线或证据清单。

## 验证

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：WAV 逐字节确定性、默认端到端四类事件、时间线/证据文件、采样率错误、帧长错误、模板缺失、标注采样点数不一致，以及失败时不生成结果目录。

## 使用边界

结果用于调度复核，不替代现场检修。配置中的模板与门限来自合成场景；真实手机录音建议先用已知工单校准 `onset_margin_db`、`flatness_gate`、`event_gap_seconds` 和模板频段。报告会明确本次可用的“事件类型 + 噪声档”组合；不在可信范围内的组合应更换录音位置、补充参数或转人工复核。
