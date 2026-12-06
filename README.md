# 内部 DNS 否定缓存与转发链归因内核

这是一个可重复运行的本地实验内核，只使用 Python 3 标准库，不访问网络、不启动外部服务。核心依赖为 `sqlite3`、`hashlib` 和 `json`，命令入口额外使用内置 `sys`。

## 快速运行

```bash
./run_demo.sh
```

脚本会重新生成确定性样本，执行 SQLite 主内核、独立参考判定器、逐字段比对和全部测试。主要产物：

- `samples/sample_seed_1011.json`：固定种子样本。
- `reports/reference_seed_1011.json`：参考判定器逐查询复算结果。
- `reports/run_seed_1011.json`：主内核逐查询归因、缓存条目、SOA 重判和上游事件。
- `reports/compare_seed_1011.json`：逐条可定位差异清单；正常结果中 `ok=true` 且差异数为 0。
- `reports/run_seed_1011.sqlite3`：可续跑快照。
- `reports/verify_seed_1011.json`、`reports/status_seed_1011.json`：摘要校验和状态摘要。

也可以分步执行：

```bash
python3 -m dns_kernel generate --seed 1011 --out samples/sample.json
python3 -m dns_kernel reference --input samples/sample.json --out reports/reference.json
python3 -m dns_kernel run --input samples/sample.json --db reports/state.sqlite3 \
  --out reports/run.json --fresh
python3 -m dns_kernel compare --main reports/run.json \
  --reference reports/reference.json --out reports/compare.json
python3 -m dns_kernel verify --db reports/state.sqlite3
python3 -m dns_kernel status --db reports/state.sqlite3
python3 -m unittest discover -s tests -v
```

入口同时提供 `python3 main.py ...`，行为与 `python3 -m dns_kernel ...` 相同。

## 输入模型

样本为 `dns-kernel-sample-v1` JSON。逻辑时间单位是毫秒；SOA 的 `minimum` 与
`authority_ttl` 使用秒。

```json
{
  "schema": "dns-kernel-sample-v1",
  "meta": {"seed": 1011},
  "config": {
    "failure_threshold": 3,
    "recovery_threshold": 2,
    "rtt_ewma_alpha": 0.5,
    "rtt_window": 5,
    "default_positive_ttl_s": 300
  },
  "upstreams": [{"id": "upstream-east", "priority": 0, "base_rtt_ms": 20}],
  "soa_records": [
    {"id": "SOA0001", "t": 0, "seq": 1, "zone": "lab.example",
     "serial": 1000, "minimum": 30, "authority_ttl": 60}
  ],
  "health_samples": [
    {"id": "H0001", "t": 0, "seq": 2, "upstream_id": "upstream-east",
     "success": true, "rtt_ms": 20}
  ],
  "queries": [
    {"id": "Q0001", "t": 1000, "seq": 3, "qname": "missing.lab.example",
     "qtype": "A", "zone": "lab.example", "source": "branch-a"}
  ],
  "resolutions": [
    {"id": "R0001", "query_id": "Q0001", "t": 1000,
     "zone": "lab.example", "source": "resolver:branch-a",
     "rcode": "NXDOMAIN", "answers": []}
  ]
}
```

`rcode=0` 且存在与 `qtype` 匹配的 answer 时为 POSITIVE；`rcode=NXDOMAIN/3` 为
NXDOMAIN；`rcode=0` 但没有匹配 answer 时为 NODATA。答案可用 `resolution.ttl_s`、
`resolution.ttl_ms`、answer 的 `ttl_s` 或 `config.default_positive_ttl_s` 提供正缓存期。

同一逻辑时刻的推进顺序固定为：SOA 记录、健康采样、查询；同类型事件再按 `seq` 排序。这样采样、选择与查询共用同一个逻辑时钟，并让同刻并发查询具有确定性。

## 缓存与否定应答

