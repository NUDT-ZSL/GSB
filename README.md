# 技能相邻候选岗位推荐与可解释度分桶采样（`skillrec`）

面向就业研究机构的 **职位—技能—履历异构关联图** 推荐流水线：固定种子在本地生成度分布极不均衡的图；按节点度做幂次区间分桶，在固定预算内为每个目标职位抽取定长邻居；热门高权桶经**降权配额**而非整桶占位；按边类型做加权均值融合并拼接偏好向量；归一化后与候选岗位特征计算余弦相似度并稳定排序；为每个候选输出**可加回溯的逐邻居贡献分解**；对空邻域、预算缺口、类型缺失、范数降级等情况显式标记并汇总覆盖报告；重复执行与按目标分片合并的结果逐字段一致。

所有数据与样本均由程序本地生成或来自人工夹具，不依赖外部数据或服务。运行依赖仅 `NumPy`（测试使用 `pytest`）。任务书原文保存在 `docs/TASK_PROMPT.md`。

## 快速开始

```bash
python3 -m pip install -r requirements.txt   # 仅需 numpy>=2.0

# 一键端到端演示（生成 -> 校验 -> 全量/重复/3 分片 -> 合并 -> 比对）
bash scripts/run_demo.sh

# 验收：人工小图精确核对 + 确定性/分片 + 非法图业务码（写 artifacts/acceptance_report.json）
bash scripts/run_acceptance.sh
```

分步 CLI：

```bash
python3 -m skillrec.cli generate --out data/graph_seed_20261202.json --seed 20261202
python3 -m skillrec.cli validate --graph data/graph_seed_20261202.json --report out/validation_report.json
python3 -m skillrec.cli run --graph data/graph_seed_20261202.json \
    --config configs/default.json --out out/full
python3 -m skillrec.cli run --graph data/graph_seed_20261202.json --config configs/default.json \
    --out out/shard0 --shard-index 0 --shard-count 3
python3 -m skillrec.cli merge --inputs out/shard0 out/shard1 out/shard2 --out out/merged
python3 -m skillrec.cli compare --a out/full/result_bundle.json --b out/merged/result_bundle.json
```

## 目录结构

```text
skillrec/
  schema.py         # 常量、默认配置与配置校验
  errors.py         # 业务退出码与定位错误对象工厂
  graph_io.py       # JSON 读写 / bundle 加载
  validate.py       # 图校验：邻接项数=度数声明、悬空边、缺节点、重复边
  buckets.py        # 节点度 -> 幂次区间桶 + 热门桶降权系数
  sampling.py       # 异构关联池构建 + 桶配额确定性采样
  aggregate.py     # 按边类型加权均值 + 拼接偏好向量 + 缺失零占位
  rank.py           # 范数阈值归一化 + 余弦排序 + 稳定二级键
  contributions.py  # 逐邻居可加贡献账目
  coverage.py       # 采样覆盖报告（JSON + Markdown）
  report.py         # 面向研究员的 recommendations.md
  pipeline.py       # 端到端编排、分片合并、产物写出、结果深比较
  generator.py      # 固定种子偏态异构图生成器（含异常场景节点）
  acceptance.py     # 8 项验收检查（python -m skillrec.acceptance）
  cli.py            # generate / validate / run / merge / compare
tests/
  fixtures/hand_graph.json   # 人工构造、数字可手算的小型验收图
  test_acceptance.py         # pytest 包装
configs/default.json         # 预算 K、降权 λ、通道、容差、范数阈值
scripts/run_demo.sh / run_acceptance.sh / verify.sh
docs/TASK_PROMPT.md          # 原始任务书
data/                        # 生成的固定种子输入样本
out/full|repeat|shard*|merged/  # 各次运行产物
artifacts/acceptance_report.json
```

## 输入图格式

单个 JSON 文件，顶层包含 `meta`、`nodes`、`edges`、`adjacency`、`degree_decl`：

