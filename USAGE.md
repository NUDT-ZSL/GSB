# cavlab 使用说明（水轮机空蚀振动频带分析本机工具）

## 1. 环境

- Python 3.10+（开发验证环境为 Python 3.14 + NumPy 2.5.5）
- 仅依赖 NumPy：`python3 -m pip install -r requirements.txt`

## 2. 一键流程

```bash
./scripts/acceptance.sh        # 单元测试 + 生成 + 两次分析 + 回读 + 验收（推荐）
# 或分步：
python3 run.py generate        # 按 configs/runtime.json 的固定种子生成全部数据
python3 run.py analyze         # 校验 -> FFT/谱 -> 频带能量 -> 主频细化 -> 模板匹配 -> 持久化/版本
python3 run.py view            # 查看最新运行的装载表/频带序列/细化/匹配（直接打印 report.txt）
python3 run.py view --section bands --point P01
python3 run.py view --section match --condition C1_INCIPIENT
python3 run.py history         # 查看同一测点-工况的 v001/v002... 历史版本
python3 run.py readback        # 回读 NPZ 频谱并重算频带序列，逐字段比对
python3 run.py verify          # 24+ 项验收账目（解析 DFT、容差、退化分支、回读、重复性）
python3 run.py all             # generate -> analyze -> readback -> verify
```

也可使用 `./run.sh <子命令>`，例如 `./run.sh verify`。

## 3. 目录组织

```
configs/runtime.json                  # 唯一运行配置：种子、路径、分帧、门限、模板规格、生成参数、容差
data/templates/cavitation_templates.json  # 6 个特征频带 + 4 个形态模板（含期望能量分布）
data/labels/conditions.csv            # 工况标签与标称采样率
data/waveforms/<测点>/<工况>/*.npz     # 字段波形（每文件单通道，含时间戳/元数据）
data/manifest.json                    # 字段样本清单与已知主频/种子真值
data/verify/                         # 验收样本 V0_BASELINE/V1_SHIFT/V2_SILENT/V3_ROT/V4_BOUNDARY/V5_PAD + DFT 探针
data/verify/verify_manifest.json     # 验收真值账目（解析频带占比等）
results/runs/<run_id>/               # 每次分析不可变运行目录（JSON + spectra.npz + CSV + report.txt）
results/versions/<测点>__<工况>/vNNN/  # 每个测点-工况的版本化结果（不覆盖历史）
results/key_index.json               # 版本索引（含 SHA256、判定、得分）
results/registry.json / latest_run.json
results/readback/<run_id>_readback.json
results/acceptance/acceptance_report.json
```

## 4. 校验原因码（要求 1）

| 原因码 | 含义 |
| --- | --- |
| `E_METADATA_INVALID` | NPZ 不可读或必需元数据缺失 |
| `E_FS_CONFLICT` | 采样率与工况标称值/同组通道不一致 |
| `E_LENGTH_SHORT` | 波形长度低于 `validation.min_samples`（默认 2048）或时长不足 |
| `E_LENGTH_MISMATCH` | 同一记录组各通道长度不一致 |
| `E_CHANNEL_GAP` | 通道编号不连续/重复（如 [0,1,3]） |
| `E_TIMESTAMP_REGRESSION` | 逐样点时间戳非严格单调（回退/重复） |

装载表与异常清单同时输出到 `results/runs/<run>/loading_table.json`、`loading_table.csv`、`anomalies.csv`，
异常记录带测点编号、测点名称、工况名称、记录组、通道与原因码。

## 5. 算法口径

- 分帧：默认帧长 4096、帧移 2048（50% 重叠）；每帧加对称汉宁窗，基-2 DIT FFT；
  非 2 幂帧长末尾补零到最近 2 幂并记录 `zero_pad_samples` 与 `actual_valid_samples`。
- 幅值谱为单边窗修正谱：内部频点 `2|X|/W`，直流/Nyquist 为 `|X|/W`，`W=Σw`；
  记录 `window_correction_coef=L/W`（汉宁约 2.0005）。相位谱取 `angle(X)`。
