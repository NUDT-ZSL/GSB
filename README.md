冰川观测数据管理员负责汇总高山站点的冰温剖面观测记录：各站点在通信条件允许时断续上报，每次上报带一个到达批次号，同一站点同一时段可能被迟到批次覆盖。管理员手上一张记录表按站点编码、观测时段、要素类型、读数与到达批次组织，站点分布高度偏斜，少数站点占了大量记录，另一些站点只有零星几条。观测员按站点前缀加时段范围加要素筛选提交典型查询，需要看到命中记录按观测时段与记录主键稳定排序的结果，还要清楚每条查询是走了复合索引前缀覆盖还是回退顺序扫描、为什么回退。迟到批次到达后，部分查询的命中集合会变化，管理员必须确认重估后的访问路径与全量重算一致，才能放心对外发布剖面汇总。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，仅使用标准库模块（sqlite3、argparse、random、json 等），无需安装第三方包或启动外部服务。
在空工作目录中创建程序入口与样本、诊断表所需目录，运行命令即可生成固定种子样本并执行四个阶段。

业务要求：
1. 从固定种子生成高山站点断报观测流：站点编码带共同前缀，站点间记录密度呈明显偏斜，每批记录带到达批次号，并构造若干迟到批次使特定站点在较早时段追加记录；同一份种子必须复现完全相同的记录、批次与查询模板。
2. 解析观测员提交的每条查询模板，把站点前缀匹配、时段闭区间与要素等值条件拆成谓词列表，并对候选取复合索引声明逐列判断哪些首列前缀真正被谓词覆盖、哪些列在命中后仍需回表取值，输出逐查询的覆盖判定明细。
3. 依据记录分布估算每条候选访问路径的键比较次数与回表页面代价，与顺序扫描基准代价比较后给出唯一裁决路径与可复算的代价构成，并保证站点前缀为空或时段范围覆盖全表这类退化查询能识别为不走索引。
4. 按选定路径执行查询，返回命中记录并按观测时段升序、记录主键升序稳定排序，同一查询在不同批次快照下除新增迟到记录外相对顺序不得变化。
5. 对每条查询以顺序扫描结果作为独立基准逐条比对命中集合与排序键顺序，输出差异清单以及无法走索引时的回退原因，覆盖判定与执行结果必须对应。
6. 迟到批次入库后按站点与时段圈定受影响的查询集合，重新判定覆盖与代价并重估访问路径，重估结果需与同一数据状态下的全量重算逐查询一致，输出受影响查询清单与重估前后路径对照。
7. 将每条查询的谓词展开、覆盖判定、代价构成与回退原因持久化到 SQLite 诊断表，跨批次追加写入后可按查询与批次号检索历史裁决记录，供后续重估对照。
8. 提供命令行入口执行样本生成、查询裁决、顺序扫描核对与迟到批次重估四个阶段，在输入种子或候选索引声明非法时以整数退出码和可读诊断给出拒绝，而不是产生错误裁决。

验收：
以顺序扫描为基准逐查询核对命中与排序，验证覆盖判定分支、代价可复算性及迟到批次重估与全量重算一致。

---

# 实现与运行指南（glacier 观测裁决系统）

本目录已按上述任务实现一个**仅使用 Python 标准库**（`sqlite3`、`argparse`、`random`、`json`、`math`、`dataclasses` 等）的完整系统，无需第三方包、无需外部服务。Python 3.9+ 即可运行（开发环境为 Python 3.14 + SQLite 3.46）。

## 一键运行

```bash
cd /home/liang/feedback/uid42a8691e-default-936
python3 run.py            # 不带子命令等价于 all：固定种子 20240715 跑完四个阶段
# 或
./run.sh all --seed 20240715
# 独立端到端验收（54 项断言，含负面输入与独立重算）
python3 scripts/acceptance_check.py
```

四个阶段也可分别执行（严格按顺序，状态保存在 `data/glacier.db`）：

