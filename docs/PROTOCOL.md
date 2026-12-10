# NightPatrol 协议与验收口径（NP1）

本工程在题面未提供既有文件格式的情况下定义自包含协议。C++ 内核、Python oracle、语料生成器和验收器均以本文档为准；Python oracle 独立实现词法分析、语法解析和求值，不共享 C++ 代码。

## 1. 批次 JSON

批次文件为 UTF-8 JSON 对象：

```json
{
  "schema": "nightpatrol-batch/v1",
  "batch_id": "BATCH-001",
  "seed": 20261211,
  "targets": [ ... ],
  "views": [ ... ]
}
```

顶层也接受别名 `records`、`observations` 表示目标；`view_fields`、`fields`、`look_fields` 表示视场。数组顺序就是本轮输入顺序和归属顺序；结果数组、命中清单和差异清单均按该顺序稳定输出。

### 1.1 目标记录

| 业务字段 | 主键 | 可接受别名 | 类型与语义 |
|---|---|---|---|
| 目标标识 | `id` | `target_id`, `targetId`, `object_id`, `name`, `目标标识` | 字符串；缺失时生成 `T-<index>` |
| 亮度 | `brightness` | `brightness_value`, `brightness_mag`, `luminance`, `magnitude`, `亮度` | 数值 |
| 方位角 | `azimuth` | `az`, `azimuth_deg`, `bearing`, `direction`, `方位角` | 度，内部归一到 `[0,360)` |
| 高度 | `altitude` | `alt`, `elevation`, `height`, `altitude_m`, `高度`, `海拔`, `仰角` | 数值 |
| 时段 | `time` / `time_minute` | `time_of_day`, `timeOfDay`, `period`, `slot`, `hour`, `时段`, `时间` | `HH:MM`、`HH:MM:SS`、分钟数或小时数；内部统一为分钟 |
| 标记位 | `marker` | `marker_bits`, `mark_bits`, `mark_bit`, `markers`, `flags`, `flag`, `marker_mask`, `标记位` | 无符号位掩码；数组按位序号合并；布尔值按 bit0 |

### 1.2 视场条目

```json
{
  "id": "VIEW-0001",
  "entry_index": 0,
  "expression": "..."
}
```

- `expression` 必须是非空字符串。
- `entry_index` 若提供仅作为声明信息；对外查询的权威位置始终是数组下标 `entry_index=0`、`entry_position=index+1`。
- 加载器记录表达式字符串在原始 JSON 文本中的值起始偏移，并计算 `byte_offset`、`line`、`column`。
- 同一目标可被任意多个视场引用；每个视场独立计算，命中清单按目标数组升序去重。跨视场允许同一目标重复出现，这不是重复归属错误。

## 2. 表达式语法

表达式是带括号的布尔表达式，叶子条件描述目标属性。

### 2.1 逻辑运算

| 语义 | 支持写法 |
|---|---|
| 与 | `AND`、`&&`、`与`、`且`、`∧` |
| 或 | `OR`、`||`、`或`、`∨` |
| 非 | `NOT`、`!`、`非`、`¬` |
| 括号 | `( ... )` |
| 常量 | `TRUE/FALSE`、`true/false`、`1/0`、`真/假` |

优先级从低到高为：`OR`、`AND`、`NOT`、括号/叶子。解析器为递归下降，支持任意实际输入所需的嵌套深度；验收语料包含 8 层以上嵌套。

### 2.2 叶子条件

比较：

```text
brightness >= 100
azimuth > 180
altitude <= 120
time < 1440
marker == 3
marker != 0
```

操作符支持 `>= > <= < == = !=` 和单词 `GE GT LE LT EQ NE`。

区间：

```text
azimuth BETWEEN 350 AND 10
altitude BETWEEN 0 AND 120
time BETWEEN "20:00" AND "05:00"
azimuth IN [0, 90]
```

区间端点闭区间。普通数值区间要求 `low <= high`；方位角和时段若 `low > high`，解释为环形跨边界区间：

```text
x >= low OR x <= high
```

因此 `azimuth BETWEEN 350 AND 10` 匹配 `[350,360)` 与 `[0,10]`；`time BETWEEN "20:00" AND "05:00"` 匹配 1200–1440 分钟和 0–300 分钟。

标记位：

```text
marker & 1
(marker & 1)
(marker & 1) != 0
marker & 2 == 2
marker HAS 4
```

`marker & mask` 为位测试 `(marker & mask) != 0`；带比较符时按掩码后的整数值比较。裸字段 `marker` 表示掩码非零，裸数值字段表示其值非零。

### 2.3 兼容性说明

解析器会拒绝未消费的尾随 token 和括号不匹配，避免把错误表达式静默截断成相邻条件。JSON 字符串中的时间常量使用标准 JSON 转义；表达式本身也支持单引号字符串。

## 3. 求值与输出

`BatchEvaluator::evaluate` 对每个视场：

1. 将表达式编译为 AST 和栈式指令；
2. 对每个叶子谓词遍历目标列，生成 `uint64_t` 匹配位图；
3. 用位图字运算执行 `NOT/AND/OR`；
4. 生成视场结果位图和 `view-major` 矩阵 `matrix[v*T+i]`；
5. 按目标下标升序提取命中清单。

