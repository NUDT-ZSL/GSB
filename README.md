# 矿山告警死信重放账本

本地命令行工具，用于把瓦斯超限、顶板位移、水仓水位等告警死信按消息键归集、分类、幂等去重、分区保序，并生成可审批、可增量更新、可追溯的重放批次。

实现只使用 Python 3 标准库。运行时不依赖第三方包、消息中间件或外部数据库服务，全部状态保存在本地 SQLite 文件中。

## 快速开始

```bash
# 1. 首次归集、分类、去重、排批
python3 dlq_replay.py plan

# 2. 查看持久化账本与审批状态
python3 dlq_replay.py status

# 3. 审批通过一个批次
python3 dlq_replay.py approve --batch B-0003 \
  --actor dispatcher-01 --reason "水位告警审批通过"

# 4. 驳回单个条目，只重算该消息键所在批次
python3 dlq_replay.py reject --item RI-000005 \
  --actor safety-reviewer --reason "分区载荷与现场设备不匹配"

# 5. 补齐同一时间窗内的新失败证据
python3 dlq_replay.py supplement --message-key gas-001 \
  --evidence samples/supplement_gas_001.jsonl \
  --reason "补齐第三次消费失败证据"

# 6. 写入人工修正后的证据，使其重新进入候选
python3 dlq_replay.py correct --message-key schema-001 \
  --evidence samples/correction_schema_001.jsonl \
  --reason "人工修正载荷后重新投递"
```

默认路径：

- 样本目录：`samples/`
- 规则文件：`samples/replay_rules.json`
- SQLite 数据库：`var/deadletter_replay.sqlite3`

可用全局参数覆盖：

```bash
python3 dlq_replay.py \
  --samples samples \
  --rules samples/replay_rules.json \
  --db var/deadletter_replay.sqlite3 \
  plan
```

`--db`、`--samples`、`--rules`、`--actor`、`--at` 也可以写在子命令之后。`--at` 用于验收时固定操作时点，例如 `--at 2026-05-01T09:00:00Z`。

## 目录

```text
dlq_replay.py                  CLI、状态机、SQLite 建表与增量重算
samples/dead_letters.jsonl    确定性告警死信样本
samples/failures.jsonl        消费失败记录，含毒消息行
samples/replay_rules.json     分类、时间窗、安全等级与业务拒绝规则
samples/supplement_gas_001.jsonl
samples/correction_schema_001.jsonl
tests/test_integration.py     端到端验收测试
```

## 输入契约

死信样本支持 `dead_letters.jsonl`、`dead_letters.ndjson` 或 `dead_letters.json`。失败记录支持 `failures.jsonl`、`failures.ndjson` 或 `failures.json`。数组 JSON 和逐行 JSONL 均可读取。

失败记录字段：

| 字段 | 说明 |
| --- | --- |
| `failure_id` | 可选；建议提供，用于稳定证据编号 |
| `message_key` | 必填，告警消息键 |
| `partition` | 必填，整数或字符串分区 |
| `severity` | 必填，须存在于规则 `severity_priority` |
| `event_time` | 必填，业务发生时刻，ISO-8601 |
| `failed_at` | 必填，失败时刻，ISO-8601 |
| `failure_code` | 必填，失败码 |
| `retry_count` | 必填，非负整数 |
| `original_offset` | 可选，原始消费偏移；缺省使用记录序号 |

死信样本字段：

| 字段 | 说明 |
| --- | --- |
| `message_key` | 必填，与失败记录关联 |
| `partition` | 必填，须与失败记录一致 |
| `severity` | 必填，须与失败记录一致 |
| `event_time` | 必填；同一键后续窗口外告警可携带新的业务时刻 |
| `payload` | JSON 对象或数组 |
| `raw_payload` | 或使用 JSON 字符串；解析失败时进入修正清单 |
| `poison` | 可选；为 `true` 时明确按毒消息隔离 |

JSONL 中单行解析失败不会中断整批处理，而是生成格式错误证据。规则文件整体损坏、必需输入文件缺失等无法继续的输入，会返回结构化 JSON 业务错误并以退出码 `2` 结束，不输出 traceback。

## 判定与规则

`samples/replay_rules.json` 的主要配置：

```json
{
  "business_time_window_seconds": 300,
  "severity_priority": {
    "critical": 300,
    "high": 200,
    "medium": 100
  },
  "failure_codes": {
    "CONSUMER_TIMEOUT": {
      "category": "temporary",
      "reason": "消费超时，可安全重放"
    },
    "SCHEMA_INVALID": {
      "category": "format",
      "reason": "载荷不符合消息契约"
    },
    "MANUAL_OVERRIDE_ALLOWED": {
      "category": "business_rejected",
      "reason": "业务拒绝，但允许人工审批后重放",
      "replay_allowed": true
    }
  },
  "retry_policy": {
    "max_retries": 5,
    "exhausted_category": "temporary",
    "exhausted_still_replayable": true
  },
  "business_rejection": {
    "allowed_codes": ["MANUAL_OVERRIDE_ALLOWED"],
    "approval_required": true
  }
}
```

分类规则：

- `temporary`：临时失败，作为重放候选。
- `format`：格式错误或毒消息，不进入候选，进入 `correction_list`。
- `business_rejected`：业务拒绝；仅当失败码规则 `replay_allowed` 为真，或出现在 `business_rejection.allowed_codes` 时进入候选。
- 未知失败码、缺样本、样本载荷不可用、分区/等级不一致：按格式错误隔离，给出可读原因。
- `retry_count` 超过 `max_retries` 时，按 `exhausted_category` 和 `exhausted_still_replayable` 调整分类与候选资格，原因写入账本。

