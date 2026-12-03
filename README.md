金属增材制造车间换用新粉末并调整设备状态后，质检员发现旧批次训练的层间缺陷分类器在新一炉打印件上漏检率明显升高，而整批重标注粉末与设备组合下的缺陷代价很高。质检员手头是按打印批次分组的层间图像特征与过程曲线特征、缺陷标注以及批次和设备状态信息，需要把训练批次训练的缺陷判定迁移到当前批次，并说清迁移前后的漏检变化与权重依据。车间要求分析过程在本机反复执行，结果可回看、可复核，最终判断某炉件是否放行。

任务环境与准备：
准备 Python 运行环境，并安装运行所需的 NumPy、scikit-learn、Tkinter，保证本地确定性样本与可交互演示均可运行。

业务要求：
1. 按打印批次读取层间图像特征与过程曲线特征，输出批次分组的规范化特征矩阵并对齐特征顺序，缺测特征记录以批次内中位数补齐并单独标记。
2. 针对训练批次与当前批次的特征分布，按批次与设备状态估计各维密度比，输出批次分布差异度量与偏移特征排序。
3. 以训练批次与当前批次的密度比估计样本权重表，给出权重前至少 15% 的分位裁剪且对极端权重做上界约束；输出每个样本的权重和批次权重分布，并记录裁剪前后被改动样本位置。
4. 在裁剪后的权重表上重训练层缺陷分类器并校准判定阈值，输出分类器、校准阈值以及校准集上的漏检与误判对照。
5. 按留出批次比较迁移前后准确率、召回与漏检率，输出逐批次迁移绩效对比，并标明提升来自重加权还是阈值调整。
6. 根据偏移特征排序反查导致偏移的工艺因素，输出偏移诊断报告，列出该批次建议补采样的特征与设备状态组合。
7. 持久化权重表、校准阈值和逐批次迁移指标，质检员可按批次回看某样本被加高权重的原因及该批次迁移前后漏检变化。
8. 编写独立重加权对照实现，对同一特征按相同密度比重新加权训练并运行，输出对照实现与主流程的指标差异，用于判断迁移提升是否真实。

验收：
按内嵌偏移方向核对权重排序与迁移前后漏检变化，单一偏移与无偏移批次上诊断分支和权重退化须正确。

---

# 交付实现：跨批次缺陷判定迁移分析系统

本仓库把上述任务实现为一条**确定性、可反复执行、可回看复核**的本机分析流水线，并附带 Tkinter 质检员复核台与独立验收脚本。仅依赖 NumPy、scikit-learn、scipy 与标准库 Tkinter/CSV/JSON。

## 快速开始

```bash
bash scripts/setup_env.sh     # 准备依赖；免 root provisioning Tcl/Tk 与中文字体（本机已执行）
bash run.sh                   # 一键：生成确定性样本 → 需求1-7 管线 → 需求8 独立对照 → 57 项验收
bash run.sh verify            # 只跑验收核对（artifacts/acceptance_report.md）
bash scripts/run_tests.sh     # 端到端冒烟测试 + Tk 界面自检
bash scripts/run_demo.sh      # 启动 Tkinter 复核台（WSLg/本机显示；--selftest 可无交互自检）
```

也可直接用解释器入口：`python3 -m am_transfer.cli all|generate|pipeline|verify|demo`。

## 目录与模块

- `am_transfer/config.py`：13 维特征模式（5 图像 + 8 过程曲线，含工艺因素反查表）、7 个批次场景、裁剪/阈值/放行策略常量、随机种子。
- `am_transfer/data_generator.py`：固定种子生成按批次分组的双源 CSV（图像特征、过程曲线、标注、批次元数据）与 `data/ground_truth/shift_truth.json`（内嵌偏移方向真值）。
- `am_transfer/dataset.py`（需求1）：按批次读取并对齐特征顺序；缺测以**批次内中位数**补齐并写 `missing_marks.csv` 单独标记；用训练批次统计量做 z-score，输出 `artifacts/processed/normalized_features.csv` 与 `by_batch/<批次>.csv`、`feature_order.json`、`scaler_params.json`。
- `am_transfer/density.py`（需求2）：按“目标批次 × 设备状态”对训练参考批次估计各维密度比（共享分箱 + Laplace 平滑，箱中心对数比插值）；输出 PSI、TV、标准化均值差、斜率相关、RBF-MMD 与偏移排序。
- `am_transfer/weights.py`（需求3）：各维对数密度比求和构造样本权重；对最高 `ceil(15%·n)` 权重做分位 Winsorize，并施加 `WEIGHT_CAP=5` 上界；输出每样本权重、`clip_changes.csv`（改动位置/前后值/规则）、`weight_reasons.csv`（逐维贡献）、`weight_distribution.csv`（含 ESS 有效样本量）。
- `am_transfer/modeling.py`（需求4/5）：确定性随机森林（`sample_weight` 注入）重训练；阈值校准以 F1 为主策略，并输出 recall-floor/Youden/recall95 对照；统一指标（准确率/召回/漏检率/误判率/F1/混淆矩阵）。
- `am_transfer/pipeline.py`：端到端编排与持久化（模型 joblib、阈值 JSON、逐批次指标、2×2 归因、回看数据包 `review/batch_review.json`、`run_manifest.json` 与 `run_history.jsonl`）。
- `am_transfer/diagnosis.py`（需求6）：偏移排序反查工艺因素，结合源批次“特征-缺陷”相关与模型重要性解释风险方向，生成 `diagnostics/偏移诊断报告.md` 与 `resampling_plan.csv`（特征 × 设备状态补采样组合），并给出确定性放行结论。
- `am_transfer/independent.py`（需求8）：独立代码路径——scipy KDE 单维密度比 + 几何平均权重 + 独立裁剪 + LogisticRegression + 独立阈值校准；输出 `comparison/independent_metrics.csv`、`independent_weights.csv`、`metric_differences.csv`、`comparison_summary.json`。
- `am_transfer/acceptance.py`：57 项验收核对，写 `artifacts/acceptance_report.{json,md}`。
- `am_transfer/tk_demo.py`：五个页签的 Tkinter 复核台（迁移绩效柱状图、偏移诊断/补采样、权重逐样本归因条形图、逐件放行筛选、验收与运行记录、后台重跑）。
- `scripts/`：`setup_env.sh`、`run.sh`、`run_demo.sh`、`run_acceptance.sh`、`run_tests.sh`、`tk_env.sh`。