```bash
python3 run.py generate   --force --seed 20240715 [--indexes config/index_declarations.json]
python3 run.py adjudicate [--indexes config/index_declarations.json]
python3 run.py verify
python3 run.py reevaluate [--indexes config/index_declarations.json]
python3 run.py history --query Q09-S001-JUN-ICE-LATE [--batch-no 6|8] [--json]
```

## 目录与产物

- `run.py` / `main.py` / `run.sh`：命令行入口（三种入口等价）。
- `glacier/`：核心包。
  - `samplegen.py`：固定种子样本生成（偏斜站点流、6 个初始批次、2 个迟到批次、14 条查询模板）。
  - `predicates.py`：查询模板解析为 `station_code` 前缀 / `obs_time` 闭区间 / `element` 等值谓词。
  - `coverage.py`：候选复合索引逐列前缀覆盖判定。
  - `cost.py`：基于真实分布统计的键比较与回表页面代价模型。
  - `adjudicator.py`：退化识别、代价比较、确定性唯一裁决与指纹。
  - `executor.py`：按裁决路径用 `INDEXED BY` / `NOT INDEXED` 执行，并按 `(obs_time, record_id)` 稳定排序。
  - `verify.py`：顺序扫描独立基准的集合/排序逐条比对与路径对应检查。
  - `storage.py`：SQLite 业务表 + 四张诊断表。
  - `pipeline.py`：四阶段编排与报告落盘。
- `config/index_declarations.json`：6 条候选复合索引声明（含列序不同的对照与一条覆盖索引、一条首列不覆盖的对照）。
- `data/`：`glacier.db`（业务表 + 诊断表）、`sample_manifest.json`（全量样本，同种子字节级复现）、`query_templates.json`、`late_batches.json`。
- `reports/`：`generate_summary.json`、`adjudication_initial.json`（B06 全量裁决明细）、`verification_initial.json`（B06 核对差异清单）、`reevaluate.json`（B08 受影响清单与前后对照/一致性）、`acceptance_summary.json`（验收脚本结果）。
- `scripts/acceptance_check.py`：端到端验收脚本，退出码 0 表示全部检查通过。

## 样本设计（种子 `20240715`）

- 12 个站点共享前缀 `GLAC-ALP-`（`GLAC-ALP-001..012`），初始记录数 `3200,1500,900,620,430,300,210,150,105,60,28,12`，首站占比约 42.6%，末两站仅 40 条。
- 初始 7515 条记录分布在 2024-06..08，按 6 个到达批次 B01..B06（通信窗口）组织；要素含 `ice_temp/air_temp/snow_depth/wind_speed`。
- 迟到批次 B07（`GLAC-ALP-001` 6 月上旬 220 条冰温为主）与 B08（`GLAC-ALP-002/003` 6 月上中旬 55+25 条）共 300 条，批次号更大但观测时段更早。
- 14 条模板覆盖：单站/多站前缀、宽前缀窄时段、稀疏站点、稀疏要素、空前缀、时段覆盖全表、以及 5 条会被迟到批次改变命中集合的查询（Q05/Q07/Q09/Q10/Q13）。
- 只用一个 `random.Random(seed)` 按固定顺序取数；验收脚本对同种子两个独立目录的 `sample_manifest.json` 做字节级比对。

## 裁决模型（可复算）

覆盖判定对每条候选索引逐列输出角色：`leading_equality_seek`、`leading_prefix_collapsed_equality`（前缀在分布中只命中一个站点编码时折叠为等值）、`leading_prefix_range`、`leading_range_terminator`、`equality_seek`、`range_terminator`/`range_terminator_prefix`、`residual_index_filter`（seek 终止后的索引残余过滤）、`unpredicated_column`、`leading_uncovered`。首列无有效谓词的索引 `eligible_for_seek=false`，不参与赢家选择。

退化短路（业务硬规则，报告保留纯代价最优路径作为对照）：
- `station_prefix == ""` → `degenerate_empty_station_prefix`；
- 时段闭区间覆盖当前表 `[MIN(obs_time), MAX(obs_time)]` → `degenerate_full_time_range`（如 Q03/Q05）。

