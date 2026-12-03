桥梁健康监测平台把构件台账、测点清单与传感器时序事件分别落在主库和跨区域只读副本上，跨江通道一侧的只读副本与主库之间隔着一条窄带链路。近期构件台账行数翻倍、传感器事件按小时持续写入，过去在主库上几百毫秒返回的曲线查询，切到只读副本后需要数秒甚至超时；数据管理员尝试把部分过滤条件下推到副本、只取需要的投影列、把聚合放到副本完成，但有的下推改写让结果行数和空值语义发生变化，有的投影裁剪丢掉了后续判空所依赖的列，管理员无法判断哪条改写既省钱又不改变结果，只能凭经验逐个试。管理员需要一套在本机可反复运行的裁决内核，先解析慢查询结构，再按链路实测读数分别估算本地与远程访问代价，对改写候选逐一比较并给出唯一裁决，最后用原查询结果核对被采纳的改写是否逐行一致。

任务环境与准备：
准备 Python 3 运行环境，题面仅使用标准库 sqlite3 与 argparse，无需安装第三方包或额外数据库服务。
在工作区建立空目录作为项目根，样例数据库文件由生成器在运行时写入该目录，不依赖外部数据或网络。
在 Linux（WSL Ubuntu） 终端中执行命令行入口，输出报告写入工作区文件并同时打印到标准输出。

业务要求：
1. 读取固定样例库中的构件表、测点表与传感器事件表，把待优化慢查询解析为扫描、过滤、投影、连接与聚合节点组成的结构，标出每个合取谓词所属的表和析取分支被整体下推的可行性，对引用未知列或语法不合法的查询以业务码 E_PARSE 拒绝且不进入后续估算。
2. 依据表行数、行宽与页面大小统计，为每条慢查询的每个访问分支分别估算本地访问的读取页数与回表页数，页数按向上取整计算并在账目中列出参与计算的行数、行宽与页面大小。
3. 读入主库与只读副本之间链路的往返时延与带宽实测读数，按远程访问往返次数、传输字节数换算出的传输时间与回表页面数合成远程代价，账目须逐项列出往返次数、传输字节与回表页面对应的分项数值。
4. 对每条慢查询枚举谓词下推、投影裁剪与远程聚合三类改写候选，用同一代价模型分别估算候选的远程代价并与未改写方案对比，选出代价最低且通过语义检查的候选作为唯一裁决方案，同时输出被淘汰候选的具体代价差。
5. 对每个候选做语义检查：下推谓词涉及空值比较或析取跨表时标记不可下推，投影裁剪后仍有外部引用列被使用或聚合在副本完成会改变计数与去重结果时标记为语义变更，语义未通过的候选即使代价更低也不得被采纳，并给出触发的具体规则。
6. 执行被裁决采纳的改写方案，与原慢查询在相同样例数据上的结果集按列与行序逐行比对，输出不一致行的定位信息、不一致列名与差异计数，并对被拒绝的慢查询保留原访问路径并说明拒绝改写所依据的语义差异。
7. 内置确定性慢查询与样例表数据生成器，以固定种子生成构件、测点与传感器事件表以及慢查询集合与人工编写的改写候选，相同种子下重复运行产生的表数据、查询文本与候选清单必须完全一致。
8. 提供命令行入口，按慢查询逐条输出代价分项账目、候选对比表、唯一裁决结论与拒绝理由，报告字段为查询标识、分支名、往返次数、传输字节、回表页面、代价合计、裁决与理由，同一输入重复执行输出字节一致。

验收：
以原查询实际结果为基准核对改写一致性，用三类构造样本检验裁决分支，并按行数与页面大小手工推算核对代价分项。

## 实现与使用

本项目只使用 Python 3 标准库（`sqlite3`、`argparse` 等），不需要安装依赖或启动额外数据库。

### 命令行

```bash
python3 -m bridge_advisor --workdir out --seed 20260101
```

也可以使用工作区根目录的便捷入口：

```bash
python3 main.py --workdir out --seed 20260101
```

默认输出：

- `out/sample.db`：固定种子生成的构件、测点、传感器事件样例库
- `out/bridge_decision_report.txt`：逐查询解析、代价账目、候选对比、唯一裁决与一致性核对
- `out/generated_catalog.json`：确定性查询文本、候选清单、模式统计和 SHA-256 摘要

报告同时写入文件并原样打印到标准输出。链路读数可按实测值覆盖：

