# 清算联查运行时过滤平台

本地可运行原型：以 SQLite 保存商户维表与按清算日期、商户桶拆分的事实分区，先审计联查计划中的运行时过滤器机会点，再用维表构建端的连接键构建布隆过滤器，下发到每个事实分区扫描上下文，完成裁剪、误判率审计、回退、联查聚合、无过滤基准比对和账目持久化。

## 环境

- Python 3.10+
- 标准库 `sqlite3`、`unittest`
- 唯一第三方依赖：`numpy`

```bash
python3 -m pip install -r requirements.txt
```

## 快速运行

```bash
# 1. 重建确定性样例：维表、8 个事实分区、分区统计摘要与清单
python3 scripts/prepare_data.py

# 2. 审计机会点（含空键与类型不一致的拒绝原因）
python3 run_query.py audit-plan --plan plans/opportunity_audit_plan.json --data-root data

# 3. 执行完整联查、过滤器裁剪、基准核验与账目落库
python3 run_query.py run \
  --plan plans/clearing_join_plan.json \
  --config config/filter_config.json \
  --data-root data \
  --out artifacts/run

# 4. 标准库测试
python3 -m unittest discover -s tests -v
```

`run` 也支持省略子命令：

```bash
python3 run_query.py --plan plans/clearing_join_plan.json --data-root data --out artifacts/run
```

## 样例数据

`scripts/prepare_data.py` 生成：

- `data/dim/dim_merchant.sqlite`：640 个商户，含地区、商户类别、清算批次、固定长度商户代码。部分商户的 `settlement_batch` 为空，用于验证“维表空连接键不得生成过滤器”。
- `data/fact/fact_YYYYMMDD_bN.sqlite`：7 个正常可读分区和 1 个故意损坏的不可读分区，共 16,200 行事实。分区按清算日期与商户桶拆分，事实表包含 `merchant_id`、`merchant_code`、`batch_no` 等连接键。
- 每个可读分区含 `partition_stats` 摘要表：总行数、空值数、去重数、最值和分桶直方图。分桶直方图额外保存可枚举的桶内键值样本，扫描端据此估算运行时过滤后的命中比例。
- `data/manifest/fact_partitions.json`：扫描分区清单。

主样例刻意覆盖四类决策：

- 普通分区：估算命中比例约 18.8%，低于 50% 回退阈值，执行带过滤器扫描。
- `20261130_b0` 热分区：扫描行几乎全在维表候选键集中，估算命中比例 100%，回退全扫描。
- `20261130_b1`：`partition_stats` 缺列，回退全扫描并写 `STATS_COLUMN_MISSING`。
- `20261130_b2`：文件不是 SQLite 数据库，跳过该分区并继续其余分区，写 `PARTITION_UNREADABLE`。

## 运行时过滤流程

1. `rtfilter/plan.py` 读取计划、分区清单与维表结构，逐个连接键审计机会点：
   - 计算维表构建端在静态谓词过滤后的候选键集合；
   - 维表键列为空、空值键、键类型族不一致、维表键列缺失、事实端键列缺失时拒绝；
   - 输出 `filter_direction`、候选键数量、适用分区集合和稳定业务码。
2. `rtfilter/keycodec.py` 统一键表示：
   - 整数键规范为十进制字符串（去掉前导零，整数值浮点可归一）；
   - 定长字符串保留原字符内容，不折叠空格；
   - `NULL`、空字符串归一为“无键”，不进入过滤器；
   - 构建端和扫描端共享同一 `KeySpec`。
3. `rtfilter/bloom.py` 根据容量、目标误判率和内存上限计算位数与哈希个数：
   - `m = ceil(-n ln p / (ln 2)^2)`，并受 `memory_limit_bytes * 8` 约束；
   - 双哈希使用 BLAKE2b 摘要，位数组使用 `numpy.uint8`；
   - 自定义 `RTBF` 字节流含版本、参数、位数组和 CRC32，版本号是字节流 SHA-256；
   - 每个分区从同一字节流反序列化，反序列化失败即回退。
4. `rtfilter/engine.py` 对每个分区：
   - 读取 `partition_stats` 摘要，估算命中行比例；
   - 估算比例低于阈值才尝试应用过滤器；
   - 以该分区全部事实键为样本统计误判率：`误判行数 / 实际不命中行数`，同时记录去重键口径；
   - 实测误判率超过上限、摘要缺失、反序列化失败或同一分区其他过滤器失效时，该分区整体回退全扫描；
   - 记录扫描前总行数、实际保留/裁剪行数、回退码、容量、位数、哈希个数、过滤器版本和字节流路径。
5. `rtfilter/query.py` 在内存 SQLite 中完成事实表与维表连接、分组聚合和差错明细，分别执行过滤后数据与无过滤全量基准：
   - 查询结果按商户、清算批次分组；
   - 逐行比对聚合结果、差错明细和每个分区的原始连接行；
   - 任意不一致时按分区和 `txn_id`/事实键定位，拒绝输出查询结果。
6. `rtfilter/ledger.py` 将结果与账目写入同一个 SQLite，并输出 JSON 账目。

## 关键配置

`config/filter_config.json`：

```json
{
  "filter": {
    "capacity": 128,
    "target_false_positive_rate": 0.01,
    "memory_limit_bytes": 16384,
    "max_false_positive_rate": 0.05,
    "hash_seed": "clearing-rtf-v1"
  },
  "scan": {
    "fallback_estimated_hit_ratio": 0.5
  }
}
```