代价构成（权重常量随结果持久化，JSON 内含全部输入与公式）：

```
key_comparisons = 树下降高度 + E * 索引侧谓词权重和 + L * 表上缺失谓词权重和 + H*ceil(log2 H) 排序估计
total_cost = key_comparisons*1 + index_page_reads*2 + table_page_reads*page_weight
```

- `E`：seek 前缀谓词命中的索引条目数（用当前数据 `COUNT` 精确估计；首列未覆盖时 E=N）。
- `L`：回表行数——存在索引未覆盖的过滤列时为索引侧幸存行数；否则为最终命中数 H；覆盖索引（投影列全在索引中，`record_id` 由 rowid 隐式携带）时 L=0。
- 回表页面用随机访问不同页期望数 `ceil(P*(1-exp(-L/P)))`；顺序扫描页权重 3、随机回表页权重 12、索引页权重 2。
- 选择规则：退化查询直接 `SEQSCAN`；否则在 `eligible` 索引中按 `(total_cost, key_comparisons, 回表页, 索引页, seek 列数, 站点首列优先, 索引名)` 确定性排序，最优索引严格小于顺序扫描代价才采用，否则回退 `SEQSCAN` 并给出 `cost_not_favorable_to_index` 原因。本次样本的 14 条查询中 11 条走复合索引、3 条退化回退顺序扫描。

执行与核对：选定路径通过 `INDEXED BY "<索引名>"`（顺序扫描用 `NOT INDEXED`）真实下推 SQLite 执行，SQL 始终带全部谓词；结果在 Python 中按 `(obs_time ASC, record_id ASC)` 显式稳定排序。`verify` 阶段用独立的 `NOT INDEXED` 顺序扫描结果逐条比对键集合与键序列，并校验 `EXPLAIN QUERY PLAN` 与裁决路径对应（覆盖索引计划为 `USING COVERING INDEX`）。

迟到重估：B07/B08 入库后，按“迟到记录与查询谓词的交集计数”圈定受影响查询；对全部 14 条在同一数据状态下全量重算并追加 B08 诊断，对受影响查询再做一次完整重估，用裁决指纹逐查询比对；并用 `hit_snapshot` 中 B06/B08 的有序键验证“B08 序列剔除迟到 `record_id` 后与 B06 完全一致”。

## 诊断表与历史检索

- `adj_run`：每查询每快照一行，含 `predicates_json / coverage_json / costs_json / decision_json / explain_plan_json`，按 `(query_id, snapshot_batch_no, run_id)` 索引，跨批次追加。
- `hit_snapshot`：每查询每快照的有序键与完整行 JSON。
- `verification_run`：顺序扫描核对结果与差异 JSON。
- `reeval_compare`：受影响标记、新增数、前后路径、`consistent`、`order_stable` 与明细。
- 检索示例：`python3 run.py history --query Q09-S001-JUN-ICE-LATE --json` 可同时看到 B06（初始水位）与 B08（迟到后水位）两条裁决。

## 退出码

- `0` 成功；`2` argparse 参数错误；`3` 种子非法（非非负整数/越界）；`4` 候选索引声明非法（JSON 错误、未知列、空列、重名/重复列等）；`5` 状态或数据库错误（如未生成即裁决）；`6` 核对/一致性断言失败。所有拒绝均向 stderr 输出可读中文诊断，不产生错误裁决。

## 验收结果

`python3 scripts/acceptance_check.py` 执行 54 项检查，覆盖：非法种子/索引的退出码、同种子字节级复现、偏斜分布、14 条查询谓词与全部覆盖分支、3 条退化查询回退、代价算术与重选一致性、双快照命中/排序/路径对应全通过、B08 独立全量重算与持久化裁决一致、受影响集合独立圈定、跨快照顺序不变性、诊断表历史检索与一键入口。最新结果见 `reports/acceptance_summary.json`（`"failed": 0`）。
