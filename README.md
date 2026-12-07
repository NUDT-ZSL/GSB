# 技能训练基地 · 离线学习资源推荐评价工作台（recwb）

面向“装配与接线实训中多名学员反复遗漏‘扭矩复紧’步骤、热门视频推送无法补足漏步”的场景，
本项目提供一套**纯本地、离线、确定性可复现**的学习资源推荐评价工作台：
解析三类业务数据并隔离脏记录 → 构建学员-技能点-资源关联表 → 时间切分 + 按技能点留一构造评价样本 →
在覆盖约束下生成带得分构成的个性化排序 → 用生成器内嵌真值核对覆盖率/NDCG 并输出热度/冷启动分层与自助区间 →
输出薄弱技能归因、覆盖缺口与补练顺序 → 持久化全部证据并支持重跑逐项比对。

题面原文归档在 `docs/task_spec.md`。

## 快速开始

要求 Python ≥ 3.10 与 NumPy（已在 Ubuntu 26.04 + Python 3.14 + NumPy 2.5.5 验证）。

```bash
# 1) 准备环境（检查/安装 NumPy，可选 pip install -e .）
bash scripts/setup_env.sh

# 2) 一键执行：生成样本 → 评价 → 重跑比对 → 双跑复现 → 验收 → 单元测试
bash scripts/run_all.sh
```

也可以分步执行（根目录 `run.py` 会自动挂载 `src`，无需安装）：

```bash
python3 run.py generate --seed 20261208 --out data/sample_seed_20261208
python3 run.py run --data data/sample_seed_20261208 \
    --config configs/default.json --out output/runs/seed20261208
python3 run.py acceptance                 # 题面验收 22 项核对
python3 -m unittest discover -s tests     # 13 个 unittest 用例
```

若已 `pip install -e .`，可直接使用 `recwb ...` 或 `python -m recwb.cli ...`；
未安装时用 `PYTHONPATH=src python3 -m recwb.cli ...` 或根目录 `python3 run.py ...`。

## 目录结构

```
configs/default.json          # 权重/k/自助重采样/分层阈值/时间边界
src/recwb/
  generator.py               # 固定整数种子确定性样本生成器 + InjectionSpec 参数注入
  parsing.py                 # 三类 CSV 解析、逐条校验、错误码隔离
  errors.py / timeutil.py     # 业务错误码、时间戳工具
  associations.py            # 学员-技能点-资源关联表（来源+频次）、热度计数/分层
  split.py                   # 最后练习时刻切分、屏蔽台账、按技能点留一样本
  scoring.py                 # 得分构成、热度归一、熟练度、覆盖约束排序
  recommend.py                # 全样本推荐证据（含每条推荐理由）
  metrics.py                 # 覆盖率/NDCG@k、分层聚合、NumPy 自助区间、热度触达
  attribution.py             # 薄弱归因、覆盖缺口、学员内/全局补练顺序
  persistence.py             # CSV/JSON/JSONL 持久化 + 中文 report.md
  repro.py                   # 双跑与历史明细逐项比对
  acceptance.py               # 题面三条验收场景的可执行核对
  pipeline.py / cli.py       # 编排与命令行
tests/test_workbench.py      # 13 个单元/集成/CLI 测试
scripts/setup_env.sh          # 环境准备
scripts/run_all.sh            # 端到端一键流程
data/sample_seed_20261208/    # 生成的固定样本（含真值与坏记录）
output/runs/...              # 每次运行的全部证据产物与报告
output/repro/                # reproduce 双跑与 reproducibility_report.json
output/acceptance_report.json # 验收核对结果
```

## 输入样本

生成器在 `data/sample_seed_20261208/` 产出：

- `practice_records.csv`：`record_id,student_id,skill_id,timestamp,completed_steps,missing_steps,duration_min,instructor_id,workstation`
- `resource_catalog.csv`：`resource_id,title,resource_type,difficulty,duration_min,skill_tags,skill_weights,covers_steps,quality_score`
  （`skill_tags` 与 `skill_weights` 以 `;` 对齐；步骤 id 以 `;` 连接）
- `exposure_logs.csv`：`event_id,resource_id,student_id,timestamp,event_type,watch_seconds`
- `skill_registry.json`：6 个技能点、26 个步骤定义，其中 4 个装配/接线技能含关键步骤 `TQ-RECHECK`（扭矩复紧，`critical=true`）
- `ground_truth.json`：**内嵌资源-技能点-步骤真值关联**（仅评价阶段使用）
- `dataset_meta.json` / `generator_config.json`：种子、时间窗口、计数与注入参数

默认种子样本规模：24 名活跃学员 + 4 名冷启动学员、27 个资源（7 热门 / 8 中端 / 12 长尾）、
281 条有效练习、2441 条有效曝光，并故意追加 9 条坏记录（未知技能、未知步骤、未知资源、
坏时间戳、越界时间、时间倒序）用于验证隔离。

