# 普通话朗读逐音素诊断服务

离线、确定性、可复核的普通话朗读批阅服务。输入单声道 WAV 与目标文本，输出：

- 自适应噪声基线 VAD 与有效语音段采样点；
- 目标词/句/音素展开与多发音变体选择；
- 毫秒级音素边界、逐音素置信度和对齐账本；
- 梅尔谱包络、时长比、基频走势特征；
- 替换、遗漏、插入三类偏误；
- 单词/句子/整体评分及扣分来源；
- 引用实际偏差方向与发音要点的改进建议；
- 按作业号持久化并可原样复取的 JSON 报告、账本、错误索引和错误音频片段。

实现不依赖在线 ASR、真实账号或外部下载。固定样本、词典、参考音素向量和人工标注均在仓库内。

## 启动

环境要求：Linux/WSL Ubuntu，Python 3.10+。

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
./run.sh
```

默认监听 `127.0.0.1:8000`，可覆盖：

```bash
HOST=0.0.0.0 PORT=8000 ./run.sh
```

等价命令：

```bash
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

交互式文档：`http://127.0.0.1:8000/docs`

健康检查：`GET http://127.0.0.1:8000/health`

支持的音频为单声道整数 PCM WAV，采样率 `8000` 或 `16000 Hz`。其他采样率返回独立业务错误码。

## 固定数据

| 文件 | 用途 |
|---|---|
| `data/samples/learner_clean.wav` | 无故意偏误的朗读 |
| `data/samples/learner_errors.wav` | 含遗漏、替换、插入和拉长韵母的朗读 |
| `data/samples/learner_sentence_omission.wav` | 整句漏读 |
| `data/samples/single_syllable.wav` | 仅一个“好”音节 |
| `data/samples/silence.wav` | 纯数字静音 |
| `data/samples/stationary_noise.wav` | 全段平稳噪声 |
| `data/samples/unsupported_44100.wav` | 44.1 kHz 错误采样率测试 |
| `data/invalid_audio.wav` | 非法音频测试 |
| `data/samples/reference_calibration.wav` | 词典参考向量的固定校准音频 |
| `data/lexicon.json` | 词条、多发音变体、24 维参考向量、时长和发音要点 |
| `data/annotations/learner_errors.json` | 人工偏误标注 |
| `data/annotations/learner_sentence_omission.json` | 整句漏读人工标注 |
| `data/assignments/*.json` | 作业目标文本及样本索引 |

`scripts/generate_fixtures.py` 可确定性重生成这些固定资产；评测不要求重生成，仓库中的文件即为固定输入。

`learner_errors.wav` 的人工标注期望为：

- “是”整词遗漏，目标音素 `sh`、`i4` 均为遗漏；
- “国”的韵母 `uo2` 被读成开口的 `a`，为替换；
- “天”和“气”之间多出 `l`、`e5` 一段，为两个插入音素；
- “好”的 `ao3` 被明显拉长，但仍应完成正常对齐。

## API

### 提交 multipart 作业

```bash
curl -s -X POST http://127.0.0.1:8000/api/jobs \
  -F 'audio=@data/samples/learner_errors.wav' \
  -F 'assignment_id=lesson_001' \
  -F 'job_id=demo-001'
```

字段：

- `audio`：必填，单声道 PCM WAV；
- `target_text`：可选；省略时取 `assignment_id` 对应目标文本；
- `assignment_id`：可选，默认 `lesson_001`；
- `thresholds`：可选 JSON 字符串，只影响偏误判定，不影响对齐边界；
- `job_id`：可选；相同作业号且输入、目标、阈值完全一致时幂等返回首次报告。

### 直接提交仓库内固定样本

```bash
curl -s -X POST http://127.0.0.1:8000/api/jobs/from-sample \
  -H 'Content-Type: application/json' \
  -d '{"sample_name":"learner_errors.wav","assignment_id":"lesson_001","job_id":"demo-001"}'
```

### 其他接口

