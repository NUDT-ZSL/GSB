# 多通道养殖场摄食声学监测

本项目提供一个完全本地、确定性的多通道水声处理链。它从养殖场水下录音与设备噪声参考片段出发，完成统一分帧、对数梅尔/谐波特征、设备干扰 NMF 分离、摄食事件检测、跨通道一致性复核、投喂日志关联和独立结果校验。

项目运行仅依赖 Python 3 与 NumPy，不下载外部录音，不调用网络服务。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-633
python3 -m pip install -r requirements.txt

# 1. 生成确定性合成样本
python3 -m aquaculture_acoustics synth --output data/demo --seed 20261201

# 2. 分析并生成时间线、掩码、分离音频与投喂报告
python3 -m aquaculture_acoustics analyze \
  --dataset data/demo \
  --output results/demo \
  --config config/default.json

# 3. 独立校验：内部重新运行分析，再对照真值统计指标
python3 validate_results.py \
  --dataset data/demo \
  --output results/validation
```

也可以一条命令完成生成、分析和校验：

```bash
python3 -m aquaculture_acoustics demo --output results/full-demo
```

所有输入、配置和输出均可使用绝对路径或工作区内的相对路径。程序拒绝 `http://`、`https://` 等外部资源路径。

## 合成样本

`data/demo` 是已生成并随项目保留的标称样本：

- `recordings/session.wav`：4 通道、16 kHz、44 s，含投饵机/增氧机干扰、咀嚼声与水面扰动。
- `noise_refs/chXX_feeder.wav`、`noise_refs/chXX_aerator.wav`：逐通道设备噪声参考。
- `ground_truth/feeding_component.wav`、`ground_truth/equipment_component.wav`：用于独立 SNR 校验的已知分量。
- `feeding_log.csv`：4 次投喂的起止时刻与投饵量；其中 `F-004` 是无摄食响应的对照。
- `truth.json`：3 个跨通道已知摄食事件、1 个仅 `ch02` 出现的单通道伪事件及评估区间。
- `manifest.json`：采样率、文件路径、通道位置/容差、参考片段与处理参数。

生成入口为 `python3 -m aquaculture_acoustics synth`。相同 `--seed` 会生成字节一致的 WAV、CSV 和 JSON。

`data/degraded` 是可恢复降级演示：录音只有 3 个实际通道但 manifest 声明 4 个，`ch03` 缺少投饵机参考，且 manifest 强制覆盖了不可整除的帧长/帧移组合。分析仍会完成并输出报告。

## 处理流程

1. **统一采样与分帧**：所有录音和参考片段重采样到配置采样率，按固定帧长/帧移生成同一时间网格。
2. **特征**：每帧提取对数梅尔谱、RMS、谱平坦度、自相关基频、谐波能量和谐波占比。
3. **半监督 NMF**：先从各设备参考估计非负谱基，固定设备基，再学习自由摄食基，把每帧梅尔能量分解为设备成分与摄食成分。
4. **事件检测**：在分离后的摄食成分上联合使用自适应能量门限、谱平坦度门限和摄食掩码置信度；再按最大间隔合并、最短时长过滤。
5. **强度指数**：事件内每帧分离后摄食能量相对本通道低活动基线的对数比取均值，再乘以设备干扰占比修正因子。基线比值与 NMF 掩码对整体增益缩放稳定。
6. **通道一致性**：按重叠关系聚合候选事件；单通道事件或边界/强度超出通道容差的事件进入待复核，不进入最终时间线。
7. **投喂关联**：按可配置的前后时间窗匹配投喂日志，输出首次响应延迟、峰值相对起止时刻偏移、活动持续时长和单位投饵量强度。
8. **独立校验**：对照 `truth.json` 统计召回、边界误差与掩码一致性；对照已知分量统计干扰段分离前后 SNR，并输出逐条 CSV。

## 输出

`results/demo` 中的主要文件：