## 方法与业务规则

**1. 解析校验与错误隔离（要求 1）**

- 技能标识以 `skill_registry.json` 为唯一基准，双向核对资源标注与练习记录；步骤校验归属；
  时间戳校验可解析性与样本边界；按学员在文件顺序中检测时间倒序；曝光校验资源存在性。
- 隔离记录写入 `quarantine.csv` 与 `validation_report.json`，错误码：
  `E1001` 字段格式、`E1002` 时间不可解析、`E1003` 越界、`E1004` 时间倒序、
  `E2001` 未知技能、`E2002` 未知步骤、`E2003` 未知资源。
- `associations.csv` 粒度为 `(student_id, skill_id, resource_id)`，
  `sources` 记录 `catalog_annotation / exposure_log / practice_signal`，
  并保留 `catalog_freq / exposure_freq / practice_freq / frequency` 与首末曝光时间。

**2. 时间切分与按技能点留一（要求 2）**

- 每名有练习的学员以其**最后一次有效练习时刻** `split_ts` 为切分点；无练习的冷启动学员用窗口末端。
- `split_manifest.csv` 与 `masked_events.csv` 记录切分点之后被屏蔽的练习/曝光事件及条数
  （默认样本 28 名学员共屏蔽 845 条曝光事件）。
- 对每个“存在遗漏的学员×技能点”构造一个样本：取该技能**最近一次含遗漏的练习**为留出查询，
  其遗漏步骤为评价目标 `target_steps`；熟练度等特征计算剔除该留出记录（按技能点留一），
  且只使用 ≤ 切分点的事件。冷启动学员按含关键步骤的 4 个技能生成 `cold_default` 默认补练样本。
- `sample_manifest.csv` 逐样本标注轨道（`loo_skill / cold_default`）、留出记录、目标步骤、
  训练计数、切分时间与屏蔽条数。

**3. 覆盖约束排序与得分构成（要求 3）**

对样本 `(u, s, T)`，候选为目录中标注 `s` 的全部资源，每项输出三项贡献：

- 主题贡献 `topic_contribution = w_topic · A(r,s)`，`A` 为资源-技能标注强度；
- 熟练度贡献 `prof_contribution = w_prof · (1 − |P(u,s) − D(r)|)`，
  `P` 为留一训练视图中步骤加权完成率（关键步骤权重 2），冷启动/无历史取中性 0.5，`D` 为资源难度；
- 热度惩罚 `heat_penalty = w_heat · H_cut(r)`，`H_cut` 为切分点前曝光计数的 `log1p`
  全资源 min-max 归一；`heat_contribution = −heat_penalty`。

总分 `score = 三项之和`。覆盖约束用确定性主键实现：
`(coverage_priority 降序, score 降序, resource_id 升序)`，
其中 `coverage_priority=2` 表示命中目标中的关键步骤（扭矩复紧），`=1` 命中任意目标遗漏步骤，`=0` 未命中。
`recommendation_evidence.jsonl` 记录约束规则、各层资源 id、Top-k、约束是否满足、
候选池/Top-k 缺口步骤以及每条资源的中文推荐依据与全部数值。

**4. 指标、分层与自助区间（要求 4）**

- 以 `ground_truth.json` 计算等级相关性：命中关键步骤或覆盖全部目标步骤为 `rel=2`，
  命中部分目标步骤为 `rel=1`，否则 `rel=0`；输出 `coverage@k`（Top-k 命中任一目标步骤）、
  `critical_coverage@k`、`full_target_coverage@k` 与 `NDCG@k`（k 由配置，默认 5）。
- 同时计算**旧热门基线**（候选内按全量观看热度降序）做对照。
- 分层：学员层 `active / cold_start`；资源热度层按全量曝光计数的分位数划分为
  `hot（≥P80）/ mid / long_tail（≤P50）`；样本热度层取真值最优目标资源所属层，
  并输出 `segment × heat_tier` 交叉单元；`tier_reach.csv` 进一步给出各热度层的 Top-k 触达率。
- 每个指标单元用 NumPy `default_rng` 做 1000 次样本级自助重采样，输出 95% 百分位区间
  （种子固定，组种子由稳定 CRC 派生，结果可复现）。

**5. 薄弱归因与补练顺序（要求 5）**

- `attribution.csv` 按学员×技能点统计练习次数、遗漏记录数、关键步骤遗漏次数/率、
  分步骤遗漏频次，薄弱得分 `0.65·关键遗漏率 + 0.35·步骤遗漏密度`。
- 分别计算**旧热门 Top-k** 与**本工作台 Top-k** 对累计遗漏步骤的覆盖缺口（步数与步骤 id），
  并生成中文归因理由；`priority_order_in_student` 给出学员内优先顺序，
  `priority_queue.csv` 给出全局教员调整计划队列（薄弱得分→旧缺口→学员/技能 id）。

**6. 可复现与持久化（要求 6、8）**

