# 社区口述史分片归档裁决内核

本仓库用 Python 3 标准库实现一套可重复运行的离线批处理内核，覆盖会话唯一决议、同号分片最后到达胜出、越界与重复处置、过期回收、终端时间段查阅，以及会话/分片号两级字节归属核算。

## 快速运行

```bash
# 1. 生成固定种子的三档确定性资料（也可只生成 smoke/bench/large）
python3 main.py generate --preset bench --out data/oral_history/bench
python3 main.py generate --preset large --out data/oral_history/large

# 2. 自动发现目录中的五类输入并写出全部账目
python3 main.py run \
  --input-dir data/oral_history/bench \
  --output-dir artifacts/oral_history/bench

# 3. 独立重算并对照生成器真值/查询夹具
python3 main.py verify --output-dir artifacts/oral_history/bench

# 4. 档案员按终端和逻辑时刻区间查询
python3 main.py query \
  --output-dir artifacts/oral_history/bench \
  --terminal T-0001 \
  --start 2026-12-11T10:00:00+08:00 \
  --end   2026-12-12T10:00:00+08:00 \
  --time-field created_at \
  --output artifacts/oral_history/bench/views/T-0001.json

# 5. 一键跑 small/bench/large、测试式验收和资源门槛
python3 scripts/run_acceptance.py --generate

# 6. 单元/边界测试
python3 -m unittest discover -s tests -v
```

也可以显式传文件，而不是依赖目录自动发现：

```bash
python3 main.py run \
  --sessions path/to/sessions.jsonl \
  --shards path/to/shard_events.jsonl \
  --requests path/to/requests.jsonl \
  --config path/to/expiry_config.json \
  --existing path/to/existing_objects.jsonl \
  --output-dir out/
```

## 输入契约

读取器支持 `.jsonl`、`.ndjson`、JSON 数组/含列表字段的 JSON 对象、CSV/TSV，以及对应的 `.gz` 文本。字段名经过大小写、下划线、连字符和中英文别名归一化；真实业务文件只要语义字段一致即可接入。

| 逻辑资料 | 规范字段 | 常见别名 |
| --- | --- | --- |
| 会话目录 | `session_id` | `session_id`、`id`、`会话id`、`会话编号` |
| 目标对象 | `object_key` | `target_object_key`、`object_key`、`目标对象键` |
| 发起终端 | `terminal_id` | `client_id`、`device_id`、`终端标识`、`发起终端` |
| 创建时刻 | `created_at` | `create_time`、`created_time`、`创建逻辑时刻` |
| 声明分片数 | `declared_count` | `declared_shard_count`、`shard_count`、`声明分片数` |
| 声明总字节 | `declared_bytes` | `declared_target_bytes`、`target_bytes`、`目标总字节数` |
| 分片事件 | `session_id`、`shard_no`、`size_bytes`、`arrival_time`、`event_id`、`content_hash` | `shard_index`、`part_number`、`bytes`、`arrived_at`、`timestamp`、`checksum` |
| 请求序列 | `request_id`、`request_type`、`request_time` | `req_id`、`type`、`requested_at`；类型识别 `merge/commit/合并/提交` 与 `abort/cancel/放弃/取消` |
| 过期配置 | `idle_timeout_seconds`、`cutoff_time`、`boundary`、`shard_start` | `expiry_seconds`、`ttl_seconds`、`sweep_time`、`batch_time`、`as_of` |
| 既有成品摘要 | `object_key`、`bytes` | `object_bytes`、`size_bytes`、`成品字节数` |

时间统一转换为毫秒整数比较；配置显式给出秒/毫秒/逻辑刻度时按单位转换。未给单位的数字时间戳按数量级识别秒/毫秒，小整数逻辑时钟保持原刻度。默认过期边界为 `age >= timeout`（恰好在时限上也回收），可由 `boundary: "gt"` 改为严格大于。

## 决议规则

每个会话恰好产生一条 `final_status`：

- `merged`：合并请求按稳定时间序处理时，声明范围 `[shard_start, shard_start + declared_count)` 内每个分片号都已有到达事件，且该合并请求时刻不早于对应首达时刻。
- `aborted`：放弃请求在稳定序上先于任何成功合并；之后到达的合并请求只记入 `ignored_requests`，不会改判。
- `reclaimed`：没有已生效的合并/放弃终局请求，且按该会话**最近一次分片到达时刻**与批量截止时刻计算的空闲年龄达到过期时限。
- `in_progress`：未形成终局请求且最近到达仍在过期时限内。

同逻辑时刻使用 `(time, explicit sequence, source ordinal)` 稳定排序；没有显式序号时使用记录在文件中的解析序号。重复 `request_id` 被标记为重复请求，但不会产生第二个终局。每条决议的 `decision_basis` 都给出决定性请求 ID/类型/时刻，以及合并成功时最后补齐的分片号、事件序号和到达时刻；回收时给出截止时刻、超时时限、最近到达和年龄。

