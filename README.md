# 田野调查分片再均衡迁移内核

这是一个仅依赖 Python 3 标准库的离线迁移内核，覆盖分片清单校验、紧迫度排序、带宽限速、容量约束批次计划、事件重算、断点续传、逐片校验和再均衡报告。默认使用确定性虚拟分片内容，不依赖网络或外部服务。

## 快速开始

```bash
# 1. 用固定种子生成 scenario.json 及拆分输入文件
python3 migrate.py generate --seed 42 --out-dir generated

# 2. 整份校验（失败时退出码 2，且不会写出计划）
python3 migrate.py validate --scenario generated/scenario.json

# 3. 生成计划
python3 migrate.py plan --scenario generated/scenario.json --out generated/plan.json

# 4. 在 2,000,000 个新传字节后中断（退出码 75）
python3 migrate.py execute \
  --scenario generated/scenario.json \
  --plan generated/plan.json \
  --state generated/state.json \
  --interrupt-after-bytes 2000000 \
  --out generated/execution-interrupted.json

# 5. 从持久化断点续传
python3 migrate.py resume \
  --scenario generated/scenario.json \
  --plan generated/plan.json \
  --state generated/state.json \
  --out generated/execution.json

# 6. 输出完成报告、未完成归因和续传计划
python3 migrate.py report \
  --scenario generated/scenario.json \
  --plan generated/plan.json \
  --state generated/state.json \
  --out generated/report.json
```

也可一条命令完成生成、计划、执行和报告：

```bash
python3 migrate.py run --seed 42 --out-dir run
python3 migrate.py run --seed 42 --out-dir run-interrupted --interrupt-after-bytes 2000000
```

`run` 默认在首次中断后自动续传，并保留 `execution.json` 的最终结果。

## 输入格式

推荐使用单个 `scenario.json`：

```json
{
  "schema_version": 1,
  "seed": 42,
  "timeline_start": "2026-01-01T00:00:00Z",
  "chunks": [
    {
      "id": "chunk-001",
      "terminal_id": "term-01",
      "node_id": "n-alpha",
      "size_bytes": 1048576,
      "duration_seconds": 1800,
      "checksum": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    }
  ],
  "nodes": [
    {
      "id": "n-alpha",
      "capacity_bytes": 8500000,
      "accepting_migrations": true
    },
    {
      "id": "n-beta",
      "capacity_bytes": 5000000,
      "accepting_migrations": true
    }
  ],
  "terminals": [
    {"id": "term-01", "is_new": false, "failed": false}
  ],
  "bandwidth": {
    "uplink_limit_bps": 4000000,
    "upload_usage_bps": [500000, 1200000, 4000000],
    "batch_seconds": 60,
    "migration_reserve_ratio": 1.0
  },
  "events": [
    {
      "at_batch": 2,
      "type": "terminal_added",
      "terminal_id": "term-07",
      "node_id": "n-alpha",
      "upload_usage_delta_bps": 200000
    }
  ]
}
```

也可以拆成以下文件，并通过 `--chunks`、`--nodes`、`--terminals`、`--bandwidth`、`--events` 传入：

- `chunks.json`：`{"chunks": [...]}` 或分片数组。
- `nodes.json`：`{"nodes": [...]}` 或节点数组。
- `terminals.json`：`{"terminals": [...]}` 或终端数组。
- `bandwidth.json`：带宽对象，或直接上传占用采样数组。
- `events.json`：`{"events": [...]}` 或事件数组。

字段约束：

- `chunk.id` 必须唯一；`size_bytes` 必须为正整数。
- `checksum` 接受 `sha256:` + 64 位十六进制，或裸 64 位十六进制。
- `terminal_id` 必须引用显式提供的终端清单；未提供终端文件时从分片反推。
- `node_id` 必须引用节点清单。也可在节点上用 `chunk_ids` 表达分布。
- 节点 `capacity_bytes` 必须为正整数。
- `upload_usage_bps` 可理解为当前新录音上传占用；每个采样对应一个待编排批次。
- `bandwidth.node_profiles` 可按源节点覆盖 `uplink_limit_bps`、`upload_usage_bps` 等配置。
- 事件 `at_batch` 表示在该批次执行前生效。`upload_usage_delta_bps` 为有符号增量。

如果分片带真实的 `payload_path`，执行器会读取该文件计算 SHA-256；否则使用由分片 ID 和大小生成的确定性虚拟内容。

## 校验业务码

任一错误都会拒绝整份输入。`validate` 和 `plan` 在失败时返回退出码 `2`，不生成计划。

