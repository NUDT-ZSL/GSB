# 听觉掩蔽与感知编码分析实验室

本仓库把同一声音样本上的整数可逆频谱分析、绝对/同时/时间掩蔽、比特分配、量化噪声核验、独立参考实现和版本快照串成一条可复核的本地计算链。

实现只依赖 Python 3 与 NumPy，不联网、不读取外部数据。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 生成确定性样本（样本缺失时 run 也会自动生成）
python3 -m auditory_lab generate

# 遍历全部候选配置，写入掩蔽曲线、比特表、对比表、报告和快照
python3 -m auditory_lab run --out outputs

# 对所有已保存快照按同一版本重跑并逐项核对
python3 -m auditory_lab verify-all --out outputs

# 运行回归测试
python3 -m unittest discover -s tests -v
```

等价的脚本入口：

```bash
python3 audlab.py run --out outputs
python3 main.py run --out outputs
```

## 输入

- `experiments/lab_experiment.json`：实验条件、样本标识、事件时刻、掩蔽模型参数和候选配置。
- `data/lab_mix_v1.npz`：确定性 int16 样本，包含 1 kHz 纯音、5 kHz 纯音、宽带噪声和 1.536 s 处的短脉冲。
- 候选配置覆盖 `128/256/512` 帧长、`int_fft_lifting` / `int_wht_sequency` 两种整数变换和 `48/64/96 kbps` 目标码率。

`run` 缺少样本时会依据实验 JSON 的固定随机种子重新生成，然后用样本内容、采样率和事件定义计算 SHA-256 指纹。

## 变换与频谱

- `int_fft_lifting`：radix-2 FFT 结构，复数旋转用三个提升剪切实现；旋转系数为 Q16 定点数，每次剪切按“远离零方向”四舍五入。输出 int64 实/虚系数，逆向逐样点精确重建。
- `int_wht_sequency`：按 sequency 排序的非归一化 Walsh-Hadamard 变换，只有整数加减，逆向同样逐样点精确重建。
- 单边功率归一化为 `|X|²/N²`（FFT 的 DC/Nyquist 使用单权重，其余正频率使用双边权重之和），再除以 int16 满量程 `32768²`，最终以 `full_scale_spl_db=100 dB SPL` 标定。
- `spectrum_manifest.json` 中记录定点小数位数、舍入规则、截断位置、帧序号、起始样点和采样率；系数保存在 `spectrum_coefficients.npz`。

## 掩蔽模型

每个帧、每个临界频带输出以下分量（单位 dB SPL）：

- `absolute_threshold_db_spl`：频率相关的绝对听阈查表插值。
- `simultaneous_mask_db_spl`：同帧临界带能量经过上下行 Bark 扩散函数后的掩蔽贡献。
- `temporal_mask_db_spl`：前后若干帧按衰减系数加权的能量再经扩散函数得到的贡献；前掩蔽 3 帧、后掩蔽 8 帧，配置中的衰减分别为 10 dB/帧和 6 dB/帧。
- `total_threshold_db_spl`：绝对听阈、同时掩蔽、时间掩蔽的线性功率和。

临界带边界采用 Zwicker 风格 Bark 划分；无变换频点的空带会保留并显式标记 `bin_count=0`。

## 比特分配与失真

每帧硬预算为：

```text
floor(target_bitrate_bps * frame_length / sample_rate_hz)
```

分配器按“减少可听量化能量/比特”的边际收益从零开始逐层装载，绝不越过帧预算；低于满足阈值所需的每分量比特深度的频带会标记 `degraded_by_constraint` 和 `forced_step_increase`。随后实际对每个频带做一个标量量化步长下的取整量化，并用真实系数误差计算量化噪声，而不是只使用理论值。

失真表同时给出：

- `over_threshold`：量化噪声是否超过总掩蔽阈值。
- `excess_db`：超阈频带的超出量。
- `audible_distortion_ratio`：全部量化噪声能量中可听部分的比例。
- `perceptual_distortion_score`：按频带阈值能量加权后的正超出 dB 总和。

因此 `over_threshold.csv` 能定位到具体配置、帧、临界带和频带范围。

## 校验与快照

- 纯音帧检查：纯音频带的总掩蔽阈值高于左右相邻频带。低分辨率下名义纯音频带为空时，报告会明确记录回退到最近的“有能量频带”，不会静默通过。
- 宽带噪声帧检查：噪声只存在帧中足量非空频带的阈值高于绝对听阈。
- 脉冲时间掩蔽检查：脉冲后连续帧的时间掩蔽曲线必须是非增方向。
- 独立参考实现 `auditory_lab/reference.py` 使用显式标量循环重算频带能量、扩散、时间掩蔽和阈值。`reference_comparison.csv` 逐帧列出最大/平均绝对误差、超阈标记不一致频带；任何超过 `reference_tolerance_db` 的帧都会单独列出。

快照 `snapshot.json` 记录配置、模型参数、样本指纹、临界带划分、浮点表项的舍入值以及全部阈值/比特分配单元。`version_hash` 同时绑定实现版本、配置字段、模型参数和样本指纹。

```bash
python3 -m auditory_lab verify --snapshot outputs/configs/fft_n128_48k/snapshot.json
```

- 同版本：重跑后阈值、分配、失真摘要和校验项逐项一致，输出 `status=verified_same_version`。
- 快照内的配置或掩蔽模型参数被改动：哈希不匹配，输出 `status=rejected`、`reason=version_mismatch`。
- 当前实验 JSON 的候选、样本事件或掩蔽模型与快照不一致：输出 `status=rejected`、`reason=current_experiment_version_mismatch`。
- 以上拒绝场景退出码均为 2，不归档旧结论。

## 输出目录

```text
outputs/
  index.json
  comparison.csv
  over_threshold.csv
  recommendation.json
  report.md
  snapshot_verification_summary.json        # verify-all 生成
  configs/<config_id>/
    spectrum_coefficients.npz
    spectrum_manifest.json
    spectrum_frames.csv
    critical_bands.json
    masking_thresholds.csv
    bit_allocation.csv
    distortion_bands.csv
    frame_summary.csv
    reference_comparison.csv
    reference_comparison.json
    validation_checks.csv
    report.json
    report.md
    snapshot.json
```

`report.json` 包含逐帧掩蔽阈值摘要、比特分配合计、超阈频带计数、失真评分、参考误差和校验结果；`report.md` 是可直接阅读的同内容摘要与完整逐帧表。

