# 陶器形态特征整数量化匹配分析 — 使用说明

本项目对应任务书 8 项业务要求：固定种子合成器物特征矩阵 `X (M×K)` 与参考器型库权重
`W (K×N)`；按语义特征块做对称量化与相邻块合并；整数定点分块累加完成矩阵乘与反量化；
饱和截断审计；独立 FP32 参考逐元素误差核对；排序错位三因归因（饱和截断 / 合并损失 /
器型得分接近）；块大小×缩放粒度扫描与访存统计、配置推荐；JSON 配置校验与业务错误码、
运行记录保留与同配置可重跑复核。

## 1. 环境准备

- Python ≥ 3.10（开发与验收环境为 Python 3.14.4）
- NumPy（验收环境为 2.5.5；依赖声明见 `requirements.txt`，`numpy>=1.24`）

```bash
python3 -m pip install -r requirements.txt
python3 -c "import numpy, sys; print(sys.version.split()[0], numpy.__version__)"
```

无需外部数据文件：样本在同一进程内由配置 `seed` 经 `np.random.default_rng(seed)`
固定生成；极端值注入使用派生随机流 `seed + derived_seed_offset`，同样可复现。

## 2. 快速运行

```bash
# 校验配置并打印配置指纹与派生 run_id（不执行流水线）
python3 run.py --config config/quant_match.json --check-config

# 执行完整流水线（默认 run_id = run_seed<seed>_<配置指纹前10位>）
python3 run.py --config config/quant_match.json

# 指定复核运行标识（同一配置可多次重跑同一 run_id，产物确定性覆盖）
python3 run.py --config config/quant_match.json --run-id review_20261204

# 独立验收：自动以 accept_verify_main 跑两次 CLI（跨进程复现）并逐项核对 73 项
python3 verify_acceptance.py

# 单元测试
python3 -m unittest discover -s tests -v

# 查看最近一次运行的对比表/推荐/归因摘要
python3 scripts/show_report.py
python3 scripts/show_report.py run_seed20261204_60045b2616
```

`verify_acceptance.py` 退出码 0 表示全部验收项通过；非 0 时打印失败项。

## 3. 配置契约（`config/quant_match.json`）

五个必填字段，缺失或为 `null` 即拒绝：

| 字段 | 类型 | 约束 | 含义 |
| --- | --- | --- | --- |
| `seed` | int | `[0, 2^31-1]`，非 bool | 固定随机种子 |
| `block_size_candidates` | int[] | 非空，每项 1..256 | 整数累加 K 轴分块大小候选 |
| `scale_granularities` | str[] | 非空，取值见下 | 缩放粒度候选 |
| `bit_width` | int | `{4,8,16}` | 对称量化位宽 |
| `score_tolerance` | float | `>0` | 逐元素相似度容差（绝对分差） |

缩放粒度取值：`per_channel`（块内逐通道极值）、`per_block`（每个语义特征块共享）、
`merged_adjacent`（相邻块两两合并）、`global`（全部块合并）。

主要可选字段：`n_artifacts`(10..500)、`n_types`(4..128)、`feature_blocks`
（名称/中文名/通道数/标称区间/通道抖动）、`type_pairs`（刻意接近的器型对）、
`n_hybrid_artifacts`、`artifact_noise_sigma`、`sparsity`、`extreme_injection`
（极端值单元格数、权重单元格数、幅度、符号、派生种子偏移）、`close_score_gap`、
`attribution`（归因阈值）、`primary`（必须是候选之一）、`artifact_batch_size`、
`saturation_diagnostic`（分位数标定饱和压力诊断）、`recommendation_weights`
（四项归一化代价权重）、`output_dir`。

业务错误码（CLI 以退出码 2 输出 JSON `{"status":"rejected","error_code":...}`，
并追加 `output/config_rejections.jsonl`；不会创建或修改任何运行目录）：

| 错误码 | 触发条件 |
| --- | --- |
| `E_CONFIG_NOT_FOUND` | 配置文件不存在/不可读 |
| `E_CONFIG_PARSE` | JSON 语法错误 |
| `E_CONFIG_NOT_OBJECT` | 顶层不是 JSON 对象 |
| `E_CONFIG_MISSING_FIELD` | 必填字段缺失或为 null（含块名/primary 缺失） |
| `E_CONFIG_INVALID_TYPE` | 字段类型不符（如候选列表为空、权重非数） |
| `E_CONFIG_INVALID_VALUE` | 取值越界、枚举非法、`primary` 不在候选中等 |