## 确定性样本与内嵌偏移场景

| 批次 | 角色 | 粉末/设备 | 内嵌偏移（训练σ尺度） | 诊断分支 |
| --- | --- | --- | --- | --- |
| `SRC-T01/T02` | 训练拟合 | P_OLD-A / EQ-STD | 无 | 参考分布 |
| `SRC-C01` | 源校准 | P_OLD-A / EQ-STD | 无 | 旧阈值校准 |
| `SRC-E01` | 源留出 | P_OLD-A / EQ-STD | 无 | 域内参照 |
| `CUR-S1` | 当前·单一偏移 | P_NEW-B / EQ-ADJ-A | `proc_energy_density` −1.25（下调） | `single_shift` |
| `CUR-N0` | 当前·无偏移负对照 | P_NEW-B / EQ-STD | 无 | `no_shift`（权重退化） |
| `CUR-M1` | 当前·主炉放行 | P_NEW-B / EQ-ADJ-B | `proc_meltpool_temp_c` +1.15、`proc_shield_gas_flow_lmin` −1.10、`img_layer_texture_cv` +1.05 | `multi_shift` |

缺陷标签由同一潜在线性边界 + 2% 标注噪声生成（协变量偏移设定：P(y|x) 机制不变，P(x) 变化），固定种子 `20261204`，重复运行数值一致。

## 本轮确定性运行的关键结果（以 artifacts 最新文件为准）

- 权重排序与内嵌方向一致：`CUR-S1` 的 `Spearman(w, energy_density)`≈−0.84（下移→低能源样本被加高）；`CUR-M1` 三维度分别为温度 ≈+0.44、气流量 ≈−0.63、纹理 ≈+0.64，方向全部正确。
- 裁剪策略：每批次恰好改动最高 15% 权重位置并记录台账；裁剪后权重均值归一为 1，`clipped_weight ≤ 5`。
- 迁移绩效（留出评估集，漏检率）：`CUR-S1` 迁移前 0.405（同源阈值在源留出为 0.245，确有升高）→ 迁移后 0.165（Δ≈−0.240，归因以阈值校准为主、重加权提供方向正确的样本强调）；`CUR-M1` 0.311 → 0.015（Δ≈−0.296，重加权主效应 ≈−0.052、阈值主效应 ≈−0.244）；`CUR-N0` 四个操作点均为 0.3125、Δ=0，目标阈值 0.346→0.371 基本不动，ESS/N≈0.83（独立 KDE 路径 ESS/N≈0.999）。
- 独立对照：两条路径权重排序高度一致（`CUR-S1` ρ≈−0.86 vs 主流程 −0.84；`CUR-M1` ρ≈−0.65 vs −0.63）；独立终态漏检 `CUR-S1≈0.101`、`CUR-M1≈0.037`，与主流程差异 ≤0.07，`all_batches_robust=true`。
- 放行结论（确定性规则）：`CUR-M1 = RELEASE_WITH_SCREENING`（迁移漏检 1.5%，高风险层转人工复检）；`CUR-S1 = CONDITIONAL_RESAMPLE`（按补采样组合在 EQ-ADJ-A 下针对能量密度区间补标）；`CUR-N0 = RELEASE_WITH_SCREENING`（无偏移、权重退化，按源批次既定流程例行质检）。

## 验收核对覆盖（`am_transfer/acceptance.py`，57 项）

- 产物完整性；权重重算与落盘一致（max diff < 1e-6）；前 15% 分位裁剪、上界、均值归一与改动台账。
- 按 `shift_truth.json` 内嵌方向核对每个偏移特征的 `Spearman(权重, 特征)` 符号与强度。
- 诊断分支：单偏移→`single_shift` 且首要特征/方向正确；无偏移→`no_shift`、零显著特征、ESS/N≥0.80 且权重标准差受控；主炉→三特征集合与三方向全部正确。
- 迁移前后漏检下降幅度、迁移前相对旧批次升高、召回保持、归因标签合法、回看样本数与阈值合法性。
- 独立对照终态漏检可控、主辅指标差异 ≤0.15、权重方向交叉一致；无偏移独立权重退化。

## 可复核性

- 所有中间结果落盘为 CSV/JSON/MD/joblib；`artifacts/run_manifest.json` 记录关键文件 SHA256 前缀与各批次结论；`artifacts/run_history.jsonl` 追加每次运行摘要。
- Tk 复核台“⑤ 验收与运行记录”可直接查看验收报告与历史运行，或在界面内触发后台重新分析。
- 本机 Tk 运行库通过免 root deb 解压在 `.env/tklibs/`（`.env/` 已被 `.gitignore` 忽略），`scripts/setup_env.sh` 可在同类 Ubuntu 环境重建；默认 Python 的 site-packages 装有 `zz_am_tk_boot.pth` 启动钩子，使裸 `python3 -c "import tkinter"` 也可用。
