# 连片农田土壤台账空间分析管线（GSB soil-pipeline）

从采样点坐标表、层位描述表、实验测量表与邻接关系表出发，构建带距离权重的
空间邻接图，完成谱聚类土壤类别划分、置换特征选择、复合核高斯过程不确定性
预测、空间矛盾/高不确定异常识别与优先补采区域圈定，并把结果持久化到 SQLite。

全部计算离线完成，仅依赖 NumPy / SciPy / scikit-learn 与 Python 标准库
（`sqlite3`、`csv`、`json`、`argparse`）。

## 1. 环境准备

```bash
bash setup_env.sh          # 已安装依赖时直接校验；缺失时用 pip install -r requirements.txt
python3 -c "import numpy, scipy, sklearn, sqlite3; print('ok')"
```

要求 Python 3.10+（验证环境为 Python 3.14 + NumPy 2.5 + SciPy 1.18 +
scikit-learn 1.9，SQLite 3.46）。

## 2. 快速开始

```bash
./run_pipeline.py            # 等价于 all：生成确定性台账 -> 全量分析 -> 五项验收
python3 run_pipeline.py generate   # 生成 data/ledger 与 data/truth
python3 run_pipeline.py run       # 读取台账，结果写入 output/
python3 run_pipeline.py accept    # 验收检查并写出 output/acceptance_report.json
python3 run_pipeline.py query S009 # 按编号回查簇依据、GP 明细、异常与邻接
python3 -m pytest tests/ -q       # 内置测试
```

入口自动以 `run_pipeline.py` 所在目录为仓库根目录解析配置中的相对路径，
因此在任意工作目录调用均可复现同一结果。

## 3. 输入台账格式

默认读取 `configs/seed_config.json` 的 `paths.ledger_dir`（`data/ledger/`）：

| 文件 | 关键列 | 说明 |
| --- | --- | --- |
| `coordinates.csv` | `sample_id, x_m, y_m` | 坐标（米），校验配置中的数值范围 |
| `horizons.csv` | `sample_id, horizon_description` | 层位描述，空值判为装载错误 |
| `measurements.csv` | `sample_id` + 5 项性质 | `organic_matter_gkg`、`ph_h2o`、`total_nitrogen_gkg`、`available_phosphorus_mgkg`、`clay_pct` |
| `adjacency.csv` | `edge_id, sample_id_a, sample_id_b` | 邻接两端必须在坐标表登记、不得自环 |

表头接受中英文别名（如 `采样点编号`、`层位描述`、`有机质`、`邻接点a`，
见 `soil_pipeline/ledger_loader.py` 的 `HEADER_ALIASES`），读取兼容 BOM。

装载按 `sample_id` 对齐三张表，输出 `output/load_errors.csv`
（含 `severity/table/source_file/record_key/field_path/code/message/raw_value`）
与 `output/load_report.json`；通过校验的点位写入 `output/valid_samples.csv`。

随仓库附带的台账由确定性生成器产出：43 个登记编号、40 个有效点，保留
7 条错误 + 1 条警告：S041 空层位、S042 坐标越界、S043 缺 Y 且缺两张表行、
E9001 端点 S999 未登记、E9002 端点为空、E9003 引用未通过校验的缺陷点。

## 4. 方法与模块

- `soil_pipeline/generator.py`：固定种子 `20261207` 的生成器。真值含 4 个
  空间簇：17 点连续土链 `S001-S017`（性质沿链平滑渐变，传统非空间聚类在
  S009-S010 处把链切断；S009 有机质录入值被植入约 8.8 倍的小数/单位错误）、
  11 点西部高有机质草甸片区 `S018-S028`、11 点东部 pH 系统性偏移石灰性片区
  `S029-S039`、1 个无登记邻接的孤立极端点 `S040`。同配置文件字节级可复现；
  真值写 `data/truth/truth.csv`（仅验收使用，管线不读取）。
- `soil_pipeline/graph.py`：由有效邻接边构建无向图，边权
  `w=exp(-(d/σ)²)`，`σ` 取登记边距离中位数；计算归一化拉普拉斯
  `L_sym=I-D^{-1/2}WD^{-1/2}`（零度点对角置 0）与特征分解；输出全局谱嵌入
  `spec_e*`、跳过零特征值的非平凡嵌入 `nontriv_e*`、各分量独立局部嵌入
  `local_e*`、连通分量划分与跨分量不可比标记；另做几何邻接审计
  `geometry_audit.csv` 并识别简单长路径土链。