运行索引在 `output/runs_index.json`，按 `run_id` upsert 并记录 `run_count`；
同一配置（规范化 JSON 的 SHA256 指纹）派生同一默认 `run_id`，可重跑复核。

## 4. 方法与数值约定

**对称量化参数**（`pottery_quant/quant.py`）：对缩放组 g（一组共享缩放的通道），
取组内观测绝对极值 `B_g = max|T_g|`（压力诊断可用分位数界），令
`QMAX = 2^(b-1)-1`（int8=127）、`QMIN=-QMAX`、`s_g = B_g/QMAX`、`zp=0`，
整数码 `q = clamp(round(x/s_g), QMIN, QMAX)`。可表示实值区间为
`[QMIN·s, QMAX·s] = [-B_g, B_g]`，`±B_g` 即饱和边界。参数表同时给出 Q16 定点
缩放因子 `fixed_point_q16_scale/inv_scale`。

**整数定点分块累加**（`pottery_quant/engine.py`）：量化码为整数（工作精度 int64
累加）；按缩放组与 `block_size` 切 K 轴 tile，逐 tile 计算 `acc += qx_tile @ qw_tile`
（int64），组累加器再乘 `sx_g·sw_g` 反量化为得分。trace 记录每个器物批的全局 K
分块边界、每组 tile 通道范围与全局累加序号/顺序。整数加法精确结合，因此同一粒度下
不同 `block_size` 的得分逐元素相同（验收脚本逐数组断言），块大小只影响分块数、
累加顺序与逻辑访存/调用统计。

**独立 FP32 参考**：`S_fp32 = X.astype(float32) @ W.astype(float32)`，与整数路径
完全独立的代码路径；验收脚本另用保存矩阵重算一次并逐元素比对（本种子最大差 0）。

**排序**：得分降序、同分按类型列号升序（`argsort(-scores, stable=True)`）。

**归因规则**（`pottery_quant/analyze.py`，验收脚本以独立实现复算）：枚举 FP/量化
排序间的全部逆序对；对每对计算 FP/量化/去截断原始码反事实/逐块反事实的 margin，
按优先级判定：
1. `saturation`：错位触及该器物 X 行或相关器型 W 列的饱和事件，且去截断反事实
   恢复 FP 次序；
2. `merge_loss`：当前为合并粒度且逐块缩放反事实恢复 FP 次序；
3. `close_scores`：FP 领先对分差 `≤ close_score_gap`；
4. `quant_rounding`：其余残余舍入（本固定种子产物中主路径未出现）。
器物标签取 FP 名次最靠前的逆序对标签，全部逆序对证据随报告输出。

**配置推荐**（`pottery_quant/sweep.py`）：16 个组合（4 粒度 × 4 块大小）全部参与；
对 `max_abs_err`、`rank_position_mae`、`logical_bytes_total`、`n_scale_pairs`
在全表 min-max 归一化，按 `recommendation_weights`（默认 0.55/0.25/0.12/0.08）
加权得 `recommend_cost`，越小越优；同代价按扫描声明顺序裁决；每个粒度取最优组成
短名单并逐条给出依据。验收脚本由 CSV 与权重独立复算 winner 与短名单。

**访存统计口径**：按实现的逻辑张量流量计数——量化码按位宽字节（int8=1B、
int16=2B）读取元素数、int64 累加器/部分和触达元素数与字节数、GEMM 调用数、
tile 数，并附墙钟 `elapsed_ms`（计时仅作观测，不参与确定性验收）。

## 5. 输出产物（`output/runs/<run_id>/`）

- `config.snapshot.json`、`run_manifest.json`：配置快照、指纹、计数与完成状态。
- `data/feature_matrix.npy`、`data/weight_matrix.npy`、`data/feature_blocks.json`、
  `data/generator_meta.json`：合成矩阵、块布局、种子/器型对/混合器物/注入位置元数据。
- `scores/scores_fp32.{npy,csv}`、`scores/scores_quant_primary.{npy,csv}`：得分矩阵。
- `scores/rankings_fp32.csv`、`scores/rankings_quant_primary.csv`：逐器物排序。
- `scores/accumulation_trace_primary.json`：每批分块划分与累加顺序。
- `scales/scale_table_<granularity>.{json,csv}`：四种粒度的逐组 scale/zp/区间/
  饱和边界/Q16 因子；`scales/representable_ranges.csv` 为逐块区间表；
  `scales/scale_audit.json` 为按极值独立复算的 70 项核对（全部匹配）与偏差来源。
- `saturation/saturation_events_primary.{json,csv}`、`saturation/codes_primary.npz`：
  主路径饱和事件（位置/方向/原始码/截断码/截断码数/截断实值量）与原始/截断码。
