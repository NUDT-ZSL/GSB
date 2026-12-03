# 职业转型学习路径内核（career-path-kernel）

一套**本机离线运行**的职业培训咨询内核：输入技能-职位关联图、需求强度计数、
历史匹配记录、职位要求清单与学员技能自评，输出
**带前置约束的学习路径、逐条路径证据、置信度因子与人工复核标记**，
并支持**版本快照整体替换后的推荐差异与边变化归因**和**交互式演示**。

仅依赖 Python 3.10+ 标准库（`sqlite3` / `json` / `argparse` / `unittest`）
与 `NumPy`（依赖图矩阵化数值计算）；不连接任何外部服务。

## 快速开始

```bash
cd career_path_kernel
python3 -m pip install -r requirements.txt   # 仅 numpy；环境已预装可跳过

# 一键验收：38 项 unittest + 生成全部 artifacts/ 产物 + 错误码核对
bash run_acceptance.sh

# 或单独运行核心命令
python3 -m careerpath analyze                 # 默认分析 samples/v1 + 演示学员 + JOB_DA
python3 -m careerpath compare --old samples/v1 --new samples/v2
python3 -m careerpath demo --script samples/student/demo_session.txt
python3 -m unittest discover -s tests -v
```

零参数 `analyze` 即输出完整中文报告（依赖环处理 → 降权清单 → 缺口严重度构成 →
路径序列 → 逐技能证据与置信度因子 → 阻塞缺口）；加 `--format json --out x.json`
可得到机器可读结果。

## 目录结构

```
career_path_kernel/
├── README.md                 # 本文件：规则、公式、验收对照
├── requirements.txt          # numpy>=1.24
├── pyproject.toml
├── run_acceptance.sh         # 一键验收（测试 + 产物 + 退出码）
├── careerpath/               # 内核包
│   ├── errors.py             # 业务错误码 E_* 与整数退出码
│   ├── config.py             # 可配置阈值/权重/破环策略/来源信任度
│   ├── model.py              # 样本 JSON 解析与引用完整性校验
│   ├── database.py           # sqlite 建表、快照整体替换、版本载荷
│   ├── graph.py              # Tarjan SCC 环检测、环成员枚举、确定性破环、拓扑
│   ├── demand.py             # NumPy 需求矩阵、按职位归一、低支持降权
│   ├── gaps.py               # 缺口识别与严重度三构成项
│   ├── history.py            # 历史案例证据采纳（同职位/跨职位）
│   ├── confidence.py         # 置信度三因子与降分因子明细
│   ├── planner.py            # 前置约束调度、阻塞缺口、证据组装
│   ├── versiondiff.py        # 快照对比 + 单变量反事实边归因
│   ├── engine.py             # 门面 analyze_snapshot / Kernel
│   ├── render.py             # 中文文本报告/表格渲染
│   ├── cli.py                # import/analyze/compare/inspect/demo/selftest
│   └── __main__.py           # python3 -m careerpath
├── samples/                  # 仓库内固定人工构造样本（验收基准）
│   ├── v1/                   # 基线快照（含 1 个可破环、1 条阻塞链、2 条孤立单次边）
│   ├── v2/                   # 修订快照（增/删/改边，驱动版本对比）
│   ├── bad_cycle/            # 严格策略下不可打破的三方环（异常输入夹具）
│   └── student/              # 演示学员、未知技能学员、坏环学员、演示脚本
├── tests/test_kernel.py      # 38 项验收测试（unittest，pytest 亦可收集）
├── artifacts/                # 运行生成的基准产物（报告/JSON/转录/错误输出/日志）
└── var/                      # 本地 sqlite 数据库（运行后生成）
```

## 固定样本设计（人工构造，可逐条核对）

主场景：演示学员 `STU-DEMO-01`（运营转型），技能自评
`S_PY:4, S_EXCEL:5, S_SQL:2, S_HTML:3`；掌握阈值默认 `self_level ≥ 3`，
故已掌握 `S_PY/S_EXCEL/S_HTML`，`S_SQL` 为“部分自评”缺口（熟练度上限 0.4）。
目标职位 `JOB_DA 数据分析师`；另有 `JOB_FE 前端开发工程师` 用于验证
**同一技能跨职位权重分别保留**（`S_VIZ`：DA 计数 57、FE 计数 12）。

样本刻意覆盖任务的每个验收点：

