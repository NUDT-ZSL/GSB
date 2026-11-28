# 公共档案目录分析内核

这是一个只依赖 Python 3 标准库的本机分析内核。它把全宗、案卷、文件三层目录
分布到若干虚拟执行节点，自动选择广播联接或哈希重分区联接，在节点本地联接和
部分聚合，再归并出全局结果。全部样本、追加批次和分区归属都由固定种子生成，
不访问真实馆藏或外部服务。

默认演示会一次性生成样本、执行全量分析、逐批增量重算、对同一数据版本做全量
复算和单进程基准对照，并写出可逐行复算的数据交换账目。

## 快速开始

```bash
# 一键运行完整演示，结果写到 out/demo
python3 archive_kernel.py demo

# 或使用等价入口
python3 main.py demo

# 自动化验收
python3 -m unittest discover -v
```

默认参数：固定种子 `20261129`，8 个虚拟节点，6 个全宗，240 个初始案卷，
1200 个初始文件，以及 3 个逻辑时刻追加批次。`demo` 的运行时间约为 1 秒。

主要产物：

```text
out/demo/
  catalog/                     # 固定种子目录样本
    fonds.json
    cases.json
    files.json
    batches/batch-00{1,2,3}.json
    errors/invalid_fonds_batch.json
    manifest.json
  query_spec.json              # 生成的查询规格
  full_base/                   # 初始版本全量分析
    plan.json                  # 联接策略、初始分布、哈希公式
    results/*.json             # 两个查询的全局结果
    partials/<query>/node_*.json
    exchange_rows.jsonl        # 每一行交换投递及完整 payload
    exchange_ledger.json       # 按来源/目标/表聚合的账目
    accounting_summary.json
    report.json
  incremental/                 # 逐批增量与同版本全量复算
    baseline/
    versions/v001...v003/
    latest/
    exchange_rows.jsonl
    exchange_ledger.json
    accounting_summary.json
    report.json
  full_final/                  # 最终版本的独立全量分析
  demo_report.json             # 演示总报告
```

## 常用命令

```bash
# 只生成样本和规格
python3 archive_kernel.py generate \
  --out out/catalog --seed 20261129 --nodes 8

# 分析最新数据版本（默认应用 manifest 中全部批次）
python3 archive_kernel.py analyze \
  --data out/catalog --spec specs/public_catalog.json --out out/full

# 只分析初始版本（不应用追加批次）
python3 archive_kernel.py analyze \
  --data out/catalog --spec specs/public_catalog.json \
  --version 0 --out out/full-base

# 从初始版本开始逐批增量，每批都与同版本全量复算对照
python3 archive_kernel.py incremental \
  --data out/catalog --spec specs/public_catalog.json \
  --baseline-version 0 --out out/incremental

# 只校验一个追加批次；非法全宗号会以 E_BATCH_FONDS 非零退出
python3 archive_kernel.py validate-batch \
  --data out/catalog --batch out/catalog/errors/invalid_fonds_batch.json
```

`generate` 也接受 `--spec` 指定规格输出路径。`incremental` 可用重复的
`--batch-file` 显式指定批次，而不读取 manifest。

## 数据模型

表模式和主键固定如下：

| 表 | 主键 | 列 |
| --- | --- | --- |
| `fonds` | `fonds_no` | `fonds_no`, `fonds_name`, `category`, `established_year` |
| `cases` | `case_id` | `case_id`, `fonds_no`, `case_no`, `title`, `year`, `retention_period` |
| `files` | `file_id` | `file_id`, `case_id`, `file_no`, `pages`, `media_type` |

数据目录中的表文件是 JSON 数组。批次支持顶层 `cases`、`files`、`fonds`，
也接受嵌套在 `tables` 下；`case_files`、`archives`、`documents` 是兼容别名。
批次中的主键必须唯一，案卷的全宗号和文件的案卷号必须可解析到现有或同批次数据。

样本有意包含：

- 全宗案卷量倾斜：初始各节点案卷量为 `80, 58, 43, 23, 23, 13, 0, 0`。
- 哈希联接目标倾斜：文件偏向若干热案卷，使重分区后接收量明显不均。
- 分组键类型扰动：`2020` 与 `"2020"`、`30` 与 `"30年"`、空值等并存。
- 追加批次只落到少数联接目标分区。

