# 海洋浮标分页快照取用内核

`buoy_pager` 是一个完全本地、确定性、可重复运行的分页快照取用内核。它读取按站点与日期组织的浮标观测文本、站点/通道阈值、分析员请求清单和逻辑时刻消费事件流，生成按业务口径排序的不可变快照、固定片序结果、可靠游标与补发账目、丢弃裁决、内存保留时序和独立验收报告。

运行环境只需要 Linux/WSL Ubuntu 与 Python 3.10+ 标准库；`sqlite3`、`threading`、`json`、`unittest` 均为标准组件，不依赖网络、外部服务或第三方包。

## 快速开始

```bash
# 生成 2 万条冒烟数据、24 个请求和完整事件流
python3 main.py generate --scale smoke --out data/smoke

# 标准内存档：构建/复用 SQLite 快照，消费事件流，并自动独立验收
python3 main.py run \
  --input data/smoke \
  --output output/smoke-standard \
  --profile standard

# 紧凑保留档：未确认片载荷尽量不落内存，保留字节比压到声明上限之和的 0.75 以内
python3 main.py run \
  --input data/smoke \
  --output output/smoke-compact \
  --profile compact

# 单独从原始输入和运行账目复核
python3 main.py verify --run output/smoke-standard --input data/smoke

# 只读追查某请求的片摘要、保留字节时序、续取点、丢弃裁决和放弃账目
python3 main.py trace \
  --run output/smoke-standard \
  --request R0002 \
  --verify-digests

# 单元与端到端回归
python3 -m unittest -v tests.test_kernel

# 一键生成指定规模并运行 standard/compact 两档
SCALE=medium bash scripts/run_acceptance.sh
```

内置规模：`smoke`（2 万记录/24 请求/8 站/7 天）、`small`、`medium`（40 万/20/8/7）、`large`（100 万/48/24/21）、`max`（200 万/80/40/30）。生成器使用固定种子，重复生成和重复运行保持确定性。

## 输入目录契约

生成器使用如下布局；加载器也会递归发现 JSONL、JSON 数组、CSV、TSV 和带表头的文本表，并兼容常见中英文列名。

```text
dataset/
  observations/
    station=ST01/date=2026-10-01/records.jsonl
  thresholds/
    channel_thresholds.jsonl
  requests/
    requests.jsonl
  events/
    consumption_events.jsonl
  dataset_manifest.json
  snapshot.sqlite3          # 生成器可选预建；run 也可在输出目录构建
```

### 观测记录

规范字段为：

| 字段 | 含义 | 兼容别名 |
|---|---|---|
| `record_id` | 观测记录唯一编号 | `id`、`observation_id`、`记录编号` |
| `station_id` | 站点编号 | `station`、`site_id`、`buoy_id`、`站点`、`浮标编号` |
| `channel` | 通道/参数代码 | `channel_code`、`parameter`、`metric`、`通道`、`参数` |
| `observed_at` | 观测时刻 | `timestamp`、`obs_time`、`观测时间` |
| `reading` / `reading_value` | 读数；空字符串、`null`、`""`、`NA` 等视为空 | `value`、`measurement`、`读数`、`观测值` |
| `validity` / `validity_flag` | 有效性标记；空值必须进入缺测口径 | `is_valid`、`quality_flag`、`有效性标记` |

路径中的 `station=...`、`date=YYYY-MM-DD` 和 `channel=...` 可作为缺失字段的上下文。时间支持 ISO 8601、空格日期时间、纯日期、秒/毫秒时间戳；朴素时间按 UTC 规范化，排序键为毫秒时间戳。

### 阈值参数

每行描述一个 `(station_id, channel)` 阈值：

```json
{"station_id":"ST01","channel_code":"WT","threshold":28.0,"operator":">","unit":"degC"}
```

`operator` 支持 `>`、`>=`、`<`、`<=`、`=` 及 `gt/gte/lt/lte/high/low/upper/lower` 等写法；也接受 `upper_threshold`/`lower_threshold` 或中文“上限/下限/方向”。未提供站点精确阈值时回退到 `("*", channel)`。

### 请求清单

每个请求声明：

- `request_id`
- `station_ids`：站点列表、逗号串或 `ST01-ST08` 区间；`ALL`/`*`/空表示全部站点
- `channels`：通道列表；`ALL` 表示全部通道
- `start_at` / `end_at` 或 `start_date` / `end_date`：日期型结束日按闭区间整日处理（加载为次日零点排他边界）
- `kinds`：`over_limit`、`missing`、`all`/`both`；也支持中文“超标”“缺测”
- `page_size`：每片记录数，即声明的分批片大小
- `memory_limit_bytes` / `memory_limit_mib`：该请求保留字节上限
- `max_inflight_shards`：在途未确认片窗口
- `retained_shard_limit`：内存中允许保留的未确认片数上限

### 消费事件流

事件按 `logical_time`/`seq` 和文件顺序排序。支持的规范类型：

| 类型 | 作用 |
|---|---|
| `START` | 受理并启动请求，建立分片计划 |
| `PULL` | 取用至多 `max_shards` 片；优先补发恢复队列，再按原始片序取新片 |
| `ACK` | 确认片；默认 `cumulative=true`，`shard_index=k` 表示连续确认到第 `k` 片 |
| `PAUSE` / `RESUME` | 暂停与恢复，记录续取起点和待确认集合 |
| `DISCONNECT` / `RECONNECT` | 冻结中断前未确认片集合；重连时生成恰为该集合的补发队列 |
| `QUOTA` | 收紧单请求或全局保留上限，触发有裁决依据的内存片淘汰/溢出 |
| `DROP` | 带 `decision_id`/`rule_id`/`basis` 的显式丢弃裁决，进入恢复队列 |
| `ABANDON` | 放弃请求，输出产出片数/记录数并释放内存保留与占用账目 |

