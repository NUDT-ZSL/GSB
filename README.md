# 果园果实分块成熟度半监督判定系统

面向采收前巡园场景：无人机影像切出的果实分块中只有极小比例有人工确认标签。
本系统用固定种子生成带真值的数值特征样本，在 K 近邻对称图上做带重启的类概率
传播，结合传播置信度与种子分类器概率分歧度逐轮筛选伪标签，重训练后输出全量
成熟度判定、低置信标记与边界复核优先清单，并提供种子比例 × 传播轮次对照实验、
二项近似置信区间统计和可按轮次/比例回查的全量 JSON 结果。

## 快速开始

```bash
# 环境：Python 3.10+（开发验证：Python 3.14.4 + numpy 2.5.5 + scikit-learn 1.9.1）
python3 -m pip install -r requirements.txt

python3 main.py              # 一键执行：单次流程 run + 对照实验 experiment + 验收 verify
python3 main.py run          # 仅运行默认配置的完整流程
python3 main.py experiment   # 运行种子比例 × 传播轮次对照矩阵
python3 main.py verify       # 用生成器内嵌真值执行验收自检
python3 -m pytest tests/ -q  # 20 个单元/端到端/异常路径测试
```

所有样本由 `orchard_maturity/data.py` 中固定种子 `generator.seed=20261204` 的
生成器产出，无需外部数据；重复运行结果确定性一致。

## 目录结构

```
main.py                     # CLI 入口（run/experiment/verify/query/list-runs/all）
config.default.json         # 全部阈值、种子、矩阵、量程配置
requirements.txt            # numpy、scikit-learn
orchard_maturity/
    errors.py               # 业务错误码(biz_code) + 整数退出码映射
    config.py               # 配置加载、深合并、校验（错误信息带配置键）
    data.py                 # 固定种子生成器、中位数填补、非法行剔除、分层种子/留出
    graph.py                # 标准化 + 高斯核 KNN 对称图 + 带重启传播与残差
    classifier.py           # 标准化 + 多项式逻辑回归分类器与参数导出
    decisions.py            # 传播置信度 × 概率分歧度规则判定（含边界严格规则）
    pipeline.py             # 多轮采纳-重训练主流程与全部产物落盘
    summary.py              # 计数、二项近似置信区间、边界复核优先清单
    experiment.py           # 同一样本对照矩阵与留出准确率/收益/下降标记
    acceptance.py           # 内嵌真值验收自检（秩相关/精度/边界剔除/基线收益）
    storage.py              # results/ 目录、JSON 落盘、index.json 与回查解析
    cli.py                  # argparse 命令与 JSON 错误契约
tests/test_pipeline.py      # 测试套件（含全部异常类别）
results/                    # 运行后生成的本地结果目录
    data/                   # 稳定的数据准备产物：features.npz、removed_rows.json、data_preprocess.json
    runs/run_<时间>_<id>/    # 单次业务运行的全套产物
    experiments/exp_<时间>_<id>/
        experiment_matrix.json
        seed<比例>_prop<轮次>/   # 每个对照配置的全套产物 + metrics.json
    acceptance/             # acceptance_report.json 与验收专用运行产物
    index.json              # 全部运行/实验配置的回查索引
```

## 业务要求与实现对应

1. **样本与预处理**（`data.py`）：生成 5 维特征——颜色一阶矩 `color_moment_1`
   （物理量程 0–255）、二阶矩 `color_moment_2`（0–130）、三阶矩 `color_moment_3`
   （-6–6）、纹理能量 `texture_energy`（0–1）、尺寸分位 `size_quantile`（0–1）；
   成熟度三类 `early/ripe/overripe`（早熟/适熟/过熟）由连续成熟度潜变量按阈值
   `[0.34, 0.68]` 切分并内嵌真值，阈值附近加密边界难样本。缺失单元格按**列中位数**
   填补；颜色矩与尺寸分位超出物理量程的行记为非法行并整行剔除，写入剔除清单
   （含分块编号、违例列、数值与量程）。默认种子下：1500 行 → 90 个缺失单元格
   （5 列均有）、注入 14 个非法行、清洗后 1486 行；真值计数 早熟 430 / 适熟 596 /
   过熟 460。
2. **图传播**（`graph.py`）：特征标准化后用欧氏距离 + 自适应高斯核（σ 取第 k
   近邻距离中位数）构建 K=12 近邻有向图，按 union 规则对称化得到加权邻接 W 与
   行随机转移 P。以人工种子 one-hot 为源 Y，执行带重启迭代
   `F^{t+1} = α·Y + (1-α)·P·F^t`（α=0.15），每行归一化为类概率；逐轮记录
   `max_abs_change`/`mean_abs_change` 残差，相邻两轮概率向量最大绝对变化
   `< propagation.tol (1e-6)` 即收敛并记录收敛轮数；达到 `max_iter` 未收敛时
   以最后一轮继续，并按末轮逐块变化标注 `unconverged_chunk_ids`。默认业务运行
   第 57 轮收敛（末轮残差 8.3e-7），无未收敛块。