- 所有输出按显式键排序，字典遍历前排序，排序均有 `resource_id` 兜底，随机过程使用固定种子。
- `candidate_scores.csv` 持久化每条候选的全部得分构成、覆盖优先级、命中步骤、热度层与是否入榜；
  `recommendation_evidence.jsonl` 持久化推荐依据与约束审计；
  `sample_metrics.csv`（学员×技能点）、`student_metrics.csv`（学员级均值）、
  `metrics_stratified.csv` / `tier_reach.csv` / `attribution.csv` 等持久化分层与归因明细。
- `python3 run.py reproduce --data <dir> --root output/repro` 同配置双跑并逐项比对；
  `python3 run.py compare --a <历史运行> --b <重跑> --report <json>` 按
  `(学员,技能点,名次)` 核对排序序列与全部构成字段，并核对样本指标、分层行、归因行；
  漂移会逐条写入 `comparison_report.json` 与 `detail_comparison.csv`。

**7. 确定性生成器与退化注入（要求 7）**

`generate_dataset(seed, injections)` 仅用标准库 `random.Random(seed)` 与固定蓝图，
同种子同注入产出字节一致（`generated_at` 也固定）。`InjectionSpec` 支持：
`active_students`、`cold_students`、`bad_records`、`post_split_exposures`、
`single_resource_skill`（把指定技能点压缩为唯一一个覆盖资源，用于单资源退化验收）。
命令行可用 JSON 字符串或 JSON 文件注入：

```bash
python3 run.py generate --seed 7 --out data/degenerate \
  --inject '{"cold_students":1,"single_resource_skill":"SK-BOLT-M08"}'
```

## 本次固定样本的验收结果（seed=20261208）

`python3 run.py acceptance` 输出 **22/22 PASS**，`python3 -m unittest discover -s tests` 输出 **13 tests OK**。

| 指标（77 个评价样本：61 活跃 + 16 冷启动） | 本工作台 | 旧热门基线 |
| --- | ---: | ---: |
| 遗漏技能点覆盖率@5 | 100.0%（CI 100–100%） | 39.0%（CI 28.6–49.4%） |
| NDCG@5 | 1.0000（CI 1.00–1.00） | 0.1946（CI 0.133–0.258） |
| 长尾资源层 Top-k 触达率 | 100.0%（74/74） | 9.5%（7/74） |
| 冷启动学员分层覆盖率/NDCG | 100% / 1.00（n=16） | 0% / 0（n=16） |

人工构造场景（`acceptance.py` 内 `_write_manual_case`）：

- **单资源覆盖**：技能 `SK-ONE` 仅有一个命中 `TQ-RECHECK` 的 `RES-SOLE` 与一个高热度但不含复紧的
  `RES-HOTX`；k=1 时首位即 `RES-SOLE`，coverage@1=NDCG@1=1，得分构成与覆盖约束数值逐项可追溯。
- **冷启动学员**：`STU-COLD` 无练习、仅有热门视频曝光；流程生成 `cold_default` 样本，
  首位为命中关键步骤的 `RES-COLD-TQ`，`cold_start` 分层 coverage=NDCG=1，
  曝光证据进入关联表。
- **重复一致**：默认样本双跑核对 77 个排序序列、22 行分层指标、77 行样本指标、77 行归因，漂移 0。

## 配置项（`configs/default.json`）

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `k` / `recommend_size` | 5 / 5 | 指标截断与推荐条数 |
| `weights.topic/proficiency/heat` | 0.55/0.25/0.20 | 三项贡献权重 |
| `prof_cold_default` | 0.5 | 冷启动熟练度先验 |
| `prof_critical_weight` | 2.0 | 关键步骤在熟练度中的权重 |
| `bootstrap_iterations` / `bootstrap_seed` / `bootstrap_ci` | 1000 / 20261208 / 0.95 | 自助重采样 |
| `heat_hot_quantile` / `heat_long_tail_quantile` | 0.80 / 0.50 | 热度分层分位阈值 |
| `window_start` / `window_end` | 2026-09-01 / 2026-12-01 | 事件有效边界 |

## 设计边界

- 全流程离线运行，不访问网络、不依赖外部数据集；仅依赖 NumPy（指标与自助重采样）。
- `ground_truth.json` 是生成器内嵌的评价预言机，**不进入推荐打分链路**；
  推荐只使用资源目录标注、练习记录与曝光日志。
- 热度分层是资源目录级属性（全量曝光计数分位数）；打分中的热度惩罚严格使用该学员切分点之前的计数，
  二者在证据中分别以 `heat_tier` 与 `heat_count_cut/heat_norm` 留存。
- 若接入真实数据，只需保持三个 CSV 的列契约并提供 `skill_registry.json`；
  去掉 `ground_truth.json` 后推荐/归因/持久化仍可运行，但覆盖率与 NDCG 需要另行接入人工标注真值。