缺少裁决依据的 `DROP` 会直接报错，不会静默丢弃。

## 业务口径与排序

每个请求的命中序列由不可变 SQLite 快照按同一规则计算：

1. 先应用时段、站点、通道和明细类型范围。
2. `reading` 或 `validity` 任一为空：归类为 `missing`，原因记录为 `reading_empty` 和/或 `validity_empty`；空值记录必须进入缺测明细。
3. 读数和有效性均非空时，按 `(station, channel)` 阈值与操作符判定 `over_limit`。
4. 规范排序键为 `(observed_ts, station_id, channel, record_id)`，因此跨文件、跨日期和重跑均得到同一原始片序。
5. 每个逻辑片是纯 JSONL 记录序列；片摘要保存 `record_count`、`payload_bytes`、SHA-256、首尾记录 ID 和产物路径。

独立验收器不读取内核状态作为真值，而是重新遍历原始文本、重建 `verification/truth.sqlite3`，再按相同业务定义逐片比较。

## 可靠分页与账目

内核为每个请求维护：

- `confirmed_through`：连续累计确认水位，也就是续取游标；
- `sent_through` 与 `delivery_attempts`：已发送边界和每片尝试次数；
- `delivered`：每个逻辑片最近一次送达记录；
- `acked`：已确认片集合；
- `recovery_queue`：断连补发或丢弃后重发队列；
- `cache` 与 `RetentionAccountant`：内存中未确认片载荷及字节账；
- `drop_decisions`、`resume_points`、`connection_ledger`、`retention_timeline`。

关键不变量由 `buoy_pager/verifier.py` 自动检查：

- 拼接所有逻辑片后与独立真值逐条一致；漏条、重复、空值误排除均为 0。
- 最终水位等于 ACK 台账可重放的最长连续前缀；水位与实际确认边界严格对应。
- 每次断连的 `unconfirmed_indices` 可由送达/ACK 台账重放；重连 `resend_indices` 必须与其完全相等。
- 补发不得包含中断前已确认片，不得遗漏任何未确认片；补发摘要与原片 SHA-256 一致。
- 每条丢弃都有事件、规则、原因和裁决编号；丢弃片之后必须有等价内容的重发。
- 放弃请求的 `produced_record_count`、`consumed_record_count` 等于独立命中数；放弃后保留字节/片数为 0，后续探针请求不受残留占用影响。
- 每个请求的 trace 包中的片摘要、哈希和保留时序与 JSONL 账目一致；`trace` 命令只读，不改变送达结果。

## 输出文件

```text
output/<run>/
  run_summary.json                 # 输入规模、状态、P95/P99、RSS、保留比例
  verification.json               # 独立验收结果和全部检查项
  normalized_requests.json
  normalized_events.jsonl
  input_discovery.json
  snapshot/buoy_snapshot.sqlite3  # 未提供数据集快照时构建
  results/<request_id>/shards/shard-XXXXX.jsonl
  trace/<request_id>.json
  ledgers/
    request_plans.jsonl
    delivery_attempts.jsonl
    acknowledgements.jsonl
    shard_summaries.jsonl
    cursor_updates.jsonl
    connection_ledger.jsonl
    resume_points.jsonl
    drop_decisions.jsonl
    quota_events.jsonl
    retention_timeline.jsonl
    abandonments.jsonl
    request_accounts.jsonl
    occupancy_snapshots.jsonl
    latency_samples.jsonl
```

`delivery_attempts` 保留初始送达与每次补发尝试；`results/.../shard-XXXXX.jsonl` 始终是该原始片序的唯一规范内容。验收以逻辑片索引和摘要为准，因此传输层重复尝试不会造成最终拼接重复。

## 资源与性能

- 快照使用 SQLite 索引和只读连接；查询按排序键分页，不在内存保存全量观测。
- 分片产物直接落盘；未确认载荷只在有界窗口和请求内存上限内缓存，超限时可淘汰并从不可变快照/规范片文件重建。
- 每个请求在启动时一次性建立 `request_seq(request_id, seq, record_id)` 有序序列；后续分片按连续 `seq` 取片，再通过 `hits.record_id` 索引回查完整记录，避免大范围 `OFFSET` 深分页。断连补发优先读取已落盘的规范分片，保证等价内容和原始片序。
- `standard` 档保留未确认片缓存，目标满足峰值 RSS ≤ 384 MiB、单请求完整分页 P95 ≤ 800 ms、P99 ≤ 2 s、合计保留字节 ≤ 声明上限之和的 1.05 倍。
- `compact` 档关闭未确认载荷缓存，目标满足合计保留字节 ≤ 声明上限之和的 0.75 倍、单请求 P95 ≤ 1000 ms；若进程峰值 RSS ≤ 256 MiB，题面允许标准档 P95 放宽到 1200 ms。
- 耗时来自 `time.perf_counter()` 对每个请求完整分页渲染/读取的采样，分位由所有请求样本计算；RSS 来自 `resource.getrusage(RUSAGE_SELF).ru_maxrss`。

实测结果以 `output/acceptance-*/aggregated_acceptance.json` 和 `report.md` 为准。