3. **伪标签规则**（`decisions.py` + `pipeline.py`）：对每个无标注块计算
   传播置信度 `confidence = p_top1 - p_top2` 与分类器概率分歧度
   `disagreement = 0.5·Σ|p_prop - p_clf|`（总变差距离）。默认 AND 规则：
   `confidence >= pseudo.conf_min (0.35)` 且 `disagreement <= pseudo.disagree_max
   (0.22)` 才采纳；对前两大类为相邻成熟度阶段（早熟↔适熟、适熟↔过熟）的边界
   竞争块启用更严格的 `pseudo.boundary_conf_min (0.70)`。每条记录包含分块编号、
   采纳类别（中英文）、置信度、分歧度、固定种子分类器分歧度
   `seed_classifier_disagreement`、触发规则码与规则说明、当时阈值快照。
   流程共 `pseudo.rounds=3` 轮：第 1 轮分歧度对照**仅用种子训练的分类器**，
   之后每轮用“种子 + 已采纳伪标签”重训练的分类器作为分歧基准（可用
   `pseudo.disagreement_basis="seed"` 切换为始终对照固定种子分类器）。每轮写出
   `adoption_round_N.json`，内含 `accepted` 采纳清单与 `rejected` 剔除清单。
4. **重训练与复核**（`classifier.py`、`summary.py`）：合并种子与全部采纳伪标签
   训练 `StandardScaler + LogisticRegression`（C=1.0），输出全部分块的类别、
   各类概率、置信度（最大类概率）、间隔与 `low_confidence` 标记
   （`final.low_conf_threshold=0.60`）。边界块定义为最终概率前两类相邻且
   top1-top2 间隔 ≤ `final.boundary_margin=0.25`，按置信度升序生成
   `review_priority.json`（优先级 1 最需复核），并标注
   `early_ripe_boundary` / `ripe_overripe_boundary`。默认运行产出 85 个复核块
   （早熟-适熟 47、适熟-过熟 38），低置信标记 69 块。
5. **对照实验**（`experiment.py`）：同一生成样本、同一分层留出集（20%，固定
   `experiment_seed`）上扫描 `experiment.seed_ratios × experiment.prop_rounds`；
   每个配置独立运行完整流程，比较仅种子基线与伪标签增强在留出集上的准确率、
   采纳伪标签数、伪标签对真值精度、收益差值 `gain` 与 `pseudo_hurts`
   （gain<0 即标记下降），写入 `experiment_matrix.json` 与各配置 `metrics.json`。
6. **统计汇总**（`summary.py`）：按最终预测类别计数，给出基于二项正态近似
   （Wald，95%，z=1.96）的比例置信区间与计数区间；某类计数 <
   `final.min_class_count (30)` 时标记 `reliable=false` 与不可靠原因；复核块按
   预测类别与边界类型统计入 `summary.json`。
7. **落盘与回查**（`storage.py`、`cli.py query`）：每轮采纳/剔除清单、收敛残差、
   各轮与最终分类器参数（超参、系数、截距、标准化均值/尺度、训练来源与类别
   计数）、对照指标均写入 JSON；`results/index.json` 为每条运行登记
   `run_id / seed_ratio / prop_rounds / experiment_id / dir` 等键，支持：
   ```bash
   python3 main.py query --seed-ratio 0.01 --prop-rounds 2 --artifact metrics
   python3 main.py query --seed-ratio 0.06 --prop-rounds 300 --round 2
   python3 main.py query --seed-ratio 0.02 --prop-rounds 10 --artifact adoption
   python3 main.py query --run-id <run_id> --artifact summary
   python3 main.py list-runs
   ```
   任一伪标签结论都可沿“索引键 → 轮次文件 → 阈值快照/规则码/分类器参数”追溯。
8. **异常契约**（`errors.py`、`config.py`）：所有业务异常经 CLI 顶层输出
   `{"ok": false, "error": {"business_code", "code", "message", "details"}}`
   到 stderr，并以互不相同的整数退出码退出；错误消息/details 注明分块编号或
   配置键。

## 错误码与进程退出码

