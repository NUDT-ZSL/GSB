# RFC 2308 否定 DNS 缓存回放器

这是一个仅使用 Python 3 标准库的确定性离线回放工具，用于处理定向运动赛事计时服务器的查询事件流。它缓存 NXDOMAIN/NODATA 否定应答，避免已登记名字的查询和重复失败查询反复占用低带宽上游链路。

## 快速开始

```bash
python3 main.py generate --seed 20261202 --count 60 --output events.jsonl
python3 main.py run \
  --events events.jsonl \
  --max-negative-ttl 300 \
  --detail-output query-details.jsonl \
  --summary-output summary.json \
  --cleanup-output cleanups.jsonl \
  --snapshot-output cache-snapshot.json \
  --snapshot-every 10 \
  --snapshot-dir snapshots
```

从中间快照继续：

```bash
python3 main.py run \
  --events events.jsonl \
  --resume-from snapshots/snapshot-after-00000020.json \
  --detail-output resumed-details.jsonl \
  --summary-output resumed-summary.json \
  --cleanup-output resumed-cleanups.jsonl \
  --snapshot-output resumed-final-snapshot.json
```

快照保存了截至保存时刻的完整查询明细，因此续跑后的明细和汇总与一次性连续运行相同。快照中的已过期条目会在加载时清理，并写入清理日志。

## 缓存规则

- 否定 TTL 为 `min(SOA.TTL, SOA.MINIMUM)`，再与 `--max-negative-ttl` 取小。
- 过期时刻为 `query_time + effective_ttl`，查询前清理所有 `expires_at <= query_time` 的条目。
- NXDOMAIN 的缓存键为 `domain|*|NXDOMAIN`，覆盖该名字的所有查询类型。
- NODATA 的缓存键为 `domain|qtype|NODATA`，只匹配具体查询类型。
- 无 SOA、SOA 缺少 TTL/MINIMUM、或 `SOA.MINIMUM == 0` 的应答不进入缓存。
- 正向应答不进入否定缓存；命中时直接返回缓存中记录的否定应答类型。
- NXDOMAIN 替换同域名全部旧条目；NODATA 只替换同域名同查询类型的旧条目。替换记录包含旧过期时刻和新过期时刻。

## 事件格式

`generate` 输出 JSONL，每行是一条查询事件：

```json
{
  "seq": 2,
  "domain": "backup-01.race.local",
  "qtype": "A",
  "query_time": 0,
  "response_type": "NXDOMAIN",
  "negative_type": "NXDOMAIN",
  "soa": {
    "owner": "race.local",
    "ttl": 120,
    "serial": 20261204,
    "refresh": 3600,
    "retry": 600,
    "expire": 86400,
    "minimum": 60
  }
}
```

正向查询使用 `response_type: "NOERROR"`、`negative_type: null`、`soa: null`，并可携带 `answer`。相同 `--seed` 与 `--count` 生成的 JSONL 逐字节一致。

## 输出

- `query-details.jsonl`：逐查询输出命中/转发、判定依据、检查过的缓存键、返回的否定类型、TTL 计算、替换前后过期时刻。
- `cleanups.jsonl`：逐条记录查询前清理的缓存条目，包含 `trigger_query_seq`；快照加载清理使用 `trigger: "snapshot_load"`。
- `summary.json`：总命中/转发次数、TTL 过期重转发次数、按域名命中率，以及每个域名最后采用的 TTL 与来源字段。
- `cache-snapshot.json`：最终缓存快照，包含域名、缓存查询类型、源查询类型、否定类型、过期时刻、所属逻辑时刻及历史查询明细。
- `snapshots/snapshot-after-NNNNNNNN.json`：按 `--snapshot-every` 保留的中间快照。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖 RFC 2308 TTL 取小、配置上限、缺失 SOA、`MINIMUM == 0`、过期边界、NXDOMAIN 通配、NODATA 跨类型转发、替换过期时刻、固定种子确定性和快照恢复一致性。
