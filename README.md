# 探方讲解录音离线整理流水线（excav-record）

面向考古探方讲解录音的**全离线**处理组件：固定种子合成两类极端样本（长停顿主导、应答密集）并内嵌真值；基于 NumPy 完成分帧、短时能量、过零率、滑动分位数噪声底与自适应双门限语音分段；内置确定性的本地音节编码本转写；按时间间隔 + 字符级相似度合并相邻段并去重；回填并校正逐句毫秒时间戳；产出完整转写、合并日志、低置信复核清单，并持久化到 SQLite；另附**独立参考实现**按真值复算重复关系与时间戳边界、输出偏差分布与验收结论。

全程不访问网络、不调用外部 ASR/服务；除 NumPy 外仅使用 Python 标准库（`sqlite3`、`wave`、`json`、`csv`、`argparse`、`unittest`、`difflib` 等）。

## 快速开始

```bash
# 1) 准备环境（已在仓库内创建 .venv 并安装 numpy 2.5.5；也可直接用带 numpy 的 python3）
bash scripts/setup_env.sh

# 2) 一键完成：生成样本 -> 处理 -> 独立参考核对 + 重跑确定性检查 -> 打印验收摘要
.venv/bin/python run_pipeline.py all

# 3) 运行测试（16 个用例，约 6 秒）
.venv/bin/python -m unittest discover -s tests -v

# 或一条命令完成验收 + 测试
bash scripts/run_acceptance.sh
```

若系统 `python3` 已安装 NumPy，也可直接 `python3 run_pipeline.py all`。依赖见 `requirements.txt`（`numpy>=2.0`）。

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `python run_pipeline.py generate` | 用固定种子重新生成两个批次的 `recording.wav` 与 `truth.json` |
| `python run_pipeline.py process` | 对 `data/` 下全部批次运行分段/转写/合并/时间戳/复核并写 SQLite |
| `python run_pipeline.py verify` | 运行独立参考实现比对，写各批次 `verification_report.json` 与汇总 |
| `python run_pipeline.py all` | generate + process + verify（含两次纯函数重跑一致性检查） |
| `python run_pipeline.py db snapshots` | 查看所有版本化快照 |
| `python run_pipeline.py db versions` | 按批次统计不同 `pipeline_version` 快照数（版本变化识别） |
| `python run_pipeline.py db merge --batch-id long_pause_dominated [--seg-id 14] [--sentence-id S0001] [--kind dedup]` | 回看合并/去重/裁剪日志的相似度、间隔与归属段号 |
| `python run_pipeline.py db review --batch-id response_dense [--seg-id 17]` | 查看复核清单 |
| `python run_pipeline.py db segments --batch-id ... [--seg-id ...]` | 查看逐段声学特征与置信度 |

全局参数 `--data-dir`（默认 `data`）、`--db`（默认 `data/db/excavation_records.db`）。

## 样本与产物

```
data/
  long_pause_dominated_seed2026120801/      # 批次 A：长停顿主导（21 段，66~68 s）
    recording.wav                           # 16 kHz 单声道 16-bit PCM（固定种子合成）
    truth.json                              # 内嵌段起止采样点、逐句发音区间、重复句对应真值
    pipeline_result.json                    # 全量结构化结果（特征/段/句/事件/复核）
    transcript.json                         # 带毫秒时间戳的段落-句子转写
    transcript_timed.txt                   # 人类可读：[HH:MM:SS.mmm --> ...] 完整转写
    merge_log.json                          # 相邻对评估、合并、去重、裁剪事件
    review_list.json / review_list.csv      # 低置信/噪声歧义复核清单
    verification_report.json                # 独立参考比对 + 偏差分布 + 验收检查
  response_dense_seed2026120802/           # 批次 B：应答密集（27 段，约 55 s）
    ...（同上）
  verification_summary.json                # 两批次汇总与确定性哈希
  db/excavation_records.db                  # SQLite：snapshots/segments/sentences/merge_log/review_items
```

两个批次的脚本内容（地层描述、器物编号、多人应答、重复口头交代）定义在 `excav_record/content.py`；合成器在 `excav_record/synthesize.py`，所有随机数均由批次种子派生，重生成字节级一致。

## 处理流程与对应要求

