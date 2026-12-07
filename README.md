# 原始任务说明

拆除现场的构件在进入再生分拣线前，质检员要根据尺寸分位、锈蚀面积比、表面粗糙度统计、颜色直方图分量和来源批次编码判断材料类别，决定是送入自动分拣通道还是转人工复核。表面污损与多来源混堆让部分构件处于类别边界，单一模型往往给出接近 1 的高概率却分错，质检员无法判断哪条判定可以自动采信。同一批构件里，有的批次污损集中、有的批次混入来源不明构件，三个判别口径对同一样本各执一词，而人工复核工位又有限，可信与拒识的边界必须能在分批次统计上看出取舍，不能简单由最高概率决定。

任务环境与准备：
准备 Python 运行环境，并使用 pip 安装 NumPy 与 scikit-learn。
在项目目录内放置按固定种子运行的样本生成入口，产出构件特征表与类别真值。
以脚本方式启动主流程与独立参考核算，输出概率、区间、拒识标记与批次统计文件。

业务要求：
1. 从固定种子合成的构件特征表中读取尺寸分位、锈蚀面积比、表面粗糙度均值与分位差、颜色直方图分量等数值字段与材料类别标签、来源批次编码，按来源批次对该批样本做同批次量纲标准化并稳定编码类别字段，输出规范化特征表与批次切分清单；缺测字段超限、非有限值或批次编码缺失的样本要按业务错误码隔离并保留构件编号。
2. 训练逻辑回归、梯度提升树与随机森林三类基分类器，以按来源批次分组的交叉验证生成逐样本各类别概率向量，并据三模型在最大类别上的概率差与标签不一致条数计算逐样本分歧度，输出各模型概率、集成概率与分歧度表，确保同一构件不会同时落入训练与验证折。
3. 在独立校准集上对集成概率做校准并构造逐样本置信区间，输出校准前后概率对照、区间上下界与区间宽度表；校准集必须与基分类器训练折按批次互斥，区间构造不得使用被校准样本自身的标签。
4. 以区间宽度与基分类器分歧度联合裁定拒识：宽度超限、分歧度超限或最大类别概率落于区间内的样本进入拒识，输出逐样本可信或拒识标记及触发条件编号，并保证阈值配置变更后重算得到的标记与条件编号同步更新。
5. 按来源批次汇总可信率、各拒识条件触发条数与真值错判拦截条数，输出可供质检员安排人工复核工位的批次统计，并对可信率低于批次预警线的批次明确标注需增派复核。
6. 按固定种子生成含边界模糊构件与已知材料类别真值的特征集，覆盖污损集中、来源混堆与量纲异常三类情形，同一配置下特征表、分组折划分与真值标记完全可复现，使质检员无需现场样本即可核对区间覆盖率与拒识命中。
7. 把逐构件类别概率、区间、分歧度、拒识条件与批次统计写入本地持久化账目，支持按批次与构件编号回看某构件被拒识时的概率与分歧度取值，用于阈值调整与误拒追溯。
8. 提供独立于基分类器与区间构造路径的校准与区间核算参考实现，对指定样本复算校准概率与区间覆盖率，输出与主流程的逐字段差异；固定种子重跑时概率表、拒识标记与批次统计逐字段一致。

验收：
以合成真值核对区间覆盖率与拒识对错判的拦截，用边界分歧样本检验拒识条件，独立参考实现复算区间一致。

# 实现与使用说明

# 再生构件分拣可信判定流水线

本项目对拆除现场构件做可复现的材料类别判定，并联合概率区间与多模型分歧度决定：

- `auto_sort_label`：自动分拣通道可采信的类别；
- `manual_review_label`：转人工复核时携带的候选类别；
- `rejection_condition_codes`：拒识触发条件，可逐条追溯。

主流程只依赖 NumPy 与 scikit-learn。数据生成、标准化、分组交叉验证、校准区间、
拒识、批次统计、持久化账目和独立参考核算均由脚本启动。

## 快速运行

```bash
python -m pip install -r requirements.txt
python scripts/run_all.py --check-reproducibility
```