- `analysis/error_report_primary.json`、`over_tolerance_elements.csv`、
  `per_artifact_error.csv`：逐器物最大/平均误差与超容差清单。
- `analysis/ranking_comparison_primary.json`、`ranking_comparison.csv`：逐器物
  FP/量化排序与错位项。
- `analysis/displacement_attribution.json`：主口径（超容差且有逆序对）与全量
  错位的三因归因及反事实证据；`counterfactual_scores.npz` 保存去截断/逐块/逐通道
  反事实得分。
- `analysis/combo_attribution_overview.json` 与 `combos/<combo_id>/attribution.json`：
  16 个组合各自的归因计数与明细。
- `sweep/comparison_table.{csv,json}`、`sweep/recommendation.json`：对比表与推荐。
- `combos/<combo_id>/`：每组合的得分、order、指标、trace、饱和事件、排序、归因。
- `diagnostics/saturation_stress/`：分位数标定压力诊断（事件 160 处）、码、反事实
  得分、误差、排序与归因。
- `verification/internal_checks.json`：流水线自检。
- `output/runs_index.json`：运行索引；`output/config_rejections.jsonl`：拒绝记录。

## 6. 固定种子（20261204）的关键结论

数据规模 M=48 器物、K=28 通道（4 个特征块：8/6/8/6）、N=12 器型；注入 6 个
特征极端单元格与 2 个权重极端单元格（幅度 13/10.4）及 28% 稀疏零。

- 主配置 `per_block + block_size=8 + int8 + tolerance=0.18`：全局最大绝对误差
  `0.3530`，超容差元素 30 个；Top1 一致 47/48，唯一 Top1 错位为 `A004`
  （FP `T08` → 量化 `T05`，FP 对分差仅 0.117），归因 `close_scores`。
- 主路径极值标定下饱和事件 0 处，尺度审计 70/70 匹配；5 个超容差错位器物的
  逆序对 FP 分差均 ≤ 0.154，全部归因 `close_scores`。
- 合并粒度显著放大误差：`merged_adjacent` 最大误差 0.4161（16 件错位中 9 件
  器物级归因 `merge_loss`），`global` 最大误差 1.0838（23 件中 18 件 `merge_loss`）；
  `per_channel` 精度最优（max err 0.2094、Top1 全对）但缩放组数 56、小组 GEMM
  调用与逻辑访存更高。
- 加权代价推荐 winner 为 `per_block_bs8`（cost 0.1855）：精度/排序/访存/参数开销
  综合最优，且与任务的特征块定点累加体系对齐；`per_channel_bs4`（0.2000）、
  `merged_adjacent_bs14`（0.2833）、`global_bs28`（0.8000）分列粒度短名单。
- 饱和压力诊断（90% 分位数标定）记录 160 处饱和（X 127 / W 33，最大截断实值
  12.03），37 件器物、91 个逆序对全部归因 `saturation`，且每个主标签都满足
  “去截断反事实恢复 FP 次序”——例如 `A008` 的 `T11/T08` 对 FP 分差 1.19，
  量化 margin 被截断压到 -0.76，去截断后恢复 +1.27。

`python3 verify_acceptance.py` 对以上全部数字与归因规则做独立复算，当前 73/73 通过；
`python3 -m unittest discover -s tests` 10/10 通过。

## 7. 目录结构

```
.
├── config/quant_match.json        # 本地声明式配置（必填五字段 + 调参）
├── pottery_quant/                 # 分析包
│   ├── errors.py                  # 业务错误码
│   ├── config.py                  # 配置加载/校验/指纹/默认值
│   ├── synthetic.py               # 固定种子合成器
│   ├── quant.py                   # 分组/尺度零点/量化/饱和/独立审计
│   ├── engine.py                  # FP32 参考 + 整数分块乘 + 排序
│   ├── analyze.py                 # 误差/排序对比/逆序对三因归因
│   ├── runner.py                  # 单组合执行器
│   ├── sweep.py                   # 扫描/访存统计/对比表/推荐
│   ├── store.py                   # JSON/CSV/NPY 与运行索引
│   └── pipeline.py               # 端到端编排
├── scripts/show_report.py         # 报告查看
├── tests/test_core.py             # 单元测试
├── verify_acceptance.py           # 独立验收（73 项）
├── run.py                         # CLI 入口
├── requirements.txt
└── output/
    ├── runs_index.json
    ├── config_rejections.jsonl
    └── runs/<run_id>/...          # 全部产物
```