| 方法与路径 | 说明 |
|---|---|
| `POST /api/jobs/json` | JSON + base64 WAV 提交 |
| `POST /api/analyze` | multipart 提交别名 |
| `POST /api/vad` | 只做音频校验和 VAD，便于单独核对极端输入 |
| `GET /api/jobs/{job_id}/report` | 原样读取首次持久化报告 |
| `GET /api/jobs/{job_id}/phoneme-ledger` | 逐音素评分账本 |
| `GET /api/jobs/{job_id}/errors` | 错误片段索引 |
| `GET /api/jobs/{job_id}/alignment` | 对齐边界与路径摘要 |
| `GET /api/jobs/{job_id}/snippets/{error_id}.wav` | 下载错误片段 WAV |
| `GET /api/jobs/{job_id}` | 作业摘要 |
| `GET /api/assignments` | 固定作业列表 |
| `GET /api/assignments/{id}` | 单个作业信息 |
| `GET /api/assignments/{id}/annotation` | 人工标注 |
| `GET /api/samples/{name}` | 下载固定样本 |

### 阈值

`thresholds` 支持以下键，未给出的键使用默认值：

```json
{
  "substitution_spectral_distance": 0.045,
  "substitution_margin": 0.008,
  "substitution_f0_semitones": 4.5,
  "insertion_min_confidence": 0.42,
  "insertion_min_duration_ms": 50.0,
  "omission_min_confidence": 0.50
}
```

对齐使用固定的 `AlignmentConfig`，诊断阈值不进入对齐 DP。因此只改阈值时，`alignment.phonemes` 和 `alignment.insertions` 的帧/采样点边界保持不变。

## 业务错误码

错误响应统一为：

```json
{
  "error": {
    "code": "invalid_audio",
    "error_code": "invalid_audio",
    "message": "...",
    "details": {}
  }
}
```

| HTTP | code | 场景 |
|---|---|---|
| 422 | `invalid_audio` | 非 WAV、损坏、空音频、非单声道、非整数 PCM |
| 422 | `missing_dictionary_entry` | 目标文本存在词典缺失词条；`details` 含 `word` 与 `position` |
| 415 | `unsupported_sample_rate` | 采样率不是 8000/16000 Hz |
| 422 | `invalid_thresholds` | 阈值 JSON 非法或越界 |
| 404 | `job_not_found` / `assignment_not_found` | 查询不存在对象 |
| 409 | `service_error` | 复用已存在作业号但输入/阈值不同 |

## 处理流程

### 1. 帧分析与 VAD

- 固定帧长 25 ms、帧移 10 ms；16 kHz 时分别为 400、160 采样点。
- 每帧计算短时能量、24 带梅尔对数能量、谱平坦度和自相关基频。
- 背景噪声用 500 ms 滑动窗的 20 分位估计，并与全局 15 分位上限结合。
- 语音门限 `max(6 dB, 6 dB + 1.8 × 安静帧标准差)`，再做 50 ms 间隔桥接和最短段过滤。
- 输出 `input_classification`：
  - `silence`：无有效语音且能量极低；
  - `noise_only`：持续能量但动态范围小、无可分辨语音起伏；
  - `single_syllable`：仅一个短语音段；
  - `speech`：正常多段朗读。
- `speech_segments[*]` 同时给出帧范围、起始/结束采样点、毫秒边界、时长和平均能量。

纯静音/纯噪声不会伪造语音段，但报告保留 `input_classification`、VAD 指标和目标账本，因此结果不是无法区分的空响应。

### 2. 词典展开

- 使用最长匹配切词，标点产生词边界/句边界。
- 每个词条可含多个发音变体。
- 缺词立即抛出 `missing_dictionary_entry`，包含缺失词条、字符位置和句号，不静默跳过。
- 对每个候选变体组合执行完整对齐，以总对齐代价最小者为选定路径；候选组合上限 64，报告标明是否截断。

### 3. 强制对齐

对齐器是确定性的序列动态规划，状态转移显式区分：

- `match`：目标音素对应一段连续帧；
- `delete`：目标音素获得 0 帧，即遗漏候选；
- `insert`：目标序列之外的额外语音段，即插入候选。

时长代价允许拉长和缩短，但受期望时长与最大帧数约束；插入段按每帧代价和到最近音素原型的声学距离约束。对齐结束后，连续插入段再按稳定最近音素轨迹切成单音素插入，例如固定样本中的 `l`、`e5`。

输出契约：

- 每个目标音素有 `start_frame`/`end_frame` 与 `start_sample`/`end_sample`；
- 目标边界沿 10 ms 帧移非递减、互不重叠并落在 VAD 语音范围内；
- `alignment.boundaries_monotonic` 和 `boundary_validation` 给出自动校验结果；
- 每个音素有 `alignment_confidence`，遗漏为删除候选置信度。

