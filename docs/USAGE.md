# 离线 PQ 倒排检索内核使用说明

本项目面向借展藏品外观特征的离线近似近邻核对，仅依赖本机 Python 与 NumPy，不访问网络或外部特征库。所有样本、码本、检索顺序和归因结果均由固定种子确定性生成。

## 1. 环境准备

```bash
python3 -m pip install -r requirements.txt
# 或创建仓库内虚拟环境并安装依赖
bash scripts/setup_env.sh
```

已验证环境：Python 3.14、NumPy 2.5.5。运行期不需要 pytest 或其他第三方包；测试使用标准库 `unittest`。

## 2. 一键验收

```bash
bash scripts/run_acceptance.sh
```

该脚本依次执行：

1. `python3 -m unittest discover -s tests -v`
2. 运行默认待复核批次 `configs/default.json`
3. 运行码本 v2 对照批次 `configs/codebook_v2.json`
4. 不重新编码，仅用新阈值重算 v2 判定
5. 对比两个批次的码字与桶分组变化
6. 固定种子二次运行，核对码本、桶分布、近似结果和重载一致性
7. 运行 `scripts/validate_artifacts.py`，从持久化样本独立重算召回与距离并核对桶不变量、归因覆盖和对比报告

验收报告写入 `outputs/acceptance_report.json`，其中所有 `checks.*` 均为 `true` 时 `status=passed`。

也可以单独运行产物交叉校验：

```bash
python3 scripts/validate_artifacts.py
```

## 3. 常用命令

```bash
# 生成本地确定性样本
python3 run_retrieval.py --config configs/default.json generate

# 运行完整流水线并持久化批次
python3 run_retrieval.py --config configs/default.json run

# 修改阈值后只重算比对判定，不重新训练码本或编码
python3 run_retrieval.py compare \
  --batch loan_batch_20261207 \
  --recall-threshold 0.95 \
  --relative-error-threshold 0.20

# 载入批次，还原码本形状、桶分布和评估摘要
python3 run_retrieval.py load --batch loan_batch_20261207

# 对比两个批次的同一藏品码字差异和桶分组变化
python3 run_retrieval.py compare-batches \
  --old loan_batch_20261207 \
  --new loan_batch_20261207_codebook_v2

# 固定种子确定性与重载核验
python3 run_retrieval.py --config configs/default.json verify

# 回归测试
python3 -m unittest discover -s tests -v
```

注意：`--config` 放在子命令前后均可，下面示例统一放在子命令前；`compare`、`load`、`compare-batches` 使用 `--batch/--old/--new` 指定已持久化批次。

## 4. 样本生成器

`pq_retrieval/generator.py` 提供 `generate_sample(config)`：

- 固定 `sample_seed`，使用 `numpy.random.default_rng`。
- 生成层级结构：`分组中心 -> 局部外观锚点 -> 藏品向量`。
- 每条查询从均匀散布的库内源藏品生成低/中噪声变体。
- 输出库向量、查询向量、藏品 ID、分组标注、局部锚点标注、主真值藏品和同锚点真值集合。
- 可通过 `dimension`、`library_size`、`query_count`、`noise_scale`、`query_noise_factor`、`group_count` 等参数构造不同难度样本。
- 样本保存为 NPZ + manifest JSON，`load_sample()` 可完整还原真值列表。

默认样本路径为 `data/generated/pq_appearance_sample.npz`。

## 5. PQ 与倒排索引

配置项 `segments=M` 将 `D` 维向量按连续维度切成 `M` 个等宽段，段宽 `W=D/M`。若 `D % M != 0`，立即抛出业务错误 `E_DIM_NOT_DIVISIBLE`，错误详情包含维度、段数和余数，CLI 返回退出码 2。

每个段使用独立固定种子初始化 `K=codebook_size` 个码本向量，从该段库内样本中无重复抽取初始码字，然后执行确定性 Lloyd K-Means；空簇用当前最远样本重置。输出：