账本按 `(message_key, failure_type)` 归集。同键同类型的所有有效证据合并为一条，保留全部失败证据、失败码集合、首次和末次失败时刻。人工修正后形成的临时证据会作为新的同键临时条目存在，原格式错误条目仍保留在修正清单中，便于审计。

## 去重与保序

1. 只取分类为临时失败或规则允许的业务拒绝证据作为候选。
2. 以消息键为单位，按业务发生时刻排序；首个事件开启业务时间窗。
3. 时间窗内的多次失败合并为一个重放引用，选择 `failed_at` 最新的证据作为引用；证据链保留全部成员及 `is_latest` 标记。
4. 超出 `business_time_window_seconds` 的后续事件开启新的重放条目。
5. 同分区内严格按业务时刻升序；业务时刻相同时按 `original_offset` 升序，因此不同失败码仍有确定裁决。
6. 同一安全等级形成一个稳定批次。批内以分区为“车道”，每车道保持业务顺序；跨分区用各车道队首的最小失败时刻进行合并，因此不会为了全局排序破坏单分区顺序。
7. 批次整体按安全等级从高到低审批；同等级内按最早失败时刻推进，受各分区车道顺序约束。

批次输出中的 `parallel_partitions` 标明该批次组合了哪些分区，`partition_position` 标明条目在所属分区内的顺序。

## 增量更新

每次 `plan` 会比较当前样本、失败记录与规则指纹，只把发生新增、修改、失效或重新分类的消息键加入重算集合。

- 无变化重跑：不重算、不增加 revision，批次条目 ID、账本 ID、顺序和审批状态均保持不变。
- `supplement`：追加证据，只重算该消息键及新旧关联批次。同窗证据更新引用链和最新引用；窗外证据产生新的重放条目。
- `correct`：写入人工修正证据，原格式错误账本继续保留，修正后的临时证据进入候选。
- `reject --item`：把该条目的证据链加入排除表，只重算受影响键与批次；其余批次 revision 和顺序不变。
- `reject --batch`：驳回整批并保留审计记录；之后若出现新的补充证据，受影响批次会以新 revision 重新进入待审批状态。
- `approve`：审批通过并持久化操作人、时点、原因；新进程通过 `status` 可恢复未完成审批的状态。

## 输出

所有命令向标准输出写 JSON。主要结构：

```json
{
  "ok": true,
  "command": "plan",
  "ledger_summary": {
    "total_entries": 16,
    "by_failure_type": {
      "temporary": 9,
      "format": 5,
      "business_rejected": 2
    },
    "correction_list": [],
    "business_rejection_list": [],
    "entries": [],
    "dedup_reference_chains": []
  },
  "batches": [
    {
      "batch_id": "B-0001",
      "severity": "critical",
      "status": "pending",
      "revision": 1,
      "parallel_partitions": ["0", "1"],
      "decision": {
        "status": "pending",
        "approved_at": null,
        "decided_by": null,
        "reason": null
      },
      "approval_order": [
        {
          "position": 1,
          "item_id": "RI-000003",
          "ledger_id": "DL-000002",
          "message_key": "gas-002",
          "severity": "critical",
          "reason_category": "temporary",
          "dedup_reference_chain": []
        }
      ]
    }
  ],
  "audit_tail": []
}
```

`approve` 和 `reject` 额外输出审批结论或驳回信息。`supplement` 和 `correct` 额外输出 `evidence_operation`，其中被拒绝的毒证据会出现在 `rejected_with_readable_reason`。

## SQLite 持久化

数据库包含：

- `dead_letter_samples`：死信样本及格式状态。
- `evidence`：失败/人工证据、分类、候选资格。
- `dead_letter_entries`：按消息键与失败类型归集的账本条目。
- `evidence_exclusions`：驳回后禁止再次重放的证据链。
- `replay_items`：按消息键与业务时间窗去重后的重放条目。
- `batches`、`batch_items`：稳定批次、审批状态、批内顺序。
- `audit_log`：归集、分类、去重、排批、审批、驳回、补充、修正的操作时点与状态变化。
- `runtime_meta`：规则指纹，用于规则变化时的受控重算。

计划重算使用单一 SQLite 事务。进程在重算中中断时事务回滚；已经提交的审批、驳回和证据操作在下次启动时直接恢复。

## 示例数据与验收

内置样本刻意包含：

- `gas-001` 同窗三次失败和窗外一次失败，形成两条重放条目及引用链。
- `gas-tie-b`、`gas-tie-a` 同一分区、同一业务时刻、不同失败码，按原始偏移裁决。
- `schema-001`、毒样本行、缺字段记录进入格式修正清单。
- `policy-001` 业务拒绝且不允许重放；`policy-002` 业务拒绝但允许审批后重放。
- `retry-001` 重试次数超过上限，账本记录重试耗尽依据。
- 分区 `0`、`1` 在 critical 批次中并行组合；high、medium 批次独立审批。

运行验收：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖重复、乱序、毒消息、去重引用链、分区保序、审批跨进程恢复、补充/修正/条目驳回后的增量重算，以及未受影响批次的一致性。

退出码：

- `0`：命令成功，标准输出为业务 JSON。
- `2`：可读的输入错误或业务拒绝，标准输出为 `{"ok": false, ...}`。
- `1`：未预期内部错误，也以 JSON 输出，不泄漏 traceback。
