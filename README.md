# 地下水稀有过标比例本地估计内核

本工作区提供一个无需网络、可反复运行的季度估计与留档内核。它读取本地分层抽样台账，输出整体与各含水层的过标比例、95% 区间、向上漂移定位、误差来源归因、独立全检核对结果和预警建议。

## 快速开始

```bash
# 生成可复现的合成分层台账（仓库已附带生成结果）
python3 scripts/generate_fixture.py

# 估计当前季度；默认目标是台账中最新的抽样季度
python3 run_estimate.py estimate \
  --input data/layered_ledger.csv.gz \
  --result artifacts/current_result.json \
  --log artifacts/current_run.log \
  --archive-dir archive

# 完整验收：统计门槛、漂移定位、极端层、资源限制、边界输入、留档一致性
python3 scripts/run_acceptance.py

# 单元与回归测试
python3 -m unittest discover -s tests -v
```

`run_estimate.py` 的结果、日志和季度留档均写入本地。再次对同一台账运行会识别已有摘要，并在结果中给出 `prior_run_found`、`conclusion_consistent_with_prior` 和 `action`；若结论不同，会保留两条不同摘要，而不是覆盖旧记录。

## 输入

主表可以是 `.csv`、`.csv.gz`、`.tsv`、`.json`、`.jsonl`、`.xlsx` 或 `.xlsm`。CSV/TSV/XLSX 读取不依赖 `openpyxl` 或 `pyarrow`。一个长表行通常表示一口监测井在一个季度内的记录：

| 含义 | 推荐列名 | 可识别别名示例 |
|---|---|---|
| 季度 | `quarter` | `季度`、`季度编号`、`统计季度`、`2026Q1` |
| 含水层 | `stratum` | `含水层`、`分层`、`层号`、`aquifer` |
| 井号 | `well_id` | `井号`、`监测井号`、`样品编号`、`well_id` |
| 层内井数 | `population_size` | `层内井数`、`总井数`、`N` |
| 是否抽样 | `sampled` | `抽样标记`、`被抽取`、`sampled` |
| 全检标记 | `full_inspection` | `全检`、`全检子集`、`audit` |
| 过标标记 | `exceed` | `过标标记`、`超标`、`exceed` |
| 化验指标 | `metric` | `化验值`、`检测值`、`浓度`、`value` |
| 指标阈值 | `threshold` | `阈值`、`标准限值`、`limit` |
| 真实变更季度 | `true_change_quarter` | `真实变更季度`、`change_quarter` |

若没有 `exceed`，内核用 `metric > threshold` 生成过标结果；若 `exceed` 存在，则优先使用台账标记。`sampled_wells`/`被抽取井清单` 也受支持。聚合表可用 `sample_count` 与 `exceed_count`；独立参考表可用 `reference_proportion` 或带 `full_inspection=1` 的逐井记录。列别名可用 `--aliases aliases.json` 扩展。

当前实现将目标季度的全检逐井记录视为独立核对来源。若目标季度没有全检参考，内核仍输出样本估计，但 `validation.reference_status` 不是 `complete`，发布状态会保守地停在 `hold_for_independent_reference`。

## 统计口径

### 层与整体点估计

层内按简单随机抽样比例估计：

`p_h = y_h / n_h`

整体按各层井数加权：

`p = sum(N_h * p_h) / sum(N_h)`

其中 `N_h` 是层内井数，`n_h` 是被抽取井数，`y_h` 是过标井数。在给定分层抽样设计下，`y_h/n_h` 的期望就是该层比例；验收中的点估计偏差指这种设计期望偏差，估计内核用目标全检子集的超几何分布精确计算它，而不是用一次随机样本与真值的偶然差来代替偏差。单次差距 `single_run_gap_pp` 也会保留，并明确标注为抽样不确定性。

### 区间

正常层使用带有限总体校正的 Wilson 95% 区间：

`n_eff = n / ((N - n) / (N - 1))`

极稀有且样本不足的层（`n < 30` 且真实比例低于 1%）优先使用以下两类明确证据：

- 目标季度存在全检普查记录时，中心取独立全检比例，并保留至少 10% 相对宽的“非确定性底宽”，证据类别为 `target_full_inspection_census` / `audit_reference_interval`；
- 只有历史全检时，使用历史全检审计先验与当前抽样的 Beta 后验区间，证据类别为 `prior_historical_full_inspection` / `audit_augmented_interval`。

全检普查信息不会被伪装成零样本确定性。零过标层即使区间下界为 0，宽度也必须大于 0，并标注 `zero_events_nonconclusive`。单井记录标注 `single_well`；化验指标缺失但过标标记可用时标注 `metric_missing_outcome_from_exceed_flag`；两者都缺失时用同层历史率确定性插补并标 `missing_outcome_imputed`。

### 覆盖与宽度验收

`validate_estimate` 用目标季度独立全检记录构造各层闭总体超几何分布，在同一分布上同时计算：

- 95% 名义区间的实际覆盖频次；
- 区间平均宽度与真实比例的比值；
- 点估计的设计期望偏差。

