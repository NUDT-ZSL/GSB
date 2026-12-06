# 岸线巡测资料仲裁内核

面向岸线巡测影像与点云对象的可重复仲裁工具。Python 3.10+，仅使用标准库，不依赖第三方包。

核心处理顺序：

1. 按 `岸段 / 期次 / 对象键` 归并对象清单与副本写入日志，拒绝非法记录。
2. 按任期、法定多数和确定性的并列规则仲裁每个分片的主副本。
3. 按逻辑时刻核算每次写入的法定副本确认集合。
4. 按提交序号与已确认墓碑裁决对象可见版本。
5. 对比当前合法主副本的基线，生成落后副本补齐与冲突裁决明细。
6. 按请求执行岸段/期次读取，墓碑生效时明确删除且不回退旧期次。
7. 以版本标识校验持久化委任记录与补齐位点；不匹配时整份状态作废重算。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-1075

# 生成样本并立即仲裁、核对内嵌真值
python3 arbiter.py demo --output-dir demo-output

# 对仓库内样本复跑并核对真值
python3 arbiter.py run \
  --manifest sample/manifest.json \
  --replica-logs sample/replica_logs.json \
  --events sample/events.json \
  --reads sample/read_requests.json \
  --output-dir out \
  --truth sample/truth.json

# 重新生成确定性样本和真值
python3 arbiter.py generate --output-dir sample --seed 20261207

