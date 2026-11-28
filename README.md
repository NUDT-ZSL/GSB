# 有声书逐章混音与出版母带诊断

这是一个完全本地、固定种子确定性的有声书母带工程。它生成逐章单声道对白、音素/停顿标注、多轨音乐与环境音效，完成门控、短时频谱掩蔽估计、约束增益分配、频带避让、增益平滑、逐章达标统计，以及局部重混与全量重混的逐采样核验。Flask 页面只读取本地工程文件，不依赖外部资源。

## 快速开始

```bash
python -m pip install -r requirements.txt
python -m audiobook_mastering demo --project projects/fixed_seed --seed 20261129 --force
python -m audiobook_mastering serve --project projects/fixed_seed --port 5000
```

打开 `http://127.0.0.1:5000`。仓库已包含 `projects/fixed_seed` 的固定种子示例与比对结果；也可以直接运行 `python run.py`。

常用命令：

```bash
# 只生成工程
python -m audiobook_mastering generate --project projects/fixed_seed --seed 20261129 --force

# 计算门控、掩蔽、增益、母带与逐章报告
python -m audiobook_mastering analyze --project projects/fixed_seed

# 调整某章停顿标记后，只重混依赖章节并与全量结果逐采样比较
python -m audiobook_mastering verify-remix \
  --project projects/fixed_seed --chapter ch05 --pause p03 --delta 0.08

# 一次性运行全部验收检查
python -m audiobook_mastering validate --project projects/fixed_seed

# 单元测试
python -m unittest discover -s tests -v
```

## 工程文件

```text
projects/fixed_seed/
  manifest.json                 # 种子、章节、音素/停顿、时间线、素材分量元数据
  arrays/                       # 对白与音乐/环境多轨 float64 单声道 PCM
  results/
    analysis.json               # 逐章统计、增益、掩蔽、接缝、达标清单
    master.npy / master.wav     # 全量母带
    gates/*.npz                 # 逐帧浊音/清音/静音/暂停/活动门控
    masking/*.npz               # 对白频带、伴奏频带、掩蔽量、掩蔽帧
    gain_curves/*.npz           # 平滑前/后逐采样增益曲线与逐段增益
    chapter_renders/*.npy       # 逐章对白、伴奏、混合 stem
    remix_local_master.npy      # 局部重混母带
    remix_verification.json     # 局部/全量逐采样结论与保留章节
```

`manifest.json` 中的 `music_tracks` / `ambience_tracks` 保存每条轨的解析正弦分量（频率、幅度、相位、起止和淡入淡出）。保存的轨道 PCM 与分量合成严格一致，可用于独立复核掩蔽量。

## 处理链路

1. **确定性生成**：所有章节使用 `SeedSequence([seed, chapter_index, stream])` 派生随机流。基础音素时长以整数采样表示，重复生成时逐采样一致；停顿变化只重建该章时间安排。
2. **门控**：帧中心对应音素标注，输出 `voiced`、`unvoiced`、`silence`、`speech_active` 与硬 `pause` 门。停顿时段显式清零，不经过可吞并短停顿的包络平滑。
3. **掩蔽**：对白与伴奏做 1024 点 Hann STFT、256 点 hop；在 `300–3400 Hz` 内计算伴奏功率超出对白功率的 dB 量。超过阈值且对白活动的帧标记为被掩蔽；掩蔽帧比例自动选择 `light` 或 `dense` 分支。
4. **解析核验**：从素材分量重新合成伴奏，比较存储 PCM、解析伴奏频谱、掩蔽量与掩蔽帧。固定工程的最大波形误差为 `0`，掩蔽量误差为 `0 dB`。
5. **约束增益**：对白按活动语音 RMS 解到逐章目标；伴奏逐段满足上限，并叠加对白/伴奏 SNR 约束。轻配乐使用受限固定压低，密集配乐使用侧链式逐段压低和 `300–3400 Hz` 频带避让。
6. **平滑与接缝**：逐段增益先升采样为逐采样曲线，再按变化量决定余弦淡入淡出长度；最后施加 `80 dB/s` 的斜率硬限制。平滑前后差异和接缝报告写入 JSON/NPZ。
7. **局部重混**：比较新旧时间线，编辑章及所有位置变化的后续章进入依赖闭包。其余章节直接复制旧母带对应采样；局部结果再与全量重混做长度、逐样本差异和 SHA-256 比对。
8. **诊断服务**：`/`、`/diagnostics` 和 `/api/*` 路由读取上述本地 JSON/NPZ 衍生结果，按章并排显示电平、掩蔽时段、接缝和局部/全量结论。

## 指标与约束

- 对白响度：`active_speech_rms_dbfs`，只统计浊音/清音采样，目标容差 `0.35 dB`。
- 伴奏电平：处理后伴奏整章 RMS dBFS，必须不超过逐章 `accompaniment_max_dbfs`（容差 `0.05 dB`）。
- 掩蔽量：`speech_band_power_excess_db`，即对白活动帧的对白频带伴奏功率减对白功率，下限为零 dB。
- 清晰度：对白频带 `dialogue_db - accompaniment_db` 的活动帧均值；报告避让前后与提升量。
- 增益斜率：平滑后逐采样增益曲线最大变化不超过 `80 dB/s`。

固定种子的 `validate` 会检查门控停顿保护、解析掩蔽核验、逐章响度/伴奏上限、增益约束、接缝斜率、局部/全量逐采样一致和未受影响章节原样保留。