## 查询规格

`specs/public_catalog.json` 是完整样例。规格为 JSON，核心结构如下：

```json
{
  "spec_version": 1,
  "nodes": 8,
  "queries": [
    {
      "id": "q_case_count_by_fonds",
      "from": {"table": "fonds", "alias": "f"},
      "joins": [
        {
          "id": "j_fonds_cases",
          "type": "inner",
          "table": "cases",
          "alias": "c",
          "on": [{"left": "f.fonds_no", "right": "c.fonds_no"}]
        }
      ],
      "group_by": [
        {"expr": "f.fonds_no", "as": "fonds_no"},
        {"expr": "f.fonds_name", "as": "fonds_name"}
      ],
      "aggregates": [
        {"function": "count", "expr": "*", "as": "case_count"}
      ],
      "order_by": ["fonds_no"]
    }
  ]
}
```

当前语法支持：

- 每个查询一个 `inner` 等值联接；`on` 可包含多个等值条件。
- `count`、`sum` 聚合，分组列支持声明式 `normalize` 规则。
- `from`/`join` 表、别名、列、分组输出名和聚合输出名会在执行前完整校验。

### 归一规则

| 规则 | 规则说明 |
| --- | --- |
| `year` | 空值/空串 -> `UNKNOWN_YEAR`；整数或整数字符串 -> 无前导零的十进制字符串；其他 -> `INVALID_YEAR` |
| `retention` | 空值/空串 -> `UNKNOWN_RETENTION`；`30`、`"30"`、`"30年"` -> `"30年"`；`永久` 保留；其他 -> `OTHER:<trimmed text>` |

归一发生在节点本地分组之前和全局归并之前，因此空值和类型不一致的记录会落入
同一规范组，归并只对部分聚合做加法，不会重复计数。

## 分区与计划

初始分布由规格中的 `partitioning` 决定。默认：

| 表 | 分区键 | 函数 |
| --- | --- | --- |
| `fonds` | `fonds_no` | `ordinal`：`F001 -> 0`，`F002 -> 1` ... |
| `cases` | `fonds_no` | `ordinal`：与全宗层共置 |
| `files` | `file_id` | `sha256_mod` |

哈希分区函数为：

```text
node = int.from_bytes(
    sha256(canonical_json([namespace, key_values]))[:8],
    "big"
) % nodes
```

`canonical_json` 使用 UTF-8、键排序、无多余空格和 `ensure_ascii=False`。
计划输出中每个参与表的每个虚拟节点都给出 `row_count`、`bytes`、`row_ids`
和分布摘要，并给出可直接复算的函数说明。

联接策略规则：

- 较小侧的记录数 `<= 32`，或不超过较大侧的 `10%`：广播连接。
- 否则：两侧都按联接键做哈希重分区，并在节点本地联接。

默认样本中：

- `q_case_count_by_fonds`：6 个全宗广播到案卷分区，策略为 `broadcast`。
- `q_file_pages_by_year_retention`：案卷表和文件表都按 `case_id` 哈希重分区，
  策略为 `hash_repartition`。

## 交换账目

每一条投递都写入 `exchange_rows.jsonl`：

```json
{
  "version": "v001",
  "query_id": "q_file_pages_by_year_retention",
  "join_id": "j_cases_files",
  "stage": "hash:d",
  "mode": "hash_repartition",
  "table": "files",
  "source_node": 5,
  "target_node": 0,
  "row_id": "D0000001",
  "row_bytes": 123,
  "row_sha256": "...",
  "local_delivery": false,
  "payload": {"file_id": "D0000001"}
}
```

`row_bytes` 是 `payload` 规范化 JSON 的 UTF-8 字节数。任意一行都可以仅凭
`payload` 重新计算 `row_bytes` 和 `row_sha256`；`exchange_ledger.json` 中的
聚合记录按 `(version, query, join, stage, mode, table, source_node,
target_node)` 汇总 `row_count`、`bytes` 和 `row_ids`。摘要中的交换字节必须
等于逐行账目求和，报告会输出 `verification.consistent` 和行账摘要。