1. **分帧与自适应双门限分段**（`dsp.py`、`segment.py`、`config.py:VADConfig`）
   - 固定帧长 400 采样（25 ms）、帧移 160（10 ms）；逐帧计算短时能量（平方和）与过零率，并用 NumPy FFT 计算谱平坦度。
   - 背景噪声底 = 最近 400 帧（约 4 s）滑动历史的 0.10 分位数（dB）； onset 高门限 `floor+7 dB`、释放低门限 `floor+2.5 dB` 构成迟滞双门限。
   - 短于 4 帧的高 ZCR 点击运行被丢弃；相邻活跃运行之间不超过 8 个非活跃帧（约 80 ms 帧间隔）的停顿被桥接为同一段（段内短停顿不断开）；更长停顿保持分离（长停顿必然成两段）。
   - 粗帧区间再用 40 采样（2.5 ms）块 RMS 包络相对噪声底做样点级边界精修；最终段序列按时间排序并强制单调、不重叠。
2. **本地逐段转写与置信度**（`codebook.py`、`transcribe.py`）
   - 每个字符对应一个由其 UTF-8 哈希确定性派生的 48 带稀疏谱编码；合成端以“幅度 √code 的频带标记音 + 较弱谐波声源 + 辅音起始噪声”渲染音节，记录员侧用块 RMS 找音节簇（一字一音节，故字符数与时长成正比且不跨段），对每个音节取中段 FFT 频带能量并与编码本做余弦匹配。
   - 句间停顿按段内间隙自适应阈值区分逗号/句号；输出逐段文本、候选原文、亚军候选、解码裕度、F0 与说话人猜测。
   - 置信度 `conf = 0.5·SNR分量 + 0.5·平坦度分量`，SNR 由段内块 RMS 的上四分位语音块与 10% 分位背景块估计，平坦度来自 FFT；低于 `conf_low_threshold=0.62` 的段标记 `needs_review` 并保留 `candidate_text`。
3. **相邻合并与跨段去重**（`merge.py`、`textkit.py`）
   - 对每个相邻段对计算采样间隔 `gap` 与归一化字符级 `SequenceMatcher` 相似度；仅当 `gap ≤ 600 ms` 且 `sim ≥ 0.55` 时合并，并把全部评估（含被拒原因）写入日志。
   - 合并后按时间顺序做句子级去重：长度 ≥ 6 字符且与已保留句相似度 ≥ 0.80 的重复口头交代删除，保留首次出现，记录 `kept_seg_id` / `deleted_seg_id` / 相似度；短应答（如“收到”）不参与指令去重。段落顺序严格等于语音段时间顺序。
4. **逐句时间戳回填与裁剪**（`timestamps.py`）
   - 每句原始区间来自音节簇样点时间；按其来源检测段 `[start_sample, end_sample]` 裁剪，记录 `clip_start/end_samples`、`clip_samples` 与毫秒量；再做毫秒级单调/不重叠扫掠校正，输出 `start_ms/end_ms` 与 `HH:MM:SS.mmm` 时钟。
5. **复核清单**（`review.py`）
   - 两类触发：`low_confidence_segment`（置信度低于阈值）与 `noise_ambiguity_sentence`（低置信/高平坦度/低 SNR/解码裕度小）；逐项给出段号、句子号、样点与毫秒区间、触发指标、候选与亚军文本、针对性核对要点（地层编号、探方号、器物编号、坐标数字等）。
6. **固定种子样本与真值**（`content.py`、`synthesize.py`）
   - 批次 A `long_pause_dominated`（seed `2026120801`）：21 段，大量 1.2–2.8 s 长停顿、6 处多人应答、1 对相邻逐字重复指令（段 13→14）与 1 对跨段重复指令（段 6→20），含 1 个强背景噪声段（段 18）。
   - 批次 B `response_dense`（seed `2026120802`）：27 段，轮次间隔多为 150–420 ms、甲乙交替短应答，1 对相邻重复（段 12→13）与 1 对跨段重复（段 24→26），含 1 个噪声段（段 17）。
   - `truth.json` 含每段起止采样点/毫秒、说话人、句级发音区间，以及 `repeat_pairs`（真值对应关系与关系类型）。
