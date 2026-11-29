# 本地 SQL 查询改写与等价性审计内核

这是一个只使用 Python 标准库实现的查询改写工具。它把四张会议日志表上的
`SELECT` 查询装载为统一逻辑计划，按固定优先级逐节点应用四类等价规则，记录
签名、核验、回滚和终止原因，并分别执行“未应用规则的规范化计划”和“改写后
计划”做逐行结果比对。

项目不依赖真实平台数据，也不需要第三方包。会议会话、参会明细、通话详单和
消息投递数据由固定种子的生成器写入本地 SQLite。

## 快速开始

```bash
python3 main.py --data-dir data --regenerate
```

默认行为：

- 在 `data/data.db` 生成确定性日志数据；
- 在 `data/queries.json` 生成 8 条示例查询；
- 在 `data/rewrite_state.sqlite` 保存查询报告、改写轨迹和核验记录；
- 向标准输出打印稳定文本审计报告。

也可以指定自己的查询集：

```bash
python3 main.py \
  --data-dir data \
  --queries queries.json \
  --report-json reports/audit.json \
  --report-text reports/audit.txt
```

仅生成数据和默认查询集：

```bash
python3 generate.py --data-dir data --regenerate
```

`query_rewriter.py` 与 `main.py` 等价，二者都调用 `qrw.cli:main`。

## 数据表

生成器使用固定种子 `20261129`，数据版本由 schema 和全部行内容的 SHA-256
计算。表结构如下：

| 表 | 主要列 |
| --- | --- |
| `meeting_sessions` | `session_id, meeting_id, room_id, host_id, start_time, duration_sec, region` |
| `attendee_details` | `detail_id, session_id, meeting_id, user_id, joined_at, left_at, device, duration_sec` |
| `call_records` | `call_id, session_id, meeting_id, room_id, user_id, started_at, duration_sec, call_result, quality_score` |
| `message_deliveries` | `delivery_id, session_id, meeting_id, room_id, user_id, sent_at, status, retry_count, latency_ms` |

数据中特意包含 `NULL` 房间、`NULL` 状态、空时间窗、重复逻辑消息键和多表
一对多关系，用于覆盖空结果、NULL 分组和重复键场景。

## 处理流程

1. **SQLite 预检**：先用 `EXPLAIN QUERY PLAN` 检查语法、表和列。语法错误、
   未知表、未知列分别转换为稳定业务错误码 `E_PARSE`、`E_UNKNOWN_TABLE`、
   `E_UNKNOWN_COLUMN`，不会进入改写。
2. **逻辑计划构建**：受限 SQL 解析器处理 `SELECT`、连接、过滤、投影、
   `GROUP BY`、`HAVING`、`ORDER BY`、派生表和 `EXISTS`/`IN` 子查询。
   节点类型包括 `scan`、`filter`、`project`、`join`、`aggregate`、
   `subquery`，另有无表查询使用的 `single` 节点。
3. **规范化**：去除表别名并绑定真实表名、折叠常量、展开并稳定排序
   `AND` 合取项。报告保留规范化前/后计划树与逐项差异。
4. **改写**：每条规则声明名称、优先级、匹配模式和模板。执行器按优先级排序
   规则，对计划做后序遍历；一个节点每次只允许一条规则生效。成功改写记录
   规则名、节点路径、改写前后子树和签名。
5. **等价核验**：每次改写必须通过对应关系代数条件，失败则回滚并记录。
   - 谓词下推：目标位置可引用依赖列，且不能跨越外连接非保留侧；
   - 投影裁剪：保留列覆盖所有向上引用；
   - 连接重排：交换后属性映射仍可解析且输出属性不冲突；
   - 子查询解关联：外层相关列绑定到左输入，内层列在右输入可解析。
6. **终止控制**：每个新签名与历史签名比较。重复签名触发循环判定，报告循环
   路径和冲突规则对；次数、签名数量或耗时超限时停止并保留已收敛计划。