账目口径：

- 哈希重分区记录每行向目标分区的投递，包括同一节点的本地投递。
- 广播记录小表副本向每个虚拟节点的投递。
- `repartition_count` 表示非空的重分区目标单元数，即
  `(join, table, target_node)` 去重后的数量；默认全量 q2 为 16，
  增量批次只触及两个目标节点时为 4。计划阶段本身的重分区阶段数另由
  `repartition_stage_count` 给出。
- 查询有哈希重分区时，瓶颈节点按 `hash_repartition` 接收字节最大者标记；
  只有广播时按全部交换字节标记。同时给出 `share` 和 `share_percent`。

## 增量流程

1. 对基线版本做全量执行，物化每个查询在每个节点上的部分聚合。
2. 追加一个批次后，按联接计划推导受影响节点：
   - 哈希重分区联接：追加记录联接键的哈希目标节点。
   - 广播联接：广播侧的新记录触及全部节点；分区侧的新记录触及初始分区节点。
3. 只重算受影响节点；其余节点直接复用上一版本的 `partials/node_*.json`，
   报告中的 `reused_partial_digests` 记录复用内容摘要。
4. 重新归并全部节点部分聚合，得到增量全局结果。
5. 对同一数据版本独立执行全量分布式计算和单进程基准，逐组比较。
6. 比较推导受影响集合与本次实际重算集合，报告 `affected_set_match`。
7. 比较增量与全量重分区目标单元数，输出
   `accounting_reduction.repartition_reduced`。

如果结果不一致，报告会列出可读差异：

```json
{
  "group": {"year": "2020", "retention_period": "30年"},
  "incremental": {"file_pages": 100, "file_count": 2},
  "full": {"file_pages": 110, "file_count": 2}
}
```

并以非零退出码结束。

## 错误码

业务错误统一以 JSON 写到 stderr，退出码为非零，并带 `query` 和 `field`：

| 错误码 | 含义 |
| --- | --- |
| `E_SPEC_JSON` / `E_SPEC_VERSION` | 规格 JSON 或版本不支持 |
| `E_SPEC_TABLE` | 查询引用不存在的表 |
| `E_SPEC_COLUMN` | 查询引用不存在的列 |
| `E_SPEC_ALIAS` | 查询引用未知或重复的表别名 |
| `E_SPEC_JOIN` / `E_SPEC_GROUP` / `E_SPEC_AGGREGATE` | 规格结构非法 |
| `E_PARTITION_OVERFLOW` | 声明的节点数小于 ordinal 分区键要求的槽位 |
| `E_BATCH_FONDS` | 追加批次中的案卷引用非法全宗号 |
| `E_BATCH_CASE` / `E_BATCH_DUPLICATE` | 追加批次引用非法案卷或主键重复 |
| `E_INCREMENTAL_MISMATCH` | 增量结果、全量复算或基准对照不一致 |
| `E_ORACLE_MISMATCH` | 分布式全量结果与单进程基准不一致 |
| `E_LEDGER` | 账目行与 payload 或摘要不一致 |

例如：

```bash
python3 archive_kernel.py validate-batch \
  --data out/demo/catalog \
  --batch out/demo/catalog/errors/invalid_fonds_batch.json
```

会返回 `E_BATCH_FONDS`，并指明 `batch:invalid-fonds-batch` 与出错的
`cases[...].fonds_no`。

## 独立验收点

`python3 -m unittest discover -v` 覆盖：

- 同种子重复生成表内容和批次逐字节一致。
- 计划初始分布与分区函数逐节点复算一致。
- 广播/哈希策略按表规模选择正确。
- 交换账目逐行字节可复算，摘要与账目求和一致，瓶颈节点可复算。
- 分布式全量结果与单进程联接聚合逐组一致。
- 增量复用未受影响部分聚合，且逐版本与全量复算一致。
- 类型不一致和空值分组不会重复计数。
- 缺表、缺列、分区溢出、非法全宗号均产生 E_xxx 和非零退出。
