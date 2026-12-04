# 乐谱演奏离线对齐工具

本仓库把固定种子的合成演奏、包络起音检测、可变速度节拍追踪、小节映射、音符对齐、真值评估与快照回看串成一条可复核的离线流程。只依赖 Python 3 与 NumPy，不访问网络或外部服务。

## 快速开始

```bash
python3 -m venv .venv
.venv/bin/pip install numpy

# 完整演示：生成 PCM/真值、分析、导出、评估、写快照
.venv/bin/python -m archive_aligner demo

# 重跑一致性、参数隔离与验收检查
.venv/bin/python -m archive_aligner verify

# 测试
.venv/bin/pytest -q
```

也可以用 `./run_aligner.py` 或 `./main.py` 替代 `python -m archive_aligner`。固定种子配置位于 `configs/demo_score.json`。

## 命令

```bash
# 确定性生成（同一配置重复运行逐字节一致）
python -m archive_aligner generate \
  --config configs/demo_score.json \
  --out artifacts/demo/generated

# 分析一份录音并写内容寻址快照
python -m archive_aligner analyze \
  --score artifacts/demo/generated/score.json \
  --audio artifacts/demo/generated/performance.wav \
  --config configs/demo_score.json \
  --out artifacts/demo/analysis \
  --snapshot-dir artifacts/demo/snapshots \
  --label demo-synthetic-performance

# 用内嵌真值评估
python -m archive_aligner evaluate \
  --truth artifacts/demo/generated/truth.json \
  --analysis artifacts/demo/analysis/analysis.json \
  --out artifacts/demo/evaluation

# 快照回看与并列比对
python -m archive_aligner snapshots list --dir artifacts/demo/snapshots
python -m archive_aligner snapshots show --dir artifacts/demo/snapshots --id <snapshot-id>
python -m archive_aligner snapshots compare \
  --dir artifacts/demo/snapshots \
  --ids <snapshot-id-a>,<snapshot-id-b>
```

所有命令成功时返回 0，异常时返回 1 并向 stderr 输出 `ERROR: ...`。

## 实现要点

- **确定性合成**：输入音高、时值、小节线、声部、速度曲线与装饰音规则；使用固定种子、确定性相位与 PCM 量化。输出单声道混音、可选分轨、逐事件真值、速度先验和小节边界。
- **起音检测**：1024 点 Hann 窗 STFT、128 采样 hop、六个频带的正半波谱通量、MAD 自适应阈值、局部极大峰、最小峰距与预回波/窄带持续音伪峰抑制。事件保留起止采样、峰值、频带证据与音高候选。
- **节拍追踪**：乐谱速度曲线只作先验，先用候选起音做相位搜索，再在局部候选帧上运行动态规划；转移代价允许逐拍周期漂移，并降低非拍位起音与装饰起音的权重。弱支持、较大网格偏移或突变周期会标记低置信拍。
- **小节映射**：按乐谱 `start_beat/end_beat/beats` 将实测拍分配到小节。弱起、低置信、长音、漏拍或网格外拍位写入不确定标记。
- **音符对齐**：时间邻近、音高候选、声部音色证据和起音强度联合打分；一个乐谱音符可拥有多个前置装饰起音。保留候选集、歧义标记、未匹配事件及稳定原因分类。
- **评估与导出**：逐事件匹配真值，逐段统计漏检、误检、起音误差与边界偏差，并把误差来源归入 `onset_envelope`、`beat_period_estimation` 或 `note_matching`。`export/review.json` 与 `analysis.json` 共用同一内存结果，CSV 从同一事件/拍/小节数据导出。
- **快照**：标识由音频 SHA-256、乐谱 SHA-256、有效分析参数 SHA-256、分析器版本与快照 schema 共同决定。同一输入返回同一标识；音频或参数变化会生成新快照，绝不复用旧网格。

## 输出结构

```text
artifacts/demo/
  generated/
    performance.wav
    stems/{piano,flute,cello,violin}.wav
    score.json
    truth.json
    generation_manifest.json
  analysis/
    analysis.json
    export/{events.csv,beats.csv,measures.csv,review.json}
  evaluation/
    evaluation.json
    evaluation.md
  snapshots/
    <snapshot-id>.json
  demo_summary.json

artifacts/verification/
  generate_a/ generate_b/
  analysis_a/ analysis_b/ analysis_changed_params/
  evaluation/
  snapshots/
  verification.json
```

`analysis.json` 保存完整包络、事件、节拍、小节、对齐和参数。`review.json` 保存研究员回看所需的事件时间线、逐拍网格与小节对照；若真值或证据缺失，评估不会编造结论，而是保留未匹配/未评估状态。

## 验收样例

最终 `artifacts/verification/verification.json` 会核对：

- 两次固定种子生成的 WAV、乐谱、真值与清单逐字节一致；
- 两次分析的 `analysis.json` 逐字节一致且快照标识相同；
- 修改分析参数后生成不同快照标识，旧快照仍保留；
- 内嵌真值事件全部匹配、关系错误为 0，起音与边界误差在 60/80 ms 容差内；
- 分段统计覆盖速度渐变、装饰音密集、多声部重叠与快速连奏四类段落。

