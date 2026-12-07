# 精密光学干涉测量样本构建与口径版本对齐

本仓库提供一个完全离线运行的 Python 3 组件，用于把干涉仪逐工序测量记录整理成可追溯的
训练样本，并在条纹特征口径（CAL-1.0 → CAL-2.0）局部升级后完成依赖感知重算、留出集
评估、一致性审计、SQLite 批次留档和历史批次回读。

组件只依赖 Python 标准库和 NumPy，不需要数据库服务、网络、账号或外部模型。所有时间戳、
随机数据、评估模型和 SQLite 写入时间都由固定种子或固定分析时刻推导，保证同机重跑可逐字段
一致。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 -m interferometry all --data-dir data --out-dir outputs --run-id RUN-MAIN
python3 -m unittest discover -s tests -v
```

也可以分开执行：

```bash
python3 -m interferometry generate --seed 20261208 --data-dir data
python3 -m interferometry build --data-dir data --out-dir outputs --run-id RUN-MAIN
python3 -m interferometry reproduce --seed 20261208 --out-dir outputs
python3 -m interferometry read-batch \
  --db outputs/interferometry.sqlite \
  --current-versions data/calibration_versions_updated.json \
  --output outputs/history_readback.json
python3 -m interferometry db-inventory --db outputs/interferometry.sqlite
```

## 固定种子与内嵌验收用例

默认种子为 `20261208`，生成器内嵌以下数据，供去重、口径范围和可复现性独立核对：

| 项目 | 数量/范围 |
| --- | --- |
| 工件数 | 30（`WP-01` 至 `WP-30`） |
| 工序 | 粗磨、精磨、抛光，共 90 个“工件/工序”键 |
| 原始测量记录 | 103 |
| 相位序列与条纹密度完全相同的重复记录 | 6 |
| 被后续不同签名有效测量替代的旧记录 | 4 |
| 作废测量记录 | 3 |
| 规范化有效样本 | 90 |
| CAL-2.0 局部升级范围 | 10 个工件：`WP-02/05/08/11/14/17/20/24/27/30` |
| 固定留出工件 | `WP-24` 至 `WP-30`，共 7 个工件、21 个测试样本 |
| 构造的晚标签样本 | 3 个（`WP-03` 精磨、`WP-11` 抛光、`WP-19` 粗磨） |
| 构造的混合历史池异常 | 1 个作废样本、1 个同键双口径样本对、1 个重复样本 |

生成器清单 `data/generator_manifest.json` 同时记录这些内嵌用例的测量号、样本号、期望计数
和各数据文件哈希。

## 业务规则

### 1. 工件/工序归并与去重

- 以 `(workpiece_id, process_stage)` 为一个样本键，按测量时间排序。
- `status=voided` 的记录先排除，裁决为 `EXCLUDE_VOIDED`，保留作废理由用于追溯。
- 同一键内 `phase_signature` 相同（相位序列与条纹密度一致）的多条有效记录只保留最早一条；
  后续同签名记录裁决为 `EXCLUDE_SAME_SIGNATURE_DUPLICATE`。
- 同一键若存在不同签名的后续有效复测，则较晚的有效复测替代较早候选，旧候选裁决为
  `EXCLUDE_SUPERSEDED_BY_LATER_MEASUREMENT`。
- 最终每个工件/工序键恰好一个有效样本，共 90 条。每条样本通过 `measurement_id`、
  `phase_signature` 和 `sequence_no` 回溯原始记录。

### 2. 特征快照与口径归属

CAL-1.0 的四个特征定义如下，参数逐项写入绑定表：

| 特征 | 方法 | 参数/公式 |
| --- | --- | --- |
| `phase_mean` | `arithmetic_mean` | 相位序列算术均值 |
| `fringe_contrast` | `robust_peak_to_peak_ratio` | `(P95-P5)/(P95+P5)` |
| `local_slope_rms` | `smoothed_first_difference_rms` | `sqrt(mean(diff(moving_average(phase, 5))^2))` |
| `fringe_density` | `recorded_fringe_density` | 直接采用记录中的条纹密度 |

CAL-2.0 仅替换 `local_slope_rms`，新增二阶差分项：

```text
sqrt(mean(diff(moving_average(phase, 5))^2)
     + 0.45 * mean(diff2(phase)^2))