默认配置为 `config/pipeline.json`，默认输出目录为 `artifacts/run`。一键流程依次执行：

1. `scripts/generate_data.py`：固定种子生成原始构件表与真值；
2. `scripts/run_main.py`：主流程；
3. `scripts/run_reference.py --all`：独立参考核算；
4. `scripts/verify_acceptance.py`：验收断言；
5. `scripts/check_reproducibility.py`：另起目录重跑并比对关键文件。

也可以分开运行：

```bash
python scripts/generate_data.py
python scripts/run_main.py
python scripts/run_reference.py --all
python scripts/verify_acceptance.py
```

## 数据与划分

固定种子 `20261208` 生成 24 个来源批次，每批 18 个有效构件，另加 8 个异常构件。
有效样本覆盖四类情形：

- `normal`：常规批次；
- `dirty`：污损集中批次，锈蚀、粗糙度和颜色偏移增强；
- `mixed`：多来源混堆，类原型相互污染；
- `scale_anomaly`：整批量纲异常，通过同批次标准化恢复可比尺度；
- `boundary`：与另一材料类别特征混合的边界构件。

字段包括尺寸分位、锈蚀面积比、粗糙度均值与分位差、RGB 直方图分量，
以及 `material_label`、`material_code`、`source_batch`。

批次角色按批次编号确定且互斥：

- `B001`–`B016`：训练批次；
- `B017`–`B020`：独立校准批次；
- `B021`–`B024`：评估批次。

训练批次内部使用 `GroupKFold(4)`，分组键为 `source_batch`。每个训练构件只在一个
验证折中作验证，同一批次不会同时进入该折的训练与验证。划分清单写入：

- `features_normalized.csv`：逐批次 z-score 后的特征与稳定类别编码；
- `batch_standardization.csv`：每个批次的均值、标准差和零方差处理；
- `batch_split_manifest.csv`：批次角色、折号与样本数；
- `sample_fold_assignments.csv`：逐构件分组折归属；
- `partition_manifest.json`：可机读的互斥性证明。

异常隔离码：

| 错误码 | 含义 |
| --- | --- |
| `E101_REQUIRED_MISSING` | 必填数值缺测 |
| `E102_NON_FINITE` | 非有限值或不可解析 |
| `E103_OUT_OF_RANGE` | 超出配置有效范围 |
| `E104_BATCH_MISSING` | 来源批次缺失 |
| `E105_LABEL_UNKNOWN` | 类别真值缺失或不在稳定类别表 |
| `E106_DUPLICATE_COMPONENT_ID` | 构件编号重复 |
| `E107_COMPONENT_ID_MISSING` | 构件编号缺失 |

隔离样本保留 `component_id`，写入 `validation_errors.csv`，不进入模型训练。

## 概率、分歧与区间

三个基分类器为：

- `logistic_regression`：标准化 + 多项逻辑回归；
- `gradient_boosting`：梯度提升树；
- `random_forest`：随机森林。

训练折上的概率是分组交叉验证折外概率；校准与评估批次使用全部训练批次拟合后的
概率，不参与任何基分类器训练。逐样本输出：

- `p_lr_*`、`p_gbt_*`、`p_rf_*`、`p_ensemble_*`：四类概率向量；
- `max_prob_spread`：集成最大类别上三模型概率的最大差；
- `label_disagreement_count`：三个模型中与集成判定标签不一致的模型数；
- `divergence_score = max_prob_spread + label_disagreement_count / 3`。

校准时逐类别使用独立校准批次的等渗回归。校准批次样本采用留一校准，
即该样本的校准概率不使用自身标签。置信区间使用 correctness 残差的闭式分位，
并按分歧度分层（Mondrian）取分位；目标覆盖率由
`calibration.target_coverage` 控制。

区间与校准输出：

- `calibration_interval_table.csv`：校准前后概率、上下界、宽度、残差分位；
- `calibration_metrics.json`：校准/评估角色的实测覆盖率、区间宽度、Brier 分数。

拒识规则按 OR 组合：