```bash
python3 -m bridge_advisor \
  --workdir out \
  --seed 20260101 \
  --page-size 4096 \
  --link-rtt-ms 120 \
  --link-bandwidth-bytes-per-ms 64 \
  --replica-backfill-page-ms 0.4 \
  --local-read-page-ms 0.02 \
  --local-backfill-page-ms 0.05
```

仅校验任意一条 SQL（未知列或语法错误会输出业务码 `E_PARSE`，不进入估算）：

```bash
python3 -m bridge_advisor --validate-sql "SELECT nope FROM components"
```

### 代码结构

- `bridge_advisor/generator.py`：确定性三表数据生成器，固定种子下数据 SHA-256 一致
- `bridge_advisor/sqlparser.py`：受限 SELECT 解析器，生成扫描、过滤、投影、连接、聚合节点
- `bridge_advisor/catalog.py`：7 条固定慢查询与每条 3 条人工改写候选
- `bridge_advisor/cost.py`：本地分页、远程 RTT/传输/回表页代价模型
- `bridge_advisor/semantics.py`：NULL 下推、跨表析取、投影外部引用、COUNT/DISTINCT 语义规则
- `bridge_advisor/adjudicator.py`：候选排序、唯一裁决、原查询与采纳改写逐行核对
- `bridge_advisor/report.py`：稳定的文本报告渲染

### 代价公式

所有页数均向上取整：

```text
read_pages      = ceil(scan_rows * row_width_bytes / page_size_bytes)
backfill_pages  = ceil(backfill_rows * backfill_width_bytes / page_size_bytes)
transfer_bytes  = transfer_rows * transfer_width_bytes
rtt_cost_ms     = rtt_count * link_rtt_ms
transfer_cost_ms= transfer_bytes / link_bandwidth_bytes_per_ms
backfill_cost_ms= backfill_pages * replica_backfill_page_ms
total_cost_ms   = rtt_cost_ms + transfer_cost_ms + backfill_cost_ms
```

基线按整表、整行宽拉取；谓词下推候选按该分支自身可下推谓词后的行数、整行宽估算；投影候选保持整表行数但按投影列宽估算；远程聚合候选按实际聚合结果行数和输出行宽估算。每个远程分支计 1 次 RTT，聚合请求作为一个远程分支计 1 次 RTT。

### 语义与裁决

- `E_PARSE`：未知列、未知表/别名、语法错误、歧义列；立即拒绝，不生成代价账目
- `E_NULL_PUSHDOWN`：下推谓词含 `NULL`/`IS NULL`/`IS NOT NULL` 等空值比较
- `E_CROSS_TABLE_DISJUNCTION`：顶层合取中的析取分支跨表，整枝不可下推
- `E_PROJECTION_EXTERNAL_REF`：裁剪列仍被投影、聚合、判空、排序、连接或未下推过滤条件引用
- `E_AGG_DISTINCT`：原查询含 `DISTINCT`/`COUNT(DISTINCT)`，副本局部聚合会改变去重基数
- `E_AGG_JOIN_CARDINALITY`：连接后 `COUNT` 基数不能由副本单分支局部计数直接合成

所有候选先按语义过滤，再按远程总代价升序裁决；更低代价但语义失败的候选不得采纳。最终被采纳候选会在同一数据库上执行，并与原查询按列名、列序和行序逐行比较，不一致时报告行号、列名和差异计数。若所有候选均失败或均不更省，则输出 `KEEP_ORIGINAL` 并保留原访问路径。

默认种子 `20260101` 下，样例覆盖以下裁决分支：

| 查询 | 裁决 | 覆盖点 |
| --- | --- | --- |
| Q001 | 投影裁剪 | 三表连接、安全投影低于未改写方案 |
| Q002 | 远程聚合 | 跨表析取下推被拒，MAX 远程聚合安全 |
| Q003 | 谓词下推 | 裁剪 `quality` 破坏后续判空，虽更便宜仍拒绝 |
| Q004 | 投影裁剪 | `IS NOT NULL` 下推被拒，保留判空列的投影通过 |
| Q005 | 远程聚合 | 单表 AVG/COUNT 聚合可安全下推 |
| Q006 | 投影裁剪 | `COUNT(DISTINCT)` 远程聚合被拒 |
| Q007 | 保留原查询 | 跨表析取、NULL 下推、SUM 依赖列裁剪、连接计数均失败 |

### 测试

```bash
python3 -m unittest discover -v
```

测试覆盖手算页数与远程分项、固定种子数据摘要、E_PARSE、NULL/跨表析取、投影丢列、COUNT(DISTINCT)、默认裁决顺序、原查询逐行一致性，以及报告/清单重复运行的字节一致性。