| 构造点 | 位置 | 预期内核行为 |
| --- | --- | --- |
| 2 节点依赖环 `S_SQL↔S_PANDAS`（DE-02 课标权威边 vs DE-07 历史挖掘反向边） | `samples/v1/dependency_edges.json` | 输出环路成员 `[S_PANDAS,S_SQL]` 与边 `DE-02/DE-07`；按来源信任度移除 `DE-07(history_mining=1)`，得到 15 条活跃边的 DAG |
| 不可满足前置 `S_MATH`（不在任何职位要求清单、学员未掌握）→ `S_ML` | DE-06 | `S_ML` 进入 `blocked_gaps`，给出原因与依赖链 `S_MATH→S_ML`，不进入路径、不静默丢弃 |
| 孤立单次需求边 `QE-DA-LLM`、`QE-FE-WEBGL`（raw_count=1 < min_support=5） | `demand_edges.json` | 降权系数 0.5 后仍保留；降权清单逐条给出数值化原因 |
| 跨职位前置链 `S_JS→S_DASH`（DE-16）连带 `S_CSS→S_JS`（DE-12） | 依赖边 | DA 路径引入非直接需求技能 `S_CSS/S_JS`，其需求因子记 0 并在置信度中体现 |
| 8 条历史匹配案例 `HC-001..HC-008`（5 条 DA、3 条 FE） | `history_cases.json` | 同职位/跨职位证据分级采纳；`S_LLM` 仅 `HC-004`；`S_DATA_STORY`(v2) 无任何案例 → 显式“无历史证据” |
| v2 变更：新增 `DE-17 S_MATH→S_STAT`、`DE-18 S_VIZ→S_DATA_STORY`、需求边 `QE-DA-STORY(34)`；删除 `DE-16`、`QE-DA-LLM`；`QE-DA-DASH` 计数 22→70 | `samples/v2/` | 新增推荐 `S_DATA_STORY`；退出 `S_STAT`(转阻塞)/`S_LLM`(需求边删除)/`S_CSS,S_JS`(前置链收缩)；`S_DASH` 位置 6→4；每处归因到具体边变化 |
| 三方环 `S_A→S_B→S_C→S_A` + `cycle_policy=error` | `samples/bad_cycle/` | `E_CYCLE_UNBREAKABLE`，退出码 4，不创建/写入数据库 |

### 基准计算结果（`bash run_acceptance.sh` 应复现）

- v1 缺口严重度排序：`S_DASH 0.5216 > S_VIZ 0.4310 > S_PANDAS 0.3951 > S_ML 0.3927(阻塞) > S_STAT 0.3110 > S_SQL 0.2759 > S_LLM 0.2505`
- v1 路径序列：`S_SQL(1) → S_PANDAS(2) → S_VIZ(3) → S_CSS(4) → S_JS(5) → S_DASH(6) → S_STAT(7) → S_LLM(8)`
- 置信度（阈值 0.6）：仅 `S_LLM=0.4889` 标记需人工复核（历史 1 例→因子 0.333；需求分位 1/9→0.111；拉低分别 0.2000/0.3111）；`S_SQL=1.000`；`S_JS/S_CSS=0.650`（需求因子为 0）。
- 阈值调到 0.8 时，`S_CSS/S_JS/S_DASH/S_LLM` 转为需复核，因子明细逐条列出。
- v2 路径序列：`S_SQL → S_PANDAS → S_VIZ → S_DASH → S_DATA_STORY`；`S_DATA_STORY=0.4278` 且无历史证据，标记复核。

## 计算规则（与业务要求逐条对应）

### 1. 依赖图、环检测与破环（要求 1）

- 边方向 `prerequisite → successor`；每条边持久化 `id/前置/后继/来源 source/note/locked`。
- Tarjan SCC 找环分量，再按“字典序最小成员为起点”枚举初等环，输出环路成员与边 id。
- `cycle_policy="break"`（默认）：循环选择**当前环上来源信任度最低**
  （`config.source_trust`：课标 3 > 专家复核 2 > 历史挖掘 1；同级按边 id）的边停用，
  记录 `broken_edges`（含环路成员、规则、原因），直到 DAG；原边仍保留在
  `dependency_edges` 表与快照载荷中。环上边全部 `locked` 或策略为 `error` 时抛
  `E_CYCLE_UNBREAKABLE`。

### 2. 需求矩阵与降权（要求 2）

- NumPy 矩阵 `W_raw[job, skill] = raw_count`；降权边先得 `adjusted = raw × low_support_discount(0.5)`。
- 按职位**行归一**：`weight = adjusted / Σ adjusted`，每行和为 1；
  同一技能在不同职位行各自保留权重，绝不合并（矩阵同时保留 `raw/adjusted/weight/raw_share`）。
- 降权条件（可配置 `min_support=5`、`isolated_single_count=1`）：
  `raw_count ≤ 1 且 raw_count < min_support` → 降权保留并进入 `downgrade_list`，
  原因文本含边 id、职位/技能、原始计数、阈值、系数与调整计数。
  `1 < raw_count < min_support` 的边仅记 `support_flags` 提示，不降权。

### 3. 缺口与严重度（要求 3）

