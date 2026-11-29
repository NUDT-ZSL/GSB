# 污水处理厂在线监测本地缓存

这是一个仅使用 Python 标准库实现的 SQLite 本地缓存与补传审计示例，覆盖进水、生化池、二沉池、出水口的 COD、氨氮、总磷、pH 与流量监测记录。

## 快速开始

环境要求：Linux / WSL Ubuntu 上的 Python 3，无需安装第三方依赖。

```bash
cd /home/liang/feedback/uid42a8691e-default-581

# 运行 12 个 unittest 验收测试
python3 -m unittest discover -s tests -v

# 运行确定性端到端演示，默认输出到 artifacts/demo
python3 -m wwtp_monitor demo

# 重新打开 SQLite，核对下一写入序号并独立复算查询统计
python3 -m wwtp_monitor inspect --workspace artifacts/demo
```

`demo` 会清空默认工作目录后重建；如果不希望清空，使用 `--keep`。可通过 `--seed`、`--records`、`--capacity`、`--ttl-ms`、`--partition-ms` 调整场景，也可以直接运行 `python3 main.py demo`。

## 核心语义

- **复合键**：`厂站编号|工艺段|监测项目|毫秒采样时间戳`，例如 `PLANT-01|influent|COD|1700000000000`。
- **时间分区**：按厂站与采样时间窗口划分，分区标识如 `PLANT-01@1700000000000`。分区表与条目均持久化在 SQLite。
- **写入序号**：从 1 开始单调递增，序号分配、缓存写入和写入日志在同一 SQLite 事务中完成。重启时由 `MAX(writes.write_seq) + 1` 续接。
- **覆盖写**：同一复合键的新记录覆盖当前缓存条目，旧写入只保留在 `writes` 审计日志中，不生成重复补传候选。
- **TTL**：按逻辑时钟判断 `expires_at_ms <= now_ms`。到期条目转为 `expired`，立即退出可查询集合，并进入 `eviction_queue`。
- **容量淘汰**：容量统计包含尚未物理删除的到期条目。排序规则为“到期条目前置，再按 `expires_at_ms`、`write_seq` 升序”，每条淘汰写入 `evictions` 清单。
- **查询路由**：有可查询的缓存命中时走 `cache`；完全无缓存候选时回源 `primary`；`query_primary` 可以显式走回源路径。
- **顺序补传**：只选择未被确认且未淘汰的记录，按 `write_seq` 升序写入主存储。已确认记录跳过；失败记录保留 `failed`、`retry_required=1` 和失败原因。
- **一致性核对**：按复合键比较测量值与仪表状态码，输出 `value_mismatch`、`cache_only`、`primary_only` 三类差异及完整复合键。
- **查询统计**：每次查询把路径、返回条数、纳秒耗时写入 `query_log`，统计结果与行级日志独立复算一致。

## 代码结构

```text
wwtp_monitor/
  models.py      # 复合键、监测记录、查询条件、原始流过滤基准
  clock.py       # 逻辑时钟
  cache.py       # 时间分区缓存、TTL、容量淘汰、补传状态、查询日志
  primary.py     # 独立 SQLite 主存储模拟与可用性开关
  service.py     # 写入直通、查询路由、补传、核对与统计
  generator.py   # 固定种子的监测流与查询生成器
  cli.py         # demo / inspect 命令和报告输出
tests/
  test_wwtp_monitor.py
```

## SQLite 持久化

`cache.db` 中的主要表：

| 表 | 用途 |
| --- | --- |
| `cache_meta` | 下一写入序号、分区大小、TTL、容量等配置 |
| `partitions` | 按厂站和时间窗口持久化的缓存分区 |
| `writes` | 每次写入的完整审计日志，同一复合键旧版本标记为非当前 |
| `cache_entries` | 当前缓存视图、过期/淘汰状态、确认状态和重试标记 |
| `eviction_queue` | 到期或容量淘汰的待处理队列 |
| `evictions` | 已执行淘汰的顺序清单 |
| `replay_events` | 每次补传尝试的成功/失败事件，保留失败原因 |
| `query_log` | 每次查询的路径、返回记录数、耗时和查询参数 |

`primary.db` 是独立的主存储模拟库，使用 `PRIMARY KEY(composite_key)` 与 `write_seq` 防止重复投递，并拒绝旧序号覆盖新序号。

## 演示产物

运行 `python3 -m wwtp_monitor demo` 后，`artifacts/demo` 中包含：

- `run_summary.json`：场景配置、计数、全部自检结果。
- `query_consistency.json`：每条缓存查询与原始监测流过滤结果的逐条对比。
- `evictions.json`：淘汰清单及仍待物理淘汰的 TTL 队列。
- `replay.json`：首次补传成功/失败清单、故障注入序号、重试结果和持久化尝试事件。
- `reconciliation.json`：核对报告，以及只依赖缓存/主存储快照的逐键复算结果。
- `query_stats.json`：缓存/回源统计和只依赖 `query_log` 行数据的独立复算。
- `cache_entries.json`、`primary_records.json`、`writes.json`、`partitions.json`、`query_log.json`：审计快照。

演示中容量故意小于记录总数，因此最早已确认并已从缓存淘汰的记录会出现在核对报告的 `primary_only` 中，这是容量策略的可解释结果。`tests/test_wwtp_monitor.py` 另有专门用例同时构造并验证 `value_mismatch`、`cache_only`、`primary_only` 三类差异。

## Python API 示例

```python
from pathlib import Path

from wwtp_monitor import (
    LogicalClock,
    Measurement,
    MonitoringCacheService,
    PrimaryStore,
    QuerySpec,
    TimePartitionedCache,
)

clock = LogicalClock(1_700_000_000_000)
cache = TimePartitionedCache(
    Path("cache.db"),
    partition_ms=60_000,
    ttl_ms=300_000,
    capacity=1_000,
    clock=clock,
)
primary = PrimaryStore(Path("primary.db"), clock=clock, available=False)
service = MonitoringCacheService(cache, primary, clock=clock)

service.ingest(
    Measurement("PLANT-01", "influent", "COD", 1_700_000_000_000, 35.2, 0)
)

query = QuerySpec(
    sections={"influent"},
    item_codes={"COD"},
    start_ts_ms=1_700_000_000_000,
    end_ts_ms=1_700_000_060_000,
)
cache_hit = service.query(query)

primary.set_available(True)
first_replay = service.replay_pending(
    fail_write_seqs={1},
    failure_reason="injected transient failure",
)
retry = service.replay_pending()
report = service.reconcile()
stats = service.query_stats()
```

`service.close()` 会同时关闭缓存与主存储连接。数据写入使用 SQLite WAL 与 `synchronous=FULL`；写入缓存、序号分配、确认状态和补传事件都落库后才返回。