- `soil_pipeline/clustering.py`：候选 k=2..6 取前 k 个拉普拉斯特征向量做
  Ng-Jordan-Weiss 行归一化后 KMeans（固定种子、`n_init=25`）；以轮廓系数
  归一化与簇内平方和曲线肘部强度联合打分选 k（本配置稳定选 k=4）。输出
  `k_selection.csv`、`clustering_results.csv`、`cluster_centers.csv`、
  `cluster_profiles.json`；并以仅用标准化性质的传统 KMeans(k=4) 为基线，沿
  识别出的土链路径逐条边核对切分，输出 `chain_break_evidence.csv` 与
  `chain_break_summary.json`。
- `soil_pipeline/features.py`：以聚类标签为目标训练
  `StandardScaler + LogisticRegression`，用 `permutation_importance`
  （50 次重复、固定种子、accuracy）计算置换重要性，辅以 ANOVA F 与皮尔逊相关；
  输出 `feature_importance.csv` 与 `feature_selection.json`（贡献排序、选中
  清单、每条剔除理由）。
- `soil_pipeline/gpr.py`：逐项性质拟合复合核 GP：
  `K = amp_s²·RBF(坐标; ell_s) + amp_a²·RBF(其他性质; ell_a) + (noise_var+jitter)I`。
  超参数在对数空间以 3 个确定性起点做 L-BFGS-B 边际似然优化；对每点做留一法
  （LOO）预测，输出 `gp_predictions.csv`（均值、方差、标准差、95% CI）；
  方差显著增大时写 `variance_spikes.csv` 并记录核参数与图邻域样本量；参数与
  标准化常数落盘 `gp_kernel_params.json` 供独立复算。
- `soil_pipeline/anomalies.py`：每点构建“登记图邻居 + 坐标最近邻兜底”邻域，
  计算加权邻域期望、邻域 z、GP LOO 残差 z 与全局稳健边差 z；标记
  `spatial_mismatch` 与 `uncertainty_high` 两类异常，证据 JSON 含相邻点差异与
  建议补采半径；按异常点坐标连通分组生成 `priority_regions.csv`。
- `soil_pipeline/storage.py`：结果写入 `output/soil_pipeline.sqlite`（16 张表）；
  `query` 子命令按编号回查簇归属依据、到各簇中心距离、5 性质预测/CI、方差诊断、
  异常证据、邻接边与装载问题；数据库落盘后新进程回查一致。
- `soil_pipeline/acceptance.py`：五项验收并写 `output/acceptance_report.json`，
  任一失败时 `accept`/`all` 返回非零退出码。

## 5. 输出文件（`output/`）

- 装载：`load_errors.csv`、`load_report.json`、`valid_samples.csv`
- 图与嵌入：`graph_edges.csv`、`graph_components.csv`、`embeddings.csv`、`geometry_audit.csv`
- 聚类：`k_selection.csv`、`clustering_results.csv`、`cluster_centers.csv`、
  `cluster_profiles.json`、`chain_break_evidence.csv`、`chain_break_summary.json`
- 特征：`feature_importance.csv`、`feature_selection.json`
- GP：`gp_predictions.csv`（40 点 × 5 性质 = 200 行）、`gp_kernel_params.json/.csv`、
  `variance_spikes.csv`、`neighbor_stats.csv`
- 异常与补采：`anomalies.csv`、`priority_regions.csv`
- 持久化与总览：`soil_pipeline.sqlite`、`pipeline_summary.json`、`acceptance_report.json`

## 6. 验收结果（种子 20261207）

`python3 run_pipeline.py accept` 五项检查全部通过：

1. 与 `data/truth/truth.csv` 真实标签匈牙利匹配，纯度 1.0000、ARI 1.0000；
   17 个连续土链点全部同簇。
2. S009 标记 `spatial_mismatch`（有机质实测 4.0 vs 邻域期望约 35.6，边差 z≈14.6）；
   S040 标记 `uncertainty_high`（LOO 方差达中位数 8–57 倍、图邻域度 0）；
   两个优先区域分别覆盖土链矛盾段与孤立点；空间聚类链上断裂 0 处，传统聚类在
   E0009（S009–S010）断链 1 处。
3. 独立 NumPy Cholesky GP 按落盘参数复算全部 200 个 LOO 均值、方差与 CI，
   最大均值/CI 端点差约 5e-7。
4. SQLite 中 S009/S040 的簇依据、预测明细、异常证据齐全；重开数据库回查一致。
5. 生成器重跑台账字节一致；两次管线重跑的聚类/特征/异常/k 表 CSV 完全一致，
   GP 预测数值差为 0。

内置测试：`python3 -m pytest tests/ -q`。