| 业务码 | business_code | 含义 |
| --- | --- | --- |
| `FM-1001` | `DUPLICATE_CHUNK_ID` | 分片标识重复 |
| `FM-1002` | `INVALID_CHUNK_SIZE` | 分片大小非正整数 |
| `FM-1003` | `INVALID_CHECKSUM` | SHA-256 校验和格式非法 |
| `FM-1004` | `ORPHAN_TERMINAL` | 孤立终端引用 |
| `FM-1005` | `INVALID_NODE_CAPACITY` | 节点容量非正整数 |
| `FM-1006` | `DUPLICATE_NODE_ID` | 节点标识重复 |
| `FM-1007` | `UNKNOWN_SOURCE_NODE` | 源节点引用缺失或不存在 |
| `FM-1008` | `INVALID_BANDWIDTH` | 带宽配置非法 |
| `FM-1010` | `DUPLICATE_TERMINAL_ID` | 终端标识重复 |
| `FM-1011` | `INVALID_EVENT` | 事件记录非法 |
| `FM-1012` | `DUPLICATE_NODE_ASSIGNMENT` | 分片节点归属冲突 |

所有问题都放在 `error.issues` 中；兼容脚本可同时读取 `code` 与 `business_code`。

## 紧迫度与候选

每个分片的紧迫度分数为：

```text
分片大小分 = min(40, size_MiB * 2.0)
录音时长分 = min(30, duration_minutes * 0.5)
终端事件分 = 失败 +50 / 新接入 +25 / 普通 +0
总分 = 大小分 + 时长分 + 终端事件分
```

等级阈值为：`critical >= 70`、`high >= 45`、`medium >= 20`、`low < 20`。每个分片都输出中文 `reasons` 说明各分项来源。排序总分降序；同分时严格按 `chunk_id` 字典序升序，保证可复现。

候选选择使用“全站总占用 / 总容量”作为目标利用率。高于目标利用率的节点可迁出分片；目标节点按迁移后利用率最低、节点 ID 字典序选择。每个目标都检查：

```text
目标当前占用 + 计划迁入字节 <= 目标容量
```

放不下的分片进入 `deferred`，并给出 `TARGET_CAPACITY_EXHAUSTED`、`NO_BALANCING_TARGET` 等归因，不会突破容量上限。

## 带宽与批次

每个源节点、每个批次独立计算：

```text
available_bps = max(0, uplink_limit_bps - upload_usage_bps)
migration_limit_bps = floor(available_bps * migration_reserve_ratio)
```

`migration_limit_bps` 永不为负。上传占用已等于上限时，计划输出 `available_bps = 0`、`migration_limit_bps = 0` 以及“带宽已饱和”的结论，不安排该采样批次。其余批次均带 `limit_check`，可直接核算：

```text
upload_usage_bps + migration_limit_bps <= uplink_limit_bps
```

每批列出源节点、目标节点、分片列表、上传占用、迁移限速、预计开始/完成秒数和 UTC 时刻。

## 执行、事件与续传

- 断点状态按块原子写入 `--state` 文件，记录每个分片的 `confirmed_bytes`、`checksum_status`、`completed`、`attempts` 和累计线传字节。
- 中断后续传从 `confirmed_bytes` 偏移开始；已 `verified` 的分片不会再次传输。
- 迁移完成后逐片计算 SHA-256。不一致时把 `checksum_status` 置为 `mismatch`，确认进度清零，并放入续传计划。
- 事件在指定批次执行前生效。`terminal_added` / `terminal_failed` 会重算相关分片紧迫度；有上传增量时，只调整受影响源节点当前及未来批次的限速。
- 未受影响批次的原始 `upload_usage_bps`、`migration_limit_bps` 和分片列表保持不变；所有事件修改记录在 `revisions` 中。
- `--corrupt-chunk ID` 可在首次尝试时注入一次校验失败，便于验证重试路径。

## 报告

`report` 输出：

- 每个节点的分片数量、已用字节、容量和利用率。
- 每个迁移批次的计划/实际字节、上传占用、限速、合并带宽及是否未超限。
- 完成分片、未完成分片清单。
- 每个未完成分片的 `reason_code`、中文原因、当前确认字节和续传偏移。
- 按源/目标节点分组的续传批次及预计剩余时间。

若计划中的迁移全部完成但仍有容量或平衡约束导致的暂缓分片，报告状态为 `complete_with_deferred`。

## 可复现性

- 固定种子只使用 `random.Random(seed)`，不使用系统时间、网络或哈希随机化。
- 场景、计划、状态和报告都用稳定键顺序 JSON 写出。
- 时间线从场景的 `timeline_start` 起算；生成器默认使用固定值。
- 同一份输入重复生成计划，`plan_fingerprint` 完全一致。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：全份拒绝业务码、同分确定性排序、零可用带宽、目标容量、限速核算、事件局部重算、中断续传不重传已完成分片、校验失败重试与未完成原因归因。