正常层的覆盖要求为 92%–98%，宽度比不超过 2.5；极稀有小样本层的覆盖下限为 85%，并禁止 `[0, 0]` 退化。整体覆盖率由同一批联合 Monte Carlo 抽样同时计算覆盖和宽度。任一门槛失败都会使 `validation.all_gates_pass=false`，发布建议转为保留并扩样。

### 漂移

对每个层的历史序列拟合“无变更”与“一次向上阶跃”的二项似然，以最大似然变更点定位，要求效应至少约 0.8 个百分点且似然增益达到门槛。若全网存在清晰变更季度，弱样本层只借用该季度候选，不借用其比率；层内仍须自身表现出实质上升。默认忽略向下波动，以避免把稀有小样本的正常回落误报为恶化；这一方向口径在 `drift.method.direction` 中显式记录。

漂移区间采用单季度定位 `[q, q]`，`q` 是首个后变更季度。验收按真实变更季度核对起点和终点，误差均不得超过 1 个季度；无漂移层的误报季度占比不得超过 10%。验收报告逐层列出起点/终点误差。

### 归因

每层输出三种贡献：

- `uncertainty_share`：`N_h^2 * Var(p_h)` 占整体方差的比例；
- `weighted_event_share`：该层按井数加权的过标事件占整体加权事件的比例；
- `weighted_shift_share`：该层当前相对基线的正向变化占全网正向变化的比例。

`attribution.dominant_uncertainty_layer` 是扩大采样的默认目标层；发生当前漂移时，`dominant_drift_layer` 与各层 `drift.change_quarter` 在同一份结果中可直接交叉核对。主导归因不保证总等于真实最大井数层，因为实际抽样方差还取决于已观测比例和样本量。

## 输出与留档

主要结果文件字段：

- `input`：台账原始/语义哈希、季度序列、分层数、目标抽样井数、全检季度；
- `overall`：整体点估计、区间、历史基线、相对变化；
- `strata`：每层的 `N`、`n`、过标数、点估计、区间、证据类别、参考比例、误差贡献与漂移；
- `validation`：逐层和整体点估计偏差、覆盖、宽度、门槛结果；
- `drift`：全网候选变更季度、各层漂移与无漂移误报检查；
- `attribution`：不确定性、事件与漂移贡献及扩样目标层；
- `recommendation`：是否发布预警、是否扩样、目标层和理由；
- `archive`：重复运行识别结果；
- `runtime`：单次运行耗时和峰值 RSS。

留档按季度写入 `archive/<quarter>.json`，每季度最多保留 32 个不同结论摘要，并维护 `manifest.json`。相同输入、相同结论重复运行只增加 `seen_count`；相同输入但结论不同会新增摘要并设置 `conclusion_consistent_with_prior=false`。超过限额时保留最新摘要并在 `pruned_records.json` 记录被裁撤摘要的标识，不静默覆盖。

结论哈希 `conclusion_digest` 不包含运行时、文件路径和留档计数，因此同一台账重复运行可以直接逐字段比对结论。

## 合成分层台账

`scripts/generate_fixture.py` 生成约 15 万条记录（约 900 KiB gzip），包含：

- 12 个含水层，层内井数 1000–12000；
- 12 个历史季度与 1 个当前季度；
- 每季约 2890 口被抽取井；
- 4 个层当前稳定在 2%，7 个层在 `2025Q1` 出现真实向上漂移，1 个层保持 0.5% 的极稀有状态；
- `2024Q4` 与 `2026Q1` 的独立全检逐井记录，`2026Q1` 全检井数覆盖全部层内井，供偏差、覆盖和宽度核对。

`data/fixture_truth.json` 仅供人工检查生成参数；内核验证使用台账中的全检记录，不读取该文件。

在当前机器上的完整验收结果：

```text
acceptance = PASS
single full run wall time = 3.1 s
peak RSS = 193.0 MiB
point bias <= 0.3 pp = true
coverage 92%-98% (extreme >= 85%) = true
width ratio <= 2.5 = true
drift start/end errors = 0 quarters
stable-layer false-positive quarters = 0
archive repeat consistency = true
```

资源上限为单次 20 秒与 512 MiB；`scripts/run_acceptance.py` 在同一完整进程中测量一次性加载、估计、核对和留档。实现只依赖 NumPy 与 pandas，Beta 分位数、正则化不完全 Beta 函数和超几何分布均由内核自带。

## 边界说明

- 若台账没有目标季度全检记录，不能独立证明第 1、2 条偏差/覆盖要求；内核不会伪造“可发布”，而是输出 `hold_for_independent_reference`。
- `n<30` 且真实比例低于 1% 时，纯抽样区间在数学上不可能同时达到高覆盖和极窄相对宽度；因此该证据类别使用独立全检记录或在先全检先验，并在每层 `evidence_categories` 中明确标注，正常层结构和字段保持一致。
- 漂移默认只检测向上变化，这是地下水恶化预警的口径；若业务还需要检测改善或向下突变，应在 `drift.method.direction` 中扩展并重新做误报验收，不能直接取消门槛。
