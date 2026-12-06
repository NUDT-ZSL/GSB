# 蜂箱 8kHz 窄带录音 → 宽带 PCM 确定性扩展与逐帧证据工具

面向养蜂巡检场景的**本机离线**工具：从固定种子生成的成对窄带（8 kHz）与
宽带参考（16 kHz）PCM 出发，把窄带信号按谐波结构与谱包络外推为宽带
PCM，并为每一帧留下频带能量账目、守恒偏差、置信度与归因标签、以及与
同步宽带参考的谱失真/能量差报告。所有结论都可按帧回看、按批次持久化、
跨批次比较，而不是简单放大音量。

仅依赖 Python 3 + NumPy（标准库 `wave/csv/json/argparse`），不访问网络、
不读取外部录音或服务。

## 快速开始

```bash
cd bee_bwe

# 1) 环境（系统 Python 已带 NumPy 时可跳过；脚本会创建 .venv 并安装依赖）
bash setup_env.sh            # 或：python3 -m pip install -r requirements.txt

# 2) 自检（确定性 f0、映射比例、COLA 拒绝路径）
python3 run_analysis.py selftest

# 3) 固定种子生成三场景成对 PCM + 真值元数据，并验证重跑逐字节一致
python3 generate_audio.py --seed 20261207 --check

# 4) 校验清单并查看逐帧下标/频带清单
python3 run_analysis.py inspect data/generated/bee_seed20261207/manifest.json

# 5) 运行重建 + 能量账目 + 置信度 + 参考对照 + 验收（写入 batches/b01_default）
python3 run_analysis.py acceptance data/generated/bee_seed20261207/manifest.json \
    --batch-id b01_default

# 6) 回看批次、列出批次、跨批次比较
python3 run_analysis.py show --batch-id b01_default
python3 run_analysis.py list-batches
python3 run_analysis.py compare --batch-a b01_default --batch-b b02_band6800 \
    --recording swarm_pulse

# 一键演示（含参数调整批次与跨批次比较）
bash scripts/run_demo.sh

# 测试（28 个用例，含端到端验收）
bash scripts/run_tests.sh     # 或 python3 -m pytest tests/ -q
```

## 业务与技术方案

### 信号与网格

- 窄带录音：8000 Hz / 16-bit 整型 PCM / 单声道；宽带参考：16000 Hz /
  16-bit / 单声道，由同一份固定种子合成信号经 3400 Hz FIR 低通 + 2 倍
  抽取得到窄带，二者物理时长与帧网格严格同步。
- 默认分帧：窄带帧长 `800` 样本（100 ms）、帧移 `400`（50 ms），
  `frame_length % frame_shift == 0`；宽带侧按整数比 `2` 映射为
  `1600/800`。两侧频率刻度均为声明的整型 `10 Hz/bin`
  （`8000/800 = 16000/1600 = 10`），频带边界全部落在刻度上。
- 频带划分：低频锚定带 `0–3400 Hz`（中心 1700、带宽 3400）；待重建
  高频带 `3400–7600 Hz`（中心 5500、带宽 4200），共享边界 bin 归低频。
  映射比例 `mapping_ratio = 5500/1700 ≈ 3.235294`。
- 窗口：`sqrt(周期 Hann)`，分析窗作用于 FFT 前、合成窗作用于 ISTFT 后，
  OLA 按 `D[t]=Σ w²` 逐采样归一化；默认配置内部 COLA 偏差 < 1e-15。
  配置阶段与运行期都会校验 COLA，不满足（如 `hamming` + 50% 重叠）时
  以 `E_COLA_FAIL` 拒绝输出并给出波动范围。

### 逐帧建模与重建（`bee_bwe/envelope.py`、`reconstruct.py`）

1. 在声明的 10 Hz 整型刻度 bin 上做确定性局部极大 + 显著性/底噪筛选，
   记录整数 Hz 峰频率、bin、幅度、dB 与显著度（`harmonic_peaks.csv`）。
2. 在 `80–400 Hz` 的整型 f0 候选网格上按谐波晶格匹配打分，并加入
   **晶格覆盖度**因子，解决强谐波栈的半频歧义（例如 260 Hz 振翅脉冲
   不会被误判为 130 Hz）。
