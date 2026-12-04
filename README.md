# GSB 机场地面保障索引选型

本项目实现一个仅依赖 Python 3 标准库与 `sqlite3` 的机场地面保障事件索引选型流程。它按固定种子生成到达流和班组查询模板，逐时段统计真实负载，估算候选索引的读取代价与维护代价，生成分段配置、非阻塞切换安排、无索引扫描对照验证、全索引基线收益报告，以及追加批次后的增量/全量决策对比。

## 运行环境

- Linux / WSL Ubuntu
- Python 3.10+（已在 Python 3.14 上运行）
- 全部依赖来自标准库，无需 `pip install`，无需外部数据库服务

## 快速运行

在工作目录执行：

```bash
python3 run.py all
```

该命令会重建 `artifacts/` 下的样本数据库、JSON 配置和完整报告。默认固定种子为 `20261205`。也可以显式指定种子和输出目录：

```bash
python3 run.py all --seed 20261205 --out artifacts
```

单独执行各阶段：

```bash
python3 run.py generate      # 生成配置、事件流、基础 SQLite 库与全候选索引库
python3 run.py analyze       # 时段统计、索引选型、裁剪、切换安排、验证与报告
python3 run.py incremental   # 追加固定种子批次并比较增量/全量决策
python3 run.py verify        # 重新执行无索引扫描对照
python3 -m unittest discover -s tests -v
```

`incremental` 依赖 `all` 已生成的基础产物。追加批次写入独立的 `events_incremental.db`，不会改写基础 `events.db`，因此重复运行是可复现的。

## 时段与负载模型

逻辑时刻使用一天内分钟数 `0..1439`，时段为半开区间 `[start, end)`：

| 时段 | 边界 | 负载特征 |
|---|---|---|
| `P0` 凌晨低谷 | `[0, 360)` 00:00–06:00 | 极低查询量，写入维护权重高 |
| `P1` 早高峰 | `[360, 600)` 06:00–10:00 | 多班组集中、查询量最高 |
| `P2` 午后平稳 | `[600, 960)` 10:00–16:00 | 查询量中等、写入权重较高 |
| `P3` 晚高峰 | `[960, 1200)` 16:00–20:00 | 外场班组集中、查询量高 |
| `P4` 深夜低谷 | `[1200, 1440)` 20:00–24:00 | 极低查询量、维护代价占主导 |

事件字段为 `arrival_seq`、`team`、`service_type`、`flight_no`、`event_time`、`batch_id`。到达序号必须严格递增；事件时刻必须落在某个时段内。生成的基础流附带确定性审计探针，用于输出三类拒绝原因：

- `event_time_outside_periods`
- `duplicate_arrival_seq`
- `arrival_seq_gap`

## 统计输入

`period_stats.json` 对每个时段输出：

- 总记录量与到达序号范围
- 各班组记录量、占比、班组查询模板权重汇总
- 各保障类型记录量、取值分布与选择率
- 班组×保障类型联合计数
- 每条班组查询模板的匹配记录量、选择率与实际查询量
- 数据库摄取审计与拒绝原因

索引代价估算只读取该统计文档与配置中的声明权重，不再访问原始事件行。`consistency.json` 会用 SQL 重新核对时段总量、班组/类型分布、每条模板的匹配行数与选择率，验收结果为 `passed: true`。

## 候选索引与代价模型

候选清单见 `artifacts/config.json` 的 `index_candidates`：

- `idx_team(team)`
- `idx_team_service(team, service_type)`
- `idx_team_service_time(team, service_type, event_time)`
- `idx_team_time(team, event_time)`
- `idx_service_team(service_type, team)`
- `idx_service(service_type)`

代价分项：

- 索引读取代价：`seek_fixed + index_scan_row * prefix_rows`
- 回表代价：`table_lookup_row * prefix_rows`
- 残余过滤代价：`residual_filter_row * residual_rows`
- 维护代价：`record_count * sum(key_width) * maintenance_row_key_unit`
- 总代价：`read_weight * read_cost + write_weight * maintenance_cost`
- 全索引基线额外计入每个活跃索引的查询开销，反映固定索引在并发查询下的缓存/元数据/锁竞争成本

每个时段先对所有候选输出读取代价、回表代价、维护代价、合并总代价、净收益和排名。代价相同时按候选清单的 `declared_order` 固定裁决。随后裁剪冗余候选：

- 若候选键是另一个入选索引的前缀，或被入选索引的已有前缀完整覆盖，标记为 `prefix_key`
- 若其模板集合已由其他入选索引完整承接，标记为 `query_service`
- 若移除后只能回退，标记为 `full_scan_fallback`