| 条件编号 | 触发规则 |
| --- | --- |
| `C1_WIDTH_EXCEEDED` | `interval_width > interval_width_max` |
| `C2_DISAGREEMENT_EXCEEDED` | `divergence_score > divergence_max` |
| `C3_TOP_PROB_INSIDE_INTERVAL` | 最高类别概率落入次高类别的局部校准区间，即类别边界未分开 |

阈值来自 `config/pipeline.json` 的 `rejection` 段，也可在命令行覆盖：

```bash
python scripts/run_main.py \
  --width-max 0.90 \
  --divergence-max 0.40 \
  --trust-alert 0.45
```

重算会同步刷新 `rejection_decisions.csv`、`rejection_thresholds_used.json` 与
`batch_summary.csv`。如需在另一输出目录重算，请先向该目录生成数据：

```bash
python scripts/generate_data.py --output-dir artifacts/alt
python scripts/run_main.py --output-dir artifacts/alt --width-max 0.90
```

## 输出账目

| 文件 | 内容 |
| --- | --- |
| `probability_table.csv` | 三模型概率、集成概率、集成前判定 |
| `divergence.csv` | 概率差、标签不一致数与分歧度 |
| `calibration_interval_table.csv` | 校准前后概率、区间与覆盖率核对字段 |
| `rejection_decisions.csv` | 可信/拒识标记、条件编号、错判拦截字段 |
| `batch_summary.csv` | 分批次可信率、三类条件计数、错判拦截数、增派复核标记 |
| `overall_metrics.json` | 全量拒识率、错判拦截率、边界样本统计 |
| `ledger.jsonl` | 逐构件持久化账目，含概率、区间、分歧与拒识条件 |
| `ledger_batch_summary.json` | 批次账目 |
| `run_manifest.json` | 输入输出 SHA-256 与本次阈值快照 |

批次统计中 `needs_extra_review=true` 的批次会明确写出原因：

- `LOW_TRUST_RATE`：可信率低于 `batch_trust_alert`；
- `ISOLATED_COMPONENTS`：该批次存在隔离构件，需人工确认原始数据。

当前默认参数下，`batch_summary.csv` 中标记需要增派复核的批次包括
`B001`、`B004`、`B007`、`B009`、`B010`、`B012`、`B013`、`B018`、`B019`、`B023`。

## 回看与独立核算

按构件编号或批次回看持久化账目：

```bash
python scripts/query_ledger.py --component-id C-B019-03 --only-rejected --pretty
python scripts/query_ledger.py --batch B019
```

独立参考实现位于 `reference/reference_calc.py`，不导入主流程的模型、校准或拒识模块。
它仅从原始集成概率、校准批次真值与分歧度表重新拟合校准和区间：

```bash
# 全量复算并输出逐字段差异
python scripts/run_reference.py --all

# 指定构件复算，覆盖率仍按全量统计
python scripts/run_reference.py --component-id C-B001-01
```

输出：

- `reference/reference_calibration.csv`：参考实现复算结果；
- `reference/field_differences.csv`：主流程与参考实现的逐字段差异；
- `reference/coverage_audit.json`：全量覆盖率、最坏绝对差异与逐字段一致性。

## 复现与验收

```bash
python scripts/check_reproducibility.py
```

该脚本在 `artifacts/run/repro_repeat` 重新生成与训练，并比较 24 个关键文件的
SHA-256 以及关键 CSV 的逐字段值。审计结果写入
`artifacts/run/reproducibility_audit.json`。

本次默认运行结果：

| 指标 | 结果 |
| --- | --- |
| 有效构件 | 432 |
| 隔离构件 | 8 |
| 自动可信 | 211（48.84%） |
| 转人工复核 | 221（51.16%） |
| 区间目标覆盖率 / 实测覆盖率 | 88.00% / 86.57% |
| 边界样本拒识率 | 73.08%（57/78） |
| 真值错判拦截率 | 77.86%（102/131） |
| 参考实现逐字段最大差异 | 0.0 |
| 固定种子复跑逐字节一致文件 | 24/24 |

验收断言结果见 `artifacts/run/acceptance_verification.json`，结构验收结果见
`artifacts/run/acceptance_report.json`。