- 掌握集合 = 学员 `self_level ≥ mastery_level_threshold(3)` 的技能；
  目标职位需求集合来自 `job_requirements.json`（与需求边 1:1 校验）。
- 缺口 = 目标需求 − 已掌握；学员登记但低于阈值的技能（如 `S_SQL:2`）仍是缺口，
  但 `proficiency_ceiling = self_level/5 = 0.4` 降低严重度。
- 严重度（权重和为 1，可在 `config.severity_weights` 配置）：

```
severity = 0.50 × demand_weight
         + 0.25 × (1 − proficiency_ceiling)
         + 0.25 × min(unmet_transitive_prereq_count, prereq_cap=4) / 4
```

每个缺口输出 `components`：三项因子值、三项加权贡献、未满足前置清单（含状态与
“是否被任何职位要求”标记）、`prereq_cap`，贡献之和可反算严重度；排序键
`(-severity, skill_id)`，输出 1-based `rank`。

### 4. 前置约束路径与阻塞报告（要求 4）

- 对每个缺口在**破环 DAG** 上取传递前置闭包；若闭包中存在
  `不在任何职位要求清单 且 学员未达掌握阈值` 的技能（样本中即 `S_MATH`），
  该缺口进入 `blocked_gaps`：给出中文原因、阻塞前置明细与一条 DAG 依赖链，
  绝不静默丢弃。
- 待排集合 V = 所有可路径化缺口及其未掌握前置闭包的并集（跨职位前置如 `S_CSS/S_JS`
  也会纳入）。调度采用带优先级的 Kahn：每步在“全部直接前置已掌握或已入路径”的
  就绪技能中，按 `(锚点最高严重度降序, 支撑锚点数量降序, 技能 id 升序)` 选择，
  位置从 1 递增。
- 生成后逐位置显式校验“每个直接前置 ∈ 已掌握 或 位置更早”，结果在
  `constraint_verification.all_path_constraints_satisfied` 与每个 item 的
  `constraint_check_ok` 中。

### 5. 路径证据（要求 5）

每条路径技能的 `path_evidence` 含：
- `prerequisite_satisfaction`：每个直接前置的状态 `mastered` / `planned_earlier`
  （含路径位置、自评等级、依赖边 id 与来源）与计数小计；
- `target_job_demand`：目标职位需求强度分值 `demand_strength_score`（降权行归一权重）、
  原始计数、原始份额、分位、是否降权、边 id；非直接需求的前置技能显式
  `directly_required_by_target_job=false` 且分值记 0 并说明；
- `history_cases`：采纳案例列表（`case_id/tier=same_job|cross_job/案例当时熟练度/…`）、
  同职位/跨职位计数、`adopted_case_ids`；无案例时 `adopted_case_ids=[]` 且
  `history_evidence_status="无历史证据"`（字段不省略）。

案例采纳规则：案例匹配职位 == 目标职位且学员具备该技能 → `same_job`；
案例匹配其他职位但该职位要求清单含该技能且学员具备 → `cross_job`
（受 `include_cross_job_cases` 开关控制）。

### 6. 置信度与人工复核（要求 6）

```
confidence = 0.35 × prereq_completeness
           + 0.30 × history_score
           + 0.35 × demand_percentile
prereq_completeness = 已满足直接前置数 / 直接前置总数（无前置记 1.0）
history_score        = min(1, 采纳案例数 / history_saturation_k=3)
demand_percentile    = 该技能最终权重在目标职位全部需求技能中的 ≤ 占比（NumPy 计算）；
                       非目标直接需求技能记 0
```

`confidence < threshold`（CLI `--threshold`，默认取样本配置 0.6）即
`needs_manual_review=true`。输出三个因子的 `value/weight/weighted_score/shortfall`
与中文 `review_reasons`（含具体数值与案例 id），不仅给汇总分。

### 7. 版本对比与归因（要求 7）

- 每次 `import` 把样本目录作为**完整快照**写入 `version_snapshots`
  （完整载荷 JSON + SHA-256），并在单事务内整体替换六张工作表；
  对比直接读取两条快照载荷做集合 diff，不做逐字段猜测。
- 先产出原子边变化（依赖边增/删/结构改；需求边按 `(job,skill)` 增/删/计数改；
  仅 note 文本变化归入 `metadata_changes`）。
- 对两版分别用**同一学员/职位/阈值**重算路径，得到新增/退出推荐与位置变动。
- 归因：对每条原子边变化做**单变量反事实回放**（只把该变化施加到旧快照重算），
  结合结构性判定（需求边移除 / 转阻塞 / 前置闭包收缩），为每处推荐变化给出
  `causal_edge_changes`（`change_id` 列表）与 `counterfactual_replays` 证据表。

### 8. 交互入口与异常契约（要求 8）