`selection.json` 和 `final_config.json` 同时给出初始入选、最终配置、淘汰清单、每条的覆盖关系和每个查询模板的最终路由。任何模板都必须路由到某个索引或全表扫描。

## 无索引对照验证

- `events.db`：只含事件与审计表，不建立任何候选二级索引，作为独立顺序扫描参考路径。
- `indexed.db`：基础事件库的副本，建立全部候选索引，按选定配置使用 `INDEXED BY` 指定索引路径。

`verification.json` 对每个时段配置、每条班组查询模板比较两条路径：

- 行数必须一致；
- 按 `event_id` 归一后，`event_id`、`arrival_seq`、`team`、`service_type`、`flight_no`、`event_time` 内容必须一致；
- SQL 返回顺序被忽略；
- 若不一致，输出首个差异时段、模板、记录键以及参考路径和索引路径各自的行内容。

当前固定种子样本的结果为 `all_match: true`、`first_difference: null`。

## 切换安排

`switch_plan.json` 对相邻时段生成在线非阻塞切换：

- 先计算目标索引的构建与回填代价，按代价升序（相同则按声明次序）安排构建；
- 每个步骤给出逻辑开始/完成时刻、回填行数、构建代价和持续时间；
- 在原子切换时刻之前，查询继续由旧配置或全表扫描承接；
- 切换后再停用不再需要的旧索引；
- `blocking_queries` 恒为 `false`。

## 收益报告

`report.json` / `report.md` 将分段配置与固定全索引基线逐时段对照，输出：

- 基线读取代价、维护代价、总代价与查询延迟估算；
- 分段配置对应分项；
- 读取收益分量、维护收益分量、该时段收益差值、累计收益；
- 收益来源：`read_cost_reduction`、`maintenance_cost_reduction` 或 `mixed`；
- 是否建议采用分段配置及判断依据。

在默认样本中，早/晚高峰的收益主要来自读取代价下降，低谷主要来自维护代价下降，整体建议采用分段配置。

## 增量批次

`incremental.json` 追加固定种子批次后：

- 依据新增事件的到达序号与时段边界圈定受影响时段；
- 只重算受影响时段统计和候选代价，其他时段沿用原决策；
- 对增量结果与全量重算逐时段、逐候选比较最终配置与代价分项；
- 输出 `first_divergence`；当前样本为 `null`，`consistent: true`；
- 增量配置同样执行无索引扫描对照，结果写入 `verification_incremental.json`。

默认批次只新增 `P1`、`P2`、`P4` 的事件，因此 `P0`、`P3` 沿用旧决策，`P1`、`P2`、`P4` 重新统计和重估。

## 主要产物

| 文件 | 内容 |
|---|---|
| `artifacts/config.json` | 种子、时段、负载、查询模板、候选索引、代价参数 |
| `artifacts/stream/base_events.jsonl` | 固定种子基础事件流 |
| `artifacts/stream/base_audit_probes.jsonl` | 用于拒绝原因审计的确定性异常探针 |
| `artifacts/events.db` | 无二级索引参考库 |
| `artifacts/indexed.db` | 全候选索引验证库 |
| `artifacts/period_stats.json` | 逐时段统计与摄取审计 |
| `artifacts/consistency.json` | 统计与 SQL 重算一致性 |
| `artifacts/selection.json` | 候选排名、代价分项、入选/淘汰依据 |
| `artifacts/final_config.json` | 最终分段配置与模板路由 |
| `artifacts/switch_plan.json` | 非阻塞切换安排 |
| `artifacts/verification.json` | 基础库无索引对照 |
| `artifacts/report.json` / `report.md` | 全索引基线收益报告 |
| `artifacts/events_incremental.db` | 追加批次后的数据库副本 |
| `artifacts/indexed_incremental.db` | 增量库的全候选索引验证副本 |
| `artifacts/incremental.json` | 受影响时段、增量/全量逐候选对比 |
| `artifacts/selection_incremental.json` | 增量决策（受影响重算、其余沿用） |
| `artifacts/selection_full_incremental.json` | 追加批次后的全量重算决策 |
| `artifacts/verification_incremental.json` | 增量配置无索引对照 |

## 验收命令

```bash
python3 run.py all
python3 run.py verify
python3 -m unittest discover -s tests -v
```

验收覆盖：

1. 固定种子流可逐字节复现；
2. 时段选择率与 SQL 解析统计一致；
3. 选定配置与无索引顺序扫描的行内容、行数一致；
4. 增量重算与全量重算逐时段逐候选一致；
5. 切换计划、淘汰覆盖关系和收益来源均写入可审计 JSON。