3. 对参与外推的低阶谐波幅度做窗增益补偿（系数幅度→物理振幅），再做
   加权对数-对数幂律拟合 `ln A = c + p·ln f`，得到滚降指数与拟合 R²；
   外推高频带内同 f0 的更高次谐波，幅度受声明上下界钳制并记录
   `clamped_ceiling/floor`。
4. 频带形状映射：平滑低频包络按 `f_src = f_high / mapping_ratio` 采样，
   得到高频形状曲线（证据 `env_shape_curves`）。
5. 相位重建：对强谐波峰相位（按 bin 排序 `unwrap`）做幅度加权线性拟合
   `φ(k)=a+b·k`，外推到高频；每条外推谐波以与低带完全相同的双窗
   STFT 约定合成 `w_wb·A·cos(2πk j/N+φ)` 并 rfft，构造宽带复谱。
6. 低频 bin 直接复制窄带复谱并乘速率比 `2`（补偿 FFT 长度归一化），
   高频使用建模谱；`irfft` → 合成窗 → COLA 归一化 OLA，输出 16 kHz
   宽带 PCM。长度审计断言 `len(recon) == N_wb+(F-1)H_wb ==
   ratio·grid_nb` 且时长与窄带一致；逐帧 `frame_waveforms_wb` 与
   每帧 `+800` 采样点增量写入 `evidence.npz` 与 `batch_summary.json`。

同一帧、同一参数重复计算，映射记录字典逐字段相等、曲线/谱数组
`array_equal`（有测试锁定）。

### 能量账目、守恒与置信度（`evidence.py`）

- 能量口径为 Parseval 加权的帧内均方功率 `P_band`，8k/16k 网格可直接
  比较。每帧输出 `e_low_orig_ms / e_low_recon_ms / e_high_recon_ms`、
  `low_conservation_dev_rel`、`high_gain_ratio/db`、守恒结论与预算阈值。
  固定种子全量运行中低频守恒平均偏差约 `1e-5`、最大 `< 8.1e-4`
  （预算默认 2%）。超预算帧标记 `account_anomaly`，并把该帧 f0、
  低频能量/dB、峰数、谐波匹配数、谱质心、最强峰、滚降斜率等窄带谱
  特征写入 `account_anomalies.json`。
- 置信度 `[0,1]` 由三个一致性信号确定性组合：谐波结构分（强低阶谐波
  覆盖 + 幂律拟合 R² + 参与峰数）、包络健康分（钳制/斜率越界）、
  增益合理分（对数尺度帧间稳健离群 + 绝对上限 + 物理下限）。
  归因标签：
  - `HARMONIC_STRUCTURE_INSUFFICIENT` 谐波结构不足；
  - `ENVELOPE_EXTRAPOLATION_OUT_OF_BOUNDS` 包络外推越界；
  - `ENERGY_GAIN_ANOMALY` 高频增益异常；
  - `ACCOUNT_CONSERVATION_BREACH` 低频守恒超预算。
  `confidence.csv` 逐帧给出分值、子分、是否低置信与中文归因。

### 参考对照与两类超差原因（`reference.py`）

- 重建 PCM 与宽带参考在同一 WB 帧网格/窗口下计算：带动态范围地板
  （默认 -55 dB）的逐 bin 对数谱距离 `sd_overall/sd_low/sd_high_db`，
  以及 `d_low/d_high_energy_db`、参考高/低频能量比。
- 超差（`sd_overall > sd_max_db` 或频带能量差超阈值）帧二分类，
  判据与来源写入 CSV/JSON：
  - `REFERENCE_BAND_MISSING`：参考在待重建高频带本身能量极低
    （`ref_high_low_ratio_db <= reference.wb_missing_high_ratio_db`，
    默认 -30 dB），即“宽带真值缺失”；
  - `RECON_STRATEGY_FAILURE`：参考高频能量正常但指标超差，归因重建
    策略（如振翅共振峰未被幂律外推覆盖、随机摩擦噪声无法由谐波模型
    重建）。