- `capacity` 为零时，所有本可生成过滤器的机会点跳过过滤器并写 `FILTER_CAPACITY_ZERO`。
- `memory_limit_bytes` 是位数组上限，实际占用见账目 `filter_memory_bytes`。
- 估算命中比例 `< fallback_estimated_hit_ratio` 才应用过滤器；否则全扫描。
- 实测误判率 `> max_false_positive_rate` 时过滤器失效，分区不得使用裁剪后的部分结果。

## 计划格式

`plans/clearing_join_plan.json` 的关键结构：

- `build_side`：维表节点、SQLite 文件、表名和静态过滤谓词。
- `probe_sides`：事实扫描节点、分区清单和事实表名。
- `joins[].keys[]`：每个连接键定义 `build_key`、`probe_key`、`opportunity_id`，可声明 `type`、`length`、`nullable`。
- `aggregate`：分组键与聚合度量，支持 `count`、`sum`、`min`、`max`、`avg` 和条件度量。
- `error_detail`：差错明细的投影、条件和排序。

`plans/opportunity_audit_plan.json` 演示五类机会点：整数键、定长字符串键、维表空键、维表键列缺失、键类型不一致。

## 输出与账目

默认输出目录 `artifacts/run/`：

- `clearing_run.sqlite`
  - `run_meta`：运行状态、是否拒绝输出、配置。
  - `profit_summary`、`error_detail`：过滤后的正式查询结果；结果被拒绝时不写这两张表。
  - `baseline_summary`、`baseline_error_detail`：无过滤全扫描基准。
  - `opportunities`：机会点清单 JSON。
  - `filter_ledger`：按“分区 + 机会点”记录总行数、顺序应用时的实际裁剪贡献 `rows_cut`、单独应用时可裁剪行数 `rows_cut_if_applied`、误判行数、实际误判率、估算命中比例、回退码、容量、位数、哈希个数、过滤器版本和字节流路径。同一分区各生效过滤器的 `rows_cut` 之和等于该分区实际裁剪行数。
  - `partition_ledger`：按分区记录总行数、实际裁剪/保留行数、生效过滤器数、回退标记、回退原因和过滤器版本列表。
  - `error_ledger`：业务码、阶段、涉及机会点和分区。
  - `verification_ledger`：聚合、差错明细、原始连接行的比对结果；不一致时包含具体分区和键。
- `opportunities.json`：机会点清单。
- `query_result.json`：通过核验后的查询结果 JSON。
- `run_report.json`：完整运行报告与账目快照。
- `filters/*.bin`：实际下发的布隆过滤器字节流，文件名含版本前缀。
- `query_result_rejected.json`：核验失败时写出的拒绝说明和核验账目。

## 业务码

| 业务码 | 含义 |
| --- | --- |
| `DIM_KEY_COLUMN_MISSING` | 维表侧连接键列缺失，机会点拒绝 |
| `PROBE_KEY_COLUMN_MISSING` | 事实侧连接键列缺失，分区过滤器跳过 |
| `BUILD_KEY_HAS_NULL` | 维表构建端存在空连接键，机会点拒绝 |
| `KEY_TYPE_MISMATCH` | 两侧键类型族不一致，机会点拒绝 |
| `FILTER_CAPACITY_ZERO` | 过滤器容量为零，跳过过滤器并全扫描 |
| `FILTER_MEMORY_LIMIT_ZERO` | 内存上限为零，跳过过滤器并全扫描 |
| `STATS_TABLE_MISSING` / `STATS_COLUMN_MISSING` / `STATS_ROW_MISSING` | 统计摘要缺失，分区回退 |
| `STATS_HISTOGRAM_INVALID` | 统计直方图不可用，分区回退 |
| `PARTITION_UNREADABLE` | 分区文件不可读，跳过该分区并继续 |
| `FILTER_DESERIALIZE_FAILED` | 过滤器字节流无法反序列化，分区回退 |
| `FALSE_POSITIVE_RATE_EXCEEDED` | 实测误判率超上限，过滤器失效并回退 |
| `ESTIMATED_HIT_RATIO_ABOVE_THRESHOLD` | 估算命中比例不低于阈值，回退 |
| `RESULT_MISMATCH` | 过滤结果与基准不一致，拒绝输出 |

## 设计说明

- SQLite 没有原生布隆过滤器谓词。原型把事实分区作为一个扫描算子读取到执行上下文，在连接构建前用反序列化后的位数组判断并裁剪；账目中的 `total_rows`、`rows_cut`、`rows_retained` 表示逻辑扫描裁剪结果。
- 分区摘要只保存有限键值样本时，命中比例估算按桶内样本交集计算；样本不足时退化为桶区间估计。该估算只决定“是否值得应用过滤器”，正确性由最终逐行基准核验兜底。
- 同一扫描分区存在多个运行时过滤器时采用整分区一致决策：任一已构建过滤器在裁剪阶段失效，该分区所有过滤器一起停用并全扫描，避免输出部分裁剪结果。
- 不可读分区在过滤后查询与无过滤基准中都被跳过，错误账目保留 `PARTITION_UNREADABLE`；其余分区继续执行且仍参与结果核验。
