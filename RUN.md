# 听觉实验室声学条件码率-感知质量分析程序

一套**本机可反复运行、零外部音频依赖**的 Python 程序：固定整数种子在运行时合成
16-bit PCM 刺激段（四类声学条件 + 纯音/静音/纯噪声探针 + 非法标注夹具），
逐段估计临界频带掩蔽阈值与感知熵，在总码率预算下做拉格朗日率失真分配，
用整数化 MDCT + 整数量化 + Golomb-Rice 熵编码生成可解码码流，解码后计算
感知质量评分，对敏感事件区间做平滑量化与重叠窗过渡并给出段内再分配建议，
最后支持标注/标签/预算事件的依赖闭包增量重算与全量逐段比对，以及 12 项验收核对。

## 1. 环境准备（Python 3.10 + NumPy）

```bash
# 已在本机用 uv 准备好 .venv（Python 3.10.22 + NumPy 2.2.6）；
# 若在新机器上复现：
uv python install 3.10
uv venv --python 3.10 .venv
uv pip install --python .venv/bin/python numpy
# 或：python3.10 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

一键运行（自动优先使用 `.venv/bin/python`）：

```bash
bash run.sh all          # 生成语料 -> 校验 -> 全分析 -> 事件场景 -> 验收（约 3~5 分钟）
```

也可以分步运行：

```bash
bash run.sh generate     # 仅用固定种子生成 data/ 下 PCM 与清单
bash run.sh validate     # 解析/校验位宽、采样率、长度、标注合法性
bash run.sh analyze      # 心理声学 + RDO 分配 + 编解码 + 质量 + 敏感再分配，落盘 output/
bash run.sh events       # 预算/标注/标签/交叠事件 + 增量 vs 全量比对
bash run.sh query --condition burst_masking                 # 按条件筛选
bash run.sh query --passed false --stage base               # 查基线未达标段
bash run.sh query --condition reverb_tail --format json
bash run.sh verify       # 12 项独立验收，写 output/verify_report.json，失败返回非 0
```

不使用 `run.sh` 时，等价于 `.venv/bin/python -m audio_lab <command>`。

## 2. 数据与产物

- `data/corpus.json`：11 段清单（8 个刺激段，每条件 2 段；3 个校准探针），
  含固定种子、采样率 44100、位宽 16、样本数 44100、条件标签、质量下限、敏感区间标注与合成配方。
- `data/pcm/<segment_id>.pcm`：小端 int16 原始 PCM（由 `audio_lab/generator.py` 确定性合成）。
- `data/invalid_annotations.json`：6 个非法标注用例（越界、起止倒置、负序号、
  非整数、列表乱序、合法/非法混合）。
- `data/scenario.json`：总预算 `820000` 比特、各段质量下限、事件预算值。

`output/` 关键产物：

| 文件 | 内容 |
| --- | --- |
| `validation_report.json` | 逐段采样摘要、时长、对齐结果、标注接受/拒绝原因、夹具处理结果 |
| `psycho_report.json` | 每段 25 个临界频带的电平/掩蔽阈值曲线、逐带复杂度、感知熵 |
| `rd_tables.json` | 每 (段,带) 在 22 档整数步长上的精确 Rice 码率与感知失真表（供独立复算） |
| `accounts.json` | 基线拉格朗日分配账目：逐带 q/Rice r/比特/失真、预算占用、边际贡献、降档日志、λ |
| `accounts_recommended.json` | 敏感平滑 + 段内再分配后的建议账目（总和 ≤ 预算）与逐段取舍依据 |
| `quality_report.json` | 基线/平滑/建议三档感知质量评分、达标判定、失败归因与证据 |
| `sensitive_report.json` | 平滑调度摘要、处理前后评分对比、增码量、再分配移动与理由 |
| `query_view.json` / `query_view.csv` | 逐段诊断视图（条件、比特、占用、评分、达标、归因）与条件压力汇总 |
| `bitstreams/*.alb` | 自描述 ALAB1 码流（基线/敏感/建议各 8 个），可由 `audio_lab.entropy.decode_stream` 解码 |
| `decoded/<seg>.pcm` | 基线解码 int16 PCM |
| `events_report.json` | E1 标注 / E2 标签 / E3 预算 / E4 交叠批次的闭包、复用统计、增量-全量比对 |
| `event_incremental_records.json` / `event_full_records.json` | 交叠批次最终状态的两套逐段记录（供独立比对） |
| `event_budget_quality_snapshot.json` | 预算下调事件（738000 比特）下的质量/归因快照 |
| `stress_diagnostic.json` | 紧预算（650000 比特）压力诊断：不达标清单、三类归因证据与平滑修复弧 |
| `verify_report.json` | 12 项验收的逐项结果与指标 |

## 3. 方法要点

- **心理声学**：Zwicker Bark 标度 + 25 个临界频带；掩蔽阈值
  `T[b]=max(Q(fc[b]), max_m L[m]+spread(z_b-z_m)-8dB)`，扩展斜率向上 12、
  向下 18 dB/Bark；STFT-Hann 分帧计算帧级掩蔽供质量评分。纯音探针为
  1 kHz、峰值 16000 LSB，验收中独立重写解析公式核对，最大偏差约 0.00 dB（容差 2 dB）。
- **感知熵/复杂度**：`complexity_index=Σ_b log2(1+10^((L_b-T_b)/10))`；
  `perceptual_entropy_bits=Σ_{帧,带} log2(1+P_err? …)`（基于信号能量相对掩蔽功率）。
  静音段二者为 0；纯噪声段 CI≈71.7、PE≈6027，区分显著。
- **整数 MDCT**：H=512、窗长 1024、50% 重叠、正弦窗、对称缩放 `sqrt(2/H)`；
  分析输出 `round()` 后的 int64 整数系数，无量化往返最大误差 1 样本；
  该缩放使量化步长 q 与时域 LSB 噪声满足 RMSE≈q/√12。
- **熵编码**：逐带 Golomb-Rice（每带在 r=0..16 中选最优参数），MSB 位打包；
  码流头显式记录每帧每带步长 `q_kb`、Rice 参数、bin 范围，自描述可解码；
  RD 表码率与位写入器实际比特严格一致。
- **拉格朗日 RDO**：每个 (段,带) 在整数步长梯上构造 `R(q)`（精确 Rice 比特）与
  `D_perc(q)=Σ量化误差²/(n·(T_lsb²+1))`；从 q=1 起按 `ΔD/ΔR` 最小（单位比特
  失真收益最低优先）逐档降档直至总码率 ≤ 预算，即离散 Lagrangian 扫 λ；
  贪心末档边际 λ 与 λ 二分结果一致（820k 预算下均为 9.02e-05）。
  每段由质量下限标定步长上限 `cap_q`（全局评分满足 `floor+0.02` 的最粗均匀步长），
  正常降档不得越 cap；预算在 cap 内仍不足时进入紧急降档并记录越限段。
- **质量评分**：参考/解码波形经同参数 STFT 临界带分析得噪声-掩蔽比 NMR，
  单元得分 `exp(-max(0,NMR_dB)/12)`；`Q=0.5·Q_global+0.5·Q_sensitive`
  （有标注时 Q_sensitive 取标注区间加 25 ms 过渡余量对应帧）。
- **敏感平滑**：逐样本 raised-cosine 灵敏度 `g[n]`，平均到 MDCT 块；
  区间内有效步长 `q_eff=round(q·(1-0.5g))`，两侧 25 ms 重叠窗连续过渡，
  配合 MDCT 重叠相加消除边界台阶。再分配在每段码率份额内对平滑 RD 表做
  拉格朗日重优化，输出相对基线的逐带有向调整与文字依据。
- **事件与增量**：依赖闭包按事件类型确定（标注/标签→单段；预算→全段）。
  预算事件复用缓存的心理声学/MDCT（E3 复用 11 个心理声学特征含 8 刺激段、
  8 套 MDCT）；标注事件强制重算受影响段 PE 与平滑/量化/质量。
  交叠批次按 `label(0)→annotation(1)→budget(2)` 确定性顺序处理。
  增量记录与全新冷缓存全量重算逐段 SHA-256 比对，当前 4 个步骤全部 `all_match=true`。

## 4. 本次运行的结论（固定种子，可复现）

- 预算 820,000 bit（8 个 1 s 段共享，约 102.5 kbps 聚合），基线分配 819,778 bit
  （占用 99.97%），无 cap 越限；建议后总码率 814,180 bit，仍 ≤ 预算。
- 12 项验收全部通过（含紧预算压力诊断 C11）；独立复算的分配选步、频带码率、质量评分（最大偏差 3.2e-7）
  与程序产物完全一致；增量/全量逐段一致，首个不一致为 `null`。
- 平滑量化使 8 段敏感区评分全部提升（总分平均 +0.0085，敏感子分最高 +0.039，
  以 `seg_05_reverb_a` 最为明显），验证了重叠窗过渡对事件边界的保护。
- 条件诊断：码率占用最高为 `background_noise`（两 sharing 段约 29.4%，
  密谱噪声系数多但掩蔽充分、质量接近满分）；质量余量最小为 `reverb_tail`
  （`seg_05_reverb_a` 基线 Q≈0.889、平滑后 0.913），混响拖尾对瞬态的
  弥散掩蔽最吃紧；`quiet_baseline` 与 `burst_masking` 在该预算下均达标，
  突发段对敏感标注准确性最敏感（补标第三个脉冲的事件 E1 已验证增量链路）。
- 给实验设计的建议：`quiet_baseline`、`background_noise` 可优先用于受试者测试；
  `burst_masking` 需保证敏感区间标注完整并保留平滑量化；`reverb_tail` 建议
  追加预算或放宽/细化标注后再进入正式试听。

## 5. 验收命令

```bash
bash run.sh verify
# 期望末行：VERIFY 12/12 checks passed; ... output/verify_report.json
echo $?   # 0 表示全部通过
```

`output/verify_report.json` 中每项检查含 `ok`、`detail` 与量化 `metrics`，
可作为独立判断依据。