```json
{
  "format": "skill-assoc-graph/v1",
  "meta": {"seed": 20261202, "feature_dim": 12, "block_dim": 4,
           "channels": ["job_skill", "skill_skill", "resume_skill"]},
  "nodes": [{"id": "job:j000", "type": "job", "features": [0.1, "..."]},
            {"id": "skill:s000", "type": "skill", "features": ["..."]},
            {"id": "resume:r000", "type": "resume", "features": ["..."]}],
  "edges": [{"id": "e0000", "type": "job_skill", "source": "job:j000",
             "target": "skill:s007", "weight": 1.2}],
  "adjacency": {"job:j000": ["e0000"]},
  "degree_decl": {"job:j000": 1}
}
```

- 边类型固定为 `job_skill`（职位—技能）、`skill_skill`（技能—技能）、`resume_skill`（履历—技能）。
- 所有节点特征长度固定为 `feature_dim = 通道数 × block_dim`；第 `c` 个边类型通道使用每个节点特征的第 `c` 个块 `[c·block_dim:(c+1)·block_dim]`，因此拼接后的偏好向量与候选职位特征同维，可直接余弦比较。
- `adjacency[node]` 是该节点关联的边编号清单；`degree_decl[node]` 必须等于其邻接项数。

## 采样语义（需求 2）

对每个目标职位 `t`，采样池是其**类型化关联记录**，沿异构图的三条元路径确定性展开：

1. `job_skill`：与 `t` 直接相连的技能（职位—技能）；
2. `resume_skill`：与 `t` 的直接技能相连的履历（职位—技能—履历证据链）；
3. `skill_skill`：与 `t` 的直接技能相连的其他技能（职位—技能—技能关联）。

每条池记录保留具体 `edge_id`、`neighbor_id`、边类型、邻居全图度、度桶与权重。池内按 `(通道, 边类型, edge_id, neighbor_id)` 全序排序，与哈希或进程状态无关。

- **幂次分桶**：度 `d≥1` 归入 `k=⌊log2 d⌋` 的桶 `pow2_k`，区间 `[2^k, 2^(k+1))`（整数即 `[2^k, 2^(k+1)-1]`）；度 0 归入 `degree_0`。
- **热门桶降权**：每条记录采样权重 `q_i = edge_weight_i · 1/(1 + λ·k_bucket)`；桶越热权重越低（默认 `λ=1.0`：`pow2_2` 折扣 1/3，`pow2_7` 折扣 1/8）。
- **定长预算 K**：池大小 `n≤K` 时全部入样并登记缺口 `K−n`；`n>K` 时把 K 个名额按各桶**权重和**做最大余数比例分配，带桶容量上限与溢出再分配；桶内按 `(-sample_weight, edge_id, neighbor_id)` 确定性取前 `q_b` 个。热门高权桶不会整桶优先占位，低频技能/履历节点保留名额。
- 采样是纯函数，无随机数全局状态：同输入同配置重复运行、按目标 strided 分片（`targets[i::n]`）后合并，结果逐字段相同。

## 融合、排序与贡献账目（需求 3–5、7）

设通道 `c`（边类型）采样集合为 `I_c`，记录权重 `q_i`，通道权重和 `Q_c=Σq_i`，邻居特征块为 `x_{i,c}`，候选职位 `j` 的对齐特征块为 `f_{j,c}`：

```text
μ_c   = Σ_{i∈I_c} (q_i / Q_c) · x_{i,c}          # 同类型加权均值；无邻居 -> 零块 + present=false
p     = concat(μ_0, μ_1, μ_2)                     # 逐目标偏好向量（固定维度）
p̂     = p / ||p||  （||p|| ≥ norm_eps）；否则 p̂=0 且 preference_degraded=true
score(t,j) = p̂ · (f_j / ||f_j||)                  # 余弦相似度
```

稳定排序键为 `(-score, candidate_id)`；浮点完全相等的并列候选按职位 id 升序，输出 `rank/tied/tie_group`。

贡献分解按同一代数恒等式构造，每个采样邻居对候选 `j` 的贡献为：

```text
contrib_{i→j} = (q_i / Q_{c(i)}) · (x_{i,c(i)} · f_{j,c(i)}) / (||p|| · ||f_j||)
Σ_i contrib_{i→j} = score(t,j)
```