7. **SQLite 持久化与版本快照**（`storage.py`）
   - 表：`snapshots`、`segments`、`sentences`、`merge_log`（`adjacent_pair/merge/dedup/timestamp_clip`）、`review_items`。
   - `snapshot_id = snap_<batch>_<pipeline_version>_<config_hash>_<audio_sha12>`；同批次同版本同配置重跑为幂等替换；版本标识或配置变化产生新快照，`db versions` 可识别同一批次的版本变化。子表以 `snapshot_id` 为主键的一部分，支持按段号/句子号回看全部依据。
8. **独立参考实现与偏差分布**（`reference.py`、`verify.py`）
   - `reference.py` 不导入合并/时间戳流程，只用 `truth.json` 与自带 LCS 字符比、镜像阈值复算相邻合并对、去重归属与段内按字符权重的比例时间边界。
   - 逐段比对检测边界误差、转写文本、合并/去重关系、最终保留句序列、时间戳越界与单调性，输出 min/p25/median/p75/p95/max/mean 与分箱直方图；硬检查全部通过才置 `overall_pass=true`。

## 当前验收结果（固定种子，可重跑复现）

| 批次 | 段数（检测/真值） | 逐段文本精确 | 重复对恢复 | 边界最大误差（起/止, ms） | 时间戳越界（检测段/真值段） | 重跑一致 |
| --- | --- | --- | --- | --- | --- | --- |
| long_pause_dominated | 21/21 | 21/21 | 2/2 | 0.0 / 2.5 | 0 / 0 | 是 |
| response_dense | 27/27 | 27/27 | 2/2 | 2.5 / 7.5 | 0 / 0 | 是 |

句子时间戳相对参考比例边界的中位误差约 0–5 ms、最大 20 ms；相对合成发音区间同样在数十毫秒内。两次纯函数重跑的规范化结果 SHA-256 一致（见 `data/verification_summary.json`）。16 个单元测试全部通过。

## 目录结构

```
run_pipeline.py            # CLI 入口
requirements.txt           # numpy>=2.0（其余为标准库）
scripts/setup_env.sh      # 虚拟环境 + NumPy 安装（uv 优先）
scripts/run_acceptance.sh # all + unittest
excav_record/
  config.py                # 全部阈值/种子/版本常量与 config_hash
  content.py               # 固定讲解脚本、说话人、重复真值
  synthesize.py            # 确定性音频 + truth.json 生成
  audioio.py               # stdlib wave 读写 WAV 与 sha256
  dsp.py                   # 分帧/能量/ZCR/平坦度/分位数底噪/包络/SNR/F0
  segment.py               # 自适应双门限 VAD + 桥接 + 边界精修
  codebook.py              # 确定性去相关字符谱编码本
  transcribe.py            # 音节检测、编码匹配、置信度、候选/亚军
  textkit.py               # 归一化、字符相似度、时钟格式
  merge.py                 # 相邻合并 + 句子去重 + 审计事件
  timestamps.py             # 时间戳回填、裁剪、单调校正、txt 渲染
  review.py                # 复核清单
  storage.py               # SQLite schema/upsert/查询/版本报告
  reference.py             # 独立真值参考实现 + 偏差分布
  verify.py                # 核对编排 + 确定性检查 + 汇总
  pipeline.py              # process_audio/run_batch/产物写出
tests/test_pipeline.py     # 16 个 unittest
docs/TASK_SPEC.md          # 原始任务说明存档
```

## 说明与边界

- 本项目的“语音”是按固定种子合成的类语音信号（谐波声源 + 字符谱编码 + 噪声/环境床），转写器是针对该离线基准的确定性本地声学解码器；它真实地对波形做分帧、FFT、能量/ZCR 与模板匹配，但不替代真实 ASR。接入真实录音时，可将 `transcribe.py` 中的解码器替换为任意本地 ASR，而分段、合并、时间戳、SQLite 与参考核对流程保持不变。
- 所有阈值集中在 `excav_record/config.py`，调整后 `config_hash` 变化会自动产生新的 SQLite 快照，便于区分不同整理参数/批次的结果。
- 生成的 `data/` 产物与数据库可随时删除后用 `python run_pipeline.py all` 完整重建；`.venv/` 与 `__pycache__/` 已在 `.gitignore`。