| 路径 | 内容 |
|---|---|
| `timeline.json` | 最终通过校验的事件、待复核事件、通道证据与计数 |
| `events.csv` | 事件时间边界、强度、跨通道离散度、复核码 |
| `feeding_response.json` | 逐次投喂的结构化摄食响应 |
| `feeding_response.csv` | 投喂响应表格，便于对照生产日志 |
| `report.md` | 面向饲养/复核人员的中文摘要 |
| `run_report.json` | 完整运行元数据、有效配置、业务码、通道级候选事件 |
| `equipment_bases.npz` | 由设备参考学习出的固定干扰谱基及每类分量数 |
| `masks/chXX.npz` | 帧时间、观测/摄食/设备梅尔能量、分离掩码、特征与候选帧 |
| `masks/chXX_summary.csv` | 逐帧干扰占比、摄食掩码均值、三类能量和候选标记 |
| `separated_audio/chXX_feeding.wav` | 由掩码还原的摄食声成分 |
| `separated_audio/chXX_equipment.wav` | 被判定为设备/底噪的成分 |

`results/validation` 中的主要文件：

| 路径 | 内容 |
|---|---|
| `validation_report.json` | 召回、边界误差、SNR 改善、强度趋势、验收检查 |
| `validation_records.csv` | 逐事件匹配与逐通道/逐区间 SNR 记录 |
| `analysis/` | 校验过程重新生成的完整分析结果 |

## 配置

默认配置见 `config/default.json`：

- `sample_rate`、`frame_length`、`hop_length`、`n_mels`、`fmin_hz`、`fmax_hz`：固定公共帧格。
- `detection.energy_above_noise_db`：分离后能量相对本通道基线的门限。
- `detection.flatness_threshold`：抑制窄带设备残余的谱平坦度门限。
- `detection.mask_threshold`：摄食掩码置信度门限，进一步抑制仅由设备瞬态造成的误报。
- `detection.min_duration_s`、`max_gap_s`：抑制单帧尖峰，同时保留短促连续咀嚼。
- `nmf.equipment_components_per_device`、`feed_components`、`iterations`：分离模型规模。
- `consistency`：最低支持通道数、边界容差、重叠容差、强度相对离散容差。
- `feeding.pre_window_s`、`post_window_s`：投喂响应关联窗口。
- `intensity`：干扰占比修正起点和惩罚系数。

manifest 可通过 `processing` 覆盖帧参数；非法或不可整除参数会被修正并记录业务码。

## 业务码

| 业务码 | 含义 | 处理 |
|---|---|---|
| `AQ-D001` | 某通道噪声参考缺失 | 用其余通道参考；仍不足时用本通道低能量帧回退 |
| `AQ-D002` | 实际通道数/录音时长与声明不一致 | 按可用通道及最短公共时长继续 |
| `AQ-D003` | 分帧参数非法或帧长不能整除帧移 | 回退到有效参数并继续 |
| `AQ-D004` | 没有任何可用参考基 | 用本通道低能量帧估计干扰谱基 |
| `AQ-D005` | 投喂日志行或文件不可读 | 跳过坏行/空响应，继续生成报告 |
| `AQ-D006` | 单通道录音读取失败 | 跳过该通道，其余通道继续 |
| `AQ-D007` | 某通道 NMF 异常 | 该通道使用观测能量作为候选继续 |
| `AQ-D008` | 没有任何可用录音通道 | 终止并给出明确错误 |
| `AQ-R001` | 单通道事件无跨通道重叠 | 标注待复核，不计入最终时间线 |
| `AQ-R002` | 跨通道强度离散超容差 | 标注待复核 |
| `AQ-R003` | 跨通道时间边界超容差 | 标注待复核 |

## 当前验收结果

对 `data/demo` 的最终校验结果：

- 已知事件召回率：`1.0`（3/3）。
- 平均时间边界误差：`0.056 s`。
- 单通道伪事件 `AUX-01`：正确归入 `AQ-R001` 待复核。
- 干扰段分离后 SNR 中位改善：约 `18.75 dB`。
- 强度趋势与真值幅度顺序一致，Pearson 相关系数约 `0.96`。
- 全部增益减半后，事件边界不变，强度指数变化小于 `0.01`。

运行 `python3 validate_results.py --dataset data/demo --output results/validation` 可重新生成这些记录。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖确定性生成、已知事件召回、投喂关联、掩码帧格对齐、增益不变性、独立校验以及降级业务码。
