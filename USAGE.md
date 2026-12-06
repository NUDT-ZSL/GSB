# 滑雪动作核对比分析流水线 · 使用说明

面向滑雪训练基地生物力学分析场景：用固定种子生成带「动作类别 × 档位」真值的高维关节角度序列与测力台特征，
在统一分层交叉验证下比较线性核、多项式核、RBF 核的相似度矩阵与判别准确率，按准确率与折间稳定性选核，
输出逐样本近邻证据、误判根因清单、结构敏感性对照，并全部写入本机 SQLite。

## 1. 环境准备

- Python 3.10+（开发验证环境为 Python 3.14 + NumPy 2.5 + scikit-learn 1.9，另含 scipy）
- 仅需第三方依赖 `numpy`、`scikit-learn`；数据库使用标准库 `sqlite3`，无需外部服务

```bash
python3 -m pip install -r requirements.txt
```

当前 WSL Ubuntu 环境的 `python3` 已预装上述依赖，可直接运行。

## 2. 一键运行

```bash
python3 run_analysis.py            # 读取 config.json，跑主数据 + 两组构造对照
# 或
./run.sh
```

常用配置覆盖（不改文件即可做配置变更，每次运行生成新批次，不覆盖历史）：

```bash
python3 run_analysis.py --set n_samples=480
python3 run_analysis.py --set seed=20261208 --set n_features=160
python3 run_analysis.py --set action_proportions='{"turn":0.5,"emergency_stop":0.25,"downhill":0.25}'
python3 run_analysis.py --no-synthetic            # 只跑主生物力学数据
python3 run_analysis.py --db /tmp/another.db       # 指定数据库
```

固定种子与全部参数集中在 `config.json`：`seed`、`n_samples`、`n_features`、
`action_proportions`、`grade_proportion`、关节/时序/测力块维度、`cv_splits`、`knn_k`、
`pca_components`、`accuracy_tie_threshold`、核参数网格、构造集规模等。

## 3. 代码结构

| 路径 | 职责 |
| --- | --- |
| `run_analysis.py` | 程序入口：配置加载/覆盖、生成三个数据集、执行流水线、写报告 |
| `query_db.py` | 批次查询与选定核重放 CLI |
| `verify_acceptance.py` | 独立验收：真值复现、变换重建、相似度重算、准确率/选核复核 |
| `config.json` | 固定种子与可调配置 |
| `ski_biomech/config.py` | 配置数据类、批次 ID 与配置哈希 |
| `ski_biomech/generator.py` | 主数据生成器（三类动作模板 + 合格/需改进档位机制）与线性/非线性构造集 |
| `ski_biomech/transforms.py` | 折内 `StandardScaler` + `PCA` 拟合与统计量重建 |
| `ski_biomech/kernels.py` | 三种核矩阵、训练折尺度自适应参数、top-k 加权投票 |
| `ski_biomech/selection.py` | 族内参数冠军与全局选核规则（准确率 + 折标准差 + 阈值平局） |
| `ski_biomech/diagnosis.py` | 误判根因分类（结构难分 / 核边界偏移）与教练关注样本选取 |
| `ski_biomech/pipeline.py` | 统一分层 CV、网格评估、证据/误判落库、选定核全量重放配置 |
| `ski_biomech/database.py` | SQLite schema 与追加式读写接口 |
| `ski_biomech/report.py` | 中文 Markdown 报告与 CSV 导出 |
| `ski_biomech/replay.py` | 加载选定核配置对新样本外推评分 |

## 4. 方法要点（与业务要求逐条对应）

1. **数据生成**：主数据 360 样本 × 120 维（8 关节 × 10 时序点的角度块 80 维 + 40 维测力台特征），
   三类动作按 `action_proportions` 分配，每类内合格/需改进两档；急停的「浅屈 / 晚制动 / 左右时序失同步 /
   轻度」四种需改进模式构成非线性边界，转向模板自带强左右不对称，滑降含蹲姿损失与晃动；另注入 6% 高噪声
   歧义样本。每个样本的动作、档位与来源配置内嵌于样本矩阵 npz 与 `samples` 表。
2. **防泄漏变换**：每一折仅用训练折拟合标准化与 PCA（确定性 full SVD），验证折只投影；
   各折均值/尺度/PCA 载荷保存在 `results/artifacts/<batch>/matrices/fold_<k>.npz`，
   `verify_acceptance.py` 可从原始特征重建并逐值核对（误差为 0）。