每条贡献记录保留 `edge_type`、`bucket/bucket_index/bucket_range_label`、`sample_weight`、`weight_share_in_channel`、使用的特征块与 `status`。系统用 `math.fsum` 求和并与得分比较，相对容差 `contrib_tol=1e-8`；超差则该候选标记 `explainable=false`（`CONTRIBUTION_UNEXPLAINABLE`）。范数低于 `norm_eps=1e-12` 时不做除法：偏好输出零向量与降级标记，受影响候选得分定义为 `0.0`，所有贡献置 0 并带 `degraded/status=zero_due_to_degraded_norm`，标记传播到 `rankings.json` 与 `contributions.json`。候选职位特征范数过小同样按 0 分处理并标记 `CANDIDATE_DEGENERATE`。

## 校验错误对象与退出码（需求 1）

`validate.py` 输出结构化错误对象 `{code, message, node_id?, edge_id?, edge_ids?, details?}`；CLI 校验失败时把错误对象 JSON 打到 stderr 并以业务码 **2** 退出，合法图才进入采样。

| 错误码 | 含义 | 定位字段 |
| --- | --- | --- |
| `E_DANGLING_ADJACENCY_EDGE` | 邻接清单引用不存在的边编号 | `node_id` + `edge_id` |
| `E_DANGLING_EDGE_ENDPOINT` | 边指向不存在的节点 | `edge_id` + 缺失端点 `node_id` |
| `E_DUPLICATE_EDGE` | 同 `(type,source,target)` 重复边 | `node_id`(源) + `edge_ids` |
| `E_DUPLICATE_EDGE_ID` / `E_DUPLICATE_NODE_ID` | 编号重复 | `edge_id` / `node_id` |
| `E_DEGREE_MISMATCH` | 邻接项数与度数声明不一致 | `node_id` + 声明/实际值 |
| `E_ADJACENCY_NOT_INCIDENT` | 邻接边与节点无关联 | `node_id` + `edge_id` |
| `E_UNKNOWN_NODE_TYPE` / `E_UNKNOWN_EDGE_TYPE` / `E_FEATURE_DIM` / `E_EDGE_WEIGHT` | 结构/特征/权重非法 | 对应节点或边 |

退出码：`0` 成功；`2` 图非法（业务校验码）；`3` 配置/参数错误；`4` 输入文件/JSON 错误；`5` 内部错误。

## 覆盖报告（需求 6）

`coverage_report.json` / `coverage_report.md` 汇总每目标标记与缺口：

- `EMPTY_NEIGHBORHOOD`：池为空，缺口=K，原因 `empty_neighborhood`；
- `BUDGET_SHORTFALL`：`0<n<K` 全量入样仍缺槽位，给出 `gap=K-selected` 与原因 `pool_size_below_budget`；
- `BUDGET_BELOW_MAX_DEGREE_SCALE`：`K < 最大度桶候选数`（同时记录最大邻居度），提示热门桶规模风险与降权配额的必要性；
- `TYPE_MISSING_AFTER_SAMPLING`：采样后某边类型计数为 0（区分池内即无 / 采样未中），对应零块占位；
- `PREFERENCE_DEGRADED` / `CANDIDATE_DEGENERATE` / `CONTRIBUTION_UNEXPLAINABLE`：数值降级与账目异常传播。

`gap_targets` 逐条列出目标、预算、池大小、实采数、缺口与原因；`marker_counts` 给出计数汇总。

## 输出产物（每个运行目录）

| 文件 | 内容 |
| --- | --- |
| `result_bundle.json` | 规范化总束：配置、图 meta、逐目标 sampling/preference/ranking/contributions、coverage、manifest（合并/比对的权威载荷） |
| `neighbor_samples.json` | 逐目标采样记录：桶汇总、配额、标记、选中邻居与完整候选池（可复查） |
| `neighbor_list.csv` | 选中邻居扁平清单（目标、边、类型、邻居、度、桶、折扣、采样权重、桶内名次） |
| `preferences.json` | 逐目标偏好向量、范数、降级标记、各通道均值与缺失事实 |
| `rankings.json` | 逐目标候选排序列表：rank、score、并列组、降级标记 |
| `contributions.json` | 逐目标×候选的逐邻居贡献账目与闭合检查 |
| `coverage_report.json/.md` | 采样覆盖与缺口报告 |
| `recommendations.md` | 研究员可读的 Top 候选 + 第一名逐邻居贡献表 |
| `validation_report.json` | 图校验报告（错误/警告/度分布统计） |