### 4. 特征与偏误

以词典参考向量为基准计算：

- 24 带归一化对数梅尔谱包络的余弦距离；
- 实际/期望时长比；
- 自相关基频中位数、音节内斜率、与参考音高走势的 RMS 偏差；
- 低/中/高梅尔频带相对参考的能量方向；
- 最近的其他音素候选与距离。

特征始终从当前对齐帧集合和采样点边界提取，因此边界变化会改变特征与评分。

判定规则：

- 替换：谱距离超过阈值且其他音素更近，或基频走势超过阈值并有候选；
- 遗漏：对齐结果为删除候选且置信度超过阈值；
- 插入：额外语音段时长/置信度超过阈值，并按稳定轨迹逐音素列出。

每条错误均包含位置、涉及目标音素、实际候选、置信度、规则和原始测量值。

### 5. 聚合与建议

- 音素分：55% 谱相似度 + 20% 基频相似度 + 15% 时长相似度 + 10% 对齐置信度；
- 单词分：按词典期望时长加权的目标音素分，替换分上限低于 55；遗漏在完整目标音素分母中计 0；每个接受的插入额外扣 8 分，最多扣 30；
- 句子分：按目标音素数加权平均单词分；
- 整体分：按目标音素数加权平均句子分。

报告显式给出每级参与音素数、匹配数、替换/遗漏/插入数、基础分和扣分来源。

替换/遗漏建议会引用实测偏差方向（低频/中频/高频、基频高低、时长长短）和词典目标发音要点。同一 `(错误类型, 目标音素, 实际音素)` 在多个词中重复出现时合并为一条建议，并记录出现次数和位置。

## 报告与复核

每个作业目录包含：

```text
data/jobs/{job_id}/
  input.wav
  metadata.json
  report.json
  phoneme_ledger.json
  error_index.json
  error_snippets/{error_id}.wav
```

关键字段：

- `audio_analysis.vad`：VAD 分类、噪声底、门限、有效段采样点；
- `alignment.phonemes`：目标音素边界与置信度；
- `alignment.insertions`：额外语音段轨迹；
- `phoneme_ledger`：目标音素与插入音素的逐项账本；
- `errors`：三类错误索引及证据；
- `words`、`sentences`、`overall`：三级聚合与扣分来源；
- `improvement_advice`、`high_frequency_issues`：合并后的可执行建议；
- `diagnosis_fingerprint`：不含作业号/时间的确定性结果指纹；
- `integrity.report_sha256`：报告完整内容哈希（哈希范围不含 `integrity` 自身）。

报告首次写入后不再重算。`GET /api/jobs/{job_id}/report` 直接读取持久化 JSON，故与首次响应完全一致。相同输入、目标、词典和阈值在不同作业号下具有相同的 `diagnosis_fingerprint`。

## 验收结果

固定样本的当前自动结果：

| 样本 | VAD | 诊断 |
|---|---|---|
| `learner_clean.wav` | `speech` | 0 替换 / 0 遗漏 / 0 插入 |
| `learner_errors.wav` | `speech` | 1 替换、2 遗漏、2 插入 |
| `learner_sentence_omission.wav` | `speech` | 12 个目标音素遗漏 |
| `single_syllable.wav` | `single_syllable` | 正常完成“好”的两音素对齐 |
| `silence.wav` | `silence` | 不伪造语音段，整体分 `null` |
| `stationary_noise.wav` | `noise_only` | 不伪造语音段，整体分 `null` |

`learner_errors.wav` 的错确定位：

```text
omission    sh, i4       词“是”
substitution uo2 -> a    词“国”
insertion   l, e5        词“天”之后
```

## 测试

```bash
python3 -m pip install -r requirements-dev.txt
pytest -q
```

测试覆盖：

- 静音/平稳噪声/单音节 VAD 区分；
- 人工标注中的三类偏误；
- 采样点单调、不重叠、不越界；
- 整句漏读的 12 个遗漏；
- 阈值变化不移动边界；
- 边界变化导致特征变化；
- 缺词错误携带词条与位置；
- API 提交、账本/错误索引、报告原样复取、幂等；
- 三类业务错误码。

