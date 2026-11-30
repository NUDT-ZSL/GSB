# 离线双人客服通话质检流水线

在本机离线环境下，对双人客服通话 WAV 与业务槽位定义做固定输入处理，输出：

- 带说话人区分、词级时间边界的逐段转写；
- 整通电话的服务意图标签与置信分值（话术缺失时低置信复核）；
- 工单槽位值，含多次出现的合并与冲突标记；
- 按时间顺序、可逐条核对的结构化会话摘要；
- 依据人工脚本真值计算、可重复核验的质量报告。

全程仅依赖 Python 3 标准库与 NumPy，不访问网络、不调用外部模型。

## 设计原理

人工构造音频把受控词表中的每个词编码为确定的特征频率：

- 词身份：每个词对应一个 FFT 整数 bin 上的特征频率，词间隔 2 个 bin，
  汉明窗旁瓣不会串到其他词；
- 说话人身份：客服与客户使用相差 1 个 bin 的频率，并叠加不同基频的谐波
  载波（客服 110Hz、客户 185Hz），供嵌入聚类区分角色；
- 插话：重叠话轮在时间上叠加，解码器在同一时间槽检出两个不同词峰即标记 overlap。

这套合成方式让“音频→真值”完全确定，因此每条指标都可重复核验。生产环境接入
真实 ASR/声纹模型时，只需替换 `synthesize.py` 与 `transcribe.py` 的编解码部分，
VAD、聚类、槽位、摘要、评测的接口保持不变。

## 目录结构

```
src/ccqa/
  config.py       全部固定参数（采样率、帧长、阈值、流式块长等）
  vocab.py        受控词表、词 ID、特征频率、意图关键词
  wavio.py        单声道 WAV 读写与流式分块读取
  vad.py          短时能量 + 过零率 VAD，短静音不切段
  speaker.py      说话人嵌入、余弦相似度两类聚类、角色映射
  transcribe.py   时间槽网格解码，词级边界、角色归属、重叠检测
  intent.py       客服侧关键词加权意图分类与低置信判定
  slots.py        槽位抽取、数字串合并、多值/冲突合并规则
  summary.py      结构化会话摘要与低置信片段筛选
  synthesize.py   人工脚本 → WAV + 逐词真值标注
  pipeline.py     端到端管线（离线整通 / 长通话流式）
  evaluation.py   边界、聚类、转写、意图、槽位、跨段一致性指标
data/
  intents.json    服务意图类别与关键词权重
  slots.json      工单槽位定义、锚点与合并规则
  scripts/        人工通话脚本（含插话、短确认、冲突、长通话、话术缺失）
  audio/          合成 WAV 输出
  ground_truth/   与 WAV 同步的逐词/话轮真值
tools/            命令行入口
tests/            单元测试
outputs/          结构化结果与质量报告
```

## 快速开始

```bash
pip install -r requirements.txt

# 1. 由人工脚本生成 WAV 与真值（长通话脚本先由生成器产生）
python3 tools/make_long_script.py
python3 tools/generate_data.py

# 2. 对单通电话运行质检管线
python3 tools/run_pipeline.py data/audio/call_01_overlap.wav

# 3. 批量处理并依据真值输出质量报告
python3 tools/run_evaluation.py

# 4. 运行单元测试
python3 -m unittest discover -s tests -v
```

## 覆盖的测试场景

| 通话 | 场景重点 |
| --- | --- |
| `call_01_overlap` | 双人插话重叠、短确认、完整报修流程 |
| `call_02_short_confirm` | 多轮短确认、长数字号码、账单查询 |
| `call_03_slot_conflict` | 同一槽位多次出现且值冲突，保留冲突标记 |
| `call_04_long` | 约 50 秒长通话，触发分段流式与跨段说话人一致性 |
| `call_05_missing_agent` | 客服仅短确认、缺解决方案话术，触发低置信意图 |

## 关键业务规则

- **VAD**：能量门限为主、过零率仅排除极端噪声；短于 300ms 的停顿不切段，
  静音不会成为独立说话人段。
- **聚类**：低频对数谱 + 段级能量/过零率统计构成单位嵌入，确定性最远点
  初始化的两类余弦聚类；低频谱重心更低的聚类映射为客服。
- **流式一致性**：长通话按 10 秒分块读取，首个含语音块确定聚类质心后冻结，
  后续块只做最近质心分配，跨块标签不翻转。
- **槽位合并**：数字槽按最近锚点（联系电话/工单编号）归属，避免串号；
  `keep_all` 保留多值，`keep_latest` 取最后确认并留痕，`flag_conflict`
  在值不一致时显式打冲突标记，绝不只取首次出现。
- **低置信**：客服实质性话轮缺失意图关键词，或整体置信度低于阈值
  （`config.LOW_CONFIDENCE`）时输出 `low_confidence=true` 进入人工复核。

## 质量报告

`outputs/quality_report.json` 包含汇总指标与逐通话明细：

- `mean_speaker_frame_accuracy`：帧级说话人正确率（聚类与真值区间重叠率）；
- `mean_start/end_boundary_deviation`：说话人段起止边界平均偏差（秒）；
- `mean_token_accuracy` / `mean_token_speaker_accuracy`：词级转写与角色正确率；
- `intent_accuracy`、`mean_slot_recall`、`mean_slot_exact_accuracy`；
- `cross_chunk_speaker_consistency`：长通话跨分段角色一致性与翻转清单；
- `low_confidence_intent_calls` 与逐通话 `low_confidence_fragments` 复核清单。