## 验收证据（验收标准）

`tests/fixtures/hand_graph.json` 是人工构造的 13 节点 / 11 边小图（3 通道、块维 1，特征为小整数）。运行 `python3 -m skillrec.acceptance` 的 8 项检查全部通过，报告写入 `artifacts/acceptance_report.json`：

1. `hand_graph_validates`：人工图零错误通过校验；
2. `hand_exact_neighbors_ranking_contributions`：目标 `j1`、K=6 时选中集合严格等于手算的 6 条 `(edge,neighbor)`（`e0→s1, e1→s2, e8→s4, e9→s3, e5→r1, e6→r2`）；偏好 `[7/5, 9/4, 3/2]`、范数 `√3709/20`；排序 `j2=j4≈0.9764459 > j3≈0.6734178`，`j2/j4` 特征相同触发精确并列并按 id 定序；逐邻居贡献与 `16/√11127` 等手算值逐项一致且和等于得分；
3. `overbudget_quota_downweighting`：目标 `j2`、K=2 时配额 `{pow2_0:1, pow2_1:1, pow2_2:0}`，精确选中 `e8→s4`（冷桶）与 `e5→r1`（中桶最高权），两个热门 `pow2_2` 直连技能 `e2/e3` 零名额，且 `job_skill` 通道采样后为 0 被标记；
4. `coverage_and_degradation_markers`：`j0` 空邻域 + 三类型缺失 + 降级；`jz` 缺口 8、`resume_skill` 缺失、零范数降级；`j1/j2` 缺口 4/3；标记计数 `{BUDGET_SHORTFALL:3, EMPTY_NEIGHBORHOOD:1, PREFERENCE_DEGRADED:2, TYPE_MISSING_AFTER_SAMPLING:4}`；降级目标所有候选得分 0 且贡献置 0；
5. `determinism_repeat_and_shard_merge`：同配置重复运行 `results` 相等；2 分片与 4 分片合并后目标顺序、`results`、`coverage` 与整体执行完全相等；
6. `invalid_graph_error_objects_and_exit_code`：悬空边编号、端点不存在、重复边、度数不符四类变异均产生带 `node_id/edge_id/edge_ids` 的错误对象，CLI 子进程退出码均为 2；
7. `generated_graph_integration`：固定种子生成图（153 节点 / 528 边，最大度 131，存在度 1 节点）校验通过；48 目标×48 候选共 2304 个候选账目全部可解释；重复与 3 分片合并一致；特殊场景节点标记齐全；
8. `cli_repeat_and_shard_e2e`：CLI 全量重复产出的 `result_bundle.json` 字节级相同；2 分片 + `merge` + `compare` 退出码 0 且无差异。

`scripts/run_demo.sh` 在主样本上还验证了 `out/full` 与 `out/repeat` **字节级一致**、与 `out/merged` 语义一致；`scripts/verify_artifacts.py` 用独立只读逻辑复核落盘产物：48 目标 × 48 候选共 2304 个账目、25680 条贡献记录全部在容差内闭合，覆盖计数自洽（`bash scripts/verify.sh` 一键执行全部检查）。

## 确定性契约

- 生成器使用 `numpy.random.default_rng(seed)`，种子固定（默认 `20261202`）；
- 采样/归约/排序不依赖随机数与遍历顺序：池与桶内均有显式全序键，浮点运算顺序固定；
- 分片为目标列表的 strided 切分，每片只处理自己的目标，节点级累加器不跨片共享；合并按全局位置 `g → shard = g mod n, local = g // n` 交错复原顺序；
- 产物不含时间戳/主机名，重复运行目录可 `diff -r` 逐字节比对。

## 环境

开发与验证环境：Linux/WSL，Python 3.14.4，NumPy 2.5.5，pytest 9.2.0。代码仅使用 NumPy 与 Python 标准库；`requirements.txt` 声明 `numpy>=2.0`。