3. **统一划分与核矩阵**：按 `动作类别|档位` 六层做 `StratifiedKFold`（固定种子，5 折），
   同一批次所有核/参数共用划分；对线性、多项式（degree 2/3）、RBF（gamma 三档尺度）计算
   验证→训练相似度，并为三个族冠军保存训练-训练相似度矩阵 `Ktrain_*` 与 `Kval_*`。
   判别采用核相似度 top-5 加权投票（类别得分=同类近邻相似度之和），同时保留票数分布供解释。
4. **选核规则**：族内先按汇总综合准确率（类别/档位准确率均值）选参数冠军、折标准差作次级排序；
   三个族冠军再按汇总综合准确率排序，若与最优差距小于 `accuracy_tie_threshold=0.02`，
   则在决胜池中优先折间标准差更小者，再比档位准确率与核复杂度（线性<多项式<RBF）。
   选定核的类型、参数、k、PCA 维数与全量样本重拟合的标准化/PCA 统计量写入 `selected_config` 表与
   `results/artifacts/<batch>/reference/<batch>_reference.npz`，可用 `query_db.py replay` 重放。
5. **逐样本证据**：`neighbor_evidence` 表对每个验证样本、每个核冠军保存 top-5 近邻编号、
   相似度、近邻动作与档位；相似度可用保存的 PCA 样本矩阵与核参数独立重算，验收脚本逐行比对一致。
6. **误判与诊断**：`misclassifications` 表保存每个核的全部错误样本，含近邻构成、档位/动作分布、
   核无关欧氏邻域分布、三核共识与根因（`intrinsic_structure_hard` 三核皆错且邻域混杂；
   `kernel_boundary_shift` 其他核能正确判别）；主报告按「动作类别/档位」分组并逐条解释。
7. **结构敏感性对照**：另跑两个 240 样本的 4 维构造集——线性可分（线性超平面档位 + 三个线性动作簇）
   与强非线性（同心双环档位 + 三个动作簇），走完全相同流程。固定种子下结论随结构改变：
   线性集所有核满分、平局按复杂度选中 `linear:default`；环形集线性档位仅约 56%、RBF 约 97%，选中 `rbf:g0.2`。
8. **批次持久化**：SQLite 库 `results/biomech_kernels.db` 含 `batches / samples / cv_splits /
   kernel_accuracy / kernel_selection / predictions / neighbor_evidence / misclassifications /
   selected_config / replay_checks` 共 10 张表；批次 ID 含 UTC 时间戳与配置哈希，全部记录追加写入，
   改配置重跑只新增批次。

## 5. 查询回看

```bash
python3 query_db.py batches
python3 query_db.py accuracy <batch_id>
python3 query_db.py evidence <batch_id> --sample BIO-00325
python3 query_db.py evidence <batch_id> --sample BIO-00325 --config rbf:g0.2
python3 query_db.py misclass <batch_id> --group
python3 query_db.py replay <batch_id> --demo
```

报告与 CSV：

- 总报告：`results/reports/kernel_comparison_report.md`
- 每批次详细报告：`results/reports/<batch_id>_report.md`
- 准确率/证据/误判 CSV：`results/reports/csv/<batch_id>_*.csv`

## 6. 本次固定种子运行的主要结论

| 数据集 | 选定核 | 类别准确率 | 档位准确率 | 折综合标准差 |
| --- | --- | ---: | ---: | ---: |
| 主生物力学数据（360×120） | RBF `rbf:g0.2` | 100.00% | 96.94% | 0.0068 |
| 线性可分构造集（240×4） | 线性 `linear:default` | 100.00% | 100.00% | 0.0000 |
| 强非线性同心环构造集（240×4） | RBF `rbf:g0.2` | 100.00% | 97.08% | 0.0083 |

- 主数据上线性/多项式核档位准确率均为 84.44%（56 个档位错误，多为转向合格样本被线性内积的
  范数/大方差主成分带偏），RBF 为 96.94%（11 个错误：4 个结构难分、7 个核边界偏移），
  汇总综合差距 0.0625 > 阈值 0.02，RBF 客观胜出，与分析员的经验选择一致。
- 教练关注的急停样本 `BIO-00325`（真值急停/需改进）在 RBF 下的 5 个近邻全部为
  急停/需改进（`BIO-00278` 0.9762、`BIO-00035` 0.9581、`BIO-00265` 0.9475、
  `BIO-00355` 0.9439、`BIO-00027` 0.9405），证据可重算复核。
- 新鲜同分布样本重放自检 12 个：动作 12/12、档位 11/12。

## 7. 验收

```bash
python3 verify_acceptance.py
```

该脚本对库中每个批次执行 110 项检查（含固定种子重生成逐元素一致、PCA 矩阵从原始特征与折统计量
零误差重建、全部近邻相似度用内联核公式重算一致、准确率/选核规则复核、误判条数与重放证据复算），
全部通过时退出码为 0。