- `outputs/<batch>/codebooks.json` 与 `codebooks.npz`：每段码本和迭代信息。
- `outputs/<batch>/codebooks.csv`：长表码本，包含每个码字的各维值。
- `outputs/<batch>/vector_codes.csv`：每个藏品各段码字编号、逐段平方重构误差和总重构误差。
- `outputs/<batch>/reconstructed_vectors.csv`：库向量的逐维 PQ 重构向量。
- `outputs/<batch>/query_quantization.csv` 与 `query_reconstructed_vectors.csv`：查询向量的各段码字、段误差和逐维重构向量。
- `kernel_state.npz`：码本、库/查询编码、重构向量、误差和精确距离矩阵。

桶键是完整码字元组 `(c_0,...,c_{M-1})`。`buckets.json` 记录每个桶的 `bucket_id`、键、桶内向量编号和藏品 ID；同一桶内所有向量的各段码字完全一致。`code_combo_conflicts.json` 显式审计元组键和 base-K 紧凑整数编码的冲突；权威元组键下冲突数为 0 时，`merged_different_code_combo_groups` 为空列表。

`bucket_statistics.json` 同时给出：

- 非空桶数、桶大小分布、均值/中位数/极值。
- 理论组合数 `K^M`、完整笛卡尔空间中的空桶数和空桶占比。

## 6. 探针扩展与候选检索

每个查询先计算每个段到该段全部码字的平方距离表 `Q[m,k]`，并得到查询最近码字。系统支持两种跨桶规则：

- `hamming_adc_bucket_scan`（默认）：扫描全部已存在桶，保留与查询最近码字组合的汉明不同段数不超过 `probe_segments` 的桶；按桶级非对称距离
  `ADC(key)=Σ_m Q[m,key[m]]`
  升序排序，取前 `probe_bucket_limit` 个桶（`0` 表示不限制）。
- `hamming_top_codewords`：对每段取查询距离表前 `probe_codewords_per_segment` 个码字，枚举变化段数不超过 `probe_segments` 的组合并查桶。

候选记录包含查询/藏品编号、命中桶键与桶 ID、ADC 近似距离、逐段距离、码字不一致段和探针路径。候选汇集后，系统对原始未量化特征精确计算平方 L2 距离，按 `(距离, 藏品编号)` 稳定排序，截取 `top_k`；并列距离按藏品编号升序。`query_neighbors.csv` 是截断后的 Top 近邻，`continuation_candidates.csv` 和 `approx_results.json` 保留截断位置之后的全部候选，扩展参数时可直接复用已编码数据。

若探针没有汇集到任何候选，不返回空列表了事，而是在该查询结果中写入 `E_EMPTY_PROBE_CANDIDATES` 诊断，包含探针参数、生成/命中桶数、最近的已存在桶、汉明差异和建议动作；默认批次的 `QRY_000014` 即触发该诊断。

## 7. 评估与阈值

精确全量检索作为基准，输出：

- `recall_at_k = |A_k ∩ E_k| / k`，其中 `A_k` 是精确重排后的近似 Top-k，`E_k` 是全量精确 Top-k。
- `query_hit_rate`：至少命中一个精确 Top-k 的查询比例。
- `micro_recall_at_k` 与逐查询召回。
- `distance_relative_error`：对每个精确 Top-k 向量，用其库编码计算 PQ 非对称 L2 距离，与原始特征精确 L2 距离比较；逐查询取均值。另保留最大值、返回候选 PQ 误差和排名对齐距离差。
- 生成器内嵌主真值和同锚点真值集合的命中率/精度。
- 超差判定：`recall_at_k < recall_threshold` 或 `distance_relative_error > relative_error_threshold`。

`evaluation.json` 和 `query_metrics.csv` 保存逐查询原始指标与判定。`compare` 命令只读取持久化指标并重算阈值结论，写入 `evaluation_threshold_recompute.json`，不会重新生成样本、训练码本或编码。