7. **执行比对**：独立关系执行器分别求值规范化和改写后的计划，记录扫描读取、
   过滤输出、连接输出、聚合组数等账目，并做稳定排序后的逐行比较。
8. **持久化**：以 `query_id + rewrite_seq` 保存每个改写步骤的前后签名、规则、
   路径和核验结论。报告缓存键包含 SQL 哈希、输入计划签名、数据版本、分析
   配置和引擎版本；未变化的查询直接复用并标明来源。

## 四类规则

| 规则 | 优先级 | 典型改写 |
| --- | ---: | --- |
| `predicate_pushdown` | 10 | 将过滤合取项推到连接保留侧或下层过滤；合并相邻过滤 |
| `projection_pruning` | 20 | 根据全计划列引用裁剪扫描列 |
| `join_reorder` | 30 | 对内连接/交叉连接按稳定签名规范化左右子计划 |
| `subquery_decorrelation` | 40 | 将相关 `EXISTS` 改写为半连接并绑定相关列 |

默认查询 `Q004` 在左外连接的空值侧放置过滤条件，用于展示核验拒绝和回滚记录；
该查询会在摘要中单独标记 `rollback`。回滚不是执行失败，原计划仍用于结果比对。

## 支持的 SQL 子集

支持常见统计查询所需的：

- 多表 `INNER/LEFT/RIGHT/FULL/CROSS JOIN`、`ON`、`USING`；
- `WHERE`、`HAVING`、`AND/OR/NOT`、比较、`IS NULL`、`IN`、`BETWEEN`、
  `LIKE`；
- `COUNT/SUM/AVG/MIN/MAX`、`DISTINCT` 聚合；
- `CASE`、`CAST`、`COALESCE/IFNULL/ROUND` 等标量表达式；
- `GROUP BY`、投影别名、`ORDER BY`、`LIMIT/OFFSET`；
- FROM 派生表和 `EXISTS`/`IN`/标量表达式子查询。

相关标量子查询可以安全执行并与基线比对，但当前不会强行解关联；只有
`EXISTS` 半连接模板参与 `subquery_decorrelation`。窗口函数、CTE、集合运算等
未纳入当前安全改写子集，会以
`E_UNSUPPORTED_SQL` 拒绝，而不是猜测其语义。

## 命令行选项

```text
--queries, -q             查询集 JSON 或 .sql 文件
--data-dir, -d            数据目录，默认 data
--seed                    生成器种子，默认 20261129
--regenerate              重新生成数据和默认查询集
--state-db                改写缓存 SQLite 路径
--report-json             额外输出 JSON 报告
--report-text             额外输出稳定文本报告
--format text|json        标准输出格式
--max-applications        单查询改写应用次数上限
--max-signatures          单查询签名集合上限
--max-rewrite-seconds     单查询改写耗时上限
--max-result-rows         报告结果行阈值，超出后稳定截断
--strict                  存在复核标记、拒绝查询或结果不一致时退出码为 1
```

查询集 JSON 支持 `{"queries": [...]}`、查询对象数组或 `id -> SQL` 映射。
纯 SQL 文件可用 `-- id: Q001` 注释指定查询标识。

## 报告内容

JSON 报告包含：

- 规范化前/后计划树与差异清单；
- 每次改写的规则、优先级、节点路径、改写前后子树和签名；
- 成功核验条件、失败条件、回滚记录、循环路径和预算终止原因；
- 原始/改写后结果、逐算子账目、截断范围、首个差异行；
- SQLite 缓存命中/失效原因与复用来源；
- 全局汇总和需要人工复核的查询列表。

文本报告采用固定字段顺序和 ASCII 分隔线，便于 diff 和人工审阅。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖默认查询全量结果一致性、四类规则实际触发、未知列拒绝、规范化差异、
循环检测、应用预算、结果截断、SQLite 缓存复用和 SQL 变更失效。