CLI `evaluate` 流式写 JSON，避免为完整结果构造大型 DOM。输出 schema 为 `nightpatrol-result/v1`，包含：

- `targets[].target_index/target_id/results`：目标在全部视场上的布尔向量（target-major）；
- `views[].view_index/entry_position/view_id/expression/entry`：条目位置和原文；
- `views[].hit_count/hit_target_indices/hit_target_ids`：该视场命中清单；
- `elapsed_ns/elapsed_ms/peak_rss_kib/cell_evaluations/atom_condition_evaluations/hit_cells`。

库接口同时提供 `BatchResult::view_bits` 和 `collect_hit_indices`，可供调用方直接集成。

## 4. 查询复盘

`query-view` 返回 `nightpatrol-view-query/v1`：

- 视场标识、表达式原文、`entry` 位置；
- `hit_target_indices/hit_target_ids` 和 `hits[]`；
- 每个命中目标的 `evidence[]`：叶子序号、原文、字段、实际值、期望边界/操作符和 `matched`；
- `misses[]` 仅给未命中目标索引和 ID；
- `--target <id|index>` 返回单个目标的完整证据和决策；
- `--all-targets` 输出全部目标证据。

`query-target` 返回 `nightpatrol-target-query/v1`：

- 目标记录摘要；
- `result_vector`：按视场顺序的布尔向量；
- `attributed_views`：命中的视场；
- `views[]`：每个视场的位置、表达式、决策和叶子证据；`--view` 可限制单个视场。

查询不使用缓存结论，而是重新执行同一内核；验收器将查询清单和向量与当轮 `evaluate` 输出逐条比较。

## 5. 独立参考与对账

`tools/oracle.py evaluate` 直接解析同一批次并输出 `nightpatrol-oracle-result/v1`。
`tools/generate_corpus.py` 为每个数据集生成 `reference.json`，schema 为
`nightpatrol-reference/v1`，其中：

- `semantic_batch` 是与主输入同语义的原始批次对象；
- `judgments.target_results` 是 target-major 布尔矩阵；
- `judgments.views[]` 是独立参考给出的命中索引/ID 清单。

`nightpatrol reconcile` 接受主批次和参考文件，输出 `nightpatrol-reconcile-report/v1`：

- 逐单元格比较，顺序为目标下标优先、视场下标次之；
- `first_difference` 给出首个差异的 `target_index/target_id/view_index/view_id/actual/expected`；
- `differences[]` 列出全部单元差异；
- `hit_list_differences[]` 列出每视场 `missing_targets/extra_targets`；
- `input_data_match` 比较 `semantic_batch/semantic_input` 与主输入 JSON；
- 退出码：`0` 完全一致；`3` 判定/清单差异；`4` 仅语义输入数据不一致；`2` 用法或解析错误。

验收器包含两个变异测试：翻转首个参考单元格并同步首个视场清单，要求 rc=3 且首差异为 `T-SOLO/SOLO-GE`；仅修改 `semantic_batch.batch_id`，要求 rc=4、`input_data_match=false` 且判定差异为 0。

## 6. 性能、尾延迟与内存口径

`nightpatrol_bench` 在同一进程内连续处理批次，预热后记录每批 `evaluate` 墙钟纳秒。计时包含表达式编译和位图求值，不包含基准生成数据和报告 JSON 序列化。

计数定义：

```text
target_view_cells          = Σ batches T * V
atom_condition_evaluations = Σ batches T * Σ views(atom_count)
```

业务题面的“目标条件求值量”在本协议中按叶子谓词条件计数；报告同时给出 `target_view_cells` 吞吐，避免口径歧义。

统计使用最近秩百分位：`p99 = sorted[s[ceil(0.99*n)-1]]`；中位耗时为排序中间值（偶数取中间两者平均）；停顿比为 `max/median`。

内存使用 `/proc/self/status` 的 `VmHWM`（不可用时回退 `getrusage(RUSAGE_SELF).ru_maxrss`）。验收器用安静 CPU 采样选择一个核并设置进程亲和，子进程继承；性能命令超时设为 240 秒。

当前门限在 `tools/verify_acceptance.py` 中固化：

- 不少于 4000 个测量批次；
- p99 ≤ 12 ms；
- max/median ≤ 8；
- 进程峰值 RSS ≤ 96 MiB；
- 叶子条件吞吐 ≥ 120,000,000/s；
- 4× 组合（T=4096,V=64，相对 T=1024,V=16）p99 和停顿门限同样成立；
- 内核 1×/4× 单批基准 RSS 增幅 ≤ 1.6；流式 CLI 两档绝对 RSS 均 ≤ 96 MiB。

## 7. 边界与确定性

语料固定种子 `20261211`，生成器和 oracle 均为确定性代码。覆盖：

- 空目标、空视场表达式集合中的恒真/恒假表达式；
- 单目标和端点闭区间；
- 全部表达式恒真或恒假；
- 同一目标在 3 个以上视场重复命中；
- 三层以上嵌套、括号和中英文运算符；
- 亮度/方位/高度区间高度重叠、命中率 > 90%、每目标被 24 个视场引用的密集批；
- 表达式数和目标数同时扩至 4 倍的组合批。

所有命令均有超时保护；空批求值和查询已由 GoogleTest 与端到端验收覆盖，不会等待未来批次或外部服务。