# 自动化测试
python3 -m unittest discover -s tests -v
```

`demo` 与带 `--truth` 的 `run` 在真值不通过时返回状态码 `2`。也可用
`python3 -m shoreline_arbiter ...` 调用同一入口。

## 输入格式

### 对象清单 `manifest.json`

```json
{
  "schema_version": 1,
  "shards": {
    "shard-alpha": {"replicas": ["A1", "A2", "A3", "A4", "A5"]}
  },
  "objects": [
    {
      "segment_id": "SEG-001",
      "epoch_id": "2026-10",
      "object_key": "IMG-001",
      "object_type": "image",
      "shard_id": "shard-alpha"
    }
  ]
}
```

同一组 `(segment_id, epoch_id, object_key)` 重复出现两次或以上时，全部登记均为
`E_KEY_INVALID / OBJECT_KEY_DUPLICATE_REGISTRATION`，相关日志不进入仲裁。
分片法定多数为 `floor(replica_count / 2) + 1`。

### 副本写入日志 `replica_logs.json`

根可为 `{"entries": [...]}`、`{"logs": [...]}`、数组，或 `{replica_id: [...]}` 映射。
每条记录：

```json
{
  "replica_id": "A2",
  "segment_id": "SEG-001",
  "epoch_id": "2026-10",
  "object_key": "IMG-001",
  "shard_id": "shard-alpha",
  "term": 2,
  "commit_seq": 2,
  "tombstone": false,
  "content_digest": "sha256:...",
  "parent_version": "v:1:1:D:sha256:...:...",
  "writer": "A2",
  "event_index": 29,
  "ack_deadline": 31
}
```

`event_index` 为逻辑时刻。`ack_deadline` 是该写入的确认截止时刻；同一版本取显式截止值
的最小值，未提供时取所有已收到记录中的最大逻辑时刻。`writer` 是写入发起副本，必须是
该任期合法主副本；若省略，则要求合法主副本本身也出现在该版本的来源副本中。

校验错误均记录为 `E_KEY_INVALID`：

- `PARENT_VERSION_MISSING`：父版本不在完整写入序列中。
- `TERM_TOKEN_REGRESSION`：同一副本、同一分片的日志中任期令牌下降。
- `OBJECT_KEY_DUPLICATE_REGISTRATION`：对象键重复登记。
- 另含 `PARENT_VERSION_ORDER_INVALID`、`SHARD_MISMATCH`、`UNKNOWN_REPLICA` 等结构错误。

被拒绝记录不会出现在候选版本、确认核算、版本裁决或补齐计算中。

### 事件序列 `events.json`

```json
{
  "events": [
    {
      "kind": "replica_failure",
      "event_index": 3,
      "shard_id": "shard-alpha",
      "replicas": ["A3", "A4"]
    },
    {
      "kind": "partition",
      "event_index": 37,
      "shard_id": "shard-alpha",
      "groups": [["A1", "A4", "A5"], ["A2", "A3"]]
    },
    {
      "kind": "election",
      "event_index": 38,
      "shard_id": "shard-alpha",
      "candidates": [
        {
          "candidate_id": "A4",
          "term": 3,
          "commit_seq": 20,
          "supporters": ["A1", "A4", "A5"]
        }
      ]
    }
  ]
}
```

支持的事件：

- `replica_failure` / `replica_recovery`
- `partition`（`groups` 或 `sides`） / `heal`
- `election`（可包含多个同任期候选，每个候选有 `term`、`commit_seq`、`supporters`）

故障或分区中，与写入主副本不可达的副本收件不计入确认数；同一分区组内且达到多数的
确认仍有效。恢复事件按逻辑时刻生效。

### 读取请求 `read_requests.json`

```json
{
  "requests": [
    {
      "request_id": "read-visible",
      "segment_id": "SEG-001",
      "epoch_id": "2026-10",
      "object_key": "IMG-001",
      "target_replica": "A5",
      "at_event": 65
    }
  ]
}
```

`object_key` 可省略，表示该岸段与期次下全部对象。`target_replica` 可省略，默认使用
当前合法主副本。目标副本不可达或缺少已提交版本时，由持有基线且可达的法定副本应答，
并标注降级原因。已确认墓碑返回 `DELETED`，明确禁止回退到旧期次。

## 仲裁规则

### 主副本

- 候选主副本必须属于该分片，并取得法定多数支持。
- 任期必须单调递增；同任期候选先按较高 `commit_seq`，再按字典序较小的副本标识裁定。
- 委任记录包含 `tie_reason`、`tie_break_rule`、同任期候选和基线版本标识。
- 被否决候选输出 `term_delta`、`term_delta_to_current` 与拒绝原因。

### 写入确认

- 同一版本在每副本的日志合并为一个候选，来源副本写入 `source_replicas`。
- 只有合法主副本发起、且在截止时刻前由可达副本收件的确认才计数。
- 输出 `confirmed_replicas`、`unconfirmed_replicas` 及逐个原因；不足多数时整次写入进入
  `rejected_writes`，不得成为可见版本。

### 可见版本与墓碑

- 只在法定确认候选之间裁决，优先级为：较高提交序号；同序号时活值优先于墓碑；再按任期
  与版本标识确定性裁定。
- 墓碑必须已获法定确认，且提交序号严格大于被覆盖的活值，才能生效。
- 未获确认的墓碑保留原有可见值，并出现在确认拒绝与候选淘汰清单中。
- 每个副本输出 `CURRENT / STALE / DELETED / NOT_PRESENT / UNCONFIRMED_LOCAL_WRITE`
  视图，淘汰原因区分 `LOWER_COMMIT_SEQ`、`TOMBSTONE_COVERED`、`UNCONFIRMED_WRITE` 等。

### 补齐与冲突

- 以全局已提交可见版本为基线；若当前主副本未实际持有该版本，输出
  `LEGAL_PRIMARY_DOES_NOT_HOLD_BASELINE_VERSION` 警告。
- 在基线提交逻辑时刻缺少该版本的副本生成补齐项，记录补齐前后版本、内容摘要和墓碑状态。
- 若恢复后副本收到基线且与主副本可达，标记 `REPAIRED`；否则标记 `RETRY_REQUIRED` 并
  输出原因。
- 同一对象键存在两个法定确认、互不祖先的并发分支时输出冲突条目，明确以当前主副本
  提交版本胜出，`silent_overwrite` 恒为 `false`。

## 输出文件

运行目录默认包含：

- `key_candidates.json`：逐对象键候选、来源副本和完整合法写入序列。
- `primary_appointments.json`：委任记录、否决候选、当前主副本。
- `visibility.json`：逐对象键可见版本、逐副本视图、淘汰原因。
- `write_confirmations.json`：逐写入确认集合、未确认副本、被拒写入。
- `repairs.json`：基线、补齐前后摘要、重试副本和冲突裁决。
- `reads.json`：逐请求读取结果、应答副本与降级说明。
- `invalid_records.json`：所有 `E_KEY_INVALID` 记录。
- `state.json`：主副本委任与补齐位点持久化。
- `state_recovery.json`：持久化状态校验/复用/作废报告（会话相关，不进入核心指纹）。
- `arbitration_result.json`：确定性仲裁与读取的统一汇总，`result_fingerprint` 可核对重复运行。

`state.json` 同时绑定输入指纹、引擎版本、完整委任版本标识和
`岸段 / 期次 / 对象键` 维度的补齐位点。任一委任或补齐位点不匹配时，整份旧状态作废、
重算并原子覆盖；不会混用新旧状态。

## 样本覆盖

`sample/` 固定种子为 `20261207`，包含：

- `shard-alpha` 的同任期双候选主副本与字典序裁定；
- 故障期间确认不足被拒写入；
- 已确认墓碑删除、未确认墓碑不删除；
- 分区两侧确认分支冲突及主副本胜出；
- A5 补齐成功、A2/A3/A5/B5 仍需重试；
- 目标副本不可达或落后时的降级读取；
- 新期次墓碑生效后禁止回退旧期次；
- 父版本缺失、任期回退、重复登记三类 `E_KEY_INVALID`。

`sample/truth.json` 为独立维护的解析真值，测试逐项核对当前主副本、可见版本、被拒写入、
读取结果、补齐状态、冲突与非法记录。
