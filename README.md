# 再生资源分拣中心告警语音合成与核验

纯 Python + NumPy 的本地确定性 TTS 流水线：把分拣告警文本转换为可听 PCM(WAV)，
并完成音素对齐、音色相似度与可懂度核验，固定随机种子下重跑逐采样一致。

## 环境准备

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install numpy pytest
```

## 目录结构

- `config/tts_config.json`：固定随机种子、采样率(16kHz)、帧长/帧移、级别韵律与评分权重
- `data/pronunciation_dictionary.json`：发音词典（多音字上下文规则、单位读法、字母名）
- `data/alerts.json`：分拣告警文本样本（白/中/夜班，LOW/NORMAL/HIGH/CRITICAL）
- `data/canonical_pronunciation.json`：人工构造的标准发音表
- `data/voices/{day,swing,night}.wav`：每班次参考音色片段（确定性生成）
- `src/recycling_tts/`：流水线源码，详见 `docs/ARCHITECTURE.md`
- `tests/`：22 项单元/边界测试

## 运行

```bash
# 1. 生成三个班次的确定性参考音色片段（已随仓库提供，可重复生成）
python3 scripts/generate_reference_voices.py

# 2. 合成 + 核验（默认增量，固定种子）
PYTHONPATH=src python3 -m recycling_tts.cli --root .

# 3. 强制重算
PYTHONPATH=src python3 -m recycling_tts.cli --root . --force

# 4. 测试
python3 -m pytest tests/ -q
```

## 产物

- `artifacts/tts_output/wav/*.wav`：16kHz/16bit/单声道 PCM
- `artifacts/tts_output/snapshots/*.json`：逐条参数快照（规范化、韵律、音素调度、
  对齐、音色向量摘要、逐段 f0/HNR、降级触发条件）
- `artifacts/tts_output/manifest.json`：指纹与 WAV 哈希，驱动增量复用
- `artifacts/tts_output/verification_report.json`：音素正确率、时长偏差、
  独立参考合成器 F0/边界对照、逐班次一致性与差异定位

## 业务能力对照

1. 正则化覆盖物料编号、吨/千克/百分比、温度、班次时段与多音字消歧，非法字符 E1003 跳过
2. 韵律按标点与级别关键词产出停顿/重音/语速，音素帧预算最大余数法精确闭合（误差 ≤ 1 帧）
3. 声码器以参考 f0/HNR/倒谱约束逐帧生成谐波+噪声 PCM，固定种子逐采样一致
4. 强制对齐回填起止帧、置信度、偏差，低置信 E3002 标人工复核并保留原始音素序号
5. 相似度按 f0(0.40)/倒谱(0.35)/HNR(0.25) 加权，低于 0.60 触发 E3001 回退建议
6. WAV + 快照 + 指纹清单，新增告警只重算新条目，其余逐字节不变
7. 标准发音表计算音素正确率/时长偏差，独立参考合成器输出 F0 轨迹与边界对照
8. 空文本、纯数字单位、参考过短、采样率不一致均返回结构化错误码，不产生半截波形