## 8. 段级归因

`attribution.json` 与 `segment_attribution.csv` 对每个超差查询输出：

- 缺失的精确 Top-k、高 PQ 距离误差向量、跨截断的 ADC/精确排名倒挂示例。
- 每个段在受影响向量上的重构平方误差分布（count/mean/median/p90/p95/max/min）。
- 每段 ADC 段距离与精确段距离的偏差、目标码字在查询距离表中的排名。
- 缺失目标桶相对探针半径、码字范围和桶限额的可达性。
- 成因标签：
  - `candidate_expansion_insufficient`：目标桶因探针段数、每段码字范围或桶选择限额未被汇集。
  - `quantization_error_excessive`：PQ 距离误差超过阈值或段重构误差/段距离偏差过大。
  - `adc_ranking_inversion_risk`：ADC 排序与精确排序在 Top-k 截断附近倒挂；精确重排已修正最终列表，但保留风险证据。
- 建议记录：增大 `probe_segments`、`probe_codewords_per_segment` 或 `probe_bucket_limit`（无需重新编码）；或按维度整除关系建议下一个 `segments` 值并提示需要重训码本。

默认批次的固定种子复现结果为：平均召回 `0.890625`、查询命中率 `0.984375`、平均距离相对误差 `0.400761`；在 `recall_threshold=0.90`、`relative_error_threshold=0.35` 下有 43 个超差查询，其中 10 个召回阈值失败、41 个距离阈值失败、8 个同时失败，并识别出 19 个查询存在候选扩展不足证据。

码本 v2（`D=48,M=12,K=32,P=8,L=256`，相同样本种子与生成参数）复现结果为：召回 `1.0`、Top-1 精确匹配 `1.0`、内嵌真值 Top10 精度 `1.0`、平均距离相对误差 `0.174603`；在相同 `0.35` 距离阈值下仅剩 `QRY_000061` 超差，将阈值热重算为 `0.40` 后整批可用于复核。

## 9. 持久化与批次回看

每个批次目录 `outputs/<batch_id>/` 保存配置、样本、码本、倒排桶、候选、近邻、精确基准、评估、归因、CSV/JSONL 和 `batch_manifest.json`。`outputs/batch_index.json` 汇总所有批次。

`load --batch <id>` 可还原 `Config`、样本、码本数组、查询距离表、倒排桶和评估/归因报告。`compare-batches` 对两个批次中的同一藏品 ID 输出：

- 前后码字组合和逐段码字差异（段索引、旧码、新码、维度范围）。
- 前后桶 ID/桶键/桶大小与 `group_changed`。
- 样本特征是否完全一致、变化藏品数、逐段变化计数和桶分布对比。

示例报告：`outputs/batch_comparisons/loan_batch_20261207__vs__loan_batch_20261207_codebook_v2.json`。

## 10. 主要代码结构

- `pq_retrieval/config.py`：配置、校验、业务错误关联。
- `pq_retrieval/generator.py`：确定性分层样本与内嵌真值。
- `pq_retrieval/quantization.py`：分段、K-Means 码本、编码、重构和距离表。
- `pq_retrieval/index.py`：完整码字组合倒排桶、统计和冲突审计。
- `pq_retrieval/search.py`：探针规划、跨桶候选、精确检索与重排。
- `pq_retrieval/evaluate.py`：召回、距离误差、真值和阈值重算。
- `pq_retrieval/attribution.py`：段级归因和调整建议。
- `pq_retrieval/store.py`：批次持久化、载入和批次对比。
- `pq_retrieval/pipeline.py`：端到端编排与确定性验收。
- `pq_retrieval/cli.py`、`run_retrieval.py`：命令行入口。
- `tests/test_pq_kernel.py`：10 个标准库 `unittest` 回归测试。