- 报告同时给出全帧 `reference_band_absent_frames` 判据清单与两类
  超差帧清单，集合互斥，并附完整判据字符串（字段、数值、阈值来源）。

### 批次持久化与跨批次比较（`batch.py`、`acceptance.py`）

```
batches/<batch_id>/
  batch_summary.json            # 批次摘要 + 每录音长度/COLA/校验和/计数
  manifest.snapshot.json        # 生效配置（含 --set 覆盖）
  acceptance_report.json        # 低置信帧 vs 真值振翅区间混淆（acceptance 命令）
  recordings/<recording_id>/
    frame_plan.csv              # 帧序号、起止采样下标/时间、填充、来源录音与说明
    bands.json                  # 频带边界/中心/带宽/bin
    frame_accounts.csv          # 频带能量账目 + 守恒 + 增益 + 置信度/标签
    confidence.csv              # 置信度与归因（回看用）
    harmonic_peaks.csv          # 全部检测峰 + 参与谐波记录
    frame_mapping.csv           # 每帧 f0、映射比例、拟合/相位参数
    high_lines.csv              # 外推高频谐波线与钳制记录
    reference_report.csv/.json  # 逐帧 SD/能量差/超差原因/判据来源
    account_anomalies.json      # 账目异常帧的窄带谱特征
    evidence.npz                # 包络曲线、形状曲线、逐帧波形、谱、全部指标数组
    recon_wb16k_i16_mono.wav    # 重建宽带 PCM
batches/_comparisons/
  compare_<A>__vs__<B>__<rec>.csv/.json
```

`show`/`load_batch` 可还原全部账目与置信度；`compare` 对同一录音的两个
批次输出逐帧增益差（dB）、各自对参考的 SD 及差值、两批重建之间的
LSD、改善/恶化帧计数。`--set key.path=value` 可在不改文件的情况下做
参数调整实验（如 `confidence.low_threshold`、`harmonic.peak_prominence_db`、
`bands.high.hi_hz`、`energy_budget.low_conservation_max_rel`）。

## 固定种子数据集与实测验收结果

默认种子 `20261207`，每场景 8 秒，`generate --check` 验证 11 个产物
（3×2 WAV + 3 真值 JSON + manifest + meta）重跑逐字节一致。三场景：

| 场景 | 合成内容 | 真值振翅帧 | 低置信帧表现（b01_default） |
| --- | --- | --- | --- |
| `stable_hum` 稳定嗡鸣 | f0=120 Hz、`n^-2.0` 陡滚降 + 慢调幅 + 低噪 | 无 | 0 帧低置信；159/159 帧参考高频缺失判据成立；重建 SD≈0、无超差 |
| `nest_building` 正常筑巢 | f0=180 Hz 柔嗡鸣 + 16 个种子化 300–4800 Hz 摩擦事件 | 无 | 49 帧低置信，集中在摩擦事件帧（增益异常/谐波不足标签）；100 个超差帧归为重建策略失败（随机噪声不在谐波模型内） |
| `swarm_pulse` 含短促振翅脉冲 | 背景 120 Hz 嗡鸣 + 12 个 0.09–0.20 s、f0∈{220,240,260}、含 5.4 kHz 共振抬升的脉冲 | 49 帧（20 ms 重叠口径） | 39 帧低置信，精确率 0.90、召回率 0.714、F1 0.795；按帧中心口径召回 0.93；27 帧超差中 25 帧策略失败（脉冲核心/共振）、2 帧参考缺失，另有 115 帧满足参考高频缺失判据 |

端到端 `acceptance` 命令 `passed=true`（门禁：swarm P≥0.75/R≥0.70、
长度全部一致、稳定场景参考缺失覆盖、两类原因清单非空、三场景齐全）；
`pytest` 28 个用例全部通过，覆盖错误码拒绝、字节确定性、f0 消歧、
重复计算逐字段一致、COLA 拒绝、批次重载、重跑音频/数组一致与跨批次比较。

> 说明：低置信清单是**巡检回看优先级**证据，不是“重建失败”的同义词；
> 脉冲核心帧同时被置信度标记与参考对照的策略失败清单捕捉，正好对应
> 验收要求的“低置信标记对应真实振翅”。重建过程不使用宽带参考，
> 参考仅用于事后对照与报告。

