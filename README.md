城市声环境调查员在整理一片工地的多测点录音时发现，施工机械与交通噪声各自带着不同的音色倾向，靠近工地的测点上高频嘶鸣突出，远处测点只剩低频轰鸣，同一声源在频谱质心与能量比重上显得并不一致。调查员手头有按固定种子生成的多测点录音、测点坐标与声级时序、声源事件起止与真实节拍周期，需要先按频谱质心阶梯逐帧归入主导声源类别，再按阶梯切换时刻与声级起伏推定节拍与小节划分，最后判断某一时段属于规律性施工还是偶发噪声，并给每个事件标出小节编号和方位，供后续出具声源规律性报告。

任务环境与准备：
准备 Linux（WSL Ubuntu） 的 Python 3 运行环境，并安装题目所需的 NumPy。
在仓库内实现固定种子多测点录音与真值生成器，生成结果写入本地工作目录供装载环节读取。
音频、坐标与导出文件均落在本地仓库目录，无需外部服务或真实录音。

业务要求：
1. 解析多测点录音文件、测点坐标表与声级时序记录，逐条校验采样率与通道配置一致、测点编号在坐标表与录音清单之间互相可引用，输出带字段路径的装载错误清单和逐测点录音清单。
2. 对每个测点分帧计算能量加权频谱质心与高低频能量比重，把帧序列按质心值归入给定的主导声源类别阶梯，处理阶梯边界附近的来回抖动，输出逐帧主导类别序列与类别切换候选。
3. 按类别切换候选的时间间隔与高低频能量比重的起伏周期做节拍周期诊断，把候选周期折算为拍间隔并处理多个候选周期的竞争，输出诊断周期表、各候选的片内相位一致度与拍间隔分布。
4. 依据诊断出的拍间隔与各片内切换候选的相位偏移建立节拍网格，网格允许因测点间传播时延而整体平移但需在测点间共享同一拍间隔，输出网格锚点、逐测点平移量与网格残差。
5. 在节拍网格约束下按每小节固定拍数追踪小节边界，把各测点事件量化到小节编号，处理事件跨小节边界重叠与测点间归属冲突，输出带小节归属的声源事件时间线。
6. 对每一事件片段在相邻测点通道间计算广义互相关时延差，结合测点坐标解算声源方位，对低信噪比与周期声导致的时延模糊标记为不可靠，并在时间线中附带方位与可靠标记。
7. 按小节统计事件类别、方位与频谱质心均值，结合网格残差与片内相位一致度判定规律性声源，输出声环境事件汇总表与规律性声源清单及其判定依据。
8. 提供固定种子生成器，合成含已知事件起止、方位、频谱类别阶梯与节拍周期的多测点录音与坐标，同一配置重跑输出逐字节一致，并写出标注文件供后续环节核对。

验收：
以生成器内嵌的类别阶梯、节拍与小节真值核对主导类别判定、网格平移量和事件小节归属，并用固定种子重跑核验时间线逐字段一致。

---

## 实现与使用

本仓库是一个纯 Python 3 + NumPy 的离线内核，覆盖“固定种子多测点数据生成 → 装载校验 → 帧频谱特征与阶梯分类 → 节拍/周期竞争诊断 → 共享节拍网格 → 事件检测与小节量化 → GCC-PHAT 方位解算 → 小节汇总与规律性判定 → 真值验收”的完整链路。音频使用标准库 `wave` 写出 16-bit PCM WAV，表格使用 CSV/JSON，不需要网络、外部服务或 SciPy。

### 环境准备

```bash
python3 --version
python3 -m pip install -r requirements.txt
# 或在 Linux/WSL 中执行：
bash setup_env.sh
```

当前交付环境为 Python 3.14.4 + NumPy 2.5.5；代码只使用 NumPy 与标准库，Python 3.10+ 可运行。

### 一条命令复现

```bash
python3 main.py all
```

该命令依次执行：

1. 用固定种子 `20261207` 生成 6 个测点、96 s、16 kHz 单声道 WAV、坐标表、声级时序和真值标注；
2. 运行全部分析并写入 `outputs/`；
3. 把数据集重新生成到 `work/acceptance/repro_data`、把管线重跑到 `work/acceptance/repro_outputs`，执行 9 项验收；
4. 重写 `outputs/report.md`。

分步命令：

```bash
python3 -m acoustic_survey.cli generate --config config/survey_config.json --output data
python3 -m acoustic_survey.cli run --config config/survey_config.json --data data --output outputs
python3 -m acoustic_survey.cli verify --config config/survey_config.json --data data --output outputs
pytest -q
```

### 目录结构

- `config/survey_config.json`：采样率、帧长/帧移、频带、质心阶梯、迟滞参数、节拍搜索范围、网格、事件、GCC 定位和规律性阈值。
- `acoustic_survey/generator.py`：固定种子合成器；生成施工主声源 C1、交通源 T1/T2、低信噪比远端事件 L1、周期提示音 B1，以及传播时延、距离衰减和高频吸收。
- `acoustic_survey/loader.py`：解析 `recordings.csv`、`stations.csv`、`sound_levels.csv` 和 WAV 头；校验采样率/通道/时长、编号互引用和路径越界；错误均带 `field_path`。
- `acoustic_survey/features.py`：分帧、Hann 窗、能量加权频谱质心、低/中/高频能量比重、HF/LF 比和帧电平。
- `acoustic_survey/classify.py`：给定质心阶梯、中位数平滑、边界迟滞、最短保持防抖和类别切换候选。
- `acoustic_survey/rhythm.py`：切换间隔聚类、HF/LF 与能量联合包络自相关、多候选周期折算拍间隔、片内相位一致度、拍间隔分布和“强小节周期 ÷ 每小节拍数”的节拍约束选择。
- `acoustic_survey/grid.py`：共享拍间隔、逐测点相位平移、稳健网格残差、锚点和事件区间的最大重叠小节仲裁。
- `acoustic_survey/events.py`：声级/帧能量双证据事件检测、阈值 Crossing 边界、跨测点聚类、Shift 校正、小节归属和冲突记录。
- `acoustic_survey/localize.py`：相邻测点图、统一时间窗 GCC-PHAT、SNR/峰比/周期模糊标记、TDOA 粗网格 + Gauss-Newton 定位和罗盘方位。
- `acoustic_survey/summary.py`：按小节汇总类别/方位/质心，空间聚类声源组，计算量化率、归一化起拍 CV、相位一致度、网格残差和规律性评分。
- `acoustic_survey/verify.py`：字节级重生成比对、时间线逐字段重跑比对和真值指标核对。
- `tests/`：装载错误路径、GCC 符号、阶梯防抖、小节仲裁、生成器字节复现和 9 项端到端验收。