- 查询名统一转为小写并去掉尾点；缓存键为 `(qname, qtype)`。
- POSITIVE 和 NODATA 只覆盖本记录类型；NXDOMAIN 可作为同名其他类型的回退命中。输出中的 `hit_basis` 区分 `exact` 与 `nxdomain_fallback`。
- 否定有效期严格取 `min(SOA.minimum, SOA.authority_ttl)`，从触发重查的查询时刻起算：`expires_at = query_time + min(...) * 1000`。
- 首次建档时在 `payload.field_sources` 中记录 `minimum`、`authority_ttl` 的值和 SOA 记录来源。
- 后续 SOA 的 `minimum` 或 `authority_ttl` 变化时，重新计算受影响否定条目的到期时刻，起点仍为该条目最初创建时刻。若新到期时刻晚于本次 SOA 变更时刻，则调整到期时刻；变长记 `renewed`，变短仍有效记 `shortened`。若新到期时刻不晚于变更时刻，立即置为失效并记 `invalidated`。
- 若条目在 SOA 变更时刻之前已经自然到期，只将其标为 `expired`，不会因新 SOA 的 TTL 变长而复活。
- SOA 变更导致的失效使用 `invalidation_reason=soa_changed_invalidated`；之后查询会以 `recheck_reason=soa_changed_invalidated` 重查。普通到期重查使用 `expired`，首次缺失使用 `no_entry`。

## 上游选择

每个上游持久化健康状态、连续失败数、连续成功数、RTT 样本窗口与 EWMA。

- 连续失败达到 `failure_threshold` 时摘除，产生有时间戳的 `removed` 事件。
- 已摘除上游连续成功达到 `recovery_threshold` 时恢复，产生 `recovered` 事件。
- 查询按当时的健康状态选择 EWMA 最小者，以 `priority`、`upstream_id` 破平。
- 每个查询都记录 `selected_upstream`。只有实际转发重查才记录 `forwarded` 和按查询名计算的 `upstream_switched`。

## 报告与持久化

`run_seed_1011.json` 中：

- `queries`：逐查询的状态、命中类型、回退依据、重查原因、应选/上一次上游、切换标记、到期时刻和完整归档依据。
- `soa_events`：全部 SOA 事件的时间、区名、serial、两个 TTL 字段和变更类型。
- `cache_entries`：所有历史条目的有效期、SOA 字段来源、当前活动/失效状态。
- `soa_reappraisals`：每次 SOA 变化触发的新旧到期时刻、判定和字段来源。
- `upstream_states`、`health_events`：健康计数、摘除/恢复时刻。
- `per_query_name`：按查询名反查直接命中、否定命中、三类重查原因计数和上游切换次数。
- `totals`：全局汇总。

SQLite 中的 `cache_entries`、`upstream_state` 和 `processed_events` 支持进程重启后续跑。重复执行同一输入只会跳过已处理事件，不会重置缓存或健康计数。可用 `--query-limit` 模拟分块执行：

```bash
python3 -m dns_kernel run --input samples/sample_seed_1011.json \
  --db reports/resume.sqlite3 --out reports/part1.json --fresh --query-limit 10
python3 -m dns_kernel run --input samples/sample_seed_1011.json \
  --db reports/resume.sqlite3 --out reports/part2.json --query-limit 100
```

每次提交同时写入 `state_digest`，它覆盖缓存、健康计数、查询结果和已处理事件。继续运行前会重算并校验摘要；`verify --expect-digest` 可用于显式核对快照版本，`run --expect-digest` 可在继续推进前拒绝被替换的快照。`dataset_id` 则防止把另一个样本的快照当作当前样本继续使用。

## 独立参考判定器

`dns_kernel/reference.py` 不导入主引擎或其 TTL/选择辅助函数，而是在内存中从同一事件复算：

- 每个缓存条目的初始到期时刻及 SOA 重判结果；
- 每次查询的状态、否定回退依据与重查原因；
- 每次查询在同一逻辑时钟下的应选上游与切换标记；
- 摘除、恢复事件及健康终态。

`dns_kernel/compare.py` 按 `query_id`、`origin_query_id`、`upstream_id` 和
`(time, upstream, event_type)` 对齐，输出字段级 `differences`，每条包含
`entity_kind`、`entity_id`、`field`、`main`、`reference` 和 `location`。

## 测试覆盖

`tests/test_kernel.py` 覆盖：

- 固定种子逐条一致及不同种子失败时刻变化；
- 查询名归一、类型隔离、NXDOMAIN 跨类型回退、NODATA 不跨类型；
- SOA 最小 TTL、续期/缩短/立即失效和字段来源；
- 上游连续失败摘除、成功恢复、同名字查询切换归因；
- 分块执行、进程重启续跑、快照篡改与样本替换检测；
- 主内核与独立参考判定器在所有查询、条目、上游及汇总上的零差异。