| 业务码 business_code | 字符串 code | 退出码 | 触发场景 | 定位信息 |
| --- | --- | --- | --- | --- |
| 1001 | `INVALID_CONFIG` | 2 | 配置缺失/类型/区间非法、配置文件不存在或 JSON 错误 | `config_key` |
| 1002 | `INVALID_CONVERGENCE_THRESHOLD` | 3 | `propagation.tol` 非正数/非有限值 | `config_key=propagation.tol`、非法值 |
| 1003 | `EMPTY_FEATURE_COLUMN` | 4 | 某特征列全部缺失，无法计算列中位数 | `config_key=features.columns[j]`、列名、全部分块号 |
| 1004 | `ALL_ROWS_ILLEGAL` | 5 | 物理量程剔除后剩余 0 行 | 全部分块编号与违例明细 |
| 1005 | `EMPTY_ADJACENCY_GRAPH` | 6 | 预处理后 0 行、k≥n 或对称化后无边 | `config_key=graph.knn_k`、n、k、分块号 |
| 1006 | `INVALID_SEED_LABELS` | 7 | 种子域中某成熟度类别无样本 | 类别与 `seeds.ratio` |
| 1007 | `RESULT_IO_ERROR` | 8 | 结果文件读写失败 | 文件路径 |
| 1008 | `QUERY_TARGET_NOT_FOUND` | 9 | 回查键无匹配记录或产物缺失 | 查询键/路径 |
| 1009 | `ACCEPTANCE_FAILED` | 20 | 验收自检关键项未通过 | 失败检查名与报告路径 |
| 1999 | `INTERNAL_PIPELINE_ERROR` | 1 | 未预期内部错误（`ORCHARD_DEBUG=1` 打印堆栈） | 异常类型 |

## 固定种子验收结果（`python3 main.py verify`）

| 验收项 | 阈值 | 实测 | 结果 |
| --- | --- | --- | --- |
| 传播得分排序 vs 内嵌成熟度潜变量 Spearman | ≥ 0.85 | 0.9498 | PASS |
| 传播 argmax 类别 vs 真值准确率 | ≥ 0.80 | 0.8816 | PASS |
| 采纳伪标签 vs 真值精度（采纳 709，正确 689） | ≥ 0.90 且 ≥30 条 | 0.9718 | PASS |
| 阈值 ±0.04 边界带样本最终剔除率（353 个池内边界块，258 个未被采纳） | ≥ 0.70 | 0.7309 | PASS |
| 留出集伪标签增强收益（基线 0.8822 → 增强 0.8990，holdout=297） | gain ≥ 0 | +0.0168 | PASS |

## 对照实验结果（默认矩阵，同一样本/同一留出集）

| 种子比例 | 传播轮次上限 | 仅种子基线 | 伪标签增强 | 收益差值 | 采纳数 | 伪标签精度 | 下降标记 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.01 | 2 | 0.8148 | 0.7946 | **-0.0202** | 573 | 0.8778 | **是** |
| 0.01 | 10 | 0.8148 | 0.8384 | +0.0236 | 738 | 0.9255 | 否 |
| 0.01 | 60 | 0.8148 | 0.8215 | +0.0067 | 704 | 0.9332 | 否 |
| 0.02 | 2 | 0.8317 | 0.8350 | +0.0034 | 598 | 0.9114 | 否 |
| 0.02 | 10 | 0.8317 | 0.8485 | +0.0168 | 525 | 0.9505 | 否 |
| 0.02 | 60 | 0.8317 | 0.8485 | +0.0168 | 482 | 0.9564 | 否 |
| 0.05 | 2 | 0.8519 | 0.8552 | +0.0034 | 765 | 0.9307 | 否 |
| 0.05 | 10 | 0.8519 | 0.8552 | +0.0034 | 648 | 0.9522 | 否 |
| 0.05 | 60 | 0.8519 | 0.8620 | +0.0101 | 612 | 0.9542 | 否 |

可见：种子越少、传播轮次越不足（如 2 轮），过早采纳的伪标签噪声越大，
`seed0.010_prop2` 被自动标记为下降配置（-2.02pt，伪标签精度仅 0.878）；
传播充分或种子比例提高后伪标签稳定带来正收益，最小种子比例组收益最大。
轮次上限 2/10/60 的配置在 `propagation_residuals.json` 中分别留下
未收敛块标注（如 prop=2 时部分配置 753/989/1088 个块末轮变化仍超阈值，
prop=60 的 0.05 比例组第 58 轮收敛、未收敛 0 块）。

## 测试

`tests/test_pipeline.py` 共 20 个用例，覆盖：生成器形状/真值、中位数填补与
非法行剔除、空特征列/全非法行错误码、KNN 图与传播收敛/秩相关、空图与非法
阈值、四类规则与边界严格规则、端到端产物完整性、CLI run/query/list 与
退出码、对照矩阵与指标回查、不可靠类别标记、默认配置验收全过。

```bash
python3 -m pytest tests/ -q
python3 -m unittest discover -s tests
```

## 设计说明

- 图传播为直推式（transductive）：图构建使用全部分块特征，但传播源只有人工
  种子；对照实验的留出集不参与种子抽取、伪标签训练与分类器拟合，仅用于评分。
- 伪标签策略偏保守：高边界严格门槛 + 双信号 AND 闸，默认业务运行伪标签精度
  97.2%，边界难样本剔除率 73.1%，被剔除块与低置信块进入 `review_priority.json`
  供技术员人工复核后再决定是否回流为种子。
- 所有数值产物均为 JSON/NPZ 纯本地文件，无网络与外部数据依赖。