- `python3 -m careerpath demo` 进入 REPL（`help` 列出命令）；
  支持 `path / gaps / graph / downgrades / evidence [位置|技能ID] /
  confidence [位置|技能ID] / review / threshold <值> / job <ID> /
  student-spec <S:level,..> / diff [旧目录] [新目录] / diff-reasons / export-json`。
  `--script samples/student/demo_session.txt` 可无人值守回放完整演示并生成转录。
- 一次性命令的异常契约（结构化 JSON 输出到 stderr，进程整数退出码，不写结果文件）：

| 业务错误码 | 退出码 | 触发场景 |
| --- | --- | --- |
| `E_UNKNOWN_JOB` | 2 | `--job` 不在职位目录 |
| `E_UNKNOWN_SKILL` | 3 | 学员清单含图中不存在的技能 |
| `E_CYCLE_UNBREAKABLE` | 4 | 成环且严格策略/环边全锁定 |
| `E_DATA_INVALID` | 5 | 样本缺文件/JSON 错/引用完整性或 1:1 对齐失败/熟练度越界 |
| `E_SNAPSHOT_MISSING` | 6 | 库中缺少指定快照或对比不足两个版本 |
| `E_INTERNAL` | 7 | 未预期内部错误（`--debug` 打印堆栈） |

## CLI 参考

```bash
# 导入快照到 sqlite（可重复导入 v1/v2；同 snapshot_id 幂等更新）
python3 -m careerpath import --samples samples/v1 --db var/skillpath.db --json

# 分析（数据源：--samples 目录 / --db [--seq N|--snapshot-id ID]；默认 samples/v1）
python3 -m careerpath analyze \
  [--samples samples/v1] [--db var/skillpath.db] [--snapshot-id SNAP-V1] \
  [--student samples/student/student_demo.json | --student-spec "S_PY:4,S_SQL:2"] \
  [--job JOB_DA] [--threshold 0.6] \
  [--format text|json] [--brief] [--out artifacts/analysis.json]

# 版本对比（两个目录，或 --db 中最近两个快照 / --from-seq --to-seq）
python3 -m careerpath compare --old samples/v1 --new samples/v2 \
  [--student ...] [--job JOB_DA] [--threshold 0.6] [--format json] [--out diff.json]

# 材料检视：jobs / skills / graph（环与 DAG）/ downgrades / snapshots
python3 -m careerpath inspect --what graph --samples samples/v1

# 交互式演示 / 脚本回放 / 内置测试
python3 -m careerpath demo [--samples samples/v1] [--student ...] [--job JOB_DA] \
                          [--threshold 0.6] [--script samples/student/demo_session.txt]
python3 -m careerpath selftest -v
```

## 接入你自己的样本

复制 `samples/v1/` 目录并替换六个 JSON（格式见各文件；`config.json` 可调阈值权重与
破环策略），保证：技能/职位 id 唯一；依赖边端点均在 `skills.json`；
需求边与 `job_requirements.json` 按 `(job,skill)` 一一对应；历史案例的职位与技能
均存在；熟练度为 0–5 整数。然后 `import` → `analyze` 即可。任何校验失败都会以
`E_DATA_INVALID`（退出码 5）列出全部问题且不写入数据库。

## 测试与验收映射

`tests/test_kernel.py` 共 38 个用例，直接对应验收条款：

- `TestSampleEdges`：边关系/来源、需求边原始计数、案例引用完整性；
- `TestCycleDetectionAndBreaking`：环成员、破环边选择、严格策略与全锁定异常；
- `TestDemandMatrix`：按职位权重分离、行归一、降权清单原因、`min_support` 可配置；
- `TestGapSeverity`：排序、掌握阈值、手算分量（含 `S_DASH` 前置数截断）；
- `TestPathConstraints`：确定性序列、逐条前置满足、关键链先后、阻塞缺口与依赖链；
- `TestEvidenceAndConfidence`：证据字段完整性、`S_LLM` 因子数值、跨职位证据、
  v2 无历史显式标记、阈值 0.8 复核行为、加权和一致性；
- `TestVersionDiff`：边变化集合、增/退/顺序、归因到 `change_id`、反事实回放；
- `TestSqliteSnapshot`：整体替换、表内容随快照切换、库内 v1 重算与目录一致、坏环不写库；
- `TestMiniHandBuiltCase`：独立最小算例核对公式；
- `TestCliExitCodes`：子进程验证退出码 2/3/4、错误不写 `--out`、JSON/对比/演示脚本/REPL。

`artifacts/` 中保存了 `run_acceptance.sh` 的基准产物：`report_v1.txt`（完整报告）、
`analysis_v1.json`（完整结构化结果）、`version_diff.txt/.json`、
`demo_transcript.txt`（交互回放）、`error_*.err`（异常契约输出）与 `unittest.log`。
