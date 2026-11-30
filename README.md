# 司法取证声纹验证工具

本项目是一个可离线运行的声纹比对服务，面向跨信道送检录音的辅助鉴定。它先做有效语音筛选与信道归一，再提取固定维度说话人嵌入，按信道做分数中心化，用目标误接受率配置校准阈值，最后按有效语音时长融合多片段证据并输出可追溯的 JSON/文本报告。

样本音频只从本地 WAV 文件或 JSON 数值数组读取，不访问外部网络，不依赖真实录音或云端模型。

## 环境准备

在 WSL Ubuntu / Linux 上使用 Python 3.10 或以上：

```bash
cd /path/to/project
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

SQLite 使用 Python 标准库，无需安装数据库服务。默认数据库为 `data/voice_forensics.sqlite3`，可用环境变量 `VOICE_FORENSICS_DB` 或启动参数 `--db` 覆盖。

启动服务：

```bash
python -m voice_forensics --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000/docs` 查看交互式接口文档。运行测试：

```bash
python -m pytest -q
```

测试包含人工合成的同人跨信道、异人同信道、目标 FAR=1% 验收，以及独立谱特征实现的基线一致性比较。

## 接口

所有错误统一返回：

```json
{
  "error": {
    "code": "INVALID_TARGET_FAR",
    "message": "target_far 必须是 (0, 1) 之间的有限数值",
    "details": {"target_far": 1.5}
  }
}
```

### 1. 提交注册样本

`POST /api/v1/registrations`

```json
{
  "speaker_id": "speaker-A",
  "segments": [
    {
      "segment_id": "reg-landline-001",
      "channel": "landline",
      "channels": 1,
      "sample_rate": 8000,
      "start_time": 0.0,
      "end_time": 4.0,
      "wav_path": "/data/reg-landline-001.wav"
    },
    {
      "segment_id": "reg-mobile-001",
      "channel": "mobile",
      "channels": 1,
      "sample_rate": 8000,
      "start_time": 0.0,
      "end_time": 4.0,
      "wav_path": "/data/reg-mobile-001.wav"
    }
  ]
}
```

音频输入支持以下形式之一：

- `wav_path` / `path`：本地 PCM WAV 路径；
- `wav_base64`：WAV 文件 Base64；
- `samples`：一维或二维 JSON 数值数组；
- `audio`：上述字段组成的嵌套对象，或数值数组/路径字符串。

片段必须携带 `channel`、`channels` 和 `sample_rate`。多声道数据按声道做算术平均后进入单通道声纹流程。输入采样率不一致时会在内部线性重采样到 8 kHz。

响应包含每个片段的 `quality`、有效语音时长、是否使用全局均值回退、是否复用已有嵌入和新建嵌入数量。

### 2. 提交待验证录音

`POST /api/v1/verifications`

```json
{
  "speaker_id": "speaker-A",
  "recording_id": "case-2026-001",
  "target_far": 0.01,
  "calibration": {
    "impostor_scores": [-9.1, -8.9, -8.8, -8.7],
    "target_scores": [-1.2, -0.9, -0.7]
  },
  "segments": [
    {
      "segment_id": "probe-001",
      "channel": "mobile",
      "channels": 1,
      "sample_rate": 8000,
      "start_time": 0.0,
      "end_time": 3.5,
      "wav_path": "/data/probe-001.wav"
    }
  ]
}
```

`target_far` 必须严格位于 `(0, 1)`。`calibration.impostor_scores` 应是在校准集上计算得到的、与待验证分数同一尺度的非目标 z 归一化分数。系统按经验分位数选取阈值，使观测到的非目标接受比例不超过目标 FAR。未提供校准分数时使用带 `warning` 标记的标准正态左尾近似阈值，正式鉴定应改用真实校准集复算。

响应包含 `task_id`、`report_url`、嵌入/分数缓存命中和完整报告。任务以 `speaker_id + recording_id` 唯一标识；同一录音重复提交会复用嵌入和已有片段分数，追加片段会更新结论并形成新版本。后续追加时也可直接在请求中传首次返回的 `task_id`，无需重复稳定的录音标识。

### 3. 查询报告与历史

```bash
curl http://127.0.0.1:8000/api/v1/tasks/<task_id>/report
curl http://127.0.0.1:8000/api/v1/tasks/<task_id>/history
curl http://127.0.0.1:8000/api/v1/tasks/<task_id>/versions/1
```

报告主要字段如下：

- `threshold`、`target_far`、`calibration`：校准方法与估计 FAR；
- `segments`：片段信道、质量、有效语音时长、原始余弦相似度、z 归一化分数、片段判决、置信度、权重和回退标记；
- `registration_segments`：注册片段的同类质量信息；
- `overall`：时长加权整体分数、整体接受/拒绝结论和置信度；
- `key_evidence`：按“与整体结论一致程度 × 时长”排序的关键证据片段；
- `manual_review_items`：与整体结论不一致、需要人工复核的片段；
- `decision_history`：相同任务的历史裁决版本摘要；
- `text_summary`：可直接阅读的中文摘要；
- `score_cache`：本次复用/重算的片段分数数量。

## 算法口径

1. **VAD**：25 ms 帧、10 ms 帧移，使用短时能量与过零率联合筛选，并做 3 帧邻域平滑。有效语音少于 2.0 秒时标记 `quality=insufficient`，不计算嵌入。
2. **信道归一**：按 `channel` 分组，对片段级倒谱均值做组内减均值。分组只有一个片段时改用所有相关片段的全局倒谱均值，并记录 `used_global_channel_mean`/`channel_normalization_fallback`。
3. **嵌入**：26 通道 Mel 滤波器、13 维 MFCC、段级倒谱均值归一化、一阶差分；按固定特征版本做均值/标准差池化并 L2 归一化。当前 `FeatureConfig.embedding_dim=52`。
4. **持久化**：SQLite `embeddings` 表以 `(segment_id, channel)` 为主键，同时保存特征版本、有效时长、质量、回退标记、音频指纹和原始倒谱均值，供增量归一与审计。
5. **分数归一**：每个待验证片段取同信道注册片段的最佳原始余弦分数，并以同信道注册片段内部固定队列分数的均值/标准差做 z 归一化；队列不足时回退到全局注册队列并显式记录来源。
6. **校准**：在非目标校准分数排序后选取保守经验阈值，确保 `score >= threshold` 的非目标比例不超过目标 FAR；样本量不足以容纳一个误接受时，阈值设在最大非目标分数之上。
7. **融合**：以每个有效片段的 `effective_voice_seconds` 为权重，融合 z 归一化分数并比较阈值得到整体接受/拒绝；片段级置信度由阈值两侧的校准尺度映射。片段判决与整体结论不一致时进入人工复核列表。
8. **版本**：报告内容指纹不变时复用已有裁决；新增片段、注册集合变化、阈值或校准结果变化时写入 `task_decisions` 新版本，历史版本可通过接口逐版复核。

## 错误码

| 错误码 | HTTP | 场景 |
|---|---:|---|
| `MISSING_CHANNEL_METADATA` | 422 | 缺少信道、声道数或采样率 |
| `INVALID_TARGET_FAR` | 422 | 目标 FAR 非 `(0, 1)` 或不合法 |
| `INVALID_CALIBRATION` | 422 | 校准分数不是有限数值数组 |
| `INVALID_AUDIO` | 422 | 音频为空、格式不对、元数据不匹配或起止时间越界 |
| `AUDIO_REQUIRED` | 422 | 片段无持久化嵌入且未提供音频 |
| `INSUFFICIENT_VOICE` | 422 | 注册或待验证侧没有有效语音不少于 2 秒的片段 |
| `NO_REGISTRATION` | 409 | 指定的 `speaker_id` 尚无注册记录 |
| `TASK_NOT_FOUND` | 404 | 任务不存在或尚无有效裁决报告 |
| `VERSION_NOT_FOUND` | 404 | 指定历史版本不存在 |
| `INVALID_REQUEST` | 422 | 请求体字段或格式错误 |
| `STORAGE_ERROR` | 500 | 本地存储或未预期内部错误 |

## 项目结构

```text
voice_forensics/
  audio.py        WAV/数组读取、裁剪、重采样与指纹
  vad.py          短时能量与过零率 VAD
  features.py     MFCC、CMN、差分、池化与信道归一
  scoring.py      余弦分数、固定队列 z 归一化、FAR 校准与融合
  db.py           SQLite 嵌入、任务、缓存与版本历史
  service.py      注册/验证编排、增量复用与报告生成
  api.py          FastAPI 服务与统一错误协议
tests/            人工样本验收与接口测试
```

该工具是本地辅助鉴定工具，输出应结合送检材料、信道元数据、录音完整性和鉴定人复核意见使用，不替代法定鉴定程序。

### 已知边界

- 只有单个注册片段时无法形成同信道队列方差，分数归一化会明确标记 `single_registration_uncentered`，并使用原始余弦冻结阈值；此类任务应提供显式校准分数并补充注册材料。
- 未提供校准集时，阈值是工具内标准正态左尾近似，只适合作为筛查初判，不能用于宣称满足某个 FAR。
- 多声道输入会先下混为单声道，不进行说话人分离；含多人交谈的片段仍应由鉴定人先做切分。