### 生成数据

`data/` 中包含：

- `audio/S01.wav` … `audio/S06.wav`：6 个测点的 96 s 录音；
- `recordings.csv`：录音清单、采样率、通道、时长和 SHA256；
- `stations.csv`：测点平面坐标、高度和角色；
- `sound_levels.csv`：0.1 s 分辨率 LAeq 时序；
- `truth/ground_truth.json`：种子、节拍 `0.600 s`、每小节 4 拍、声源坐标、逐测点传播平移、全部事件真值和验收容差；
- `truth/event_truth.csv`：事件起止、源编号、类别阶梯、方位、主小节和可靠性预期；
- `truth/frame_category_truth.csv`：逐帧阶梯真值；
- `truth/beat_grid_truth.csv`：节拍/小节网格；
- `checksums.json`：全部数据文件哈希。

同一配置和种子重复生成时，所有文件 SHA256 一致；验收器会在临时复现目录中重新生成并逐文件比对。

### 主要导出

- `outputs/loading/loading_errors.json/.csv`、`recording_inventory.csv`、`station_inventory.csv`。
- `outputs/features/frame_features.csv`：57,528 行逐帧质心、频带比重、原始/稳定类别。
- `outputs/classification/category_switches.csv/.json`：类别切换候选及置信度。
- `outputs/rhythm/diagnostic_periods.csv/.json`：候选周期、折算拍间隔、相位一致度、支撑率、自相关和得分；`phase_consistency.csv`、`beat_interval_distribution.json`、`interval_histogram.csv`。
- `outputs/grid/beat_grid.json`、`station_grid.csv`、`grid_anchors.csv`、`grid_residuals.csv`。
- `outputs/events/station_events.csv`、`bar_assignments.csv`、`event_timeline.csv/.json`。
- `outputs/localization/adjacent_pairs.csv`、`tdoa_pairs.csv`、`event_localization.csv`。
- `outputs/summary/bar_summary.csv/.json`、`source_regularity.csv/.json`、`regular_sources.json`。
- `outputs/report.md`：面向调查员的中文汇总报告；`outputs/acceptance_report.json`：机器可读验收结果。

### 当前验收结果

在随仓库生成的固定种子数据上，`python3 main.py all` 与 `pytest -q` 均通过；验收器输出 `9/9 passed; overall=PASS`，6 个 pytest 用例全部通过。

- 生成器字节复现：PASS；重跑管线的 `event_timeline.json` 深度一致：PASS。
- 主导类别帧准确率：`97.7576%`（阈值 95%）；各测点为 S01 `97.50%`、S02 `95.81%`、S03 `97.64%`、S04 `98.40%`、S05 `98.62%`、S06 `98.57%`。残余误差主要位于阶梯边界和迟滞保持帧。
- 节拍诊断：选定 `0.600 s`，与真值误差 `0.000 s`；小节周期 `2.400 s`，每小节 4 拍。
- 逐测点网格平移最大误差约 `0.0164 s`；网格稳健 RMS 残差约 `0.040 s`。
- 30 个真值事件全部匹配，召回率/精确率均为 `1.000`；小节归属 30/30 与真值一致。
- 28 个预期可靠事件的方位误差均小于 `0.1°` 量级（最大约 `0.085°`，多数施工源约 `0.024°`）。
- `TRUTH-B001` 是周期提示音，帧包络在 0.6 s 周期上的强度约 `0.75`，被标记为 `periodic_ambiguity=true`、方位不可靠；`TRUTH-L001` 为远端低信噪比事件，仅一个测点稳定检出且中位 SNR 约 `0.97 dB`，被标记为低信噪比/无法定位。
- 规律性清单：`REGULAR_SRC-003`（C1 主体施工机械）含 22 个事件、覆盖 22 个小节位置，综合评分 `0.8809`，相位一致度、网格残差、拍网格量化率、归一化起拍间隔 CV、施工音色占比和可靠定位比例全部满足阈值；T1/T2 交通流、L1 和 B1 被归为偶发/不确定声源。

### 设计说明

分类阶段不把“距离导致的音色变化”强行抹成同一标签，而是在每个测点的实际录音上按统一质心阶梯输出主导阶梯类别；生成器同时写出逐帧真值和每测点传播平移，因此可核对近点高频嘶鸣、远点低频轰鸣造成的阶梯差异。节拍阶段先用事件起振/切换间隔识别最强的 2.4 s 小节 recurrence，再按配置中的 4 拍/小节折算为 0.6 s 拍间隔，并用 HF/LF 起伏自相关和片内相位一致度竞争验证。定位阶段所有配对使用同一绝对时间窗，避免“各站窗口中心不同”把窗口偏移误算成 TDOA；GCC-PHAT 后结合 SNR、峰比、副峰和事件周期强度给出可靠标记。