## 业务错误码

所有拒绝均输出结构化 JSON（CLI 退出码 2），含 `error_code/message/
location/expected/actual`，不做静默截断：

| 错误码 | 触发条件 |
| --- | --- |
| `E_MANIFEST_SCHEMA` / `E_MANIFEST_NOT_FOUND` | 清单缺失/JSON 或字段结构非法 |
| `E_AUDIO_NOT_FOUND` | 录音/真值文件不存在 |
| `E_PCM_NOT_INTEGER` / `E_PCM_WIDTH_MISMATCH` / `E_PCM_WIDTH_UNSUPPORTED` | 非 PCM、位宽不一致或不支持 |
| `E_SR_MISMATCH` | 窄带采样率不是 8000 Hz（描述或 WAV 头冲突） |
| `E_CHANNEL_MISMATCH` / `E_CHANNEL_NOT_MONO` | 声道数描述不符或非单声道 |
| `E_FRAME_PARAM_INVALID` / `E_FRAME_DIVISIBILITY` | 帧参数非法或 `frame_length % frame_shift != 0` |
| `E_FREQ_SCALE_CONFLICT` / `E_RATE_RATIO_CONFLICT` | 声明整数刻度与 FFT 网格不一致、输出率不成整数比 |
| `E_BAND_BOUNDARY_OUT_OF_RANGE` / `E_BAND_EDGE_NOT_ON_GRID` / `E_BAND_OVERLAP` | 频带越奈奎斯特、边界不对齐刻度、频带重叠 |
| `E_COLA_FAIL` | OLA 窗口不满足 COLA 常数条件 |
| `E_REFERENCE_ALIGNMENT` | 宽带参考与窄带时长/帧网格未对齐 |
| `E_BATCH_NOT_FOUND` / `E_RECORDING_NOT_IN_BATCH` | 批次或录音不存在 |
| `E_DETERMINISM_MISMATCH` | 生成器重跑逐字节比对失败 |
| `E_ACCEPTANCE_FAILED` | 验收门禁未通过（`acceptance` 命令退出码 3） |

## 目录与模块

- `generate_audio.py` / `run_analysis.py`：生成器与重建分析入口脚本。
- `bee_bwe/gen.py`：固定种子三场景成对 PCM 与真值元数据生成器。
- `bee_bwe/config.py`：manifest/分帧配置加载与全部业务校验、帧表/频带清单。
- `bee_bwe/pcm.py`：确定性整型 PCM WAV 读写与 SHA-256。
- `bee_bwe/framing.py`：帧网格、窗口族、COLA 校验。
- `bee_bwe/spectrum.py`：rfft、Parseval 频带功率、包络平滑。
- `bee_bwe/envelope.py`：峰检测、f0 估计、幂律滚降、映射外推、相位模型、高频谱合成。
- `bee_bwe/reconstruct.py`：跨速率谱映射、ISTFT、COLA OLA、长度/增量审计。
- `bee_bwe/evidence.py`：能量账目、守恒预算、置信度与归因标签。
- `bee_bwe/reference.py`：参考对照 LSD/能量差与两类原因分类。
- `bee_bwe/batch.py`：批次持久化、重载、跨批次比较。
- `bee_bwe/acceptance.py`：低置信帧 vs 真值振翅区间验收。
- `bee_bwe/cli.py`：`generate/inspect/run/show/list-batches/compare/acceptance/selftest`。
- `tests/`：配置错误码、生成确定性、DSP 核心、端到端验收测试。

## 环境说明

在 WSL Ubuntu + Python 3.14 + NumPy 2.5 上验证；代码只使用 NumPy 与
标准库，`requirements.txt` 声明 `numpy>=1.24` 与可选 `pytest`。
`setup_env.sh` 会创建项目内 `.venv` 并安装依赖（`.venv/` 已被忽略）。
所有随机源均为带整数种子的 `np.random.Generator`，所有输出 JSON 键排序、
无时间戳字段，WAV 由固定量化路径写出。
