# 腔体乐器内窥图像 · 多级高斯金字塔增强处理台

面向腔体乐器演示场景的本机图像处理台：固定种子生成腔体灰度图、人工结构边缘掩码与干净参考图；
构建多级高斯金字塔，逐级双边滤波抑制噪声，按局部梯度方差自适应增益，重构增强图；
以边缘掩码和干净参考为独立基准量化边缘保持与平坦区噪声放大，并提供归因、参数调整、
局部重算/全量等价比对与版本化快照能力。仅依赖 **NumPy** 与 **Pillow**，全程离线。

## 环境准备

```bash
bash setup_env.sh          # 校验 python3 与 numpy/Pillow；缺失时尝试创建 .venv 并安装 requirements.txt
```

已验证环境：Linux (WSL Ubuntu) + Python 3.14 + NumPy 2.5 + Pillow 13。
若自行安装：`python3 -m pip install -r requirements.txt`。

## 一键演示与验收

```bash
./run_demo.sh              # = selftest + demo + verify
```

`demo` 会自动完成：

1. 固定种子 `20261203` 重新生成 `data/` 下三件套（确定性、可复现）。
2. 用 `configs/round_base.json`（刻意偏弱的初始参数）跑第 1 轮，写快照 `snap_001_*` 与报告。
3. 读取报告归因，由 `cavity_bench/tuning.py` 生成调参配置 `configs/round_tuned.resolved.json`
   （加强 k=0 最细层双边滤波、新增第 5 个分解层；k=1~3 参数不变）。
4. 增量重算第 2 轮（快照 `snap_002_*`）：逐层参数哈希对账，仅重算受影响层。
5. 用最终参数全量重算（快照 `snap_003_*`），与增量结果逐像素比对。
6. 旧快照参数版本审计与严格拒绝演示；保留上一轮快照并输出轮次差异清单/区域定位。
7. 汇总 `reports/acceptance_report.json`，随后 `verify` 独立复核并输出 `reports/verify_result.json`。

## 命令一览

```bash
python3 -m cavity_bench selftest                 # 13 项链路自检（恒等基线/确定性/裁剪/差异/快照等价）
python3 -m cavity_bench generate [--seed 20261203] [--width 320] [--height 240]
python3 -m cavity_bench run --config configs/round_base.json --tag my_run
python3 -m cavity_bench demo                    # 端到端两轮流程
python3 -m cavity_bench verify                  # 读取并独立复核验收项（退出码 0=全部通过）
python3 -m cavity_bench audit snapshots/snap_001_xxx --config configs/round_tuned.resolved.json
```

`run` 在指标未达阈值时返回退出码 `3`，`verify` 失败返回 `5`，便于脚本/CI 判定。

## 算法与指标定义

- 金字塔（k=0 最细）：`A0=原图(float64)`；`A_{k+1}=decimate(GaussianBlur(Ak, σ=blur_sigma), stride=scale)`；
  细节 `Dk = Ak - expand(A_{k+1})`，`expand` 为坐标映射 `fine_j -> coarse_j/scale` 的双线性插值，
  边界处理 `edge`（复制）。每级尺度、尺寸、下/上采样方式记录在快照 `params.json` 与
  `decomposition_params.json`。
- 重构：`R_N=A_N`，`R_k = E_k + expand(R_{k+1})`；输出 `uint8 = clip(round(R0),0,255)`。
  关闭滤波与增益、令 `E_k=D_k` 时浮点折叠恒等，量化后与原图**逐像素一致**（`identity_baseline`）。
- 双边滤波：`w = exp(-(dx²+dy²)/(2σs²)) · exp(-(Δvalue²)/(2σr²))`，`σs/σr/radius` 逐层可配。
- 自适应增益：`g=Sobel(Fk)`，`gv=局部方差(g, window)`；`resp=gv/(gv+τ·P90(gv))`；
  `raw=nominal·(flat_weight + edge_weight·resp)`，裁剪到 `[clip_low, clip_high]`，
  记录上下裁剪像素数/比例与各层平均增益。
- 边缘梯度保持率：`Σ|∇I_enh|·M_edgeBand / Σ|∇I_clean|·M_edgeBand`，
  `M_edgeBand` 为人工掩码膨胀 `edge_dilate` 像素的边缘带；阈值默认 `≥0.85`。