分片取舍在会话内按 `(arrival_time, sequence)` 排序：

- 每个声明范围内分片号只保留最后到达的一份；其事件 ID、校验摘要和字节写入 `composition_shards.jsonl`。
- 同号但不是最后到达的事件全部作为 `duplicate_same_shard_loser` 进入 `dispositions.jsonl`。
- 分片号不在声明连续范围内的事件全部作为 `out_of_range_shard` 进入 `dispositions.jsonl`。
- 被保留的最后一份分片字节之和必须等于会话声明目标字节；生成数据与验收器均校验该等式。

已合并或已放弃的会话不会因年龄候选被改写为回收；决议中仍保留 `expiry_candidate_by_arrival`，用于审计“仅按最近到达计算的年龄集合”与终局优先级的区别。

## 输出文件

运行目录写出：

- `decision_ledger.jsonl`：逐会话唯一决议、状态、决定性请求、分片补齐条件、计数和字节。
- `composition_shards.jsonl`：已合并对象的组成分片清单，每个声明分片号一行，内容为会话内最后到达版本。
- `reclaimed_shards.jsonl`：每个超期回收会话的**全部输入分片事件**逐条残留清单；同号重复和越界事件也保留在此视图。
- `dispositions.jsonl`：全部同号重复落败事件与越界事件，逐条给出处置类型、保留版本序号和原因。
- `accounting_by_shard.jsonl`：每个输入分片事件一行的会话/分片号级归属账，标记是否进入组成、回收或处置清单及唯一主归属桶。
- `terminal_session_index.jsonl`：终端查询所需的轻量会话索引。
- `terminal_views.json`：全部终端的会话数、回收字节、进行中字节和时间范围汇总。
- `attribution_summary.json`：总量、逐会话核算摘要、事件主分区守恒和查询/验收所需汇总。
- `verification_report.json`：独立校验结果；`run_metrics.json` 与 `run_manifest.json` 记录耗时、RSS、输入路径和行数。
- `views/*.json`：验收驱动为每个终端查询夹具保存的结果。

## 字节守恒

`accounting_by_shard.jsonl` 给每条原始分片事件指定唯一主归属桶：

```text
finished_object
+ reclaimed_residual
+ aborted_residual
+ active_received
+ merged_disposed_extra
+ orphan_unassigned
= input_shard_bytes_total
```

因此 `attribution_summary.json.byte_conservation.full_event_identity.difference` 必须为 `0`。其中：

- 成品对象字节等于 `composition_shards.jsonl` 中该对象所选最后版本字节之和，并等于声明大小。
- 回收会话释放字节等于 `reclaimed_shards.jsonl` 中该会话全部事件字节之和，也等于决策账中的 `reclaim_bytes`。
- `dispositions.jsonl` 是处置视图：同一事件可能同时出现在回收清单和处置清单中，但在分片归属账中只有一个主桶，不会重复计入守恒。

## 终端查阅

`query` 默认按会话创建逻辑时刻过滤，支持 `--time-field created_at|last_arrival|decision_time`，区间为闭区间。返回：

- `terminal_known=false` 与 `result_kind="unknown_terminal"`：该终端从未在会话目录出现。
- `terminal_known=true`、`empty_interval=true`、`result_kind="empty_interval"`：终端存在但区间内没有会话。
- 正常窗口返回回收会话数/回收字节，以及进行中会话数/已收分片字节和其他状态计数。

## 确定性数据与验收

`oral_archive/generator.py` 使用固定种子生成 `smoke/small/bench/large` 四档资料，场景比例覆盖干净合并、同号不同内容重复、越界、重复加越界、同刻请求先后、重复/迟到请求、放弃先于合并、精确超时边界、超时回收、慢启动活跃会话和未知终端查询。数据目录中的 `truth.json` 保存独立期望状态、胜出事件、处置/回收事件集合和查询期望；`oral_archive/verifier.py` 从原始输入重新计算并逐项比对。

资源实测由 `scripts/run_acceptance.py` 汇总到 `artifacts/oral_history/acceptance_report.json` 和 `ACCEPTANCE.md`。业务流水线指标来自进程内 `resource.getrusage(RUSAGE_SELF).ru_maxrss`，验收驱动另用子进程挂钟时间复核。

最终三档实测与逐项不变量见 `VALIDATION.md`：`run_all.sh` 竞争复跑中 bench 档 18.46 秒/93.9 MiB，large 档 44.53 秒/164.8 MiB；无明显竞争的单独运行分别为 15.63 秒和 34.26 秒，三档独立校验和终端查询夹具全部通过。