```

基础快照在“测量时刻”写入，绑定行记录 `calibration_version`、`method`、`params_json`、
`dependency_inputs`、`snapshot_at`、`measurement_id` 和 `phase_signature`。基础快照写入后
不再修改，升级只生成新的特征修订。

### 3. 依赖感知的局部重算

- 版本适用性同时由 `effective_at` 和 `scope` 决定；CAL-2.0 只对 10 个列入范围的工件生效，
  其余工件继续使用 CAL-1.0。
- 对比 CAL-1.0/CAL-2.0 的特征规格哈希后，只有 `local_slope_rms` 的依赖发生变化。
- 受影响样本只重算 `local_slope_rms`，其相位均值、对比度、条纹密度以及全部未受影响工件的
  特征均直接复用原绑定。
- 30 个受影响样本各重算 1 个特征列，共 30 条重算差异；330 条特征绑定被复用；360 条基础
  绑定行全部保持不可变（`base_rows_mutated=0`）。
- 同一受影响样本的不同特征可以分别绑定 CAL-1.0 和 CAL-2.0，这是依赖隔离后的正常状态；
  审计只在“同一特征出现多个 active 版本”或“同一工件/工序存在多个 active 样本修订”时
  判定双口径异常，避免把按列重算误报成整样本双口径。

### 4. 留出集评估

- 工件级固定留出：`WP-24` 至 `WP-30`，测试集 21 个样本；训练集 69 个样本。
- 对 CAL-1.0 全量旧口径和“CAL-2.0 局部生效”的新口径分别训练同一个确定性 L2 逻辑回归。
- 输出准确率、精确率、召回率、F1、混淆矩阵、误判样本/工件，以及每条样本的
  `intercept + Σ feature_contribution` 得分分解。
- 对齐报告找出旧/新预测翻转的受影响留出样本，并给出精度变化归因。

当前固定种子的结果：

| 口径 | 留出集准确率 |
| --- | --- |
| CAL-1.0（全量旧口径） | `0.380952381` |
| 新口径（CAL-2.0 局部生效） | `0.5238095238` |
| 变化 | `+0.1428571428` |

3 个测试样本由错判变为正确：`SMP-WP-24-R`、`SMP-WP-26-R`、`SMP-WP-30-R`；其中
`SMP-WP-24-R` 和 `SMP-WP-30-R` 是受口径升级影响的样本。当前评估因 3 条晚标签异常被标记为
`provisional_until_current_pool_anomalies_are_resolved`。

一致性审计当前输出 6 条异常：3 条 `LABEL_AFTER_SNAPSHOT`、1 条
`VOIDED_MEASUREMENT_IN_POOL`、1 条 `DUAL_ACTIVE_CALIBRATION_FEATURES` 和 1 条
`DUPLICATE_MEASUREMENT_IN_POOL`，每条均带处置建议。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `data/measurements.json` | 固定种子生成的 103 条原始测量记录 |
| `data/calibration_versions.json` | CAL-1.0 与局部 CAL-2.0 版本表 |
| `data/calibration_versions_updated.json` | 增加 CAL-2.1 的更新版本表，用于回读过期结论 |
| `data/legacy_pool.json` | 构造的混合历史池，包含作废、重复和双口径异常 |
| `data/generator_manifest.json` | 内嵌用例、期望计数和文件哈希 |
| `outputs/normalized_samples.csv/json` | 规范化样本清单与去重摘要 |
| `outputs/dedup_decisions.csv` | 全部 103 条记录的逐条裁决、保留目标和理由 |
| `outputs/feature_bindings.csv` | 测量时刻写入的 360 条基础特征绑定 |
| `outputs/feature_bindings_new.csv` | 升级后活跃口径组合：360 条，其中 30 条重算、330 条复用 |
| `outputs/recompute_diffs.csv` | 30 条重算前后的值、差值、版本和依赖 |
| `outputs/affected_scope.json` | 受影响样本范围、复用样本/特征、工件版本矩阵和理由 |
| `outputs/reused_samples.csv` / `reused_features.csv` | 未受影响样本和逐特征复用清单 |
| `outputs/workpiece_version_matrix.csv` | 工件级口径对照，未列入工件给出保持不变理由 |
| `outputs/sample_calibration_attribution.csv` | 每样本基础版本与各特征活跃版本 |
| `outputs/evaluation_old.json` / `evaluation_new.json` | 两套口径的指标、模型、误判和逐样本分解 |
| `outputs/evaluation_scores.csv` | 展开后的逐样本得分与特征贡献 |
| `outputs/evaluation_misclassified.csv` | 两套口径的误判清单 |
| `outputs/evaluation_alignment.json` | 指标变化、翻转样本、受影响归因和数据质量上下文 |
| `outputs/anomalies.csv/json` | 晚标签、作废入池、同键双口径、重复入池异常及处置建议 |
| `outputs/reproducibility.json` | 固定种子重跑逐字段对比结果 |
| `outputs/history_readback.json` | 历史批次回读与过期口径结论标记 |
| `outputs/interferometry.sqlite` | 样本、绑定、版本、重算、评估、异常和批次元数据 |
| `outputs/run_manifest.json` | 本轮业务产物哈希和摘要 |

## SQLite 结构

核心表包括：

`runs`、`calibration_versions`、`samples`、`dedup_decisions`、`feature_bindings`、
`recompute_diffs`、`affected_samples`、`workpiece_versions`、`evaluations`、
`evaluation_scores`、`conclusions`、`anomalies`、`batch_readbacks`。

每张业务表都有 `run_id`、`schema_version`、`write_batch_id`；`table_versions` 表额外记录
每张表的行数、写入批次、口径版本集哈希和内容哈希。SQLite 同时保留基础与升级两套
`dataset_mode=base/new` 特征绑定，避免覆盖历史快照。

### 历史批次回读

`read-batch` 会：

1. 从 SQLite 读取批次写入时的版本表快照和评估结论。
2. 读取当前版本表并比较版本集哈希。
3. 仅当版本表确实更新时，按工件比较“批次时活跃口径”和“当前活跃口径”的依赖规格。
4. 标出受影响的旧/新评估、对齐结论、受影响范围及其具体样本；同一版本表内重跑不会误报。

当前演示将 `CAL-2.1` 作用于 `WP-04/12/20/24`，回读后标记 24 条特征绑定过期，
`CON-OLD-EVAL`、`CON-NEW-EVAL`、`CON-ALIGNMENT` 和 `CON-AFFECTED-SCOPE` 四个历史结论
不能作为当前口径依据。

## 可复现性核对

`reproduce` 会从同一固定种子重新生成两套原始数据，分别跑通完整样本构建、口径升级和
新旧口径评估，然后逐字段核对：

- 原始测量记录
- 样本清单与去重裁决
- 基础/升级特征绑定
- 重算差异
- 评估指标与逐样本得分
- 受影响范围、异常清单和工件版本矩阵

任一字段不一致时，`reproducibility.json` 的 `first_difference` 会给出首次差异所属产物、
样本/记录标识和字段。当前固定种子两次运行的 `identical=true`，`first_difference=null`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

验收测试独立覆盖：

- 生成器内嵌重复/替代/作废数量与裁决理由
- 30 个受影响样本、仅重算 `local_slope_rms`、330 条复用绑定和工件局部口径矩阵
- 固定留出集新旧指标、误判与逐样本得分分解
- 3 条晚标签、1 条作废入池、1 个同键双口径、1 个跨池重复异常及处置建议
- SQLite 表版本/批次元数据、同版本表回读不误报、更新版本表回读标记过期结论
- 固定种子重跑全字段一致，以及人为篡改后定位到首个差异样本和字段