- 平坦区噪声放大比：在“掩码边缘带之外且干净参考 7×7 局部标准差 ≤ flat_std_max”的平坦区上，
  `mean(LocalVar(I_enh)) / mean(LocalVar(I_clean))`；阈值默认 `≤2.0`。
- 逐级统计：平坦区/边缘区滤波前后局部方差均值，给出噪声抑制比 `Var_before/Var_after`
  与边缘区方差保留比 `Var_after/Var_before`。

## 归因与调参方向

`reports/report_<tag>.md` 的“归因与调参建议”按证据分三类：

- `filter_strength`：某级噪声抑制比 < 1.6（滤波不足，提高该级 `sigma_range/sigma_spatial/radius`）
  或边缘方差保留 < 0.80（滤波过强，降低值域/空间 σ）。
- `gain_coefficient`：滤波诊断正常但边缘带增益不足（提高 `edge_weight/clip_high`），
  或平坦带增益仍偏高/大量像素卡下限（降低 `flat_weight/clip_low/tau`）。
- `layers_config`：单层调节已到边界，增加 `pyramid.levels` 暴露新的细节带；
  层数扩展时旧层因算子参数不变而可按哈希复用。

## 快照与增量等价

- 每个快照目录含 `snapshot_manifest.json`（全部层 npy 的 sha256 与逐层 `param_hash`）、
  `params.json`（含全局 `param_version`）、`layers/`（`approx/detail/filtered_detail/gain/
  enhanced_detail` 的 `.npy` 精确数组与 8-bit 复核 PNG）、`enhanced.png`、`enhanced_float.npy`、
  `report.json/md`、`metrics.json`、`reuse_plan.json`。
- 全局 `param_version` 为“参数（不含运行 tag）”的 sha256；版本变化时严格加载
  （`strict_load_for_reconstruction`）抛 `SnapshotVersionError` 并拒绝旧层参与重构；
  增量引擎随后做**逐层哈希对账**：哈希与文件完整性均匹配的滤波层直接复用，其余重算。
- `reports/incremental_equivalence.json` 记录增量 vs 全量的 uint8 差异像素数、
  float64 最大差、差异区域与空差异清单 `equivalence_diff_pixels.csv`；
  调参后两条链路结果逐像素一致（差异为 0）。
- 上一轮快照永不覆盖；`snap_<seq>_<tag>_<version>_<时间戳>/comparison_vs_prev.json`
  与 `diff_pixels_prev_vs_cur.csv`、`diff_regions_overlay.png` 用于同一腔体区域的轮次变化比较。

## 本次基准运行的验收结果（固定种子，确定性）

| 项目 | 第 1 轮（偏弱初始） | 第 2 轮（归因调参后） |
|---|---:|---:|
| 边缘梯度保持率（阈值 ≥0.85） | 1.5547 ✅ | 1.5107 ✅ |
| 平坦区噪声放大比（阈值 ≤2.0） | 2.3960 ❌ | 1.5329 ✅ |
| 基线重构 vs 原图差异像素 | 0 | 0 |
| 增量 vs 全量差异像素 | — | 0（float64 max diff = 0） |
| 滤波层复用/重算 | — | 复用 k=1,2,3；重算 k=0（改滤波）与 k=4（新增层） |
| 轮次变化像素 / 显著变化区域 | — | 61768 个非零差异；按 `|Δ|≥5` 聚出 6 个腔体结构变化区 |

> 边缘保持率大于 1 表示增强后边缘梯度能量高于干净参考（结构增强/残余噪声贡献）；
> 该指标按业务约定为下限验收，同时报告梯度方向余弦（约 0.97）辅助判断。

## 目录结构

```
cavity_bench/        # 包：config/generator/imaging/pyramid/bilateral/gain/
                     #      metrics/attribution/report/tuning/snapshot/pipeline/
                     #      acceptance/demo/selftest/cli
configs/             # round_base.json 初始参数；round_tuned.resolved.json 自动调参结果
data/                # 固定种子生成的 cavity_gray.png / clean_reference.png / edge_mask.png / meta
snapshots/           # 版本化快照 + INDEX.json
reports/             # 结构化 JSON/Markdown 报告、验收报告、等价比对、差异清单与预览图
outputs/             # 预留输出目录
requirements.txt     # numpy / Pillow
setup_env.sh         # 环境准备
run_demo.sh          # 一键自检+演示+验收
```