- 频带能量用单边 Parseval 功率线 `p[k]`，`E_b=Σ_{k∈B_b} p[k]`，占比 `E_b/Σp`；
  该口径与补零倍数无关，可由持久化的 `spectra.npz` 精确重算。
- 静默门限 `silence.energy_gate=1e-6`（波形均方能量）：命中后占比字段为 `null`，
  表格/CSV 以约定标记 `SILENT` 代替，绝不输出 0 占比。
- 主频细化：粗峰 -> 补零倍数 8 的细谱插值峰 -> 相邻帧相位差校正
  （`Δθ=wrap(θ₂-θ₁)`，整周模糊数由粗主频就近确定），输出细化频率、与粗频差值、
  与补零峰残差、补零倍数、窗修正系数；并对每条频带边界输出保护窗内能量及两侧拆分。
- 模板匹配：观测向量为 6 个频带占比；`得分 = 余弦相似度 × 覆盖置信度`
  （`coverage=clip(Σr_b/0.15,0,1)`）；按得分排序 4 个形态并给出理由频带；
  最高得分低于 `match.lower_threshold=0.60` 时判定 `UNDETERMINED`（无法判定候选），
  静默样本直接以 `LOW_ENERGY` 进入无法判定分支。

## 6. 验收样本与容差（要求 6）

| 案例 | 构造 | 核对要点 |
| --- | --- | --- |
| `V0_BASELINE` | 已知主频 1483.2 Hz + 已知六带能量预算 + 转频谐波 + 噪声 | 对解析 DFT 幅值谱误差 < 1e-8；细化主频偏差 < 0.5 Hz（实测 ~2e-4）；各带占比偏差 ≤ 0.025（实测最大 ~0.008）；匹配 M1/G1 |
| `V1_SHIFT` | 主频 47.3 Hz 移出全部特征频带 | 频带总质量 < 0.05；匹配 `UNDETERMINED` |
| `V2_SILENT` | 噪声 RMS 2e-5 + 极弱 1 kHz 音 | 全带 `SILENT` 标记、无零占比；匹配 `UNDETERMINED/LOW_ENERGY` |
| `V3_ROT` | 强转频 25 Hz 及 15 个倍频 | 细化主频 ≈25 Hz（容差 0.2）；B01 为最大带、B01+B02≥0.30；匹配 M0/G0，不误判空蚀 |
| `V4_BOUNDARY` | 2400.7 Hz 紧邻 B04/B05 边界 2400 Hz | 边界保护窗两侧能量为正、B04+B05 占比 >0.5 |
| `V5_PAD` | 3333 点（非 2 幂） | 标注补零 763、FFT 长 4096、有效样点 3333 |
| DFT 探针 | N=512 三已知音 + 噪声 | 基2 FFT vs 朴素解析 DFT 复谱/幅值相对误差 < 1e-8（实测 ~1e-13/1e-14） |

`python3 run.py verify` 输出 27 项逐项核对账目并写 `results/acceptance/acceptance_report.json`；
`scripts/acceptance.sh` 还会执行两次 `analyze` 验证 `v001/v002` 版本共存与回读零差异。

## 7. 回读与版本

- 每次 `analyze` 写 `results/runs/<run_id>/`（含 `segment_results.json`、`key_results.json`、
  `loading_table.json`、`spectra/spectra.npz`、CSV 与 `report.txt`），运行目录不可变。
- 同一 `测点__工况` 再次分析在 `results/versions/<key>/vNNN/` 新增版本（含 `key_result.json`
  与该键频谱 NPZ），`results/key_index.json` 记录版本链与内容 SHA256，历史不覆盖。
- `run.py readback` 从 NPZ 重算频带能量/占比并与 JSON 首次结果逐字段比对
  （当前数据实测最大差为 0），账目写 `results/readback/`。
